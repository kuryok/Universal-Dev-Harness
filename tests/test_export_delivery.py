"""Testes de exportação verificada B3.9, guia ADR-028 e DELIVERED/STALE por modalidade (Change 6 T4 / C6-04)."""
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
from udh.execution.doctor import run_doctor
from udh.core.domain import CoreError
from udh.delivery.export_delivery import (
    EXPORT_SECURITY_NOTICE,
    DeliveryModalityManager,
    ExportDeliveryError,
    compute_exported_environment_fingerprint_sha256,
    compute_protected_environment_fingerprint_sha256,
    compute_stack_profile_sha256,
    normalize_unverified_integrations,
    run_standalone_export_smoke,
    verify_export_bundle,
)
from udh.delivery.protected_app import ProtectedAppManager
from udh.core.service import CoreService
from udh.delivery.smoke import SmokeCheck, smoke_spec_sha256
from udh.core.store import SQLiteStore
from udh.core.transitions import AuthorizationError, ConflictError
from udh.core.trust_store import TrustStore

_IMAGE_DIGEST = 'sha256:' + ('a' * 64)
_BRIDGE_SHA = 'b' * 64
_POLICY_SHA = 'c' * 64
_ENV_PROTECTED = 'linux-x86_64-podman-rootless-offline'
_ENV_EXPORTED = 'linux-x86_64-python3-stdlib-offline'


def _make_standalone_app_source(version_label: str, *, include_env_probe: bool = False) -> str:
    extra_route = ""
    if include_env_probe:
        extra_route = (
            "        if self.path == '/env-check':\n"
            "            import importlib.util\n"
            "            info = {\n"
            "                'has_pythonpath': 'PYTHONPATH' in os.environ,\n"
            "                'has_preview_mode': 'UDH_PREVIEW_MODE' in os.environ,\n"
            "                'path': os.environ.get('PATH', ''),\n"
            "                'preview_bridge_exists': (ARTIFACT_DIR / 'preview_bridge.py').exists(),\n"
            "                'has_udh': importlib.util.find_spec('udh') is not None,\n"
            "            }\n"
            "            self._send(200, json.dumps(info).encode('utf-8'), 'application/json')\n"
            "            return\n"
        )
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
{extra_route}        if self.path == '/api/notes':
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


def _write_web_app(
    target_dir: Path,
    version_label: str,
    *,
    entrypoint: str = 'app.py',
    ready_path: str = '/health',
    docs_files: list[str] | None = None,
    include_env_probe: bool = False,
) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / 'app.py').write_text(
        _make_standalone_app_source(version_label, include_env_probe=include_env_probe),
        encoding='utf-8',
    )
    (target_dir / 'README.txt').write_text(f'App Notas {version_label}.\n', encoding='utf-8')
    (target_dir / 'udh_app.json').write_text(
        json.dumps({
            'schema_version': 1,
            'app_type': 'web',
            'entrypoint': entrypoint,
            'ready_path': ready_path,
            'docs_files': ['README.txt'] if docs_files is None else docs_files,
        }, indent=2),
        encoding='utf-8',
    )


def _trusted_smoke_checks(expected_version: str, *, include_env_probe: bool = False) -> tuple[SmokeCheck, ...]:
    checks = [
        SmokeCheck(name='version', method='GET', path='/version', expected_status=200, expected_substring=expected_version),
        SmokeCheck(
            name='create_note',
            method='POST',
            path='/api/notes',
            body='{"text":"nota-export"}',
            headers=(('Content-Type', 'application/json'),),
            expected_status=201,
            expected_substring='nota-export',
        ),
        SmokeCheck(
            name='persisted_after_restart',
            method='GET',
            path='/api/notes',
            expected_status=200,
            expected_substring='nota-export',
            after_restart=True,
        ),
    ]
    if include_env_probe:
        checks.insert(
            1,
            SmokeCheck(
                name='env_probe',
                method='GET',
                path='/env-check',
                expected_status=200,
                expected_substring='"has_pythonpath": false, "has_preview_mode": false, "path": "/usr/bin:/bin", "preview_bridge_exists": false, "has_udh": false',
            ),
        )
    return tuple(checks)


def _linux_env_probe() -> dict:
    return {
        'os_name': 'linux',
        'arch': 'x86_64',
        'python_version': (3, 13),
        'is_wsl2': False,
    }


