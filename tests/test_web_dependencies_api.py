"""Contrato HTTP complementar de dependências e recuperação v13."""

import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests import test_offline_dependencies as offline
from tests.test_provision import WheelOrigin
from tests.test_web_discovery_and_specs_api import _MemoryHandler
from udh.core.domain import CoreError
from udh.dependencies.package_mediator import PackageMediator
from udh.web.server import GuidedWebServer


class WebDependenciesApiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = offline.OfflineDependenciesTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.migrate_to_v13()
        self.root = self.fixture.root.resolve()
        self.core, self.trust = self.fixture.core, self.fixture.trust
        self.origin = WheelOrigin()
        self.mediator = PackageMediator(self.trust, origin=self.origin)
        self.git, self.workspace, self.commit = self.fixture._make_git_project('http', {
            'requirements.txt': '', 'build_app.py': 'from pathlib import Path\nPath("run_app.py").write_text("print(1)\\n")\n',
            'run_app.py': 'print(1)\n',
        })
        ref, plan = self.fixture._setup_managed_plan()
        self.ref, self.plan = ref, plan
        self.run = self.fixture._create_managed_run(ref, plan, start=False)
        self.base = f'/api/runs/{self.run.run_id}/dependencies'
        self.app = self.server()

    def server(self, **options):
        options = {'workspace_dir': self.workspace, 'git_dir': self.git, **options}
        app = GuidedWebServer(core_service=self.core, trust_store=self.trust, port=8000, **options)
        self.addCleanup(app.stop)
        return app

    def configured(self, **options):
        self.app = self.server(enable_dependency_packages=True, package_mediator=self.mediator, **options)

    def request(self, method, path, body=None, *, status=200, token=True):
        raw = b'' if body is None else json.dumps(body).encode()
        host = f'127.0.0.1:{self.app.port}'
        auth = f'X-UDH-Token: {self.app.session_token}\r\n' if token else ''
        head = (f'{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                f'Sec-Fetch-Site: same-origin\r\n{auth}Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n')
        if self.app._httpd is not None:
            from tests.test_guided_ui import _http_req
            headers = {'Origin': 'http://' + host, 'Sec-Fetch-Site': 'same-origin'}
            if token:
                headers['X-UDH-Token'] = self.app.session_token
            actual, _, content = _http_req(self.app.port, method, path, headers=headers, body=raw)
        else:
            handler = _MemoryHandler(head.encode() + raw, ('127.0.0.1', 41234), SimpleNamespace(app=self.app))
            metadata, _, content = handler.response.partition(b'\r\n\r\n')
            actual = int(metadata.split()[1])
        result = json.loads(content)
        self.assertEqual(actual, status, result)
        import re
        from urllib.parse import urlsplit
        from tests.test_openapi_contract import OPENAPI_PATH, _load_json_strict, _assert_matches_schema
        document = _load_json_strict(OPENAPI_PATH)
        for route, item in document['paths'].items():
            if re.fullmatch(re.sub(r'\{[^}]+\}', '[^/]+', route), urlsplit(path).path) and method.lower() in item:
                response = item[method.lower()]['responses'].get(str(status))
                self.assertIsNotNone(response, f'Resposta {status} não documentada para {route}')
                if '$ref' in response:
                    response = document['components']['responses'][response['$ref'].split('/')[-1]]
                _assert_matches_schema(self, document, result, response['content']['application/json']['schema'])
                break
        return result

    def contract(self, **overrides):
        return {'expected_revision': 0, 'request_id': 'contract', 'target_commit_sha': self.commit,
                'requirements_path': 'requirements.txt', 'build_entrypoint': 'build_app.py',
                'artifact_entrypoint': 'run_app.py', 'stack_profile': 'python3-wheels-web-v1',
                'user_mode': 'beginner', 'developer_adapter': 'pi', **overrides}

    def register(self, **overrides):
        return self.request('POST', self.base + '/contract', self.contract(**overrides))['contract']

    def test_reads_opt_out_and_checks_auth_methods_queries_and_missing_run(self):
        view = self.request('GET', self.base)['dependencies']
        self.assertFalse(view['opted_in'])
        self.assertEqual(view['decisions'], [])
        self.request('GET', self.base, token=False, status=401)
        self.request('GET', self.base + '?extra=1', status=400)
        self.request('POST', self.base, {}, status=405)
        self.request('GET', '/api/runs/' + str(uuid4()) + '/dependencies', status=404)

    def test_mediator_is_explicit_and_bound_to_server_trust_store(self):
        body = {'expected_revision': 1, 'request_id': 'prepare'}
        self.assertEqual(self.request('POST', self.base + '/prepare', body, status=409)['reason_code'],
                         'DEPENDENCY_MEDIATOR_UNCONFIGURED')
        for options in ({'enable_dependency_packages': 1}, {'package_mediator': self.mediator},
                        {'enable_dependency_packages': True, 'package_mediator': object()}):
            with self.subTest(options=options), self.assertRaises(CoreError):
                self.server(**options)
        with patch('udh.dependencies.package_mediator._HTTPSOrigin') as network:
            app = self.server(enable_dependency_packages=True)
            self.assertIsInstance(app.package_mediator, PackageMediator)
            network.assert_called_once()
            network.return_value.open.assert_not_called()

    def test_contract_registration_is_immutable_and_replays(self):
        first = self.register()
        self.assertEqual(self.register(), first)
        self.assertEqual(first['build_contract']['user_mode'], 'beginner')
        self.request('POST', self.base + '/contract', self.contract(user_mode='advanced'), status=409)
        self.request('POST', self.base + '/contract', self.contract(request_id='other'), status=409)
        self.assertTrue(self.request('GET', self.base)['dependencies']['opted_in'])

    def test_contract_rejects_invalid_types_paths_unknown_fields_and_commit(self):
        for values in ({'expected_revision': True}, {'expected_revision': -1}, {'request_id': ' padded '},
                       {'requirements_path': '../escape'}, {'requirements_path': '/etc/passwd'},
                       {'build_entrypoint': 'run.sh'}, {'workspace': '/tmp/other'}, {'user_mode': []},
                       {'target_commit_sha': 'x' * 40}, {'developer_adapter': 'other'}):
            with self.subTest(values=values):
                self.request('POST', self.base + '/contract', self.contract(**values), status=400)
        self.request('POST', self.base + '/contract', self.contract(target_commit_sha='f' * 40), status=409)

    def test_beginner_cannot_approve_scripts_and_invalid_approval_is_bad_request(self):
        self.register()
        approval = {'expected_revision': 0, 'request_id': 'approve', 'name': 'alpha',
                    'version': '1.0', 'sha256': 'a' * 64, 'reason': 'Auditoria local'}
        result = self.request('POST', self.base + '/script-approvals', approval, status=403)
        self.assertEqual(result['reason_code'], 'BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN')
        for values in ({'name': 'Alpha'}, {'version': '!!'}, {'reason': ''}):
            with self.subTest(values=values):
                self.request('POST', self.base + '/script-approvals', {**approval, **values}, status=400)
        self.assertEqual(self.request('GET', self.base)['dependencies']['script_approvals'], [])

    def wait(self, job, timeout=60):
        with self.app.job_manager._cond:
            done = self.app.job_manager._cond.wait_for(
                lambda: self.app.job_manager.get_job(job['job_id'])['status'] in ('SUCCEEDED', 'FAILED', 'CANCELLED'),
                timeout=timeout)
        self.assertTrue(done, 'Job não terminou dentro do limite do teste.')
        return self.request('GET', '/api/jobs/' + job['job_id'])['job']

    def start_run(self):
        self.core.start(self.run.run_id, 0, 'start', trust_store=self.trust)

    def submit(self, action, request_id=None, **options):
        return self.request('POST', self.base + '/' + action,
                            {'expected_revision': 1, 'request_id': request_id or action, **options}, status=202)['job']

    def assert_public_operation(self, operation):
        for private in ('container_name', 'container_id', 'pid', 'boot_id', 'stdout', 'stderr'):
            self.assertNotIn(private, operation)

    def test_prepare_replay_survives_new_server_and_rejects_changed_payload_or_run(self):
        self.configured()
        self.register()
        self.start_run()
        first = self.wait(self.submit('prepare'))
        self.assertEqual(first['status'], 'SUCCEEDED', first)
        self.assertEqual(first['result']['decision']['verdict'], 'ALLOW')
        self.assertNotIn('packages', first['result']['decision'])
        self.assert_public_operation(first['result']['operation'])
        self.assertEqual(self.submit('prepare')['job_id'], first['job_id'])
        self.request('POST', self.base + '/prepare', {'expected_revision': 2, 'request_id': 'prepare'}, status=409)
        other = '/api/runs/' + str(uuid4()) + '/dependencies/prepare'
        self.assertEqual(self.request('POST', other, {'expected_revision': 1, 'request_id': 'prepare'},
                                      status=409)['reason_code'], 'STATE_CONFLICT')
        self.app.stop()
        self.configured()
        replay = self.wait(self.submit('prepare'))
        self.assertTrue(replay['result']['replayed'])
        self.assert_public_operation(replay['result']['operation'])
        self.request('POST', '/api/jobs', {'kind': 'DEPENDENCY_PREPARE', 'request_id': 'generic',
                                          'run_id': self.run.run_id}, status=400)
        view = self.request('GET', self.base)['dependencies']
        for operation in view['operations']:
            self.assert_public_operation(operation)

    def package_flow(self, mode):
        self.origin.add('alpha', '1.0', code=b'VALUE = 7\n')
        self.git, self.workspace, self.commit = self.fixture._make_git_project('packages', {
            'requirements.txt': 'alpha==1.0\n',
            'build_app.py': 'from pathlib import Path\nimport alpha\nPath("run_app.py").write_text("import alpha\\nassert alpha.VALUE == 7\\n")\n',
            'run_app.py': 'pass\n',
        })
        self.configured()
        self.app.start()
        self.register(user_mode=mode)
        self.start_run()
        if mode == 'advanced':
            approval = self.request('POST', self.base + '/script-approvals', {
                'expected_revision': 1, 'request_id': 'approval', 'name': 'alpha', 'version': '1.0',
                'sha256': 'a' * 64, 'reason': 'Decisão explícita local'})['approval']
            self.assertTrue(approval['recorded_only'])
            self.assertFalse(approval['applied'])
        prep = self.wait(self.submit('prepare'))
        self.assertEqual(prep['status'], 'SUCCEEDED', prep)
        decision = prep['result']['decision']
        self.assertEqual(decision['verdict'], 'ALLOW', prep)
        self.assertEqual(decision['expose_package_list'], mode == 'advanced')
        self.assertEqual('packages' in decision, mode == 'advanced')
        self.assertEqual(decision['applied_script_exceptions'], [])
        if mode == 'advanced':
            self.assertEqual(decision['packages'][0]['name'], 'alpha')
        build = self.wait(self.submit('build'))
        self.assertEqual(build['status'], 'SUCCEEDED', build)
        self.assertEqual(build['result']['operation']['verdict'], 'PASS', build)
        digest = build['result']['operation']['artifact_digest']
        result = self.wait(self.submit('run-artifact', artifact_digest=digest))
        self.assertEqual(result['status'], 'SUCCEEDED', result)
        self.assertEqual(result['result']['operation']['verdict'], 'PASS', result)
        for job in (prep, build, result):
            self.assert_public_operation(job['result']['operation'])
            self.assertTrue(job['result']['operation']['cleanup_verified'])
        view = self.request('GET', self.base)['dependencies']
        self.assertIsNone(view['pending_operation'])
        self.assertEqual('packages' in view['decisions'][0], mode == 'advanced')
        self.assertEqual(self.wait(self.submit('prepare'))['result'], prep['result'])

    def test_real_offline_http_package_flow_beginner(self):
        self.package_flow('beginner')

    def test_real_offline_http_package_flow_advanced(self):
        self.package_flow('advanced')

    def test_busy_cancel_after_delegation_and_shutdown_wait_for_domain(self):
        self.configured()
        self.register()
        self.start_run()
        entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.app.runtime_manager.load_manifest

        def blocked_manifest(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('Limite de coordenação do teste atingido.')
            return original(*args, **kwargs)

        with patch.object(self.app.runtime_manager, 'load_manifest', side_effect=blocked_manifest):
            first = self.submit('prepare', 'blocking')
            self.assertTrue(entered.wait(5))
            busy = self.wait(self.submit('prepare', 'concurrent'))
            self.assertEqual(busy['status'], 'FAILED')
            self.assertEqual(busy['error']['reason_code'], 'RUN_DEPENDENCY_BUSY')
            self.request('POST', '/api/jobs/' + first['job_id'] + '/cancel', {})
            stopper = threading.Thread(target=lambda: (self.app.stop(), stopped.set()))
            stopper.start()
            try:
                self.assertFalse(stopped.wait(0.1))
                self.request('POST', self.base + '/build', {'expected_revision': 1, 'request_id': 'late'}, status=503)
            finally:
                release.set()
                stopper.join(15)
            self.assertTrue(stopped.is_set())
        result = self.wait(first)
        self.assertEqual(result['status'], 'SUCCEEDED', result)
        self.assertTrue(result['cancel_requested'])
        self.assertEqual(self.app.dependency_active, 0)

    def test_missing_decision_retry_and_invalid_digest_fail_without_runtime_effect(self):
        self.configured()
        self.register()
        self.start_run()
        for action, options in (('build', {}), ('run-artifact', {'artifact_digest': 'b' * 64})):
            result = self.wait(self.submit(action, **options))
            self.assertEqual(result['error']['reason_code'], 'DEPENDENCY_DECISION_REQUIRED')
        result = self.wait(self.submit('prepare', 'retry-invalid', retry_of_attempt_id=str(uuid4())))
        self.assertEqual(result['status'], 'FAILED')
        self.assertIn(result['error']['reason_code'], ('DEPENDENCY_RETRY_INVALID', 'DEPENDENCY_RETRY_NOT_ELIGIBLE'))
        self.request('POST', self.base + '/run-artifact', {'expected_revision': 1, 'request_id': 'bad',
                                                         'artifact_digest': 'x' * 64}, status=400)
        self.assertEqual(self.request('GET', self.base)['dependencies']['operations'], [])

    def test_private_input_is_rejected_and_operation_projection_hides_runtime_identity(self):
        self.request('POST', self.base + '/contract', self.contract(request_id=self.app.session_token), status=400)
        self.configured()
        self.register(user_mode='advanced')
        self.start_run()
        self.wait(self.submit('prepare'))
        view = self.request('GET', self.base)['dependencies']
        self.assertNotIn(str(self.trust.root), json.dumps(view))
        self.assertNotIn('container_name', json.dumps(view))
        self.assertNotIn('container_id', json.dumps(view))

    def orphan(self, *, container=False):
        from udh.dependencies import dependency_workflow as workflow
        from udh.dependencies.package_store import insert, request_digest
        from udh.execution.runtime import dependency_container_name
        view = self.core.get_run_dependencies(self.run.run_id)
        attempt = str(uuid4())
        boot, pid, ticks = workflow.current_supervisor_identity()
        now = workflow._utc_now()
        ev_ref, ev_sha = self.trust.save_dependency_evidence(self.run.run_id, 'started', {
            'schema_version': 1, 'record_type': 'STARTED', 'attempt_id': attempt,
            'run_id': self.run.run_id, 'created_at': now})
        row = {'run_id': self.run.run_id, 'run_revision': 1, 'request_id': 'orphan',
               'request_sha256': request_digest('PREPARE', self.run.run_id, 1,
                   view['contract']['build_contract_sha256'], {'retry_of_attempt_id': None}),
               'attempt_id': attempt, 'prepare_ordinal': 1, 'phase': 'PREPARE', 'record_type': 'STARTED',
               'container_name': dependency_container_name('PREPARE', self.run.run_id, attempt) if container else None,
               'container_id': None, 'boot_id': boot, 'pid': pid, 'process_start_ticks': ticks,
               'commit_sha': self.commit, 'decision_id': None, 'baseline_decision_id': None,
               'artifact_digest': None, 'image_digest': 'b' * 64 if container else None, 'projection_sha256': None,
               'verdict': None, 'reason_code': None, 'reconcile_request_id': None, 'reconcile_request_sha256': None,
               'evidence_ref': ev_ref, 'evidence_sha256': ev_sha, 'created_at': now}
        with self.core.store._connection('rw') as db:
            insert(db, 'run_dependency_operations', row)
        return attempt

    def test_reconcile_preserves_live_supervisor_and_replays_verified_orphan_cleanup(self):
        from udh.dependencies import dependency_workflow as workflow
        self.configured()
        self.register()
        self.start_run()
        attempt = self.orphan()
        body = {'expected_revision': 1, 'request_id': 'reconcile', 'attempt_id': attempt,
                'reconciliation_key': 'operator-recovery'}
        live = self.request('POST', self.base + '/reconcile', body, status=409)
        self.assertEqual(live['reason_code'], 'RUN_DEPENDENCY_UNKNOWN')
        self.request('POST', self.base + '/reconcile', {**body, 'attempt_id': str(uuid4())}, status=404)
        with patch.object(workflow, 'current_supervisor_identity', return_value=(str(uuid4()), 999999, 1)):
            result = self.request('POST', self.base + '/reconcile', body)
        self.assertEqual(result['operation']['verdict'], 'ERROR')
        self.assertTrue(result['operation']['cleanup_verified'])
        self.assert_public_operation(result['operation'])
        self.assertTrue(self.request('POST', self.base + '/reconcile', body)['replayed'])
        self.request('POST', self.base + '/reconcile', {**body, 'request_id': 'already-done'}, status=409)
        self.assertIsNone(self.request('GET', self.base)['dependencies']['pending_operation'])

    def test_shutdown_waits_for_synchronous_reconcile_and_rejects_new_admission(self):
        from udh.dependencies import dependency_workflow as workflow
        self.configured()
        self.register()
        self.start_run()
        attempt = self.orphan(container=True)
        entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        results = []

        def cleanup(**options):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('Limite de coordenação do teste atingido.')
            return {'status': 'REMOVED', 'observed_container_id': None}

        def reconcile():
            try:
                results.append(self.request('POST', self.base + '/reconcile', {
                    'expected_revision': 1, 'request_id': 'sync-rec', 'attempt_id': attempt,
                    'reconciliation_key': 'confirmed'}))
            except Exception as error:
                results.append(error)

        with patch.object(workflow, 'current_supervisor_identity', return_value=(str(uuid4()), 999999, 1)), \
             patch.object(self.app.runtime_manager, 'reconcile_dependency_container', side_effect=cleanup):
            worker = threading.Thread(target=reconcile)
            worker.start()
            self.assertTrue(entered.wait(5))
            stopper = threading.Thread(target=lambda: (self.app.stop(), stopped.set()))
            stopper.start()
            try:
                self.assertFalse(stopped.wait(0.1))
                self.request('GET', self.base, status=503)
            finally:
                release.set()
                worker.join(10)
                stopper.join(10)
            self.assertTrue(stopped.is_set())
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0], dict, results)
        self.assertEqual(results[0]['operation']['reason_code'], 'DEPENDENCY_OPERATION_RECONCILED')

    def test_cancel_queued_job_and_queue_limit_do_not_start_dependency_operations(self):
        from udh.web.jobs import JobCancelledError
        self.configured(job_max_workers=1, job_max_queued=1)
        self.register()
        self.start_run()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def occupy(cancel):
            entered.set()
            release.wait(5)
            if cancel.is_set():
                raise JobCancelledError()
            return {}

        self.app.job_manager.submit(kind='VERIFY_RUN', request_id='occupy', run_id=self.run.run_id,
                                    fingerprint_payload={}, task_fn=occupy)
        self.assertTrue(entered.wait(5))
        queued = self.submit('prepare')
        self.request('POST', self.base + '/build', {'expected_revision': 1, 'request_id': 'overflow'}, status=503)
        self.request('POST', '/api/jobs/' + queued['job_id'] + '/cancel', {})
        self.assertEqual(self.wait(queued)['status'], 'CANCELLED')
        release.set()
        self.assertEqual(self.request('GET', self.base)['dependencies']['operations'], [])

    def test_response_redaction_is_applied_before_job_result_retention(self):
        self.configured()
        self.register()
        self.start_run()
        self.app.planning_private_text += ('FAST',)
        result = self.wait(self.submit('prepare'))
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error']['reason_code'], 'DEPENDENCY_RESPONSE_REDACTED')
        self.assertIsNone(result['result'])
        self.assertNotIn('FAST', json.dumps(result))
        self.request('GET', self.base, status=409)

    def test_schema_context_and_foreign_mediator_fail_closed(self):
        from udh.core.service import CoreService
        from udh.core.store import SQLiteStore
        from udh.core.trust_store import TrustStore
        with self.assertRaises(CoreError):
            self.server(enable_dependency_packages=True,
                        package_mediator=PackageMediator(TrustStore(self.root / 'foreign')))
        self.app = self.server(workspace_dir=None, git_dir=None)
        self.assertEqual(self.request('POST', self.base + '/contract', self.contract(), status=409)['reason_code'],
                         'WORKSPACE_UNCONFIGURED')
        self.app = self.server()
        self.git.rename(self.root / 'original.git')
        self.git.symlink_to(self.root / 'original.git', target_is_directory=True)
        self.request('POST', self.base + '/contract', self.contract(), status=409)
        old = CoreService(SQLiteStore(self.root / 'legacy.db'))
        old.initialize(schema_version=4)
        self.core = old
        self.app = self.server(workspace_dir=None, git_dir=None)
        self.assertEqual(self.request('GET', self.base, status=409)['reason_code'], 'DEPENDENCY_SCHEMA_V13_REQUIRED')
        self.assertEqual(old.store.deep_check()['schema_version'], 4)

    def test_policy_denial_and_build_failure_remain_domain_results(self):
        self.git, self.workspace, self.commit = self.fixture._make_git_project('failed-build', {
            'requirements.txt': '', 'build_app.py': 'raise SystemExit(2)\n', 'run_app.py': 'pass\n'})
        self.configured()
        self.register()
        self.start_run()
        self.wait(self.submit('prepare'))
        build = self.wait(self.submit('build'))
        self.assertEqual(build['status'], 'SUCCEEDED')
        self.assertIn(build['result']['operation']['verdict'], ('FAIL', 'ERROR'))
        result = self.wait(self.submit('run-artifact', artifact_digest='a' * 64))
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error']['reason_code'], 'DEPENDENCY_BUILD_PASS_REQUIRED')

    def test_unsupported_package_is_denied_with_explanation_and_no_package_list(self):
        self.git, self.workspace, self.commit = self.fixture._make_git_project('denied', {
            'requirements.txt': 'missingpkg==1.0\n', 'build_app.py': 'pass\n', 'run_app.py': 'pass\n'})
        self.configured()
        self.register()
        self.start_run()
        result = self.wait(self.submit('prepare'))
        self.assertEqual(result['status'], 'SUCCEEDED', result)
        self.assertEqual(result['result']['decision']['verdict'], 'DENY')
        self.assertNotIn('packages', result['result']['decision'])
        self.assertFalse(result['result']['decision']['explanation']['allows_bypass'])

    def test_distinct_runs_can_enter_domain_in_parallel_within_worker_limit(self):
        self.configured()
        self.register()
        self.start_run()
        other = self.fixture._create_managed_run(self.ref, self.plan, 'T2', req_id='other-run', start=False)
        other_base = f'/api/runs/{other.run_id}/dependencies'
        self.request('POST', other_base + '/contract', self.contract(request_id='other-contract'))
        self.core.start(other.run_id, 0, 'other-start', trust_store=self.trust)
        entered, release = threading.Event(), threading.Event()
        condition = threading.Condition()
        arrivals = []
        self.addCleanup(release.set)
        original = self.app.runtime_manager.load_manifest

        def barrier(*args, **kwargs):
            with condition:
                arrivals.append(threading.get_ident())
                if len(set(arrivals)) == 2:
                    entered.set()
            if not release.wait(10):
                raise RuntimeError('Limite de coordenação do teste atingido.')
            return original(*args, **kwargs)

        with patch.object(self.app.runtime_manager, 'load_manifest', side_effect=barrier):
            first = self.submit('prepare', 'first-run')
            second = self.request('POST', other_base + '/prepare', {
                'expected_revision': 1, 'request_id': 'second-run'}, status=202)['job']
            try:
                self.assertTrue(entered.wait(5), 'Os dois runs devem atingir o runtime em paralelo.')
            finally:
                release.set()
            for job in (first, second):
                self.assertEqual(self.wait(job)['status'], 'SUCCEEDED')

    def test_changed_generation_is_rejected_before_runtime(self):
        self.configured()
        self.register()
        self.start_run()
        self.fixture._setup_managed_plan(offline._two_independent_tickets_spec(version='2', digest='c'),
                                         expected=(self.ref, 1), revision=2)
        with patch.object(self.app.runtime_manager, 'load_manifest') as runtime:
            result = self.wait(self.submit('prepare'))
            self.assertEqual(result['status'], 'FAILED')
            runtime.assert_not_called()
        self.assertEqual(self.request('GET', self.base)['dependencies']['operations'], [])

    def test_retry_requires_explicit_reference_and_cooldown_then_succeeds_offline(self):
        from datetime import datetime, timedelta, timezone
        from udh.dependencies import dependency_workflow as workflow
        self.origin.add('alpha', '1.0')
        catalog = 'https://pypi.org/simple/alpha/'
        response = self.origin.responses[catalog]
        self.origin.responses[catalog] = (503, {}, b'indisponibilidade simulada')
        self.git, self.workspace, self.commit = self.fixture._make_git_project('retry', {
            'requirements.txt': 'alpha==1.0\n', 'build_app.py': 'pass\n', 'run_app.py': 'pass\n'})
        self.configured()
        self.register()
        self.start_run()
        first = self.wait(self.submit('prepare'))
        self.assertEqual(first['status'], 'SUCCEEDED', first)
        operation = first['result']['operation']
        self.assertEqual(operation['verdict'], 'ERROR')
        self.assertEqual(operation['reason_code'], 'RUNTIME_INFRA_ERROR')
        attempt = operation['attempt_id']
        missing = self.wait(self.submit('prepare', 'missing-reference'))
        self.assertEqual(missing['error']['reason_code'], 'DEPENDENCY_RETRY_REQUIRED')
        early = self.wait(self.submit('prepare', 'too-early', retry_of_attempt_id=attempt))
        self.assertEqual(early['error']['reason_code'], 'DEPENDENCY_RETRY_COOLDOWN')
        self.origin.responses[catalog] = response
        future = (datetime.now(timezone.utc) + timedelta(seconds=70)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        with patch.object(workflow, '_utc_now', return_value=future):
            retry = self.wait(self.submit('prepare', 'explicit-retry', retry_of_attempt_id=attempt))
        self.assertEqual(retry['status'], 'SUCCEEDED', retry)
        self.assertEqual(retry['result']['operation']['prepare_ordinal'], 2)
        self.assertEqual(retry['result']['decision']['verdict'], 'ALLOW')

    def test_artifact_runtime_error_is_recorded_without_exposing_runtime_text(self):
        from udh.execution.runtime import RuntimeIsolationError
        self.configured()
        self.register()
        self.start_run()
        self.wait(self.submit('prepare'))
        build = self.wait(self.submit('build'))
        self.assertEqual(build['result']['operation']['verdict'], 'PASS')
        with patch.object(self.app.runtime_manager, 'run_dependency_artifact',
                          side_effect=RuntimeIsolationError('falha privada ' + str(self.trust.root))):
            result = self.wait(self.submit('run-artifact', artifact_digest=build['result']['operation']['artifact_digest']))
        self.assertEqual(result['status'], 'SUCCEEDED')
        self.assertEqual(result['result']['operation']['verdict'], 'ERROR')
        self.assertEqual(result['result']['operation']['reason_code'], 'DEPENDENCY_OPERATION_FAILED')
        self.assertNotIn(str(self.trust.root), json.dumps(result))
        self.assert_public_operation(result['result']['operation'])
