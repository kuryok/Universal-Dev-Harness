"""Testes de execução protegida persistente B3.8, SQLite v11 e isolamento de /data (Change 6 T3 / C6-03)."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from udh.core import migrations
from udh.core.domain import CoreError
from udh.execution.executor import TrustedExecutor
from udh.core.migrations import compute_purge_confirmation_sha256
from udh.delivery.preview import PreviewManager, UdsHttpResponse
from udh.delivery.protected_app import (
    MAX_DATA_SCAN_DEPTH,
    PROTECTED_DATA_LABEL,
    ProtectedAppError,
    ProtectedAppManager,
    ProtectedAppStore,
    ensure_and_validate_protected_data_root,
    validate_and_scan_protected_data_dir,
)
from udh.execution.runtime import (
    ArtifactImageManifest,
    ArtifactPreviewProcess,
    DEFAULT_ARTIFACT_MANIFEST_PATH,
    RuntimeIsolationError,
    RuntimeManager,
)
from udh.core.service import CoreService
from udh.delivery.smoke import SmokeCheck, SmokeRunner
from udh.core.store import SQLiteStore
from udh.core.transitions import AuthorizationError, ConflictError
from udh.core.trust_store import TrustStore


def _make_notes_app_source(version_label: str) -> str:
    return f"""import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ARTIFACT_DIR = Path(os.environ['UDH_ARTIFACT_DIR'])
DATA_DIR = Path(os.environ['UDH_DATA_DIR'])
DATA_FILE = DATA_DIR / 'notes.json'
VERSION = {version_label!r}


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

    def _send(self, status, body_bytes, content_type='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body_bytes)))
        self.send_header('Connection', 'close')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body_bytes)

    def do_GET(self):
        if self.path == '/health':
            self._send(200, b'OK')
            return
        if self.path == '/version':
            self._send(200, VERSION.encode('utf-8'))
            return
        if self.path == '/artifact-ro-check':
            try:
                (ARTIFACT_DIR / 'tamper.txt').write_text('hack', encoding='utf-8')
                self._send(500, b'WRITABLE_ARTIFACT_BUG')
            except OSError:
                self._send(200, b'ARTIFACT_RO_OK')
            return
        if self.path == '/api/notes':
            raw = json.dumps({{'notes': load_notes(), 'version': VERSION}}, ensure_ascii=False).encode('utf-8')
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
            raw = json.dumps({{'notes': items, 'version': VERSION}}, ensure_ascii=False).encode('utf-8')
            self._send(201, raw, 'application/json; charset=utf-8')
            return
        self._send(404, b'not found')


if __name__ == '__main__':
    host = os.environ.get('HOST', '127.0.0.1')
    port = int(os.environ.get('PORT', '8000'))
    HTTPServer((host, port), Handler).serve_forever()
