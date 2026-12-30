"""Fila limitada de jobs assíncronos e feed monotônico de eventos do painel local (Change 9 T2, C9-02).

Estado operacional efêmero de processo: nunca substitui a autoridade persistida no SQLite
(runs, transitions, evidências) nem na TrustStore. 100% Python 3 stdlib.
"""
from collections import deque
from collections.abc import Callable, Sequence
from contextlib import nullcontext
import copy
from datetime import datetime, timezone
import hashlib
import json
import re
import threading
import time
from uuid import uuid4

from ..core.domain import CoreError, require_canonical_uuid, require_text
from ..core.explanations import explain_action_error
from ..core.transitions import AuthorizationError, ConflictError, NotFoundError
from ..core.trust_store import TrustStoreError
from ..delivery.preview import PreviewError
from ..delivery.protected_app import ProtectedAppError
from ..delivery.export_delivery import ExportDeliveryError
from ..discovery.discovery import DiscoveryProposalError
from ..discovery.discovery_flow import DiscoveryFlowError, DiscoverySchemaRequiredError, DiscoverySessionNotFoundError
from ..discovery.discovery_session import DiscoverySessionError
from ..discovery.spec_handoff import SnapshotError
from ..execution.execution_loop import ExecutionLoopError
from ..execution.handoff import HandoffError
from ..execution.providers import ProviderVaultError
from ..execution.runtime import RuntimeIsolationError
from ..planning.plan_orchestrator import PlanOrchestrationError
from ..planning.ticket_plan import TicketPlanError
from ..planning.ticket_store import TicketPlanInputError, TicketPlanSchemaRequiredError

VALID_JOB_STATES = ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')
ACTIVE_JOB_STATES = frozenset({'QUEUED', 'RUNNING'})
TERMINAL_JOB_STATES = frozenset({'SUCCEEDED', 'FAILED', 'CANCELLED'})
VALID_JOB_KINDS = (
    'VERIFY_RUN', 'SMOKE_RUN', 'PREVIEW_START', 'DOCTOR_CONFORMANCE',
    'DISCOVERY_ROUND', 'DISCOVERY_DRAFT', 'DISCOVERY_DRAFT_REVISION', 'DISCOVERY_HANDOFF',
    'SPEC_VALIDATE', 'PLAN_RUN_NEXT',
    'PROTECTED_APP_START', 'PROTECTED_APP_RESTART', 'EXPORT_DELIVERY',
    'DEPENDENCY_PREPARE', 'DEPENDENCY_BUILD', 'DEPENDENCY_RUN_ARTIFACT',
)
PLANNING_ERRORS = {
    TicketPlanError: (400, 'INVALID_TICKET_PLAN', 'Os dados do plano não atendem ao contrato.'),
    TicketPlanInputError: (400, 'INVALID_TICKET_PLAN', 'Os dados do plano não atendem ao contrato.'),
    TicketPlanSchemaRequiredError: (409, 'PLAN_SCHEMA_REQUIRED', 'O banco precisa do schema do planejamento.'),
    ExecutionLoopError: (409, 'PLAN_EXECUTION_ERROR', 'Falha estrutural ao executar o passo do plano.'),
    PlanOrchestrationError: (409, 'PLAN_EXECUTION_ERROR', 'Falha estrutural ao executar o passo do plano.'),
}
DISCOVERY_ERRORS = {
    DiscoverySessionNotFoundError: (404, 'DISCOVERY_SESSION_NOT_FOUND', 'Sessão de descoberta não encontrada.'),
    DiscoverySchemaRequiredError: (409, 'DISCOVERY_SCHEMA_REQUIRED', 'O banco precisa do schema de descoberta.'),
    DiscoveryFlowError: (400, 'DISCOVERY_FLOW_ERROR', 'O fluxo de descoberta não concluiu a operação.'),
    SnapshotError: (400, 'SPEC_SNAPSHOT_INVALID', 'Os artefatos não atendem ao contrato do snapshot.'),
    DiscoveryProposalError: (400, 'DISCOVERY_PROPOSAL_INVALID', 'A proposta não atende ao contrato de descoberta.'),
    DiscoverySessionError: (400, 'DISCOVERY_SESSION_INVALID', 'Os dados não atendem ao contrato da sessão.'),
}
RUN_BOUND_JOB_KINDS = frozenset({'VERIFY_RUN', 'SMOKE_RUN', 'PREVIEW_START', 'EXPORT_DELIVERY',
                                     'DEPENDENCY_PREPARE', 'DEPENDENCY_BUILD', 'DEPENDENCY_RUN_ARTIFACT'})
