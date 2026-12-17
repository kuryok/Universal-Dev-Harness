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
    has_active_plan_markers, init_core_worktree, inspect_plan_git_status,
    lock_plan_git, require_unmanaged_head, verify_worktree_clean,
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
                {p.relative_to(self.ws).as_posix(): p.read_bytes() if p.is_file() else b'<DIR>'
                 for p in sorted(self.ws.rglob('*'))})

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

    def test_abandon_preserves_tip_restores_base_and_allows_next_plan(self):
        (self.ws / 'keep.txt').write_text('orig\n', encoding='utf-8')
        (self.ws / 'drop.txt').write_text('remove-me\n', encoding='utf-8')
        commit_handoff_snapshot(self.repo, self.ws, message='base extra')
        self.base = self.git('rev-parse', 'HEAD')

        branch = self.branch()
        branch.activate()
        self.file.write_text('v1')
        (self.ws / 'keep.txt').write_text('orig\nupdated\n', encoding='utf-8')
        (self.ws / 'drop.txt').unlink()
        sub = self.ws / 'nested'
        sub.mkdir()
        (sub / 'added.txt').write_text('new\n', encoding='utf-8')
        tip1 = commit_handoff_snapshot(self.repo, self.ws, branch=branch)['head_commit_sha']

        info = branch.abandon()
        expected_abandoned = f"refs/udh/abandoned/{'a' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.assertEqual(info, {
            'origin_ref': 'refs/heads/stable/local',
            'plan_ref': branch.ref,
            'abandoned_ref': expected_abandoned,
            'base_commit_sha': self.base,
            'abandoned_commit_sha': tip1,
        })
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.assertEqual(self.git('rev-parse', 'stable/local'), self.base)
        self.assertEqual(self.git('rev-parse', expected_abandoned), tip1)
        self.assertEqual(self.git('merge-base', '--is-ancestor', self.base, tip1), '')
        self.assertEqual(self.git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self.git('for-each-ref', 'refs/heads/udh/plan/'), '')
        self.assertFalse(has_active_plan_markers(self.repo, self.ws))
        self.assertFalse(sub.exists())
        self.assertEqual(self.file.read_text(), 'base')
        self.assertEqual((self.ws / 'drop.txt').read_text(encoding='utf-8'), 'remove-me\n')
        self.assertEqual(verify_worktree_clean(self.repo, self.ws)['head_commit_sha'], self.base)
        self.assertEqual(PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64), info)

        # Reabertura e promoção do plano abandonado são recusadas sem mutação
        self.denied(lambda: self.branch('a'))
        self.denied(lambda: PlanBranch.read_promoted(self.repo, self.ws, 'a' * 64, 'b' * 64))

        # Próximo plano parte de base, mantém replay de P1 durante P2 ativo e após P2 promover
        branch2 = self.branch('c')
        branch2.activate()
        self.file.write_text('v2')
        tip2 = commit_handoff_snapshot(self.repo, self.ws, branch=branch2)['head_commit_sha']
        self.assertEqual(PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64), info)
        info2 = branch2.promote()
        self.assertEqual(self.git('rev-parse', 'stable/local'), tip2)
        self.assertEqual(self.git('rev-parse', expected_abandoned), tip1)
        self.assertEqual(PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64), info)
        self.assertEqual(PlanBranch.read_promoted(self.repo, self.ws, 'c' * 64, 'b' * 64), info2)

    def test_abandon_noop_plan_when_tip_equals_base(self):
        branch = self.branch()
        branch.activate()
        info = branch.abandon()
        self.assertEqual(info['base_commit_sha'], self.base)
        self.assertEqual(info['abandoned_commit_sha'], self.base)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.assertEqual(self.git('rev-parse', 'stable/local'), self.base)
        self.assertEqual(self.git('for-each-ref', 'refs/udh/plan/'), '')
        self.assertEqual(self.git('for-each-ref', 'refs/heads/udh/plan/'), '')
        self.assertEqual(PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64), info)

    def test_abandon_rejects_inactive_dirty_ignored_tampered_promoted_and_duplicate_refs(self):
        self.assertIsNone(PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64))
        inactive = self.branch()
        self.denied(inactive.abandon)

        # Ignorado no .gitignore e worktree sujo devem recusar
        (self.ws / '.gitignore').write_text('*.ign\n', encoding='utf-8')
        commit_handoff_snapshot(self.repo, self.ws, message='add gitignore')
        self.base = self.git('rev-parse', 'HEAD')

        active = self.branch()
        active.activate()
        (self.ws / 'scratch.ign').write_text('ignored-dirty\n', encoding='utf-8')
        self.denied(active.abandon)
        (self.ws / 'scratch.ign').unlink()

        self.file.write_text('dirty')
        self.denied(active.abandon)
        self.file.write_text('base')

        # HEAD trocado ou destacado recusa
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        self.denied(lambda: PlanBranch(self.repo, self.ws, 'a' * 64, 'b' * 64).abandon())
        self.git('symbolic-ref', 'HEAD', active.ref)

        # Ref promovida preexistente ou histórico órfão recusa
        dup_prom = f"refs/udh/promoted/{'a' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.git('update-ref', dup_prom, self.base)
        self.denied(lambda: self.branch().abandon())
        self.git('update-ref', '-d', dup_prom)

        tree = self.git('write-tree')
        orphan = self.git('commit-tree', tree, '-m', 'orphan')
        self.git('update-ref', active.ref, orphan)
        self.denied(lambda: self.branch().abandon())
        self.git('update-ref', active.ref, self.base)

        # Plano já promovido recusa abandono
        self.branch().promote()
        self.denied(lambda: self.branch().abandon())

        # Registro abandonado duplicado, simbólico ou com runs_id diferente recusa em read_abandoned
        branch_c = self.branch('c')
        branch_c.activate()
        self.file.write_text('c1')
        commit_handoff_snapshot(self.repo, self.ws, branch=branch_c)
        info_c = branch_c.abandon()
        self.assertEqual(PlanBranch.read_abandoned(self.repo, self.ws, 'c' * 64, 'b' * 64), info_c)

        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'c' * 64, 'f' * 64))
        extra_ab = f"refs/udh/abandoned/{'c' * 64}/{'f' * 64}/{self.base}/refs/heads/stable/local"
        self.git('update-ref', extra_ab, info_c['abandoned_commit_sha'])
        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'c' * 64, 'b' * 64))
        self.git('update-ref', '-d', extra_ab)

        sym_ab = f"refs/udh/abandoned/{'d' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.git('symbolic-ref', sym_ab, info_c['abandoned_ref'])
        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'd' * 64, 'b' * 64))
        self.git('update-ref', '-d', '--no-deref', sym_ab)

    def test_abandon_interruption_between_all_steps_fails_closed(self):
        # Caso 1: interrupção após Etapa 1 (abandoned criado, antes de symbolic-ref HEAD)
        b1 = self.branch()
        b1.activate()
        self.file.write_text('v1')
        tip1 = commit_handoff_snapshot(self.repo, self.ws, branch=b1)['head_commit_sha']

        def interrupt_step2(repo, ws, args, **kwargs):
            if args[:2] == ['symbolic-ref', 'HEAD']:
                raise InterruptedError('queda após etapa 1')
            return _run_git_core(repo, ws, args, **kwargs)

        with patch.object(handoff, '_run_git_core', side_effect=interrupt_step2):
            with self.assertRaises(InterruptedError):
                b1.abandon()

        self.assertEqual(self.git('rev-parse', b1.abandoned_ref), tip1)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), b1.ref)
        self.denied(lambda: self.branch())
        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.denied(lambda: require_unmanaged_head(self.repo, self.ws))
        self.denied(lambda: inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64))

        # Limpa manualmente para testar Caso 2
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        self.git('read-tree', '--reset', '-u', self.base)
        self.git('update-ref', '-d', b1.marker)
        self.git('update-ref', '-d', b1.ref)
        self.git('update-ref', '-d', b1.abandoned_ref)

        # Caso 2: interrupção após Etapa 2 (HEAD trocado para origin, antes de read-tree)
        b2 = self.branch('c')
        b2.activate()
        self.file.write_text('v2')
        tip2 = commit_handoff_snapshot(self.repo, self.ws, branch=b2)['head_commit_sha']

        def interrupt_step3(repo, ws, args, **kwargs):
            if args[:1] == ['read-tree']:
                raise InterruptedError('queda após etapa 2')
            return _run_git_core(repo, ws, args, **kwargs)

        with patch.object(handoff, '_run_git_core', side_effect=interrupt_step3):
            with self.assertRaises(InterruptedError):
                b2.abandon()

        self.assertEqual(self.git('rev-parse', b2.abandoned_ref), tip2)
        self.assertEqual(self.git('symbolic-ref', 'HEAD'), 'refs/heads/stable/local')
        self.denied(lambda: self.branch('c'))
        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'c' * 64, 'b' * 64))
        self.denied(lambda: require_unmanaged_head(self.repo, self.ws))
        self.denied(lambda: inspect_plan_git_status(self.repo, self.ws, 'c' * 64, 'b' * 64))

        # Limpa manualmente para testar Caso 3
        self.git('read-tree', '--reset', '-u', self.base)
        self.git('update-ref', '-d', b2.marker)
        self.git('update-ref', '-d', b2.ref)
        self.git('update-ref', '-d', b2.abandoned_ref)

        # Caso 3: interrupção após Etapa 3 (worktree restaurado, antes do delete de marker+ref na Etapa 4)
        b3 = self.branch('d')
        b3.activate()
        self.file.write_text('v3')
        tip3 = commit_handoff_snapshot(self.repo, self.ws, branch=b3)['head_commit_sha']
        update_ref_calls = {'n': 0}

        def interrupt_step4(repo, ws, args, **kwargs):
            if args[:1] == ['update-ref']:
                update_ref_calls['n'] += 1
                if update_ref_calls['n'] == 2:
                    raise InterruptedError('queda após etapa 3')
            return _run_git_core(repo, ws, args, **kwargs)

        with patch.object(handoff, '_run_git_core', side_effect=interrupt_step4):
            with self.assertRaises(InterruptedError):
                b3.abandon()

        self.assertEqual(self.git('rev-parse', b3.abandoned_ref), tip3)
        self.assertEqual(self.file.read_text(), 'base')
        self.denied(lambda: self.branch('d'))
        self.denied(lambda: PlanBranch.read_abandoned(self.repo, self.ws, 'd' * 64, 'b' * 64))
        self.denied(lambda: require_unmanaged_head(self.repo, self.ws))
        self.denied(lambda: inspect_plan_git_status(self.repo, self.ws, 'd' * 64, 'b' * 64))

    def test_abandon_and_status_lock_excludes_second_process(self):
        branch = self.branch()
        branch.activate()
        self.file.write_text('v1')
        commit_handoff_snapshot(self.repo, self.ws, branch=branch)
        script = """
from pathlib import Path
import sys
from udh.execution.handoff import HandoffError, inspect_plan_git_status, lock_plan_git
try:
    with lock_plan_git(Path(sys.argv[1]), Path(sys.argv[2])):
        inspect_plan_git_status(Path(sys.argv[1]), Path(sys.argv[2]), 'a' * 64, 'b' * 64)
except HandoffError:
    sys.exit(42)
"""
        args = [sys.executable, '-B', '-c', script, str(self.repo), str(self.ws)]
        before = self.state()
        with lock_plan_git(self.repo, self.ws):
            self.assertEqual(subprocess.run(args, cwd=Path(__file__).resolve().parents[1]).returncode, 42)
        self.assertEqual(before, self.state())
        status = inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64)
        self.assertEqual(status['state'], 'ACTIVE')

    def test_inspect_plan_git_status_all_states_diff_limits_utf8_and_readonly(self):
        (self.ws / 'rem.txt').write_text('old1\nold2\n', encoding='utf-8')
        commit_handoff_snapshot(self.repo, self.ws, message='add rem')
        self.base = self.git('rev-parse', 'HEAD')

        def readonly_assert(fn):
            before = self.state()
            idx_mtime = (self.repo / 'index').stat().st_mtime_ns
            res1 = fn()
            res2 = fn()
            self.assertEqual(res1, res2)
            self.assertEqual(before, self.state())
            self.assertEqual((self.repo / 'index').stat().st_mtime_ns, idx_mtime)
            return res1

        # 1. NOT_STARTED
        st_not = readonly_assert(lambda: inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.assertEqual(st_not['state'], 'NOT_STARTED')
        self.assertEqual(st_not['origin_ref'], 'refs/heads/stable/local')
        self.assertEqual(st_not['base_commit_sha'], self.base)
        self.assertIsNone(st_not['tip_commit_sha'])
        self.assertIsNone(st_not['worktree_clean'])
        self.assertEqual(st_not['commits'], ())
        self.assertEqual(st_not['changed_files'], ())

        # 2. ACTIVE (clean + dirty + A/M/D + binário + espaço e acento)
        b1 = self.branch('a')
        b1.activate()
        self.file.write_text('base\nline2\n')
        (self.ws / 'rem.txt').unlink()
        (self.ws / 'pasta ação').mkdir()
        (self.ws / 'pasta ação' / 'arquivo espaço.txt').write_text('olá\nmundo\n', encoding='utf-8')
        (self.ws / 'bin.dat').write_bytes(b'\x00\x01\xff\xfe')
        c1 = commit_handoff_snapshot(self.repo, self.ws, branch=b1)['head_commit_sha']

        # Para verificar zero mutação no state() mesmo com subdiretório presente, testamos a leitura ativa
        idx_mtime = (self.repo / 'index').stat().st_mtime_ns
        refs_before = self.git('show-ref', '--head')
        st_act = inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64)
        self.assertEqual(st_act, inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.assertEqual((self.repo / 'index').stat().st_mtime_ns, idx_mtime)
        self.assertEqual(self.git('show-ref', '--head'), refs_before)
        self.assertEqual(st_act['state'], 'ACTIVE')
        self.assertTrue(st_act['worktree_clean'])
        self.assertEqual(st_act['commits'], (c1,))
        self.assertFalse(st_act['commits_truncated'])
        self.assertEqual(st_act['files_changed'], 4)
        self.assertEqual(st_act['total_additions'], 4)
        self.assertEqual(st_act['total_deletions'], 3)
        self.assertEqual(st_act['changed_files'], (
            {'path': 'app', 'status': 'M', 'additions': 2, 'deletions': 1},
            {'path': 'bin.dat', 'status': 'A', 'additions': None, 'deletions': None},
            {'path': 'pasta ação/arquivo espaço.txt', 'status': 'A', 'additions': 2, 'deletions': 0},
            {'path': 'rem.txt', 'status': 'D', 'additions': 0, 'deletions': 2},
        ))

        # Dirty worktree -> worktree_clean=False sem alterar refs/index
        (self.ws / 'dirty.txt').write_text('tmp', encoding='utf-8')
        st_dirty = inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64)
        self.assertEqual(st_dirty['state'], 'ACTIVE')
        self.assertFalse(st_dirty['worktree_clean'])
        (self.ws / 'dirty.txt').unlink()

        # 3. OTHER_PLAN_ACTIVE: consultar plano 'c' enquanto 'a' está ativo não vaza identificadores de 'a'
        st_other = inspect_plan_git_status(self.repo, self.ws, 'c' * 64, 'b' * 64)
        self.assertEqual(st_other['state'], 'OTHER_PLAN_ACTIVE')
        self.assertIsNone(st_other['origin_ref'])
        self.assertIsNone(st_other['base_commit_sha'])
        self.assertIsNone(st_other['tip_commit_sha'])
        self.assertIsNone(st_other['head_ref'])
        self.assertIsNone(st_other['head_commit_sha'])
        self.assertEqual(st_other['commits'], ())
        self.assertEqual(st_other['changed_files'], ())

        # 4. PROMOTED e ABANDONED (inclusive consulta de histórico quando outro plano está ativo)
        b1.promote()
        st_prom = readonly_assert(lambda: inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64))
        self.assertEqual(st_prom['state'], 'PROMOTED')
        self.assertIsNone(st_prom['worktree_clean'])
        self.assertEqual(st_prom['head_ref'], 'refs/heads/stable/local')
        self.assertEqual(st_prom['head_commit_sha'], c1)
        self.assertEqual(st_prom['commits'], (c1,))

        b2 = self.branch('c')
        b2.activate()
        self.file.write_text('c-change\n')
        c2 = commit_handoff_snapshot(self.repo, self.ws, branch=b2)['head_commit_sha']

        # Consultar P1 (PROMOTED) enquanto P2 está ativo não vaza head_ref/head_commit_sha de P2
        st_prom_while_b2 = inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64)
        self.assertEqual(st_prom_while_b2['state'], 'PROMOTED')
        self.assertIsNone(st_prom_while_b2['head_ref'])
        self.assertIsNone(st_prom_while_b2['head_commit_sha'])

        b2.abandon()
        st_ab = readonly_assert(lambda: inspect_plan_git_status(self.repo, self.ws, 'c' * 64, 'b' * 64))
        self.assertEqual(st_ab['state'], 'ABANDONED')
        self.assertIsNone(st_ab['worktree_clean'])
        self.assertEqual(st_ab['base_commit_sha'], c1)
        self.assertEqual(st_ab['tip_commit_sha'], c2)
        self.assertEqual(st_ab['commits'], (c2,))

        # 5. Limites: 200 commits e 500 arquivos
        b_lim = self.branch('e')
        b_lim.activate()
        tree_empty = self.git('write-tree')
        cur = c1
        for i in range(205):
            cur = self.git('commit-tree', tree_empty, '-p', cur, '-m', f'c-{i}')
        self.git('update-ref', b_lim.ref, cur)
        st_lim_c = inspect_plan_git_status(self.repo, self.ws, 'e' * 64, 'b' * 64)
        self.assertEqual(len(st_lim_c['commits']), 200)
        self.assertTrue(st_lim_c['commits_truncated'])
        self.assertEqual(st_lim_c['commits'][-1] != cur, True)

        blob = _run_git_core(self.repo, self.ws, ['hash-object', '-w', '--stdin'], stdin='x\n').stdout.strip()
        tree_lines = ''.join(f'100644 blob {blob}\tf_{i:03d}.txt\n' for i in range(505))
        big_tree = _run_git_core(self.repo, self.ws, ['mktree'], stdin=tree_lines).stdout.strip()
        big_commit = self.git('commit-tree', big_tree, '-p', c1, '-m', '505 files')
        self.git('update-ref', b_lim.ref, big_commit)
        st_lim_f = inspect_plan_git_status(self.repo, self.ws, 'e' * 64, 'b' * 64)
        self.assertEqual(st_lim_f['files_changed'], 508)  # 505 adicionados + 3 de c1 removidos
        self.assertEqual(len(st_lim_f['changed_files']), 500)
        self.assertTrue(st_lim_f['files_truncated'])

        # 6. Caminho UTF-8 inválido lança HandoffError (em estado ativo e diretamente via diff-tree -z em ABANDONED)
        bad_tree_proc = subprocess.run(
            ['git', '--git-dir', str(self.repo), 'mktree'],
            input=b'100644 blob ' + blob.encode('ascii') + b'\t\xffbad.txt\n',
            capture_output=True,
            check=True,
        )
        bad_tree = bad_tree_proc.stdout.decode('ascii').strip()
        bad_commit = self.git('commit-tree', bad_tree, '-p', c1, '-m', 'bad utf8')
        self.git('update-ref', b_lim.ref, bad_commit)
        with self.assertRaisesRegex(HandoffError, 'UTF-8'):
            inspect_plan_git_status(self.repo, self.ws, 'e' * 64, 'b' * 64)

        self.git('update-ref', '-d', b_lim.marker)
        self.git('update-ref', '-d', b_lim.ref)
        self.git('symbolic-ref', 'HEAD', 'refs/heads/stable/local')
        bad_ab_ref = f"refs/udh/abandoned/{'f' * 64}/{'b' * 64}/{c1}/refs/heads/stable/local"
        self.git('update-ref', bad_ab_ref, bad_commit)
        try:
            with self.assertRaisesRegex(HandoffError, 'UTF-8'):
                inspect_plan_git_status(self.repo, self.ws, 'f' * 64, 'b' * 64)
        finally:
            self.git('update-ref', '-d', bad_ab_ref)

        # 7. Estado ambíguo (promovido + abandonado simultâneos) -> HandoffError
        dup_ab = f"refs/udh/abandoned/{'a' * 64}/{'b' * 64}/{self.base}/refs/heads/stable/local"
        self.git('update-ref', dup_ab, c1)
        with self.assertRaises(HandoffError):
            inspect_plan_git_status(self.repo, self.ws, 'a' * 64, 'b' * 64)
