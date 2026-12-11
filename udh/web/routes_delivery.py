"""Fronteira HTTP das entregas; a autoridade permanece nos gerenciadores do Core."""

from contextlib import ExitStack, contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import re
import threading

from ..core.domain import CoreError, require_canonical_uuid, require_sha256
from ..delivery.protected_app import ProtectedAppError, ProtectedAppManager, ProtectedAppStore, _require_app_id
from ..delivery.export_delivery import (
    DeliveryModalityManager, ExportDeliveryError, verify_export_bundle, compute_stack_profile_sha256,
    compute_protected_environment_fingerprint_sha256, SUPPORTED_EXPORT_STACK_PROFILES, _validate_export_environment,
)
from ..delivery.smoke import smoke_spec_sha256
from ..core.policy import policy_v2_sha256
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStoreError
from .jobs import JobCancelledError
from .protected_access import ProtectedAccess, ProtectedAccessError
from .routes_discovery import validate_body_text

APP_POST_FIELDS = {
    'update': ('expected_revision', 'run_id', 'artifact_digest', 'request_id', 'stack_profile'),
    'start': ('async', 'request_id'), 'restart': ('async', 'request_id'), 'stop': (),
    'remove': ('expected_revision', 'request_id'),
    'reinstall': ('expected_revision', 'run_id', 'artifact_digest', 'request_id', 'stack_profile'),
    'purge-confirmation': (),
    'purge-data': ('expected_revision', 'request_id', 'confirmation_phrase', 'confirmation_sha256'),
    'access-grant': (),
}
DELIVERY_POST_FIELDS = {
    'mark-stale': ('expected_revision', 'request_id', 'reason_code', 'detail'),
    'reconcile-staleness': ('request_id',),
}
DELIVERY_ROUTE_SPECS = (
    ('/api/protected-apps', ('GET', 'POST')),
    ('/api/protected-apps/{app_id}', ('GET',)),
    ('/api/protected-apps/{app_id}/events', ('GET',)),
    *((f'/api/protected-apps/{{app_id}}/{action}', ('POST',)) for action in APP_POST_FIELDS),
    ('/api/deliveries', ('GET',)),
    ('/api/deliveries/{delivery_id}', ('GET',)),
    ('/api/deliveries/{delivery_id}/events', ('GET',)),
    ('/api/deliveries/{delivery_id}/guide', ('GET',)),
    ('/api/runs/{run_id}/deliveries/protected', ('POST',)),
    ('/api/runs/{run_id}/deliveries/export', ('POST',)),
    *((f'/api/deliveries/{{delivery_id}}/{action}', ('POST',)) for action in DELIVERY_POST_FIELDS),
)
APP_RE = re.compile(r'^/api/protected-apps/([^/]+)(?:/([^/]+))?$')
DELIVERY_RE = re.compile(r'^/api/deliveries/([^/]+)(?:/([^/]+))?$')
RUN_DELIVERY_RE = re.compile(r'^/api/runs/([^/]+)/deliveries/(protected|export)$')


class DeliveryHttpError(CoreError):
    """Erro público da fronteira de entrega, sem caminhos privados."""

    def __init__(self, status, reason_code, message='A operação de entrega não pôde ser concluída.'):
        super().__init__(message)
        self.status = status
        self.reason_code = reason_code
        self.category = 'POLICY_VIOLATION' if status == 403 else 'FUNCTIONAL_FAILURE'


def add_delivery_flags(parser):
    parser.add_argument('--protected-data-root', default=None, help='raiz existente para dados protegidos')
    parser.add_argument('--exports-root', default=None, help='raiz existente para pacotes exportados')


def delivery_cli_options(args, normalize):
    return {key: normalize(getattr(args, key)) if getattr(args, key) is not None else None
            for key in ('protected_data_root', 'exports_root')}


