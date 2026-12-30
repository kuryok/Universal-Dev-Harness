"""Orquestra descoberta e encaminhamento de um snapshot para SPEC (local, OpenCode Zen ou OpenRouter gratuito)."""

import argparse
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from uuid import uuid4

try:
    import resource
except ImportError:
    resource = None

from ..knowledge import skill_catalog
from ..adapters.pi import PiAdapter
from .discovery_session import DiscoveryGap, DiscoverySession
from ..core.domain import CoreError, require_canonical_uuid, require_sha256, require_text, strict_json_loads
from ..execution.gateway import (
    COST_METERED_BACKENDS,
    GatewayConfig,
    InferenceGateway,
    OPENCODE_ZEN_PUBLIC_TOKEN,
    PAID_BACKENDS,
    list_opencode_zen_free_models,
)
from ..core.policy import policy_v2_sha256
from ..execution.providers import ProviderVaultError, _validate_model_id
from ..execution.runtime import ResourceLimits
from .spec_handoff import SnapshotContractError, snapshot_digest, validate_spec_snapshot
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStore


_DISCOVERY_SKILL_ID = 'grill-with-docs-udh'
_CHANGE_ID = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
_REASON_CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{1,63}$')
_GATEWAY_VERDICT_RE = re.compile(r'^[a-z0-9_]{1,64}$')
VALID_DISCOVERY_STATUSES = ('DISCOVERY', 'DRAFT', 'SPEC_READY')
VALID_DISCOVERY_BACKENDS = ('local_discovery', 'opencode_zen_free', 'openrouter_free', *PAID_BACKENDS)
_CONTEXT_LIMIT = 8192
_MAX_CHANGE_REQUESTS = 8
_MAX_DRAFT_REVISIONS = 3
_MAX_CHANGE_REQUEST_REASON = 1000
_MAX_CHANGE_REQUEST_REASON_RAW = 2000
_MAX_CHANGE_REQUEST_ID = 256
_SUMMARY_MAX_BYTES = 32768
_FORBIDDEN_SUMMARY_DIRS = ('udh', 'runtime', 'tests', 'bootstrap', '.git')


def _validate_cr_request_id(request_id) -> str:
    try:
        require_text(request_id, 'ID da requisição do pedido de alteração')
    except CoreError as error:
        raise DiscoveryFlowError(str(error)) from None
    if len(request_id) > _MAX_CHANGE_REQUEST_ID:
        raise DiscoveryFlowError('ID da requisição do pedido de alteração excede o limite.')
    if any(ch in request_id for ch in ('\r', '\n', '\x00')):
        raise DiscoveryFlowError('ID da requisição do pedido de alteração contém caractere de controle proibido.')
    return request_id


def _normalize_change_request_reason(reason) -> str:
    if type(reason) is not str:
        raise DiscoveryFlowError('Justificativa do pedido de alteração deve ser texto.')
    if '\x00' in reason:
        raise DiscoveryFlowError('Justificativa do pedido de alteração contém caractere proibido.')
    try:
        reason.encode('utf-8')
    except UnicodeError:
        raise DiscoveryFlowError('Justificativa do pedido de alteração deve ser UTF-8.') from None
    if len(reason) > _MAX_CHANGE_REQUEST_REASON_RAW:
        raise DiscoveryFlowError('Justificativa do pedido de alteração excede o limite bruto permitido.')
    normalized = reason.strip()
    if not 1 <= len(normalized) <= _MAX_CHANGE_REQUEST_REASON:
        raise DiscoveryFlowError('Justificativa do pedido de alteração deve ter de 1 a 1000 caracteres.')
    return normalized


