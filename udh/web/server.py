"""Servidor loopback único do Core: interface guiada mínima (B1.7) + proxy de preview (B3.6)."""
import argparse
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import replace
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socketserver
import sqlite3
import stat
from subprocess import SubprocessError
import sys
import threading
import time
from urllib.parse import parse_qs, parse_qsl, urlsplit

from ..core.domain import (
    CoreError,
    VALID_V4_STATES,
    require_canonical_uuid,
    require_sha256,
    require_text,
)
from ..execution.executor import TrustedExecutor
from ..execution.handoff import _ensure_external_git_dir, _run_git_core
from ..core.explanations import (
    explain_action_error,
    explain_delivery_block,
    explain_doctor_report,
    explain_run_block,
)
from ..delivery.preview import (
    MUTATING_HTTP_METHODS,
    PREVIEW_COOKIE_NAME,
    PREVIEW_HOST_RE,
    PREVIEW_ID_RE,
    PreviewError,
    PreviewManager,
    RESERVED_AUTH_PATH,
)
from ..knowledge.pdf_extract import PdfExtractionError
from ..knowledge.project_docs import ProjectDocsError, validate_docs_root
from ..knowledge.skill_catalog import SkillCatalogError
from ..execution.providers import (
    ProviderCredentialStore,
    ProviderNotFoundError,
    ProviderVaultError,
    VALID_PROVIDER_IDS,
)
from ..execution.runtime import RuntimeIsolationError, RuntimeManager
from ..dependencies.package_mediator import PackageMediator
from ..core.service import CoreService
from ..core.project_registry import (
    DEFAULT_PROJECT_ID,
    DEFAULT_PROJECT_NAME,
    ProjectEntry,
    ProjectRegistry,
    ProjectRegistryError,
    default_shared_credentials_dir,
    serialize_project_record,
)
from ..delivery.export_delivery import DeliveryModalityManager
from ..delivery.smoke import SmokeCheck, SmokeRunner, parse_trusted_smoke_checks
from ..core.store import SQLiteStore
from ..core.transitions import AuthorizationError, ConflictError, NotFoundError
from ..core.trust_store import (
    AT_VERSION_RE,
    TrustStore,
    TrustStoreError,
    default_store_dir,
)
from .routes_dependencies import (
    DEPENDENCY_ROUTE_SPECS, add_dependency_flags, configure_dependencies,
    route_dependencies_api, stop_dependencies,
)
from .routes_core import (
    CORE_EXTRA_ROUTE_SPECS,
    EvidenceIntegrityError,
    EvidenceNotFoundError,
    ServerContextUnconfiguredError,
    route_core_extra_api,
)
from .routes_discovery import (
    DISCOVERY_JOB_KINDS,
    DISCOVERY_ROUTE_SPECS,
    add_discovery_flags,
    build_cli_discovery_config,
    configure_discovery_flow,
    configure_discovery_paths,
    route_discovery_api,
    submit_discovery_job,
    validate_body_text,
)
from .routes_knowledge import (
    KNOWLEDGE_ROUTE_SPECS,
    route_knowledge_api,
    status_for_docs_error,
    status_for_skill_error,
)
from .routes_planning import (
    PLANNING_ROUTE_SPECS,
    PlanningHttpError,
    add_planning_flags,
    is_planning_path,
    planning_cli_options,
    route_planning_api,
    validate_plan_seal,
)
from .routes_delivery import (
    DELIVERY_ROUTE_SPECS, DeliveryHttpError, ProtectedAppError, ExportDeliveryError,
    add_delivery_flags, configure_delivery, delivery_cli_options, route_delivery_api, status_for_delivery_error,
)
from .routes_providers import (
    OAuthError,
    OpenRouterOAuthManager,
    PROVIDER_ROUTE_SPECS,
    add_provider_flags,
    handle_openrouter_oauth_callback,
    route_providers_api,
)
from .routes_projects import (
    PROJECT_ROUTE_SPECS,
    add_project_flags,
    is_project_select_path,
    is_projects_path,
    route_projects_api,
)
from .protected_access import handle_protected_request, ProtectedAccessError
from .ui import APP_CSS, APP_JS, INDEX_HTML
from .jobs import (
    DISCOVERY_ERRORS,
    PLANNING_ERRORS,
    JobManager,
    JobManagerClosedError,
    JobNotFoundError,
    JobQueueFullError,
    VALID_JOB_KINDS,
    VALID_JOB_STATES,
    discovery_error_details,
)

MAX_UI_BODY_BYTES = 256 * 1024
MAX_PREVIEW_BODY_BYTES = 4 * 1024 * 1024
MAX_STATIC_ASSET_BYTES = 4 * 1024 * 1024
SOCKET_TIMEOUT_SECONDS = 15.0
MAX_CONCURRENT_REQUESTS = 32
DUPLICATE_CHECK_HEADERS = (
    'Host',
    'Origin',
    'Sec-Fetch-Site',
    'X-UDH-Token',
    'Content-Length',
    'Transfer-Encoding',
)
STATIC_ASSET_MIME_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.mjs': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.woff2': 'font/woff2',
    '.json': 'application/json; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
}
API_ROUTE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('/api/overview', ('GET',)),
    ('/api/doctor', ('GET',)),
    ('/api/runs', ('GET', 'POST')),
    ('/api/runs/{run_id}', ('GET',)),
    ('/api/runs/{run_id}/start', ('POST',)),
    ('/api/runs/{run_id}/block', ('POST',)),
    ('/api/runs/{run_id}/unblock', ('POST',)),
    ('/api/runs/{run_id}/verify', ('POST',)),
    ('/api/runs/{run_id}/smoke', ('POST',)),
    ('/api/runs/{run_id}/deliver', ('POST',)),
    ('/api/runs/{run_id}/preview/start', ('POST',)),
    ('/api/previews/{preview_id}/grant', ('POST',)),
    ('/api/previews/{preview_id}/stop', ('POST',)),
    ('/api/doctor/conformance', ('POST',)),
    ('/api/jobs', ('GET', 'POST')),
    ('/api/jobs/{job_id}', ('GET',)),
    ('/api/jobs/{job_id}/cancel', ('POST',)),
    ('/api/events', ('GET',)),
    *PROJECT_ROUTE_SPECS,
    *PROVIDER_ROUTE_SPECS,
    *CORE_EXTRA_ROUTE_SPECS,
    *KNOWLEDGE_ROUTE_SPECS,
    *DISCOVERY_ROUTE_SPECS,
    *PLANNING_ROUTE_SPECS,
    *DELIVERY_ROUTE_SPECS,
    *DEPENDENCY_ROUTE_SPECS,
)
MAX_INT64 = (1 << 63) - 1
DOCTOR_ADAPTER_CHOICES = {
    'pi': ('pi',),
    'opencode': ('opencode',),
    'all': ('pi', 'opencode'),
}
JOB_PAYLOAD_KEYS = {
    'VERIFY_RUN': frozenset({'artifact_digest', 'at_version'}),
    'SMOKE_RUN': frozenset({'artifact_digest'}),
    'PREVIEW_START': frozenset({'artifact_digest', 'embed_mode'}),
    'DOCTOR_CONFORMANCE': frozenset({'adapter', 'include_db'}),
    **{kind: frozenset({'session_id', 'expected_revision'}) for kind in DISCOVERY_JOB_KINDS.values()},
}

RUN_DETAIL_RE = re.compile(r'^/api/runs/([0-9a-f-]{36})$')
RUN_ACTION_RE = re.compile(
    r'^/api/runs/([0-9a-f-]{36})/(start|block|unblock|verify|smoke|deliver|preview/start)$'
)
PREVIEW_ACTION_RE = re.compile(r'^/api/previews/([0-9a-f]{24})/(grant|stop)$')
JOB_DETAIL_RE = re.compile(r'^/api/jobs/([0-9a-f-]{36})$')
JOB_CANCEL_RE = re.compile(r'^/api/jobs/([0-9a-f-]{36})/cancel$')


class _InvalidQueryError(CoreError):
    """Parâmetro de consulta HTTP inválido."""


class _AssetTooLargeError(CoreError):
    """Arquivo estático excede o limite permitido."""


def _reject_non_finite_json(token: str):
    raise CoreError(f'Constante JSON não finita não é permitida: {token}.')


def _strict_json_loads_no_duplicates(raw_text: str, field: str):
    if not isinstance(raw_text, str):
        raise CoreError(f'{field} inválido.')

    def _no_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict:
        obj: dict = {}
        for key, val in pairs:
            if key in obj:
                raise CoreError(f'{field} contém chave JSON duplicada.')
            obj[key] = val
        return obj

    try:
        return json.loads(
            raw_text,
            parse_constant=_reject_non_finite_json,
            object_pairs_hook=_no_duplicate_pairs,
        )
    except CoreError:
        raise
    except ValueError as error:
        raise CoreError(f'{field} contém JSON inválido.') from error


def _parse_strict_query(query: str, allowed_keys: frozenset[str]) -> dict[str, str]:
    if not query:
        return {}
    if '' in query.split('&'):
        raise _InvalidQueryError('Parâmetro de consulta vazio não é permitido.')
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError as error:
        raise _InvalidQueryError('Query string malformada.') from error
    parsed: dict[str, str] = {}
    for key, val in pairs:
        if key not in allowed_keys:
            raise _InvalidQueryError('Parâmetro de consulta não suportado.')
        if key in parsed:
            raise _InvalidQueryError(f'Parâmetro de consulta duplicado: {key}.')
        if not val.strip():
            raise _InvalidQueryError(f'Parâmetro de consulta vazio: {key}.')
        parsed[key] = val
    return parsed


def _parse_bounded_query_int(raw: str, field: str, *, max_digits: int, low: int, high: int) -> int:
    if len(raw) > max_digits or not re.fullmatch(r'[0-9]+', raw):
        raise _InvalidQueryError(f'Parâmetro {field} deve ser um inteiro entre {low} e {high}.')
    value = int(raw)
    if value < low or value > high:
        raise _InvalidQueryError(f'Parâmetro {field} deve estar entre {low} e {high}.')
    return value


def _require_async_flag(body: dict) -> bool:
    if 'async' not in body:
        return False
    flag = body['async']
    if type(flag) is not bool:
        raise CoreError('Campo async deve ser booleano estrito (true ou false).')
    return flag


def _require_closed_keys(body: dict, allowed: frozenset[str], field: str) -> None:
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise CoreError(f'{field} contém chaves não permitidas: {", ".join(unknown)}.')


def load_smoke_checks_file(path: str | Path) -> tuple[SmokeCheck, ...]:
    """Carrega e valida arquivo JSON oficial de smoke_checks sem seguir symlinks."""
    candidate = Path(path).expanduser()
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(candidate, flags)
    except OSError as error:
        raise CoreError('Arquivo smoke_checks ausente, symlink proibido ou inacessível.') from error
    try:
        with os.fdopen(fd, 'rb') as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise CoreError('Arquivo smoke_checks deve ser um arquivo regular (symlinks proibidos).')
            if st.st_size > MAX_UI_BODY_BYTES:
                raise CoreError('Arquivo smoke_checks excede o tamanho máximo permitido.')
            raw_bytes = stream.read(MAX_UI_BODY_BYTES + 1)
            if len(raw_bytes) > MAX_UI_BODY_BYTES:
                raise CoreError('Arquivo smoke_checks excede o tamanho máximo permitido.')
    except CoreError:
        raise
    except OSError as error:
        raise CoreError('Não foi possível ler o arquivo smoke_checks.') from error
    try:
        parsed = _strict_json_loads_no_duplicates(raw_bytes.decode('utf-8'), 'Arquivo smoke_checks')
    except UnicodeDecodeError as error:
        raise CoreError('Não foi possível ler o arquivo smoke_checks como UTF-8.') from error
    if not isinstance(parsed, list):
        raise CoreError('Arquivo smoke_checks deve conter uma lista JSON de verificações.')
    return parse_trusted_smoke_checks(parsed)


