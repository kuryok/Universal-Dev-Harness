"""Regressão complementar dos verificadores de máscaras OCI."""

from pathlib import PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from udh.execution import runtime


class SelinuxMountMaskTests(unittest.TestCase):
    def _check_mounts(self, profile, *extra_mounts):
        pid = 123
        uid = gid = 1000
        cgroup = '/udh-test.scope'
        tmpfs_dest = {
            'provision': None,
            'build': '/build-out',
            'artifact': '/work',
        }[profile]
        env = runtime._PROVISION_ENV if profile == 'provision' else ('HOME=/nonexistent',)
        mountinfo = [
            '1 0 0:1 / / ro - overlay overlay rw',
            '2 1 0:2 / /proc rw - proc proc rw',
            '3 1 0:3 / /dev ro - tmpfs tmpfs rw',
            f'4 1 0:4 {cgroup} /sys/fs/cgroup ro - cgroup2 cgroup2 rw',
        ]
        if tmpfs_dest:
            mountinfo.append(f'5 1 0:5 / {tmpfs_dest} rw,nosuid,nodev,noexec - tmpfs tmpfs rw,size=16k')
        mountinfo.extend(extra_mounts)
        proc = f'/proc/{pid}'
        cgroup_dir = f'/sys/fs/cgroup{cgroup}'
        files = {
            f'{proc}/status': '\n'.join([
                f'Uid: {uid} {uid} {uid} {uid}',
                f'Gid: {gid} {gid} {gid} {gid}',
                'NoNewPrivs: 1',
                f'NSpid: {pid} 1',
                *(f'{key}: 0' for key in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb')),
            ]),
            f'{proc}/cgroup': f'0::{cgroup}',
            f'{proc}/mountinfo': '\n'.join(mountinfo),
            f'{cgroup_dir}/memory.max': str(256 * 2**20),
            f'{cgroup_dir}/memory.swap.max': '0',
            f'{cgroup_dir}/cpu.max': '100000 100000',
            f'{cgroup_dir}/pids.max': '32',
        }

        class KernelPath(PurePosixPath):
            def read_text(self):
                return files[str(self)]

            def read_bytes(self):
                if self == PurePosixPath(proc, 'environ'):
                    return b'\0'.join(item.encode() for item in env) + b'\0'
                raise AssertionError(self)

            def stat(self):
                if tmpfs_dest and self == PurePosixPath(f'{proc}/root{tmpfs_dest}'):
                    return SimpleNamespace(st_mode=0o41777)
                raise AssertionError(self)

        with patch.object(runtime, 'Path', KernelPath):
            if profile == 'provision':
                runtime._check_provision_process(pid, 'fixture', {}, uid, gid)
            else:
                runtime._check_dependency_process(
                    pid, 'fixture', mounts={}, tmpfs_dest=tmpfs_dest, tmpfs_bytes=16 * 1024,
                    env_vars=env, memory_bytes=256 * 2**20, pids_limit=32, uid=uid, gid=gid,
                )

    def test_accepts_read_only_zero_size_selinux_mask(self):
        mask = '6 1 0:6 / /sys/fs/selinux ro,relatime - tmpfs tmpfs rw,size=0k,uid=100000,gid=100000'
        for profile in ('provision', 'build', 'artifact'):
            with self.subTest(profile=profile):
                self._check_mounts(profile, mask)
                self._check_mounts(profile)

    def test_rejects_selinux_mount_that_is_not_an_empty_read_only_mask(self):
        for profile, reason in (
            ('provision', 'PROVISION_MOUNT_UNVERIFIED'),
            ('build', 'DEPENDENCY_MOUNT_UNVERIFIED'),
            ('artifact', 'DEPENDENCY_MOUNT_UNVERIFIED'),
        ):
            for label, rows in (
                ('writable', ('6 1 0:6 / /sys/fs/selinux rw - tmpfs tmpfs rw,size=0k',)),
                ('wrong filesystem', ('6 1 0:6 / /sys/fs/selinux ro - selinuxfs selinuxfs rw,size=0k',)),
                ('wrong root', ('6 1 0:6 /other /sys/fs/selinux ro - tmpfs tmpfs rw,size=0k',)),
                ('nonzero size', ('6 1 0:6 / /sys/fs/selinux ro - tmpfs tmpfs rw,size=16k',)),
                ('missing size', ('6 1 0:6 / /sys/fs/selinux ro - tmpfs tmpfs rw',)),
                ('unknown destination', ('6 1 0:6 / /sys/fs/other ro - tmpfs tmpfs rw,size=0k',)),
                ('duplicate', (
                    '6 1 0:6 / /sys/fs/selinux ro - tmpfs tmpfs rw,size=0k',
                    '7 1 0:7 / /sys/fs/selinux ro - tmpfs tmpfs rw,size=0k',
                )),
            ):
                with self.subTest(profile=profile, case=label):
                    with self.assertRaisesRegex(runtime.RuntimeIsolationError, f'^{reason}$'):
                        self._check_mounts(profile, *rows)
