from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread, Barrier
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from udh.discovery.discovery_flow import (
    DiscoveryConfig,
    DiscoveryFlowError,
    _resolve_cli_and_node_dir,
    _resolve_zen_secret,
    _validate_summary_out_path,
    _write_summary_file,
    main as discovery_flow_main,
    run_opencode_zen_trial,
)
from tests.test_runtime_and_gateway import _FakeHTTPResponse, _FakeHTTPSConnection
from udh.core.domain import CoreError
from udh.execution.gateway import GatewayConfig, InferenceGateway
from udh.core.service import CoreService
from udh.discovery.spec_handoff import SpecValidationResult
from udh.core.store import SQLiteStore
from udh.core.transitions import ConflictError
from udh.core.trust_store import TrustStore


SKILL = (Path(__file__).resolve().parent.parent / 'openspec/changes/discover-plan-tickets'
         / 'skills/grill-with-docs-udh/SKILL.md')
GAP = {'id': 'restart', 'impact': 'behavior', 'reason': 'Muda a tela exibida.', 'question': 'Restaurar a última tela?'}
DRAFT = {'proposal': '## Why\nPreservar a última tela.\n', 'tasks': '## 1. Tela\n- [ ] 1.1 Restaurar tela\n',
         'specs': {'view': '## ADDED Requirements\n\n### Requirement: Restore the last view\n'
                           'The app SHALL restore the last view.\n\n#### Scenario: Restart\n'
                           '- **WHEN** the app restarts\n- **THEN** the last view is restored\n'}}


def mock_pi(**kwargs):
    """O dublê de Pi registra a conclusão da chamada que substitui, salvo auditoria explícita."""
    reply = Mock(**kwargs)

    def run(**call):
        response = reply(**call)
        gw = call['gateway']
        if response.ok is True and not gw.config.audit_path.exists():
            verdict = {'local_discovery': 'local_stream_complete',
                       'opencode_zen_free': 'zen_stream_complete'}.get(gw.config.backend, 'real_stream_complete')
            gw._audit(status=200, verdict=verdict, peer_uid=None, model=call['model'],
                      max_output_tokens=call['max_output_tokens'])
        return response

    return patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=run)


class _UDSConnection(HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=5)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


