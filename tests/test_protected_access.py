"""Autorizações efêmeras do proxy protegido com relógio controlado."""

from concurrent.futures import ThreadPoolExecutor
import unittest

from udh.web.protected_access import ProtectedAccess, ProtectedAccessError


class ProtectedAccessTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.access = ProtectedAccess(clock=lambda: self.now)
        self.app = {'app_id': 'notes', 'revision': 1, 'artifact_digest': 'a' * 64, 'running': True}
        self.generation = object()

    def grant(self):
        return self.access.issue(self.app, self.generation, port=8000)

    def test_grant_is_consumed_once_even_concurrently(self):
        grant = self.grant()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.consume(grant), range(8)))
        self.assertEqual(sum(result is not None for result in results), 1)
        cookie = next(result for result in results if result is not None)
        self.assertTrue(self.access.authorize(grant['host'], cookie, self.app, self.generation))
        self.assertFalse(self.access.authorize(grant['host'], cookie, self.app, object()))

    def consume(self, grant):
        try:
            return self.access.consume(grant['host'], grant['grant'])
        except ProtectedAccessError:
            return None

    def test_expiration_revocation_and_reissuing_preserve_valid_cookies(self):
        grant = self.grant()
        cookie = self.consume(grant)
        self.grant()
        self.assertTrue(self.access.authorize(grant['host'], cookie, self.app, self.generation))
        self.now += 600
        self.assertFalse(self.access.authorize(grant['host'], cookie, self.app, self.generation))
        grant = self.grant()
        self.now += 60
        self.assertIsNone(self.consume(grant))
        grant = self.grant()
        self.access.revoke('notes')
        self.assertIsNone(self.consume(grant))
        self.assertIsNone(self.access.target(grant['host']))

    def test_limits_and_full_cookie_pool_preserve_grant(self):
        for _ in range(16):
            self.grant()
        with self.assertRaises(ProtectedAccessError) as error:
            self.grant()
        self.assertEqual(error.exception.status, 429)
        self.access.revoke('notes')
        for _ in range(16):
            self.assertIsNotNone(self.consume(self.grant()))
        pending = self.grant()
        with self.assertRaises(ProtectedAccessError) as error:
            self.access.consume(pending['host'], pending['grant'])
        self.assertEqual(error.exception.status, 429)
        self.now += 600
        self.assertIsNone(self.consume(pending))
        self.access.clear()
        for index in range(128):
            self.access.issue({**self.app, 'app_id': str(index)}, object(), port=8000)
        with self.assertRaises(ProtectedAccessError):
            self.grant()

    def test_changed_revision_digest_and_crash_fail_closed(self):
        grant = self.grant()
        cookie = self.consume(grant)
        for changed in ({**self.app, 'running': False}, {**self.app, 'revision': 2},
                        {**self.app, 'artifact_digest': 'b' * 64}):
            self.assertFalse(self.access.authorize(grant['host'], cookie, changed, self.generation))


