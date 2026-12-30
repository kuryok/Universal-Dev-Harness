"""Orquestração determinística do DAG persistido até F-05, promoção e smoke B3.4 (Change 6 T2)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import time
from types import MappingProxyType

from ..adapters import AgentExecutionResult
from ..adapters.opencode import DEFAULT_OPENCODE_LIMITS, OpenCodeAdapter
from ..adapters.pi import PiAdapter
from ..core.domain import CoreError, require_sha1, require_sha256, require_text, strict_json_loads
from ..execution.execution_loop import (
    ExecutionBudget,
    ExecutionLoopError,
    TicketExecutionSpec,
    run_bounded_ticket_loop,
)
from ..execution.executor import TrustedExecutor
from ..core.explanations import explain_run_block, make_explanation
from ..execution.gateway import DEFAULT_STUB_MODEL, PAID_BACKENDS, GatewayConfig, GatewayError, InferenceGateway
from ..execution.handoff import (
    HandoffError,
    PlanBranch,
    has_active_plan_markers,
    inspect_plan_git_status,
    lock_plan_git,
    require_unmanaged_head,
    _ensure_external_git_dir,
    _run_git_core,
    commit_handoff_snapshot,
    scan_worktree_physical,
    verify_worktree_clean,
)
from ..core.policy import policy_v2_sha256
from ..execution.runtime import DEFAULT_DEVELOPER_LIMITS, ResourceLimits, RuntimeIsolationError, RuntimeManager
from ..core.service import CoreService
from ..delivery.smoke import SmokeCheck, SmokeRunner, parse_trusted_smoke_checks, smoke_spec_sha256
from .ticket_acceptance import completion_evidence, verified_snapshot
from .ticket_contract import discover_at_tests as _discover_at_tests_core, verify_contract_seal
from .ticket_handoff import (
    _validate_context_refs,
    _verify_predecessors_worktree,
    build_managed_handoff_packet,
    render_managed_handoff_prompt,
    verify_managed_handoff_packet,
)
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStore, TrustStoreError, _canonical_json_bytes

DEFAULT_ADAPTER_ALLOWED_TOOLS: dict[str, tuple[str, ...]] = {
    'pi': ('read', 'write', 'edit'),
    'opencode': ('read', 'write', 'edit', 'glob', 'grep', 'list'),
}

_GATEWAY_POLICY_DENIAL_VERDICTS = frozenset({
    'tools_denied',
    'route_denied',
    'method_denied',
    'auth_denied',
    'model_denied',
    'secret_in_response_blocked',
    'nonzero_cost_blocked',
})

_F05_POLICY_REASON_CODES = frozenset({
    'AT_INTEGRITY_VIOLATION',
    'ARTIFACT_INTEGRITY_VIOLATION',
    'RUNNER_TAMPERING_DETECTED',
    'INVALID_OR_FORGED_RUNNER_ENVELOPE',
})

_SMOKE_POLICY_REASON_CODES = frozenset({
    'ARTIFACT_INTEGRITY_VIOLATION',
    'PREVIEW_UDS_SYMLINK_OR_MISSING',
    'PREVIEW_NETNS_VIOLATION',
    'PREVIEW_NETNS_UNVERIFIED',
    'PREVIEW_UDS_INVALID',
    'PREVIEW_UDS_PEERCRED_MISMATCH',
    'PREVIEW_PEERCRED_DENIED',
    'PREVIEW_UDS_UID_MISMATCH',
    'PREVIEW_UDS_DEV_MISMATCH',
})

_RESTORABLE_BLOCK_REASON_CODES = frozenset({
    'EXECUTION_BUDGET_EXHAUSTED',
    'VERIFIER_CONTRACT_VIOLATION',
    'VERIFIER_POLICY_VIOLATION',
    'AGENT_EXECUTION_ERROR',
    'AGENT_POLICY_VIOLATION',
    'AGENT_INTEGRITY_VIOLATION',
    'EXECUTION_LOOP_CONTRACT_ERROR',
})


class PlanOrchestrationError(CoreError):
    """Erro determinístico de configuração ou pré-condição estrutural da orquestração."""


def _freeze_attempts(attempts: Sequence[Mapping[str, object]]) -> tuple[Mapping[str, object], ...]:
    frozen: list[Mapping[str, object]] = []
    for item in attempts:
        copy = dict(item)
        fc = copy.get('failed_checks', ())
        copy['failed_checks'] = tuple(fc) if isinstance(fc, (list, tuple)) else ()
        frozen.append(MappingProxyType(copy))
    return tuple(frozen)


def _unfreeze_attempt(attempt: Mapping[str, object]) -> dict:
    out = dict(attempt)
    fc = out.get('failed_checks', ())
    out['failed_checks'] = list(fc) if isinstance(fc, (list, tuple)) else []
    return out


@dataclass(frozen=True)
class PlanOrchestrationResult:
    """Resultado determinístico e imutável de um passo do orquestrador de plano."""

    status: str
    change_id: str
    spec_version: str
    spec_sha256: str
    approval_revision: int
    plan_sha256: str
    reason_code: str
    requires_independent_review: bool
    ticket_id: str | None = None
    run_id: str | None = None
    run_revision: int | None = None
    adapter: str | None = None
    attempts: tuple[Mapping[str, object], ...] = ()
    at_evidence_id: str | None = None
    at_evidence_sha256: str | None = None
    integration_run_id: str | None = None
    integration_run_revision: int | None = None
    artifact_digest: str | None = None
    commit_sha: str | None = None
    f05_evidence_id: str | None = None
    smoke_evidence_id: str | None = None
    delivery: Mapping[str, object] | None = None
    explanation: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, 'attempts', _freeze_attempts(self.attempts))
        object.__setattr__(
            self,
            'delivery',
            MappingProxyType(dict(self.delivery)) if self.delivery is not None else None,
        )
        object.__setattr__(
            self,
            'explanation',
            MappingProxyType(dict(self.explanation)) if self.explanation is not None else None,
        )

    def to_dict(self) -> dict:
        return {
            'status': self.status,
            'change_id': self.change_id,
            'spec_version': self.spec_version,
            'spec_sha256': self.spec_sha256,
            'approval_revision': self.approval_revision,
            'plan_sha256': self.plan_sha256,
            'reason_code': self.reason_code,
            'requires_independent_review': self.requires_independent_review,
            'ticket_id': self.ticket_id,
            'run_id': self.run_id,
            'run_revision': self.run_revision,
            'adapter': self.adapter,
            'attempts': [_unfreeze_attempt(a) for a in self.attempts],
            'at_evidence_id': self.at_evidence_id,
            'at_evidence_sha256': self.at_evidence_sha256,
            'integration_run_id': self.integration_run_id,
            'integration_run_revision': self.integration_run_revision,
            'artifact_digest': self.artifact_digest,
            'commit_sha': self.commit_sha,
            'f05_evidence_id': self.f05_evidence_id,
            'smoke_evidence_id': self.smoke_evidence_id,
            'delivery': dict(self.delivery) if self.delivery is not None else None,
            'explanation': dict(self.explanation) if self.explanation is not None else None,
        }


@dataclass(frozen=True)
class PlanPromotionResult:
    """Resultado determinístico e imutável da promoção explícita da branch de um plano entregue."""

    status: str
    change_id: str
    spec_version: str
    spec_sha256: str
    approval_revision: int
    plan_sha256: str
    reason_code: str
    already_promoted: bool
    origin_ref: str
    plan_ref: str
    promoted_ref: str
    base_commit_sha: str
    promoted_commit_sha: str
    integration_run_id: str
    integration_run_revision: int
    artifact_digest: str
    f05_evidence_id: str
    smoke_evidence_id: str
    delivery: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, 'delivery', MappingProxyType(dict(self.delivery)))

    def to_dict(self) -> dict:
        return {
            'status': self.status,
            'change_id': self.change_id,
            'spec_version': self.spec_version,
            'spec_sha256': self.spec_sha256,
            'approval_revision': self.approval_revision,
            'plan_sha256': self.plan_sha256,
            'reason_code': self.reason_code,
            'already_promoted': self.already_promoted,
            'origin_ref': self.origin_ref,
            'plan_ref': self.plan_ref,
            'promoted_ref': self.promoted_ref,
            'base_commit_sha': self.base_commit_sha,
            'promoted_commit_sha': self.promoted_commit_sha,
            'integration_run_id': self.integration_run_id,
            'integration_run_revision': self.integration_run_revision,
            'artifact_digest': self.artifact_digest,
            'f05_evidence_id': self.f05_evidence_id,
            'smoke_evidence_id': self.smoke_evidence_id,
            'delivery': dict(self.delivery),
        }


@dataclass(frozen=True)
class PlanAbandonResult:
    """Resultado determinístico e imutável do abandono explícito de um plano não promovido."""

    status: str
    change_id: str
    spec_version: str
    spec_sha256: str
    approval_revision: int
    plan_sha256: str
    reason_code: str
    already_abandoned: bool
    origin_ref: str
    plan_ref: str
    abandoned_ref: str
    base_commit_sha: str
    abandoned_commit_sha: str
    ticket_states: Mapping[str, str]
    integration_state: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            'ticket_states',
            MappingProxyType({str(k): str(v) for k, v in sorted(self.ticket_states.items())}),
        )

    def to_dict(self) -> dict:
        return {
            'status': self.status,
            'change_id': self.change_id,
            'spec_version': self.spec_version,
            'spec_sha256': self.spec_sha256,
            'approval_revision': self.approval_revision,
            'plan_sha256': self.plan_sha256,
            'reason_code': self.reason_code,
            'already_abandoned': self.already_abandoned,
            'origin_ref': self.origin_ref,
            'plan_ref': self.plan_ref,
            'abandoned_ref': self.abandoned_ref,
            'base_commit_sha': self.base_commit_sha,
            'abandoned_commit_sha': self.abandoned_commit_sha,
            'ticket_states': dict(self.ticket_states),
            'integration_state': self.integration_state,
        }


@dataclass(frozen=True)
class PlanGitStatus:
    """Leitura determinística e imutável do estado e resumo de diff local do plano no Git externo."""

    state: str
    change_id: str
    spec_version: str
    spec_sha256: str
    approval_revision: int
    plan_sha256: str
    plan_id: str
    runs_id: str
    origin_ref: str | None
    plan_ref: str
    record_ref: str | None
    base_commit_sha: str | None
    tip_commit_sha: str | None
    head_ref: str | None
    head_commit_sha: str | None
    worktree_clean: bool | None
    commits: tuple[str, ...] = ()
    commits_truncated: bool = False
    changed_files: tuple[Mapping[str, object], ...] = ()
    files_truncated: bool = False
    files_changed: int = 0
    total_additions: int = 0
    total_deletions: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, 'commits', tuple(str(c) for c in self.commits))
        frozen_files = tuple(
            MappingProxyType({
                'path': str(item['path']),
                'status': str(item['status']),
                'additions': item['additions'],
                'deletions': item['deletions'],
            })
            for item in self.changed_files
        )
        object.__setattr__(self, 'changed_files', frozen_files)

    def to_dict(self) -> dict:
        return {
            'state': self.state,
            'change_id': self.change_id,
            'spec_version': self.spec_version,
            'spec_sha256': self.spec_sha256,
            'approval_revision': self.approval_revision,
            'plan_sha256': self.plan_sha256,
            'plan_id': self.plan_id,
            'runs_id': self.runs_id,
            'origin_ref': self.origin_ref,
            'plan_ref': self.plan_ref,
            'record_ref': self.record_ref,
            'base_commit_sha': self.base_commit_sha,
            'tip_commit_sha': self.tip_commit_sha,
            'head_ref': self.head_ref,
            'head_commit_sha': self.head_commit_sha,
            'worktree_clean': self.worktree_clean,
            'commits': list(self.commits),
            'commits_truncated': self.commits_truncated,
            'changed_files': [dict(item) for item in self.changed_files],
            'files_truncated': self.files_truncated,
            'files_changed': self.files_changed,
            'total_additions': self.total_additions,
            'total_deletions': self.total_deletions,
        }


def _has_plan_activity(snapshot: Mapping[str, object]) -> bool:
    if snapshot['integration']:
        return True
    for entry in snapshot['tickets']:  # type: ignore[attr-defined]
        if (entry['run'].state != 'PENDING' or entry['run'].revision or entry['attempts']
                or entry['run'].checkpoints or entry['acceptance']):
            return True
    return False


def _read_gateway_audit_denial(audit_path: Path) -> str | None:
    if not audit_path.is_file():
        return None
    try:
        lines = audit_path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return None
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = strict_json_loads(line, 'Auditoria do gateway')
        except CoreError:
            continue
        if not isinstance(parsed, dict):
            continue
        verdict = parsed.get('verdict')
        status = parsed.get('status')
        if verdict in _GATEWAY_POLICY_DENIAL_VERDICTS or status == 403:
            return str(verdict or 'gateway_policy_denied')
    return None


_MAX_PROMPT_WORKSPACE_FILES = 100
_GATEWAY_OPERATIONAL_VERDICT_RE = re.compile(
    r'^(?:run_(?:token_|cost_)?budget_exceeded|provider_http_[45][0-9][0-9]|provider_stream_error|'
    r'provider_invalid_event|provider_not_streaming|response_budget_exceeded|'
    r'upstream_incomplete|upstream_or_client_error)$'
)


def _read_gateway_audit_operational_failure(audit_path: Path) -> tuple[str, int | None] | None:
    try:
        lines = [ln.strip() for ln in audit_path.read_text(encoding='utf-8').splitlines() if ln.strip()]
        if not lines:
            return None
        parsed = strict_json_loads(lines[-1], 'Auditoria do gateway')
        if not isinstance(parsed, dict):
            return None
        verdict = parsed.get('verdict')
        if not isinstance(verdict, str) or not _GATEWAY_OPERATIONAL_VERDICT_RE.fullmatch(verdict):
            return None
        retry_after = parsed.get('retry_after_seconds')
        safe_ra = retry_after if type(retry_after) is int and 0 <= retry_after <= 86400 else None
        return verdict, safe_ra
    except (OSError, CoreError, UnicodeError):
        return None


def _render_root_ticket_prompt(
    *,
    ticket: Mapping,
    contract: Mapping,
    context_items: Sequence[Mapping],
    workspace_files: Sequence[str] | None = None,
) -> str:
    payload = {
        'ticket_id': ticket['id'],
        'objective': ticket['objective'],
        'coverage': ticket['coverage'],
        'checks': ticket['checks'],
        'at_version': contract['at_version'],
        'authorized_context': list(context_items),
    }
    if workspace_files is not None:
        normalized = sorted({str(p) for p in workspace_files if isinstance(p, str) and p})
        payload['workspace_empty'] = len(normalized) == 0
        payload['workspace_file_count'] = len(normalized)
        payload['workspace_files'] = normalized[:_MAX_PROMPT_WORKSPACE_FILES]
        payload['workspace_files_truncated'] = len(normalized) > _MAX_PROMPT_WORKSPACE_FILES
    serialized = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False)
    return (
        'Contrato determinístico de ticket raiz UDH (sem acesso a rede nem fora do workspace).\n'
        'Implemente no worktree verificado o escopo aprovado abaixo:\n\n'
        f'{serialized}\n'
    )


def _append_previous_failure_prompt(base_prompt: str, previous_failure: Mapping[str, object] | None) -> str:
    if previous_failure is None:
        return base_prompt
    failure_block = json.dumps(
        {
            'attempt': previous_failure.get('attempt'),
            'outcome': previous_failure.get('outcome'),
            'summary': previous_failure.get('summary'),
            'failed_checks': list(previous_failure.get('failed_checks') or ()),
            'evidence_sha256': previous_failure.get('evidence_sha256'),
        },
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
    )
    return (
        f'{base_prompt}\n'
        'Resultado objetivo da tentativa anterior no verificador confiável F-04 (corrija as falhas abaixo):\n'
        f'{failure_block}\n'
    )


def _cap_developer_limits(base_limits: ResourceLimits, attempt_timeout_seconds: float) -> ResourceLimits:
    capped = min(float(attempt_timeout_seconds), 600.0)
    return ResourceLimits(
        memory_mb=base_limits.memory_mb,
        pids_limit=base_limits.pids_limit,
        cpus=base_limits.cpus,
        timeout_seconds=capped,
        output_limit_bytes=base_limits.output_limit_bytes,
    )


def _translate_agent_result(result: AgentExecutionResult, *, audit_path: Path) -> dict:
    denial = _read_gateway_audit_denial(audit_path)
    if denial is not None:
        return {
            'status': 'POLICY_VIOLATION',
            'summary': f'Gateway de inferência bloqueou operação não autorizada ({denial}).',
        }
    if not isinstance(result, AgentExecutionResult):
        return {
            'status': 'ERROR',
            'summary': 'Adaptador retornou objeto inválido fora de AgentExecutionResult.',
        }
    if not result.config_integrity_ok or result.reason_code == 'CONFIG_INTEGRITY_VIOLATION':
        return {
            'status': 'INTEGRITY_VIOLATION',
            'summary': 'Violação de integridade E4 na configuração do adaptador.',
        }
    if result.reason_code == 'CONTAINER_TIMEOUT':
        return {
            'status': 'TIMEOUT',
            'summary': 'Execução do adaptador excedeu o limite de tempo do contêiner.',
        }
    if result.reason_code in ('E3_ZERO_TOOLS_VIOLATION', 'POLICY_VIOLATION', 'GATEWAY_POLICY_VIOLATION'):
        return {
            'status': 'POLICY_VIOLATION',
            'summary': f'Violação de política detectada no adaptador ({result.reason_code}).',
        }
    if result.ok and result.reason_code == 'AGENT_RUN_OK':
        return {
            'status': 'COMPLETED',
            'summary': f'Execução do adaptador {result.adapter_name} concluída.',
        }
    op_failure = _read_gateway_audit_operational_failure(audit_path)
    if op_failure is not None:
        gw_verdict, retry_after = op_failure
        retry_suffix = f'; retry_after={retry_after}s' if retry_after is not None else ''
        return {
            'status': 'ERROR',
            'summary': f'Falha na execução do adaptador ({result.reason_code}; gateway={gw_verdict}{retry_suffix}).',
        }
    return {
        'status': 'ERROR',
        'summary': f'Falha na execução do adaptador ({result.reason_code}).',
    }


def _workspace_artifact_digest(workspace: Path) -> str:
    files_map = scan_worktree_physical(workspace)
    return hashlib.sha256(_canonical_json_bytes(files_map)).hexdigest()


class PlanOrchestrator:
    """Conduz plano de tickets materializado em v10 até F-05, promoção e smoke B3.4."""

    def __init__(
        self,
        *,
        core_service: CoreService,
        trust_store: TrustStore,
        git_dir: Path | str,
        workspace: Path | str,
        runtime_manager: RuntimeManager | None = None,
        executor: TrustedExecutor | None = None,
        smoke_runner: SmokeRunner | None = None,
        clock: Callable[[], float] = time.monotonic,
        env_probes: Mapping | None = None,
        manifest_path: Path | None = None,
        opencode_manifest_path: Path | None = None,
        doctor_adapters: tuple[str, ...] | list[str] | None = None,
        adapter_runners: Mapping[str, Callable[..., AgentExecutionResult]] | None = None,
        managed_local_git: bool = False,
    ):
        if type(managed_local_git) is not bool:
            raise PlanOrchestrationError('managed_local_git exige um booleano.')
        self.managed_local_git = managed_local_git
        self.core_service = core_service
        self.trust_store = trust_store
        self.git_dir = Path(git_dir)
        self.workspace = Path(workspace)
        self.runtime_manager = runtime_manager or RuntimeManager()
        self.executor = executor or TrustedExecutor(
            core_service=core_service,
            trust_store=trust_store,
            runtime_manager=self.runtime_manager,
        )
        self.smoke_runner = smoke_runner or SmokeRunner(
            core_service=core_service,
            trust_store=trust_store,
            runtime_manager=self.runtime_manager,
        )
        self.clock = clock
        self.env_probes = env_probes
        self.manifest_path = manifest_path
        self.opencode_manifest_path = opencode_manifest_path
        self.doctor_adapters = doctor_adapters
        self.adapter_runners = dict(adapter_runners) if adapter_runners is not None else None

    def _blocked_result(
        self,
        *,
        ref: Mapping[str, str],
        approval_revision: int,
        plan_sha256: str,
        category: str,
        reason_code: str,
        what_happened: str,
        why_it_matters: str,
        what_was_verified: str,
        safe_next_action: str,
        severity: str = 'error',
        ticket_id: str | None = None,
        run_id: str | None = None,
        run_revision: int | None = None,
        adapter: str | None = None,
        attempts: Sequence[Mapping[str, object]] = (),
        integration_run_id: str | None = None,
        integration_run_revision: int | None = None,
        artifact_digest: str | None = None,
        commit_sha: str | None = None,
        explanation: Mapping[str, object] | None = None,
    ) -> PlanOrchestrationResult:
        card = dict(explanation) if explanation is not None else make_explanation(
            category=category,
            reason_code=reason_code,
            what_happened=what_happened,
            why_it_matters=why_it_matters,
            what_was_verified=what_was_verified,
            safe_next_action=safe_next_action,
            severity=severity,
        )
        return PlanOrchestrationResult(
            status='PLAN_BLOCKED',
            change_id=ref['change_id'],
            spec_version=ref['spec_version'],
            spec_sha256=ref['spec_sha256'],
            approval_revision=approval_revision,
            plan_sha256=plan_sha256,
            reason_code=str(card.get('reason_code') or reason_code),
            requires_independent_review=False,
            ticket_id=ticket_id,
            run_id=run_id,
            run_revision=run_revision,
            adapter=adapter,
            attempts=tuple(attempts),
            integration_run_id=integration_run_id,
            integration_run_revision=integration_run_revision,
            artifact_digest=artifact_digest,
            commit_sha=commit_sha,
            explanation=card,
        )

    def _safe_block_in_progress(
        self,
        run_id: str,
        run_revision: int,
        *,
        category: str,
        reason_code: str,
        reason: str,
        next_action: str,
    ) -> None:
        self.core_service.block_v4(
            run_id,
            run_revision,
            f'orch-block:{run_id}:{run_revision}',
            category=category,
            reason_code=reason_code,
            reason=reason,
            next_action=next_action,
            actor_route='CORE_LOCAL',
        )

    def _conformant_adapters(self) -> tuple[str, ...]:
        report = self.core_service.doctor(
            store_dir=self.trust_store.root,
            env_probes=self.env_probes,
            manifest_path=self.manifest_path,
            opencode_manifest_path=self.opencode_manifest_path,
            adapters=self.doctor_adapters,
        )
        if report['overall_status'] == 'NOT_READY':
            raise HandoffError(
                'Preflight retornou NOT_READY; seleção de adaptador bloqueada (fail-closed).',
                reason_code='NO_CONFORMANT_ADAPTER',
            )
        rt_check = next((c for c in report['checks'] if c['id'] == 'runtime_components'), {})
        return tuple(rt_check.get('details', {}).get('conformant_adapters', ()))

    def _verify_done_ticket_ready_for_review(self, entry: Mapping) -> tuple[bool, object, str | None]:
        run = entry['run']
        contract = entry['contract']
        if run.has_unknown_pendencies:
            return False, None, 'UNKNOWN_PENDENCY_ACTIVE'
        complete_ev = next((ev for ev in reversed(run.events) if ev.operation == 'COMPLETE_RUN'), None)
        if complete_ev is None or not complete_ev.evidence_id:
            return False, None, 'HANDOFF_INTEGRITY_VIOLATION'
        try:
            at = completion_evidence(run, contract, complete_ev.evidence_id)
            snap = verified_snapshot(run, {'contract': contract, 'contract_sha256': entry['contract_sha256']}, at, self.trust_store)
        except (CoreError, TrustStoreError):
            return False, None, 'HANDOFF_EVIDENCE_MISMATCH'
        if not run.checkpoints:
            return False, None, 'HANDOFF_PRECONDITION_FAILED'
        latest = run.checkpoints[-1]
        if (latest.run_revision != run.revision
                or latest.has_unknown_pendencies
                or not (latest.base_commit_sha and latest.head_commit_sha and latest.worktree_snapshot_sha256)
                or latest.head_commit_sha != snap['commit_sha']
                or snap['at_evidence_sha256'] not in latest.evidence_hashes):
            return False, None, 'HANDOFF_INTEGRITY_VIOLATION'
        return True, at, None

    def _verify_predecessors_for_dependent(
        self,
        *,
        ticket: Mapping,
        tickets_by_id: Mapping[str, Mapping],
        clean: Mapping,
    ) -> tuple[str, str | None]:
        predecessors: list[dict] = []
        for prior_id in sorted(ticket['depends_on']):
            prior_entry = tickets_by_id[prior_id]
            prior_run = prior_entry['run']
            acc = prior_entry['acceptance']
            if acc is None or prior_run.state != 'DONE':
                raise HandoffError(
                    f'HANDOFF_PRECONDITION_FAILED: predecessora {prior_id} sem aceite oficial concluído.',
                    reason_code='HANDOFF_PRECONDITION_FAILED',
                )
            if prior_run.has_unknown_pendencies:
                raise HandoffError(
                    f'UNKNOWN_PENDENCY_ACTIVE: predecessora {prior_id} possui pendência UNKNOWN ativa.',
                    reason_code='UNKNOWN_PENDENCY_ACTIVE',
                )
            if not prior_run.checkpoints:
                raise HandoffError(
                    f'HANDOFF_PRECONDITION_FAILED: predecessora {prior_id} sem checkpoint F-03.',
                    reason_code='HANDOFF_PRECONDITION_FAILED',
                )
            ckpt = prior_run.checkpoints[-1]
            if (ckpt.run_revision != acc['run_revision']
                    or ckpt.has_unknown_pendencies
                    or not (ckpt.base_commit_sha and ckpt.head_commit_sha and ckpt.worktree_snapshot_sha256)
                    or ckpt.head_commit_sha != acc['commit_sha']
                    or acc['at_evidence_sha256'] not in ckpt.evidence_hashes):
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: checkpoint F-03 da predecessora {prior_id} inválido.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
            predecessors.append({
                'ticket_id': prior_id,
                'run': prior_run,
                'checkpoint': ckpt,
                'acceptance': acc,
                'attempts': prior_entry['attempts'],
            })

        _verify_predecessors_worktree(self.git_dir, self.workspace, dict(clean), predecessors)
        matched = [
            item for item in predecessors
            if item['checkpoint'].head_commit_sha == clean['head_commit_sha']
            and item['checkpoint'].worktree_snapshot_sha256 == clean['worktree_snapshot_sha256']
        ]
        matched_sorted = sorted(
            matched,
            key=lambda item: (item['attempts'][-1]['id'] if item['attempts'] else -1, item['ticket_id']),
        )
        chosen = matched_sorted[-1]
        attempts = chosen['attempts']
        if not attempts:
            raise HandoffError(
                f"HANDOFF_PRECONDITION_FAILED: predecessora {chosen['ticket_id']} sem tentativa persistida para determinar from_adapter.",
                reason_code='HANDOFF_PRECONDITION_FAILED',
            )
        return str(attempts[-1]['adapter']), None

    def _restore_worktree_to_base(self, base_commit_sha: str) -> None:
        require_unmanaged_head(self.git_dir, self.workspace)
        _run_git_core(self.git_dir, self.workspace, ['reset', '--hard', base_commit_sha])
        _run_git_core(self.git_dir, self.workspace, ['clean', '-fdx'])
        clean = verify_worktree_clean(self.git_dir, self.workspace)
        if clean['head_commit_sha'] != base_commit_sha:
            raise PlanOrchestrationError(
                f'Falha ao restaurar HEAD para o commit base {base_commit_sha} após bloqueio.'
            )

    def _run_adapter_once(
        self,
        *,
        adapter_name: str,
        run_id: str,
        run_revision: int,
        ticket_id: str,
        attempt: int,
        prompt: str,
        effective_tools: tuple[str, ...],
        step_limits: ResourceLimits,
        previous_failure: Mapping[str, object] | None,
        gateway_config_factory: Callable[..., GatewayConfig] | None,
    ) -> dict:
        pol_sha = policy_v2_sha256()
        audit_path = self.trust_store.audit_path_for(f'{run_id}-r{run_revision}-{adapter_name}-a{attempt}')

        if gateway_config_factory is not None:
            gw_config = gateway_config_factory(
                run_id=run_id,
                run_revision=run_revision,
                ticket_id=ticket_id,
                adapter=adapter_name,
                attempt=attempt,
                previous_failure=dict(previous_failure) if previous_failure is not None else None,
                allowed_tools=effective_tools,
                policy_sha256=pol_sha,
                audit_path=audit_path,
                prompt=prompt,
            )
        elif self.adapter_runners is not None:
            gw_config = GatewayConfig(
                run_id=run_id,
                policy_sha256=pol_sha,
                audit_path=audit_path,
                backend='stub',
                allowed_models=(DEFAULT_STUB_MODEL,),
                allow_tools=bool(effective_tools),
                allowed_tool_names=effective_tools,
            )
        else:
            raise PlanOrchestrationError('gateway_config_factory é obrigatório para acionar adaptador isolado.')

        if not isinstance(gw_config, GatewayConfig):
            return {'status': 'POLICY_VIOLATION', 'summary': 'gateway_config_factory retornou objeto inválido.'}
        if (gw_config.run_id != run_id
                or gw_config.policy_sha256 != pol_sha
                or gw_config.allow_tools != bool(effective_tools)
                or tuple(gw_config.allowed_tool_names) != effective_tools):
            return {
                'status': 'POLICY_VIOLATION',
                'summary': 'Configuração do Gateway diverge da política ou allowed_tools do ticket.',
            }
        try:
            audit_resolved = Path(gw_config.audit_path).resolve()
            audit_root = (self.trust_store.root / 'audit').resolve()
            if not audit_resolved.is_relative_to(audit_root):
                return {
                    'status': 'POLICY_VIOLATION',
                    'summary': 'audit_path do Gateway fora da TrustStore protegida.',
                }
        except OSError:
            return {'status': 'POLICY_VIOLATION', 'summary': 'audit_path do Gateway inválido.'}

        if gw_config.backend in PAID_BACKENDS:
            budget_path = self.trust_store.audit_path_for(run_id).with_suffix('.inference-budget.sqlite3')
            gw_config = replace(gw_config, budget_path=budget_path)

        runner = None
        if self.adapter_runners is not None and adapter_name in self.adapter_runners:
            runner = self.adapter_runners[adapter_name]
        elif adapter_name == 'pi':
            runner = PiAdapter(runtime_manager=self.runtime_manager).run
        elif adapter_name == 'opencode':
            runner = OpenCodeAdapter(runtime_manager=self.runtime_manager).run
        else:
            return {'status': 'ERROR', 'summary': f'Adaptador não suportado: {adapter_name}.'}

        try:
            with InferenceGateway(gw_config) as gw:
                kwargs = {
                    'workspace': self.workspace,
                    'gateway': gw,
                    'profile': 'developer_python_stdlib',
                    'prompt': prompt,
                    'model': gw_config.allowed_models[0] if gw_config.allowed_models else DEFAULT_STUB_MODEL,
                    'limits': step_limits,
                    'forbidden_rw_roots': (self.trust_store.root, self.git_dir),
                    'allowed_tools': effective_tools,
                }
                if adapter_name == 'pi' and gw_config.backend not in ('stub', 'local_discovery'):
                    kwargs['max_output_tokens'] = min(gw_config.max_output_tokens, 16384)
                result = runner(**kwargs)
        except GatewayError as exc:
            return {'status': 'POLICY_VIOLATION', 'summary': f'Gateway recusou execução: {exc}'}
        except RuntimeIsolationError as exc:
            msg = str(exc)
            if any(tok in msg for tok in ('IMAGE_DIGEST_', 'proibida', 'sobrepondo', 'Montagem')):
                return {'status': 'POLICY_VIOLATION', 'summary': f'Violação de isolamento do runtime: {msg}'}
            return {'status': 'ERROR', 'summary': f'Falha no Runtime Manager: {msg}'}

        return _translate_agent_result(result, audit_path=Path(gw_config.audit_path))

    def _plan_git_ids(
        self,
        ref: Mapping[str, str],
        revision: int,
        digest: str,
        tickets: Sequence[Mapping],
    ) -> tuple[str, str]:
        identity = {field: ref[field] for field in ('change_id', 'spec_version', 'spec_sha256')}
        identity.update(approval_revision=revision, plan_sha256=digest)
        bindings = {entry['ticket']['id']: entry['run'].run_id for entry in tickets}
        return (
            hashlib.sha256(_canonical_json_bytes(identity)).hexdigest(),
            hashlib.sha256(_canonical_json_bytes(bindings)).hexdigest(),
        )

    def _verify_managed_ticket_chain(
        self,
        tickets: Sequence[Mapping],
        *,
        base_sha: str,
        allow_interrupted: bool = False,
    ) -> tuple[str, str | None, str | None]:
        # O id global das tentativas ordena os tickets mesmo em DAGs com
        # raízes independentes. Tentativas revertidas não avançam a ponta.
        expected = base_sha
        expected_snapshot = None
        step_base = None
        for entry in sorted(tickets, key=lambda t: t['attempts'][-1]['id'] if t['attempts'] else -1):
            run = entry['run']
            last = entry['attempts'][-1] if entry['attempts'] else None
            if run.state == 'DONE':
                ok, evidence, _ = self._verify_done_ticket_ready_for_review(entry)
                if (not ok or not last or last['outcome'] != 'VERIFIED_PASS'
                        or run.checkpoints[-1].base_commit_sha != expected
                        or last['evidence_sha256'] != evidence.evidence_sha256
                        or (entry['acceptance'] and entry['acceptance']['commit_sha'] != evidence.commit_sha)):
                    raise HandoffError('Checkpoint ou tentativa incompatível com o plano.')
                expected = evidence.commit_sha
                expected_snapshot = run.checkpoints[-1].worktree_snapshot_sha256
            elif (allow_interrupted and run.state == 'IN_PROGRESS' and last
                  and last['run_revision'] == run.revision and last['outcome'] == 'VERIFIED_PASS'):
                # Queda entre a persistência de VERIFIED_PASS e COMPLETE_RUN.
                evidence = next((ev for ev in run.evidence_refs
                                 if ev.evidence_sha256 == last['evidence_sha256']
                                 and ev.kind == 'AT_RESULT' and ev.verdict == 'PASS'
                                 and ev.collector_route == 'TRUSTED_EXECUTOR'
                                 and ev.at_version == entry['contract']['at_version']), None)
                if not evidence:
                    raise HandoffError('Tentativa interrompida sem evidência oficial correspondente.')
                # HEAD^ pode ser uma tentativa rejeitada ou nem existir.
                step_base = expected
                expected = evidence.commit_sha
                expected_snapshot = None
            elif not allow_interrupted:
                raise HandoffError('Todos os tickets devem estar concluídos para validar a cadeia do plano.')
        return expected, expected_snapshot, step_base

    def _plan_branch(self, ref, revision, digest, snapshot) -> PlanBranch | None:
        if not self.managed_local_git:
            require_unmanaged_head(self.git_dir, self.workspace)
            return None

        tickets = snapshot['tickets']
        plan_id, runs_id = self._plan_git_ids(ref, revision, digest, tickets)
        branch = PlanBranch(self.git_dir, self.workspace, plan_id, runs_id)
        if not branch.active:
            if _has_plan_activity(snapshot):
                raise HandoffError('Plano em andamento sem vínculo Git. Adoção recusada.')
            return branch

        expected, expected_snapshot, step_base = self._verify_managed_ticket_chain(
            tickets, base_sha=branch.base, allow_interrupted=True,
        )
        if step_base is not None:
            branch.step_base = step_base

        clean = verify_worktree_clean(self.git_dir, self.workspace)
        if (branch.tip != expected or clean['head_commit_sha'] != expected
                or (expected_snapshot and clean['worktree_snapshot_sha256'] != expected_snapshot)
                or _run_git_core(self.git_dir, self.workspace,
                                 ['merge-base', '--is-ancestor', branch.base, expected], check=False).returncode):
            raise HandoffError('A ponta da branch não corresponde ao histórico persistido do plano.')
        return branch

    def _run_ticket_step(
        self,
        *,
        ref: Mapping[str, str],
        approval_revision: int,
        plan_sha256: str,
        target: Mapping,
        branch: PlanBranch | None,
        tickets_by_id: Mapping[str, Mapping],
        budget: ExecutionBudget,
        stack_profile: str,
        allowed_tools_by_adapter: Mapping[str, Sequence[str]] | None,
        context_refs_by_ticket: Mapping[str, Mapping] | None,
        gateway_config_factory: Callable[..., GatewayConfig] | None,
        developer_limits: ResourceLimits | None,
    ) -> PlanOrchestrationResult:
        ticket = target['ticket']
        ticket_id = ticket['id']
        run = target['run']
        contract = target['contract']
        contract_sha256 = target['contract_sha256']

        if run.state == 'DONE':
            ok_done, at_ev, err_code = self._verify_done_ticket_ready_for_review(target)
            if not ok_done:
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code=err_code or 'HANDOFF_INTEGRITY_VIOLATION',
                    what_happened=f'O ticket {ticket_id} está DONE, mas falhou na revalidação F-04/F-03.',
                    why_it_matters='Evidências e checkpoints F-03 não podem estar ausentes ou adulterados antes do aceite.',
                    what_was_verified='Revalidação do ledger v4 e da TrustStore para o ticket concluído.',
                    safe_next_action='Inspecione o ledger e a TrustStore antes de prosseguir.',
                    ticket_id=ticket_id, run_id=run.run_id, run_revision=run.revision,
                    attempts=target['attempts'],
                )
            try:
                clean_done = verify_worktree_clean(self.git_dir, self.workspace)
            except HandoffError as exc:
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code=exc.reason_code,
                    what_happened=f'Worktree sujo antes de retomar revisão do ticket {ticket_id}: {exc}',
                    why_it_matters='O worktree gerenciado precisa estar íntegro e limpo enquanto aguarda revisão F-02.',
                    what_was_verified='Verificação física e Git do worktree externo.',
                    safe_next_action='Restaure o worktree limpo correspondente ao checkpoint F-03 antes de continuar.',
                    ticket_id=ticket_id, run_id=run.run_id, run_revision=run.revision,
                    attempts=target['attempts'],
                )
            latest_ckpt = run.checkpoints[-1]
            if (clean_done['head_commit_sha'] != latest_ckpt.head_commit_sha
                    or clean_done['worktree_snapshot_sha256'] != latest_ckpt.worktree_snapshot_sha256):
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code='HANDOFF_INTEGRITY_VIOLATION',
                    what_happened=f'Worktree diverge do checkpoint F-03 do ticket {ticket_id} em DONE.',
                    why_it_matters='O worktree precisa coincidir com o commit e snapshot avaliados antes da revisão F-02.',
                    what_was_verified='Comparação de HEAD e snapshot físico com o checkpoint F-03 registrado.',
                    safe_next_action='Restaure o worktree exatamente para o checkpoint F-03 do ticket.',
                    ticket_id=ticket_id, run_id=run.run_id, run_revision=run.revision,
                    attempts=target['attempts'],
                )
            last_adapter = target['attempts'][-1]['adapter'] if target['attempts'] else None
            return PlanOrchestrationResult(
                status='AWAITING_INDEPENDENT_REVIEW',
                change_id=ref['change_id'],
                spec_version=ref['spec_version'],
                spec_sha256=ref['spec_sha256'],
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                reason_code='F04_VERIFIED_AWAITING_F02',
                requires_independent_review=True,
                ticket_id=ticket_id,
                run_id=run.run_id,
                run_revision=run.revision,
                adapter=last_adapter,
                attempts=tuple(target['attempts']),
                at_evidence_id=at_ev.evidence_id,
                at_evidence_sha256=at_ev.evidence_sha256,
                artifact_digest=at_ev.artifact_digest,
                commit_sha=at_ev.commit_sha,
            )

        if run.state == 'BLOCKED':
            card = explain_run_block(run)
            assert card is not None
            last_adapter = target['attempts'][-1]['adapter'] if target['attempts'] else None
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category=card['category'], reason_code=card['reason_code'],
                what_happened=card['what_happened'], why_it_matters=card['why_it_matters'],
                what_was_verified=card['what_was_verified'], safe_next_action=card['safe_next_action'],
                severity=card.get('severity', 'error'),
                ticket_id=ticket_id, run_id=run.run_id, run_revision=run.revision,
                adapter=last_adapter, attempts=target['attempts'], explanation=card,
            )

        # PENDING or IN_PROGRESS
        try:
            clean = verify_worktree_clean(self.git_dir, self.workspace)
        except HandoffError as exc:
            if run.state == 'IN_PROGRESS':
                self._safe_block_in_progress(
                    run.run_id, run.revision,
                    category='POLICY_VIOLATION', reason_code=exc.reason_code,
                    reason=f'Worktree sujo ou inválido antes de retomar o ticket {ticket_id}.',
                    next_action='Restaure o worktree limpo e execute UNBLOCK_RUN antes de nova tentativa.',
                )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION', reason_code=exc.reason_code,
                what_happened=f'Worktree gerenciado não está limpo para o ticket {ticket_id}: {exc}',
                why_it_matters='O Core não inicia nem retoma tickets com alterações não rastreadas ou arquivos proibidos.',
                what_was_verified='Conferência física 1:1 com git ls-files e varredura O_NOFOLLOW.',
                safe_next_action='Limpe ou restaure o worktree antes de retomar a execução do plano.',
                ticket_id=ticket_id, run_id=run.run_id,
                run_revision=(run.revision + 1 if run.state == 'IN_PROGRESS' else run.revision),
                attempts=target['attempts'],
            )

        # Recuperação de crash em IN_PROGRESS se já houver tentativas na revisão atual
        if run.state == 'IN_PROGRESS':
            rev_attempts = [a for a in target['attempts'] if a['run_revision'] == run.revision]
            if rev_attempts:
                last = rev_attempts[-1]
                if last['outcome'] == 'VERIFIED_PASS':
                    matching_at = [
                        ev for ev in run.evidence_refs
                        if ev.kind == 'AT_RESULT'
                        and ev.verdict == 'PASS'
                        and ev.collector_route == 'TRUSTED_EXECUTOR'
                        and ev.evidence_sha256 == last['evidence_sha256']
                        and ev.at_version == contract['at_version']
                        and ev.commit_sha == clean['head_commit_sha']
                    ]
                    if matching_at:
                        at_ev = matching_at[-1]
                        self.executor.complete_verified_run(
                            run.run_id,
                            expected_revision=run.revision,
                            request_id=f'orch-complete:{run.run_id}:{run.revision}',
                            evidence_id=at_ev.evidence_id,
                            artifact_digest=at_ev.artifact_digest,
                            at_version=contract['at_version'],
                        )
                        if branch is not None:
                            base_sha = branch.step_base
                        elif ticket['depends_on']:
                            prior_candidates = [
                                tickets_by_id[p_id] for p_id in ticket['depends_on']
                            ]
                            prior_candidates.sort(
                                key=lambda entry: (
                                    entry['attempts'][-1]['id'] if entry['attempts'] else -1,
                                    entry['ticket']['id'],
                                )
                            )
                            base_sha = prior_candidates[-1]['acceptance']['commit_sha']
                        else:
                            parent = _run_git_core(
                                self.git_dir, self.workspace, ['rev-parse', '--verify', 'HEAD^'], check=False,
                            )
                            base_sha = (
                                parent.stdout.strip()
                                if parent.returncode == 0 and parent.stdout.strip()
                                else clean['head_commit_sha']
                            )
                        self.core_service.record_checkpoint(
                            run.run_id,
                            expected_revision=run.revision + 1,
                            request_id=f'orch-ckpt:{run.run_id}:{run.revision + 1}',
                            last_confirmed_step=f'ticket_{ticket_id}_f04_verified',
                            base_commit_sha=base_sha,
                            head_commit_sha=clean['head_commit_sha'],
                            worktree_snapshot_sha256=clean['worktree_snapshot_sha256'],
                            evidence_hashes=(at_ev.evidence_sha256,),
                            external_idempotency_keys=(f'orch-ticket:{run.run_id}:{run.revision}',),
                            unknown_pendencies=(),
                        )
                        return PlanOrchestrationResult(
                            status='AWAITING_INDEPENDENT_REVIEW',
                            change_id=ref['change_id'],
                            spec_version=ref['spec_version'],
                            spec_sha256=ref['spec_sha256'],
                            approval_revision=approval_revision,
                            plan_sha256=plan_sha256,
                            reason_code='F04_VERIFIED_AWAITING_F02',
                            requires_independent_review=True,
                            ticket_id=ticket_id,
                            run_id=run.run_id,
                            run_revision=run.revision + 1,
                            adapter=last['adapter'],
                            attempts=tuple(target['attempts']),
                            at_evidence_id=at_ev.evidence_id,
                            at_evidence_sha256=at_ev.evidence_sha256,
                            artifact_digest=at_ev.artifact_digest,
                            commit_sha=at_ev.commit_sha,
                        )
                self._safe_block_in_progress(
                    run.run_id, run.revision,
                    category='FUNCTIONAL_FAILURE',
                    reason_code='RUN_INTERRUPTED_RECOVERY',
                    reason=f'A rodada {run.revision} do ticket {ticket_id} foi interrompida após registrar tentativas parciais.',
                    next_action='Execute UNBLOCK_RUN após revisar o estado do worktree para iniciar nova rodada.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='FUNCTIONAL_FAILURE', reason_code='RUN_INTERRUPTED_RECOVERY',
                    what_happened=f'A execução do ticket {ticket_id} foi interrompida antes da conclusão ou bloqueio oficial.',
                    why_it_matters='O Core não reutiliza tentativas parciais de uma rodada interrompida.',
                    what_was_verified='Tentativas persistidas encontradas para a revisão IN_PROGRESS atual.',
                    safe_next_action='Revise o histórico de tentativas e desbloqueie a execução para iniciar nova rodada.',
                    ticket_id=ticket_id, run_id=run.run_id, run_revision=run.revision + 1,
                    adapter=last['adapter'], attempts=target['attempts'],
                )

        # Seleção de adaptador ADR-026 + pré-checagens de handoff ANTES de START_RUN
        ticket_ctx_refs = (context_refs_by_ticket or {}).get(ticket_id)
        try:
            context_items = _validate_context_refs(contract, ticket_ctx_refs)
            if not ticket['depends_on']:
                sel = self.core_service.select_conformant_adapter(
                    store_dir=self.trust_store.root,
                    preference_order=('pi', 'opencode'),
                    env_probes=self.env_probes,
                    manifest_path=self.manifest_path,
                    opencode_manifest_path=self.opencode_manifest_path,
                    adapters=self.doctor_adapters,
                )
                from_adapter = None
                selected_adapter = sel['selected_adapter']
                conformant = None
            else:
                from_adapter, _ = self._verify_predecessors_for_dependent(
                    ticket=ticket, tickets_by_id=tickets_by_id, clean=clean,
                )
                sel = self.core_service.select_conformant_adapter(
                    store_dir=self.trust_store.root,
                    exclude=(from_adapter,),
                    env_probes=self.env_probes,
                    manifest_path=self.manifest_path,
                    opencode_manifest_path=self.opencode_manifest_path,
                    adapters=self.doctor_adapters,
                )
                selected_adapter = sel['selected_adapter']
                conformant = self._conformant_adapters() if self.doctor_adapters is not None else None
        except HandoffError as exc:
            if run.state == 'IN_PROGRESS':
                self._safe_block_in_progress(
                    run.run_id, run.revision,
                    category='POLICY_VIOLATION', reason_code=exc.reason_code,
                    reason=str(exc),
                    next_action='Corrija a conformidade de adaptadores/handoff antes de retomar.',
                )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION', reason_code=exc.reason_code,
                what_happened=str(exc),
                why_it_matters='A política ADR-026 e o handoff F-03 falham fechado sem adaptadores conformes ou continuidade íntegra.',
                what_was_verified='Verificação de pré-condições ADR-026 e continuidade do worktree antes de iniciar o ticket.',
                safe_next_action='Garanta adaptadores conformes (doctor --conformance) e worktree íntegro antes de retomar.',
                ticket_id=ticket_id, run_id=run.run_id,
                run_revision=(run.revision + 1 if run.state == 'IN_PROGRESS' else run.revision),
                attempts=target['attempts'],
            )

        if self.adapter_runners is None and gateway_config_factory is None:
            raise PlanOrchestrationError('gateway_config_factory é obrigatório para acionar adaptador isolado.')

        if allowed_tools_by_adapter and selected_adapter in allowed_tools_by_adapter:
            effective_tools = tuple(allowed_tools_by_adapter[selected_adapter])
        elif selected_adapter in DEFAULT_ADAPTER_ALLOWED_TOOLS:
            effective_tools = DEFAULT_ADAPTER_ALLOWED_TOOLS[selected_adapter]
        else:
            effective_tools = ('read', 'write', 'edit')

        if branch is not None:
            if clean['head_commit_sha'] != branch.tip:
                raise HandoffError('A ponta mudou após a verificação inicial.')
            branch.activate()

        if run.state == 'PENDING':
            self.core_service.start(
                run.run_id,
                run.revision,
                f'orch-start:{run.run_id}:{run.revision}',
                actor_route='CORE_LOCAL',
                trust_store=self.trust_store,
            )
            run = self.core_service.show(run.run_id)

        run_revision = run.revision
        base_commit_sha = clean['head_commit_sha']

        if not ticket['depends_on']:
            ws_files = sorted(scan_worktree_physical(self.workspace).keys())
            base_prompt = _render_root_ticket_prompt(
                ticket=ticket, contract=contract, context_items=context_items,
                workspace_files=ws_files,
            )
        else:
            try:
                assert from_adapter is not None
                packet = build_managed_handoff_packet(
                    core_service=self.core_service,
                    trust_store=self.trust_store,
                    run_id=run.run_id,
                    git_dir=self.git_dir,
                    workspace=self.workspace,
                    from_adapter=from_adapter,
                    to_adapter=selected_adapter,
                    allowed_tools=effective_tools,
                    context_refs=ticket_ctx_refs,
                    conformant_adapters=conformant,
                    env_probes=self.env_probes,
                    manifest_path=self.manifest_path,
                    opencode_manifest_path=self.opencode_manifest_path,
                )
                verify_managed_handoff_packet(packet)
                base_prompt = render_managed_handoff_prompt(packet)
            except HandoffError as exc:
                self._safe_block_in_progress(
                    run.run_id, run_revision,
                    category='POLICY_VIOLATION', reason_code=exc.reason_code,
                    reason=str(exc),
                    next_action='Verifique o pacote de handoff F-03 e execute UNBLOCK_RUN antes de retomar.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code=exc.reason_code,
                    what_happened=str(exc),
                    why_it_matters='Handoff entre tickets exige continuidade F-03 verificada e troca de adaptador distinta.',
                    what_was_verified='Validação do pacote de handoff gerenciado após início da execução.',
                    safe_next_action='Corrija a violação de handoff e execute UNBLOCK_RUN antes de retomar.',
                    ticket_id=ticket_id, run_id=run.run_id, run_revision=run_revision + 1,
                    adapter=selected_adapter, attempts=target['attempts'],
                )

        exec_spec = TicketExecutionSpec(
            run_id=run.run_id,
            ticket_id=ticket_id,
            contract_sha256=contract_sha256,
            at_sha256=contract['at_manifest_sha256'],
        )

        base_limits = developer_limits or (
            DEFAULT_OPENCODE_LIMITS if selected_adapter == 'opencode' else DEFAULT_DEVELOPER_LIMITS
        )
        verify_meta: dict[int, dict] = {}

        def _guard_write() -> None:
            if branch is None:
                require_unmanaged_head(self.git_dir, self.workspace)
                return
            branch.validate()
            current = self.core_service.plan_execution_snapshot(
                ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
            )['tickets_by_id'][ticket_id]
            if (current['run'].run_id != run.run_id or current['run'].revision != run_revision
                    or current['run'].state != 'IN_PROGRESS' or current['contract_sha256'] != contract_sha256):
                raise HandoffError('A autorização do ticket mudou durante a execução.')

        def _restore() -> None:
            _guard_write()
            if branch is None:
                self._restore_worktree_to_base(base_commit_sha)
            else:
                branch.restore(base_commit_sha)
                if verify_worktree_clean(self.git_dir, self.workspace)['head_commit_sha'] != base_commit_sha:
                    raise HandoffError('Restauração da branch incompleta.')

        def _integrity_check() -> dict:
            try:
                _guard_write()
                bound = self.core_service.managed_verification_contract(
                    run.run_id, expected_revision=run_revision,
                )
                if bound is None:
                    return {'intact': False}
                verify_contract_seal(bound['contract'], self.trust_store)
                scan_worktree_physical(self.workspace)
                return {
                    'intact': True,
                    'contract_sha256': bound['contract_sha256'],
                    'at_sha256': bound['contract']['at_manifest_sha256'],
                }
            except (CoreError, TrustStoreError, OSError):
                return {'intact': False}

        def _agent_step(attempt: int, previous_failure: Mapping[str, object] | None, attempt_timeout_s: float) -> dict:
            auth = self.core_service.authorize_agent_execution(
                run.run_id,
                store_dir=self.trust_store.root,
                adapter=selected_adapter,
                env_probes=self.env_probes,
                manifest_path=self.manifest_path,
                opencode_manifest_path=self.opencode_manifest_path,
                adapters=self.doctor_adapters,
            )
            if auth.get('decision') != 'ALLOW':
                return {
                    'status': 'POLICY_VIOLATION',
                    'summary': f"Política v2 recusou EXECUTE_AGENT ({auth.get('reason_code')}).",
                }
            step_limits = _cap_developer_limits(base_limits, attempt_timeout_s)
            prompt = _append_previous_failure_prompt(base_prompt, previous_failure)
            return self._run_adapter_once(
                adapter_name=selected_adapter,
                run_id=run.run_id,
                run_revision=run_revision,
                ticket_id=ticket_id,
                attempt=attempt,
                prompt=prompt,
                effective_tools=effective_tools,
                step_limits=step_limits,
                previous_failure=previous_failure,
                gateway_config_factory=gateway_config_factory,
            )

        def _verify_step(attempt: int) -> dict:
            _guard_write()
            snap = commit_handoff_snapshot(
                self.git_dir, self.workspace, branch=branch, message=f'udh: {ticket_id} attempt {attempt}',
            )
            commit_sha = snap['head_commit_sha']
            worktree_snap_sha = snap['worktree_snapshot_sha256']
            art = self.trust_store.promote_artifact(
                self.workspace,
                stack_profile=stack_profile,
                commit_sha=commit_sha,
            )
            artifact_digest = art['artifact_digest']
            ev_res = self.executor.verify_run(
                run.run_id,
                request_id=f'orch-f04:{run.run_id}:{run_revision}:{attempt}',
                artifact_digest=artifact_digest,
                at_version=contract['at_version'],
                commit_sha=commit_sha,
                use_artifact_image=True,
            )
            evidence = ev_res['evidence']
            report = ev_res['report']
            evidence_sha256 = evidence['evidence_sha256']
            verify_meta[attempt] = {
                'evidence_id': evidence['evidence_id'],
                'evidence_sha256': evidence_sha256,
                'artifact_digest': artifact_digest,
                'commit_sha': commit_sha,
                'worktree_snapshot_sha256': worktree_snap_sha,
            }
            verdict = report['verdict']
            rc = str(report.get('reason_code') or '')
            if verdict == 'PASS':
                return {
                    'verdict': 'PASS',
                    'contract_sha256': contract_sha256,
                    'at_sha256': contract['at_manifest_sha256'],
                    'evidence_sha256': evidence_sha256,
                    'summary': f"Verificação F-04 aprovada ({report.get('tests_run', 0)} testes).",
                }
            if verdict == 'FAIL':
                expected_t = set(report.get('expected_tests') or ())
                passed_t = set(report.get('passed_tests') or ())
                failed_checks = sorted(expected_t - passed_t) or ([rc] if rc else ['AT_FAILED'])
                category = 'POLICY_VIOLATION' if rc in _F05_POLICY_REASON_CODES else 'FUNCTIONAL_FAILURE'
                return {
                    'verdict': 'FAIL',
                    'category': category,
                    'contract_sha256': contract_sha256,
                    'at_sha256': contract['at_manifest_sha256'],
                    'evidence_sha256': evidence_sha256,
                    'failed_checks': failed_checks,
                    'summary': f'Verificação F-04 falhou ({rc or "AT_FAILED"}).',
                }
            return {
                'verdict': verdict,
                'contract_sha256': contract_sha256,
                'at_sha256': contract['at_manifest_sha256'],
                'evidence_sha256': evidence_sha256,
                'summary': f'Verificação F-04 retornou erro fechado ({rc or verdict}).',
            }

        try:
            loop_result = run_bounded_ticket_loop(
                exec_spec,
                budget,
                integrity_check=_integrity_check,
                agent_step=_agent_step,
                verify_step=_verify_step,
                clock=self.clock,
            )
        except ExecutionLoopError as exc:
            try:
                _restore()
            except (CoreError, OSError) as restore_err:
                self._safe_block_in_progress(
                    run.run_id, run_revision,
                    category='POLICY_VIOLATION',
                    reason_code='WORKTREE_RESTORE_FAILED',
                    reason=f'Erro no loop ({exc}) seguido de falha ao restaurar HEAD: {restore_err}',
                    next_action='Restaure manualmente o worktree para o commit base e execute UNBLOCK_RUN.',
                )
                raise PlanOrchestrationError(
                    f'Falha ao restaurar HEAD para {base_commit_sha} após ExecutionLoopError: {restore_err}'
                ) from restore_err
            self._safe_block_in_progress(
                run.run_id, run_revision,
                category='POLICY_VIOLATION',
                reason_code='EXECUTION_LOOP_CONTRACT_ERROR',
                reason=f'Violação do contrato do loop ADR-014: {exc}',
                next_action='Corrija o relógio/orçamento da execução e execute UNBLOCK_RUN antes de retomar.',
            )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION', reason_code='EXECUTION_LOOP_CONTRACT_ERROR',
                what_happened=f'Violação do contrato do loop de execução ADR-014: {exc}',
                why_it_matters='Sem monotonicidade e orçamento válidos, o Core aborta imediatamente em modo fail-closed.',
                what_was_verified='Validação contínua de relógio e orçamento em run_bounded_ticket_loop.',
                safe_next_action='Corrija a causa e desbloqueie explicitamente a execução antes de retomar.',
                ticket_id=ticket_id, run_id=run.run_id, run_revision=run_revision + 1,
                adapter=selected_adapter, attempts=target['attempts'],
            )

        persisted_round: list[dict] = []
        if loop_result.attempts:
            persisted_round = self.core_service.record_ticket_execution_attempts(
                run.run_id,
                run_revision=run_revision,
                adapter=selected_adapter,
                attempts=loop_result.attempts,
                request_id_prefix=f'orch-attempt:{run.run_id}:{run_revision}',
            )
        all_attempts = self.core_service.list_ticket_execution_attempts(run.run_id)

        if loop_result.status == 'BLOCKED':
            assert loop_result.explanation is not None
            card = dict(loop_result.explanation)
            rc = str(card.get('reason_code') or '')
            if rc in _RESTORABLE_BLOCK_REASON_CODES:
                try:
                    _restore()
                except (CoreError, OSError) as restore_err:
                    self._safe_block_in_progress(
                        run.run_id, run_revision,
                        category='POLICY_VIOLATION',
                        reason_code='WORKTREE_RESTORE_FAILED',
                        reason=f'Bloqueio ({rc}) seguido de falha ao restaurar HEAD para {base_commit_sha}: {restore_err}',
                        next_action='Restaure manualmente o worktree para o commit base e execute UNBLOCK_RUN.',
                    )
                    raise PlanOrchestrationError(
                        f'Falha ao restaurar HEAD para {base_commit_sha} após bloqueio {rc}: {restore_err}'
                    ) from restore_err
            self._safe_block_in_progress(
                run.run_id, run_revision,
                category=str(card['category']),
                reason_code=str(card['reason_code']),
                reason=str(card['what_happened']),
                next_action=str(card['safe_next_action']),
            )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category=str(card['category']),
                reason_code=str(card['reason_code']),
                what_happened=str(card['what_happened']),
                why_it_matters=str(card['why_it_matters']),
                what_was_verified=str(card['what_was_verified']),
                safe_next_action=str(card['safe_next_action']),
                severity=str(card.get('severity', 'error')),
                ticket_id=ticket_id, run_id=run.run_id, run_revision=run_revision + 1,
                adapter=selected_adapter, attempts=all_attempts, explanation=card,
            )

        # AWAITING_INDEPENDENT_REVIEW: concluir DONE + gravar checkpoint F-03 limpo; NUNCA auto-aprovar F-02!
        last_attempt_num = int(persisted_round[-1]['attempt_number'])
        pass_meta = verify_meta[last_attempt_num]
        if pass_meta['evidence_sha256'] != loop_result.final_evidence_sha256:
            raise PlanOrchestrationError('Divergência interna de hash de evidência F-04.')

        self.executor.complete_verified_run(
            run.run_id,
            expected_revision=run_revision,
            request_id=f'orch-complete:{run.run_id}:{run_revision}',
            evidence_id=pass_meta['evidence_id'],
            artifact_digest=pass_meta['artifact_digest'],
            at_version=contract['at_version'],
        )
        self.core_service.record_checkpoint(
            run.run_id,
            expected_revision=run_revision + 1,
            request_id=f'orch-ckpt:{run.run_id}:{run_revision + 1}',
            last_confirmed_step=f'ticket_{ticket_id}_f04_verified',
            base_commit_sha=base_commit_sha,
            head_commit_sha=pass_meta['commit_sha'],
            worktree_snapshot_sha256=pass_meta['worktree_snapshot_sha256'],
            evidence_hashes=(pass_meta['evidence_sha256'],),
            external_idempotency_keys=(f'orch-ticket:{run.run_id}:{run_revision}',),
            unknown_pendencies=(),
        )
        return PlanOrchestrationResult(
            status='AWAITING_INDEPENDENT_REVIEW',
            change_id=ref['change_id'],
            spec_version=ref['spec_version'],
            spec_sha256=ref['spec_sha256'],
            approval_revision=approval_revision,
            plan_sha256=plan_sha256,
            reason_code=loop_result.reason_code,
            requires_independent_review=True,
            ticket_id=ticket_id,
            run_id=run.run_id,
            run_revision=run_revision + 1,
            adapter=selected_adapter,
            attempts=tuple(all_attempts),
            at_evidence_id=pass_meta['evidence_id'],
            at_evidence_sha256=pass_meta['evidence_sha256'],
            artifact_digest=pass_meta['artifact_digest'],
            commit_sha=pass_meta['commit_sha'],
        )

    def _run_integration_stage(
        self,
        *,
        ref: Mapping[str, str],
        approval_revision: int,
        plan_sha256: str,
        tickets: Sequence[Mapping],
        integration: Mapping | None,
        stack_profile: str,
        integrated_at_version: str | None,
        integrated_at_manifest_sha256: str | None,
        smoke_checks: Sequence[SmokeCheck | Mapping] | None,
        smoke_limits: ResourceLimits | None,
        smoke_ready_timeout: float,
        integration_mode: str,
        deliver: bool,
    ) -> PlanOrchestrationResult:
        # 1. Conferir worktree limpo e HEAD coincidindo com topo aceito do DAG (WORKTREE_DIRTY_AFTER_ACCEPTANCE)
        referenced = {dep for entry in tickets for dep in entry['ticket']['depends_on']}
        sink_ids = {entry['ticket']['id'] for entry in tickets if entry['ticket']['id'] not in referenced}
        sink_heads: set[tuple[str, str]] = set()
        accepted_commits: list[str] = []
        for entry in tickets:
            run = entry['run']
            acc = entry['acceptance']
            if acc is None or run.state != 'DONE' or not run.checkpoints:
                raise ConflictError(f"Ticket {entry['ticket']['id']} não possui aceite oficial concluído.")
            ckpt = run.checkpoints[-1]
            if (ckpt.run_revision != acc['run_revision']
                    or ckpt.has_unknown_pendencies
                    or ckpt.head_commit_sha != acc['commit_sha']):
                raise ConflictError(f"Checkpoint F-03 do ticket {entry['ticket']['id']} inconsistente com o aceite.")
            accepted_commits.append(acc['commit_sha'])
            if entry['ticket']['id'] in sink_ids and ckpt.worktree_snapshot_sha256:
                sink_heads.add((acc['commit_sha'], ckpt.worktree_snapshot_sha256))

        dirty_reason: str | None = None
        clean: dict | None = None
        try:
            clean = verify_worktree_clean(self.git_dir, self.workspace)
            head_sha = clean['head_commit_sha']
            snap_sha = clean['worktree_snapshot_sha256']
            if (head_sha, snap_sha) not in sink_heads:
                dirty_reason = 'HEAD ou snapshot do worktree diverge do topo oficialmente aceito do DAG.'
            else:
                for commit_sha in accepted_commits:
                    if commit_sha != head_sha:
                        anc = _run_git_core(
                            self.git_dir,
                            self.workspace,
                            ['merge-base', '--is-ancestor', commit_sha, head_sha],
                            check=False,
                        )
                        if anc.returncode != 0:
                            dirty_reason = f'Commit aceito {commit_sha[:12]} não é ancestral do HEAD atual.'
                            break
        except HandoffError as exc:
            dirty_reason = str(exc)

        if dirty_reason is not None:
            int_id = None
            int_rev = None
            if integration is not None:
                int_run = integration['run']
                int_id = int_run.run_id
                int_rev = int_run.revision
                if int_run.state == 'IN_PROGRESS':
                    self._safe_block_in_progress(
                        int_run.run_id, int_run.revision,
                        category='POLICY_VIOLATION',
                        reason_code='WORKTREE_DIRTY_AFTER_ACCEPTANCE',
                        reason=dirty_reason,
                        next_action='Restaure o worktree exatamente para o topo aceito do DAG e desbloqueie o run de integração.',
                    )
                    int_rev = int_run.revision + 1
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION',
                reason_code='WORKTREE_DIRTY_AFTER_ACCEPTANCE',
                what_happened=f'Alteração ou divergência detectada no worktree após aceite oficial dos tickets: {dirty_reason}',
                why_it_matters='A verificação integrada F-05 e o smoke B3.4 só podem avaliar exatamente o código aceito na revisão independente.',
                what_was_verified='Conferência física O_NOFOLLOW e comparação com o commit/snapshot do topo aceito do DAG.',
                safe_next_action='Descarte alterações pós-aceite ou restaure o topo aceito antes de executar a verificação final.',
                integration_run_id=int_id,
                integration_run_revision=int_rev,
            )

        assert clean is not None
        head_sha = clean['head_commit_sha']

        # 2. Se já existe integration_run_id em BLOCKED, retorna PLAN_BLOCKED sem auto-desbloquear
        if integration is not None and integration['run'].state == 'BLOCKED':
            int_run = integration['run']
            card = explain_run_block(int_run)
            assert card is not None
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category=card['category'], reason_code=card['reason_code'],
                what_happened=card['what_happened'], why_it_matters=card['why_it_matters'],
                what_was_verified=card['what_was_verified'], safe_next_action=card['safe_next_action'],
                severity=card.get('severity', 'error'),
                integration_run_id=int_run.run_id,
                integration_run_revision=int_run.revision,
                commit_sha=head_sha,
                explanation=card,
            )

        # 3. Validar entradas confiáveis obrigatórias do estágio final
        if not integrated_at_version or not integrated_at_manifest_sha256:
            raise PlanOrchestrationError(
                'Estágio final F-05 exige integrated_at_version e integrated_at_manifest_sha256 confiáveis.'
            )
        require_sha256(integrated_at_manifest_sha256, 'Hash do manifesto de AT integrado')
        if smoke_checks is None:
            raise PlanOrchestrationError('Estágio final B3.4 exige smoke_checks confiáveis não vazios.')
        parsed_checks = parse_trusted_smoke_checks(smoke_checks)
        smoke_hash = smoke_spec_sha256(parsed_checks)

        try:
            at_dir, _ = self.trust_store.verify_sealed_at(
                integrated_at_version,
                expected_manifest_sha256=integrated_at_manifest_sha256,
            )
            if not _discover_at_tests_core(at_dir):
                raise TrustStoreError('AT_INTEGRITY_VIOLATION: suíte F-05 selada sem casos TestCase.test_*.')
        except (TrustStoreError, SyntaxError, UnicodeDecodeError, OSError) as exc:
            int_id = None
            int_rev = None
            if integration is not None and integration['run'].state in ('PENDING', 'IN_PROGRESS'):
                int_run = integration['run']
                int_id = int_run.run_id
                self._safe_block_in_progress(
                    int_run.run_id, int_run.revision,
                    category='POLICY_VIOLATION',
                    reason_code='AT_INTEGRITY_VIOLATION',
                    reason=f'Selo da suíte integrada F-05 inválido ou adulterado: {exc}',
                    next_action='Restaure o selo oficial F-05 na TrustStore e execute UNBLOCK_RUN.',
                )
                int_rev = int_run.revision + 1
            elif integration is not None:
                int_id = integration['run'].run_id
                int_rev = integration['run'].revision
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION', reason_code='AT_INTEGRITY_VIOLATION',
                what_happened=f'Falha na integridade da suíte integrada F-05: {exc}',
                why_it_matters='A verificação final F-05 exige suíte selada íntegra vinculada ao manifesto aprovado.',
                what_was_verified='Conferência de manifesto SHA-256 e inventário AST da suíte F-05.',
                safe_next_action='Restaure a suíte F-05 selada na TrustStore antes de executar a verificação final.',
                integration_run_id=int_id,
                integration_run_revision=int_rev,
                commit_sha=head_sha,
            )

        # 4. Criar ou recuperar integration_run_id em plan_integration_runs
        if integration is None:
            int_run = self.core_service.create_plan_integration_run(
                ref,
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                request_id=f"plan-integration:{ref['change_id']}:{ref['spec_version']}:{ref['spec_sha256'][:12]}:{approval_revision}",
                mode=integration_mode,
            )
        else:
            int_run = integration['run']

        if int_run.state == 'DONE':
            delivery = self.core_service.delivery_summary(int_run.run_id, trust_store=self.trust_store)
            expected_digest = _workspace_artifact_digest(self.workspace)
            if (delivery['delivery_stage'] == 'DELIVERED'
                    and delivery['artifact_intact']
                    and delivery['current_artifact_digest'] == expected_digest):
                return PlanOrchestrationResult(
                    status='DELIVERED',
                    change_id=ref['change_id'],
                    spec_version=ref['spec_version'],
                    spec_sha256=ref['spec_sha256'],
                    approval_revision=approval_revision,
                    plan_sha256=plan_sha256,
                    reason_code='PLAN_DELIVERED',
                    requires_independent_review=False,
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_run.revision,
                    artifact_digest=delivery['current_artifact_digest'],
                    commit_sha=head_sha,
                    f05_evidence_id=(delivery.get('latest_at') or {}).get('evidence_id'),
                    smoke_evidence_id=(delivery.get('latest_smoke') or {}).get('evidence_id'),
                    delivery=delivery,
                )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION',
                reason_code='INTEGRATION_RUN_STATE_CONFLICT',
                what_happened='O run de integração está DONE sem entrega DELIVERED íntegra para o digest atual.',
                why_it_matters='A entrega final exige alinhamento exato entre estado DONE, TrustStore e worktree aceito.',
                what_was_verified='Resumo ADR-028 e digest físico do worktree aceito.',
                safe_next_action='Verifique as evidências de entrega do run de integração.',
                integration_run_id=int_run.run_id,
                integration_run_revision=int_run.revision,
                commit_sha=head_sha,
            )

        if int_run.state == 'PENDING':
            self.core_service.start(
                int_run.run_id,
                int_run.revision,
                f'orch-int-start:{int_run.run_id}:{int_run.revision}',
                actor_route='CORE_LOCAL',
                trust_store=self.trust_store,
            )
            int_run = self.core_service.show(int_run.run_id)

        int_rev = int_run.revision
        promo_req_id = f'orch-int-promo:{int_run.run_id}:{int_rev}'
        existing_promo = next((ev for ev in int_run.evidence_refs if ev.request_id == promo_req_id), None)

        # 5. Promover artefato candidato final
        if existing_promo is not None:
            try:
                _, promo_manifest = self.trust_store.verify_artifact(existing_promo.artifact_digest)
                if promo_manifest.get('commit_sha') != head_sha:
                    raise TrustStoreError('Commit da promoção diverge do HEAD aceito.')
                if promo_manifest.get('stack_profile') != stack_profile:
                    raise TrustStoreError(
                        f"stack_profile da promoção ({promo_manifest.get('stack_profile')!r}) "
                        f"diverge do solicitado ({stack_profile!r})."
                    )
                artifact_digest = existing_promo.artifact_digest
            except TrustStoreError as exc:
                self._safe_block_in_progress(
                    int_run.run_id, int_rev,
                    category='POLICY_VIOLATION',
                    reason_code='ARTIFACT_INTEGRITY_VIOLATION',
                    reason=f'Artefato promovido anteriormente falhou na verificação de integridade: {exc}',
                    next_action='Execute UNBLOCK_RUN após restaurar a integridade na TrustStore.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code='ARTIFACT_INTEGRITY_VIOLATION',
                    what_happened=f'Falha na integridade do artefato promovido: {exc}',
                    why_it_matters='F-05 e B3.4 só podem executar sobre artefato imutável íntegro.',
                    what_was_verified='Verificação física do manifesto e arquivos promovidos na TrustStore.',
                    safe_next_action='Restaure a integridade da TrustStore e desbloqueie o run de integração.',
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_rev + 1,
                    commit_sha=head_sha,
                )
        else:
            try:
                promo = self.core_service.promote_run_artifact(
                    int_run.run_id,
                    promo_req_id,
                    self.workspace,
                    trust_store=self.trust_store,
                    stack_profile=stack_profile,
                    commit_sha=head_sha,
                )
                artifact_digest = promo['artifact_manifest']['artifact_digest']
            except (CoreError, TrustStoreError) as exc:
                self._safe_block_in_progress(
                    int_run.run_id, int_rev,
                    category='POLICY_VIOLATION',
                    reason_code='ARTIFACT_PROMOTION_FAILED',
                    reason=f'Falha ao promover artefato candidato final: {exc}',
                    next_action='Corrija a causa da falha de promoção e execute UNBLOCK_RUN antes de retomar.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code='ARTIFACT_PROMOTION_FAILED',
                    what_happened=f'A promoção do artefato final falhou: {exc}',
                    why_it_matters='Sem artefato imutável promovido, não há garantia de que F-05 e B3.4 testam o mesmo código.',
                    what_was_verified='Promoção na TrustStore a partir do worktree aceito.',
                    safe_next_action='Verifique permissões/arquivos do artefato e desbloqueie o run de integração.',
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_rev + 1,
                    commit_sha=head_sha,
                )

        # 6. Verificação integrada F-05 sobre o mesmo artifact_digest
        f05_req_id = f'orch-int-f05:{int_run.run_id}:{int_rev}:{integrated_at_manifest_sha256[:12]}'
        int_run = self.core_service.show(int_run.run_id)
        existing_f05 = next((ev for ev in int_run.evidence_refs if ev.request_id == f05_req_id), None)
        if existing_f05 is not None:
            try:
                f05_report = self.trust_store.read_evidence(
                    int_run.run_id, f05_req_id, existing_f05.summary_ref, existing_f05.evidence_sha256,
                )
            except (TrustStoreError, CoreError) as exc:
                self._safe_block_in_progress(
                    int_run.run_id, int_rev,
                    category='POLICY_VIOLATION',
                    reason_code='AT_INTEGRITY_VIOLATION',
                    reason=f'Evidência F-05 persistida falhou na verificação de integridade: {exc}',
                    next_action='Restaure a evidência oficial na TrustStore e execute UNBLOCK_RUN.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code='AT_INTEGRITY_VIOLATION',
                    what_happened=f'Evidência F-05 ilegível ou adulterada na TrustStore: {exc}',
                    why_it_matters='A verificação integrada F-05 depende de relatório oficial íntegro na TrustStore.',
                    what_was_verified='Releitura com O_NOFOLLOW e conferência SHA-256 da evidência F-05.',
                    safe_next_action='Restaure a integridade da TrustStore e execute UNBLOCK_RUN.',
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_rev + 1,
                    artifact_digest=artifact_digest,
                    commit_sha=head_sha,
                )
            f05_evidence_id = existing_f05.evidence_id
        else:
            f05_res = self.executor.verify_run(
                int_run.run_id,
                request_id=f05_req_id,
                artifact_digest=artifact_digest,
                at_version=integrated_at_version,
                commit_sha=head_sha,
                kind='AT_RESULT',
                use_artifact_image=True,
            )
            f05_report = f05_res['report']
            f05_evidence_id = f05_res['evidence']['evidence_id']

        if f05_report.get('verdict') != 'PASS':
            rc = str(f05_report.get('reason_code') or 'F05_VERIFICATION_FAILED')
            category = (
                'POLICY_VIOLATION'
                if rc in _F05_POLICY_REASON_CODES or 'INTEGRITY' in rc or 'TAMPER' in rc
                else 'FUNCTIONAL_FAILURE'
            )
            what = f'A verificação integrada F-05 falhou ({rc}) sobre o artefato {artifact_digest[:12]}.'
            next_act = 'Corrija as falhas da verificação integrada F-05 e execute UNBLOCK_RUN para revalidar.'
            self._safe_block_in_progress(
                int_run.run_id, int_rev,
                category=category,
                reason_code=rc,
                reason=what,
                next_action=next_act,
            )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category=category,
                reason_code=rc,
                what_happened=what,
                why_it_matters='A verificação integrada F-05 garante que todos os tickets integrados atendem à suíte consolidada.',
                what_was_verified=f'Execução F-05 no perfil artifact-only (evidência {f05_evidence_id}).',
                safe_next_action=next_act,
                integration_run_id=int_run.run_id,
                integration_run_revision=int_rev + 1,
                artifact_digest=artifact_digest,
                commit_sha=head_sha,
            )

        # 7. Smoke test oficial B3.4 no perfil artifact-only sobre o mesmo artifact_digest
        smoke_req_id = f'orch-int-smoke:{int_run.run_id}:{int_rev}:{smoke_hash[:12]}'
        int_run = self.core_service.show(int_run.run_id)
        existing_smoke = next((ev for ev in int_run.evidence_refs if ev.request_id == smoke_req_id), None)
        if existing_smoke is not None:
            try:
                smoke_report = self.trust_store.read_evidence(
                    int_run.run_id, smoke_req_id, existing_smoke.summary_ref, existing_smoke.evidence_sha256,
                )
            except (TrustStoreError, CoreError) as exc:
                self._safe_block_in_progress(
                    int_run.run_id, int_rev,
                    category='POLICY_VIOLATION',
                    reason_code='ARTIFACT_INTEGRITY_VIOLATION',
                    reason=f'Evidência de smoke B3.4 persistida falhou na verificação de integridade: {exc}',
                    next_action='Restaure a evidência oficial na TrustStore e execute UNBLOCK_RUN.',
                )
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION', reason_code='ARTIFACT_INTEGRITY_VIOLATION',
                    what_happened=f'Evidência de smoke B3.4 ilegível ou adulterada na TrustStore: {exc}',
                    why_it_matters='O aceite de entrega exige evidência SMOKE_RESULT íntegra na TrustStore.',
                    what_was_verified='Releitura com O_NOFOLLOW e conferência SHA-256 da evidência B3.4.',
                    safe_next_action='Restaure a integridade da TrustStore e execute UNBLOCK_RUN.',
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_rev + 1,
                    artifact_digest=artifact_digest,
                    commit_sha=head_sha,
                )
            smoke_evidence_id = existing_smoke.evidence_id
        else:
            smoke_res = self.smoke_runner.run_smoke(
                int_run.run_id,
                request_id=smoke_req_id,
                artifact_digest=artifact_digest,
                smoke_checks=parsed_checks,
                commit_sha=head_sha,
                limits=smoke_limits,
                ready_timeout=smoke_ready_timeout,
            )
            smoke_report = smoke_res['report']
            smoke_evidence_id = smoke_res['evidence']['evidence_id']

        if smoke_report.get('verdict') != 'PASS':
            rc = str(smoke_report.get('reason_code') or 'SMOKE_FAILED')
            is_policy = (
                rc in _SMOKE_POLICY_REASON_CODES
                or any(tok in rc for tok in ('INTEGRITY', 'TAMPER', 'NETNS', 'UDS', 'SYMLINK', 'PEERCRED'))
            )
            category = 'POLICY_VIOLATION' if is_policy else 'FUNCTIONAL_FAILURE'
            detail = str(smoke_report.get('detail') or '')
            what = f'O smoke test oficial B3.4 falhou ({rc}) sobre o artefato {artifact_digest[:12]}'
            if detail:
                what = f'{what}: {detail}'
            next_act = 'Corrija a falha detectada no smoke test B3.4 e execute UNBLOCK_RUN antes de tentar nova entrega.'
            self._safe_block_in_progress(
                int_run.run_id, int_rev,
                category=category,
                reason_code=rc,
                reason=what,
                next_action=next_act,
            )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category=category,
                reason_code=rc,
                what_happened=what,
                why_it_matters='O smoke test B3.4 comprova o funcionamento real do aplicativo em contêiner artifact-only com reinício.',
                what_was_verified=f'Execução B3.4 no perfil artifact-only (evidência {smoke_evidence_id}).',
                safe_next_action=next_act,
                integration_run_id=int_run.run_id,
                integration_run_revision=int_rev + 1,
                artifact_digest=artifact_digest,
                commit_sha=head_sha,
            )

        summary = self.core_service.delivery_summary(int_run.run_id, trust_store=self.trust_store)
        if (summary['delivery_stage'] != 'ACCEPTED'
                or not summary['can_deliver']
                or summary['current_artifact_digest'] != artifact_digest):
            self._safe_block_in_progress(
                int_run.run_id, int_rev,
                category='POLICY_VIOLATION',
                reason_code='DELIVERY_PRECONDITION_FAILED',
                reason='Resumo ADR-028 não atingiu ACCEPTED íntegro no digest promovido.',
                next_action='Inspecione as evidências de entrega e execute UNBLOCK_RUN.',
            )
            return self._blocked_result(
                ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                category='POLICY_VIOLATION', reason_code='DELIVERY_PRECONDITION_FAILED',
                what_happened='Pré-condição ADR-028 de entrega falhou após F-05 e B3.4.',
                why_it_matters='O Core só libera entrega quando promoção, F-05 e B3.4 coincidem no mesmo digest íntegro.',
                what_was_verified='Conferência delivery_summary ADR-028.',
                safe_next_action='Inspecione a TrustStore e desbloqueie o run de integração.',
                integration_run_id=int_run.run_id,
                integration_run_revision=int_rev + 1,
                artifact_digest=artifact_digest,
                commit_sha=head_sha,
            )

        if deliver:
            delivered = self.core_service.deliver_run(
                int_run.run_id,
                int_rev,
                f'orch-int-deliver:{int_run.run_id}:{int_rev}',
                trust_store=self.trust_store,
            )
            return PlanOrchestrationResult(
                status='DELIVERED',
                change_id=ref['change_id'],
                spec_version=ref['spec_version'],
                spec_sha256=ref['spec_sha256'],
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                reason_code='PLAN_DELIVERED',
                requires_independent_review=False,
                integration_run_id=int_run.run_id,
                integration_run_revision=delivered['delivery']['run_revision'],
                artifact_digest=artifact_digest,
                commit_sha=head_sha,
                f05_evidence_id=f05_evidence_id,
                smoke_evidence_id=smoke_evidence_id,
                delivery=delivered['delivery'],
            )

        return PlanOrchestrationResult(
            status='READY_FOR_DELIVERY',
            change_id=ref['change_id'],
            spec_version=ref['spec_version'],
            spec_sha256=ref['spec_sha256'],
            approval_revision=approval_revision,
            plan_sha256=plan_sha256,
            reason_code='READY_FOR_DELIVERY',
            requires_independent_review=False,
            integration_run_id=int_run.run_id,
            integration_run_revision=int_rev,
            artifact_digest=artifact_digest,
            commit_sha=head_sha,
            f05_evidence_id=f05_evidence_id,
            smoke_evidence_id=smoke_evidence_id,
            delivery=summary,
        )

    def run_next(
        self,
        ref: Mapping[str, str],
        *,
        approval_revision: int,
        plan_sha256: str,
        budget: ExecutionBudget | None = None,
        stack_profile: str = 'python3-stdlib-web-v1',
        allowed_tools_by_adapter: Mapping[str, Sequence[str]] | None = None,
        context_refs_by_ticket: Mapping[str, Mapping] | None = None,
        gateway_config_factory: Callable[..., GatewayConfig] | None = None,
        developer_limits: ResourceLimits | None = None,
        integrated_at_version: str | None = None,
        integrated_at_manifest_sha256: str | None = None,
        smoke_checks: Sequence[SmokeCheck | Mapping] | None = None,
        smoke_limits: ResourceLimits | None = None,
        smoke_ready_timeout: float = 12.0,
        integration_mode: str = 'STANDARD',
        deliver: bool = False,
    ) -> PlanOrchestrationResult:
        """Avança deterministicamente um passo do plano aprovado (ticket elegível ou estágio final F-05/B3.4)."""
        _ensure_external_git_dir(self.git_dir, self.workspace)
        require_text(stack_profile, 'Perfil de stack')
        effective_budget = budget if budget is not None else ExecutionBudget()
        if not isinstance(effective_budget, ExecutionBudget):
            raise PlanOrchestrationError('budget deve ser ExecutionBudget.')

        with lock_plan_git(self.git_dir, self.workspace):
            snapshot = self.core_service.plan_execution_snapshot(
                ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
            )
            tickets = snapshot['tickets']
            tickets_by_id = snapshot['tickets_by_id']
            integration = snapshot['integration']

            # Pré-condição global: contratos B4.2 selados e ausência de pendência UNKNOWN ativa
            for entry in tickets:
                verify_contract_seal(entry['contract'], self.trust_store)
                if entry['run'].has_unknown_pendencies:
                    return self._blocked_result(
                        ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                        category='POLICY_VIOLATION',
                        reason_code='UNKNOWN_PENDENCY_ACTIVE',
                        what_happened=f"Pendência UNKNOWN ativa no ticket {entry['ticket']['id']}.",
                        why_it_matters='Nenhuma etapa do plano pode iniciar ou retomar com pendência UNKNOWN não reconciliada.',
                        what_was_verified='Leitura determinística dos checkpoints F-03 de todos os tickets do plano.',
                        safe_next_action='Reconcilie a pendência UNKNOWN registrada antes de retomar a orquestração.',
                        ticket_id=entry['ticket']['id'],
                        run_id=entry['run'].run_id,
                        run_revision=entry['run'].revision,
                        attempts=entry['attempts'],
                    )

            if integration is not None and integration['run'].has_unknown_pendencies:
                int_run = integration['run']
                return self._blocked_result(
                    ref=ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
                    category='POLICY_VIOLATION',
                    reason_code='UNKNOWN_PENDENCY_ACTIVE',
                    what_happened='Pendência UNKNOWN ativa no run de integração do plano.',
                    why_it_matters='Nenhuma entrega ou verificação final prossegue com pendência UNKNOWN ativa.',
                    what_was_verified='Leitura determinística do último checkpoint do run de integração.',
                    safe_next_action='Reconcilie a pendência UNKNOWN antes de retomar o estágio final.',
                    integration_run_id=int_run.run_id,
                    integration_run_revision=int_run.revision,
                )

            branch = self._plan_branch(ref, approval_revision, plan_sha256, snapshot)
            unaccepted = [entry for entry in tickets if entry['acceptance'] is None]
            if unaccepted:
                eligible = [
                    entry for entry in unaccepted
                    if all(tickets_by_id[dep]['acceptance'] is not None for dep in entry['ticket']['depends_on'])
                ]
                if not eligible:
                    raise PlanOrchestrationError('Nenhum ticket elegível no DAG não aceito.')
                target = min(eligible, key=lambda entry: entry['ticket']['id'])
                return self._run_ticket_step(
                    ref=ref,
                    approval_revision=approval_revision,
                    plan_sha256=plan_sha256,
                    target=target,
                    branch=branch,
                    tickets_by_id=tickets_by_id,
                    budget=effective_budget,
                    stack_profile=stack_profile,
                    allowed_tools_by_adapter=allowed_tools_by_adapter,
                    context_refs_by_ticket=context_refs_by_ticket,
                    gateway_config_factory=gateway_config_factory,
                    developer_limits=developer_limits,
                )

            return self._run_integration_stage(
                ref=ref,
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                tickets=tickets,
                integration=integration,
                stack_profile=stack_profile,
                integrated_at_version=integrated_at_version,
                integrated_at_manifest_sha256=integrated_at_manifest_sha256,
                smoke_checks=smoke_checks,
                smoke_limits=smoke_limits,
                smoke_ready_timeout=smoke_ready_timeout,
                integration_mode=integration_mode,
                deliver=deliver,
            )

    def promote_plan(
        self,
        ref: Mapping[str, str],
        *,
        approval_revision: int,
        plan_sha256: str,
    ) -> PlanPromotionResult:
        """Promove explicitamente a branch do plano DELIVERED para a referência de origem."""
        if not self.managed_local_git:
            raise PlanOrchestrationError('Promoção de branch exige managed_local_git=True.')
        _ensure_external_git_dir(self.git_dir, self.workspace)

        with lock_plan_git(self.git_dir, self.workspace):
            snapshot = self.core_service.plan_execution_snapshot(
                ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
            )
            tickets = snapshot['tickets']
            referenced = {dep for entry in tickets for dep in entry['ticket']['depends_on']}
            sink_ids = {entry['ticket']['id'] for entry in tickets if entry['ticket']['id'] not in referenced}
            sink_heads: set[tuple[str, str]] = set()
            accepted_commits: list[str] = []

            for entry in tickets:
                try:
                    verify_contract_seal(entry['contract'], self.trust_store)
                except (TrustStoreError, CoreError, SyntaxError, UnicodeDecodeError, OSError) as exc:
                    raise HandoffError(
                        f"HANDOFF_INTEGRITY_VIOLATION: contrato B4.2 inválido no ticket {entry['ticket']['id']}: {exc}",
                        reason_code='HANDOFF_INTEGRITY_VIOLATION',
                    ) from exc
                run = entry['run']
                if run.has_unknown_pendencies:
                    raise ConflictError(f"Pendência UNKNOWN ativa no ticket {entry['ticket']['id']}.")
                acc = entry['acceptance']
                if run.state != 'DONE' or acc is None:
                    raise ConflictError(
                        f"Promoção exige todos os tickets concluídos e aceitos (ticket {entry['ticket']['id']} em {run.state})."
                    )
                ok_done, _, err_code = self._verify_done_ticket_ready_for_review(entry)
                if not ok_done:
                    raise HandoffError(
                        f"Ticket {entry['ticket']['id']} falhou na revalidação F-04/F-03 antes da promoção.",
                        reason_code=err_code or 'HANDOFF_INTEGRITY_VIOLATION',
                    )
                ckpt = run.checkpoints[-1]
                if (ckpt.run_revision != acc['run_revision']
                        or ckpt.has_unknown_pendencies
                        or ckpt.head_commit_sha != acc['commit_sha']
                        or acc['at_evidence_sha256'] not in ckpt.evidence_hashes):
                    raise HandoffError(
                        f"Checkpoint F-03 do ticket {entry['ticket']['id']} diverge do aceite F-02.",
                        reason_code='HANDOFF_INTEGRITY_VIOLATION',
                    )
                accepted_commits.append(acc['commit_sha'])
                if entry['ticket']['id'] in sink_ids and ckpt.worktree_snapshot_sha256:
                    sink_heads.add((acc['commit_sha'], ckpt.worktree_snapshot_sha256))

            integration = snapshot['integration']
            if integration is None:
                raise ConflictError('Promoção exige execução de integração final concluída em DELIVERED.')
            int_run = integration['run']
            if int_run.has_unknown_pendencies:
                raise ConflictError('Pendência UNKNOWN ativa no run de integração impede promoção.')
            if int_run.state != 'DONE':
                raise ConflictError(f'Promoção exige run de integração em DONE (estado atual: {int_run.state}).')

            delivery = self.core_service.delivery_summary(int_run.run_id, trust_store=self.trust_store)
            if (not delivery['artifact_intact']
                    or (delivery.get('latest_at') and not delivery['latest_at'].get('verified'))
                    or (delivery.get('latest_smoke') and not delivery['latest_smoke'].get('verified'))):
                raise HandoffError(
                    'HANDOFF_EVIDENCE_MISMATCH: artefato ou evidência oficial de entrega falhou na TrustStore.',
                    reason_code='HANDOFF_EVIDENCE_MISMATCH',
                )
            if (delivery['delivery_stage'] != 'DELIVERED'
                    or not delivery['at_passed']
                    or not delivery['smoke_passed']
                    or not delivery['current_artifact_digest']):
                raise ConflictError(
                    f"Promoção exige estágio DELIVERED com F-05 e B3.4 aprovados (estágio atual: {delivery['delivery_stage']})."
                )

            artifact_digest = str(delivery['current_artifact_digest'])
            try:
                _, promo_manifest = self.trust_store.verify_artifact(artifact_digest)
                delivered_commit_sha = require_sha1(promo_manifest.get('commit_sha'), 'Commit do artefato entregue')
            except (TrustStoreError, CoreError) as exc:
                raise HandoffError(
                    f'HANDOFF_EVIDENCE_MISMATCH: manifesto do artefato entregue inválido na TrustStore: {exc}',
                    reason_code='HANDOFF_EVIDENCE_MISMATCH',
                ) from exc

            complete_ev = next((ev for ev in reversed(int_run.events) if ev.operation == 'COMPLETE_RUN'), None)
            ev_by_id = {ev.evidence_id: ev for ev in int_run.evidence_refs}
            at_id = (delivery.get('latest_at') or {}).get('evidence_id')
            smoke_id = (delivery.get('latest_smoke') or {}).get('evidence_id')
            comp_id = complete_ev.evidence_id if complete_ev is not None else None
            at_ev = ev_by_id.get(at_id) if at_id else None
            smoke_ev = ev_by_id.get(smoke_id) if smoke_id else None
            comp_ev = ev_by_id.get(comp_id) if comp_id else None
            if at_ev is None or smoke_ev is None or comp_ev is None:
                raise HandoffError(
                    'HANDOFF_EVIDENCE_MISMATCH: evidência obrigatória de entrega ausente no run de integração.',
                    reason_code='HANDOFF_EVIDENCE_MISMATCH',
                )
            for ev in (at_ev, smoke_ev, comp_ev):
                if (ev.collector_route != 'TRUSTED_EXECUTOR'
                        or ev.verdict != 'PASS'
                        or ev.artifact_digest != artifact_digest
                        or ev.commit_sha != delivered_commit_sha):
                    raise HandoffError(
                        'HANDOFF_EVIDENCE_MISMATCH: evidência de entrega diverge do commit ou digest promovido.',
                        reason_code='HANDOFF_EVIDENCE_MISMATCH',
                    )
                try:
                    report = self.trust_store.read_evidence(
                        int_run.run_id, ev.request_id, ev.summary_ref, ev.evidence_sha256,
                    )
                except (TrustStoreError, CoreError) as exc:
                    raise HandoffError(
                        f'HANDOFF_EVIDENCE_MISMATCH: falha ao revalidar evidência oficial na TrustStore: {exc}',
                        reason_code='HANDOFF_EVIDENCE_MISMATCH',
                    ) from exc
                if (report.get('run_id') != int_run.run_id
                        or report.get('verdict') != 'PASS'
                        or report.get('artifact_digest') != artifact_digest
                        or report.get('commit_sha') != delivered_commit_sha):
                    raise HandoffError(
                        'HANDOFF_EVIDENCE_MISMATCH: relatório oficial diverge do commit ou digest entregue.',
                        reason_code='HANDOFF_EVIDENCE_MISMATCH',
                    )

            clean = verify_worktree_clean(self.git_dir, self.workspace)
            if (clean['head_commit_sha'] != delivered_commit_sha
                    or _workspace_artifact_digest(self.workspace) != artifact_digest):
                raise HandoffError('Worktree atual diverge do commit ou artefato entregue em DELIVERED.')
            if (clean['head_commit_sha'], clean['worktree_snapshot_sha256']) not in sink_heads:
                raise HandoffError('HEAD ou snapshot do worktree diverge do topo aceito do DAG.')
            for acc_sha in accepted_commits:
                if acc_sha != delivered_commit_sha:
                    anc = _run_git_core(
                        self.git_dir, self.workspace, ['merge-base', '--is-ancestor', acc_sha, delivered_commit_sha],
                        check=False,
                    )
                    if anc.returncode != 0:
                        raise HandoffError(f'Commit aceito {acc_sha[:12]} não é ancestral do commit entregue.')

            plan_id, runs_id = self._plan_git_ids(ref, approval_revision, plan_sha256, tickets)
            if has_active_plan_markers(self.git_dir, self.workspace):
                branch = PlanBranch(self.git_dir, self.workspace, plan_id, runs_id)
                expected, expected_snapshot, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=branch.base, allow_interrupted=False,
                )
                if (branch.tip != expected
                        or expected != delivered_commit_sha
                        or (expected_snapshot and clean['worktree_snapshot_sha256'] != expected_snapshot)):
                    raise HandoffError('A ponta da branch do plano não corresponde à entrega verificada.')
                info = branch.promote()
                status = 'PROMOTED'
                reason_code = 'PLAN_BRANCH_PROMOTED'
                already_promoted = False
            else:
                info = PlanBranch.read_promoted(self.git_dir, self.workspace, plan_id, runs_id)
                if info is None:
                    raise HandoffError('Plano não possui branch ativa nem registro de promoção no Git gerenciado.')
                if info['promoted_commit_sha'] != delivered_commit_sha:
                    raise HandoffError('Commit promovido no Git diverge da entrega oficial.')
                expected, expected_snapshot, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=info['base_commit_sha'], allow_interrupted=False,
                )
                if (expected != delivered_commit_sha
                        or (expected_snapshot and clean['worktree_snapshot_sha256'] != expected_snapshot)):
                    raise HandoffError('Histórico persistido de checkpoints diverge da entrega promovida.')
                status = 'ALREADY_PROMOTED'
                reason_code = 'PLAN_BRANCH_ALREADY_PROMOTED'
                already_promoted = True

            return PlanPromotionResult(
                status=status,
                change_id=ref['change_id'],
                spec_version=ref['spec_version'],
                spec_sha256=ref['spec_sha256'],
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                reason_code=reason_code,
                already_promoted=already_promoted,
                origin_ref=info['origin_ref'],
                plan_ref=info['plan_ref'],
                promoted_ref=info['promoted_ref'],
                base_commit_sha=info['base_commit_sha'],
                promoted_commit_sha=info['promoted_commit_sha'],
                integration_run_id=int_run.run_id,
                integration_run_revision=int_run.revision,
                artifact_digest=artifact_digest,
                f05_evidence_id=at_ev.evidence_id,
                smoke_evidence_id=smoke_ev.evidence_id,
                delivery=delivery,
            )

    def abandon_plan(
        self,
        ref: Mapping[str, str],
        *,
        approval_revision: int,
        plan_sha256: str,
    ) -> PlanAbandonResult:
        """Abandona explicitamente a branch ativa do plano vigente não promovido, preservando a ponta."""
        if not self.managed_local_git:
            raise PlanOrchestrationError('Abandono de branch exige managed_local_git=True.')
        _ensure_external_git_dir(self.git_dir, self.workspace)

        with lock_plan_git(self.git_dir, self.workspace):
            snapshot = self.core_service.plan_execution_snapshot(
                ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
            )
            tickets = snapshot['tickets']
            integration = snapshot['integration']

            for entry in tickets:
                try:
                    verify_contract_seal(entry['contract'], self.trust_store)
                except (TrustStoreError, CoreError, SyntaxError, UnicodeDecodeError, OSError) as exc:
                    raise HandoffError(
                        f"HANDOFF_INTEGRITY_VIOLATION: contrato B4.2 inválido no ticket {entry['ticket']['id']}: {exc}",
                        reason_code='HANDOFF_INTEGRITY_VIOLATION',
                    ) from exc
                if entry['run'].has_unknown_pendencies:
                    raise ConflictError(f"Pendência UNKNOWN ativa no ticket {entry['ticket']['id']}.")

            if integration is not None and integration['run'].has_unknown_pendencies:
                raise ConflictError('Pendência UNKNOWN ativa no run de integração impede abandono.')

            ticket_states = {entry['ticket']['id']: entry['run'].state for entry in tickets}
            integration_state = integration['run'].state if integration is not None else None
            plan_id, runs_id = self._plan_git_ids(ref, approval_revision, plan_sha256, tickets)

            existing = PlanBranch.read_abandoned(self.git_dir, self.workspace, plan_id, runs_id)
            if existing is not None:
                expected, _, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=existing['base_commit_sha'], allow_interrupted=True,
                )
                if expected != existing['abandoned_commit_sha']:
                    raise HandoffError('Histórico persistido de checkpoints diverge do registro de abandono.')
                status = 'ALREADY_ABANDONED'
                reason_code = 'PLAN_BRANCH_ALREADY_ABANDONED'
                already_abandoned = True
                info = existing
            else:
                branch = PlanBranch(self.git_dir, self.workspace, plan_id, runs_id)
                if not branch.active:
                    if _has_plan_activity(snapshot):
                        raise HandoffError('Plano em andamento sem vínculo Git gerenciado; não há branch ativa para abandonar.')
                    raise ConflictError('Plano não iniciado no Git gerenciado; nada a abandonar.')

                expected, expected_snapshot, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=branch.base, allow_interrupted=True,
                )
                clean = verify_worktree_clean(self.git_dir, self.workspace)
                if (branch.tip != expected
                        or clean['head_commit_sha'] != expected
                        or (expected_snapshot and clean['worktree_snapshot_sha256'] != expected_snapshot)):
                    raise HandoffError('A ponta da branch do plano não corresponde ao histórico persistido.')
                info = branch.abandon()
                status = 'ABANDONED'
                reason_code = 'PLAN_BRANCH_ABANDONED'
                already_abandoned = False

            return PlanAbandonResult(
                status=status,
                change_id=ref['change_id'],
                spec_version=ref['spec_version'],
                spec_sha256=ref['spec_sha256'],
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                reason_code=reason_code,
                already_abandoned=already_abandoned,
                origin_ref=info['origin_ref'],
                plan_ref=info['plan_ref'],
                abandoned_ref=info['abandoned_ref'],
                base_commit_sha=info['base_commit_sha'],
                abandoned_commit_sha=info['abandoned_commit_sha'],
                ticket_states=ticket_states,
                integration_state=integration_state,
            )

    def plan_git_status(
        self,
        ref: Mapping[str, str],
        *,
        approval_revision: int,
        plan_sha256: str,
    ) -> PlanGitStatus:
        """Lê deterministicamente o estado e resumo de diff local do plano vigente sem mutações."""
        if not self.managed_local_git:
            raise PlanOrchestrationError('Leitura de estado Git do plano exige managed_local_git=True.')
        _ensure_external_git_dir(self.git_dir, self.workspace)

        with lock_plan_git(self.git_dir, self.workspace):
            snapshot = self.core_service.plan_execution_snapshot(
                ref, approval_revision=approval_revision, plan_sha256=plan_sha256,
            )
            tickets = snapshot['tickets']
            plan_id, runs_id = self._plan_git_ids(ref, approval_revision, plan_sha256, tickets)
            info = inspect_plan_git_status(self.git_dir, self.workspace, plan_id, runs_id)

            state = info['state']
            if state == 'ACTIVE':
                expected, _, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=info['base_commit_sha'], allow_interrupted=True,
                )
                if info['tip_commit_sha'] != expected:
                    raise HandoffError('A ponta da branch ativa diverge do histórico persistido do plano.')
            elif state == 'PROMOTED':
                expected, _, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=info['base_commit_sha'], allow_interrupted=False,
                )
                if info['tip_commit_sha'] != expected:
                    raise HandoffError('O commit promovido diverge do histórico persistido do plano.')
            elif state == 'ABANDONED':
                expected, _, _ = self._verify_managed_ticket_chain(
                    tickets, base_sha=info['base_commit_sha'], allow_interrupted=True,
                )
                if info['tip_commit_sha'] != expected:
                    raise HandoffError('O commit abandonado diverge do histórico persistido do plano.')
            elif state == 'NOT_STARTED' and _has_plan_activity(snapshot):
                raise HandoffError('Plano em andamento sem vínculo Git gerenciado.')

            return PlanGitStatus(
                state=state,
                change_id=ref['change_id'],
                spec_version=ref['spec_version'],
                spec_sha256=ref['spec_sha256'],
                approval_revision=approval_revision,
                plan_sha256=plan_sha256,
                plan_id=info['plan_id'],
                runs_id=info['runs_id'],
                origin_ref=info['origin_ref'],
                plan_ref=info['plan_ref'],
                record_ref=info['record_ref'],
                base_commit_sha=info['base_commit_sha'],
                tip_commit_sha=info['tip_commit_sha'],
                head_ref=info['head_ref'],
                head_commit_sha=info['head_commit_sha'],
                worktree_clean=info['worktree_clean'],
                commits=info['commits'],
                commits_truncated=info['commits_truncated'],
                changed_files=info['changed_files'],
                files_truncated=info['files_truncated'],
                files_changed=info['files_changed'],
                total_additions=info['total_additions'],
                total_deletions=info['total_deletions'],
            )
