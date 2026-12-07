"""Testes de regressão e integração E2E para E2E-01, E2E-02 e E2E-03 (Changes 4–8)."""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from udh.discovery.discovery_flow import DiscoveryConfig, DiscoveryFlowError
from udh.execution.execution_loop import ExecutionBudget
from udh.delivery.export_delivery import (
    EXPORT_SECURITY_NOTICE,
    DeliveryModalityManager,
    ExportDeliveryError,
    verify_export_bundle,
)
from udh.execution.gateway import DEFAULT_STUB_MODEL, GatewayConfig
from udh.execution.handoff import init_core_worktree
from udh.planning.plan_orchestrator import PlanOrchestrator
from udh.delivery.preview import PreviewManager, UdsHttpResponse
from udh.knowledge.project_docs import DocReadQuery
from udh.delivery.protected_app import ProtectedAppManager
from udh.execution.runtime import ArtifactImageManifest, RuntimeIsolationError, RuntimeManager
from udh.core.service import CoreService
from udh.delivery.smoke import (
    PROTECTED_SMOKE_ENVIRONMENT,
    SmokeCheck,
    SmokeRunner,
    _default_smoke_env_probe,
    _resolve_verified_smoke_environment,
)
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore, TrustStoreError

REPO_ROOT = Path(__file__).resolve().parent.parent
DISCOVERY_SKILL = REPO_ROOT / 'openspec/changes/discover-plan-tickets/skills/grill-with-docs-udh/SKILL.md'


def _find_openspec_cli() -> Path | None:
    env_cli = os.environ.get('UDH_TEST_OPENSPEC')
    if env_cli and Path(env_cli).is_file():
        return Path(env_cli)
    which = shutil.which('openspec')
    if which:
        return Path(which)
    return None


def _podman_ready_for_full_e2e() -> bool:
    try:
        rm = RuntimeManager()
        rm.verify_image_present(rm.load_manifest().image_ref)
        rm.verify_image_present(rm.load_opencode_manifest().image_ref)
        rm.verify_image_present(rm.load_artifact_manifest().image_ref)
        return True
    except (RuntimeIsolationError, OSError):
        return False


def _make_minimal_pdf(text: str) -> bytes:
    safe = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    stream_bytes = f'BT /F1 12 Tf 40 720 Td ({safe}) Tj ET'.encode('latin-1')
    objs = [
        b'1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
        b'2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
        b'3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n',
        b'4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n',
        f'5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n'.encode('ascii')
        + stream_bytes
        + b'\nendstream\nendobj\n',
    ]
    out = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode('ascii'))
    for off in offsets[1:]:
        out.extend(f'{off:010d} 00000 n \n'.encode('ascii'))
    out.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n'.encode('ascii'))
    return bytes(out)


def _seal_at(store: TrustStore, root: Path, name: str, source: str) -> tuple[dict, str]:
    src = root / f'at-src-{name}'
    src.mkdir(parents=True, exist_ok=True)
    (src / f'test_{name}.py').write_text(source, encoding='utf-8')
    sealed = store.seal_at_suite(src)
    at_dir, _ = store.verify_sealed_at(sealed['at_version'])
    manifest_sha = hashlib.sha256((at_dir.parent / 'manifest.json').read_bytes()).hexdigest()
    return sealed, manifest_sha