def _create_delivered_run(
    *,
    service: CoreService,
    trust_store: TrustStore,
    src_dir: Path,
    stack_profile: str = 'python3-stdlib-web-v1',
    smoke_checks: tuple[SmokeCheck, ...],
    prefix: str = 'r1',
) -> tuple[str, str, str, str]:
    spec_sha = smoke_spec_sha256(smoke_checks)
    run = service.create('SPEC-EXP', '1.0', f'{prefix}-create')
    run_id = run.run_id
    service.start(run_id, expected_revision=0, request_id=f'{prefix}-start')

    promo = service.promote_run_artifact(
        run_id,
        f'{prefix}-promo',
        src_dir,
        trust_store=trust_store,
        stack_profile=stack_profile,
    )
    art_digest = promo['artifact_manifest']['artifact_digest']

    at_path, at_ev_sha = trust_store.save_evidence(
        run_id,
        f'{prefix}-at',
        {
            'schema_version': 1,
            'verdict': 'PASS',
            'run_id': run_id,
            'request_id': f'{prefix}-at',
            'kind': 'AT_RESULT',
            'artifact_digest': art_digest,
        },
    )
    service.record_evidence(
        run_id,
        f'{prefix}-at',
        kind='AT_RESULT',
        verdict='PASS',
        artifact_digest=art_digest,
        evidence_sha256=at_ev_sha,
        collector_route='TRUSTED_EXECUTOR',
        summary_ref=str(at_path.relative_to(trust_store.root)),
        at_version='sha256:' + 'a' * 64,
    )

    smoke_path, smoke_ev_sha = trust_store.save_evidence(
        run_id,
        f'{prefix}-smoke',
        {
            'schema_version': 1,
            'verdict': 'PASS',
            'run_id': run_id,
            'request_id': f'{prefix}-smoke',
            'kind': 'SMOKE_RESULT',
            'artifact_digest': art_digest,
            'restart_verified': True,
            'smoke_spec_sha256': spec_sha,
            'image_digest': _IMAGE_DIGEST,
            'preview_bridge_sha256': _BRIDGE_SHA,
            'policy_sha256': _POLICY_SHA,
            'environment_verified': _ENV_PROTECTED,
        },
    )
    smoke_ref = str(smoke_path.relative_to(trust_store.root))
    service.record_evidence(
        run_id,
        f'{prefix}-smoke',
        kind='SMOKE_RESULT',
        verdict='PASS',
        artifact_digest=art_digest,
        evidence_sha256=smoke_ev_sha,
        collector_route='TRUSTED_EXECUTOR',
        summary_ref=smoke_ref,
    )
    service.deliver_run(run_id, 1, f'{prefix}-deliver', trust_store=trust_store)
    return run_id, art_digest, smoke_ref, smoke_ev_sha