def validate_delivery_paths(app):
    from .server import _validate_absolute_real_dir, _assert_disjoint_from_core_paths
    roots = ((app.protected_data_root, 'protected_data_root'), (app.exports_root, 'exports_root'))
    for root, label in roots:
        if root is None:
            continue
        _validate_absolute_real_dir(root, label)
        _assert_disjoint_from_core_paths(root, label=label, trust_store=app.trust_store,
                                         provider_store=app.provider_store, db_path=app.core_service.store.path)
        for other in (app.workspace_dir, app.git_dir, app.docs_root,
                      app.exports_root if label == 'protected_data_root' else app.protected_data_root):
            if other is not None:
                other = other.resolve()
                if root == other or root.is_relative_to(other) or other.is_relative_to(root):
                    raise CoreError('As raízes de entrega devem ser estritamente disjuntas.')


def configure_delivery(app, protected_data_root, exports_root):
    from .server import _validate_absolute_real_dir
    app.protected_data_root = (None if protected_data_root is None else
                               _validate_absolute_real_dir(protected_data_root, 'protected_data_root'))
    app.exports_root = None if exports_root is None else _validate_absolute_real_dir(exports_root, 'exports_root')
    validate_delivery_paths(app)
    app.delivery_lock = threading.RLock()
    app.delivery_stopping = threading.Event()
    app.delivery_publication_lock = threading.Lock()
    app.delivery_private_text = (*app.planning_private_text,
                                 *(str(path) for path in (app.protected_data_root, app.exports_root) if path is not None))
    app.protected_access = ProtectedAccess()
    app.protected_app_manager = None
    app.delivery_manager = DeliveryModalityManager(core_service=app.core_service, trust_store=app.trust_store,
                                                   protected_data_root=app.protected_data_root)


class _ProtectedRuntimeGate:
    """Ordena a entrada no runtime existente com a marcação de encerramento."""

    def __init__(self, app):
        self.app = app

    def start_artifact_preview(self, **options):
        with self.app.delivery_publication_lock:
            if self.app.delivery_stopping.is_set():
                raise DeliveryHttpError(503, 'SERVER_STOPPING')
            validate_delivery_paths(self.app)
            return self.app.runtime_manager.start_artifact_preview(**options)


def require_context(app, *, protected=False, exported=False):
    if app.delivery_stopping.is_set():
        raise DeliveryHttpError(503, 'SERVER_STOPPING')
    if protected and app.protected_data_root is None:
        raise DeliveryHttpError(409, 'PROTECTED_DATA_ROOT_UNCONFIGURED')
    if exported and app.exports_root is None:
        raise DeliveryHttpError(409, 'EXPORTS_ROOT_UNCONFIGURED')
    try:
        validate_delivery_paths(app)
    except CoreError as exc:
        raise DeliveryHttpError(403, 'DELIVERY_PATH_DENIED') from exc
    if protected and app.protected_app_manager is None:
        app.protected_app_manager = ProtectedAppManager(
            core_service=app.core_service, trust_store=app.trust_store, data_root=app.protected_data_root,
            runtime_manager=_ProtectedRuntimeGate(app), require_isolated_netns=True)
    return app.protected_app_manager if protected else app.delivery_manager


def public_result(app, result):
    result = json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False))
    try:
        validate_body_text(result, private_text=(*app.planning_private_text,
                           *(str(path) for path in (app.protected_data_root, app.exports_root) if path is not None)))
    except CoreError as exc:
        raise DeliveryHttpError(409, 'DELIVERY_PUBLIC_DATA_DENIED') from exc
    return result


def project_delivery(app, record):
    record = dict(record)
    record.pop('output_dir', None)
    if record['modality'] == 'exported':
        record['bundle_ref'] = bundle_ref(app, record)
    return record


def status_for_delivery_error(exc):
    if isinstance(exc, (DeliveryHttpError, ProtectedAccessError)):
        return exc.status
    code = exc.reason_code
    if 'NOT_FOUND' in code:
        return 404
    if code.startswith('INVALID_'):
        return 400
    if 'LIMIT_EXCEEDED' in code or code.endswith('_TOO_LARGE'):
        return 413
    if any(value in code for value in ('DENIED', 'SYMLINK', 'FORBIDDEN', 'UID_MISMATCH', 'OWNERSHIP', 'PERMISSION',
                                            'DOMAIN_OVERLAP', 'HARDLINK', 'SPECIAL_FILE', 'UNSAFE_', 'HARNESS_INFRA_')):
        return 403
    return 409


