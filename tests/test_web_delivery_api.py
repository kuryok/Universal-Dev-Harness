"""Contrato HTTP de aplicativos protegidos e entregas por modalidade."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from uuid import uuid4

from tests.test_web_discovery_and_specs_api import _MemoryHandler
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.web.server import GuidedWebServer


class WebDeliveryApiTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.core = CoreService(SQLiteStore(self.root / 'core.db'))
        self.core.initialize(schema_version=13)
        self.trust = TrustStore(self.root / 'trust')
        self.data = self.root / 'data'
        self.exports = self.root / 'exports'
        self.data.mkdir(mode=0o700)
        self.exports.mkdir(mode=0o700)
        self.app = self.server()

    def server(self, **options):
        app = GuidedWebServer(core_service=self.core, trust_store=self.trust, port=8000, **options)
        self.addCleanup(app.stop)
        return app

    def request(self, method, path, body=None, *, status=200, token=True):
        raw = b'' if body is None else json.dumps(body).encode()
        host = f'127.0.0.1:{self.app.port}'
        auth = f'X-UDH-Token: {self.app.session_token}\r\n' if token else ''
        headers = (f'{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                   f'Sec-Fetch-Site: same-origin\r\n{auth}Content-Length: {len(raw)}\r\n'
                   'Connection: close\r\n\r\n')
        handler = _MemoryHandler(headers.encode() + raw, ('127.0.0.1', 41234), SimpleNamespace(app=self.app))
        metadata, _, content = handler.response.partition(b'\r\n\r\n')
        result = json.loads(content)
        self.assertEqual(int(metadata.split()[1]), status, result)
        from urllib.parse import urlsplit
        import re
        from tests.test_openapi_contract import OPENAPI_PATH, _load_json_strict, _assert_matches_schema
        document = _load_json_strict(OPENAPI_PATH)
        for route, item in document['paths'].items():
            pattern = re.sub(r'\{[^}]+\}', '[^/]+', route)
            if re.fullmatch(pattern, urlsplit(path).path) and method.lower() in item:
                response = item[method.lower()]['responses'].get(str(status))
                if response is not None:
                    if '$ref' in response:
                        response = document['components']['responses'][response['$ref'].split('/')[-1]]
                    _assert_matches_schema(self, document, result, response['content']['application/json']['schema'])
                break
        return result

    def configured(self, **options):
        self.app = self.server(protected_data_root=self.data, exports_root=self.exports, **options)
        return self.app

    def test_unconfigured_roots_do_not_create_default_directories(self):
        before = set(self.root.iterdir())
        self.assertEqual(self.request('GET', '/api/protected-apps', status=409)['reason_code'],
                         'PROTECTED_DATA_ROOT_UNCONFIGURED')
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(self.request('GET', '/api/deliveries'), {'deliveries': []})
        self.assertEqual(self.request('POST', '/api/runs/' + str(uuid4()) + '/deliveries/export',
                                      {'request_id': 'export', 'artifact_digest': 'a' * 64}, status=409)['reason_code'],
                         'EXPORTS_ROOT_UNCONFIGURED')

    def test_queries_authentication_and_missing_records(self):
        self.configured()
        self.request('GET', '/api/protected-apps', token=False, status=401)
        self.assertEqual(self.request('GET', '/api/protected-apps'), {'apps': []})
        self.request('GET', '/api/protected-apps?extra=1', status=400)
        self.request('GET', '/api/protected-apps/missing', status=404)
        self.request('GET', '/api/protected-apps/missing/events', status=404)
        self.request('GET', '/api/deliveries/' + str(uuid4()), status=404)
        self.request('GET', '/api/deliveries?modality=other', status=400)
        self.request('GET', '/api/deliveries?status=other', status=400)
        self.request('GET', '/api/deliveries?run_id=invalid', status=400)
        self.request('POST', '/api/deliveries', {}, status=405)

    def test_roots_are_existing_absolute_disjoint_and_revalidated(self):
        for options in ({'protected_data_root': 'relative'}, {'exports_root': self.root / 'missing'},
                        {'protected_data_root': self.data, 'exports_root': self.data},
                        {'protected_data_root': self.root}, {'exports_root': self.trust.root},
                        {'workspace_dir': self.data, 'exports_root': self.data}):
            with self.subTest(options=options), self.assertRaises(CoreError):
                self.server(**options)
        self.configured()
        self.data.rename(self.root / 'original')
        self.data.symlink_to(self.root / 'original', target_is_directory=True)
        self.request('GET', '/api/protected-apps', status=403)

    def test_old_schema_requires_explicit_migration(self):
        self.core = CoreService(SQLiteStore(self.root / 'old.db'))
        self.core.initialize(schema_version=4)
        self.configured()
        self.assertEqual(self.request('GET', '/api/protected-apps', status=409)['reason_code'],
                         'PROTECTED_APP_SCHEMA_REQUIRED')
        self.assertEqual(self.request('GET', '/api/deliveries', status=409)['reason_code'],
                         'DELIVERY_MODALITY_SCHEMA_REQUIRED')

    def install(self):
        from tests.test_protected_app import (_write_versioned_web_app, _deliver_with_synthetic_trusted_evidences,
                                               _StubProtectedRuntimeManager, _restore_tree_perms)
        source = self.root / 'source'
        _write_versioned_web_app(source, 'v1')
        self.addCleanup(lambda: _restore_tree_perms(self.root))
        from tests.test_export_delivery import _create_delivered_run, _trusted_smoke_checks
        run, digest, _, _ = _create_delivered_run(service=self.core, trust_store=self.trust,
                                                 src_dir=source, prefix='http', smoke_checks=_trusted_smoke_checks('v1'))
        self.configured(runtime_manager=_StubProtectedRuntimeManager())
        body = {'app_id': 'notes', 'run_id': run, 'artifact_digest': digest, 'request_id': 'install'}
        result = self.request('POST', '/api/protected-apps', body)['app']
        return body, result

    def test_lifecycle_replay_revision_and_two_stage_purge(self):
        body, installed = self.install()
        self.assertEqual(installed['revision'], 1)
        self.assertTrue(self.request('POST', '/api/protected-apps', body)['app']['replayed'])
        self.request('POST', '/api/protected-apps/notes/update',
                     {**{key: body[key] for key in ('run_id', 'artifact_digest')},
                      'expected_revision': True, 'request_id': 'update'}, status=400)
        self.request('POST', '/api/protected-apps/notes/purge-data',
                     {'expected_revision': 1, 'request_id': 'purge', 'confirmation_phrase': 'bad',
                      'confirmation_sha256': 'a' * 64}, status=409)
        removed = self.request('POST', '/api/protected-apps/notes/remove',
                                {'expected_revision': 1, 'request_id': 'remove'})['app']
        self.assertTrue(removed['data_dir_exists'])
        confirm = self.request('POST', '/api/protected-apps/notes/purge-confirmation', {})['confirmation']
        self.request('POST', '/api/protected-apps/notes/purge-data',
                     {key: value for key, value in confirm.items() if key in
                      ('expected_revision', 'confirmation_phrase', 'confirmation_sha256')} | {'request_id': 'purge'})
        self.assertEqual(self.request('GET', '/api/protected-apps/notes')['app']['data_status'], 'PURGED')
        self.assertEqual(len(self.request('GET', '/api/protected-apps/notes/events')['events']), 3)

    def test_start_stop_restart_and_closed_payloads(self):
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        body, _ = self.install()
        for path, payload in (('/api/protected-apps', {**body, 'command': 'arbitrary'}),
                              ('/api/protected-apps/notes/start', {'request_id': 'sync'}),
                              ('/api/protected-apps/notes/start', {'async': 1}),
                              ('/api/protected-apps/notes/start', {'async': True})):
            self.request('POST', path, payload, status=400)
        with patch('udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')):
            started = self.request('POST', '/api/protected-apps/notes/start', {})['app']
            self.assertTrue(started['running'])
            self.assertNotIn('container_name', started)
            self.request('POST', '/api/protected-apps/notes/restart', {})
        self.request('POST', '/api/protected-apps/notes/stop', {})
        self.assertFalse(self.request('GET', '/api/protected-apps/notes')['app']['running'])

    def test_protected_delivery_replay_is_bound_to_original_run(self):
        from tests.test_protected_app import _write_versioned_web_app, _deliver_with_synthetic_trusted_evidences
        body, _ = self.install()
        route = '/api/runs/' + body['run_id'] + '/deliveries/protected'
        request = {'app_id': 'notes', 'request_id': 'record'}
        first = self.request('POST', route, request)['delivery']
        source = self.root / 'second'
        _write_versioned_web_app(source, 'v2')
        run, digest = _deliver_with_synthetic_trusted_evidences(self.core, self.trust, src_dir=source, tag='second')
        self.request('POST', '/api/protected-apps/notes/update',
                     {'expected_revision': 1, 'request_id': 'update', 'run_id': run, 'artifact_digest': digest})
        self.request('POST', '/api/runs/' + run + '/deliveries/protected', request, status=409)
        replay = self.request('POST', route, request)['delivery']
        self.assertEqual(replay['delivery_id'], first['delivery_id'])
        self.assertTrue(replay['replayed'])
        self.assertEqual(len(self.request('GET', '/api/deliveries')['deliveries']), 1)
        self.assertEqual(len(self.request('GET', '/api/deliveries/' + first['delivery_id'] + '/events')['events']), 1)

    def terminal(self, job):
        with self.app.job_manager._cond:
            self.assertTrue(self.app.job_manager._cond.wait_for(
                lambda: self.app.job_manager.get_job(job['job_id'])['status'] in ('SUCCEEDED', 'FAILED', 'CANCELLED'),
                timeout=25))
        return self.request('GET', '/api/jobs/' + job['job_id'])['job']

    def test_async_start_replay_conflict_and_cancellation_before_effects(self):
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        self.install()
        with patch('udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')):
            payload = {'async': True, 'request_id': 'start-job'}
            job = self.request('POST', '/api/protected-apps/notes/start', payload, status=202)['job']
            self.assertEqual(self.terminal(job)['status'], 'SUCCEEDED')
            self.request('POST', '/api/protected-apps/notes/stop', {})
            replay = self.request('POST', '/api/protected-apps/notes/start', payload, status=202)['job']
            self.assertEqual(replay['job_id'], job['job_id'])
            self.assertFalse(self.request('GET', '/api/protected-apps/notes')['app']['running'])
            with self.app.delivery_lock:
                queued = self.request('POST', '/api/protected-apps/notes/restart',
                                      {'async': True, 'request_id': 'cancel'}, status=202)['job']
                self.request('POST', '/api/jobs/' + queued['job_id'] + '/cancel', {})
            self.assertEqual(self.terminal(queued)['status'], 'CANCELLED')
        self.request('POST', '/api/jobs', {'kind': 'PROTECTED_APP_START', 'request_id': 'arbitrary'}, status=400)

    def test_sync_start_and_restart_waiting_for_lock_cannot_start_after_shutdown(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        for action in ('start', 'restart'):
            with self.subTest(action=action):
                if action == 'start':
                    self.install()
                else:
                    self.configured(runtime_manager=self.app.runtime_manager)
                admitted = Event()
                # O handler foi admitido, mas ainda espera pelo lock externo.
                original = self.app.delivery_lock
                class SignallingLock:
                    def __enter__(inner):
                        admitted.set()
                        original.acquire()
                    def __exit__(inner, *args):
                        original.release()
                self.app.delivery_lock = SignallingLock()
                with original, ThreadPoolExecutor(max_workers=2) as pool:
                    pending = pool.submit(self.request, 'POST', '/api/protected-apps/notes/' + action, {}, status=503)
                    self.assertTrue(admitted.wait(3))
                    # Marcação real, antes de cleanup e aquisição do lock.
                    stopping = pool.submit(self.app.stop)
                    self.assertTrue(self.app.delivery_stopping.wait(3))
                    original.release()
                    try:
                        self.assertEqual(pending.result(5)['reason_code'], 'SERVER_STOPPING')
                        stopping.result(5)
                    finally:
                        original.acquire()
                self.assertEqual(len(self.app.runtime_manager.started_procs), 0)

    def test_shutdown_waits_for_effect_and_cleans_late_runtime(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        self.install()
        entered, release = Event(), Event()
        def ready(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return UdsHttpResponse(200, 'OK', (), b'OK')
        with patch('udh.delivery.protected_app.uds_http_request', side_effect=ready), ThreadPoolExecutor(2) as pool:
            pending = pool.submit(self.request, 'POST', '/api/protected-apps/notes/start', {}, status=503)
            self.assertTrue(entered.wait(3))
            stopping = pool.submit(self.app.stop)
            self.assertTrue(self.app.delivery_stopping.wait(3))
            self.assertFalse(stopping.done())
            release.set()
            self.assertEqual(pending.result(5)['reason_code'], 'SERVER_STOPPING')
            stopping.result(5)
        self.assertTrue(all(not proc.is_running() for proc in self.app.runtime_manager.started_procs))
        self.assertIsNone(self.app.protected_access.target('unknown'))
        self.assertTrue(self.data.exists())

    def exported(self):
        from tests.test_export_delivery import _trusted_smoke_checks
        body, _ = self.install()
        self.app.trusted_smoke_checks = _trusted_smoke_checks('v1')
        request = {'artifact_digest': body['artifact_digest'], 'request_id': 'export-http'}
        job = self.request('POST', '/api/runs/' + body['run_id'] + '/deliveries/export', request, status=202)['job']
        terminal = self.terminal(job)
        self.assertEqual(terminal['status'], 'SUCCEEDED', terminal)
        result = terminal['result']['delivery']
        self.assertNotIn('output_dir', result)
        return result

    def test_export_real_standalone_smoke_guide_restart_and_tampering(self):
        from unittest.mock import patch
        from udh.web import routes_delivery
        record = self.exported()
        path = '/api/deliveries/' + record['delivery_id'] + '/guide'
        guide = self.request('GET', path)
        self.assertEqual(guide['trust_level'], 'untrusted')
        self.assertIn('Harness', guide['content'])
        self.app.stop()
        self.configured()
        self.assertEqual(self.request('GET', path), guide)
        bundle = self.exports / record['bundle_ref']
        target = bundle / 'GUIDE.md'
        before = target.read_bytes()
        target.chmod(0o600)
        target.write_bytes(b'adulterado')
        self.request('GET', path, status=409)
        target.write_bytes(before)
        original_verify = routes_delivery.verify_export_bundle
        def replace_directory(**options):
            result = original_verify(**options)
            bundle.rename(self.exports / 'old-bundle')
            bundle.mkdir()
            return result
        with patch.object(routes_delivery, 'verify_export_bundle', side_effect=replace_directory):
            self.request('GET', path, status=409)
        bundle.rmdir()
        (self.exports / 'old-bundle').rename(bundle)
        target.unlink()
        target.symlink_to(self.root / 'core.db')
        self.request('GET', path, status=403)
        target.unlink()
        target.write_bytes(b'x' * (1024 * 1024 + 1))
        self.request('GET', path, status=413)
        target.unlink()
        os.mkfifo(target)
        self.request('GET', path, status=403)
        target.unlink()
        self.request('GET', path, status=404)

    def test_reconcile_uses_server_smoke_and_preserves_stale(self):
        from udh.delivery.smoke import SmokeCheck
        from unittest.mock import patch
        from types import SimpleNamespace
        from udh.core.policy import policy_v2_sha256
        body, _ = self.install()
        record = self.request('POST', '/api/runs/' + body['run_id'] + '/deliveries/protected',
                              {'app_id': 'notes', 'request_id': 'deliver'})['delivery']
        route = '/api/deliveries/' + record['delivery_id'] + '/reconcile-staleness'
        self.request('POST', route, {'request_id': 'reconcile'}, status=409)
        self.app.trusted_smoke_checks = (SmokeCheck(name='changed', method='GET', path='/changed', expected_status=200),)
        manifest = SimpleNamespace(image_digest='sha256:' + 'a' * 64, preview_bridge_sha256='b' * 64)
        with patch.object(self.app.runtime_manager, 'load_artifact_manifest', create=True, return_value=manifest):
            changed = self.request('POST', route, {'request_id': 'reconcile'})['delivery']
            self.assertEqual(changed['status'], 'STALE')
            self.assertEqual(changed['stale_reason_code'], 'SMOKE_SPEC_CHANGED')
            again = self.request('POST', route, {'request_id': 'reconcile-again'})['delivery']
            self.assertEqual(again['status'], 'STALE')
            self.assertTrue(again['already_stale'])
        self.request('POST', route, {'request_id': 'bad', 'current_artifact_digest': 'a' * 64}, status=400)

    def test_sync_target_is_revalidated_after_waiting_and_queued_job_version_is_fixed(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        self.install()
        original = self.app.delivery_lock
        observed = Event()
        class SignallingLock:
            def __enter__(inner):
                observed.set()
                original.acquire()
            def __exit__(inner, *args):
                original.release()
        with patch('udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')):
            with original:
                job = self.request('POST', '/api/protected-apps/notes/start',
                                   {'async': True, 'request_id': 'changed-job'}, status=202)['job']
                self.app.protected_app_manager.remove_app('notes', expected_revision=1, request_id='remove-first')
            failed = self.terminal(job)
            self.assertEqual(failed['status'], 'FAILED')
            self.assertEqual(failed['error']['reason_code'], 'PROTECTED_APP_CHANGED')
            self.assertEqual(len(self.app.runtime_manager.started_procs), 0)
            self.app.delivery_lock = SignallingLock()
            with original, ThreadPoolExecutor(1) as pool:
                pending = pool.submit(self.request, 'POST', '/api/protected-apps/notes/start', {}, status=409)
                self.assertTrue(observed.wait(3))
                # A revisão capturada pelo handler fica obsoleta enquanto ele espera pelo lock.
                record = self.app.protected_app_manager.get_app('notes')
                self.app.protected_app_manager.reinstall_app(
                    'notes', expected_revision=record['revision'], run_id=record['run_id'],
                    artifact_digest=record['artifact_digest'], request_id='reinstall')
                original.release()
                try:
                    self.assertEqual(pending.result(5)['reason_code'], 'PROTECTED_APP_CHANGED')
                finally:
                    original.acquire()

    def test_delayed_async_worker_cannot_publish_success_after_shutdown_deadline(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from udh.delivery.preview import UdsHttpResponse
        self.install()
        entered, release, deadline = Event(), Event(), Event()
        original_shutdown = self.app.job_manager.shutdown
        def short_shutdown(**options):
            report = original_shutdown(timeout=0.01)
            deadline.set()
            return report
        def ready(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return UdsHttpResponse(200, 'OK', (), b'OK')
        with patch('udh.delivery.protected_app.uds_http_request', side_effect=ready), patch.object(
                self.app.job_manager, 'shutdown', side_effect=short_shutdown), ThreadPoolExecutor(1) as pool:
            job = self.request('POST', '/api/protected-apps/notes/start',
                               {'async': True, 'request_id': 'late-start'}, status=202)['job']
            self.assertTrue(entered.wait(3))
            stopped = pool.submit(self.app.stop)
            self.assertTrue(deadline.wait(3))
            self.assertFalse(stopped.done())
            release.set()
            stopped.result(5)
        with self.app.job_manager._cond:
            self.assertTrue(self.app.job_manager._cond.wait_for(
                lambda: self.app.job_manager.get_job(job['job_id'])['status'] == 'FAILED', timeout=5))
        terminal = self.app.job_manager.get_job(job['job_id'])
        self.assertEqual(terminal['error']['reason_code'], 'SERVER_STOPPING')
        self.assertIsNone(terminal['result'])
        self.assertTrue(all(not proc.is_running() for proc in self.app.runtime_manager.started_procs))
        self.assertEqual(self.app.protected_access._hosts, {})

    def test_delivery_schema_errors_never_echo_private_keys_or_token(self):
        self.configured()
        for value in (str(self.data), self.app.session_token):
            result = self.request('POST', '/api/protected-apps', {value: 'x'}, status=400)
            self.assertNotIn(value, json.dumps(result))
            from urllib.parse import urlencode
            result = self.request('GET', '/api/deliveries?' + urlencode({value: 'x'}), status=400)
            self.assertNotIn(value, json.dumps(result))

    def test_reconcile_corrupted_original_artifact_marks_stale(self):
        from tests.test_export_delivery import _trusted_smoke_checks
        body, _ = self.install()
        record = self.request('POST', '/api/runs/' + body['run_id'] + '/deliveries/protected',
                              {'app_id': 'notes', 'request_id': 'record-corruption'})['delivery']
        self.app.trusted_smoke_checks = _trusted_smoke_checks('v1')
        artifact, _ = self.trust.verify_artifact(body['artifact_digest'])
        source = artifact / 'app.py'
        source.chmod(0o600)
        source.write_text('alterado', encoding='utf-8')
        result = self.request('POST', '/api/deliveries/' + record['delivery_id'] + '/reconcile-staleness',
                              {'request_id': 'reconcile-corruption'})['delivery']
        self.assertEqual(result['status'], 'STALE')
        self.assertEqual(result['stale_reason_code'], 'ARTIFACT_INTEGRITY_FAILED')

    def test_shutdown_between_version_check_and_runtime_call_prevents_start(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from udh.web import routes_delivery
        from udh.delivery.preview import UdsHttpResponse
        self.install()
        entered, release = Event(), Event()
        original = routes_delivery.get_app
        def paused(manager, app_id):
            result = original(manager, app_id)
            entered.set()
            self.assertTrue(release.wait(5))
            return result
        with (patch.object(routes_delivery, 'get_app', side_effect=paused), patch(
                'udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')),
                ThreadPoolExecutor(2) as pool):
            pending = pool.submit(self.request, 'POST', '/api/protected-apps/notes/start', {}, status=503)
            self.assertTrue(entered.wait(3))
            stopping = pool.submit(self.app.stop)
            self.assertTrue(self.app.delivery_stopping.wait(3))
            release.set()
            pending.result(5)
            stopping.result(5)
        self.assertEqual(len(self.app.runtime_manager.started_procs), 0)
