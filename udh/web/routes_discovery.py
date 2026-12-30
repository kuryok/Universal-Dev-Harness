"""Rotas de descoberta guiada e diagnóstico de snapshots OpenSpec."""

from dataclasses import asdict, replace
import os
from pathlib import Path
import re
import stat

from ..core.domain import CoreError, require_canonical_uuid, require_sha256, require_text
from ..discovery.discovery_flow import (
    DiscoveryConfig,
    VALID_DISCOVERY_BACKENDS,
    VALID_DISCOVERY_STATUSES,
)
from ..discovery.spec_handoff import SnapshotError, diagnose_spec_snapshot, spec_snapshot_identity
from ..execution.gateway import OPENCODE_ZEN_PUBLIC_TOKEN, PAID_BACKENDS
from ..execution.providers import _validate_model_id
from ..knowledge import skill_catalog
from .jobs import JobCancelledError, MAX_INT64, _validate_request_id
from .routes_core import ServerContextUnconfiguredError

DISCOVERY_JOB_KINDS = {
    'discover': 'DISCOVERY_ROUND',
    'draft': 'DISCOVERY_DRAFT',
    'handoff': 'DISCOVERY_HANDOFF',
}
DISCOVERY_ROUTE_SPECS = (
    ('/api/discovery/sessions', ('GET', 'POST')),
    ('/api/discovery/sessions/{session_id}', ('GET',)),
    *((f'/api/discovery/sessions/{{session_id}}/{action}', ('POST',))
      for action in (
          'discover', 'answers', 'confirm', 'draft', 'approve', 'handoff',
          'change-requests', 'change-requests/withdraw', 'change-requests/revise',
      )),
    ('/api/specs/validate', ('POST',)),
)
_SESSION_ROOT = '/api/discovery/sessions'
_SESSION_ROUTE = re.compile(
    r'^/api/discovery/sessions/([0-9a-f-]{36})'
    r'(?:/(discover|answers|confirm|draft|approve|handoff|change-requests/withdraw|change-requests/revise|change-requests))?$'
)
_SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')


def add_discovery_flags(parser):
    parser.add_argument('--openspec-cli', help='caminho confiável do executável OpenSpec')
    parser.add_argument('--node-dir', help='diretório confiável do executável Node')
    parser.add_argument('--discovery-backend', choices=VALID_DISCOVERY_BACKENDS)
    parser.add_argument('--discovery-model', help='modelo de descoberta')
    parser.add_argument('--discovery-port', type=int, help='porta do serviço local de descoberta')
    parser.add_argument('--discovery-skill', help='caminho confiável da skill de descoberta')
    parser.add_argument('--discovery-timeout', type=int, help='limite de segundos da descoberta')


def _cli_path(raw):
    if type(raw) is not str or not raw.strip() or '\x00' in raw:
        raise CoreError('Caminho de descoberta inválido.')
    return Path(os.path.abspath(os.path.expanduser(raw)))


