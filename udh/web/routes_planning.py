"""Exposição local de planos, orquestração e aceite de runs gerenciados."""

import re

from ..core.domain import CoreError, require_canonical_uuid, require_sha256, require_text
from ..core.trust_store import AT_VERSION_RE, TrustStoreError
from ..execution.gateway import DEFAULT_STUB_MODEL, GatewayConfig, PAID_BACKENDS
from ..execution.handoff import HandoffError
from ..execution.providers import _validate_model_id
from ..knowledge.reference_context import ReferenceContextError
from ..planning.plan_orchestrator import PlanOrchestrationError, PlanOrchestrator
from ..planning.ticket_plan import TicketPlanError
from .jobs import JobCancelledError, _validate_request_id, handoff_error_details
from .routes_core import ServerContextUnconfiguredError
from .routes_discovery import _require_flow, validate_body_text
from .routes_knowledge import _parse_doc_query, _require_docs_root

PLANNING_ROUTE_SPECS = (
    ('/api/plans', ('GET',)),
    ('/api/plans/approve-input', ('GET', 'POST')),
    ('/api/plans/{change_id}', ('GET',)),
    ('/api/plans/{change_id}/head', ('GET',)),
    ('/api/plans/{change_id}/snapshot', ('GET',)),
    ('/api/plans/{change_id}/materialize', ('POST',)),
    ('/api/plans/{change_id}/reconcile', ('POST',)),
    ('/api/plans/{change_id}/tickets/{ticket_id}/runs', ('POST',)),
    ('/api/plans/{change_id}/run-next', ('POST',)),
    ('/api/plans/{change_id}/integration-run', ('GET',)),
    ('/api/plans/{change_id}/git', ('GET',)),
    ('/api/plans/{change_id}/git/promote', ('POST',)),
    ('/api/plans/{change_id}/git/abandon', ('POST',)),
    ('/api/runs/{run_id}/contract', ('GET', 'POST')),
    ('/api/runs/{run_id}/handoff-context', ('GET',)),
    ('/api/runs/{run_id}/attempts', ('GET',)),
    ('/api/runs/{run_id}/review-context', ('POST',)),
    ('/api/runs/{run_id}/reviews', ('POST',)),
    ('/api/runs/{run_id}/accept', ('POST',)),
)

_IDENTIFIER = r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}'
_PLAN = re.compile(
    rf'/api/plans/({_IDENTIFIER})(?:/(head|snapshot|materialize|reconcile|run-next|integration-run))?'
)
_PLAN_GIT = re.compile(rf'/api/plans/({_IDENTIFIER})/git(?:/(promote|abandon))?')
_TICKET_RUNS = re.compile(rf'/api/plans/({_IDENTIFIER})/tickets/({_IDENTIFIER})/runs')
_RUN = re.compile(r'/api/runs/([0-9a-f-]{36})/(contract|handoff-context|attempts|review-context|reviews|accept)')
_MAX_REVISION = (1 << 63) - 1
_REF = ('spec_version', 'spec_sha256')
_GENERATION = (*_REF, 'approval_revision', 'plan_sha256')
_PLAN_GET = {None, 'head', 'snapshot', 'integration-run'}
_RUN_GET = {'contract', 'handoff-context', 'attempts'}
_RUN_POST = {
    'contract': ('expected_revision', 'contract'),
    'reviews': ('expected_revision', 'request_id', 'at_evidence_id', 'independent_context',
                'review_context_ref', 'confirmation_ref', 'findings'),
    'accept': ('expected_revision', 'request_id', 'at_evidence_id', 'review_evidence_id'),
    'review-context': (),
}


class PlanningHttpError(CoreError):
    """Falha de rota com status e código públicos definidos."""

    def __init__(self, status, reason_code, message):
        super().__init__(message)
        self.status = status
        self.reason_code = reason_code


_OPENROUTER_FREE_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}')
_REMOTE_PLAN_BACKENDS = ('openrouter_free', *PAID_BACKENDS)
_OPENROUTER_FREE_DEFAULT_MAX_CALLS = 32
_MAX_PLAN_GATEWAY_CALLS = 64


