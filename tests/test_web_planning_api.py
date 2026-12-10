"""Exercita as rotas de planos e runs gerenciados pelo dispatcher HTTP."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_ticket_persistence import approved, identity
from tests.test_openapi_contract import OPENAPI_PATH, _assert_matches_schema, _load_json_strict
from tests import test_plan_orchestrator as orchestrator_fixtures
from tests import test_web_discovery_and_specs_api as discovery_fixtures
from udh.adapters import AgentExecutionResult
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.delivery.smoke import SmokeCheck
from udh.execution.handoff import init_core_worktree
from udh.execution.runtime import ContainerResult
from udh.planning.plan_orchestrator import PlanOrchestrationError
from udh.web.routes_planning import _stub_gateway
from udh.web.server import GuidedWebServer


class WebPlanningApiTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.trust = TrustStore(self.root / 'trust')
        self.core = CoreService(SQLiteStore(self.root / 'core.db'))
        self.core.initialize(schema_version=13)
        self.app = self.server()

    def server(self, **options):
        app = GuidedWebServer(core_service=self.core, trust_store=self.trust, port=8000, **options)
        self.addCleanup(app.stop)
        return app

    def request(self, method, path, body=None, *, status=200, token=True, schema=None):
        raw = b'' if body is None else json.dumps(body).encode()
        host = f'127.0.0.1:{self.app.port}'
        auth = f'X-UDH-Token: {self.app.session_token}\r\n' if token else ''
        headers = (f'{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                   f'Sec-Fetch-Site: same-origin\r\n{auth}Content-Length: {len(raw)}\r\n'
                   'Connection: close\r\n\r\n')
        handler = discovery_fixtures._MemoryHandler(
            headers.encode() + raw, ('127.0.0.1', 41234), SimpleNamespace(app=self.app),
        )
        metadata, _, content = handler.response.partition(b'\r\n\r\n')
        result = json.loads(content)
        self.assertEqual(int(metadata.split()[1]), status, result)
        if schema is not None:
            doc = _load_json_strict(OPENAPI_PATH)
            _assert_matches_schema(self, doc, result, doc['components']['schemas'][schema])
        return result

    def init_plan(self, change='A.legacy'):
        spec = {**approved(), 'change_id': change}
        self.core.approve_ticket_input(spec)
        ref = identity(spec)
        plan = self.core.materialize_ticket_plan(ref, expected_revision=1)
        self.core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=plan['plan_sha256'])
        return {key: value for key, value in ref.items() if key != 'change_id'}, plan

    def test_routes_preserve_legacy_ids_and_paginate_heads(self):
        self.request('GET', '/api/plans', status=401, token=False)
        self.init_plan('approve-input')
        self.init_plan()
        first = self.request('GET', '/api/plans?limit=1')
        self.assertEqual(first['plans'][0]['change_id'], 'A.legacy')
        second = self.request('GET', '/api/plans?limit=1&after_change_id=' + first['next_after_change_id'])
        self.assertEqual(second['plans'][0]['change_id'], 'approve-input')
        self.assertIsNone(second['next_after_change_id'])
        self.assertEqual(self.request('GET', '/api/plans/approve-input')['plan']['change_id'], 'approve-input')
        self.assertEqual(self.request('GET', '/api/plans/A.legacy/head')['head']['revision'], 1)
        self.assertEqual(self.request('GET', '/api/plans/absent', status=404)['reason_code'], 'PLAN_NOT_FOUND')
        self.assertEqual(self.request('GET', '/api/plans?limit=1&limit=2', status=400)['reason_code'],
                         'INVALID_QUERY')

    def test_plan_mutations_preserve_revision_and_separate_schema_errors(self):
        spec = approved()
        self.core.approve_ticket_input(spec)
        ref = {key: value for key, value in identity(spec).items() if key != 'change_id'}
        base = '/api/plans/change-5'
        invalid = {**ref, 'expected_revision': 1, 'proposal': {'unknown': True}}
        self.assertEqual(self.request('POST', base + '/materialize', invalid, status=400)['reason_code'],
                         'INVALID_TICKET_PLAN')
        plan = self.request('POST', base + '/materialize', {**ref, 'expected_revision': 1})
        digest = plan['plan_sha256']
        self.request('POST', base + '/reconcile', {**ref, 'expected_revision': 2, 'plan_sha256': digest},
                     status=409)
        self.request('POST', base + '/reconcile', {**ref, 'expected_revision': 1, 'plan_sha256': digest})
        payload = {**ref, 'approval_revision': 1, 'plan_sha256': digest,
                   'request_id': 'managed-a', 'mode': 'STANDARD'}
        run = self.request('POST', base + '/tickets/A/runs', payload, status=201)['run']
        self.assertEqual(run['revision'], 0)
        self.assertEqual(self.request('POST', base + '/tickets/A/runs', payload, status=201)['run'], run)
        self.assertEqual(self.request('GET', '/api/runs/' + run['run_id'] + '/contract'),
                         {'contract': None, 'contract_sha256': None})
        self.request('GET', '/api/runs/' + str(uuid4()) + '/contract', status=404)
        self.core = CoreService(SQLiteStore(self.root / 'old.db'))
        self.core.initialize(schema_version=4)
        self.app = self.server()
        self.assertEqual(self.request('GET', '/api/plans', status=409)['reason_code'], 'PLAN_SCHEMA_REQUIRED')

    def test_snapshot_error_redacts_protected_text_from_legacy_data(self):
        self.app = self.server()
        # O token sintético também tem formato de identificador aceito no Core legado.
        protected = self.app.session_token
        spec = {**approved(), 'tasks': {protected: ['C1']}, 'task_details': {
            protected: {'mode': 'direct', 'objective': 'Tarefa de teste', 'checks': ['Conferir'], 'depends_on': []},
        }}
        ref = identity(spec)
        self.core.approve_ticket_input(spec)
        digest = self.core.materialize_ticket_plan(ref, expected_revision=1)['plan_sha256']
        self.core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=digest)
        result = self.request('GET', '/api/plans/change-5/snapshot?spec_version=1&spec_sha256=' + ref['spec_sha256']
                              + '&approval_revision=1&plan_sha256=' + digest, status=409)
        self.assertEqual(result['reason_code'], 'STATE_CONFLICT')
        self.assertNotIn(protected, json.dumps(result))

    def terminal(self, job):
        manager = self.app.job_manager
        with manager._cond:
            self.assertTrue(manager._cond.wait_for(
                lambda: manager.get_job(job['job_id'])['status'] in ('SUCCEEDED', 'CANCELLED', 'FAILED'),
                timeout=10,
            ))
        return self.request('GET', '/api/jobs/' + job['job_id'], schema='JobResponse')['job']

    def test_approves_structured_input_only_after_discovery_handoff(self):
        fixture = discovery_fixtures.WebDiscoveryAndSpecsApiTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        base, draft = fixture.pending_draft()
        self.app, self.core = fixture.app, fixture.core
        spec = approved()
        body = {'session_id': draft['session_id'], 'tasks': spec['tasks'], 'task_details': spec['task_details']}
        route = '/api/plans/approve-input'
        with patch('udh.discovery.spec_handoff._invoke', side_effect=fixture.cli_success):
            diagnostic = fixture.terminal(fixture.job('/api/specs/validate', fixture.validation_body()))
            self.assertTrue(diagnostic['result']['valid'])
            self.assertEqual(self.request('POST', route, body, status=409)['reason_code'], 'PLAN_INPUT_NOT_READY')
            confirmed = fixture.request('POST', base + '/approve', {
                'expected_revision': draft['revision'], 'snapshot_sha256': draft['snapshot_sha256'],
                'approval_ref': 'humano',
            })['session']
            self.request('POST', route, body, status=409)
            handoff = fixture.terminal(fixture.job(base + '/handoff', {
                'expected_revision': confirmed['revision'], 'request_id': 'handoff',
            }))['result']['session']
        head = self.request('POST', route, body, schema='PlanHeadResponse')['head']
        self.assertEqual(head['spec_version'], handoff['approval']['revision'])
        self.assertEqual(head['spec_sha256'], handoff['handoff']['snapshot_sha256'])
        self.request('POST', route, {**body, 'source_dir': '/tmp/indevido'}, status=400)
        self.request('POST', route, body, status=409)
        self.request('POST', route, {**body, 'session_id': str(uuid4())}, status=404)

    def planning_server(self, **options):
        ws = self.root / 'workspace'
        ws.mkdir(exist_ok=True)
        git_dir = self.root / 'git'
        if not git_dir.exists():
            (ws / 'app.py').write_text('# base\n', encoding='utf-8')
            init_core_worktree(git_dir, ws, initial_message='udh: base HTTP')
        self.app = self.server(
            workspace_dir=ws, git_dir=git_dir, plan_gateway_config_factory=_stub_gateway,
            integrated_at_version='sha256:' + 'a' * 64, integrated_at_manifest_sha256='b' * 64,
            trusted_smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
            **options,
        )
        return ws, git_dir

    def test_trusted_git_configuration_rejects_overlap_symlinks_and_missing_seal(self):
        ws, git_dir = self.planning_server()
        link = self.root / 'git-link'
        link.symlink_to(git_dir, target_is_directory=True)
        invalid_git = self.root / 'invalid-git'
        invalid_git.mkdir()
        (invalid_git / 'HEAD').touch()
        (invalid_git / 'objects').mkdir()
        (invalid_git / 'refs').mkdir()
        for options in ({'git_dir': git_dir}, {'workspace_dir': ws, 'git_dir': ws},
                        {'workspace_dir': ws, 'git_dir': link},
                        {'workspace_dir': ws, 'git_dir': self.trust.root},
                        {'workspace_dir': ws, 'git_dir': invalid_git},
                        {'workspace_dir': ws, 'git_dir': self.root},
                        {'workspace_dir': ws, 'integrated_at_version': 'sha256:' + 'a' * 64}):
            with self.subTest(options=options), self.assertRaises(CoreError):
                self.server(**options)
        ref, plan = self.init_plan()
        request = {**ref, 'approval_revision': 1, 'plan_sha256': plan['plan_sha256'], 'request_id': 'next'}
        path = '/api/plans/A.legacy/run-next'
        self.app = self.server(workspace_dir=ws)
        self.assertEqual(self.request('POST', path, request, status=409)['reason_code'], 'GIT_DIR_UNCONFIGURED')
        self.app = self.server(workspace_dir=ws, git_dir=git_dir)
        self.assertEqual(self.request('POST', path, request, status=409)['reason_code'],
                         'PLAN_ORCHESTRATION_UNCONFIGURED')

    def test_git_configuration_rejects_metadata_and_object_database_redirects(self):
        ws, git_dir = self.planning_server()
        for redirect in (git_dir / 'commondir', git_dir / 'objects' / 'info' / 'alternates'):
            redirect.write_text(str(self.trust.root) + '\n', encoding='utf-8')
            try:
                with self.subTest(redirect=redirect.name), self.assertRaises(CoreError):
                    self.server(workspace_dir=ws, git_dir=git_dir)
            finally:
                redirect.unlink()

    def test_plan_jobs_serialize_with_promote_and_preserve_cancel_semantics(self):
        ref, plan = self.init_plan()
        self.planning_server()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        path = '/api/plans/A.legacy/run-next'
        request = {**ref, 'approval_revision': 1, 'plan_sha256': plan['plan_sha256'], 'request_id': 'active'}
        run = self.core.create('legacy', 'v1', 'legacy')
        result = {
            'status': 'PLAN_BLOCKED', 'change_id': 'A.legacy', **ref,
            'approval_revision': 1, 'plan_sha256': request['plan_sha256'], 'reason_code': 'STATE_CONFLICT',
            'requires_independent_review': False, 'ticket_id': None, 'run_id': None, 'run_revision': None,
            'adapter': None, 'attempts': [], 'at_evidence_id': None, 'at_evidence_sha256': None,
            'integration_run_id': None, 'integration_run_revision': None, 'artifact_digest': None,
            'commit_sha': None, 'f05_evidence_id': None, 'smoke_evidence_id': None, 'delivery': None,
            'explanation': None,
        }

        def execute(*_, **__):
            entered.set()
            self.assertTrue(release.wait(8))
            return SimpleNamespace(to_dict=lambda: result)

        with patch('udh.web.routes_planning.PlanOrchestrator.run_next', side_effect=execute) as step:
            active = self.request('POST', path, request, status=202)['job']
            self.assertTrue(entered.wait(8))
            replay = self.request('POST', path, request, status=202)['job']
            self.assertEqual(replay['job_id'], active['job_id'])
            self.request('POST', path, {**request, 'approval_revision': 2}, status=409)
            busy = self.request('POST', '/api/runs/' + run.run_id + '/promote', {'request_id': 'promote'}, status=409)
            self.assertEqual(busy['reason_code'], 'WORKSPACE_BUSY')
            waiting = self.request('POST', path, {**request, 'request_id': 'waiting'}, status=202)['job']
            for job in (waiting, active):
                self.request('POST', '/api/jobs/' + job['job_id'] + '/cancel')
            release.set()
            self.assertEqual(self.terminal(waiting)['status'], 'CANCELLED')
            finished = self.terminal(active)
            self.assertTrue(finished['cancel_requested'])
            self.assertEqual(finished['status'], 'SUCCEEDED')
            self.assertEqual(finished['result']['status'], 'PLAN_BLOCKED')
            step.assert_called_once()
        self.request('POST', '/api/jobs', {'kind': 'PLAN_RUN_NEXT', 'request_id': 'generic'}, status=400)
        listed = self.request('GET', '/api/jobs?kind=PLAN_RUN_NEXT')['jobs']
        self.assertEqual({job['job_id'] for job in listed}, {active['job_id'], waiting['job_id']})
        self.assertTrue(any(item['job_kind'] == 'PLAN_RUN_NEXT'
                            for item in self.request('GET', '/api/events')['events']))
        with patch('udh.web.routes_planning.PlanOrchestrator.run_next',
                   side_effect=PlanOrchestrationError('arquivo interno em ' + str(self.root))):
            job = self.request('POST', path, {**request, 'request_id': 'failed'}, status=202)['job']
            terminal = self.terminal(job)
        self.assertEqual(terminal['error']['reason_code'], 'PLAN_EXECUTION_ERROR')
        self.assertNotIn(str(self.root), terminal['error']['error'])

    def test_cancelling_during_path_revalidation_prevents_step(self):
        ref, plan = self.init_plan()
        self.planning_server()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def revalidate():
            entered.set()
            self.assertTrue(release.wait(8))

        with (patch.object(self.app, 'validate_plan_paths', side_effect=revalidate),
              patch('udh.web.routes_planning.PlanOrchestrator.run_next') as step):
            job = self.request('POST', '/api/plans/A.legacy/run-next', {
                **ref, 'approval_revision': 1, 'plan_sha256': plan['plan_sha256'], 'request_id': 'cancel',
            }, status=202)['job']
            self.assertTrue(entered.wait(8))
            self.request('POST', '/api/jobs/' + job['job_id'] + '/cancel')
            release.set()
            self.assertEqual(self.terminal(job)['status'], 'CANCELLED')
            step.assert_not_called()

    def test_review_context_bounds_document_queries_and_labels_untrusted_text(self):
        run = self.core.create('legacy', '1', 'run-docs')
        docs = self.root / 'docs'
        docs.mkdir()
        (docs / 'guide.md').write_text('Guia do projeto\n', encoding='utf-8')
        self.app = self.server(docs_root=docs)
        path = '/api/runs/' + run.run_id + '/review-context'
        self.request('POST', path, {'queries': [{'rel_path': 'guide.md', 'line_end': 1 << 63}]}, status=400)
        result = self.request('POST', path, {'queries': [{'rel_path': 'guide.md'}]},
                              schema='ManagedTicketReviewContextResponse')
        self.assertEqual(result['context']['documents'][0]['trust_boundary']['trust_level'], 'untrusted')

    def test_http_orchestrator_requires_same_generation_context_and_advances_to_delivery(self):
        spec = orchestrator_fixtures._two_ticket_spec()
        ref = identity(spec)
        change = ref['change_id']
        fields = {key: value for key, value in ref.items() if key != 'change_id'}
        base = '/api/plans/' + change
        self.core.approve_ticket_input(spec)
        plan = self.request('POST', base + '/materialize', {**fields, 'expected_revision': 1},
                            schema='TicketPlanResponse')
        digest = plan['plan_sha256']
        self.request('POST', base + '/reconcile', {**fields, 'expected_revision': 1, 'plan_sha256': digest})
        body = {**fields, 'approval_revision': 1, 'plan_sha256': digest}

        at, manifest = orchestrator_fixtures._seal_suite(
            self.trust, self.root, 'plan_http',
            'import unittest\nclass TicketTests(unittest.TestCase):\n    def test_ok(self): pass\n',
        )
        test_id = 'test_plan_http.TicketTests.test_ok'
        runs = {}
        for ticket, criteria in spec['tasks'].items():
            run = self.request('POST', f'{base}/tickets/{ticket}/runs', {
                **body, 'request_id': 'run-' + ticket, 'mode': 'STANDARD',
            }, status=201, schema='CreateRunResponse')['run']
            runs[ticket] = '/api/runs/' + run['run_id']
            contexts = ['summary'] if ticket == 'T2' else []
            registered = self.request('POST', runs[ticket] + '/contract', {
                'expected_revision': 0, 'contract': {
                    'approval_ref': 'approved-' + ticket, 'at_version': at['at_version'],
                    'at_manifest_sha256': manifest, 'context_ids': contexts, 'allowed_context_ids': contexts,
                    'unresolved_gaps': [],
                    'coverage': [{'task_id': ticket, 'criterion_id': criteria[0], 'test_ids': [test_id]}],
                },
            }, schema='ManagedTicketContractResponse')
            self.assertEqual(self.request('GET', runs[ticket] + '/contract',
                                          schema='ManagedTicketContractReadResponse'), registered)
            handoff = self.request('GET', runs[ticket] + '/handoff-context', status=409)
            self.assertEqual(handoff['reason_code'], 'HANDOFF_PRECONDITION_FAILED')
        query = '&'.join(f'{key}={value}' for key, value in body.items())
        snapshot = self.request('GET', base + '/snapshot?' + query, schema='PlanSnapshotResponse')['snapshot']
        self.assertEqual(snapshot['tickets'][1]['ticket']['depends_on'], ['T1'])

        self.planning_server()
        ws, git_dir = self.app.workspace_dir, self.app.git_dir
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test_id]),
        )
        smoke = (SmokeCheck(name='home', method='GET', path='/', expected_status=200),)
        contexts = {'T2': {'summary': {'kind': 'spec-summary', 'ref_sha256': 'f' * 64, 'summary': 'Notas aprovadas.'}}}
        generation = (change, ref['spec_version'], ref['spec_sha256'], 1, digest)

        def configured(refs):
            self.app = self.server(
                workspace_dir=ws, git_dir=git_dir, runtime_manager=runtime,
                doctor_env_probes=orchestrator_fixtures._ready_probes(),
                plan_gateway_config_factory=_stub_gateway, plan_context_refs=refs,
                integrated_at_version=at['at_version'], integrated_at_manifest_sha256=manifest,
                trusted_smoke_checks=smoke,
            )
            self.app.smoke_runner = orchestrator_fixtures._RecordingSmokeRunner(
                core_service=self.core, trust_store=self.trust,
            )

        def agent(name):
            def run(**_):
                (ws / 'app.py').write_text(f'# {name}\n', encoding='utf-8')
                (ws / 'README.txt').write_text('Notas\n', encoding='utf-8')
                (ws / 'udh_app.json').write_text(json.dumps({
                    'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                    'ready_path': '/health', 'docs_files': ['README.txt'],
                }), encoding='utf-8')
                return AgentExecutionResult(
                    name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return run

        def next_step(key):
            job = self.request('POST', base + '/run-next', {**body, 'request_id': key},
                               status=202, schema='JobResponse')['job']
            terminal = self.terminal(job)
            self.assertEqual(terminal['status'], 'SUCCEEDED', terminal['error'])
            return terminal['result']

        def approve(ticket, result):
            url = runs[ticket]
            review_body = {
                'expected_revision': result['run_revision'], 'request_id': 'review-' + ticket,
                'at_evidence_id': result['at_evidence_id'], 'independent_context': True,
                'review_context_ref': 'independent', 'confirmation_ref': 'human', 'findings': [],
            }
            self.request('POST', url + '/review-context', {}, schema='ManagedTicketReviewContextResponse')
            self.request('POST', url + '/reviews', {**review_body, 'independent_context': False}, status=409)
            self.request('POST', url + '/reviews', {**review_body, 'at_evidence_id': str(uuid4())}, status=409)
            self.request('POST', url + '/reviews', {
                key: value for key, value in review_body.items() if key != 'confirmation_ref'
            }, status=400)
            review = self.request('POST', url + '/reviews', review_body, schema='ManagedTicketReviewResponse')['review']
            self.assertEqual(self.request('POST', url + '/reviews', review_body)['review'], review)
            accept_body = {
                'expected_revision': result['run_revision'], 'request_id': 'accept-' + ticket,
                'at_evidence_id': result['at_evidence_id'], 'review_evidence_id': review['evidence_id'],
            }
            if ticket == 'T1':
                evidences = self.core.show(result['run_id']).evidence_refs
                for evidence in evidences:
                    if evidence.evidence_id not in (result['at_evidence_id'], review['evidence_id']):
                        continue
                    saved_path = self.trust.root / evidence.summary_ref
                    original = saved_path.read_bytes()
                    original_mode = saved_path.stat().st_mode & 0o777
                    saved_path.chmod(0o600)
                    try:
                        saved_path.write_bytes(original + b' ')
                        denied = self.request('POST', url + '/accept', accept_body, status=409)
                        self.assertEqual(denied['reason_code'], 'EVIDENCE_INTEGRITY_VIOLATION')
                    finally:
                        saved_path.write_bytes(original)
                        saved_path.chmod(original_mode)
            accepted = self.request('POST', url + '/accept', accept_body, schema='ManagedTicketAcceptResponse')
            self.assertEqual(self.request('POST', url + '/accept', accept_body), accepted)
            self.assertEqual(self.request('GET', url + '/attempts', schema='ManagedTicketAttemptsResponse')
                             ['attempts'][0]['outcome'], 'VERIFIED_PASS')

        configured({(*generation[:3], 2, digest): contexts})
        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent('pi')),
              patch('udh.planning.plan_orchestrator.OpenCodeAdapter.run', side_effect=agent('opencode'))):
            first = next_step('first')
            self.assertEqual(first['status'], 'AWAITING_INDEPENDENT_REVIEW')
            approve('T1', first)
            denied = next_step('wrong-generation')
            self.assertEqual((denied['status'], denied['reason_code']), ('PLAN_BLOCKED', 'HANDOFF_CONTEXT_DENIED'))
            self.assertEqual(self.core.show(runs['T2'].rsplit('/', 1)[1]).revision, 0)
            self.app.stop()
            configured({generation: contexts})
            second = next_step('second')
            self.assertEqual(second['status'], 'AWAITING_INDEPENDENT_REVIEW')
            approve('T2', second)
            final = next_step('integration')
        self.assertEqual(final['status'], 'READY_FOR_DELIVERY')
        self.assertTrue(final['f05_evidence_id'])
        self.assertTrue(final['smoke_evidence_id'])
        query = '&'.join(f'{key}={value}' for key, value in body.items() if key != 'plan_sha256')
        linked = self.request('GET', base + '/integration-run?' + query, schema='PlanIntegrationRunResponse')
        self.assertEqual(linked['integration']['integration_run_id'], final['integration_run_id'])