def require_request_id(value):
    if type(value) is not str or not value or value != value.strip() or len(value) > 128:
        raise DeliveryHttpError(400, 'INVALID_REQUEST_ID')
    return value


def closed_body(handler, fields, required=()):
    from .server import _require_closed_keys
    body = handler._read_json_body()
    if body is None:
        return None
    try:
        public_result(handler.app, body)
    except DeliveryHttpError as exc:
        raise DeliveryHttpError(400, 'DELIVERY_PUBLIC_DATA_DENIED') from exc
    _require_closed_keys(body, frozenset(fields), 'Corpo da operação de entrega')
    if any(key not in body for key in required):
        raise CoreError('Campo obrigatório ausente na operação de entrega.')
    if 'request_id' in body:
        require_request_id(body['request_id'])
    if 'expected_revision' in body and (type(body['expected_revision']) is not int or body['expected_revision'] < 1):
        raise DeliveryHttpError(400, 'INVALID_REVISION')
    if 'run_id' in body:
        require_canonical_uuid(body['run_id'], 'run_id')
    for field in ('artifact_digest', 'confirmation_sha256'):
        if field in body:
            require_sha256(body[field], field)
    if 'stack_profile' in body and (type(body['stack_profile']) is not str or not body['stack_profile'].strip()):
        raise CoreError('Perfil de stack inválido.')
    public_result(handler.app, body)
    return body


def project_app(record):
    # Campos internos dos gerenciadores nunca compõem a resposta HTTP.
    return {key: value for key, value in record.items() if key not in
            ('container_name', 'ipc_dir', 'data_dir', 'process')}


def get_app(manager, app_id):
    record = manager.get_app(app_id)
    if record is None:
        raise DeliveryHttpError(404, 'PROTECTED_APP_NOT_FOUND')
    return record


def app_version(record):
    return {key: record[key] for key in ('app_id', 'revision', 'artifact_digest', 'status', 'data_status')}


def run_app_operation(app, manager, app_id, action, observed):
    require_context(app, protected=True)
    if app_version(get_app(manager, app_id)) != observed:
        raise DeliveryHttpError(409, 'PROTECTED_APP_CHANGED')
    app.protected_access.revoke(app_id)
    result = getattr(manager, action + '_app')(app_id)
    if app.delivery_stopping.is_set():
        manager.stop_app(app_id)
        raise DeliveryHttpError(503, 'SERVER_STOPPING')
    return {'app': project_app(result)}


