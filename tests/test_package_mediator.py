"""Testes complementares offline do mediador de pacotes."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPResponse
from io import BytesIO
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from udh.dependencies.dependency_policy import get_builtin_dependency_profile, parse_requirements_text
from udh.dependencies.package_mediator import PackageMediator, PackageRoutePolicy
from udh.core.trust_store import TrustStore


WHEEL = b'wheel de teste apenas para o transporte'
WHEEL_SHA = hashlib.sha256(WHEEL).hexdigest()
FILENAME = 'alpha-1.0-py3-none-any.whl'
ARTIFACT_URL = f'https://files.pythonhosted.org/packages/aa/{FILENAME}'
CATALOG = f'<a href="{ARTIFACT_URL}#sha256={WHEEL_SHA}">{FILENAME}</a>'.encode()
CATALOG_URL = 'https://pypi.org/simple/alpha/'
CATALOG_ROUTE = '/v1/simple/alpha/'
WHEEL_ROUTE = f'/v1/wheels/{WHEEL_SHA}/{FILENAME}'


class OriginFixture:
    def __init__(self):
        self.calls = []
        self.responses = {
            CATALOG_URL: (200, {}, CATALOG),
            ARTIFACT_URL: (200, {}, WHEEL),
        }

    @contextmanager
    def fetch(self, url, deadline, *, control=None):
        self.calls.append(url)
        status, headers, body = self.responses.get(url, (404, {}, b''))
        stream = BytesIO(body)
        yield status, list(headers.items()), stream.read


class PackageMediatorTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory(prefix='udh-pkg-test-'))
        self.store = TrustStore(Path(self.directory) / 'store')
        self.origin = OriginFixture()
        self.profile = get_builtin_dependency_profile('python3-wheels-web-v1')
        self.policy = PackageRoutePolicy(self.profile)
        self.manifest = parse_requirements_text('alpha==1.0', profile=self.profile)
        self.mediator = PackageMediator(self.store, origin=self.origin, ipc_parent=Path(self.directory))

    def session(self, **kwargs):
        run_id = str(uuid4())
        self.run_id = run_id
        return self.enterContext(self.mediator.open_session(
            run_id=run_id, attempt_id=str(uuid4()), policy=self.policy,
            manifest=self.manifest, uid=os.getuid(), gid=os.getgid(), **kwargs,
        ))

    def request(self, session, route, *, method='GET', token=None, headers=(), body=b''):
        token = session.token if token is None else token
        lines = [f'{method} {route} HTTP/1.1', 'Host: packages', f'Authorization: Bearer {token}', *headers]
        request = '\r\n'.join(lines).encode('ascii') + b'\r\n\r\n' + body
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(4)
            client.connect(str(session.socket_path))
            client.sendall(request)
            with HTTPResponse(client, method=method) as response:
                response.begin()
                return response.status, response.headers, response.read()

    def test_protocol_and_peer_auth(self):
        checked = []
        with self.subTest('credenciais e protocolo'):
            session = self.session(peer_check=lambda pid: checked.append(pid) or True)
            cases = (
                (CATALOG_ROUTE, {'token': '0' * 64}, 401),
                (CATALOG_ROUTE, {'method': 'CONNECT'}, 405),
                (CATALOG_ROUTE, {'method': 'POST'}, 405),
                (CATALOG_ROUTE, {'headers': ['Host: packages']}, 400),
                (CATALOG_ROUTE, {'headers': ['Content-Length: 1'], 'body': b'x'}, 400),
                (CATALOG_ROUTE, {'headers': ['Transfer-Encoding: chunked']}, 400),
                (CATALOG_ROUTE + '?extra', {}, 400),
                ('/v1/simple/%61lpha/', {}, 400),
            )
            for route, options, status in cases:
                with self.subTest(route=route, options=options):
                    self.assertEqual(self.request(session, route, **options)[0], status)
            self.assertEqual(self.origin.calls, [])
            self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
            self.assertEqual(checked[-1], os.getpid())
            self.assertEqual(session.socket_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(session.socket_path.parent.stat().st_mode & 0o777, 0o700)
        denied = self.session(peer_check=lambda _: False)
        self.assertEqual(self.request(denied, CATALOG_ROUTE)[0], 401)
        self.assertEqual(self.origin.calls, [CATALOG_URL])

    def test_catalog_binds_wheel_digest(self):
        session = self.session()
        native = 'alpha-1.0-cp313-cp313-manylinux_x86_64.whl'
        self.origin.responses[CATALOG_URL] = (200, {}, CATALOG + (
            f'<a href="https://files.pythonhosted.org/packages/aa/{native}#sha256={WHEEL_SHA}">nativo</a>'
        ).encode())
        self.assertEqual(self.request(session, WHEEL_ROUTE)[0], 403)
        self.assertEqual(self.origin.calls, [])
        status, headers, body = self.request(session, CATALOG_ROUTE)
        self.assertEqual(status, 200)
        self.assertEqual(headers['X-UDH-Trust'], 'untrusted')
        self.assertEqual(json.loads(body), {'schema_version': 1, 'name': 'alpha', 'files': [{
            'filename': FILENAME, 'sha256': WHEEL_SHA, 'registry': 'files.pythonhosted.org',
        }]})
        self.origin.responses[ARTIFACT_URL] = (200, {}, b'outro conteudo')
        bad_status, _, bad_body = self.request(session, WHEEL_ROUTE)
        self.assertEqual(bad_status, 502)
        self.assertNotIn(b'outro conteudo', bad_body)
        self.origin.responses[ARTIFACT_URL] = (200, {}, WHEEL)
        self.assertEqual(self.request(session, WHEEL_ROUTE)[2], WHEEL)
        self.assertEqual(self.request(session, f'/v1/wheels/{WHEEL_SHA}/{native}')[0], 403)

    def test_roots_and_trusted_metadata_limit_egress(self):
        def inspect_wheel(link, stream, deadline, charge):
            self.assertEqual(link.sha256, WHEEL_SHA)
            self.assertEqual(stream.read(), WHEEL)
            charge(len(WHEEL))
            return ('leaf',)

        session = self.session(inspect_wheel=inspect_wheel)
        leaf = '/v1/simple/leaf/'
        self.assertEqual(self.request(session, leaf)[0], 403)
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        self.assertEqual(self.request(session, WHEEL_ROUTE, method='HEAD')[2], b'')
        self.assertEqual(self.request(session, leaf)[0], 403)
        self.assertEqual(self.request(session, WHEEL_ROUTE)[2], WHEEL)
        self.assertEqual(self.request(session, leaf)[0], 404)
        self.assertEqual(self.origin.calls[-1], 'https://pypi.org/simple/leaf/')

    def test_redirect_is_revalidated(self):
        session = self.session()
        self.origin.responses[CATALOG_URL] = (302, {'Location': 'https://other.org/simple/alpha/'}, b'')
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 403)
        self.assertEqual(self.origin.calls, [CATALOG_URL])
        self.origin.responses[CATALOG_URL] = (302, {'Location': 'https://pypi.org:443/simple/alpha/'}, b'')
        self.origin.responses['https://pypi.org:443/simple/alpha/'] = (200, {}, CATALOG)
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        self.assertEqual(self.origin.calls[-2:], [CATALOG_URL, 'https://pypi.org:443/simple/alpha/'])

    def test_upstream_destination_and_tls(self):
        import io
        import ssl
        import time
        from udh.dependencies.package_mediator import PackageMediatorError, _HTTPSOrigin

        def resolver(addresses):
            return lambda *_args, **_kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, 443))
                for ip in addresses
            ]

        with self.subTest('conjunto de endereços inclui IP privado'):
            origin = _HTTPSOrigin(time.monotonic, lookup=resolver(['1.1.1.1', '127.0.0.1']))
            with patch('udh.dependencies.package_mediator.socket.socket') as factory:
                with self.assertRaises(PackageMediatorError):
                    with origin.fetch(CATALOG_URL, time.monotonic() + 2):
                        pass
                factory.assert_not_called()

        origin = _HTTPSOrigin(time.monotonic, lookup=resolver(['1.1.1.1']))
        raw, tls = Mock(), Mock()
        raw.connect_ex.return_value = 0
        raw.getpeername.return_value = tls.getpeername.return_value = ('1.1.1.1', 443)
        tls.recv_into.side_effect = io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ntest').readinto
        context = Mock(check_hostname=True, verify_mode=ssl.CERT_REQUIRED)
        context.wrap_socket.return_value = tls
        with patch('udh.dependencies.package_mediator.socket.socket', return_value=raw), \
                patch('udh.dependencies.package_mediator.ssl.create_default_context', return_value=context):
            with origin.fetch(CATALOG_URL, time.monotonic() + 2) as (status, _, read):
                self.assertEqual((status, read(65536)), (200, b'test'))
        raw.connect_ex.assert_called_once_with(('1.1.1.1', 443))
        context.wrap_socket.assert_called_once_with(
            raw, server_hostname='pypi.org', do_handshake_on_connect=False, suppress_ragged_eofs=False,
        )
        tls.do_handshake.assert_called_once()
        self.assertIn(b'\r\nHost: pypi.org\r\n', tls.sendall.call_args.args[0])

        context.wrap_socket.reset_mock()
        raw.getpeername.return_value = ('1.0.0.1', 443)
        with patch('udh.dependencies.package_mediator.socket.socket', return_value=raw), \
                patch('udh.dependencies.package_mediator.ssl.create_default_context', return_value=context):
            with self.assertRaises(PackageMediatorError):
                with origin.fetch(CATALOG_URL, time.monotonic() + 2):
                    pass
        context.wrap_socket.assert_not_called()

        raw.getpeername.return_value = ('1.1.1.1', 443)
        context.wrap_socket.side_effect = ssl.SSLCertVerificationError('rejeição de certificado')
        with patch('udh.dependencies.package_mediator.socket.socket', return_value=raw), \
                patch('udh.dependencies.package_mediator.ssl.create_default_context', return_value=context):
            with self.assertRaises(PackageMediatorError) as ctx:
                with origin.fetch(CATALOG_URL, time.monotonic() + 2):
                    pass
        self.assertEqual(ctx.exception.status, 502)

    def test_production_transport_requires_complete_chunk_framing(self):
        import ssl
        import time
        from udh.dependencies.package_mediator import PackageMediatorError, _HTTPSOrigin

        origin = _HTTPSOrigin(time.monotonic, lookup=lambda *_: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('1.1.1.1', 443)),
        ])
        for wire, valid in (
            (b'4\r\ntest\r\n0\r\n\r\n', True),
            (b'4\nTEST\r\n0\r\n\r\n', False),
            (b'4\r\ntest\n\n0\r\n\r\n', False),
            (b'4\r\ntest\r\n0\r\n', False),
            (b'4\r\ntest\r\n0\r\nDigest: value\r\n', False),
        ):
            with self.subTest(wire=wire):
                raw, tls = Mock(), Mock()
                raw.connect_ex.return_value = 0
                raw.getpeername.return_value = tls.getpeername.return_value = ('1.1.1.1', 443)
                tls.recv_into.side_effect = BytesIO(
                    b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n' + wire
                ).readinto
                context = Mock(check_hostname=True, verify_mode=ssl.CERT_REQUIRED)
                context.wrap_socket.return_value = tls
                with patch('udh.dependencies.package_mediator.socket.socket', return_value=raw), \
                        patch('udh.dependencies.package_mediator.ssl.create_default_context', return_value=context):
                    with origin.fetch(CATALOG_URL, time.monotonic() + 2) as (_, _, read):
                        if valid:
                            self.assertEqual(read(64) + read(64), b'test')
                        else:
                            with self.assertRaises(PackageMediatorError) as ctx:
                                while read(64):
                                    pass
                            self.assertEqual(ctx.exception.reason, 'PACKAGE_ORIGIN_FRAMING')

    def test_revocation_during_resolution_prevents_origin_connection(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        from udh.dependencies.package_mediator import PackageMediatorError, _HTTPSOrigin, _OriginControl

        resolving, release = threading.Event(), threading.Event()

        def lookup(*_args):
            resolving.set()
            release.wait(3)
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('1.1.1.1', 443))]

        origin = _HTTPSOrigin(time.monotonic, lookup=lookup)
        control = _OriginControl(threading.Condition(), lambda: True)

        def fetch():
            with origin.fetch(CATALOG_URL, time.monotonic() + 4, control=control):
                self.fail('A sessão revogada não pode chegar à origem.')

        with patch('udh.dependencies.package_mediator.socket.socket') as factory, ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(fetch)
            try:
                self.assertTrue(resolving.wait(2))
                control.cancel()
                with self.assertRaises(PackageMediatorError) as ctx:
                    future.result(2)
                self.assertEqual(ctx.exception.reason, 'PACKAGE_SESSION_CLOSED')
                factory.assert_not_called()
            finally:
                release.set()

    def test_budgets_and_cache(self):
        now = [20]
        self.mediator.clock = lambda: now[0]
        session = self.session()
        for _ in range(30):
            self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        self.assertEqual(self.origin.calls, [CATALOG_URL])
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 429)
        now[0] += 60
        for _ in range(8):
            self.origin.responses[CATALOG_URL] = (404, {}, b'')
            self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 404)
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 429)
        self.assertEqual(self.origin.calls, [CATALOG_URL] * 9)

    def test_audit_is_redacted_and_required(self):
        session = self.session()
        self.assertEqual(self.request(session, CATALOG_ROUTE, token='x' * 64)[0], 401)
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        headers, body = self.request(session, WHEEL_ROUTE)[1:]
        path = self.store.root / 'audit' / self.run_id / 'packages.jsonl'
        data = path.read_text()
        self.assertNotIn(session.token, data)
        self.assertNotIn('x' * 64, data)
        self.assertNotIn(FILENAME, data)
        self.assertNotIn('/simple/', data)
        self.assertNotIn(WHEEL.decode(), data)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        records = [json.loads(line) for line in data.splitlines()]
        self.assertEqual([record['status_code'] for record in records], [401, 200, 200])
        self.assertEqual(records[-1]['response_sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(records[-1]['bytes'], int(headers['Content-Length']))
        self.assertEqual(records[-1]['policy_sha256'], self.policy.route_policy_sha256)

        broken = self.session()
        log_dir = self.store.root / 'audit' / self.run_id
        log_dir.mkdir(mode=0o700)
        sentinel = Path(self.directory) / 'sentinel'
        sentinel.write_bytes(b'intacto')
        (log_dir / 'packages.jsonl').symlink_to(sentinel)
        status, _, refused = self.request(broken, CATALOG_ROUTE)
        self.assertEqual((status, json.loads(refused)), (503, {'reason_code': 'PACKAGE_AUDIT_FAILED'}))
        self.assertEqual(sentinel.read_bytes(), b'intacto')

    def test_audit_sequence_continues_across_attempts(self):
        first = self.session()
        self.assertEqual(self.request(first, CATALOG_ROUTE)[0], 200)
        first.finish()
        with self.mediator.open_session(
            run_id=first.run_id, attempt_id=str(uuid4()), policy=self.policy, manifest=self.manifest,
            uid=os.getuid(), gid=os.getgid(),
        ) as second:
            self.assertEqual(self.request(second, CATALOG_ROUTE)[0], 200)
            self.assertEqual(self.request(second, WHEEL_ROUTE)[0], 200)
            receipt, = second.finish()
        path = self.store.root / 'audit' / first.run_id / 'packages.jsonl'
        records = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([row['sequence'] for row in records], [1, 2, 3])
        self.assertEqual(receipt.audit_sequence, 3)

    def test_session_limit_is_shared_by_mediators(self):
        from udh.dependencies.package_mediator import PackageMediatorError

        for _ in range(4):
            self.session()
        self.mediator = PackageMediator(self.store, origin=self.origin, ipc_parent=Path(self.directory))
        with self.assertRaises(PackageMediatorError) as ctx:
            self.session()
        self.assertEqual(ctx.exception.reason, 'PACKAGE_SESSION_LIMIT')

    def test_delivery_receipts_are_bound_and_revocable(self):
        session = self.session()
        self.request(session, CATALOG_ROUTE)
        self.request(session, WHEEL_ROUTE, method='HEAD')
        self.assertEqual(session.finish(), ())
        self.assertFalse(session.socket_path.exists())

        session = self.session()
        self.request(session, CATALOG_ROUTE)
        self.request(session, WHEEL_ROUTE)
        receipt, = session.finish()
        self.assertEqual(receipt.run_id, self.run_id)
        self.assertEqual(receipt.attempt_id, session.attempt_id)
        self.assertEqual(receipt.manifest_sha256, self.manifest.manifest_sha256)
        self.assertEqual(receipt.policy_sha256, self.profile.policy_sha256)
        self.assertEqual(receipt.route_policy_sha256, self.policy.route_policy_sha256)
        self.assertEqual((receipt.sha256, receipt.filename, receipt.size_bytes),
                         (WHEEL_SHA, FILENAME, len(WHEEL)))

    def test_stream_limits_and_framing_do_not_publish_partial_body(self):
        session = self.session()
        self.request(session, CATALOG_ROUTE)
        for headers, body, status in (
            ({'Content-Length': str(33 * 2**20)}, b'nada', 429),
            ({'Content-Encoding': 'gzip'}, WHEEL, 502),
            ({'Content-Length': str(len(WHEEL) + 1)}, WHEEL, 502),
            ({'Transfer-Encoding': 'chunked', 'Content-Length': str(len(WHEEL))}, WHEEL, 502),
        ):
            with self.subTest(headers=headers):
                self.origin.responses[ARTIFACT_URL] = (200, headers, body)
                result, _, payload = self.request(session, WHEEL_ROUTE)
                self.assertEqual(result, status)
                self.assertNotIn(body, payload)
        self.assertEqual(session.finish(), ())

    def test_invalid_head_request_never_sends_body(self):
        session = self.session()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(session.socket_path))
            client.sendall(
                b'HEAD /v1/simple/alpha/ HTTP/1.1\r\nHost: packages\r\nContent-Length: 1\r\n\r\nx'
            )
            chunks = []
            while chunk := client.recv(4096):
                chunks.append(chunk)
        headers, _, body = b''.join(chunks).partition(b'\r\n\r\n')
        self.assertTrue(headers.startswith(b'HTTP/1.1 400 '))
        self.assertEqual(body, b'')
        self.assertEqual(self.origin.calls, [])

    def test_finish_preserves_timeout_and_inspection_failure(self):
        from udh.dependencies.package_mediator import PackageMediatorError

        def finish_error(inspect, expected):
            session = self.session(inspect_wheel=inspect)
            self.request(session, CATALOG_ROUTE)
            self.request(session, WHEEL_ROUTE)
            with self.assertRaises(PackageMediatorError) as ctx:
                session.finish()
            self.assertEqual(ctx.exception.reason, expected)

        def exceed(_link, _stream, _deadline, charge):
            charge(257 * 2**20)
            return ()

        finish_error(exceed, 'PACKAGE_INSPECTION_LIMIT')
        now = [0]
        self.mediator.clock = lambda: now[0]

        def expire(_link, _stream, deadline, _charge):
            now[0] = deadline
            return ()

        finish_error(expire, 'PACKAGE_REQUEST_TIMEOUT')

    def test_revoke_while_cleaning_never_releases_receipts(self):
        from concurrent.futures import ThreadPoolExecutor
        from udh.dependencies.package_mediator import PackageMediatorError

        cleaning, release = threading.Event(), threading.Event()
        session = self.session()
        self.request(session, CATALOG_ROUTE)
        self.request(session, WHEEL_ROUTE)
        cleanup = session._directory.cleanup

        def paused_cleanup():
            cleaning.set()
            if not release.wait(3):
                raise TimeoutError
            cleanup()

        with ThreadPoolExecutor(max_workers=2) as pool, \
                patch.object(session._directory, 'cleanup', side_effect=paused_cleanup):
            result = pool.submit(session.finish)
            try:
                self.assertTrue(cleaning.wait(2))
                pool.submit(session.revoke).result(2)
            finally:
                release.set()
            with self.assertRaises(PackageMediatorError):
                result.result(2)
        self.assertFalse(session.socket_path.exists())

    def test_upstream_timeout_invalidates_previous_receipts(self):
        from udh.dependencies.package_mediator import PackageMediatorError

        now = [0]
        self.mediator.clock = lambda: now[0]
        session = self.session()
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        self.assertEqual(self.request(session, WHEEL_ROUTE)[0], 200)
        with session._condition:
            self.assertTrue(session._condition.wait_for(lambda: session._active_deadline is None, timeout=2))
            now[0] = 60
        with patch.object(self.origin, 'fetch', side_effect=TimeoutError):
            self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 504)
        with self.assertRaises(PackageMediatorError) as ctx:
            session.finish()
        self.assertEqual(ctx.exception.reason, 'PACKAGE_REQUEST_TIMEOUT')

    def test_automatic_expiry_and_reader_failure_keep_diagnostic(self):
        from udh.dependencies.package_mediator import PackageMediatorError

        current = [0]
        self.mediator.clock = lambda: current[0]
        expiring = self.session()
        current[0] = 300
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            try:
                conn.connect(str(expiring.socket_path))
            except (FileNotFoundError, ConnectionRefusedError):
                pass
        expiring._acceptor.join(2)
        self.assertFalse(expiring._acceptor.is_alive())
        with self.assertRaises(PackageMediatorError) as ctx:
            expiring.finish()
        self.assertEqual(ctx.exception.reason, 'PACKAGE_REQUEST_TIMEOUT')

        session = self.session(inspect_wheel=Mock(side_effect=RuntimeError('falha interna')))
        self.assertEqual(self.request(session, CATALOG_ROUTE)[0], 200)
        self.assertEqual(self.request(session, WHEEL_ROUTE)[0], 200)
        with self.assertRaises(PackageMediatorError) as ctx:
            session.finish()
        self.assertEqual(ctx.exception.reason, 'PACKAGE_INFRA_ERROR')

    def test_next_request_waits_for_dependency_edges(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def inspect(*_args):
            entered.set()
            if not release.wait(3):
                raise TimeoutError
            return ('leaf',)

        session = self.session(inspect_wheel=inspect)
        self.request(session, CATALOG_ROUTE)
        self.request(session, WHEEL_ROUTE)
        self.assertTrue(entered.wait(2))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(3)
            conn.connect(str(session.socket_path))
            conn.sendall(f'GET /v1/simple/leaf/ HTTP/1.1\r\nHost: packages\r\nAuthorization: Bearer {session.token}\r\n\r\n'.encode())
            self.assertNotIn('https://pypi.org/simple/leaf/', self.origin.calls)
            release.set()
            with HTTPResponse(conn) as response:
                response.begin()
                self.assertEqual(response.status, 404)
        self.assertEqual(self.origin.calls[-1], 'https://pypi.org/simple/leaf/')

    def test_finish_waits_for_last_delivery(self):
        from concurrent.futures import ThreadPoolExecutor
        from udh.dependencies.package_mediator import PackageMediatorError

        for revoke in (False, True):
            with self.subTest(revoke=revoke):
                entered, release, finishing, cleaned = (
                    threading.Event(), threading.Event(), threading.Event(), threading.Event(),
                )

                def inspect(*_args):
                    entered.set()
                    if not release.wait(3):
                        raise TimeoutError
                    return ('leaf',)

                session = self.session(inspect_wheel=inspect)
                self.request(session, CATALOG_ROUTE)
                self.request(session, WHEEL_ROUTE)
                self.assertTrue(entered.wait(2))
                wait = session._condition.wait
                cleanup = session._directory.cleanup

                def notify_wait(timeout):
                    finishing.set()
                    return wait(timeout)

                def notify_cleanup():
                    cleanup()
                    cleaned.set()

                with ThreadPoolExecutor(max_workers=1) as pool, \
                        patch.object(session._condition, 'wait', side_effect=notify_wait), \
                        patch.object(session._directory, 'cleanup', side_effect=notify_cleanup):
                    result = pool.submit(session.finish)
                    try:
                        self.assertTrue(finishing.wait(2))
                        self.assertFalse(result.done())
                        if revoke:
                            session.revoke()
                    finally:
                        release.set()
                    if revoke:
                        with self.assertRaises(PackageMediatorError):
                            result.result(2)
                    else:
                        self.assertEqual([item.sha256 for item in result.result(2)], [WHEEL_SHA])
                        self.assertTrue(cleaned.is_set())
                    self.assertTrue(cleaned.wait(2))
                    self.assertFalse(session.socket_path.exists())