VALID_EVENT_TYPES = (
    'JOB_QUEUED',
    'JOB_STARTED',
    'JOB_CANCEL_REQUESTED',
    'JOB_SUCCEEDED',
    'JOB_FAILED',
    'JOB_CANCELLED',
)
MAX_REQUEST_ID_CHARS = 256
MAX_ERROR_TEXT_CHARS = 500
GENERIC_JOB_FAILURE_MESSAGE = 'Falha interna ao executar o job no Core.'
MAX_INT64 = (1 << 63) - 1
_HANDOFF_REASON_CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{0,95}$')


def handoff_error_details(exc: HandoffError) -> tuple[str, str]:
    """Classifica HandoffError com razão pública fechada e sem vazar caminhos ou stderr."""
    if isinstance(exc.__cause__, BlockingIOError):
        return 'WORKSPACE_BUSY', 'O workspace ou o diretório Git está ocupado por outra operação.'
    raw_code = getattr(exc, 'reason_code', None)
    code = (
        raw_code
        if type(raw_code) is str and _HANDOFF_REASON_CODE_RE.fullmatch(raw_code)
        else 'HANDOFF_INTEGRITY_VIOLATION'
    )
    return code, 'A operação Git local gerenciada falhou na verificação de integridade.'


DISCOVERY_OUTPUT_ERRORS = {
    'DISCOVERY_PI_INCOMPLETE': 'O agente encerrou sem completar a resposta.',
    'DISCOVERY_JSON_MISSING': 'O modelo não entregou o JSON esperado.',
    'DISCOVERY_JSON_INVALID': 'O JSON retornado é inválido.',
    'DISCOVERY_JSON_FENCED': 'O modelo envolveu o JSON em cercas Markdown.',
    'DISCOVERY_JSON_SHAPE': 'A resposta deve ser um objeto JSON.',
    'DISCOVERY_ARTIFACT_FIELDS': 'O rascunho tem campos ausentes ou extras.',
    'DISCOVERY_ARTIFACT_TYPE': 'O tipo ou a codificação de um documento é inválido.',
    'DISCOVERY_SPEC_COUNT': 'O rascunho deve conter de 1 a 16 capacidades.',
    'DISCOVERY_SPEC_SLUG': 'O identificador de uma capacidade é inválido.',
    'DISCOVERY_ARTIFACT_SIZE': 'Cada documento deve ocupar de 1 byte a 64 KiB.',
    'DISCOVERY_SNAPSHOT_SIZE': 'O rascunho excede o limite de tamanho.',
    'DISCOVERY_DELTA_FORBIDDEN': 'A especificação contém alterações proibidas nesta fase.',
}


