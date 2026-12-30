"""Cobre a descoberta e a validação OpenSpec pela entrada HTTP, sem rede externa."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_discovery_flow import DRAFT, GAP, SKILL, mock_pi
from tests.test_openapi_contract import OPENAPI_PATH, _assert_matches_schema, _load_json_strict
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.discovery.discovery_flow import DiscoveryConfig
from udh.discovery.spec_handoff import _CLIError, snapshot_digest
from udh.execution.providers import ProviderVaultError
from udh.web.server import GuidedWebServer, _GuidedRequestHandler

SESSIONS = '/api/discovery/sessions'
TERMINAL = {'FAILED', 'SUCCEEDED', 'CANCELLED'}


class _MemoryHandler(_GuidedRequestHandler):
    def setup(self):
        self.rfile = BytesIO(self.request)
        self.wfile = BytesIO()

    def finish(self):
        self.response = self.wfile.getvalue()
        self.rfile.close()
        self.wfile.close()


class WebDiscoveryAndSpecsApiTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.trust = TrustStore(self.root / 'trust')
        self.core = CoreService(SQLiteStore(self.root / 'state.db'))
        self.core.initialize(schema_version=13)
        self.cli = self.root / 'tools' / 'openspec'
        self.config = DiscoveryConfig(SKILL, 11434, 'test-model', self.trust, self.cli, self.cli.parent)
        self.app = self.make_server(openspec_cli_path=self.cli, discovery_config=self.config)
        self.contract = _load_json_strict(OPENAPI_PATH)

    def make_server(self, **kwargs):
        app = GuidedWebServer(core_service=self.core, trust_store=self.trust, port=8000, **kwargs)
        self.addCleanup(app.stop)
        return app

    def send(self, method, route, body=None, *, token=True, app=None):
        app = self.app if app is None else app
        host = f'127.0.0.1:{app.port}'
        raw = b'' if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        auth = f'X-UDH-Token: {app.session_token}\r\n' if token else ''
        headers = (f'{method} {route} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                   f'Sec-Fetch-Site: same-origin\r\n{auth}Content-Length: {len(raw)}\r\n'
                   'Connection: close\r\n\r\n')
        handler = _MemoryHandler(headers.encode() + raw, ('127.0.0.1', 41234), SimpleNamespace(app=app))
        metadata, _, payload = handler.response.partition(b'\r\n\r\n')
        return int(metadata.split()[1]), json.loads(payload)

    def request(self, method, path, body=None, *, status=200, schema=None, **kwargs):
        actual, result = self.send(method, path, body, **kwargs)
        self.assertEqual(actual, status, result)
        if schema is not None:
            _assert_matches_schema(self, self.contract, result, self.contract['components']['schemas'][schema])
        return result

    def create(self):
        return self.request('POST', SESSIONS, {'change_id': 'sample', 'idea': 'Restaurar tela.'},
                            status=201, schema='DiscoverySessionResponse')['session']

    def job(self, route, body):
        return self.request('POST', route, body, status=202, schema='JobResponse')['job']

    def terminal(self, job, *, app=None, timeout=3):
        app = self.app if app is None else app
        with app.job_manager._cond:
            done = app.job_manager._cond.wait_for(
                lambda: app.job_manager.get_job(job['job_id'])['status'] in TERMINAL, timeout=timeout)
        self.assertTrue(done, job)
        return self.request('GET', '/api/jobs/' + job['job_id'], schema='JobResponse', app=app)['job']

    @staticmethod
    def validation_body(request_id='diagnose'):
        artifacts = {**DRAFT, 'specs': DRAFT['specs'].copy()}
        encoded = {'proposal': artifacts['proposal'].encode(), 'tasks': artifacts['tasks'].encode(),
                   'specs': {key: value.encode() for key, value in artifacts['specs'].items()}}
        return {'request_id': request_id, 'change_id': 'sample', 'revision': 'r4',
                'expected_snapshot_sha256': snapshot_digest('sample', encoded), 'artifacts': artifacts}

    @staticmethod
    def cli_success(command, **_kwargs):
        if command[1] == '--version':
            return 0, b'2.1.1'
        if command[-1] == '--help':
            return 0, b'  --strict\n'
        return 0, b'{"items":[{"type":"change","id":"sample","valid":true}]}'

    def test_missing_session_in_worker_and_replay_precedence_across_routes(self):
        session_id = str(uuid4())
        path = f'{SESSIONS}/{session_id}/discover'
        body = {'request_id': 'missing', 'expected_revision': 0}
        initial = self.job(path, body)
        terminal = self.terminal(initial)
        self.assertEqual(terminal['error']['reason_code'], 'DISCOVERY_SESSION_NOT_FOUND')
        replay = self.request('POST', '/api/jobs',
                              {'kind': 'DISCOVERY_ROUND', 'request_id': 'missing',
                               'payload': {'session_id': session_id, 'expected_revision': 0}}, status=202)
        self.assertEqual(replay['job']['job_id'], initial['job_id'])
        conflict = self.request('POST', f'{SESSIONS}/{uuid4()}/discover', body, status=409)
        self.assertEqual(conflict['reason_code'], 'STATE_CONFLICT')
        self.request('GET', f'{SESSIONS}/{session_id}', status=404)

    def test_invalid_draft_exposes_sanitized_job_code(self):
        cases = [
            ('PI_INCOMPLETE', None), ('JSON_MISSING', ''), ('JSON_INVALID', 'privado'),
            ('JSON_FENCED', '```json\n{}\n```'), ('JSON_SHAPE', '[]'),
            ('ARTIFACT_FIELDS', json.dumps(dict(DRAFT, extra='privado'))),
            ('ARTIFACT_TYPE', json.dumps(dict(DRAFT, tasks='\ud800'))),
            ('SPEC_COUNT', json.dumps(dict(DRAFT, specs={}))),
            ('SPEC_SLUG', json.dumps(dict(DRAFT, specs={'X': 'privado'}))),
            ('ARTIFACT_SIZE', json.dumps(dict(DRAFT, tasks='x' * 65537))),
            ('SNAPSHOT_SIZE', json.dumps(dict(DRAFT, specs={f'x-{i}': 'x' * 65536 for i in range(4)}))),
            ('DELTA_FORBIDDEN', json.dumps(dict(DRAFT, specs={'x': '## MODIFIED Requirements'}))),
        ]
        for suffix, text in cases:
            with self.subTest(suffix=suffix):
                session = self.request('POST', SESSIONS, {'change_id': 'case-' + suffix.lower().replace('_', '-'),
                                                         'idea': 'Restaurar tela.'}, status=201)['session']
                base = f"{SESSIONS}/{session['session_id']}"
                with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(side_effect=[
                        SimpleNamespace(ok=True, assistant_text='{"gaps":[]}'),
                        SimpleNamespace(ok=text is not None, assistant_text=text)]):
                    round_job = self.terminal(self.job(base + '/discover', {
                        'expected_revision': 0, 'request_id': 'r-' + suffix}))
                    revision = round_job['result']['session']['revision']
                    job = self.terminal(self.job(base + '/draft', {
                        'expected_revision': revision, 'request_id': 'd-' + suffix}))
                code = 'DISCOVERY_' + suffix
                self.assertEqual(job['error']['reason_code'], code)
                self.assertNotIn('privado', json.dumps(job))
                path = self.trust.audit_path_for(f"discovery-{session['session_id']}-{revision + 1}")
                audit = path.read_text()
                self.assertNotIn('privado', audit)
                self.assertEqual(json.loads(audit.splitlines()[-1])['reason_code'], code)
                current = self.request('GET', base, schema='DiscoverySessionResponse')['session']
                self.assertEqual(current['draft_retry_allowed'], text is not None)

    def pending_draft(self):
        session = self.create()
        base = f"{SESSIONS}/{session['session_id']}"
        self.request('GET', SESSIONS + '?status=DISCOVERY&limit=1', schema='DiscoverySessionListResponse')
        replies = [SimpleNamespace(ok=True, assistant_text=json.dumps(doc)) for doc in
                   ({'gaps': [GAP]}, DRAFT)]
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(side_effect=replies):
            result = self.terminal(self.job(base + '/discover', {'expected_revision': 0, 'request_id': 'round'}))
            session = result['result']['session']
            answer = 'Restaurar a última tela.'
            session = self.request('POST', base + '/answers', {
                'expected_revision': session['revision'], 'gap_id': GAP['id'], 'answer': answer})['session']
            session = self.request('POST', base + '/confirm', {
                'expected_revision': session['revision'], 'gap_id': GAP['id'],
                'answer_sha256': sha256(answer.encode()).hexdigest()})['session']
            result = self.terminal(self.job(base + '/draft', {
                'expected_revision': session['revision'], 'request_id': 'draft'}))
            session = result['result']['session']
        self.assertEqual(session['status'], 'DRAFT')
        return base, session

    def test_http_discovery_cycle_requires_explicit_approval_after_diagnostic(self):
        base, session = self.pending_draft()
        self.request('GET', base, schema='DiscoverySessionResponse')
        with patch('udh.discovery.spec_handoff._invoke', side_effect=self.cli_success):
            validated = self.terminal(self.job('/api/specs/validate', self.validation_body()))
            self.assertTrue(validated['result']['valid'], validated)
            self.assertEqual(self.request('GET', base)['session'], session)
            denied = self.terminal(self.job(base + '/handoff', {
                'expected_revision': session['revision'], 'request_id': 'denied'}))
            self.assertEqual(denied['error']['reason_code'], 'STATE_CONFLICT')
            approved = self.request('POST', base + '/approve', {'expected_revision': session['revision'],
                                    'snapshot_sha256': session['snapshot_sha256'],
                                    'approval_ref': 'revisão humana'})['session']
            ready = self.terminal(self.job(base + '/handoff', {
                'expected_revision': approved['revision'], 'request_id': 'accepted'}))
        self.assertEqual(ready['result']['session']['status'], 'SPEC_READY')
        _assert_matches_schema(self, self.contract, ready['result'], self.contract['components']['schemas'][
            'DiscoverySessionResponse'])
        self.assertTrue(self.request('GET', '/api/events?since_seq=0')['events'])

    def test_diagnostic_is_bounded_and_idempotent_and_reports_negative_results(self):
        self.app.job_manager.max_workers = 1
        self.app.job_manager.max_queued = 1
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def slow(command, **kwargs):
            if command[1] == '--version':
                entered.set()
                self.assertTrue(release.wait(3))
            return self.cli_success(command, **kwargs)

        body = self.validation_body()
        with patch('udh.discovery.spec_handoff._invoke', side_effect=slow):
            job = self.job('/api/specs/validate', body)
            self.assertTrue(entered.wait(3))
            replay = self.request('POST', '/api/specs/validate', body, status=202)
            self.assertEqual(replay['job']['job_id'], job['job_id'])
            self.request('POST', '/api/specs/validate', {**body, 'revision': 'r5'}, status=409)
            queued = self.request('POST', '/api/specs/validate', self.validation_body('queued'), status=202)['job']
            self.request('POST', '/api/specs/validate', self.validation_body('queue-full'), status=503)
            self.request('POST', '/api/jobs/' + queued['job_id'] + '/cancel')
            release.set()
            self.assertTrue(self.terminal(job)['result']['valid'])
        with patch('udh.discovery.spec_handoff._invoke') as invoke:
            result = self.terminal(self.job('/api/specs/validate', {
                **self.validation_body('mismatch'), 'expected_snapshot_sha256': '0' * 64}))
            invoke.assert_not_called()
        self.assertEqual(result['result']['code'], 'SNAPSHOT_DIGEST_MISMATCH')
        for code in ('CLI_MISSING', 'CLI_TIMEOUT'):
            with self.subTest(code=code), patch('udh.discovery.spec_handoff._invoke', side_effect=_CLIError(code)):
                result = self.terminal(self.job('/api/specs/validate', self.validation_body(code)))
                self.assertFalse(result['result']['valid'])
                self.assertEqual(result['result']['code'], code)
        self.request('POST', '/api/jobs', {'kind': 'SPEC_VALIDATE', 'request_id': 'generic'}, status=400)

    def test_utf8_parsing_and_body_limits_fail_before_mutation(self):
        session = self.create()
        base = f"{SESSIONS}/{session['session_id']}"
        for route, body, code in (
            (SESSIONS, {'change_id': 'sample', 'idea': '\ud800'}, 'CORE_CONTRACT_ERROR'),
            (SESSIONS, {'\ud800': 'value'}, 'CORE_CONTRACT_ERROR'),
            (SESSIONS, br'{"\ud800":1,"\ud800":2}', 'INVALID_JSON'),
            ('/api/specs/validate', br'{"artifacts":{"\ud800":1,"\ud800":2}}', 'INVALID_JSON'),
            ('/api/specs/validate', {**self.validation_body(), 'artifacts': {'specs': {'\ud800': ''}}},
             'SPEC_SNAPSHOT_INVALID'),
            ('/api/jobs', {'kind': 'DISCOVERY_ROUND', 'request_id': '\ud800'}, 'CORE_CONTRACT_ERROR'),
            ('/api/jobs', {'kind': 'DISCOVERY_ROUND', 'payload': {'\ud800': 1}}, 'CORE_CONTRACT_ERROR'),
            (base + '/approve', {'expected_revision': 0, 'snapshot_sha256': '0' * 64, 'approval_ref': '\ud800'},
             'CORE_CONTRACT_ERROR'),
            (SESSIONS, b'{"extra":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}', 'INVALID_JSON'),
        ):
            with self.subTest(route=route, code=code, case=repr(body)[:60]):
                self.assertEqual(self.request('POST', route, body, status=400)['reason_code'], code)
        for route in (SESSIONS, '/api/specs/validate', *(base + '/' + action for action in
                     ('discover', 'draft', 'handoff', 'answers', 'confirm', 'approve'))):
            self.assertEqual(self.request('POST', route, b' ' * (256 * 1024 + 1), status=413)['reason_code'],
                             'PAYLOAD_TOO_LARGE')
        self.assertEqual(self.request('GET', base)['session'], session)
        self.assertFalse(self.request('GET', '/api/jobs')['jobs'])
        self.request('GET', SESSIONS, status=401, token=False)

    def test_unconfigured_and_protected_paths(self):
        app = self.make_server()
        self.assertEqual(self.request('GET', SESSIONS, app=app, status=409)['reason_code'], 'DISCOVERY_UNCONFIGURED')
        self.assertEqual(self.request('POST', '/api/specs/validate', self.validation_body(), app=app, status=409)[
            'reason_code'], 'OPENSPEC_CLI_UNCONFIGURED')
        self.cli.parent.mkdir()
        target = self.cli.parent / 'script'
        target.touch()
        self.cli.symlink_to(target.name)
        configured = self.make_server(openspec_cli_path=self.cli)
        self.assertEqual(configured.openspec_cli_path, target)
        self.assertEqual(configured.openspec_node_dir, self.cli.parent)
        self.cli.unlink()
        self.cli.symlink_to(self.root / 'elsewhere')
        self.assertTrue(configured.openspec_guard())
        self.assertEqual(configured.openspec_cli_path, target)
        target.unlink()
        target.symlink_to(self.root / 'elsewhere')
        self.assertFalse(configured.openspec_guard())
        self.trust.root.mkdir(exist_ok=True)
        protected = self.trust.root / 'link'
        protected.symlink_to(self.cli.parent / 'plain')
        with self.assertRaises(CoreError):
            self.make_server(openspec_cli_path=protected, openspec_node_dir=self.cli.parent)
        alias = self.root / 'alias'
        alias.symlink_to(self.cli.parent, target_is_directory=True)
        with self.assertRaises(CoreError):
            self.make_server(openspec_cli_path=alias / 'openspec')
        with self.assertRaises(CoreError):
            self.make_server(openspec_cli_path=self.cli, openspec_node_dir=alias)

    def test_guard_checks_paths_between_subprocesses_for_both_kinds(self):
        base, session = self.pending_draft()
        approved = self.request('POST', base + '/approve', {'expected_revision': session['revision'],
                                'snapshot_sha256': session['snapshot_sha256'],
                                'approval_ref': 'revisão humana'})['session']
        self.cli.parent.mkdir()

        def switch_during_version(command, **kwargs):
            self.assertEqual(command[1], '--version')
            self.cli.unlink()
            self.cli.symlink_to(self.root / 'substituto')
            return self.cli_success(command, **kwargs)

        for route, body in (
            ('/api/specs/validate', self.validation_body()),
            (base + '/handoff', {'expected_revision': approved['revision'], 'request_id': 'changed-cli'}),
        ):
            with self.subTest(route=route):
                self.cli.touch()
                with patch('udh.discovery.spec_handoff._invoke', side_effect=switch_during_version) as invoke:
                    job = self.terminal(self.job(route, body))
                self.assertEqual(invoke.call_count, 1)
                if route.endswith('/handoff'):
                    self.assertEqual(job['status'], 'FAILED')
                    self.assertEqual(job['error']['reason_code'], 'DISCOVERY_FLOW_ERROR')
                    self.assertEqual(self.request('GET', base)['session'], approved)
                else:
                    self.assertEqual(job['result']['code'], 'CLI_INCOMPATIBLE')
                self.cli.unlink()

    def test_known_private_values_are_not_echoed(self):
        base = f"{SESSIONS}/{self.create()['session_id']}"
        for private in (self.app.session_token, str(self.trust.root), str(self.cli)):
            result = self.request('POST', base + '/discover', {
                'expected_revision': 0, 'request_id': private}, status=400)
            self.assertNotIn(private, json.dumps(result))
        self.assertFalse(self.request('GET', '/api/jobs')['jobs'])

        result = self.request('POST', '/api/jobs', {'kind': 'DISCOVERY_ROUND', str(self.trust.root): True},
                              status=400)
        self.assertNotIn(str(self.trust.root), json.dumps(result))

    def test_legacy_doctor_job_accepts_opaque_request_id_containing_node_path(self):
        request_id = f'legacy:{self.cli.parent}:conformance'
        with patch.object(self.core, 'doctor', return_value={'checks': []}):
            job = self.job('/api/jobs', {'kind': 'DOCTOR_CONFORMANCE', 'request_id': request_id})
            self.terminal(job)
        self.assertEqual(job['request_id'], request_id)

    def test_legacy_handoff_id_is_representable_and_http_input_remains_strict(self):
        base, session = self.pending_draft()
        approved = self.request('POST', base + '/approve', {'expected_revision': session['revision'],
                                'snapshot_sha256': session['snapshot_sha256'],
                                'approval_ref': 'revisão humana'})['session']
        legacy_id = 'linha um\r\nlinha dois\x00'
        self.request('POST', base + '/handoff', {
            'expected_revision': approved['revision'], 'request_id': legacy_id}, status=400)
        with patch('udh.discovery.spec_handoff._invoke', side_effect=self.cli_success):
            self.core.discovery_flow(self.config).handoff(session['session_id'], approved['revision'], legacy_id)
        persisted = self.request('GET', base, schema='DiscoverySessionResponse')['session']
        self.assertEqual(persisted['handoff']['request_id'], legacy_id)

    def test_agent_output_with_private_path_is_rejected_before_session_update(self):
        session = self.create()
        base = f"{SESSIONS}/{session['session_id']}"
        proposal = {'gaps': [{**GAP, 'question': str(self.trust.root)}]}
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(return_value=SimpleNamespace(
                    ok=True, assistant_text=json.dumps(proposal))):
            result = self.terminal(self.job(base + '/discover', {'request_id': 'private', 'expected_revision': 0}))
        self.assertEqual(result['status'], 'FAILED')
        self.assertNotIn(str(self.trust.root), json.dumps(result))
        stored = self.app.discovery_flow.show(session['session_id'])
        self.assertEqual(stored['discovery_attempts'], 1)
        self.assertEqual(stored['rounds'], 0)
        self.assertEqual(stored['open_gaps'], [])

    def test_invalid_agent_proposal_has_its_own_job_reason(self):
        session = self.create()
        path = f"{SESSIONS}/{session['session_id']}/discover"
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(return_value=SimpleNamespace(
                    ok=True, assistant_text='{"gaps":[{"id":"incompleta"}]}')):
            result = self.terminal(self.job(path, {'request_id': 'invalid-proposal', 'expected_revision': 0}))
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error']['reason_code'], 'DISCOVERY_PROPOSAL_INVALID')

    def test_gateway_rate_limit_becomes_a_sanitized_failed_job(self):
        session = self.create()
        base = f"{SESSIONS}/{session['session_id']}"

        def interrupted(*, gateway, **_kwargs):
            path = gateway.config.audit_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"verdict":"provider_http_429","retry_after_seconds":120}\n', encoding='utf-8')
            return SimpleNamespace(ok=False, reason_code='AGENT_STREAM_INTERRUPTED')

        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(side_effect=interrupted):
            result = self.terminal(self.job(base + '/discover', {'request_id': 'rate-limit', 'expected_revision': 0}))
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error']['reason_code'], 'PROVIDER_RATE_LIMITED')
        self.assertIn('120s', result['error']['error'])
        self.assertNotIn(str(self.trust.root), json.dumps(result))
        self.assertEqual(self.request('GET', base)['session']['rounds'], 0)

    def test_vault_errors_keep_reason_but_hide_internal_message(self):
        def failed_vault():
            raise ProviderVaultError(f'Caminho protegido: {self.trust.root}', reason_code='PROVIDER_VAULT_UNSAFE')

        config = DiscoveryConfig.for_opencode_zen_free(
            skill_path=SKILL, model='demo-free', trust_store=self.trust, cli_path=self.cli,
            node_dir=self.cli.parent, secret_resolver=failed_vault)
        app = self.make_server(discovery_config=config)
        session = self.request('POST', SESSIONS, {'change_id': 'sample', 'idea': 'Uma ideia.'},
                               app=app, status=201)['session']
        job = self.request('POST', f"{SESSIONS}/{session['session_id']}/discover", {
            'expected_revision': 0, 'request_id': 'vault-test'}, app=app, status=202)['job']
        result = self.terminal(job, app=app)
        self.assertEqual(result['error']['reason_code'], 'PROVIDER_VAULT_UNSAFE')
        self.assertNotIn(str(self.trust.root), json.dumps(result))

    @unittest.skipUnless(os.environ.get('UDH_TEST_OPENSPEC'), 'CLI OpenSpec real não configurada')
    def test_real_openspec_diagnostic_worker(self):
        cli = Path(os.environ['UDH_TEST_OPENSPEC'])
        app = self.make_server(openspec_cli_path=cli)
        job = self.request('POST', '/api/specs/validate', self.validation_body(), app=app, status=202)['job']
        result = self.terminal(job, app=app, timeout=50)
        self.assertEqual(result['result']['code'], 'VALIDATED', result)
        base, session = self.pending_draft()
        handoff_config = DiscoveryConfig(SKILL, 11434, 'test-model', self.trust, cli, cli.parent)
        handoff_app = self.make_server(discovery_config=handoff_config)
        session = self.request('POST', base + '/approve', {'expected_revision': session['revision'],
                               'snapshot_sha256': session['snapshot_sha256'], 'approval_ref': 'revisão humana'},
                               app=handoff_app)['session']
        job = self.request('POST', base + '/handoff', {'expected_revision': session['revision'],
                           'request_id': 'real-handoff'}, app=handoff_app, status=202)['job']
        result = self.terminal(job, app=handoff_app, timeout=50)
        self.assertEqual(result['result']['session']['status'], 'SPEC_READY', result)

    def test_cli_and_http_discovery_openrouter_free_wiring_and_fail_closed(self):
        import argparse
        from dataclasses import replace
        from tests.test_discovery_flow import _UDSConnection
        from tests.test_runtime_and_gateway import _FakeHTTPResponse, _FakeHTTPSConnection
        from udh.execution.providers import ProviderCredentialStore
        from udh.web.routes_discovery import add_discovery_flags, build_cli_discovery_config

        def parse_cli(*argv):
            p = argparse.ArgumentParser()
            add_discovery_flags(p)
            return p.parse_args(list(argv))

        vault = ProviderCredentialStore(self.root / 'vault-or')
        # --discovery-port proibido para openrouter_free
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                          '--discovery-model', 'acme/coder:free', '--discovery-port', '11434'),
                self.trust, vault,
            )
        # Modelo sem :free recusado
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                          '--discovery-model', 'acme/paid-model'),
                self.trust, vault,
            )
        # Sem --discovery-model e sem default_model no cofre falha fechado
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free'),
                self.trust, vault,
            )
        # Sem cofre configurado falha fechado
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                          '--discovery-model', 'acme/coder:free'),
                self.trust, None,
            )

        # Config CLI válida sem credencial ainda salva: resolve dinamicamente via cofre B1.5 e falha fechado na execução
        opts = build_cli_discovery_config(
            parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                      '--discovery-model', 'acme/coder:free', '--discovery-skill', str(SKILL)),
            self.trust, vault,
        )
        cfg = opts['discovery_config']
        self.assertEqual(cfg.backend, 'openrouter_free')
        self.assertIsNone(cfg.port)
        self.assertEqual(cfg.model, 'acme/coder:free')
        self.assertEqual(cfg.timeout_seconds, 60)
        self.assertIsNone(cfg.secret_resolver())

        catalog = json.dumps({
            'data': [{'id': 'acme/coder:free', 'pricing': {'prompt': '0', 'completion': '0'}}],
        }).encode('utf-8')
        sse_body = (
            'data: {"choices":[{"index":0,"delta":{"content":"{\\"gaps\\":[]}"},"finish_reason":null}]}\n\n'
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"cost":0}}\n\n'
            'data: [DONE]\n\n'
        ).encode('utf-8')
        responses = []
        app = self.make_server(
            openspec_cli_path=self.cli,
            provider_store=vault,
            discovery_config=replace(cfg, connection_factory=lambda: _FakeHTTPSConnection([responses.pop(0)])),
        )
        session = self.request('POST', SESSIONS, {'change_id': 'or-http', 'idea': 'App mínimo.'},
                               app=app, status=201)['session']
        base = f"{SESSIONS}/{session['session_id']}"

        # Sem credencial no cofre -> job falha fechado antes de abrir PiAdapter
        with patch('udh.discovery.discovery_flow.PiAdapter.run') as pi_mock:
            failed = self.terminal(
                self.request('POST', base + '/discover', {'expected_revision': 0, 'request_id': 'no-secret'},
                             app=app, status=202)['job'],
                app=app,
            )
            pi_mock.assert_not_called()
        self.assertEqual(failed['status'], 'FAILED')
        self.assertEqual(failed['error']['reason_code'], 'DISCOVERY_FLOW_ERROR')

        # Após salvar credencial no cofre B1.5, a mesma configuração passa a resolver o segredo dinamicamente
        secret = 'SK_OR_HTTP_VAULT_SECRET_987654321'
        vault.configure_provider('openrouter_free', {'api_key': secret, 'default_model': 'acme/default:free'})
        self.assertEqual(cfg.secret_resolver(), secret)

        # Fallback de default_model do cofre quando --discovery-model é omitido
        opts_default = build_cli_discovery_config(
            parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                      '--discovery-skill', str(SKILL)),
            self.trust, vault,
        )
        self.assertEqual(opts_default['discovery_config'].model, 'acme/default:free')

        # Execução HTTP de rodada passa pelo InferenceGateway openrouter_free sem vazar o segredo
        responses.extend([
            _FakeHTTPResponse(200, catalog),
            _FakeHTTPResponse(200, sse_body, {'Content-Type': 'text/event-stream'}),
        ])

        def fake_pi(*, gateway, model, prompt, system_prompt, allowed_tools, **_kwargs):
            self.assertEqual(allowed_tools, ())
            self.assertNotEqual(gateway.capability_token, secret)
            client = _UDSConnection(gateway.socket_path)
            try:
                body = {'model': model, 'stream': True, 'messages': [
                    {'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': prompt}]}
                client.request('POST', '/v1/chat/completions', json.dumps(body).encode(),
                               {'Authorization': 'Bearer ' + gateway.capability_token,
                                'Content-Type': 'application/json', 'X-UDH-Purpose': 'inference'})
                resp = client.getresponse()
                raw = resp.read().decode()
            finally:
                client.close()
            self.assertNotIn(secret, raw)
            text = ''.join(json.loads(line[6:])['choices'][0]['delta'].get('content', '')
                           for line in raw.splitlines() if line.startswith('data: {'))
            return SimpleNamespace(ok=resp.status == 200 and '[DONE]' in raw, assistant_text=text)

        cur_rev = self.request('GET', base, app=app)['session']['revision']
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=fake_pi):
            ok_job = self.terminal(
                self.request('POST', base + '/discover', {'expected_revision': cur_rev, 'request_id': 'with-secret'},
                             app=app, status=202)['job'],
                app=app,
            )
        self.assertEqual(ok_job['status'], 'SUCCEEDED', ok_job)
        self.assertTrue(ok_job['result']['session']['ready_for_document_review'])
        self.assertNotIn(secret, json.dumps(ok_job))

        # Provedor desabilitado ou default_model adulterado sem :free no cofre falha fechado
        vault.configure_provider('openrouter_free', {'enabled': False})
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free'),
                self.trust, vault,
            )
        vault.configure_provider('openrouter_free', {'enabled': True})
        vault_file = vault.root / 'providers.v1.json'
        raw_vault = json.loads(vault_file.read_text(encoding='utf-8'))
        raw_vault['providers']['openrouter_free']['default_model'] = 'acme/paid-tampered'
        vault_file.write_text(json.dumps(raw_vault), encoding='utf-8')
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free'),
                self.trust, vault,
            )

    def test_cli_discovery_paid_providers_double_optin_and_dynamic_default_model(self):
        import argparse
        from udh.execution.providers import ProviderCredentialStore
        from udh.web.routes_discovery import add_discovery_flags, build_cli_discovery_config
        from udh.web.routes_providers import add_provider_flags

        def parse_cli(*argv):
            p = argparse.ArgumentParser()
            add_provider_flags(p)
            add_discovery_flags(p)
            return p.parse_args(list(argv))

        vault = ProviderCredentialStore(self.root / 'vault-paid-disc')
        vault.configure_provider('openai', {
            'api_key': 'SK_OPENAI_CLI_DISC_12345',
            'default_model': 'gpt-4.1-mini',
            'allow_paid_usage': False,
            'max_output_tokens': 2048,
            'max_total_tokens_per_run': 80000,
        })

        # 1. Sem --allow-paid-llm falha fechado
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openai',
                          '--discovery-model', 'gpt-4.1-mini'),
                self.trust, vault,
            )

        # 2. Com --allow-paid-llm mas allow_paid_usage=False no cofre falha fechado
        with self.assertRaises(CoreError):
            build_cli_discovery_config(
                parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openai',
                          '--discovery-model', 'gpt-4.1-mini', '--allow-paid-llm'),
                self.trust, vault,
            )

        # 3. Com duplo opt-in ativo, monta DiscoveryConfig com orçamento e model_resolver dinâmico (MINOR 2)
        vault.configure_provider('openai', {'allow_paid_usage': True})
        opts = build_cli_discovery_config(
            parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openai',
                      '--discovery-skill', str(SKILL), '--allow-paid-llm'),
            self.trust, vault,
        )
        cfg = opts['discovery_config']
        self.assertEqual(cfg.backend, 'openai')
        self.assertTrue(cfg.allow_paid_inference)
        self.assertEqual(cfg.model, 'gpt-4.1-mini')
        self.assertEqual(cfg.max_output_tokens, 2048)
        self.assertEqual(cfg.max_total_tokens, 80000)
        self.assertIsNone(cfg.max_cost_usd)
        self.assertTrue(callable(cfg.model_resolver))
        self.assertEqual(cfg.model_resolver(), 'gpt-4.1-mini')

        # Atualização pós-inicialização do default_model reflete dinamicamente sem reiniciar servidor
        vault.configure_provider('openai', {'default_model': 'gpt-4.1'})
        self.assertEqual(cfg.model_resolver(), 'gpt-4.1')

        # Revogar allow_paid_usage pós-inicialização faz model_resolver e secret_resolver falharem fechados
        vault.configure_provider('openai', {'allow_paid_usage': False})
        self.assertIsNone(cfg.secret_resolver())
        with self.assertRaises(CoreError):
            cfg.model_resolver()

        # Adulteração pós-inicialização em openrouter_free para modelo sem :free falha fechado no model_resolver dinâmico
        vault.configure_provider('openrouter_free', {
            'api_key': 'SK_OR_FREE_DYN_123456', 'default_model': 'acme/v1:free',
        })
        opts_or = build_cli_discovery_config(
            parse_cli('--openspec-cli', str(self.cli), '--discovery-backend', 'openrouter_free',
                      '--discovery-skill', str(SKILL)),
            self.trust, vault,
        )
        or_cfg = opts_or['discovery_config']
        self.assertTrue(callable(or_cfg.model_resolver))
        self.assertEqual(or_cfg.model_resolver(), 'acme/v1:free')
        vault_file = vault.root / 'providers.v1.json'
        raw_vault = json.loads(vault_file.read_text(encoding='utf-8'))
        raw_vault['providers']['openrouter_free']['default_model'] = 'acme/paid-after-start'
        vault_file.write_text(json.dumps(raw_vault), encoding='utf-8')
        with self.assertRaises(CoreError):
            or_cfg.model_resolver()

    def test_http_change_requests_lifecycle_guards_and_b17(self):
        # Sessão legada sem change_requests no payload SQLite retorna []
        legacy = self.create()
        with self.core.store._connection('rw') as db:
            row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?',
                             (legacy['session_id'],)).fetchone()
            payload = json.loads(row['payload_json'])
            payload.pop('change_requests', None)
            db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                       (json.dumps(payload), legacy['session_id']))
            db.commit()
        legacy_detail = self.request('GET', f"{SESSIONS}/{legacy['session_id']}",
                                     schema='DiscoverySessionResponse')['session']
        self.assertEqual(legacy_detail['change_requests'], [])

        base, session = self.pending_draft()
        snap = session['snapshot_sha256']
        rev = session['revision']
        cr_path = base + '/change-requests'
        wd_path = base + '/change-requests/withdraw'

        # Proteção B1.7 (401 sem token, 403 token inválido/Origin/Sec-Fetch-Site), 405 em GET, 413, 404
        host = f'127.0.0.1:{self.app.port}'
        for route in (cr_path, wd_path):
            self.request('POST', route, {}, status=401, token=False)
            self.request('GET', route, status=405)
            self.request('POST', route, b' ' * (256 * 1024 + 1), status=413)
            for label, hdr_override in (
                ('bad-token', f'X-UDH-Token: wrong-token\r\nOrigin: http://{host}\r\nSec-Fetch-Site: same-origin\r\n'),
                ('bad-origin', f'X-UDH-Token: {self.app.session_token}\r\nOrigin: http://evil.example\r\nSec-Fetch-Site: same-origin\r\n'),
                ('cross-site', f'X-UDH-Token: {self.app.session_token}\r\nOrigin: http://{host}\r\nSec-Fetch-Site: cross-site\r\n'),
            ):
                with self.subTest(route=route, case=label):
                    raw_req = (
                        f'POST {route} HTTP/1.1\r\nHost: {host}\r\n{hdr_override}'
                        'Content-Length: 2\r\nConnection: close\r\n\r\n{}'
                    ).encode()
                    h = _MemoryHandler(raw_req, ('127.0.0.1', 41234), SimpleNamespace(app=self.app))
                    meta, _, _ = h.response.partition(b'\r\n\r\n')
                    self.assertEqual(int(meta.split()[1]), 403)
        missing_base = f'{SESSIONS}/{uuid4()}'
        self.request('POST', missing_base + '/change-requests', {
            'request_id': 'miss-cr', 'expected_revision': 0,
            'snapshot_sha256': snap, 'reason': 'Motivo válido.',
        }, status=404)
        self.request('POST', missing_base + '/change-requests/withdraw', {
            'request_id': 'miss-wd', 'expected_revision': 0,
            'snapshot_sha256': snap, 'change_request_id': str(uuid4()),
        }, status=404)

        # Lista resumida permanece sem change_requests
        listed = self.request('GET', SESSIONS, schema='DiscoverySessionListResponse')
        self.assertNotIn('change_requests', listed['sessions'][0])

        # Entradas inválidas (400) e não ecoamento de reason / valores privados
        secret_reason = 'JUSTIFICATIVA_SECRETA_HTTP_998877'
        for bad_body in (
            {'request_id': 'b1', 'expected_revision': rev, 'snapshot_sha256': snap, 'reason': '   '},
            {'request_id': 'b2', 'expected_revision': rev, 'snapshot_sha256': snap,
             'reason': secret_reason + ('x' * 1001)},
            {'request_id': 'b3', 'expected_revision': rev, 'snapshot_sha256': snap,
             'reason': secret_reason + (' ' * 2001)},
            {'request_id': 'b4', 'expected_revision': rev, 'snapshot_sha256': snap,
             'reason': secret_reason + '\x00'},
            {'request_id': 'b5', 'expected_revision': rev, 'snapshot_sha256': snap,
             'reason': 'Ok.', 'extra': True},
            {'request_id': 'b6', 'expected_revision': rev, 'snapshot_sha256': 'bad-sha', 'reason': 'Ok.'},
            {'request_id': 'b7', 'expected_revision': rev, 'snapshot_sha256': snap,
             'reason': str(self.trust.root)},
            {'request_id': 'b8', 'expected_revision': rev, 'snapshot_sha256': snap},
            {'request_id': 'b9', 'expected_revision': '1', 'snapshot_sha256': snap, 'reason': 'Ok.'},
        ):
            with self.subTest(bad_req=bad_body.get('request_id')):
                err = self.request('POST', cr_path, bad_body, status=400)
                self.assertNotIn(secret_reason, json.dumps(err))
                self.assertNotIn(str(self.trust.root), json.dumps(err))

        self.request('POST', wd_path, {
            'request_id': 'bad-wd-uuid', 'expected_revision': rev,
            'snapshot_sha256': snap, 'change_request_id': 'nao-e-uuid',
        }, status=400)
        self.request('POST', wd_path, {
            'request_id': 'bad-wd-extra', 'expected_revision': rev,
            'snapshot_sha256': snap, 'change_request_id': str(uuid4()), 'extra': 1,
        }, status=400)

        # Criação válida (200) com trim de reason e exatamente 4 chaves públicas
        create_body = {
            'request_id': 'http-cr-1', 'expected_revision': rev,
            'snapshot_sha256': snap, 'reason': '  Esclarecer erro offline.  ',
        }
        created = self.request('POST', cr_path, create_body,
                               schema='DiscoverySessionResponse')['session']
        self.assertEqual(created['revision'], rev + 1)
        cr = created['change_requests'][0]
        self.assertEqual(set(cr.keys()), {
            'change_request_id', 'snapshot_sha256', 'reason', 'status', 'resolved_snapshot_sha256',
        })
        self.assertIsNone(cr['resolved_snapshot_sha256'])
        self.assertEqual(cr['reason'], 'Esclarecer erro offline.')
        self.assertEqual(cr['status'], 'OPEN')
        cr_id = cr['change_request_id']

        # Replay idempotente retorna 200 sem duplicar nem incrementar revisão
        replayed = self.request('POST', cr_path, {**create_body, 'reason': 'Esclarecer erro offline.'},
                                schema='DiscoverySessionResponse')['session']
        self.assertEqual(replayed, created)

        # Enquanto OPEN: approve, answers, confirm e segundo pedido retornam 409
        self.request('POST', base + '/approve', {
            'expected_revision': created['revision'], 'snapshot_sha256': snap, 'approval_ref': 'nao-pode',
        }, status=409)
        self.request('POST', base + '/answers', {
            'expected_revision': created['revision'], 'gap_id': GAP['id'], 'answer': 'Outra resposta.',
        }, status=409)
        self.request('POST', base + '/confirm', {
            'expected_revision': created['revision'], 'gap_id': GAP['id'],
            'answer_sha256': sha256(b'Restaurar a \xc3\xbaltima tela.').hexdigest(),
        }, status=409)
        self.request('POST', cr_path, {
            'request_id': 'http-cr-2', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'reason': 'Outro pedido.',
        }, status=409)

        # Retirada com UUID válido desconhecido ou reuso de request_id -> 409
        self.request('POST', wd_path, {
            'request_id': 'http-wd-wrong', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': str(uuid4()),
        }, status=409)
        self.request('POST', wd_path, {
            'request_id': 'http-cr-1', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': cr_id,
        }, status=409)

        # Retirada válida (200) + replay idempotente (200) + retirada repetida (409)
        wd_body = {
            'request_id': 'http-wd-1', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': cr_id,
        }
        withdrawn = self.request('POST', wd_path, wd_body,
                                 schema='DiscoverySessionResponse')['session']
        self.assertEqual(withdrawn['change_requests'][0]['status'], 'WITHDRAWN')
        self.assertEqual(
            self.request('POST', wd_path, wd_body, schema='DiscoverySessionResponse')['session'],
            withdrawn,
        )
        self.request('POST', wd_path, {**wd_body, 'request_id': 'http-wd-2',
                                         'expected_revision': withdrawn['revision']}, status=409)

        # Após retirada, aprovar com revisão e hash vigentes funciona e bloqueia novo pedido
        approved = self.request('POST', base + '/approve', {
            'expected_revision': withdrawn['revision'], 'snapshot_sha256': snap,
            'approval_ref': 'aprovado-apos-retirada',
        }, schema='DiscoverySessionResponse')['session']
        self.assertIsNotNone(approved['approval'])
        self.request('POST', cr_path, {
            'request_id': 'http-cr-after', 'expected_revision': approved['revision'],
            'snapshot_sha256': snap, 'reason': 'Depois de aprovar.',
        }, status=409)

    def test_http_revise_draft_job_lifecycle_idempotency_and_b17(self):
        base, session = self.pending_draft()
        snap = session['snapshot_sha256']
        rev_path = base + '/change-requests/revise'
        secret_reason = 'MOTIVO_PRIVADO_REVISAO_HTTP_554433'
        created = self.request('POST', base + '/change-requests', {
            'request_id': 'rev-http-cr-1', 'expected_revision': session['revision'],
            'snapshot_sha256': snap, 'reason': secret_reason,
        }, schema='DiscoverySessionResponse')['session']
        cr_id = created['change_requests'][0]['change_request_id']

        # Proteção B1.7, 405, 413, 400 e recusa em POST /api/jobs
        host = f'127.0.0.1:{self.app.port}'
        self.request('POST', rev_path, {}, status=401, token=False)
        self.request('GET', rev_path, status=405)
        self.request('POST', rev_path, b' ' * (256 * 1024 + 1), status=413)
        for hdr_override in (
            f'X-UDH-Token: wrong-token\r\nOrigin: http://{host}\r\nSec-Fetch-Site: same-origin\r\n',
            f'X-UDH-Token: {self.app.session_token}\r\nOrigin: http://evil.example\r\nSec-Fetch-Site: same-origin\r\n',
            f'X-UDH-Token: {self.app.session_token}\r\nOrigin: http://{host}\r\nSec-Fetch-Site: cross-site\r\n',
        ):
            raw_req = (
                f'POST {rev_path} HTTP/1.1\r\nHost: {host}\r\n{hdr_override}'
                'Content-Length: 2\r\nConnection: close\r\n\r\n{}'
            ).encode()
            h = _MemoryHandler(raw_req, ('127.0.0.1', 41234), SimpleNamespace(app=self.app))
            meta, _, _ = h.response.partition(b'\r\n\r\n')
            self.assertEqual(int(meta.split()[1]), 403)
        self.request('POST', '/api/jobs', {'kind': 'DISCOVERY_DRAFT_REVISION', 'request_id': 'gen'}, status=400)
        self.request('POST', rev_path, {
            'request_id': 'rev-bad-uuid', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': 'nao-uuid',
        }, status=400)
        self.request('POST', rev_path, {
            'request_id': 'rev-extra', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': cr_id, 'extra': 1,
        }, status=400)

        # DISCOVERY_UNCONFIGURED -> 409
        unconf_app = self.make_server()
        self.assertEqual(self.request('POST', rev_path, {
            'request_id': 'rev-unconf', 'expected_revision': created['revision'],
            'snapshot_sha256': snap, 'change_request_id': cr_id,
        }, app=unconf_app, status=409)['reason_code'], 'DISCOVERY_UNCONFIGURED')

        # Sessão inexistente no worker -> DISCOVERY_SESSION_NOT_FOUND
        missing_job = self.job(f'{SESSIONS}/{uuid4()}/change-requests/revise', {
            'request_id': 'rev-missing-sid', 'expected_revision': 0,
            'snapshot_sha256': snap, 'change_request_id': cr_id,
        })
        self.assertEqual(self.terminal(missing_job)['error']['reason_code'], 'DISCOVERY_SESSION_NOT_FOUND')

        # 1ª tentativa: saída com digest idêntico falha fechado sem ecoar reason nem substituir rascunho
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(return_value=SimpleNamespace(
                    ok=True, assistant_text=json.dumps(DRAFT))):
            same_job = self.job(rev_path, {
                'request_id': 'rev-same-digest', 'expected_revision': created['revision'],
                'snapshot_sha256': snap, 'change_request_id': cr_id,
            })
            # Replay idempotente retorna o mesmo job_id; divergente retorna 409
            replay = self.request('POST', rev_path, {
                'request_id': 'rev-same-digest', 'expected_revision': created['revision'],
                'snapshot_sha256': snap, 'change_request_id': cr_id,
            }, status=202, schema='JobResponse')['job']
            self.assertEqual(replay['job_id'], same_job['job_id'])
            self.request('POST', rev_path, {
                'request_id': 'rev-same-digest', 'expected_revision': created['revision'] + 1,
                'snapshot_sha256': snap, 'change_request_id': cr_id,
            }, status=409)
            same_done = self.terminal(same_job)
        self.assertEqual(same_done['status'], 'FAILED')
        self.assertEqual(same_done['error']['reason_code'], 'DISCOVERY_FLOW_ERROR')
        self.assertNotIn(secret_reason, json.dumps(same_done))
        after_same = self.request('GET', base, schema='DiscoverySessionResponse')['session']
        self.assertEqual(after_same['draft_revision_attempts'], 1)
        self.assertEqual(after_same['change_requests'][0]['status'], 'OPEN')

        # 2ª tentativa: saída com caminho privado é rejeitada sem vazar caminho nem reason
        private_draft = {**DRAFT, 'proposal': f'## Why\n{self.trust.root}\n'}
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(return_value=SimpleNamespace(
                    ok=True, assistant_text=json.dumps(private_draft))):
            priv_done = self.terminal(self.job(rev_path, {
                'request_id': 'rev-private', 'expected_revision': after_same['revision'],
                'snapshot_sha256': snap, 'change_request_id': cr_id,
            }))
        self.assertEqual(priv_done['status'], 'FAILED')
        self.assertNotIn(str(self.trust.root), json.dumps(priv_done))
        self.assertNotIn(secret_reason, json.dumps(priv_done))
        after_priv = self.request('GET', base, schema='DiscoverySessionResponse')['session']
        self.assertEqual(after_priv['draft_revision_attempts'], 2)
        self.assertEqual(after_priv['snapshot_sha256'], snap)

        # 3ª tentativa: revisão válida resolve pedido e permite aprovar apenas o novo snapshot
        revised_draft = {**DRAFT, 'proposal': '## Why\nPreservar tela e exibir aviso.\n'}
        with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(return_value=SimpleNamespace(
                    ok=True, assistant_text=json.dumps(revised_draft))):
            ok_done = self.terminal(self.job(rev_path, {
                'request_id': 'rev-ok', 'expected_revision': after_priv['revision'],
                'snapshot_sha256': snap, 'change_request_id': cr_id,
            }))
        self.assertEqual(ok_done['status'], 'SUCCEEDED', ok_done)
        revised = ok_done['result']['session']
        new_snap = revised['snapshot_sha256']
        self.assertNotEqual(new_snap, snap)
        self.assertEqual(revised['draft_revision_attempts'], 3)
        self.assertEqual(revised['change_requests'][0]['status'], 'RESOLVED')
        self.assertEqual(revised['change_requests'][0]['resolved_snapshot_sha256'], new_snap)
        _assert_matches_schema(self, self.contract, ok_done['result'],
                               self.contract['components']['schemas']['DiscoverySessionResponse'])

        # 4ª tentativa é recusada com STATE_CONFLICT no worker
        cr4 = self.request('POST', base + '/change-requests', {
            'request_id': 'rev-http-cr-4', 'expected_revision': revised['revision'],
            'snapshot_sha256': new_snap, 'reason': 'Quarta revisão.',
        }, schema='DiscoverySessionResponse')['session']
        limit_done = self.terminal(self.job(rev_path, {
            'request_id': 'rev-limit-4', 'expected_revision': cr4['revision'],
            'snapshot_sha256': new_snap, 'change_request_id': cr4['change_requests'][-1]['change_request_id'],
        }))
        self.assertEqual(limit_done['status'], 'FAILED')
        self.assertEqual(limit_done['error']['reason_code'], 'STATE_CONFLICT')

        # Retirar cr4, recusar aprovação do hash antigo (409) e aprovar o novo hash (200)
        wd4 = self.request('POST', base + '/change-requests/withdraw', {
            'request_id': 'rev-http-wd-4', 'expected_revision': cr4['revision'],
            'snapshot_sha256': new_snap, 'change_request_id': cr4['change_requests'][-1]['change_request_id'],
        }, schema='DiscoverySessionResponse')['session']
        self.request('POST', base + '/approve', {
            'expected_revision': wd4['revision'], 'snapshot_sha256': snap, 'approval_ref': 'old',
        }, status=409)
        self.request('POST', base + '/approve', {
            'expected_revision': wd4['revision'], 'snapshot_sha256': new_snap, 'approval_ref': 'new',
        }, schema='DiscoverySessionResponse')

    def test_gateway_upstream_rejected_and_truncated_jobs_surface_closed_codes(self):
        cases = (
            ('{"verdict":"provider_http_502"}\n', False, '', 'PROVIDER_UPSTREAM_ERROR'),
            ('{"verdict":"provider_http_400"}\n', False, '', 'PROVIDER_REQUEST_REJECTED'),
            ('{"verdict":"real_stream_complete","finish_reason":"length"}\n', True, '{"gaps":[', 'DISCOVERY_OUTPUT_TRUNCATED'),
        )
        for idx, (audit_line, ok, text, expected_code) in enumerate(cases):
            with self.subTest(expected_code=expected_code):
                session = self.request('POST', SESSIONS, {
                    'change_id': f'gw-err-{idx}', 'idea': 'Restaurar tela.',
                }, status=201, schema='DiscoverySessionResponse')['session']
                base = f"{SESSIONS}/{session['session_id']}"

                def fake_pi(*, gateway, _line=audit_line, _ok=ok, _text=text, **_kwargs):
                    path = gateway.config.audit_path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(_line, encoding='utf-8')
                    return SimpleNamespace(ok=_ok, reason_code='AGENT_STREAM_INTERRUPTED', assistant_text=_text)

                with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(side_effect=fake_pi,
                ):
                    result = self.terminal(self.job(base + '/discover', {
                        'request_id': f'gw-err-{idx}', 'expected_revision': 0,
                    }))
                self.assertEqual(result['status'], 'FAILED')
                self.assertEqual(result['error']['reason_code'], expected_code)
                self.assertNotIn(str(self.trust.root), json.dumps(result))
