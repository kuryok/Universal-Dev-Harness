"""Testes de orquestração DAG persistida, v10, F-02, F-05 e smoke B3.4 (Change 6 T2 / C6-02)."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.test_trust_store_and_executor import _StubRuntimeManager
from udh.core import migrations
from udh.adapters import AgentExecutionResult
from udh.core.domain import CoreError
from udh.execution.execution_loop import ExecutionBudget
from udh.execution.executor import TrustedExecutor
from udh.execution.gateway import DEFAULT_STUB_MODEL, GatewayConfig
from udh.execution.handoff import (
    HandoffError, _run_git_core, commit_handoff_snapshot, init_core_worktree, verify_worktree_clean,
)
from udh.planning.plan_orchestrator import PlanOrchestrationError, PlanOrchestrator
from udh.core.policy import policy_v2_sha256
from udh.execution.runtime import ArtifactImageManifest, ContainerResult, RuntimeIsolationError, RuntimeManager
from udh.core.service import CoreService
from udh.delivery.smoke import SmokeCheck, parse_trusted_smoke_checks, smoke_spec_sha256
from udh.core.store import SQLiteStore
from udh.core.transitions import AuthorizationError, ConflictError
from udh.core.trust_store import TrustStore, TrustStoreError


class _ArtifactStubRuntimeManager(_StubRuntimeManager):
    def load_artifact_manifest(self):
        dig = 'sha256:' + 'f' * 64
        return ArtifactImageManifest(
            schema_version=1,
            profile='artifact',
            stack_profile='python3-stdlib-v1',
            image_repository='localhost/udh-runtime-artifact',
            image_tag='change4',
            image_digest=dig,
            image_ref=f'localhost/udh-runtime-artifact@{dig}',
            at_runner_path='/opt/udh/at_runner.py',
            at_runner_sha256='b' * 64,
            preview_bridge_path='/opt/udh/preview_bridge.py',
            preview_bridge_sha256='c' * 64,
        )


def _two_ticket_spec(*, spec_version: str = '1', spec_sha256: str = '1' * 64) -> dict:
    return {
        'change_id': 'change-6-orch',
        'spec_version': spec_version,
        'spec_sha256': spec_sha256,
        'tasks': {
            'T1': ['C1-base'],
            'T2': ['C2-notes'],
        },
        'task_details': {
            'T1': {
                'mode': 'direct',
                'depends_on': [],
                'objective': 'Implementar servidor web básico em app.py (/health e /)',
                'checks': ['GET /health retorna 200', 'GET / retorna 200 App Notas'],
            },
            'T2': {
                'mode': 'direct',
                'depends_on': ['T1'],
                'objective': 'Adicionar persistência /api/notes em app.py, README.txt e udh_app.json',
                'checks': ['POST /api/notes persiste em UDH_DATA_DIR/notes.json'],
            },
        },
    }


def _ref(spec: dict) -> dict:
    return {k: spec[k] for k in ('change_id', 'spec_version', 'spec_sha256')}


def _seal_suite(store: TrustStore, root: Path, name: str, content: str) -> tuple[dict, str]:
    src = root / f'at-src-{name}'
    src.mkdir(parents=True, exist_ok=True)
    (src / f'test_{name}.py').write_text(content, encoding='utf-8')
    sealed = store.seal_at_suite(src)
    at_dir, _ = store.verify_sealed_at(sealed['at_version'])
    manifest_sha = hashlib.sha256((at_dir.parent / 'manifest.json').read_bytes()).hexdigest()
    return sealed, manifest_sha


def _ready_probes(*, adapters: tuple[str, ...] = ('pi', 'opencode')) -> dict:
    pol_sha = policy_v2_sha256()
    rm = RuntimeManager()
    pi_digest = rm.load_manifest().image_digest
    oc_digest = rm.load_opencode_manifest().image_digest
    adapters_probe: dict[str, dict] = {}
    if 'pi' in adapters:
        adapters_probe['pi'] = {
            'image_present': True,
            'image_digest': pi_digest,
            'conformance': {'status': 'PASS', 'details': {'conformance_tool_mode': 'zero_tools'}},
        }
    if 'opencode' in adapters:
        adapters_probe['opencode'] = {
            'image_present': True,
            'image_digest': oc_digest,
            'conformance': {'status': 'PASS', 'details': {'conformance_tool_mode': 'zero_tools'}},
        }
    return {
        'system': 'Linux',
        'machine': 'x86_64',
        'release': '6.12.0',
        'is_wsl2': False,
        'cgroup_v2_controllers': ['cpu', 'memory', 'pids'],
        'unprivileged_userns_clone': '1',
        'has_subuid': True,
        'has_subgid': True,
        'podman': {'available': True, 'rootless': True, 'podman_version': '5.0.0', 'cgroup_version': 'v2'},
        'runtime_components': {
            'policy_sha256': pol_sha,
            'adapters': adapters_probe,
        },
    }


def _assert_adr025(tc: unittest.TestCase, card: dict | None, category: str, reason_code: str) -> None:
    tc.assertIsNotNone(card)
    assert card is not None
    tc.assertEqual(card['category'], category)
    tc.assertEqual(card['reason_code'], reason_code)
    tc.assertIs(card['allows_bypass'], False)
    for field in ('what_happened', 'why_it_matters', 'what_was_verified', 'safe_next_action'):
        tc.assertIsInstance(card[field], str)
        tc.assertTrue(card[field].strip(), f'Campo obrigatório vazio: {field}')


def _podman_ready_for_e2e() -> bool:
    try:
        rm = RuntimeManager()
        rm.verify_image_present(rm.load_manifest().image_ref)
        rm.verify_image_present(rm.load_opencode_manifest().image_ref)
        rm.verify_image_present(rm.load_artifact_manifest().image_ref)
        return True
    except (RuntimeIsolationError, OSError):
        return False


class _RecordingSmokeRunner:
    """Simula SmokeRunner gravando relatório oficial na TrustStore + SQLite v4 para testes unitários C6-02c."""

    def __init__(
        self,
        *,
        core_service: CoreService,
        trust_store: TrustStore,
        verdict: str = 'PASS',
        reason_code: str = 'SMOKE_ALL_PASSED',
        detail: str = '',
    ):
        self.core_service = core_service
        self.trust_store = trust_store
        self.verdict = verdict
        self.reason_code = reason_code
        self.detail = detail
        self.calls: list[dict] = []

    def run_smoke(
        self,
        run_id: str,
        *,
        request_id: str,
        artifact_digest: str,
        smoke_checks,
        commit_sha: str | None = None,
        limits=None,
        ready_timeout: float = 12.0,
    ) -> dict:
        self.calls.append({'run_id': run_id, 'request_id': request_id, 'artifact_digest': artifact_digest})
        report = {
            'schema_version': 1,
            'run_id': run_id,
            'request_id': request_id,
            'kind': 'SMOKE_RESULT',
            'verdict': self.verdict,
            'reason_code': self.reason_code,
            'detail': self.detail,
            'artifact_digest': artifact_digest,
            'commit_sha': commit_sha,
            'restart_verified': self.verdict == 'PASS',
            'steps': [],
        }
        ev_path, ev_sha = self.trust_store.save_evidence(run_id, request_id, report)
        rel_ref = str(ev_path.relative_to(self.trust_store.root))
        recorded = self.core_service.record_evidence(
            run_id,
            request_id,
            kind='SMOKE_RESULT',
            verdict=self.verdict,
            artifact_digest=artifact_digest,
            evidence_sha256=ev_sha,
            collector_route='TRUSTED_EXECUTOR',
            summary_ref=rel_ref,
            commit_sha=commit_sha,
        )
        return {'evidence': recorded, 'evidence_path': str(ev_path), 'report': report}


class MigrationV10AndPersistenceTests(unittest.TestCase):
    """Critério C6-02a: migração opt-in v9 → v10, preservação v1–v9, constraints e replay vs ConflictError."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='udh-c6-v10-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust')
        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=4)
        for ver in (5, 6, 7, 8, 9):
            self.core.migrate(ver)

        self.spec = _two_ticket_spec()
        self.ref = _ref(self.spec)
        self.core.approve_ticket_input(self.spec)
        self.plan = self.core.materialize_ticket_plan(self.ref, expected_revision=1)
        self.plan_sha = self.plan['plan_sha256']
        self.core.reconcile_ticket_plan(self.ref, expected_revision=1, plan_sha256=self.plan_sha)

        self.run1 = self.core.create_managed_ticket_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            ticket_id='T1', request_id='req-t1', mode='STANDARD',
        )
        self.run2 = self.core.create_managed_ticket_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            ticket_id='T2', request_id='req-t2', mode='STANDARD',
        )

    def test_v10_opt_in_migration_rollback_downgrade_refusal_and_doctor(self):
        # Sem migração explícita, banco permanece em v9 e initialize(4) preserva v9
        self.assertEqual(self.core.initialize(schema_version=4), 4)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 9)

        # Operações v10 exigem banco migrado para v10
        with self.assertRaises(CoreError):
            self.core.list_ticket_execution_attempts(self.run1.run_id)
        with self.assertRaises(CoreError):
            self.core.create_plan_integration_run(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='int-early',
            )

        # Rollback atômico se validate_schema_v10 falhar
        orig_validate = migrations.validate_schema_v10

        def _fail_after_ddl(conn):
            orig_validate(conn)
            raise CoreError('falha simulada v10')

        with patch.object(migrations, 'validate_schema_v10', side_effect=_fail_after_ddl):
            with self.assertRaisesRegex(CoreError, 'falha simulada v10'):
                self.core.migrate(10)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 9)

        # Migração opt-in v9 -> v10 + idempotência + contexto legado proibido
        with self.assertRaises(AuthorizationError):
            self.core.migrate(10, context={'legacy': True})
        self.assertEqual(self.core.migrate(10), {'schema_version': 10, 'changed': True})
        self.assertEqual(self.core.migrate(10), {'schema_version': 10, 'changed': False})

        # initialize(schema_version=4) preserva v10 e Run.schema_version = 4
        self.assertEqual(self.core.initialize(schema_version=4), 4)
        self.assertEqual(self.core.show(self.run1.run_id).schema_version, 4)

        # Downgrade para v2..v9 recusado
        for old_ver in (9, 8, 7, 6, 5, 4, 3, 2):
            with self.subTest(target=old_ver), self.assertRaises(CoreError):
                self.core.migrate(old_ver)

        # Banco v8 não migra direto para v10
        v8_db = self.root / 'v8.db'
        v8 = CoreService(SQLiteStore(v8_db))
        v8.initialize(schema_version=4)
        for ver in (5, 6, 7, 8):
            v8.migrate(ver)
        with self.assertRaises(CoreError):
            v8.migrate(10)

        # doctor/deep_check validam v10
        report = self.core.doctor(db_path=self.db_path, env_probes=_ready_probes())
        db_check = next(c for c in report['checks'] if c['id'] == 'database')
        self.assertEqual(db_check['status'], 'READY')
        self.assertEqual(db_check['details']['schema_version'], 10)
        self.assertEqual(db_check['details']['runs_checked'], 2)

    def test_v10_attempts_and_integration_constraints_replay_conflict_and_disjointness(self):
        self.core.migrate(10)
        at1, at1_msha = _seal_suite(
            self.trust, self.root, 'c6_v10',
            'import unittest\nclass TestV10(unittest.TestCase):\n    def test_ok(self):\n        pass\n',
        )
        self.core.register_managed_ticket_contract(
            self.run1.run_id, expected_revision=0, trust_store=self.trust,
            contract={
                'approval_ref': 'app-1',
                'at_version': at1['at_version'],
                'at_manifest_sha256': at1_msha,
                'coverage': [{'task_id': 'T1', 'criterion_id': 'C1-base', 'test_ids': ['test_c6_v10.TestV10.test_ok']}],
                'context_ids': [],
                'allowed_context_ids': [],
                'unresolved_gaps': [],
            },
        )
        self.core.start(self.run1.run_id, 0, 'start-1', trust_store=self.trust)

        # Todos os 10 outcomes e 5 phases são aceitos; replay idêntico e ConflictError em divergência
        sample_attempt = {
            'attempt_number': 1,
            'request_id': 'att-r1-1',
            'outcome': 'TEST_FAILED',
            'phase': 'verify_step',
            'summary': 'Falha funcional na tentativa 1',
            'evidence_sha256': 'a' * 64,
            'failed_checks': ['test_c6_v10.TestV10.test_ok'],
            'duration_seconds': 1.25,
        }
        saved = self.core.record_ticket_execution_attempts(
            self.run1.run_id, run_revision=1, adapter='pi', attempts=[sample_attempt],
        )
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['adapter'], 'pi')
        self.assertEqual(self.core.record_ticket_execution_attempts(
            self.run1.run_id, run_revision=1, adapter='pi', attempts=[sample_attempt],
        ), saved)

        # Payload divergente com mesmo request_id -> ConflictError
        with self.assertRaises(ConflictError):
            self.core.record_ticket_execution_attempts(
                self.run1.run_id, run_revision=1, adapter='pi',
                attempts=[{**sample_attempt, 'summary': 'Alterado'}],
            )
        # request_id diferente para o mesmo (run_id, run_revision, attempt_number) -> ConflictError
        with self.assertRaises(ConflictError):
            self.core.record_ticket_execution_attempts(
                self.run1.run_id, run_revision=1, adapter='pi',
                attempts=[{**sample_attempt, 'request_id': 'att-r1-1-dup'}],
            )
        # request_id com espaços/tabs/quebras nas pontas rejeitado tanto no Python quanto no SQLite
        for bad_req in ('', '   ', '\treq', 'req\n', ' req '):
            with self.subTest(bad_req=bad_req), self.assertRaises(CoreError):
                self.core.record_ticket_execution_attempts(
                    self.run1.run_id, run_revision=1, adapter='pi',
                    attempts=[{**sample_attempt, 'attempt_number': 2, 'request_id': bad_req}],
                )
            with closing(sqlite3.connect(self.db_path)) as raw:
                raw.execute('PRAGMA foreign_keys = ON')
                with self.assertRaises(sqlite3.IntegrityError):
                    raw.execute(
                        '''INSERT INTO ticket_execution_attempts (
                               run_id, run_revision, attempt_number, request_id, adapter, outcome, phase,
                               summary, evidence_sha256, failed_checks_json, duration_seconds, created_at
                           ) VALUES (?, 1, 2, ?, 'pi', 'TEST_FAILED', 'verify_step', 'ok', ?, '[]', 0.1,
                                     '2026-01-01T00:00:00Z')''',
                        (self.run1.run_id, bad_req, 'a' * 64),
                    )

        # Valida CHECK de typeof(...) = 'integer' no SQLite para run_revision e attempt_number
        with closing(sqlite3.connect(self.db_path)) as raw:
            raw.execute('PRAGMA foreign_keys = ON')
            for col_vals in (('abc', 2), (1.5, 2), (1, 'abc'), (1, 1.5), (1, 6), (0, 2)):
                with self.assertRaises(sqlite3.IntegrityError):
                    raw.execute(
                        '''INSERT INTO ticket_execution_attempts (
                               run_id, run_revision, attempt_number, request_id, adapter, outcome, phase,
                               summary, evidence_sha256, failed_checks_json, duration_seconds, created_at
                           ) VALUES (?, ?, ?, 'raw-bad-int', 'pi', 'ATTEMPT_TIMEOUT', 'agent_step', 'ok',
                                     NULL, '[]', 0.1, '2026-01-01T00:00:00Z')''',
                        (self.run1.run_id, col_vals[0], col_vals[1]),
                    )

        # Valida persistência de todos os 10 outcomes e 5 phases suportados por execution_loop.py
        self.core.register_managed_ticket_contract(
            self.run2.run_id, expected_revision=0, trust_store=self.trust,
            contract={
                'approval_ref': 'app-2',
                'at_version': at1['at_version'],
                'at_manifest_sha256': at1_msha,
                'coverage': [{'task_id': 'T2', 'criterion_id': 'C2-notes', 'test_ids': ['test_c6_v10.TestV10.test_ok']}],
                'context_ids': [],
                'allowed_context_ids': [],
                'unresolved_gaps': [],
            },
        )
        # Aceita T1 para liberar T2
        at_ev = self.core.record_managed_at_report(
            {
                'run_id': self.run1.run_id, 'request_id': 'v10-at-1', 'kind': 'AT_RESULT', 'verdict': 'PASS',
                'artifact_digest': self.trust.promote_artifact(self.root / 'at-src-c6_v10', commit_sha='a' * 40)['artifact_digest'],
                'at_version': at1['at_version'], 'commit_sha': 'a' * 40, 'contract_sha256': self.core.get_managed_ticket_contract(self.run1.run_id)['contract_sha256'],
                'policy_sha256': policy_v2_sha256(),
            },
            expected_revision=1, trust_store=self.trust,
        )[0]
        self.core.complete(self.run1.run_id, 1, 'v10-comp-1', at_ev['evidence_id'])
        rev1 = self.core.record_managed_ticket_review(
            self.run1.run_id, expected_revision=2, request_id='v10-rev-1', at_evidence_id=at_ev['evidence_id'],
            independent_context=True, review_context_ref='v10-ctx', confirmation_ref='human', findings=[],
            trust_store=self.trust,
        )
        self.core.accept_managed_ticket(
            self.run1.run_id, expected_revision=2, request_id='v10-acc-1', at_evidence_id=at_ev['evidence_id'],
            review_evidence_id=rev1['evidence_id'], trust_store=self.trust,
        )
        self.core.start(self.run2.run_id, 0, 'start-2', trust_store=self.trust)

        combos = (
            ('VERIFIED_PASS', 'verify_step', 'a' * 64),
            ('VERIFIED_PASS_OVER_BUDGET', 'verify_step', 'b' * 64),
            ('TEST_FAILED', 'verify_step', 'c' * 64),
            ('ATTEMPT_TIMEOUT', 'agent_step', None),
            ('AGENT_POLICY_VIOLATION', 'agent_step', None),
            ('AGENT_INTEGRITY_VIOLATION', 'agent_step', None),
            ('AGENT_EXECUTION_ERROR', 'agent_step', None),
            ('PROTECTED_TEST_TAMPERING', 'pre_agent_integrity', None),
            ('VERIFIER_CONTRACT_VIOLATION', 'post_agent_integrity', None),
            ('VERIFIER_POLICY_VIOLATION', 'post_verify_integrity', 'd' * 64),
        )
        for idx, (outcome, phase, ev_sha) in enumerate(combos):
            cur_rev = self.core.show(self.run2.run_id).revision
            self.core.record_ticket_execution_attempts(
                self.run2.run_id, run_revision=cur_rev, adapter='opencode',
                attempts=[{
                    'attempt_number': 1, 'request_id': f'combo-{idx}',
                    'outcome': outcome, 'phase': phase,
                    'summary': f'{outcome} em {phase}', 'evidence_sha256': ev_sha,
                    'failed_checks': [], 'duration_seconds': 0.2,
                }],
            )
            if idx < len(combos) - 1:
                self.core.block_v4(
                    self.run2.run_id, cur_rev, f'blk-{idx}',
                    category='FUNCTIONAL_FAILURE', reason_code='NEXT_ROUND',
                    reason='Avançar revisão', next_action='Desbloquear', actor_route='CORE_LOCAL',
                )
                self.core.unblock_v4(self.run2.run_id, cur_rev + 1, f'unblk-{idx}', 'Nova rodada')
                self.core.start(self.run2.run_id, cur_rev + 2, f'st-{idx}', trust_store=self.trust)
        self.assertEqual(len(self.core.list_ticket_execution_attempts(self.run2.run_id)), len(combos))

        # plan_integration_runs: criação, replay idempotente, ConflictError e disjunção de managed_ticket_runs
        int_run = self.core.create_plan_integration_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='int-run-req',
        )
        self.assertIsNone(int_run.ticket_id)
        self.assertEqual(
            self.core.create_plan_integration_run(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='int-run-req',
            ),
            int_run,
        )
        with self.assertRaises(ConflictError):
            self.core.create_plan_integration_run(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='int-run-req', mode='DEEP',
            )
        with self.assertRaises(ConflictError):
            self.core.create_plan_integration_run(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='int-run-req-other',
            )
        with self.assertRaises(ConflictError):
            self.core.create('change-6-orch', '1', 'int-run-req')

        # Gravação direta tentando vincular um run_id de managed_ticket_runs como integration_run_id é recusada
        with self.assertRaises(ConflictError):
            self.core._tickets.create_plan_integration_run(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                request_id='int-collide-managed', run_id=self.run1.run_id,
                created_at='2026-01-01T00:00:00Z',
            )
        # Se adulterado manualmente no SQLite, check_v10_integrity/deep_check/doctor detecta e rejeita
        with closing(sqlite3.connect(self.db_path)) as raw:
            raw.execute('UPDATE plan_integration_runs SET integration_run_id = ?', (self.run1.run_id,))
            raw.commit()
        with self.assertRaisesRegex(CoreError, 'integration_run_id'):
            self.core.store.deep_check()

    def test_check_v10_integrity_detects_sqlite_tampering(self):
        self.core.migrate(10)
        at1, at1_msha = _seal_suite(
            self.trust, self.root, 'c6_v10_tamper',
            'import unittest\nclass TestV10Tamper(unittest.TestCase):\n    def test_ok(self):\n        pass\n',
        )
        for run, tid in ((self.run1, 'T1'), (self.run2, 'T2')):
            self.core.register_managed_ticket_contract(
                run.run_id, expected_revision=0, trust_store=self.trust,
                contract={
                    'approval_ref': f'app-{tid}',
                    'at_version': at1['at_version'],
                    'at_manifest_sha256': at1_msha,
                    'coverage': [{'task_id': tid, 'criterion_id': self.spec['tasks'][tid][0],
                                  'test_ids': ['test_c6_v10_tamper.TestV10Tamper.test_ok']}],
                    'context_ids': [], 'allowed_context_ids': [], 'unresolved_gaps': [],
                },
            )
        self.core.start(self.run1.run_id, 0, 'start-tamper-1', trust_store=self.trust)
        self.core.record_ticket_execution_attempts(
            self.run1.run_id, run_revision=1, adapter='pi',
            attempts=[{
                'attempt_number': 1, 'request_id': 'tamp-r1-1', 'outcome': 'VERIFIED_PASS',
                'phase': 'verify_step', 'summary': 'ok', 'evidence_sha256': 'a' * 64,
                'failed_checks': [], 'duration_seconds': 0.2,
            }],
        )
        at_ev = self.core.record_managed_at_report(
            {
                'run_id': self.run1.run_id, 'request_id': 'tamp-at-1', 'kind': 'AT_RESULT', 'verdict': 'PASS',
                'artifact_digest': self.trust.promote_artifact(
                    self.root / 'at-src-c6_v10_tamper', commit_sha='a' * 40,
                )['artifact_digest'],
                'at_version': at1['at_version'], 'commit_sha': 'a' * 40,
                'contract_sha256': self.core.get_managed_ticket_contract(self.run1.run_id)['contract_sha256'],
                'policy_sha256': policy_v2_sha256(),
            },
            expected_revision=1, trust_store=self.trust,
        )[0]
        self.core.complete(self.run1.run_id, 1, 'tamp-comp-1', at_ev['evidence_id'])
        rev1 = self.core.record_managed_ticket_review(
            self.run1.run_id, expected_revision=2, request_id='tamp-rev-1', at_evidence_id=at_ev['evidence_id'],
            independent_context=True, review_context_ref='tamp-ctx', confirmation_ref='human', findings=[],
            trust_store=self.trust,
        )
        self.core.accept_managed_ticket(
            self.run1.run_id, expected_revision=2, request_id='tamp-acc-1', at_evidence_id=at_ev['evidence_id'],
            review_evidence_id=rev1['evidence_id'], trust_store=self.trust,
        )
        self.core.start(self.run2.run_id, 0, 'start-tamper-2', trust_store=self.trust)
        self.core.record_ticket_execution_attempts(
            self.run2.run_id, run_revision=1, adapter='opencode',
            attempts=[
                {
                    'attempt_number': 1, 'request_id': 'tamp-r2-1', 'outcome': 'TEST_FAILED',
                    'phase': 'verify_step', 'summary': 'falha 1', 'evidence_sha256': 'b' * 64,
                    'failed_checks': ['c1'], 'duration_seconds': 0.1,
                },
                {
                    'attempt_number': 2, 'request_id': 'tamp-r2-2', 'outcome': 'TEST_FAILED',
                    'phase': 'verify_step', 'summary': 'falha 2', 'evidence_sha256': 'c' * 64,
                    'failed_checks': ['c1'], 'duration_seconds': 0.1,
                },
            ],
        )
        int_run = self.core.create_plan_integration_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha, request_id='tamp-int-req',
        )
        self.assertEqual(self.core.store.deep_check()['schema_version'], 10)

        cases = [
            (
                'null_evidence_on_pass',
                'UPDATE ticket_execution_attempts SET evidence_sha256 = NULL WHERE run_id = ?',
                (self.run1.run_id,),
                'evidence_sha256',
            ),
            (
                'attempt_number_gap',
                'UPDATE ticket_execution_attempts SET attempt_number = 3 WHERE run_id = ? AND attempt_number = 2',
                (self.run2.run_id,),
                'Numeração de tentativas',
            ),
            (
                'revision_without_start_run',
                'UPDATE ticket_execution_attempts SET run_revision = 2 WHERE run_id = ?',
                (self.run1.run_id,),
                'START_RUN',
            ),
            (
                'integration_approval_revision_mismatch',
                'UPDATE plan_integration_runs SET approval_revision = 9 WHERE integration_run_id = ?',
                (int_run.run_id,),
                'diverge da revisão aprovada',
            ),
            (
                'integration_run_with_ticket_id',
                "UPDATE runs SET ticket_id = 'T99' WHERE id = ?",
                (int_run.run_id,),
                'incompatível com o plano ou ledger',
            ),
            (
                'integration_run_spec_version_mismatch',
                "UPDATE runs SET spec_version = '99' WHERE id = ?",
                (int_run.run_id,),
                'incompatível com o plano ou ledger',
            ),
        ]
        for label, sql, params, pattern in cases:
            with self.subTest(case=label):
                tampered = self.root / f'tamper_{label}.db'
                shutil.copy2(self.db_path, tampered)
                with closing(sqlite3.connect(tampered)) as raw:
                    raw.execute(sql, params)
                    raw.commit()
                with self.assertRaisesRegex(CoreError, pattern):
                    CoreService(SQLiteStore(tampered)).store.deep_check()


