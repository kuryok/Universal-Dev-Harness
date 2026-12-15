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
    init_core_worktree, lock_plan_git, verify_worktree_clean,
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