class DiscoveryFlowError(CoreError):
    """O fluxo não conseguiu produzir ou verificar uma proposta válida."""

    def __init__(
        self,
        message: str = '',
        *,
        reason_code: str | None = None,
        http_status: int | None = None,
        retry_after_seconds: int | None = None,
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds


class DraftContractError(DiscoveryFlowError):
    """Rejeição de conteúdo, distinguível de falhas de transporte e política."""


_ALLOWED_FINISH_REASONS = frozenset({
    'stop', 'length', 'content_filter', 'tool_calls', 'function_call', 'error', 'other',
})
_UPSTREAM_ERROR_VERDICTS = frozenset({
    'upstream_incomplete', 'upstream_or_client_error', 'zen_inference_failed', 'response_budget_exceeded',
})
_REQUEST_REJECTED_VERDICTS = frozenset({
    'provider_stream_error', 'provider_invalid_event', 'provider_not_streaming',
    'zen_invalid_response', 'zen_invalid_message', 'zen_empty_content', 'zen_tools_present',
})


def _read_last_gateway_audit(audit_path: Path, *, invocation_id: str, backend: str) -> dict:
    info: dict = {}
    try:
        lines = [ln for ln in audit_path.read_text(encoding='utf-8').splitlines() if ln.strip()]
        if not lines:
            return info
        last = strict_json_loads(lines[-1], 'Auditoria do gateway')
        if not isinstance(last, dict):
            return info
        info['confirmed'] = (len(lines) == 1 and last.get('purpose') == 'inference'
                             and last.get('run_id') == invocation_id and last.get('backend') == backend
                             and last.get('status') == 200)
        verdict = last.get('verdict')
        if isinstance(verdict, str) and _GATEWAY_VERDICT_RE.fullmatch(verdict):
            info['verdict'] = verdict
        retry_after = last.get('retry_after_seconds')
        if type(retry_after) is int and 0 <= retry_after <= 86400:
            info['retry_after_seconds'] = retry_after
        finish_reason = last.get('finish_reason')
        if isinstance(finish_reason, str) and finish_reason in _ALLOWED_FINISH_REASONS:
            info['finish_reason'] = finish_reason
        if info['confirmed'] and type(last.get('max_output_tokens')) is int and 1 <= last['max_output_tokens'] <= 16384:
            info['max_output_tokens'] = last['max_output_tokens']
    except (OSError, CoreError, UnicodeError):
        return {}
    return info


def _classify_gateway_failure(audit: Mapping[str, object]) -> tuple[str | None, int | None, int | None]:
    verdict = audit.get('verdict')
    retry_after = audit.get('retry_after_seconds')
    finish_reason = audit.get('finish_reason')
    if verdict == 'provider_http_429':
        safe_ra = retry_after if type(retry_after) is int and 0 <= retry_after <= 86400 else None
        return 'PROVIDER_RATE_LIMITED', 429, safe_ra
    if isinstance(verdict, str) and (
        re.fullmatch(r'provider_http_5[0-9][0-9]', verdict) or verdict in _UPSTREAM_ERROR_VERDICTS
    ):
        return 'PROVIDER_UPSTREAM_ERROR', 502, None
    if isinstance(verdict, str) and (
        re.fullmatch(r'provider_http_4[0-9][0-9]', verdict) or verdict in _REQUEST_REJECTED_VERDICTS
    ):
        return 'PROVIDER_REQUEST_REJECTED', 502, None
    if verdict == 'zen_finish_length' or (verdict == 'real_stream_complete' and finish_reason == 'length'):
        return 'DISCOVERY_OUTPUT_TRUNCATED', 502, None
    return None, None, None


class DiscoverySessionNotFoundError(DiscoveryFlowError):
    """A sessão solicitada não existe."""


class DiscoverySchemaRequiredError(DiscoveryFlowError):
    """O banco precisa do schema de descoberta."""


@dataclass(frozen=True)
class DiscoveryConfig:
    skill_path: Path
    port: int | None
    model: str
    trust_store: TrustStore
    cli_path: Path
    node_dir: Path
    backend: str = 'local_discovery'
    secret_resolver: Callable[[], str | None] | None = None
    connection_factory: Callable[[], http.client.HTTPConnection] | None = None
    timeout_seconds: int = 30
    before_cli: Callable[[], bool] | None = None
    validate_public: Callable[[dict], None] | None = None
    allow_paid_inference: bool = False
    max_output_tokens: int | None = None
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    model_resolver: Callable[[], str] | None = None
    budget_resolver: Callable[[], Mapping[str, object] | None] | None = None

    def __post_init__(self):
        if self.backend not in VALID_DISCOVERY_BACKENDS or type(self.model) is not str:
            raise DiscoveryFlowError('Configuração de descoberta inválida.')
        normalized_model = self.model[len('models/'):] if (
            self.backend == 'gemini' and self.model.startswith('models/')
        ) else self.model
        if normalized_model != self.model:
            object.__setattr__(self, 'model', normalized_model)
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}', self.model)
                or not isinstance(self.trust_store, TrustStore)
                or type(self.timeout_seconds) is not int
                or type(self.allow_paid_inference) is not bool
                or (self.before_cli is not None and not callable(self.before_cli))
                or (self.validate_public is not None and not callable(self.validate_public))
                or (self.model_resolver is not None and not callable(self.model_resolver))
                or (self.budget_resolver is not None and not callable(self.budget_resolver))):
            raise DiscoveryFlowError('Configuração de descoberta inválida.')
        if self.backend == 'local_discovery':
            if (type(self.port) is not int or not 1 <= self.port <= 65535
                    or self.secret_resolver is not None or self.connection_factory is not None
                    or self.allow_paid_inference or self.budget_resolver is not None
                    or self.max_output_tokens is not None or self.max_total_tokens is not None
                    or self.max_cost_usd is not None
                    or not 1 <= self.timeout_seconds <= 60):
                raise DiscoveryFlowError('Configuração local de descoberta inválida.')
        elif self.backend == 'opencode_zen_free':
            if (self.port is not None or not self.model.endswith('-free')
                    or not callable(self.secret_resolver)
                    or self.allow_paid_inference or self.budget_resolver is not None
                    or self.max_output_tokens is not None or self.max_total_tokens is not None
                    or self.max_cost_usd is not None
                    or (self.connection_factory is not None and not callable(self.connection_factory))
                    or not 1 <= self.timeout_seconds <= 90):
                raise DiscoveryFlowError('Configuração opencode_zen_free de descoberta inválida.')
        elif self.backend == 'openrouter_free':
            if (self.port is not None or not self.model.endswith(':free')
                    or not callable(self.secret_resolver)
                    or self.allow_paid_inference or self.budget_resolver is not None
                    or self.max_output_tokens is not None or self.max_total_tokens is not None
                    or self.max_cost_usd is not None
                    or (self.connection_factory is not None and not callable(self.connection_factory))
                    or not 1 <= self.timeout_seconds <= 90):
                raise DiscoveryFlowError('Configuração openrouter_free de descoberta inválida.')
        else:  # PAID_BACKENDS
            if self.max_cost_usd is not None and self.backend not in COST_METERED_BACKENDS:
                raise DiscoveryFlowError('Teto em USD exige um provedor com medição de custo verificável.')
            if (self.port is not None
                    or self.allow_paid_inference is not True
                    or not callable(self.secret_resolver)
                    or (self.connection_factory is not None and not callable(self.connection_factory))
                    or not 1 <= self.timeout_seconds <= 90):
                raise DiscoveryFlowError(f'Configuração {self.backend} de descoberta inválida.')
            if self.max_output_tokens is not None and (
                    type(self.max_output_tokens) is not int or not 64 <= self.max_output_tokens <= 16384):
                raise DiscoveryFlowError('max_output_tokens de descoberta pago fora da faixa permitida (64..16384).')
            if self.max_total_tokens is not None and (
                    type(self.max_total_tokens) is not int or not 1000 <= self.max_total_tokens <= 1000000):
                raise DiscoveryFlowError('max_total_tokens de descoberta pago fora da faixa permitida (1000..1000000).')
            if self.max_cost_usd is not None and (
                    isinstance(self.max_cost_usd, bool)
                    or not isinstance(self.max_cost_usd, (int, float))
                    or not math.isfinite(self.max_cost_usd)
                    or not (0.01 <= float(self.max_cost_usd) <= 25.0)):
                raise DiscoveryFlowError('max_cost_usd de descoberta pago fora da faixa permitida (0.01..25.0).')
        for name in ('skill_path', 'cli_path', 'node_dir'):
            path = Path(getattr(self, name))
            if not path.is_absolute():
                raise DiscoveryFlowError('Os caminhos confiáveis da descoberta devem ser absolutos.')
            object.__setattr__(self, name, path)

    @classmethod
    def for_opencode_zen_free(
        cls,
        *,
        skill_path: Path,
        model: str,
        trust_store: TrustStore,
        cli_path: Path,
        node_dir: Path,
        secret_resolver: Callable[[], str | None] | None = None,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: int = 60,
        model_resolver: Callable[[], str] | None = None,
    ) -> 'DiscoveryConfig':
        """Construtor explícito para o backend endurecido opencode_zen_free (padrão: token 'public')."""
        resolver = secret_resolver if secret_resolver is not None else (lambda: OPENCODE_ZEN_PUBLIC_TOKEN)
        return cls(
            skill_path=skill_path,
            port=None,
            model=model,
            trust_store=trust_store,
            cli_path=cli_path,
            node_dir=node_dir,
            backend='opencode_zen_free',
            secret_resolver=resolver,
            connection_factory=connection_factory,
            timeout_seconds=timeout_seconds,
            model_resolver=model_resolver,
        )

    @classmethod
    def for_openrouter_free(
        cls,
        *,
        skill_path: Path,
        model: str,
        trust_store: TrustStore,
        cli_path: Path,
        node_dir: Path,
        secret_resolver: Callable[[], str | None],
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: int = 60,
        model_resolver: Callable[[], str] | None = None,
    ) -> 'DiscoveryConfig':
        """Construtor explícito para o backend endurecido openrouter_free (exige secret_resolver)."""
        return cls(
            skill_path=skill_path,
            port=None,
            model=model,
            trust_store=trust_store,
            cli_path=cli_path,
            node_dir=node_dir,
            backend='openrouter_free',
            secret_resolver=secret_resolver,
            connection_factory=connection_factory,
            timeout_seconds=timeout_seconds,
            model_resolver=model_resolver,
        )

    @classmethod
    def for_paid_provider(
        cls,
        *,
        backend: str,
        skill_path: Path,
        model: str,
        trust_store: TrustStore,
        cli_path: Path,
        node_dir: Path,
        secret_resolver: Callable[[], str | None],
        allow_paid_inference: bool = False,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: int = 60,
        max_output_tokens: int | None = None,
        max_total_tokens: int | None = None,
        max_cost_usd: float | None = None,
        model_resolver: Callable[[], str] | None = None,
        budget_resolver: Callable[[], Mapping[str, object] | None] | None = None,
    ) -> 'DiscoveryConfig':
        """Construtor explícito para provedor externo pago (exige allow_paid_inference=True e secret_resolver)."""
        if backend not in PAID_BACKENDS:
            raise DiscoveryFlowError(f'Backend pago não suportado na descoberta: {backend}.')
        return cls(
            skill_path=skill_path,
            port=None,
            model=model,
            trust_store=trust_store,
            cli_path=cli_path,
            node_dir=node_dir,
            backend=backend,
            secret_resolver=secret_resolver,
            connection_factory=connection_factory,
            timeout_seconds=timeout_seconds,
            allow_paid_inference=allow_paid_inference,
            max_output_tokens=max_output_tokens,
            max_total_tokens=max_total_tokens,
            max_cost_usd=max_cost_usd,
            model_resolver=model_resolver,
            budget_resolver=budget_resolver,
        )