@contextmanager
def _stub_discovery_server(replies: list[dict]):
    calls: list[dict] = []
    queue = list(replies)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode('utf-8'))
            calls.append({'path': self.path, 'model': body.get('model'), 'has_tools': 'tools' in body})
            raw = json.dumps({
                'choices': [{'message': {'role': 'assistant', 'content': json.dumps(queue.pop(0), ensure_ascii=False)}, 'finish_reason': 'stop'}],
            }, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as srv:
        t = Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            yield srv.server_port, calls
        finally:
            srv.shutdown()
            t.join()


class _FakePreviewProc:
    def stop(self):
        return None


class _FakeSmokeRuntime:
    def load_artifact_manifest(self):
        dig = 'sha256:' + 'a' * 64
        return ArtifactImageManifest(
            schema_version=1,
            profile='artifact',
            stack_profile='python3-stdlib-web-v1',
            image_repository='localhost/udh-runtime-artifact',
            image_tag='change4',
            image_digest=dig,
            image_ref=f'localhost/udh-runtime-artifact@{dig}',
            at_runner_path='/opt/udh/at_runner.py',
            at_runner_sha256='b' * 64,
            preview_bridge_path='/opt/udh/preview_bridge.py',
            preview_bridge_sha256='c' * 64,
        )

    def start_artifact_preview(self, **kwargs):
        return _FakePreviewProc()


class E2EIntegrationFixesUnitTests(unittest.TestCase):
    """Testes focados e determinísticos para E2E-01, E2E-02 e E2E-03."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='udh-e2e-fix-unit-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.db_path = self.root / 'core.sqlite3'
        self.core = CoreService(SQLiteStore(self.db_path))
        self.trust = TrustStore(self.root / 'trust')
        self.core.initialize(schema_version=4)

    def test_e2e01_discovery_flow_rejects_v8_and_supports_v9_through_v13(self):
        for ver in range(5, 9):
            self.core.migrate(ver)
        cfg = DiscoveryConfig(
            skill_path=DISCOVERY_SKILL,
            port=11434,
            model='test-model',
            trust_store=self.trust,
            cli_path=Path('/missing/openspec'),
            node_dir=Path('/missing'),
        )
        flow = self.core.discovery_flow(cfg)
        with self.assertRaises(DiscoveryFlowError):
            flow.create('sample', 'Uma ideia em v8.')

        # Em v9 cria sessão e continua funcionando após migrações v10..v13
        self.core.migrate(9)
        session = flow.create('sample-v9', 'Ideia criada em v9.')
        sid_v9 = session['session_id']

        for ver in range(10, 14):
            self.core.migrate(ver)
            reloaded = flow.show(sid_v9)
            self.assertEqual(reloaded['session_id'], sid_v9)
            created = flow.create(f'sample-v{ver}', f'Ideia criada em v{ver}.')
            self.assertEqual(created['status'], 'DISCOVERY')
            with patch('udh.discovery.discovery_flow.PiAdapter.run',
                       return_value=SimpleNamespace(ok=True, assistant_text='{"gaps":[]}')):
                discovered = flow.discover(created['session_id'], created['revision'])
            self.assertTrue(discovered['ready_for_document_review'])

    def test_e2e02_smoke_runner_emits_environment_verified_only_on_pass_and_integrates_with_delivery(self):
        for ver in range(5, 13):
            self.core.migrate(ver)

        native_linux_probe = lambda: {'os_name': 'linux', 'arch': 'x86_64', 'is_wsl2': False}
        app_src = self.root / 'app-src'
        app_src.mkdir()
        (app_src / 'app.py').write_text('print("ok")\n', encoding='utf-8')
        (app_src / 'README.txt').write_text('App teste.\n', encoding='utf-8')
        (app_src / 'udh_app.json').write_text(
            json.dumps({
                'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py',
                'ready_path': '/health', 'docs_files': ['README.txt'],
            }),
            encoding='utf-8',
        )
        no_desc_src = self.root / 'app-no-desc'
        no_desc_src.mkdir()
        (no_desc_src / 'app.py').write_text('print("no desc")\n', encoding='utf-8')

        runner = SmokeRunner(
            core_service=self.core, trust_store=self.trust,
            runtime_manager=_FakeSmokeRuntime(), require_isolated_netns=True,
            env_probe=native_linux_probe,
        )

        # 1a. Erro de integridade do artefato (ERROR) -> environment_verified=None
        run_err = self.core.create('s-err', '1', 'req-create-err')
        self.core.start(run_err.run_id, 0, 'req-start-err', trust_store=self.trust)
        err_res = runner.run_smoke(
            run_err.run_id, request_id='req-smoke-err', artifact_digest='0' * 64,
            smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
        )
        self.assertEqual(err_res['report']['verdict'], 'ERROR')
        self.assertIsNone(err_res['report']['environment_verified'])

        # 1b. Descritor ausente (FAIL antecipado) -> environment_verified=None
        run_nodesc = self.core.create('s-nodesc', '1', 'req-create-nodesc')
        self.core.start(run_nodesc.run_id, 0, 'req-start-nodesc', trust_store=self.trust)
        promo_nodesc = self.core.promote_run_artifact(run_nodesc.run_id, 'req-promo-nodesc', no_desc_src, trust_store=self.trust)
        nodesc_res = runner.run_smoke(
            run_nodesc.run_id, request_id='req-smoke-nodesc',
            artifact_digest=promo_nodesc['artifact_manifest']['artifact_digest'],
            smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
        )
        self.assertEqual(nodesc_res['report']['verdict'], 'FAIL')
        self.assertIsNone(nodesc_res['report']['environment_verified'])

        # 1c. Smoke HTTP 500 FAIL -> environment_verified=None
        run_fail = self.core.create('s-fail', '1', 'req-create-fail')
        self.core.start(run_fail.run_id, 0, 'req-start-fail', trust_store=self.trust)
        promo_fail = self.core.promote_run_artifact(run_fail.run_id, 'req-promo-fail', app_src, trust_store=self.trust)
        digest = promo_fail['artifact_manifest']['artifact_digest']
        with patch('udh.delivery.smoke.uds_http_request', return_value=UdsHttpResponse(status=500, reason='ERR', headers=(), body=b'FAIL')):
            fail_res = runner.run_smoke(
                run_fail.run_id, request_id='req-smoke-fail', artifact_digest=digest,
                smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
            )
        self.assertEqual(fail_res['report']['verdict'], 'FAIL')
        self.assertIsNone(fail_res['report']['environment_verified'])

        def _prepare_delivered_with_runner(tag: str, smoke_runner: SmokeRunner) -> tuple[str, dict]:
            run = self.core.create(f's-{tag}', '1', f'req-create-{tag}')
            self.core.start(run.run_id, 0, f'req-start-{tag}', trust_store=self.trust)
            self.core.promote_run_artifact(run.run_id, f'req-promo-{tag}', app_src, trust_store=self.trust)
            at_payload = {
                'schema_version': 1, 'run_id': run.run_id, 'request_id': f'req-at-{tag}',
                'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
            }
            at_path, at_sha = self.trust.save_evidence(run.run_id, f'req-at-{tag}', at_payload)
            self.core.record_evidence(
                run.run_id, f'req-at-{tag}', kind='AT_RESULT', verdict='PASS', artifact_digest=digest,
                evidence_sha256=at_sha, collector_route='TRUSTED_EXECUTOR',
                summary_ref=str(at_path.relative_to(self.trust.root)),
                at_version='sha256:' + 'a' * 64,
            )
            with patch('udh.delivery.smoke.uds_http_request', return_value=UdsHttpResponse(status=200, reason='OK', headers=(), body=b'OK')):
                res = smoke_runner.run_smoke(
                    run.run_id, request_id=f'req-smoke-{tag}', artifact_digest=digest,
                    smoke_checks=(
                        SmokeCheck(name='home', method='GET', path='/', expected_status=200, expected_substring='OK'),
                        SmokeCheck(name='restart', method='GET', path='/', expected_status=200, expected_substring='OK', after_restart=True),
                    ),
                )
            self.assertEqual(res['report']['verdict'], 'PASS')
            self.assertTrue(res['report']['restart_verified'])
            self.core.deliver_run(run.run_id, 1, f'req-deliver-{tag}', trust_store=self.trust)
            return run.run_id, res['report']

        # 2. Smoke PASS em Linux x86_64 nativo com netns isolado emite environment_verified e libera entrega protegida
        run_ok_id, ok_report = _prepare_delivered_with_runner('ok', runner)
        self.assertEqual(ok_report['environment_verified'], PROTECTED_SMOKE_ENVIRONMENT)

        prot_root = self.root / 'protected-data'
        prot_mgr = ProtectedAppManager(core_service=self.core, trust_store=self.trust, data_root=prot_root)
        prot_mgr.install_app('app-smoke-ok', run_id=run_ok_id, artifact_digest=digest, request_id='req-inst-ok')

        deliv_mgr = DeliveryModalityManager(core_service=self.core, trust_store=self.trust, protected_data_root=prot_root)
        rec = deliv_mgr.record_protected_delivery('app-smoke-ok', request_id='req-rec-prot-ok')
        self.assertEqual(rec['status'], 'DELIVERED')
        self.assertTrue(rec['harness_protection_applies'])
        self.assertEqual(rec['target_environment'], PROTECTED_SMOKE_ENVIRONMENT)

        # Ambiente divergente continua falhando fechado
        with self.assertRaises(ExportDeliveryError) as ctx_env:
            deliv_mgr.record_protected_delivery(
                'app-smoke-ok', request_id='req-rec-prot-bad-env', target_environment='windows-x86_64-native',
            )
        self.assertEqual(ctx_env.exception.reason_code, 'UNSUPPORTED_PROTECTED_ENVIRONMENT')

        # 3. Casos negativos fail-closed: WSL2, aarch64, require_isolated_netns=False e falha da sonda -> None + recusa
        negative_cases = (
            ('wsl2', True, lambda: {'os_name': 'linux', 'arch': 'x86_64', 'is_wsl2': True}),
            ('arm64', True, lambda: {'os_name': 'linux', 'arch': 'aarch64', 'is_wsl2': False}),
            ('nonetns', False, native_linux_probe),
            ('probeerr', True, lambda: (_ for _ in ()).throw(RuntimeError('probe failed'))),
        )
        for label, isolated_netns, probe_fn in negative_cases:
            with self.subTest(case=label):
                neg_runner = SmokeRunner(
                    core_service=self.core, trust_store=self.trust,
                    runtime_manager=_FakeSmokeRuntime(),
                    require_isolated_netns=isolated_netns,
                    env_probe=probe_fn,
                )
                neg_run_id, neg_report = _prepare_delivered_with_runner(label, neg_runner)
                self.assertIsNone(neg_report['environment_verified'])
                app_id = f'app-{label}'
                prot_mgr.install_app(app_id, run_id=neg_run_id, artifact_digest=digest, request_id=f'req-inst-{label}')
                with self.assertRaises(ExportDeliveryError) as ctx_neg:
                    deliv_mgr.record_protected_delivery(app_id, request_id=f'req-rec-{label}')
                self.assertEqual(ctx_neg.exception.reason_code, 'UNSUPPORTED_PROTECTED_ENVIRONMENT')

    def test_e2e03_stack_profile_defaults_and_trust_store_conflict_fail_closed(self):
        import inspect

        ws = self.root / 'ws'
        ws.mkdir()
        (ws / 'app.py').write_text('x = 1\n', encoding='utf-8')

        # Padrões alinhados a python3-stdlib-web-v1
        sig = inspect.signature(PlanOrchestrator.run_next)
        self.assertEqual(sig.parameters['stack_profile'].default, 'python3-stdlib-web-v1')
        promoted = self.trust.promote_artifact(ws)
        self.assertEqual(promoted['stack_profile'], 'python3-stdlib-web-v1')

        # Re-promoção idêntica com mesmo stack_profile funciona
        repromoted = self.trust.promote_artifact(ws, stack_profile='python3-stdlib-web-v1')
        self.assertEqual(repromoted['artifact_digest'], promoted['artifact_digest'])

        # Re-promoção com stack_profile divergente falha fechado
        with self.assertRaises(TrustStoreError):
            self.trust.promote_artifact(ws, stack_profile='python3-stdlib-v1')


APP_T1_BAD = """from http.server import BaseHTTPRequestHandler

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args):
        return
    def do_GET(self):
        self.send_response(500)
        self.send_header('Content-Length', '3')
        self.end_headers()
        self.wfile.write(b'ERR')