def add_planning_flags(parser):
    parser.add_argument('--git-dir', help='diretório Git externo do workspace')
    parser.add_argument(
        '--managed-local-git',
        action='store_true',
        help='ativar isolamento em branch local gerenciada pelo Core (opt-in)',
    )
    parser.add_argument(
        '--plan-gateway-backend',
        choices=('stub', *_REMOTE_PLAN_BACKENDS),
        help='Gateway de execução do plano (stub offline, openrouter_free ou provedor pago autorizado)',
    )
    parser.add_argument(
        '--plan-gateway-model',
        help='modelo para --plan-gateway-backend remoto (:free para openrouter_free)',
    )
    parser.add_argument(
        '--plan-gateway-max-calls',
        type=int,
        default=None,
        help='limite de chamadas por tentativa do plano (1..64, apenas openrouter_free ou stub)',
    )
    parser.add_argument('--integrated-at-version', help='versão selada dos testes de integração F-05')
    parser.add_argument('--integrated-at-manifest-sha256', help='SHA-256 do manifesto dos testes F-05')


def _validate_openrouter_free_model(model):
    if (type(model) is not str
            or not _OPENROUTER_FREE_MODEL.fullmatch(model)
            or not model.endswith(':free')):
        raise CoreError('O backend openrouter_free do plano exige modelo gratuito com sufixo :free.')
    return model


def _openrouter_gateway_factory(
    provider_store,
    configured_model=None,
    *,
    max_calls=_OPENROUTER_FREE_DEFAULT_MAX_CALLS,
):
    if type(max_calls) is not int or not 1 <= max_calls <= _MAX_PLAN_GATEWAY_CALLS:
        raise CoreError(f'--plan-gateway-max-calls deve ser inteiro entre 1 e {_MAX_PLAN_GATEWAY_CALLS}.')
    if provider_store is None:
        raise CoreError('O backend openrouter_free do plano exige cofre de credenciais configurado.')
    explicit_model = _validate_openrouter_free_model(configured_model) if configured_model is not None else None
    if explicit_model is None:
        status = provider_store.get_provider('openrouter_free')
        fallback = status.get('default_model') if status.get('enabled') else None
        if fallback is None:
            raise CoreError('Informe --plan-gateway-model <modelo:free> ou configure default_model no cofre openrouter_free.')
        _validate_openrouter_free_model(fallback)
    secret_resolver = provider_store.secret_resolver('openrouter_free')

    def _factory(*, run_id, policy_sha256, audit_path, allowed_tools, **_):
        if explicit_model is not None:
            model = explicit_model
        else:
            status = provider_store.get_provider('openrouter_free')
            fallback = status.get('default_model') if status.get('enabled') else None
            if fallback is None:
                raise CoreError('default_model do cofre openrouter_free ausente ou desabilitado.')
            model = _validate_openrouter_free_model(fallback)
        tools = tuple(allowed_tools)
        return GatewayConfig(
            run_id=run_id,
            policy_sha256=policy_sha256,
            audit_path=audit_path,
            backend='openrouter_free',
            allowed_models=(model,),
            allow_tools=bool(tools),
            allowed_tool_names=tools,
            max_calls=max_calls,
            max_output_tokens=4096,
            call_timeout_seconds=60.0,
            secret_resolver=secret_resolver,
        )

    return _factory