class ExportDeliveryMigrationsAndStoreTests(unittest.TestCase):
    """C6-04a: Migração opt-in v11 -> v12, integridade, compatibilidade ProtectedAppManager e preservação DONE."""

    def test_migrate_v11_to_v12_preserves_prior_versions_and_supports_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / 'core.sqlite3'
            trust_store = TrustStore(root / 'trust')
            store = SQLiteStore(db_path)
            self.assertEqual(store.initialize(schema_version=4), 4)
            service = CoreService(store)

            for target in range(5, 12):
                res = service.migrate(target)
                self.assertEqual(res['schema_version'], target)

            # Banco v11 recusa DeliveryModalityManager fail-closed sem migração implícita
            mgr_v11 = DeliveryModalityManager(
                core_service=service,
                trust_store=trust_store,
                env_probe=_linux_env_probe,
            )
            with self.assertRaises(ExportDeliveryError) as ctx:
                mgr_v11.list_deliveries()
            self.assertEqual(ctx.exception.reason_code, 'DELIVERY_MODALITY_SCHEMA_REQUIRED')

            # Contexto legado não autoriza migrate(12)
            with self.assertRaises(AuthorizationError):
                service.migrate(12, context={'operator': 'legacy'})

            # Migração explícita v11 -> v12
            m12 = service.migrate(12)
            self.assertEqual(m12, {'schema_version': 12, 'changed': True})
            self.assertEqual(service.migrate(12), {'schema_version': 12, 'changed': False})

            # Downgrade recusado
            with self.assertRaises(CoreError):
                service.migrate(11)

            deep = store.deep_check()
            self.assertEqual(deep['schema_version'], 12)
            self.assertEqual(deep['quick_check'], 'ok')
            self.assertEqual(deep['foreign_key_check'], 'ok')

            doc = run_doctor(db_path=db_path, store_dir=trust_store.root)
            db_check = next(c for c in doc['checks'] if c['id'] == 'database')
            self.assertEqual(db_check['status'], 'READY')
            self.assertEqual(db_check['details']['schema_version'], 12)
            self.assertEqual(db_check['details']['quick_check'], 'ok')

            # ProtectedAppManager continua totalmente funcional em v12
            app_src = root / 'app_src'
            _write_web_app(app_src, 'v1')
            checks = _trusted_smoke_checks('v1')
            run_id, art_digest, _, _ = _create_delivered_run(
                service=service,
                trust_store=trust_store,
                src_dir=app_src,
                smoke_checks=checks,
            )
            prot_root = root / 'protected_data'
            prot_mgr = ProtectedAppManager(
                core_service=service,
                trust_store=trust_store,
                data_root=prot_root,
            )
            installed = prot_mgr.install_app(
                'notes-v12',
                run_id=run_id,
                artifact_digest=art_digest,
                request_id='prot-install-v12',
            )
            self.assertEqual(installed['status'], 'INSTALLED')
            self.assertEqual(service.show(run_id).state, 'DONE')
            self.assertEqual(service.delivery_summary(run_id, trust_store=trust_store)['delivery_stage'], 'DELIVERED')

    def test_check_v12_integrity_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / 'core.sqlite3'
            trust_store = TrustStore(root / 'trust')
            store = SQLiteStore(db_path)
            store.initialize(schema_version=4)
            service = CoreService(store)
            for target in range(5, 13):
                service.migrate(target)

            app_src = root / 'app_src'
            _write_web_app(app_src, 'v1')
            checks = _trusted_smoke_checks('v1')
            run_id, art_digest, _, _ = _create_delivered_run(
                service=service, trust_store=trust_store, src_dir=app_src, smoke_checks=checks,
            )
            prot_mgr = ProtectedAppManager(
                core_service=service, trust_store=trust_store, data_root=root / 'prot_data',
            )
            prot_mgr.install_app('notes-app', run_id=run_id, artifact_digest=art_digest, request_id='inst-1')
            mgr = DeliveryModalityManager(
                core_service=service, trust_store=trust_store, protected_data_root=root / 'prot_data', env_probe=_linux_env_probe,
            )
            rec = mgr.record_protected_delivery('notes-app', request_id='rec-1')
            delivery_id = rec['delivery_id']

            # Adultera smoke_summary_ref com padrão inválido fora de evidence/<run_id>/<16hex>.json
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    'UPDATE delivery_records SET smoke_summary_ref = ? WHERE delivery_id = ?',
                    ('evidence/not-a-valid-ref.json', delivery_id),
                )
                conn.commit()
            with self.assertRaises(CoreError):
                store.deep_check()

            # Restaura e adultera timestamp para divergir do evento
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    'UPDATE delivery_records SET smoke_summary_ref = ?, updated_at = ? WHERE delivery_id = ?',
                    (rec['smoke_summary_ref'], '2099-01-01T00:00:00.000000Z', delivery_id),
                )
                conn.commit()
            with self.assertRaises(CoreError):
                store.deep_check()