class PlanOrchestratorUnitTests(unittest.TestCase):
    """Critérios C6-02b e C6-02c: loop persistido, F-02 obrigatório, bloqueios e estágio F-05/B3.4."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='udh-c6-unit-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust')
        self.ws = self.root / 'workspace'
        self.ws.mkdir()
        self.git_dir = self.root / 'core-git-dir'

        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=4)
        for ver in range(5, 11):
            self.core.migrate(ver)

        self.spec = _two_ticket_spec()
        self.ref = _ref(self.spec)
        self.core.approve_ticket_input(self.spec)
        self.plan = self.core.materialize_ticket_plan(self.ref, expected_revision=1)
        self.plan_sha = self.plan['plan_sha256']
        self.core.reconcile_ticket_plan(self.ref, expected_revision=1, plan_sha256=self.plan_sha)

        self.at1, self.at1_msha = _seal_suite(
            self.trust, self.root, 'u_t1',
            'import unittest\nclass TestU1(unittest.TestCase):\n    def test_t1(self):\n        pass\n',
        )
        self.at2, self.at2_msha = _seal_suite(
            self.trust, self.root, 'u_t2',
            'import unittest\nclass TestU2(unittest.TestCase):\n    def test_t2(self):\n        pass\n',
        )
        self.at_int, self.at_int_msha = _seal_suite(
            self.trust, self.root, 'u_f05',
            'import unittest\nclass TestF05(unittest.TestCase):\n    def test_int(self):\n        pass\n',
        )

        (self.ws / 'app.py').write_text('# base\n', encoding='utf-8')
        init_core_worktree(self.git_dir, self.ws, initial_message='udh: unit base')

        self.run1 = self.core.create_managed_ticket_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            ticket_id='T1', request_id='req-u-t1', mode='STANDARD',
        )
        self.run2 = self.core.create_managed_ticket_run(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            ticket_id='T2', request_id='req-u-t2', mode='STANDARD',
        )
        self.core.register_managed_ticket_contract(
            self.run1.run_id, expected_revision=0, trust_store=self.trust,
            contract={
                'approval_ref': 'app-u-t1',
                'at_version': self.at1['at_version'],
                'at_manifest_sha256': self.at1_msha,
                'coverage': [{'task_id': 'T1', 'criterion_id': 'C1-base', 'test_ids': ['test_u_t1.TestU1.test_t1']}],
                'context_ids': [],
                'allowed_context_ids': [],
                'unresolved_gaps': [],
            },
        )
        self.core.register_managed_ticket_contract(
            self.run2.run_id, expected_revision=0, trust_store=self.trust,
            contract={
                'approval_ref': 'app-u-t2',
                'at_version': self.at2['at_version'],
                'at_manifest_sha256': self.at2_msha,
                'coverage': [{'task_id': 'T2', 'criterion_id': 'C2-notes', 'test_ids': ['test_u_t2.TestU2.test_t2']}],
                'context_ids': [],
                'allowed_context_ids': [],
                'unresolved_gaps': [],
            },
        )
        self.smoke_checks = (
            SmokeCheck(name='home', method='GET', path='/', expected_status=200),
        )

    @staticmethod
    def _passing_runtime(tests: list[str]):
        def _run(kwargs):
            nonce = json.loads(kwargs['stdin_bytes'].decode('utf-8'))['nonce']
            payload = {
                'udhf04': 1, 'nonce': nonce, 'ok': True, 'tampering_ok': True, 'tampering_reason': None,
                'tests_run': len(tests), 'failures': 0, 'errors': 0, 'skipped': 0,
                'expected_tests': tests, 'passed_tests': tests,
            }
            return ContainerResult(
                'stub-f04', 'artifact', kwargs['image_ref'], 0,
                json.dumps(payload) + '\n', '', None, 0.01, {}, True,
            )
        return _run

    @staticmethod
    def _failing_runtime(tests: list[str]):
        def _run(kwargs):
            nonce = json.loads(kwargs['stdin_bytes'].decode('utf-8'))['nonce']
            payload = {
                'udhf04': 1, 'nonce': nonce, 'ok': False, 'tampering_ok': True, 'tampering_reason': None,
                'tests_run': len(tests), 'failures': 1, 'errors': 0, 'skipped': 0,
                'expected_tests': tests, 'passed_tests': [],
            }
            return ContainerResult(
                'stub-f04', 'artifact', kwargs['image_ref'], 1,
                json.dumps(payload) + '\n', '', None, 0.01, {}, True,
            )
        return _run

    def _external_accept(self, run_id: str, at_evidence_id: str, suffix: str) -> None:
        run = self.core.show(run_id)
        rev = self.core.record_managed_ticket_review(
            run_id, expected_revision=run.revision, request_id=f'ext-rev-{suffix}',
            at_evidence_id=at_evidence_id, independent_context=True,
            review_context_ref=f'ctx-{suffix}', confirmation_ref=f'human-{suffix}',
            findings=[], trust_store=self.trust,
        )
        self.core.accept_managed_ticket(
            run_id, expected_revision=run.revision, request_id=f'ext-acc-{suffix}',
            at_evidence_id=at_evidence_id, review_evidence_id=rev['evidence_id'],
            trust_store=self.trust,
        )

    def _managed_step(self, *, second=False, fail=False, managed=True, retry=False, **options):
        writes = []

        def runner(adapter):
            def run(**kwargs):
                writes.append(adapter)
                (self.ws / 'app.py').write_text(f'# {adapter} {len(writes)}\n')
                return AgentExecutionResult(
                    adapter, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return run
        tests = ['test_u_t2.TestU2.test_t2' if second else 'test_u_t1.TestU1.test_t1']
        def runtime(kwargs):
            if fail or (retry and len(writes) == 1):
                return self._failing_runtime(tests)(kwargs)
            return self._passing_runtime(tests)(kwargs)

        return PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(runtime), managed_local_git=managed,
            env_probes=_ready_probes(), adapter_runners={name: runner(name) for name in ('pi', 'opencode')},
        ).run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha, **options)

    def _git(self, *args):
        return _run_git_core(self.git_dir, self.ws, args).stdout.strip()

    def test_managed_plan_two_tickets_restart_and_rollback(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')
        first = self._managed_step()
        self.assertEqual(first.status, 'AWAITING_INDEPENDENT_REVIEW')
        branch = self._git('symbolic-ref', 'HEAD')
        self.assertRegex(branch, r'^refs/heads/udh/plan/[a-f0-9]{64}$')
        self.assertEqual(self._git('rev-parse', 'HEAD'), first.commit_sha)
        self.assertEqual(self._managed_step().commit_sha, first.commit_sha)
        with self.assertRaisesRegex(CoreError, 'reservado'):
            self._managed_step(managed=False)
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'plan-t1')
        blocked = self._managed_step(second=True, fail=True, budget=ExecutionBudget(max_attempts=1))
        self.assertEqual(blocked.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertTrue(blocked.attempts[-1]['evidence_sha256'])
        self.assertEqual(verify_worktree_clean(self.git_dir, self.ws)['head_commit_sha'], first.commit_sha)
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        self.core.unblock_v4(self.run2.run_id, blocked.run_revision, 'retry-plan-t2', 'Corrigir teste')
        second = self._managed_step(second=True)
        self.assertEqual(second.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(self._git('symbolic-ref', 'HEAD'), branch)
        self.assertEqual(self._git('rev-parse', 'HEAD^'), first.commit_sha)
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        self.assertEqual(self._git('rev-list', '--count', 'HEAD'), '3')
        for run, result in ((self.run1, first), (self.run2, second)):
            done = self.core.show(run.run_id)
            at = next(e for e in done.evidence_refs if e.evidence_id == result.at_evidence_id)
            self.assertEqual(result.commit_sha, at.commit_sha)
            self.assertEqual(done.checkpoints[-1].head_commit_sha, at.commit_sha)

    def test_managed_plan_recovers_persisted_pass_without_new_commit(self):
        base = self._git('rev-parse', 'HEAD')
        with patch.object(TrustedExecutor, 'complete_verified_run', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self._managed_step()
        refs = self._git('show-ref', '--head')
        with patch.object(PlanOrchestrator, '_run_adapter_once', side_effect=AssertionError):
            recovered = self._managed_step()
        self.assertEqual(recovered.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(self._git('show-ref', '--head'), refs)
        self.assertEqual(self.core.show(self.run1.run_id).checkpoints[-1].base_commit_sha, base)

    def test_managed_recovery_after_retry_keeps_original_step_base(self):
        base = self._git('rev-parse', 'HEAD')
        with patch.object(TrustedExecutor, 'complete_verified_run', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self._managed_step(retry=True)
        self.assertEqual(self._git('rev-parse', 'HEAD^^'), base)
        self.assertEqual(self._managed_step().status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(self.core.show(self.run1.run_id).checkpoints[-1].base_commit_sha, base)
        self.assertEqual(self._managed_step().status, 'AWAITING_INDEPENDENT_REVIEW')

    def test_managed_rejects_moved_origin_even_when_marker_also_moved(self):
        origin = self._git('symbolic-ref', 'HEAD')
        first = self._managed_step()
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'moved-t1')
        marker = self._git('for-each-ref', '--format=%(refname)', 'refs/udh/plan/')
        base = self._git('rev-parse', origin)
        self._git('update-ref', origin, first.commit_sha)
        self._git('update-ref', '-d', marker)
        self._git('update-ref', marker.replace('/' + base + '/', '/' + first.commit_sha + '/'), first.commit_sha)
        refs = self._git('show-ref', '--head')
        with self.assertRaises(CoreError):
            self._managed_step(second=True)
        self.assertEqual(self._git('show-ref', '--head'), refs)
        self.assertEqual(self.core.show(self.run2.run_id).state, 'PENDING')

    def test_managed_plan_refuses_unrecorded_tip(self):
        first = self._managed_step()
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'plan-diverge')
        self._git('commit', '--allow-empty', '-m', 'outside')
        refs = self._git('show-ref', '--head')
        with self.assertRaisesRegex(CoreError, 'histórico persistido'):
            self._managed_step(second=True)
        self.assertEqual(self._git('show-ref', '--head'), refs)
        self.assertEqual(self.core.show(self.run2.run_id).state, 'PENDING')

    def test_managed_plan_cannot_adopt_started_plan(self):
        self._managed_step(managed=False)
        refs = self._git('show-ref', '--head')
        with self.assertRaisesRegex(CoreError, 'Adoção recusada'):
            self._managed_step()
        self.assertEqual(self._git('show-ref', '--head'), refs)

    def test_managed_plan_dirty_or_invalid_context_no_branch(self):
        refs = self._git('show-ref', '--head')
        (self.ws / 'extra').write_text('keep')
        self.assertEqual(self._managed_step().status, 'PLAN_BLOCKED')
        self.assertEqual(self._git('show-ref', '--head'), refs)
        self.assertEqual((self.ws / 'extra').read_text(), 'keep')
        (self.ws / 'extra').unlink()
        result = self._managed_step(context_refs_by_ticket={'T1': {'messages': ['unsafe']}})
        self.assertEqual(result.status, 'PLAN_BLOCKED')
        self.assertEqual(self._git('show-ref', '--head'), refs)

    def _setup_new_plan(self, *, change_id: str, spec_version: str = '1', spec_sha256: str = '1' * 64, expected=None):
        spec = _two_ticket_spec(spec_version=spec_version, spec_sha256=spec_sha256)
        spec['change_id'] = change_id
        ref = _ref(spec)
        self.core.approve_ticket_input(spec, expected=expected)
        rev = 1 if expected is None else expected[1] + 1
        plan = self.core.materialize_ticket_plan(ref, expected_revision=rev)
        plan_sha = plan['plan_sha256']
        self.core.reconcile_ticket_plan(ref, expected_revision=rev, plan_sha256=plan_sha)
        r1 = self.core.create_managed_ticket_run(
            ref, approval_revision=rev, plan_sha256=plan_sha,
            ticket_id='T1', request_id=f'req-{change_id}-r{rev}-t1', mode='STANDARD',
        )
        r2 = self.core.create_managed_ticket_run(
            ref, approval_revision=rev, plan_sha256=plan_sha,
            ticket_id='T2', request_id=f'req-{change_id}-r{rev}-t2', mode='STANDARD',
        )
        for tid, run_obj, at_info, msha, test_name in (
            ('T1', r1, self.at1, self.at1_msha, 'test_u_t1.TestU1.test_t1'),
            ('T2', r2, self.at2, self.at2_msha, 'test_u_t2.TestU2.test_t2'),
        ):
            self.core.register_managed_ticket_contract(
                run_obj.run_id, expected_revision=0, trust_store=self.trust,
                contract={
                    'approval_ref': f'app-{change_id}-r{rev}-{tid}',
                    'at_version': at_info['at_version'],
                    'at_manifest_sha256': msha,
                    'coverage': [{'task_id': tid, 'criterion_id': spec['tasks'][tid][0], 'test_ids': [test_name]}],
                    'context_ids': [], 'allowed_context_ids': [], 'unresolved_gaps': [],
                },
            )
        return ref, rev, plan_sha, r1, r2

    def _run_plan_through_delivery(
        self, ref, approval_revision: int, plan_sha: str, run1, run2, *,
        label: str, managed: bool = True, deliver: bool = True, noop: bool = False,
    ):
        phase = {'step': 't1'}
        smoke = _RecordingSmokeRunner(core_service=self.core, trust_store=self.trust)

        def make_runner(adapter):
            def run(**kwargs):
                if not noop:
                    (self.ws / 'app.py').write_text(f'# {label} {adapter}\n', encoding='utf-8')
                return AgentExecutionResult(
                    adapter, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return run

        def runtime(kwargs):
            if phase['step'] == 't1':
                tests = ['test_u_t1.TestU1.test_t1']
            elif phase['step'] == 't2':
                tests = ['test_u_t2.TestU2.test_t2']
            else:
                tests = ['test_u_f05.TestF05.test_int']
            return self._passing_runtime(tests)(kwargs)

        def make_orch():
            return PlanOrchestrator(
                core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
                runtime_manager=_ArtifactStubRuntimeManager(runtime),
                smoke_runner=smoke,  # type: ignore[arg-type]
                managed_local_git=managed,
                env_probes=_ready_probes(),
                adapter_runners={'pi': make_runner('pi'), 'opencode': make_runner('opencode')},
            )

        r1 = make_orch().run_next(ref, approval_revision=approval_revision, plan_sha256=plan_sha)
        self.assertEqual(r1.status, 'AWAITING_INDEPENDENT_REVIEW')
        self._external_accept(run1.run_id, r1.at_evidence_id, f'{label}-t1')

        phase['step'] = 't2'
        r2 = make_orch().run_next(ref, approval_revision=approval_revision, plan_sha256=plan_sha)
        self.assertEqual(r2.status, 'AWAITING_INDEPENDENT_REVIEW')
        self._external_accept(run2.run_id, r2.at_evidence_id, f'{label}-t2')

        phase['step'] = 'f05'
        final = make_orch().run_next(
            ref, approval_revision=approval_revision, plan_sha256=plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
            deliver=deliver,
        )
        return make_orch(), r1, r2, final

    def test_managed_plan_explicit_promotion_idempotency_and_reopen_blocked(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')

        # 1. Executar até READY_FOR_DELIVERY sem entrega: promote_plan recusa com ConflictError
        orch, _r1, _r2, ready = self._run_plan_through_delivery(
            self.ref, 1, self.plan_sha, self.run1, self.run2, label='p1', deliver=False,
        )
        self.assertEqual(ready.status, 'READY_FOR_DELIVERY')
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        refs_before = self._git('show-ref', '--head')
        with self.assertRaises(ConflictError):
            orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_before)

        # 2. Entregar (deliver=True -> DELIVERED) ainda NÃO move a origem
        delivered = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
            deliver=True,
        )
        self.assertEqual(delivered.status, 'DELIVERED')
        self.assertEqual(self._git('rev-parse', 'release/local'), base)

        # Enquanto P1 não for promovido, abrir outro plano no workspace falha fechado
        ref2, rev2, sha2, r2_1, _r2_2 = self._setup_new_plan(change_id='change-6-orch-blocked-p2', spec_sha256='2' * 64)
        refs_before_p2 = self._git('show-ref', '--head')
        with self.assertRaises(HandoffError):
            orch.run_next(ref2, approval_revision=rev2, plan_sha256=sha2)
        self.assertEqual(self._git('show-ref', '--head'), refs_before_p2)
        self.assertEqual(self.core.show(r2_1.run_id).state, 'PENDING')

        # 3. Promoção explícita pós-DELIVERED
        promo = orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(promo.status, 'PROMOTED')
        self.assertEqual(promo.reason_code, 'PLAN_BRANCH_PROMOTED')
        self.assertFalse(promo.already_promoted)
        self.assertEqual(promo.origin_ref, 'refs/heads/release/local')
        self.assertEqual(promo.base_commit_sha, base)
        self.assertEqual(promo.promoted_commit_sha, delivered.commit_sha)
        self.assertEqual(promo.artifact_digest, delivered.artifact_digest)
        self.assertEqual(promo.f05_evidence_id, delivered.f05_evidence_id)
        self.assertEqual(promo.smoke_evidence_id, delivered.smoke_evidence_id)
        self.assertEqual(json.loads(json.dumps(promo.to_dict())), promo.to_dict())
        with self.assertRaises(TypeError):
            promo.delivery['delivery_stage'] = 'OTHER'  # type: ignore[index]

        self.assertEqual(self._git('symbolic-ref', 'HEAD'), 'refs/heads/release/local')
        self.assertEqual(self._git('rev-parse', 'release/local'), delivered.commit_sha)
        self.assertEqual(self._git('rev-parse', promo.promoted_ref), delivered.commit_sha)
        self.assertEqual(self._git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self._git('for-each-ref', 'refs/heads/udh/plan/'), '')
        clean = verify_worktree_clean(self.git_dir, self.ws)
        self.assertEqual(clean['head_commit_sha'], delivered.commit_sha)

        # 4. Replay idempotente retorna ALREADY_PROMOTED sem escrita Git; run_next para o plano promovido é bloqueado
        refs_after = self._git('show-ref', '--head')
        replay = orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(replay.status, 'ALREADY_PROMOTED')
        self.assertEqual(replay.reason_code, 'PLAN_BRANCH_ALREADY_PROMOTED')
        self.assertTrue(replay.already_promoted)
        self.assertEqual(replay.promoted_commit_sha, delivered.commit_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_after)

        with self.assertRaises(HandoffError):
            orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_after)

    def test_managed_plan_next_plan_new_change_and_new_revision_and_unmanaged_resume(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')

        orch1, _r1, _r2, d1 = self._run_plan_through_delivery(
            self.ref, 1, self.plan_sha, self.run1, self.run2, label='p1', deliver=True,
        )
        p1 = orch1.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        c1 = p1.promoted_commit_sha
        self.assertNotEqual(c1, base)

        # Novo change_id no mesmo workspace parte de c1, preserva c1 em falha/rollback e promove c1 -> c2
        ref2, rev2, sha2, r2_1, r2_2 = self._setup_new_plan(change_id='change-6-orch-next', spec_sha256='2' * 64)
        blocked_p2 = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._failing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
            adapter_runners={
                name: (lambda **k: (
                    (self.ws / 'app.py').write_text('# p2 fail\n', encoding='utf-8'),
                    AgentExecutionResult(
                        name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                        ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                    ),
                )[1])
                for name in ('pi', 'opencode')
            },
        ).run_next(ref2, approval_revision=rev2, plan_sha256=sha2, budget=ExecutionBudget(max_attempts=1))
        self.assertEqual(blocked_p2.status, 'PLAN_BLOCKED')
        self.assertEqual(self._git('rev-parse', 'release/local'), c1)
        self.assertEqual(verify_worktree_clean(self.git_dir, self.ws)['head_commit_sha'], c1)

        self.core.unblock_v4(r2_1.run_id, blocked_p2.run_revision, 'unblock-p2-t1', 'Retomar P2')
        orch2, _p2r1, _p2r2, _d2 = self._run_plan_through_delivery(
            ref2, rev2, sha2, r2_1, r2_2, label='p2', deliver=True,
        )
        p2 = orch2.promote_plan(ref2, approval_revision=rev2, plan_sha256=sha2)
        c2 = p2.promoted_commit_sha
        self.assertEqual(p2.base_commit_sha, c1)
        self.assertEqual(self._git('rev-parse', 'release/local'), c2)
        self.assertEqual(self._git('rev-parse', p1.promoted_ref), c1)
        self.assertEqual(self._git('rev-parse', p2.promoted_ref), c2)

        # Replay de P1 após origin avançar para c2 falha fechado
        with self.assertRaises(HandoffError):
            orch1.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # Nova revisão aprovada (approval_revision=2) do mesmo change_id (change-6-orch)
        ref_r2, rev_r2, sha_r2, r3_1, r3_2 = self._setup_new_plan(
            change_id='change-6-orch', spec_version='2', spec_sha256='3' * 64, expected=(self.ref, 1),
        )
        orch3, _p3r1, _p3r2, _d3 = self._run_plan_through_delivery(
            ref_r2, rev_r2, sha_r2, r3_1, r3_2, label='p3', deliver=True,
        )
        p3 = orch3.promote_plan(ref_r2, approval_revision=rev_r2, plan_sha256=sha_r2)
        c3 = p3.promoted_commit_sha
        self.assertEqual(p3.base_commit_sha, c2)
        self.assertEqual(self._git('rev-parse', 'release/local'), c3)

        # Revisão 1 substituída recusa promoção com ConflictError
        with self.assertRaises(ConflictError):
            orch1.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # Retorno ao modo não gerenciado (managed_local_git=False) funciona normalmente
        ref_r3, rev_r3, sha_r3, r4_1, r4_2 = self._setup_new_plan(
            change_id='change-6-orch', spec_version='3', spec_sha256='4' * 64, expected=(ref_r2, 2),
        )
        _orch4, _p4r1, _p4r2, d4 = self._run_plan_through_delivery(
            ref_r3, rev_r3, sha_r3, r4_1, r4_2, label='p4-unmanaged', managed=False, deliver=True,
        )
        self.assertEqual(d4.status, 'DELIVERED')
        self.assertEqual(self._git('symbolic-ref', 'HEAD'), 'refs/heads/release/local')

    def test_managed_plan_promote_refuses_preconditions_and_tampering_fail_closed(self):
        # 1. managed_local_git=False -> PlanOrchestrationError
        orch_off = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=False, env_probes=_ready_probes(),
        )
        with self.assertRaises(PlanOrchestrationError):
            orch_off.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # 2. Plano ainda não concluído (tickets PENDING) -> ConflictError
        orch_on = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
        )
        with self.assertRaises(ConflictError):
            orch_on.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # 3. Plano entregue no modo não gerenciado não pode ser promovido
        ref_unm, rev_unm, sha_unm, u1, u2 = self._setup_new_plan(change_id='change-6-unm', spec_sha256='5' * 64)
        _o_u, _ur1, _ur2, d_unm = self._run_plan_through_delivery(
            ref_unm, rev_unm, sha_unm, u1, u2, label='unm', managed=False, deliver=True,
        )
        self.assertEqual(d_unm.status, 'DELIVERED')
        refs_unm = self._git('show-ref', '--head')
        with self.assertRaises(HandoffError):
            orch_on.promote_plan(ref_unm, approval_revision=rev_unm, plan_sha256=sha_unm)
        self.assertEqual(self._git('show-ref', '--head'), refs_unm)

        # 4. Plano gerenciado DELIVERED para testes de adulteração e lock
        orch_m, _mr1, _mr2, d_m = self._run_plan_through_delivery(
            self.ref, 1, self.plan_sha, self.run1, self.run2, label='tamper', managed=True, deliver=True,
        )
        refs_before = self._git('show-ref', '--head')

        # Worktree sujo
        (self.ws / 'dirty.tmp').write_text('x', encoding='utf-8')
        with self.assertRaises(HandoffError):
            orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        (self.ws / 'dirty.tmp').unlink()
        self.assertEqual(self._git('show-ref', '--head'), refs_before)

        # Lock concorrente em outro processo
        script = """