def _load_discovery_skill(path: Path, *, phase: str) -> skill_catalog.LoadedSkill:
    try:
        return skill_catalog._load_configured_skill(_DISCOVERY_SKILL_ID, path, phase=phase)
    except skill_catalog.SkillCatalogError as error:
        raise DiscoveryFlowError(f'Skill de descoberta recusada ({error.reason_code}).') from None


def _unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise DiscoveryFlowError('Proposta do agente contém campo repetido.')
    return result


def _invalid_json_value(_):
    raise DiscoveryFlowError('Proposta do agente contém constante inválida.')


def _proposal(text):
    try:
        if type(text) is not str or not text.strip():
            raise DraftContractError('Proposta ausente.', reason_code='DISCOVERY_JSON_MISSING')
        if len(text.encode('utf-8')) > 262144:
            raise DraftContractError('Proposta excessiva.', reason_code='DISCOVERY_SNAPSHOT_SIZE')
        if text.lstrip().startswith(('```', '~~~')):
            raise DraftContractError('JSON entre cercas Markdown.', reason_code='DISCOVERY_JSON_FENCED')
        obj = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_json_value)
        json.dumps(obj, ensure_ascii=False).encode('utf-8')
    except UnicodeEncodeError:
        raise DraftContractError('O conteúdo deve ser UTF-8.', reason_code='DISCOVERY_ARTIFACT_TYPE') from None
    except (ValueError, RecursionError, DiscoveryFlowError) as error:
        if isinstance(error, DraftContractError):
            raise
        raise DraftContractError('JSON inválido.', reason_code='DISCOVERY_JSON_INVALID') from None
    if type(obj) is not dict:
        raise DraftContractError('Objeto JSON esperado.', reason_code='DISCOVERY_JSON_SHAPE')
    return obj


def _artifacts(draft):
    if (not {'proposal', 'tasks', 'specs'} <= draft.keys() <= {'proposal', 'tasks', 'specs', 'design'}):
        raise DraftContractError('Campos inválidos no rascunho documental.', reason_code='DISCOVERY_ARTIFACT_FIELDS')

    if type(draft['specs']) is not dict:
        raise DraftContractError('Capacidades inválidas.', reason_code='DISCOVERY_ARTIFACT_TYPE')

    def markdown(text):
        if type(text) is not str:
            raise DraftContractError('Rascunho documental deve conter textos Markdown.', reason_code='DISCOVERY_ARTIFACT_TYPE')
        try:
            return text.encode('utf-8')
        except UnicodeError:
            raise DraftContractError('Rascunho documental deve ser UTF-8.', reason_code='DISCOVERY_ARTIFACT_TYPE') from None

    return {**{key: markdown(value) for key, value in draft.items() if key != 'specs'},
            'specs': {key: markdown(value) for key, value in draft['specs'].items()}}