class ExportDeliveryBundleAndSmokeTests(unittest.TestCase):
    """C6-04b e C6-04c: Validações fail-closed, pacote autocontido, GUIDE.md e smoke standalone fora do Harness."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / 'core.sqlite3'
        self.trust_store = TrustStore(self.root / 'trust')
        self.prot_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.store.initialize(schema_version=4)
        self.service = CoreService(self.store)
        for target in range(5, 13):
            self.service.migrate(target)
        self.mgr = DeliveryModalityManager(
            core_service=self.service,
            trust_store=self.trust_store,
            protected_data_root=self.prot_root,
            env_probe=_linux_env_probe,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_rejects_unsupported_profile_wsl2_unsafe_descriptor_and_overlaps(self):
        # 1. Perfil não suportado
        app_src = self.root / 'app_bad_prof'
        _write_web_app(app_src, 'v1')
        checks = _trusted_smoke_checks('v1')
        run_bad, art_bad, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_src,
            stack_profile='node-express-v1', smoke_checks=checks, prefix='badp',
        )
        with self.assertRaises(ExportDeliveryError) as ctx:
            self.mgr.export_and_verify_delivery(
                run_bad, artifact_digest=art_bad, output_dir=self.root / 'out-badp',
                smoke_checks=checks, request_id='exp-badp',
            )
        self.assertEqual(ctx.exception.reason_code, 'UNSUPPORTED_EXPORT_STACK_PROFILE')
        self.assertFalse(ctx.exception.explanation['allows_bypass'])

        # 2. WSL2 bloqueado
        app_ok = self.root / 'app_ok'
        _write_web_app(app_ok, 'v1-ok')
        run_ok, art_ok, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_ok,
            smoke_checks=checks, prefix='ok1',
        )
        wsl_mgr = DeliveryModalityManager(
            core_service=self.service,
            trust_store=self.trust_store,
            protected_data_root=self.prot_root,
            env_probe=lambda: {'os_name': 'linux', 'arch': 'x86_64', 'python_version': (3, 13), 'is_wsl2': True},
        )
        with self.assertRaises(ExportDeliveryError) as ctx_wsl:
            wsl_mgr.export_and_verify_delivery(
                run_ok, artifact_digest=art_ok, output_dir=self.root / 'out-wsl',
                smoke_checks=checks, request_id='exp-wsl',
            )
        self.assertEqual(ctx_wsl.exception.reason_code, 'UNSUPPORTED_EXPORT_ENVIRONMENT')

        # 3. Descritor inseguro (metacaracteres shell/Markdown)
        app_unsafe = self.root / 'app_unsafe'
        _write_web_app(app_unsafe, 'v1', docs_files=['README$bad.txt'])
        (app_unsafe / 'README$bad.txt').write_text('x\n', encoding='utf-8')
        run_unsafe, art_unsafe, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_unsafe,
            smoke_checks=checks, prefix='unsafe',
        )
        with self.assertRaises(ExportDeliveryError) as ctx_unsafe:
            self.mgr.export_and_verify_delivery(
                run_unsafe, artifact_digest=art_unsafe, output_dir=self.root / 'out-unsafe',
                smoke_checks=checks, request_id='exp-unsafe',
            )
        self.assertEqual(ctx_unsafe.exception.reason_code, 'UNSAFE_EXPORT_DESCRIPTOR')

        # 4. Destino pré-existente e sobreposições proibidas
        preexisting = self.root / 'already-there'
        preexisting.mkdir()
        with self.assertRaises(ExportDeliveryError) as ctx_exists:
            self.mgr.export_and_verify_delivery(
                run_ok, artifact_digest=art_ok, output_dir=preexisting,
                smoke_checks=checks, request_id='exp-exists',
            )
        self.assertEqual(ctx_exists.exception.reason_code, 'EXPORT_TARGET_ALREADY_EXISTS')

        with self.assertRaises(ExportDeliveryError) as ctx_ts:
            self.mgr.export_and_verify_delivery(
                run_ok, artifact_digest=art_ok, output_dir=self.trust_store.root / 'nested',
                smoke_checks=checks, request_id='exp-ts',
            )
        self.assertEqual(ctx_ts.exception.reason_code, 'EXPORT_TARGET_DOMAIN_OVERLAP')

        self.prot_root.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(ExportDeliveryError) as ctx_prot:
            self.mgr.export_and_verify_delivery(
                run_ok, artifact_digest=art_ok, output_dir=self.prot_root / 'nested',
                smoke_checks=checks, request_id='exp-prot',
            )
        self.assertEqual(ctx_prot.exception.reason_code, 'EXPORT_TARGET_DOMAIN_OVERLAP')

    def test_export_standalone_smoke_guide_and_tamper_detection(self):
        app_src = self.root / 'app_standalone'
        _write_web_app(app_src, 'v1', include_env_probe=True)
        checks = _trusted_smoke_checks('v1', include_env_probe=True)
        run_id, art_digest, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_src,
            smoke_checks=checks, prefix='std1',
        )

        out_dir = self.root / 'exported-notes'
        rec = self.mgr.export_and_verify_delivery(
            run_id,
            artifact_digest=art_digest,
            output_dir=out_dir,
            smoke_checks=checks,
            request_id='exp-ok-1',
            unverified_integrations=['custom_webhook'],
        )
        self.assertEqual(rec['status'], 'DELIVERED')
        self.assertEqual(rec['modality'], 'exported')
        self.assertFalse(rec['harness_protection_applies'])
        self.assertEqual(rec['unverified_integrations'], ('custom_webhook', 'external_services_b3_5', 'wsl2'))
        self.assertTrue((out_dir / 'GUIDE.md').is_file())
        self.assertTrue((out_dir / 'export_manifest.json').is_file())
        self.assertFalse((out_dir / 'app' / 'preview_bridge.py').exists())

        guide_text = (out_dir / 'GUIDE.md').read_text(encoding='utf-8')
        self.assertIn(EXPORT_SECURITY_NOTICE, guide_text)
        self.assertIn('../app-data', guide_text)
        self.assertIn('python3 -I -B app/app.py', guide_text)
        self.assertIn('wsl2', guide_text)
        self.assertIn('external_services_b3_5', guide_text)
        self.assertIn('custom_webhook', guide_text)

        manifest = verify_export_bundle(out_dir)
        self.assertEqual(manifest['bundle_sha256'], rec['bundle_sha256'])
        self.assertEqual(manifest['guide_sha256'], rec['guide_sha256'])

        # Evidência EXPORT_SMOKE_RESULT foi salva na TrustStore sem alterar run.state = 'DONE'
        ev_payload = json.loads((self.trust_store.root / rec['smoke_summary_ref']).read_text(encoding='utf-8'))
        self.assertEqual(
            hashlib.sha256((self.trust_store.root / rec['smoke_summary_ref']).read_bytes()).hexdigest(),
            rec['smoke_evidence_sha256'],
        )
        self.assertEqual(ev_payload['verdict'], 'PASS')
        self.assertTrue(ev_payload['preview_bridge_absent'])
        self.assertTrue(ev_payload['restart_verified'])
        self.assertEqual(self.service.show(run_id).state, 'DONE')

        # verify_export_bundle detecta arquivo extra/vazamento, symlink, diretório extra e adulteração
        os.chmod(out_dir / 'app', 0o755)
        (out_dir / 'app' / 'preview_bridge.py').write_text('# leaked\n', encoding='utf-8')
        with self.assertRaises(ExportDeliveryError) as ctx_leak:
            verify_export_bundle(out_dir)
        self.assertEqual(ctx_leak.exception.reason_code, 'HARNESS_INFRA_LEAKED_INTO_EXPORT')
        (out_dir / 'app' / 'preview_bridge.py').unlink()

        (out_dir / 'app' / 'extra_dir').mkdir()
        with self.assertRaises(ExportDeliveryError) as ctx_dir:
            verify_export_bundle(out_dir)
        self.assertEqual(ctx_dir.exception.reason_code, 'EXPORT_BUNDLE_EXTRA_DIR')
        (out_dir / 'app' / 'extra_dir').rmdir()

        (out_dir / 'app' / 'sym.txt').symlink_to(out_dir / 'GUIDE.md')
        with self.assertRaises(ExportDeliveryError) as ctx_sym:
            verify_export_bundle(out_dir)
        self.assertEqual(ctx_sym.exception.reason_code, 'EXPORT_BUNDLE_SYMLINK_FORBIDDEN')
        (out_dir / 'app' / 'sym.txt').unlink()

        os.chmod(out_dir / 'app' / 'README.txt', 0o644)
        (out_dir / 'app' / 'README.txt').write_text('tampered\n', encoding='utf-8')
        with self.assertRaises(ExportDeliveryError) as ctx_tamper:
            verify_export_bundle(out_dir)
        self.assertEqual(ctx_tamper.exception.reason_code, 'EXPORT_BUNDLE_TAMPERED')

    def test_failed_standalone_smoke_cleans_stage_refuses_delivery_and_blocks_request_id_reuse(self):
        app_src = self.root / 'app_fail_smoke'
        _write_web_app(app_src, 'v1')
        ok_checks = _trusted_smoke_checks('v1')
        run_id, art_digest, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_src,
            smoke_checks=ok_checks, prefix='fail1',
        )

        failing_checks = (
            SmokeCheck(name='wrong_version', method='GET', path='/version', expected_status=200, expected_substring='v999'),
        )
        out_dir = self.root / 'never-created-export'
        with self.assertRaises(ExportDeliveryError) as ctx_fail:
            self.mgr.export_and_verify_delivery(
                run_id,
                artifact_digest=art_digest,
                output_dir=out_dir,
                smoke_checks=failing_checks,
                request_id='exp-fail-1',
            )
        self.assertEqual(ctx_fail.exception.reason_code, 'EXPORT_SMOKE_FAILED')
        self.assertEqual(ctx_fail.exception.category, 'FUNCTIONAL_FAILURE')
        self.assertFalse(ctx_fail.exception.explanation['allows_bypass'])
        self.assertFalse(out_dir.exists())
        self.assertEqual(self.mgr.list_deliveries(run_id=run_id, modality='exported'), [])
        self.assertFalse(any(p.name.startswith('.udh-export-stage-') for p in self.root.iterdir()))

        # Reuso do request_id falho falha fechado com ConflictError
        with self.assertRaises(ConflictError):
            self.mgr.export_and_verify_delivery(
                run_id,
                artifact_digest=art_digest,
                output_dir=out_dir,
                smoke_checks=ok_checks,
                request_id='exp-fail-1',
            )


class ExportDeliveryLifecycleAndStaleTests(unittest.TestCase):
    """C6-04d: Coexistência protected/exported, replay/conflitos e reconciliação STALE."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / 'core.sqlite3'
        self.trust_store = TrustStore(self.root / 'trust')
        self.prot_root = self.root / 'protected_data'
        self.store = SQLiteStore(self.db_path)
        self.store.initialize(schema_version=4)
        self.service = CoreService(self.store)
        for target in range(5, 13):
            self.service.migrate(target)
        self.prot_mgr = ProtectedAppManager(
            core_service=self.service, trust_store=self.trust_store, data_root=self.prot_root,
        )
        self.mgr = DeliveryModalityManager(
            core_service=self.service,
            trust_store=self.trust_store,
            protected_data_root=self.prot_root,
            env_probe=_linux_env_probe,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_coexistence_replay_conflicts_and_reconcile_staleness(self):
        app_v1 = self.root / 'app_v1'
        _write_web_app(app_v1, 'v1')
        checks_v1 = _trusted_smoke_checks('v1')
        run1, art1, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_v1,
            smoke_checks=checks_v1, prefix='c1',
        )

        # Dois apps protegidos sobre o mesmo run_id + uma entrega exportada coexistem
        self.prot_mgr.install_app('app-a', run_id=run1, artifact_digest=art1, request_id='inst-a')
        self.prot_mgr.install_app('app-b', run_id=run1, artifact_digest=art1, request_id='inst-b')

        rec_a = self.mgr.record_protected_delivery('app-a', request_id='rec-a-1')
        rec_b = self.mgr.record_protected_delivery('app-b', request_id='rec-b-1')
        rec_exp = self.mgr.export_and_verify_delivery(
            run1, artifact_digest=art1, output_dir=self.root / 'bundle-v1',
            smoke_checks=checks_v1, request_id='rec-exp-1',
        )
        self.assertTrue(rec_a['harness_protection_applies'])
        self.assertTrue(rec_b['harness_protection_applies'])
        self.assertFalse(rec_exp['harness_protection_applies'])
        self.assertEqual(len(self.mgr.list_deliveries(run_id=run1, status='DELIVERED')), 3)

        # Duplicidade no mesmo slot ativo com novo request_id -> ConflictError
        with self.assertRaises(ConflictError):
            self.mgr.record_protected_delivery('app-a', request_id='rec-a-dup')
        with self.assertRaises(ConflictError):
            self.mgr.export_and_verify_delivery(
                run1, artifact_digest=art1, output_dir=self.root / 'bundle-dup',
                smoke_checks=checks_v1, request_id='rec-exp-dup',
            )

        # Replay idempotente vs ConflictError
        replay_a = self.mgr.record_protected_delivery('app-a', request_id='rec-a-1')
        self.assertTrue(replay_a['replayed'])
        with self.assertRaises(ConflictError):
            self.mgr.record_protected_delivery('app-b', request_id='rec-a-1')

        # Atualiza app-a para v2 -> reconcile_delivery_staleness marca rec_a como STALE (ARTIFACT_DIGEST_CHANGED)
        app_v2 = self.root / 'app_v2'
        _write_web_app(app_v2, 'v2')
        checks_v2 = _trusted_smoke_checks('v2')
        run2, art2, _, _ = _create_delivered_run(
            service=self.service, trust_store=self.trust_store, src_dir=app_v2,
            smoke_checks=checks_v2, prefix='c2',
        )
        self.prot_mgr.update_app('app-a', expected_revision=1, run_id=run2, artifact_digest=art2, request_id='upd-a-v2')

        reconciled_a = self.mgr.reconcile_delivery_staleness(rec_a['delivery_id'], request_id='reconcile-a-1')
        self.assertTrue(reconciled_a['became_stale'])
        self.assertEqual(reconciled_a['status'], 'STALE')
        self.assertEqual(reconciled_a['stale_reason_code'], 'ARTIFACT_DIGEST_CHANGED')
        self.assertEqual(reconciled_a['revision'], 2)

        # Replay de RECORD_DELIVERED após STALE retorna registro atual sem reverter STALE
        replay_a_post_stale = self.mgr.record_protected_delivery('app-a', request_id='rec-a-1')
        self.assertTrue(replay_a_post_stale['replayed'])
        self.assertEqual(replay_a_post_stale['status'], 'STALE')

        # Remoção de app-b -> PROTECTED_APP_STATE_CHANGED
        self.prot_mgr.remove_app('app-b', expected_revision=1, request_id='rem-b-1')
        reconciled_b = self.mgr.reconcile_delivery_staleness(rec_b['delivery_id'], request_id='reconcile-b-1')
        self.assertTrue(reconciled_b['became_stale'])
        self.assertEqual(reconciled_b['stale_reason_code'], 'PROTECTED_APP_STATE_CHANGED')

        # Adulteração do pacote exportado -> EXPORT_BUNDLE_INTEGRITY_FAILED
        bundle_v1 = self.root / 'bundle-v1'
        os.chmod(bundle_v1 / 'app' / 'README.txt', 0o644)
        (bundle_v1 / 'app' / 'README.txt').write_text('changed\n', encoding='utf-8')
        reconciled_exp = self.mgr.reconcile_delivery_staleness(
            rec_exp['delivery_id'], request_id='reconcile-exp-1', export_bundle_dir=bundle_v1,
        )
        self.assertTrue(reconciled_exp['became_stale'])
        self.assertEqual(reconciled_exp['stale_reason_code'], 'EXPORT_BUNDLE_INTEGRITY_FAILED')

        # STALE é terminal: não aceita novo MARK_STALE nem reabre DONE
        with self.assertRaises(ExportDeliveryError) as ctx_stale:
            self.mgr.mark_delivery_stale(
                rec_exp['delivery_id'],
                request_id='mark-again',
                reason_code='MANUAL',
                detail='tentativa extra',
            )
        self.assertEqual(ctx_stale.exception.reason_code, 'DELIVERY_ALREADY_STALE')
        self.assertEqual(self.service.show(run1).state, 'DONE')
        self.assertEqual(self.service.show(run2).state, 'DONE')
        self.assertEqual(len(self.mgr.list_delivery_events(rec_exp['delivery_id'])), 2)

        # normalize_unverified_integrations nunca suprime defaults
        self.assertEqual(normalize_unverified_integrations(['z_extra']), ('external_services_b3_5', 'wsl2', 'z_extra'))
        self.assertEqual(
            compute_stack_profile_sha256('python3-stdlib-web-v1', modality='exported'),
            compute_stack_profile_sha256('python3-stdlib-web-v1', modality='exported'),
        )
        self.assertNotEqual(
            compute_protected_environment_fingerprint_sha256(
                target_environment=_ENV_PROTECTED,
                image_digest=_IMAGE_DIGEST,
                preview_bridge_sha256=_BRIDGE_SHA,
                policy_sha256=_POLICY_SHA,
            ),
            compute_exported_environment_fingerprint_sha256(
                target_environment=_ENV_EXPORTED,
                os_name='linux',
                arch='x86_64',
                python_minor='3.13',
            ),
        )