import sys, time
from pathlib import Path
from udh.execution.handoff import lock_plan_git
with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
    sys.stdout.write('locked\\n')
    sys.stdout.flush()
    time.sleep(float(sys.argv[3]))
"""
        proc = subprocess.Popen(
            [sys.executable, '-B', '-c', script, str(self.git_dir), str(self.ws), '2.0'],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(proc.stdout.readline().strip(), 'locked')  # type: ignore[union-attr]
            with self.assertRaises(HandoffError):
                orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_before)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

        # Artefato adulterado na TrustStore -> HandoffError
        art_file = self.trust.root / 'artifacts' / d_m.artifact_digest / 'tree' / 'app.py'
        art_orig = art_file.read_bytes()
        os.chmod(art_file, 0o644)
        art_file.write_bytes(b'# tampered\n')
        try:
            with self.assertRaises(HandoffError):
                orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_before)
        finally:
            art_file.write_bytes(art_orig)
            os.chmod(art_file, 0o444)

        # Contrato B4.2 selado adulterado (selo de AT do ticket 1 removido temporariamente) -> HandoffError
        at1_dir, _ = self.trust.verify_sealed_at(self.at1['at_version'])
        at1_test = at1_dir / 'test_u_t1.py'
        at1_orig = at1_test.read_bytes()
        os.chmod(at1_test, 0o644)
        at1_test.write_bytes(b'# tampered at\n')
        try:
            with self.assertRaises(HandoffError):
                orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_before)
        finally:
            at1_test.write_bytes(at1_orig)
            os.chmod(at1_test, 0o444)

        # Evidência F-05 adulterada na TrustStore -> HandoffError
        int_run = self.core.show(d_m.integration_run_id)
        f05_ev = next(e for e in int_run.evidence_refs if e.evidence_id == d_m.f05_evidence_id)
        ev_file = self.trust.root / f05_ev.summary_ref
        orig_bytes = ev_file.read_bytes()
        os.chmod(ev_file, 0o644)
        ev_file.write_bytes(b'{"tampered": true}\n')
        try:
            with self.assertRaises(HandoffError):
                orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_before)
        finally:
            ev_file.write_bytes(orig_bytes)
            os.chmod(ev_file, 0o444)

        # Pendência UNKNOWN ativa na integração -> ConflictError (sem alterar Git nem arquivos)
        ws_before = {p.name: p.read_bytes() for p in self.ws.iterdir()}
        self.core.record_checkpoint(
            int_run.run_id, expected_revision=int_run.revision, request_id='int-unk-1',
            last_confirmed_step='before-promo', unknown_pendencies=('reconcile',),
        )
        rev_after_unk = self.core.show(int_run.run_id).revision
        with self.assertRaises(ConflictError):
            orch_m.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_before)
        self.assertEqual({p.name: p.read_bytes() for p in self.ws.iterdir()}, ws_before)
        self.assertEqual(self.core.show(int_run.run_id).revision, rev_after_unk)

    def test_managed_plan_promote_noop_plan(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')
        orch, _r1, _r2, delivered = self._run_plan_through_delivery(
            self.ref, 1, self.plan_sha, self.run1, self.run2, label='noop', managed=True, deliver=True, noop=True,
        )
        self.assertEqual(delivered.status, 'DELIVERED')
        self.assertEqual(delivered.commit_sha, base)
        promo = orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(promo.status, 'PROMOTED')
        self.assertEqual(promo.base_commit_sha, base)
        self.assertEqual(promo.promoted_commit_sha, base)
        self.assertEqual(self._git('symbolic-ref', 'HEAD'), 'refs/heads/release/local')
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        replay = orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(replay.status, 'ALREADY_PROMOTED')

    def _sqlite_dump(self) -> list[str]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            return list(conn.iterdump())

    def test_managed_plan_abandon_blocked_preserves_sqlite_and_allows_next_plan(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')

        first = self._managed_step()
        self.assertEqual(first.status, 'AWAITING_INDEPENDENT_REVIEW')
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'ab-p1-t1')

        blocked = self._managed_step(second=True, fail=True, budget=ExecutionBudget(max_attempts=1))
        self.assertEqual(blocked.status, 'PLAN_BLOCKED')
        self.assertEqual(self.core.show(self.run2.run_id).state, 'BLOCKED')
        c1 = first.commit_sha
        self.assertEqual(verify_worktree_clean(self.git_dir, self.ws)['head_commit_sha'], c1)

        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
        )
        status_active = orch.plan_git_status(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(status_active.state, 'ACTIVE')
        self.assertTrue(status_active.worktree_clean)
        self.assertEqual(status_active.commits, (c1,))
        self.assertEqual([f['path'] for f in status_active.changed_files], ['app.py'])

        sql_before = self._sqlite_dump()
        ab = orch.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._sqlite_dump(), sql_before)
        self.assertEqual(ab.status, 'ABANDONED')
        self.assertEqual(ab.reason_code, 'PLAN_BRANCH_ABANDONED')
        self.assertFalse(ab.already_abandoned)
        self.assertEqual(ab.origin_ref, 'refs/heads/release/local')
        self.assertEqual(ab.base_commit_sha, base)
        self.assertEqual(ab.abandoned_commit_sha, c1)
        self.assertEqual(dict(ab.ticket_states), {'T1': 'DONE', 'T2': 'BLOCKED'})
        self.assertIsNone(ab.integration_state)
        self.assertEqual(json.loads(json.dumps(ab.to_dict())), ab.to_dict())
        with self.assertRaises(TypeError):
            ab.ticket_states['T1'] = 'PENDING'  # type: ignore[index]

        self.assertEqual(self._git('symbolic-ref', 'HEAD'), 'refs/heads/release/local')
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        self.assertEqual(self._git('rev-parse', ab.abandoned_ref), c1)
        self.assertEqual(self._git('merge-base', '--is-ancestor', base, c1), '')
        self.assertEqual(self._git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self._git('for-each-ref', 'refs/heads/udh/plan/'), '')
        self.assertEqual(verify_worktree_clean(self.git_dir, self.ws)['head_commit_sha'], base)
        self.assertEqual((self.ws / 'app.py').read_text(encoding='utf-8'), '# base\n')

        # Replay idempotente, bloqueio de reabertura/promoção e leitura ABANDONED
        refs_after = self._git('show-ref', '--head')
        replay = orch.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(replay.status, 'ALREADY_ABANDONED')
        self.assertEqual(replay.reason_code, 'PLAN_BRANCH_ALREADY_ABANDONED')
        self.assertTrue(replay.already_abandoned)
        self.assertEqual(replay.abandoned_commit_sha, c1)
        self.assertEqual(self._git('show-ref', '--head'), refs_after)
        self.assertEqual(self._sqlite_dump(), sql_before)

        with self.assertRaises(HandoffError):
            orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        with self.assertRaises(ConflictError):
            orch.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_after)

        st_ab = orch.plan_git_status(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(st_ab.state, 'ABANDONED')
        self.assertEqual(st_ab.commits, (c1,))
        self.assertIsNone(st_ab.worktree_clean)

        # P2 (novo change_id) parte de base, preserva origin em falha/rollback e promove preservando refs de P1
        ref2, rev2, sha2, r2_1, r2_2 = self._setup_new_plan(change_id='change-6-orch-after-ab', spec_sha256='2' * 64)
        blocked_p2 = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._failing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
            adapter_runners={
                name: (lambda **k: (
                    (self.ws / 'app.py').write_text('# p2 fail\n', encoding='utf-8'),
                    AgentExecutionResult(
                        name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                        ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                    ),
                )[1])
                for name in ('pi', 'opencode')
            },
        ).run_next(ref2, approval_revision=rev2, plan_sha256=sha2, budget=ExecutionBudget(max_attempts=1))
        self.assertEqual(blocked_p2.status, 'PLAN_BLOCKED')
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        self.assertEqual(orch.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha).status, 'ALREADY_ABANDONED')

        self.core.unblock_v4(r2_1.run_id, blocked_p2.run_revision, 'unblock-p2-ab', 'Retomar P2')
        orch2, _p2r1, _p2r2, _d2 = self._run_plan_through_delivery(
            ref2, rev2, sha2, r2_1, r2_2, label='p2-ab', deliver=True,
        )
        p2 = orch2.promote_plan(ref2, approval_revision=rev2, plan_sha256=sha2)
        c2 = p2.promoted_commit_sha
        self.assertEqual(p2.base_commit_sha, base)
        self.assertEqual(self._git('rev-parse', 'release/local'), c2)
        self.assertEqual(self._git('rev-parse', ab.abandoned_ref), c1)
        self.assertEqual(orch.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha).status, 'ALREADY_ABANDONED')

        # P3 (nova approval_revision do change_id de P1): revisão 1 substituída recusa com ConflictError; P3 roda e promove
        ref_r2, rev_r2, sha_r2, r3_1, r3_2 = self._setup_new_plan(
            change_id='change-6-orch', spec_version='2', spec_sha256='3' * 64, expected=(self.ref, 1),
        )
        with self.assertRaises(ConflictError):
            orch.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        orch3, _p3r1, _p3r2, _d3 = self._run_plan_through_delivery(
            ref_r2, rev_r2, sha_r2, r3_1, r3_2, label='p3-rev2', deliver=True,
        )
        p3 = orch3.promote_plan(ref_r2, approval_revision=rev_r2, plan_sha256=sha_r2)
        self.assertEqual(p3.base_commit_sha, c2)

        # Retorno ao modo não gerenciado funciona normalmente
        ref_r3, rev_r3, sha_r3, r4_1, r4_2 = self._setup_new_plan(
            change_id='change-6-orch', spec_version='3', spec_sha256='4' * 64, expected=(ref_r2, 2),
        )
        _o4, _r41, _r42, d4 = self._run_plan_through_delivery(
            ref_r3, rev_r3, sha_r3, r4_1, r4_2, label='p4-unm', managed=False, deliver=True,
        )
        self.assertEqual(d4.status, 'DELIVERED')

    def test_managed_plan_abandon_delivered_unpromoted_interrupted_and_noop(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')

        # Caso A: DELIVERED não promovido pode ser abandonado e depois bloqueia promote_plan
        orch1, _r1, _r2, delivered = self._run_plan_through_delivery(
            self.ref, 1, self.plan_sha, self.run1, self.run2, label='deliv-ab', deliver=True,
        )
        self.assertEqual(delivered.status, 'DELIVERED')
        ab_del = orch1.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(ab_del.status, 'ABANDONED')
        self.assertEqual(ab_del.integration_state, 'DONE')
        self.assertEqual(ab_del.abandoned_commit_sha, delivered.commit_sha)
        self.assertEqual(self._git('rev-parse', 'release/local'), base)
        self.assertEqual(self._git('rev-parse', ab_del.abandoned_ref), delivered.commit_sha)
        with self.assertRaises(HandoffError):
            orch1.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # Caso B: IN_PROGRESS interrompido após VERIFIED_PASS
        ref2, rev2, sha2, r2_1, r2_2 = self._setup_new_plan(change_id='change-6-ab-int', spec_sha256='2' * 64)

        def ok_runner(**kwargs):
            (self.ws / 'app.py').write_text('# interrupted pass\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        orch2 = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
            adapter_runners={'pi': ok_runner, 'opencode': ok_runner},
        )
        with patch.object(TrustedExecutor, 'complete_verified_run', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                orch2.run_next(ref2, approval_revision=rev2, plan_sha256=sha2)
        tip_int = self._git('rev-parse', 'HEAD')
        self.assertNotEqual(tip_int, base)
        ab_int = orch2.abandon_plan(ref2, approval_revision=rev2, plan_sha256=sha2)
        self.assertEqual(ab_int.status, 'ABANDONED')
        self.assertEqual(dict(ab_int.ticket_states), {'T1': 'IN_PROGRESS', 'T2': 'PENDING'})
        self.assertEqual(ab_int.abandoned_commit_sha, tip_int)
        self.assertEqual(self._git('rev-parse', 'release/local'), base)

        # Caso C: no-op ativo (tip == base)
        ref3, rev3, sha3, r3_1, r3_2 = self._setup_new_plan(change_id='change-6-ab-noop', spec_sha256='3' * 64)
        orch3, _n1, _n2, d_noop = self._run_plan_through_delivery(
            ref3, rev3, sha3, r3_1, r3_2, label='noop-ab', deliver=False, noop=True,
        )
        self.assertEqual(d_noop.commit_sha, base)
        ab_noop = orch3.abandon_plan(ref3, approval_revision=rev3, plan_sha256=sha3)
        self.assertEqual(ab_noop.status, 'ABANDONED')
        self.assertEqual(ab_noop.base_commit_sha, base)
        self.assertEqual(ab_noop.abandoned_commit_sha, base)

    def test_managed_plan_abandon_refuses_preconditions_and_tampering_fail_closed(self):
        # 1. managed_local_git=False -> PlanOrchestrationError
        orch_off = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=False, env_probes=_ready_probes(),
        )
        with self.assertRaises(PlanOrchestrationError):
            orch_off.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # 2. Plano não iniciado (PENDING) -> ConflictError
        orch_on = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
        )
        refs0 = self._git('show-ref', '--head')
        sql0 = self._sqlite_dump()
        with self.assertRaises(ConflictError):
            orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs0)
        self.assertEqual(self._sqlite_dump(), sql0)

        # 3. Plano iniciado em modo não gerenciado -> HandoffError
        ref_unm, rev_unm, sha_unm, u1, u2 = self._setup_new_plan(change_id='change-6-ab-unm', spec_sha256='5' * 64)
        self._run_plan_through_delivery(ref_unm, rev_unm, sha_unm, u1, u2, label='unm', managed=False, deliver=False)
        refs_unm = self._git('show-ref', '--head')
        with self.assertRaises(HandoffError):
            orch_on.abandon_plan(ref_unm, approval_revision=rev_unm, plan_sha256=sha_unm)
        self.assertEqual(self._git('show-ref', '--head'), refs_unm)

        # 4. Ativa P1 com .gitignore e commit T1 aceito
        (self.ws / '.gitignore').write_text('*.ign\n', encoding='utf-8')
        commit_handoff_snapshot(self.git_dir, self.ws, message='gitignore base')
        first = self._managed_step()
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'ab-tamper-t1')
        refs_active = self._git('show-ref', '--head')
        sql_active = self._sqlite_dump()

        # Worktree sujo + arquivo ignorado
        for fname, content in (('dirty.tmp', 'x'), ('ignored.ign', 'y')):
            (self.ws / fname).write_text(content, encoding='utf-8')
            with self.assertRaises(HandoffError):
                orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            (self.ws / fname).unlink()
            self.assertEqual(self._git('show-ref', '--head'), refs_active)

        # Outro plano ativo no workspace -> HandoffError
        ref_other, rev_other, sha_other, _o1, _o2 = self._setup_new_plan(change_id='change-6-ab-other', spec_sha256='6' * 64)
        with self.assertRaises(HandoffError):
            orch_on.abandon_plan(ref_other, approval_revision=rev_other, plan_sha256=sha_other)
        self.assertEqual(self._git('show-ref', '--head'), refs_active)

        # Pendência UNKNOWN ativa em ticket -> ConflictError
        r2_now = self.core.show(self.run2.run_id)
        self.core.record_checkpoint(
            self.run2.run_id, expected_revision=r2_now.revision, request_id='ab-unk-t2',
            last_confirmed_step='pending-unk', unknown_pendencies=('pending-rec',),
        )
        with self.assertRaises(ConflictError):
            orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_active)
        self.core.record_checkpoint(
            self.run2.run_id, expected_revision=self.core.show(self.run2.run_id).revision, request_id='ab-unk-clear',
            last_confirmed_step='reconciled', unknown_pendencies=(),
        )

        # Contrato B4.2 adulterado na TrustStore -> HandoffError
        at1_dir, _ = self.trust.verify_sealed_at(self.at1['at_version'])
        at1_test = at1_dir / 'test_u_t1.py'
        at1_orig = at1_test.read_bytes()
        os.chmod(at1_test, 0o644)
        at1_test.write_bytes(b'# tampered\n')
        try:
            with self.assertRaises(HandoffError):
                orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_active)
        finally:
            at1_test.write_bytes(at1_orig)
            os.chmod(at1_test, 0o444)

        # Lock concorrente em outro processo -> HandoffError
        script = """