class DiscoveryFlow:
    """Operações para o chamador local confiável; estado persistido em SQLite v9+."""

    def __init__(self, store, config: DiscoveryConfig):
        if not isinstance(config, DiscoveryConfig):
            raise DiscoveryFlowError('Configuração local de descoberta obrigatória.')
        self._store, self._config = store, config

    @contextmanager
    def _transaction(self, *, write=False):
        with self._store._connection('rw' if write else 'ro') as db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            if self._store._validate_schema(db) < 9:
                raise DiscoverySchemaRequiredError('Sessões de descoberta requerem migração explícita para SQLite v9 ou superior.')
            yield db
            db.commit()

    @staticmethod
    def _load(db, sid):
        require_canonical_uuid(sid, 'ID da sessão de descoberta')
        row = db.execute('SELECT * FROM discovery_sessions WHERE session_id = ?', (sid,)).fetchone()
        if row is None:
            raise DiscoverySessionNotFoundError('Sessão de descoberta não encontrada.')
        return row, strict_json_loads(row['payload_json'], 'Sessão de descoberta')

    @staticmethod
    def _state(data):
        return DiscoverySession(data['rounds'], tuple(DiscoveryGap(**gap) for gap in data['gaps']))

    @staticmethod
    def _change_requests_raw(data):
        if 'change_requests' not in data:
            return []
        raw = data['change_requests']
        if type(raw) is not list:
            raise DiscoveryFlowError('Lista de pedidos de alteração inválida.')
        return raw

    @staticmethod
    def _draft_revision_attempts(data):
        if 'draft_revision_attempts' not in data:
            return 0
        raw = data['draft_revision_attempts']
        if type(raw) is not int or not 0 <= raw <= _MAX_DRAFT_REVISIONS:
            raise DiscoveryFlowError('Contador de revisões de rascunho inválido.')
        return raw

    @staticmethod
    def _public_change_request(item):
        if type(item) is not dict:
            raise DiscoveryFlowError('Pedido de alteração persistido inválido.')
        resolved = item.get('resolved_snapshot_sha256')
        if item['status'] == 'RESOLVED':
            require_sha256(resolved, 'Digest do snapshot resolvido')
        elif resolved is not None:
            raise DiscoveryFlowError('Pedido de alteração persistido inconsistente.')
        return {
            'change_request_id': item['change_request_id'],
            'snapshot_sha256': item['snapshot_sha256'],
            'reason': item['reason'],
            'status': item['status'],
            'resolved_snapshot_sha256': resolved,
        }

    @classmethod
    def _has_open_change_request(cls, data):
        return any(item.get('status') == 'OPEN' for item in cls._change_requests_raw(data))

    @classmethod
    def _retry_allowed(cls, data):
        return (data.get('draft_retry_allowed') is True and data['draft_attempts'] == 1
                and not data['draft'] and not data['approval'] and not data['handoff']
                and cls._state(data).ready_for_document_review)

    def authorize_legacy_draft_retry(self, sid, revision, *, approval_ref):
        """Autorização local explícita para uma falha anterior ao diagnóstico estruturado."""
        require_text(approval_ref, 'Referência de autorização')
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, revision)
            if ('draft_retry_allowed' in data or data['draft_attempts'] != 1
                    or data['draft'] or data['approval'] or not self._state(data).ready_for_document_review):
                raise ConflictError('Sessão incompatível com a recuperação excepcional.')
            invocation = f'discovery-{sid}-{revision}'
            path = self._config.trust_store.audit_path_for(invocation)
            lines = path.read_text(encoding='utf-8').splitlines()
            if len(lines) != 1:
                raise ConflictError('A auditoria anterior não identifica uma única chamada.')
            record = strict_json_loads(lines[0], 'Auditoria de descoberta')
            if (type(record) is not dict or type(record.get('usage')) is not dict
                    or type(record['usage'].get('cost')) not in (int, float)
                    or record.get('run_id') != invocation or record.get('purpose') != 'inference'
                    or record.get('backend') != 'openrouter_free' or record.get('status') != 200
                    or record.get('verdict') != 'real_stream_complete' or record.get('finish_reason') != 'stop'
                    or record.get('usage', {}).get('cost') != 0):
                raise ConflictError('A auditoria anterior não permite recuperação excepcional.')
            data.update(draft_retry_allowed=True, legacy_retry_approval=approval_ref)
            return self._save(db, row, data)

    def _public(self, row, data, revision=None):
        state = self._state(data)
        session = {**{key: data[key] for key in ('rounds', 'discovery_attempts', 'draft_attempts', 'draft',
                                              'snapshot_sha256', 'approval', 'handoff')},
                'session_id': row['session_id'], 'change_id': row['change_id'],
                'revision': row['revision'] if revision is None else revision,
                'open_gaps': [asdict(gap) for gap in state.open_gaps],
                'ready_for_document_review': state.ready_for_document_review,
                'draft_retry_allowed': self._retry_allowed(data),
                'draft_revision_attempts': self._draft_revision_attempts(data),
                'change_requests': [self._public_change_request(item) for item in self._change_requests_raw(data)],
                'status': 'SPEC_READY' if data['handoff'] else ('DRAFT' if data['draft'] else 'DISCOVERY')}
        if self._config.validate_public is not None:
            self._config.validate_public(session)
        return session

    @classmethod
    def _summary(cls, row, data):
        state = cls._state(data)
        status = 'SPEC_READY' if data['handoff'] else ('DRAFT' if data['draft'] else 'DISCOVERY')
        return {
            'session_id': row['session_id'], 'change_id': row['change_id'], 'revision': row['revision'],
            'status': status, 'rounds': data['rounds'], 'discovery_attempts': data['discovery_attempts'],
            'draft_retry_allowed': cls._retry_allowed(data),
            'draft_attempts': data['draft_attempts'], 'open_gaps_count': len(state.open_gaps),
            'ready_for_document_review': state.ready_for_document_review,
            'has_draft': bool(data['draft']), 'snapshot_sha256': data['snapshot_sha256'],
            'has_approval': bool(data['approval']), 'has_handoff': bool(data['handoff']),
        }

    def list_sessions(self, *, change_id=None, status=None, limit=50, offset=0):
        """Consulta resumos das sessões sem gravar no banco."""
        if change_id is not None and (type(change_id) is not str or len(change_id) > 64
                                      or not _CHANGE_ID.fullmatch(change_id)):
            raise DiscoveryFlowError('ID de change inválido para descoberta.')
        if status is not None and (type(status) is not str or status not in VALID_DISCOVERY_STATUSES):
            raise DiscoveryFlowError('Status de descoberta inválido.')
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or not 0 <= offset < 1 << 63:
            raise DiscoveryFlowError('Paginação de descoberta inválida.')
        page = []
        total = 0
        with self._transaction() as db:
            columns = 'SELECT session_id, change_id, revision, payload_json FROM discovery_sessions'
            order = ' ORDER BY rowid DESC, session_id DESC'
            rows = (db.execute(columns + order) if change_id is None else
                    db.execute(columns + ' WHERE change_id = ?' + order, (change_id,)))
            for row in rows:
                data = strict_json_loads(row['payload_json'], 'Sessão de descoberta')
                summary = self._summary(row, data)
                if status is not None and summary['status'] != status:
                    continue
                if offset <= total < offset + limit:
                    page.append(summary)
                total += 1
        result = {'sessions': page, 'total': total, 'limit': limit, 'offset': offset,
                  'has_more': offset + len(page) < total}
        if self._config.validate_public is not None:
            self._config.validate_public(result)
        return result

    @staticmethod
    def _expect_revision(row, revision):
        if type(revision) is not int or row['revision'] != revision:
            raise ConflictError('Revisão da sessão de descoberta obsoleta.')

    @classmethod
    def _editable(cls, row, data, revision):
        cls._expect_revision(row, revision)
        if data['handoff']:
            raise ConflictError('Sessão já encaminhada para SPEC.')

    def _save(self, db, row, data):
        rev = row['revision'] + 1
        session = self._public(row, data, revision=rev)
        db.execute('UPDATE discovery_sessions SET revision = ?, payload_json = ? WHERE session_id = ?',
                   (rev, json.dumps(data, ensure_ascii=False, separators=(',', ':')), row['session_id']))
        return session

    def create(self, change_id, idea, *, context=''):
        if type(change_id) is not str or len(change_id) > 64 or not _CHANGE_ID.fullmatch(change_id):
            raise DiscoveryFlowError('ID de change inválido para descoberta.')
        if type(idea) is not str or not idea.strip() or type(context) is not str:
            raise DiscoveryFlowError('Ideia e contexto devem ser textos válidos.')
        try:
            if len(idea.encode('utf-8')) + len(context.encode('utf-8')) > _CONTEXT_LIMIT:
                raise DiscoveryFlowError('Ideia e contexto excedem 8 KiB.')
        except UnicodeError:
            raise DiscoveryFlowError('Ideia e contexto devem ser UTF-8.') from None
        _load_discovery_skill(self._config.skill_path, phase='DISCOVER')
        sid = str(uuid4())
        data = dict(idea=idea, context=context, rounds=0, gaps=[], discovery_attempts=0, draft_attempts=0,
                    draft_revision_attempts=0, draft=None, snapshot_sha256=None, draft_revision=None,
                    approval=None, handoff=None, change_requests=[])
        with self._transaction(write=True) as db:
            db.execute('INSERT INTO discovery_sessions VALUES (?, ?, ?, ?)', (sid, change_id, 0, json.dumps(data)))
            return self._public(*self._load(db, sid))

    def show(self, sid):
        with self._transaction() as db:
            return self._public(*self._load(db, sid))

    @staticmethod
    def _clear_draft(data):
        data.update(draft=None, snapshot_sha256=None, draft_revision=None, approval=None)

    def _update_answer(self, sid, revision, operation):
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, revision)
            if self._has_open_change_request(data):
                raise ConflictError('Existe pedido de alteração aberto; retire-o antes de alterar respostas.')
            before = self._state(data)
            try:
                after = operation(before)
            except ValueError as error:
                raise DiscoveryFlowError(str(error)) from error
            if after == before:
                return self._public(row, data)
            self._clear_draft(data)
            data['draft_retry_allowed'] = False
            data['gaps'] = [asdict(gap) for gap in after.gaps]
            return self._save(db, row, data)

    def answer(self, sid, revision, gap_id, answer):
        return self._update_answer(sid, revision, lambda state: state.record_answer(gap_id, answer))

    def confirm(self, sid, revision, gap_id, digest):
        return self._update_answer(sid, revision, lambda state: state.confirm_resolution(gap_id, digest))

    def _invoke(self, sid, key, phase, prompt, skill, change_id):
        config = self._config
        invocation_id = f'discovery-{sid}-{key}'
        is_zen = config.backend == 'opencode_zen_free'
        is_paid = config.backend in PAID_BACKENDS
        is_remote = config.backend != 'local_discovery'

        active_model = config.model
        if config.model_resolver is not None:
            try:
                raw_resolved = config.model_resolver()
                active_model = _validate_model_id(config.backend, raw_resolved, field='Modelo de descoberta')
            except ProviderVaultError:
                raise
            except CoreError as error:
                raise DiscoveryFlowError(f'Não foi possível resolver o modelo de descoberta ({type(error).__name__}).') from None

        if is_remote and not is_zen:
            base_max_tokens = 4096
        elif is_zen or phase == 'draft':
            base_max_tokens = 2048
        else:
            base_max_tokens = 512
        eff_max_output = config.max_output_tokens
        eff_max_total = config.max_total_tokens
        eff_max_cost = config.max_cost_usd
        if is_paid and config.budget_resolver is not None:
            try:
                dyn_budget = config.budget_resolver()
            except ProviderVaultError:
                raise
            except CoreError:
                raise DiscoveryFlowError('Não foi possível resolver o orçamento do provedor pago.') from None
            if isinstance(dyn_budget, Mapping):
                if dyn_budget.get('max_output_tokens') is not None:
                    eff_max_output = dyn_budget['max_output_tokens']
                if dyn_budget.get('max_total_tokens_per_run') is not None:
                    eff_max_total = dyn_budget['max_total_tokens_per_run']
                if 'max_cost_usd_per_run' in dyn_budget:
                    eff_max_cost = dyn_budget['max_cost_usd_per_run']

        max_tokens = (
            min(base_max_tokens, eff_max_output)
            if (is_paid and type(eff_max_output) is int)
            else base_max_tokens
        )
        call_timeout = config.timeout_seconds if is_remote else max(1, config.timeout_seconds - 1)
        container_timeout = (config.timeout_seconds + 15) if is_remote else config.timeout_seconds
        project_content = phase == 'draft' and config.backend == 'openrouter_free'
        gateway_config = GatewayConfig(
            run_id=invocation_id, policy_sha256=policy_v2_sha256(),
            audit_path=config.trust_store.audit_path_for(invocation_id), backend=config.backend,
            allowed_models=(active_model,), allow_tools=False,
            local_discovery_port=config.port, max_calls=1, max_concurrency=1,
            call_timeout_seconds=call_timeout,
            max_response_bytes=512 * 1024 if project_content else 256 * 1024,
            discovery_content_limit=256 * 1024 if project_content else None,
            local_discovery_max_tokens=min(max_tokens, 2048),
            max_output_tokens=max_tokens,
            allow_paid_inference=config.allow_paid_inference,
            max_total_tokens=eff_max_total if is_paid else None,
            max_cost_usd=eff_max_cost if is_paid else None,
            secret_resolver=config.secret_resolver,
            opencode_zen_connection_factory=config.connection_factory if is_zen else None,
            openrouter_connection_factory=config.connection_factory if config.backend == 'openrouter_free' else None,
            upstream_connection_factory=config.connection_factory if is_paid else None,
        )
        try:
            with tempfile.TemporaryDirectory(prefix='udh-discovery-') as workspace, InferenceGateway(gateway_config) as gw:
                response = PiAdapter().run(
                    workspace=Path(workspace), gateway=gw, prompt=prompt, system_prompt=skill,
                    model=active_model, allowed_tools=(), max_output_tokens=max_tokens,
                    limits=ResourceLimits(memory_mb=512, pids_limit=96, cpus=1, timeout_seconds=container_timeout),
                    forbidden_rw_roots=(config.trust_store.root,),
                )
            gw.wait_for_single_handler()
        except ProviderVaultError:
            raise
        except (CoreError, OSError) as error:
            tag = type(error).__name__
            raise DiscoveryFlowError(f'Não foi possível executar o agente de descoberta ({tag}).') from None
        audit = _read_last_gateway_audit(gateway_config.audit_path, invocation_id=invocation_id,
                                         backend=config.backend)
        text = getattr(response, 'assistant_text', None)
        stage = 'pi'
        failure = None
        try:
            err_code, err_status, retry_after = _classify_gateway_failure(audit)
            expected = {'local_discovery': 'local_stream_complete',
                        'opencode_zen_free': 'zen_stream_complete'}.get(config.backend, 'real_stream_complete')
            completed = audit.get('confirmed') and audit.get('verdict') == expected
            if not response.ok or err_code or not completed:
                code = getattr(response, 'reason_code', None)
                safe_code = code if isinstance(code, str) and _REASON_CODE_RE.fullmatch(code) else 'AGENT_INCOMPLETE'
                verdict = audit.get('verdict')
                detail = f'{safe_code}; gateway={verdict}' if verdict else safe_code
                if not response.ok and (completed or not verdict):
                    err_code, err_status = err_code or 'DISCOVERY_PI_INCOMPLETE', err_status or 502
                elif response.ok and not completed and not err_code:
                    stage = 'gateway'
                    err_code, err_status = 'PROVIDER_UPSTREAM_ERROR', 502
                raise DiscoveryFlowError(
                    f'Execução do agente de descoberta incompleta ({detail}).',
                    reason_code=err_code, http_status=err_status, retry_after_seconds=retry_after,
                )
            stage = 'json'
            output = _proposal(text)
            digest = None
            if phase == 'draft':
                stage = 'artifacts'
                artifacts = _artifacts(output)
                stage = 'snapshot'
                try:
                    digest = snapshot_digest(change_id, artifacts)
                except SnapshotContractError as error:
                    raise DraftContractError('Snapshot inválido.', reason_code=error.reason_code) from error
            return output, digest
        except DiscoveryFlowError as error:
            failure = error.reason_code or 'DISCOVERY_FLOW_ERROR'
            raise
        finally:
            record = {
                'timestamp': datetime.now(timezone.utc).isoformat(), 'run_id': invocation_id,
                'purpose': 'discovery_validation', 'phase': phase, 'stage': stage,
                'result': 'rejected' if failure else 'accepted', 'reason_code': failure,
                'assistant_text_bytes': len(text.encode('utf-8', errors='replace')) if type(text) is str else None,
                'max_output_tokens': audit.get('max_output_tokens'),
            }
            with gateway_config.audit_path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(record, separators=(',', ':')) + '\n')

    def _generate(self, sid, revision, phase):
        is_draft = phase == 'draft'
        skill = _load_discovery_skill(self._config.skill_path, phase='SPEC' if is_draft else 'DISCOVER')
        counter = 'draft_attempts' if is_draft else 'discovery_attempts'
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, revision)
            state = self._state(data)
            if is_draft:
                allowed = state.ready_for_document_review and (not data[counter] or self._retry_allowed(data))
            else:
                allowed = data[counter] < 3 and not data['draft_attempts']
            if not allowed:
                raise ConflictError('A fase ou o limite da sessão não permite essa invocação.')
            if is_draft:
                data['draft_retry_allowed'] = False
            data[counter] += 1
            attempt = self._save(db, row, data)['revision']
            prompt = json.dumps({'phase': phase, 'idea': data['idea'], 'context': data['context'],
                                 'gaps': data['gaps']}, ensure_ascii=False)
        try:
            output, digest = self._invoke(sid, attempt, phase, prompt, skill.text, row['change_id'])
        except DraftContractError:
            if is_draft and data['draft_attempts'] == 1:
                with self._transaction(write=True) as db:
                    row, current = self._load(db, sid)
                    self._editable(row, current, attempt)
                    current['draft_retry_allowed'] = True
                    self._save(db, row, current)
            raise
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, attempt)
            try:
                if is_draft:
                    data.update(draft=output, snapshot_sha256=digest, draft_revision=f'r{attempt + 1}')
                else:
                    updated = self._state(data).apply_round(output)
                    data.update(rounds=updated.rounds, gaps=[asdict(gap) for gap in updated.gaps])
            except ValueError as error:
                raise DiscoveryFlowError('A proposta do agente não atende ao contrato da fase.') from error
            return self._save(db, row, data)

    def discover(self, sid, revision):
        return self._generate(sid, revision, 'discovery')

    def draft(self, sid, revision):
        return self._generate(sid, revision, 'draft')

    def create_change_request(self, sid, revision, snapshot_sha256, reason, request_id):
        require_canonical_uuid(sid, 'ID da sessão de descoberta')
        if type(revision) is not int or revision < 0:
            raise DiscoveryFlowError('Revisão esperada da sessão deve ser inteiro não negativo.')
        require_sha256(snapshot_sha256, 'Digest do snapshot')
        normalized = _normalize_change_request_reason(reason)
        _validate_cr_request_id(request_id)
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            records = list(self._change_requests_raw(data))
            for item in records:
                if item.get('withdraw_request_id') == request_id:
                    raise ConflictError('request_id já utilizado em operação divergente.')
                if item.get('request_id') == request_id:
                    if (item.get('requested_revision'), item.get('snapshot_sha256'), item.get('reason')) == (
                        revision, snapshot_sha256, normalized,
                    ):
                        return self._public(row, data)
                    raise ConflictError('request_id já utilizado com parâmetros divergentes.')
            self._editable(row, data, revision)
            if data['approval']:
                raise ConflictError('Sessão já possui aprovação registrada.')
            if (not data['draft'] or not self._state(data).ready_for_document_review
                    or data['snapshot_sha256'] != snapshot_sha256):
                raise ConflictError('Pedido de alteração deve apontar para o rascunho vigente e sem lacunas.')
            if any(item.get('status') == 'OPEN' for item in records):
                raise ConflictError('Já existe um pedido de alteração aberto nesta sessão.')
            if len(records) >= _MAX_CHANGE_REQUESTS:
                raise ConflictError('Limite de pedidos de alteração da sessão atingido.')
            records.append({
                'change_request_id': str(uuid4()),
                'snapshot_sha256': snapshot_sha256,
                'reason': normalized,
                'status': 'OPEN',
                'resolved_snapshot_sha256': None,
                'request_id': request_id,
                'requested_revision': revision,
                'withdraw_request_id': None,
                'withdraw_requested_revision': None,
            })
            data['change_requests'] = records
            return self._save(db, row, data)

    def withdraw_change_request(self, sid, revision, snapshot_sha256, change_request_id, request_id):
        require_canonical_uuid(sid, 'ID da sessão de descoberta')
        if type(revision) is not int or revision < 0:
            raise DiscoveryFlowError('Revisão esperada da sessão deve ser inteiro não negativo.')
        require_sha256(snapshot_sha256, 'Digest do snapshot')
        require_canonical_uuid(change_request_id, 'ID do pedido de alteração')
        _validate_cr_request_id(request_id)
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            records = list(self._change_requests_raw(data))
            for item in records:
                if item.get('request_id') == request_id:
                    raise ConflictError('request_id já utilizado em operação divergente.')
                if item.get('withdraw_request_id') == request_id:
                    if (
                        item.get('withdraw_requested_revision'),
                        item.get('snapshot_sha256'),
                        item.get('change_request_id'),
                    ) == (revision, snapshot_sha256, change_request_id):
                        return self._public(row, data)
                    raise ConflictError('request_id já utilizado com parâmetros divergentes.')
            self._editable(row, data, revision)
            if data['approval']:
                raise ConflictError('Sessão já possui aprovação registrada.')
            if not data['draft'] or data['snapshot_sha256'] != snapshot_sha256:
                raise ConflictError('Retirada deve apontar para o rascunho vigente.')
            target = next((item for item in records if item.get('status') == 'OPEN'), None)
            if (target is None
                    or target.get('change_request_id') != change_request_id
                    or target.get('snapshot_sha256') != snapshot_sha256):
                raise ConflictError('Pedido de alteração aberto não corresponde ao identificador informado.')
            target['status'] = 'WITHDRAWN'
            target['withdraw_request_id'] = request_id
            target['withdraw_requested_revision'] = revision
            data['change_requests'] = records
            return self._save(db, row, data)

    def revise_draft(self, sid, revision, snapshot_sha256, change_request_id):
        require_canonical_uuid(sid, 'ID da sessão de descoberta')
        if type(revision) is not int or revision < 0:
            raise DiscoveryFlowError('Revisão esperada da sessão deve ser inteiro não negativo.')
        require_sha256(snapshot_sha256, 'Digest do snapshot')
        require_canonical_uuid(change_request_id, 'ID do pedido de alteração')
        skill = _load_discovery_skill(self._config.skill_path, phase='SPEC')
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, revision)
            if data['approval']:
                raise ConflictError('Sessão já possui aprovação registrada.')
            if (not data['draft'] or not self._state(data).ready_for_document_review
                    or data['snapshot_sha256'] != snapshot_sha256):
                raise ConflictError('Revisão deve apontar para o rascunho vigente e sem lacunas.')
            records = list(self._change_requests_raw(data))
            target = next((item for item in records if item.get('status') == 'OPEN'), None)
            if (target is None
                    or target.get('change_request_id') != change_request_id
                    or target.get('snapshot_sha256') != snapshot_sha256):
                raise ConflictError('Pedido de alteração aberto não corresponde ao identificador informado.')
            attempts = self._draft_revision_attempts(data)
            if attempts >= _MAX_DRAFT_REVISIONS:
                raise ConflictError('Limite de revisões de rascunho da sessão atingido.')
            data['draft_revision_attempts'] = attempts + 1
            attempt = self._save(db, row, data)['revision']
            prompt = json.dumps({
                'phase': 'draft',
                'idea': data['idea'],
                'context': data['context'],
                'gaps': data['gaps'],
                'previous_draft': data['draft'],
                'requested_change': {
                    'change_request_id': target['change_request_id'],
                    'snapshot_sha256': target['snapshot_sha256'],
                    'untrusted_user_request': target['reason'],
                },
            }, ensure_ascii=False)
        output, new_digest = self._invoke(sid, attempt, 'draft', prompt, skill.text, row['change_id'])
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, attempt)
            if data['approval']:
                raise ConflictError('Sessão já possui aprovação registrada.')
            if (not data['draft'] or not self._state(data).ready_for_document_review
                    or data['snapshot_sha256'] != snapshot_sha256):
                raise ConflictError('Elegibilidade da revisão mudou durante a geração.')
            records = list(self._change_requests_raw(data))
            target = next((item for item in records if item.get('status') == 'OPEN'), None)
            if (target is None
                    or target.get('change_request_id') != change_request_id
                    or target.get('snapshot_sha256') != snapshot_sha256):
                raise ConflictError('Pedido de alteração aberto mudou durante a geração.')
            if new_digest == snapshot_sha256:
                raise DiscoveryFlowError('A nova revisão não alterou o conteúdo do rascunho vigente.')
            data.update(draft=output, snapshot_sha256=new_digest, draft_revision=f'r{attempt + 1}')
            target['status'] = 'RESOLVED'
            target['resolved_snapshot_sha256'] = new_digest
            data['change_requests'] = records
            return self._save(db, row, data)

    def approve(self, sid, revision, snapshot_sha256, approval_ref):
        require_text(approval_ref, 'Referência de aprovação humana')
        if len(approval_ref) > 256:
            raise DiscoveryFlowError('Referência de aprovação humana excede o limite.')
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            self._editable(row, data, revision)
            if self._has_open_change_request(data):
                raise ConflictError('Não é possível aprovar o rascunho com pedido de alteração aberto.')
            if (not data['draft'] or not self._state(data).ready_for_document_review
                    or data['snapshot_sha256'] != snapshot_sha256):
                raise ConflictError('Aprovação deve apontar para o rascunho vigente e sem lacunas.')
            data['approval'] = {'ref': approval_ref, 'revision': data['draft_revision'], 'sha256': snapshot_sha256}
            return self._save(db, row, data)

    def handoff(self, sid, revision, request_id):
        require_text(request_id, 'ID da requisição de encaminhamento')
        if type(revision) is not int or len(request_id) > 256:
            raise DiscoveryFlowError('Identidade de encaminhamento inválida.')
        with self._transaction() as db:
            row, data = self._load(db, sid)
            previous = data['handoff']
            if previous is not None:
                if (previous['request_id'], previous['requested_revision']) != (request_id, revision):
                    raise ConflictError('Encaminhamento já registrado para outra requisição.')
                return self._public(row, data)
            self._expect_revision(row, revision)
            if self._has_open_change_request(data):
                raise ConflictError('Não é possível encaminhar o rascunho com pedido de alteração aberto.')
            approval = data['approval']
            if (not approval or not data['draft'] or not self._state(data).ready_for_document_review
                    or (approval['revision'], approval['sha256']) != (data['draft_revision'], data['snapshot_sha256'])):
                raise ConflictError('Encaminhamento exige um snapshot aprovado, vigente e sem lacunas.')
            identity = (row['change_id'], approval['revision'], approval['sha256'])
            artifacts = _artifacts(data['draft'])
        result = validate_spec_snapshot(identity[0], identity[1], artifacts, approval=identity,
                                        cli_path=self._config.cli_path, node_dir=self._config.node_dir,
                                        **({'before_cli': self._config.before_cli} if self._config.before_cli else {}))
        if result.code != 'VALIDATED' or (result.change_id, result.revision, result.snapshot_sha256) != identity:
            raise DiscoveryFlowError(f'Encaminhamento não validado pela CLI: {result.code}.')
        with self._transaction(write=True) as db:
            row, data = self._load(db, sid)
            if data['handoff'] and (data['handoff']['request_id'], data['handoff']['requested_revision']) == (request_id, revision):
                return self._public(row, data)
            self._editable(row, data, revision)
            if self._has_open_change_request(data):
                raise ConflictError('Não é possível encaminhar o rascunho com pedido de alteração aberto.')
            if (data['approval'] != approval or not self._state(data).ready_for_document_review
                    or snapshot_digest(row['change_id'], _artifacts(data['draft'])) != identity[2]):
                raise ConflictError('Elegibilidade do encaminhamento mudou durante a validação.')
            data['handoff'] = dict(request_id=request_id, requested_revision=revision,
                                   snapshot_sha256=result.snapshot_sha256, cli_version=result.cli_version)
            return self._save(db, row, data)


