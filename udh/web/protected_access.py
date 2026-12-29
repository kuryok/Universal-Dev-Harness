"""Grants e cookies efêmeros, vinculados à identidade de cada runtime protegido."""

import hmac
import secrets
import threading
import time

from ..core.domain import CoreError

PROTECTED_COOKIE_NAME = '_udh_protected_session'
PROTECTED_AUTH_PATH = '/_udh/auth'
RESERVED_COOKIES = frozenset({PROTECTED_COOKIE_NAME, '_udh_preview_session', 'x-udh-token'})


class ProtectedAccessError(CoreError):
    """Falha fechada de autorização ou limite de acesso."""

    def __init__(self, status=403, reason_code='PROTECTED_ACCESS_DENIED'):
        super().__init__('Acesso protegido indisponível ou não autorizado.')
        self.status = status
        self.reason_code = reason_code
        self.category = 'POLICY_VIOLATION'


class ProtectedAccess:
    """Sem persistência ou autoridade sobre o estado do domínio."""

    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.RLock()
        self._hosts = {}

    def _prune(self):
        now = self.clock()
        for host, rec in list(self._hosts.items()):
            for field in ('grants', 'cookies'):
                rec[field] = {key: deadline for key, deadline in rec[field].items() if deadline > now}
            if not rec['grants'] and not rec['cookies']:
                del self._hosts[host]

    @staticmethod
    def _matches(rec, app, generation):
        return (app is not None and app.get('running') is True and generation is not None
                and rec['generation'] is generation and rec['app_id'] == app['app_id']
                and rec['revision'] == app['revision'] and rec['artifact_digest'] == app['artifact_digest'])

    def issue(self, app, generation, *, port):
        with self._lock:
            self._prune()
            if not app or not app.get('running') or generation is None:
                raise ProtectedAccessError()
            rec = next((value for value in self._hosts.values() if self._matches(value, app, generation)), None)
            if rec is None:
                self.revoke(app['app_id'])
                if len(self._hosts) >= 128:
                    raise ProtectedAccessError(429, 'PROTECTED_ACCESS_LIMIT')
                host = f'a-{secrets.token_hex(12)}.localhost:{port}'
                rec = {key: app[key] for key in ('app_id', 'revision', 'artifact_digest')}
                rec.update(host=host, generation=generation, grants={}, cookies={})
                self._hosts[host] = rec
            if len(rec['grants']) >= 16:
                raise ProtectedAccessError(429, 'PROTECTED_ACCESS_LIMIT')
            grant = secrets.token_urlsafe(32)
            rec['grants'][grant] = self.clock() + 60
            return {'app_id': app['app_id'], 'host': rec['host'], 'grant': grant,
                    'access_url': f'http://{rec["host"]}{PROTECTED_AUTH_PATH}?grant={grant}',
                    'expires_in_seconds': 60}

    def target(self, host):
        with self._lock:
            self._prune()
            rec = self._hosts.get(host)
            return rec['app_id'] if rec else None

    def consume(self, host, grant):
        with self._lock:
            self._prune()
            rec = self._hosts.get(host)
            token = next((key for key in rec['grants'] if hmac.compare_digest(key.encode(), grant.encode())), None) if rec else None
            if token is None:
                raise ProtectedAccessError()
            if len(rec['cookies']) >= 16:
                raise ProtectedAccessError(429, 'PROTECTED_ACCESS_LIMIT')
            del rec['grants'][token]
            cookie = secrets.token_urlsafe(32)
            rec['cookies'][cookie] = self.clock() + 600
            return cookie

    def authorize(self, host, cookie, app, generation):
        with self._lock:
            self._prune()
            rec = self._hosts.get(host)
            return bool(rec and self._matches(rec, app, generation) and isinstance(cookie, str)
                        and any(hmac.compare_digest(key.encode(), cookie.encode()) for key in rec['cookies']))

    def matches(self, host, app, generation):
        with self._lock:
            self._prune()
            rec = self._hosts.get(host)
            return bool(rec and self._matches(rec, app, generation))

    def revoke(self, app_id):
        with self._lock:
            for host in [host for host, rec in self._hosts.items() if rec['app_id'] == app_id]:
                del self._hosts[host]

    def clear(self):
        with self._lock:
            self._hosts.clear()


def _single_header(headers, name):
    values = headers.get_all(name) or ()
    if len(values) > 1:
        raise ProtectedAccessError()
    return values[0].strip().lower() if values else None


