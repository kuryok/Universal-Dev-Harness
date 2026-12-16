"""T1: Git real, metadados externos, sem rede ou imagem OCI."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from udh.execution import handoff
from udh.execution.handoff import (
    HandoffError, PlanBranch, _run_git_core, commit_handoff_snapshot,
    has_active_plan_markers, init_core_worktree, lock_plan_git,
    require_unmanaged_head, verify_worktree_clean,
)


class PlanBranchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'git'
        self.ws = Path(tmp.name) / 'ws'
        self.ws.mkdir()
        self.file = self.ws / 'app'
        self.file.write_text('base')
        init_core_worktree(self.repo, self.ws)
        self.git('branch', '-m', 'stable/local')
        self.base = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return _run_git_core(self.repo, self.ws, args).stdout.strip()

    def state(self):
        return (self.git('show-ref', '--head'), (self.repo / 'HEAD').read_bytes(),
                (self.repo / 'index').read_bytes(),
                {p.name: p.read_bytes() for p in self.ws.iterdir()})

    def branch(self, key='a'):
        return PlanBranch(self.repo, self.ws, key * 64, 'b' * 64)

    def denied(self, action):
        before = self.state()
        with self.assertRaises(HandoffError):
            action()
        self.assertEqual(before, self.state())

    def test_noop_snapshot_and_restart(self):
        branch = self.branch()
        before = self.state()
        branch.activate()
        self.assertEqual(before[2:], self.state()[2:])
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), branch.ref)
        self.assertEqual(self.git('rev-parse', 'stable/local'), self.base)
        resume = self.branch()
        resume.activate()
        commit_handoff_snapshot(self.repo, self.ws, branch=resume)
        self.assertEqual(self.git('rev-list', '--count', 'HEAD'), '1')
        self.assertFalse((self.ws / '.git').exists())
        self.denied(lambda: self.branch('c'))
        self.denied(lambda: commit_handoff_snapshot(self.repo, self.ws))

    def test_dirty_detached_and_collision(self):
        self.file.write_text('dirty')
        self.denied(lambda: self.branch().activate())
        self.file.write_text('base')
        self.git('checkout', '--detach', 'HEAD')
        self.denied(lambda: self.branch().activate())
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        name = self.branch().ref
        self.git('update-ref', name, self.base)
        self.denied(lambda: self.branch().activate())

    def test_incomplete_switch_never_repaired_implicitly(self):
        branch = self.branch()
        def interrupt(repo, ws, args, **kwargs):
            if args[:2] == ['symbolic-ref', 'HEAD']:
                raise InterruptedError()
            return _run_git_core(repo, ws, args, **kwargs)
        with patch.object(handoff, '_run_git_core', side_effect=interrupt):
            with self.assertRaises(InterruptedError):
                branch.activate()
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.denied(lambda: self.branch().activate())

    def test_changed_head_or_origin_prevents_commit_and_restore(self):
        branch = self.branch()
        branch.activate()
        self.file.write_text('candidate')
        snap = commit_handoff_snapshot(self.repo, self.ws, branch=branch)
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        self.denied(lambda: commit_handoff_snapshot(self.repo, self.ws, branch=branch))
        self.denied(lambda: branch.restore(self.base))
        self.git('symbolic-ref', 'HEAD', branch.ref)
        self.git('update-ref', 'refs/heads/stable/local', snap['head_commit_sha'])
        self.denied(lambda: self.branch())
        self.denied(lambda: branch.restore(self.base))

    def test_lock_excludes_second_process(self):
        script = """
from pathlib import Path
import sys
from udh.execution.handoff import HandoffError, lock_plan_git
try:
    with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
        pass
except HandoffError:
    sys.exit(42)