def discovery_error_details(exc):
    # O fluxo preserva a exceção legada para chamadores diretos e encadeia a causa.
    if type(exc) is DiscoveryFlowError and isinstance(exc.__cause__, (DiscoverySessionError, DiscoveryProposalError)):
        exc = exc.__cause__
    if isinstance(exc, DiscoveryFlowError):
        code = getattr(exc, 'reason_code', None)
        if code in DISCOVERY_OUTPUT_ERRORS:
            return 502, code, DISCOVERY_OUTPUT_ERRORS[code]
        if code == 'PROVIDER_RATE_LIMITED':
            retry_after = getattr(exc, 'retry_after_seconds', None)
            if type(retry_after) is int and 0 <= retry_after <= 86400:
                return (
                    429,
                    'PROVIDER_RATE_LIMITED',
                    f'Limite de uso ou taxa do provedor atingido. Tente novamente em aproximadamente {retry_after}s ou troque de provedor/modelo.',
                )
            return (
                429,
                'PROVIDER_RATE_LIMITED',
                'Limite de uso ou taxa do provedor atingido. Tente novamente mais tarde ou troque de provedor/modelo.',
            )
        if code == 'PROVIDER_UPSTREAM_ERROR':
            return (
                502,
                'PROVIDER_UPSTREAM_ERROR',
                'Falha temporária no provedor de inferência. Tente novamente em instantes ou troque de modelo.',
            )
        if code == 'PROVIDER_REQUEST_REJECTED':
            return (
                502,
                'PROVIDER_REQUEST_REJECTED',
                'O provedor recusou a requisição ou retornou resposta inválida. Verifique o modelo configurado.',
            )
        if code == 'DISCOVERY_OUTPUT_TRUNCATED':
            return (
                502,
                'DISCOVERY_OUTPUT_TRUNCATED',
                'A resposta do modelo foi truncada antes de concluir o JSON esperado.',
            )
    return next(details for kind, details in DISCOVERY_ERRORS.items() if isinstance(exc, kind))


class JobQueueFullError(CoreError):
    """Capacidade ativa da fila de jobs esgotada (HTTP 503 JOB_QUEUE_FULL)."""


class JobManagerClosedError(CoreError):
    """Gerenciador de jobs em encerramento (HTTP 503 JOB_MANAGER_STOPPING)."""


class JobNotFoundError(CoreError):
    """Job inexistente ou já removido pela retenção FIFO (HTTP 404 JOB_NOT_FOUND)."""