def build_cli_discovery_config(args, trust_store, provider_store):
    cli = _cli_path(args.openspec_cli) if args.openspec_cli is not None else None
    node = _cli_path(args.node_dir) if args.node_dir is not None else None
    backend = args.discovery_backend
    if backend is None:
        if any(value is not None for value in (
                args.discovery_model, args.discovery_port, args.discovery_skill, args.discovery_timeout)):
            raise CoreError('As opções de descoberta exigem --discovery-backend.')
        return {'openspec_cli_path': cli, 'openspec_node_dir': node}
    if cli is None:
        raise CoreError('O backend de descoberta exige --openspec-cli e --discovery-model.')
    if backend != 'local_discovery' and args.discovery_port is not None:
        raise CoreError('--discovery-port só é aceito com local_discovery.')

    allow_paid_llm = bool(getattr(args, 'allow_paid_llm', False))
    is_paid = backend in PAID_BACKENDS
    if is_paid:
        if not allow_paid_llm:
            raise CoreError(f'O backend pago {backend} na descoberta exige --allow-paid-llm.')
        if provider_store is None:
            raise CoreError(f'O backend pago {backend} exige cofre de credenciais configurado.')
        paid_status = provider_store.get_provider(backend)
        if not paid_status.get('enabled') or paid_status.get('allow_paid_usage') is not True:
            raise CoreError(
                f'O backend pago {backend} exige enabled=true e allow_paid_usage=true no cofre de credenciais.'
            )
    elif backend == 'openrouter_free' and provider_store is None:
        raise CoreError('O backend openrouter_free exige cofre de credenciais configurado.')

    model = args.discovery_model
    model_resolver = None
    if model is not None:
        model = _validate_model_id(backend, model, field='--discovery-model')
    elif backend in ('openrouter_free', 'opencode_zen_free', *PAID_BACKENDS):
        if provider_store is None:
            raise CoreError('O backend de descoberta exige --openspec-cli e --discovery-model.')
        provider_status = provider_store.get_provider(backend)
        raw_default = provider_status.get('default_model') if provider_status.get('enabled') else None
        if raw_default:
            model = _validate_model_id(backend, raw_default, field='default_model')

            def _resolve_dynamic_model(pid=backend):
                cur = provider_store.get_provider(pid)
                if not cur.get('enabled'):
                    raise CoreError(f'Provedor {pid} desabilitado no cofre.')
                if pid in PAID_BACKENDS and cur.get('allow_paid_usage') is not True:
                    raise CoreError(f'Uso pago de {pid} não autorizado no cofre.')
                cur_model = cur.get('default_model')
                if not cur_model:
                    raise CoreError(f'default_model do cofre {pid} ausente.')
                return _validate_model_id(pid, cur_model, field='default_model')

            model_resolver = _resolve_dynamic_model
    if not model:
        raise CoreError('O backend de descoberta exige --openspec-cli e --discovery-model.')

    skill = (_cli_path(args.discovery_skill) if args.discovery_skill is not None else
             skill_catalog._catalog_path(skill_catalog._select_entry('grill-with-docs-udh', phase='DISCOVER')))
    options = dict(skill_path=skill, model=model, trust_store=trust_store,
                   cli_path=cli, node_dir=node if node is not None else cli.parent)
    timeout = args.discovery_timeout
    if backend == 'local_discovery':
        config = DiscoveryConfig(**options, port=11434 if args.discovery_port is None else args.discovery_port,
                                 timeout_seconds=30 if timeout is None else timeout)
    elif backend == 'openrouter_free':
        config = DiscoveryConfig.for_openrouter_free(
            **options,
            secret_resolver=provider_store.secret_resolver('openrouter_free'),
            timeout_seconds=60 if timeout is None else timeout,
            model_resolver=model_resolver,
        )
    elif backend == 'opencode_zen_free':
        def resolve_zen():
            if provider_store.get_provider('opencode_zen_free')['availability'] == 'NOT_CONFIGURED':
                return OPENCODE_ZEN_PUBLIC_TOKEN
            return provider_store.secret_resolver('opencode_zen_free')()

        config = DiscoveryConfig.for_opencode_zen_free(
            **options,
            secret_resolver=resolve_zen,
            timeout_seconds=60 if timeout is None else timeout,
            model_resolver=model_resolver,
        )
    else:
        budget = provider_store.runtime_budget(backend)
        if budget is None:
            raise CoreError(f'Orçamento do provedor pago {backend} indisponível no cofre.')
        config = DiscoveryConfig.for_paid_provider(
            backend=backend,
            **options,
            secret_resolver=provider_store.secret_resolver(backend),
            allow_paid_inference=True,
            timeout_seconds=60 if timeout is None else timeout,
            max_output_tokens=budget['max_output_tokens'],
            max_total_tokens=budget['max_total_tokens_per_run'],
            max_cost_usd=budget['max_cost_usd_per_run'],
            model_resolver=model_resolver,
            budget_resolver=lambda pid=backend: provider_store.runtime_budget(pid),
        )
    return {'openspec_cli_path': cli, 'openspec_node_dir': options['node_dir'], 'discovery_config': config}


def _absolute_path(raw):
    if not isinstance(raw, (str, Path)):
        raise CoreError('Caminho confiável de descoberta inválido.')
    text = str(raw)
    path = Path(text)
    if ('\x00' in text or not path.is_absolute()
            or any(part in ('.', '..') for part in re.split(r'[/\\]', text))):
        raise CoreError('Informe caminho absoluto de descoberta sem segmentos ponto ou byte NUL.')
    return path


def _stat_without_links(path):
    for prefix in (*reversed(path.parents), path):
        try:
            info = prefix.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode):
            raise CoreError('Link simbólico proibido no caminho confiável de descoberta.')
    return info


def _cli_target(link):
    destination = Path(os.readlink(link))
    current = Path(destination.anchor) if destination.is_absolute() else link.parent
    for part in destination.parts[1:] if destination.is_absolute() else destination.parts:
        if part == '..':
            current = current.parent
        else:
            current = current / part
            _stat_without_links(current)
    return current