def _paid_gateway_factory(backend, provider_store, configured_model=None):
    if provider_store is None:
        raise CoreError(f'O backend pago {backend} do plano exige cofre de credenciais configurado.')
    status = provider_store.get_provider(backend)
    if not status.get('enabled') or status.get('allow_paid_usage') is not True:
        raise CoreError(
            f'O backend pago {backend} do plano exige enabled=true e allow_paid_usage=true no cofre.'
        )
    if provider_store.runtime_budget(backend) is None:
        raise CoreError(f'Orçamento do provedor pago {backend} indisponível no cofre.')
    explicit_model = (
        _validate_model_id(backend, configured_model, field='--plan-gateway-model')
        if configured_model is not None
        else None
    )
    if explicit_model is None:
        fallback = status.get('default_model')
        if not fallback:
            raise CoreError(
                f'Informe --plan-gateway-model ou configure default_model no cofre {backend}.'
            )
        _validate_model_id(backend, fallback, field='default_model')
    secret_resolver = provider_store.secret_resolver(backend)

    def _factory(*, run_id, policy_sha256, audit_path, allowed_tools, **_):
        cur_status = provider_store.get_provider(backend)
        if not cur_status.get('enabled') or cur_status.get('allow_paid_usage') is not True:
            raise CoreError(
                f'O backend pago {backend} está desabilitado ou sem allow_paid_usage=true no cofre.'
            )
        budget = provider_store.runtime_budget(backend)
        if budget is None:
            raise CoreError(f'Orçamento do provedor pago {backend} indisponível no cofre.')
        if explicit_model is not None:
            model = explicit_model
        else:
            fallback = cur_status.get('default_model')
            if not fallback:
                raise CoreError(f'default_model do cofre {backend} ausente.')
            model = _validate_model_id(backend, fallback, field='default_model')
        tools = tuple(allowed_tools)
        return GatewayConfig(
            run_id=run_id,
            policy_sha256=policy_sha256,
            audit_path=audit_path,
            backend=backend,
            allowed_models=(model,),
            allow_tools=bool(tools),
            allowed_tool_names=tools,
            allow_paid_inference=True,
            max_calls=budget['max_calls_per_run'],
            max_output_tokens=budget['max_output_tokens'],
            max_total_tokens=budget['max_total_tokens_per_run'],
            max_cost_usd=budget['max_cost_usd_per_run'],
            call_timeout_seconds=60.0,
            secret_resolver=secret_resolver,
        )

    return _factory


def planning_cli_options(args, normalize_dir, *, provider_store=None):
    plan_backend = args.plan_gateway_backend
    plan_model = getattr(args, 'plan_gateway_model', None)
    plan_max_calls = getattr(args, 'plan_gateway_max_calls', None)
    allow_paid_llm = bool(getattr(args, 'allow_paid_llm', False))
    if plan_model is not None and plan_backend not in _REMOTE_PLAN_BACKENDS:
        raise CoreError('--plan-gateway-model só é aceito com --plan-gateway-backend remoto.')
    if plan_max_calls is not None:
        if plan_backend not in ('openrouter_free', 'stub'):
            raise CoreError('--plan-gateway-max-calls só é aceito com --plan-gateway-backend openrouter_free ou stub.')
        if type(plan_max_calls) is not int or not 1 <= plan_max_calls <= _MAX_PLAN_GATEWAY_CALLS:
            raise CoreError(f'--plan-gateway-max-calls deve ser inteiro entre 1 e {_MAX_PLAN_GATEWAY_CALLS}.')
    if plan_backend == 'stub':
        factory = _stub_gateway if plan_max_calls is None else _stub_gateway_with_max_calls(plan_max_calls)
    elif plan_backend == 'openrouter_free':
        eff_calls = _OPENROUTER_FREE_DEFAULT_MAX_CALLS if plan_max_calls is None else plan_max_calls
        factory = _openrouter_gateway_factory(provider_store, plan_model, max_calls=eff_calls)
    elif plan_backend in PAID_BACKENDS:
        if not allow_paid_llm:
            raise CoreError(f'O backend pago {plan_backend} do plano exige --allow-paid-llm.')
        factory = _paid_gateway_factory(plan_backend, provider_store, plan_model)
    else:
        factory = None
    return {
        'git_dir': normalize_dir(args.git_dir) if args.git_dir is not None else None,
        'managed_local_git': bool(args.managed_local_git),
        'plan_gateway_config_factory': factory,
        'integrated_at_version': args.integrated_at_version,
        'integrated_at_manifest_sha256': args.integrated_at_manifest_sha256,
    }