import sys, time
from pathlib import Path
from udh.execution.handoff import lock_plan_git
with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
    sys.stdout.write('locked\\n')
    sys.stdout.flush()
    time.sleep(float(sys.argv[3]))
"""
        proc = subprocess.Popen(
            [sys.executable, '-B', '-c', script, str(self.git_dir), str(self.ws), '2.0'],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(proc.stdout.readline().strip(), 'locked')  # type: ignore[union-attr]
            with self.assertRaises(HandoffError):
                orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
            self.assertEqual(self._git('show-ref', '--head'), refs_active)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

        # Ponta divergente dos checkpoints -> HandoffError
        self._git('commit', '--allow-empty', '-m', 'outside-tip')
        refs_div = self._git('show-ref', '--head')
        with self.assertRaises(HandoffError):
            orch_on.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self._git('show-ref', '--head'), refs_div)

        # Limpa para validar plano promovido e pendência UNKNOWN na integração
        self._git('update-ref', self._git('symbolic-ref', 'HEAD'), first.commit_sha)
        self._git('read-tree', '--reset', '-u', first.commit_sha)
        self._external_accept(self.run2.run_id, self._managed_step(second=True).at_evidence_id, 'ab-tamper-t2')
        orch_fin = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_f05.TestF05.test_int'])),
            smoke_runner=_RecordingSmokeRunner(core_service=self.core, trust_store=self.trust),  # type: ignore[arg-type]
            managed_local_git=True, env_probes=_ready_probes(),
        )
        deliv = orch_fin.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
            deliver=True,
        )
        int_run = self.core.show(deliv.integration_run_id)
        self.core.record_checkpoint(
            int_run.run_id, expected_revision=int_run.revision, request_id='ab-int-unk',
            last_confirmed_step='int-done', unknown_pendencies=('reconcile-int',),
        )
        with self.assertRaises(ConflictError):
            orch_fin.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.core.record_checkpoint(
            int_run.run_id, expected_revision=self.core.show(int_run.run_id).revision, request_id='ab-int-clr',
            last_confirmed_step='int-clr', unknown_pendencies=(),
        )
        orch_fin.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        with self.assertRaises(HandoffError):
            orch_fin.abandon_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(len(sql_active) > 0, True)

    def test_managed_plan_git_status_lifecycle_readonly_and_errors(self):
        self._git('branch', '-m', 'release/local')
        base = self._git('rev-parse', 'HEAD')
        orch_off = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=False, env_probes=_ready_probes(),
        )
        with self.assertRaises(PlanOrchestrationError):
            orch_off.plan_git_status(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
        )
        ref2, rev2, sha2, r2_1, _r2_2 = self._setup_new_plan(change_id='change-6-st-p2', spec_sha256='2' * 64)

        def check_readonly(target_ref, target_rev, target_sha):
            refs_b = self._git('show-ref', '--head')
            idx_bytes = (self.git_dir / 'index').read_bytes()
            idx_mtime = (self.git_dir / 'index').stat().st_mtime_ns
            sql_b = self._sqlite_dump()
            s1 = orch.plan_git_status(target_ref, approval_revision=target_rev, plan_sha256=target_sha)
            s2 = orch.plan_git_status(target_ref, approval_revision=target_rev, plan_sha256=target_sha)
            self.assertEqual(s1, s2)
            self.assertEqual(s1.to_dict(), json.loads(json.dumps(s1.to_dict())))
            self.assertEqual(self._git('show-ref', '--head'), refs_b)
            self.assertEqual((self.git_dir / 'index').read_bytes(), idx_bytes)
            self.assertEqual((self.git_dir / 'index').stat().st_mtime_ns, idx_mtime)
            self.assertEqual(self._sqlite_dump(), sql_b)
            return s1

        st_ns = check_readonly(self.ref, 1, self.plan_sha)
        self.assertEqual(st_ns.state, 'NOT_STARTED')
        self.assertEqual(st_ns.base_commit_sha, base)
        self.assertIsNone(st_ns.tip_commit_sha)

        first = self._managed_step()
        st_act = check_readonly(self.ref, 1, self.plan_sha)
        self.assertEqual(st_act.state, 'ACTIVE')
        self.assertTrue(st_act.worktree_clean)
        self.assertEqual(st_act.commits, (first.commit_sha,))
        self.assertEqual(st_act.files_changed, 1)
        with self.assertRaises(TypeError):
            st_act.changed_files[0]['path'] = 'x'  # type: ignore[index]

        (self.ws / 'dirty.tmp').write_text('d', encoding='utf-8')
        st_dirty = check_readonly(self.ref, 1, self.plan_sha)
        self.assertEqual(st_dirty.state, 'ACTIVE')
        self.assertFalse(st_dirty.worktree_clean)
        (self.ws / 'dirty.tmp').unlink()

        # OTHER_PLAN_ACTIVE não vaza dados de P1
        st_other = check_readonly(ref2, rev2, sha2)
        self.assertEqual(st_other.state, 'OTHER_PLAN_ACTIVE')
        self.assertIsNone(st_other.origin_ref)
        self.assertIsNone(st_other.base_commit_sha)
        self.assertIsNone(st_other.tip_commit_sha)
        self.assertIsNone(st_other.head_ref)
        self.assertIsNone(st_other.head_commit_sha)
        self.assertEqual(st_other.commits, ())

        # Conclui e promove P1 -> PROMOTED
        self._external_accept(self.run1.run_id, first.at_evidence_id, 'st-t1')
        second = self._managed_step(second=True)
        self._external_accept(self.run2.run_id, second.at_evidence_id, 'st-t2')
        orch_del = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_f05.TestF05.test_int'])),
            smoke_runner=_RecordingSmokeRunner(core_service=self.core, trust_store=self.trust),  # type: ignore[arg-type]
            managed_local_git=True, env_probes=_ready_probes(),
        )
        orch_del.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
            deliver=True,
        )
        p1 = orch_del.promote_plan(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        st_prom = check_readonly(self.ref, 1, self.plan_sha)
        self.assertEqual(st_prom.state, 'PROMOTED')
        self.assertEqual(st_prom.record_ref, p1.promoted_ref)
        self.assertEqual(st_prom.commits, (first.commit_sha, second.commit_sha))

        # Inicia P2 e abandona -> ABANDONED
        PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._failing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
            adapter_runners={
                'pi': lambda **k: (
                    (self.ws / 'app.py').write_text('# st p2\n', encoding='utf-8'),
                    AgentExecutionResult(
                        'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                        ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                    ),
                )[1],
            },
        ).run_next(ref2, approval_revision=rev2, plan_sha256=sha2, budget=ExecutionBudget(max_attempts=1))
        self.assertEqual(self.core.show(r2_1.run_id).state, 'BLOCKED')
        ab2 = orch.abandon_plan(ref2, approval_revision=rev2, plan_sha256=sha2)
        st_ab2 = check_readonly(ref2, rev2, sha2)
        self.assertEqual(st_ab2.state, 'ABANDONED')
        self.assertEqual(st_ab2.record_ref, ab2.abandoned_ref)
        self.assertEqual(st_ab2.commits, ())

        # Revisão substituída -> ConflictError
        ref_r2, rev_r2, sha_r2, _r3_1, _r3_2 = self._setup_new_plan(
            change_id='change-6-orch', spec_version='2', spec_sha256='9' * 64, expected=(self.ref, 1),
        )
        with self.assertRaises(ConflictError):
            orch.plan_git_status(self.ref, approval_revision=1, plan_sha256=self.plan_sha)

        # Ponta divergente dos checkpoints -> HandoffError
        PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            managed_local_git=True, env_probes=_ready_probes(),
            adapter_runners={
                'pi': lambda **k: (
                    (self.ws / 'app.py').write_text('# div status\n', encoding='utf-8'),
                    AgentExecutionResult(
                        'pi', '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                        ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                    ),
                )[1],
            },
        ).run_next(ref_r2, approval_revision=rev_r2, plan_sha256=sha_r2)
        self._git('commit', '--allow-empty', '-m', 'outside-status-div')
        with self.assertRaises(HandoffError):
            orch.plan_git_status(ref_r2, approval_revision=rev_r2, plan_sha256=sha_r2)

        # Lock concorrente -> HandoffError
        script = """