def configure_discovery_paths(cli, node, *, protected, check_disjoint):
    """Resolve o atalho final do npm e vincula a execução a caminhos verificados."""
    if cli is None:
        if node is not None:
            raise CoreError('openspec_node_dir exige openspec_cli_path configurado.')
        return None, None, None
    lexical_cli = _absolute_path(cli)
    node_dir = lexical_cli.parent if node is None else _absolute_path(node)
    if ':' in str(node_dir):
        raise CoreError('O diretório de Node não pode conter dois pontos.')
    try:
        for root in protected:
            if lexical_cli.is_relative_to(root) or root.is_relative_to(lexical_cli):
                raise CoreError('O atalho da CLI OpenSpec deve ser disjunto das raízes protegidas.')
        _stat_without_links(lexical_cli.parent)
        try:
            cli_info = lexical_cli.lstat()
        except FileNotFoundError:
            cli_info = None
        target = (_cli_target(lexical_cli)
                  if cli_info is not None and stat.S_ISLNK(cli_info.st_mode) else lexical_cli)
        target_info = _stat_without_links(target)
        if target_info is not None and not stat.S_ISREG(target_info.st_mode):
            raise CoreError('O alvo da CLI OpenSpec deve ser um arquivo regular.')
        node_info = _stat_without_links(node_dir)
        if node_info is not None and not stat.S_ISDIR(node_info.st_mode):
            raise CoreError('O caminho de Node deve ser um diretório.')
        check_disjoint(target, 'CLI OpenSpec')
        check_disjoint(node_dir, 'Diretório de Node')
    except (OSError, RuntimeError):
        raise CoreError('Não foi possível verificar os caminhos da CLI OpenSpec.') from None

    def guard():
        try:
            target_info = _stat_without_links(target)
            node_info = _stat_without_links(node_dir)
            check_disjoint(target, 'CLI OpenSpec')
            check_disjoint(node_dir, 'Diretório de Node')
            return ((target_info is None or stat.S_ISREG(target_info.st_mode))
                    and (node_info is None or stat.S_ISDIR(node_info.st_mode)))
        except (CoreError, OSError, RuntimeError):
            return False

    return target, node_dir, guard


def configure_discovery_flow(app, config, *, protected, check_disjoint):
    if config is None:
        return None, None
    if not isinstance(config, DiscoveryConfig) or config.trust_store.root.resolve() != app.trust_store.root.resolve():
        raise CoreError('A descoberta deve usar a TrustStore do servidor.')
    skill_path = _absolute_path(config.skill_path)
    try:
        _stat_without_links(skill_path)
        check_disjoint(skill_path, 'Skill de descoberta')
    except (OSError, RuntimeError):
        raise CoreError('Não foi possível verificar a skill de descoberta.') from None
    cli, node, guard = configure_discovery_paths(config.cli_path, config.node_dir, protected=protected,
                                                check_disjoint=check_disjoint)
    def validate_public(session):
        validate_body_text(session, private_text=app.discovery_private_text)

    config = replace(config, skill_path=skill_path, cli_path=cli, node_dir=node,
                     before_cli=guard, validate_public=validate_public)
    return config, app.core_service.discovery_flow(config)


def validate_body_text(value, *, snapshot=False, private_text=()):
    """Valida chaves e valores antes de montar erros, persistir ou enfileirar."""
    pending = [(value, False)]
    while pending:
        current, in_artifacts = pending.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                pending.append((key, in_artifacts))
                pending.append((child, in_artifacts or (snapshot and current is value and key == 'artifacts')))
        elif isinstance(current, list):
            pending.extend((item, in_artifacts) for item in current)
        elif isinstance(current, str):
            try:
                current.encode('utf-8')
            except UnicodeEncodeError:
                if in_artifacts:
                    raise SnapshotError('Os artefatos OpenSpec devem ser UTF-8.') from None
                raise CoreError('Os campos de descoberta devem ser UTF-8.') from None
            if any(secret in current for secret in private_text):
                raise CoreError('A operação contém informações internas do servidor.')


def _require_flow(app):
    if app.discovery_flow is None:
        raise ServerContextUnconfiguredError('Configure a descoberta no servidor.',
                                             reason_code='DISCOVERY_UNCONFIGURED')
    return app.discovery_flow


def _strict_revision(value):
    if type(value) is not int or not 0 <= value <= MAX_INT64:
        raise CoreError('A revisão esperada deve ser um inteiro não negativo.')
    return value


