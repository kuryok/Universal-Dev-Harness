"""Rotas HTTP de provedores/modelos e gerenciador OAuth 2.0 PKCE (S256) do OpenRouter (Change 2)."""
import base64
from collections.abc import Callable
import hashlib
import hmac
import html
import http.client
import json
import re
import secrets
import socket
import ssl
import threading
import time
from urllib.parse import parse_qsl, urlencode
import uuid

from ..core.domain import CoreError, require_canonical_uuid
from ..execution.gateway import OPENROUTER_HOST, _abort_http_connection
from ..execution.providers import (
    OAUTH_PKCE_PROVIDER_IDS,
    ProviderCredentialStore,
    ProviderNotFoundError,
    ProviderVaultError,
    SECRET_RE,
    VALID_PROVIDER_IDS,
)

OPENROUTER_OAUTH_AUTHORIZE_URL = 'https://openrouter.ai/auth'
OPENROUTER_OAUTH_KEYS_PATH = '/api/v1/auth/keys'
OAUTH_SESSION_TTL_SECONDS = 300.0
OAUTH_MAX_PENDING_SESSIONS = 8
OAUTH_MAX_RETAINED_SESSIONS = 64
OAUTH_EXCHANGE_TIMEOUT_SECONDS = 10.0
OAUTH_MAX_EXCHANGE_BODY_BYTES = 65536
VALID_OAUTH_STATUSES = ('PENDING', 'COMPLETED', 'FAILED', 'EXPIRED')

OAUTH_STATE_RE = re.compile(r'^[0-9a-f]{64}$')
OAUTH_CODE_RE = re.compile(r'^[A-Za-z0-9._~+/=-]{4,512}$')
PROVIDER_ITEM_RE = re.compile(r'^/api/settings/providers/([a-z0-9_-]{1,64})$')
PROVIDER_TEST_RE = re.compile(r'^/api/settings/providers/([a-z0-9_-]{1,64})/test$')
PROVIDER_OAUTH_START_RE = re.compile(r'^/api/settings/providers/([a-z0-9_-]{1,64})/oauth/start$')
PROVIDER_OAUTH_STATUS_RE = re.compile(r'^/api/settings/providers/([a-z0-9_-]{1,64})/oauth/([0-9a-f-]{36})$')
OAUTH_CALLBACK_PREFIX = '/auth/openrouter/callback/'
OAUTH_CALLBACK_RE = re.compile(r'^/auth/openrouter/callback/([A-Za-z0-9_-]{1,128})$')

PROVIDER_ROUTE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('/api/settings/providers', ('GET',)),
    ('/api/settings/providers/{provider_id}', ('PUT', 'DELETE')),
    ('/api/settings/providers/{provider_id}/test', ('POST',)),
    ('/api/settings/providers/{provider_id}/oauth/start', ('POST',)),
    ('/api/settings/providers/{provider_id}/oauth/{session_id}', ('GET',)),
    ('/api/models', ('GET',)),
)


class OAuthError(CoreError):
    """Erro determinístico de sessão ou elegibilidade OAuth 2.0 PKCE."""

    def __init__(self, message: str, *, status_code: int = 400, reason_code: str = 'OAUTH_ERROR'):
        super().__init__(message)
        self.status_code = status_code
        self.reason_code = reason_code


def add_provider_flags(parser) -> None:
    """Registra flags CLI globais de autorização de provedores pagos (duplo opt-in)."""
    parser.add_argument(
        '--allow-paid-llm',
        action='store_true',
        help='habilitar execução de provedores LLM pagos autorizados no cofre (duplo opt-in)',
    )


def _strict_exchange_json_loads(raw_text: str) -> dict:
    def _reject_const(token: str):
        raise ValueError(f'Constante JSON não finita: {token}')

    def _no_dups(pairs: list[tuple[str, object]]) -> dict:
        obj: dict = {}
        for key, val in pairs:
            if key in obj:
                raise ValueError('Chave JSON duplicada na resposta OAuth.')
            obj[key] = val
        return obj

    parsed = json.loads(raw_text, parse_constant=_reject_const, object_pairs_hook=_no_dups)
    if not isinstance(parsed, dict):
        raise ValueError('Resposta OAuth deve ser um objeto JSON.')
    return parsed