def _resolve_zen_secret(*, use_env_api_key: bool) -> tuple[Callable[[], str | None], str]:
    if not use_env_api_key:
        return (lambda: OPENCODE_ZEN_PUBLIC_TOKEN), 'public'
    token = os.environ.get('UDH_OPENCODE_ZEN_API_KEY') or os.environ.get('OPENCODE_API_KEY')
    if not isinstance(token, str) or not token:
        raise DiscoveryFlowError(
            'Variável de ambiente UDH_OPENCODE_ZEN_API_KEY ou OPENCODE_API_KEY ausente para --use-env-api-key.'
        )
    return (lambda: token), 'env_api_key'


def _validate_summary_out_path(raw_path: Path, *, repo_root: Path) -> Path:
    candidate = Path(raw_path)
    if candidate.is_symlink():
        raise DiscoveryFlowError('Caminho de --summary-out não pode ser symlink.')
    parent = candidate.parent
    for ancestor in (parent, *parent.parents):
        if ancestor.is_symlink():
            raise DiscoveryFlowError('Diretório pai de --summary-out não pode conter symlink.')
    if not parent.exists() or not parent.is_dir():
        raise DiscoveryFlowError('Diretório pai de --summary-out deve existir.')
    resolved_target = parent.resolve(strict=True) / candidate.name
    root_resolved = repo_root.resolve(strict=True)
    for forbidden in _FORBIDDEN_SUMMARY_DIRS:
        blocked = (root_resolved / forbidden).resolve()
        if resolved_target == blocked or resolved_target.is_relative_to(blocked):
            raise DiscoveryFlowError(f'Caminho de --summary-out proibido sob {forbidden}/.')
    return resolved_target