def _stub_gateway(*, run_id, policy_sha256, audit_path, allowed_tools, **_):
    return GatewayConfig(run_id=run_id, policy_sha256=policy_sha256, audit_path=audit_path,
                         backend='stub', allowed_models=(DEFAULT_STUB_MODEL,),
                         allow_tools=bool(allowed_tools), allowed_tool_names=allowed_tools)


def _stub_gateway_with_max_calls(max_calls: int):
    if type(max_calls) is not int or not 1 <= max_calls <= _MAX_PLAN_GATEWAY_CALLS:
        raise CoreError(f'--plan-gateway-max-calls deve ser inteiro entre 1 e {_MAX_PLAN_GATEWAY_CALLS}.')

    def _factory(*, run_id, policy_sha256, audit_path, allowed_tools, **_):
        return GatewayConfig(run_id=run_id, policy_sha256=policy_sha256, audit_path=audit_path,
                             backend='stub', allowed_models=(DEFAULT_STUB_MODEL,),
                             allow_tools=bool(allowed_tools), allowed_tool_names=allowed_tools,
                             max_calls=max_calls)

    return _factory


def validate_plan_seal(version, manifest):
    if version is None and manifest is None:
        return
    if type(version) is not str or not AT_VERSION_RE.fullmatch(version):
        raise CoreError('Configure integrated_at_version no formato sha256:<64-hex> junto ao manifesto.')
    require_sha256(manifest, 'Hash do manifesto integrado')


def _revision(value, *, minimum=1):
    if type(value) is not int or not minimum <= value <= _MAX_REVISION:
        raise CoreError('Revisão fora do intervalo aceito.')
    return value


def _query_revision(handler, params, key):
    if key not in params:
        handler._invalid_query('Informe o parâmetro de revisão.')
    return handler._parse_bounded_query_int(params[key], key, max_digits=19, low=1, high=_MAX_REVISION)


def _reference(change_id, fields):
    version = fields.get('spec_version')
    digest = fields.get('spec_sha256')
    if type(version) is not str or not re.fullmatch(_IDENTIFIER, version):
        raise TicketPlanError('Versão documental inválida.')
    if type(digest) is not str or not re.fullmatch('[0-9a-f]{64}', digest):
        raise TicketPlanError('Digest documental inválido.')
    return {'change_id': change_id, 'spec_version': version, 'spec_sha256': digest}


def _plan_digest(fields):
    value = fields.get('plan_sha256')
    if type(value) is not str or not re.fullmatch('[0-9a-f]{64}', value):
        raise TicketPlanError('Digest do plano inválido.')
    return value


def _body(handler, required, optional=()):
    body = handler._read_json_body(max_depth=64)
    if body is None:
        return None
    validate_planning_text(handler.app, body)
    if not set(required) <= body.keys() <= set(required) | set(optional):
        raise CoreError('Campos obrigatórios ausentes ou campos desconhecidos no corpo.')
    return body


def validate_planning_text(app, payload):
    try:
        validate_body_text(payload, private_text=app.planning_private_text)
    except CoreError:
        raise PlanningHttpError(400, 'PLAN_PRIVATE_TEXT', 'A operação contém texto inválido ou protegido.') from None


def _send(handler, status, payload):
    validate_planning_text(handler.app, payload)
    handler._send_json(status, payload, reason='Created' if status == 201 else '')


def _plan_not_found():
    return PlanningHttpError(404, 'PLAN_NOT_FOUND', 'Plano não encontrado.')


def is_planning_path(route):
    return route == '/api/plans' or any(pattern.fullmatch(route) for pattern in (_PLAN, _PLAN_GIT, _TICKET_RUNS, _RUN))


def _method(handler, methods):
    if handler.command in methods:
        return True
    handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método indisponível para esta rota.')
    return False


def _integration(entry):
    if entry is None:
        return None
    return {**entry, 'run': entry['run'].to_dict()}