def submit_discovery_job(app, *, kind, session_id, expected_revision, request_id):
    flow = _require_flow(app)
    sid = require_canonical_uuid(session_id, 'ID da sessão de descoberta')
    revision = _strict_revision(expected_revision)
    request_id = _validate_request_id(request_id)
    validate_body_text(request_id, private_text=app.discovery_private_text)

    def task(cancel_event):
        if cancel_event.is_set():
            raise JobCancelledError('Job de descoberta cancelado antes da execução.')
        if kind == 'DISCOVERY_ROUND':
            session = flow.discover(sid, revision)
        elif kind == 'DISCOVERY_DRAFT':
            session = flow.draft(sid, revision)
        else:
            session = flow.handoff(sid, revision, request_id)
        return {'session': session}

    return app.job_manager.submit(kind=kind, request_id=request_id,
                                  fingerprint_payload={'session_id': sid, 'expected_revision': revision},
                                  task_fn=task)


def submit_draft_revision_job(app, *, session_id, expected_revision, snapshot_sha256, change_request_id, request_id):
    flow = _require_flow(app)
    sid = require_canonical_uuid(session_id, 'ID da sessão de descoberta')
    revision = _strict_revision(expected_revision)
    digest = require_sha256(snapshot_sha256, 'Digest do snapshot')
    cr_id = require_canonical_uuid(change_request_id, 'ID do pedido de alteração')
    req_id = _validate_request_id(request_id)
    validate_body_text(req_id, private_text=app.discovery_private_text)

    def task(cancel_event):
        if cancel_event.is_set():
            raise JobCancelledError('Job de revisão de rascunho cancelado antes da execução.')
        session = flow.revise_draft(sid, revision, digest, cr_id)
        return {'session': session}

    return app.job_manager.submit(
        kind='DISCOVERY_DRAFT_REVISION',
        request_id=req_id,
        fingerprint_payload={
            'session_id': sid,
            'expected_revision': revision,
            'snapshot_sha256': digest,
            'change_request_id': cr_id,
        },
        task_fn=task,
    )


def _closed_body(handler, required, optional=(), *, snapshot=False):
    body = handler._read_json_body(max_depth=128)
    if body is None:
        return None
    validate_body_text(body, snapshot=snapshot, private_text=handler.app.discovery_private_text)
    if not set(required) <= body.keys() <= set(required) | set(optional):
        raise CoreError('Campos obrigatórios ausentes ou campos desconhecidos no corpo.')
    return body


def _markdown_bytes(value):
    if not isinstance(value, str):
        raise SnapshotError('Artefato OpenSpec deve conter Markdown.')
    return value.encode('utf-8')


def _submit_spec_validation(handler):
    app = handler.app
    body = _closed_body(handler, ('request_id', 'change_id', 'revision', 'artifacts', 'expected_snapshot_sha256'),
                        snapshot=True)
    if body is None:
        return
    if app.openspec_cli_path is None:
        raise ServerContextUnconfiguredError('Configure a CLI OpenSpec no servidor.',
                                             reason_code='OPENSPEC_CLI_UNCONFIGURED')
    request_id = _validate_request_id(body['request_id'])
    expected = require_sha256(body['expected_snapshot_sha256'], 'Digest esperado do snapshot')
    documents = body['artifacts']
    if not isinstance(documents, dict) or not isinstance(documents.get('specs'), dict):
        raise SnapshotError('Informe os documentos e o mapa de capacidades.')
    artifacts = {name: _markdown_bytes(markdown) for name, markdown in documents.items() if name != 'specs'}
    artifacts['specs'] = {name: _markdown_bytes(markdown) for name, markdown in documents['specs'].items()}
    change_id, revision, digest = spec_snapshot_identity(body['change_id'], body['revision'], artifacts)

    def task(cancel_event):
        if cancel_event.is_set():
            raise JobCancelledError('Validação cancelada antes da execução.')
        result = diagnose_spec_snapshot(change_id, revision, artifacts, expected_snapshot_sha256=expected,
                                        cli_path=app.openspec_cli_path, node_dir=app.openspec_node_dir,
                                        before_cli=app.openspec_guard)
        return {**asdict(result), 'valid': result.code == 'VALIDATED'}

    handler._send_job_accepted(app.job_manager.submit(
        kind='SPEC_VALIDATE', request_id=request_id, task_fn=task,
        fingerprint_payload={'change_id': change_id, 'revision': revision,
                             'snapshot_sha256': digest, 'expected_snapshot_sha256': expected},
    ))


