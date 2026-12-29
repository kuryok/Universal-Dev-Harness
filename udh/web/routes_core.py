"""Rotas HTTP complementares do ciclo de runs, evidências, políticas e adaptadores/modelos (Change 10 T1)."""
import re

from ..core.domain import (
    CoreError,
    require_canonical_uuid,
    require_sha1,
    require_text,
)
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStoreError
from ..execution.handoff import CANONICAL_ADAPTER_ORDER, HandoffError, select_adapter
from ..execution.providers import FREE_PROVIDER_IDS

VALID_POLICY_ACTIONS = (
    'READ_RUN',
    'TRANSITION_RUN',
    'EXECUTE_AGENT',
    'ACCEPT_ARTIFACT',
    'DELIVER_ARTIFACT',
)

CORE_EXTRA_ROUTE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('/api/runs/{run_id}/promote', ('POST',)),
    ('/api/runs/{run_id}/policy', ('GET',)),
    ('/api/runs/{run_id}/evidence/{evidence_id}', ('GET',)),
    ('/api/runs/{run_id}/checkpoints', ('POST',)),
    ('/api/runs/{run_id}/complete', ('POST',)),
    ('/api/adapters', ('GET',)),
    ('/api/models/free', ('GET',)),
)

RUN_EXTRA_POST_RE = re.compile(r'^/api/runs/([0-9a-f-]{36})/(promote|checkpoints|complete)$')
RUN_POLICY_RE = re.compile(r'^/api/runs/([0-9a-f-]{36})/policy$')
RUN_EVIDENCE_RE = re.compile(r'^/api/runs/([0-9a-f-]{36})/evidence/([0-9a-f-]{36})$')


class ServerContextUnconfiguredError(CoreError):
    """Raiz ou dependência confiável de projeto não configurada no servidor (HTTP 409)."""

    def __init__(self, message: str, *, reason_code: str):
        super().__init__(message)
        self.reason_code = reason_code


class EvidenceNotFoundError(CoreError):
    """Evidência canônica não encontrada para a execução solicitada (HTTP 404)."""


class EvidenceIntegrityError(CoreError):
    """Evidência ausente, adulterada ou fora do padrão confiável na TrustStore (HTTP 409)."""


def _sanitize_host_paths(message: str, *paths) -> str:
    cleaned = ''.join(ch for ch in (message or '') if not (ord(ch) < 0x20 or ord(ch) == 0x7F))
    for path in paths:
        if path is not None:
            raw = str(path)
            if raw:
                cleaned = cleaned.replace(raw, '[INTERNAL_PATH]')
    return cleaned


