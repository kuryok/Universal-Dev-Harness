"""Verificações complementares do consumo offline de dependências, SQLite v13 e evidências (Change 7/T4)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from tests.test_provision import WheelOrigin
from tests.test_ticket_persistence import approved, identity
from udh.core import migrations
from udh.dependencies import dependency_workflow
from udh.execution import runtime as runtime_module
from udh.dependencies.dependency_policy import DependencyPolicyError
from udh.core.domain import CoreError
from udh.execution.handoff import commit_handoff_snapshot, init_core_worktree
from udh.dependencies.package_mediator import PackageMediator
from udh.dependencies.package_store import (
    DependencyWorkflowError,
    insert as store_insert,
    request_digest,
    run_lock,
)
from udh.execution.runtime import (
    DEPENDENCY_BUILD_MAGIC,
    RuntimeIsolationError,
    RuntimeManager,
    dependency_container_labels,
    dependency_container_name,
    read_dependency_build,
)
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.transitions import ConflictError
from udh.core.trust_store import TamperingError, TrustStore


def _two_independent_tickets_spec(version='1', digest='b'):
    return {
        'change_id': 'change-7-deps',
        'spec_version': version,
        'spec_sha256': digest * 64,
        'tasks': {'T1': ['C1'], 'T2': ['C1']},
        'task_details': {
            'T1': {'mode': 'direct', 'depends_on': [], 'objective': 'Ticket 1', 'checks': ['Check T1']},
            'T2': {'mode': 'direct', 'depends_on': [], 'objective': 'Ticket 2', 'checks': ['Check T2']},
        },
    }


class OfflineDependenciesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db_path = self.root / 'core.sqlite'
        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=4)
        self.trust = TrustStore(self.root / 'trust')
        self.runtime = RuntimeManager()

    def migrate_to_v12(self):
        for version in range(5, 13):
            self.core.migrate(version)

    def migrate_to_v13(self):
        self.migrate_to_v12()
        self.core.migrate(13)

    def _seal_contract_for(self, task_id: str, criteria: list[str], *, suffix: str = ''):
        fixtures = self.root / f'at-fixtures-{task_id}{suffix}'
        fixtures.mkdir(exist_ok=True)
        methods = '\n'.join(f'    def test_{c.lower()}(self): pass' for c in criteria)
        (fixtures / 'test_fixture.py').write_text(
            f'raise RuntimeError("não importe")\nclass Example(TestCase):\n{methods}\n',
            encoding='utf-8',
        )
        seal = self.trust.seal_at_suite(fixtures, scenarios=[f'{task_id}/{c}' for c in criteria])
        manifest = self.trust.root / 'sealed_at' / seal['at_version'][7:] / 'manifest.json'
        return {
            'approval_ref': f'approved-{task_id}{suffix}',
            'at_version': seal['at_version'],
            'at_manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest(),
            'coverage': [
                {'task_id': task_id, 'criterion_id': c, 'test_ids': [f'test_fixture.Example.test_{c.lower()}']}
                for c in criteria
            ],
            'allowed_context_ids': ['source'],
            'context_ids': ['source'],
            'unresolved_gaps': [],
        }

    def _setup_managed_plan(self, spec=None, *, expected=None, revision=1):
        spec = spec or _two_independent_tickets_spec()
        ref = identity(spec)
        self.core.approve_ticket_input(spec, expected=expected)
        plan = self.core.materialize_ticket_plan(ref, expected_revision=revision)
        plan_sha = plan['plan_sha256']
        self.core.reconcile_ticket_plan(ref, expected_revision=revision, plan_sha256=plan_sha)
        return ref, plan_sha

    def _create_managed_run(self, ref, plan_sha, ticket_id='T1', *, mode='FAST', req_id='req-run',
                            criteria=('C1',), approval_revision=1, start=True, suffix=''):
        run = self.core.create_managed_ticket_run(
            ref, approval_revision=approval_revision, plan_sha256=plan_sha,
            ticket_id=ticket_id, request_id=req_id, mode=mode,
        )
        contract = self._seal_contract_for(ticket_id, list(criteria), suffix=f'{req_id}{suffix}')
        self.core.register_managed_ticket_contract(
            run.run_id, expected_revision=0, contract=contract, trust_store=self.trust,
        )
        if start:
            self.core.start(run.run_id, 0, f'start-{req_id}', trust_store=self.trust)
            run = self.core.show(run.run_id)
        return run

    def _make_git_project(self, name: str, files: dict[str, str | bytes]) -> tuple[Path, Path, str]:
        git_dir = self.root / f'git-{name}.git'
        workspace = self.root / f'ws-{name}'
        workspace.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            target = workspace / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content, encoding='utf-8')
        snap = init_core_worktree(git_dir, workspace)
        return git_dir, workspace, snap['base_commit_sha']

    def _register_and_start(
        self,
        run,
        git_dir: Path,
        workspace: Path,
        commit_sha: str,
        *,
        stack_profile: str = 'python3-wheels-web-v1',
        user_mode: str = 'beginner',
        developer_adapter: str = 'pi',
        requirements_path: str = 'requirements.txt',
        build_entrypoint: str = 'build_app.py',
        artifact_entrypoint: str = 'run_app.py',
        req_id: str = 'dep-reg-1',
        start: bool = True,
    ):
        reg = self.core.register_dependency_build_contract(
            run.run_id,
            expected_revision=0,
            request_id=req_id,
            target_commit_sha=commit_sha,
            requirements_path=requirements_path,
            build_entrypoint=build_entrypoint,
            artifact_entrypoint=artifact_entrypoint,
            stack_profile=stack_profile,
            user_mode=user_mode,
            developer_adapter=developer_adapter,
            git_dir=git_dir,
            workspace=workspace,
        )
        if start:
            self.core.start(run.run_id, 0, f'start-{req_id}', trust_store=self.trust)
            run = self.core.show(run.run_id)
        return run, reg

    # ------------------------------------------------------------------
    # T4.1: Migração v12 -> v13, replay/conflito, exclusão, recuperação, imutabilidade
    # ------------------------------------------------------------------

    def test_v13_migration_and_legacy_read(self):
        run = self.core.create('fixture', '1', 'legacy-create')
        with self.assertRaises(CoreError):
            self.core.migrate(13)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 4)
        self.migrate_to_v12()

        # Rollback transacional em erro deixa v12 íntegro.
        orig_validate = migrations.validate_schema_v13

        def fail_v13(conn):
            orig_validate(conn)
            raise CoreError('falha simulada v13')

        with patch.object(migrations, 'validate_schema_v13', side_effect=fail_v13):
            with self.assertRaisesRegex(CoreError, 'falha simulada v13'):
                self.core.migrate(13)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 12)
        with self.core.store._connection('ro') as db:
            self.assertIsNone(
                db.execute("SELECT name FROM sqlite_master WHERE name='run_dependency_contracts'").fetchone(),
            )

        # Migração opt-in v12 -> v13 e idempotência.
        self.assertEqual(self.core.migrate(13), {'schema_version': 13, 'changed': True})
        self.assertEqual(self.core.migrate(13), {'schema_version': 13, 'changed': False})
        self.assertEqual(self.core.show(run.run_id), run)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 13)
        report = self.core.doctor(db_path=self.db_path, env_probes={
            'system': 'Linux', 'machine': 'x86_64', 'release': '6.1', 'is_wsl2': False,
            'cgroup_v2_controllers': ['memory', 'cpu', 'pids'],
            'unprivileged_userns_clone': '1', 'has_subuid': True, 'has_subgid': True,
            'podman': {'available': True, 'rootless': True, 'binary': '/usr/bin/podman'},
        })
        db_check = next(item for item in report['checks'] if item['id'] == 'database')
        self.assertEqual(db_check['status'], 'READY')
        self.assertEqual(db_check['details']['schema_version'], 13)

    def test_v13_decision_replay_and_conflict(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('empty-replay', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='FAST', req_id='r1', start=False)
        run, reg1 = self._register_and_start(run, git_dir, ws, commit, req_id='reg-1', start=False)
        # Replay idempotente do registro de contrato.
        reg_replay = self.core.register_dependency_build_contract(
            run.run_id, expected_revision=0, request_id='reg-1', target_commit_sha=commit,
            requirements_path='requirements.txt', build_entrypoint='build_app.py',
            artifact_entrypoint='run_app.py', stack_profile='python3-wheels-web-v1',
            user_mode='beginner', developer_adapter='pi', git_dir=git_dir, workspace=ws,
        )
        self.assertEqual(reg_replay, reg1)
        # Conflito ao reusar request_id com payload diferente.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_REQUEST_CONFLICT'):
            self.core.register_dependency_build_contract(
                run.run_id, expected_revision=0, request_id='reg-1', target_commit_sha=commit,
                requirements_path='requirements.txt', build_entrypoint='build_app.py',
                artifact_entrypoint='run_app.py', stack_profile='python3-stdlib-web-v1',
                user_mode='beginner', developer_adapter='pi', git_dir=git_dir, workspace=ws,
            )

        self.core.start(run.run_id, 0, 'start-r1', trust_store=self.trust)
        prep = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-1',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertFalse(prep['replayed'])
        self.assertEqual(prep['decision']['verdict'], 'ALLOW')
        self.assertEqual(prep['decision']['effective_mode'], 'FAST')

        # Replay retorna decisão persistida sem reexecutar ou regravar.
        prep_replay = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-1',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertTrue(prep_replay['replayed'])
        self.assertEqual(prep_replay['decision']['decision_id'], prep['decision']['decision_id'])
        self.assertEqual(prep_replay['operation']['evidence_sha256'], prep['operation']['evidence_sha256'])

        # Conflito ao reusar request_id entre fases ou com revisão diferente.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_REQUEST_CONFLICT'):
            self.core.prepare_run_dependencies(
                run.run_id, expected_revision=2, request_id='prep-1',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )

        # Reabertura em nova instância CoreService/SQLiteStore confirma persistência e deep_check.
        reopened = CoreService(SQLiteStore(self.db_path))
        self.assertEqual(reopened.store.deep_check()['schema_version'], 13)
        summary = reopened.get_run_dependencies(run.run_id, trust_store=self.trust)
        self.assertTrue(summary['opted_in'])
        self.assertEqual(len(summary['decisions']), 1)
        self.assertEqual(summary['decisions'][0]['projection_sha256'], prep['decision']['projection_sha256'])

    def test_core_operation_exclusion_and_recovery(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('excl', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-excl', start=False)
        run, reg = self._register_and_start(run, git_dir, ws, commit, req_id='reg-excl')

        # 1. Exclusão entre duas instâncias de CoreService usando TrustStores distintas no mesmo DB.
        other_core = CoreService(SQLiteStore(self.db_path))
        other_trust = TrustStore(self.root / 'other-trust')
        with run_lock(self.db_path, run.run_id):
            with self.assertRaisesRegex(DependencyWorkflowError, 'RUN_DEPENDENCY_BUSY'):
                other_core.prepare_run_dependencies(
                    run.run_id, expected_revision=1, request_id='prep-busy',
                    git_dir=git_dir, workspace=ws, trust_store=other_trust, runtime=self.runtime,
                )

        # 2. Simular tentativa interrompida após STARTED sem CONTAINER_CREATED no mesmo boot:
        #    ausência pontual no inspect NÃO basta -> mantém UNKNOWN!
        attempt_uncertain = str(uuid.uuid4())
        cur_boot, _, _ = dependency_workflow.current_supervisor_identity()
        cname = dependency_container_name('PREPARE', run.run_id, attempt_uncertain)
        prov_digest = self.runtime.load_provision_manifest().image_digest.removeprefix('sha256:')
        req_sha = request_digest('PREPARE', run.run_id, 1, reg['build_contract_sha256'], {'retry_of_attempt_id': None})
        now = dependency_workflow._utc_now()
        s_ref, s_sha = self.trust.save_dependency_evidence(run.run_id, 'started', {
            'schema_version': 1, 'record_type': 'STARTED', 'attempt_id': attempt_uncertain,
            'run_id': run.run_id, 'created_at': now,
        })
        with self.core.store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            store_insert(db, 'run_dependency_operations', {
                'run_id': run.run_id, 'run_revision': 1, 'request_id': 'prep-uncertain',
                'request_sha256': req_sha, 'attempt_id': attempt_uncertain, 'prepare_ordinal': 1,
                'phase': 'PREPARE', 'record_type': 'STARTED', 'container_name': cname,
                'container_id': None, 'boot_id': cur_boot, 'pid': 999999,
                'process_start_ticks': 1, 'commit_sha': commit, 'decision_id': None,
                'baseline_decision_id': None, 'artifact_digest': None, 'image_digest': prov_digest,
                'projection_sha256': None, 'verdict': None, 'reason_code': None,
                'reconcile_request_id': None, 'reconcile_request_sha256': None,
                'evidence_ref': s_ref, 'evidence_sha256': s_sha, 'created_at': now,
            })
            db.commit()

        # Nova operação bloqueada por pendência aberta.
        with self.assertRaisesRegex(DependencyWorkflowError, 'RUN_DEPENDENCY_UNKNOWN'):
            self.core.prepare_run_dependencies(
                run.run_id, expected_revision=1, request_id='prep-blocked-by-open',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )

        # Mesmo boot + sem CONTAINER_CREATED + ausência pontual -> mantém UNKNOWN.
        with self.assertRaisesRegex(DependencyWorkflowError, 'RUN_DEPENDENCY_UNKNOWN'):
            self.core.reconcile_run_dependency_operation(
                run.run_id, expected_revision=1, request_id='rec-same-boot',
                attempt_id=attempt_uncertain, reconciliation_key='local-key-1',
                trust_store=self.trust, runtime=self.runtime,
            )

        # Em boot distinto (simulando reinício do host) + ausência confirmada -> reconcilia para FINISHED/ERROR.
        other_boot = str(uuid.uuid4())
        with patch.object(
            dependency_workflow, 'current_supervisor_identity', return_value=(other_boot, os.getpid(), 12345),
        ):
            rec = self.core.reconcile_run_dependency_operation(
                run.run_id, expected_revision=1, request_id='rec-new-boot',
                attempt_id=attempt_uncertain, reconciliation_key='local-key-2',
                trust_store=self.trust, runtime=self.runtime,
            )
        self.assertEqual(rec['operation']['verdict'], 'ERROR')
        self.assertEqual(rec['operation']['reason_code'], 'DEPENDENCY_OPERATION_RECONCILED')

        # 3. Interrupção antes de STARTED (mediator com TrustStore divergente ou parsing) não consome ordinal.
        git_inv, ws_inv, commit_inv = self._make_git_project('pre-start', {
            'requirements.txt': 'https://example.invalid/pkg.whl\n',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run_pre = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-pre', start=False)
        run_pre, reg_pre = self._register_and_start(run_pre, git_inv, ws_inv, commit_inv, req_id='reg-pre')
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_TRUST_STORE_MISMATCH'):
            self.core.prepare_run_dependencies(
                run_pre.run_id, expected_revision=1, request_id='prep-wrong-mediator',
                git_dir=git_inv, workspace=ws_inv, trust_store=self.trust, runtime=self.runtime,
                mediator=PackageMediator(other_trust),
            )
        self.assertEqual(self.core.get_run_dependencies(run_pre.run_id)['operations'], [])
        with self.assertRaises(DependencyPolicyError) as p_err:
            self.core.prepare_run_dependencies(
                run_pre.run_id, expected_revision=1, request_id='prep-parse-err',
                git_dir=git_inv, workspace=ws_inv, trust_store=self.trust, runtime=self.runtime,
            )
        self.assertEqual(p_err.exception.explanation['allows_bypass'], False)
        self.assertEqual(self.core.get_run_dependencies(run_pre.run_id)['decisions'], [])
        self.assertEqual(self.core.get_run_dependencies(run_pre.run_id)['operations'], [])

        # 4. Interrupção após CONTAINER_CREATED: divergência de identidade bloqueia; identidade ok remove e reconcilia.
        attempt_created = str(uuid.uuid4())
        cid_hex = 'f' * 64
        cname2 = dependency_container_name('PREPARE', run_pre.run_id, attempt_created)
        labels2 = dependency_container_labels('PREPARE', run_pre.run_id, attempt_created)
        req_sha2 = request_digest(
            'PREPARE', run_pre.run_id, 1, reg_pre['build_contract_sha256'], {'retry_of_attempt_id': None},
        )
        s2_ref, s2_sha = self.trust.save_dependency_evidence(run_pre.run_id, 'started', {
            'schema_version': 1, 'record_type': 'STARTED', 'attempt_id': attempt_created,
            'run_id': run_pre.run_id, 'created_at': now,
        })
        c2_ref, c2_sha = self.trust.save_dependency_evidence(run_pre.run_id, 'container_created', {
            'schema_version': 1, 'record_type': 'CONTAINER_CREATED', 'attempt_id': attempt_created,
            'run_id': run_pre.run_id, 'container_id': cid_hex, 'created_at': now,
        })
        with self.core.store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            base_row = {
                'run_id': run_pre.run_id, 'run_revision': 1, 'request_id': 'prep-created-crash',
                'request_sha256': req_sha2, 'attempt_id': attempt_created, 'prepare_ordinal': 1,
                'phase': 'PREPARE', 'container_name': cname2, 'boot_id': cur_boot, 'pid': 999997,
                'process_start_ticks': 1, 'commit_sha': commit_inv, 'decision_id': None,
                'baseline_decision_id': None, 'artifact_digest': None, 'image_digest': prov_digest,
                'projection_sha256': None, 'verdict': None, 'reason_code': None,
                'reconcile_request_id': None, 'reconcile_request_sha256': None, 'created_at': now,
            }
            store_insert(db, 'run_dependency_operations', {
                **base_row, 'record_type': 'STARTED', 'container_id': None,
                'evidence_ref': s2_ref, 'evidence_sha256': s2_sha,
            })
            store_insert(db, 'run_dependency_operations', {
                **base_row, 'record_type': 'CONTAINER_CREATED', 'container_id': cid_hex,
                'evidence_ref': c2_ref, 'evidence_sha256': c2_sha,
            })
            db.commit()

        # Simular container com label divergente -> bloqueia sem remover.
        bad_inspect = subprocess.CompletedProcess(
            args=['podman'], returncode=0,
            stdout=json.dumps([{
                'Id': cid_hex, 'Name': '/' + cname2, 'ImageDigest': f'sha256:{prov_digest}',
                'Config': {'Labels': {**labels2, 'udh.dependency.attempt_id': str(uuid.uuid4())}},
            }]).encode(),
            stderr=b'',
        )
        with patch.object(runtime_module, '_dependency_call', return_value=bad_inspect) as mock_call:
            with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_RECONCILE_IDENTITY_MISMATCH'):
                self.core.reconcile_run_dependency_operation(
                    run_pre.run_id, expected_revision=1, request_id='rec-mismatch',
                    attempt_id=attempt_created, reconciliation_key='k-mis',
                    trust_store=self.trust, runtime=self.runtime,
                )
            self.assertEqual(mock_call.call_count, 1)

        # Identidade confirmada -> rm --force + container exists == 1 -> FINISHED/ERROR.
        good_inspect = subprocess.CompletedProcess(
            args=['podman'], returncode=0,
            stdout=json.dumps([{
                'Id': cid_hex, 'Name': '/' + cname2, 'ImageDigest': f'sha256:{prov_digest}',
                'Config': {'Labels': labels2},
            }]).encode(),
            stderr=b'',
        )
        ok_rm = subprocess.CompletedProcess(args=['podman'], returncode=0, stdout=b'', stderr=b'')
        gone = subprocess.CompletedProcess(args=['podman'], returncode=1, stdout=b'', stderr=b'')
        with patch.object(runtime_module, '_dependency_call', side_effect=[good_inspect, ok_rm, gone, gone]):
            rec2 = self.core.reconcile_run_dependency_operation(
                run_pre.run_id, expected_revision=1, request_id='rec-created-ok',
                attempt_id=attempt_created, reconciliation_key='k-ok',
                trust_store=self.trust, runtime=self.runtime,
            )
        self.assertEqual(rec2['operation']['verdict'], 'ERROR')
        self.assertEqual(rec2['operation']['container_id'], cid_hex)
        self.assertEqual(self.core.store.deep_check()['schema_version'], 13)

    def test_prepare_retry_and_reconcile_previous_revision(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('retry-prev', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-retry', start=False)
        run, reg = self._register_and_start(run, git_dir, ws, commit, req_id='reg-retry')

        # Inserir tentativa ordinal 1 aberta na revisão 1 (empty manifest -> container_name=None, supervisor morto).
        t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
        attempt1 = str(uuid.uuid4())
        req_sha1 = request_digest('PREPARE', run.run_id, 1, reg['build_contract_sha256'], {'retry_of_attempt_id': None})
        s_ref, s_sha = self.trust.save_dependency_evidence(run.run_id, 'started', {
            'schema_version': 1, 'record_type': 'STARTED', 'attempt_id': attempt1,
            'run_id': run.run_id, 'created_at': dependency_workflow._utc_now(lambda: t0),
        })
        with self.core.store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            store_insert(db, 'run_dependency_operations', {
                'run_id': run.run_id, 'run_revision': 1, 'request_id': 'prep-ord1',
                'request_sha256': req_sha1, 'attempt_id': attempt1, 'prepare_ordinal': 1,
                'phase': 'PREPARE', 'record_type': 'STARTED', 'container_name': None,
                'container_id': None, 'boot_id': str(uuid.uuid4()), 'pid': 999998,
                'process_start_ticks': 1, 'commit_sha': commit, 'decision_id': None,
                'baseline_decision_id': None, 'artifact_digest': None, 'image_digest': None,
                'projection_sha256': None, 'verdict': None, 'reason_code': None,
                'reconcile_request_id': None, 'reconcile_request_sha256': None,
                'evidence_ref': s_ref, 'evidence_sha256': s_sha,
                'created_at': dependency_workflow._utc_now(lambda: t0),
            })
            db.commit()

        # block -> unblock -> start avança revisão (1 -> 2 -> 3 -> 4).
        self.core.block_v4(
            run.run_id, 1, 'blk-1', category='POLICY_VIOLATION', reason_code='CRASH',
            reason='interrupção simulada', next_action='reconciliar',
        )
        self.core.unblock_v4(run.run_id, 2, 'unblk-1', 'operador autorizou retorno')
        self.core.start(run.run_id, 3, 'start-after-unblk', trust_store=self.trust)
        self.assertEqual(self.core.show(run.run_id).revision, 4)

        # Reconciliar operação da revisão 1 usando expected_revision=4 (corrente).
        rec = self.core.reconcile_run_dependency_operation(
            run.run_id, expected_revision=4, request_id='rec-prev-rev',
            attempt_id=attempt1, reconciliation_key='local-reconcile-key',
            trust_store=self.trust, runtime=self.runtime,
            clock=lambda: t0 + timedelta(seconds=5),
        )
        self.assertEqual(rec['operation']['run_revision'], 1)
        self.assertEqual(rec['operation']['verdict'], 'ERROR')
        rec_ev = self.trust.read_dependency_evidence(
            run.run_id, 'finished', rec['operation']['evidence_ref'], rec['operation']['evidence_sha256'],
        )
        self.assertEqual(rec_ev['reconcile_revision'], 4)
        self.assertEqual(rec_ev['original_revision'], 1)

        # Sem retry_of_attempt_id explícito -> recusa (sem retry automático).
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_RETRY_REQUIRED'):
            self.core.prepare_run_dependencies(
                run.run_id, expected_revision=4, request_id='prep-ord2-no-ref',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
                clock=lambda: t0 + timedelta(seconds=70),
            )

        # Retomada explícita ordinal 2 funciona uma única vez na mesma geração.
        prep2 = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=4, request_id='prep-ord2',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            retry_of_attempt_id=attempt1, clock=lambda: t0 + timedelta(seconds=70),
        )
        self.assertEqual(prep2['operation']['prepare_ordinal'], 2)
        self.assertEqual(prep2['decision']['verdict'], 'ALLOW')

        # Terceira tentativa no mesmo run esgota orçamento (sem reset mesmo após novo CoreService).
        reopened = CoreService(SQLiteStore(self.db_path))
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_RETRY_EXHAUSTED') as ctx:
            reopened.prepare_run_dependencies(
                run.run_id, expected_revision=4, request_id='prep-ord3',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
                retry_of_attempt_id=prep2['operation']['attempt_id'],
                clock=lambda: t0 + timedelta(seconds=140),
            )
        self.assertEqual(ctx.exception.explanation['allows_bypass'], False)

        # Cooldown de 60s após tentativa externa e recusa de retry após DENY determinístico na revisão atual.
        run_cd = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-cd', start=False)
        run_cd, reg_cd = self._register_and_start(run_cd, git_dir, ws, commit, req_id='reg-cd')
        prov_digest = self.runtime.load_provision_manifest().image_digest.removeprefix('sha256:')
        att_cd = str(uuid.uuid4())
        cname_cd = dependency_container_name('PREPARE', run_cd.run_id, att_cd)
        req_cd = request_digest('PREPARE', run_cd.run_id, 1, reg_cd['build_contract_sha256'], {'retry_of_attempt_id': None})
        ts_start = dependency_workflow._utc_now(lambda: t0)
        ts_fin = dependency_workflow._utc_now(lambda: t0 + timedelta(seconds=10))
        sr_cd, ss_cd = self.trust.save_dependency_evidence(run_cd.run_id, 'started', {'s': 1, 't': ts_start})
        fr_cd, fs_cd = self.trust.save_dependency_evidence(run_cd.run_id, 'finished', {'f': 1, 't': ts_fin})
        with self.core.store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            common_cd = {
                'run_id': run_cd.run_id, 'run_revision': 1, 'request_id': 'prep-cd1',
                'request_sha256': req_cd, 'attempt_id': att_cd, 'prepare_ordinal': 1,
                'phase': 'PREPARE', 'container_name': cname_cd, 'container_id': None,
                'boot_id': str(uuid.uuid4()), 'pid': 999996, 'process_start_ticks': 1,
                'commit_sha': commit, 'decision_id': None, 'baseline_decision_id': None,
                'artifact_digest': None, 'image_digest': prov_digest, 'projection_sha256': None,
                'reconcile_request_id': None, 'reconcile_request_sha256': None,
            }
            store_insert(db, 'run_dependency_operations', {
                **common_cd, 'record_type': 'STARTED', 'verdict': None, 'reason_code': None,
                'evidence_ref': sr_cd, 'evidence_sha256': ss_cd, 'created_at': ts_start,
            })
            store_insert(db, 'run_dependency_operations', {
                **common_cd, 'record_type': 'FINISHED', 'verdict': 'ERROR', 'reason_code': 'UPSTREAM_TIMEOUT',
                'evidence_ref': fr_cd, 'evidence_sha256': fs_cd, 'created_at': ts_fin,
            })
            db.commit()
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_RETRY_COOLDOWN'):
            self.core.prepare_run_dependencies(
                run_cd.run_id, expected_revision=1, request_id='prep-cd2-early',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
                retry_of_attempt_id=att_cd, clock=lambda: t0 + timedelta(seconds=30),
            )
        self.assertEqual(reopened.store.deep_check()['schema_version'], 13)

    def test_evidence_is_immutable_across_replay(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('ev-immut', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='FAST', req_id='r-ev', start=False)
        run, _ = self._register_and_start(run, git_dir, ws, commit, req_id='reg-ev')

        # Criar órfão prévio em evidence/dependencies/<run_id>/decision sem registro no banco.
        orphan_ref, orphan_sha = self.trust.save_dependency_evidence(
            run.run_id, 'decision', {'schema_version': 1, 'orphan': True},
        )
        orphan_path = self.trust.root / orphan_ref
        self.assertTrue(orphan_path.exists())
        # Órfão não aparece no ledger oficial.
        self.assertEqual(self.core.get_run_dependencies(run.run_id, trust_store=self.trust)['decisions'], [])

        prep = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-ev',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        dec_path = self.trust.root / prep['decision']['evidence_ref']
        fin_path = self.trust.root / prep['operation']['evidence_ref']
        self.assertNotEqual(prep['decision']['evidence_sha256'], orphan_sha)
        dec_stat_before = dec_path.stat()
        fin_stat_before = fin_path.stat()

        # Replay não sobrescreve nem altera inode/mtime/conteúdo.
        replayed = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-ev',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertTrue(replayed['replayed'])
        self.assertEqual(dec_path.stat().st_ino, dec_stat_before.st_ino)
        self.assertEqual(dec_path.stat().st_mtime_ns, dec_stat_before.st_mtime_ns)
        self.assertEqual(fin_path.stat().st_ino, fin_stat_before.st_ino)
        self.assertEqual(orphan_path.read_bytes(), (self.trust.root / orphan_ref).read_bytes())

    # ------------------------------------------------------------------
    # T4.2: Política, elevação FAST->STANDARD, exceções, invalidação, gates legados
    # ------------------------------------------------------------------

    def test_run_dependency_policy_and_evidence(self):
        self.migrate_to_v13()
        origin = WheelOrigin()
        sha_alpha, _ = origin.add('alpha', '1.0', code=b'VAL = 7\n')
        sha_beta, _ = origin.add('beta', '1.0', code=b'VAL = 9\n')

        # 1. Lock vazio sem baseline preserva FAST (modo iniciante não expõe lista pública de pacotes).
        ref, plan_sha = self._setup_managed_plan(_two_independent_tickets_spec(version='1', digest='c'))
        git_empty, ws_empty, c_empty = self._make_git_project('pol-empty', {
            'requirements.txt': '',
            'build_app.py': 'from pathlib import Path\nPath("run_app.py").write_text("print(1)\\n")\n',
            'run_app.py': 'print(1)\n',
        })
        run_empty = self._create_managed_run(ref, plan_sha, 'T1', mode='FAST', req_id='r-empty', start=False)
        run_empty, _ = self._register_and_start(run_empty, git_empty, ws_empty, c_empty, req_id='reg-empty')
        prep_empty = self.core.prepare_run_dependencies(
            run_empty.run_id, expected_revision=1, request_id='prep-empty',
            git_dir=git_empty, workspace=ws_empty, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(prep_empty['decision']['verdict'], 'ALLOW')
        self.assertEqual(prep_empty['decision']['effective_mode'], 'FAST')
        self.assertFalse(prep_empty['decision']['mode_elevated'])
        self.assertFalse(prep_empty['decision']['expose_package_list'])
        self.assertNotIn('packages', prep_empty['decision'])

        # Modo iniciante recusa registro de exceção de script.
        with self.assertRaisesRegex(DependencyPolicyError, 'iniciante'):
            self.core.record_dependency_script_approval(
                run_empty.run_id, expected_revision=1, request_id='exc-beg',
                name='alpha', version='1.0', sha256=sha_alpha, reason='proibido em beginner',
            )

        # 2. Pacote novo eleva FAST -> STANDARD sem alterar Run.mode; build PASS cria baseline.
        ref2, plan_sha2 = self._setup_managed_plan(
            _two_independent_tickets_spec(version='2', digest='d'),
            expected=(ref, 1), revision=2,
        )
        git_a, ws_a, commit_a = self._make_git_project('pol-alpha', {
            'requirements.txt': 'alpha==1.0\n',
            'build_app.py': (
                'from pathlib import Path\n'
                'import alpha\n'
                'Path("run_app.py").write_text(f"import alpha\\nassert alpha.VAL == {alpha.VAL}\\n")\n'
            ),
            'run_app.py': 'pass\n',
        })
        run_a = self._create_managed_run(
            ref2, plan_sha2, 'T1', mode='FAST', req_id='r-alpha', approval_revision=2, start=False,
        )
        run_a, _ = self._register_and_start(
            run_a, git_a, ws_a, commit_a, user_mode='advanced', req_id='reg-alpha',
        )
        # Registrar exceção de script em modo avançado antes de prepare: NÃO significa aplicação.
        appr = self.core.record_dependency_script_approval(
            run_a.run_id, expected_revision=1, request_id='exc-adv-1',
            name='alpha', version='1.0', sha256=sha_alpha, reason='auditoria local',
        )
        self.assertTrue(appr['recorded_only'])
        self.assertFalse(appr['applied'])

        mediator = PackageMediator(self.trust, origin=origin)
        prep_a = self.core.prepare_run_dependencies(
            run_a.run_id, expected_revision=1, request_id='prep-alpha',
            git_dir=git_a, workspace=ws_a, trust_store=self.trust, runtime=self.runtime, mediator=mediator,
        )
        self.assertEqual(prep_a['decision']['verdict'], 'ALLOW')
        self.assertEqual(prep_a['decision']['requested_mode'], 'FAST')
        self.assertEqual(prep_a['decision']['effective_mode'], 'STANDARD')
        self.assertTrue(prep_a['decision']['mode_elevated'])
        self.assertEqual(prep_a['decision']['elevation_reason_code'], 'NEW_PACKAGE_ELEVATES_FAST_TO_STANDARD')
        # Run.mode não foi regravado!
        self.assertEqual(self.core.show(run_a.run_id).mode, 'FAST')
        # Wheel puro não usa script -> applied_script_exceptions fica vazia mesmo com aprovação registrada!
        self.assertEqual(prep_a['decision']['applied_script_exceptions'], [])
        self.assertTrue(prep_a['decision']['expose_package_list'])
        self.assertEqual(len(prep_a['decision']['packages']), 1)

        # Build PASS no run_a torna a decisão elegível como baseline na geração 2.
        build_a = self.core.build_with_run_dependencies(
            run_a.run_id, expected_revision=1, request_id='build-alpha',
            git_dir=git_a, workspace=ws_a, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(build_a['operation']['verdict'], 'PASS')

        # 3. Segundo run (T2) na MESMA geração com o mesmo pacote alpha==1.0 preserva FAST!
        run_b = self._create_managed_run(
            ref2, plan_sha2, 'T2', mode='FAST', req_id='r-alpha-fast', approval_revision=2, start=False,
        )
        run_b, _ = self._register_and_start(run_b, git_a, ws_a, commit_a, req_id='reg-alpha-fast')
        prep_b = self.core.prepare_run_dependencies(
            run_b.run_id, expected_revision=1, request_id='prep-alpha-fast',
            git_dir=git_a, workspace=ws_a, trust_store=self.trust, runtime=self.runtime, mediator=mediator,
        )
        self.assertEqual(prep_b['decision']['verdict'], 'ALLOW')
        self.assertEqual(prep_b['decision']['baseline_decision_id'], prep_a['decision']['decision_id'])
        self.assertEqual(prep_b['decision']['effective_mode'], 'FAST')
        self.assertFalse(prep_b['decision']['mode_elevated'])

        # 4. Pacote não suportado/inexistente em T3 produz DENY + cartão ADR-025 sem bypass + applied vazio.
        ref3, plan_sha3 = self._setup_managed_plan(
            _two_independent_tickets_spec(version='3', digest='e'),
            expected=(ref2, 2), revision=3,
        )
        git_bad, ws_bad, commit_bad = self._make_git_project('pol-bad', {
            'requirements.txt': 'missingpkg==1.0\n',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run_bad = self._create_managed_run(
            ref3, plan_sha3, 'T1', mode='FAST', req_id='r-bad', approval_revision=3, start=False,
        )
        run_bad, _ = self._register_and_start(
            run_bad, git_bad, ws_bad, commit_bad, user_mode='advanced', req_id='reg-bad',
        )
        self.core.record_dependency_script_approval(
            run_bad.run_id, expected_revision=1, request_id='exc-bad',
            name='beta', version='1.0', sha256=sha_beta, reason='não deve ser aplicada se T3 rejeitar',
        )
        prep_bad = self.core.prepare_run_dependencies(
            run_bad.run_id, expected_revision=1, request_id='prep-bad',
            git_dir=git_bad, workspace=ws_bad, trust_store=self.trust, runtime=self.runtime, mediator=mediator,
        )
        self.assertEqual(prep_bad['decision']['verdict'], 'DENY')
        self.assertEqual(prep_bad['decision']['reason_code'], 'NO_SUPPORTED_PACKAGE_SOLUTION')
        self.assertEqual(prep_bad['decision']['applied_script_exceptions'], [])
        self.assertEqual(prep_bad['decision']['explanation']['allows_bypass'], False)
        self.assertIsNone(prep_bad['decision']['projection_sha256'])
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_DECISION_REQUIRED'):
            self.core.build_with_run_dependencies(
                run_bad.run_id, expected_revision=1, request_id='build-after-deny',
                git_dir=git_bad, workspace=ws_bad, trust_store=self.trust, runtime=self.runtime,
            )
        # DENY determinístico na revisão atual NÃO é elegível para retry.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_RETRY_NOT_ELIGIBLE'):
            self.core.prepare_run_dependencies(
                run_bad.run_id, expected_revision=1, request_id='prep-bad-retry',
                git_dir=git_bad, workspace=ws_bad, trust_store=self.trust, runtime=self.runtime,
                mediator=mediator, retry_of_attempt_id=prep_bad['operation']['attempt_id'],
            )
        # Manifesto com bytes não-UTF-8 retorna cartão ADR-025 sem criar decisão.
        git_utf8, ws_utf8, c_utf8 = self._make_git_project('pol-bad-utf8', {
            'requirements.txt': b'\xff\xfeinvalid\n',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run_utf8 = self._create_managed_run(
            ref3, plan_sha3, 'T2', mode='STANDARD', req_id='r-utf8', approval_revision=3, start=False,
        )
        run_utf8, _ = self._register_and_start(run_utf8, git_utf8, ws_utf8, c_utf8, req_id='reg-utf8')
        with self.assertRaises(DependencyPolicyError) as utf8_err:
            self.core.prepare_run_dependencies(
                run_utf8.run_id, expected_revision=1, request_id='prep-utf8',
                git_dir=git_utf8, workspace=ws_utf8, trust_store=self.trust, runtime=self.runtime,
            )
        self.assertEqual(utf8_err.exception.reason_code, 'INVALID_MANIFEST_ENCODING')
        self.assertEqual(utf8_err.exception.explanation['allows_bypass'], False)
        self.assertEqual(self.core.get_run_dependencies(run_utf8.run_id)['decisions'], [])
        self.assertEqual(self.core.store.deep_check()['schema_version'], 13)

    def test_invalid_evidence_and_stale_revision_prevent_use(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('stale-ev', {
            'requirements.txt': '',
            'build_app.py': 'from pathlib import Path\nPath("run_app.py").write_text("print(1)\\n")\n',
            'run_app.py': 'print(1)\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-stale', start=False)
        run, _ = self._register_and_start(run, git_dir, ws, commit, req_id='reg-stale')
        prep = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-stale',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )

        # Adulterar evidência de decisão com bytes não-UTF-8 deve levantar TamperingError (não UnicodeDecodeError).
        dec_file = self.trust.root / prep['decision']['evidence_ref']
        orig_bytes = dec_file.read_bytes()
        os.chmod(dec_file, 0o600)
        dec_file.write_bytes(b'\xff\xfe{"tampered":true}')
        os.chmod(dec_file, 0o444)
        with self.assertRaises(TamperingError):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-tampered',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )
        # Restaurar evidência e avançar revisão (block -> unblock -> start): decisão da revisão 1 torna-se inelegível!
        os.chmod(dec_file, 0o600)
        dec_file.write_bytes(orig_bytes)
        os.chmod(dec_file, 0o444)

        self.core.block_v4(
            run.run_id, 1, 'blk-stale', category='POLICY_VIOLATION', reason_code='PAUSE',
            reason='pausa', next_action='retomar',
        )
        self.core.unblock_v4(run.run_id, 2, 'unblk-stale', 'retomar')
        self.core.start(run.run_id, 3, 'start-stale', trust_store=self.trust)
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_DECISION_REQUIRED'):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=4, request_id='build-stale-rev',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )

    def test_legacy_acceptance_cannot_use_dependency_artifact(self):
        self.migrate_to_v13()
        spec = approved()
        ref, plan_sha = self._setup_managed_plan(spec)
        git_dir, ws, commit = self._make_git_project('dag-gate', {
            'requirements.txt': '',
            'build_app.py': 'from pathlib import Path\nPath("run_app.py").write_text("print(42)\\n")\n',
            'run_app.py': 'print(42)\n',
        })
        run_a = self._create_managed_run(ref, plan_sha, 'A', mode='STANDARD', req_id='r-a', criteria=('C1',), start=False)
        run_a, _ = self._register_and_start(run_a, git_dir, ws, commit, req_id='reg-a')
        self.core.prepare_run_dependencies(
            run_a.run_id, expected_revision=1, request_id='prep-a',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        build_a = self.core.build_with_run_dependencies(
            run_a.run_id, expected_revision=1, request_id='build-a',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        art_digest = build_a['operation']['artifact_digest']
        self.assertEqual(build_a['operation']['verdict'], 'PASS')
        art_run = self.core.run_artifact_with_dependencies(
            run_a.run_id, expected_revision=1, request_id='art-a',
            artifact_digest=art_digest, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(art_run['operation']['verdict'], 'PASS')

        # Artefato opt-in fica fora de artifacts/ e inacessível à verificação legada por digest.
        self.assertFalse((self.trust.root / 'artifacts' / art_digest).exists())
        with self.assertRaises(CoreError):
            self.trust.verify_artifact(art_digest)

        # Gates transacionais legados recusam o run opt-in.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.managed_verification_contract(run_a.run_id, expected_revision=1)
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.delivery_summary(run_a.run_id, trust_store=self.trust)
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.record_evidence(
                run_a.run_id, 'ev-leg', kind='AT_RESULT', verdict='PASS',
                artifact_digest=art_digest, evidence_sha256='0' * 64,
                collector_route='TRUSTED_EXECUTOR', summary_ref='evidence/x.json',
            )
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.record_managed_at_report(
                {'run_id': run_a.run_id, 'verdict': 'PASS'}, expected_revision=1, trust_store=self.trust,
            )
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.record_managed_ticket_review(
                run_a.run_id, expected_revision=1, request_id='rev-leg',
                at_evidence_id=str(uuid.uuid4()), independent_context=True,
                review_context_ref='ref', confirmation_ref='conf', findings=[], trust_store=self.trust,
            )
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.accept_managed_ticket(
                run_a.run_id, expected_revision=1, request_id='acc-leg',
                at_evidence_id=str(uuid.uuid4()), review_evidence_id=str(uuid.uuid4()),
                trust_store=self.trust,
            )
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
            self.core.complete(run_a.run_id, 1, 'comp-leg', str(uuid.uuid4()))

        # Sucessor B no DAG legado (depends_on: ['A']) NÃO é liberado pelo PASS opt-in de A!
        run_b = self._create_managed_run(
            ref, plan_sha, 'B', mode='STANDARD', req_id='r-b', criteria=('C1', 'C2'), start=False,
        )
        with self.assertRaisesRegex(ConflictError, 'Predecessora A sem aceite oficial'):
            self.core.start(run_b.run_id, 0, 'start-b', trust_store=self.trust)

    def test_dependency_opt_in_rejects_legacy_history(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('optin-hist', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        # Run PENDING após block -> unblock (revisão 2) NÃO vale para adesão.
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-unblk', start=False)
        self.core.block_v4(
            run.run_id, 0, 'blk-0', category='POLICY_VIOLATION', reason_code='HOLD',
            reason='hold', next_action='unblock',
        )
        self.core.unblock_v4(run.run_id, 1, 'unblk-0', 'liberado')
        reloaded = self.core.show(run.run_id)
        self.assertEqual(reloaded.state, 'PENDING')
        self.assertEqual(reloaded.revision, 2)
        with self.assertRaises(ConflictError):
            self.core.register_dependency_build_contract(
                run.run_id, expected_revision=2, request_id='reg-after-unblk',
                target_commit_sha=commit, requirements_path='requirements.txt',
                build_entrypoint='build_app.py', artifact_entrypoint='run_app.py',
                stack_profile='python3-wheels-web-v1', user_mode='beginner',
                developer_adapter='pi', git_dir=git_dir, workspace=ws,
            )

        # Run já iniciado (IN_PROGRESS) também recusa adesão.
        run2 = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-started', start=True)
        with self.assertRaises(ConflictError):
            self.core.register_dependency_build_contract(
                run2.run_id, expected_revision=1, request_id='reg-after-start',
                target_commit_sha=commit, requirements_path='requirements.txt',
                build_entrypoint='build_app.py', artifact_entrypoint='run_app.py',
                stack_profile='python3-wheels-web-v1', user_mode='beginner',
                developer_adapter='pi', git_dir=git_dir, workspace=ws,
            )

    def test_legacy_handoff_and_promotion_fail_before_effects(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('leg-fail', {
            'requirements.txt': '',
            'build_app.py': 'pass\n',
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-leg', start=False)
        run, _ = self._register_and_start(run, git_dir, ws, commit, req_id='reg-leg')

        # policy e authorize_agent_execution recusam EXECUTE_AGENT com DEPENDENCY_WORKFLOW_REQUIRED.
        pol = self.core.policy(run.run_id, 'EXECUTE_AGENT', preflight_status='READY', conformant_adapters=('pi',))
        self.assertEqual(pol['decision'], 'DENY')
        self.assertEqual(pol['reason_code'], 'DEPENDENCY_WORKFLOW_REQUIRED')
        auth = self.core.authorize_agent_execution(run.run_id, adapter='pi')
        self.assertEqual(auth['decision'], 'DENY')
        self.assertEqual(auth['reason_code'], 'DEPENDENCY_WORKFLOW_REQUIRED')

        # managed_ticket_handoff_context recusa com DEPENDENCY_WORKFLOW_REQUIRED.
        with self.assertRaises(ConflictError) as h_ctx:
            self.core.managed_ticket_handoff_context(run.run_id, trust_store=self.trust)
        self.assertEqual(getattr(h_ctx.exception, 'handoff_reason_code', None), 'DEPENDENCY_WORKFLOW_REQUIRED')

        # promote_run_artifact recusa ANTES de chamar TrustStore ou gravar qualquer arquivo.
        before_files = sorted(str(p.relative_to(self.trust.root)) for p in self.trust.root.rglob('*'))
        with patch.object(self.trust, 'promote_artifact', side_effect=AssertionError('não pode chamar TrustStore')):
            with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKFLOW_REQUIRED'):
                self.core.promote_run_artifact(
                    run.run_id, 'promo-1', ws, trust_store=self.trust, commit_sha=commit,
                )
        after_files = sorted(str(p.relative_to(self.trust.root)) for p in self.trust.root.rglob('*'))
        self.assertEqual(before_files, after_files)

    # ------------------------------------------------------------------
    # T4.3: E2E offline com Podman rootless, projeção, identidades, protocolo, limites
    # ------------------------------------------------------------------

    def test_live_provision_build_and_artifact_offline(self):
        self.migrate_to_v13()
        origin = WheelOrigin()
        origin.add('leafdep', '1.2', code=b'MAGIC = "leaf-ok"\n')
        origin.add('topdep', '2.0', requirements=('leafdep>=1.0',), code=(
            b'import leafdep\n'
            b'def render(name):\n'
            b'    return f"{name}:{leafdep.MAGIC}"\n'
        ))
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('e2e-live', {
            'requirements.txt': 'topdep==2.0\n',
            'local_helper.py': 'def label():\n    return "app-local"\n',
            'build_app.py': (
                'from pathlib import Path\n'
                'import os, socket, sys\n'
                'import local_helper\n'
                'import topdep\n'
                'assert sys.flags.isolated == 1 and sys.flags.dont_write_bytecode == 1\n'
                '# Confirmar /package-cache:ro não gravável.\n'
                'try:\n'
                '    Path("/package-cache/probe.txt").write_text("x")\n'
                '    raise SystemExit(99)\n'
                'except OSError:\n'
                '    pass\n'
                '# Confirmar rede ausente (sem interface além de lo).\n'
                'assert Path("/proc/net/dev").read_text().count(":") == 1\n'
                'Path("helper_out.py").write_text("TAG = " + repr(topdep.render(local_helper.label())) + "\\n")\n'
                'Path("raw.bin").write_bytes(bytes(range(256)))\n'
                'Path("run_app.py").write_text(\n'
                '    "import sys, helper_out, topdep\\n"\n'
                '    "from pathlib import Path\\n"\n'
                '    "assert sys.flags.isolated == 1 and sys.flags.dont_write_bytecode == 1\\n"\n'
                '    "assert helper_out.TAG == \'app-local:leaf-ok\'\\n"\n'
                '    "assert topdep.render(\'rt\') == \'rt:leaf-ok\'\\n"\n'
                '    "assert Path(\'/artifact/raw.bin\').read_bytes() == bytes(range(256))\\n"\n'
                '    "assert Path(\'/proc/net/dev\').read_text().count(\':\') == 1\\n"\n'
                '    "try:\\n"\n'
                '    "    Path(\'/package-cache/purelib/nope.py\').write_text(\'x\')\\n"\n'
                '    "    raise SystemExit(98)\\n"\n'
                '    "except OSError:\\n"\n'
                '    "    pass\\n"\n'
                '    "print(\'artifact-ok\')\\n"\n'
                ')\n'
            ),
            'run_app.py': 'pass\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-e2e', start=False)
        run, _ = self._register_and_start(run, git_dir, ws, commit, req_id='reg-e2e')
        mediator = PackageMediator(self.trust, origin=origin)
        prep = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-e2e',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime, mediator=mediator,
        )
        self.assertEqual(prep['decision']['verdict'], 'ALLOW')

        # Build offline (sem mediador / rede).
        built = self.core.build_with_run_dependencies(
            run.run_id, expected_revision=1, request_id='build-e2e',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(built['operation']['verdict'], 'PASS')
        art_digest = built['operation']['artifact_digest']
        self.assertIsNotNone(art_digest)
        art_tree, _ = self.trust.verify_dependency_tree('artifacts', art_digest)
        self.assertEqual((art_tree / 'raw.bin').read_bytes(), bytes(range(256)))

        # Execução do artefato offline sob -I -B com import local + direto + transitivo.
        ran = self.core.run_artifact_with_dependencies(
            run.run_id, expected_revision=1, request_id='art-e2e',
            artifact_digest=art_digest, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(ran['operation']['verdict'], 'PASS')
        self.assertTrue(ran['operation']['cleanup_verified'])
        self.assertEqual(self.core.store.deep_check()['schema_version'], 13)

    def test_offline_materialization_and_unknown_fail_closed(self):
        self.migrate_to_v13()
        origin = WheelOrigin()
        sha_pkg, _ = origin.add('gamma', '1.0', code=b'G = 1\n')
        ref, plan_sha = self._setup_managed_plan()
        git_dir, ws, commit = self._make_git_project('mat-fail', {
            'requirements.txt': 'gamma==1.0\n',
            'build_app.py': 'from pathlib import Path\nPath("run_app.py").write_text("print(1)\\n")\n',
            'run_app.py': 'print(1)\n',
        })
        run = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-mat', start=False)
        run, _ = self._register_and_start(run, git_dir, ws, commit, req_id='reg-mat')
        mediator = PackageMediator(self.trust, origin=origin)
        prep = self.core.prepare_run_dependencies(
            run.run_id, expected_revision=1, request_id='prep-mat',
            git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime, mediator=mediator,
        )

        # 1. Worktree sujo / commit divergente falha antes do build.
        (ws / 'requirements.txt').write_text('gamma==2.0\n', encoding='utf-8')
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_WORKTREE_DIRTY'):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-dirty',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )
        # Novo commit muda HEAD != commit aprovado.
        commit_handoff_snapshot(git_dir, ws, message='divergent')
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_COMMIT_MISMATCH'):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-head-diff',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )
        # Restaurar HEAD ao commit aprovado.
        subprocess.run(
            ['git', '--git-dir', str(git_dir), '--work-tree', str(ws), 'reset', '--hard', commit],
            check=True, capture_output=True,
        )

        # 2. Adulteração da projeção ou blob CAS falha fechado antes do mount.
        proj_dir = self.trust.root / 'packages' / 'projections' / prep['decision']['projection_sha256'] / 'tree' / 'purelib' / 'gamma'
        target_py = proj_dir / '__init__.py'
        orig_py = target_py.read_bytes()
        os.chmod(proj_dir, 0o700)
        os.chmod(target_py, 0o600)
        target_py.write_bytes(b'G = 999\n')
        os.chmod(target_py, 0o444)
        os.chmod(proj_dir, 0o555)
        with self.assertRaises(TamperingError):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-tampered-proj',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )
        os.chmod(proj_dir, 0o700)
        os.chmod(target_py, 0o600)
        target_py.write_bytes(orig_py)
        os.chmod(target_py, 0o444)
        os.chmod(proj_dir, 0o555)

        # 2b. Adulteração do blob CAS .whl sob packages/sha256/ também falha fechado antes do mount.
        cas_dir = self.trust.root / 'packages' / 'sha256' / sha_pkg[:2]
        cas_whl = cas_dir / f'{sha_pkg}.whl'
        orig_whl = cas_whl.read_bytes()
        os.chmod(cas_dir, 0o700)
        os.chmod(cas_whl, 0o600)
        cas_whl.write_bytes(b'corrupted-wheel-bytes' + orig_whl[21:])
        os.chmod(cas_whl, 0o444)
        with self.assertRaises(TamperingError):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-tampered-cas',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )
        os.chmod(cas_whl, 0o600)
        cas_whl.write_bytes(orig_whl)
        os.chmod(cas_whl, 0o444)

        # 3. Artefato não relacionado (digest aleatório) é recusado em run_artifact_with_dependencies.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_BUILD_PASS_REQUIRED'):
            self.core.run_artifact_with_dependencies(
                run.run_id, expected_revision=1, request_id='art-unrelated',
                artifact_digest='a' * 64, trust_store=self.trust, runtime=self.runtime,
            )

        # 4. Pendência UNKNOWN em checkpoint bloqueia build.
        self.core.record_checkpoint(
            run.run_id, 1, 'chk-unk', 'step-x', unknown_pendencies=['ext-op-1'],
        )
        with self.assertRaises(ConflictError):
            self.core.build_with_run_dependencies(
                run.run_id, expected_revision=1, request_id='build-unknown',
                git_dir=git_dir, workspace=ws, trust_store=self.trust, runtime=self.runtime,
            )

    def test_build_and_projection_identities(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        build_script = 'from pathlib import Path\nPath("run_app.py").write_text("print(123)\\n")\n'
        git1, ws1, commit1 = self._make_git_project('id1', {
            'requirements.txt': '',
            'build_app.py': build_script,
            'run_app.py': 'pass\n',
        })
        git2, ws2, commit2 = self._make_git_project('id2', {
            'requirements.txt': '',
            'build_app.py': build_script,
            'run_app.py': 'pass\n',
            'README.txt': 'commit distinto com mesma saída de build\n',
        })
        self.assertNotEqual(commit1, commit2)

        run1 = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-id1', start=False)
        run1, _ = self._register_and_start(
            run1, git1, ws1, commit1, stack_profile='python3-wheels-web-v1', req_id='reg-id1',
        )
        prep1 = self.core.prepare_run_dependencies(
            run1.run_id, expected_revision=1, request_id='prep-id1',
            git_dir=git1, workspace=ws1, trust_store=self.trust, runtime=self.runtime,
        )
        build1 = self.core.build_with_run_dependencies(
            run1.run_id, expected_revision=1, request_id='build-id1',
            git_dir=git1, workspace=ws1, trust_store=self.trust, runtime=self.runtime,
        )

        # Segundo run com perfil distinto (stdlib vs wheels) -> projeção vazia tem projection_sha256 DISTINTO!
        # E mesma árvore de saída de build sob commit/decisão distintos -> artifact_digest DISTINTO!
        run2 = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-id2', start=False)
        run2, _ = self._register_and_start(
            run2, git2, ws2, commit2, stack_profile='python3-stdlib-web-v1', req_id='reg-id2',
        )
        prep2 = self.core.prepare_run_dependencies(
            run2.run_id, expected_revision=1, request_id='prep-id2',
            git_dir=git2, workspace=ws2, trust_store=self.trust, runtime=self.runtime,
        )
        build2 = self.core.build_with_run_dependencies(
            run2.run_id, expected_revision=1, request_id='build-id2',
            git_dir=git2, workspace=ws2, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertNotEqual(prep1['decision']['projection_sha256'], prep2['decision']['projection_sha256'])
        self.assertNotEqual(build1['operation']['artifact_digest'], build2['operation']['artifact_digest'])

        # Run 2 NÃO pode executar o artefato produzido por Run 1.
        with self.assertRaisesRegex(DependencyWorkflowError, 'DEPENDENCY_BUILD_PASS_REQUIRED'):
            self.core.run_artifact_with_dependencies(
                run2.run_id, expected_revision=1, request_id='art-cross-run',
                artifact_digest=build1['operation']['artifact_digest'],
                trust_store=self.trust, runtime=self.runtime,
            )

    def test_build_output_protocol_is_separate_from_app(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        # 1. App imprime lixo no stdout (inclusive fake UDHBUILD1) e lança filho desacoplado que tentaria
        #    escrever durante a coleta -> stdout textual NÃO contamina o protocolo e filho é encerrado antes da coleta!
        git_sep, ws_sep, commit_sep = self._make_git_project('proto-sep', {
            'requirements.txt': '',
            'build_app.py': (
                'import subprocess, sys\n'
                'from pathlib import Path\n'
                'sys.stdout.write("UDHBUILD1FAKE-NOISE-FROM-APP\\n")\n'
                'sys.stdout.flush()\n'
                'subprocess.Popen(\n'
                '    [sys.executable, "-c",\n'
                '     "import time, pathlib; time.sleep(0.3); pathlib.Path(\'rogue.txt\').write_text(\'bad\')"],\n'
                '    start_new_session=True, stdin=subprocess.DEVNULL,\n'
                ')\n'
                'Path("run_app.py").write_text("print(\'clean\')\\n")\n'
            ),
            'run_app.py': 'pass\n',
        })
        run1 = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-sep', start=False)
        run1, _ = self._register_and_start(run1, git_sep, ws_sep, commit_sep, req_id='reg-sep')
        self.core.prepare_run_dependencies(
            run1.run_id, expected_revision=1, request_id='prep-sep',
            git_dir=git_sep, workspace=ws_sep, trust_store=self.trust, runtime=self.runtime,
        )
        built = self.core.build_with_run_dependencies(
            run1.run_id, expected_revision=1, request_id='build-sep',
            git_dir=git_sep, workspace=ws_sep, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(built['operation']['verdict'], 'PASS')
        art_tree, art_payload = self.trust.verify_dependency_tree('artifacts', built['operation']['artifact_digest'])
        self.assertEqual([item['path'] for item in art_payload['files']], ['run_app.py'])
        self.assertFalse((art_tree / 'rogue.txt').exists())

        # 2. Exit não zero nunca gera PASS nem publica artefato.
        git_nz, ws_nz, commit_nz = self._make_git_project('proto-nz', {
            'requirements.txt': '',
            'build_app.py': (
                'from pathlib import Path\n'
                'Path("run_app.py").write_text("print(1)\\n")\n'
                'raise SystemExit(7)\n'
            ),
            'run_app.py': 'pass\n',
        })
        run2 = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-nz', start=False)
        run2, _ = self._register_and_start(run2, git_nz, ws_nz, commit_nz, req_id='reg-nz')
        self.core.prepare_run_dependencies(
            run2.run_id, expected_revision=1, request_id='prep-nz',
            git_dir=git_nz, workspace=ws_nz, trust_store=self.trust, runtime=self.runtime,
        )
        failed = self.core.build_with_run_dependencies(
            run2.run_id, expected_revision=1, request_id='build-nz',
            git_dir=git_nz, workspace=ws_nz, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(failed['operation']['verdict'], 'FAIL')
        self.assertIsNone(failed['operation']['artifact_digest'])
        self.assertTrue(failed['operation']['cleanup_verified'])

        # 3. Protocolo UDHBUILD1: cabeçalho não-UTF-8, truncado, bytes excedentes, hash inválido e colisões.
        with tempfile.TemporaryDirectory() as stg:
            stg_path = Path(stg)
            # Header não-UTF-8 -> DEPENDENCY_BUILD_FRAME_INVALID (nunca UnicodeDecodeError).
            with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_FRAME_INVALID'):
                read_dependency_build(io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', 2) + b'\xff\xfe'), stg_path)
            # Header truncado -> DEPENDENCY_BUILD_TRUNCATED.
            with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_TRUNCATED'):
                read_dependency_build(io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', 10) + b'{"a":'), stg_path)
            # Header com aninhamento profundo -> DEPENDENCY_BUILD_FRAME_INVALID (nunca RecursionError).
            nested = b'[' * 5000 + b']' * 5000
            with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_FRAME_INVALID'):
                read_dependency_build(io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', len(nested)) + nested), stg_path)
            # Truncado.
            hdr = json.dumps({'schema_version': 1, 'files': [
                {'path': 'a.txt', 'size_bytes': 5, 'sha256': hashlib.sha256(b'hello').hexdigest()},
            ]}).encode()
            with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_TRUNCATED'):
                read_dependency_build(io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', len(hdr)) + hdr + b'he'), stg_path)
            # Hash divergente.
            with tempfile.TemporaryDirectory() as stg_h:
                with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_HASH_MISMATCH'):
                    read_dependency_build(
                        io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', len(hdr)) + hdr + b'world'), Path(stg_h),
                    )
            # Bytes excedentes após EOF.
            with tempfile.TemporaryDirectory() as stg_t:
                with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_TRAILING_BYTES'):
                    read_dependency_build(
                        io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', len(hdr)) + hdr + b'hello!'), Path(stg_t),
                    )
            # Colisão arquivo vs diretório ("a" e "a/b") e colisão casefold de diretório ("A/x" e "a/y").
            zero_sha = hashlib.sha256(b'').hexdigest()
            for bad_paths in (['a', 'a/b'], ['A/x', 'a/y']):
                bad_hdr = json.dumps({'schema_version': 1, 'files': [
                    {'path': p, 'size_bytes': 0, 'sha256': zero_sha} for p in bad_paths
                ]}).encode()
                with self.assertRaisesRegex(RuntimeIsolationError, 'DEPENDENCY_BUILD_FRAME_INVALID'):
                    read_dependency_build(
                        io.BytesIO(DEPENDENCY_BUILD_MAGIC + struct.pack('>I', len(bad_hdr)) + bad_hdr), stg_path,
                    )

    def test_consumer_limits_and_cleanup(self):
        self.migrate_to_v13()
        ref, plan_sha = self._setup_managed_plan()
        # 1. Estouro de diagnóstico (> 256 KiB) no build cancela execução e limpa contêiner.
        git_lim, ws_lim, commit_lim = self._make_git_project('lim-out', {
            'requirements.txt': '',
            'build_app.py': (
                'import sys\n'
                'from pathlib import Path\n'
                'sys.stderr.write("X" * (300 * 1024))\n'
                'sys.stderr.flush()\n'
                'Path("run_app.py").write_text("print(1)\\n")\n'
            ),
            'run_app.py': 'pass\n',
        })
        run1 = self._create_managed_run(ref, plan_sha, 'T1', mode='STANDARD', req_id='r-lim1', start=False)
        run1, _ = self._register_and_start(run1, git_lim, ws_lim, commit_lim, req_id='reg-lim1')
        self.core.prepare_run_dependencies(
            run1.run_id, expected_revision=1, request_id='prep-lim1',
            git_dir=git_lim, workspace=ws_lim, trust_store=self.trust, runtime=self.runtime,
        )
        res_out = self.core.build_with_run_dependencies(
            run1.run_id, expected_revision=1, request_id='build-lim-out',
            git_dir=git_lim, workspace=ws_lim, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(res_out['operation']['verdict'], 'FAIL')
        self.assertEqual(res_out['operation']['reason_code'], 'DEPENDENCY_OUTPUT_LIMIT')
        self.assertIsNone(res_out['operation']['artifact_digest'])
        self.assertTrue(res_out['operation']['cleanup_verified'])
        # Confirmar que o contêiner foi efetivamente removido no Podman.
        exists = subprocess.run(
            ['podman', 'container', 'exists', res_out['operation']['container_name']],
            capture_output=True, timeout=5, check=False,
        )
        self.assertEqual(exists.returncode, 1)

        # 2. Timeout no artifact cancela execução e limpa contêiner.
        git_to, ws_to, commit_to = self._make_git_project('lim-to', {
            'requirements.txt': '',
            'build_app.py': (
                'from pathlib import Path\n'
                'Path("run_app.py").write_text("import time\\ntime.sleep(30)\\n")\n'
            ),
            'run_app.py': 'pass\n',
        })
        run2 = self._create_managed_run(ref, plan_sha, 'T2', mode='STANDARD', req_id='r-lim2', start=False)
        run2, _ = self._register_and_start(run2, git_to, ws_to, commit_to, req_id='reg-lim2')
        self.core.prepare_run_dependencies(
            run2.run_id, expected_revision=1, request_id='prep-lim2',
            git_dir=git_to, workspace=ws_to, trust_store=self.trust, runtime=self.runtime,
        )
        built2 = self.core.build_with_run_dependencies(
            run2.run_id, expected_revision=1, request_id='build-lim2',
            git_dir=git_to, workspace=ws_to, trust_store=self.trust, runtime=self.runtime,
        )
        self.assertEqual(built2['operation']['verdict'], 'PASS')
        art_to = self.core.run_artifact_with_dependencies(
            run2.run_id, expected_revision=1, request_id='art-lim-timeout',
            artifact_digest=built2['operation']['artifact_digest'],
            trust_store=self.trust, runtime=self.runtime, timeout=3,
        )
        self.assertEqual(art_to['operation']['verdict'], 'FAIL')
        self.assertEqual(art_to['operation']['reason_code'], 'DEPENDENCY_EXECUTION_TIMEOUT')
        self.assertTrue(art_to['operation']['cleanup_verified'])
        exists2 = subprocess.run(
            ['podman', 'container', 'exists', art_to['operation']['container_name']],
            capture_output=True, timeout=5, check=False,
        )
        self.assertEqual(exists2.returncode, 1)

        # 3. Limpeza não verificada mantém operação aberta (UNKNOWN) sem gravar FINISHED/ERROR.
        with patch.object(
            self.runtime, 'run_dependency_artifact',
            side_effect=RuntimeIsolationError('DEPENDENCY_CLEANUP_UNVERIFIED'),
        ):
            with self.assertRaisesRegex(DependencyWorkflowError, 'RUN_DEPENDENCY_UNKNOWN'):
                self.core.run_artifact_with_dependencies(
                    run2.run_id, expected_revision=1, request_id='art-cleanup-fail',
                    artifact_digest=built2['operation']['artifact_digest'],
                    trust_store=self.trust, runtime=self.runtime,
                )
        state_after = self.core.get_run_dependencies(run2.run_id, trust_store=self.trust)
        self.assertIsNotNone(state_after['pending_operation'])
        self.assertEqual(state_after['pending_operation']['request_id'], 'art-cleanup-fail')
        self.assertEqual(self.core.store.deep_check()['schema_version'], 13)