def _approve_input(app, body):
    session_id = require_canonical_uuid(body['session_id'], 'Identificador da sessão')
    session = _require_flow(app).show(session_id)
    approval, handoff = session['approval'], session['handoff']
    if (session['status'] != 'SPEC_READY' or not approval or not handoff
            or approval['sha256'] != session['snapshot_sha256']
            or handoff['snapshot_sha256'] != approval['sha256']):
        raise PlanningHttpError(409, 'PLAN_INPUT_NOT_READY', 'A sessão precisa de handoff validado.')
    change_id = session['change_id']
    ref = _reference(change_id, {'spec_version': approval['revision'], 'spec_sha256': approval['sha256']})
    expected = None
    if 'expected' in body:
        value = body['expected']
        if type(value) is not dict or set(value) != {*_REF, 'revision'}:
            raise CoreError('Identidade esperada de aprovação inválida.')
        expected = (_reference(change_id, value), _revision(value['revision']))
    spec = {**ref, 'tasks': body['tasks'], 'task_details': body['task_details']}
    return {'head': app.core_service.approve_ticket_input(spec, expected=expected)}


def _plan_read(handler, change_id, action, query):
    core = handler.app.core_service
    if action == 'head':
        handler._parse_query(query, frozenset())
        head = core.get_ticket_plan_head(change_id)
        if head is None:
            raise _plan_not_found()
        return {'head': head}
    keys = _REF if action is None else _GENERATION if action == 'snapshot' else (*_REF, 'approval_revision')
    params = handler._parse_query(query, frozenset(keys))
    _validate_query_text(handler, params)
    if action is None and not params:
        params = core.get_ticket_plan_head(change_id)
        if params is None:
            raise _plan_not_found()
    try:
        ref = _reference(change_id, params)
        if action == 'snapshot':
            digest = _plan_digest(params)
    except TicketPlanError:
        handler._invalid_query('A identidade de plano da consulta é inválida.')
    if action is None:
        plan = core.get_ticket_plan(ref)
        if plan is None:
            raise _plan_not_found()
        return plan
    revision = _query_revision(handler, params, 'approval_revision')
    if action == 'integration-run':
        return {'integration': _integration(core.get_plan_integration_run(ref, approval_revision=revision))}
    snapshot = core.plan_execution_snapshot(ref, approval_revision=revision, plan_sha256=digest)
    return {'snapshot': {
        'head': snapshot['head'], 'plan': snapshot['plan'], 'plan_sha256': snapshot['plan_sha256'],
        'tickets': [{**entry, 'run': entry['run'].to_dict()} for entry in snapshot['tickets']],
        'integration': _integration(snapshot['integration']),
    }}


def _plan_write(handler, change_id, action):
    app = handler.app
    core = app.core_service
    if action == 'run-next':
        body = _body(handler, (*_GENERATION, 'request_id'))
        if body is not None:
            handler._send_job_accepted(_submit_plan_job(app, change_id, body))
        return
    body = _body(handler, (*_REF, 'expected_revision', 'plan_sha256') if action == 'reconcile'
                 else (*_REF, 'expected_revision'), ('proposal',) if action == 'materialize' else ())
    if body is None:
        return
    ref = _reference(change_id, body)
    revision = _revision(body['expected_revision'])
    if action == 'materialize':
        if 'proposal' in body and type(body['proposal']) is not dict:
            raise TicketPlanError('Proposta deve ser um objeto.')
        result = core.materialize_ticket_plan(ref, expected_revision=revision, proposal=body.get('proposal'))
    else:
        result = {'head': core.reconcile_ticket_plan(ref, expected_revision=revision, plan_sha256=_plan_digest(body))}
    _send(handler, 200, result)


def _create_ticket_run(handler, change_id, ticket_id):
    body = _body(handler, (*_GENERATION, 'request_id', 'mode'))
    if body is None:
        return
    run = handler.app.core_service.create_managed_ticket_run(
        _reference(change_id, body), approval_revision=_revision(body['approval_revision']),
        plan_sha256=_plan_digest(body), ticket_id=ticket_id, request_id=_validate_request_id(body['request_id']),
        mode=body['mode'],
    )
    _send(handler, 201, {'run': run.to_dict()})


def _validate_query_text(handler, params):
    try:
        validate_planning_text(handler.app, params)
    except PlanningHttpError:
        handler._invalid_query('A consulta contém texto inválido ou protegido.')


