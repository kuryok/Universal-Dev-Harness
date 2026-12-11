"""Fronteira HTTP de dependências; SQLite v13 continua sendo a autoridade."""

from contextlib import contextmanager
import re
import threading

from ..core.domain import CoreError, require_canonical_uuid, require_sha256
from ..core.transitions import AuthorizationError, ConflictError, NotFoundError
from ..core.trust_store import TrustStoreError
from ..dependencies.dependency_policy import DependencyPolicyError, ScriptExceptionApproval
from ..dependencies.package_mediator import PackageMediator, PackageMediatorError
from ..dependencies.package_store import DependencyWorkflowError, validate_contract
from ..dependencies.provision import ProvisionError
from ..execution.runtime import RuntimeIsolationError
from .routes_discovery import validate_body_text

DEPENDENCY_JOB_KINDS = {
    'prepare': 'DEPENDENCY_PREPARE', 'build': 'DEPENDENCY_BUILD',
    'run-artifact': 'DEPENDENCY_RUN_ARTIFACT',
}
_FIELDS = {
    'contract': ('expected_revision', 'request_id', 'target_commit_sha', 'requirements_path',
                 'build_entrypoint', 'artifact_entrypoint', 'stack_profile', 'user_mode', 'developer_adapter'),
    'script-approvals': ('expected_revision', 'request_id', 'name', 'version', 'sha256', 'reason'),
    'prepare': ('expected_revision', 'request_id', 'retry_of_attempt_id'),
    'build': ('expected_revision', 'request_id'),
    'run-artifact': ('expected_revision', 'request_id', 'artifact_digest'),
    'reconcile': ('expected_revision', 'request_id', 'attempt_id', 'reconciliation_key'),
}
DEPENDENCY_ROUTE_SPECS = (
    ('/api/runs/{run_id}/dependencies', ('GET',)),
    *((f'/api/runs/{{run_id}}/dependencies/{action}', ('POST',)) for action in _FIELDS),
)
_ROUTE = re.compile(r'/api/runs/([^/]+)/dependencies(?:/([^/]+))?')
_OPERATION_FIELDS = frozenset((
    'run_id', 'run_revision', 'request_id', 'attempt_id', 'prepare_ordinal', 'phase', 'record_type',
    'commit_sha', 'decision_id', 'baseline_decision_id', 'artifact_digest', 'image_digest',
    'projection_sha256', 'verdict', 'reason_code', 'reconcile_request_id', 'evidence_ref',
    'evidence_sha256', 'created_at', 'cleanup_verified',
))
_DECISION_FIELDS = frozenset((
    'decision_id', 'run_id', 'run_revision', 'attempt_id', 'spec_generation_sha256',
    'build_contract_sha256', 'stack_profile', 'profile_policy_sha256', 'route_policy_sha256',
    'manifest_sha256', 'lockfile_sha256', 'baseline_decision_id', 'user_mode', 'requested_mode',
    'effective_mode', 'mode_elevated', 'elevation_reason_code', 'verdict', 'reason_code',
    'target_python_version', 'developer_image_digest', 'artifact_image_digest',
    'provision_image_digest', 'projection_sha256', 'evidence_ref', 'evidence_sha256',
    'created_at', 'expose_package_list', 'applied_script_exceptions', 'explanation',
))


class DependencyHttpError(CoreError):
    """Erro público sem conteúdo de upstream ou caminhos internos."""

    def __init__(self, status, reason_code, *, category='FUNCTIONAL_FAILURE', explanation=None):
        super().__init__('A operação de dependências não pôde ser concluída.')
        self.status = status
        self.reason_code = reason_code
        self.category = category
        self.explanation = explanation