class ProtectedProxyTests(unittest.TestCase):
    def setUp(self):
        from tests import test_web_delivery_api as fixtures
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        self.api = fixtures.WebDeliveryApiTests()
        self.api.setUp()
        self.addCleanup(self.api.doCleanups)
        self.api.install()
        self.ready = patch('udh.delivery.protected_app.uds_http_request',
                           return_value=UdsHttpResponse(200, 'OK', (), b'OK'))
        self.ready.start()
        self.addCleanup(self.ready.stop)
        self.api.request('POST', '/api/protected-apps/notes/start', {})
        self.app = self.api.app
        self.url = self.api.request('POST', '/api/protected-apps/notes/access-grant', {})['access_url']
        from urllib.parse import urlsplit
        parsed = urlsplit(self.url)
        self.host, self.auth_path = parsed.netloc, parsed.path + '?' + parsed.query

    def proxy(self, method='GET', path='/', *, headers=(), body=b'', host=None):
        from types import SimpleNamespace
        from tests.test_web_discovery_and_specs_api import _MemoryHandler
        raw_headers = ''.join(f'{key}: {value}\r\n' for key, value in headers)
        raw = (f'{method} {path} HTTP/1.1\r\nHost: {host or self.host}\r\n'
               f'{raw_headers}Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode() + body
        handler = _MemoryHandler(raw, ('127.0.0.1', 41234), SimpleNamespace(app=self.app))
        metadata, _, content = handler.response.partition(b'\r\n\r\n')
        return int(metadata.split()[1]), metadata.decode(), content

    def cookie(self):
        code, headers, _ = self.proxy(path=self.auth_path)
        self.assertEqual(code, 303)
        self.assertNotIn('Domain=', headers)
        self.assertIn('HttpOnly; SameSite=Lax', headers)
        return next(line.split(': ', 1)[1].split(';')[0] for line in headers.split('\r\n')
                    if line.startswith('Set-Cookie:'))

    def test_auth_grant_cookie_and_no_administration_on_app_host(self):
        cookie = self.cookie()
        self.assertEqual(self.proxy(path=self.auth_path)[0], 403)
        self.assertEqual(self.proxy(headers=(('Cookie', cookie),))[0], 200)
        self.assertEqual(self.proxy()[0], 403)
        self.assertEqual(self.proxy(headers=(('Cookie', cookie), ('Cookie', cookie)))[0], 403)
        self.assertEqual(self.proxy(host=self.host.replace(':8000', ':8001'))[0], 421)
        self.assertEqual(self.proxy(host='a-' + '0' * 24 + '.localhost:8000')[0], 421)
        self.assertEqual(self.proxy(path='/api/protected-apps')[0], 403)

    def test_proxy_strips_credentials_headers_and_reserved_response_cookies(self):
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        cookie = self.cookie()
        upstream = UdsHttpResponse(200, 'OK', (
            ('Set-Cookie', '_udh_protected_session=evil'), ('Set-Cookie', '_udh_preview_session=evil'),
            ('Set-Cookie', 'own=ok; Domain=localhost; Path=/'), ('Connection', 'keep-alive')), b'app')
        with patch('udh.delivery.protected_app.uds_http_request', return_value=upstream) as request:
            code, headers, _ = self.proxy(headers=(('Cookie', cookie + '; own=yes; _udh_preview_session=bad'),
                                                   ('Authorization', 'private'), ('Connection', 'X-Extra'),
                                                   ('X-Extra', 'strip')))
            # Connection é duplicado: a lista de nomes hop-by-hop é processada em conjunto.
            self.assertEqual(code, 200)
            forwarded = dict(request.call_args.kwargs['headers'])
            self.assertEqual(forwarded['Cookie'], 'own=yes')
            self.assertNotIn('Authorization', forwarded)
            self.assertNotIn('X-Extra', forwarded)
            self.assertNotIn('_udh_protected_session=evil', headers)
            self.assertNotIn('_udh_preview_session=evil', headers)
            self.assertNotIn('Domain=', headers)
            self.assertIn("frame-ancestors 'none'", headers)

    def test_harness_token_and_cross_origin_are_blocked_before_uds(self):
        from unittest.mock import patch
        cookie = self.cookie()
        with patch('udh.delivery.protected_app.uds_http_request') as request:
            for method, path, extra, body in (
                ('GET', '/', (('X-UDH-Token', 'anything'),), b''),
                ('GET', '/?value=' + self.app.session_token, (), b''),
                ('GET', '/', (('X-Extra', self.app.session_token),), b''),
                ('POST', '/', (), self.app.session_token.encode()),
                ('POST', '/', (('Origin', 'http://other.localhost:8000'),), b''),
                ('POST', '/', (('Sec-Fetch-Site', 'cross-site'),), b''),
            ):
                self.assertEqual(self.proxy(method, path, headers=(('Cookie', cookie), *extra), body=body)[0], 403)
            request.assert_not_called()

    def test_stop_restart_failure_and_crash_revoke_old_access(self):
        cookie = self.cookie()
        self.api.request('POST', '/api/protected-apps/notes/stop', {})
        self.assertEqual(self.proxy(headers=(('Cookie', cookie),))[0], 421)
        self.api.request('POST', '/api/protected-apps/notes/start', {})
        from urllib.parse import urlsplit
        parsed = urlsplit(self.api.request('POST', '/api/protected-apps/notes/access-grant', {})['access_url'])
        self.host, self.auth_path = parsed.netloc, parsed.path + '?' + parsed.query
        cookie = self.cookie()
        self.app.runtime_manager.started_procs[-1].stop()
        self.assertEqual(self.proxy(headers=(('Cookie', cookie),))[0], 403)

    def test_proxy_admitted_before_restart_finishes_on_original_runtime(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        cookie = self.cookie()
        original_ipc = self.app.runtime_manager.started_procs[-1].ipc_dir
        entered, release, restarting = Event(), Event(), Event()
        called_ipcs = []
        def request(ipc, **options):
            called_ipcs.append(ipc)
            if options['path'] == '/original':
                entered.set()
                self.assertTrue(release.wait(5))
            return UdsHttpResponse(200, 'OK', (), b'OK')
        def restart():
            restarting.set()
            return self.api.request('POST', '/api/protected-apps/notes/restart', {})
        with patch('udh.delivery.protected_app.uds_http_request', side_effect=request), ThreadPoolExecutor(2) as pool:
            pending = pool.submit(self.proxy, path='/original', headers=(('Cookie', cookie),))
            self.assertTrue(entered.wait(3))
            transition = pool.submit(restart)
            self.assertTrue(restarting.wait(3))
            self.assertEqual(len(self.app.runtime_manager.started_procs), 1)
            release.set()
            self.assertEqual(pending.result(5)[0], 200)
            transition.result(5)
        self.assertEqual(called_ipcs[0], original_ipc)
        self.assertNotEqual(called_ipcs[-1], original_ipc)
        self.assertEqual(self.proxy(headers=(('Cookie', cookie),))[0], 421)

    def test_access_grant_limit_preserves_http_429(self):
        for _ in range(15):
            self.api.request('POST', '/api/protected-apps/notes/access-grant', {})
        result = self.api.request('POST', '/api/protected-apps/notes/access-grant', {}, status=429)
        self.assertEqual(result['reason_code'], 'PROTECTED_ACCESS_LIMIT')

    def test_encoded_reserved_auth_path_never_reaches_application(self):
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        cookie = self.cookie()
        with patch('udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')) as upstream:
            self.assertEqual(self.proxy(path='/_udh/%61uth', headers=(('Cookie', cookie),))[0], 403)
            upstream.assert_not_called()

    def test_proxy_preserves_single_upstream_content_type_for_html(self):
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        cookie = self.cookie()
        response = UdsHttpResponse(200, 'OK', (('Content-Type', 'text/html; charset=utf-8'),
                                              ('Connection', 'X-App-Hop'), ('X-App-Hop', 'transitorio')), b'<p>App</p>')
        with patch('udh.delivery.protected_app.uds_http_request', return_value=response):
            status, headers, body = self.proxy(headers=(('Cookie', cookie),))
        self.assertEqual(status, 200)
        self.assertEqual(body, b'<p>App</p>')
        content_types = [line for line in headers.split('\r\n') if line.lower().startswith('content-type:')]
        self.assertEqual(content_types, ['Content-Type: text/html; charset=utf-8'])
        self.assertNotIn('X-App-Hop:', headers)

    def _fresh_grant_path(self):
        from urllib.parse import urlsplit
        parsed = urlsplit(self.api.request('POST', '/api/protected-apps/notes/access-grant', {})['access_url'])
        self.assertEqual(parsed.netloc, self.host)
        return parsed.path + '?' + parsed.query

    def test_auth_grant_accepts_top_level_browser_navigation_and_blocks_subresources(self):
        from unittest.mock import patch
        # Navegadores reais (nova aba direta, link da UI em 127.0.0.1 ou same-origin)
        for extra_headers in (
            (('Sec-Fetch-Site', 'none'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
            (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
            (('Sec-Fetch-Site', 'same-origin'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
            (('Sec-Fetch-Site', ' Cross-Site '), ('Sec-Fetch-Mode', ' Navigate '), ('Sec-Fetch-Dest', ' Document ')),
            (('Origin', f'http://{self.host}'), ('Sec-Fetch-Site', 'same-origin'),
             ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
        ):
            with self.subTest(allowed_headers=extra_headers):
                auth_path = self._fresh_grant_path()
                code, headers, _ = self.proxy(path=auth_path, headers=extra_headers)
                self.assertEqual(code, 303, headers)
                self.assertNotIn('Domain=', headers)
                self.assertIn('HttpOnly; SameSite=Lax; Max-Age=600', headers)
                cookie = next(line.split(': ', 1)[1].split(';')[0] for line in headers.split('\r\n')
                              if line.startswith('Set-Cookie:'))
                self.assertEqual(self.proxy(headers=(('Cookie', cookie),))[0], 200)

        # Bloqueios em GET /_udh/auth antes de consumir o grant ou tocar no UDS
        pending_auth = self._fresh_grant_path()
        with patch('udh.delivery.protected_app.uds_http_request') as upstream:
            for blocked_headers in (
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'no-cors'), ('Sec-Fetch-Dest', 'image')),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'cors'), ('Sec-Fetch-Dest', 'empty')),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'iframe')),
                (('Sec-Fetch-Dest', 'script'),),
                (('Sec-Fetch-Mode', 'cors'),),
                (('Sec-Fetch-Site', 'same-site'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                (('Sec-Fetch-Site', 'cross-site'),),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Dest', 'document')),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate')),
                (('Sec-Fetch-Site', 'invalid'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                (('Origin', 'http://127.0.0.1:8000'), ('Sec-Fetch-Site', 'cross-site'),
                 ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                (('Origin', 'http://evil.example'), ('Sec-Fetch-Site', 'cross-site'),
                 ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate'),
                 ('Sec-Fetch-Dest', 'document'), ('Sec-Fetch-Dest', 'image')),
                (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Dest', 'document'),
                 ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Mode', 'cors')),
            ):
                with self.subTest(blocked_headers=blocked_headers):
                    self.assertEqual(self.proxy(path=pending_auth, headers=blocked_headers)[0], 403)
            upstream.assert_not_called()

        # O grant não foi consumido pelas tentativas bloqueadas
        code, headers, _ = self.proxy(
            path=pending_auth,
            headers=(('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
        )
        self.assertEqual(code, 303, headers)
        cookie = next(line.split(': ', 1)[1].split(';')[0] for line in headers.split('\r\n')
                      if line.startswith('Set-Cookie:'))

        # Requisições mutantes preservam bloqueio estrito de Origin e Sec-Fetch-Site == same-origin
        with patch('udh.delivery.protected_app.uds_http_request') as upstream:
            for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                for bad_headers in (
                    (('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                    (('Sec-Fetch-Site', 'none'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-Dest', 'document')),
                    (('Origin', 'http://127.0.0.1:8000'), ('Sec-Fetch-Site', 'same-origin')),
                ):
                    with self.subTest(method=method, bad_headers=bad_headers):
                        self.assertEqual(self.proxy(method, '/', headers=(('Cookie', cookie), *bad_headers))[0], 403)
            upstream.assert_not_called()