def _run_read(handler, run_id, action, query):
    app = handler.app
    core = app.core_service
    if action == 'attempts':
        params = handler._parse_query(query, frozenset({'run_revision'}))
        revision = _query_revision(handler, params, 'run_revision') if params else None
        return {'attempts': core.list_ticket_execution_attempts(run_id, run_revision=revision)}
    handler._parse_query(query, frozenset())
    if action == 'contract':
        core.show(run_id)
        return core.get_managed_ticket_contract(run_id) or {'contract': None, 'contract_sha256': None}
    try:
        context = core.managed_ticket_handoff_context(run_id, trust_store=app.trust_store)
    except CoreError as error:
        code = getattr(error, 'handoff_reason_code', None)
        if isinstance(error, HandoffError):
            code = error.reason_code
        if code:
            raise PlanningHttpError(409, code, 'O contexto de handoff não passou na revalidação.') from None
        raise
    return {'context': {
        **context, 'run': context['run'].to_dict(),
        'predecessors': [{**entry, 'run': entry['run'].to_dict(), 'checkpoint': entry['checkpoint'].to_dict()}
                         for entry in context['predecessors']],
    }}


def _review_context(handler, body):
    app = handler.app
    queries = body.get('queries', [])
    if type(queries) is not list or len(queries) > 4:
        raise CoreError('Informe até quatro consultas de documento.')
    stack = body.get('stack_profile')
    if 'stack_profile' in body and type(stack) is not str:
        raise CoreError('Perfil de stack inválido.')
    try:
        doc_queries = tuple(_parse_doc_query(handler, query) for query in queries)
        for query in doc_queries:
            for number in (query.line_start, query.line_end, query.page_start, query.page_end):
                if number is not None:
                    _revision(number)
        return app.core_service.review_reference_context(
            stack_profile=stack, docs_root=_require_docs_root(app) if queries else None,
            queries=doc_queries,
        )
    except ReferenceContextError as error:
        status = 413 if error.reason_code == 'REFERENCE_CONTEXT_LIMIT_EXCEEDED' else 400
        raise PlanningHttpError(status, error.reason_code, 'As referências solicitadas não atendem ao contrato.') from None


def _run_write(handler, run_id, action):
    app = handler.app
    core = app.core_service
    body = _body(handler, _RUN_POST[action], ('stack_profile', 'queries') if action == 'review-context' else ())
    if body is None:
        return
    core.show(run_id)
    if action == 'review-context':
        result = {'context': _review_context(handler, body)}
    elif action == 'contract':
        try:
            result = core.register_managed_ticket_contract(
                run_id, expected_revision=_revision(body['expected_revision'], minimum=0),
                contract=body['contract'], trust_store=app.trust_store,
            )
        except TrustStoreError:
            raise PlanningHttpError(409, 'AT_INTEGRITY_VIOLATION', 'O selo B4.2 não passou na revalidação.') from None
    else:
        _revision(body['expected_revision'])
        _validate_request_id(body['request_id'])
        try:
            if action == 'reviews':
                result = {'review': core.record_managed_ticket_review(run_id, **body, trust_store=app.trust_store)}
            else:
                result = {'acceptance': core.accept_managed_ticket(run_id, **body, trust_store=app.trust_store)}
        except TrustStoreError:
            raise PlanningHttpError(409, 'EVIDENCE_INTEGRITY_VIOLATION', 'A evidência não passou na revalidação.') from None
    _send(handler, 200, result)