def route_delivery_api(handler, route, query):
    from .server import _parse_strict_query
    app = handler.app
    match_app = APP_RE.fullmatch(route)
    match_delivery = DELIVERY_RE.fullmatch(route)
    run_delivery = RUN_DELIVERY_RE.fullmatch(route)
    if route not in ('/api/protected-apps', '/api/deliveries') and not (match_app or match_delivery or run_delivery):
        return False
    action = match_app[2] if match_app else match_delivery[2] if match_delivery else None
    if match_app and action not in (None, 'events', *APP_POST_FIELDS):
        raise DeliveryHttpError(404, 'NOT_FOUND')
    if match_delivery and action not in (None, 'events', 'guide', *DELIVERY_POST_FIELDS):
        raise DeliveryHttpError(404, 'NOT_FOUND')
    methods = ('GET', 'POST') if route == '/api/protected-apps' else (
        ('POST',) if run_delivery or (match_app and action in APP_POST_FIELDS) or
        (match_delivery and action in DELIVERY_POST_FIELDS) else ('GET',))
    if handler.command not in methods:
        handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método não permitido nesta rota.')
        return True
    params = _parse_strict_query(query, frozenset({'run_id', 'modality', 'protected_app_id', 'status'})
                                 if route == '/api/deliveries' else frozenset())
    if handler.command == 'GET':
        with app.delivery_lock:
            manager = require_context(app, protected=route.startswith('/api/protected-apps'))
            if route == '/api/protected-apps':
                result = {'apps': [project_app(item) for item in manager.list_apps()]}
            elif match_app:
                app_id = _require_app_id(match_app[1])
                record = get_app(manager, app_id)
                result = {'events': manager.list_app_events(app_id)} if action else {'app': project_app(record)}
            elif route == '/api/deliveries':
                if 'run_id' in params:
                    require_canonical_uuid(params['run_id'], 'run_id')
                if 'protected_app_id' in params:
                    _require_app_id(params['protected_app_id'])
                result = {'deliveries': [project_delivery(app, item) for item in manager.list_deliveries(**params)]}
            else:
                delivery_id = require_canonical_uuid(match_delivery[1], 'delivery_id')
                record = manager.get_delivery(delivery_id)
                if record is None:
                    raise DeliveryHttpError(404, 'DELIVERY_RECORD_NOT_FOUND')
                if action == 'guide':
                    result = read_delivery_guide(app, record)
                else:
                    result = {'events': manager.list_delivery_events(delivery_id)} if action else {'delivery': project_delivery(app, record)}
            result = public_result(app, result)
        handler._send_json(200, result)
        return True
    if run_delivery:
        return route_run_delivery(handler, run_delivery[1], run_delivery[2])
    if route == '/api/protected-apps':
        fields = ('app_id', 'run_id', 'artifact_digest', 'request_id', 'stack_profile')
        body = closed_body(handler, fields, fields[:-1])
    elif match_app:
        fields = APP_POST_FIELDS[action]
        required = tuple(key for key in fields if key not in ('async', 'stack_profile'))
        if action in ('start', 'restart'):
            required = ()
        body = closed_body(handler, fields, required)
    else:
        body = closed_body(handler, DELIVERY_POST_FIELDS[action], DELIVERY_POST_FIELDS[action])
    if body is None:
        return True
    if match_app and action in ('start', 'restart'):
        asynchronous = body.get('async', False)
        if type(asynchronous) is not bool or (asynchronous and 'request_id' not in body) or (
                not asynchronous and 'request_id' in body):
            raise CoreError('Modo assíncrono e request_id incompatíveis.')
        app_id = _require_app_id(match_app[1])
        observed = None
        if not asynchronous and app.protected_data_root is not None:
            prior = ProtectedAppStore(app.core_service, app.protected_data_root).get_app(app_id)
            if prior is None:
                raise DeliveryHttpError(404, 'PROTECTED_APP_NOT_FOUND')
            observed = app_version(prior)
        with app.delivery_lock:
            manager = require_context(app, protected=True)
            if asynchronous:
                job = submit_app_job(app, app_id, action, body)
                result = {'job': job}
            else:
                result = public_result(app, run_app_operation(app, manager, app_id, action, observed))
        handler._send_json(202 if asynchronous else 200, result)
        return True
    with app.delivery_lock:
        manager = require_context(app, protected=route.startswith('/api/protected-apps'))
        if route == '/api/protected-apps':
            _require_app_id(body['app_id'])
            result = {'app': project_app(manager.install_app(**body))}
        elif match_app:
            app_id = _require_app_id(match_app[1])
            get_app(manager, app_id)
            if action == 'purge-confirmation':
                result = {'confirmation': manager.issue_data_purge_confirmation(app_id)}
            elif action == 'access-grant':
                record = get_app(manager, app_id)
                # A identidade da sessão é configuração interna do domínio, nunca entrada HTTP.
                with app.delivery_publication_lock:
                    require_context(app, protected=True)
                    grant = app.protected_access.issue(record, manager._sessions.get(app_id), port=app.port)
                result = {key: grant[key] for key in ('app_id', 'access_url', 'expires_in_seconds')}
            else:
                app.protected_access.revoke(app_id)
                method = {'purge-data': 'purge_app_data'}.get(action, action + '_app')
                result = {'app': project_app(getattr(manager, method)(app_id, **body))}
        else:
            delivery_id = require_canonical_uuid(match_delivery[1], 'delivery_id')
            if action == 'mark-stale':
                result = {'delivery': project_delivery(app, manager.mark_delivery_stale(delivery_id, **body))}
            else:
                result = {'delivery': project_delivery(app, reconcile_delivery(app, delivery_id, body['request_id']))}
        require_context(app)
        result = public_result(app, result)
    handler._send_json(200, result)
    return True