"""


def _write_versioned_web_app(target_dir: Path, version_label: str) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / 'app.py').write_text(_make_notes_app_source(version_label), encoding='utf-8')
    (target_dir / 'README.txt').write_text(f'App Notas {version_label}.\n', encoding='utf-8')
    (target_dir / 'udh_app.json').write_text(
        json.dumps({
            'schema_version': 1,
            'app_type': 'web',
            'entrypoint': 'app.py',
            'ready_path': '/health',
            'docs_files': ['README.txt'],
        }, indent=2),
        encoding='utf-8',
    )


def _write_at_suite(target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / 'test_protected_notes.py').write_text(
        "import json\n"
        "from pathlib import Path\n"
        "import unittest\n\n"
        "class ProtectedNotesAT(unittest.TestCase):\n"
        "    def test_descriptor_and_files(self):\n"
        "        art = Path('/artifact')\n"
        "        desc = json.loads((art / 'udh_app.json').read_text(encoding='utf-8'))\n"
        "        self.assertEqual(desc['app_type'], 'web')\n"
        "        self.assertEqual(desc['entrypoint'], 'app.py')\n"
        "        self.assertTrue((art / 'app.py').is_file())\n"
        "        self.assertTrue((art / 'README.txt').is_file())\n",
        encoding='utf-8',
    )


def _trusted_smoke_checks(expected_version: str) -> tuple[SmokeCheck, ...]:
    return (
        SmokeCheck(name='version', method='GET', path='/version', expected_status=200, expected_substring=expected_version),
        SmokeCheck(
            name='create_note',
            method='POST',
            path='/api/notes',
            body='{"text":"smoke-demo"}',
            headers=(('Content-Type', 'application/json'),),
            expected_status=201,
            expected_substring='smoke-demo',
        ),
        SmokeCheck(
            name='read_after_restart',
            method='GET',
            path='/api/notes',
            expected_status=200,
            expected_substring='smoke-demo',
            after_restart=True,
        ),
    )


def _deliver_with_synthetic_trusted_evidences(
    core: CoreService,
    trust: TrustStore,
    *,
    src_dir: Path,
    tag: str,
    stack_profile: str = 'python3-stdlib-web-v1',
) -> tuple[str, str]:
    """Promove artefato e conclui entrega oficial DELIVERED sem depender de Podman (para testes unitários)."""
    run = core.create('notes-app', tag, f'req-create-{tag}', mode='STANDARD')
    core.start(run.run_id, 0, f'req-start-{tag}')
    promo = core.promote_run_artifact(
        run.run_id, f'req-promo-{tag}', src_dir, trust_store=trust, stack_profile=stack_profile,
    )
    digest = promo['artifact_manifest']['artifact_digest']

    at_report = {
        'schema_version': 1,
        'run_id': run.run_id,
        'request_id': f'req-at-{tag}',
        'kind': 'AT_RESULT',
        'verdict': 'PASS',
        'artifact_digest': digest,
    }
    at_path, at_sha = trust.save_evidence(run.run_id, f'req-at-{tag}', at_report)
    core.record_evidence(
        run.run_id,
        f'req-at-{tag}',
        kind='AT_RESULT',
        verdict='PASS',
        artifact_digest=digest,
        evidence_sha256=at_sha,
        collector_route='TRUSTED_EXECUTOR',
        summary_ref=str(at_path.relative_to(trust.root)),
        at_version='sha256:' + 'a' * 64,
    )

    smoke_report = {
        'schema_version': 1,
        'run_id': run.run_id,
        'request_id': f'req-smoke-{tag}',
        'kind': 'SMOKE_RESULT',
        'verdict': 'PASS',
        'artifact_digest': digest,
        'restart_verified': True,
    }
    sm_path, sm_sha = trust.save_evidence(run.run_id, f'req-smoke-{tag}', smoke_report)
    core.record_evidence(
        run.run_id,
        f'req-smoke-{tag}',
        kind='SMOKE_RESULT',
        verdict='PASS',
        artifact_digest=digest,
        evidence_sha256=sm_sha,
        collector_route='TRUSTED_EXECUTOR',
        summary_ref=str(sm_path.relative_to(trust.root)),
    )

    delivered = core.deliver_run(run.run_id, 1, f'req-deliver-{tag}', trust_store=trust)
    assert delivered['delivery']['delivery_stage'] == 'DELIVERED'
    return run.run_id, digest


def _upgrade_to_v11(core: CoreService) -> None:
    core.initialize(schema_version=4)
    for target in range(5, 12):
        core.migrate(target)


def _restore_tree_perms(root: Path) -> None:
    if not root.exists():
        return
    for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        cpath = Path(current)
        if not cpath.is_symlink():
            try:
                os.chmod(cpath, 0o700)
            except OSError:
                pass
        for d in dirnames:
            dp = cpath / d
            if not dp.is_symlink():
                try:
                    os.chmod(dp, 0o700)
                except OSError:
                    pass
        for f in filenames:
            fp = cpath / f
            if not fp.is_symlink():
                try:
                    os.chmod(fp, 0o600)
                except OSError:
                    pass


def _podman_ready_for_artifact() -> bool:
    if not DEFAULT_ARTIFACT_MANIFEST_PATH.is_file():
        return False
    try:
        rm = RuntimeManager()
        manifest = rm.load_artifact_manifest()
        rm.verify_image_present(manifest.image_ref)
        return True
    except (RuntimeIsolationError, OSError):
        return False


class _FakeProc:
    def __init__(self, *, container_name: str, data_dir: Path, ipc_dir: Path, running: bool = True):
        self.container_name = container_name
        self.data_dir = data_dir
        self.ipc_dir = ipc_dir
        self.preview_mode = 'protected'
        self.data_mount_options = ('rw', 'noexec', 'nosuid', 'nodev')
        self.data_mount_hardened = True
        self._running = running
        self.stop_calls = 0

    def is_running(self) -> bool:
        return self._running

    def stop(self) -> bool:
        self.stop_calls += 1
        self._running = False
        return True


class _StubProtectedRuntimeManager:
    def __init__(self):
        self.started_procs: list[_FakeProc] = []
        self.last_forbidden_rw_roots: tuple[Path, ...] = ()

    def start_artifact_preview(
        self,
        *,
        artifact_dir: Path,
        data_dir: Path,
        ipc_dir: Path,
        entrypoint: str,
        preview_mode: str = 'demo',
        limits=None,
        ready_timeout: float = 12.0,
        forbidden_rw_roots=(),
        harden_data_mount: bool = False,
        allow_mount_options_fallback: bool = True,
    ) -> _FakeProc:
        self.last_forbidden_rw_roots = tuple(Path(p) for p in forbidden_rw_roots)
        proc = _FakeProc(
            container_name=f'udh-artifact-prot-stub-{len(self.started_procs) + 1}',
            data_dir=Path(data_dir),
            ipc_dir=Path(ipc_dir),
        )
        self.started_procs.append(proc)
        return proc


class ProtectedAppMigrationsAndStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c6-t3a-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.data_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.core = CoreService(self.store)
        self.app_v1 = self.root / 'app_v1'
        _write_versioned_web_app(self.app_v1, 'v1')

    def tearDown(self):
        _restore_tree_perms(self.root)
        self.tmp.cleanup()

    def test_migrate_v10_to_v11_preserves_prior_versions_and_supports_doctor(self):
        self.core.initialize(schema_version=4)
        for target in range(5, 11):
            self.core.migrate(target)

        run_id, digest = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v1, tag='v1',
        )

        # Banco ainda em v10 deve falhar fechado nas operações protegidas sem migrar implicitamente
        mgr_pre = ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=_StubProtectedRuntimeManager(),
        )
        with self.assertRaises(ProtectedAppError) as ctx_v10:
            mgr_pre.install_app('notes', run_id=run_id, artifact_digest=digest, request_id='req-inst-v10')
        self.assertEqual(ctx_v10.exception.reason_code, 'PROTECTED_APP_SCHEMA_REQUIRED')
        self.assertFalse(ctx_v10.exception.explanation['allows_bypass'])

        # Contexto legado recusado em migrate(11)
        with self.assertRaises(AuthorizationError):
            self.core.migrate(11, context={'allowed_operations': ['MIGRATE_V11']})

        # Migração v10 -> v11 + replay idempotente
        res1 = self.core.migrate(11)
        self.assertEqual(res1, {'schema_version': 11, 'changed': True})
        res2 = self.core.migrate(11)
        self.assertEqual(res2, {'schema_version': 11, 'changed': False})

        # initialize(4), deep_check e doctor devem validar integralmente v11
        self.assertEqual(self.core.initialize(schema_version=4), 4)
        deep = self.store.deep_check()
        self.assertEqual(deep['schema_version'], 11)
        self.assertEqual(deep['runs_checked'], 1)
        doc = CoreService.doctor(db_path=self.db_path, store_dir=self.trust.root)
        db_check = next(c for c in doc['checks'] if c['id'] == 'database')
        self.assertEqual(db_check['status'], 'READY')
        self.assertEqual(db_check['details']['schema_version'], 11)

        # Downgrade recusado
        with self.assertRaises(CoreError):
            self.core.migrate(10)
        with self.assertRaises(CoreError):
            self.core.migrate(4)

        # Run anterior preservada intacta
        loaded_run = self.core.show(run_id)
        self.assertEqual(loaded_run.state, 'DONE')
        self.assertEqual(loaded_run.schema_version, 4)

    def test_check_v11_integrity_rejects_state_and_confirmation_tampering(self):
        _upgrade_to_v11(self.core)
        run_id, digest = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v1, tag='v1',
        )
        mgr = ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=_StubProtectedRuntimeManager(),
        )
        installed = mgr.install_app('notes', run_id=run_id, artifact_digest=digest, request_id='req-i1')
        mgr.remove_app('notes', expected_revision=1, request_id='req-r1')
        challenge = mgr.issue_data_purge_confirmation('notes')
        mgr.purge_app_data(
            'notes',
            expected_revision=challenge['expected_revision'],
            request_id='req-p1',
            confirmation_phrase=challenge['confirmation_phrase'],
            confirmation_sha256=challenge['confirmation_sha256'],
        )
        self.assertEqual(self.store.deep_check()['schema_version'], 11)

        def _check_corrupted(mutator):
            copy_db = self.root / 'tampered.db'
            shutil.copy2(self.db_path, copy_db)
            with closing(sqlite3.connect(copy_db)) as conn:
                conn.execute('PRAGMA foreign_keys = ON')
                mutator(conn)
                conn.commit()
            with self.assertRaises(CoreError):
                SQLiteStore(copy_db).deep_check()

        # 1. confirmation_sha256 forjado em PURGE_DATA
        _check_corrupted(
            lambda c: c.execute(
                "UPDATE protected_app_events SET confirmation_sha256 = ? WHERE operation = 'PURGE_DATA'",
                ('f' * 64,),
            )
        )
        # 2. data_volume_id divergente em evento
        _check_corrupted(
            lambda c: c.execute(
                "UPDATE protected_app_events SET data_volume_id = ? WHERE revision = 2",
                ('0' * 24,),
            )
        )
        # 3. run_id alterado em REMOVE_APP (quebra preservação de metadados)
        run2_id, _d2 = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v1, tag='v2-extra',
        )
        _check_corrupted(
            lambda c: c.execute(
                "UPDATE protected_app_events SET run_id = ? WHERE operation = 'REMOVE_APP'",
                (run2_id,),
            )
        )
        # 4. Transição impossível na cabeça vs eventos
        _check_corrupted(
            lambda c: c.execute(
                "UPDATE protected_apps SET status = 'INSTALLED', data_status = 'PRESENT' WHERE app_id = 'notes'"
            )
        )
        # 5. App sem eventos correspondentes
        _check_corrupted(
            lambda c: c.execute(
                'DELETE FROM protected_app_events WHERE app_id = ?',
                (installed['app_id'],),
            )
        )

    def test_idempotent_replay_and_conflicts_across_all_five_operations(self):
        _upgrade_to_v11(self.core)
        run1_id, d1 = _deliver_with_synthetic_trusted_evidences(self.core, self.trust, src_dir=self.app_v1, tag='v1')
        app_v2 = self.root / 'app_v2'
        _write_versioned_web_app(app_v2, 'v2')
        run2_id, d2 = _deliver_with_synthetic_trusted_evidences(self.core, self.trust, src_dir=app_v2, tag='v2')

        mgr = ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=_StubProtectedRuntimeManager(),
        )

        # INSTALL_APP + replay + conflitos
        r_inst = mgr.install_app('notes', run_id=run1_id, artifact_digest=d1, request_id='req-op-1')
        self.assertFalse(r_inst['replayed'])
        r_inst_rep = mgr.install_app('notes', run_id=run1_id, artifact_digest=d1, request_id='req-op-1')
        self.assertTrue(r_inst_rep['replayed'])
        with self.assertRaises(ConflictError):
            mgr.install_app('notes', run_id=run2_id, artifact_digest=d2, request_id='req-op-1')
        with self.assertRaises(ConflictError):
            mgr.install_app('notes', run_id=run1_id, artifact_digest=d1, request_id='req-op-1-other')

        # UPDATE_APP + replay + conflitos
        r_upd = mgr.update_app('notes', expected_revision=1, run_id=run2_id, artifact_digest=d2, request_id='req-op-2')
        self.assertFalse(r_upd['replayed'])
        self.assertEqual(r_upd['revision'], 2)
        r_upd_rep = mgr.update_app('notes', expected_revision=1, run_id=run2_id, artifact_digest=d2, request_id='req-op-2')
        self.assertTrue(r_upd_rep['replayed'])
        with self.assertRaises(ConflictError):
            mgr.update_app('notes', expected_revision=1, run_id=run1_id, artifact_digest=d1, request_id='req-op-2')
        with self.assertRaises(ConflictError):
            mgr.update_app('notes', expected_revision=2, run_id=run2_id, artifact_digest=d2, request_id='req-op-2')

        # REMOVE_APP + replay + conflitos
        r_rem = mgr.remove_app('notes', expected_revision=2, request_id='req-op-3')
        self.assertFalse(r_rem['replayed'])
        r_rem_rep = mgr.remove_app('notes', expected_revision=2, request_id='req-op-3')
        self.assertTrue(r_rem_rep['replayed'])
        with self.assertRaises(ConflictError):
            mgr.remove_app('notes', expected_revision=1, request_id='req-op-3')

        # REINSTALL_APP + replay + conflitos
        r_reinst = mgr.reinstall_app(
            'notes', expected_revision=3, run_id=run2_id, artifact_digest=d2, request_id='req-op-4',
        )
        self.assertFalse(r_reinst['replayed'])
        r_reinst_rep = mgr.reinstall_app(
            'notes', expected_revision=3, run_id=run2_id, artifact_digest=d2, request_id='req-op-4',
        )
        self.assertTrue(r_reinst_rep['replayed'])
        with self.assertRaises(ConflictError):
            mgr.reinstall_app('notes', expected_revision=3, run_id=run1_id, artifact_digest=d1, request_id='req-op-4')

        # REMOVE_APP novamente e PURGE_DATA + replay + conflitos (incluindo confirmation_phrase inválida/None)
        mgr.remove_app('notes', expected_revision=4, request_id='req-op-5')
        ch = mgr.issue_data_purge_confirmation('notes')
        r_purge = mgr.purge_app_data(
            'notes',
            expected_revision=5,
            request_id='req-op-6',
            confirmation_phrase=ch['confirmation_phrase'],
            confirmation_sha256=ch['confirmation_sha256'],
        )
        self.assertFalse(r_purge['replayed'])
        r_purge_rep = mgr.purge_app_data(
            'notes',
            expected_revision=5,
            request_id='req-op-6',
            confirmation_phrase=ch['confirmation_phrase'],
            confirmation_sha256=ch['confirmation_sha256'],
        )
        self.assertTrue(r_purge_rep['replayed'])
        for bad_phrase, bad_sha in (
            ('WRONG', ch['confirmation_sha256']),
            (None, ch['confirmation_sha256']),
            (ch['confirmation_phrase'], '0' * 64),
            (ch['confirmation_phrase'], None),
        ):
            with self.assertRaises(ConflictError):
                mgr.purge_app_data(
                    'notes',
                    expected_revision=5,
                    request_id='req-op-6',
                    confirmation_phrase=bad_phrase,
                    confirmation_sha256=bad_sha,
                )


class ProtectedAppIsolationAndRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c6-t3b-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.data_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.core = CoreService(self.store)
        _upgrade_to_v11(self.core)
        self.app_v1 = self.root / 'app_v1'
        _write_versioned_web_app(self.app_v1, 'v1')

    def tearDown(self):
        _restore_tree_perms(self.root)
        self.tmp.cleanup()

    def test_protected_data_root_creation_permissions_symlink_and_domain_disjoint(self):
        # 1. Criação quando inexistente com 0700 + layout irmão válido
        validated = ensure_and_validate_protected_data_root(
            self.data_root, trust_store=self.trust, db_path=self.db_path,
        )
        self.assertTrue(validated.is_dir())
        self.assertEqual(os.stat(validated).st_mode & 0o777, 0o700)

        # 2. Pré-existente com 0755 deve falhar SEM chmod silencioso
        open_dir = self.root / 'open_data_root'
        open_dir.mkdir(mode=0o755)
        os.chmod(open_dir, 0o755)
        with self.assertRaises(ProtectedAppError) as ctx_open:
            ensure_and_validate_protected_data_root(open_dir, trust_store=self.trust, db_path=self.db_path)
        self.assertEqual(ctx_open.exception.reason_code, 'DATA_ROOT_PERMISSIONS_TOO_OPEN')
        self.assertFalse(ctx_open.exception.explanation['allows_bypass'])
        self.assertEqual(os.stat(open_dir).st_mode & 0o777, 0o755)

        # 3. Symlink proibido
        sym_dir = self.root / 'sym_data_root'
        sym_dir.symlink_to(validated)
        with self.assertRaises(ProtectedAppError) as ctx_sym:
            ensure_and_validate_protected_data_root(sym_dir, trust_store=self.trust, db_path=self.db_path)
        self.assertEqual(ctx_sym.exception.reason_code, 'DATA_ROOT_SYMLINK_FORBIDDEN')

        # 4. Sobreposição com TrustStore ou contendo store.path
        overlap_ts = self.trust.root / 'sub'
        with self.assertRaises(ProtectedAppError) as ctx_ts:
            ensure_and_validate_protected_data_root(overlap_ts, trust_store=self.trust, db_path=self.db_path)
        self.assertEqual(ctx_ts.exception.reason_code, 'DATA_ROOT_DOMAIN_OVERLAP')

        with self.assertRaises(ProtectedAppError) as ctx_db:
            ensure_and_validate_protected_data_root(self.root, trust_store=self.trust, db_path=self.db_path)
        self.assertEqual(ctx_db.exception.reason_code, 'DATA_ROOT_DOMAIN_OVERLAP')

    def test_validate_and_scan_blocks_symlink_fifo_hardlink_chmod000_and_depth(self):
        ensure_and_validate_protected_data_root(self.data_root, trust_store=self.trust, db_path=self.db_path)
        vol_id = 'a' * 24
        vol_dir = self.data_root / vol_id
        vol_dir.mkdir(mode=0o700)
        os.chmod(vol_dir, 0o700)

        # Limpo passa
        clean = validate_and_scan_protected_data_dir(self.data_root, vol_id)
        self.assertEqual(clean['files_count'], 0)

        # 1. Symlink dentro de /data
        outside = self.root / 'outside.txt'
        outside.write_text('secret', encoding='utf-8')
        link = vol_dir / 'escape'
        link.symlink_to(outside)
        with self.assertRaises(ProtectedAppError) as ctx_s:
            validate_and_scan_protected_data_dir(self.data_root, vol_id)
        self.assertEqual(ctx_s.exception.reason_code, 'DATA_VOLUME_SYMLINK_DETECTED')
        self.assertFalse(ctx_s.exception.explanation['allows_bypass'])
        link.unlink()

        # 2. FIFO (arquivo especial)
        fifo = vol_dir / 'pipe'
        os.mkfifo(fifo)
        with self.assertRaises(ProtectedAppError) as ctx_f:
            validate_and_scan_protected_data_dir(self.data_root, vol_id)
        self.assertEqual(ctx_f.exception.reason_code, 'DATA_VOLUME_SPECIAL_FILE_DETECTED')
        fifo.unlink()

        # 3. Hardlink
        hl = vol_dir / 'hard'
        os.link(outside, hl)
        with self.assertRaises(ProtectedAppError) as ctx_h:
            validate_and_scan_protected_data_dir(self.data_root, vol_id)
        self.assertEqual(ctx_h.exception.reason_code, 'DATA_VOLUME_HARDLINK_DETECTED')
        hl.unlink()

        # 4. chmod 000 em subdiretório
        locked = vol_dir / 'locked'
        locked.mkdir()
        (locked / 'x.txt').write_text('x', encoding='utf-8')
        os.chmod(locked, 0o000)
        try:
            with self.assertRaises(ProtectedAppError) as ctx_l:
                validate_and_scan_protected_data_dir(self.data_root, vol_id)
            self.assertEqual(ctx_l.exception.reason_code, 'DATA_VOLUME_UNREADABLE_OR_TAMPERED')
            self.assertFalse(ctx_l.exception.explanation['allows_bypass'])
        finally:
            os.chmod(locked, 0o700)
            shutil.rmtree(locked)

        # 5. Profundidade > MAX_DATA_SCAN_DEPTH
        cur = vol_dir
        for i in range(MAX_DATA_SCAN_DEPTH + 2):
            cur = cur / f'd{i}'
            cur.mkdir()
        with self.assertRaises(ProtectedAppError) as ctx_d:
            validate_and_scan_protected_data_dir(self.data_root, vol_id)
        self.assertEqual(ctx_d.exception.reason_code, 'DATA_VOLUME_SCAN_LIMIT_EXCEEDED')

    def test_delivered_precondition_and_stack_profile_enforced(self):
        # Run apenas IMPLEMENTED (não DELIVERED) deve falhar fechado
        run_impl = self.core.create('notes', '1', 'req-imp-1', mode='STANDARD')
        self.core.start(run_impl.run_id, 0, 'req-imp-s1')
        promo = self.core.promote_run_artifact(run_impl.run_id, 'req-imp-p1', self.app_v1, trust_store=self.trust)
        digest_impl = promo['artifact_manifest']['artifact_digest']

        mgr = ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=_StubProtectedRuntimeManager(),
        )
        with self.assertRaises(ProtectedAppError) as ctx_nd:
            mgr.install_app('notes', run_id=run_impl.run_id, artifact_digest=digest_impl, request_id='req-nd-1')
        self.assertEqual(ctx_nd.exception.reason_code, 'ARTIFACT_NOT_DELIVERED')
        self.assertFalse(ctx_nd.exception.explanation['allows_bypass'])

        # Run DELIVERED, mas stack_profile divergente deve falhar fechado
        run_ok, d_ok = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v1, tag='ok', stack_profile='python3-stdlib-web-v1',
        )
        with self.assertRaises(ProtectedAppError) as ctx_sp:
            mgr.install_app(
                'notes',
                run_id=run_ok,
                artifact_digest=d_ok,
                request_id='req-sp-1',
                stack_profile='node-express-v1',
            )
        self.assertEqual(ctx_sp.exception.reason_code, 'STACK_PROFILE_MISMATCH')

    def test_runtime_start_artifact_preview_hardening_fallback_and_strict_mode(self):
        rm = RuntimeManager()
        art_dir = self.root / 'art'
        data_dir = self.root / 'data'
        ipc_dir = self.root / 'ipc'
        for d in (art_dir, data_dir, ipc_dir):
            d.mkdir()
        (art_dir / 'app.py').write_text('print("ok")\n', encoding='utf-8')
        manifest = ArtifactImageManifest(
            schema_version=1,
            profile='artifact',
            stack_profile='python3-stdlib-web-v1',
            image_repository='localhost/udh-runtime-artifact',
            image_tag='test',
            image_digest='sha256:' + 'e' * 64,
            image_ref='localhost/udh-runtime-artifact@sha256:' + 'e' * 64,
            at_runner_path='/opt/udh/at_runner.py',
            at_runner_sha256='a' * 64,
            preview_bridge_path='/opt/udh/preview_bridge.py',
            preview_bridge_sha256='b' * 64,
        )

        # 1. Rejeita symlink em data_dir
        sym_data = self.root / 'sym_data'
        sym_data.symlink_to(data_dir)
        with self.assertRaises(RuntimeIsolationError) as ctx_sym:
            rm.start_artifact_preview(
                artifact_dir=art_dir, data_dir=sym_data, ipc_dir=ipc_dir,
                entrypoint='app.py', preview_mode='protected',
            )
        self.assertIn('SYMLINK_FORBIDDEN', str(ctx_sym.exception))

        # 2. Sucesso com noexec/nosuid/nodev confirmados via podman inspect (RW=True separado de Options)
        (ipc_dir / 'preview.sock').write_text('stub', encoding='utf-8')

        class _ProcRes:
            def __init__(self, rc, stdout='', stderr=''):
                self.returncode = rc
                self.stdout = stdout
                self.stderr = stderr

        with patch.object(rm, 'load_artifact_manifest', return_value=manifest), \
             patch.object(rm, 'verify_image_present', return_value={}), \
             patch('udh.execution.runtime.subprocess.run') as mock_run:
            inspect_json = json.dumps([{
                'Mounts': [{'Destination': '/data', 'Options': ['rbind', 'noexec', 'nosuid', 'nodev'], 'RW': True}],
            }])
            mock_run.side_effect = [
                _ProcRes(0),  # create
                _ProcRes(0),  # start
                _ProcRes(0, stdout=inspect_json),  # inspect
            ]
            proc = rm.start_artifact_preview(
                artifact_dir=art_dir, data_dir=data_dir, ipc_dir=ipc_dir,
                entrypoint='app.py', preview_mode='protected', harden_data_mount=True,
                allow_mount_options_fallback=False,
            )
            self.assertTrue(proc.data_mount_hardened)
            self.assertEqual(proc.preview_mode, 'protected')
            self.assertIn('noexec', proc.data_mount_options)
            self.assertIn('rw', proc.data_mount_options)
            create_cmd = mock_run.call_args_list[0].args[0]
            self.assertIn(f'{data_dir.resolve()}:/data:rw,noexec,nosuid,nodev', create_cmd)

        # 3. Fallback restritivo quando host rejeita mount option
        with patch.object(rm, 'load_artifact_manifest', return_value=manifest), \
             patch.object(rm, 'verify_image_present', return_value={}), \
             patch('udh.execution.runtime.subprocess.run') as mock_run:
            mock_run.side_effect = [
                _ProcRes(125, stderr='Error: invalid mount option noexec'),  # create 1 falha por opção
                _ProcRes(0),  # create 2 fallback
                _ProcRes(0),  # start 2
            ]
            proc_fb = rm.start_artifact_preview(
                artifact_dir=art_dir, data_dir=data_dir, ipc_dir=ipc_dir,
                entrypoint='app.py', preview_mode='protected', harden_data_mount=True,
                allow_mount_options_fallback=True,
            )
            self.assertFalse(proc_fb.data_mount_hardened)
            self.assertEqual(proc_fb.data_mount_options, ('rw',))

        # 4. Erro NÃO relacionado a mount option NÃO faz fallback
        with patch.object(rm, 'load_artifact_manifest', return_value=manifest), \
             patch.object(rm, 'verify_image_present', return_value={}), \
             patch('udh.execution.runtime.subprocess.run') as mock_run:
            mock_run.side_effect = [
                _ProcRes(125, stderr='Error: image manifest corrupted'),
            ]
            with self.assertRaises(RuntimeIsolationError):
                rm.start_artifact_preview(
                    artifact_dir=art_dir, data_dir=data_dir, ipc_dir=ipc_dir,
                    entrypoint='app.py', preview_mode='protected', harden_data_mount=True,
                    allow_mount_options_fallback=True,
                )
            self.assertEqual(mock_run.call_count, 1)

        # 5. allow_mount_options_fallback=False falha fechado se inspect não confirmar noexec/nosuid/nodev
        with patch.object(rm, 'load_artifact_manifest', return_value=manifest), \
             patch.object(rm, 'verify_image_present', return_value={}), \
             patch('udh.execution.runtime.subprocess.run') as mock_run:
            bad_inspect = json.dumps([{'Mounts': [{'Destination': '/data', 'Options': ['rbind'], 'RW': True}]}])
            mock_run.side_effect = [
                _ProcRes(0),  # create
                _ProcRes(0),  # start
                _ProcRes(0, stdout=bad_inspect),  # inspect sem noexec
                _ProcRes(0),  # stop
                _ProcRes(0),  # rm
                _ProcRes(1),  # exists
            ]
            with self.assertRaises(RuntimeIsolationError) as ctx_strict:
                rm.start_artifact_preview(
                    artifact_dir=art_dir, data_dir=data_dir, ipc_dir=ipc_dir,
                    entrypoint='app.py', preview_mode='protected', harden_data_mount=True,
                    allow_mount_options_fallback=False,
                )
            self.assertIn('DATA_MOUNT_HARDENING_FAILED', str(ctx_strict.exception))


class ProtectedAppLifecycleAndPurgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c6-t3c-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.data_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.core = CoreService(self.store)
        _upgrade_to_v11(self.core)

        self.app_v1 = self.root / 'app_v1'
        self.app_v2 = self.root / 'app_v2'
        _write_versioned_web_app(self.app_v1, 'v1')
        _write_versioned_web_app(self.app_v2, 'v2')
        self.run1_id, self.d1 = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v1, tag='v1',
        )
        self.run2_id, self.d2 = _deliver_with_synthetic_trusted_evidences(
            self.core, self.trust, src_dir=self.app_v2, tag='v2',
        )
        self.stub_rm = _StubProtectedRuntimeManager()

    def tearDown(self):
        _restore_tree_perms(self.root)
        self.tmp.cleanup()

    def test_invalid_update_or_remove_does_not_stop_active_container(self):
        with ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=self.stub_rm,
            require_isolated_netns=False,
        ) as mgr:
            mgr.install_app('notes', run_id=self.run1_id, artifact_digest=self.d1, request_id='req-i1')
            with patch('udh.delivery.protected_app.uds_http_request', return_value=UdsHttpResponse(200, 'OK', (), b'OK')):
                started = mgr.start_app('notes')
            self.assertTrue(started['running'])
            self.assertIn(self.trust.root, self.stub_rm.last_forbidden_rw_roots)
            self.assertIn(self.db_path.resolve(), self.stub_rm.last_forbidden_rw_roots)
            proc = self.stub_rm.started_procs[-1]

            # 1. update_app com revisão obsoleta / conflito / run não-DELIVERED não derruba o contêiner
            with self.assertRaises(ConflictError):
                mgr.update_app(
                    'notes', expected_revision=99, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-u-bad1',
                )
            with self.assertRaises(ConflictError):
                mgr.update_app(
                    'notes', expected_revision=1, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-i1',
                )
            bad_run = self.core.create('notes', 'v3', 'req-v3-c', mode='STANDARD')
            self.core.start(bad_run.run_id, 0, 'req-v3-s')
            bad_promo = self.core.promote_run_artifact(bad_run.run_id, 'req-v3-p', self.app_v2, trust_store=self.trust)
            with self.assertRaises(ProtectedAppError):
                mgr.update_app(
                    'notes',
                    expected_revision=1,
                    run_id=bad_run.run_id,
                    artifact_digest=bad_promo['artifact_manifest']['artifact_digest'],
                    request_id='req-u-bad2',
                )
            self.assertTrue(proc.is_running())
            self.assertEqual(proc.stop_calls, 0)

            # 2. remove_app com revisão obsoleta / conflito não derruba o contêiner
            with self.assertRaises(ConflictError):
                mgr.remove_app('notes', expected_revision=99, request_id='req-r-bad1')
            with self.assertRaises(ConflictError):
                mgr.remove_app('notes', expected_revision=1, request_id='req-i1')
            self.assertTrue(proc.is_running())
            self.assertEqual(proc.stop_calls, 0)

            # 3. update_app válido para v1, preserva /data e deixa running=False até start_app explícito
            upd = mgr.update_app(
                'notes', expected_revision=1, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-u-ok',
            )
            self.assertFalse(proc.is_running())
            self.assertFalse(upd['running'])
            self.assertEqual(upd['revision'], 2)
            self.assertEqual(upd['data_label'], PROTECTED_DATA_LABEL)

    def test_remove_preserves_data_reinstall_reattaches_and_purge_safe_against_chmod000_and_symlink(self):
        sentinel = self.root / 'external_sentinel.txt'
        sentinel.write_text('NAO_APAGAR', encoding='utf-8')

        with ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=self.stub_rm,
            require_isolated_netns=False,
        ) as mgr:
            inst = mgr.install_app('notes', run_id=self.run1_id, artifact_digest=self.d1, request_id='req-i1')
            vol_dir = self.data_root / inst['data_volume_id']
            user_file = vol_dir / 'user_notes.json'
            user_file.write_text('["dado-precioso"]', encoding='utf-8')

            # Purga bloqueada enquanto INSTALLED
            with self.assertRaises(ProtectedAppError) as ctx_inst:
                mgr.issue_data_purge_confirmation('notes')
            self.assertEqual(ctx_inst.exception.reason_code, 'APP_MUST_BE_REMOVED_BEFORE_PURGE')
            with self.assertRaises(ProtectedAppError) as ctx_p1:
                mgr.purge_app_data(
                    'notes', expected_revision=1, request_id='req-p-early',
                    confirmation_phrase='x', confirmation_sha256='0' * 64,
                )
            self.assertEqual(ctx_p1.exception.reason_code, 'APP_MUST_BE_REMOVED_BEFORE_PURGE')

            # Remoção preserva /data e bloqueia start_app
            rem = mgr.remove_app('notes', expected_revision=1, request_id='req-r1')
            self.assertTrue(rem['data_preserved'])
            self.assertTrue(user_file.is_file())
            with self.assertRaises(ProtectedAppError) as ctx_st:
                mgr.start_app('notes')
            self.assertEqual(ctx_st.exception.reason_code, 'PROTECTED_APP_REMOVED')

            # Reinstalação reanexa o mesmo volume preservando dados
            reinst = mgr.reinstall_app(
                'notes', expected_revision=2, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-re1',
            )
            self.assertEqual(reinst['data_volume_id'], inst['data_volume_id'])
            self.assertEqual(user_file.read_text(encoding='utf-8'), '["dado-precioso"]')

            # Remover novamente para testar purga
            mgr.remove_app('notes', expected_revision=3, request_id='req-r2')

            # Sem confirmação / confirmação errada / request_id conflitante não apagam /data
            with self.assertRaises(ProtectedAppError) as ctx_req:
                mgr.purge_app_data(
                    'notes', expected_revision=4, request_id='req-p-missing',
                    confirmation_phrase='', confirmation_sha256='',
                )
            self.assertEqual(ctx_req.exception.reason_code, 'DATA_PURGE_CONFIRMATION_REQUIRED')
            with self.assertRaises(ProtectedAppError) as ctx_mis:
                mgr.purge_app_data(
                    'notes', expected_revision=4, request_id='req-p-wrong',
                    confirmation_phrase='DELETE-USER-DATA:notes:wrong', confirmation_sha256='0' * 64,
                )
            self.assertEqual(ctx_mis.exception.reason_code, 'DATA_PURGE_CONFIRMATION_MISMATCH')
            with self.assertRaises(ConflictError):
                mgr.purge_app_data(
                    'notes', expected_revision=4, request_id='req-i1',
                    confirmation_phrase='x', confirmation_sha256='y',
                )
            self.assertTrue(user_file.is_file())

            # Planta armadilhas adversariais dentro de /data antes da purga autorizada:
            # 1) symlink apontando para arquivo sentinela externo
            # 2) subdiretório com arquivo protegido por chmod 000
            (vol_dir / 'evil_link_dir').symlink_to(self.root)
            (vol_dir / 'evil_link_file').symlink_to(sentinel)
            trap_dir = vol_dir / 'trap_chmod000'
            trap_dir.mkdir()
            (trap_dir / 'nested.txt').write_text('preso', encoding='utf-8')
            os.chmod(trap_dir, 0o000)

            ch = mgr.issue_data_purge_confirmation('notes')
            purged = mgr.purge_app_data(
                'notes',
                expected_revision=ch['expected_revision'],
                request_id='req-purge-ok',
                confirmation_phrase=ch['confirmation_phrase'],
                confirmation_sha256=ch['confirmation_sha256'],
            )
            self.assertTrue(purged['data_purged'])
            self.assertFalse(purged['data_dir_exists'])
            self.assertFalse(vol_dir.exists())
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'NAO_APAGAR')

            # Estado ('REMOVED', 'PURGED') é terminal irreversível
            for fn in (
                lambda: mgr.start_app('notes'),
                lambda: mgr.issue_data_purge_confirmation('notes'),
                lambda: mgr.remove_app('notes', expected_revision=5, request_id='req-after-1'),
                lambda: mgr.update_app('notes', expected_revision=5, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-after-2'),
                lambda: mgr.reinstall_app('notes', expected_revision=5, run_id=self.run2_id, artifact_digest=self.d2, request_id='req-after-3'),
                lambda: mgr.purge_app_data('notes', expected_revision=5, request_id='req-after-4', confirmation_phrase='x', confirmation_sha256='y'),
            ):
                with self.assertRaises(ProtectedAppError) as ctx_term:
                    fn()
                self.assertEqual(ctx_term.exception.reason_code, 'APP_DATA_ALREADY_PURGED')
            with self.assertRaises(ConflictError):
                mgr.install_app('notes', run_id=self.run1_id, artifact_digest=self.d1, request_id='req-after-5')


@unittest.skipUnless(_podman_ready_for_artifact(), 'Podman rootless ou imagem artifact-only indisponível')
class ProtectedAppPodmanE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c6-t3d-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'core.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.data_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.core = CoreService(self.store)
        _upgrade_to_v11(self.core)
        self.rm = RuntimeManager()

        self.at_src = self.root / 'at_src'
        _write_at_suite(self.at_src)
        self.at_manifest = self.trust.seal_at_suite(self.at_src, scenarios=('app-notas-protegido',))

    def tearDown(self):
        _restore_tree_perms(self.root)
        self.tmp.cleanup()

    def _deliver_real(self, version_label: str) -> tuple[str, str]:
        src = self.root / f'src_{version_label}'
        _write_versioned_web_app(src, version_label)
        run = self.core.create('notes-e2e', version_label, f'req-e2e-create-{version_label}', mode='STANDARD')
        self.core.start(run.run_id, 0, f'req-e2e-start-{version_label}')
        promo = self.core.promote_run_artifact(
            run.run_id, f'req-e2e-promo-{version_label}', src, trust_store=self.trust,
        )
        digest = promo['artifact_manifest']['artifact_digest']

        executor = TrustedExecutor(core_service=self.core, trust_store=self.trust, runtime_manager=self.rm)
        at_res = executor.verify_run(
            run.run_id,
            request_id=f'req-e2e-at-{version_label}',
            artifact_digest=digest,
            at_version=self.at_manifest['at_version'],
            use_artifact_image=True,
        )
        self.assertEqual(at_res['report']['verdict'], 'PASS', at_res['report'])

        smoke_runner = SmokeRunner(core_service=self.core, trust_store=self.trust, runtime_manager=self.rm)
        smoke_res = smoke_runner.run_smoke(
            run.run_id,
            request_id=f'req-e2e-smoke-{version_label}',
            artifact_digest=digest,
            smoke_checks=_trusted_smoke_checks(version_label),
        )
        self.assertEqual(smoke_res['report']['verdict'], 'PASS', smoke_res['report'])
        self.assertTrue(smoke_res['report']['restart_verified'])

        delivered = self.core.deliver_run(run.run_id, 1, f'req-e2e-deliver-{version_label}', trust_store=self.trust)
        self.assertEqual(delivered['delivery']['delivery_stage'], 'DELIVERED')
        return run.run_id, digest

    def test_e2e_protected_execution_persistence_update_remove_reinstall_and_purge(self):
        run1_id, d1 = self._deliver_real('v1')
        run2_id, d2 = self._deliver_real('v2')

        with ProtectedAppManager(
            core_service=self.core,
            trust_store=self.trust,
            data_root=self.data_root,
            runtime_manager=self.rm,
        ) as mgr1:
            inst = mgr1.install_app('notas-pessoais', run_id=run1_id, artifact_digest=d1, request_id='req-e2e-inst')
            vol_dir = self.data_root / inst['data_volume_id']

            st1 = mgr1.start_app('notas-pessoais')
            self.assertTrue(st1['running'])
            self.assertEqual(st1['preview_mode'], 'protected')
            self.assertIn('rw', st1['data_mount_options'])
            if st1['data_mount_hardened']:
                self.assertTrue({'noexec', 'nosuid', 'nodev'}.issubset(set(st1['data_mount_options'])))

            # /artifact deve ser somente leitura dentro do contêiner
            ro_resp = mgr1.request_app('notas-pessoais', method='GET', path='/artifact-ro-check')
            self.assertEqual(ro_resp.status, 200)
            self.assertEqual(ro_resp.body, b'ARTIFACT_RO_OK')

            # Grava nota do usuário no volume persistente /data
            post_resp = mgr1.request_app(
                'notas-pessoais',
                method='POST',
                path='/api/notes',
                headers=(('Content-Type', 'application/json'),),
                body=b'{"text":"nota-protegida-v1"}',
            )
            self.assertEqual(post_resp.status, 201)

            # Preview descartável B3.6(e) não enxerga dados do usuário (volume separado)
            pm = PreviewManager(trust_store=self.trust, runtime_manager=self.rm)
            try:
                prev = pm.start_preview(run_id=run1_id, artifact_digest=d1)
                prev_sess = pm.get_session(prev['preview_id'])
                prev_notes = pm.proxy_request(
                    prev_sess,
                    method='GET',
                    path='/api/notes',
                    headers=(),
                    body=b'',
                    ui_token='ui-tok',
                    preview_origin=f"http://{prev['hostname']}:8080",
                    ui_origin='http://127.0.0.1:8080',
                )
                self.assertEqual(json.loads(prev_notes.body.decode('utf-8'))['notes'], [])
            finally:
                pm.stop_all()

            # Reinício de contêiner preserva /data
            mgr1.restart_app('notas-pessoais')
            notes_after_restart = json.loads(
                mgr1.request_app('notas-pessoais', method='GET', path='/api/notes').body.decode('utf-8')
            )
            self.assertEqual(notes_after_restart['notes'], ['nota-protegida-v1'])
            self.assertEqual(notes_after_restart['version'], 'v1')

        # Simula reinício do processo Core (nova instância de ProtectedAppManager sobre mesmo SQLite + data_root)
        with ProtectedAppManager(
            core_service=CoreService(SQLiteStore(self.db_path)),
            trust_store=TrustStore(self.trust.root),
            data_root=self.data_root,
            runtime_manager=self.rm,
        ) as mgr2:
            mgr2.start_app('notas-pessoais')
            notes_reopened = json.loads(
                mgr2.request_app('notas-pessoais', method='GET', path='/api/notes').body.decode('utf-8')
            )
            self.assertEqual(notes_reopened['notes'], ['nota-protegida-v1'])

            # Atualização para v2 preserva dados de v1 e deixa app parado até start_app
            upd = mgr2.update_app(
                'notas-pessoais',
                expected_revision=1,
                run_id=run2_id,
                artifact_digest=d2,
                request_id='req-e2e-upd-v2',
            )
            self.assertFalse(upd['running'])
            mgr2.start_app('notas-pessoais')
            v2_notes = json.loads(
                mgr2.request_app('notas-pessoais', method='GET', path='/api/notes').body.decode('utf-8')
            )
            self.assertEqual(v2_notes['version'], 'v2')
            self.assertEqual(v2_notes['notes'], ['nota-protegida-v1'])

            # Remoção preserva dados; reinstalação reanexa preservando dados
            rem = mgr2.remove_app('notas-pessoais', expected_revision=2, request_id='req-e2e-rem1')
            self.assertTrue(rem['data_dir_exists'])
            self.assertTrue((vol_dir / 'notes.json').is_file())

            mgr2.reinstall_app(
                'notas-pessoais',
                expected_revision=3,
                run_id=run2_id,
                artifact_digest=d2,
                request_id='req-e2e-reinst',
            )
            mgr2.start_app('notas-pessoais')
            reinst_notes = json.loads(
                mgr2.request_app('notas-pessoais', method='GET', path='/api/notes').body.decode('utf-8')
            )
            self.assertEqual(reinst_notes['notes'], ['nota-protegida-v1'])

            # Remoção + purga somente com confirmação explícita
            mgr2.remove_app('notas-pessoais', expected_revision=4, request_id='req-e2e-rem2')
            ch = mgr2.issue_data_purge_confirmation('notas-pessoais')
            purged = mgr2.purge_app_data(
                'notas-pessoais',
                expected_revision=ch['expected_revision'],
                request_id='req-e2e-purge',
                confirmation_phrase=ch['confirmation_phrase'],
                confirmation_sha256=ch['confirmation_sha256'],
            )
            self.assertTrue(purged['data_purged'])
            self.assertFalse(vol_dir.exists())
            self.assertEqual(self.store.deep_check()['schema_version'], 11)


if __name__ == '__main__':
    unittest.main()