def dependency_error(exc, *, private_text=()):
    """Classifica a mesma falha para HTTP e jobs, sem ecoar mensagens arbitrárias."""
    if isinstance(exc, DependencyHttpError):
        return exc
    from .jobs import JobManagerClosedError, JobQueueFullError
    status, code, category = 500, 'DEPENDENCY_OPERATION_FAILED', 'FUNCTIONAL_FAILURE'
    if isinstance(exc, (JobQueueFullError, JobManagerClosedError)):
        status = 503
        code = 'JOB_QUEUE_FULL' if isinstance(exc, JobQueueFullError) else 'JOB_MANAGER_STOPPING'
    elif isinstance(exc, NotFoundError):
        status, code = 404, 'RUN_NOT_FOUND'
    elif isinstance(exc, AuthorizationError):
        status, code, category = 403, 'AUTHORIZATION_DENIED', 'POLICY_VIOLATION'
    elif isinstance(exc, ConflictError):
        status, code = 409, 'STATE_CONFLICT'
    elif isinstance(exc, (DependencyWorkflowError, DependencyPolicyError, ProvisionError, PackageMediatorError)):
        code = getattr(exc, 'reason_code', getattr(exc, 'reason', 'DEPENDENCY_OPERATION_FAILED'))
        if not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{0,95}', code) is None:
            code = 'DEPENDENCY_OPERATION_FAILED'
        if code.startswith('INVALID_') or code in ('UNKNOWN_STACK_PROFILE', 'DEPENDENCY_TIMEOUT_INVALID'):
            status = 400
        elif code == 'DEPENDENCY_OPERATION_NOT_FOUND':
            status = 404
        elif isinstance(exc, DependencyPolicyError):
            status, category = 403, 'POLICY_VIOLATION'
        elif isinstance(exc, PackageMediatorError):
            status = exc.status if exc.status in (400, 401, 403, 405, 413, 429, 502, 503, 504) else 502
            category = 'POLICY_VIOLATION' if status == 403 else category
        else:
            status = 409
    elif isinstance(exc, TrustStoreError):
        status, code, category = 409, 'DEPENDENCY_INTEGRITY_FAILED', 'POLICY_VIOLATION'
    elif isinstance(exc, RuntimeIsolationError):
        status, code = 409, 'DEPENDENCY_RUNTIME_UNAVAILABLE'
    elif isinstance(exc, CoreError):
        status, code = 400, 'DEPENDENCY_INVALID_INPUT'
    if any(secret and secret in code for secret in private_text):
        code = 'DEPENDENCY_OPERATION_FAILED'
    explanation = None
    if isinstance(exc, ProvisionError) and exc.explanation is not None:
        candidate = dict(exc.explanation)
        try:
            validate_body_text(candidate, private_text=private_text)
        except CoreError:
            pass
        else:
            if candidate.get('reason_code') == code and candidate.get('allows_bypass') is False:
                explanation = candidate
                category = candidate['category']
    return DependencyHttpError(status, code, category=category, explanation=explanation)


def add_dependency_flags(parser):
    parser.add_argument('--enable-dependency-packages', action='store_true',
                        help='habilitar preparação mediada de dependências externas')


def configure_dependencies(app, enabled, mediator):
    if type(enabled) is not bool:
        raise CoreError('enable_dependency_packages deve ser booleano.')
    if mediator is not None:
        if not enabled or not isinstance(mediator, PackageMediator):
            raise CoreError('O mediador de pacotes exige habilitação explícita e tipo válido.')
        if mediator.trust_store.root.resolve() != app.trust_store.root.resolve():
            raise CoreError('O mediador deve usar a TrustStore do servidor.')
    app.enable_dependency_packages = enabled
    app.package_mediator = mediator if mediator is not None else (PackageMediator(app.trust_store) if enabled else None)
    app.dependency_condition = threading.Condition()
    app.dependency_stopping = False
    app.dependency_active = 0


@contextmanager
def dependency_operation(app, cancel=None):
    from .jobs import JobCancelledError
    with app.dependency_condition:
        if cancel is not None and cancel.is_set():
            raise JobCancelledError()
        if app.dependency_stopping:
            raise DependencyHttpError(503, 'SERVER_STOPPING')
        app.dependency_active += 1
    try:
        yield
    finally:
        with app.dependency_condition:
            app.dependency_active -= 1
            app.dependency_condition.notify_all()