class JobCancelledError(CoreError):
    """Sinal cooperativo de cancelamento levantado por uma tarefa em execução."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _sanitize_error_text(text, *, redact_tokens: Sequence[str] = ()) -> str:
    """Remove controles ASCII, redige segredos configurados e trunca (DEF-04)."""
    raw = text if isinstance(text, str) else ''
    cleaned = ''.join(ch for ch in raw if not (ord(ch) < 0x20 or ord(ch) == 0x7F))
    for token in redact_tokens:
        if isinstance(token, str) and token:
            cleaned = cleaned.replace(token, '[REDACTED]')
    return cleaned[:MAX_ERROR_TEXT_CHARS]


def _require_bounded_int(value, field: str, low: int, high: int) -> int:
    if type(value) is not int or value < low or value > high:
        raise CoreError(f'{field} deve ser um inteiro entre {low} e {high}.')
    return value


def _validate_request_id(request_id) -> str:
    require_text(request_id, 'Identificador da requisição')
    if len(request_id) > MAX_REQUEST_ID_CHARS:
        raise CoreError(f'Identificador da requisição excede {MAX_REQUEST_ID_CHARS} caracteres.')
    if any(ch in request_id for ch in ('\r', '\n', '\x00')):
        raise CoreError('Identificador da requisição contém caractere de controle proibido.')
    return request_id


class _JobRecord:
    __slots__ = (
        'job_id', 'kind', 'status', 'request_id', 'run_id', 'cancel_requested',
        'created_at', 'started_at', 'finished_at', 'result', 'error',
        'created_seq', 'fingerprint', 'fingerprint_payload', 'publication_guard', 'task_fn', 'on_cancel_cleanup', 'cancel_event',
    )

    def snapshot(self) -> dict:
        return {
            'job_id': self.job_id,
            'kind': self.kind,
            'status': self.status,
            'request_id': self.request_id,
            'run_id': self.run_id,
            'cancel_requested': self.cancel_requested,
            'created_at': self.created_at,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
            'result': copy.deepcopy(self.result),
            'error': copy.deepcopy(self.error),
        }


class JobManager:
    """Fila limitada com pool reduzido de workers, idempotência e feed monotônico de eventos."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_queued: int = 16,
        max_retained_jobs: int = 128,
        max_events: int = 1000,
        redact_tokens: Sequence[str] = (),
    ):
        self.max_workers = _require_bounded_int(max_workers, 'max_workers', 1, 8)
        self.max_queued = _require_bounded_int(max_queued, 'max_queued', 1, 128)
        self.max_retained_jobs = _require_bounded_int(max_retained_jobs, 'max_retained_jobs', 1, 500)
        self.max_events = _require_bounded_int(max_events, 'max_events', 16, 5000)
        if isinstance(redact_tokens, (str, bytes)) or not isinstance(redact_tokens, Sequence):
            raise CoreError('redact_tokens deve ser uma sequência de strings.')
        tokens: list[str] = []
        for token in redact_tokens:
            if not isinstance(token, str):
                raise CoreError('redact_tokens deve conter apenas strings.')
            if token:
                tokens.append(token)
        self._redact_tokens = tuple(tokens)

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._jobs: dict[str, _JobRecord] = {}
        self._index: dict[tuple[str, str], str] = {}
        self._queue: deque[str] = deque()
        self._terminal_order: deque[str] = deque()
        self._running = 0
        self._workers: list[threading.Thread] = []
        self._closed = False
        self._created_seq = 0
        self._events: deque[dict] = deque(maxlen=self.max_events)
        self._latest_seq = 0

    # ------------------------------------------------------------------ ciclo de vida

    def __enter__(self) -> 'JobManager':
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.shutdown()

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def has_active_jobs(self) -> bool:
        """Retorna True se houver jobs em QUEUED ou RUNNING."""
        with self._lock:
            return bool(self._running > 0 or self._queue)

    def reset_for_project_switch(self, *, redact_tokens: Sequence[str] | None = None) -> None:
        """Limpa jobs e eventos efêmeros ao trocar de projeto (exige fila ociosa)."""
        new_tokens: tuple[str, ...] | None = None
        if redact_tokens is not None:
            if isinstance(redact_tokens, (str, bytes)) or not isinstance(redact_tokens, Sequence):
                raise CoreError('redact_tokens deve ser uma sequência de strings.')
            tokens: list[str] = []
            for token in redact_tokens:
                if not isinstance(token, str):
                    raise CoreError('redact_tokens deve conter apenas strings.')
                if token:
                    tokens.append(token)
            new_tokens = tuple(tokens)
        with self._cond:
            if self._closed:
                raise JobManagerClosedError('Gerenciador de jobs em encerramento.')
            if self._running > 0 or self._queue:
                raise ConflictError('Não é possível limpar jobs com operações ativas.')
            self._jobs.clear()
            self._index.clear()
            self._queue.clear()
            self._terminal_order.clear()
            self._events.clear()
            self._created_seq = 0
            self._latest_seq = 0
            if new_tokens is not None:
                self._redact_tokens = new_tokens

    # ------------------------------------------------------------------ eventos

    def _emit_locked(self, event_type: str, rec: _JobRecord, *, reason_code: str | None = None) -> None:
        templates = {
            'JOB_QUEUED': f'Job {rec.kind} enfileirado.',
            'JOB_STARTED': f'Job {rec.kind} iniciado.',
            'JOB_CANCEL_REQUESTED': f'Cancelamento solicitado para job {rec.kind}.',
            'JOB_SUCCEEDED': f'Job {rec.kind} concluído com sucesso.',
            'JOB_FAILED': f'Job {rec.kind} falhou ({reason_code}).',
            'JOB_CANCELLED': f'Job {rec.kind} cancelado.',
        }
        self._latest_seq += 1
        self._events.append({
            'seq': self._latest_seq,
            'event_type': event_type,
            'created_at': _utc_now(),
            'job_id': rec.job_id,
            'job_kind': rec.kind,
            'job_status': rec.status,
            'run_id': rec.run_id,
            'reason_code': reason_code,
            'summary': templates[event_type],
        })

    # ------------------------------------------------------------------ retenção

    def _mark_terminal_locked(self, rec: _JobRecord, status: str, *, result=None, error=None) -> None:
        rec.status = status
        rec.finished_at = _utc_now()
        rec.result = result
        rec.error = error
        rec.task_fn = None
        rec.on_cancel_cleanup = None
        self._terminal_order.append(rec.job_id)
        while len(self._terminal_order) > self.max_retained_jobs:
            evicted_id = self._terminal_order.popleft()
            evicted = self._jobs.pop(evicted_id, None)
            if evicted is not None and self._index.get((evicted.kind, evicted.request_id)) == evicted_id:
                self._index.pop((evicted.kind, evicted.request_id), None)

    # ------------------------------------------------------------------ erros

    def _error_envelope(self, reason_code: str, message: str, category: str) -> dict:
        clean_code = _sanitize_error_text(str(reason_code), redact_tokens=self._redact_tokens) or 'JOB_EXECUTION_ERROR'
        clean = _sanitize_error_text(message, redact_tokens=self._redact_tokens) or GENERIC_JOB_FAILURE_MESSAGE
        return {
            'error': clean,
            'reason_code': clean_code,
            'explanation': explain_action_error(clean_code, clean, category=category),
        }

    def _classify_exception(self, exc: BaseException, *, kind: str) -> dict:
        if kind in ('DEPENDENCY_PREPARE', 'DEPENDENCY_BUILD', 'DEPENDENCY_RUN_ARTIFACT'):
            from .routes_dependencies import dependency_error
            error = dependency_error(exc, private_text=self._redact_tokens)
            envelope = self._error_envelope(error.reason_code, str(error), error.category)
            if error.explanation is not None:
                envelope['explanation'] = error.explanation
            return envelope
        if isinstance(exc, (ProtectedAppError, ExportDeliveryError)) or kind in (
                'PROTECTED_APP_START', 'PROTECTED_APP_RESTART', 'EXPORT_DELIVERY'):
            return self._error_envelope(getattr(exc, 'reason_code', 'DELIVERY_JOB_FAILED'),
                                        'A operação de entrega falhou.', getattr(exc, 'category', 'FUNCTIONAL_FAILURE'))
        detail = 'O passo do plano falhou.' if kind == 'PLAN_RUN_NEXT' else str(exc)
        for error_type, (_, reason, message) in PLANNING_ERRORS.items():
            if isinstance(exc, error_type):
                return self._error_envelope(reason, message, 'FUNCTIONAL_FAILURE')
        if isinstance(exc, HandoffError):
            reason, message = handoff_error_details(exc)
            return self._error_envelope(reason, message, 'FUNCTIONAL_FAILURE')
        if isinstance(exc, PreviewError):
            return self._error_envelope(str(exc.reason_code), detail, 'POLICY_VIOLATION')
        if isinstance(exc, ProviderVaultError):
            category = 'POLICY_VIOLATION' if exc.status_code == 403 else 'FUNCTIONAL_FAILURE'
            return self._error_envelope(exc.reason_code, 'Falha ao acessar o cofre de provedores.', category)
        if isinstance(exc, tuple(DISCOVERY_ERRORS)):
            _, reason, message = discovery_error_details(exc)
            return self._error_envelope(reason, message, 'FUNCTIONAL_FAILURE')
        if isinstance(exc, NotFoundError):
            return self._error_envelope('RUN_NOT_FOUND', detail, 'FUNCTIONAL_FAILURE')
        if isinstance(exc, ConflictError):
            return self._error_envelope('STATE_CONFLICT', detail, 'FUNCTIONAL_FAILURE')
        if isinstance(exc, AuthorizationError):
            return self._error_envelope('AUTHORIZATION_DENIED', detail, 'POLICY_VIOLATION')
        if isinstance(exc, (CoreError, TrustStoreError, RuntimeIsolationError)):
            return self._error_envelope('CORE_CONTRACT_ERROR', detail, 'FUNCTIONAL_FAILURE')
        return self._error_envelope('JOB_EXECUTION_ERROR', GENERIC_JOB_FAILURE_MESSAGE, 'FUNCTIONAL_FAILURE')

    def replay_submission(self, kind: str, request_id: str, submission: dict) -> dict | None:
        """Consulta o job retido antes de recapturar a versão mutável do alvo."""
        with self._lock:
            job_id = self._index.get((kind, request_id))
            if job_id is None:
                return None
            rec = self._jobs[job_id]
            if rec.fingerprint_payload.get('submission') != submission:
                raise ConflictError('request_id já utilizado com parâmetros divergentes.')
            return rec.snapshot()

    # ------------------------------------------------------------------ submissão

    @staticmethod
    def _fingerprint(kind: str, fingerprint_payload: dict) -> str:
        if not isinstance(fingerprint_payload, dict):
            raise CoreError('fingerprint_payload deve ser um objeto.')
        canonical_input = dict(fingerprint_payload)
        canonical_input['kind'] = kind
        try:
            canonical = json.dumps(
                canonical_input, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False,
            )
        except (TypeError, ValueError) as error:
            raise CoreError('fingerprint_payload deve ser JSON estrito serializável.') from error
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def submit(
        self,
        *,
        kind: str,
        request_id: str,
        run_id: str | None = None,
        fingerprint_payload: dict,
        task_fn: Callable[[threading.Event], dict],
        on_cancel_cleanup: Callable[[dict], None] | None = None,
        publication_guard: Callable | None = None,
    ) -> dict:
        if kind not in VALID_JOB_KINDS:
            raise CoreError('Tipo de job inválido.')
        _validate_request_id(request_id)
        if kind in RUN_BOUND_JOB_KINDS:
            require_canonical_uuid(run_id, 'Identificador da execução')
        elif run_id is not None:
            raise CoreError(f'Job {kind} não aceita run_id.')
        if not callable(task_fn):
            raise CoreError('task_fn deve ser chamável.')
        if on_cancel_cleanup is not None and not callable(on_cancel_cleanup):
            raise CoreError('on_cancel_cleanup deve ser chamável.')
        if publication_guard is not None and not callable(publication_guard):
            raise CoreError('A guarda de publicação deve ser chamável.')
        fingerprint = self._fingerprint(kind, fingerprint_payload)

        with self._cond:
            if self._closed:
                raise JobManagerClosedError('Gerenciador de jobs em encerramento; novas submissões recusadas.')
            existing_id = self._index.get((kind, request_id))
            if existing_id is not None:
                existing = self._jobs[existing_id]
                if existing.fingerprint != fingerprint:
                    raise ConflictError(
                        'request_id já utilizado para este tipo de job com parâmetros divergentes.'
                    )
                return existing.snapshot()
            active_count = self._running + len(self._queue)
            if active_count >= self.max_workers + self.max_queued:
                raise JobQueueFullError('Fila de jobs cheia; aguarde a conclusão de jobs ativos.')

            self._created_seq += 1
            rec = _JobRecord()
            rec.job_id = str(uuid4())
            rec.kind = kind
            rec.status = 'QUEUED'
            rec.request_id = request_id
            rec.run_id = run_id
            rec.cancel_requested = False
            rec.created_at = _utc_now()
            rec.started_at = None
            rec.finished_at = None
            rec.result = None
            rec.error = None
            rec.created_seq = self._created_seq
            rec.fingerprint = fingerprint
            rec.fingerprint_payload = copy.deepcopy(fingerprint_payload)
            rec.task_fn = task_fn
            rec.on_cancel_cleanup = on_cancel_cleanup
            rec.publication_guard = publication_guard
            rec.cancel_event = threading.Event()

            self._jobs[rec.job_id] = rec
            self._index[(kind, request_id)] = rec.job_id
            self._queue.append(rec.job_id)
            self._emit_locked('JOB_QUEUED', rec)
            self._workers = [w for w in self._workers if w.is_alive()]
            if len(self._workers) < self.max_workers:
                worker = threading.Thread(
                    target=self._worker_loop,
                    name=f'udh-job-worker-{len(self._workers) + 1}',
                    daemon=True,
                )
                self._workers.append(worker)
                worker.start()
            self._cond.notify()
            return rec.snapshot()

    # ------------------------------------------------------------------ worker

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closed:
                    self._cond.wait()
                if not self._queue:
                    return
                job_id = self._queue.popleft()
                rec = self._jobs[job_id]
                if rec.cancel_event.is_set():
                    rec.cancel_requested = True
                    self._mark_terminal_locked(rec, 'CANCELLED')
                    self._emit_locked('JOB_CANCELLED', rec)
                    continue
                rec.status = 'RUNNING'
                rec.started_at = _utc_now()
                self._running += 1
                self._emit_locked('JOB_STARTED', rec)
                task_fn = rec.task_fn
                cleanup_fn = rec.on_cancel_cleanup
                cancel_event = rec.cancel_event
            try:
                self._execute(rec, task_fn, cleanup_fn, cancel_event)
            finally:
                with self._cond:
                    self._running -= 1
                    self._cond.notify_all()

    def _execute(self, rec: _JobRecord, task_fn, cleanup_fn, cancel_event: threading.Event) -> None:
        # Executado sem segurar self._lock.
        try:
            result = task_fn(cancel_event)
        except JobCancelledError:
            with self._lock:
                rec.cancel_requested = True
                self._mark_terminal_locked(rec, 'CANCELLED')
                self._emit_locked('JOB_CANCELLED', rec)
            return
        except Exception as exc:  # noqa: BLE001 - classificação ADR-025 determinística
            error = self._classify_exception(exc, kind=rec.kind)
            with self._lock:
                if cancel_event.is_set():
                    rec.cancel_requested = True
                self._mark_terminal_locked(rec, 'FAILED', error=error)
                self._emit_locked('JOB_FAILED', rec, reason_code=error['reason_code'])
            return

        stored = None
        if isinstance(result, dict):
            try:
                stored = json.loads(json.dumps(result, allow_nan=False, ensure_ascii=False))
            except (TypeError, ValueError):
                stored = None

        try:
            with rec.publication_guard() if rec.publication_guard is not None else nullcontext():
                self._publish_result(rec, result, stored, cleanup_fn, cancel_event)
        except Exception as exc:
            error = self._classify_exception(exc, kind=rec.kind)
            with self._lock:
                self._mark_terminal_locked(rec, 'FAILED', error=error)
                self._emit_locked('JOB_FAILED', rec, reason_code=error['reason_code'])

    def _publish_result(self, rec, result, stored, cleanup_fn, cancel_event):
        need_cleanup = False
        with self._lock:
            if cancel_event.is_set() and cleanup_fn is not None:
                need_cleanup = True
            elif stored is None:
                error = self._error_envelope('JOB_EXECUTION_ERROR', GENERIC_JOB_FAILURE_MESSAGE, 'FUNCTIONAL_FAILURE')
                if cancel_event.is_set():
                    rec.cancel_requested = True
                self._mark_terminal_locked(rec, 'FAILED', error=error)
                self._emit_locked('JOB_FAILED', rec, reason_code=error['reason_code'])
                return
            else:
                if cancel_event.is_set():
                    rec.cancel_requested = True
                self._mark_terminal_locked(rec, 'SUCCEEDED', result=stored)
                self._emit_locked('JOB_SUCCEEDED', rec)
                return

        if need_cleanup:
            try:
                cleanup_fn(result)
            except Exception:  # noqa: BLE001
                error = self._error_envelope(
                    'JOB_CANCEL_CLEANUP_FAILED',
                    'Falha ao desfazer o efeito do job cancelado.',
                    'FUNCTIONAL_FAILURE',
                )
                with self._lock:
                    rec.cancel_requested = True
                    self._mark_terminal_locked(rec, 'FAILED', error=error)
                    self._emit_locked('JOB_FAILED', rec, reason_code=error['reason_code'])
                return
            with self._lock:
                rec.cancel_requested = True
                self._mark_terminal_locked(rec, 'CANCELLED')
                self._emit_locked('JOB_CANCELLED', rec)

    # ------------------------------------------------------------------ consultas

    def _get_locked(self, job_id: str) -> _JobRecord:
        require_canonical_uuid(job_id, 'Identificador do job')
        rec = self._jobs.get(job_id)
        if rec is None:
            raise JobNotFoundError('Job não encontrado ou fora da janela de retenção.')
        return rec

    def get_job(self, job_id: str) -> dict:
        with self._lock:
            return self._get_locked(job_id).snapshot()

    def list_jobs(
        self,
        *,
        status: str | None = None,
        kind: str | None = None,
        run_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        if status is not None and status not in VALID_JOB_STATES:
            raise CoreError('Filtro status inválido.')
        if kind is not None and kind not in VALID_JOB_KINDS:
            raise CoreError('Filtro kind inválido.')
        if run_id is not None:
            require_canonical_uuid(run_id, 'Identificador da execução')
        _require_bounded_int(limit, 'limit', 1, 200)
        _require_bounded_int(offset, 'offset', 0, MAX_INT64)
        with self._lock:
            matched = [
                rec for rec in self._jobs.values()
                if (status is None or rec.status == status)
                and (kind is None or rec.kind == kind)
                and (run_id is None or rec.run_id == run_id)
            ]
            matched.sort(key=lambda r: r.created_seq, reverse=True)
            page = matched[offset:offset + limit]
            return {
                'jobs': [rec.snapshot() for rec in page],
                'total': len(matched),
                'limit': limit,
                'offset': offset,
                'has_more': offset + len(page) < len(matched),
            }

    def cancel_job(self, job_id: str) -> dict:
        with self._cond:
            rec = self._get_locked(job_id)
            if rec.status in TERMINAL_JOB_STATES:
                raise ConflictError(f'Job já está em estado terminal ({rec.status}).')
            if rec.status == 'QUEUED':
                try:
                    self._queue.remove(rec.job_id)
                except ValueError:
                    pass
                rec.cancel_requested = True
                rec.cancel_event.set()
                self._mark_terminal_locked(rec, 'CANCELLED')
                self._emit_locked('JOB_CANCELLED', rec)
                return rec.snapshot()
            if not rec.cancel_requested:
                rec.cancel_requested = True
                rec.cancel_event.set()
                self._emit_locked('JOB_CANCEL_REQUESTED', rec)
            return rec.snapshot()

    def list_events(self, *, since_seq: int = 0, limit: int = 100) -> dict:
        _require_bounded_int(since_seq, 'since_seq', 0, MAX_INT64)
        _require_bounded_int(limit, 'limit', 1, 500)
        with self._lock:
            newer = [ev for ev in self._events if ev['seq'] > since_seq]
            page = [dict(ev) for ev in newer[:limit]]
            latest_seq = self._latest_seq
            if self._events:
                oldest_seq = self._events[0]['seq']
                truncated = oldest_seq > 1 and since_seq < oldest_seq - 1
            else:
                oldest_seq = None
                truncated = since_seq < latest_seq
            return {
                'events': page,
                'latest_seq': latest_seq,
                'oldest_seq': oldest_seq,
                'has_more': len(newer) > limit,
                'truncated': truncated,
            }

    # ------------------------------------------------------------------ encerramento

    def shutdown(self, timeout: float = 5.0) -> dict:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (0 <= timeout <= 60):
            raise CoreError('timeout de shutdown deve estar entre 0 e 60 segundos.')
        cancelled_queued = 0
        cancel_requested_running = 0
        with self._cond:
            if not self._closed:
                self._closed = True
                while self._queue:
                    rec = self._jobs[self._queue.popleft()]
                    rec.cancel_requested = True
                    rec.cancel_event.set()
                    self._mark_terminal_locked(rec, 'CANCELLED')
                    self._emit_locked('JOB_CANCELLED', rec)
                    cancelled_queued += 1
                for rec in self._jobs.values():
                    if rec.status == 'RUNNING' and not rec.cancel_requested:
                        rec.cancel_requested = True
                        rec.cancel_event.set()
                        self._emit_locked('JOB_CANCEL_REQUESTED', rec)
                        cancel_requested_running += 1
            self._cond.notify_all()
            workers = list(self._workers)
        deadline = time.monotonic() + float(timeout)
        current = threading.current_thread()
        for worker in workers:
            if worker is current:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            worker.join(timeout=remaining)
        return {
            'cancelled_queued': cancelled_queued,
            'cancel_requested_running': cancel_requested_running,
            'workers_alive': sum(1 for w in workers if w.is_alive()),
        }