class OpenRouterOAuthManager:
    """Gerenciador em memória de sessões OAuth 2.0 + PKCE (S256) para OpenRouter."""

    def __init__(
        self,
        *,
        provider_store: ProviderCredentialStore,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = OAUTH_SESSION_TTL_SECONDS,
        max_pending: int = OAUTH_MAX_PENDING_SESSIONS,
        exchange_timeout_seconds: float = OAUTH_EXCHANGE_TIMEOUT_SECONDS,
    ):
        if not isinstance(provider_store, ProviderCredentialStore):
            raise CoreError('OpenRouterOAuthManager exige ProviderCredentialStore válido.')
        if connection_factory is not None and not callable(connection_factory):
            raise CoreError('connection_factory OAuth deve ser chamável.')
        self._provider_store = provider_store
        self._connection_factory = connection_factory
        self._clock = clock
        self._ttl_seconds = float(ttl_seconds)
        self._max_pending = int(max_pending)
        self._exchange_timeout = float(exchange_timeout_seconds)
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._state_to_session: dict[str, str] = {}

    def _expire_stale_locked(self, now: float) -> None:
        stale_states: list[str] = []
        for state_key, sid in self._state_to_session.items():
            sess = self._sessions.get(sid)
            if sess is None or (not sess.get('in_flight') and (sess['status'] != 'PENDING' or now >= sess['expires_at_mono'])):
                stale_states.append(state_key)
                if sess is not None and sess['status'] == 'PENDING' and not sess.get('in_flight'):
                    sess['status'] = 'EXPIRED'
                    sess['reason_code'] = 'OAUTH_SESSION_EXPIRED'
                    sess['code_verifier'] = ''
        for state_key in stale_states:
            self._state_to_session.pop(state_key, None)

        for sess in self._sessions.values():
            if sess['status'] == 'PENDING' and not sess.get('in_flight') and now >= sess['expires_at_mono']:
                sess['status'] = 'EXPIRED'
                sess['reason_code'] = 'OAUTH_SESSION_EXPIRED'
                sess['code_verifier'] = ''

    def _prune_retained_locked(self) -> None:
        if len(self._sessions) <= OAUTH_MAX_RETAINED_SESSIONS:
            return
        terminal_ids = [
            sid for sid, sess in self._sessions.items()
            if sess['status'] != 'PENDING' and not sess.get('in_flight')
        ]
        for sid in terminal_ids:
            if len(self._sessions) <= OAUTH_MAX_RETAINED_SESSIONS:
                break
            self._sessions.pop(sid, None)

    def start_session(
        self,
        provider_id: str,
        *,
        callback_port: int,
        confirm_paid_usage: bool = False,
    ) -> dict:
        if not isinstance(provider_id, str) or provider_id not in VALID_PROVIDER_IDS:
            raise ProviderNotFoundError(
                f'Provedor não suportado; use apenas {", ".join(VALID_PROVIDER_IDS)}.'
            )
        if provider_id not in OAUTH_PKCE_PROVIDER_IDS:
            raise OAuthError(
                f'OAuth 2.0 PKCE não é suportado para {provider_id}; disponível apenas para OpenRouter.',
                status_code=400,
                reason_code='OAUTH_NOT_SUPPORTED',
            )
        if type(confirm_paid_usage) is not bool:
            raise CoreError('confirm_paid_usage deve ser booleano estrito.')
        if provider_id == 'openrouter_free' and confirm_paid_usage:
            raise CoreError('confirm_paid_usage só é permitido para o provedor openrouter.')
        if type(callback_port) is not int or not (1 <= callback_port <= 65535):
            raise CoreError('Porta de callback loopback inválida para OAuth PKCE.')

        # Valida integridade/acesso do cofre ANTES de reservar slot pendente em memória
        provider_status, provider_revision = self._provider_store.oauth_configuration(provider_id)

        now = self._clock()
        with self._lock:
            self._expire_stale_locked(now)
            pending_count = sum(1 for sess in self._sessions.values() if sess['status'] == 'PENDING')
            if pending_count >= self._max_pending:
                raise OAuthError(
                    'Limite de sessões OAuth pendentes ativas atingido; aguarde ou conclua uma sessão.',
                    status_code=503,
                    reason_code='OAUTH_SESSION_LIMIT',
                )
            session_id = str(uuid.uuid4())
            state = secrets.token_hex(32)
            code_verifier = secrets.token_urlsafe(48)
            challenge_digest = hashlib.sha256(code_verifier.encode('ascii')).digest()
            code_challenge = base64.urlsafe_b64encode(challenge_digest).rstrip(b'=').decode('ascii')
            callback_url = f'http://127.0.0.1:{callback_port}{OAUTH_CALLBACK_PREFIX}{state}'
            authorize_url = (
                f'{OPENROUTER_OAUTH_AUTHORIZE_URL}?'
                + urlencode({
                    'callback_url': callback_url,
                    'code_challenge': code_challenge,
                    'code_challenge_method': 'S256',
                })
            )
            self._sessions[session_id] = {
                'session_id': session_id,
                'provider_id': provider_id,
                'status': 'PENDING',
                'reason_code': None,
                'code_verifier': code_verifier,
                'confirm_paid_usage': confirm_paid_usage,
                'provider_revision': provider_revision,
                'in_flight': False,
                'created_at_mono': now,
                'expires_at_mono': now + self._ttl_seconds,
            }
            self._state_to_session[state] = session_id
            self._prune_retained_locked()

        return {
            'session_id': session_id,
            'provider_id': provider_id,
            'status': 'PENDING',
            'authorize_url': authorize_url,
            'expires_in_seconds': max(0, int(round(self._ttl_seconds))),
            'reason_code': None,
            'provider': provider_status,
        }

    def get_session(self, provider_id: str, session_id: str) -> dict:
        if not isinstance(provider_id, str) or provider_id not in VALID_PROVIDER_IDS:
            raise ProviderNotFoundError(
                f'Provedor não suportado; use apenas {", ".join(VALID_PROVIDER_IDS)}.'
            )
        if provider_id not in OAUTH_PKCE_PROVIDER_IDS:
            raise OAuthError(
                f'OAuth 2.0 PKCE não é suportado para {provider_id}.',
                status_code=400,
                reason_code='OAUTH_NOT_SUPPORTED',
            )
        require_canonical_uuid(session_id, 'Identificador da sessão OAuth')
        now = self._clock()
        with self._lock:
            self._expire_stale_locked(now)
            sess = self._sessions.get(session_id)
            if sess is None or sess['provider_id'] != provider_id:
                raise OAuthError(
                    'Sessão OAuth não encontrada para este provedor.',
                    status_code=404,
                    reason_code='OAUTH_SESSION_NOT_FOUND',
                )
            status = sess['status']
            reason_code = sess['reason_code']
            remaining = max(0, int(sess['expires_at_mono'] - now)) if status == 'PENDING' else 0

        provider_status = self._provider_store.get_provider(provider_id)
        return {
            'session_id': session_id,
            'provider_id': provider_id,
            'status': status,
            'authorize_url': None,
            'expires_in_seconds': remaining,
            'reason_code': reason_code,
            'provider': provider_status,
        }

    def _exchange_code_for_key(self, code: str, code_verifier: str) -> tuple[str | None, str | None]:
        """Troca code + code_verifier em POST https://openrouter.ai/api/v1/auth/keys; retorna (api_key, error_code)."""
        payload = json.dumps(
            {
                'code': code,
                'code_verifier': code_verifier,
                'code_challenge_method': 'S256',
            },
            separators=(',', ':'),
        ).encode('utf-8')
        started = time.monotonic()
        deadline = started + self._exchange_timeout
        timed_out = threading.Event()
        conn = (
            self._connection_factory()
            if self._connection_factory is not None
            else http.client.HTTPSConnection(
                OPENROUTER_HOST,
                timeout=self._exchange_timeout,
                context=ssl.create_default_context(),
            )
        )

        def _on_timeout() -> None:
            timed_out.set()
            _abort_http_connection(conn)

        timer = threading.Timer(self._exchange_timeout, _on_timeout)
        timer.daemon = True
        timer.start()
        try:
            conn.request(
                'POST',
                OPENROUTER_OAUTH_KEYS_PATH,
                body=payload,
                headers={
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'Accept-Encoding': 'identity',
                    'Connection': 'close',
                },
            )
            resp = conn.getresponse()
            if resp.status != 200:
                return None, 'OAUTH_EXCHANGE_HTTP_ERROR'
            buf = bytearray()
            while len(buf) <= OAUTH_MAX_EXCHANGE_BODY_BYTES:
                if timed_out.is_set() or time.monotonic() >= deadline:
                    return None, 'OAUTH_EXCHANGE_TIMEOUT'
                lim = min(8192, OAUTH_MAX_EXCHANGE_BODY_BYTES - len(buf) + 1)
                chunk = resp.read1(lim) if hasattr(resp, 'read1') else resp.read(lim)
                if not chunk:
                    break
                buf.extend(chunk)
            if timed_out.is_set() or time.monotonic() >= deadline:
                return None, 'OAUTH_EXCHANGE_TIMEOUT'
            if len(buf) > OAUTH_MAX_EXCHANGE_BODY_BYTES:
                return None, 'OAUTH_EXCHANGE_TOO_LARGE'
            parsed = _strict_exchange_json_loads(buf.decode('utf-8'))
            api_key = parsed.get('key')
            if not isinstance(api_key, str) or not SECRET_RE.fullmatch(api_key):
                return None, 'OAUTH_EXCHANGE_INVALID_KEY'
            return api_key, None
        except (TimeoutError, socket.timeout):
            return None, 'OAUTH_EXCHANGE_TIMEOUT'
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            if timed_out.is_set() or time.monotonic() >= deadline:
                return None, 'OAUTH_EXCHANGE_TIMEOUT'
            return None, 'OAUTH_EXCHANGE_FAILED'
        finally:
            timer.cancel()
            try:
                conn.close()
            except OSError:
                pass

    def complete_callback(
        self,
        presented_state: str,
        *,
        code: str | None = None,
        error: str | None = None,
    ) -> tuple[int, str, str]:
        """Consome state single-use em tempo constante, troca code e grava credencial no cofre B1.5."""
        if not isinstance(presented_state, str) or not OAUTH_STATE_RE.fullmatch(presented_state):
            return 400, 'OAUTH_STATE_INVALID', 'Estado de autorização inválido ou expirado.'

        now = self._clock()
        with self._lock:
            self._expire_stale_locked(now)
            matched_state: str | None = None
            matched_sid: str | None = None
            for state_key, sid in self._state_to_session.items():
                if hmac.compare_digest(state_key, presented_state):
                    matched_state = state_key
                    matched_sid = sid
            if matched_state is None or matched_sid is None:
                return 400, 'OAUTH_STATE_INVALID', 'Sessão de autorização inválida, expirada ou já utilizada.'

            # Consumo single-use atômico antes de qualquer operação de rede
            self._state_to_session.pop(matched_state, None)
            sess = self._sessions.get(matched_sid)
            if sess is None:
                return 400, 'OAUTH_STATE_INVALID', 'Sessão de autorização inválida, expirada ou já utilizada.'
            code_verifier = sess['code_verifier']
            sess['code_verifier'] = ''

            if sess['status'] != 'PENDING' or sess.get('in_flight') or now >= sess['expires_at_mono']:
                sess['status'] = 'EXPIRED'
                sess['reason_code'] = 'OAUTH_SESSION_EXPIRED'
                return 400, 'OAUTH_SESSION_EXPIRED', 'Sessão de autorização expirada. Inicie novamente no UDH.'

            if error is not None and error.strip():
                sess['status'] = 'FAILED'
                sess['reason_code'] = 'OAUTH_CANCELLED'
                return (
                    200,
                    'OAUTH_CANCELLED',
                    'Autorização cancelada ou recusada no OpenRouter. Feche esta aba e tente novamente no UDH.',
                )

            if not isinstance(code, str) or not OAUTH_CODE_RE.fullmatch(code):
                sess['status'] = 'FAILED'
                sess['reason_code'] = 'OAUTH_CODE_INVALID'
                return 400, 'OAUTH_CODE_INVALID', 'Código de autorização ausente ou inválido.'

            sess['in_flight'] = True
            provider_id = sess['provider_id']
            confirm_paid = bool(sess['confirm_paid_usage'])
            provider_revision = sess['provider_revision']

        final_status = 'FAILED'
        final_reason = 'OAUTH_EXCHANGE_FAILED'
        try:
            api_key, err_code = self._exchange_code_for_key(code, code_verifier)
            if err_code is not None or api_key is None:
                final_reason = err_code or 'OAUTH_EXCHANGE_FAILED'
                return 502, final_reason, 'Não foi possível concluir a troca da autorização com o OpenRouter.'

            try:
                self._provider_store.store_oauth_pkce_credential(
                    provider_id,
                    api_key,
                    confirm_paid_usage=confirm_paid,
                    expected_revision=provider_revision,
                )
            except ProviderVaultError as exc:
                final_reason = exc.reason_code
                return exc.status_code, exc.reason_code, 'Falha de integridade ao gravar a credencial no cofre local.'
            except CoreError:
                final_reason = 'OAUTH_VAULT_SAVE_FAILED'
                return 500, 'OAUTH_VAULT_SAVE_FAILED', 'Não foi possível salvar a credencial no cofre local.'

            final_status = 'COMPLETED'
            final_reason = 'OAUTH_CONNECTED'
            return (
                200,
                'OAUTH_CONNECTED',
                'Conexão com o OpenRouter concluída com segurança. Você já pode fechar esta aba e voltar ao UDH.',
            )
        finally:
            with self._lock:
                cur_sess = self._sessions.get(matched_sid)
                if cur_sess is not None:
                    cur_sess['in_flight'] = False
                    cur_sess['status'] = final_status
                    cur_sess['reason_code'] = final_reason