def stop_dependencies(app, *, wait=False):
    with app.dependency_condition:
        app.dependency_stopping = True
        if wait:
            app.dependency_condition.wait_for(lambda: app.dependency_active == 0)


def _text_guard(app, value, *, output=False):
    try:
        validate_body_text(value, private_text=app.planning_private_text)
    except CoreError:
        raise DependencyHttpError(409 if output else 400,
                                  'DEPENDENCY_RESPONSE_REDACTED' if output else 'DEPENDENCY_PRIVATE_TEXT') from None


def _public(app, value):
    _text_guard(app, value, output=True)
    return value


def _operation(value):
    if value is None:
        return None
    result = {key: item for key, item in value.items() if key in _OPERATION_FIELDS}
    code = result.get('reason_code')
    if code is not None and (not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{0,95}', code) is None):
        result['reason_code'] = 'DEPENDENCY_OPERATION_FAILED'
    return result


def _decision(value, mode):
    if value is None:
        return None
    result = {key: item for key, item in value.items() if key in _DECISION_FIELDS}
    result['expose_package_list'] = mode == 'advanced'
    if mode == 'advanced' and 'packages' in value:
        result['packages'] = value['packages']
    return result


def _mode(view):
    return view['contract']['build_contract']['user_mode'] if view['contract'] else 'beginner'


def _view(view):
    result = {key: view[key] for key in ('run_id', 'run_revision', 'opted_in', 'contract', 'script_approvals')}
    if 'expose_package_list' in view:
        result['expose_package_list'] = _mode(view) == 'advanced'
    result['decisions'] = [_decision(item, _mode(view)) for item in view['decisions']]
    result['operations'] = [_operation(item) for item in view['operations']]
    result['pending_operation'] = _operation(view['pending_operation'])
    return result


def _context(app, action):
    if action in ('contract', 'prepare', 'build'):
        for value, code in ((app.workspace_dir, 'WORKSPACE_UNCONFIGURED'), (app.git_dir, 'GIT_DIR_UNCONFIGURED')):
            if value is None:
                raise DependencyHttpError(409, code)
        try:
            app.validate_plan_paths()
        except CoreError:
            raise DependencyHttpError(409, 'DEPENDENCY_CONTEXT_INVALID') from None
    if action == 'prepare' and (not app.enable_dependency_packages or app.package_mediator is None):
        raise DependencyHttpError(409, 'DEPENDENCY_MEDIATOR_UNCONFIGURED')


def _body(handler, action):
    body = handler._read_json_body(max_depth=64)
    if body is None:
        return None
    _text_guard(handler.app, body)
    fields = set(_FIELDS[action])
    required = fields - ({'retry_of_attempt_id'} if action == 'prepare' else set())
    if not required <= body.keys() <= fields:
        raise DependencyHttpError(400, 'DEPENDENCY_INVALID_INPUT')
    if type(body['expected_revision']) is not int or not 0 <= body['expected_revision'] <= (1 << 63) - 1:
        raise DependencyHttpError(400, 'INVALID_EXPECTED_REVISION')
    for key, value in body.items():
        if key == 'expected_revision' or (key == 'retry_of_attempt_id' and value is None):
            continue
        if type(value) is not str:
            raise DependencyHttpError(400, 'DEPENDENCY_INVALID_INPUT')
    for key in ('request_id', 'reconciliation_key'):
        if key in body and (not 1 <= len(body[key]) <= 128 or body[key].strip() != body[key]):
            raise DependencyHttpError(400, 'DEPENDENCY_INVALID_INPUT')
    for key in ('attempt_id', 'retry_of_attempt_id'):
        if body.get(key) is not None:
            require_canonical_uuid(body[key], key)
    for key in ('sha256', 'artifact_digest'):
        if key in body:
            require_sha256(body[key], key)
    if action == 'contract':
        validate_contract({key: value for key, value in body.items() if key not in ('expected_revision', 'request_id')})
    if action == 'script-approvals':
        ScriptExceptionApproval(**{key: body[key] for key in ('name', 'version', 'sha256', 'reason')},
                                source='advanced_user_decision', actor_route='OPERATOR_LOCAL',
                                approved_at='2026-01-01T00:00:00Z')
    return body


def _submit(app, run_id, action, body):
    kind = DEPENDENCY_JOB_KINDS[action]
    if action == 'prepare':
        body = {**body, 'retry_of_attempt_id': body.get('retry_of_attempt_id')}
    submission = {'run_id': run_id, **body}
    replay = app.job_manager.replay_submission(kind, body['request_id'], submission)
    if replay is not None:
        return replay
    app.core_service.show(run_id)
    _context(app, action)

    def task(cancel):
        _context(app, action)
        with dependency_operation(app, cancel):
            options = {**body, 'trust_store': app.trust_store, 'runtime': app.runtime_manager}
            if action in ('prepare', 'build'):
                options.update(git_dir=app.git_dir, workspace=app.workspace_dir)
            if action == 'prepare':
                options['mediator'] = app.package_mediator
                method = app.core_service.prepare_run_dependencies
            elif action == 'build':
                options['timeout'] = 120
                method = app.core_service.build_with_run_dependencies
            else:
                options['timeout'] = 60
                method = app.core_service.run_artifact_with_dependencies
            try:
                result = method(run_id, **options)
            except Exception as exc:
                raise dependency_error(exc, private_text=app.planning_private_text) from None
            public = {'replayed': result['replayed'], 'operation': _operation(result['operation'])}
            if action == 'prepare':
                mode = _mode(app.core_service.get_run_dependencies(run_id))
                public['decision'] = _decision(result['decision'], mode)
            return _public(app, public)

    return app.job_manager.submit(kind=kind, run_id=run_id, request_id=body['request_id'],
                                  fingerprint_payload={'submission': submission}, task_fn=task)


def route_dependencies_api(handler, route, query):
    match = _ROUTE.fullmatch(route)
    if match is None or (match[2] is not None and match[2] not in _FIELDS):
        return False
    from .server import _parse_strict_query
    app, action = handler.app, match[2]
    if handler.command != ('GET' if action is None else 'POST'):
        handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método não permitido nesta rota.')
        return True
    _parse_strict_query(query, frozenset())
    try:
        run_id = require_canonical_uuid(match[1], 'run_id')
        if action is None:
            with dependency_operation(app):
                result = {'dependencies': _view(app.core_service.get_run_dependencies(run_id, trust_store=app.trust_store))}
        else:
            body = _body(handler, action)
            if body is None:
                return True
            with dependency_operation(app):
                if action in DEPENDENCY_JOB_KINDS:
                    result = {'job': _submit(app, run_id, action, body)}
                else:
                    app.core_service.show(run_id)
                    _context(app, action)
                    if action == 'contract':
                        value = app.core_service.register_dependency_build_contract(
                            run_id, **body, git_dir=app.git_dir, workspace=app.workspace_dir, actor_route='OPERATOR_LOCAL')
                        result = {'contract': value}
                    elif action == 'script-approvals':
                        result = {'approval': app.core_service.record_dependency_script_approval(
                            run_id, **body, actor_route='OPERATOR_LOCAL')}
                    else:
                        result = app.core_service.reconcile_run_dependency_operation(
                            run_id, **body, trust_store=app.trust_store, runtime=app.runtime_manager,
                            actor_route='OPERATOR_LOCAL')
                        result = {'replayed': result['replayed'], 'operation': _operation(result['operation'])}
        handler._send_json(202 if action in DEPENDENCY_JOB_KINDS else 200, _public(app, result))
    except Exception as exc:
        error = dependency_error(exc, private_text=app.planning_private_text)
        if error.explanation is not None:
            handler._send_json(error.status, {'error': str(error), 'reason_code': error.reason_code,
                                               'explanation': error.explanation})
        else:
            handler._send_ui_error(error.status, error.reason_code, str(error), category=error.category)
    return True