class DiscoveryFlowTests(unittest.TestCase):
    def test_lists_persisted_sessions_with_filter_and_pagination(self):
        self.core.migrate(9)
        flow = self.flow()
        first = flow.create('sample', 'Primeira ideia.')
        second = flow.create('sample', 'Segunda ideia.')
        flow.create('other', 'Outra ideia.')
        page = flow.list_sessions(change_id='sample', status='DISCOVERY', limit=1)
        self.assertEqual(page['total'], 2)
        self.assertTrue(page['has_more'])
        self.assertEqual(page['sessions'][0]['session_id'], second['session_id'])
        tail = flow.list_sessions(change_id='sample', limit=1, offset=1)
        self.assertEqual(tail['sessions'][0]['session_id'], first['session_id'])
        self.assertNotIn('draft', tail['sessions'][0])
        self.assertFalse(tail['has_more'])
        with self.assertRaises(DiscoveryFlowError):
            flow.list_sessions(limit=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.core = CoreService(SQLiteStore(self.root / 'app.db'))
        self.core.initialize(schema_version=4)
        for version in range(5, 9):
            self.core.migrate(version)
        self.trust = TrustStore(self.root / 'protected')

    def flow(self, port=11434, **changes):
        options = dict(skill_path=SKILL, port=port, model='test-model', trust_store=self.trust,
                       cli_path=Path(os.environ.get('UDH_TEST_OPENSPEC', '/missing/openspec')),
                       node_dir=Path(os.environ.get('UDH_TEST_OPENSPEC', '/missing/openspec')).parent)
        return self.core.discovery_flow(DiscoveryConfig(**(options | changes)))

    @contextmanager
    def server(self, replies):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path, body, self.headers.get('Authorization')))
                message = {'role': 'assistant', 'content': json.dumps(replies.pop(0))}
                raw = json.dumps({'choices': [{'message': message, 'finish_reason': 'stop'}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield server.server_port, calls
            finally:
                server.shutdown()
                thread.join()

    def pi_boundary(self, *, workspace, gateway, prompt, system_prompt, model, allowed_tools, **kwargs):
        self.assertNotEqual(workspace, self.root)
        self.assertFalse(list(workspace.iterdir()))
        self.assertEqual(allowed_tools, ())
        self.assertIn(self.trust.root, kwargs['forbidden_rw_roots'])
        client = _UDSConnection(gateway.socket_path)
        try:
            body = {'model': model, 'stream': True, 'messages': [
                {'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': prompt}]}
            client.request('POST', '/v1/chat/completions', json.dumps(body).encode(),
                           {'Authorization': 'Bearer ' + gateway.capability_token, 'Content-Type': 'application/json',
                            'X-UDH-Purpose': 'inference'})
            response = client.getresponse()
            raw = response.read().decode()
        finally:
            client.close()
        text = ''.join(json.loads(line[6:])['choices'][0]['delta'].get('content', '')
                       for line in raw.splitlines() if line.startswith('data: {'))
        return SimpleNamespace(ok=response.status == 200 and '[DONE]' in raw, assistant_text=text)

    def test_migration_and_skill_preflight(self):
        with self.assertRaises(CoreError):
            self.flow().create('sample', 'Uma ideia.')
        self.assertTrue(self.core.migrate(9)['changed'])
        self.assertFalse(self.core.migrate(9)['changed'])
        self.assertEqual(self.core.store.deep_check()['schema_version'], 9)
        wrong = self.root / 'wrong.md'
        wrong.write_text('alterado', encoding='utf-8')
        for path in (wrong, self.root / 'absent.md'):
            with self.subTest(path=path.name), self.assertRaises(DiscoveryFlowError):
                self.flow(skill_path=path).create('sample', 'Uma ideia.')

    def test_verified_skill_reaches_pi_unchanged_in_both_phases(self):
        self.core.migrate(9)
        for backend in ('local_discovery', 'opencode_zen_free', 'openrouter_free'):
            with self.subTest(backend=backend):
                if backend == 'local_discovery':
                    flow = self.flow()
                elif backend == 'opencode_zen_free':
                    catalog = b'{"data":[{"id":"test-free"}]}'
                    flow = self.flow(backend=backend, port=None, model='test-free',
                                     secret_resolver=lambda: 'public',
                                     connection_factory=lambda: _FakeHTTPSConnection(
                                         [_FakeHTTPResponse(200, catalog)]
                                     ))
                else:
                    catalog = b'{"data":[{"id":"acme/test:free","pricing":{"prompt":"0","completion":"0"}}]}'
                    flow = self.flow(backend=backend, port=None, model='acme/test:free',
                                     secret_resolver=lambda: 'sk-or-synthetic-secret-1234',
                                     connection_factory=lambda: _FakeHTTPSConnection(
                                         [_FakeHTTPResponse(200, catalog)]
                                     ))
                session = flow.create('sample', 'Uma ideia.')
                responses = iter(({'gaps': []}, DRAFT))

                def reply(**kwargs):
                    self.assertEqual(kwargs['system_prompt'].encode('utf-8'), SKILL.read_bytes())
                    self.assertEqual(kwargs['allowed_tools'], ())
                    return SimpleNamespace(ok=True, assistant_text=json.dumps(next(responses)))

                with mock_pi(side_effect=reply) as pi:
                    sid = session['session_id']
                    session = flow.discover(sid, session['revision'])
                    flow.draft(sid, session['revision'])
                    self.assertEqual([json.loads(call.kwargs['prompt'])['phase'] for call in pi.call_args_list],
                                     ['discovery', 'draft'])

    def test_unverified_skill_never_opens_gateway_or_advances_session(self):
        self.core.migrate(9)
        configured = self.root / 'configured.md'
        configured.write_bytes(SKILL.read_bytes())
        flow = self.flow(skill_path=configured)
        session = flow.create('sample', 'Uma ideia.')
        sid = session['session_id']
        configured.write_bytes(b'changed')
        with (patch('udh.discovery.discovery_flow.InferenceGateway') as gateway,
              patch('udh.discovery.discovery_flow.PiAdapter.run') as pi):
            for operation in (lambda: flow.create('other', 'Outra ideia.'),
                              lambda: flow.discover(sid, session['revision']),
                              lambda: flow.draft(sid, session['revision'])):
                with self.assertRaisesRegex(DiscoveryFlowError, 'SKILL_HASH_MISMATCH'):
                    operation()
            gateway.assert_not_called()
            pi.assert_not_called()
        self.assertEqual(flow.show(sid), session)
        with self.core.store._connection('ro') as db:
            self.assertEqual([row['session_id'] for row in db.execute('SELECT session_id FROM discovery_sessions')],
                             [sid])

    def test_trial_preserves_symlink_override_for_rejection(self):
        alias = self.root / 'alias.md'
        alias.symlink_to(SKILL)
        relative_alias = Path(os.path.relpath(alias, self.root))
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with self.assertRaisesRegex(DiscoveryFlowError, 'SKILL_SYMLINK_FORBIDDEN'):
                run_opencode_zen_trial(model='test-free', cli_path=self.root / 'openspec',
                                       skill_path=relative_alias, print_fn=lambda _: None)
        finally:
            os.chdir(previous)

    def test_skill_example_is_a_valid_snapshot(self):
        from udh.discovery.discovery_flow import _proposal, _artifacts
        from udh.discovery.spec_handoff import snapshot_digest, diagnose_spec_snapshot

        artifacts = _artifacts(_proposal(SKILL.read_text().splitlines()[-1]))
        digest = snapshot_digest('restore-view', artifacts)
        self.assertEqual(len(digest), 64)
        if not os.environ.get('UDH_TEST_OPENSPEC'):
            return
        cli = Path(os.environ['UDH_TEST_OPENSPEC'])
        result = diagnose_spec_snapshot('restore-view', 'r1', artifacts, expected_snapshot_sha256=digest,
                                        cli_path=cli, node_dir=cli.parent)
        self.assertEqual(result.code, 'VALIDATED')

    def test_rejected_output_has_safe_diagnostic(self):
        from udh.discovery.discovery_flow import _proposal, _artifacts
        from udh.web.jobs import discovery_error_details

        for text, suffix in (('', 'JSON_MISSING'), ('{privado', 'JSON_INVALID'),
                             ('{"x":1,"x":2}', 'JSON_INVALID'), ('{"x":NaN}', 'JSON_INVALID'),
                             ('```json\n{}\n```', 'JSON_FENCED'), ('[]', 'JSON_SHAPE'),
                             (json.dumps(dict(DRAFT, extra='privado')), 'ARTIFACT_FIELDS'),
                             ('~~~json\n{}\n~~~', 'JSON_FENCED'),
                             (json.dumps(dict(DRAFT, tasks='\ud800')), 'ARTIFACT_TYPE'),
                             (json.dumps(dict(DRAFT, tasks=7)), 'ARTIFACT_TYPE')):
            with self.subTest(suffix=suffix), self.assertRaises(DiscoveryFlowError) as caught:
                _artifacts(_proposal(text))
            _, code, message = discovery_error_details(caught.exception)
            self.assertEqual(code, 'DISCOVERY_' + suffix)
            self.assertNotIn('privado', message)

    def test_snapshot_rejection_codes(self):
        from udh.discovery.discovery_flow import _artifacts
        from udh.discovery.spec_handoff import snapshot_digest, SnapshotError

        for specs, suffix in (({}, 'SPEC_COUNT'), ({'X': 'ok'}, 'SPEC_SLUG'),
                              ({'x': 'x' * 65537}, 'ARTIFACT_SIZE'),
                              ({f'x-{i}': 'x' * 65536 for i in range(4)}, 'SNAPSHOT_SIZE'),
                              ({'x': '## MODIFIED Requirements'}, 'DELTA_FORBIDDEN')):
            with self.subTest(suffix=suffix), self.assertRaises(SnapshotError) as caught:
                snapshot_digest('sample', _artifacts(dict(DRAFT, specs=specs)))
            self.assertEqual(caught.exception.reason_code, 'DISCOVERY_' + suffix)

    def test_manual_retry_preserves_answers_and_is_reserved_once(self):
        self.core.migrate(9)
        flow = self.flow()
        session = flow.create('sample', 'Ideia.')
        sid = session['session_id']
        answer = 'Restaurar a última tela.'
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps({'gaps': [GAP]}))):
            session = flow.discover(sid, 0)
        session = flow.answer(sid, session['revision'], GAP['id'], answer)
        session = flow.confirm(sid, session['revision'], GAP['id'], hashlib.sha256(answer.encode()).hexdigest())
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text='{}')) as pi, self.assertRaises(DiscoveryFlowError):
            flow.draft(sid, session['revision'])
        pi.assert_called_once()
        flow = self.flow()
        saved = flow.show(sid)
        self.assertTrue(saved['draft_retry_allowed'])
        self.assertTrue(flow.list_sessions()['sessions'][0]['draft_retry_allowed'])
        self.assertEqual(saved['open_gaps'], [])
        self.assertTrue(saved['ready_for_document_review'])
        with self.assertRaises(ConflictError):
            flow.draft(sid, session['revision'])

        barrier = Barrier(2)

        def compete():
            barrier.wait(timeout=5)
            try:
                return flow.draft(sid, saved['revision'])
            except ConflictError:
                return None

        def second(**kwargs):
            pending = flow.show(sid)
            self.assertFalse(pending['draft_retry_allowed'])
            with self.assertRaises(ConflictError):
                flow.draft(sid, pending['revision'])
            self.assertEqual(json.loads(kwargs['prompt'])['gaps'][0]['answer'], answer)
            return SimpleNamespace(ok=True, assistant_text=json.dumps(DRAFT))

        with mock_pi(side_effect=second) as pi:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: compete(), range(2)))
            self.assertEqual(results.count(None), 1)
            result = next(item for item in results if item is not None)
        pi.assert_called_once()
        self.assertEqual(result['draft_attempts'], 2)
        self.assertEqual(result['draft'], DRAFT)
        with self.assertRaises(ConflictError):
            flow.draft(sid, result['revision'])

    def test_legacy_recovery_requires_explicit_authorization_and_matching_audit(self):
        self.core.migrate(9)
        flow = self.flow()
        session = flow.create('sample', 'Ideia.')
        sid = session['session_id']
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text='{"gaps":[]}')):
            session = flow.discover(sid, 0)
        with flow._transaction(write=True) as db:
            row, data = flow._load(db, sid)
            data['draft_attempts'] = 1
            session = flow._save(db, row, data)
        revision = session['revision']
        self.assertFalse(session['draft_retry_allowed'])
        with self.assertRaises(ConflictError):
            flow.draft(sid, revision)
        invocation = f'discovery-{sid}-{revision}'
        audit = self.trust.audit_path_for(invocation)
        record = dict(run_id=invocation, purpose='inference', backend='openrouter_free',
                      status=200, verdict='real_stream_complete', finish_reason='stop', usage={'cost': 1})
        audit.write_text(json.dumps(record))
        with self.assertRaises(ConflictError):
            flow.authorize_legacy_draft_retry(sid, revision, approval_ref='Revisão humana')
        record['usage']['cost'] = 0
        audit.write_text(json.dumps(record))
        authorized = flow.authorize_legacy_draft_retry(sid, revision, approval_ref='Revisão humana')
        self.assertTrue(authorized['draft_retry_allowed'])
        with self.assertRaises(ConflictError):
            flow.authorize_legacy_draft_retry(sid, authorized['revision'], approval_ref='Revisão humana')
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text='{}')), self.assertRaises(DiscoveryFlowError):
            flow.draft(sid, authorized['revision'])
        failed = flow.show(sid)
        self.assertFalse(failed['draft_retry_allowed'])
        self.assertEqual(failed['draft_attempts'], 2)
        with self.assertRaises(ConflictError):
            flow.draft(sid, failed['revision'])

    def test_missing_or_invalid_audit_never_authorizes_retry(self):
        self.core.migrate(9)
        flow = self.flow()
        for idx, malformed in enumerate((None, '{}', '{"verdict":"real_stream_complete"}', 'incompleto')):
            session = flow.create(f'sample-{idx}', 'Ideia.')
            sid = session['session_id']
            with mock_pi(return_value=SimpleNamespace(ok=True, assistant_text='{"gaps":[]}')):
                session = flow.discover(sid, 0)
            path = self.trust.audit_path_for(f"discovery-{sid}-{session['revision'] + 1}")
            if malformed is not None:
                path.write_text(malformed + '\n')
            with patch('udh.discovery.discovery_flow.PiAdapter.run', return_value=SimpleNamespace(
                    ok=True, assistant_text='{}')), self.assertRaises(DiscoveryFlowError):
                flow.draft(sid, session['revision'])
            self.assertFalse(flow.show(sid)['draft_retry_allowed'])
            record = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(record['result'], 'rejected')
            self.assertIsNone(record['max_output_tokens'])

    def test_draft_transport_budget_and_truncation_never_unlock_retry(self):
        self.core.migrate(9)
        flow = self.flow()
        cases = (
            ('provider_http_502', 'PROVIDER_UPSTREAM_ERROR'),
            ('response_budget_exceeded', 'PROVIDER_UPSTREAM_ERROR'),
            ('nonzero_cost_blocked', None),
            ('run_budget_exceeded', None),
            ('real_stream_complete', 'DISCOVERY_OUTPUT_TRUNCATED'),
        )
        for index, (verdict, code) in enumerate(cases):
            with self.subTest(verdict=verdict):
                session = flow.create(f'case-{index}', 'Ideia.')
                sid = session['session_id']
                with mock_pi(return_value=SimpleNamespace(ok=True, assistant_text='{"gaps":[]}')):
                    session = flow.discover(sid, 0)

                def failed(*, gateway, **kwargs):
                    gateway._audit(status=200 if verdict == 'real_stream_complete' else 502,
                                   verdict=verdict, peer_uid=None, finish_reason='length')
                    return SimpleNamespace(ok=verdict == 'real_stream_complete', assistant_text='{}')

                with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=failed) as pi:
                    with self.assertRaises(DiscoveryFlowError) as caught:
                        flow.draft(sid, session['revision'])
                    self.assertEqual(caught.exception.reason_code, code)
                    saved = flow.show(sid)
                    self.assertFalse(saved['draft_retry_allowed'])
                    self.assertEqual(saved['draft_attempts'], 1)
                    with self.assertRaises(ConflictError):
                        flow.draft(sid, saved['revision'])
                    pi.assert_called_once()

    def test_incomplete_pi_does_not_enable_retry(self):
        self.core.migrate(9)
        flow = self.flow()
        session = flow.create('sample', 'Ideia.')
        sid = session['session_id']
        with mock_pi(side_effect=[
                SimpleNamespace(ok=True, assistant_text='{"gaps":[]}'), SimpleNamespace(ok=False)]):
            session = flow.discover(sid, 0)
            with self.assertRaises(DiscoveryFlowError) as caught:
                flow.draft(sid, session['revision'])
        self.assertEqual(caught.exception.reason_code, 'DISCOVERY_PI_INCOMPLETE')
        self.assertFalse(flow.show(sid)['draft_retry_allowed'])

    def test_failed_and_stale_invocations_consume_budget(self):
        self.core.migrate(9)
        flow = self.flow()
        session = flow.create('sample', 'Uma ideia.')
        sid = session['session_id']
        with mock_pi(return_value=SimpleNamespace(ok=True, assistant_text='impróprio')):
            for revision in range(3):
                with self.assertRaises(DiscoveryFlowError):
                    flow.discover(sid, revision)
        current = flow.show(sid)
        self.assertEqual((current['revision'], current['discovery_attempts'], current['rounds']), (3, 3, 0))
        with self.assertRaises(ConflictError):
            flow.discover(sid, 3)

        session = flow.create('sample', 'Uma ideia.')
        sid = session['session_id']

        def race(**kwargs):
            with mock_pi(return_value=SimpleNamespace(ok=True, assistant_text='{"gaps":[]}')):
                flow.discover(sid, 1)
            return SimpleNamespace(ok=True, assistant_text=json.dumps({'gaps': [GAP]}))

        with mock_pi(side_effect=race), self.assertRaises(ConflictError):
            flow.discover(sid, 0)
        self.assertEqual(flow.show(sid)['open_gaps'], [])

    def test_gateway_denies_unlisted_model_and_tools_before_upstream(self):
        with self.server([]) as (port, calls), InferenceGateway(GatewayConfig(
                run_id='test-local-discovery', policy_sha256='a' * 64,
                audit_path=self.root / 'audit.jsonl', backend='local_discovery',
                allowed_models=('test-model',), local_discovery_port=port, max_calls=1)) as gateway:
            body = {'model': 'test-model', 'stream': True, 'messages': [{'role': 'user', 'content': 'Ideia.'}]}
            for payload in (body | {'model': 'another-model'},
                            body | {'tools': [{'type': 'function', 'function': {'name': 'read'}}]}):
                client = _UDSConnection(gateway.socket_path)
                try:
                    client.request('POST', '/v1/chat/completions', json.dumps(payload).encode(),
                                   {'Authorization': 'Bearer ' + gateway.capability_token,
                                    'X-UDH-Purpose': 'inference'})
                    response = client.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
                finally:
                    client.close()
            self.assertEqual(calls, [])

    def test_cli_failure_and_concurrent_answer_change_do_not_advance(self):
        self.core.migrate(9)
        flow = self.flow(cli_path=Path('/missing/openspec'))
        session = flow.create('sample', 'Uma ideia.')
        sid = session['session_id']
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps({'gaps': [GAP]}))):
            session = flow.discover(sid, 0)
        answer = 'Restaurar a última tela.'
        session = flow.answer(sid, session['revision'], 'restart', answer)
        session = flow.confirm(sid, session['revision'], 'restart', hashlib.sha256(answer.encode()).hexdigest())
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps(DRAFT))):
            session = flow.draft(sid, session['revision'])
        session = flow.approve(sid, session['revision'], session['snapshot_sha256'], 'human-approval')
        with self.assertRaisesRegex(DiscoveryFlowError, 'CLI_MISSING'):
            flow.handoff(sid, session['revision'], 'ready')
        self.assertEqual(flow.show(sid)['status'], 'DRAFT')

        def concurrent(change_id, revision, artifacts, *, approval, **kwargs):
            flow.answer(sid, session['revision'], 'restart', 'Abrir sempre na tela inicial.')
            return SpecValidationResult(change_id, revision, approval[2], 'VALIDATED', '2.1.1')

        with patch('udh.discovery.discovery_flow.validate_spec_snapshot', side_effect=concurrent), self.assertRaises(ConflictError):
            flow.handoff(sid, session['revision'], 'ready')
        self.assertIsNone(flow.show(sid)['approval'])
        self.assertFalse(flow.show(sid)['ready_for_document_review'])

    @unittest.skipUnless(os.environ.get('UDH_TEST_OPENSPEC') and os.environ.get('UDH_TEST_DISCOVERY_PI') == '1',
                         'Pi local e OpenSpec não foram selecionados para o ensaio')
    def test_real_pi_with_loopback_test_server(self):
        self.core.migrate(9)
        with self.server([{'gaps': []}, DRAFT]) as (port, calls):
            flow = self.flow(port)
            session = flow.create('sample', 'Restaurar a última tela quando o app reiniciar.')
            sid = session['session_id']
            session = flow.discover(sid, 0)
            self.assertTrue(session['ready_for_document_review'])
            session = flow.draft(sid, session['revision'])
            session = flow.approve(sid, session['revision'], session['snapshot_sha256'], 'human-approval')
            self.assertEqual(flow.handoff(sid, session['revision'], 'ready')['status'], 'SPEC_READY')
            self.assertEqual(len(calls), 2)

    @unittest.skipUnless(os.environ.get('UDH_TEST_OPENSPEC'), 'CLI real não configurada')
    def test_loopback_to_spec_ready_and_replay(self):
        self.core.migrate(9)
        legacy = self.core.create('legacy', '1', 'create')
        with self.server([{'gaps': [GAP]}, DRAFT]) as (port, calls), patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=self.pi_boundary):
            flow = self.flow(port)
            session = flow.create('sample', 'Reabrir o aplicativo.')
            sid = session['session_id']
            session = flow.discover(sid, 0)
            with self.assertRaises(ConflictError):
                flow.draft(sid, session['revision'])
            answer = 'Restaurar a última tela.'
            session = flow.answer(sid, session['revision'], 'restart', answer)
            session = flow.confirm(sid, session['revision'], 'restart', hashlib.sha256(answer.encode()).hexdigest())
            session = flow.draft(sid, session['revision'])
            with self.assertRaises(ConflictError):
                flow.handoff(sid, session['revision'], 'ready')
            with self.assertRaises(ConflictError):
                flow.approve(sid, session['revision'], '0' * 64, 'human-approval')
            approved = flow.approve(sid, session['revision'], session['snapshot_sha256'], 'human-approval')
            ready = flow.handoff(sid, approved['revision'], 'ready')
            self.assertEqual(ready['status'], 'SPEC_READY')
            # Reabrir o banco preserva estado e o replay exato.
            self.core = CoreService(SQLiteStore(self.root / 'app.db'))
            self.assertEqual(self.flow(port).handoff(sid, approved['revision'], 'ready'), ready)
            self.assertEqual(self.core.show(legacy.run_id), legacy)
        self.assertEqual(len(calls), 2)
        for path, body, auth in calls:
            self.assertEqual(path, '/v1/chat/completions')
            self.assertEqual(body['model'], 'test-model')
            self.assertIsNone(auth)
            self.assertNotIn('tools', body)

    def test_discovery_flow_opencode_zen_free_backend(self):
        self.core.migrate(9)
        cli = Path(os.environ.get('UDH_TEST_OPENSPEC', '/missing/openspec'))

        # 1. Retrocompatibilidade posicional preservada + rejeições fail-closed de DiscoveryConfig
        pos_cfg = DiscoveryConfig(SKILL, 11434, 'local-model', self.trust, cli, cli.parent)
        self.assertEqual(pos_cfg.backend, 'local_discovery')
        for bad_kwargs in (
            dict(skill_path=SKILL, port=11434, model='deepseek-v4.1-flash-free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='opencode_zen_free', secret_resolver=lambda: 'public'),
            dict(skill_path=SKILL, port=None, model='paid-model', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='opencode_zen_free', secret_resolver=lambda: 'public'),
            dict(skill_path=SKILL, port=None, model='deepseek-v4.1-flash-free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='opencode_zen_free', secret_resolver=None),
            dict(skill_path=SKILL, port=11434, model='local-model', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='local_discovery', timeout_seconds=True),
            dict(skill_path=SKILL, port=11434, model='local-model', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='unknown'),
            dict(skill_path=SKILL, port=11434, model='local-model', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='local_discovery', connection_factory=lambda: None),
        ):
            with self.subTest(bad_kwargs=bad_kwargs.get('backend')), self.assertRaises(DiscoveryFlowError):
                DiscoveryConfig(**bad_kwargs)

        # 2. --use-env-api-key falha fechado sem variáveis; --summary-out bloqueia pastas de produção/.git e symlinks
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(DiscoveryFlowError):
            _resolve_zen_secret(use_env_api_key=True)
        repo_root = Path(__file__).resolve().parent.parent
        for forbidden in ('udh/out.json', 'runtime/out.json', 'tests/out.json', 'bootstrap/out.json', '.git/out.json'):
            with self.subTest(forbidden=forbidden), self.assertRaises(DiscoveryFlowError):
                _validate_summary_out_path(repo_root / forbidden, repo_root=repo_root)
        sym_dir = tempfile.TemporaryDirectory(dir='/tmp', prefix='udh-zen-sym-')
        self.addCleanup(sym_dir.cleanup)
        sym_root = Path(sym_dir.name)
        real_sub = sym_root / 'real'
        real_sub.mkdir()
        direct_sym = sym_root / 'link.json'
        direct_sym.symlink_to(real_sub / 'target.json')
        parent_sym = sym_root / 'parent-link'
        parent_sym.symlink_to(real_sub)
        with self.assertRaises(DiscoveryFlowError):
            _validate_summary_out_path(direct_sym, repo_root=repo_root)
        with self.assertRaises(DiscoveryFlowError):
            _validate_summary_out_path(parent_sym / 'out.json', repo_root=repo_root)
        with self.assertRaises(DiscoveryFlowError):
            _write_summary_file(real_sub, {'ok': True})
        self.assertEqual(discovery_flow_main(['--list-free-models', '--timeout', '0']), 2)

        # 2b. Symlink NVM/npm de openspec preserva node_dir ao lado do symlink (sem .resolve() no cli)
        fake_bin = sym_root / 'nvm-bin'
        fake_pkg = sym_root / 'lib' / 'openspec' / 'bin'
        fake_bin.mkdir(parents=True)
        fake_pkg.mkdir(parents=True)
        (fake_bin / 'node').write_text('#!/bin/sh\n', encoding='utf-8')
        (fake_pkg / 'openspec.js').write_text('#!/usr/bin/env node\n', encoding='utf-8')
        fake_openspec_sym = fake_bin / 'openspec'
        fake_openspec_sym.symlink_to(fake_pkg / 'openspec.js')
        resolved_cli, resolved_node = _resolve_cli_and_node_dir(fake_openspec_sym, None)
        self.assertEqual(resolved_cli, fake_openspec_sym)
        self.assertEqual(resolved_node, fake_bin)

        # 3. Fluxo completo discovery -> draft -> approve -> handoff com backend opencode_zen_free
        catalog = json.dumps({'data': [{'id': 'deepseek-v4.1-flash-free'}]}).encode('utf-8')
        r1 = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
            'role': 'assistant', 'content': json.dumps({'gaps': []}), 'function_call': None,
        }}]}).encode('utf-8')
        r2 = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
            'role': 'assistant', 'content': json.dumps(DRAFT), 'function_call': None,
        }}]}).encode('utf-8')
        responses = [
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r1),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r2),
        ]
        seen_pi = []

        def fake_pi(**kwargs):
            seen_pi.append((kwargs['max_output_tokens'], kwargs['limits'].timeout_seconds, kwargs['gateway'].config.backend))
            return self.pi_boundary(**kwargs)

        cfg = DiscoveryConfig.for_opencode_zen_free(
            skill_path=SKILL,
            model='deepseek-v4.1-flash-free',
            trust_store=self.trust,
            cli_path=cli,
            node_dir=cli.parent,
            connection_factory=lambda: _FakeHTTPSConnection([responses.pop(0)]),
            timeout_seconds=60,
        )
        flow = self.core.discovery_flow(cfg)
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=fake_pi):
            s = flow.create('zen-sample', 'Restaurar a última tela ao reiniciar o app.')
            s = flow.discover(s['session_id'], s['revision'])
            self.assertTrue(s['ready_for_document_review'])
            s = flow.draft(s['session_id'], s['revision'])
            s = flow.approve(s['session_id'], s['revision'], s['snapshot_sha256'], 'human-zen')
            if os.environ.get('UDH_TEST_OPENSPEC'):
                ready = flow.handoff(s['session_id'], s['revision'], 'req-zen-ready')
                self.assertEqual(ready['status'], 'SPEC_READY')
            else:
                with patch('udh.discovery.discovery_flow.validate_spec_snapshot', return_value=SpecValidationResult(
                    'zen-sample', s['approval']['revision'], s['snapshot_sha256'], 'VALIDATED', '2.1.1',
                )):
                    ready = flow.handoff(s['session_id'], s['revision'], 'req-zen-ready')
                    self.assertEqual(ready['status'], 'SPEC_READY')
        # Ambas as fases usam max_output_tokens=2048 e timeout de contêiner = 60 + 15 = 75 s
        self.assertEqual(seen_pi, [
            (2048, 75, 'opencode_zen_free'),
            (2048, 75, 'opencode_zen_free'),
        ])

        # 3b. Veredito sanitizado do gateway (ex.: provider_http_429) propagado no DiscoveryFlowError
        err_responses = [_FakeHTTPResponse(200, catalog), _FakeHTTPResponse(429, b'{"error":"limit"}')]
        cfg_429 = DiscoveryConfig.for_opencode_zen_free(
            skill_path=SKILL,
            model='deepseek-v4.1-flash-free',
            trust_store=self.trust,
            cli_path=cli,
            node_dir=cli.parent,
            connection_factory=lambda: _FakeHTTPSConnection([err_responses.pop(0)]),
            timeout_seconds=30,
        )
        flow_429 = self.core.discovery_flow(cfg_429)
        s_429 = flow_429.create('zen-429', 'Uma ideia qualquer.')
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=lambda **kw: (
            self.pi_boundary(**kw),
            SimpleNamespace(ok=False, reason_code='AGENT_STREAM_INTERRUPTED', assistant_text=''),
        )[1]):
            with self.assertRaisesRegex(DiscoveryFlowError, r'AGENT_STREAM_INTERRUPTED; gateway=provider_http_429'):
                flow_429.discover(s_429['session_id'], s_429['revision'])

        # 4. PiAdapter aceita opencode_zen_free com max_output_tokens=2048 e propaga timeout <= 120000 ms
        from udh.adapters.pi import PiAdapter
        from udh.execution.runtime import ContainerResult

        captured_pi = {}

        class _CaptureRuntime:
            def load_manifest(self):
                return SimpleNamespace(
                    node_bin='/opt/udh/bin/node', pi_entrypoint='/opt/pi/cli.js',
                    bridge_path='/opt/udh/bridge.mjs', image_ref='localhost/udh-runtime@sha256:' + 'e' * 64,
                )

            def run_developer(self, *, mounts, env, **kwargs):
                settings_mount = next(m for m in mounts if m.destination == '/udh/agent-config/settings.json')
                captured_pi['settings'] = json.loads(Path(settings_mount.source).read_text(encoding='utf-8'))
                captured_pi['env'] = dict(env)
                return ContainerResult(
                    container_name='cap', profile='developer', image_ref=kwargs['image_ref'], returncode=0,
                    stdout=(
                        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"{\\"gaps\\":[]}"}],"stopReason":"stop"}}\n'
                        '{"type":"agent_end","messages":[{"role":"assistant","stopReason":"stop"}]}\n'
                    ),
                    stderr='', outcome=None, elapsed_seconds=0.01, inspection={}, cleanup_verified=True,
                )

        pi_gw_cfg = GatewayConfig(
            run_id='zen-pi-check', policy_sha256='0' * 64, audit_path=self.root / 'pi-zen.jsonl',
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: 'public', call_timeout_seconds=60,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        )
        ws_pi = self.root / 'ws-pi'
        ws_pi.mkdir()
        with InferenceGateway(pi_gw_cfg) as pi_gw:
            pi_res = PiAdapter(runtime_manager=_CaptureRuntime()).run(
                workspace=ws_pi, gateway=pi_gw, prompt='hi', model='deepseek-v4.1-flash-free',
                allowed_tools=(), max_output_tokens=2048,
            )
        self.assertTrue(pi_res.ok)
        self.assertEqual(captured_pi['settings']['httpIdleTimeoutMs'], 70000)
        self.assertEqual(captured_pi['settings']['retry']['provider']['timeoutMs'], 70000)
        self.assertEqual(captured_pi['env']['UDH_GATEWAY_TIMEOUT_MS'], '70000')

        # 5. Runner interativo run_opencode_zen_trial gera resumo compacto <= 32 KiB fora de pastas protegidas
        out_dir = tempfile.TemporaryDirectory(dir='/tmp', prefix='udh-zen-out-')
        self.addCleanup(out_dir.cleanup)
        summary_path = Path(out_dir.name) / 'zen-trial-summary.json'
        trial_responses = [
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r1),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r2),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, json.dumps({'choices': [{
                'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps({'gaps': [GAP]})},
            }]}).encode('utf-8')),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r2),
        ]
        def trial_pi(**kwargs):
            self.assertEqual(kwargs['allowed_tools'], ())
            self.assertEqual(len(kwargs['forbidden_rw_roots']), 1)
            self.assertEqual(kwargs['forbidden_rw_roots'][0].name, 'trust-store')
            client = _UDSConnection(kwargs['gateway'].socket_path)
            try:
                body = {'model': kwargs['model'], 'stream': True, 'messages': [
                    {'role': 'system', 'content': kwargs['system_prompt']}, {'role': 'user', 'content': kwargs['prompt']}]}
                client.request('POST', '/v1/chat/completions', json.dumps(body).encode(),
                               {'Authorization': 'Bearer ' + kwargs['gateway'].capability_token,
                                'Content-Type': 'application/json', 'X-UDH-Purpose': 'inference'})
                response = client.getresponse()
                raw = response.read().decode()
            finally:
                client.close()
            text = ''.join(json.loads(line[6:])['choices'][0]['delta'].get('content', '')
                           for line in raw.splitlines() if line.startswith('data: {'))
            return SimpleNamespace(ok=response.status == 200 and '[DONE]' in raw, assistant_text=text)

        answers = iter(['s', 'Restaurar a última tela ao abrir.', 's'])
        printed_lines = []
        if os.environ.get('UDH_TEST_OPENSPEC'):
            with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=trial_pi):
                summary = run_opencode_zen_trial(
                    model='deepseek-v4.1-flash-free',
                    summary_out=summary_path,
                    cli_path=cli,
                    skill_path=SKILL,
                    input_fn=lambda _prompt: next(answers),
                    print_fn=printed_lines.append,
                    connection_factory=lambda: _FakeHTTPSConnection([trial_responses.pop(0)]),
                )
        else:
            with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=trial_pi), patch(
                'udh.discovery.discovery_flow.validate_spec_snapshot',
                side_effect=lambda cid, rev, art, *, approval, **kw: SpecValidationResult(cid, rev, approval[2], 'VALIDATED', '2.1.1'),
            ):
                summary = run_opencode_zen_trial(
                    model='deepseek-v4.1-flash-free',
                    summary_out=summary_path,
                    cli_path=cli,
                    skill_path=SKILL,
                    input_fn=lambda _prompt: next(answers),
                    print_fn=printed_lines.append,
                    connection_factory=lambda: _FakeHTTPSConnection([trial_responses.pop(0)]),
                )
        printed_text = '\n'.join(printed_lines)
        self.assertIn('[proposal.md]', printed_text)
        self.assertIn('[tasks.md]', printed_text)
        self.assertIn('[specs/view/spec.md]', printed_text)
        self.assertIn('Preservar a última tela.', printed_text)
        self.assertEqual(summary['verdict'], 'PASS')
        self.assertEqual(summary['skill_sha256'], hashlib.sha256(SKILL.read_bytes()).hexdigest())
        self.assertEqual(summary['auth_mode'], 'public')
        self.assertTrue(summary['cases']['complete_idea']['ok'])
        self.assertTrue(summary['cases']['material_gap']['ok'])
        self.assertTrue(summary['cases']['material_gap']['insufficient_answer_blocked'])
        self.assertLessEqual(summary_path.stat().st_size, 32768)

        # 6. Regressão: execução via `python3 -m udh.discovery.discovery_flow` não falha por duplo-import de DiscoveryConfig
        import runpy
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            mod_globals = runpy.run_module('udh.discovery.discovery_flow', run_name='udh_discovery_flow_alt_main')
        trial_responses_alt = [
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r1),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r2),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, json.dumps({'choices': [{
                'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps({'gaps': [GAP]})},
            }]}).encode('utf-8')),
            _FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, r2),
        ]
        answers_alt = iter(['s', 'Restaurar a última tela ao abrir.', 's'])
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=trial_pi), patch(
            'udh.discovery.discovery_flow.validate_spec_snapshot',
            side_effect=lambda cid, rev, art, *, approval, **kw: SpecValidationResult(cid, rev, approval[2], 'VALIDATED', '2.1.1'),
        ):
            summary_alt = mod_globals['run_opencode_zen_trial'](
                model='deepseek-v4.1-flash-free',
                cli_path=cli,
                skill_path=Path(os.path.relpath(SKILL)),
                input_fn=lambda _prompt: next(answers_alt),
                print_fn=lambda _msg: None,
                connection_factory=lambda: _FakeHTTPSConnection([trial_responses_alt.pop(0)]),
            )
        self.assertEqual(summary_alt['verdict'], 'PASS')

    def test_discovery_flow_openrouter_free_backend(self):
        self.core.migrate(9)
        cli = Path(os.environ.get('UDH_TEST_OPENSPEC', '/missing/openspec'))
        secret = 'SK_OR_SYNTHETIC_DISC_SECRET_0123456789'

        # 1. Validações fail-closed de DiscoveryConfig para openrouter_free
        for bad_kwargs in (
            dict(skill_path=SKILL, port=11434, model='acme/model:free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret),
            dict(skill_path=SKILL, port=None, model='acme/paid-model', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret),
            dict(skill_path=SKILL, port=None, model=':free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret),
            dict(skill_path=SKILL, port=None, model='acme/model:free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=None),
            dict(skill_path=SKILL, port=None, model='acme/model:free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret,
                 timeout_seconds=0),
            dict(skill_path=SKILL, port=None, model='acme/model:free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret,
                 timeout_seconds=91),
            dict(skill_path=SKILL, port=None, model='acme/model:free', trust_store=self.trust,
                 cli_path=cli, node_dir=cli.parent, backend='openrouter_free', secret_resolver=lambda: secret,
                 connection_factory='not-callable'),
        ):
            with self.subTest(bad_kwargs=bad_kwargs), self.assertRaises(DiscoveryFlowError):
                DiscoveryConfig(**bad_kwargs)

        # 2. Fluxo completo discovery -> draft -> approve -> handoff via InferenceGateway openrouter_free
        catalog = json.dumps({
            'data': [{'id': 'acme/coder:free', 'pricing': {'prompt': '0', 'completion': '0'}}],
        }).encode('utf-8')

        def sse_reply(payload_obj):
            chunk = {'choices': [{'index': 0, 'delta': {'content': json.dumps(payload_obj)}, 'finish_reason': None}]}
            end = {'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': {'cost': 0}}
            return (
                f'data: {json.dumps(chunk)}\n\n'
                f'data: {json.dumps(end)}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')

        responses = [
            _FakeHTTPResponse(200, catalog),
            _FakeHTTPResponse(200, sse_reply({'gaps': []}), {'Content-Type': 'text/event-stream'}),
            _FakeHTTPResponse(200, catalog),
            _FakeHTTPResponse(200, sse_reply(DRAFT), {'Content-Type': 'text/event-stream'}),
        ]
        upstream_conns = []

        def make_conn():
            conn = _FakeHTTPSConnection([responses.pop(0)])
            upstream_conns.append(conn)
            return conn

        seen_pi = []

        def fake_pi(**kwargs):
            gw = kwargs['gateway']
            self.assertNotEqual(gw.capability_token, secret)
            self.assertFalse(gw.config.allow_tools)
            self.assertEqual(gw.config.max_calls, 1)
            self.assertIsNone(gw.config.opencode_zen_connection_factory)
            self.assertIsNotNone(gw.config.openrouter_connection_factory)
            seen_pi.append((
                kwargs['max_output_tokens'],
                gw.config.max_output_tokens,
                kwargs['limits'].timeout_seconds,
                gw.config.backend,
            ))
            return self.pi_boundary(**kwargs)

        cfg = DiscoveryConfig.for_openrouter_free(
            skill_path=SKILL,
            model='acme/coder:free',
            trust_store=self.trust,
            cli_path=cli,
            node_dir=cli.parent,
            secret_resolver=lambda: secret,
            connection_factory=make_conn,
            timeout_seconds=60,
        )
        flow = self.core.discovery_flow(cfg)
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=fake_pi):
            s = flow.create('or-sample', 'Restaurar a última tela ao reiniciar o app.')
            s = flow.discover(s['session_id'], s['revision'])
            self.assertTrue(s['ready_for_document_review'])
            s = flow.draft(s['session_id'], s['revision'])
            s = flow.approve(s['session_id'], s['revision'], s['snapshot_sha256'], 'human-or')
            if os.environ.get('UDH_TEST_OPENSPEC'):
                ready = flow.handoff(s['session_id'], s['revision'], 'req-or-ready')
                self.assertEqual(ready['status'], 'SPEC_READY')
            else:
                with patch('udh.discovery.discovery_flow.validate_spec_snapshot', return_value=SpecValidationResult(
                    'or-sample', s['approval']['revision'], s['snapshot_sha256'], 'VALIDATED', '2.1.1',
                )):
                    ready = flow.handoff(s['session_id'], s['revision'], 'req-or-ready')
                    self.assertEqual(ready['status'], 'SPEC_READY')

        self.assertEqual(seen_pi, [
            (4096, 4096, 75, 'openrouter_free'),
            (4096, 4096, 75, 'openrouter_free'),
        ])
        chat_reqs = [req for conn in upstream_conns for req in conn.requests if req[0] == 'POST']
        self.assertEqual(len(chat_reqs), 2)
        for idx, (_method, path, body_bytes, headers) in enumerate(chat_reqs):
            self.assertEqual(path, '/api/v1/chat/completions')
            self.assertEqual(headers.get('Authorization'), 'Bearer ' + secret)
            sent = json.loads(body_bytes.decode('utf-8'))
            self.assertEqual(sent['model'], 'acme/coder:free')
            self.assertEqual(sent['provider'], {'max_price': {'prompt': 0, 'completion': 0}})
            self.assertNotIn('tools', sent)
            self.assertEqual(sent['max_tokens'], 4096)
        for audit_file in (self.trust.root / 'audit').glob('*.jsonl'):
            self.assertNotIn(secret, audit_file.read_text(encoding='utf-8'))

        invocation = f"discovery-{s['session_id']}-3"
        transport, validation = map(json.loads, self.trust.audit_path_for(invocation).read_text().splitlines())
        self.assertEqual(transport['run_id'], invocation)
        self.assertEqual(validation['run_id'], invocation)
        self.assertEqual(transport['purpose'], 'inference')
        self.assertEqual(transport['verdict'], 'real_stream_complete')
        self.assertEqual(transport['content_bytes'], len(json.dumps(DRAFT).encode()))
        self.assertEqual(validation['purpose'], 'discovery_validation')
        self.assertEqual(validation['stage'], 'snapshot')
        self.assertEqual(validation['result'], 'accepted')
        self.assertIsNone(validation['reason_code'])
        self.assertEqual(validation['assistant_text_bytes'], transport['content_bytes'])
        self.assertEqual(validation['max_output_tokens'], transport['max_output_tokens'])
        self.assertEqual(validation['max_output_tokens'], sent['max_tokens'])

        # 3. Falha fechada sem credencial no cofre ou com modelo pago no catálogo
        missing_cfg = DiscoveryConfig.for_openrouter_free(
            skill_path=SKILL, model='acme/coder:free', trust_store=self.trust,
            cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: None,
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        )
        missing_flow = self.core.discovery_flow(missing_cfg)
        s_miss = missing_flow.create('or-missing', 'Uma ideia.')
        with patch('udh.discovery.discovery_flow.PiAdapter.run') as pi_mock:
            with self.assertRaisesRegex(DiscoveryFlowError, 'GatewayError'):
                missing_flow.discover(s_miss['session_id'], s_miss['revision'])
            pi_mock.assert_not_called()

        paid_catalog = json.dumps({
            'data': [{'id': 'acme/coder:free', 'pricing': {'prompt': '0.001', 'completion': '0'}}],
        }).encode('utf-8')
        paid_cfg = DiscoveryConfig.for_openrouter_free(
            skill_path=SKILL, model='acme/coder:free', trust_store=self.trust,
            cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: secret,
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, paid_catalog)]),
        )
        paid_flow = self.core.discovery_flow(paid_cfg)
        s_paid = paid_flow.create('or-paid', 'Uma ideia.')
        with patch('udh.discovery.discovery_flow.PiAdapter.run') as pi_mock:
            with self.assertRaisesRegex(DiscoveryFlowError, 'GatewayError'):
                paid_flow.discover(s_paid['session_id'], s_paid['revision'])
            pi_mock.assert_not_called()

        # 4. PiAdapter inclui openrouter_free no discovery_mode somente quando allowed_tools == ()
        from udh.adapters.pi import PiAdapter
        from udh.execution.runtime import ContainerResult

        captured_pi = {}

        class _CaptureRuntime:
            def load_manifest(self):
                return SimpleNamespace(
                    node_bin='/opt/udh/bin/node', pi_entrypoint='/opt/pi/cli.js',
                    bridge_path='/opt/udh/bridge.mjs', image_ref='localhost/udh-runtime@sha256:' + 'e' * 64,
                )

            def run_developer(self, *, mounts, env, **kwargs):
                settings_mount = next(m for m in mounts if m.destination == '/udh/agent-config/settings.json')
                captured_pi['settings'] = json.loads(Path(settings_mount.source).read_text(encoding='utf-8'))
                captured_pi['env'] = dict(env)
                return ContainerResult(
                    container_name='cap', profile='developer', image_ref=kwargs['image_ref'], returncode=0,
                    stdout=(
                        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"{\\"gaps\\":[]}"}],"stopReason":"stop"}}\n'
                        '{"type":"agent_end","messages":[{"role":"assistant","stopReason":"stop"}]}\n'
                    ),
                    stderr='', outcome=None, elapsed_seconds=0.01, inspection={}, cleanup_verified=True,
                )

        pi_gw_cfg = GatewayConfig(
            run_id='or-pi-check', policy_sha256='0' * 64, audit_path=self.root / 'pi-or.jsonl',
            backend='openrouter_free', allowed_models=('acme/coder:free',),
            secret_resolver=lambda: secret, call_timeout_seconds=60,
            openrouter_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        )
        ws_pi = self.root / 'ws-pi-or'
        ws_pi.mkdir()
        with InferenceGateway(pi_gw_cfg) as pi_gw:
            pi_res = PiAdapter(runtime_manager=_CaptureRuntime()).run(
                workspace=ws_pi, gateway=pi_gw, prompt='hi', model='acme/coder:free',
                allowed_tools=(), max_output_tokens=4096,
            )
            self.assertTrue(pi_res.ok)
            self.assertEqual(captured_pi['settings']['httpIdleTimeoutMs'], 70000)
            self.assertEqual(captured_pi['env']['UDH_GATEWAY_TIMEOUT_MS'], '70000')
            with self.assertRaises(CoreError):
                PiAdapter(runtime_manager=_CaptureRuntime()).run(
                    workspace=ws_pi, gateway=pi_gw, prompt='hi', model='acme/coder:free',
                    allowed_tools=(), max_output_tokens=4097,
                )

            # Em developer_python_stdlib com backend remoto (T1), aceita até min(gateway.config.max_output_tokens, 16384)
            # e alinha timeouts remotos ao gateway; acima do teto ou em conformance sem discovery_mode falha fechado
            with self.assertRaises(CoreError):
                PiAdapter(runtime_manager=_CaptureRuntime()).run(
                    workspace=ws_pi, gateway=pi_gw, profile='developer_python_stdlib',
                    prompt='hi', model='acme/coder:free',
                    allowed_tools=('read', 'write', 'edit'), max_output_tokens=4097,
                )
            with self.assertRaises(CoreError):
                PiAdapter(runtime_manager=_CaptureRuntime()).run(
                    workspace=ws_pi, gateway=pi_gw, profile='conformance',
                    prompt='hi', model='acme/coder:free',
                    allowed_tools=None, max_output_tokens=513,
                )
            pi_dev = PiAdapter(runtime_manager=_CaptureRuntime()).run(
                workspace=ws_pi, gateway=pi_gw, profile='developer_python_stdlib',
                prompt='hi', model='acme/coder:free',
                allowed_tools=('read', 'write', 'edit'), max_output_tokens=4096,
            )
            self.assertTrue(pi_dev.ok)
            self.assertEqual(captured_pi['settings']['httpIdleTimeoutMs'], 70000)
            self.assertEqual(captured_pi['env']['UDH_GATEWAY_TIMEOUT_MS'], '70000')

    def test_discovery_flow_paid_provider_and_dynamic_model_resolver(self):
        self.core.migrate(9)
        cli = Path(os.environ.get('UDH_TEST_OPENSPEC', '/missing/openspec'))
        secret = 'SK_OPENAI_DISC_SYNTH_0123456789'

        # 1. Fail-closed sem allow_paid_inference=True ou com parâmetros inválidos
        with self.assertRaises(DiscoveryFlowError):
            DiscoveryConfig.for_paid_provider(
                backend='openai', skill_path=SKILL, model='gpt-4.1-mini', trust_store=self.trust,
                cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: secret, allow_paid_inference=False,
            )
        with self.assertRaises(DiscoveryFlowError):
            DiscoveryConfig.for_paid_provider(
                backend='openrouter_free', skill_path=SKILL, model='acme/m:free', trust_store=self.trust,
                cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: secret, allow_paid_inference=True,
            )

        # Normalização Gemini models/
        gem_cfg = DiscoveryConfig.for_paid_provider(
            backend='gemini', skill_path=SKILL, model='models/gemini-2.5-flash', trust_store=self.trust,
            cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: secret, allow_paid_inference=True,
        )
        self.assertEqual(gem_cfg.model, 'gemini-2.5-flash')

        # 2. Fluxo discovery -> draft com provedor pago e model_resolver dinâmico (MINOR 2)
        def sse_reply(payload_obj):
            chunk = {'choices': [{'index': 0, 'delta': {'content': json.dumps(payload_obj)}, 'finish_reason': None}]}
            end = {'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': {'total_tokens': 120}}
            return f'data: {json.dumps(chunk)}\n\ndata: {json.dumps(end)}\n\ndata: [DONE]\n\n'.encode('utf-8')

        responses = [
            _FakeHTTPResponse(200, sse_reply({'gaps': []}), {'Content-Type': 'text/event-stream'}),
            _FakeHTTPResponse(200, sse_reply(DRAFT), {'Content-Type': 'text/event-stream'}),
        ]
        current_model = ['gpt-4.1-mini']
        seen_models = []

        def fake_pi(**kwargs):
            gw = kwargs['gateway']
            self.assertFalse(gw.config.allow_tools)
            self.assertTrue(gw.config.allow_paid_inference)
            self.assertEqual(gw.config.max_total_tokens, 50000)
            self.assertEqual(gw.config.max_output_tokens, 1024)
            self.assertEqual(kwargs['max_output_tokens'], 1024)
            self.assertIsNone(gw.config.max_cost_usd)
            seen_models.append(kwargs['model'])
            return self.pi_boundary(**kwargs)

        cfg = DiscoveryConfig.for_paid_provider(
            backend='openai', skill_path=SKILL, model='gpt-4.1-mini', trust_store=self.trust,
            cli_path=cli, node_dir=cli.parent, secret_resolver=lambda: secret,
            allow_paid_inference=True, max_output_tokens=1024, max_total_tokens=50000,
            model_resolver=lambda: current_model[0],
            connection_factory=lambda: _FakeHTTPSConnection([responses.pop(0)]),
        )
        flow = self.core.discovery_flow(cfg)
        with patch('udh.discovery.discovery_flow.PiAdapter.run', side_effect=fake_pi):
            s = flow.create('paid-disc', 'Restaurar a última tela ao reiniciar o app.')
            s = flow.discover(s['session_id'], s['revision'])
            self.assertTrue(s['ready_for_document_review'])
            current_model[0] = 'gpt-4.1'
            s = flow.draft(s['session_id'], s['revision'])
            self.assertEqual(s['status'], 'DRAFT')
        self.assertEqual(seen_models, ['gpt-4.1-mini', 'gpt-4.1'])

        # 3. Adulteração de model_resolver em openrouter_free para modelo sem :free falha fechado
        tampered_cfg = DiscoveryConfig.for_openrouter_free(
            skill_path=SKILL, model='acme/ok:free', trust_store=self.trust, cli_path=cli, node_dir=cli.parent,
            secret_resolver=lambda: secret, model_resolver=lambda: 'acme/paid-tampered',
        )
        t_flow = self.core.discovery_flow(tampered_cfg)
        ts = t_flow.create('or-tamper', 'Ideia.')
        with patch('udh.discovery.discovery_flow.PiAdapter.run') as pi_mock:
            with self.assertRaises(DiscoveryFlowError):
                t_flow.discover(ts['session_id'], ts['revision'])
            pi_mock.assert_not_called()

    def _draft_session(self, flow, change_id='cr-sample', *, with_gap=False):
        session = flow.create(change_id, 'Restaurar a última tela ao reiniciar.')
        sid = session['session_id']
        gaps = [GAP] if with_gap else []
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps({'gaps': gaps}))):
            session = flow.discover(sid, session['revision'])
        if with_gap:
            answer = 'Restaurar a última tela.'
            session = flow.answer(sid, session['revision'], GAP['id'], answer)
            session = flow.confirm(sid, session['revision'], GAP['id'], hashlib.sha256(answer.encode()).hexdigest())
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps(DRAFT))):
            session = flow.draft(sid, session['revision'])
        return session

    def test_change_request_lifecycle_guards_and_legacy_session(self):
        self.core.migrate(9)
        flow = self.flow()

        # Sessão legada sem chave change_requests no payload_json retorna lista vazia
        legacy = flow.create('legacy-cr', 'Ideia antiga.')
        with self.core.store._connection('rw') as db:
            row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?',
                             (legacy['session_id'],)).fetchone()
            payload = json.loads(row['payload_json'])
            payload.pop('change_requests', None)
            db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                       (json.dumps(payload), legacy['session_id']))
            db.commit()
        self.assertEqual(flow.show(legacy['session_id'])['change_requests'], [])
        self.assertEqual(flow.show(legacy['session_id'])['draft_revision_attempts'], 0)
        with self.assertRaises(ConflictError):
            flow.create_change_request(legacy['session_id'], 0, '0' * 64, 'Sem rascunho ainda.', 'cr-no-draft')

        # "change_requests": null explícito falha fechado (saneamento R2 T1)
        null_cr = flow.create('null-cr', 'Ideia nula.')
        with self.core.store._connection('rw') as db:
            row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?',
                             (null_cr['session_id'],)).fetchone()
            payload = json.loads(row['payload_json'])
            payload['change_requests'] = None
            db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                       (json.dumps(payload), null_cr['session_id']))
            db.commit()
        with self.assertRaises(DiscoveryFlowError):
            flow.show(null_cr['session_id'])

        session = self._draft_session(flow, with_gap=True)
        sid = session['session_id']
        snap = session['snapshot_sha256']
        self.assertEqual(session['change_requests'], [])
        self.assertEqual(session['draft_revision_attempts'], 0)
        self.assertNotIn('change_requests', flow.list_sessions()['sessions'][0])
        self.assertNotIn('draft_revision_attempts', flow.list_sessions()['sessions'][0])

        # Revisão obsoleta e digest divergente em create_change_request (saneamento R2 T1)
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, session['revision'] + 1, snap, 'Rev obsoleta.', 'req-stale-rev')
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, session['revision'], '0' * 64, 'Hash divergente.', 'req-stale-hash')

        # Criar pedido normaliza espaços e expõe exatamente as 5 chaves públicas fechadas
        created = flow.create_change_request(sid, session['revision'], snap, '  Ajustar critério de reinício.  ', 'req-cr-1')
        self.assertEqual(created['revision'], session['revision'] + 1)
        self.assertEqual(len(created['change_requests']), 1)
        cr = created['change_requests'][0]
        self.assertEqual(set(cr.keys()), {
            'change_request_id', 'snapshot_sha256', 'reason', 'status', 'resolved_snapshot_sha256',
        })
        self.assertEqual(cr['snapshot_sha256'], snap)
        self.assertEqual(cr['reason'], 'Ajustar critério de reinício.')
        self.assertEqual(cr['status'], 'OPEN')
        self.assertIsNone(cr['resolved_snapshot_sha256'])
        cr_id = cr['change_request_id']

        # Pedido OPEN bloqueia approve, answer, confirm e segundo pedido OPEN
        with self.assertRaises(ConflictError):
            flow.approve(sid, created['revision'], snap, 'human-ref')
        with self.assertRaises(ConflictError):
            flow.answer(sid, created['revision'], GAP['id'], 'Outra resposta.')
        with self.assertRaises(ConflictError):
            flow.confirm(sid, created['revision'], GAP['id'], hashlib.sha256('Restaurar a última tela.'.encode()).hexdigest())
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, created['revision'], snap, 'Segundo aberto.', 'req-cr-2')

        # Guarda defensiva em handoff caso exista aprovação + pedido OPEN em estado inconsistente
        with self.core.store._connection('rw') as db:
            row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?', (sid,)).fetchone()
            payload = json.loads(row['payload_json'])
            saved_approval = payload['approval']
            payload['approval'] = {'ref': 'defensivo', 'revision': payload['draft_revision'], 'sha256': snap}
            db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                       (json.dumps(payload), sid))
            db.commit()
        try:
            with patch('udh.discovery.discovery_flow.validate_spec_snapshot') as cli_mock:
                with self.assertRaises(ConflictError):
                    flow.handoff(sid, created['revision'], 'req-defensive-handoff')
                cli_mock.assert_not_called()
        finally:
            with self.core.store._connection('rw') as db:
                row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?', (sid,)).fetchone()
                payload = json.loads(row['payload_json'])
                payload['approval'] = saved_approval
                db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                           (json.dumps(payload), sid))
                db.commit()

        # Replay idempotente da criação após incremento de revisão retorna detalhe atual sem duplicar
        replayed = flow.create_change_request(sid, session['revision'], snap, 'Ajustar critério de reinício.', 'req-cr-1')
        self.assertEqual(replayed, created)

        # Retirada exige UUID válido correspondente ao pedido OPEN e mantém registro WITHDRAWN
        with self.assertRaises(ConflictError):
            flow.withdraw_change_request(sid, created['revision'], snap, '00000000-0000-4000-8000-000000000099', 'req-wd-bad')
        with self.assertRaises(ConflictError):
            flow.withdraw_change_request(sid, created['revision'], '0' * 64, cr_id, 'req-wd-hash')
        with self.assertRaises(ConflictError):
            flow.withdraw_change_request(sid, created['revision'], snap, cr_id, 'req-cr-1')

        withdrawn = flow.withdraw_change_request(sid, created['revision'], snap, cr_id, 'req-wd-1')
        self.assertEqual(withdrawn['revision'], created['revision'] + 1)
        self.assertEqual(withdrawn['change_requests'][0]['status'], 'WITHDRAWN')
        self.assertEqual(withdrawn['change_requests'][0]['change_request_id'], cr_id)

        # Retirar novamente com outro request_id ou reuso divergente falha com ConflictError
        with self.assertRaises(ConflictError):
            flow.withdraw_change_request(sid, withdrawn['revision'], snap, cr_id, 'req-wd-2')
        with self.assertRaises(ConflictError):
            flow.withdraw_change_request(sid, created['revision'], snap, '00000000-0000-4000-8000-000000000099', 'req-wd-1')
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, created['revision'], snap, 'Reuso cruzado.', 'req-wd-1')

        # Replay idempotente da retirada após incremento de revisão e após aprovação
        self.assertEqual(
            flow.withdraw_change_request(sid, created['revision'], snap, cr_id, 'req-wd-1'),
            withdrawn,
        )

        # Aprovar com revisão e hash vigentes agora funciona e bloqueia novos pedidos
        approved = flow.approve(sid, withdrawn['revision'], snap, 'human-approval')
        self.assertIsNotNone(approved['approval'])
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, approved['revision'], snap, 'Após aprovação.', 'req-cr-after-approve')
        # Replay idempotente após aprovação continua retornando estado atual sem erro
        self.assertEqual(
            flow.create_change_request(sid, session['revision'], snap, 'Ajustar critério de reinício.', 'req-cr-1'),
            approved,
        )

        # Handoff também bloqueia novos pedidos após SPEC_READY
        with patch('udh.discovery.discovery_flow.validate_spec_snapshot', return_value=SpecValidationResult(
                'cr-sample', approved['approval']['revision'], snap, 'VALIDATED', '2.1.1')):
            ready = flow.handoff(sid, approved['revision'], 'req-cr-handoff')
        self.assertEqual(ready['status'], 'SPEC_READY')
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, ready['revision'], snap, 'Após handoff.', 'req-cr-after-handoff')

        # Guarda defensiva na 2ª transação de handoff (saneamento R2 T1)
        s_h = self._draft_session(flow, 'cr-handoff-2tx')
        s_h = flow.approve(s_h['session_id'], s_h['revision'], s_h['snapshot_sha256'], 'human-2tx')

        def inject_open_cr(change_id, revision, artifacts, *, approval, **kwargs):
            with self.core.store._connection('rw') as db:
                row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?',
                                 (s_h['session_id'],)).fetchone()
                payload = json.loads(row['payload_json'])
                payload['change_requests'].append({
                    'change_request_id': '00000000-0000-4000-8000-000000000077',
                    'snapshot_sha256': approval[2],
                    'reason': 'Injetado entre transações.',
                    'status': 'OPEN',
                    'resolved_snapshot_sha256': None,
                    'request_id': 'inj-1',
                    'requested_revision': s_h['revision'],
                    'withdraw_request_id': None,
                    'withdraw_requested_revision': None,
                })
                db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                           (json.dumps(payload), s_h['session_id']))
                db.commit()
            return SpecValidationResult(change_id, revision, approval[2], 'VALIDATED', '2.1.1')

        with patch('udh.discovery.discovery_flow.validate_spec_snapshot', side_effect=inject_open_cr):
            with self.assertRaises(ConflictError):
                flow.handoff(s_h['session_id'], s_h['revision'], 'req-2tx-blocked')

    def test_change_request_limit_idempotency_and_validation_redaction(self):
        self.core.migrate(9)
        flow = self.flow()
        session = self._draft_session(flow, 'cr-limit')
        sid = session['session_id']
        snap = session['snapshot_sha256']
        rev = session['revision']
        last_create = None
        for idx in range(8):
            create_rev = rev
            created = flow.create_change_request(sid, create_rev, snap, f'Pedido {idx}', f'c-{idx}')
            cr_id = created['change_requests'][-1]['change_request_id']
            last_create = (create_rev, f'Pedido {idx}', f'c-{idx}')
            withdrawn = flow.withdraw_change_request(sid, created['revision'], snap, cr_id, f'w-{idx}')
            rev = withdrawn['revision']

        # 9º pedido é recusado com ConflictError; replay do 8º ainda retorna 200 idempotente
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, rev, snap, 'Nono pedido', 'c-8')
        self.assertEqual(
            flow.create_change_request(sid, last_create[0], snap, last_create[1], last_create[2])['revision'],
            rev,
        )
        # Reuso com dados divergentes falha com ConflictError
        with self.assertRaises(ConflictError):
            flow.create_change_request(sid, last_create[0], snap, 'Texto diferente', last_create[2])

        # Validações de entrada (400 DiscoveryFlowError) nunca ecoam o texto de reason
        secret_marker = 'TEXTO_CONFIDENCIAL_NAO_ECOAR_12345'
        for bad_reason in ('', '   \t\n  ', secret_marker + ('a' * 1001), secret_marker + (' ' * 2001),
                           secret_marker + '\x00fim'):
            with self.subTest(bad_len=len(bad_reason)), self.assertRaises(DiscoveryFlowError) as ctx:
                flow.create_change_request(sid, rev, snap, bad_reason, 'bad-reason')
            self.assertNotIn(secret_marker, str(ctx.exception))
        for bad_req in ('', '   ', 'com\nlinha', 'com\rlinha', 'com\x00nulo', 'x' * 257):
            with self.subTest(bad_req=repr(bad_req)[:20]), self.assertRaises(DiscoveryFlowError):
                flow.create_change_request(sid, rev, snap, 'Motivo ok.', bad_req)
        for bad_rev in (-1, True, '1'):
            with self.subTest(bad_rev=bad_rev), self.assertRaises(DiscoveryFlowError):
                flow.create_change_request(sid, bad_rev, snap, 'Motivo ok.', 'bad-rev')
        with self.assertRaises(CoreError):
            flow.withdraw_change_request(sid, rev, snap, 'nao-e-uuid', 'bad-cr-id')

    def test_change_request_and_approve_race_allows_only_one_winner(self):
        from threading import Barrier, Thread
        self.core.migrate(9)
        flow = self.flow()
        session = self._draft_session(flow, 'cr-race')
        sid = session['session_id']
        rev = session['revision']
        snap = session['snapshot_sha256']
        barrier = Barrier(2)
        outcomes = {}

        def do_cr():
            barrier.wait(timeout=5)
            try:
                flow.create_change_request(sid, rev, snap, 'Pedido concorrente.', 'race-cr')
                outcomes['cr'] = 'ok'
            except ConflictError:
                outcomes['cr'] = 'conflict'

        def do_approve():
            barrier.wait(timeout=5)
            try:
                flow.approve(sid, rev, snap, 'race-approval')
                outcomes['approve'] = 'ok'
            except ConflictError:
                outcomes['approve'] = 'conflict'

        t1 = Thread(target=do_cr)
        t2 = Thread(target=do_approve)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertCountEqual(outcomes.values(), ['ok', 'conflict'])
        final = flow.show(sid)
        self.assertEqual(final['revision'], rev + 1)
        if outcomes['cr'] == 'ok':
            self.assertEqual(len(final['change_requests']), 1)
            self.assertEqual(final['change_requests'][0]['status'], 'OPEN')
            self.assertIsNone(final['approval'])
        else:
            self.assertEqual(final['change_requests'], [])
            self.assertIsNotNone(final['approval'])

    def test_revise_draft_lifecycle_prompt_isolation_failures_and_limits(self):
        self.core.migrate(9)
        flow = self.flow()
        seen_prompts = []
        revised_draft = {
            'proposal': '## Why\nPreservar a última tela e avisar sobre modo offline.\n',
            'tasks': '## 1. Tela\n- [ ] 1.1 Restaurar tela\n- [ ] 1.2 Aviso offline\n',
            'specs': DRAFT['specs'],
        }

        # 1. discover e draft inicial NÃO recebem requested_change
        session = flow.create('cr-revise', 'Restaurar a última tela.')
        sid = session['session_id']

        def capture_pi(**kwargs):
            seen_prompts.append(json.loads(kwargs['prompt']))
            if len(seen_prompts) == 1:
                return SimpleNamespace(ok=True, assistant_text=json.dumps({'gaps': []}))
            return SimpleNamespace(ok=True, assistant_text=json.dumps(DRAFT))

        with mock_pi(side_effect=capture_pi):
            session = flow.discover(sid, session['revision'])
            session = flow.draft(sid, session['revision'])
        for p in seen_prompts:
            self.assertNotIn('requested_change', p)
            self.assertNotIn('previous_draft', p)

        # Registro T1 legado sem resolved_snapshot_sha256 e sem draft_revision_attempts
        snap = session['snapshot_sha256']
        reason = 'Incluir aviso de modo offline.'
        session = flow.create_change_request(sid, session['revision'], snap, reason, 'rev-cr-1')
        cr_id = session['change_requests'][0]['change_request_id']
        with self.core.store._connection('rw') as db:
            row = db.execute('SELECT payload_json FROM discovery_sessions WHERE session_id = ?', (sid,)).fetchone()
            payload = json.loads(row['payload_json'])
            payload.pop('draft_revision_attempts', None)
            payload['change_requests'][0].pop('resolved_snapshot_sha256', None)
            db.execute('UPDATE discovery_sessions SET payload_json = ? WHERE session_id = ?',
                       (json.dumps(payload), sid))
            db.commit()
        legacy_view = flow.show(sid)
        self.assertEqual(legacy_view['draft_revision_attempts'], 0)
        self.assertIsNone(legacy_view['change_requests'][0]['resolved_snapshot_sha256'])

        # 2. Skill adulterada falha antes de consumir orçamento
        tampered = self.root / 'tampered-skill.md'
        tampered.write_bytes(b'corrompida')
        with self.assertRaisesRegex(DiscoveryFlowError, 'SKILL_HASH_MISMATCH'):
            self.flow(skill_path=tampered).revise_draft(sid, session['revision'], snap, cr_id)
        self.assertEqual(flow.show(sid)['draft_revision_attempts'], 0)

        # 3. Digest idêntico ao anterior falha fechado, consome tentativa e preserva pedido OPEN
        with mock_pi(return_value=SimpleNamespace(
                ok=True, assistant_text=json.dumps(DRAFT))):
            with self.assertRaises(DiscoveryFlowError):
                flow.revise_draft(sid, session['revision'], snap, cr_id)
        after_same = flow.show(sid)
        self.assertEqual(after_same['draft_revision_attempts'], 1)
        self.assertEqual(after_same['snapshot_sha256'], snap)
        self.assertEqual(after_same['change_requests'][0]['status'], 'OPEN')

        # 4. Revisão válida envia apenas o pedido OPEN alvo em untrusted_user_request e resolve pedido
        captured_revise = {}

        def revise_ok(**kwargs):
            captured_revise['prompt'] = json.loads(kwargs['prompt'])
            captured_revise['allowed_tools'] = kwargs['allowed_tools']
            return SimpleNamespace(ok=True, assistant_text=json.dumps(revised_draft))

        with mock_pi(side_effect=revise_ok):
            revised = flow.revise_draft(sid, after_same['revision'], snap, cr_id)
        self.assertEqual(captured_revise['allowed_tools'], ())
        self.assertEqual(captured_revise['prompt']['previous_draft'], DRAFT)
        self.assertEqual(captured_revise['prompt']['requested_change'], {
            'change_request_id': cr_id,
            'snapshot_sha256': snap,
            'untrusted_user_request': reason,
        })
        new_snap = revised['snapshot_sha256']
        self.assertNotEqual(new_snap, snap)
        self.assertEqual(revised['draft_revision_attempts'], 2)
        cr_resolved = revised['change_requests'][0]
        self.assertEqual(set(cr_resolved.keys()), {
            'change_request_id', 'snapshot_sha256', 'reason', 'status', 'resolved_snapshot_sha256',
        })
        self.assertEqual(cr_resolved['status'], 'RESOLVED')
        self.assertEqual(cr_resolved['resolved_snapshot_sha256'], new_snap)
        self.assertNotIn('draft_revision_attempts', flow.list_sessions()['sessions'][0])

        # Aprovar digest antigo falha; aprovar novo digest funciona após retirar próximo? Sem pedido aberto, direto!
        with self.assertRaises(ConflictError):
            flow.approve(sid, revised['revision'], snap, 'old-ref')

        # 5. Concorrência durante invocação descarta saída (retirada concorrente)
        cr2 = flow.create_change_request(sid, revised['revision'], new_snap, 'Segundo ajuste.', 'rev-cr-2')
        cr2_id = cr2['change_requests'][-1]['change_request_id']
        draft_v3 = {**revised_draft, 'proposal': '## Why\nTerceira proposta.\n'}

        def concurrent_withdraw(**_kwargs):
            flow.withdraw_change_request(sid, cr2['revision'] + 1, new_snap, cr2_id, 'rev-wd-race')
            return SimpleNamespace(ok=True, assistant_text=json.dumps(draft_v3))

        with mock_pi(side_effect=concurrent_withdraw):
            with self.assertRaises(ConflictError):
                flow.revise_draft(sid, cr2['revision'], new_snap, cr2_id)
        after_race = flow.show(sid)
        self.assertEqual(after_race['draft_revision_attempts'], 3)
        self.assertEqual(after_race['snapshot_sha256'], new_snap)
        self.assertEqual(after_race['change_requests'][-1]['status'], 'WITHDRAWN')

        # 6. 4ª tentativa é recusada com ConflictError
        cr3 = flow.create_change_request(sid, after_race['revision'], new_snap, 'Quarta tentativa.', 'rev-cr-3')
        cr3_id = cr3['change_requests'][-1]['change_request_id']
        with self.assertRaises(ConflictError):
            flow.revise_draft(sid, cr3['revision'], new_snap, cr3_id)

        # Retirar cr3 e aprovar o novo digest
        wd3 = flow.withdraw_change_request(sid, cr3['revision'], new_snap, cr3_id, 'rev-wd-3')
        approved = flow.approve(sid, wd3['revision'], new_snap, 'approved-v2')
        self.assertEqual(approved['approval']['sha256'], new_snap)

    def test_discovery_classifies_gateway_failures_and_truncation(self):
        self.core.migrate(9)
        flow = self.flow()
        cases = (
            ({'verdict': 'provider_http_429', 'retry_after_seconds': 45}, False, '', 'PROVIDER_RATE_LIMITED', 429, 45),
            ({'verdict': 'provider_http_429', 'retry_after_seconds': True}, False, '', 'PROVIDER_RATE_LIMITED', 429, None),
            ({'verdict': 'provider_http_502'}, False, '', 'PROVIDER_UPSTREAM_ERROR', 502, None),
            ({'verdict': 'provider_http_400'}, False, '', 'PROVIDER_REQUEST_REJECTED', 502, None),
            ({'verdict': 'real_stream_complete', 'finish_reason': 'length'}, True, '{"gaps":', 'DISCOVERY_OUTPUT_TRUNCATED', 502, None),
            # Negação de política / custo NUNCA pode ser mascarada como truncamento mesmo com finish_reason='length'
            ({'verdict': 'secret_in_response_blocked', 'finish_reason': 'length'}, False, '', None, None, None),
            ({'verdict': 'nonzero_cost_blocked', 'finish_reason': 'length'}, False, '', None, None, None),
        )
        for idx, (audit_entry, ok, text, exp_code, exp_status, exp_ra) in enumerate(cases):
            with self.subTest(audit_entry=audit_entry):
                s = flow.create(f'err-case-{idx}', 'Ideia simples.')
                def fake_pi(*, gateway, _ok=ok, _text=text, _aud=audit_entry, **_kwargs):
                    ap = gateway.config.audit_path
                    ap.parent.mkdir(parents=True, exist_ok=True)
                    ap.write_text(json.dumps(_aud) + '\n', encoding='utf-8')
                    return SimpleNamespace(ok=_ok, reason_code='AGENT_STREAM_INTERRUPTED', assistant_text=_text)
                with patch('udh.discovery.discovery_flow.InferenceGateway.start'), mock_pi(side_effect=fake_pi,
                ):
                    with self.assertRaises(DiscoveryFlowError) as ctx:
                        flow.discover(s['session_id'], s['revision'])
                self.assertEqual(ctx.exception.reason_code, exp_code)
                self.assertEqual(ctx.exception.http_status, exp_status)
                self.assertEqual(ctx.exception.retry_after_seconds, exp_ra)
                if not ok:
                    self.assertIn(f"AGENT_STREAM_INTERRUPTED; gateway={audit_entry['verdict']}", str(ctx.exception))