def _send_oauth_callback_html(handler, status: int, reason_code: str, message: str) -> None:
    title_text = 'Conexão concluída' if (status == 200 and reason_code == 'OAUTH_CONNECTED') else 'Autorização OpenRouter'
    body = (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<title>UDH — OpenRouter OAuth</title>'
        '<style>body{font-family:system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:1.5rem;line-height:1.5}'
        'code{background:#f3f4f6;padding:0.15rem 0.35rem;border-radius:4px}</style>'
        '</head><body>'
        f'<h1>{html.escape(title_text)}</h1>'
        f'<p>{html.escape(message)}</p>'
        f'<p>Código: <code>{html.escape(reason_code)}</code></p>'
        '</body></html>'
    ).encode('utf-8')
    reason_phrase = {
        200: 'OK',
        400: 'Bad Request',
        403: 'Forbidden',
        405: 'Method Not Allowed',
        409: 'Conflict',
        500: 'Internal Server Error',
        502: 'Bad Gateway',
    }.get(status, 'Error')
    handler._send_bytes(
        status,
        reason_phrase,
        body,
        content_type='text/html; charset=utf-8',
        extra_headers=(
            ('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"),
            ('Cross-Origin-Resource-Policy', 'same-origin'),
            ('X-Content-Type-Options', 'nosniff'),
            ('Referrer-Policy', 'no-referrer'),
            ('Cache-Control', 'no-store'),
            ('Connection', 'close'),
        ),
    )


def handle_openrouter_oauth_callback(handler, route: str, query: str) -> bool:
    """Trata GET /auth/openrouter/callback/{state} fora de /api/* com validação estrita de navegação top-level."""
    if not (route.startswith(OAUTH_CALLBACK_PREFIX) or route == '/auth/openrouter/callback'):
        return False

    if handler.command != 'GET':
        _send_oauth_callback_html(
            handler, 405, 'METHOD_NOT_ALLOWED', 'Callback OAuth aceita exclusivamente requisições GET.',
        )
        return True

    # Rejeita sub-recursos, iframes, fetch/XHR, cabeçalhos duplicados e origens incompatíveis
    dest_vals = handler.headers.get_all('Sec-Fetch-Dest') or []
    if len(dest_vals) > 1 or (len(dest_vals) == 1 and dest_vals[0].strip().lower() != 'document'):
        _send_oauth_callback_html(
            handler, 403, 'OAUTH_CALLBACK_FORBIDDEN', 'Callback OAuth exige navegação top-level de documento.',
        )
        return True
    mode_vals = handler.headers.get_all('Sec-Fetch-Mode') or []
    if len(mode_vals) > 1 or (len(mode_vals) == 1 and mode_vals[0].strip().lower() != 'navigate'):
        _send_oauth_callback_html(
            handler, 403, 'OAUTH_CALLBACK_FORBIDDEN', 'Callback OAuth exige modo de navegação de documento.',
        )
        return True
    sfs = handler.headers.get('Sec-Fetch-Site')
    if sfs is not None and sfs.strip().lower() not in ('cross-site', 'none', 'same-origin'):
        _send_oauth_callback_html(
            handler, 403, 'OAUTH_CALLBACK_FORBIDDEN', 'Origem de navegação não autorizada para callback OAuth.',
        )
        return True
    if handler.app.session_token and handler.app.session_token in (query or ''):
        _send_oauth_callback_html(
            handler, 403, 'OAUTH_CALLBACK_FORBIDDEN', 'Parâmetro proibido na URL de callback OAuth.',
        )
        return True

    match = OAUTH_CALLBACK_RE.fullmatch(route)
    if not match:
        _send_oauth_callback_html(handler, 400, 'OAUTH_STATE_INVALID', 'Estado de autorização inválido.')
        return True
    state = match.group(1)

    # Validação estrita da query string ANTES de consumir state em complete_callback()
    if not query or '' in query.split('&'):
        _send_oauth_callback_html(
            handler, 400, 'OAUTH_CODE_INVALID', 'Parâmetros de callback OAuth ausentes ou malformados.',
        )
        return True
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        _send_oauth_callback_html(
            handler, 400, 'OAUTH_CODE_INVALID', 'Query string de callback OAuth malformada.',
        )
        return True
    parsed_params: dict[str, str] = {}
    for key, val in pairs:
        if key not in ('code', 'error'):
            _send_oauth_callback_html(
                handler, 400, 'OAUTH_CODE_INVALID', 'Parâmetro não permitido no callback OAuth.',
            )
            return True
        if key in parsed_params:
            _send_oauth_callback_html(
                handler, 400, 'OAUTH_CODE_INVALID', 'Parâmetro duplicado no callback OAuth.',
            )
            return True
        if not val.strip():
            _send_oauth_callback_html(
                handler, 400, 'OAUTH_CODE_INVALID', 'Parâmetro de callback OAuth vazio.',
            )
            return True
        parsed_params[key] = val
    if 'code' in parsed_params and 'error' in parsed_params:
        _send_oauth_callback_html(
            handler, 400, 'OAUTH_CODE_INVALID', 'Parâmetros code e error não podem ser enviados juntos.',
        )
        return True
    code = parsed_params.get('code')
    error = parsed_params.get('error')

    status, reason_code, message = handler.app.openrouter_oauth.complete_callback(state, code=code, error=error)
    _send_oauth_callback_html(handler, status, reason_code, message)
    return True


def route_providers_api(handler, route: str, query: str) -> bool:
    """Roteia /api/settings/providers* e /api/models sob proteção B1.7; retorna False se não casar."""
    app = handler.app

    if route == '/api/settings/providers':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/settings/providers.')
            return True
        handler._parse_query(query, frozenset())
        providers = app.provider_store.list_providers()
        handler._send_json(200, {'providers': providers, 'vault_status': 'READY'})
        return True

    if route == '/api/models':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/models.')
            return True
        params = handler._parse_query(query, frozenset({'provider'}))
        provider_id = params.get('provider', 'opencode_zen_free')
        if provider_id not in VALID_PROVIDER_IDS:
            handler._invalid_query(
                f'Parâmetro provider inválido; use {", ".join(VALID_PROVIDER_IDS)}.'
            )
        factory = app.provider_connection_factories.get(provider_id)
        res = app.provider_store.list_models(provider_id, connection_factory=factory)
        handler._send_json(200, res)
        return True

    m_oauth_start = PROVIDER_OAUTH_START_RE.fullmatch(route)
    if m_oauth_start:
        if handler.command != 'POST':
            handler._send_ui_error(
                405, 'METHOD_NOT_ALLOWED', 'Início de OAuth PKCE exige POST.',
            )
            return True
        handler._parse_query(query, frozenset())
        provider_id = m_oauth_start.group(1)
        body = handler._read_json_body()
        if body is None:
            return True
        if provider_id not in VALID_PROVIDER_IDS:
            raise ProviderNotFoundError(
                f'Provedor não suportado; use apenas {", ".join(VALID_PROVIDER_IDS)}.'
            )
        if provider_id not in OAUTH_PKCE_PROVIDER_IDS:
            raise OAuthError(
                f'OAuth 2.0 PKCE não é suportado para {provider_id}; disponível apenas para OpenRouter.',
                status_code=400,
                reason_code='OAUTH_NOT_SUPPORTED',
            )
        allowed_keys = frozenset({'confirm_paid_usage'}) if provider_id == 'openrouter' else frozenset()
        handler._check_closed_keys(body, allowed_keys, 'Corpo de início OAuth do provedor')
        confirm_paid = body.get('confirm_paid_usage', False)
        if type(confirm_paid) is not bool:
            raise CoreError('confirm_paid_usage deve ser booleano estrito.')
        res = app.openrouter_oauth.start_session(
            provider_id,
            callback_port=app.port,
            confirm_paid_usage=confirm_paid,
        )
        handler._send_json(200, res)
        return True

    m_oauth_status = PROVIDER_OAUTH_STATUS_RE.fullmatch(route)
    if m_oauth_status:
        if handler.command != 'GET':
            handler._send_ui_error(
                405, 'METHOD_NOT_ALLOWED', 'Consulta de sessão OAuth exige GET.',
            )
            return True
        handler._parse_query(query, frozenset())
        provider_id = m_oauth_status.group(1)
        session_id = m_oauth_status.group(2)
        res = app.openrouter_oauth.get_session(provider_id, session_id)
        handler._send_json(200, res)
        return True

    m_test = PROVIDER_TEST_RE.fullmatch(route)
    if m_test:
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Teste de provedor exige POST.')
            return True
        handler._parse_query(query, frozenset())
        provider_id = m_test.group(1)
        body = handler._read_json_body()
        if body is None:
            return True
        handler._check_closed_keys(body, frozenset({'model'}), 'Corpo de teste do provedor')
        if 'model' in body and not isinstance(body['model'], str):
            raise CoreError('model deve ser texto não vazio quando informado.')
        factory = app.provider_connection_factories.get(provider_id)
        res = app.provider_store.test_provider(
            provider_id,
            model=body.get('model'),
            connection_factory=factory,
        )
        handler._send_json(200, res)
        return True

    m_item = PROVIDER_ITEM_RE.fullmatch(route)
    if m_item:
        if handler.command not in ('PUT', 'DELETE'):
            handler._send_ui_error(
                405, 'METHOD_NOT_ALLOWED', 'Use PUT ou DELETE em /api/settings/providers/{provider_id}.',
            )
            return True
        handler._parse_query(query, frozenset())
        provider_id = m_item.group(1)
        body = handler._read_json_body()
        if body is None:
            return True
        if handler.command == 'PUT':
            updated = app.provider_store.configure_provider(provider_id, body)
            handler._send_json(200, {'provider': updated})
            return True
        handler._check_closed_keys(body, frozenset(), 'Corpo da remoção de provedor')
        res = app.provider_store.delete_provider(provider_id)
        handler._send_json(200, res)
        return True

    return False
