"""Testes focados para o entrypoint unificado udh.app, bin/udh e scripts/dev.py."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from udh import app as app_cli
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.execution.handoff import init_core_worktree

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_UDH = REPO_ROOT / 'bin' / 'udh'
DEV_SCRIPT = REPO_ROOT / 'scripts' / 'dev.py'
_READY_URL_RE = re.compile(r'http://127\.0\.0\.1:(\d+)/#token=([^\s]+)')


class AppCliTests(unittest.TestCase):
    def test_server_entrypoint_documents_delivery_flags(self):
        result = subprocess.run([sys.executable, '-m', 'udh.web.server', '--help'], cwd=REPO_ROOT,
                                capture_output=True, text=True, check=True)
        self.assertIn('--protected-data-root', result.stdout)
        self.assertIn('--exports-root', result.stdout)

    def test_default_data_dir_respects_xdg_and_fallback(self):
        with patch.dict(os.environ, {'XDG_DATA_HOME': '/tmp/udh-xdg-test'}, clear=False):
            self.assertEqual(app_cli.default_data_dir(), Path('/tmp/udh-xdg-test/udh'))
        with patch.dict(os.environ, {'XDG_DATA_HOME': '   '}, clear=False):
            self.assertEqual(app_cli.default_data_dir(), Path.home() / '.local' / 'share' / 'udh')
        env_without_xdg = {k: v for k, v in os.environ.items() if k != 'XDG_DATA_HOME'}
        with patch.dict(os.environ, env_without_xdg, clear=True):
            self.assertEqual(app_cli.default_data_dir(), Path.home() / '.local' / 'share' / 'udh')

    def test_resolve_paths_precedence(self):
        with patch.dict(os.environ, {'XDG_DATA_HOME': '/tmp/udh-xdg-base'}, clear=False):
            db_default, store_default = app_cli.resolve_paths()
            self.assertEqual(db_default, Path('/tmp/udh-xdg-base/udh/udh.sqlite'))
            self.assertEqual(store_default, Path('/tmp/udh-xdg-base/udh/trust_store'))

        db_dd, store_dd = app_cli.resolve_paths(data_dir='/tmp/custom-dd')
        self.assertEqual(db_dd, Path('/tmp/custom-dd/udh.sqlite'))
        self.assertEqual(store_dd, Path('/tmp/custom-dd/trust_store'))

        db_ov, store_ov = app_cli.resolve_paths(
            data_dir='/tmp/custom-dd',
            db='/tmp/explicit.sqlite',
            store='/tmp/explicit-store',
        )
        self.assertEqual(db_ov, Path('/tmp/explicit.sqlite'))
        self.assertEqual(store_ov, Path('/tmp/explicit-store'))

    def test_version_command(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            rc = app_cli.main(['version'])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload['name'], app_cli.APP_NAME)
        self.assertEqual(payload['version'], app_cli.APP_VERSION)
        self.assertTrue(payload['core_stdlib_only'])
        self.assertIsInstance(payload['python_version'], str)

    def test_status_is_strictly_read_only_when_empty(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_dir = Path(tmpdir) / 'nonexistent-data-dir'
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = app_cli.main(['status', '--data-dir', str(missing_dir)])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertFalse(payload['db_exists'])
            self.assertFalse(payload['store_exists'])
            self.assertEqual(payload['runs_count'], 0)
            self.assertEqual(payload['counts'], {'PENDING': 0, 'IN_PROGRESS': 0, 'BLOCKED': 0, 'DONE': 0})
            self.assertFalse(missing_dir.exists())
            self.assertFalse((missing_dir / 'udh.sqlite').exists())
            self.assertFalse((missing_dir / 'trust_store').exists())

    def test_init_and_status_counts_runs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / 'app-data'
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc_init = app_cli.main(['init', '--data-dir', str(data_dir)])
            self.assertEqual(rc_init, 0)
            init_payload = json.loads(stdout.getvalue())
            self.assertEqual(init_payload['schema_version'], 4)
            db_path = Path(init_payload['db_path'])
            store_dir = Path(init_payload['store_dir'])
            self.assertTrue(db_path.is_file())
            self.assertTrue(store_dir.is_dir())

            core = CoreService(SQLiteStore(db_path))
            core.create('spec-a', 'v1', 'req-1')
            core.create('spec-b', 'v1', 'req-2')

            status_out = io.StringIO()
            with redirect_stdout(status_out):
                rc_status = app_cli.main(['status', '--data-dir', str(data_dir)])
            self.assertEqual(rc_status, 0)
            status_payload = json.loads(status_out.getvalue())
            self.assertTrue(status_payload['db_exists'])
            self.assertTrue(status_payload['store_exists'])
            self.assertEqual(status_payload['runs_count'], 2)
            self.assertEqual(status_payload['counts'], {'PENDING': 2, 'IN_PROGRESS': 0, 'BLOCKED': 0, 'DONE': 0})

            db_v1 = Path(tmpdir) / 'v1.sqlite'
            store_v1 = Path(tmpdir) / 'v1-store'
            out_v1 = io.StringIO()
            with redirect_stdout(out_v1):
                rc_v1 = app_cli.main([
                    'init', '--db', str(db_v1), '--store', str(store_v1), '--schema-version', '1',
                ])
            self.assertEqual(rc_v1, 0)
            self.assertEqual(json.loads(out_v1.getvalue())['schema_version'], 1)

    def test_doctor_exit_codes_and_effective_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / 'data'
            calls = []

            def fake_doctor(**kwargs):
                calls.append(kwargs)
                return {'schema_version': 1, 'overall_status': 'READY', 'checks': []}

            with patch.object(CoreService, 'doctor', side_effect=fake_doctor):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    rc = app_cli.main(['doctor', '--data-dir', str(data_dir)])
                self.assertEqual(rc, 0)
                self.assertIsNone(calls[-1]['db_path'])

                data_dir.mkdir(parents=True)
                (data_dir / 'udh.sqlite').write_bytes(b'')
                stdout2 = io.StringIO()
                with redirect_stdout(stdout2):
                    rc2 = app_cli.main([
                        'doctor', '--data-dir', str(data_dir), '--conformance', '--adapter', 'pi',
                    ])
                self.assertEqual(rc2, 0)
                self.assertEqual(calls[-1]['db_path'], str(data_dir / 'udh.sqlite'))
                self.assertTrue(calls[-1]['run_conformance'])
                self.assertEqual(calls[-1]['adapters'], ('pi',))

                explicit_missing = Path(tmpdir) / 'explicit-missing.sqlite'
                with patch.object(
                    CoreService,
                    'doctor',
                    return_value={'schema_version': 1, 'overall_status': 'NOT_READY', 'checks': []},
                ) as mocked:
                    stdout3 = io.StringIO()
                    with redirect_stdout(stdout3):
                        rc3 = app_cli.main(['doctor', '--db', str(explicit_missing), '--store', str(tmpdir)])
                    self.assertEqual(rc3, 3)
                    mocked.assert_called_once()
                    self.assertEqual(mocked.call_args.kwargs['db_path'], str(explicit_missing))

    def test_invalid_range_arguments_return_exit_2(self):
        for argv in (
            ['status', '--limit', '0'],
            ['status', '--limit', '1001'],
            ['web', '--port', '-1'],
            ['web', '--port', '65536'],
        ):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = app_cli.main(argv)
            self.assertEqual(rc, 2, f'Esperado exit 2 para {argv}')

    def test_web_subprocess_startup_health_shutdown_and_preserves_v13_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / 'web-fresh'
            proc = subprocess.Popen(
                [str(BIN_UDH), 'web', '--data-dir', str(data_dir), '--port', '0'],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                line = proc.stdout.readline()
                match = _READY_URL_RE.search(line)
                self.assertIsNotNone(match, f'URL de entrada não emitida: {line!r}')
                port = int(match.group(1))
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                proc.send_signal(signal.SIGTERM)
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, f'stderr inesperado: {err}')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)

            db_v13 = Path(tmpdir) / 'existing-v13.sqlite'
            store_v13 = Path(tmpdir) / 'existing-store'
            sqlite_store = SQLiteStore(db_v13)
            sqlite_store.initialize(schema_version=4)
            for ver in range(5, 14):
                getattr(sqlite_store, f'migrate_v{ver}')()

            proc_v13 = subprocess.Popen(
                [str(BIN_UDH), 'web', '--db', str(db_v13), '--store', str(store_v13), '--port', '0'],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                line2 = proc_v13.stdout.readline()
                self.assertIsNotNone(_READY_URL_RE.search(line2), f'URL não emitida para v13: {line2!r}')
                proc_v13.send_signal(signal.SIGTERM)
                _, err2 = proc_v13.communicate(timeout=10)
                self.assertEqual(proc_v13.returncode, 0, f'stderr inesperado em v13: {err2}')
            finally:
                if proc_v13.poll() is None:
                    proc_v13.kill()
                    proc_v13.communicate(timeout=5)

            conn = sqlite3.connect(str(db_v13))
            try:
                user_version = conn.execute('PRAGMA user_version').fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(user_version, 13)

    def test_real_subprocess_bin_udh_and_scripts_dev(self):
        res_ver = subprocess.run(
            [str(BIN_UDH), 'version'],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_ver.returncode, 0, res_ver.stderr)
        ver_payload = json.loads(res_ver.stdout)
        self.assertEqual(ver_payload['name'], app_cli.APP_NAME)

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_dir = Path(tmpdir) / 'unused'
            res_status = subprocess.run(
                [str(BIN_UDH), 'status', '--data-dir', str(empty_dir)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_status.returncode, 0, res_status.stderr)
            self.assertFalse(json.loads(res_status.stdout)['db_exists'])
            self.assertFalse(empty_dir.exists())

        res_dev = subprocess.run(
            [sys.executable, str(DEV_SCRIPT), '--help'],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_dev.returncode, 0, res_dev.stderr)
        for subcmd in ('structure', 'test', 'conformance', 'pocs'):
            self.assertIn(subcmd, res_dev.stdout)

    def test_python_m_udh_web_entrypoint_help(self):
        res_web_help = subprocess.run(
            [sys.executable, '-m', 'udh.web', '--help'],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_web_help.returncode, 0, res_web_help.stderr)
        self.assertIn('--db', res_web_help.stdout)
        self.assertIn('--frontend-dist', res_web_help.stdout)
        for flag in ('--openspec-cli', '--node-dir', '--discovery-backend', '--discovery-model',
                     '--discovery-port', '--discovery-skill', '--discovery-timeout'):
            self.assertIn(flag, res_web_help.stdout)

    def test_init_schema_version_13_and_web_new_flags(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_v13 = root / 'init13.sqlite'
            store_v13 = root / 'store13'
            out_v13 = io.StringIO()
            with redirect_stdout(out_v13):
                rc = app_cli.main([
                    'init', '--db', str(db_v13), '--store', str(store_v13), '--schema-version', '13',
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out_v13.getvalue())['schema_version'], 13)
            conn = sqlite3.connect(str(db_v13))
            try:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 13)
            finally:
                conn.close()

            dist_dir = root / 'dist'
            dist_dir.mkdir()
            (dist_dir / 'index.html').write_text('<!doctype html><html><body>CLI Dist</body></html>', encoding='utf-8')
            smoke_file = root / 'smoke.json'
            smoke_file.write_text(
                json.dumps([{'name': 'ready', 'method': 'GET', 'path': '/', 'expected_status': 200}]),
                encoding='utf-8',
            )
            at_ver = 'sha256:' + ('a' * 64)
            web_db = root / 'web13.sqlite'
            web_store = root / 'web-store'
            proc = subprocess.Popen(
                [
                    str(BIN_UDH), 'web',
                    '--db', str(web_db),
                    '--store', str(web_store),
                    '--port', '0',
                    '--schema-version', '13',
                    '--at-version', at_ver,
                    '--smoke-checks-file', str(smoke_file),
                    '--frontend-dist', str(dist_dir),
                ],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                line = proc.stdout.readline()
                match = _READY_URL_RE.search(line)
                self.assertIsNotNone(match, f'URL não emitida: {line!r}')
                port = int(match.group(1))
                token = match.group(2)
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b'CLI Dist', resp.read())
                req = urllib.request.Request(
                    f'http://127.0.0.1:{port}/api/overview',
                    headers={'X-UDH-Token': token},
                )
                with urllib.request.urlopen(req, timeout=5) as ov_resp:
                    ov = json.loads(ov_resp.read().decode('utf-8'))
                    self.assertTrue(ov['has_default_at'])
                    self.assertTrue(ov['has_trusted_smoke_checks'])
                proc.send_signal(signal.SIGTERM)
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, f'stderr inesperado: {err}')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)

            conn2 = sqlite3.connect(str(web_db))
            try:
                self.assertEqual(conn2.execute('PRAGMA user_version').fetchone()[0], 13)
            finally:
                conn2.close()

            stderr_bad = io.StringIO()
            with redirect_stderr(stderr_bad):
                rc_bad = app_cli.main([
                    'web', '--db', str(web_db), '--store', str(web_store), '--at-version', 'bad-at',
                ])
            self.assertEqual(rc_bad, 1)

    def test_web_workspace_and_docs_root_flags_and_disjunction(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_path = root / 'cli-c10.sqlite'
            store_dir = root / 'cli-store'
            ws_dir = root / 'workspace'
            ws_dir.mkdir()
            (ws_dir / 'hello.txt').write_text('ok\n', encoding='utf-8')
            docs_dir = ws_dir / 'docs'
            docs_dir.mkdir()
            (docs_dir / 'readme.md').write_text('# Doc\nConteúdo.\n', encoding='utf-8')

            data_root = root / 'protected-data'
            exports_root = root / 'exports'
            data_root.mkdir(mode=0o700)
            exports_root.mkdir()
            proc = subprocess.Popen(
                [
                    str(BIN_UDH), 'web',
                    '--db', str(db_path),
                    '--store', str(store_dir),
                    '--port', '0',
                    '--workspace', str(ws_dir),
                    '--docs-root', str(docs_dir),
                    '--protected-data-root', str(data_root),
                    '--exports-root', str(exports_root),
                ],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                line = proc.stdout.readline()
                match = _READY_URL_RE.search(line)
                self.assertIsNotNone(match, f'URL não emitida: {line!r}')
                port = int(match.group(1))
                token = match.group(2)
                req = urllib.request.Request(
                    f'http://127.0.0.1:{port}/api/docs',
                    headers={'X-UDH-Token': token},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    payload = json.loads(resp.read().decode('utf-8'))
                    self.assertEqual([d['relative_path'] for d in payload['docs']], ['readme.md'])
                proc.send_signal(signal.SIGTERM)
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, f'stderr inesperado: {err}')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)

            # Falha fechada quando workspace == store ou symlink
            stderr_overlap = io.StringIO()
            with redirect_stderr(stderr_overlap):
                rc_overlap = app_cli.main([
                    'web', '--db', str(db_path), '--store', str(store_dir), '--workspace', str(store_dir),
                ])
            self.assertEqual(rc_overlap, 1)

            if hasattr(os, 'symlink'):
                ws_link = root / 'ws-link'
                ws_link.symlink_to(ws_dir)
                stderr_sym = io.StringIO()
                with redirect_stderr(stderr_sym):
                    rc_sym = app_cli.main([
                        'web', '--db', str(db_path), '--store', str(store_dir), '--workspace', str(ws_link),
                    ])
                self.assertEqual(rc_sym, 1)

    def test_both_web_entrypoints_parse_planning_flags_and_reject_partial_seal(self):
        for module in ('udh.app', 'udh.web.server'):
            with self.subTest(module=module), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                command = [sys.executable, '-m', module]
                if module == 'udh.app':
                    command.append('web')
                help_result = subprocess.run([*command, '--help'], cwd=REPO_ROOT, text=True, capture_output=True)
                self.assertEqual(help_result.returncode, 0, help_result.stderr)
                for flag in ('--enable-dependency-packages', '--git-dir', '--plan-gateway-backend', '--integrated-at-version',
                             '--integrated-at-manifest-sha256'):
                    self.assertIn(flag, help_result.stdout)
                invalid = subprocess.run([
                    *command, '--db', str(root / 'cli.sqlite'), '--store', str(root / 'trust'),
                    '--plan-gateway-backend', 'stub', '--integrated-at-version', 'sha256:' + 'a' * 64,
                ], cwd=REPO_ROOT, text=True, capture_output=True, timeout=5)
                self.assertEqual(invalid.returncode, 1, invalid.stderr)
                self.assertIn('Hash do manifesto integrado', invalid.stderr)

    def test_both_web_entrypoints_document_and_enforce_managed_local_git_flag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_path = root / 'mlg.sqlite'
            store_dir = root / 'trust'
            ws_dir = root / 'workspace'
            ws_dir.mkdir()
            (ws_dir / 'app.py').write_text('print("ok")\n', encoding='utf-8')
            git_dir = root / 'git'
            init_core_worktree(git_dir, ws_dir, initial_message='udh: cli mlg base')
            core = CoreService(SQLiteStore(db_path))
            core.initialize(schema_version=13)

            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(module=module):
                    command = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        command.append('web')
                    help_result = subprocess.run([*command, '--help'], cwd=REPO_ROOT, text=True, capture_output=True)
                    self.assertEqual(help_result.returncode, 0, help_result.stderr)
                    self.assertIn('--managed-local-git', help_result.stdout)

                    for extra in (
                        [],
                        ['--workspace', str(ws_dir)],
                        ['--git-dir', str(git_dir)],
                    ):
                        fail_res = subprocess.run(
                            [*command, '--db', str(db_path), '--store', str(store_dir), '--managed-local-git', *extra],
                            cwd=REPO_ROOT,
                            text=True,
                            capture_output=True,
                            timeout=5,
                        )
                        self.assertEqual(fail_res.returncode, 1, fail_res.stderr)

            query = f'spec_version=1&spec_sha256={"a" * 64}&approval_revision=1&plan_sha256={"b" * 64}'
            for enabled, expected_code in ((False, 'MANAGED_LOCAL_GIT_DISABLED'), (True, 'STATE_CONFLICT')):
                cmd = [
                    str(BIN_UDH), 'web',
                    '--db', str(db_path),
                    '--store', str(store_dir),
                    '--port', '0',
                    '--workspace', str(ws_dir),
                    '--git-dir', str(git_dir),
                ]
                if enabled:
                    cmd.append('--managed-local-git')
                proc = subprocess.Popen(
                    cmd,
                    cwd=REPO_ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    line = proc.stdout.readline()
                    match = _READY_URL_RE.search(line)
                    self.assertIsNotNone(match, f'URL não emitida: {line!r}')
                    port = int(match.group(1))
                    token = match.group(2)
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{port}/api/plans/p1/git?{query}',
                        headers={'X-UDH-Token': token},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as http_err:
                        urllib.request.urlopen(req, timeout=5)
                    self.assertEqual(http_err.exception.code, 409)
                    payload = json.loads(http_err.exception.read().decode('utf-8'))
                    self.assertEqual(payload['reason_code'], expected_code)
                    http_err.exception.close()
                    proc.send_signal(signal.SIGTERM)
                    _, err = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, f'stderr inesperado: {err}')
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=5)

    def test_both_web_entrypoints_wire_openrouter_free_plan_and_discovery_flags(self):
        from udh.execution.providers import ProviderCredentialStore

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_path = root / 'or-cli.sqlite'
            store_dir = root / 'trust'
            tools_dir = root / 'tools'
            tools_dir.mkdir()
            fake_openspec = tools_dir / 'openspec'
            fake_openspec.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            CoreService(SQLiteStore(db_path)).initialize(schema_version=13)

            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(module=module):
                    base_cmd = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        base_cmd.append('web')

                    help_res = subprocess.run([*base_cmd, '--help'], cwd=REPO_ROOT, text=True, capture_output=True)
                    self.assertEqual(help_res.returncode, 0, help_res.stderr)
                    self.assertIn('--plan-gateway-model', help_res.stdout)
                    self.assertIn('openrouter_free', help_res.stdout)

                    # Rejeições fail-closed antes de subir o servidor
                    for bad_args in (
                        ['--plan-gateway-model', 'acme/coder:free'],
                        ['--plan-gateway-backend', 'stub', '--plan-gateway-model', 'acme/coder:free'],
                        ['--plan-gateway-backend', 'openrouter_free', '--plan-gateway-model', 'openai/gpt-4o'],
                        ['--plan-gateway-backend', 'openrouter_free'],
                        ['--openspec-cli', str(fake_openspec), '--discovery-backend', 'openrouter_free',
                         '--discovery-model', 'openai/gpt-4o'],
                        ['--openspec-cli', str(fake_openspec), '--discovery-backend', 'openrouter_free',
                         '--discovery-model', 'acme/coder:free', '--discovery-port', '11434'],
                    ):
                        res = subprocess.run(
                            [*base_cmd, '--db', str(db_path), '--store', str(store_dir), *bad_args],
                            cwd=REPO_ROOT, text=True, capture_output=True, timeout=5,
                        )
                        self.assertEqual(res.returncode, 1, f'Esperado exit 1 para {module} {bad_args}: {res.stderr}')

            # Com default_model salvo no cofre B1.5, ambos os entrypoints encaminham provider_store e sobem limpos
            vault = ProviderCredentialStore(store_dir / 'credentials')
            vault.configure_provider('openrouter_free', {
                'api_key': 'SK_OR_CLI_SYNTHETIC_0123456789',
                'default_model': 'acme/vault-default:free',
            })
            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(startup_module=module):
                    cmd = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        cmd.append('web')
                    cmd.extend([
                        '--db', str(db_path),
                        '--store', str(store_dir),
                        '--port', '0',
                        '--openspec-cli', str(fake_openspec),
                        '--discovery-backend', 'openrouter_free',
                        '--plan-gateway-backend', 'openrouter_free',
                    ])
                    with subprocess.Popen(
                        cmd, cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    ) as proc:
                        try:
                            line = proc.stdout.readline()
                            self.assertIsNotNone(_READY_URL_RE.search(line), f'URL não emitida ({module}): {line!r}')
                            proc.send_signal(signal.SIGTERM)
                            _, err = proc.communicate(timeout=10)
                            self.assertEqual(proc.returncode, 0, f'stderr inesperado ({module}): {err}')
                        finally:
                            if proc.poll() is None:
                                proc.kill()
                                proc.communicate(timeout=5)

    def test_both_web_entrypoints_enforce_allow_paid_llm_double_optin(self):
        from udh.execution.providers import ProviderCredentialStore

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_path = root / 'paid-cli.sqlite'
            store_dir = root / 'trust'
            tools_dir = root / 'tools'
            tools_dir.mkdir()
            fake_openspec = tools_dir / 'openspec'
            fake_openspec.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            CoreService(SQLiteStore(db_path)).initialize(schema_version=13)

            vault = ProviderCredentialStore(store_dir / 'credentials')
            vault.configure_provider('openai', {
                'api_key': 'SK_OPENAI_CLI_SYNTH_012345',
                'default_model': 'gpt-4.1-mini',
                'allow_paid_usage': False,
            })

            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(module=module):
                    base_cmd = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        base_cmd.append('web')

                    help_res = subprocess.run([*base_cmd, '--help'], cwd=REPO_ROOT, text=True, capture_output=True)
                    self.assertEqual(help_res.returncode, 0, help_res.stderr)
                    self.assertIn('--allow-paid-llm', help_res.stdout)
                    for pid in ('openrouter', 'openai', 'anthropic', 'gemini'):
                        self.assertIn(pid, help_res.stdout)

                    # Sem --allow-paid-llm ou com allow_paid_usage=False falha fechado (exit 1)
                    for bad_args in (
                        ['--plan-gateway-backend', 'openai'],
                        ['--plan-gateway-backend', 'openai', '--allow-paid-llm'],
                        ['--openspec-cli', str(fake_openspec), '--discovery-backend', 'openai'],
                        ['--openspec-cli', str(fake_openspec), '--discovery-backend', 'openai', '--allow-paid-llm'],
                    ):
                        res = subprocess.run(
                            [*base_cmd, '--db', str(db_path), '--store', str(store_dir), *bad_args],
                            cwd=REPO_ROOT, text=True, capture_output=True, timeout=5,
                        )
                        self.assertEqual(res.returncode, 1, f'Esperado exit 1 para {module} {bad_args}: {res.stderr}')

            # Com duplo opt-in ativo (--allow-paid-llm + allow_paid_usage=True), ambos sobem limpos
            vault.configure_provider('openai', {'allow_paid_usage': True})
            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(startup_module=module):
                    cmd = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        cmd.append('web')
                    cmd.extend([
                        '--db', str(db_path),
                        '--store', str(store_dir),
                        '--port', '0',
                        '--allow-paid-llm',
                        '--openspec-cli', str(fake_openspec),
                        '--discovery-backend', 'openai',
                        '--plan-gateway-backend', 'openai',
                    ])
                    with subprocess.Popen(
                        cmd, cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    ) as proc:
                        try:
                            line = proc.stdout.readline()
                            self.assertIsNotNone(_READY_URL_RE.search(line), f'URL não emitida ({module}): {line!r}')
                            proc.send_signal(signal.SIGTERM)
                            _, err = proc.communicate(timeout=10)
                            self.assertEqual(proc.returncode, 0, f'stderr inesperado ({module}): {err}')
                        finally:
                            if proc.poll() is None:
                                proc.kill()
                                proc.communicate(timeout=5)

    def test_projects_root_cli_flag_mutual_exclusion_and_startup(self):
        with tempfile.TemporaryDirectory(prefix='udh-cli-proj-') as tmpdir:
            root = Path(tmpdir)
            projects_root = root / 'projects-root'
            projects_root.mkdir()
            db_path = root / 'single.sqlite'

            for module in ('udh.app', 'udh.web.server'):
                with self.subTest(module=module):
                    base_cmd = [sys.executable, '-m', module]
                    if module == 'udh.app':
                        base_cmd.append('web')

                    help_res = subprocess.run([*base_cmd, '--help'], cwd=REPO_ROOT, text=True, capture_output=True)
                    self.assertEqual(help_res.returncode, 0, help_res.stderr)
                    self.assertIn('--projects-root', help_res.stdout)

                    bad_res = subprocess.run(
                        [*base_cmd, '--projects-root', str(projects_root), '--db', str(db_path)],
                        cwd=REPO_ROOT, text=True, capture_output=True, timeout=5,
                    )
                    self.assertEqual(bad_res.returncode, 1)

            with subprocess.Popen(
                [sys.executable, '-m', 'udh.app', 'web', '--projects-root', str(projects_root), '--port', '0'],
                cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as proc:
                try:
                    line = proc.stdout.readline()
                    match = _READY_URL_RE.search(line)
                    self.assertIsNotNone(match, f'URL não emitida: {line!r}')
                    port, token = match.group(1), match.group(2)
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{port}/api/projects',
                        headers={'X-UDH-Token': token, 'Origin': f'http://127.0.0.1:{port}', 'Sec-Fetch-Site': 'same-origin'},
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        body = json.loads(resp.read().decode('utf-8'))
                        self.assertTrue(body['multi_project_enabled'])
                        self.assertEqual(body['total'], 1)
                    proc.send_signal(signal.SIGTERM)
                    _, err = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, err)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=5)

    def test_projects_root_with_discovery_backend_starts_without_disjoint_crash(self):
        with tempfile.TemporaryDirectory(prefix='udh-cli-proj-disc-') as tmpdir:
            root = Path(tmpdir)
            projects_root = root / 'projects-root'
            projects_root.mkdir()
            cli_dir = root / 'cli-bin'
            cli_dir.mkdir()
            fake_cli = cli_dir / 'openspec'
            fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_cli.chmod(0o755)
            with subprocess.Popen(
                [
                    sys.executable, '-m', 'udh.app', 'web',
                    '--projects-root', str(projects_root),
                    '--openspec-cli', str(fake_cli),
                    '--node-dir', str(cli_dir),
                    '--discovery-backend', 'opencode_zen_free',
                    '--discovery-model', 'demo-free',
                    '--port', '0',
                ],
                cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as proc:
                try:
                    line = proc.stdout.readline()
                    match = _READY_URL_RE.search(line)
                    if match is None:
                        _, err_out = proc.communicate(timeout=5)
                        self.fail(f'URL não emitida: {line!r} err={err_out!r}')
                    proc.send_signal(signal.SIGTERM)
                    _, err = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, err)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=5)

    def test_plan_gateway_max_calls_cli_bounds_and_backend_guards(self):
        res_ok = app_cli.parser().parse_args([
            'web', '--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '48',
        ])
        self.assertEqual(res_ok.plan_gateway_max_calls, 48)
        for bad_args in (
            ['web', '--plan-gateway-max-calls', '32'],
            ['web', '--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '0'],
            ['web', '--plan-gateway-backend', 'openrouter_free', '--plan-gateway-max-calls', '65'],
            ['web', '--plan-gateway-backend', 'openai', '--allow-paid-llm', '--plan-gateway-max-calls', '32'],
        ):
            with self.subTest(bad_args=bad_args):
                proc = subprocess.run(
                    [sys.executable, '-m', 'udh.app', *bad_args],
                    cwd=REPO_ROOT, text=True, capture_output=True, timeout=5,
                )
                self.assertEqual(proc.returncode, 1, proc.stderr)


if __name__ == '__main__':
    unittest.main()
