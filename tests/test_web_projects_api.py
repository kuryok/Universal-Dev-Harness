"""Testes HTTP complementares para gerenciamento multi-projeto e troca segura (FE-23 T1)."""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_discovery_flow import DRAFT, SKILL
from tests.test_guided_ui import _http_req
from tests.test_web_jobs import _wait_terminal_http
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.discovery.discovery_flow import DiscoveryConfig
from udh.web.server import GuidedWebServer


def _hdr(port: int, token: str) -> dict[str, str]:
    return {
        'X-UDH-Token': token,
        'Origin': f'http://127.0.0.1:{port}',
        'Sec-Fetch-Site': 'same-origin',
    }


def _json_req(port: int, method: str, path: str, headers: dict, body: dict | None = None):
    raw = b'' if body is None else json.dumps(body).encode('utf-8')
    st, rh, resp = _http_req(port, method, path, headers=headers, body=raw)
    return st, rh, json.loads(resp.decode('utf-8'))


class WebProjectsApiTests(unittest.TestCase):
    def test_legacy_mode_read_only_and_409_unconfigured(self):
        with tempfile.TemporaryDirectory(prefix='udh-web-proj-legacy-') as tmp:
            root = Path(tmp)
            core = CoreService(SQLiteStore(root / 'state.db'))
            core.initialize(schema_version=13)
            trust = TrustStore(root / 'trust')
            token = 'legacy-proj-token-0123456789'
            srv = GuidedWebServer(core_service=core, trust_store=trust, session_token=token)
            srv.start()
            try:
                hdr = _hdr(srv.port, token)
                st, _, data = _json_req(srv.port, 'GET', '/api/projects', hdr)
                self.assertEqual(st, 200)
                self.assertFalse(data['multi_project_enabled'])
                self.assertEqual(data['active_project_id'], 'default')
                self.assertEqual(data['total'], 1)
                self.assertFalse(data['projects'][0]['managed'])
                self.assertTrue(data['projects'][0]['active'])
                self.assertEqual(data['projects'][0]['schema_version'], 13)
                self.assertNotIn(str(root), json.dumps(data))

                st, _, detail = _json_req(srv.port, 'GET', '/api/projects/default', hdr)
                self.assertEqual(st, 200)
                self.assertEqual(detail['project']['project_id'], 'default')

                st, _, missing = _json_req(srv.port, 'GET', f'/api/projects/{uuid4()}', hdr)
                self.assertEqual(st, 404)
                self.assertEqual(missing['reason_code'], 'PROJECT_NOT_FOUND')

                st, _, create_err = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'Novo', 'request_id': 'r1'},
                )
                self.assertEqual(st, 409)
                self.assertEqual(create_err['reason_code'], 'PROJECTS_ROOT_UNCONFIGURED')

                st, _, select_err = _json_req(srv.port, 'POST', '/api/projects/default/select', hdr, {})
                self.assertEqual(st, 409)
                self.assertEqual(select_err['reason_code'], 'PROJECTS_ROOT_UNCONFIGURED')
            finally:
                srv.stop()

    def test_multi_project_isolation_switch_noop_and_restart_persistence(self):
        with tempfile.TemporaryDirectory(prefix='udh-web-proj-multi-') as tmp:
            root = Path(tmp)
            projects_root = root / 'projects-root'
            projects_root.mkdir()
            token = 'multi-proj-token-0123456789'

            srv = GuidedWebServer(projects_root=projects_root, session_token=token)
            srv.start()
            try:
                hdr = _hdr(srv.port, token)
                st, _, listed = _json_req(srv.port, 'GET', '/api/projects', hdr)
                self.assertEqual(st, 200)
                self.assertTrue(listed['multi_project_enabled'])
                self.assertEqual(listed['total'], 1)
                proj_a_id = listed['active_project_id']
                self.assertNotIn(str(projects_root), json.dumps(listed))

                # Criar projeto B sem auto-selecionar
                st, _, created_b = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'Projeto B', 'description': 'Isolado', 'request_id': 'create-b'},
                )
                self.assertEqual(st, 201)
                proj_b_id = created_b['project']['project_id']
                self.assertEqual(created_b['active_project_id'], proj_a_id)
                self.assertFalse(created_b['project']['active'])

                # Criar run no Projeto A
                st, _, run_a = _json_req(
                    srv.port, 'POST', '/api/runs', hdr,
                    {'spec_id': 'spec-a', 'spec_version': '1', 'request_id': 'run-a-1'},
                )
                self.assertEqual(st, 201)
                run_a_id = run_a['run']['run_id']

                # No-op idempotente ao selecionar o projeto já ativo
                st, _, noop = _json_req(srv.port, 'POST', f'/api/projects/{proj_a_id}/select', hdr, {})
                self.assertEqual(st, 200)
                self.assertFalse(noop['switched'])
                self.assertEqual(noop['active_project_id'], proj_a_id)

                # Trocar para Projeto B
                st, _, switched_b = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                self.assertEqual(st, 200)
                self.assertTrue(switched_b['switched'])
                self.assertEqual(switched_b['active_project_id'], proj_b_id)

                # Projeto B não enxerga run de A e jobs/eventos foram limpos
                st, _, runs_b = _json_req(srv.port, 'GET', '/api/runs?limit=10&offset=0', hdr)
                self.assertEqual(st, 200)
                self.assertEqual(runs_b['total'], 0)
                st, _, missing_a = _json_req(srv.port, 'GET', f'/api/runs/{run_a_id}', hdr)
                self.assertEqual(st, 404)
                st, _, jobs_b = _json_req(srv.port, 'GET', '/api/jobs', hdr)
                self.assertEqual(st, 200)
                self.assertEqual(jobs_b['total'], 0)
                st, _, events_b = _json_req(srv.port, 'GET', '/api/events', hdr)
                self.assertEqual(st, 200)
                self.assertEqual(events_b['latest_seq'], 0)

                # Criar run no Projeto B
                st, _, run_b = _json_req(
                    srv.port, 'POST', '/api/runs', hdr,
                    {'spec_id': 'spec-b', 'spec_version': '1', 'request_id': 'run-b-1'},
                )
                self.assertEqual(st, 201)
                run_b_id = run_b['run']['run_id']
            finally:
                srv.stop()

            # Reiniciar servidor sobre o mesmo --projects-root: deve manter Projeto B ativo
            srv2 = GuidedWebServer(projects_root=projects_root, session_token=token)
            srv2.start()
            try:
                hdr2 = _hdr(srv2.port, token)
                st, _, listed2 = _json_req(srv2.port, 'GET', '/api/projects', hdr2)
                self.assertEqual(st, 200)
                self.assertEqual(listed2['active_project_id'], proj_b_id)
                st, _, runs_b2 = _json_req(srv2.port, 'GET', '/api/runs?limit=10&offset=0', hdr2)
                self.assertEqual(runs_b2['total'], 1)
                self.assertEqual(runs_b2['runs'][0]['run_id'], run_b_id)

                # Voltar para Projeto A e confirmar isolamento preservado
                st, _, back_a = _json_req(srv2.port, 'POST', f'/api/projects/{proj_a_id}/select', hdr2, {})
                self.assertEqual(st, 200)
                self.assertTrue(back_a['switched'])
                st, _, runs_a2 = _json_req(srv2.port, 'GET', '/api/runs?limit=10&offset=0', hdr2)
                self.assertEqual(runs_a2['total'], 1)
                self.assertEqual(runs_a2['runs'][0]['run_id'], run_a_id)
            finally:
                srv2.stop()

    def test_switch_blocks_fail_closed_409_for_all_active_operations(self):
        with tempfile.TemporaryDirectory(prefix='udh-web-proj-busy-') as tmp:
            root = Path(tmp)
            projects_root = root / 'projects-root'
            projects_root.mkdir()
            token = 'busy-proj-token-0123456789'
            srv = GuidedWebServer(projects_root=projects_root, session_token=token)
            srv.start()
            try:
                hdr = _hdr(srv.port, token)
                st, _, created_b = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'Projeto B', 'request_id': 'b-busy'},
                )
                self.assertEqual(st, 201)
                proj_b_id = created_b['project']['project_id']

                # (a) Job ativo bloqueia troca; no-op continua ok; após concluir, troca reseta jobs/eventos
                started = threading.Event()
                release = threading.Event()

                def _slow_task(_cancel):
                    started.set()
                    release.wait(timeout=5.0)
                    return {'ok': True}

                job = srv.job_manager.submit(
                    kind='DOCTOR_CONFORMANCE',
                    request_id='busy-job',
                    fingerprint_payload={'case': 'busy'},
                    task_fn=_slow_task,
                )
                self.assertTrue(started.wait(timeout=2.0))
                st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                self.assertEqual(st, 409)
                self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')
                st, _, noop = _json_req(
                    srv.port, 'POST', f'/api/projects/{srv.active_project_id}/select', hdr, {},
                )
                self.assertEqual(st, 200)
                self.assertFalse(noop['switched'])
                release.set()
                _wait_terminal_http(srv, hdr, job['job_id'])

                # (b) Preview ativo
                with patch.object(srv.preview_manager, 'has_active_sessions', return_value=True):
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')

                # (c) App protegido ativo
                srv.protected_app_manager = SimpleNamespace(has_active_sessions=lambda: True)
                try:
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')
                finally:
                    srv.protected_app_manager = None

                # (c2) Host ativo em ProtectedAccess mesmo com protected_app_manager=None
                fake_app = {
                    'app_id': 'demo-app',
                    'running': True,
                    'revision': 1,
                    'artifact_digest': 'a' * 64,
                }
                srv.protected_access.issue(fake_app, object(), port=srv.port)
                try:
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')
                    with srv.protected_access._lock:
                        self.assertTrue(srv.protected_access._hosts)
                finally:
                    srv.protected_access.clear()

                # (d) Operação de dependências ativa
                with srv.dependency_condition:
                    srv.dependency_active = 1
                try:
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')
                finally:
                    with srv.dependency_condition:
                        srv.dependency_active = 0

                # (e) Lock de workspace ocupado
                srv.workspace_operation_lock.acquire()
                try:
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')
                finally:
                    srv.workspace_operation_lock.release()

                # (f) Mutação HTTP concorrente (simulada pelo gate)
                with srv._project_gate.request_lease(is_mutating=True):
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_BUSY')

                # Troca simultânea (incluindo no-op no projeto atual): 409 PROJECT_SWITCH_IN_PROGRESS
                with srv._project_gate._cond:
                    srv._project_gate._switching = True
                try:
                    st, _, err = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_IN_PROGRESS')
                    st, _, err = _json_req(
                        srv.port, 'POST', f'/api/projects/{srv.active_project_id}/select', hdr, {},
                    )
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_IN_PROGRESS')
                    st, _, err = _json_req(
                        srv.port, 'POST', '/api/runs', hdr,
                        {'spec_id': 's', 'spec_version': '1', 'request_id': 'r-sw'},
                    )
                    self.assertEqual(st, 409)
                    self.assertEqual(err['reason_code'], 'PROJECT_SWITCH_IN_PROGRESS')
                finally:
                    with srv._project_gate._cond:
                        srv._project_gate._switching = False
                        srv._project_gate._cond.notify_all()

                # Rollback completo se reset_for_project_switch falhar após set_active_project
                proj_a_id = srv.active_project_id
                with patch.object(srv.job_manager, 'reset_for_project_switch', side_effect=RuntimeError('boom')):
                    with self.assertRaises(RuntimeError):
                        srv.select_project_payload(proj_b_id)
                self.assertEqual(srv.active_project_id, proj_a_id)
                self.assertEqual(srv.project_registry.active_project_id(), proj_a_id)

                # Agora ocioso: troca sucede e limpa o job concluído e eventos
                st, _, ok_sw = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                self.assertEqual(st, 200)
                self.assertTrue(ok_sw['switched'])
                st, _, jobs_after = _json_req(srv.port, 'GET', '/api/jobs', hdr)
                self.assertEqual(jobs_after['total'], 0)
                st, _, events_after = _json_req(srv.port, 'GET', '/api/events', hdr)
                self.assertEqual(events_after['latest_seq'], 0)
            finally:
                srv.stop()

    def test_b17_strict_validation_redaction_and_discovery_rebind(self):
        with tempfile.TemporaryDirectory(prefix='udh-web-proj-b17-') as tmp:
            root = Path(tmp)
            projects_root = root / 'projects-root'
            projects_root.mkdir()
            dummy_trust = TrustStore(root / 'dummy-trust')
            cli = root / 'tools' / 'openspec'
            cfg = DiscoveryConfig(SKILL, 11434, 'test-model', dummy_trust, cli, cli.parent)
            token = 'b17-proj-token-0123456789'

            srv = GuidedWebServer(
                projects_root=projects_root,
                session_token=token,
                discovery_config=cfg,
            )
            srv.start()
            try:
                hdr = _hdr(srv.port, token)
                # Sem token -> 401
                st, _, _ = _http_req(srv.port, 'GET', '/api/projects', headers={})
                self.assertEqual(st, 401)
                # Método inválido -> 405
                st, _, _ = _http_req(srv.port, 'DELETE', '/api/projects', headers=hdr)
                self.assertEqual(st, 405)
                # ID inválido -> 400
                st, _, err = _json_req(srv.port, 'GET', '/api/projects/not-a-uuid', hdr)
                self.assertEqual(st, 400)
                self.assertEqual(err['reason_code'], 'INVALID_PROJECT_ID')
                # Campo inesperado -> 400
                st, _, _ = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'X', 'request_id': 'rx', 'extra': 1},
                )
                self.assertEqual(st, 400)
                # description: null -> 400 INVALID_PROJECT_INPUT
                st, _, err_null = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'X', 'description': None, 'request_id': 'rx-null'},
                )
                self.assertEqual(st, 400)
                self.assertEqual(err_null['reason_code'], 'INVALID_PROJECT_INPUT')
                # Corpo não vazio em /select -> 400
                st, _, created = _json_req(
                    srv.port, 'POST', '/api/projects', hdr,
                    {'name': 'Projeto Disc', 'request_id': 'rd'},
                )
                self.assertEqual(st, 201)
                proj_b_id = created['project']['project_id']
                self.assertTrue(created['project']['capabilities']['discovery_enabled'])
                st, _, _ = _json_req(
                    srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {'force': True},
                )
                self.assertEqual(st, 400)
                # Host inválido -> 421
                st, _, _ = _http_req(
                    srv.port, 'GET', '/api/projects',
                    headers={**hdr, 'Host': f'evil.example:{srv.port}'},
                )
                self.assertEqual(st, 421)

                # Trocar de projeto deve religar discovery_flow à TrustStore do novo projeto
                trust_a = srv.trust_store.root
                st, _, sw = _json_req(srv.port, 'POST', f'/api/projects/{proj_b_id}/select', hdr, {})
                self.assertEqual(st, 200)
                self.assertTrue(sw['switched'])
                self.assertNotEqual(srv.trust_store.root, trust_a)
                self.assertEqual(srv.discovery_config.trust_store.root, srv.trust_store.root)
                self.assertNotIn(str(projects_root), json.dumps(sw))

                # Sessão de descoberta no projeto B funciona com DRAFT mockado
                with patch('udh.discovery.discovery_flow.PiAdapter.run', return_value=SimpleNamespace(
                        ok=True, assistant_text=json.dumps(DRAFT))):
                    st, _, sess = _json_req(
                        srv.port, 'POST', '/api/discovery/sessions', hdr,
                        {'change_id': 'proj-b-disc', 'idea': 'App isolado B'},
                    )
                    self.assertEqual(st, 201)
                    self.assertEqual(sess['session']['change_id'], 'proj-b-disc')
            finally:
                srv.stop()


if __name__ == '__main__':
    unittest.main()