def route_discovery_api(handler, route, query):
    match = _SESSION_ROUTE.fullmatch(route)
    if route not in (_SESSION_ROOT, '/api/specs/validate') and not match:
        return False
    action = match[2] if match else None
    methods = ('GET', 'POST') if route == _SESSION_ROOT else ('POST',) if action or not match else ('GET',)
    if handler.command not in methods:
        handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método não permitido nesta rota de descoberta.')
        return True
    if route == _SESSION_ROOT and handler.command == 'GET':
        params = handler._parse_query(query, frozenset({'change_id', 'status', 'limit', 'offset'}))
        change_id, status = params.get('change_id'), params.get('status')
        if change_id is not None and (len(change_id) > 64 or not _SLUG.fullmatch(change_id)):
            handler._invalid_query('ID de change inválido.')
        if status is not None and status not in VALID_DISCOVERY_STATUSES:
            handler._invalid_query('Status de descoberta inválido.')
        limit = handler._parse_bounded_query_int(params.get('limit', '50'), 'limit', max_digits=3, low=1, high=200)
        offset = handler._parse_bounded_query_int(params.get('offset', '0'), 'offset',
                                                  max_digits=19, low=0, high=MAX_INT64)
        handler._send_json(200, _require_flow(handler.app).list_sessions(
            change_id=change_id, status=status, limit=limit, offset=offset))
        return True
    handler._parse_query(query, frozenset())
    if route == '/api/specs/validate':
        _submit_spec_validation(handler)
    elif route == _SESSION_ROOT:
        body = _closed_body(handler, ('change_id', 'idea'), ('context',))
        if body is not None:
            session = _require_flow(handler.app).create(body['change_id'], body['idea'], context=body.get('context', ''))
            handler._send_json(201, {'session': session}, reason='Created')
    else:
        sid = require_canonical_uuid(match[1], 'ID da sessão de descoberta')
        _route_session(handler, sid, action)
    return True


def _route_session(handler, sid, action):
    app = handler.app
    if action is None:
        session = _require_flow(app).show(sid)
        handler._send_json(200, {'session': session})
        return
    if action in DISCOVERY_JOB_KINDS:
        body = _closed_body(handler, ('expected_revision', 'request_id'))
        if body is not None:
            handler._send_job_accepted(submit_discovery_job(
                app, kind=DISCOVERY_JOB_KINDS[action], session_id=sid, **body))
        return
    if action == 'change-requests/revise':
        body = _closed_body(handler, ('expected_revision', 'request_id', 'snapshot_sha256', 'change_request_id'))
        if body is not None:
            handler._send_job_accepted(submit_draft_revision_job(app, session_id=sid, **body))
        return
    fields = {
        'answers': ('gap_id', 'answer'),
        'confirm': ('gap_id', 'answer_sha256'),
        'approve': ('snapshot_sha256', 'approval_ref'),
        'change-requests': ('request_id', 'snapshot_sha256', 'reason'),
        'change-requests/withdraw': ('request_id', 'snapshot_sha256', 'change_request_id'),
    }
    body = _closed_body(handler, ('expected_revision', *fields[action]))
    if body is None:
        return
    flow = _require_flow(app)
    revision = _strict_revision(body['expected_revision'])
    if action == 'approve':
        digest = require_sha256(body['snapshot_sha256'], 'Digest do snapshot')
        ref = require_text(body['approval_ref'], 'Referência de aprovação humana')
        session = flow.approve(sid, revision, digest, ref)
    elif action == 'change-requests':
        request_id = _validate_request_id(body['request_id'])
        digest = require_sha256(body['snapshot_sha256'], 'Digest do snapshot')
        session = flow.create_change_request(sid, revision, digest, body['reason'], request_id)
    elif action == 'change-requests/withdraw':
        request_id = _validate_request_id(body['request_id'])
        digest = require_sha256(body['snapshot_sha256'], 'Digest do snapshot')
        change_request_id = require_canonical_uuid(body['change_request_id'], 'ID do pedido de alteração')
        session = flow.withdraw_change_request(sid, revision, digest, change_request_id, request_id)
    else:
        gap_id = body['gap_id']
        if type(gap_id) is not str or not 1 <= len(gap_id) <= 64:
            raise CoreError('ID de lacuna inválido.')
        if action == 'answers':
            if type(body['answer']) is not str:
                raise CoreError('A resposta deve ser textual.')
            session = flow.answer(sid, revision, gap_id, body['answer'])
        else:
            digest = require_sha256(body['answer_sha256'], 'Digest da resposta')
            session = flow.confirm(sid, revision, gap_id, digest)
    handler._send_json(200, {'session': session})