def _open_dir_fd(target: Path | str, *, dir_fd: int | None):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(target, flags, dir_fd=dir_fd)
    return fd


def _read_static_asset(root_dir: Path, url_path: str) -> tuple[bytes, str] | None:
    if not isinstance(url_path, str) or '\x00' in url_path or '\\' in url_path or '%' in url_path:
        return None
    if url_path == '/':
        rel_path = 'index.html'
    else:
        if not url_path.startswith('/') or url_path.endswith('/'):
            return None
        rel_path = url_path[1:]
    parts = rel_path.split('/')
    if not parts or any(not seg or seg in ('.', '..') or seg.startswith('.') for seg in parts):
        return None
    mime_type = STATIC_ASSET_MIME_TYPES.get(Path(parts[-1]).suffix.lower())
    if mime_type is None:
        return None

    if hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'):
        with ExitStack() as stack:
            try:
                cur_fd = _open_dir_fd(root_dir, dir_fd=None)
            except OSError:
                return None
            stack.callback(os.close, cur_fd)
            for seg in parts[:-1]:
                try:
                    next_fd = _open_dir_fd(seg, dir_fd=cur_fd)
                except OSError:
                    return None
                stack.callback(os.close, next_fd)
                cur_fd = next_fd
            try:
                file_fd = os.open(
                    parts[-1],
                    os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0),
                    dir_fd=cur_fd,
                )
            except OSError:
                return None
            with os.fdopen(file_fd, 'rb') as stream:
                st = os.fstat(stream.fileno())
                if not stat.S_ISREG(st.st_mode):
                    return None
                if st.st_size > MAX_STATIC_ASSET_BYTES:
                    raise _AssetTooLargeError('Asset estático excede o limite permitido (4 MiB).')
                data = stream.read(MAX_STATIC_ASSET_BYTES + 1)
                if len(data) > MAX_STATIC_ASSET_BYTES:
                    raise _AssetTooLargeError('Asset estático excede o limite permitido (4 MiB).')
                return data, mime_type

    cur = root_dir
    for seg in parts:
        cur = cur / seg
        try:
            st = os.lstat(cur)
        except OSError:
            return None
        if stat.S_ISLNK(st.st_mode):
            return None
    try:
        resolved = cur.resolve(strict=True)
        if not resolved.is_relative_to(root_dir):
            return None
        st = os.lstat(resolved)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    if st.st_size > MAX_STATIC_ASSET_BYTES:
        raise _AssetTooLargeError('Asset estático excede o limite permitido (4 MiB).')
    data = resolved.read_bytes()
    if len(data) > MAX_STATIC_ASSET_BYTES:
        raise _AssetTooLargeError('Asset estático excede o limite permitido (4 MiB).')
    return data, mime_type


def _validate_frontend_dist_dir(dist_dir: str | Path) -> Path:
    candidate = Path(dist_dir).expanduser()
    try:
        st = os.lstat(candidate)
    except OSError as error:
        raise CoreError('Diretório frontend_dist inválido ou inacessível.') from error
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise CoreError('frontend_dist deve ser um diretório real (symlinks proibidos).')
    resolved = candidate.resolve(strict=True)
    if _read_static_asset(resolved, '/') is None:
        raise CoreError('frontend_dist deve conter index.html regular e válido.')
    return resolved


def _normalize_cli_dir_path(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise CoreError('Caminho de diretório informado na CLI não pode ser vazio.')
    return Path(os.path.abspath(os.path.expanduser(raw)))


def _validate_absolute_real_dir(raw: str | Path, label: str) -> Path:
    if not isinstance(raw, (str, Path)):
        raise CoreError(f'{label} deve ser um caminho válido.')
    raw_str = os.fspath(raw)
    if not raw_str or '\x00' in raw_str:
        raise CoreError(f'{label} é vazio ou contém byte NUL.')
    raw_segments = [seg for chunk in raw_str.split('/') for seg in chunk.split('\\')]
    candidate = Path(raw_str)
    if not candidate.is_absolute():
        raise CoreError(f'{label} deve ser um caminho absoluto.')
    if any(seg in ('.', '..') for seg in raw_segments) or any(part in ('.', '..') for part in candidate.parts):
        raise CoreError(f'{label} não pode conter segmentos "." ou "..".')
    parts = candidate.parts
    if not parts:
        raise CoreError(f'{label} inválido.')
    prefix = Path(parts[0])
    last_stat = None
    for part in (None, *parts[1:]):
        if part is not None:
            prefix = prefix / part
        try:
            st = os.lstat(prefix)
        except OSError as error:
            raise CoreError(f'{label} ou um de seus diretórios pais não existe ou é inacessível.') from error
        if stat.S_ISLNK(st.st_mode):
            raise CoreError(f'{label} proíbe links simbólicos em qualquer componente do caminho.')
        last_stat = st
    if last_stat is None or not stat.S_ISDIR(last_stat.st_mode):
        raise CoreError(f'{label} deve ser um diretório regular existente.')
    if hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'):
        try:
            fd = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as error:
            raise CoreError(f'{label} inválido, symlink proibido ou inacessível.') from error
        os.close(fd)
        if os.path.realpath(candidate) != str(candidate):
            raise CoreError(f'Resolução real de {label} diverge do caminho informado (symlink proibido).')
    return candidate.resolve(strict=True)


def _assert_disjoint_from_core_paths(
    candidate: Path,
    *,
    label: str,
    trust_store: TrustStore,
    provider_store: ProviderCredentialStore,
    db_path: Path,
) -> None:
    cand = candidate.resolve()
    targets = (
        ('TrustStore', trust_store.root.resolve()),
        ('cofre de credenciais', provider_store.root.resolve()),
        ('banco SQLite', db_path.resolve()),
    )
    for target_label, target_resolved in targets:
        if cand == target_resolved or cand.is_relative_to(target_resolved) or target_resolved.is_relative_to(cand):
            raise CoreError(f'{label} deve ser estritamente disjunto de {target_label}.')


class _ProjectContextGate:
    """Coordena leases de requisições HTTP e troca atômica fail-closed de projeto."""

    def __init__(self):
        self._cond = threading.Condition()
        self._switching = False
        self._active_readers = 0
        self._active_mutators = 0

    @contextmanager
    def request_lease(self, *, is_mutating: bool):
        with self._cond:
            if self._switching:
                raise ProjectRegistryError(
                    'Troca de projeto em andamento; tente novamente.',
                    reason_code='PROJECT_SWITCH_IN_PROGRESS',
                    status_code=409,
                )
            if is_mutating:
                self._active_mutators += 1
            else:
                self._active_readers += 1
        try:
            yield
        finally:
            with self._cond:
                if is_mutating:
                    self._active_mutators -= 1
                else:
                    self._active_readers -= 1
                if self._active_readers == 0 and self._active_mutators == 0:
                    self._cond.notify_all()

    def assert_not_switching(self) -> None:
        with self._cond:
            if self._switching:
                raise ProjectRegistryError(
                    'Troca de projeto em andamento; tente novamente.',
                    reason_code='PROJECT_SWITCH_IN_PROGRESS',
                    status_code=409,
                )

    @contextmanager
    def exclusive_switch(self, *, drain_timeout: float = 1.5):
        deadline = time.monotonic() + float(drain_timeout)
        with self._cond:
            if self._switching:
                raise ProjectRegistryError(
                    'Outra troca de projeto já está em andamento.',
                    reason_code='PROJECT_SWITCH_IN_PROGRESS',
                    status_code=409,
                )
            if self._active_mutators > 0:
                raise ProjectRegistryError(
                    'Há uma operação em andamento no projeto atual; aguarde concluir antes de trocar.',
                    reason_code='PROJECT_SWITCH_BUSY',
                    status_code=409,
                )
            self._switching = True
            while self._active_readers > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._switching = False
                    self._cond.notify_all()
                    raise ProjectRegistryError(
                        'Leituras em andamento no projeto atual impediram a troca agora.',
                        reason_code='PROJECT_SWITCH_BUSY',
                        status_code=409,
                    )
                self._cond.wait(timeout=remaining)
        try:
            yield
        finally:
            with self._cond:
                self._switching = False
                self._cond.notify_all()


class _HardenedThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, server_address, handler_cls, app: 'GuidedWebServer'):
        self.app = app
        self._conn_sem = threading.Semaphore(MAX_CONCURRENT_REQUESTS)
        super().__init__(server_address, handler_cls)

    def process_request(self, request, client_address):
        if not self._conn_sem.acquire(blocking=False):
            try:
                request.sendall(
                    b'HTTP/1.1 503 Service Unavailable\r\n'
                    b'Content-Type: text/plain; charset=utf-8\r\n'
                    b'Content-Length: 26\r\n'
                    b'Connection: close\r\n\r\n'
                    b'Limite de conexoes ativo.\n'
                )
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._conn_sem.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(SOCKET_TIMEOUT_SECONDS)
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()


def _extract_cookie_value(cookie_headers: Sequence[str], target_name: str) -> str | None:
    found: str | None = None
    for header in cookie_headers:
        for part in header.split(';'):
            piece = part.strip()
            if not piece or '=' not in piece:
                continue
            name, val = piece.split('=', 1)
            if name.strip().lower() == target_name.lower():
                found = val.strip()
    return found