def handle_protected_request(handler, host):
    """Mantém validação da geração e delegação UDS na mesma seção crítica."""
    from urllib.parse import unquote, urlsplit
    from ..delivery.preview import (ALLOWED_PROXY_METHODS, MUTATING_HTTP_METHODS, FORBIDDEN_FORWARD_REQ_HEADERS,
                                    UdsHttpResponse, harden_preview_response)
    from ..delivery.protected_app import ProtectedAppError
    from .routes_delivery import require_context, DeliveryHttpError
    from .server import _parse_strict_query, MAX_PREVIEW_BODY_BYTES
    app = handler.app
    origin = 'http://' + host
    security_headers = (('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'"),
                        ('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'),
                        ('X-Content-Type-Options', 'nosniff'), ('Connection', 'close'))
    try:
        if handler.command not in ALLOWED_PROXY_METHODS:
            raise ProtectedAccessError(405, 'METHOD_NOT_ALLOWED')
        parsed = urlsplit(handler.path)
        reserved_auth = unquote(parsed.path) == PROTECTED_AUTH_PATH
        if parsed.scheme or parsed.netloc:
            raise ProtectedAccessError()
        if handler.command in MUTATING_HTTP_METHODS:
            supplied_origin = _single_header(handler.headers, 'Origin')
            if supplied_origin is not None and supplied_origin != origin.lower():
                raise ProtectedAccessError()
            site = _single_header(handler.headers, 'Sec-Fetch-Site')
            if site is not None and site != 'same-origin':
                raise ProtectedAccessError()
        elif reserved_auth:
            supplied_origin = _single_header(handler.headers, 'Origin')
            if supplied_origin is not None and supplied_origin != origin.lower():
                raise ProtectedAccessError()
            site = _single_header(handler.headers, 'Sec-Fetch-Site')
            dest = _single_header(handler.headers, 'Sec-Fetch-Dest')
            mode = _single_header(handler.headers, 'Sec-Fetch-Mode')
            if dest is not None and dest != 'document':
                raise ProtectedAccessError()
            if mode is not None and mode != 'navigate':
                raise ProtectedAccessError()
            if site is not None and (
                site not in ('same-origin', 'none', 'cross-site')
                or dest != 'document'
                or mode != 'navigate'
            ):
                raise ProtectedAccessError()
        if handler.headers.get_all('X-UDH-Token'):
            raise ProtectedAccessError()
        protected_token = app.session_token.encode()
        if (app.session_token in unquote(handler.path) or
                any(app.session_token in value for _, value in handler.headers.items())):
            raise ProtectedAccessError()
        body = handler._read_body(max_bytes=MAX_PREVIEW_BODY_BYTES, for_preview=True)
        if body is None:
            return
        if protected_token in body:
            raise ProtectedAccessError()
        with app.delivery_lock:
            manager = require_context(app, protected=True)
            app_id = app.protected_access.target(host)
            if app_id is None:
                raise ProtectedAccessError(421, 'INVALID_HOST')
            record = manager.get_app(app_id)
            generation = manager._sessions.get(app_id)
            if not app.protected_access.matches(host, record, generation):
                app.protected_access.revoke(app_id)
                raise ProtectedAccessError()
            if reserved_auth:
                if handler.command != 'GET':
                    raise ProtectedAccessError(405, 'METHOD_NOT_ALLOWED')
                params = _parse_strict_query(parsed.query, frozenset({'grant'}))
                cookie = app.protected_access.consume(host, params.get('grant', ''))
                require_context(app)
                response = UdsHttpResponse(303, 'See Other', security_headers + (
                    ('Location', '/'), ('Set-Cookie',
                     f'{PROTECTED_COOKIE_NAME}={cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age=600')), b'')
            else:
                cookies = []
                forwarded_cookies = []
                for raw in handler.headers.get_all('Cookie') or ():
                    for part in raw.split(';'):
                        name, sep, value = part.strip().partition('=')
                        if name.lower() == PROTECTED_COOKIE_NAME:
                            cookies.append(value if sep else '')
                        elif name.lower() not in RESERVED_COOKIES and sep:
                            forwarded_cookies.append(part.strip())
                if len(cookies) != 1 or not app.protected_access.authorize(host, cookies[0], record, generation):
                    raise ProtectedAccessError()
                connection_headers = {part.strip().lower() for raw in handler.headers.get_all('Connection') or ()
                                      for part in raw.split(',')}
                headers = [(key, value) for key, value in handler.headers.items()
                           if key.lower() not in FORBIDDEN_FORWARD_REQ_HEADERS | connection_headers | {'cookie'}]
                if forwarded_cookies:
                    headers.append(('Cookie', '; '.join(forwarded_cookies)))
                # Não liberar este lock até terminar request_app: a sessão não pode ser trocada por restart.
                response = manager.request_app(app_id, method=handler.command, path=handler.path,
                                                headers=headers, body=body, timeout=10.0)
                if protected_token in response.body or any(app.session_token in value for _, value in response.headers):
                    raise ProtectedAccessError(502, 'PROTECTED_UPSTREAM_SECRET_BLOCKED')
                response_hops = {part.strip().lower() for key, value in response.headers
                                 if key.lower() == 'connection' for part in value.split(',')}
                response = UdsHttpResponse(response.status, response.reason,
                                           tuple((key, value) for key, value in response.headers
                                                 if key.lower() not in response_hops), response.body)
                response = harden_preview_response(response, preview_origin=origin, ui_origin=app.ui_url.rstrip('/'),
                                                    allow_iframe=False, reserved_cookies=RESERVED_COOKIES)
        content_type = next((value for key, value in response.headers if key.lower() == 'content-type'),
                            'application/octet-stream')
        handler._send_bytes(response.status, response.reason, response.body, content_type=content_type,
                            extra_headers=tuple((key, value) for key, value in response.headers
                                                if key.lower() not in ('content-length', 'content-type')))
    except (ProtectedAccessError, DeliveryHttpError) as exc:
        handler._send_bytes(exc.status, 'Error', b'Acesso protegido indisponivel.', content_type='text/plain; charset=utf-8',
                            extra_headers=security_headers)
    except ProtectedAppError as exc:
        handler._send_bytes(403 if exc.category == 'POLICY_VIOLATION' else 502, 'Bad Gateway', b'Falha no aplicativo protegido.', content_type='text/plain; charset=utf-8',
                            extra_headers=security_headers)
    except CoreError:
        handler._send_bytes(403, 'Forbidden', b'Autorizacao invalida.', content_type='text/plain; charset=utf-8',
                            extra_headers=security_headers)