def _submit_plan_job(app, change_id, body):
    ref = _reference(change_id, body)
    revision = _revision(body['approval_revision'])
    digest = _plan_digest(body)
    for configured, code in (
        (app.workspace_dir, 'WORKSPACE_UNCONFIGURED'),
        (app.git_dir, 'GIT_DIR_UNCONFIGURED'),
        (app.plan_gateway_config_factory and app.integrated_at_version and app.trusted_smoke_checks,
         'PLAN_ORCHESTRATION_UNCONFIGURED'),
    ):
        if not configured:
            raise ServerContextUnconfiguredError('Configure os pré-requisitos de orquestração no servidor.',
                                                 reason_code=code)

    def task(cancel_event):
        with app.workspace_operation_lock:
            if cancel_event.is_set():
                raise JobCancelledError('Passo cancelado antes de acessar o workspace.')
            try:
                app.validate_plan_paths()
            except (CoreError, OSError) as error:
                raise PlanOrchestrationError('O workspace ou o diretório Git perdeu a integridade.') from error
            orchestrator = PlanOrchestrator(
                core_service=app.core_service, trust_store=app.trust_store,
                workspace=app.workspace_dir, git_dir=app.git_dir, runtime_manager=app.runtime_manager,
                executor=app.executor, smoke_runner=app.smoke_runner, env_probes=app.doctor_env_probes,
                managed_local_git=app.managed_local_git,
            )
            generation = (change_id, ref['spec_version'], ref['spec_sha256'], revision, digest)
            if cancel_event.is_set():
                raise JobCancelledError('Passo cancelado antes de iniciar a orquestração.')
            result = orchestrator.run_next(
                ref, approval_revision=revision, plan_sha256=digest,
                context_refs_by_ticket=app.plan_context_refs.get(generation),
                gateway_config_factory=app.plan_gateway_config_factory,
                integrated_at_version=app.integrated_at_version,
                integrated_at_manifest_sha256=app.integrated_at_manifest_sha256,
                smoke_checks=app.trusted_smoke_checks, deliver=False,
            ).to_dict()
            try:
                validate_planning_text(app, result)
            except PlanningHttpError as error:
                raise PlanOrchestrationError('O resultado contém texto protegido.') from error
            return result

    return app.job_manager.submit(
        kind='PLAN_RUN_NEXT', request_id=_validate_request_id(body['request_id']), task_fn=task,
        fingerprint_payload={**ref, 'approval_revision': revision, 'plan_sha256': digest},
    )


def _run_plan_git_operation(app, operation):
    if not app.managed_local_git:
        raise ServerContextUnconfiguredError(
            'O modo Git local gerenciado não está habilitado no servidor (--managed-local-git).',
            reason_code='MANAGED_LOCAL_GIT_DISABLED',
        )
    if app.workspace_dir is None:
        raise ServerContextUnconfiguredError(
            'Workspace do projeto não configurado no servidor (--workspace).',
            reason_code='WORKSPACE_UNCONFIGURED',
        )
    if app.git_dir is None:
        raise ServerContextUnconfiguredError(
            'Diretório Git externo não configurado no servidor (--git-dir).',
            reason_code='GIT_DIR_UNCONFIGURED',
        )
    if not app.workspace_operation_lock.acquire(blocking=False):
        raise PlanningHttpError(409, 'WORKSPACE_BUSY', 'O workspace ou o diretório Git está ocupado por outra operação.')
    try:
        try:
            app.validate_plan_paths()
        except (CoreError, OSError):
            raise PlanningHttpError(
                409,
                'HANDOFF_INTEGRITY_VIOLATION',
                'O workspace ou o diretório Git perdeu a integridade.',
            ) from None
        orchestrator = PlanOrchestrator(
            core_service=app.core_service,
            trust_store=app.trust_store,
            workspace=app.workspace_dir,
            git_dir=app.git_dir,
            runtime_manager=app.runtime_manager,
            executor=app.executor,
            smoke_runner=app.smoke_runner,
            env_probes=app.doctor_env_probes,
            managed_local_git=True,
        )
        try:
            return operation(orchestrator)
        except HandoffError as error:
            code, message = handoff_error_details(error)
            raise PlanningHttpError(409, code, message) from None
        except OSError:
            raise PlanningHttpError(
                409,
                'HANDOFF_INTEGRITY_VIOLATION',
                'A operação Git local gerenciada falhou na verificação de integridade.',
            ) from None
    finally:
        app.workspace_operation_lock.release()