class _GuidedRequestHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, format, *args):
        # Nunca registrar cabeçalhos/tokens/cookies em stderr por padrão
        return

    @property
    def app(self) -> 'GuidedWebServer':
        return self.server.app  # type: ignore[attr-defined]

    def _ui_security_headers(self) -> list[tuple[str, str]]:
        csp = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "connect-src 'self'; "
            "img-src 'self'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            f"frame-src http://*.localhost:{self.app.port}"
        )
        return [
            ('Content-Security-Policy', csp),
            ('Cross-Origin-Resource-Policy', 'same-origin'),
            ('X-Content-Type-Options', 'nosniff'),
            ('Referrer-Policy', 'no-referrer'),
            ('Cache-Control', 'no-store'),
            ('Connection', 'close'),
        ]

    def _send_bytes(
        self,
        status: int,
        reason: str,
        body: bytes,
        *,
        content_type: str,
        extra_headers: Sequence[tuple[str, str]] = (),
        include_ui_headers: bool = False,
    ) -> None:
        self.send_response(status, reason)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        if include_ui_headers:
            for k, v in self._ui_security_headers():
                self.send_header(k, v)
        for k, v in extra_headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD' and body:
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict, *, reason: str = '') -> None:
        if status >= 400 and (
            getattr(self, '_planning_request', False)
            or getattr(self, '_delivery_request', False)
            or getattr(self, '_project_request', False)
        ):
            private_text = (
                self.app.projects_private_text
                if getattr(self, '_project_request', False)
                else (
                    self.app.delivery_private_text
                    if getattr(self, '_delivery_request', False)
                    else self.app.planning_private_text
                )
            )
            try:
                validate_body_text(payload, private_text=private_text)
            except CoreError:
                code = payload['reason_code']
                message = 'A operação solicitada falhou.'
                category = payload['explanation']['category']
                payload = {'error': message, 'reason_code': code,
                           'explanation': explain_action_error(code, message, category=category)}
        raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self._send_bytes(
            status,
            reason or ('OK' if status < 400 else 'Error'),
            raw,
            content_type='application/json; charset=utf-8',
            include_ui_headers=True,
        )

    def _send_ui_error(
        self,
        status: int,
        reason_code: str,
        message: str,
        *,
        category: str = 'POLICY_VIOLATION',
    ) -> None:
        self._send_json(
            status,
            {
                'error': message,
                'reason_code': reason_code,
                'explanation': explain_action_error(reason_code, message, category=category),
            },
        )

    def _read_body(self, *, max_bytes: int, for_preview: bool = False, allow_iframe: bool = False) -> bytes | None:
        def _err(status: int, code: str, msg: str) -> None:
            if for_preview:
                self._send_preview_error(status, code, msg, allow_iframe=allow_iframe)
            else:
                self._send_ui_error(status, code, msg)

        te_values = self.headers.get_all('Transfer-Encoding') or []
        if te_values:
            _err(400, 'TRANSFER_ENCODING_DENIED', 'Transfer-Encoding não é aceito neste servidor.')
            return None
        cl_values = self.headers.get_all('Content-Length') or []
        if not cl_values:
            return b''
        try:
            length = int(cl_values[0].strip())
        except ValueError:
            _err(400, 'INVALID_CONTENT_LENGTH', 'Content-Length inválido.')
            return None
        if length < 0 or length > max_bytes:
            _err(413, 'PAYLOAD_TOO_LARGE', 'Corpo da requisição excede o limite permitido.')
            return None
        if length == 0:
            return b''
        data = self.rfile.read(length)
        if len(data) != length:
            _err(400, 'TRUNCATED_BODY', 'Corpo da requisição incompleto.')
            return None
        return data

    def _check_duplicate_headers(self) -> tuple[bool, str | None]:
        hosts = self.headers.get_all('Host') or []
        if len(hosts) != 1:
            return False, 'HOST_REQUIRED_SINGLE'
        for name in DUPLICATE_CHECK_HEADERS:
            if name == 'Host':
                continue
            vals = self.headers.get_all(name) or []
            if len(vals) > 1:
                return False, f'DUPLICATE_{name.upper().replace("-", "_")}'
        return True, None

    def _dispatch(self) -> None:
        self.close_connection = True
        ok_headers, dup_code = self._check_duplicate_headers()
        if not ok_headers:
            if dup_code == 'HOST_REQUIRED_SINGLE':
                self._send_ui_error(421, 'INVALID_HOST', 'Cabeçalho Host ausente ou duplicado.')
            else:
                self._send_ui_error(400, dup_code or 'DUPLICATE_HEADER', 'Cabeçalho duplicado rejeitado.')
            return
        if self.headers.get_all('Transfer-Encoding'):
            self._send_ui_error(400, 'TRANSFER_ENCODING_DENIED', 'Transfer-Encoding não é aceito neste servidor.')
            return

        raw_host = (self.headers.get('Host') or '').strip().lower()
        ui_host = f'127.0.0.1:{self.app.port}'
        if raw_host == ui_host:
            self._handle_ui()
            return

        protected_match = re.fullmatch(r'a-[0-9a-f]{24}\.localhost:([0-9]{1,5})', raw_host)
        if protected_match and int(protected_match[1]) == self.app.port:
            try:
                with self.app._project_gate.request_lease(is_mutating=True):
                    handle_protected_request(self, raw_host)
            except ProjectRegistryError:
                self._send_bytes(
                    409,
                    'Conflict',
                    b'Troca de projeto em andamento.',
                    content_type='text/plain; charset=utf-8',
                    extra_headers=(
                        ('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'"),
                        ('X-Content-Type-Options', 'nosniff'),
                        ('Referrer-Policy', 'no-referrer'),
                        ('Cache-Control', 'no-store'),
                        ('Connection', 'close'),
                    ),
                )
            return

        match = PREVIEW_HOST_RE.fullmatch(raw_host)
        if match and int(match.group(2)) == self.app.port:
            preview_id = match.group(1)
            session = self.app.preview_manager.get_session(preview_id)
            if session is None:
                self._send_bytes(
                    421,
                    'Misdirected Request',
                    b'Preview inativo ou desconhecido.',
                    content_type='text/plain; charset=utf-8',
                    extra_headers=(
                        ('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'"),
                        ('X-Content-Type-Options', 'nosniff'),
                        ('Referrer-Policy', 'no-referrer'),
                        ('Cache-Control', 'no-store'),
                        ('Connection', 'close'),
                    ),
                )
                return
            self._handle_preview(session, f'http://{raw_host}')
            return

        self._send_ui_error(421, 'INVALID_HOST', 'Host não autorizado (proteção contra DNS rebinding).')

    def _handle_ui(self) -> None:
        self._planning_request = False
        self._delivery_request = False
        self._project_request = False
        ui_origin = f'http://127.0.0.1:{self.app.port}'
        origin = self.headers.get('Origin')
        if origin is not None and origin.strip() != ui_origin:
            self._send_ui_error(403, 'ORIGIN_DENIED', 'Origem da requisição não autorizada (B1.7(a)).')
            return

        parsed = urlsplit(self.path)
        route = parsed.path
        self._planning_request = is_planning_path(route)
        self._delivery_request = (route.startswith(('/api/protected-apps', '/api/deliveries'))
                                  or '/deliveries/' in route)
        self._project_request = is_projects_path(route)

        if self.command == 'OPTIONS':
            self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método OPTIONS não habilitado.')
            return

        # Assets estáticos (somente GET/HEAD, sem expor dados ou tokens) e callback OAuth loopback dedicado
        if not route.startswith('/api/'):
            if handle_openrouter_oauth_callback(self, route, parsed.query):
                return
            if self.app.frontend_dist_dir is not None:
                if self.command not in ('GET', 'HEAD'):
                    self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método não permitido para recurso estático.')
                    return
                try:
                    asset = _read_static_asset(self.app.frontend_dist_dir, route)
                except _AssetTooLargeError as exc:
                    self._send_ui_error(413, 'PAYLOAD_TOO_LARGE', str(exc), category='FUNCTIONAL_FAILURE')
                    return
                if asset is None:
                    self._send_ui_error(404, 'NOT_FOUND', 'Rota não encontrada.')
                    return
                body_bytes, content_type = asset
                self._send_bytes(200, 'OK', body_bytes, content_type=content_type, include_ui_headers=True)
                return

            if route in ('/', '/assets/app.css', '/assets/app.js'):
                if self.command not in ('GET', 'HEAD'):
                    self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Método não permitido para recurso estático.')
                    return
                if route == '/':
                    self._send_bytes(200, 'OK', INDEX_HTML.encode('utf-8'),
                                     content_type='text/html; charset=utf-8', include_ui_headers=True)
                elif route == '/assets/app.css':
                    self._send_bytes(200, 'OK', APP_CSS.encode('utf-8'),
                                     content_type='text/css; charset=utf-8', include_ui_headers=True)
                else:
                    self._send_bytes(200, 'OK', APP_JS.encode('utf-8'),
                                     content_type='application/javascript; charset=utf-8', include_ui_headers=True)
                return

            self._send_ui_error(404, 'NOT_FOUND', 'Rota não encontrada.')
            return

        # B1.7(a): validação de Sec-Fetch-Site em /api/*
        sfs = self.headers.get('Sec-Fetch-Site')
        if sfs is not None:
            sfs_clean = sfs.strip().lower()
            if self.command in MUTATING_HTTP_METHODS and sfs_clean != 'same-origin':
                self._send_ui_error(403, 'CROSS_SITE_DENIED', 'Requisição cross-site bloqueada (Sec-Fetch-Site).')
                return
            if self.command in ('GET', 'HEAD') and sfs_clean not in ('same-origin', 'none'):
                self._send_ui_error(403, 'CROSS_SITE_DENIED', 'Requisição cross-site bloqueada (Sec-Fetch-Site).')
                return

        # B1.7(b)-(c): token obrigatório em cabeçalho X-UDH-Token para TODAS as rotas /api/* (nunca cookie)
        provided_token = self.headers.get('X-UDH-Token')
        if provided_token is None or not provided_token.strip():
            self._send_ui_error(401, 'TOKEN_REQUIRED', 'Token de sessão X-UDH-Token ausente.')
            return
        if not hmac.compare_digest(provided_token.strip(), self.app.session_token):
            self._send_ui_error(403, 'TOKEN_INVALID', 'Token de sessão X-UDH-Token inválido.')
            return

        try:
            if self.command == 'POST' and is_project_select_path(route):
                self._route_api(route, parsed.query)
            elif is_projects_path(route):
                with self.app._project_gate.request_lease(is_mutating=False):
                    self._route_api(route, parsed.query)
            else:
                with self.app._project_gate.request_lease(
                    is_mutating=(self.command in MUTATING_HTTP_METHODS)
                ):
                    self._route_api(route, parsed.query)
        except ProjectRegistryError as exc:
            self._send_ui_error(exc.status_code, exc.reason_code, str(exc), category=exc.category)
        except (DeliveryHttpError, ProtectedAppError, ExportDeliveryError, ProtectedAccessError) as exc:
            self._send_ui_error(status_for_delivery_error(exc), exc.reason_code,
                                'A operação de entrega não pôde ser concluída.', category=exc.category)
        except PreviewError as exc:
            self._send_ui_error(exc.status_code, exc.reason_code, str(exc), category='POLICY_VIOLATION')
        except OAuthError as exc:
            self._send_ui_error(exc.status_code, exc.reason_code, str(exc), category='FUNCTIONAL_FAILURE')
        except ProviderNotFoundError as exc:
            self._send_ui_error(404, 'PROVIDER_NOT_FOUND', str(exc), category='FUNCTIONAL_FAILURE')
        except ProviderVaultError as exc:
            category = 'POLICY_VIOLATION' if exc.status_code == 403 else 'FUNCTIONAL_FAILURE'
            self._send_ui_error(exc.status_code, exc.reason_code, str(exc), category=category)
        except ServerContextUnconfiguredError as exc:
            self._send_ui_error(409, exc.reason_code, str(exc), category='FUNCTIONAL_FAILURE')
        except PlanningHttpError as exc:
            self._send_ui_error(exc.status, exc.reason_code, str(exc), category='FUNCTIONAL_FAILURE')
        except tuple(PLANNING_ERRORS) as exc:
            status, reason, message = next(details for kind, details in PLANNING_ERRORS.items() if isinstance(exc, kind))
            self._send_ui_error(status, reason, message, category='FUNCTIONAL_FAILURE')
        except EvidenceNotFoundError as exc:
            self._send_ui_error(404, 'EVIDENCE_NOT_FOUND', str(exc), category='FUNCTIONAL_FAILURE')
        except EvidenceIntegrityError as exc:
            self._send_ui_error(409, 'EVIDENCE_INTEGRITY_VIOLATION', str(exc), category='POLICY_VIOLATION')
        except (ProjectDocsError, PdfExtractionError) as exc:
            self._send_json(status_for_docs_error(exc.reason_code), {
                'error': str(exc),
                'reason_code': exc.reason_code,
                'explanation': dict(exc.explanation),
            })
        except SkillCatalogError as exc:
            self._send_ui_error(
                status_for_skill_error(exc.reason_code),
                exc.reason_code,
                str(exc),
                category='POLICY_VIOLATION',
            )
        except JobNotFoundError as exc:
            self._send_ui_error(404, 'JOB_NOT_FOUND', str(exc), category='FUNCTIONAL_FAILURE')
        except NotFoundError as exc:
            self._send_ui_error(404, 'RUN_NOT_FOUND', str(exc), category='FUNCTIONAL_FAILURE')
        except JobQueueFullError as exc:
            self._send_ui_error(503, 'JOB_QUEUE_FULL', str(exc), category='FUNCTIONAL_FAILURE')
        except JobManagerClosedError as exc:
            self._send_ui_error(503, 'JOB_MANAGER_STOPPING', str(exc), category='FUNCTIONAL_FAILURE')
        except _InvalidQueryError as exc:
            self._send_ui_error(400, 'INVALID_QUERY', str(exc), category='FUNCTIONAL_FAILURE')
        except ConflictError as exc:
            self._send_ui_error(409, 'STATE_CONFLICT', str(exc), category='FUNCTIONAL_FAILURE')
        except AuthorizationError as exc:
            self._send_ui_error(403, 'AUTHORIZATION_DENIED', str(exc), category='POLICY_VIOLATION')
        except tuple(DISCOVERY_ERRORS) as exc:
            status, reason, message = discovery_error_details(exc)
            self._send_ui_error(status, reason, message, category='FUNCTIONAL_FAILURE')
        except (CoreError, TrustStoreError, RuntimeIsolationError) as exc:
            self._send_ui_error(400, 'CORE_CONTRACT_ERROR', str(exc), category='FUNCTIONAL_FAILURE')

    def _read_json_body(self, *, max_depth: int | None = None) -> dict | None:
        raw = self._read_body(max_bytes=MAX_UI_BODY_BYTES)
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            parsed = _strict_json_loads_no_duplicates(raw.decode('utf-8'), 'Corpo JSON')
            pending = [(parsed, 0)] if max_depth is not None else []
            while pending:
                value, depth = pending.pop()
                if depth > max_depth:
                    raise RecursionError
                if isinstance(value, dict):
                    pending.extend((child, depth + 1) for child in value.values())
                elif isinstance(value, list):
                    pending.extend((child, depth + 1) for child in value)
        except CoreError as exc:
            self._send_ui_error(400, 'INVALID_JSON', str(exc), category='FUNCTIONAL_FAILURE')
            return None
        except (UnicodeDecodeError, RecursionError):
            self._send_ui_error(400, 'INVALID_JSON', 'Corpo JSON inválido.', category='FUNCTIONAL_FAILURE')
            return None
        if not isinstance(parsed, dict):
            self._send_ui_error(400, 'INVALID_JSON', 'Corpo JSON deve ser um objeto.', category='FUNCTIONAL_FAILURE')
            return None
        return parsed

    def _resolve_artifact_digest(self, run_id: str, payload: dict) -> str:
        self.app.core_service.show(run_id)
        requested = payload.get('artifact_digest')
        if requested is not None:
            require_sha256(requested, 'Digest do artefato')
            self.app.trust_store.verify_artifact(requested)
            return requested
        delivery = self.app.core_service.delivery_summary(run_id, trust_store=self.app.trust_store)
        current = delivery.get('current_artifact_digest')
        if not current:
            raise ConflictError('Nenhum artefato promovido e íntegro encontrado para esta execução.')
        return current

    @staticmethod
    def _run_summary(run) -> dict:
        return {
            'run_id': run.run_id,
            'spec_id': run.spec_id,
            'spec_version': run.spec_version,
            'ticket_id': run.ticket_id,
            'mode': run.mode,
            'state': run.state,
            'revision': run.revision,
            'created_at': run.created_at,
        }

    def _effective_db_path(self) -> str | None:
        db_path = self.app.core_service.store.path
        return str(db_path) if db_path.is_file() else None

    _parse_bounded_query_int = staticmethod(_parse_bounded_query_int)

    def _parse_query(self, query: str, allowed_keys: frozenset[str]) -> dict[str, str]:
        return _parse_strict_query(query, allowed_keys)

    def _check_closed_keys(self, body: dict, allowed: frozenset[str], field: str) -> None:
        _require_closed_keys(body, allowed, field)

    def _invalid_query(self, message: str):
        raise _InvalidQueryError(message)

    # ------------------------------------------------------------------ jobs assíncronos (C9-02)

    def _submit_verify_job(self, run_id: str, request_id, artifact_digest_raw, at_version_raw) -> dict:
        app = self.app
        artifact_digest = self._resolve_artifact_digest(
            run_id, {} if artifact_digest_raw is None else {'artifact_digest': artifact_digest_raw},
        )
        at_version = app.default_at_version if at_version_raw is None else at_version_raw
        if not isinstance(at_version, str) or not AT_VERSION_RE.fullmatch(at_version):
            raise CoreError('at_version inválido ou não configurado na TrustStore (esperado sha256:<64-hex>).')
        req_id = require_text(request_id, 'Identificador da requisição')

        def task(_cancel_event):
            return app.executor.verify_run(
                run_id,
                request_id=req_id,
                artifact_digest=artifact_digest,
                at_version=at_version,
                use_artifact_image=True,
            )

        return app.job_manager.submit(
            kind='VERIFY_RUN',
            request_id=req_id,
            run_id=run_id,
            fingerprint_payload={'run_id': run_id, 'artifact_digest': artifact_digest, 'at_version': at_version},
            task_fn=task,
        )

    def _submit_smoke_job(self, run_id: str, request_id, artifact_digest_raw) -> dict:
        app = self.app
        artifact_digest = self._resolve_artifact_digest(
            run_id, {} if artifact_digest_raw is None else {'artifact_digest': artifact_digest_raw},
        )
        if not app.trusted_smoke_checks:
            raise CoreError('SMOKE_SPEC_UNCONFIGURED: contrato oficial de smoke_checks não configurado no Core.')
        req_id = require_text(request_id, 'Identificador da requisição')
        smoke_checks = app.trusted_smoke_checks

        def task(_cancel_event):
            return app.smoke_runner.run_smoke(
                run_id,
                request_id=req_id,
                artifact_digest=artifact_digest,
                smoke_checks=smoke_checks,
            )

        return app.job_manager.submit(
            kind='SMOKE_RUN',
            request_id=req_id,
            run_id=run_id,
            fingerprint_payload={'run_id': run_id, 'artifact_digest': artifact_digest},
            task_fn=task,
        )

    def _submit_preview_job(self, run_id: str, request_id, artifact_digest_raw, embed_mode) -> dict:
        app = self.app
        artifact_digest = self._resolve_artifact_digest(
            run_id, {} if artifact_digest_raw is None else {'artifact_digest': artifact_digest_raw},
        )
        if embed_mode not in ('tab', 'iframe'):
            raise PreviewError('embed_mode inválido; use "tab" ou "iframe".', reason_code='INVALID_EMBED_MODE')
        req_id = require_text(request_id, 'Identificador da requisição')

        def task(_cancel_event):
            res = app.preview_manager.start_preview(
                run_id=run_id,
                artifact_digest=artifact_digest,
                embed_mode=embed_mode,
            )
            out = dict(res)
            out['launch_url'] = f'http://{res["hostname"]}:{app.port}{RESERVED_AUTH_PATH}?grant={res["grant"]}'
            return out

        def cleanup(result):
            try:
                app.preview_manager.stop_preview(result['preview_id'])
            except PreviewError as exc:
                if exc.reason_code != 'PREVIEW_NOT_FOUND':
                    raise

        return app.job_manager.submit(
            kind='PREVIEW_START',
            request_id=req_id,
            run_id=run_id,
            fingerprint_payload={'run_id': run_id, 'artifact_digest': artifact_digest, 'embed_mode': embed_mode},
            task_fn=task,
            on_cancel_cleanup=cleanup,
        )

    def _submit_doctor_job(self, request_id, options: dict) -> dict:
        app = self.app
        adapter = options.get('adapter', 'all')
        if not isinstance(adapter, str) or adapter not in DOCTOR_ADAPTER_CHOICES:
            raise CoreError('adapter inválido; use "pi", "opencode" ou "all".')
        include_db = options.get('include_db', True)
        if type(include_db) is not bool:
            raise CoreError('include_db deve ser booleano estrito.')
        adapters = DOCTOR_ADAPTER_CHOICES[adapter]
        req_id = require_text(request_id, 'Identificador da requisição')

        def task(_cancel_event):
            db_file = app.core_service.store.path
            db_path = str(db_file) if include_db and db_file.is_file() else None
            doctor_raw = app.core_service.doctor(
                db_path=db_path,
                store_dir=app.trust_store.root,
                run_conformance=True,
                adapters=adapters,
                env_probes=app.doctor_env_probes,
                provider_store=(app.provider_store if app.provider_store.has_vault_on_disk() else None),
            )
            return {'raw': doctor_raw, 'health': explain_doctor_report(doctor_raw)}

        return app.job_manager.submit(
            kind='DOCTOR_CONFORMANCE',
            request_id=req_id,
            run_id=None,
            fingerprint_payload={'adapters': list(adapters), 'include_db': include_db},
            task_fn=task,
        )

    def _send_job_accepted(self, job: dict) -> None:
        self._send_json(202, {'job': job}, reason='Accepted')

    def _handle_create_job(self, body: dict) -> dict:
        kind = body.get('kind')
        if kind in DISCOVERY_JOB_KINDS.values():
            validate_body_text(body, private_text=self.app.discovery_private_text)
        _require_closed_keys(body, frozenset({'kind', 'request_id', 'run_id', 'payload'}), 'Corpo de /api/jobs')
        if not isinstance(kind, str) or kind not in JOB_PAYLOAD_KEYS:
            raise CoreError('Tipo de job inválido para esta rota.')
        if 'payload' in body:
            payload = body['payload']
            if not isinstance(payload, dict):
                raise CoreError('payload deve ser um objeto JSON.')
        else:
            payload = {}
        _require_closed_keys(payload, JOB_PAYLOAD_KEYS[kind], f'payload de {kind}')
        request_id = body.get('request_id', '')
        if kind == 'DOCTOR_CONFORMANCE':
            if body.get('run_id') is not None:
                raise CoreError('Job DOCTOR_CONFORMANCE não aceita run_id.')
            return self._submit_doctor_job(request_id, payload)
        if kind in DISCOVERY_JOB_KINDS.values():
            if body.get('run_id') is not None:
                raise CoreError('Job de descoberta não aceita run_id.')
            return submit_discovery_job(self.app, kind=kind, session_id=payload.get('session_id'),
                                        expected_revision=payload.get('expected_revision'), request_id=request_id)
        run_id = require_canonical_uuid(body.get('run_id'), 'Identificador da execução')
        if kind == 'VERIFY_RUN':
            return self._submit_verify_job(run_id, request_id, payload.get('artifact_digest'), payload.get('at_version'))
        if kind == 'SMOKE_RUN':
            return self._submit_smoke_job(run_id, request_id, payload.get('artifact_digest'))
        return self._submit_preview_job(
            run_id, request_id, payload.get('artifact_digest'), payload.get('embed_mode', 'tab'),
        )

    def _route_jobs_api(self, route: str, query: str) -> bool:
        """Roteia /api/doctor/conformance, /api/jobs* e /api/events; retorna False se não casar."""
        if route == '/api/doctor/conformance':
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use POST em /api/doctor/conformance.')
                return True
            _parse_strict_query(query, frozenset())
            body = self._read_json_body()
            if body is None:
                return True
            _require_closed_keys(
                body, frozenset({'request_id', 'adapter', 'include_db'}), 'Corpo de /api/doctor/conformance',
            )
            options = {k: body[k] for k in ('adapter', 'include_db') if k in body}
            self._send_job_accepted(self._submit_doctor_job(body.get('request_id', ''), options))
            return True

        if route == '/api/jobs':
            if self.command == 'GET':
                params = _parse_strict_query(query, frozenset({'status', 'kind', 'run_id', 'limit', 'offset'}))
                status = params.get('status')
                if status is not None and status not in VALID_JOB_STATES:
                    raise _InvalidQueryError('Parâmetro status inválido.')
                kind = params.get('kind')
                if kind is not None and kind not in VALID_JOB_KINDS:
                    raise _InvalidQueryError('Parâmetro kind inválido.')
                run_id = params.get('run_id')
                if run_id is not None:
                    try:
                        require_canonical_uuid(run_id, 'Parâmetro run_id')
                    except CoreError as error:
                        raise _InvalidQueryError('Parâmetro run_id deve ser UUID canônico.') from error
                limit = _parse_bounded_query_int(params.get('limit', '50'), 'limit', max_digits=3, low=1, high=200)
                offset = _parse_bounded_query_int(
                    params.get('offset', '0'), 'offset', max_digits=19, low=0, high=MAX_INT64,
                )
                page = self.app.job_manager.list_jobs(
                    status=status, kind=kind, run_id=run_id, limit=limit, offset=offset,
                )
                self._send_json(200, page)
                return True
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET ou POST em /api/jobs.')
                return True
            _parse_strict_query(query, frozenset())
            body = self._read_json_body(max_depth=128)
            if body is None:
                return True
            self._send_job_accepted(self._handle_create_job(body))
            return True

        m_cancel = JOB_CANCEL_RE.fullmatch(route)
        if m_cancel:
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Cancelamento de job exige POST.')
                return True
            _parse_strict_query(query, frozenset())
            job_id = require_canonical_uuid(m_cancel.group(1), 'Identificador do job')
            body = self._read_json_body()
            if body is None:
                return True
            _require_closed_keys(body, frozenset(), 'Corpo do cancelamento de job')
            self._send_json(200, {'job': self.app.job_manager.cancel_job(job_id)})
            return True

        m_job = JOB_DETAIL_RE.fullmatch(route)
        if m_job:
            if self.command != 'GET':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET para consultar um job.')
                return True
            _parse_strict_query(query, frozenset())
            job_id = require_canonical_uuid(m_job.group(1), 'Identificador do job')
            self._send_json(200, {'job': self.app.job_manager.get_job(job_id)})
            return True

        if route == '/api/events':
            if self.command != 'GET':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/events.')
                return True
            params = _parse_strict_query(query, frozenset({'since_seq', 'limit'}))
            since_seq = _parse_bounded_query_int(
                params.get('since_seq', '0'), 'since_seq', max_digits=19, low=0, high=MAX_INT64,
            )
            limit = _parse_bounded_query_int(params.get('limit', '100'), 'limit', max_digits=3, low=1, high=500)
            self._send_json(200, self.app.job_manager.list_events(since_seq=since_seq, limit=limit))
            return True

        return False

    def _route_api(self, route: str, query: str = '') -> None:
        if route_projects_api(self, route, query):
            return
        if route_dependencies_api(self, route, query):
            return
        if route_delivery_api(self, route, query):
            return
        if self._route_jobs_api(route, query):
            return
        if route_providers_api(self, route, query):
            return
        if route_core_extra_api(self, route, query):
            return
        if route_knowledge_api(self, route, query):
            return
        if route_discovery_api(self, route, query):
            return
        if route_planning_api(self, route, query):
            return
        if route == '/api/overview':
            if self.command != 'GET':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/overview.')
                return
            _parse_strict_query(query, frozenset())
            doctor_raw = self.app.core_service.doctor(
                db_path=self._effective_db_path(),
                store_dir=self.app.trust_store.root,
                env_probes=self.app.doctor_env_probes,
                provider_store=(self.app.provider_store if self.app.provider_store.has_vault_on_disk() else None),
            )
            health = explain_doctor_report(doctor_raw)
            counts = self.app.core_service.count_runs_by_state()
            runs = [self._run_summary(r) for r in self.app.core_service.list_runs(limit=100)]
            self._send_json(200, {
                'health': health,
                'counts': counts,
                'runs': runs,
                'has_default_at': self.app.default_at_version is not None,
                'has_trusted_smoke_checks': bool(self.app.trusted_smoke_checks),
            })
            return

        if route == '/api/doctor':
            if self.command != 'GET':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/doctor.')
                return
            params = _parse_strict_query(query, frozenset({'include_db', 'include_providers'}))
            include_db = params.get('include_db', 'true')
            if include_db not in ('true', 'false'):
                raise _InvalidQueryError('Parâmetro include_db deve ser true ou false.')
            include_providers = params.get('include_providers')
            if include_providers is not None and include_providers not in ('true', 'false'):
                raise _InvalidQueryError('Parâmetro include_providers deve ser true ou false.')
            if include_providers == 'true':
                prov_store = self.app.provider_store
            elif include_providers == 'false':
                prov_store = None
            else:
                prov_store = self.app.provider_store if self.app.provider_store.has_vault_on_disk() else None
            doctor_raw = self.app.core_service.doctor(
                db_path=(self._effective_db_path() if include_db == 'true' else None),
                store_dir=self.app.trust_store.root,
                env_probes=self.app.doctor_env_probes,
                provider_store=prov_store,
            )
            self._send_json(200, {
                'raw': doctor_raw,
                'health': explain_doctor_report(doctor_raw),
            })
            return

        if route == '/api/runs':
            if self.command == 'GET':
                params = _parse_strict_query(query, frozenset({'state', 'spec_id', 'ticket_id', 'limit', 'offset'}))
                state = params.get('state')
                if state is not None and state not in VALID_V4_STATES:
                    raise _InvalidQueryError('Parâmetro state inválido; use PENDING, IN_PROGRESS, BLOCKED ou DONE.')
                limit_raw = params.get('limit', '50')
                if len(limit_raw) > 3 or not re.fullmatch(r'[0-9]+', limit_raw):
                    raise _InvalidQueryError('Parâmetro limit deve ser um inteiro entre 1 e 200.')
                limit = int(limit_raw)
                if limit < 1 or limit > 200:
                    raise _InvalidQueryError('Parâmetro limit deve estar entre 1 e 200.')
                offset_raw = params.get('offset', '0')
                if len(offset_raw) > 19 or not re.fullmatch(r'[0-9]+', offset_raw):
                    raise _InvalidQueryError('Parâmetro offset deve ser um inteiro não negativo válido.')
                offset = int(offset_raw)
                if offset > (1 << 63) - 1:
                    raise _InvalidQueryError('Parâmetro offset excede o limite de 64 bits.')
                page = self.app.core_service.query_runs(
                    state=state,
                    spec_id=params.get('spec_id'),
                    ticket_id=params.get('ticket_id'),
                    limit=limit,
                    offset=offset,
                )
                self._send_json(200, {
                    'runs': [self._run_summary(r) for r in page['runs']],
                    'total': page['total'],
                    'limit': page['limit'],
                    'offset': page['offset'],
                    'has_more': page['has_more'],
                })
                return
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET ou POST em /api/runs.')
                return
            _parse_strict_query(query, frozenset())
            body = self._read_json_body()
            if body is None:
                return
            run = self.app.core_service.create(
                body.get('spec_id', ''),
                body.get('spec_version', ''),
                body.get('request_id', ''),
                ticket_id=body.get('ticket_id'),
                mode=body.get('mode'),
            )
            self._send_json(201, {'run': run.to_dict()}, reason='Created')
            return

        m_detail = RUN_DETAIL_RE.fullmatch(route)
        if m_detail:
            if self.command != 'GET':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET para consultar uma execução.')
                return
            _parse_strict_query(query, frozenset())
            run_id = require_canonical_uuid(m_detail.group(1), 'Identificador da execução')
            run = self.app.core_service.show(run_id)
            delivery = self.app.core_service.delivery_summary(run_id, trust_store=self.app.trust_store)
            self._send_json(200, {
                'run': run.to_dict(),
                'delivery': delivery,
                'block_explanation': explain_run_block(run),
                'delivery_explanation': explain_delivery_block(delivery),
                'previews': self.app.preview_manager.list_sessions_for_run(run_id),
            })
            return

        m_action = RUN_ACTION_RE.fullmatch(route)
        if m_action:
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Ações de execução exigem POST.')
                return
            _parse_strict_query(query, frozenset())
            run_id = require_canonical_uuid(m_action.group(1), 'Identificador da execução')
            action = m_action.group(2)
            body = self._read_json_body()
            if body is None:
                return

            if action == 'start':
                res = self.app.core_service.start(
                    run_id,
                    body.get('expected_revision'),
                    body.get('request_id', ''),
                    trust_store=self.app.trust_store,
                )
                self._send_json(200, res)
                return
            if action == 'block':
                res = self.app.core_service.block_v4(
                    run_id,
                    body.get('expected_revision'),
                    body.get('request_id', ''),
                    category=body.get('category', 'ADMIN_PAUSE'),
                    reason_code=body.get('reason_code', 'USER_PAUSED'),
                    reason=body.get('reason', ''),
                    next_action=body.get('next_action', 'Revise o motivo e retome quando pronto.'),
                )
                self._send_json(200, res)
                return
            if action == 'unblock':
                res = self.app.core_service.unblock_v4(
                    run_id,
                    body.get('expected_revision'),
                    body.get('request_id', ''),
                    reason=body.get('reason', ''),
                )
                self._send_json(200, res)
                return
            if action == 'verify':
                if _require_async_flag(body):
                    self._send_job_accepted(self._submit_verify_job(
                        run_id, body.get('request_id', ''), body.get('artifact_digest'), body.get('at_version'),
                    ))
                    return
                artifact_digest = self._resolve_artifact_digest(run_id, body)
                raw_at_version = body.get('at_version')
                at_version = self.app.default_at_version if raw_at_version is None else raw_at_version
                if not isinstance(at_version, str) or not AT_VERSION_RE.fullmatch(at_version):
                    raise CoreError('at_version inválido ou não configurado na TrustStore (esperado sha256:<64-hex>).')
                req_id = require_text(body.get('request_id', ''), 'Identificador da requisição')
                res = self.app.executor.verify_run(
                    run_id,
                    request_id=req_id,
                    artifact_digest=artifact_digest,
                    at_version=at_version,
                    use_artifact_image=True,
                )
                self._send_json(200, res)
                return
            if action == 'smoke':
                if _require_async_flag(body):
                    self._send_job_accepted(self._submit_smoke_job(
                        run_id, body.get('request_id', ''), body.get('artifact_digest'),
                    ))
                    return
                artifact_digest = self._resolve_artifact_digest(run_id, body)
                if not self.app.trusted_smoke_checks:
                    raise CoreError('SMOKE_SPEC_UNCONFIGURED: contrato oficial de smoke_checks não configurado no Core.')
                req_id = require_text(body.get('request_id', ''), 'Identificador da requisição')
                res = self.app.smoke_runner.run_smoke(
                    run_id,
                    request_id=req_id,
                    artifact_digest=artifact_digest,
                    smoke_checks=self.app.trusted_smoke_checks,
                )
                self._send_json(200, res)
                return
            if action == 'deliver':
                res = self.app.core_service.deliver_run(
                    run_id,
                    body.get('expected_revision'),
                    body.get('request_id', ''),
                    trust_store=self.app.trust_store,
                )
                self._send_json(200, res)
                return
            if action == 'preview/start':
                if _require_async_flag(body):
                    self._send_job_accepted(self._submit_preview_job(
                        run_id, body.get('request_id', ''), body.get('artifact_digest'), body.get('embed_mode', 'tab'),
                    ))
                    return
                artifact_digest = self._resolve_artifact_digest(run_id, body)
                embed_mode = body.get('embed_mode', 'tab')
                res = self.app.preview_manager.start_preview(
                    run_id=run_id,
                    artifact_digest=artifact_digest,
                    embed_mode=embed_mode,
                )
                launch_url = f'http://{res["hostname"]}:{self.app.port}{RESERVED_AUTH_PATH}?grant={res["grant"]}'
                out = dict(res)
                out['launch_url'] = launch_url
                self._send_json(200, out)
                return

        m_prev = PREVIEW_ACTION_RE.fullmatch(route)
        if m_prev:
            if self.command != 'POST':
                self._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Ações de preview exigem POST.')
                return
            _parse_strict_query(query, frozenset())
            preview_id = m_prev.group(1)
            action = m_prev.group(2)
            body = self._read_json_body()
            if body is None:
                return
            if action == 'grant':
                res = self.app.preview_manager.issue_grant(preview_id)
                res['launch_url'] = f'http://{res["hostname"]}:{self.app.port}{RESERVED_AUTH_PATH}?grant={res["grant"]}'
                self._send_json(200, res)
                return
            if action == 'stop':
                res = self.app.preview_manager.stop_preview(preview_id)
                self._send_json(200, res)
                return

        self._send_ui_error(404, 'NOT_FOUND', 'Endpoint de API não encontrado.')

    def _send_preview_error(
        self,
        status: int,
        reason_code: str,
        message: str,
        *,
        allow_iframe: bool = False,
    ) -> None:
        frame_ancestors = f'http://127.0.0.1:{self.app.port}' if allow_iframe else "'none'"
        body = f'{reason_code}: {message}\n'.encode('utf-8')
        self._send_bytes(
            status,
            'Forbidden' if status == 403 else 'Error',
            body,
            content_type='text/plain; charset=utf-8',
            extra_headers=(
                ('Content-Security-Policy', f"default-src 'none'; frame-ancestors {frame_ancestors}"),
                ('X-Content-Type-Options', 'nosniff'),
                ('Referrer-Policy', 'no-referrer'),
                ('Cache-Control', 'no-store'),
                ('Connection', 'close'),
            ),
        )

    def _handle_preview(self, session, preview_origin: str) -> None:
        allow_iframe = session.embed_mode == 'iframe'
        frame_ancestors = f'http://127.0.0.1:{self.app.port}' if allow_iframe else "'none'"
        # B1.7(d): bloquear X-UDH-Token ou o valor do token da UI em qualquer cabeçalho no host de preview
        req_headers = list(self.headers.items())
        for name, val in req_headers:
            if name.lower().strip() == 'x-udh-token' or (self.app.session_token and self.app.session_token in val):
                self._send_preview_error(
                    403, 'UI_TOKEN_FORBIDDEN_IN_PREVIEW', 'Token da UI não permitido no preview.',
                    allow_iframe=allow_iframe,
                )
                return

        parsed = urlsplit(self.path)
        if parsed.path == RESERVED_AUTH_PATH:
            if self.command != 'GET':
                self._send_preview_error(
                    405, 'METHOD_NOT_ALLOWED', 'Autenticação de preview aceita somente GET.',
                    allow_iframe=allow_iframe,
                )
                return
            qs = parse_qs(parsed.query, keep_blank_values=False)
            grant = (qs.get('grant') or [''])[0]
            cookie_token = self.app.preview_manager.consume_grant(session.preview_id, grant)
            if not cookie_token:
                self._send_preview_error(
                    403, 'PREVIEW_GRANT_INVALID', 'Autorização de preview inválida, expirada ou já utilizada.',
                    allow_iframe=allow_iframe,
                )
                return
            # Cookie host-only (SEM Domain=), HttpOnly, SameSite=Lax, exclusivo deste subdomínio p-<id>.localhost
            set_cookie = f'{PREVIEW_COOKIE_NAME}={cookie_token}; Path=/; HttpOnly; SameSite=Lax'
            self._send_bytes(
                303,
                'See Other',
                b'',
                content_type='text/plain; charset=utf-8',
                extra_headers=(
                    ('Location', '/'),
                    ('Set-Cookie', set_cookie),
                    ('Content-Security-Policy', f"default-src 'none'; frame-ancestors {frame_ancestors}"),
                    ('X-Content-Type-Options', 'nosniff'),
                    ('Referrer-Policy', 'no-referrer'),
                    ('Cache-Control', 'no-store'),
                    ('Connection', 'close'),
                ),
            )
            return

        cookie_headers = self.headers.get_all('Cookie') or []
        cookie_val = _extract_cookie_value(cookie_headers, PREVIEW_COOKIE_NAME)
        validated_session = self.app.preview_manager.validate_session_cookie(session.preview_id, cookie_val)
        if validated_session is None:
            self._send_preview_error(
                403, 'PREVIEW_UNAUTHORIZED', 'Sessão de preview ausente ou inválida.',
                allow_iframe=allow_iframe,
            )
            return

        if self.command in MUTATING_HTTP_METHODS:
            origin = self.headers.get('Origin')
            if origin is not None and origin.strip().lower() != preview_origin.lower():
                self._send_preview_error(
                    403, 'PREVIEW_ORIGIN_DENIED', 'Origem inválida para ação no preview.',
                    allow_iframe=allow_iframe,
                )
                return
            sfs = self.headers.get('Sec-Fetch-Site')
            if sfs is not None and sfs.strip().lower() != 'same-origin':
                self._send_preview_error(
                    403, 'PREVIEW_CROSS_SITE_DENIED', 'Requisição cross-site bloqueada no preview.',
                    allow_iframe=allow_iframe,
                )
                return

        body = self._read_body(max_bytes=MAX_PREVIEW_BODY_BYTES, for_preview=True, allow_iframe=allow_iframe)
        if body is None:
            return

        try:
            resp = self.app.preview_manager.proxy_request(
                validated_session,
                method=self.command,
                path=self.path,
                headers=req_headers,
                body=body,
                ui_token=self.app.session_token,
                preview_origin=preview_origin,
                ui_origin=f'http://127.0.0.1:{self.app.port}',
            )
        except PreviewError as exc:
            self._send_preview_error(exc.status_code, exc.reason_code, str(exc), allow_iframe=allow_iframe)
            return

        self.send_response(resp.status, resp.reason)
        for name, val in resp.headers:
            self.send_header(name, val)
        self.end_headers()
        if self.command != 'HEAD' and resp.body:
            self.wfile.write(resp.body)

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def do_PUT(self):
        self._dispatch()

    def do_PATCH(self):
        self._dispatch()

    def do_DELETE(self):
        self._dispatch()

    def do_OPTIONS(self):
        self._dispatch()


class GuidedWebServer:
    """Servidor loopback único (127.0.0.1) integrando interface guiada B1.7 e proxy isolado B3.6."""

    def __init__(
        self,
        *,
        core_service: CoreService | None = None,
        trust_store: TrustStore | None = None,
        runtime_manager: RuntimeManager | None = None,
        host: str = '127.0.0.1',
        port: int = 0,
        session_token: str | None = None,
        default_at_version: str | None = None,
        trusted_smoke_checks: Sequence[SmokeCheck | dict] | None = None,
        doctor_env_probes: dict | None = None,
        require_isolated_netns: bool = True,
        frontend_dist_dir: str | Path | None = None,
        job_max_workers: int = 2,
        job_max_queued: int = 16,
        job_max_retained: int = 128,
        job_max_events: int = 1000,
        provider_store: ProviderCredentialStore | None = None,
        credentials_dir: str | Path | None = None,
        provider_connection_factories: Mapping[str, Callable[[], object]] | None = None,
        openrouter_oauth_connection_factory: Callable[[], object] | None = None,
        workspace_dir: str | Path | None = None,
        docs_root: str | Path | None = None,
        openspec_cli_path: str | Path | None = None,
        openspec_node_dir: str | Path | None = None,
        discovery_config=None,
        git_dir: str | Path | None = None,
        managed_local_git: bool = False,
        plan_gateway_config_factory: Callable | None = None,
        integrated_at_version: str | None = None,
        integrated_at_manifest_sha256: str | None = None,
        plan_context_refs: Mapping | None = None,
        protected_data_root: str | Path | None = None,
        exports_root: str | Path | None = None,
        enable_dependency_packages: bool = False,
        package_mediator: PackageMediator | None = None,
        projects_root: str | Path | None = None,
    ):
        if host != '127.0.0.1':
            raise CoreError('Interface web local (B1.7) permite bind exclusivamente em 127.0.0.1.')
        if type(port) is not int or port < 0 or port > 65535:
            raise CoreError('Porta inválida (esperado 0..65535).')
        if default_at_version is not None:
            if not isinstance(default_at_version, str) or not AT_VERSION_RE.fullmatch(default_at_version):
                raise CoreError('default_at_version inválido (esperado sha256:<64-hex>).')
        if session_token is not None:
            if not isinstance(session_token, str) or len(session_token) < 16:
                raise CoreError('session_token deve conter ao menos 16 caracteres.')
            self.session_token = session_token
        else:
            self.session_token = secrets.token_urlsafe(32)
        if type(managed_local_git) is not bool:
            raise CoreError('managed_local_git deve ser booleano estrito.')

        self.frontend_dist_dir: Path | None = (
            _validate_frontend_dist_dir(frontend_dist_dir) if frontend_dist_dir is not None else None
        )

        self.host = host
        self._require_isolated_netns = require_isolated_netns
        self.runtime_manager = runtime_manager or RuntimeManager()
        self.default_at_version = default_at_version
        self.trusted_smoke_checks = (
            parse_trusted_smoke_checks(trusted_smoke_checks) if trusted_smoke_checks is not None else None
        )
        self.doctor_env_probes = doctor_env_probes
        self._raw_openspec_cli_path = openspec_cli_path
        self._raw_openspec_node_dir = openspec_node_dir
        self._base_discovery_config = discovery_config
        self._enable_dependency_packages = enable_dependency_packages
        self._project_gate = _ProjectContextGate()
        self._projects_lock = threading.RLock()
        self.workspace_operation_lock = threading.Lock()

        validate_plan_seal(integrated_at_version, integrated_at_manifest_sha256)
        if plan_gateway_config_factory is not None and not callable(plan_gateway_config_factory):
            raise CoreError('A fábrica de Gateway do plano deve ser chamável.')
        if plan_context_refs is not None and not isinstance(plan_context_refs, Mapping):
            raise CoreError('As referências de contexto do plano devem ser um mapeamento.')
        self.plan_gateway_config_factory = plan_gateway_config_factory
        self.integrated_at_version = integrated_at_version
        self.integrated_at_manifest_sha256 = integrated_at_manifest_sha256
        self.plan_context_refs = deepcopy(dict(plan_context_refs or {}))

        if provider_store is not None and credentials_dir is not None:
            raise CoreError('Informe no máximo um entre provider_store e credentials_dir em GuidedWebServer.')

        self.project_registry: ProjectRegistry | None = None
        self.active_project_id: str = DEFAULT_PROJECT_ID
        if projects_root is not None:
            if any(
                val is not None
                for val in (
                    core_service,
                    trust_store,
                    workspace_dir,
                    git_dir,
                    docs_root,
                    protected_data_root,
                    exports_root,
                    package_mediator,
                )
            ) or managed_local_git:
                raise CoreError('projects_root não pode ser combinado com opções single-project.')
            resolved_projects_root = _validate_absolute_real_dir(projects_root, 'projects_root')
            if provider_store is not None:
                if not isinstance(provider_store, ProviderCredentialStore):
                    raise CoreError('provider_store deve ser uma instância de ProviderCredentialStore.')
                self.provider_store = provider_store
            else:
                effective_creds = (
                    credentials_dir
                    if credentials_dir is not None
                    else default_shared_credentials_dir(resolved_projects_root)
                )
                self.provider_store = ProviderCredentialStore(effective_creds)
            overlaps = [
                p for p in (
                    self.provider_store.root,
                    self.frontend_dist_dir,
                    Path(openspec_cli_path) if openspec_cli_path is not None else None,
                    Path(openspec_node_dir) if openspec_node_dir is not None else None,
                )
                if p is not None
            ]
            shared_creds = default_shared_credentials_dir(resolved_projects_root).resolve()
            self.project_registry = ProjectRegistry(
                resolved_projects_root,
                forbidden_overlap_paths=overlaps,
                allowed_shared_credentials_dir=(
                    shared_creds if self.provider_store.root.resolve() == shared_creds else None
                ),
            )
            active_id = self.project_registry.active_project_id()
            _, active_entry = self.project_registry.get_project(active_id)
            assert active_entry.paths is not None
            self.active_project_id = active_id
            core_service = CoreService(SQLiteStore(str(active_entry.paths.db_path)))
            trust_store = TrustStore(active_entry.paths.trust_store_dir)
            workspace_dir = active_entry.paths.workspace_dir
            if discovery_config is not None:
                discovery_config = replace(discovery_config, trust_store=trust_store)
        else:
            if core_service is None or trust_store is None:
                raise CoreError('GuidedWebServer exige core_service e trust_store quando projects_root não é informado.')
            if provider_store is not None:
                if not isinstance(provider_store, ProviderCredentialStore):
                    raise CoreError('provider_store deve ser uma instância de ProviderCredentialStore.')
                self.provider_store = provider_store
            else:
                self.provider_store = ProviderCredentialStore(
                    credentials_dir if credentials_dir is not None else (trust_store.root / 'credentials')
                )

        factories: dict[str, Callable[[], object]] = {}
        if provider_connection_factories is not None:
            if not isinstance(provider_connection_factories, Mapping):
                raise CoreError('provider_connection_factories deve ser um mapeamento.')
            for pid, factory in provider_connection_factories.items():
                if pid not in VALID_PROVIDER_IDS or not callable(factory):
                    raise CoreError('provider_connection_factories contém provedor inválido ou fábrica não chamável.')
                factories[pid] = factory
        self.provider_connection_factories = factories
        self.openrouter_oauth = OpenRouterOAuthManager(
            provider_store=self.provider_store,
            connection_factory=openrouter_oauth_connection_factory,
        )

        self.delivery_private_text: tuple[str, ...] = ()
        self.projects_private_text: tuple[str, ...] = ()

        self._bind_project_context(
            core_service=core_service,
            trust_store=trust_store,
            workspace_dir=workspace_dir,
            git_dir=git_dir,
            managed_local_git=managed_local_git,
            docs_root=docs_root,
            openspec_cli_path=openspec_cli_path,
            openspec_node_dir=openspec_node_dir,
            discovery_config=discovery_config,
            protected_data_root=protected_data_root,
            exports_root=exports_root,
            enable_dependency_packages=enable_dependency_packages,
            package_mediator=package_mediator,
            initial=True,
        )

        self.job_manager = JobManager(
            max_workers=job_max_workers,
            max_queued=job_max_queued,
            max_retained_jobs=job_max_retained,
            max_events=job_max_events,
            redact_tokens=(self.session_token, *self.projects_private_text),
        )

        self._httpd: _HardenedThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = port

    def _refresh_projects_private_text(self) -> None:
        items: list[str] = [self.session_token, *self.delivery_private_text]
        if self.project_registry is not None:
            items.extend(self.project_registry.private_paths())
        self.projects_private_text = tuple(dict.fromkeys(p for p in items if p))

    def _bind_project_context(
        self,
        *,
        core_service: CoreService,
        trust_store: TrustStore,
        workspace_dir: str | Path | None,
        git_dir: str | Path | None,
        managed_local_git: bool,
        docs_root: str | Path | None,
        openspec_cli_path: str | Path | None,
        openspec_node_dir: str | Path | None,
        discovery_config,
        protected_data_root: str | Path | None,
        exports_root: str | Path | None,
        enable_dependency_packages: bool,
        package_mediator: PackageMediator | None,
        initial: bool = False,
    ) -> None:
        resolved_ws: Path | None = None
        if workspace_dir is not None:
            resolved_ws = _validate_absolute_real_dir(workspace_dir, 'workspace_dir')
            _assert_disjoint_from_core_paths(
                resolved_ws,
                label='workspace_dir',
                trust_store=trust_store,
                provider_store=self.provider_store,
                db_path=core_service.store.path,
            )

        resolved_git_dir = None if git_dir is None else _validate_absolute_real_dir(git_dir, 'git_dir')
        if managed_local_git and (resolved_ws is None or resolved_git_dir is None):
            raise CoreError('managed_local_git exige workspace_dir e git_dir configurados e válidos.')

        resolved_docs: Path | None = None
        if docs_root is not None:
            try:
                validated_docs = validate_docs_root(docs_root)
            except ProjectDocsError as exc:
                raise CoreError(str(exc)) from exc
            resolved_docs = validated_docs.resolve(strict=True)
            _assert_disjoint_from_core_paths(
                resolved_docs,
                label='docs_root',
                trust_store=trust_store,
                provider_store=self.provider_store,
                db_path=core_service.store.path,
            )

        protected = (trust_store.root, self.provider_store.root, core_service.store.path)

        def check_disjoint(path, label):
            _assert_disjoint_from_core_paths(
                path,
                label=label,
                trust_store=trust_store,
                provider_store=self.provider_store,
                db_path=core_service.store.path,
            )

        protected = tuple(path.resolve() for path in protected) if openspec_cli_path or discovery_config else ()
        cli_path, node_dir, cli_guard = configure_discovery_paths(
            openspec_cli_path, openspec_node_dir, protected=protected, check_disjoint=check_disjoint,
        )

        self.core_service = core_service
        self.trust_store = trust_store
        self.executor = TrustedExecutor(
            core_service=core_service,
            trust_store=trust_store,
            runtime_manager=self.runtime_manager,
        )
        self.smoke_runner = SmokeRunner(
            core_service=core_service,
            trust_store=trust_store,
            runtime_manager=self.runtime_manager,
            require_isolated_netns=self._require_isolated_netns,
        )
        self.preview_manager = PreviewManager(
            trust_store=trust_store,
            runtime_manager=self.runtime_manager,
            require_isolated_netns=self._require_isolated_netns,
        )
        self.workspace_dir = resolved_ws
        self.git_dir = resolved_git_dir
        self.managed_local_git = managed_local_git
        if self.git_dir is not None:
            self.validate_plan_paths()
        self.docs_root = resolved_docs
        self.openspec_cli_path, self.openspec_node_dir, self.openspec_guard = cli_path, node_dir, cli_guard
        self.discovery_config, self.discovery_flow = configure_discovery_flow(
            self, discovery_config, protected=protected, check_disjoint=check_disjoint,
        )
        self.discovery_private_text = tuple(str(value) for value in (
            self.session_token, *protected, openspec_cli_path, openspec_node_dir,
            self.openspec_cli_path, self.openspec_node_dir,
            *((self.discovery_config.skill_path, self.discovery_config.cli_path, self.discovery_config.node_dir,
               discovery_config.cli_path, discovery_config.node_dir) if self.discovery_config is not None else ()),
        ) if value is not None)
        self.planning_private_text = tuple(dict.fromkeys((
            *self.discovery_private_text,
            *(str(path.resolve()) for path in (
                trust_store.root, self.provider_store.root, core_service.store.path,
                self.workspace_dir, self.git_dir, self.docs_root,
            ) if path is not None and path.parent != path),
        )))

        if initial:
            configure_dependencies(self, enable_dependency_packages, package_mediator)
            configure_delivery(self, protected_data_root, exports_root)
        else:
            if type(enable_dependency_packages) is not bool:
                raise CoreError('enable_dependency_packages deve ser booleano.')
            self.enable_dependency_packages = enable_dependency_packages
            self.package_mediator = (
                PackageMediator(self.trust_store) if enable_dependency_packages else None
            )
            self.protected_app_manager = None
            self.delivery_manager = DeliveryModalityManager(
                core_service=self.core_service,
                trust_store=self.trust_store,
                protected_data_root=self.protected_data_root,
            )
            self.delivery_private_text = (
                *self.planning_private_text,
                *(str(path) for path in (self.protected_data_root, self.exports_root) if path is not None),
            )
        self._refresh_projects_private_text()

    def _capture_project_context(self) -> dict:
        return {
            'active_project_id': self.active_project_id,
            'core_service': self.core_service,
            'trust_store': self.trust_store,
            'executor': self.executor,
            'smoke_runner': self.smoke_runner,
            'preview_manager': self.preview_manager,
            'workspace_dir': self.workspace_dir,
            'git_dir': self.git_dir,
            'managed_local_git': self.managed_local_git,
            'docs_root': self.docs_root,
            'openspec_cli_path': self.openspec_cli_path,
            'openspec_node_dir': self.openspec_node_dir,
            'openspec_guard': self.openspec_guard,
            'discovery_config': self.discovery_config,
            'discovery_flow': self.discovery_flow,
            'discovery_private_text': self.discovery_private_text,
            'planning_private_text': self.planning_private_text,
            'delivery_private_text': self.delivery_private_text,
            'projects_private_text': self.projects_private_text,
            'enable_dependency_packages': self.enable_dependency_packages,
            'package_mediator': self.package_mediator,
            'protected_app_manager': self.protected_app_manager,
            'delivery_manager': self.delivery_manager,
        }

    def _restore_project_context(self, snapshot: dict) -> None:
        for key, value in snapshot.items():
            setattr(self, key, value)

    def _project_capabilities(self) -> dict[str, bool]:
        if self.project_registry is None:
            return {
                'has_workspace': self.workspace_dir is not None,
                'has_git_dir': self.git_dir is not None,
                'has_docs_root': self.docs_root is not None,
                'has_protected_data_root': self.protected_data_root is not None,
                'has_exports_root': self.exports_root is not None,
                'discovery_enabled': self.discovery_flow is not None,
            }
        return {
            'has_workspace': True,
            'has_git_dir': False,
            'has_docs_root': False,
            'has_protected_data_root': False,
            'has_exports_root': False,
            'discovery_enabled': self._base_discovery_config is not None,
        }

    def _legacy_schema_version(self) -> int | None:
        db_path = self.core_service.store.path
        if not db_path.is_file():
            return None
        conn = None
        try:
            uri = db_path.absolute().as_uri() + '?mode=ro'
            conn = sqlite3.connect(uri, uri=True, timeout=1)
            row = conn.execute('PRAGMA user_version').fetchone()
            return int(row[0]) if row is not None else None
        except (sqlite3.Error, OSError, ValueError):
            return None
        finally:
            if conn is not None:
                conn.close()

    def _legacy_project_entry(self) -> ProjectEntry:
        return ProjectEntry(
            project_id=DEFAULT_PROJECT_ID,
            name=DEFAULT_PROJECT_NAME,
            description='',
            managed=False,
            created_at=None,
            schema_version=self._legacy_schema_version(),
        )

    def list_projects_payload(self) -> dict:
        if self.project_registry is None:
            record = serialize_project_record(
                self._legacy_project_entry(),
                active=True,
                capabilities=self._project_capabilities(),
            )
            return {
                'multi_project_enabled': False,
                'active_project_id': DEFAULT_PROJECT_ID,
                'projects': [record],
                'total': 1,
            }
        active_id, entries = self.project_registry.list_projects()
        caps = self._project_capabilities()
        records = [
            serialize_project_record(entry, active=(entry.project_id == active_id), capabilities=caps)
            for entry in entries
        ]
        return {
            'multi_project_enabled': True,
            'active_project_id': active_id,
            'projects': records,
            'total': len(records),
        }

    def get_project_payload(self, project_id: str) -> dict:
        if self.project_registry is None:
            if project_id != DEFAULT_PROJECT_ID:
                raise ProjectRegistryError(
                    'Projeto não encontrado.',
                    reason_code='PROJECT_NOT_FOUND',
                    status_code=404,
                )
            record = serialize_project_record(
                self._legacy_project_entry(),
                active=True,
                capabilities=self._project_capabilities(),
            )
            return {
                'project': record,
                'multi_project_enabled': False,
                'active_project_id': DEFAULT_PROJECT_ID,
            }
        active_id, entry = self.project_registry.get_project(project_id)
        record = serialize_project_record(
            entry,
            active=(entry.project_id == active_id),
            capabilities=self._project_capabilities(),
        )
        return {
            'project': record,
            'multi_project_enabled': True,
            'active_project_id': active_id,
        }

    def create_project_payload(self, *, name, description, request_id) -> dict:
        if self.project_registry is None:
            raise ProjectRegistryError(
                'Modo multi-projeto não habilitado neste servidor (--projects-root ausente).',
                reason_code='PROJECTS_ROOT_UNCONFIGURED',
                status_code=409,
            )
        with self._projects_lock:
            entry, active_id = self.project_registry.create_project(
                name=name,
                description=description,
                request_id=request_id,
            )
            self._refresh_projects_private_text()
        record = serialize_project_record(
            entry,
            active=(entry.project_id == active_id),
            capabilities=self._project_capabilities(),
        )
        return {
            'project': record,
            'active_project_id': active_id,
        }

    def select_project_payload(self, project_id: str) -> dict:
        if self.project_registry is None:
            raise ProjectRegistryError(
                'Modo multi-projeto não habilitado neste servidor (--projects-root ausente).',
                reason_code='PROJECTS_ROOT_UNCONFIGURED',
                status_code=409,
            )
        self._project_gate.assert_not_switching()
        active_id, target_entry = self.project_registry.get_project(project_id)
        if project_id == active_id:
            record = serialize_project_record(
                target_entry,
                active=True,
                capabilities=self._project_capabilities(),
            )
            return {
                'project': record,
                'active_project_id': active_id,
                'switched': False,
            }
        with self._project_gate.exclusive_switch():
            current_active_id, target_entry = self.project_registry.get_project(project_id)
            if project_id == current_active_id:
                record = serialize_project_record(
                    target_entry,
                    active=True,
                    capabilities=self._project_capabilities(),
                )
                return {
                    'project': record,
                    'active_project_id': current_active_id,
                    'switched': False,
                }
            if self.job_manager.closed:
                raise JobManagerClosedError('Gerenciador de jobs em encerramento.')
            if self.job_manager.has_active_jobs():
                raise ProjectRegistryError(
                    'Há jobs ativos no projeto atual; aguarde a conclusão antes de trocar.',
                    reason_code='PROJECT_SWITCH_BUSY',
                    status_code=409,
                )
            if self.preview_manager.has_active_sessions():
                raise ProjectRegistryError(
                    'Há previews ativos no projeto atual; encerre antes de trocar.',
                    reason_code='PROJECT_SWITCH_BUSY',
                    status_code=409,
                )
            with self.delivery_lock:
                if self.protected_app_manager is not None and self.protected_app_manager.has_active_sessions():
                    raise ProjectRegistryError(
                        'Há apps protegidos ativos no projeto atual; encerre antes de trocar.',
                        reason_code='PROJECT_SWITCH_BUSY',
                        status_code=409,
                    )
                with self.protected_access._lock:
                    self.protected_access._prune()
                    has_active_protected_hosts = bool(self.protected_access._hosts)
                if has_active_protected_hosts:
                    raise ProjectRegistryError(
                        'Há acessos protegidos ativos no projeto atual; encerre antes de trocar.',
                        reason_code='PROJECT_SWITCH_BUSY',
                        status_code=409,
                    )
            with self.dependency_condition:
                if self.dependency_active > 0:
                    raise ProjectRegistryError(
                        'Há uma operação de dependências ativa; aguarde concluir antes de trocar.',
                        reason_code='PROJECT_SWITCH_BUSY',
                        status_code=409,
                    )
            if not self.workspace_operation_lock.acquire(blocking=False):
                raise ProjectRegistryError(
                    'O workspace atual está ocupado por outra operação; aguarde concluir antes de trocar.',
                    reason_code='PROJECT_SWITCH_BUSY',
                    status_code=409,
                )
            try:
                paths = self.project_registry.validate_project_paths(project_id)
                new_core = CoreService(SQLiteStore(str(paths.db_path)))
                new_trust = TrustStore(paths.trust_store_dir)
                new_discovery_config = (
                    replace(self._base_discovery_config, trust_store=new_trust)
                    if self._base_discovery_config is not None
                    else None
                )
                snapshot = self._capture_project_context()
                persisted = False
                try:
                    self._bind_project_context(
                        core_service=new_core,
                        trust_store=new_trust,
                        workspace_dir=paths.workspace_dir,
                        git_dir=None,
                        managed_local_git=False,
                        docs_root=None,
                        openspec_cli_path=self._raw_openspec_cli_path,
                        openspec_node_dir=self._raw_openspec_node_dir,
                        discovery_config=new_discovery_config,
                        protected_data_root=None,
                        exports_root=None,
                        enable_dependency_packages=self._enable_dependency_packages,
                        package_mediator=None,
                        initial=False,
                    )
                    updated_entry = self.project_registry.set_active_project(project_id)
                    persisted = True
                    self.active_project_id = project_id
                    self.job_manager.reset_for_project_switch(
                        redact_tokens=(self.session_token, *self.projects_private_text),
                    )
                    self.protected_access.clear()
                except BaseException:
                    self._restore_project_context(snapshot)
                    if persisted:
                        self.project_registry.set_active_project(current_active_id)
                    raise
            finally:
                self.workspace_operation_lock.release()
            record = serialize_project_record(
                updated_entry,
                active=True,
                capabilities=self._project_capabilities(),
            )
            return {
                'project': record,
                'active_project_id': project_id,
                'switched': True,
            }

    def validate_plan_paths(self) -> None:
        if self.workspace_dir is None or self.git_dir is None:
            raise CoreError('A orquestração exige workspace e git_dir externo.')
        workspace = _validate_absolute_real_dir(self.workspace_dir, 'workspace_dir')
        git_dir = _validate_absolute_real_dir(self.git_dir, 'git_dir')
        _ensure_external_git_dir(git_dir, workspace)
        for path, label in ((workspace, 'workspace_dir'), (git_dir, 'git_dir')):
            _assert_disjoint_from_core_paths(path, label=label, trust_store=self.trust_store,
                                             provider_store=self.provider_store, db_path=self.core_service.store.path)
        try:
            objects = _validate_absolute_real_dir(git_dir / 'objects', 'diretório de objetos Git')
            _validate_absolute_real_dir(git_dir / 'refs', 'diretório de referências Git')
            _validate_absolute_real_dir(objects / 'info', 'diretório de configuração de objetos Git')
            regular_metadata = all(stat.S_ISREG((git_dir / name).lstat().st_mode) for name in ('HEAD', 'config'))
            redirects_metadata = any(os.path.lexists(path) for path in (
                git_dir / 'commondir', objects / 'info' / 'alternates',
            ))
            if not regular_metadata or redirects_metadata:
                raise CoreError('Metadados do Git externo devem ficar no próprio repositório.')
            probe = _run_git_core(git_dir, workspace, ['rev-parse', '--absolute-git-dir'], check=False)
        except (CoreError, OSError, SubprocessError):
            raise CoreError('git_dir deve apontar para um repositório Git externo inicializado.') from None
        if probe.returncode or Path(probe.stdout.removesuffix('\n')) != git_dir:
            raise CoreError('git_dir deve apontar para um repositório Git externo inicializado.')

    @property
    def ui_url(self) -> str:
        return f'http://127.0.0.1:{self.port}/'

    @property
    def entry_url(self) -> str:
        return f'http://127.0.0.1:{self.port}/#token={self.session_token}'

    def start(self) -> str:
        if self.delivery_stopping.is_set():
            raise DeliveryHttpError(503, 'SERVER_STOPPING')
        if self._httpd is not None:
            return self.entry_url
        httpd = _HardenedThreadingHTTPServer((self.host, self.port), _GuidedRequestHandler, self)
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.2}, daemon=True)
        self._thread.start()
        return self.entry_url

    def stop(self) -> None:
        stop_dependencies(self)
        with self.delivery_publication_lock:
            self.delivery_stopping.set()
        try:
            httpd = self._httpd
            self._httpd = None
            if httpd is not None:
                try:
                    httpd.shutdown()
                finally:
                    httpd.server_close()
            if self._thread is not None:
                self._thread.join(timeout=3.0)
                self._thread = None
        finally:
            try:
                self.job_manager.shutdown(timeout=5.0)
            finally:
                stop_dependencies(self, wait=True)
                try:
                    self.preview_manager.stop_all()
                finally:
                    # Aguarda também handlers síncronos que já iniciaram efeitos.
                    with self.delivery_lock:
                        self.protected_access.clear()
                        if self.protected_app_manager is not None:
                            self.protected_app_manager.stop_all()

    def __enter__(self) -> 'GuidedWebServer':
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.stop()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Iniciar interface web guiada local do UDH (B1.7 + B3.6).')
    parser.add_argument('--db', default=None, help='caminho do banco SQLite (v4 ou v13 ao criar)')
    parser.add_argument('--store', default=None, help='caminho da TrustStore (padrão XDG)')
    parser.add_argument('--port', type=int, default=0, help='porta local em 127.0.0.1 (padrão: 0 efêmera)')
    parser.add_argument(
        '--schema-version',
        choices=('4', '13'),
        default='4',
        help='versão inicial ao criar banco novo (padrão: 4)',
    )
    parser.add_argument('--at-version', default=None, help='versão padrão de AT (sha256:<64-hex>)')
    parser.add_argument('--smoke-checks-file', default=None, help='arquivo JSON confiável de smoke checks')
    parser.add_argument('--frontend-dist', default=None, help='diretório estático compilado do frontend')
    parser.add_argument('--workspace', default=None, help='diretório do workspace do projeto')
    parser.add_argument('--docs-root', default=None, help='diretório docs/ do projeto')
    add_project_flags(parser)
    add_provider_flags(parser)
    add_discovery_flags(parser)
    add_planning_flags(parser)
    add_delivery_flags(parser)
    add_dependency_flags(parser)
    args = parser.parse_args(argv)

    try:
        trusted_smoke_checks = (
            load_smoke_checks_file(args.smoke_checks_file)
            if args.smoke_checks_file is not None
            else None
        )
        if args.projects_root is not None:
            if any(
                val is not None
                for val in (
                    args.db,
                    args.store,
                    args.workspace,
                    args.git_dir,
                    args.docs_root,
                    args.protected_data_root,
                    args.exports_root,
                )
            ) or args.managed_local_git:
                raise CoreError('--projects-root não pode ser combinado com flags single-project.')
            projects_root = _normalize_cli_dir_path(args.projects_root)
            provider_store = ProviderCredentialStore(default_shared_credentials_dir(projects_root))
            active_trust = None
            if args.discovery_backend is not None:
                registry = ProjectRegistry(projects_root, forbidden_overlap_paths=(provider_store.root,))
                _, active_entry = registry.get_project(registry.active_project_id())
                assert active_entry.paths is not None
                active_trust = TrustStore(active_entry.paths.trust_store_dir)
            discovery_options = build_cli_discovery_config(args, active_trust, provider_store)
            server = GuidedWebServer(
                projects_root=projects_root,
                host='127.0.0.1',
                port=args.port,
                default_at_version=args.at_version,
                trusted_smoke_checks=trusted_smoke_checks,
                frontend_dist_dir=args.frontend_dist,
                provider_store=provider_store,
                **discovery_options,
                **planning_cli_options(args, _normalize_cli_dir_path, provider_store=provider_store),
                **delivery_cli_options(args, _normalize_cli_dir_path),
                enable_dependency_packages=args.enable_dependency_packages,
            )
        else:
            if args.db is None:
                raise CoreError('Informe --db ou --projects-root.')
            db_file = Path(args.db)
            db_file.parent.mkdir(parents=True, exist_ok=True)
            store = SQLiteStore(args.db)
            core = CoreService(store)
            if not db_file.exists():
                core.initialize(schema_version=int(args.schema_version))
            trust = TrustStore(args.store or default_store_dir())
            provider_store = ProviderCredentialStore(trust.root / 'credentials')
            discovery_options = build_cli_discovery_config(args, trust, provider_store)
            server = GuidedWebServer(
                core_service=core,
                trust_store=trust,
                host='127.0.0.1',
                port=args.port,
                default_at_version=args.at_version,
                trusted_smoke_checks=trusted_smoke_checks,
                frontend_dist_dir=args.frontend_dist,
                workspace_dir=_normalize_cli_dir_path(args.workspace) if args.workspace is not None else None,
                docs_root=_normalize_cli_dir_path(args.docs_root) if args.docs_root is not None else None,
                provider_store=provider_store,
                **discovery_options,
                **planning_cli_options(args, _normalize_cli_dir_path, provider_store=provider_store),
                **delivery_cli_options(args, _normalize_cli_dir_path),
                enable_dependency_packages=args.enable_dependency_packages,
            )
    except (CoreError, OSError, ValueError) as error:
        print('Não foi possível iniciar o servidor web: ' + str(error), file=sys.stderr)
        return 1

    stop_event = threading.Event()
    previous_handlers: dict[int, object] = {}

    def _handle_signal(_signum, _frame):
        stop_event.set()

    is_main_thread = threading.current_thread() is threading.main_thread()
    if is_main_thread:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _handle_signal)

    try:
        url = server.start()
        print(f'Painel guiado UDH pronto em: {url}', flush=True)
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        server.stop()
        if is_main_thread:
            for sig, prev in previous_handlers.items():
                signal.signal(sig, prev)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