def _write_summary_file(target: Path, payload: dict) -> int:
    raw = (json.dumps(payload, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    if len(raw) > _SUMMARY_MAX_BYTES:
        raise DiscoveryFlowError(f'Resumo excede o teto de {_SUMMARY_MAX_BYTES} bytes.')
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise DiscoveryFlowError('Não foi possível abrir o arquivo de resumo com segurança.') from error
    try:
        stream = os.fdopen(fd, 'wb')
    except BaseException:
        os.close(fd)
        raise
    try:
        with stream:
            stream.write(raw)
    except OSError as error:
        raise DiscoveryFlowError('Falha ao gravar o arquivo de resumo.') from error
    return len(raw)


def _print_draft_for_review(print_fn: Callable[[str], None], label: str, session: dict) -> None:
    draft = session['draft']
    print_fn(f'\n--- Rascunho {label} (snapshot_sha256={session["snapshot_sha256"]}) ---')
    for field in ('proposal', 'design', 'tasks'):
        if field in draft and draft[field]:
            print_fn(f'[{field}.md]\n{draft[field].rstrip()}\n')
    for cap in sorted(draft['specs'].keys()):
        print_fn(f'[specs/{cap}/spec.md]\n{draft["specs"][cap].rstrip()}\n')
    print_fn('--- Fim do rascunho ---')


def _resolve_cli_and_node_dir(cli_path: Path | None, node_dir: Path | None) -> tuple[Path, Path]:
    if cli_path is None:
        found = shutil.which('openspec')
        if not found:
            raise DiscoveryFlowError('Executável openspec não encontrado no PATH.')
        raw_cli = Path(found)
    else:
        raw_cli = Path(cli_path)
    if not raw_cli.is_absolute():
        raw_cli = raw_cli.absolute()
    if node_dir is not None:
        resolved_node_dir = Path(node_dir)
        if not resolved_node_dir.is_absolute():
            resolved_node_dir = resolved_node_dir.absolute()
        return raw_cli, resolved_node_dir
    # Não aplicar .resolve() ao symlink openspec ao derivar node_dir (NVM/npm expõe node ao lado do symlink).
    candidate_dir = raw_cli.parent
    if not (candidate_dir / 'node').exists():
        found_node = shutil.which('node')
        if found_node:
            candidate_dir = Path(found_node).parent
    if not candidate_dir.is_absolute():
        candidate_dir = candidate_dir.absolute()
    return raw_cli, candidate_dir


def run_opencode_zen_trial(
    *,
    model: str,
    use_env_api_key: bool = False,
    timeout_seconds: int = 60,
    summary_out: Path | None = None,
    cli_path: Path | None = None,
    node_dir: Path | None = None,
    skill_path: Path | None = None,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
) -> dict:
    """Executa interativamente os casos de C5-T3b.2b-03 via opencode_zen_free em ambiente temporário isolado."""
    from .discovery_flow import DiscoveryConfig as _CanonicalDiscoveryConfig
    from ..core.service import CoreService
    from ..core.store import SQLiteStore

    repo_root = Path(__file__).resolve().parents[2]
    skill_entry = skill_catalog._select_entry(_DISCOVERY_SKILL_ID, phase='DISCOVER')
    configured_skill = skill_catalog._catalog_path(skill_entry) if skill_path is None else skill_path.absolute()
    resolved_cli, resolved_node_dir = _resolve_cli_and_node_dir(cli_path, node_dir)
    secret_resolver, auth_mode = _resolve_zen_secret(use_env_api_key=use_env_api_key)
    validated_out = _validate_summary_out_path(summary_out, repo_root=repo_root) if summary_out is not None else None

    started = time.monotonic()
    cases: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix='udh-zen-trial-') as tmp:
        root = Path(tmp)
        core = CoreService(SQLiteStore(root / 'trial.db'))
        core.initialize(schema_version=4)
        for ver in range(5, 10):
            core.migrate(ver)
        trust = TrustStore(root / 'trust-store')
        config = _CanonicalDiscoveryConfig.for_opencode_zen_free(
            skill_path=configured_skill,
            model=model,
            trust_store=trust,
            cli_path=resolved_cli,
            node_dir=resolved_node_dir,
            secret_resolver=secret_resolver,
            connection_factory=connection_factory,
            timeout_seconds=timeout_seconds,
        )
        flow = core.discovery_flow(config)

        # Caso 1: pedido completo sem lacuna material esperada
        c1_idea = (
            'Criar um comando local em Python stdlib chamado tempconv que converte temperatura '
            'de Celsius para Fahrenheit recebendo um único número decimal como argumento posicional '
            '(ex.: tempconv 25), imprime o resultado com 2 casas decimais em stdout e termina com '
            'código 0; para entrada ausente ou não numérica, imprime mensagem de erro em stderr e '
            'termina com código 2, sem persistência, sem rede e sem arquivo de configuração.'
        )
        print_fn('\n=== Caso 1 (ideia completa) ===')
        s1 = flow.create('trial-complete-idea', c1_idea)
        s1 = flow.discover(s1['session_id'], s1['revision'])
        c1_gaps = s1['open_gaps']
        print_fn(f'Lacunas abertas no Caso 1: {len(c1_gaps)}')
        c1_ok = False
        c1_handoff = None
        if not c1_gaps and s1['ready_for_document_review']:
            s1 = flow.draft(s1['session_id'], s1['revision'])
            _print_draft_for_review(print_fn, 'Caso 1', s1)
            confirm_c1 = input_fn('Aprovar rascunho do Caso 1? [s/N]: ').strip().lower()
            if confirm_c1 in ('s', 'sim', 'y', 'yes'):
                s1 = flow.approve(s1['session_id'], s1['revision'], s1['snapshot_sha256'], 'operator-trial-c1')
                s1 = flow.handoff(s1['session_id'], s1['revision'], 'req-trial-c1-handoff')
                c1_handoff = s1['handoff']
                c1_ok = s1['status'] == 'SPEC_READY'
        cases['complete_idea'] = {
            'ok': c1_ok,
            'open_gaps_count': len(c1_gaps),
            'status': s1['status'],
            'handoff': c1_handoff,
        }

        # Caso 2: ideia com lacuna material -> pergunta -> bloqueio sem confirmação -> resposta suficiente -> SPEC_READY
        c2_idea = (
            'Criar uma lista local de tarefas em linha de comando (Python stdlib) que salva e lista '
            'tarefas no computador, mas ainda não foi definido se o usuário pode apagar tarefas '
            'concluídas nem o que deve acontecer quando o arquivo de dados estiver corrompido.'
        )
        print_fn('\n=== Caso 2 (ideia com lacuna material) ===')
        s2 = flow.create('trial-material-gap', c2_idea)
        s2 = flow.discover(s2['session_id'], s2['revision'])
        c2_gaps = s2['open_gaps']
        print_fn(f'Lacunas abertas no Caso 2: {len(c2_gaps)}')
        insufficient_blocked = False
        c2_handoff = None
        c2_ok = False
        if c2_gaps:
            for gap in c2_gaps:
                print_fn(f"  - [{gap['id']}] ({gap['impact']}): {gap['question']} (motivo: {gap['reason']})")
            # Exercita bloqueio com resposta registrada mas não confirmada
            first_gap_id = c2_gaps[0]['id']
            s2 = flow.answer(s2['session_id'], s2['revision'], first_gap_id, 'Resposta provisória insuficiente.')
            try:
                flow.draft(s2['session_id'], s2['revision'])
            except ConflictError:
                insufficient_blocked = True
            for gap in c2_gaps:
                ans = input_fn(f"Resposta suficiente para [{gap['id']}]: ").strip()
                s2 = flow.answer(s2['session_id'], s2['revision'], gap['id'], ans)
                s2 = flow.confirm(
                    s2['session_id'], s2['revision'], gap['id'], hashlib.sha256(ans.encode('utf-8')).hexdigest(),
                )
            s2 = flow.draft(s2['session_id'], s2['revision'])
            _print_draft_for_review(print_fn, 'Caso 2', s2)
            confirm_c2 = input_fn('Aprovar rascunho do Caso 2? [s/N]: ').strip().lower()
            if confirm_c2 in ('s', 'sim', 'y', 'yes'):
                s2 = flow.approve(s2['session_id'], s2['revision'], s2['snapshot_sha256'], 'operator-trial-c2')
                s2 = flow.handoff(s2['session_id'], s2['revision'], 'req-trial-c2-handoff')
                c2_handoff = s2['handoff']
                c2_ok = insufficient_blocked and s2['status'] == 'SPEC_READY'
        cases['material_gap'] = {
            'ok': c2_ok,
            'open_gaps_count': len(c2_gaps),
            'gap_ids': [g['id'] for g in c2_gaps],
            'insufficient_answer_blocked': insufficient_blocked,
            'status': s2['status'],
            'handoff': c2_handoff,
        }

    peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource is not None else None
    summary = {
        'schema_version': 1,
        'profile': 'opencode_zen_free_gateway_mediated',
        'offline_local_ollama_status': 'PENDING_FUTURE_ENVIRONMENT',
        'backend': 'opencode_zen_free',
        'auth_mode': auth_mode,
        'model': model,
        'skill_sha256': skill_entry.sha256,
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'peak_rss_kib': peak_rss_kib,
        'cases': cases,
        'verdict': 'PASS' if all(item['ok'] for item in cases.values()) else 'FAIL',
    }
    if validated_out is not None:
        _write_summary_file(validated_out, summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m udh.discovery.discovery_flow',
        description='Ferramenta local do operador para ensaio real de DISC-01 via opencode_zen_free.',
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--list-free-models', action='store_true', help='Lista modelos -free em opencode.ai/zen/v1/models.')
    group.add_argument('--run-opencode-zen-trial', action='store_true', help='Executa ensaio interativo C5-T3b.2b-03.')
    parser.add_argument('--model', type=str, default=None, help='ID exato do modelo -free do catálogo OpenCode Zen.')
    parser.add_argument('--use-env-api-key', action='store_true',
                        help='Usa UDH_OPENCODE_ZEN_API_KEY ou OPENCODE_API_KEY (falha fechado se ausente; padrão: public).')
    parser.add_argument('--timeout', type=int, default=60, help='Timeout por chamada em segundos (1..90).')
    parser.add_argument('--summary-out', type=Path, default=None, help='Caminho seguro para gravar resumo JSON <= 32 KiB.')
    parser.add_argument('--openspec-cli', type=Path, default=None, help='Caminho absoluto da CLI openspec 2.1.1.')
    parser.add_argument('--node-dir', type=Path, default=None, help='Diretório contendo o binário node aprovado.')
    args = parser.parse_args(argv)

    try:
        if not 1 <= args.timeout <= 90:
            raise DiscoveryFlowError('--timeout deve estar entre 1 e 90 segundos.')
        if args.list_free_models:
            models = list_opencode_zen_free_models(timeout_seconds=min(15.0, float(args.timeout)))
            print(json.dumps({'models': models}, indent=2, ensure_ascii=False))
            return 0
        if not args.model:
            raise DiscoveryFlowError('--model <id-free> é obrigatório para --run-opencode-zen-trial.')
        summary = run_opencode_zen_trial(
            model=args.model,
            use_env_api_key=args.use_env_api_key,
            timeout_seconds=args.timeout,
            summary_out=args.summary_out,
            cli_path=args.openspec_cli,
            node_dir=args.node_dir,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0 if summary['verdict'] == 'PASS' else 1
    except CoreError as error:
        print(f'ERRO: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