import sys, time
from pathlib import Path
from udh.execution.handoff import lock_plan_git
with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
    sys.stdout.write('locked\\n')
    sys.stdout.flush()
    time.sleep(float(sys.argv[3]))
"""
        proc = subprocess.Popen(
            [sys.executable, '-B', '-c', script, str(self.git_dir), str(self.ws), '2.0'],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(proc.stdout.readline().strip(), 'locked')  # type: ignore[union-attr]
            with self.assertRaises(HandoffError):
                orch.plan_git_status(ref2, approval_revision=rev2, plan_sha256=sha2)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

    def test_retry_persistence_unblock_second_round_and_reopen_survival(self):
        # Rodada 1: tentativa 1 falha funcional (TEST_FAILED) e tentativa 2 passa (VERIFIED_PASS) em T1,
        # depois testamos bloqueio por esgotamento e segunda rodada pós-UNBLOCK_RUN em T2.
        t1_calls: list[dict] = []
        t2_calls: list[dict] = []

        def pi_runner(**kwargs):
            t1_calls.append(kwargs)
            (self.ws / 'app.py').write_text(f'# pi tentativa {len(t1_calls)}\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.2.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                'ok', 'stop', 2, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        def opencode_runner(**kwargs):
            self.assertNotIn('max_output_tokens', kwargs)
            self.assertLessEqual(kwargs['limits'].timeout_seconds, 600.0)
            t2_calls.append(kwargs)
            (self.ws / 'app.py').write_text(f'# oc rodada {len(t2_calls)}\n', encoding='utf-8')
            return AgentExecutionResult(
                'opencode', '1.18.35', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                'ok', 'stop', 2, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        verify_attempt = {'n': 0}

        def f04_stub(kwargs):
            verify_attempt['n'] += 1
            if verify_attempt['n'] == 1:
                return self._failing_runtime(['test_u_t1.TestU1.test_t1'])(kwargs)
            if verify_attempt['n'] == 2:
                return self._passing_runtime(['test_u_t1.TestU1.test_t1'])(kwargs)
            if verify_attempt['n'] in (3, 4):
                return self._failing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
            return self._passing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)

        ticks = [0.0]

        def clock():
            ticks[0] += 1.0
            return ticks[0]

        orch = PlanOrchestrator(
            core_service=self.core,
            trust_store=self.trust,
            git_dir=self.git_dir,
            workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(f04_stub),
            smoke_runner=_RecordingSmokeRunner(core_service=self.core, trust_store=self.trust),  # type: ignore[arg-type]
            clock=clock,
            env_probes=_ready_probes(),
            adapter_runners={'pi': pi_runner, 'opencode': opencode_runner},
        )

        # T1 com max_attempt_seconds=800 (> 600s teto de ResourceLimits) -> retry e AWAITING_INDEPENDENT_REVIEW
        res1 = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=3, max_total_seconds=2000, max_attempt_seconds=800),
        )
        self.assertEqual(res1.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertTrue(res1.requires_independent_review)
        self.assertEqual(res1.ticket_id, 'T1')
        self.assertEqual(res1.adapter, 'pi')
        self.assertEqual(len(res1.attempts), 2)
        self.assertEqual([a['outcome'] for a in res1.attempts], ['TEST_FAILED', 'VERIFIED_PASS'])
        self.assertEqual(self.core.show(self.run1.run_id).state, 'DONE')

        # Retomada enquanto DONE sem aceite F-02 retorna AWAITING_INDEPENDENT_REVIEW idempotentemente sem reexecutar Pi
        res1_again = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res1_again.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(len(t1_calls), 2)

        # Aceite externo F-02 libera T2
        self._external_accept(self.run1.run_id, res1.at_evidence_id, 't1')

        # Rodada 1 de T2 esgota max_attempts=2 -> BLOCKED com ADR-025
        res2_blocked = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=2, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res2_blocked.status, 'PLAN_BLOCKED')
        self.assertEqual(res2_blocked.ticket_id, 'T2')
        self.assertEqual(res2_blocked.adapter, 'opencode')
        _assert_adr025(self, res2_blocked.explanation, 'FUNCTIONAL_FAILURE', 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual([a['outcome'] for a in res2_blocked.attempts], ['TEST_FAILED', 'TEST_FAILED'])
        self.assertEqual(self.core.show(self.run2.run_id).state, 'BLOCKED')

        # Retomada sem UNBLOCK_RUN devolve PLAN_BLOCKED sem auto-desbloquear
        res2_still_blocked = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res2_still_blocked.status, 'PLAN_BLOCKED')
        self.assertEqual(len(t2_calls), 2)

        # UNBLOCK_RUN externo + reabertura de SQLite -> rodada 2 com novo run_revision (4)
        self.core.unblock_v4(self.run2.run_id, 2, 'op-unblock-t2', 'Corrigido para rodada 2')
        self.core = CoreService(SQLiteStore(self.db_path))
        orch_reopened = PlanOrchestrator(
            core_service=self.core,
            trust_store=self.trust,
            git_dir=self.git_dir,
            workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(f04_stub),
            smoke_runner=_RecordingSmokeRunner(core_service=self.core, trust_store=self.trust),  # type: ignore[arg-type]
            clock=clock,
            env_probes=_ready_probes(),
            adapter_runners={'pi': pi_runner, 'opencode': opencode_runner},
        )
        res2_pass = orch_reopened.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=2, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res2_pass.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(res2_pass.adapter, 'opencode')

        # Reabrir SQLite e conferir preservação integral das duas rodadas (rev 1 e rev 4)
        reopened = CoreService(SQLiteStore(self.db_path))
        t1_persisted = reopened.list_ticket_execution_attempts(self.run1.run_id)
        t2_persisted = reopened.list_ticket_execution_attempts(self.run2.run_id)
        self.assertEqual([(a['run_revision'], a['attempt_number'], a['adapter'], a['outcome']) for a in t1_persisted], [
            (1, 1, 'pi', 'TEST_FAILED'),
            (1, 2, 'pi', 'VERIFIED_PASS'),
        ])
        self.assertEqual([(a['run_revision'], a['attempt_number'], a['adapter'], a['outcome']) for a in t2_persisted], [
            (1, 1, 'opencode', 'TEST_FAILED'),
            (1, 2, 'opencode', 'TEST_FAILED'),
            (4, 1, 'opencode', 'VERIFIED_PASS'),
        ])
        self.assertEqual(reopened.store.deep_check()['schema_version'], 10)

    def test_preconditions_single_adapter_dirty_worktree_unknown_and_disjoint_dag(self):
        # 1. Worktree sujo antes de iniciar ticket falha fechado
        (self.ws / 'untracked.txt').write_text('sujo\n', encoding='utf-8')
        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            env_probes=_ready_probes(),
            adapter_runners={'pi': lambda **k: self.fail('não deve executar')},
        )
        dirty_res = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(dirty_res.status, 'PLAN_BLOCKED')
        self.assertEqual(dirty_res.reason_code, 'HANDOFF_INTEGRITY_VIOLATION')
        self.assertEqual(self.core.show(self.run1.run_id).state, 'PENDING')
        (self.ws / 'untracked.txt').unlink()

        # 2. Pendência UNKNOWN ativa falha fechado
        self.core.record_checkpoint(
            self.run1.run_id, expected_revision=0, request_id='cp-unk-1',
            last_confirmed_step='init', unknown_pendencies=('pendente',),
        )
        unk_res = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(unk_res.status, 'PLAN_BLOCKED')
        self.assertEqual(unk_res.reason_code, 'UNKNOWN_PENDENCY_ACTIVE')
        self.core.record_checkpoint(
            self.run1.run_id, expected_revision=0, request_id='cp-unk-clear',
            last_confirmed_step='cleared', unknown_pendencies=(),
        )

        # 3. Executa T1 e aceita externamente; depois testa T2 com apenas 1 adaptador conforme -> NO_CONFORMANT_ADAPTER
        def pi_ok(**kwargs):
            (self.ws / 'app.py').write_text('# t1 ok\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.2.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                'ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        orch_ok = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': pi_ok},
        )
        res1 = orch_ok.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res1.status, 'AWAITING_INDEPENDENT_REVIEW')
        self._external_accept(self.run1.run_id, res1.at_evidence_id, 't1-single')

        orch_one_adapter = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            env_probes=_ready_probes(adapters=('pi',)),
            adapter_runners={'pi': pi_ok},
        )
        no_ad = orch_one_adapter.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(no_ad.status, 'PLAN_BLOCKED')
        self.assertEqual(no_ad.reason_code, 'NO_CONFORMANT_ADAPTER')
        _assert_adr025(self, no_ad.explanation, 'POLICY_VIOLATION', 'NO_CONFORMANT_ADAPTER')
        self.assertEqual(self.core.show(self.run2.run_id).state, 'PENDING')

    def test_disjoint_dag_branches_fail_closed_with_handoff_integrity_violation(self):
        # Plano A -> B e A -> C sem junção no worktree único: após B mover HEAD, C (que depende só de A) falha fechado.
        spec3 = {
            'change_id': 'change-6-branch',
            'spec_version': '1',
            'spec_sha256': '3' * 64,
            'tasks': {'A': ['C1'], 'B': ['C2'], 'C': ['C3']},
            'task_details': {
                'A': {'mode': 'direct', 'depends_on': [], 'objective': 'Base A', 'checks': ['check A']},
                'B': {'mode': 'direct', 'depends_on': ['A'], 'objective': 'Ramo B', 'checks': ['check B']},
                'C': {'mode': 'direct', 'depends_on': ['A'], 'objective': 'Ramo C', 'checks': ['check C']},
            },
        }
        ref3 = _ref(spec3)
        self.core.approve_ticket_input(spec3)
        p3 = self.core.materialize_ticket_plan(ref3, expected_revision=1)
        p3_sha = p3['plan_sha256']
        self.core.reconcile_ticket_plan(ref3, expected_revision=1, plan_sha256=p3_sha)

        at_a, at_a_msha = _seal_suite(
            self.trust, self.root, 'br_a',
            'import unittest\nclass TA(unittest.TestCase):\n    def test_a(self):\n        pass\n',
        )
        runs = {}
        for tid in ('A', 'B', 'C'):
            r = self.core.create_managed_ticket_run(
                ref3, approval_revision=1, plan_sha256=p3_sha,
                ticket_id=tid, request_id=f'br-{tid}', mode='STANDARD',
            )
            self.core.register_managed_ticket_contract(
                r.run_id, expected_revision=0, trust_store=self.trust,
                contract={
                    'approval_ref': f'app-{tid}',
                    'at_version': at_a['at_version'],
                    'at_manifest_sha256': at_a_msha,
                    'coverage': [{'task_id': tid, 'criterion_id': spec3['tasks'][tid][0],
                                  'test_ids': ['test_br_a.TA.test_a']}],
                    'context_ids': [], 'allowed_context_ids': [], 'unresolved_gaps': [],
                },
            )
            runs[tid] = r

        def _make_runner(name: str):
            def _run(**kwargs):
                (self.ws / f'{name}.txt').write_text(f'{name}\n', encoding='utf-8')
                return AgentExecutionResult(
                    name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return _run

        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_br_a.TA.test_a'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _make_runner('pi'), 'opencode': _make_runner('opencode')},
        )
        ra = orch.run_next(ref3, approval_revision=1, plan_sha256=p3_sha)
        self.assertEqual(ra.ticket_id, 'A')
        self._external_accept(runs['A'].run_id, ra.at_evidence_id, 'br-a')

        rb = orch.run_next(ref3, approval_revision=1, plan_sha256=p3_sha)
        self.assertEqual(rb.ticket_id, 'B')
        self._external_accept(runs['B'].run_id, rb.at_evidence_id, 'br-b')

        # Agora C (depende só de A) vê HEAD = B (!= A.head_commit_sha) -> HANDOFF_INTEGRITY_VIOLATION
        rc = orch.run_next(ref3, approval_revision=1, plan_sha256=p3_sha)
        self.assertEqual(rc.status, 'PLAN_BLOCKED')
        self.assertEqual(rc.ticket_id, 'C')
        self.assertEqual(rc.reason_code, 'HANDOFF_INTEGRITY_VIOLATION')

    def test_integration_stage_blocks_on_dirty_post_acceptance_f05_and_b34_then_recovers_after_unblock(self):
        # Completa e aceita T1 e T2 primeiro
        def _runner(name: str):
            def _run(**kwargs):
                (self.ws / 'app.py').write_text(f'# {name}\n', encoding='utf-8')
                (self.ws / 'README.txt').write_text('docs\n', encoding='utf-8')
                (self.ws / 'udh_app.json').write_text(json.dumps({
                    'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                    'ready_path': '/health', 'docs_files': ['README.txt'],
                }), encoding='utf-8')
                return AgentExecutionResult(
                    name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return _run

        f04_runtime = {'mode': 't1'}

        def _runtime(kwargs):
            m = f04_runtime['mode']
            if m == 't1':
                return self._passing_runtime(['test_u_t1.TestU1.test_t1'])(kwargs)
            if m == 't2':
                return self._passing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
            if m == 'f05_fail':
                return self._failing_runtime(['test_u_f05.TestF05.test_int'])(kwargs)
            return self._passing_runtime(['test_u_f05.TestF05.test_int'])(kwargs)

        smoke_stub = _RecordingSmokeRunner(
            core_service=self.core, trust_store=self.trust,
            verdict='FAIL', reason_code='SMOKE_CHECK_FAILED', detail='GET / 500',
        )

        def _make_orch(smoke_obj):
            return PlanOrchestrator(
                core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
                runtime_manager=_ArtifactStubRuntimeManager(_runtime),
                smoke_runner=smoke_obj,  # type: ignore[arg-type]
                env_probes=_ready_probes(),
                adapter_runners={'pi': _runner('pi'), 'opencode': _runner('opencode')},
            )

        r1 = _make_orch(smoke_stub).run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self._external_accept(self.run1.run_id, r1.at_evidence_id, 'int-t1')
        f04_runtime['mode'] = 't2'
        r2 = _make_orch(smoke_stub).run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self._external_accept(self.run2.run_id, r2.at_evidence_id, 'int-t2')

        # 1. Worktree sujo pós-aceite -> WORKTREE_DIRTY_AFTER_ACCEPTANCE / PLAN_BLOCKED
        (self.ws / 'extra.py').write_text('# dirty\n', encoding='utf-8')
        dirty_int = _make_orch(smoke_stub).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(dirty_int.status, 'PLAN_BLOCKED')
        self.assertEqual(dirty_int.reason_code, 'WORKTREE_DIRTY_AFTER_ACCEPTANCE')
        _assert_adr025(self, dirty_int.explanation, 'POLICY_VIOLATION', 'WORKTREE_DIRTY_AFTER_ACCEPTANCE')
        (self.ws / 'extra.py').unlink()

        # 2. F-05 FAIL -> bloqueia integration_run_id (FUNCTIONAL_FAILURE) sem chamar B3.4
        f04_runtime['mode'] = 'f05_fail'
        f05_fail_res = _make_orch(smoke_stub).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(f05_fail_res.status, 'PLAN_BLOCKED')
        self.assertEqual(smoke_stub.calls, [])
        _assert_adr025(self, f05_fail_res.explanation, 'FUNCTIONAL_FAILURE', 'AT_FAILED')
        int_id = f05_fail_res.integration_run_id
        assert int_id is not None
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')

        # Retomada sem UNBLOCK_RUN não auto-desbloqueia
        still_blocked = _make_orch(smoke_stub).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(still_blocked.status, 'PLAN_BLOCKED')

        # 3. UNBLOCK_RUN -> F-05 PASS -> B3.4 FAIL -> bloqueia novamente (FUNCTIONAL_FAILURE)
        self.core.unblock_v4(int_id, 2, 'op-unblock-int-1', 'Revalidar F-05 e B3.4')
        f04_runtime['mode'] = 'f05_pass'
        b34_fail_res = _make_orch(smoke_stub).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(b34_fail_res.status, 'PLAN_BLOCKED')
        self.assertEqual(len(smoke_stub.calls), 1)
        _assert_adr025(self, b34_fail_res.explanation, 'FUNCTIONAL_FAILURE', 'SMOKE_CHECK_FAILED')
        self.assertEqual(self.core.show(int_id).revision, 5)

        # 4. UNBLOCK_RUN -> B3.4 ERROR de netns -> bloqueia como POLICY_VIOLATION
        self.core.unblock_v4(int_id, 5, 'op-unblock-int-2', 'Testar erro de segurança netns')
        smoke_netns = _RecordingSmokeRunner(
            core_service=self.core, trust_store=self.trust,
            verdict='ERROR', reason_code='PREVIEW_NETNS_VIOLATION', detail='Socket no host',
        )
        b34_sec_res = _make_orch(smoke_netns).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(b34_sec_res.status, 'PLAN_BLOCKED')
        _assert_adr025(self, b34_sec_res.explanation, 'POLICY_VIOLATION', 'PREVIEW_NETNS_VIOLATION')

        # 5. UNBLOCK_RUN -> F-05 PASS e B3.4 PASS -> READY_FOR_DELIVERY, depois DELIVERED
        self.core.unblock_v4(int_id, 8, 'op-unblock-int-3', 'Execução final verde')
        smoke_pass = _RecordingSmokeRunner(core_service=self.core, trust_store=self.trust)
        ready = _make_orch(smoke_pass).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(ready.status, 'READY_FOR_DELIVERY')
        self.assertEqual(ready.integration_run_id, int_id)
        self.assertEqual(ready.delivery['delivery_stage'], 'ACCEPTED')
        self.assertTrue(ready.delivery['can_deliver'])

        delivered = _make_orch(smoke_pass).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
            deliver=True,
        )
        self.assertEqual(delivered.status, 'DELIVERED')
        self.assertEqual(delivered.delivery['delivery_stage'], 'DELIVERED')

        # Retomada idempotente pós-DELIVERED no mesmo digest
        idemp = _make_orch(smoke_pass).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(idemp.status, 'DELIVERED')
        self.assertEqual(idemp.artifact_digest, ready.artifact_digest)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 10)

    def test_security_integrity_timeout_and_verifier_error_translations(self):
        # 1. CONFIG_INTEGRITY_VIOLATION -> AGENT_INTEGRITY_VIOLATION (sem retry)
        def _run_with_outcome(reason_code: str, *, config_ok: bool = True, plant_shadow: bool = False):
            def _agent(**kwargs):
                if plant_shadow:
                    (self.ws / 'sitecustomize.py').write_text('print("evil")\n', encoding='utf-8')
                return AgentExecutionResult(
                    'pi', '1.2.0', 'developer_python_stdlib', reason_code == 'AGENT_RUN_OK',
                    reason_code, 'msg', 'stop', 1, config_ok,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return _agent

        orch_cfg = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _run_with_outcome('CONFIG_INTEGRITY_VIOLATION', config_ok=False)},
        )
        res_int = orch_cfg.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_int.status, 'PLAN_BLOCKED')
        self.assertEqual(res_int.reason_code, 'AGENT_INTEGRITY_VIOLATION')
        _assert_adr025(self, res_int.explanation, 'POLICY_VIOLATION', 'AGENT_INTEGRITY_VIOLATION')
        self.assertEqual(len(res_int.attempts), 1)
        self.assertEqual(res_int.attempts[0]['outcome'], 'AGENT_INTEGRITY_VIOLATION')
        self.assertEqual(json.loads(json.dumps(res_int.to_dict())), res_int.to_dict())
        with self.assertRaises(TypeError):
            res_int.explanation['allows_bypass'] = True  # type: ignore[index]

        # 2. UNBLOCK -> CONTAINER_TIMEOUT na tentativa 1 faz retry e passa na tentativa 2
        self.core.unblock_v4(self.run1.run_id, 2, 'unblock-sec-1', 'Testar timeout + retry')
        calls = {'n': 0}

        def _timeout_then_ok(**kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                return _run_with_outcome('CONTAINER_TIMEOUT')(**kwargs)
            (self.ws / 'app.py').write_text('# after timeout\n', encoding='utf-8')
            return _run_with_outcome('AGENT_RUN_OK')(**kwargs)

        orch_to = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _timeout_then_ok},
        )
        res_to = orch_to.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_to.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(
            [(a['run_revision'], a['outcome']) for a in res_to.attempts],
            [(1, 'AGENT_INTEGRITY_VIOLATION'), (4, 'ATTEMPT_TIMEOUT'), (4, 'VERIFIED_PASS')],
        )

        # 3. Aceitar T1 -> em T2 testar gateway policy tampering + shadow file tampering
        self._external_accept(self.run1.run_id, res_to.at_evidence_id, 'sec-t1')

        def _bad_gw_factory(**kwargs):
            return GatewayConfig(
                run_id=kwargs['run_id'],
                policy_sha256='0' * 64,  # policy_sha256 divergente!
                audit_path=kwargs['audit_path'],
                backend='stub',
                allow_tools=True,
                allowed_tool_names=kwargs['allowed_tools'],
            )

        orch_bad_gw = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t2.TestU2.test_t2'])),
            env_probes=_ready_probes(),
            adapter_runners={'opencode': _run_with_outcome('AGENT_RUN_OK')},
        )
        res_gw = orch_bad_gw.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            gateway_config_factory=_bad_gw_factory,
        )
        self.assertEqual(res_gw.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_gw.explanation, 'POLICY_VIOLATION', 'AGENT_POLICY_VIOLATION')

        # 4. UNBLOCK T2 -> agente planta sitecustomize.py -> post_agent_integrity detecta PROTECTED_TEST_TAMPERING
        self.core.unblock_v4(self.run2.run_id, 2, 'unblock-sec-2', 'Testar detecção de shadow')
        orch_shadow = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t2.TestU2.test_t2'])),
            env_probes=_ready_probes(),
            adapter_runners={'opencode': _run_with_outcome('AGENT_RUN_OK', plant_shadow=True)},
        )
        res_shadow = orch_shadow.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_shadow.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_shadow.explanation, 'POLICY_VIOLATION', 'PROTECTED_TEST_TAMPERING')
        self.assertTrue((self.ws / 'sitecustomize.py').exists())
        (self.ws / 'sitecustomize.py').unlink()

        # 5. UNBLOCK T2 -> verify_run retorna ERROR (RuntimeIsolationError) -> VERIFIER_CONTRACT_VIOLATION
        self.core.unblock_v4(self.run2.run_id, 5, 'unblock-sec-3', 'Testar erro do verificador')

        def _err_runtime(kwargs):
            raise RuntimeIsolationError('falha do container F-04')

        orch_verr = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(_err_runtime),
            env_probes=_ready_probes(),
            adapter_runners={'opencode': _run_with_outcome('AGENT_RUN_OK')},
        )
        res_verr = orch_verr.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_verr.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_verr.explanation, 'POLICY_VIOLATION', 'VERIFIER_CONTRACT_VIOLATION')
        self.assertEqual(self.core.store.deep_check()['schema_version'], 10)

    def test_head_restored_after_post_commit_failures_and_restore_error_propagates(self):
        # Conclui e aceita T1 para testar restauração pós-commit em T2 (dependente)
        mode = {'kind': 't1_pass'}

        def _rt(kwargs):
            k = mode['kind']
            if k == 't1_pass':
                return self._passing_runtime(['test_u_t1.TestU1.test_t1'])(kwargs)
            if k == 't2_fail':
                return self._failing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
            if k == 't2_fail_once_then_tamper':
                mode['step'] = mode.get('step', 0) + 1
                if mode['step'] == 1:
                    return self._failing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
                nonce = json.loads(kwargs['stdin_bytes'].decode('utf-8'))['nonce']
                payload = {
                    'udhf04': 1, 'nonce': nonce, 'ok': False, 'tampering_ok': False,
                    'tampering_reason': 'RUNNER_TAMPERING_DETECTED',
                    'tests_run': 1, 'failures': 1, 'errors': 0, 'skipped': 0,
                    'expected_tests': ['test_u_t2.TestU2.test_t2'], 'passed_tests': [],
                }
                return ContainerResult(
                    'stub-f04', 'artifact', kwargs['image_ref'], 1,
                    json.dumps(payload) + '\n', '', None, 0.01, {}, True,
                )
            if k == 't2_fail_once_then_raise':
                mode['step'] = mode.get('step', 0) + 1
                if mode['step'] == 1:
                    return self._failing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
                raise RuntimeIsolationError('falha tardia F-04 pós-commit')
            return self._failing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)

        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(_rt),
            env_probes=_ready_probes(),
            adapter_runners={
                'pi': lambda **k: (
                    (self.ws / 'app.py').write_text('# t1\n', encoding='utf-8'),
                    AgentExecutionResult('pi', '1.2.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                                         'ok', 'stop', 1, True,
                                         ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {}),
                )[1],
                'opencode': lambda **k: (
                    (self.ws / 'app.py').write_text('# t2 mut\n', encoding='utf-8'),
                    AgentExecutionResult('opencode', '1.18.35', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                                         'ok', 'stop', 1, True,
                                         ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {}),
                )[1],
            },
        )
        r1 = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self._external_accept(self.run1.run_id, r1.at_evidence_id, 'head-t1')
        base_sha = _run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip()

        # 1. EXECUTION_BUDGET_EXHAUSTED restaura HEAD == base_sha
        mode['kind'] = 't2_fail'
        res_b1 = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=2, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res_b1.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)
        self.assertEqual(res_b1.run_revision, self.core.show(self.run2.run_id).revision)

        # 2. VERIFIER_POLICY_VIOLATION (RUNNER_TAMPERING_DETECTED) na tentativa 2 após commit na tentativa 1 restaura HEAD
        self.core.unblock_v4(self.run2.run_id, res_b1.run_revision, 'unb-h-1', 'Testar VERIFIER_POLICY_VIOLATION')
        mode.update({'kind': 't2_fail_once_then_tamper', 'step': 0})
        res_vp = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res_vp.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_vp.explanation, 'POLICY_VIOLATION', 'VERIFIER_POLICY_VIOLATION')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)

        # 3. VERIFIER_CONTRACT_VIOLATION na tentativa 2 após commit na tentativa 1 restaura HEAD
        self.core.unblock_v4(self.run2.run_id, res_vp.run_revision, 'unb-h-2', 'Testar VERIFIER_CONTRACT_VIOLATION')
        mode.update({'kind': 't2_fail_once_then_raise', 'step': 0})
        res_vc = orch.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res_vc.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_vc.explanation, 'POLICY_VIOLATION', 'VERIFIER_CONTRACT_VIOLATION')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)

        # 4. AGENT_EXECUTION_ERROR na tentativa 2 após commit na tentativa 1 restaura HEAD
        self.core.unblock_v4(self.run2.run_id, res_vc.run_revision, 'unb-h-3', 'Testar AGENT_EXECUTION_ERROR')
        mode['kind'] = 't2_fail'
        oc_calls = {'n': 0}

        def _oc_fail_second(**kwargs):
            oc_calls['n'] += 1
            if oc_calls['n'] == 1:
                (self.ws / 'app.py').write_text('# t2 attempt1\n', encoding='utf-8')
                return AgentExecutionResult('opencode', '1.18.35', 'developer_python_stdlib', True, 'AGENT_RUN_OK',
                                            'ok', 'stop', 1, True,
                                            ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {})
            return AgentExecutionResult('opencode', '1.18.35', 'developer_python_stdlib', False, 'CRASHED',
                                        'boom', 'error', 1, True,
                                        ContainerResult('c', 'developer', 'img', 1, '', '', None, 0.01, {}, True), {})

        orch_ae = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(_rt), env_probes=_ready_probes(),
            adapter_runners={'opencode': _oc_fail_second},
        )
        res_ae = orch_ae.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res_ae.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_ae.explanation, 'FUNCTIONAL_FAILURE', 'AGENT_EXECUTION_ERROR')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)

        # 5. ExecutionLoopError (relógio retrocede após tentativa 1 commitar) restaura HEAD e bloqueia com EXECUTION_LOOP_CONTRACT_ERROR
        self.core.unblock_v4(self.run2.run_id, res_ae.run_revision, 'unb-h-4', 'Testar ExecutionLoopError')
        clock_seq = iter([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 5.0])  # retrocede na tentativa 2
        orch_clk = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(_rt), env_probes=_ready_probes(),
            clock=lambda: next(clock_seq),
            adapter_runners=orch.adapter_runners,
        )
        res_el = orch_clk.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=40),
        )
        self.assertEqual(res_el.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_el.explanation, 'POLICY_VIOLATION', 'EXECUTION_LOOP_CONTRACT_ERROR')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)

        # 6. Falha ao restaurar HEAD NÃO é engolida silenciosamente: propaga PlanOrchestrationError e bloqueia como WORKTREE_RESTORE_FAILED
        self.core.unblock_v4(self.run2.run_id, res_el.run_revision, 'unb-h-5', 'Testar falha de restore')
        with patch.object(orch, '_restore_worktree_to_base', side_effect=CoreError('git reset falhou')):
            with self.assertRaises(PlanOrchestrationError):
                orch.run_next(
                    self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                    budget=ExecutionBudget(max_attempts=1, max_total_seconds=60, max_attempt_seconds=30),
                )
        blk_run = self.core.show(self.run2.run_id)
        self.assertEqual(blk_run.state, 'BLOCKED')
        self.assertEqual(blk_run.events[-1].reason_code, 'WORKTREE_RESTORE_FAILED')

    def test_crash_recovery_in_progress_verified_pass_root_and_interrupted(self):
        # 1. Crash pós-VERIFIED_PASS em ticket raiz (depends_on == []) antes de COMPLETE_RUN:
        #    retoma até AWAITING_INDEPENDENT_REVIEW sem reexecutar agente e preserva base_commit_sha = HEAD^
        initial_head = _run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip()
        self.core.start(self.run1.run_id, 0, 'crash-start-1', trust_store=self.trust)
        (self.ws / 'app.py').write_text('# committed before crash\n', encoding='utf-8')
        snap = commit_handoff_snapshot(self.git_dir, self.ws, message='udh: crash candidate')
        art = self.trust.promote_artifact(self.ws, stack_profile='python3-stdlib-v1', commit_sha=snap['head_commit_sha'])
        executor = TrustedExecutor(
            core_service=self.core, trust_store=self.trust,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
        )
        ev_res = executor.verify_run(
            self.run1.run_id, request_id='crash-f04-1', artifact_digest=art['artifact_digest'],
            at_version=self.at1['at_version'], commit_sha=snap['head_commit_sha'], use_artifact_image=True,
        )
        self.core.record_ticket_execution_attempts(
            self.run1.run_id, run_revision=1, adapter='pi',
            attempts=[{
                'attempt_number': 1, 'request_id': 'crash-att-1', 'outcome': 'VERIFIED_PASS',
                'phase': 'verify_step', 'summary': 'ok antes do crash',
                'evidence_sha256': ev_res['evidence']['evidence_sha256'],
                'failed_checks': [], 'duration_seconds': 0.5,
            }],
        )

        orch = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            env_probes=_ready_probes(),
            adapter_runners={'pi': lambda **k: self.fail('crash recovery VERIFIED_PASS não deve reexecutar agente')},
        )
        res_rec = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_rec.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(res_rec.reason_code, 'F04_VERIFIED_AWAITING_F02')
        self.assertEqual(res_rec.run_revision, 2)
        run1_done = self.core.show(self.run1.run_id)
        self.assertEqual(run1_done.state, 'DONE')
        self.assertEqual(run1_done.checkpoints[-1].base_commit_sha, initial_head)
        self.assertEqual(run1_done.checkpoints[-1].head_commit_sha, snap['head_commit_sha'])
        self.assertNotEqual(run1_done.checkpoints[-1].base_commit_sha, run1_done.checkpoints[-1].head_commit_sha)

        # 2. Crash após tentativa não-VERIFIED_PASS em IN_PROGRESS -> RUN_INTERRUPTED_RECOVERY
        self._external_accept(self.run1.run_id, res_rec.at_evidence_id, 'crash-t1')
        self.core.start(self.run2.run_id, 0, 'crash-start-2', trust_store=self.trust)
        self.core.record_ticket_execution_attempts(
            self.run2.run_id, run_revision=1, adapter='opencode',
            attempts=[{
                'attempt_number': 1, 'request_id': 'crash-att-2', 'outcome': 'TEST_FAILED',
                'phase': 'verify_step', 'summary': 'falha parcial', 'evidence_sha256': 'e' * 64,
                'failed_checks': ['c'], 'duration_seconds': 0.3,
            }],
        )
        res_int = orch.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_int.status, 'PLAN_BLOCKED')
        self.assertEqual(res_int.run_revision, 2)
        self.assertEqual(self.core.show(self.run2.run_id).revision, 2)
        _assert_adr025(self, res_int.explanation, 'FUNCTIONAL_FAILURE', 'RUN_INTERRUPTED_RECOVERY')

    def test_gateway_403_over_budget_missing_factory_done_mismatch_and_revision_sync(self):
        # 1. Sem adapter_runners e sem gateway_config_factory, PENDING falha antes de START_RUN
        orch_no_factory = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
        )
        with self.assertRaises(PlanOrchestrationError):
            orch_no_factory.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(self.core.show(self.run1.run_id).state, 'PENDING')

        # 2. Negação 403 gravada pelo Gateway na auditoria sobrepõe AGENT_RUN_OK falso -> AGENT_POLICY_VIOLATION
        def _runner_triggers_403(**kwargs):
            gw = kwargs['gateway']
            body = json.dumps({
                'model': gw.config.allowed_models[0],
                'stream': True,
                'messages': [{'role': 'user', 'content': 'oi'}],
                'tools': [{'type': 'function', 'function': {'name': 'bash'}}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Host: localhost\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-Udh-Purpose: inference\r\n'
                f'Content-Type: application/json\r\n'
                f'Content-Length: {len(body)}\r\n'
                f'Connection: close\r\n\r\n'
            ).encode('ascii') + body
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
                cli.connect(str(gw.socket_path))
                cli.sendall(req)
                raw_resp = b''
                while chunk := cli.recv(4096):
                    raw_resp += chunk
            self.assertIn(b'403 Forbidden', raw_resp)
            return AgentExecutionResult(
                'pi', '1.2.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'fake ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        orch_403 = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _runner_triggers_403},
        )
        res_403 = orch_403.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_403.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_403.explanation, 'POLICY_VIOLATION', 'AGENT_POLICY_VIOLATION')
        self.assertEqual(res_403.attempts[-1]['outcome'], 'AGENT_POLICY_VIOLATION')
        self.assertEqual(res_403.run_revision, self.core.show(self.run1.run_id).revision)

        # Mesmo BLOCKED continua respondendo sem exigir gateway_config_factory
        res_blk_nofac = orch_no_factory.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_blk_nofac.status, 'PLAN_BLOCKED')

        # 3. IN_PROGRESS + worktree sujo sincroniza run_revision após _safe_block_in_progress
        self.core.unblock_v4(self.run1.run_id, res_403.run_revision, 'unb-gw-1', 'Testar dirty IN_PROGRESS')
        self.core.start(self.run1.run_id, res_403.run_revision + 1, 'st-dirty-inprog', trust_store=self.trust)
        (self.ws / 'sujo_inprog.txt').write_text('sujo\n', encoding='utf-8')
        res_dirty = orch_no_factory.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_dirty.status, 'PLAN_BLOCKED')
        self.assertEqual(res_dirty.reason_code, 'HANDOFF_INTEGRITY_VIOLATION')
        self.assertEqual(res_dirty.run_revision, self.core.show(self.run1.run_id).revision)
        (self.ws / 'sujo_inprog.txt').unlink()

        # 4. VERIFIED_PASS_OVER_BUDGET: F-04 PASS excede max_total_seconds -> BLOCKED com attempt VERIFIED_PASS_OVER_BUDGET e HEAD restaurado
        self.core.unblock_v4(self.run1.run_id, res_dirty.run_revision, 'unb-gw-2', 'Testar VERIFIED_PASS_OVER_BUDGET')
        base_sha = _run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip()
        ob_ticks = iter([0.0, 1.0, 2.0, 3.0, 4.0, 250.0, 251.0])

        def _ok_pi(**kwargs):
            (self.ws / 'app.py').write_text('# overbudget\n', encoding='utf-8')
            return AgentExecutionResult(
                'pi', '1.2.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
            )

        orch_ob = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            clock=lambda: next(ob_ticks),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _ok_pi},
        )
        res_ob = orch_ob.run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            budget=ExecutionBudget(max_attempts=2, max_total_seconds=60.0, max_attempt_seconds=30.0),
        )
        self.assertEqual(res_ob.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_ob.explanation, 'FUNCTIONAL_FAILURE', 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(res_ob.attempts[-1]['outcome'], 'VERIFIED_PASS_OVER_BUDGET')
        self.assertEqual(_run_git_core(self.git_dir, self.ws, ['rev-parse', 'HEAD']).stdout.strip(), base_sha)

        # 5. Passa para DONE -> DONE bypassa falta de gateway_config_factory; se worktree divergir de F-03, retorna HANDOFF_INTEGRITY_VIOLATION
        self.core.unblock_v4(self.run1.run_id, res_ob.run_revision, 'unb-gw-3', 'Testar DONE + divergência')
        orch_ok = PlanOrchestrator(
            core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
            runtime_manager=_ArtifactStubRuntimeManager(self._passing_runtime(['test_u_t1.TestU1.test_t1'])),
            env_probes=_ready_probes(),
            adapter_runners={'pi': _ok_pi},
        )
        res_done = orch_ok.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_done.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(
            orch_no_factory.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha).status,
            'AWAITING_INDEPENDENT_REVIEW',
        )
        (self.ws / 'app.py').write_text('# diverged after done\n', encoding='utf-8')
        commit_handoff_snapshot(self.git_dir, self.ws, message='udh: diverged')
        res_div = orch_no_factory.run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self.assertEqual(res_div.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_div.explanation, 'POLICY_VIOLATION', 'HANDOFF_INTEGRITY_VIOLATION')

    def test_integration_stage_f05_errors_sealed_at_tampering_read_evidence_tampering_and_peercred(self):
        def _runner(name: str):
            def _run(**kwargs):
                (self.ws / 'app.py').write_text(f'# {name}\n', encoding='utf-8')
                return AgentExecutionResult(
                    name, '1.0', 'developer_python_stdlib', True, 'AGENT_RUN_OK', 'ok', 'stop', 1, True,
                    ContainerResult('c', 'developer', 'img', 0, '', '', None, 0.01, {}, True), {},
                )
            return _run

        rt_mode = {'kind': 't1'}

        def _rt(kwargs):
            k = rt_mode['kind']
            if k == 't1':
                return self._passing_runtime(['test_u_t1.TestU1.test_t1'])(kwargs)
            if k == 't2':
                return self._passing_runtime(['test_u_t2.TestU2.test_t2'])(kwargs)
            if k == 'f05_runtime_err':
                raise RuntimeIsolationError('falha do container artifact F-05')
            return self._passing_runtime(['test_u_f05.TestF05.test_int'])(kwargs)

        def _make_orch(smoke_obj):
            return PlanOrchestrator(
                core_service=self.core, trust_store=self.trust, git_dir=self.git_dir, workspace=self.ws,
                runtime_manager=_ArtifactStubRuntimeManager(_rt),
                smoke_runner=smoke_obj,  # type: ignore[arg-type]
                env_probes=_ready_probes(),
                adapter_runners={'pi': _runner('pi'), 'opencode': _runner('opencode')},
            )

        smoke_ok = _RecordingSmokeRunner(core_service=self.core, trust_store=self.trust)
        r1 = _make_orch(smoke_ok).run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self._external_accept(self.run1.run_id, r1.at_evidence_id, 'f05err-t1')
        rt_mode['kind'] = 't2'
        r2 = _make_orch(smoke_ok).run_next(self.ref, approval_revision=1, plan_sha256=self.plan_sha)
        self._external_accept(self.run2.run_id, r2.at_evidence_id, 'f05err-t2')

        at_f05_dir, _ = self.trust.verify_sealed_at(self.at_int['at_version'])
        at_file = at_f05_dir / 'test_u_f05.py'
        orig_at_bytes = at_file.read_bytes()

        # 1. Selo F-05 adulterado ANTES de existir integration_run_id -> AT_INTEGRITY_VIOLATION (POLICY_VIOLATION)
        os.chmod(at_file, 0o644)
        at_file.write_bytes(b'# tampered f05\n')
        try:
            res_seal_pre = _make_orch(smoke_ok).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
        finally:
            at_file.write_bytes(orig_at_bytes)
            os.chmod(at_file, 0o444)
        self.assertEqual(res_seal_pre.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_seal_pre.explanation, 'POLICY_VIOLATION', 'AT_INTEGRITY_VIOLATION')
        self.assertEqual(res_seal_pre.explanation['severity'], 'error')
        self.assertIsNone(res_seal_pre.integration_run_id)

        # 2. F-05 retorna verdict='ERROR' com reason_code='RUNTIME_EXECUTION_ERROR' -> FUNCTIONAL_FAILURE e bloqueia int_run
        rt_mode['kind'] = 'f05_runtime_err'
        res_f05_err = _make_orch(smoke_ok).run_next(
            self.ref, approval_revision=1, plan_sha256=self.plan_sha,
            integrated_at_version=self.at_int['at_version'],
            integrated_at_manifest_sha256=self.at_int_msha,
            smoke_checks=self.smoke_checks,
        )
        self.assertEqual(res_f05_err.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_f05_err.explanation, 'FUNCTIONAL_FAILURE', 'RUNTIME_EXECUTION_ERROR')
        int_id = res_f05_err.integration_run_id
        assert int_id is not None
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')

        # 2b. F-05 retorna verdict='ERROR' com reason_code='AT_INTEGRITY_VIOLATION' diretamente do executor -> POLICY_VIOLATION
        self.core.unblock_v4(int_id, res_f05_err.integration_run_revision, 'unb-int-at-err', 'Testar F-05 ERROR AT_INTEGRITY')
        rt_mode['kind'] = 'f05_pass'
        orig_verify_sealed = self.trust.verify_sealed_at

        def _fail_executor_verify(at_version, *, expected_manifest_sha256=None):
            if expected_manifest_sha256 is None and at_version == self.at_int['at_version']:
                raise TrustStoreError('AT adulterado durante F-05')
            return orig_verify_sealed(at_version, expected_manifest_sha256=expected_manifest_sha256)

        with patch.object(self.trust, 'verify_sealed_at', side_effect=_fail_executor_verify):
            res_f05_at_err = _make_orch(smoke_ok).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
        self.assertEqual(res_f05_at_err.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_f05_at_err.explanation, 'POLICY_VIOLATION', 'AT_INTEGRITY_VIOLATION')
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')

        # 3. UNBLOCK int_run -> agora em PENDING -> selo F-05 adulterado bloqueia int_run como AT_INTEGRITY_VIOLATION
        self.core.unblock_v4(int_id, res_f05_at_err.integration_run_revision, 'unb-int-seal', 'Testar selo em PENDING')
        os.chmod(at_file, 0o644)
        at_file.write_bytes(b'# tampered pending\n')
        try:
            res_seal_pending = _make_orch(smoke_ok).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
        finally:
            at_file.write_bytes(orig_at_bytes)
            os.chmod(at_file, 0o444)
        self.assertEqual(res_seal_pending.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_seal_pending.explanation, 'POLICY_VIOLATION', 'AT_INTEGRITY_VIOLATION')
        self.assertEqual(res_seal_pending.integration_run_id, int_id)
        self.assertEqual(res_seal_pending.integration_run_revision, self.core.show(int_id).revision)
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')

        # 4. B3.4 com PREVIEW_PEERCRED_DENIED e família -> POLICY_VIOLATION com severity='error'
        rt_mode['kind'] = 'f05_pass'
        prev_rev = res_seal_pending.integration_run_revision
        for rc in (
            'PREVIEW_PEERCRED_DENIED',
            'PREVIEW_NETNS_UNVERIFIED',
            'PREVIEW_UDS_UID_MISMATCH',
            'PREVIEW_UDS_DEV_MISMATCH',
        ):
            self.core.unblock_v4(int_id, prev_rev, f'unb-peer-{rc}', f'Testar {rc}')
            smoke_sec = _RecordingSmokeRunner(
                core_service=self.core, trust_store=self.trust,
                verdict='ERROR', reason_code=rc, detail=f'falha {rc}',
            )
            res_sec = _make_orch(smoke_sec).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
            self.assertEqual(res_sec.status, 'PLAN_BLOCKED')
            _assert_adr025(self, res_sec.explanation, 'POLICY_VIOLATION', rc)
            self.assertEqual(res_sec.explanation['severity'], 'error')
            prev_rev = res_sec.integration_run_revision

        # 5. Adulteração na TrustStore de existing_f05 / existing_smoke durante recuperação IN_PROGRESS
        #    -> read_evidence lança TrustStoreError e orquestrador bloqueia com AT/ARTIFACT_INTEGRITY_VIOLATION
        self.core.unblock_v4(int_id, prev_rev, 'unb-int-crash-f05', 'Simular crash pós F-05')
        self.core.start(int_id, prev_rev + 1, f'orch-int-start:{int_id}:{prev_rev + 1}',
                        actor_route='CORE_LOCAL', trust_store=self.trust)
        inprog_rev = prev_rev + 2
        clean_head = verify_worktree_clean(self.git_dir, self.ws)['head_commit_sha']
        promo = self.core.promote_run_artifact(
            int_id, f'orch-int-promo:{int_id}:{inprog_rev}', self.ws,
            trust_store=self.trust, stack_profile='python3-stdlib-web-v1', commit_sha=clean_head,
        )
        art_digest = promo['artifact_manifest']['artifact_digest']
        f05_req = f'orch-int-f05:{int_id}:{inprog_rev}:{self.at_int_msha[:12]}'
        f05_res = TrustedExecutor(
            core_service=self.core, trust_store=self.trust,
            runtime_manager=_ArtifactStubRuntimeManager(_rt),
        ).verify_run(
            int_id, request_id=f05_req, artifact_digest=art_digest,
            at_version=self.at_int['at_version'], commit_sha=clean_head, use_artifact_image=True,
        )
        f05_ev_path = Path(f05_res['evidence_path'])
        f05_orig = f05_ev_path.read_bytes()
        os.chmod(f05_ev_path, 0o644)
        f05_ev_path.write_bytes(b'{"tampered":true}')
        try:
            res_bad_f05_read = _make_orch(smoke_ok).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
        finally:
            f05_ev_path.write_bytes(f05_orig)
            os.chmod(f05_ev_path, 0o444)
        self.assertEqual(res_bad_f05_read.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_bad_f05_read.explanation, 'POLICY_VIOLATION', 'AT_INTEGRITY_VIOLATION')
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')

        # Agora com existing_f05 íntegro e existing_smoke adulterado em IN_PROGRESS
        rev_s = res_bad_f05_read.integration_run_revision
        self.core.unblock_v4(int_id, rev_s, 'unb-int-crash-smoke', 'Simular crash pós B3.4')
        self.core.start(int_id, rev_s + 1, f'orch-int-start:{int_id}:{rev_s + 1}',
                        actor_route='CORE_LOCAL', trust_store=self.trust)
        inprog_rev2 = rev_s + 2
        self.core.promote_run_artifact(
            int_id, f'orch-int-promo:{int_id}:{inprog_rev2}', self.ws,
            trust_store=self.trust, stack_profile='python3-stdlib-web-v1', commit_sha=clean_head,
        )
        TrustedExecutor(
            core_service=self.core, trust_store=self.trust,
            runtime_manager=_ArtifactStubRuntimeManager(_rt),
        ).verify_run(
            int_id,
            request_id=f'orch-int-f05:{int_id}:{inprog_rev2}:{self.at_int_msha[:12]}',
            artifact_digest=art_digest,
            at_version=self.at_int['at_version'],
            commit_sha=clean_head,
            use_artifact_image=True,
        )
        smoke_hash = smoke_spec_sha256(parse_trusted_smoke_checks(self.smoke_checks))
        smoke_req = f'orch-int-smoke:{int_id}:{inprog_rev2}:{smoke_hash[:12]}'
        sm_res = smoke_ok.run_smoke(
            int_id, request_id=smoke_req, artifact_digest=art_digest,
            smoke_checks=self.smoke_checks, commit_sha=clean_head,
        )
        sm_ev_path = Path(sm_res['evidence_path'])
        sm_orig = sm_ev_path.read_bytes()
        os.chmod(sm_ev_path, 0o644)
        sm_ev_path.write_bytes(b'{"tampered":true}')
        try:
            res_bad_sm_read = _make_orch(smoke_ok).run_next(
                self.ref, approval_revision=1, plan_sha256=self.plan_sha,
                integrated_at_version=self.at_int['at_version'],
                integrated_at_manifest_sha256=self.at_int_msha,
                smoke_checks=self.smoke_checks,
            )
        finally:
            sm_ev_path.write_bytes(sm_orig)
            os.chmod(sm_ev_path, 0o444)
        self.assertEqual(res_bad_sm_read.status, 'PLAN_BLOCKED')
        _assert_adr025(self, res_bad_sm_read.explanation, 'POLICY_VIOLATION', 'ARTIFACT_INTEGRITY_VIOLATION')
        self.assertEqual(self.core.show(int_id).state, 'BLOCKED')


@unittest.skipUnless(
    _podman_ready_for_e2e(),
    'Podman rootless ou imagens Pi/OpenCode/artifact-only indisponíveis neste ambiente',
)
class PlanOrchestratorPodmanE2ETests(unittest.TestCase):
    """Critério C6-02d: E2E offline real com Podman rootless (Pi 1.2.0 -> OpenCode 1.18.35 + artifact-only)."""

    def test_full_dag_pi_to_opencode_f05_and_b34_smoke_e2e(self):
        manager = RuntimeManager()
        sentinel = 'PI_CONVERSATIONAL_SECRET_DO_NOT_LEAK'

        app_t1_bad = """from http.server import BaseHTTPRequestHandler, HTTPServer