def route_core_extra_api(handler, route: str, query: str) -> bool:
    """Roteia endpoints FE-11 e saldo FE-12; retorna False se não casar."""
    app = handler.app

    m_ev = RUN_EVIDENCE_RE.fullmatch(route)
    if m_ev:
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Consulta de evidência exige GET.')
            return True
        handler._parse_query(query, frozenset())
        run_id = require_canonical_uuid(m_ev.group(1), 'Identificador da execução')
        evidence_id = require_canonical_uuid(m_ev.group(2), 'Identificador da evidência')
        run = app.core_service.show(run_id)
        ev = next((item for item in run.evidence_refs if item.evidence_id == evidence_id), None)
        if ev is None:
            raise EvidenceNotFoundError('Evidência não encontrada para esta execução.')
        try:
            payload = app.trust_store.read_evidence(
                run.run_id, ev.request_id, ev.summary_ref, ev.evidence_sha256,
            )
        except TrustStoreError as exc:
            raise EvidenceIntegrityError(
                'Payload da evidência ausente, inacessível ou com integridade comprometida na TrustStore.'
            ) from exc
        handler._send_json(200, {'evidence_ref': ev.to_dict(), 'payload': payload})
        return True

    m_policy = RUN_POLICY_RE.fullmatch(route)
    if m_policy:
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Consulta de política exige GET.')
            return True
        run_id = require_canonical_uuid(m_policy.group(1), 'Identificador da execução')
        params = handler._parse_query(query, frozenset({'action', 'adapter'}))
        action = params.get('action')
        if action not in VALID_POLICY_ACTIONS:
            handler._invalid_query(
                'Parâmetro action obrigatório; use READ_RUN, TRANSITION_RUN, EXECUTE_AGENT, ACCEPT_ARTIFACT ou DELIVER_ARTIFACT.'
            )
        adapter = params.get('adapter', 'pi')
        if adapter not in CANONICAL_ADAPTER_ORDER:
            handler._invalid_query('Parâmetro adapter inválido; use pi ou opencode.')
        if action == 'EXECUTE_AGENT':
            res = app.core_service.authorize_agent_execution(
                run_id,
                store_dir=app.trust_store.root,
                adapter=adapter,
                env_probes=app.doctor_env_probes,
            )
        else:
            res = app.core_service.policy(run_id, action, adapter=adapter)
        handler._send_json(200, {'policy': res})
        return True

    m_post = RUN_EXTRA_POST_RE.fullmatch(route)
    if m_post:
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Ação de execução exige POST.')
            return True
        handler._parse_query(query, frozenset())
        run_id = require_canonical_uuid(m_post.group(1), 'Identificador da execução')
        action = m_post.group(2)
        body = handler._read_json_body()
        if body is None:
            return True

        if action == 'promote':
            handler._check_closed_keys(
                body,
                frozenset({'request_id', 'stack_profile', 'commit_sha'}),
                'Corpo de /api/runs/{run_id}/promote',
            )
            if app.workspace_dir is None:
                raise ServerContextUnconfiguredError(
                    'Workspace do projeto não configurado no servidor (--workspace).',
                    reason_code='WORKSPACE_UNCONFIGURED',
                )
            req_id = require_text(body.get('request_id', ''), 'Identificador da requisição')
            stack_profile = body.get('stack_profile', 'python3-stdlib-web-v1')
            require_text(stack_profile, 'Perfil de stack')
            commit_sha = body.get('commit_sha')
            if commit_sha is not None:
                require_sha1(commit_sha, 'Commit SHA')
            if not app.workspace_operation_lock.acquire(blocking=False):
                raise ServerContextUnconfiguredError('Workspace ocupado por outra operação.',
                                                     reason_code='WORKSPACE_BUSY')
            try:
                res = app.core_service.promote_run_artifact(
                    run_id,
                    req_id,
                    app.workspace_dir,
                    trust_store=app.trust_store,
                    stack_profile=stack_profile,
                    commit_sha=commit_sha,
                )
            except TrustStoreError as exc:
                raise TrustStoreError(
                    _sanitize_host_paths(str(exc), app.workspace_dir, app.trust_store.root)
                ) from exc
            finally:
                app.workspace_operation_lock.release()
            handler._send_json(200, {
                'artifact_manifest': res['artifact_manifest'],
                'evidence': res['evidence'],
                'report': res['report'],
            })
            return True

        if action == 'checkpoints':
            handler._check_closed_keys(
                body,
                frozenset({
                    'expected_revision',
                    'request_id',
                    'last_confirmed_step',
                    'base_commit_sha',
                    'head_commit_sha',
                    'worktree_snapshot_sha256',
                    'evidence_hashes',
                    'external_idempotency_keys',
                    'unknown_pendencies',
                }),
                'Corpo de /api/runs/{run_id}/checkpoints',
            )
            res = app.core_service.record_checkpoint(
                run_id,
                body.get('expected_revision'),
                body.get('request_id', ''),
                body.get('last_confirmed_step', ''),
                base_commit_sha=body.get('base_commit_sha'),
                head_commit_sha=body.get('head_commit_sha'),
                worktree_snapshot_sha256=body.get('worktree_snapshot_sha256'),
                evidence_hashes=body['evidence_hashes'] if 'evidence_hashes' in body else (),
                external_idempotency_keys=(
                    body['external_idempotency_keys'] if 'external_idempotency_keys' in body else ()
                ),
                unknown_pendencies=body['unknown_pendencies'] if 'unknown_pendencies' in body else (),
            )
            handler._send_json(200, {'checkpoint': res})
            return True

        # action == 'complete'
        handler._check_closed_keys(
            body,
            frozenset({'expected_revision', 'request_id', 'evidence_id'}),
            'Corpo de /api/runs/{run_id}/complete',
        )
        expected_revision = body.get('expected_revision')
        if type(expected_revision) is not int or expected_revision < 0:
            raise CoreError('expected_revision deve ser um inteiro não negativo.')
        req_id = require_text(body.get('request_id', ''), 'Identificador da requisição')
        evidence_id = require_canonical_uuid(body.get('evidence_id', ''), 'Identificador da evidência')
        run = app.core_service.show(run_id)
        if run.state == 'IN_PROGRESS':
            ev = next((item for item in run.evidence_refs if item.evidence_id == evidence_id), None)
            if ev is None:
                raise ConflictError('Evidência oficial não encontrada para esta execução.')
            if ev.collector_route != 'TRUSTED_EXECUTOR':
                raise ConflictError('Conclusão exige evidência oficial coletada por TRUSTED_EXECUTOR.')
            if app.core_service._verify_trusted_evidence_file(app.trust_store, ev) is None:
                raise EvidenceIntegrityError(
                    'Evidência oficial ausente, adulterada ou incompatível na TrustStore.'
                )
        completion = app.core_service.complete(
            run_id,
            expected_revision,
            req_id,
            evidence_id,
            actor_route='TRUSTED_EXECUTOR',
            require_current_at=True,
        )
        updated_run = app.core_service.show(run_id)
        handler._send_json(200, {'completion': completion, 'run': updated_run.to_dict()})
        return True

    if route == '/api/adapters':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/adapters.')
            return True
        params = handler._parse_query(query, frozenset({'preferred'}))
        preferred = params.get('preferred')
        if preferred is not None and preferred not in CANONICAL_ADAPTER_ORDER:
            handler._invalid_query('Parâmetro preferred inválido; use pi ou opencode.')
        doctor_raw = app.core_service.doctor(
            db_path=handler._effective_db_path(),
            store_dir=app.trust_store.root,
            env_probes=app.doctor_env_probes,
            provider_store=(app.provider_store if app.provider_store.has_vault_on_disk() else None),
        )
        rt_check = next((c for c in doctor_raw.get('checks', []) if c.get('id') == 'runtime_components'), {})
        rt_details = rt_check.get('details') if isinstance(rt_check.get('details'), dict) else {}
        conformant = [str(a) for a in rt_details.get('conformant_adapters', ()) if isinstance(a, str)]
        adapters_map = rt_details.get('adapters') if isinstance(rt_details.get('adapters'), dict) else {}
        adapters_list = [
            {
                'adapter': name,
                'conformant': name in conformant,
                'preferred_default': (name == CANONICAL_ADAPTER_ORDER[0]),
                'conformance_details': (
                    dict(adapters_map[name]) if isinstance(adapters_map.get(name), dict) else {}
                ),
            }
            for name in CANONICAL_ADAPTER_ORDER
        ]
        if doctor_raw.get('overall_status') == 'NOT_READY':
            selected_adapter = None
            selection_error = {
                'reason_code': 'NO_CONFORMANT_ADAPTER',
                'message': 'Preflight retornou NOT_READY; seleção de adaptador bloqueada (fail-closed).',
            }
        else:
            try:
                selected_adapter = select_adapter(
                    conformant,
                    preference_order=CANONICAL_ADAPTER_ORDER,
                    requested=preferred,
                )
                selection_error = None
            except HandoffError as exc:
                selected_adapter = None
                selection_error = {'reason_code': exc.reason_code, 'message': str(exc)}
        handler._send_json(200, {
            'overall_status': doctor_raw['overall_status'],
            'canonical_order': list(CANONICAL_ADAPTER_ORDER),
            'conformant_adapters': conformant,
            'adapters': adapters_list,
            'selected_adapter': selected_adapter,
            'selection_error': selection_error,
        })
        return True

    if route == '/api/models/free':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/models/free.')
            return True
        params = handler._parse_query(query, frozenset({'provider'}))
        provider_id = params.get('provider', 'opencode_zen_free')
        if provider_id not in FREE_PROVIDER_IDS:
            handler._invalid_query(
                'Parâmetro provider inválido; use local_discovery, openrouter_free ou opencode_zen_free.'
            )
        factory = app.provider_connection_factories.get(provider_id)
        res = app.provider_store.list_free_models(provider_id, connection_factory=factory)
        handler._send_json(200, res)
        return True

    return False