"""

APP_T1_GOOD = """import os
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args):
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
            self._send(200, b'<!doctype html><html><body><h1>App Notas E2E</h1></body></html>', 'text/html; charset=utf-8')
            return
        self._send(404, b'not found')

if __name__ == '__main__':
    HTTPServer((os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8000'))), Handler).serve_forever()
"""

APP_T2_FINAL = """import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ARTIFACT_DIR = Path(os.environ.get('UDH_ARTIFACT_DIR', Path(__file__).resolve().parent))
DATA_DIR = Path(os.environ['UDH_DATA_DIR'])
DATA_FILE = DATA_DIR / 'notes.json'
VERSION = '1.0.0'


def load_notes():
    if not DATA_FILE.is_file():
        return []
    return json.loads(DATA_FILE.read_text(encoding='utf-8'))


def save_notes(items):
    DATA_FILE.write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        return

    def _send(self, status, body_bytes, ctype='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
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
        if self.path == '/':
            html = b'<!doctype html><html><body><h1>App Notas E2E</h1><p>Online</p></body></html>'
            self._send(200, html, 'text/html; charset=utf-8')
            return
        if self.path == '/artifact-ro-check':
            try:
                (ARTIFACT_DIR / 'tamper.txt').write_text('hack', encoding='utf-8')
                self._send(500, b'WRITABLE_ARTIFACT_BUG')
            except OSError:
                self._send(200, b'ARTIFACT_RO_OK')
            return
        if self.path == '/api/notes':
            raw = json.dumps({'notes': load_notes(), 'version': VERSION}, ensure_ascii=False).encode('utf-8')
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
            raw = json.dumps({'notes': items, 'version': VERSION}, ensure_ascii=False).encode('utf-8')
            self._send(201, raw, 'application/json; charset=utf-8')
            return
        self._send(404, b'not found')


if __name__ == '__main__':
    host = os.environ.get('HOST', '127.0.0.1')
    port = int(os.environ.get('PORT', '8000'))
    HTTPServer((host, port), Handler).serve_forever()
"""


class FullEndToEndPipelineTests(unittest.TestCase):
    """Fluxo ponta a ponta real em SQLite v13 (Changes 4–8) sem helpers sintéticos."""

    @unittest.skipUnless(_podman_ready_for_full_e2e(), 'Podman/imagens OCI (pi, opencode, artifact) indisponíveis')
    @unittest.skipUnless(
        _resolve_verified_smoke_environment(_default_smoke_env_probe, require_isolated_netns=True) is not None,
        'E2E completo com B3.9 exige Linux x86_64 nativo (WSL2 segue não verificado)',
    )
    def test_full_e2e_v13_docs_discovery_dag_preview_protected_and_export(self):
        openspec_cli = _find_openspec_cli()
        if openspec_cli is None:
            self.skipTest('CLI openspec indisponível no ambiente')

        with tempfile.TemporaryDirectory(prefix='udh-e2e-full-v13-') as tmp:
            root = Path(tmp).resolve()
            db_path = root / 'core.sqlite3'
            trust = TrustStore(root / 'trust-store')
            prot_root = root / 'protected-data'
            export_dir = root / 'exported-app'
            docs_dir = root / 'docs'
            ws = root / 'workspace'
            git_dir = root / 'core-git-dir'
            docs_dir.mkdir()
            ws.mkdir()

            # 0. Banco migrado diretamente para SQLite v13 + doctor --conformance
            core = CoreService(SQLiteStore(db_path))
            core.initialize(schema_version=4)
            for ver in range(5, 14):
                core.migrate(ver)
            rm = RuntimeManager()
            doc_pre = core.doctor(store_dir=trust.root, run_conformance=True)
            self.assertEqual(doc_pre['overall_status'], 'READY', doc_pre)

            # 1. Docs (MD/TXT/PDF) + skill autorizada (Change 8)
            (docs_dir / 'requisitos.md').write_text('# App Notas\nSalvar notas em UDH_DATA_DIR/notes.json.\n', encoding='utf-8')
            (docs_dir / 'regras.txt').write_text('Expor /health, /version e /api/notes.\n', encoding='utf-8')
            (docs_dir / 'referencia.pdf').write_bytes(_make_minimal_pdf('Persist notes across restarts'))
            ref_ctx = core.review_reference_context(
                stack_profile='python3-stdlib-web-v1',
                docs_root=docs_dir,
                queries=(
                    DocReadQuery('requisitos.md', line_start=1, line_end=2),
                    DocReadQuery('regras.txt'),
                    DocReadQuery('referencia.pdf', page_start=1, page_end=1),
                ),
            )
            self.assertEqual(len(ref_ctx['documents']), 3)
            self.assertIn('Persist notes across restarts', ref_ctx['documents'][2]['content'])
            self.assertEqual(ref_ctx['skills'][0]['skill_id'], 'security-best-practices')
            ref_ctx_sha = hashlib.sha256(json.dumps(ref_ctx, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()

            # 2. DiscoveryFlow em SQLite v13 com Pi OCI real + OpenSpec 2.1.1 real (E2E-01)
            gap = {'id': 'persistencia', 'impact': 'behavior', 'reason': 'Persiste notas.', 'question': 'Persistir notas?'}
            draft = {
                'proposal': '## Why\nSalvar notas persistentes.\n',
                'tasks': '## 1. App\n- [ ] 1.1 Criar app web\n- [ ] 1.2 Persistir notas\n',
                'specs': {
                    'notes': (
                        '## ADDED Requirements\n\n'
                        '### Requirement: Persist notes across restarts\n'
                        'The app SHALL persist notes in UDH_DATA_DIR.\n\n'
                        '#### Scenario: Restart\n'
                        '- **WHEN** a note is saved and the app restarts\n'
                        '- **THEN** the saved note is still returned\n'
                    ),
                },
            }
            with _stub_discovery_server([{'gaps': [gap]}, draft]) as (port, calls):
                flow = core.discovery_flow(DiscoveryConfig(
                    skill_path=DISCOVERY_SKILL, port=port, model='stub-discovery',
                    trust_store=trust, cli_path=openspec_cli, node_dir=openspec_cli.parent,
                ))
                sess = flow.create('app-notas-e2e', 'App de notas persistentes.')
                sid = sess['session_id']
                sess = flow.discover(sid, sess['revision'])
                ans = 'Sim, persistir em UDH_DATA_DIR/notes.json.'
                sess = flow.answer(sid, sess['revision'], 'persistencia', ans)
                sess = flow.confirm(sid, sess['revision'], 'persistencia', hashlib.sha256(ans.encode('utf-8')).hexdigest())
                sess = flow.draft(sid, sess['revision'])
                sess = flow.approve(sid, sess['revision'], sess['snapshot_sha256'], 'human-e2e')
                spec_ready = flow.handoff(sid, sess['revision'], 'req-handoff-e2e')
                self.assertEqual(spec_ready['status'], 'SPEC_READY')
                self.assertEqual(len(calls), 2)

            # 3. Plano DAG + Pi (retry) -> OpenCode (handoff) -> F-05 + Smoke B3.4 (padrão stack_profile, E2E-03)
            spec_sha = hashlib.sha256(json.dumps(draft, sort_keys=True).encode('utf-8')).hexdigest()
            ticket_spec = {
                'change_id': 'app-notas-e2e',
                'spec_version': '1',
                'spec_sha256': spec_sha,
                'tasks': {'T1': ['C1-base'], 'T2': ['C2-notes']},
                'task_details': {
                    'T1': {'mode': 'direct', 'depends_on': [], 'objective': 'Servidor /health e /', 'checks': ['GET /health 200']},
                    'T2': {'mode': 'direct', 'depends_on': ['T1'], 'objective': 'Persistência /api/notes + udh_app.json', 'checks': ['POST /api/notes']},
                },
            }
            ref = {k: ticket_spec[k] for k in ('change_id', 'spec_version', 'spec_sha256')}
            core.approve_ticket_input(ticket_spec)
            plan = core.materialize_ticket_plan(ref, expected_revision=1)
            plan_sha = plan['plan_sha256']
            core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=plan_sha)

            at1, at1_msha = _seal_at(
                trust, root, 'e2e_t1',
                'import importlib.util, io, unittest\n'
                'spec = importlib.util.spec_from_file_location("app_mod", "/artifact/app.py")\n'
                'mod = importlib.util.module_from_spec(spec)\n'
                'spec.loader.exec_module(mod)\n'
                'class TestE2ET1(unittest.TestCase):\n'
                '    def test_health(self):\n'
                '        buf = io.BytesIO()\n'
                '        h = mod.Handler.__new__(mod.Handler)\n'
                '        h.command = "GET"\n'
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
            at2, at2_msha = _seal_at(
                trust, root, 'e2e_t2',
                'import json, pathlib, unittest\n'
                'class TestE2ET2(unittest.TestCase):\n'
                '    def test_descriptor(self):\n'
                '        art = pathlib.Path("/artifact")\n'
                '        desc = json.loads((art / "udh_app.json").read_text(encoding="utf-8"))\n'
                '        self.assertEqual(desc["ready_path"], "/health")\n'
                '        self.assertIn("/api/notes", (art / "app.py").read_text(encoding="utf-8"))\n',
            )
            at_f05, at_f05_msha = _seal_at(
                trust, root, 'e2e_f05',
                'import json, pathlib, unittest\n'
                'class TestE2EF05(unittest.TestCase):\n'
                '    def test_integrated(self):\n'
                '        art = pathlib.Path("/artifact")\n'
                '        self.assertTrue((art / "README.txt").is_file())\n'
                '        desc = json.loads((art / "udh_app.json").read_text(encoding="utf-8"))\n'
                '        self.assertEqual(desc["entrypoint"], "app.py")\n',
            )

            (ws / 'app.py').write_text('# inicial\n', encoding='utf-8')
            init_core_worktree(git_dir, ws, initial_message='udh: e2e base')

            run1 = core.create_managed_ticket_run(ref, approval_revision=1, plan_sha256=plan_sha, ticket_id='T1', request_id='req-t1', mode='STANDARD')
            run2 = core.create_managed_ticket_run(ref, approval_revision=1, plan_sha256=plan_sha, ticket_id='T2', request_id='req-t2', mode='STANDARD')
            core.register_managed_ticket_contract(
                run1.run_id, expected_revision=0, trust_store=trust,
                contract={
                    'approval_ref': 'app-t1', 'at_version': at1['at_version'], 'at_manifest_sha256': at1_msha,
                    'coverage': [{'task_id': 'T1', 'criterion_id': 'C1-base', 'test_ids': ['test_e2e_t1.TestE2ET1.test_health']}],
                    'context_ids': [], 'allowed_context_ids': ['ctx-app'], 'unresolved_gaps': [],
                },
            )
            core.register_managed_ticket_contract(
                run2.run_id, expected_revision=0, trust_store=trust,
                contract={
                    'approval_ref': 'app-t2', 'at_version': at2['at_version'], 'at_manifest_sha256': at2_msha,
                    'coverage': [{'task_id': 'T2', 'criterion_id': 'C2-notes', 'test_ids': ['test_e2e_t2.TestE2ET2.test_descriptor']}],
                    'context_ids': ['ctx-app'], 'allowed_context_ids': ['ctx-app'], 'unresolved_gaps': [],
                },
            )
            ctx_by_ticket = {'T2': {'ctx-app': {'kind': 'spec-summary', 'ref_sha256': spec_sha, 'summary': 'App Notas stdlib.'}}}

            def gw_factory(*, run_id, run_revision, ticket_id, adapter, attempt,
                           previous_failure, allowed_tools, policy_sha256, audit_path, prompt):
                if ticket_id == 'T1':
                    code = APP_T1_BAD if attempt == 1 else APP_T1_GOOD
                    turns = (
                        {'require_tools': True, 'tool_calls': [{'id': f'c_pi_{attempt}', 'name': 'write', 'arguments': {'path': 'app.py', 'content': code}}]},
                        {'require_tools': True, 'text': f'T1 tentativa {attempt}.'},
                    )
                else:
                    turns = (
                        {'require_tools': True, 'tool_calls': [
                            {'id': 'c_oc_1', 'name': 'write', 'arguments': {'filePath': '/workspace/app.py', 'content': APP_T2_FINAL}},
                            {'id': 'c_oc_2', 'name': 'write', 'arguments': {'filePath': '/workspace/README.txt', 'content': 'App Notas E2E.\n'}},
                            {'id': 'c_oc_3', 'name': 'write', 'arguments': {'filePath': '/workspace/udh_app.json', 'content': json.dumps({
                                'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py', 'ready_path': '/health', 'docs_files': ['README.txt'],
                            }, indent=2)}},
                        ]},
                        {'require_tools': True, 'text': 'T2 concluído.'},
                    )
                return GatewayConfig(
                    run_id=run_id, policy_sha256=policy_sha256, audit_path=audit_path, backend='stub',
                    allowed_models=(DEFAULT_STUB_MODEL,), allow_tools=bool(allowed_tools),
                    allowed_tool_names=allowed_tools, stub_turns=turns,
                )

            orch = PlanOrchestrator(core_service=core, trust_store=trust, git_dir=git_dir, workspace=ws, runtime_manager=rm)
            res1 = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                budget=ExecutionBudget(max_attempts=3, max_total_seconds=300, max_attempt_seconds=90),
                context_refs_by_ticket=ctx_by_ticket, gateway_config_factory=gw_factory,
            )
            self.assertEqual(res1.status, 'AWAITING_INDEPENDENT_REVIEW')
            self.assertEqual([a['outcome'] for a in res1.attempts], ['TEST_FAILED', 'VERIFIED_PASS'])
            rev1 = core.record_managed_ticket_review(
                run1.run_id, expected_revision=res1.run_revision, request_id='rev-t1',
                at_evidence_id=res1.at_evidence_id, independent_context=True,
                review_context_ref=f'refctx-{ref_ctx_sha[:16]}', confirmation_ref='human-t1',
                findings=[], trust_store=trust,
            )
            core.accept_managed_ticket(
                run1.run_id, expected_revision=res1.run_revision, request_id='acc-t1',
                at_evidence_id=res1.at_evidence_id, review_evidence_id=rev1['evidence_id'], trust_store=trust,
            )

            res2 = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                budget=ExecutionBudget(max_attempts=2, max_total_seconds=300, max_attempt_seconds=90),
                context_refs_by_ticket=ctx_by_ticket, gateway_config_factory=gw_factory,
            )
            self.assertEqual(res2.status, 'AWAITING_INDEPENDENT_REVIEW')
            self.assertEqual(res2.adapter, 'opencode')
            rev2 = core.record_managed_ticket_review(
                run2.run_id, expected_revision=res2.run_revision, request_id='rev-t2',
                at_evidence_id=res2.at_evidence_id, independent_context=True,
                review_context_ref=f'refctx-{ref_ctx_sha[:16]}', confirmation_ref='human-t2',
                findings=[], trust_store=trust,
            )
            core.accept_managed_ticket(
                run2.run_id, expected_revision=res2.run_revision, request_id='acc-t2',
                at_evidence_id=res2.at_evidence_id, review_evidence_id=rev2['evidence_id'], trust_store=trust,
            )

            smoke_checks = (
                SmokeCheck(name='home', method='GET', path='/', expected_status=200, expected_substring='App Notas E2E'),
                SmokeCheck(name='version', method='GET', path='/version', expected_status=200, expected_substring='1.0.0'),
                SmokeCheck(
                    name='create_note', method='POST', path='/api/notes', body='{"text":"nota-e2e"}',
                    headers=(('Content-Type', 'application/json'),), expected_status=201, expected_substring='nota-e2e',
                ),
                SmokeCheck(name='after_restart', method='GET', path='/api/notes', expected_status=200, expected_substring='nota-e2e', after_restart=True),
            )
            final_res = orch.run_next(
                ref, approval_revision=1, plan_sha256=plan_sha,
                integrated_at_version=at_f05['at_version'],
                integrated_at_manifest_sha256=at_f05_msha,
                smoke_checks=smoke_checks,
            )
            self.assertEqual(final_res.status, 'READY_FOR_DELIVERY', final_res.to_dict())
            int_run_id = final_res.integration_run_id
            art_digest = final_res.artifact_digest
            delivered = core.deliver_run(int_run_id, core.show(int_run_id).revision, 'req-deliver-final', trust_store=trust)
            self.assertEqual(delivered['delivery']['delivery_stage'], 'DELIVERED')

            # 4a. Preview isolado B3.6
            pm = PreviewManager(trust_store=trust, runtime_manager=rm)
            try:
                prev = pm.start_preview(run_id=int_run_id, artifact_digest=art_digest)
                prev_home = pm.proxy_request(
                    pm.get_session(prev['preview_id']), method='GET', path='/', headers=(), body=b'',
                    ui_token='ui-e2e', preview_origin=f"http://{prev['hostname']}:8080", ui_origin='http://127.0.0.1:8080',
                )
                self.assertEqual(prev_home.status, 200)
                self.assertIn(b'App Notas E2E', prev_home.body)
            finally:
                pm.stop_all()

            # 4b. Execução protegida B3.8 + registro de entrega protegida (E2E-02)
            with ProtectedAppManager(core_service=core, trust_store=trust, data_root=prot_root, runtime_manager=rm) as prot:
                prot.install_app('notas-e2e', run_id=int_run_id, artifact_digest=art_digest, request_id='req-prot-inst')
                prot.start_app('notas-e2e')
                self.assertEqual(prot.request_app('notas-e2e', method='GET', path='/artifact-ro-check').body, b'ARTIFACT_RO_OK')
                self.assertEqual(
                    prot.request_app('notas-e2e', method='POST', path='/api/notes',
                                     headers=(('Content-Type', 'application/json'),),
                                     body=b'{"text":"nota-protegida"}').status,
                    201,
                )
                prot.restart_app('notas-e2e')
                notes = json.loads(prot.request_app('notas-e2e', method='GET', path='/api/notes').body.decode('utf-8'))['notes']
                self.assertEqual(notes, ['nota-protegida'])

            deliv_mgr = DeliveryModalityManager(core_service=core, trust_store=trust, protected_data_root=prot_root)
            rec_prot = deliv_mgr.record_protected_delivery('notas-e2e', request_id='req-rec-prot')
            self.assertEqual(rec_prot['status'], 'DELIVERED')
            self.assertTrue(rec_prot['harness_protection_applies'])

            # 4c. Exportação verificada B3.9 + smoke standalone + GUIDE.md (E2E-03)
            rec_exp = deliv_mgr.export_and_verify_delivery(
                int_run_id, artifact_digest=art_digest, output_dir=export_dir,
                smoke_checks=smoke_checks, request_id='req-rec-exp',
            )
            self.assertEqual(rec_exp['status'], 'DELIVERED')
            self.assertFalse(rec_exp['harness_protection_applies'])
            self.assertTrue(verify_export_bundle(export_dir))
            self.assertIn(EXPORT_SECURITY_NOTICE, (export_dir / 'GUIDE.md').read_text(encoding='utf-8'))

            # 5. Auditoria final SQLite v13 + consulta pós-entrega da sessão de descoberta
            doc_post = core.doctor(db_path=db_path, store_dir=trust.root)
            self.assertEqual(doc_post['overall_status'], 'READY', doc_post)
            db_check = next(c for c in doc_post['checks'] if c['id'] == 'database')
            self.assertEqual(db_check['details']['schema_version'], 13)
            self.assertEqual(db_check['details']['runs_checked'], 3)
            self.assertEqual(flow.show(sid)['status'], 'SPEC_READY')


if __name__ == '__main__':
    unittest.main()