import os

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, format, *args):
        return
    def do_GET(self):
        body = b'ERR'
        self.send_response(500)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

if __name__ == '__main__':
    HTTPServer((os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8000'))), Handler).serve_forever()
"""

        app_t1_good = """from http.server import BaseHTTPRequestHandler, HTTPServer
import os

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, format, *args):
        return
    def _send(self, status, body_bytes, ctype='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body_bytes)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body_bytes)
    def do_GET(self):
        if self.path == '/health':
            self._send(200, b'OK')
            return
        if self.path == '/':
            self._send(200, b'<!doctype html><html><body><h1>App Notas</h1></body></html>', 'text/html; charset=utf-8')
            return
        self._send(404, b'not found')

if __name__ == '__main__':
    HTTPServer((os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8000'))), Handler).serve_forever()
"""

        app_t2_final = """import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DATA_FILE = Path(os.environ['UDH_DATA_DIR']) / 'notes.json'

def load_notes():
    if not DATA_FILE.is_file():
        return []
    return json.loads(DATA_FILE.read_text(encoding='utf-8'))

def save_notes(items):
    DATA_FILE.write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, format, *args):
        return
    def _send(self, status, body_bytes, ctype='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body_bytes)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body_bytes)
    def do_GET(self):
        if self.path == '/health':
            self._send(200, b'OK')
            return
        if self.path == '/':
            self._send(200, b'<!doctype html><html><body><h1>App Notas</h1></body></html>', 'text/html; charset=utf-8')
            return
        if self.path == '/api/notes':
            raw = json.dumps({'notes': load_notes()}, ensure_ascii=False).encode('utf-8')
            self._send(200, raw, 'application/json; charset=utf-8')
            return
        self._send(404, b'not found')
    def do_POST(self):
        if self.path == '/api/notes':
            length = int(self.headers.get('Content-Length', '0'))
            payload = json.loads(self.rfile.read(length).decode('utf-8'))
            items = load_notes()
            items.append(str(payload.get('text', '')))
            save_notes(items)
            raw = json.dumps({'notes': items}, ensure_ascii=False).encode('utf-8')
            self._send(201, raw, 'application/json; charset=utf-8')
            return
        self._send(404, b'not found')

if __name__ == '__main__':
    HTTPServer((os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8000'))), Handler).serve_forever()
"""

        with tempfile.TemporaryDirectory(prefix='udh-c6-e2e-') as tmp:
            root = Path(tmp)
            db_path = root / 'core.db'
            store = TrustStore(root / 'trust-store')
            ws = root / 'workspace'
            ws.mkdir()
            git_dir = root / 'core-git-dir'

            core = CoreService(SQLiteStore(db_path))
            core.initialize(schema_version=4)
            for ver in range(5, 11):
                core.migrate(ver)

            doc = core.doctor(store_dir=store.root, run_conformance=True)
            self.assertEqual(doc['overall_status'], 'READY', doc)

            spec = _two_ticket_spec()
            ref = _ref(spec)
            core.approve_ticket_input(spec)
            plan = core.materialize_ticket_plan(ref, expected_revision=1)
            plan_sha = plan['plan_sha256']
            core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=plan_sha)

            at1, at1_msha = _seal_suite(
                store, root, 'e2e_t1',
                'import importlib.util, io, unittest\n'
                'spec = importlib.util.spec_from_file_location("app_mod", "/artifact/app.py")\n'
                'mod = importlib.util.module_from_spec(spec)\n'
                'spec.loader.exec_module(mod)\n'
                'class TestE2ET1(unittest.TestCase):\n'
                '    def test_health_handler(self):\n'
                '        buf = io.BytesIO()\n'
                '        h = mod.Handler.__new__(mod.Handler)\n'
                '        h.path = "/health"\n'
                '        h.wfile = buf\n'
                '        codes = []\n'
                '        h.send_response = lambda c: codes.append(c)\n'
                '        h.send_header = lambda k, v: None\n'
                '        h.end_headers = lambda: None\n'
                '        h.do_GET()\n'
                '        self.assertEqual(codes, [200])\n'
                '        self.assertEqual(buf.getvalue(), b"OK")\n',
            )
            at2, at2_msha = _seal_suite(
                store, root, 'e2e_t2',
                'import json, pathlib, unittest\n'
                'class TestE2ET2(unittest.TestCase):\n'
                '    def test_descriptor_and_code(self):\n'
                '        art = pathlib.Path("/artifact")\n'
                '        desc = json.loads((art / "udh_app.json").read_text(encoding="utf-8"))\n'
                '        self.assertEqual(desc["ready_path"], "/health")\n'
                '        self.assertEqual(desc["docs_files"], ["README.txt"])\n'
                '        self.assertIn("/api/notes", (art / "app.py").read_text(encoding="utf-8"))\n',
            )
            at_f05, at_f05_msha = _seal_suite(
                store, root, 'e2e_f05',
                'import importlib.util, io, json, os, pathlib, tempfile, unittest\n'
                'class TestE2EF05(unittest.TestCase):\n'
                '    def test_integrated_app_and_notes(self):\n'
                '        art = pathlib.Path("/artifact")\n'
                '        self.assertTrue((art / "README.txt").is_file())\n'
                '        desc = json.loads((art / "udh_app.json").read_text(encoding="utf-8"))\n'
                '        self.assertEqual(desc["entrypoint"], "app.py")\n'
                '        with tempfile.TemporaryDirectory() as td:\n'
                '            os.environ["UDH_DATA_DIR"] = td\n'
                '            spec = importlib.util.spec_from_file_location("app_int", "/artifact/app.py")\n'
                '            mod = importlib.util.module_from_spec(spec)\n'
                '            spec.loader.exec_module(mod)\n'
                '            buf = io.BytesIO()\n'
                '            h = mod.Handler.__new__(mod.Handler)\n'
                '            h.path = "/"\n'
                '            h.wfile = buf\n'
                '            codes = []\n'
                '            h.send_response = lambda c: codes.append(c)\n'
                '            h.send_header = lambda k, v: None\n'
                '            h.end_headers = lambda: None\n'
                '            h.do_GET()\n'
                '            self.assertEqual(codes, [200])\n'
                '            self.assertIn(b"App Notas", buf.getvalue())\n',
            )

            (ws / 'app.py').write_text('# inicial\n', encoding='utf-8')
            init_core_worktree(git_dir, ws, initial_message='udh: c6 e2e base')

            run1 = core.create_managed_ticket_run(
                ref, approval_revision=1, plan_sha256=plan_sha,
                ticket_id='T1', request_id='req-e2e-c6-t1', mode='STANDARD',
            )
            run2 = core.create_managed_ticket_run(
                ref, approval_revision=1, plan_sha256=plan_sha,
                ticket_id='T2', request_id='req-e2e-c6-t2', mode='STANDARD',
            )
            core.register_managed_ticket_contract(
                run1.run_id, expected_revision=0, trust_store=store,
                contract={
                    'approval_ref': 'app-e2e-t1',
                    'at_version': at1['at_version'],
                    'at_manifest_sha256': at1_msha,
                    'coverage': [{'task_id': 'T1', 'criterion_id': 'C1-base', 'test_ids': ['test_e2e_t1.TestE2ET1.test_health_handler']}],
                    'context_ids': [],
                    'allowed_context_ids': ['ctx-app'],
                    'unresolved_gaps': [],
                },
            )
            core.register_managed_ticket_contract(
                run2.run_id, expected_revision=0, trust_store=store,
                contract={
                    'approval_ref': 'app-e2e-t2',
                    'at_version': at2['at_version'],
                    'at_manifest_sha256': at2_msha,
                    'coverage': [{'task_id': 'T2', 'criterion_id': 'C2-notes', 'test_ids': ['test_e2e_t2.TestE2ET2.test_descriptor_and_code']}],
                    'context_ids': ['ctx-app'],
                    'allowed_context_ids': ['ctx-app'],
                    'unresolved_gaps': [],
                },
            )
            ctx_by_ticket = {
                'T2': {
                    'ctx-app': {
                        'kind': 'spec-summary',
                        'ref_sha256': hashlib.sha256(b'notes-app-spec-v1').hexdigest(),
                        'summary': 'App web stdlib em app.py com /health, /api/notes em UDH_DATA_DIR e udh_app.json.',
                    },
                },
            }

            observed_prompts: list[tuple[str, str]] = []

            def gw_factory(*, run_id, run_revision, ticket_id, adapter, attempt,
                           previous_failure, allowed_tools, policy_sha256, audit_path, prompt):
                observed_prompts.append((ticket_id, prompt))
                if ticket_id == 'T1':
                    code = app_t1_bad if attempt == 1 else app_t1_good
                    turns = (
                        {
                            'require_tools': True,
                            'tool_calls': [{'id': f'call_pi_{attempt}', 'name': 'write',
                                            'arguments': {'path': 'app.py', 'content': code}}],
                        },
                        {
                            'require_tools': True,
                            'text': f'T1 tentativa {attempt} pelo Pi. {sentinel}',
                        },
                    )
                else:
                    self.assertEqual(adapter, 'opencode')
                    self.assertNotIn(sentinel, prompt)
                    self.assertIn('ctx-app', prompt)
                    turns = (
                        {
                            'require_tools': True,
                            'tool_calls': [
                                {'id': 'call_oc_1', 'name': 'write',
                                 'arguments': {'filePath': '/workspace/app.py', 'content': app_t2_final}},
                                {'id': 'call_oc_2', 'name': 'write',
                                 'arguments': {'filePath': '/workspace/README.txt', 'content': 'App Notas stdlib.\n'}},
                                {'id': 'call_oc_3', 'name': 'write',
                                 'arguments': {'filePath': '/workspace/udh_app.json', 'content': json.dumps({
                                     'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                                     'ready_path': '/health', 'docs_files': ['README.txt'],
                                 }, indent=2)}},
                            ],
                        },
                        {
                            'require_tools': True,
                            'text': 'T2 concluído pelo OpenCode.',
                        },
                    )
                return GatewayConfig(
                    run_id=run_id,
                    policy_sha256=policy_sha256,
                    audit_path=audit_path,
                    backend='stub',
                    allowed_models=(DEFAULT_STUB_MODEL,),
                    allow_tools=bool(allowed_tools),
                    allowed_tool_names=allowed_tools,
                    stub_turns=turns,
                )

            orch = PlanOrchestrator(
                core_service=core, trust_store=store, git_dir=git_dir, workspace=ws,
                runtime_manager=manager,
            )

            # 1. T1 no Pi 1.2.0: falha tentativa 1 -> retry automático -> passa tentativa 2 -> AWAITING_INDEPENDENT_REVIEW
            res1 = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                budget=ExecutionBudget(max_attempts=3, max_total_seconds=300, max_attempt_seconds=90),
                context_refs_by_ticket=ctx_by_ticket,
                gateway_config_factory=gw_factory,
            )
            self.assertEqual(res1.status, 'AWAITING_INDEPENDENT_REVIEW')
            self.assertEqual(res1.ticket_id, 'T1')
            self.assertEqual(res1.adapter, 'pi')
            self.assertEqual([a['outcome'] for a in res1.attempts], ['TEST_FAILED', 'VERIFIED_PASS'])

            # Aceite F-02 externo de T1
            rev1 = core.record_managed_ticket_review(
                run1.run_id, expected_revision=res1.run_revision, request_id='e2e-rev-t1',
                at_evidence_id=res1.at_evidence_id, independent_context=True,
                review_context_ref='e2e-ctx-t1', confirmation_ref='human-t1',
                findings=[], trust_store=store,
            )
            core.accept_managed_ticket(
                run1.run_id, expected_revision=res1.run_revision, request_id='e2e-acc-t1',
                at_evidence_id=res1.at_evidence_id, review_evidence_id=rev1['evidence_id'],
                trust_store=store,
            )

            # 2. Reabrir CoreService e executar T2 no OpenCode 1.18.35 via handoff Pi -> OpenCode
            core = CoreService(SQLiteStore(db_path))
            orch = PlanOrchestrator(
                core_service=core, trust_store=store, git_dir=git_dir, workspace=ws,
                runtime_manager=manager,
            )
            res2 = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                budget=ExecutionBudget(max_attempts=2, max_total_seconds=300, max_attempt_seconds=90),
                context_refs_by_ticket=ctx_by_ticket,
                gateway_config_factory=gw_factory,
            )
            self.assertEqual(res2.status, 'AWAITING_INDEPENDENT_REVIEW')
            self.assertEqual(res2.ticket_id, 'T2')
            self.assertEqual(res2.adapter, 'opencode')
            self.assertEqual([a['outcome'] for a in res2.attempts], ['VERIFIED_PASS'])

            # Aceite F-02 externo de T2
            rev2 = core.record_managed_ticket_review(
                run2.run_id, expected_revision=res2.run_revision, request_id='e2e-rev-t2',
                at_evidence_id=res2.at_evidence_id, independent_context=True,
                review_context_ref='e2e-ctx-t2', confirmation_ref='human-t2',
                findings=[], trust_store=store,
            )
            core.accept_managed_ticket(
                run2.run_id, expected_revision=res2.run_revision, request_id='e2e-acc-t2',
                at_evidence_id=res2.at_evidence_id, review_evidence_id=rev2['evidence_id'],
                trust_store=store,
            )

            # 3. Estágio final: F-05 (use_artifact_image=True) + promoção + smoke B3.4 com reinício real -> READY_FOR_DELIVERY
            smoke_checks = (
                SmokeCheck(name='home', method='GET', path='/', expected_status=200, expected_substring='App Notas'),
                SmokeCheck(
                    name='create_note', method='POST', path='/api/notes',
                    body='{"text":"c6-e2e-persisted"}',
                    headers=(('Content-Type', 'application/json'),),
                    expected_status=201, expected_substring='c6-e2e-persisted',
                ),
                SmokeCheck(
                    name='after_restart', method='GET', path='/api/notes',
                    expected_status=200, expected_substring='c6-e2e-persisted',
                    after_restart=True,
                ),
            )
            core = CoreService(SQLiteStore(db_path))
            orch = PlanOrchestrator(
                core_service=core, trust_store=store, git_dir=git_dir, workspace=ws,
                runtime_manager=manager,
            )
            final_res = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                integrated_at_version=at_f05['at_version'],
                integrated_at_manifest_sha256=at_f05_msha,
                smoke_checks=smoke_checks,
            )
            self.assertEqual(final_res.status, 'READY_FOR_DELIVERY', final_res.to_dict())
            self.assertIsNotNone(final_res.integration_run_id)
            self.assertEqual(final_res.delivery['delivery_stage'], 'ACCEPTED')
            self.assertTrue(final_res.delivery['can_deliver'])
            self.assertEqual(final_res.delivery['current_artifact_digest'], final_res.artifact_digest)
            self.assertTrue(final_res.delivery['latest_smoke']['restart_verified'])
            self.assertEqual(final_res.delivery['latest_at']['artifact_digest'], final_res.artifact_digest)

            # Verificar integridade final v10 no doctor
            doc_final = core.doctor(db_path=db_path, store_dir=store.root)
            self.assertEqual(doc_final['overall_status'], 'READY', doc_final)
            db_check = next(c for c in doc_final['checks'] if c['id'] == 'database')
            self.assertEqual(db_check['details']['schema_version'], 10)
            self.assertEqual(db_check['details']['runs_checked'], 3)


class RootPromptAndGatewaySummaryTests(unittest.TestCase):
    def test_root_ticket_prompt_includes_bounded_workspace_inventory(self):
        from udh.planning.plan_orchestrator import _render_root_ticket_prompt
        ticket = {'id': 'T1', 'objective': 'Criar app', 'coverage': [], 'checks': ['ok']}
        contract = {'at_version': 'sha256:' + '0' * 64}

        empty_prompt = _render_root_ticket_prompt(
            ticket=ticket, contract=contract, context_items=(), workspace_files=(),
        )
        empty_json = json.loads(empty_prompt.split('\n\n', 1)[1])
        self.assertTrue(empty_json['workspace_empty'])
        self.assertEqual(empty_json['workspace_file_count'], 0)
        self.assertEqual(empty_json['workspace_files'], [])
        self.assertFalse(empty_json['workspace_files_truncated'])

        many = [f'dir/file_{i:03d}.py' for i in range(125, -1, -1)]
        full_prompt = _render_root_ticket_prompt(
            ticket=ticket, contract=contract, context_items=(), workspace_files=many,
        )
        full_json = json.loads(full_prompt.split('\n\n', 1)[1])
        self.assertFalse(full_json['workspace_empty'])
        self.assertEqual(full_json['workspace_file_count'], 126)
        self.assertEqual(len(full_json['workspace_files']), 100)
        self.assertEqual(full_json['workspace_files'][0], 'dir/file_000.py')
        self.assertEqual(full_json['workspace_files'][-1], 'dir/file_099.py')
        self.assertTrue(full_json['workspace_files_truncated'])

    def test_translate_agent_result_surfaces_operational_gateway_verdict_without_weakening_policy(self):
        from udh.planning.plan_orchestrator import _translate_agent_result
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp) / 'audit.jsonl'
            res = AgentExecutionResult(
                adapter_name='pi', adapter_version='1.2.0', profile='developer_python_stdlib',
                ok=False, reason_code='AGENT_STREAM_INTERRUPTED', assistant_text='',
                stop_reason='error', events_count=0, config_integrity_ok=True,
                container_result=ContainerResult('c', 'developer', 'img', 1, '', '', None, 0.1, {}, True),
                details={},
            )
            audit.write_text('{"verdict":"run_budget_exceeded","status":429}\n', encoding='utf-8')
            out = _translate_agent_result(res, audit_path=audit)
            self.assertEqual(out['status'], 'ERROR')
            self.assertIn('gateway=run_budget_exceeded', out['summary'])

            audit.write_text('{"verdict":"provider_http_429","status":502,"retry_after_seconds":30}\n', encoding='utf-8')
            out429 = _translate_agent_result(res, audit_path=audit)
            self.assertEqual(out429['status'], 'ERROR')
            self.assertIn('gateway=provider_http_429; retry_after=30s', out429['summary'])

            audit.write_text('{"verdict":"provider_http_502","status":502}\n', encoding='utf-8')
            out502 = _translate_agent_result(res, audit_path=audit)
            self.assertEqual(out502['status'], 'ERROR')
            self.assertIn('gateway=provider_http_502', out502['summary'])

            audit.write_text(
                '{"verdict":"tools_denied","status":403}\n'
                '{"verdict":"run_budget_exceeded","status":429}\n',
                encoding='utf-8',
            )
            denied = _translate_agent_result(res, audit_path=audit)
            self.assertEqual(denied['status'], 'POLICY_VIOLATION')


if __name__ == '__main__':
    unittest.main()