def route_run_delivery(handler, run_id, modality):
    app = handler.app
    require_canonical_uuid(run_id, 'run_id')
    fields = ('app_id', 'request_id') if modality == 'protected' else ('artifact_digest', 'request_id')
    body = closed_body(handler, fields, fields)
    if body is None:
        return True
    with app.delivery_lock:
        manager = require_context(app, protected=modality == 'protected', exported=modality == 'export')
        if modality == 'protected':
            app_id = _require_app_id(body['app_id'])
            existing = app.delivery_manager.store.check_request_id(body['request_id'])
            if existing is not None:
                event, record = existing
                if (event['operation'] != 'RECORD_DELIVERED' or record['modality'] != 'protected'
                        or record['run_id'] != run_id or record['protected_app_id'] != app_id):
                    raise ConflictError('request_id já utilizado em entrega divergente.')
            elif get_app(manager, app_id)['run_id'] != run_id:
                raise ConflictError('Aplicativo não pertence à execução da rota.')
            result = {'delivery': app.delivery_manager.record_protected_delivery(**body)}
            result = public_result(app, result)
        else:
            if not app.trusted_smoke_checks:
                raise DeliveryHttpError(409, 'EXPORT_SMOKE_UNCONFIGURED')
            result = {'job': submit_export_job(app, run_id, body)}
    handler._send_json(200 if modality == 'protected' else 202, result)
    return True


def submit_app_job(app, app_id, action, body):
    kind = 'PROTECTED_APP_' + action.upper()
    submission = {'app_id': app_id, **body}
    replay = app.job_manager.replay_submission(kind, body['request_id'], submission)
    if replay is not None:
        return replay
    manager = require_context(app, protected=True)
    observed = app_version(get_app(manager, app_id))

    def execute(cancel):
        with app.delivery_lock:
            require_context(app, protected=True)
            if cancel.is_set():
                raise JobCancelledError('Operação cancelada antes de iniciar o runtime.')
            return public_result(app, run_app_operation(app, manager, app_id, action, observed))

    return app.job_manager.submit(kind=kind, request_id=body['request_id'],
                                  fingerprint_payload={'submission': submission, 'observed': observed}, task_fn=execute,
                                  publication_guard=lambda: delivery_publication(app))


def export_observed(app, run_id):
    run = app.core_service.show(run_id)
    summary = app.core_service.delivery_summary(run_id, trust_store=app.trust_store)
    return {'revision': run.revision, 'artifact_digest': summary.get('current_artifact_digest')}


def submit_export_job(app, run_id, body):
    submission = {'run_id': run_id, **body}
    replay = app.job_manager.replay_submission('EXPORT_DELIVERY', body['request_id'], submission)
    if replay is not None:
        return replay
    observed = export_observed(app, run_id)

    def execute(cancel):
        with app.delivery_lock:
            require_context(app, exported=True)
            if cancel.is_set():
                raise JobCancelledError('Exportação cancelada antes dos efeitos.')
            if export_observed(app, run_id) != observed:
                raise DeliveryHttpError(409, 'PROTECTED_APP_CHANGED')
            ref = hashlib.sha256(body['request_id'].encode('utf-8')).hexdigest()
            result = app.delivery_manager.export_and_verify_delivery(
                run_id, artifact_digest=body['artifact_digest'], request_id=body['request_id'],
                output_dir=app.exports_root / ref, smoke_checks=app.trusted_smoke_checks)
            result.pop('output_dir', None)
            result['bundle_ref'] = bundle_ref(app, result)
            require_context(app)
            return public_result(app, {'delivery': result})

    return app.job_manager.submit(kind='EXPORT_DELIVERY', run_id=run_id, request_id=body['request_id'],
                                  fingerprint_payload={'submission': submission, 'observed': observed}, task_fn=execute,
                                  publication_guard=lambda: delivery_publication(app))


