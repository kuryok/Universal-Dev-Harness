"""Exercita as rotas de planos e runs gerenciados pelo dispatcher HTTP."""

import json
from pathlib import Path
import subprocess
import sys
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
from udh.execution.handoff import HandoffError, _run_git_core, init_core_worktree
from udh.execution.runtime import ContainerResult
from udh.planning.plan_orchestrator import PlanOrchestrationError
from udh.web.routes_planning import _stub_gateway
from udh.web.server import GuidedWebServer, MAX_UI_BODY_BYTES

_UNSET = object()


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

    def request(self, method, path, body=None, *, status=200, token=True, schema=None,
                raw_body=None, host=None, origin=_UNSET, sec_fetch_site='same-origin', token_value=None):
        raw = raw_body if raw_body is not None else (b'' if body is None else json.dumps(body).encode())
        host_header = host or f'127.0.0.1:{self.app.port}'
        origin_header = '' if origin is None else (
            f'Origin: http://{host_header}\r\n' if origin is _UNSET else f'Origin: {origin}\r\n'
        )
        sfs_header = f'Sec-Fetch-Site: {sec_fetch_site}\r\n' if sec_fetch_site is not None else ''
        effective_token = self.app.session_token if token_value is None else token_value
        auth = f'X-UDH-Token: {effective_token}\r\n' if token else ''
        headers = (f'{method} {path} HTTP/1.1\r\nHost: {host_header}\r\n{origin_header}'
                   f'{sfs_header}{auth}Content-Length: {len(raw)}\r\n'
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

    def _prepare_managed_two_ticket_plan(self, change_id='change-6-orch', *, spec_version='1',
                                         spec_sha256=None, at_suite=None):
        sha = spec_sha256 or ('1' * 64)
        spec = {**orchestrator_fixtures._two_ticket_spec(spec_version=spec_version, spec_sha256=sha), 'change_id': change_id}
        ref = identity(spec)
        fields = {key: value for key, value in ref.items() if key != 'change_id'}
        base = '/api/plans/' + change_id
        self.core.approve_ticket_input(spec)
        plan = self.request('POST', base + '/materialize', {**fields, 'expected_revision': 1},
                            schema='TicketPlanResponse')
        digest = plan['plan_sha256']
        self.request('POST', base + '/reconcile', {**fields, 'expected_revision': 1, 'plan_sha256': digest})
        body = {**fields, 'approval_revision': 1, 'plan_sha256': digest}

        if at_suite is None:
            at, manifest = orchestrator_fixtures._seal_suite(
                self.trust, self.root, f'plan_http_{change_id.replace("-", "_")}',
                'import unittest\nclass TicketTests(unittest.TestCase):\n    def test_ok(self): pass\n',
            )
            test_id = f'test_plan_http_{change_id.replace("-", "_")}.TicketTests.test_ok'
        else:
            at, manifest, test_id = at_suite
        runs = {}
        for ticket, criteria in spec['tasks'].items():
            run = self.request('POST', f'{base}/tickets/{ticket}/runs', {
                **body, 'request_id': f'run-{change_id}-{ticket}', 'mode': 'STANDARD',
            }, status=201, schema='CreateRunResponse')['run']
            runs[ticket] = '/api/runs/' + run['run_id']
            contexts = ['summary'] if ticket == 'T2' else []
            self.request('POST', runs[ticket] + '/contract', {
                'expected_revision': 0, 'contract': {
                    'approval_ref': f'approved-{change_id}-{ticket}', 'at_version': at['at_version'],
                    'at_manifest_sha256': manifest, 'context_ids': contexts, 'allowed_context_ids': contexts,
                    'unresolved_gaps': [],
                    'coverage': [{'task_id': ticket, 'criterion_id': criteria[0], 'test_ids': [test_id]}],
                },
            }, schema='ManagedTicketContractResponse')
        generation = (change_id, ref['spec_version'], ref['spec_sha256'], 1, digest)
        contexts = {'T2': {'summary': {'kind': 'spec-summary', 'ref_sha256': 'f' * 64, 'summary': f'Notas {change_id}.'}}}
        return base, body, runs, at, manifest, test_id, generation, contexts

    def _approve_ticket_via_http(self, run_url, ticket, result):
        review_body = {
            'expected_revision': result['run_revision'], 'request_id': f'review-{result["change_id"]}-{ticket}',
            'at_evidence_id': result['at_evidence_id'], 'independent_context': True,
            'review_context_ref': 'independent', 'confirmation_ref': 'human', 'findings': [],
        }
        review = self.request('POST', run_url + '/reviews', review_body, schema='ManagedTicketReviewResponse')['review']
        accept_body = {
            'expected_revision': result['run_revision'], 'request_id': f'accept-{result["change_id"]}-{ticket}',
            'at_evidence_id': result['at_evidence_id'], 'review_evidence_id': review['evidence_id'],
        }
        self.request('POST', run_url + '/accept', accept_body, schema='ManagedTicketAcceptResponse')

    def _configure_managed_server(self, ws, git_dir, runtime, at, manifest, refs, *,
                                  managed_local_git=True, session_token=None):
        smoke = (SmokeCheck(name='home', method='GET', path='/', expected_status=200),)
        kwargs = {}
        if session_token is not None:
            kwargs['session_token'] = session_token
        self.app = self.server(
            workspace_dir=ws, git_dir=git_dir, runtime_manager=runtime,
            doctor_env_probes=orchestrator_fixtures._ready_probes(),
            plan_gateway_config_factory=_stub_gateway, plan_context_refs=refs,
            integrated_at_version=at['at_version'], integrated_at_manifest_sha256=manifest,
            trusted_smoke_checks=smoke, managed_local_git=managed_local_git, **kwargs,
        )
        self.app.smoke_runner = orchestrator_fixtures._RecordingSmokeRunner(
            core_service=self.core, trust_store=self.trust,
        )

    def test_managed_local_git_startup_validation_and_disabled_mode(self):
        self.assertIs(self.app.managed_local_git, False)
        ws, git_dir = self.planning_server()
        self.assertIs(self.app.managed_local_git, False)

        for bad_flag in (None, 1, 0, 'true', []):
            with self.subTest(bad_flag=repr(bad_flag)), self.assertRaises(CoreError):
                self.server(workspace_dir=ws, git_dir=git_dir, managed_local_git=bad_flag)
        for missing_paths in (
            {'managed_local_git': True},
            {'workspace_dir': ws, 'managed_local_git': True},
            {'git_dir': git_dir, 'managed_local_git': True},
        ):
            with self.subTest(missing_paths=missing_paths), self.assertRaises(CoreError):
                self.server(**missing_paths)

        ref, plan = self.init_plan()
        body = {**ref, 'approval_revision': 1, 'plan_sha256': plan['plan_sha256']}
        query = '&'.join(f'{k}={v}' for k, v in body.items())
        self.assertTrue(self.app.workspace_operation_lock.acquire(blocking=False))
        try:
            self.assertEqual(
                self.request('GET', f'/api/plans/A.legacy/git?{query}', status=409)['reason_code'],
                'MANAGED_LOCAL_GIT_DISABLED',
            )
            for action in ('promote', 'abandon'):
                self.assertEqual(
                    self.request('POST', f'/api/plans/A.legacy/git/{action}', body, status=409)['reason_code'],
                    'MANAGED_LOCAL_GIT_DISABLED',
                )
        finally:
            self.app.workspace_operation_lock.release()

        # Checagens defensivas caso atributos fiquem ausentes após o startup
        self.app = self.server(workspace_dir=ws, git_dir=git_dir, managed_local_git=True)
        self.app.workspace_dir = None
        self.assertEqual(
            self.request('GET', f'/api/plans/A.legacy/git?{query}', status=409)['reason_code'],
            'WORKSPACE_UNCONFIGURED',
        )
        self.app.workspace_dir = ws
        self.app.git_dir = None
        self.assertEqual(
            self.request('POST', '/api/plans/A.legacy/git/promote', body, status=409)['reason_code'],
            'GIT_DIR_UNCONFIGURED',
        )

        # Modo desligado preserva PLAN_RUN_NEXT não gerenciado (recusa branch gerenciada ativa)
        base_url, step_body, _, at, manifest, test_id, gen, ctxs = self._prepare_managed_two_ticket_plan('P-off')
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test_id]),
        )
        self._configure_managed_server(ws, git_dir, runtime, at, manifest, {gen: ctxs}, managed_local_git=True)

        def agent_edit(**_):
            (ws / 'app.py').write_text('# active branch\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent_edit)):
            j1 = self.request('POST', f'{base_url}/run-next', {**step_body, 'request_id': 'off-1'}, status=202)['job']
            self.assertEqual(self.terminal(j1)['status'], 'SUCCEEDED')
        self.app.stop()

        self._configure_managed_server(ws, git_dir, runtime, at, manifest, {gen: ctxs}, managed_local_git=False)
        j2 = self.request('POST', f'{base_url}/run-next', {**step_body, 'request_id': 'off-2'}, status=202)['job']
        term2 = self.terminal(j2)
        self.assertEqual(term2['status'], 'FAILED')
        self.assertEqual(term2['error']['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')
        serialized = json.dumps(term2)
        self.assertNotIn(str(git_dir), serialized)
        self.assertNotIn(str(ws), serialized)
        self.assertNotIn(self.app.session_token, serialized)

    def test_managed_local_git_http_lifecycle_promote_and_idempotency(self):
        ws, git_dir = self.planning_server()
        base, body, runs, at, manifest, test_id, gen, ctxs = self._prepare_managed_two_ticket_plan('P-promo')
        query = '&'.join(f'{k}={v}' for k, v in body.items())
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test_id]),
        )
        self._configure_managed_server(ws, git_dir, runtime, at, manifest, {gen: ctxs}, managed_local_git=True)

        not_started = self.request('GET', f'{base}/git?{query}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(not_started['state'], 'NOT_STARTED')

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

        def next_step(req_id):
            job = self.request('POST', f'{base}/run-next', {**body, 'request_id': req_id},
                               status=202, schema='JobResponse')['job']
            term = self.terminal(job)
            self.assertEqual(term['status'], 'SUCCEEDED', term['error'])
            return term['result']

        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent('pi')),
              patch('udh.planning.plan_orchestrator.OpenCodeAdapter.run', side_effect=agent('opencode'))):
            r1 = next_step('p-t1')
            self._approve_ticket_via_http(runs['T1'], 'T1', r1)

            active = self.request('GET', f'{base}/git?{query}', schema='PlanGitStatusResponse')['git_status']
            self.assertEqual(active['state'], 'ACTIVE')
            self.assertTrue(active['commits'])
            self.assertTrue(active['changed_files'])
            self.assertIs(active['worktree_clean'], True)
            origin_sha = _run_git_core(git_dir, ws, ['rev-parse', active['origin_ref']]).stdout.strip()
            self.assertEqual(origin_sha, active['base_commit_sha'])

            r2 = next_step('p-t2')
            self._approve_ticket_via_http(runs['T2'], 'T2', r2)
            final = next_step('p-int')
        self.assertEqual(final['status'], 'READY_FOR_DELIVERY')

        # Recusa promover antes de deliver
        self.assertEqual(
            self.request('POST', f'{base}/git/promote', body, status=409)['reason_code'],
            'STATE_CONFLICT',
        )

        self.request('POST', f"/api/runs/{final['integration_run_id']}/deliver", {
            'expected_revision': final['integration_run_revision'], 'request_id': 'deliver-p-promo',
        }, schema='DeliverResponse')

        promo1 = self.request('POST', f'{base}/git/promote', body, schema='PlanGitPromotionResponse')['promotion']
        self.assertEqual(promo1['status'], 'PROMOTED')
        self.assertEqual(promo1['reason_code'], 'PLAN_BRANCH_PROMOTED')
        self.assertIs(promo1['already_promoted'], False)
        self.assertEqual(
            _run_git_core(git_dir, ws, ['symbolic-ref', '-q', 'HEAD']).stdout.strip(),
            promo1['origin_ref'],
        )
        self.assertEqual(
            _run_git_core(git_dir, ws, ['rev-parse', promo1['origin_ref']]).stdout.strip(),
            promo1['promoted_commit_sha'],
        )

        promo2 = self.request('POST', f'{base}/git/promote', body, schema='PlanGitPromotionResponse')['promotion']
        self.assertEqual(promo2['status'], 'ALREADY_PROMOTED')
        self.assertEqual(promo2['reason_code'], 'PLAN_BRANCH_ALREADY_PROMOTED')
        self.assertIs(promo2['already_promoted'], True)

        promoted_status = self.request('GET', f'{base}/git?{query}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(promoted_status['state'], 'PROMOTED')
        self.assertEqual(promoted_status['record_ref'], promo1['promoted_ref'])

        # Recusa reexecução de PLAN_RUN_NEXT no plano promovido
        re_job = self.request('POST', f'{base}/run-next', {**body, 'request_id': 'p-after-promo'}, status=202)['job']
        re_term = self.terminal(re_job)
        self.assertEqual(re_term['status'], 'FAILED')
        self.assertEqual(re_term['error']['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')

    def test_managed_local_git_http_abandon_blocks_other_and_unblocks_next_plan(self):
        ws, git_dir = self.planning_server()
        base1, body1, runs1, at, manifest, test1, gen1, ctxs1 = self._prepare_managed_two_ticket_plan('P1')
        base2, body2, _, _, _, _, gen2, ctxs2 = self._prepare_managed_two_ticket_plan(
            'P2', spec_version='2', spec_sha256='2' * 64, at_suite=(at, manifest, test1),
        )
        q1 = '&'.join(f'{k}={v}' for k, v in body1.items())
        q2 = '&'.join(f'{k}={v}' for k, v in body2.items())
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test1]),
        )
        self._configure_managed_server(
            ws, git_dir, runtime, at, manifest, {gen1: ctxs1, gen2: ctxs2}, managed_local_git=True,
        )

        def agent_edit(tag):
            def run(**_):
                (ws / 'app.py').write_text(f'# {tag}\n', encoding='utf-8')
                (ws / 'README.txt').write_text('Notas\n', encoding='utf-8')
                (ws / 'udh_app.json').write_text(json.dumps({
                    'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                    'ready_path': '/health', 'docs_files': ['README.txt'],
                }), encoding='utf-8')
                return AgentExecutionResult(
                    'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return run

        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent_edit('p1'))):
            j1 = self.request('POST', f'{base1}/run-next', {**body1, 'request_id': 'ab-p1'}, status=202)['job']
            self.assertEqual(self.terminal(j1)['status'], 'SUCCEEDED')

        st1 = self.request('GET', f'{base1}/git?{q1}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(st1['state'], 'ACTIVE')
        st2 = self.request('GET', f'{base2}/git?{q2}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(st2['state'], 'OTHER_PLAN_ACTIVE')

        ab1 = self.request('POST', f'{base1}/git/abandon', body1, schema='PlanGitAbandonmentResponse')['abandonment']
        self.assertEqual(ab1['status'], 'ABANDONED')
        self.assertEqual(ab1['reason_code'], 'PLAN_BRANCH_ABANDONED')
        self.assertIs(ab1['already_abandoned'], False)
        self.assertEqual(_run_git_core(git_dir, ws, ['symbolic-ref', '-q', 'HEAD']).stdout.strip(), ab1['origin_ref'])
        self.assertEqual(_run_git_core(git_dir, ws, ['rev-parse', 'HEAD']).stdout.strip(), ab1['base_commit_sha'])
        self.assertEqual(
            _run_git_core(git_dir, ws, ['rev-parse', ab1['abandoned_ref']]).stdout.strip(),
            ab1['abandoned_commit_sha'],
        )
        # SQLite de P1 permanece intacto
        self.assertEqual(self.core.show(runs1['T1'].rsplit('/', 1)[1]).state, 'DONE')

        ab2 = self.request('POST', f'{base1}/git/abandon', body1, schema='PlanGitAbandonmentResponse')['abandonment']
        self.assertEqual(ab2['status'], 'ALREADY_ABANDONED')
        self.assertEqual(ab2['reason_code'], 'PLAN_BRANCH_ALREADY_ABANDONED')
        self.assertIs(ab2['already_abandoned'], True)

        st1_ab = self.request('GET', f'{base1}/git?{q1}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(st1_ab['state'], 'ABANDONED')
        self.assertEqual(st1_ab['record_ref'], ab1['abandoned_ref'])

        # Recusa promoção ou reabertura de P1
        self.assertEqual(self.request('POST', f'{base1}/git/promote', body1, status=409)['reason_code'], 'STATE_CONFLICT')
        re_p1 = self.request('POST', f'{base1}/run-next', {**body1, 'request_id': 'ab-p1-again'}, status=202)['job']
        self.assertEqual(self.terminal(re_p1)['error']['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')

        # P2 agora está desbloqueado para iniciar no mesmo workspace
        st2_free = self.request('GET', f'{base2}/git?{q2}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(st2_free['state'], 'NOT_STARTED')
        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent_edit('p2'))):
            j2 = self.request('POST', f'{base2}/run-next', {**body2, 'request_id': 'ab-p2'}, status=202)['job']
            self.assertEqual(self.terminal(j2)['status'], 'SUCCEEDED')
        st2_act = self.request('GET', f'{base2}/git?{q2}', schema='PlanGitStatusResponse')['git_status']
        self.assertEqual(st2_act['state'], 'ACTIVE')

    def test_managed_local_git_busy_in_process_and_cross_process_flock(self):
        ws, git_dir = self.planning_server()
        self.app = self.server(workspace_dir=ws, git_dir=git_dir, managed_local_git=True)
        base, body, _, at, manifest, test_id, gen, ctxs = self._prepare_managed_two_ticket_plan('P-busy')
        query = '&'.join(f'{k}={v}' for k, v in body.items())
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test_id]),
        )
        self._configure_managed_server(ws, git_dir, runtime, at, manifest, {gen: ctxs}, managed_local_git=True)

        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def hold_run_next(*_, **__):
            entered.set()
            self.assertTrue(release.wait(8))
            return SimpleNamespace(to_dict=lambda: {
                'status': 'PLAN_BLOCKED', 'change_id': 'P-busy', 'spec_version': body['spec_version'],
                'spec_sha256': body['spec_sha256'], 'approval_revision': 1, 'plan_sha256': body['plan_sha256'],
                'reason_code': 'STATE_CONFLICT', 'requires_independent_review': False,
                'ticket_id': None, 'run_id': None, 'run_revision': None, 'adapter': None, 'attempts': [],
                'at_evidence_id': None, 'at_evidence_sha256': None, 'integration_run_id': None,
                'integration_run_revision': None, 'artifact_digest': None, 'commit_sha': None,
                'f05_evidence_id': None, 'smoke_evidence_id': None, 'delivery': None, 'explanation': None,
            })

        with patch('udh.web.routes_planning.PlanOrchestrator.run_next', side_effect=hold_run_next):
            active = self.request('POST', f'{base}/run-next', {**body, 'request_id': 'busy-lock'}, status=202)['job']
            self.assertTrue(entered.wait(8))
            self.assertEqual(self.request('GET', f'{base}/git?{query}', status=409)['reason_code'], 'WORKSPACE_BUSY')
            self.assertEqual(self.request('POST', f'{base}/git/promote', body, status=409)['reason_code'], 'WORKSPACE_BUSY')
            self.assertEqual(self.request('POST', f'{base}/git/abandon', body, status=409)['reason_code'], 'WORKSPACE_BUSY')
            release.set()
            self.assertEqual(self.terminal(active)['status'], 'SUCCEEDED')

        # Disputa de flock com processo externo sobre git_dir
        with subprocess.Popen(
            [
                sys.executable, '-c',
                'import fcntl, os, sys; '
                'fd = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY); '
                'fcntl.flock(fd, fcntl.LOCK_EX); '
                'print("LOCKED", flush=True); '
                'sys.stdin.readline()',
                str(git_dir),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), 'LOCKED')
                for method, route, payload in (
                    ('GET', f'{base}/git?{query}', None),
                    ('POST', f'{base}/git/promote', body),
                    ('POST', f'{base}/git/abandon', body),
                ):
                    err = self.request(method, route, payload, status=409)
                    self.assertEqual(err['reason_code'], 'WORKSPACE_BUSY')
                    serialized = json.dumps(err)
                    self.assertNotIn(str(git_dir), serialized)
                    self.assertNotIn(str(ws), serialized)
                    self.assertNotIn(self.app.session_token, serialized)

                job_flock = self.request('POST', f'{base}/run-next', {**body, 'request_id': 'busy-flock'}, status=202)['job']
                term_flock = self.terminal(job_flock)
                self.assertEqual(term_flock['status'], 'FAILED')
                self.assertEqual(term_flock['error']['reason_code'], 'WORKSPACE_BUSY')
                self.assertNotIn(str(git_dir), json.dumps(term_flock))
            finally:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(timeout=5)

    def test_managed_local_git_security_b17_validation_legacy_id_schema_and_def04(self):
        ws, git_dir = self.planning_server()
        self.app = self.server(workspace_dir=ws, git_dir=git_dir, managed_local_git=True)
        fields, plan = self.init_plan('approve-input')
        body = {**fields, 'approval_revision': 1, 'plan_sha256': plan['plan_sha256']}
        at_leg, manifest_leg = orchestrator_fixtures._seal_suite(
            self.trust, self.root, 'legacy_approve_input',
            'import unittest\nclass TicketTests(unittest.TestCase):\n    def test_ok(self): pass\n',
        )
        test_leg = 'test_legacy_approve_input.TicketTests.test_ok'
        for ticket_id, criteria in approved()['tasks'].items():
            leg_run = self.request('POST', f'/api/plans/approve-input/tickets/{ticket_id}/runs', {
                **body, 'request_id': f'legacy-run-{ticket_id}', 'mode': 'STANDARD',
            }, status=201)['run']
            self.request('POST', f'/api/runs/{leg_run["run_id"]}/contract', {
                'expected_revision': 0, 'contract': {
                    'approval_ref': f'approved-legacy-{ticket_id}', 'at_version': at_leg['at_version'],
                    'at_manifest_sha256': manifest_leg, 'context_ids': [], 'allowed_context_ids': [],
                    'unresolved_gaps': [],
                    'coverage': [
                        {'task_id': ticket_id, 'criterion_id': crit, 'test_ids': [test_leg]}
                        for crit in criteria
                    ],
                },
            })
        query = '&'.join(f'{k}={v}' for k, v in body.items())

        # Compatibilidade com change_id literal approve-input
        self.assertEqual(
            self.request('GET', f'/api/plans/approve-input/git?{query}', schema='PlanGitStatusResponse')['git_status']['state'],
            'NOT_STARTED',
        )
        self.assertEqual(self.request('POST', '/api/plans/approve-input/git/promote', body, status=409)['reason_code'], 'STATE_CONFLICT')
        self.assertEqual(self.request('POST', '/api/plans/approve-input/git/abandon', body, status=409)['reason_code'], 'STATE_CONFLICT')

        # B1.7 e 405 nas 3 rotas
        routes = (
            ('GET', f'/api/plans/approve-input/git?{query}', None, ('POST', 'DELETE')),
            ('POST', '/api/plans/approve-input/git/promote', body, ('GET', 'PUT')),
            ('POST', '/api/plans/approve-input/git/abandon', body, ('GET', 'DELETE')),
        )
        for method, route, payload, wrong_methods in routes:
            self.request(method, route, payload, status=401, token=False)
            self.request(method, route, payload, status=403, token_value='wrong-token-123456')
            self.request(method, route, payload, status=403, origin='http://evil.example')
            self.request(method, route, payload, status=403, sec_fetch_site='cross-site')
            self.request(method, route, payload, status=421, host='evil.example:8000', origin='http://evil.example:8000')
            for wrong in wrong_methods:
                self.assertEqual(
                    self.request(wrong, route, payload, status=405)['reason_code'],
                    'METHOD_NOT_ALLOWED',
                )

        # Validação fechada GET /git
        for bad_q in (
            '/api/plans/approve-input/git',
            '/api/plans/approve-input/git?spec_version=1',
            f'/api/plans/approve-input/git?{query}&extra=1',
            f'/api/plans/approve-input/git?{query}&spec_version=1',
            '/api/plans/approve-input/git?spec_version=%20&spec_sha256=' + ('a' * 64) + '&approval_revision=1&plan_sha256=' + ('b' * 64),
            f'/api/plans/approve-input/git?spec_version=../bad&spec_sha256={fields["spec_sha256"]}&approval_revision=1&plan_sha256={plan["plan_sha256"]}',
            f'/api/plans/approve-input/git?spec_version=1&spec_sha256=bad&approval_revision=1&plan_sha256={plan["plan_sha256"]}',
            f'/api/plans/approve-input/git?spec_version=1&spec_sha256={fields["spec_sha256"]}&approval_revision=0&plan_sha256={plan["plan_sha256"]}',
            f'/api/plans/approve-input/git?spec_version=1&spec_sha256={fields["spec_sha256"]}&approval_revision=true&plan_sha256={plan["plan_sha256"]}',
            f'/api/plans/approve-input/git?spec_version=1&spec_sha256={fields["spec_sha256"]}&approval_revision={1 << 63}&plan_sha256={plan["plan_sha256"]}',
        ):
            self.assertEqual(self.request('GET', bad_q, status=400)['reason_code'], 'INVALID_QUERY', bad_q)

        # Validação fechada POST /git/promote e POST /git/abandon
        for action in ('promote', 'abandon'):
            route = f'/api/plans/approve-input/git/{action}'
            self.assertEqual(self.request('POST', f'{route}?extra=1', body, status=400)['reason_code'], 'INVALID_QUERY')
            self.assertEqual(
                self.request('POST', route, raw_body=b'{"spec_version":"1","spec_version":"2"}', status=400)['reason_code'],
                'INVALID_JSON',
            )
            self.assertEqual(self.request('POST', route, {**body, 'extra': 1}, status=400)['reason_code'], 'CORE_CONTRACT_ERROR')
            self.assertEqual(self.request('POST', route, {'spec_version': '1'}, status=400)['reason_code'], 'CORE_CONTRACT_ERROR')
            self.assertEqual(self.request('POST', route, {**body, 'approval_revision': True}, status=400)['reason_code'], 'CORE_CONTRACT_ERROR')
            self.assertEqual(self.request('POST', route, {**body, 'approval_revision': 0}, status=400)['reason_code'], 'CORE_CONTRACT_ERROR')
            self.assertEqual(self.request('POST', route, {**body, 'approval_revision': 1 << 63}, status=400)['reason_code'], 'CORE_CONTRACT_ERROR')
            self.assertEqual(self.request('POST', route, {**body, 'spec_sha256': 'bad'}, status=400)['reason_code'], 'INVALID_TICKET_PLAN')
            self.assertEqual(
                self.request('POST', route, raw_body=(b'{' + b' ' * MAX_UI_BODY_BYTES + b'}'), status=413)['reason_code'],
                'PAYLOAD_TOO_LARGE',
            )

        # Integridade: validate_plan_paths falho sob lock, HandoffError com razão inválida/caminhos e worktree sujo
        redirect = git_dir / 'commondir'
        redirect.write_text(str(self.trust.root) + '\n', encoding='utf-8')
        try:
            err = self.request('GET', f'/api/plans/approve-input/git?{query}', status=409)
            self.assertEqual(err['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')
            self.assertNotIn(str(git_dir), json.dumps(err))
            self.assertNotIn(str(ws), json.dumps(err))
        finally:
            redirect.unlink()

        with patch('udh.web.routes_planning.PlanOrchestrator.abandon_plan',
                   side_effect=HandoffError(f'stderr em {git_dir} {self.app.session_token}', reason_code='bad code')):
            err_h = self.request('POST', '/api/plans/approve-input/git/abandon', body, status=409)
            self.assertEqual(err_h['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')
            serialized = json.dumps(err_h)
            self.assertNotIn(str(git_dir), serialized)
            self.assertNotIn(self.app.session_token, serialized)
            self.assertNotIn('stderr', serialized)

        # Worktree sujo + DEF-04 em resposta de status
        base2, body2, _, at, manifest, test2, gen2, ctxs2 = self._prepare_managed_two_ticket_plan('P-sec')
        q2 = '&'.join(f'{k}={v}' for k, v in body2.items())
        runtime = orchestrator_fixtures._ArtifactStubRuntimeManager(
            orchestrator_fixtures.PlanOrchestratorUnitTests._passing_runtime([test2]),
        )
        secret_tok = 'mlg-secret-session-token-0123456789'
        self._configure_managed_server(
            ws, git_dir, runtime, at, manifest, {gen2: ctxs2},
            managed_local_git=True, session_token=secret_tok,
        )

        def agent_secret_file(**_):
            (ws / 'app.py').write_text('# secret\n', encoding='utf-8')
            (ws / 'README.txt').write_text('Notas\n', encoding='utf-8')
            (ws / 'udh_app.json').write_text(json.dumps({
                'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                'ready_path': '/health', 'docs_files': ['README.txt'],
            }), encoding='utf-8')
            (ws / f'leak-{secret_tok}.txt').write_text('ok\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        with (patch('udh.planning.plan_orchestrator.InferenceGateway.start'),
              patch('udh.planning.plan_orchestrator.InferenceGateway.stop'),
              patch('udh.planning.plan_orchestrator.PiAdapter.run', side_effect=agent_secret_file)):
            j = self.request('POST', f'{base2}/run-next', {**body2, 'request_id': 'sec-step'}, status=202)['job']
            self.assertEqual(self.terminal(j)['status'], 'SUCCEEDED')

        # DEF-04 bloqueia resposta quando filename contém session_token
        def04 = self.request('GET', f'{base2}/git?{q2}', status=400)
        self.assertEqual(def04['reason_code'], 'PLAN_PRIVATE_TEXT')
        self.assertNotIn(secret_tok, json.dumps(def04))

        # Worktree sujo em plano ativo: GET /git mostra worktree_clean=False (após trocar token) e abandon falha 409
        self._configure_managed_server(
            ws, git_dir, runtime, at, manifest, {gen2: ctxs2},
            managed_local_git=True, session_token='different-session-token-0123456789',
        )
        (ws / 'dirty.txt').write_text('dirty\n', encoding='utf-8')
        try:
            dirty_status = self.request('GET', f'{base2}/git?{q2}', schema='PlanGitStatusResponse')['git_status']
            self.assertIs(dirty_status['worktree_clean'], False)
            dirty_ab = self.request('POST', f'{base2}/git/abandon', body2, status=409)
            self.assertEqual(dirty_ab['reason_code'], 'HANDOFF_INTEGRITY_VIOLATION')
            self.assertNotIn(str(git_dir), json.dumps(dirty_ab))
            self.assertNotIn(str(ws), json.dumps(dirty_ab))
        finally:
            (ws / 'dirty.txt').unlink()

        # Banco SQLite v4 -> 409 PLAN_SCHEMA_REQUIRED nas 3 rotas
        self.core = CoreService(SQLiteStore(self.root / 'v4-mlg.db'))
        self.core.initialize(schema_version=4)
        self.app = self.server(workspace_dir=ws, git_dir=git_dir, managed_local_git=True)
        self.assertEqual(self.request('GET', f'{base2}/git?{q2}', status=409)['reason_code'], 'PLAN_SCHEMA_REQUIRED')
        self.assertEqual(self.request('POST', f'{base2}/git/promote', body2, status=409)['reason_code'], 'PLAN_SCHEMA_REQUIRED')
        self.assertEqual(self.request('POST', f'{base2}/git/abandon', body2, status=409)['reason_code'], 'PLAN_SCHEMA_REQUIRED')

    def test_plan_gateway_openrouter_free_cli_factory_validation_and_fail_closed(self):
        import argparse
        from dataclasses import replace
        from tests.test_runtime_and_gateway import _FakeHTTPResponse, _FakeHTTPSConnection
        from udh.core.policy import policy_v2_sha256
        from udh.execution.gateway import GatewayConfig, GatewayError, InferenceGateway
        from udh.execution.providers import ProviderCredentialStore
        from udh.execution.runtime import ResourceLimits
        from udh.planning.plan_orchestrator import PlanOrchestrator
        from udh.web.routes_planning import add_planning_flags, planning_cli_options

        def parse_cli(*argv):
            p = argparse.ArgumentParser()
            add_planning_flags(p)
            return p.parse_args(list(argv))

        vault = ProviderCredentialStore(self.root / 'vault-plan')
        normalize = lambda raw: Path(raw)

        # --plan-gateway-model sem --plan-gateway-backend openrouter_free é recusado
        for bad_argv in (
            ('--plan-gateway-model', 'acme/coder:free'),
            ('--plan-gateway-backend', 'stub', '--plan-gateway-model', 'acme/coder:free'),
        ):
            with self.subTest(bad_argv=bad_argv), self.assertRaises(CoreError):
                planning_cli_options(parse_cli(*bad_argv), normalize, provider_store=vault)

        # openrouter_free exige provider_store
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-model', 'acme/coder:free'),
                normalize,
                provider_store=None,
            )

        # Modelos inválidos ou pagos (sem sufixo :free) são recusados
        for bad_model in ('openai/gpt-4o', ':free', 'acme/coder:free ', '', 'acme/coder-free'):
            with self.subTest(bad_model=bad_model), self.assertRaises(CoreError):
                planning_cli_options(
                    parse_cli('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-model', bad_model),
                    normalize,
                    provider_store=vault,
                )

        # Sem --plan-gateway-model e sem default_model no cofre falha fechado
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'openrouter_free'),
                normalize,
                provider_store=vault,
            )

        # Configuração explícita válida mesmo antes de salvar credencial -> produz GatewayConfig esperado
        opts = planning_cli_options(
            parse_cli('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-model', 'acme/coder:free'),
            normalize,
            provider_store=vault,
        )
        factory = opts['plan_gateway_config_factory']
        self.assertTrue(callable(factory))
        audit_path = self.trust.audit_path_for('plan-or-test')
        gw_cfg = factory(
            run_id='run-or-1',
            policy_sha256=policy_v2_sha256(),
            audit_path=audit_path,
            allowed_tools=('read', 'write', 'edit'),
        )
        self.assertIsInstance(gw_cfg, GatewayConfig)
        self.assertEqual(gw_cfg.backend, 'openrouter_free')
        self.assertEqual(gw_cfg.allowed_models, ('acme/coder:free',))
        self.assertTrue(gw_cfg.allow_tools)
        self.assertEqual(gw_cfg.allowed_tool_names, ('read', 'write', 'edit'))
        self.assertEqual(gw_cfg.max_output_tokens, 4096)
        self.assertEqual(gw_cfg.call_timeout_seconds, 60.0)
        self.assertTrue(callable(gw_cfg.secret_resolver))
        self.assertIsNone(gw_cfg.secret_resolver())

        gw_no_tools = factory(
            run_id='run-or-2',
            policy_sha256=policy_v2_sha256(),
            audit_path=audit_path,
            allowed_tools=(),
        )
        self.assertFalse(gw_no_tools.allow_tools)
        self.assertEqual(gw_no_tools.allowed_tool_names, ())

        # Sem credencial no cofre B1.5: InferenceGateway e PlanOrchestrator falham fechados
        catalog = json.dumps({
            'data': [{'id': 'acme/coder:free', 'pricing': {'prompt': '0', 'completion': '0'}}],
        }).encode('utf-8')
        with self.assertRaises(GatewayError):
            with InferenceGateway(replace(
                gw_cfg, openrouter_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
            )):
                pass

        ws, git_dir = self.planning_server()
        orchestrator = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, workspace=ws, git_dir=git_dir,
        )
        with patch('udh.planning.plan_orchestrator.PiAdapter.run') as pi_mock:
            attempt_out = orchestrator._run_adapter_once(
                adapter_name='pi', run_id='run-or-1', run_revision=1, ticket_id='T1', attempt=1,
                prompt='Implemente.', effective_tools=('read', 'write', 'edit'),
                step_limits=ResourceLimits(memory_mb=512, pids_limit=96, cpus=1.0, timeout_seconds=30.0),
                previous_failure=None, gateway_config_factory=factory,
            )
            pi_mock.assert_not_called()
        self.assertEqual(attempt_out['status'], 'POLICY_VIOLATION')

        # Com credencial salva no cofre B1.5: segredo resolvido dinamicamente e Gateway inicia com catálogo gratuito
        secret = 'SK_OR_PLAN_SECRET_0123456789'
        vault.configure_provider('openrouter_free', {'api_key': secret})
        self.assertEqual(gw_cfg.secret_resolver(), secret)
        with InferenceGateway(replace(
            gw_cfg, openrouter_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        )) as started_gw:
            self.assertIsNotNone(started_gw.socket_path)
            self.assertNotEqual(started_gw.capability_token, secret)

        # Sem default_model no cofre continua rejeitando omissão de --plan-gateway-model
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'openrouter_free'),
                normalize,
                provider_store=vault,
            )

        # Fallback dinâmico ao default_model salvo no cofre quando --plan-gateway-model é omitido
        vault.configure_provider('openrouter_free', {'default_model': 'acme/default-v1:free'})
        opts_fb = planning_cli_options(
            parse_cli('--plan-gateway-backend', 'openrouter_free'),
            normalize,
            provider_store=vault,
        )
        fb_factory = opts_fb['plan_gateway_config_factory']
        cfg_v1 = fb_factory(
            run_id='run-fb-1', policy_sha256=policy_v2_sha256(),
            audit_path=audit_path, allowed_tools=('read',),
        )
        self.assertEqual(cfg_v1.allowed_models, ('acme/default-v1:free',))

        vault.configure_provider('openrouter_free', {'default_model': 'acme/default-v2:free'})
        cfg_v2 = fb_factory(
            run_id='run-fb-2', policy_sha256=policy_v2_sha256(),
            audit_path=audit_path, allowed_tools=('read',),
        )
        self.assertEqual(cfg_v2.allowed_models, ('acme/default-v2:free',))

        # Se provedor for desabilitado após o startup, fallback falha fechado
        vault.configure_provider('openrouter_free', {'enabled': False})
        with self.assertRaises(CoreError):
            fb_factory(
                run_id='run-fb-3', policy_sha256=policy_v2_sha256(),
                audit_path=audit_path, allowed_tools=('read',),
            )
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'openrouter_free'),
                normalize,
                provider_store=vault,
            )

        # MINOR 3: adulteração pós-inicialização de default_model no cofre para modelo sem :free falha fechado
        vault.configure_provider('openrouter_free', {'enabled': True, 'default_model': 'acme/default-v3:free'})
        vault_file = vault.root / 'providers.v1.json'
        raw_vault = json.loads(vault_file.read_text(encoding='utf-8'))
        raw_vault['providers']['openrouter_free']['default_model'] = 'acme/paid-tampered'
        vault_file.write_text(json.dumps(raw_vault), encoding='utf-8')
        with self.assertRaises(CoreError):
            fb_factory(
                run_id='run-fb-tampered', policy_sha256=policy_v2_sha256(),
                audit_path=audit_path, allowed_tools=('read',),
            )

    def test_plan_gateway_paid_providers_double_optin_budget_and_dynamic_model(self):
        import argparse
        from udh.core.policy import policy_v2_sha256
        from udh.execution.gateway import GatewayConfig
        from udh.execution.providers import ProviderCredentialStore
        from udh.web.routes_planning import add_planning_flags, planning_cli_options
        from udh.web.routes_providers import add_provider_flags

        def parse_cli(*argv):
            p = argparse.ArgumentParser()
            add_provider_flags(p)
            add_planning_flags(p)
            return p.parse_args(list(argv))

        vault = ProviderCredentialStore(self.root / 'vault-plan-paid')
        normalize = lambda raw: Path(raw)
        audit_path = self.trust.audit_path_for('plan-paid-test')

        vault.configure_provider('anthropic', {
            'api_key': 'SK_ANTH_PLAN_12345678',
            'default_model': 'claude-sonnet-4-20250514',
            'allow_paid_usage': False,
            'max_calls_per_run': 12,
            'max_output_tokens': 8192,
            'max_total_tokens_per_run': 120000,
        })

        # 1. Sem --allow-paid-llm falha fechado
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'anthropic'),
                normalize, provider_store=vault,
            )

        # 2. Com --allow-paid-llm mas allow_paid_usage=False no cofre falha fechado
        with self.assertRaises(CoreError):
            planning_cli_options(
                parse_cli('--plan-gateway-backend', 'anthropic', '--allow-paid-llm'),
                normalize, provider_store=vault,
            )

        # 3. Duplo opt-in ativo propaga orçamento completo e resolve default_model dinamicamente
        vault.configure_provider('anthropic', {'allow_paid_usage': True})
        opts = planning_cli_options(
            parse_cli('--plan-gateway-backend', 'anthropic', '--allow-paid-llm'),
            normalize, provider_store=vault,
        )
        factory = opts['plan_gateway_config_factory']
        gw_cfg = factory(
            run_id='run-paid-1', policy_sha256=policy_v2_sha256(),
            audit_path=audit_path, allowed_tools=('read', 'write', 'edit'),
        )
        self.assertIsInstance(gw_cfg, GatewayConfig)
        self.assertEqual(gw_cfg.backend, 'anthropic')
        self.assertTrue(gw_cfg.allow_paid_inference)
        self.assertEqual(gw_cfg.allowed_models, ('claude-sonnet-4-20250514',))
        self.assertEqual(gw_cfg.max_calls, 12)
        self.assertEqual(gw_cfg.max_output_tokens, 8192)
        self.assertEqual(gw_cfg.max_total_tokens, 120000)
        self.assertIsNone(gw_cfg.max_cost_usd)
        self.assertEqual(gw_cfg.secret_resolver(), 'SK_ANTH_PLAN_12345678')

        # Troca dinâmica de default_model e orçamento sem reiniciar
        vault.configure_provider('anthropic', {
            'default_model': 'claude-opus-4-20250514',
            'max_calls_per_run': 6,
            'max_total_tokens_per_run': 90000,
        })
        gw_cfg2 = factory(
            run_id='run-paid-2', policy_sha256=policy_v2_sha256(),
            audit_path=audit_path, allowed_tools=('read',),
        )
        self.assertEqual(gw_cfg2.allowed_models, ('claude-opus-4-20250514',))
        self.assertEqual(gw_cfg2.max_calls, 6)
        self.assertEqual(gw_cfg2.max_total_tokens, 90000)

        # Revogar allow_paid_usage após startup falha fechado
        vault.configure_provider('anthropic', {'allow_paid_usage': False})
        with self.assertRaises(CoreError):
            factory(
                run_id='run-paid-3', policy_sha256=policy_v2_sha256(),
                audit_path=audit_path, allowed_tools=('read',),
            )

    def test_openrouter_free_default_max_calls_and_plan_gateway_max_calls_flag(self):
        import argparse
        from udh.core.policy import policy_v2_sha256
        from udh.execution.gateway import GatewayConfig
        from udh.execution.providers import ProviderCredentialStore
        from udh.web.routes_planning import add_planning_flags, planning_cli_options

        vault = ProviderCredentialStore(self.trust.root / 'credentials-or-calls')
        vault.configure_provider('openrouter_free', {
            'api_key': 'SK_OR_FREE_CALLS_123456', 'default_model': 'acme/coder:free', 'enabled': True,
        })
        vault.configure_provider('openai', {
            'api_key': 'SK_OAI_CALLS_123456', 'default_model': 'gpt-4.1-mini', 'enabled': True,
            'allow_paid_usage': True,
        })

        def parse(*argv):
            p = argparse.ArgumentParser()
            p.add_argument('--allow-paid-llm', action='store_true')
            add_planning_flags(p)
            return p.parse_args(argv)

        norm = lambda raw: Path(raw)
        audit = self.root / 'or-calls.jsonl'
        opts_default = planning_cli_options(parse('--plan-gateway-backend', 'openrouter_free'), norm, provider_store=vault)
        cfg_default = opts_default['plan_gateway_config_factory'](
            run_id='run-or-def', policy_sha256=policy_v2_sha256(), audit_path=audit, allowed_tools=('read',),
        )
        self.assertEqual(cfg_default.max_calls, 32)

        opts_custom = planning_cli_options(
            parse('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '48'),
            norm, provider_store=vault,
        )
        cfg_custom = opts_custom['plan_gateway_config_factory'](
            run_id='run-or-48', policy_sha256=policy_v2_sha256(), audit_path=audit, allowed_tools=('read',),
        )
        self.assertEqual(cfg_custom.max_calls, 48)

        opts_stub = planning_cli_options(
            parse('--plan-gateway-backend', 'stub', '--plan-gateway-max-calls', '10'),
            norm, provider_store=vault,
        )
        cfg_stub = opts_stub['plan_gateway_config_factory'](
            run_id='run-stub-10', policy_sha256=policy_v2_sha256(), audit_path=audit, allowed_tools=('read',),
        )
        self.assertEqual(cfg_stub.max_calls, 10)

        for bad in (
            ('--plan-gateway-max-calls', '10'),
            ('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '0'),
            ('--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '65'),
            ('--plan-gateway-backend', 'openai', '--allow-paid-llm', '--plan-gateway-max-calls', '20'),
        ):
            with self.subTest(bad=bad), self.assertRaises(CoreError):
                planning_cli_options(parse(*bad), norm, provider_store=vault)