def _plan_git_read(handler, change_id, query):
    params = handler._parse_query(query, frozenset(_GENERATION))
    _validate_query_text(handler, params)
    if set(params) != set(_GENERATION):
        handler._invalid_query('Informe spec_version, spec_sha256, approval_revision e plan_sha256.')
    try:
        ref = _reference(change_id, params)
        digest = _plan_digest(params)
    except TicketPlanError:
        handler._invalid_query('A identidade de plano da consulta é inválida.')
    revision = _query_revision(handler, params, 'approval_revision')
    status = _run_plan_git_operation(
        handler.app,
        lambda orchestrator: orchestrator.plan_git_status(ref, approval_revision=revision, plan_sha256=digest),
    )
    return {'git_status': status.to_dict()}


def _plan_git_write(handler, change_id, action):
    body = _body(handler, _GENERATION)
    if body is None:
        return
    ref = _reference(change_id, body)
    revision = _revision(body['approval_revision'])
    digest = _plan_digest(body)
    if action == 'promote':
        result = _run_plan_git_operation(
            handler.app,
            lambda orchestrator: orchestrator.promote_plan(ref, approval_revision=revision, plan_sha256=digest),
        )
        _send(handler, 200, {'promotion': result.to_dict()})
    else:
        result = _run_plan_git_operation(
            handler.app,
            lambda orchestrator: orchestrator.abandon_plan(ref, approval_revision=revision, plan_sha256=digest),
        )
        _send(handler, 200, {'abandonment': result.to_dict()})


def route_planning_api(handler, route, query):
    app = handler.app
    if route == '/api/plans':
        if _method(handler, ('GET',)):
            params = handler._parse_query(query, frozenset({'limit', 'after_change_id'}))
            _validate_query_text(handler, params)
            limit = handler._parse_bounded_query_int(params.get('limit', '50'), 'limit', max_digits=3, low=1, high=100)
            cursor = params.get('after_change_id')
            if cursor is not None and not re.fullmatch(_IDENTIFIER, cursor):
                handler._invalid_query('Cursor de change inválido.')
            _send(handler, 200, app.core_service.list_ticket_plans(limit=limit, after_change_id=cursor))
        return True
    if route == '/api/plans/approve-input' and handler.command == 'POST':
        handler._parse_query(query, frozenset())
        body = _body(handler, ('session_id', 'tasks', 'task_details'), ('expected',))
        if body is not None:
            _send(handler, 200, _approve_input(app, body))
        return True
    match = _PLAN_GIT.fullmatch(route)
    if match:
        change_id, action = match.groups()
        methods = ('GET',) if action is None else ('POST',)
        if _method(handler, methods):
            validate_planning_text(app, change_id)
            if action is None:
                _send(handler, 200, _plan_git_read(handler, change_id, query))
            else:
                handler._parse_query(query, frozenset())
                _plan_git_write(handler, change_id, action)
        return True
    match = _PLAN.fullmatch(route)
    if match:
        change_id, action = match.groups()
        validate_planning_text(app, change_id)
        if action in _PLAN_GET:
            methods = ('GET', 'POST') if route == '/api/plans/approve-input' else ('GET',)
            if _method(handler, methods):
                _send(handler, 200, _plan_read(handler, change_id, action, query))
        elif _method(handler, ('POST',)):
            handler._parse_query(query, frozenset())
            _plan_write(handler, change_id, action)
        return True
    match = _TICKET_RUNS.fullmatch(route)
    if match:
        if _method(handler, ('POST',)):
            handler._parse_query(query, frozenset())
            validate_planning_text(app, list(match.groups()))
            _create_ticket_run(handler, *match.groups())
        return True
    match = _RUN.fullmatch(route)
    if match:
        run_id, action = match.groups()
        methods = tuple(method for method, actions in (('GET', _RUN_GET), ('POST', _RUN_POST)) if action in actions)
        if _method(handler, methods):
            require_canonical_uuid(run_id, 'Identificador da execução')
            if handler.command == 'GET':
                _send(handler, 200, _run_read(handler, run_id, action, query))
            else:
                handler._parse_query(query, frozenset())
                _run_write(handler, run_id, action)
        return True
    return False