def bundle_ref(app, record):
    if record['modality'] != 'exported':
        raise DeliveryHttpError(409, 'DELIVERY_GUIDE_UNAVAILABLE')
    events = app.delivery_manager.list_delivery_events(record['delivery_id'])
    original = [event for event in events if event['operation'] == 'RECORD_DELIVERED'
                and event['delivery_id'] == record['delivery_id'] and event['revision'] == 1]
    if len(original) != 1:
        raise DeliveryHttpError(409, 'DELIVERY_INTEGRITY_FAILED')
    request_id = require_request_id(original[0]['request_id'])
    existing = app.delivery_manager.store.check_request_id(request_id)
    if existing is None or existing[1]['run_id'] != record['run_id'] or existing[1]['modality'] != 'exported':
        raise DeliveryHttpError(409, 'DELIVERY_INTEGRITY_FAILED')
    return hashlib.sha256(request_id.encode('utf-8')).hexdigest()


MAX_GUIDE_BYTES = 1024 * 1024


def _open_absolute_dir(stack, path):
    """Percorre todos os pais com O_NOFOLLOW, sem resolve seguido de open."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = Path(path).parts
    fd = os.open(parts[0], flags)
    stack.callback(os.close, fd)
    for part in parts[1:]:
        fd = os.open(part, flags, dir_fd=fd)
        stack.callback(os.close, fd)
    return fd


def _identity(st):
    return st.st_dev, st.st_ino, st.st_uid


def _file_version(st):
    return _identity(st), st.st_size, st.st_mtime_ns, st.st_ctime_ns


def read_delivery_guide(app, record):
    if record['modality'] != 'exported':
        raise DeliveryHttpError(409, 'DELIVERY_GUIDE_UNAVAILABLE')
    require_context(app, exported=True)
    ref = bundle_ref(app, record)
    try:
        with ExitStack() as stack:
            root_fd = _open_absolute_dir(stack, app.exports_root)
            directory_fd = os.open(ref, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            stack.callback(os.close, directory_fd)
            root_stat = os.fstat(root_fd)
            directory_stat = os.fstat(directory_fd)
            if directory_stat.st_uid != os.getuid() or directory_stat.st_dev != root_stat.st_dev:
                raise DeliveryHttpError(403, 'DELIVERY_PATH_DENIED')
            guide_fd = os.open('GUIDE.md', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            stack.callback(os.close, guide_fd)
            before = os.fstat(guide_fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid()
                    or before.st_dev != directory_stat.st_dev):
                raise DeliveryHttpError(403, 'DELIVERY_PATH_DENIED')
            if before.st_size > MAX_GUIDE_BYTES:
                raise DeliveryHttpError(413, 'DELIVERY_GUIDE_TOO_LARGE')
            chunks = []
            total = 0
            while total <= MAX_GUIDE_BYTES:
                chunk = os.read(guide_fd, min(65536, MAX_GUIDE_BYTES + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                chunks.append(chunk)
            if total > MAX_GUIDE_BYTES:
                raise DeliveryHttpError(413, 'DELIVERY_GUIDE_TOO_LARGE')
            raw = b''.join(chunks)
            manifest = verify_export_bundle(bundle_fd=directory_fd)
            fields = ('bundle_sha256', 'guide_sha256', 'artifact_digest', 'stack_profile', 'stack_profile_sha256',
                      'run_id', 'target_environment', 'environment_fingerprint_sha256')
            if (any(manifest.get(key) != record[key] for key in fields)
                    or hashlib.sha256(raw).hexdigest() != record['guide_sha256']
                    or _file_version(before) != _file_version(os.fstat(guide_fd))
                    or _file_version(before) != _file_version(os.stat('GUIDE.md', dir_fd=directory_fd, follow_symlinks=False))
                    or _identity(directory_stat) != _identity(os.stat(ref, dir_fd=root_fd, follow_symlinks=False))):
                raise DeliveryHttpError(409, 'DELIVERY_INTEGRITY_FAILED')
            current_root_fd = _open_absolute_dir(stack, app.exports_root)
            if _identity(os.fstat(current_root_fd)) != _identity(root_stat):
                raise DeliveryHttpError(409, 'DELIVERY_INTEGRITY_FAILED')
            return {'delivery_id': record['delivery_id'], 'guide_sha256': record['guide_sha256'],
                    'content': raw.decode('utf-8', errors='strict'), 'trust_level': 'untrusted'}
    except FileNotFoundError as exc:
        raise DeliveryHttpError(404, 'DELIVERY_GUIDE_NOT_FOUND') from exc
    except OSError as exc:
        code = 'DELIVERY_PATH_DENIED' if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EACCES) else 'DELIVERY_INTEGRITY_FAILED'
        raise DeliveryHttpError(403 if code == 'DELIVERY_PATH_DENIED' else 409, code) from exc
    except ExportDeliveryError as exc:
        policy = any(value in exc.reason_code for value in ('SYMLINK', 'FORBIDDEN', 'UID_', 'DEV_'))
        raise DeliveryHttpError(403 if policy else 409,
                                'DELIVERY_PATH_DENIED' if policy else 'DELIVERY_INTEGRITY_FAILED') from exc
    except UnicodeError as exc:
        raise DeliveryHttpError(409, 'DELIVERY_INTEGRITY_FAILED') from exc


def reconcile_delivery(app, delivery_id, request_id):
    manager = app.delivery_manager
    record = manager.get_delivery(delivery_id)
    if record is None:
        raise DeliveryHttpError(404, 'DELIVERY_RECORD_NOT_FOUND')
    if not app.trusted_smoke_checks:
        raise DeliveryHttpError(409, 'DELIVERY_RECONCILIATION_UNCONFIGURED')
    try:
        app.trust_store.verify_artifact(record['artifact_digest'])
    except TrustStoreError:
        return manager.reconcile_delivery_staleness(delivery_id, request_id=request_id)
    summary = app.core_service.delivery_summary(record['run_id'], trust_store=app.trust_store)
    digest = summary.get('current_artifact_digest')
    if digest is None:
        raise DeliveryHttpError(409, 'DELIVERY_RECONCILIATION_UNCONFIGURED')
    try:
        _, artifact = app.trust_store.verify_artifact(digest)
    except TrustStoreError:
        # O próprio domínio registra STALE quando o artefato original perde integridade.
        return manager.reconcile_delivery_staleness(delivery_id, request_id=request_id,
                                                     current_artifact_digest=digest)
    stack_sha = compute_stack_profile_sha256(artifact['stack_profile'], modality=record['modality'])
    options = {'current_artifact_digest': digest, 'current_stack_profile_sha256': stack_sha,
               'current_smoke_spec_sha256': smoke_spec_sha256(app.trusted_smoke_checks)}
    if record['modality'] == 'protected':
        require_context(app, protected=True)
        manifest = app.runtime_manager.load_artifact_manifest()
        options['current_environment_fingerprint_sha256'] = compute_protected_environment_fingerprint_sha256(
            target_environment=record['target_environment'], image_digest=manifest.image_digest,
            preview_bridge_sha256=manifest.preview_bridge_sha256, policy_sha256=policy_v2_sha256())
    else:
        require_context(app, exported=True)
        profile = SUPPORTED_EXPORT_STACK_PROFILES.get(artifact['stack_profile'])
        if profile is None:
            raise DeliveryHttpError(409, 'DELIVERY_RECONCILIATION_UNCONFIGURED')
        env = _validate_export_environment(profile, manager.env_probe)
        options['current_environment_fingerprint_sha256'] = env['environment_fingerprint_sha256']
        options['export_bundle_dir'] = app.exports_root / bundle_ref(app, record)
    return manager.reconcile_delivery_staleness(delivery_id, request_id=request_id, **options)


@contextmanager
def delivery_publication(app):
    """Ordena publicação de jobs e marcação de encerramento sem prender o lock de execução."""
    with app.delivery_publication_lock:
        if app.delivery_stopping.is_set():
            raise DeliveryHttpError(503, 'SERVER_STOPPING')
        yield