"""
        args = [sys.executable, '-B', '-c', script, str(self.repo), str(self.ws)]
        before = self.state()
        with lock_plan_git(self.repo, self.ws):
            self.assertEqual(subprocess.run(args, cwd=Path(__file__).resolve().parents[1]).returncode, 42)
        self.assertEqual(before, self.state())
        with lock_plan_git(self.repo, self.ws):
            verify_worktree_clean(self.repo, self.ws)

    def test_promote_fast_forward_removes_working_refs_and_records_promoted_ref(self):
        branch = self.branch()
        branch.activate()
        self.file.write_text('v1')
        snap1 = commit_handoff_snapshot(self.repo, self.ws, branch=branch)
        tip1 = snap1['head_commit_sha']

        info1 = branch.promote()
        expected_promoted_1 = f"refs/udh/promoted/{'a' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.assertEqual(info1, {
            'origin_ref': 'refs/heads/stable/local',
            'plan_ref': branch.ref,
            'promoted_ref': expected_promoted_1,
            'base_commit_sha': self.base,
            'promoted_commit_sha': tip1,
        })
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.assertEqual(self.git('rev-parse', 'stable/local'), tip1)
        self.assertEqual(self.git('rev-parse', expected_promoted_1), tip1)
        self.assertEqual(self.git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self.git('for-each-ref', 'refs/heads/udh/plan/'), '')
        self.assertFalse(has_active_plan_markers(self.repo, self.ws))
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64), info1)
        self.denied(lambda: self.branch('a'))

        branch2 = self.branch('c')
        branch2.activate()
        self.file.write_text('v2')
        snap2 = commit_handoff_snapshot(self.repo, self.ws, branch=branch2)
        tip2 = snap2['head_commit_sha']
        info2 = branch2.promote()
        expected_promoted_2 = f"refs/udh/promoted/{'c' * 64}/{'b' * 64}/{tip1}/refs/heads/stable/local"
        self.assertEqual(info2['promoted_ref'], expected_promoted_2)
        self.assertEqual(self.git('rev-parse', 'stable/local'), tip2)
        self.assertEqual(self.git('rev-parse', expected_promoted_1), tip1)
        self.assertEqual(self.git('rev-parse', expected_promoted_2), tip2)
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'c' * 64, 'b' * 64), info2)
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))

    def test_promote_noop_plan_when_tip_equals_base(self):
        branch = self.branch()
        branch.activate()
        snap = commit_handoff_snapshot(self.repo, self.ws, branch=branch)
        self.assertEqual(snap['head_commit_sha'], self.base)

        info = branch.promote()
        self.assertEqual(info['base_commit_sha'], self.base)
        self.assertEqual(info['promoted_commit_sha'], self.base)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.assertEqual(self.git('rev-parse', 'stable/local'), self.base)
        self.assertEqual(self.git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self.git('for-each-ref', 'refs/heads/udh/plan/'), '')
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64), info)

    def test_promote_rejects_inactive_dirty_tampered_non_ff_and_existing_promoted_ref(self):
        self.assertIsNone(PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))
        inactive = self.branch()
        self.denied(inactive.promote)

        inactive.activate()
        self.file.write_text('dirty')
        self.denied(inactive.promote)
        self.file.write_text('base')

        # Registro de promoção preexistente bloqueia promoção
        dup_ref = f"refs/udh/promoted/{'a' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.git('update-ref', dup_ref, self.base)
        self.denied(lambda: self.branch().promote())
        self.git('update-ref', '-d', dup_ref)

        # Histórico não-fast-forward (commit órfão sem base como ancestral)
        tree = self.git('write-tree')
        orphan = self.git('commit-tree', tree, '-m', 'orphan')
        self.git('update-ref', inactive.ref, orphan)
        self.denied(lambda: self.branch().promote())

        # Restaura branch válida e promove para testar recusas em read_promoted
        self.git('update-ref', inactive.ref, self.base)
        info = self.branch().promote()
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64), info)

        # HEAD destacado ou outra branch faz read_promoted recusar
        self.git('checkout', '--detach', 'HEAD')
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')

        # Marcador ativo ou branch de trabalho órfã faz read_promoted recusar
        self.git('update-ref', f"refs/heads/udh/plan/{'e' * 64}", self.base)
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.git('update-ref', '-d', f"refs/heads/udh/plan/{'e' * 64}")

        # Registro duplicado ou runs_id diferente em refs/udh/promoted/<plan_id>/ recusa
        extra_prom = f"refs/udh/promoted/{'a' * 64}/{'f' * 64}/{self.base}/refs/heads/stable/local"
        self.git('update-ref', extra_prom, self.base)
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.git('update-ref', '-d', extra_prom)
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'f' * 64))

    def test_promote_interruption_between_steps_fails_closed(self):
        # Caso 1: interrupção entre Etapa 1 (origin atualizado) e Etapa 2 (symbolic-ref HEAD)
        branch1 = self.branch()
        branch1.activate()
        self.file.write_text('v1')
        tip1 = commit_handoff_snapshot(self.repo, self.ws, branch=branch1)['head_commit_sha']

        def interrupt_step2(repo, ws, args, **kwargs):
            if args[:2] == ['symbolic-ref', 'HEAD']:
                raise InterruptedError('queda antes de trocar HEAD')
            return _run_git_core(repo, ws, args, **kwargs)

        with patch.object(handoff, '_run_git_core', side_effect=interrupt_step2):
            with self.assertRaises(InterruptedError):
                branch1.promote()

        self.assertEqual(self.git('rev-parse', 'stable/local'), tip1)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), branch1.ref)
        self.denied(lambda: self.branch())
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.denied(lambda: require_unmanaged_head(self.repo, self.ws))

        # Limpa manualmente para testar Caso 2 em repositório limpo
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        self.git('update-ref', '-d', branch1.marker)
        self.git('update-ref', '-d', branch1.ref)
        self.base = tip1

        # Caso 2: interrupção entre Etapa 2 (HEAD já em origin) e Etapa 3 (create promoted / delete marker+ref)
        branch2 = self.branch('c')
        branch2.activate()
        self.file.write_text('v2')
        tip2 = commit_handoff_snapshot(self.repo, self.ws, branch=branch2)['head_commit_sha']
        update_ref_calls = {'n': 0}

        def interrupt_step3(repo, ws, args, **kwargs):
            if args[:1] == ['update-ref']:
                update_ref_calls['n'] += 1
                if update_ref_calls['n'] == 2:
                    raise InterruptedError('queda antes de criar promoted e limpar marcador')
            return _run_git_core(repo, ws, args, **kwargs)

        with patch.object(handoff, '_run_git_core', side_effect=interrupt_step3):
            with self.assertRaises(InterruptedError):
                branch2.promote()

        self.assertEqual(self.git('rev-parse', 'stable/local'), tip2)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.denied(lambda: self.branch('c'))
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'c' * 64, 'b' * 64))
        self.denied(lambda: require_unmanaged_head(self.repo, self.ws))

    def test_promote_lock_excludes_second_process(self):
        branch = self.branch()
        branch.activate()
        self.file.write_text('v1')
        commit_handoff_snapshot(self.repo, self.ws, branch=branch)
        script = """
from pathlib import Path
import sys
from udh.execution.handoff import HandoffError, lock_plan_git
try:
    with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
        pass
except HandoffError:
    sys.exit(42)
"""
        args = [sys.executable, '-B', '-c', script, str(self.repo), str(self.ws)]
        before = self.state()
        with lock_plan_git(self.repo, self.ws):
            self.assertEqual(subprocess.run(args, cwd=Path(__file__).resolve().parents[1]).returncode, 42)
        self.assertEqual(before, self.state())
        info = branch.promote()
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64), info)
