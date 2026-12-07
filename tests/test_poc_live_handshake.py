"""Testes complementares da confirmação host-side de isolamento na POC-01."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from udh.execution import poc


class PocLiveHandshakeTests(unittest.TestCase):
    def test_publishes_confirmation_for_live_read_only_isolated_container(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'inspection-confirmed'
            response = subprocess.CompletedProcess([], 0, 'true:none:true\n')
            with patch.object(poc.subprocess, 'run', return_value=response) as inspect:
                result = poc._capture_poc01_live_inspection('fixture', marker)

            self.assertEqual(result, ('true:none:true', True))
            self.assertTrue(marker.is_file())
            inspect.assert_called_once_with(
                ['podman', 'inspect', '--format',
                 '{{.State.Running}}:{{.HostConfig.NetworkMode}}:{{.HostConfig.ReadonlyRootfs}}', 'fixture'],
                capture_output=True, text=True, timeout=5, check=False,
            )

    def test_does_not_publish_confirmation_when_inspection_is_unsuccessful(self):
        for returncode, stdout, snapshot in (
            (0, 'false:none:true', 'false:none:true'),
            (0, 'true:bridge:true', 'true:bridge:true'),
            (0, 'true:none:false', 'true:none:false'),
            (1, 'true:none:true', None),
        ):
            with self.subTest(returncode=returncode, stdout=stdout), tempfile.TemporaryDirectory() as directory:
                marker = Path(directory) / 'inspection-confirmed'
                response = subprocess.CompletedProcess([], returncode, stdout)
                with patch.object(poc.subprocess, 'run', return_value=response):
                    self.assertEqual(poc._capture_poc01_live_inspection('fixture', marker), (snapshot, False))
                self.assertFalse(marker.exists())

        for error in (subprocess.TimeoutExpired('podman', 5), OSError('podman unavailable')):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as directory:
                marker = Path(directory) / 'inspection-confirmed'
                with patch.object(poc.subprocess, 'run', side_effect=error):
                    self.assertEqual(poc._capture_poc01_live_inspection('fixture', marker), (None, False))
                self.assertFalse(marker.exists())

    def test_does_not_adopt_a_preexisting_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'inspection-confirmed'
            marker.write_bytes(b'old marker')
            response = subprocess.CompletedProcess([], 0, 'true:none:true\n')
            with patch.object(poc.subprocess, 'run', return_value=response):
                self.assertEqual(
                    poc._capture_poc01_live_inspection('fixture', marker), ('true:none:true', False),
                )
            self.assertEqual(marker.read_bytes(), b'old marker')
