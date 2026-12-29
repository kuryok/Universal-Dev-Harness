"""Testes focados das rotas HTTP FE-11, saldo FE-12 e FE-21 (Change 10 T1)."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_guided_ui import _http_req
from tests.test_pdf_extract import pages_pdf, stream as pdf_stream
from tests.test_providers_and_credentials import _FakeCatalogConn
from tests.test_web_api_hardening import _healthy_fake_probes
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.knowledge.project_docs import DocBudget, PdfBudget
from udh.knowledge.skill_catalog import SkillCatalogError
from udh.web.server import GuidedWebServer


def _conformant_probes(*, overall_not_ready: bool = False) -> dict:
    probes = _healthy_fake_probes()
    if overall_not_ready:
        probes['podman'] = {'available': False, 'reason': 'missing'}
    probes['runtime_components'] = {
        'adapters': {
            'pi': {
                'image_present': True,
                'image_digest': 'sha256:' + '1' * 64,
                'conformance': {'status': 'PASS', 'details': {'conformance_tool_mode': 'strict'}},
            },
            'opencode': {
                'image_present': True,
                'image_digest': 'sha256:' + '2' * 64,
                'conformance': {'status': 'PASS', 'details': {'conformance_tool_mode': 'strict'}},
            },
        },
    }
    return probes


class WebCoreAndKnowledgeApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c10-t1-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'state.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.creds_dir = self.root / 'credentials'
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        (self.workspace / 'app.py').write_text('print("hello udh")\n', encoding='utf-8')
        self.docs_root = self.workspace / 'docs'
        self.docs_root.mkdir()
        (self.docs_root / 'guide.md').write_text(
            '# Visão Geral\nLinha inicial.\n\n## Instalação\nPasso 1.\nPasso 2.\n',
            encoding='utf-8',
        )
        (self.docs_root / 'notes.txt').write_text('Nota A\nNota B\n', encoding='utf-8')
        (self.docs_root / 'manual.pdf').write_bytes(
            pages_pdf(pdf_stream(b'BT /F 12 Tf 72 720 Td (Pagina Um) Tj ET'))
        )
        (self.docs_root / 'two-pages.pdf').write_bytes(
            pages_pdf(
                pdf_stream(b'BT /F 12 Tf 72 720 Td (P1) Tj ET'),
                pdf_stream(b'BT /F 12 Tf 72 720 Td (P2) Tj ET'),
            )
        )
        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=13)
        self.token = 'c10-t1-test-token-0123456789abcdef'
        self.server = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            credentials_dir=self.creds_dir,
            session_token=self.token,
            doctor_env_probes=_conformant_probes(),
            workspace_dir=self.workspace,
            docs_root=self.docs_root,
            provider_connection_factories={
                'opencode_zen_free': lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'data': [{'id': 'glm-4.5-free'}, {'id': 'alpha-free'}]}).encode(),
                ),
                'local_discovery': lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'data': [{'id': 'qwen2.5:7b'}]}).encode(),
                ),
                'openrouter_free': lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'data': [{'id': 'qwen/free:free', 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode(),
                ),
                'openai': lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'data': [{'id': 'gpt-4.1-mini'}, {'id': 'gpt-4.1'}]}).encode(),
                ),
                'gemini': lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'data': [{'id': 'models/gemini-2.5-flash'}]}).encode(),
                ),
            },
        )
        self.server.start()
        self.hdr = {
            'X-UDH-Token': self.token,
            'Origin': f'http://127.0.0.1:{self.server.port}',
            'Sec-Fetch-Site': 'same-origin',
        }

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def test_workspace_and_docs_root_validation_and_disjunction(self):
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, workspace_dir='relative/ws')
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, workspace_dir=self.trust.root)
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, workspace_dir=self.root)
        with self.assertRaises(CoreError):
            GuidedWebServer(
                core_service=self.core,
                trust_store=self.trust,
                credentials_dir=self.creds_dir,
                docs_root=self.creds_dir,
            )
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, docs_root=self.trust.root)

        if hasattr(os, 'symlink'):
            ws_link = self.root / 'ws-symlink'
            ws_link.symlink_to(self.workspace)
            with self.assertRaises(CoreError):
                GuidedWebServer(core_service=self.core, trust_store=self.trust, workspace_dir=ws_link)
            docs_link = self.root / 'docs-symlink'
            docs_link.symlink_to(self.docs_root)
            with self.assertRaises(CoreError):
                GuidedWebServer(core_service=self.core, trust_store=self.trust, docs_root=docs_link)

    def test_unconfigured_workspace_and_docs_root_fail_closed_with_409(self):
        bare = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            credentials_dir=self.root / 'bare-creds',
            session_token=self.token,
            doctor_env_probes=_conformant_probes(),
        )
        bare.start()
        try:
            hdr = {
                'X-UDH-Token': self.token,
                'Origin': f'http://127.0.0.1:{bare.port}',
                'Sec-Fetch-Site': 'same-origin',
            }
            run = self.core.create('spec-bare', '1', 'bare-create')
            self.core.start(run.run_id, 0, 'bare-start')

            st, _, b = _http_req(
                bare.port, 'POST', f'/api/runs/{run.run_id}/promote', headers=hdr,
                body=json.dumps({'request_id': 'bare-promo'}).encode(),
            )
            self.assertEqual(st, 409)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'WORKSPACE_UNCONFIGURED')

            st, _, b = _http_req(bare.port, 'GET', '/api/docs', headers=hdr)
            self.assertEqual(st, 409)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'DOCS_ROOT_UNCONFIGURED')

            st, _, b = _http_req(
                bare.port, 'POST', '/api/docs/read', headers=hdr,
                body=json.dumps({'rel_path': 'guide.md'}).encode(),
            )
            self.assertEqual(st, 409)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'DOCS_ROOT_UNCONFIGURED')

            st, _, b = _http_req(
                bare.port, 'POST', '/api/docs/read-batch', headers=hdr,
                body=json.dumps({'queries': [{'rel_path': 'guide.md'}]}).encode(),
            )
            self.assertEqual(st, 409)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'DOCS_ROOT_UNCONFIGURED')
        finally:
            bare.stop()

    def test_promote_policy_evidence_checkpoint_and_complete_lifecycle(self):
        run = self.core.create('spec-c10', '1.0', 'c10-run-1')
        self.core.start(run.run_id, 0, 'c10-start-1')

        # Promote: sem evidence_path e idempotente
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/promote', headers=self.hdr,
            body=json.dumps({'request_id': 'c10-promo-1'}).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        promo = json.loads(b.decode())
        self.assertNotIn('evidence_path', promo)
        self.assertEqual(promo['evidence']['kind'], 'ARTIFACT_PROMOTION')
        promo_ev_id = promo['evidence']['evidence_id']
        digest = promo['artifact_manifest']['artifact_digest']

        # Pre-validação de request_id e sanitização DEF-04 em erro pós-startup
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/promote', headers=self.hdr,
            body=json.dumps({'request_id': '   '}).encode(),
        )
        self.assertEqual(st, 400)

        from udh.core.trust_store import TrustStoreError
        with patch.object(
            self.core, 'promote_run_artifact',
            side_effect=TrustStoreError(f'Symlink proibido em {self.workspace}/bad'),
        ):
            st, _, b = _http_req(
                self.server.port, 'POST', f'/api/runs/{run.run_id}/promote', headers=self.hdr,
                body=json.dumps({'request_id': 'c10-promo-err'}).encode(),
            )
            self.assertEqual(st, 400)
            self.assertNotIn(str(self.workspace), b.decode())

        # Evidence read + integrity check
        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/evidence/{promo_ev_id}', headers=self.hdr,
        )
        self.assertEqual(st, 200, b.decode())
        ev_resp = json.loads(b.decode())
        self.assertEqual(ev_resp['evidence_ref']['evidence_id'], promo_ev_id)
        self.assertEqual(ev_resp['payload']['artifact_digest'], digest)

        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/evidence/{uuid4()}', headers=self.hdr,
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'EVIDENCE_NOT_FOUND')

        # Policy
        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/policy?action=EXECUTE_AGENT&adapter=pi', headers=self.hdr,
        )
        self.assertEqual(st, 200, b.decode())
        self.assertEqual(json.loads(b.decode())['policy']['decision'], 'ALLOW')

        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/policy?action=DELIVER_ARTIFACT', headers=self.hdr,
        )
        self.assertEqual(st, 200, b.decode())
        self.assertEqual(json.loads(b.decode())['policy']['decision'], 'DENY')

        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/policy?action=INVALID', headers=self.hdr,
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_QUERY')

        # Checkpoint com pendência UNKNOWN bloqueia política e depois limpa
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/checkpoints', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-chk-1',
                'last_confirmed_step': 'STEP_1',
                'unknown_pendencies': ['ext-pending'],
            }).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        self.assertEqual(json.loads(b.decode())['checkpoint']['last_confirmed_step'], 'STEP_1')

        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/checkpoints', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-chk-2',
                'last_confirmed_step': 'STEP_2',
                'unknown_pendencies': [],
            }).encode(),
        )
        self.assertEqual(st, 200, b.decode())

        # Complete: falha se evidence_id não existe ou não é TRUSTED_EXECUTOR ou foi adulterado
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/complete', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-comp-missing',
                'evidence_id': str(uuid4()),
            }).encode(),
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'STATE_CONFLICT')

        # Gravar AT_RESULT não confiável (OPERATOR_LOCAL) -> deve recusar com 409 STATE_CONFLICT
        untrusted_path, untrusted_sha = self.trust.save_evidence(run.run_id, 'op-at-1', {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'op-at-1',
            'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
        })
        untrusted_ev = self.core.record_evidence(
            run.run_id, 'op-at-1', kind='AT_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=untrusted_sha,
            collector_route='OPERATOR_LOCAL',
            summary_ref=str(untrusted_path.relative_to(self.trust.root)),
        )
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/complete', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-comp-untrusted',
                'evidence_id': untrusted_ev['evidence_id'],
            }).encode(),
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'STATE_CONFLICT')

        # Gravar AT_RESULT TRUSTED_EXECUTOR adulterado e outro válido para concluir
        tampered_path, tampered_sha = self.trust.save_evidence(run.run_id, 'tr-at-bad', {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'tr-at-bad',
            'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
        })
        tampered_ev = self.core.record_evidence(
            run.run_id, 'tr-at-bad', kind='AT_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=tampered_sha,
            collector_route='TRUSTED_EXECUTOR',
            summary_ref=str(tampered_path.relative_to(self.trust.root)),
        )
        os.chmod(tampered_path, 0o644)
        tampered_path.write_text('{"corrupted":true}\n', encoding='utf-8')
        os.chmod(tampered_path, 0o444)

        st, _, b = _http_req(
            self.server.port, 'GET', f'/api/runs/{run.run_id}/evidence/{tampered_ev["evidence_id"]}',
            headers=self.hdr,
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'EVIDENCE_INTEGRITY_VIOLATION')
        self.assertNotIn(str(self.trust.root), b.decode())

        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/complete', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-comp-tamper',
                'evidence_id': tampered_ev['evidence_id'],
            }).encode(),
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'EVIDENCE_INTEGRITY_VIOLATION')

        at_report = {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'tr-at-1',
            'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
        }
        tr_path, tr_sha = self.trust.save_evidence(run.run_id, 'tr-at-1', at_report)
        tr_ev = self.core.record_evidence(
            run.run_id, 'tr-at-1', kind='AT_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=tr_sha,
            collector_route='TRUSTED_EXECUTOR',
            summary_ref=str(tr_path.relative_to(self.trust.root)),
        )
        tr_ev_id = tr_ev['evidence_id']

        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/complete', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-comp-ok',
                'evidence_id': tr_ev_id,
            }).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        comp = json.loads(b.decode())
        self.assertEqual(comp['completion']['to_state'], 'DONE')
        self.assertEqual(comp['run']['state'], 'DONE')

        # Replay idempotente
        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/complete', headers=self.hdr,
            body=json.dumps({
                'expected_revision': 1,
                'request_id': 'c10-comp-ok',
                'evidence_id': tr_ev_id,
            }).encode(),
        )
        self.assertEqual(st, 200, b.decode())

    def test_complete_rejects_superseded_at_inside_transaction(self):
        run = self.core.create('spec-at-vigente', '1', 'vigente-criar')
        self.core.start(run.run_id, 0, 'vigente-iniciar')
        route = f'/api/runs/{run.run_id}/complete'

        def promote(request_id, created_at):
            with patch('udh.core.service._utc_now', return_value=created_at):
                result = self.core.promote_run_artifact(
                    run.run_id, request_id, self.workspace, trust_store=self.trust,
                )
            return result['artifact_manifest']['artifact_digest']

        def record_at(request_id, digest, verdict, created_at):
            report = {
                'schema_version': 1, 'run_id': run.run_id, 'request_id': request_id,
                'kind': 'AT_RESULT', 'verdict': verdict, 'artifact_digest': digest,
            }
            path, evidence_sha = self.trust.save_evidence(run.run_id, request_id, report)
            with patch('udh.core.service._utc_now', return_value=created_at):
                return self.core.record_evidence(
                    run.run_id, request_id, kind='AT_RESULT', verdict=verdict,
                    artifact_digest=digest, evidence_sha256=evidence_sha,
                    collector_route='TRUSTED_EXECUTOR',
                    summary_ref=str(path.relative_to(self.trust.root)),
                )['evidence_id']

        def complete(evidence_id, request_id):
            return _http_req(
                self.server.port, 'POST', route, headers=self.hdr,
                body=json.dumps({'expected_revision': 1, 'request_id': request_id,
                                 'evidence_id': evidence_id}).encode(),
            )

        old_digest = promote('artefato-inicial', '2030-01-01T00:00:00Z')
        old_at = record_at('aceite-inicial', old_digest, 'PASS', '2030-01-01T00:00:01Z')
        original_complete = self.core.complete

        def complete_after_at_changes(*args, **kwargs):
            record_at('aceite-reprovado', old_digest, 'FAIL', '2030-01-01T00:00:02Z')
            return original_complete(*args, **kwargs)

        # Simula a ordem em que o outro cliente grava depois das verificações HTTP,
        # mas antes de a conexão de conclusão adquirir sua transação de escrita.
        with patch.object(self.core, 'complete', side_effect=complete_after_at_changes):
            status, _, body = complete(old_at, 'concluir-apos-falha')
        self.assertEqual(status, 409, body.decode())
        self.assertEqual(json.loads(body)['reason_code'], 'STATE_CONFLICT')
        current = self.core.show(run.run_id)
        self.assertEqual((current.state, current.revision), ('IN_PROGRESS', 1))
        self.assertNotIn('concluir-apos-falha', [event.request_id for event in current.events])

        (self.workspace / 'app.py').write_text('print("segunda versão")\n', encoding='utf-8')
        new_digest = promote('artefato-atual', '2030-01-01T00:00:03Z')
        status, _, body = complete(old_at, 'concluir-digest-antigo')
        self.assertEqual(status, 409, body.decode())
        self.assertEqual(json.loads(body)['reason_code'], 'STATE_CONFLICT')
        new_at = record_at('aceite-atual', new_digest, 'PASS', '2030-01-01T00:00:04Z')
        status, _, body = complete(new_at, 'concluir-aceite-atual')
        self.assertEqual(status, 200, body.decode())
        self.assertEqual(json.loads(body)['completion']['to_state'], 'DONE')
        replay_status, _, replay_body = complete(new_at, 'concluir-aceite-atual')
        self.assertEqual(replay_status, 200, replay_body.decode())
        self.assertEqual(json.loads(replay_body)['completion'], json.loads(body)['completion'])

    def test_adapters_and_fail_closed_not_ready_guard(self):
        st, _, b = _http_req(self.server.port, 'GET', '/api/adapters', headers=self.hdr)
        self.assertEqual(st, 200, b.decode())
        data = json.loads(b.decode())
        self.assertEqual(data['overall_status'], 'READY')
        self.assertEqual(data['selected_adapter']['selected_adapter'], 'pi')
        self.assertIsNone(data['selection_error'])
        self.assertEqual([a['preferred_default'] for a in data['adapters']], [True, False])

        st, _, b = _http_req(self.server.port, 'GET', '/api/adapters?preferred=opencode', headers=self.hdr)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(b.decode())['selected_adapter']['selected_adapter'], 'opencode')

        st, _, b = _http_req(self.server.port, 'GET', '/api/adapters?preferred=codex', headers=self.hdr)
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_QUERY')

        # NOT_READY com conformant_adapters preenchido no probe -> guarda fail-closed ADR-026
        srv_nr = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            credentials_dir=self.root / 'nr-creds',
            session_token=self.token,
            doctor_env_probes=_conformant_probes(overall_not_ready=True),
        )
        srv_nr.start()
        try:
            hdr_nr = {
                'X-UDH-Token': self.token,
                'Origin': f'http://127.0.0.1:{srv_nr.port}',
                'Sec-Fetch-Site': 'same-origin',
            }
            st, _, b = _http_req(srv_nr.port, 'GET', '/api/adapters', headers=hdr_nr)
            self.assertEqual(st, 200)
            nr_data = json.loads(b.decode())
            self.assertEqual(nr_data['overall_status'], 'NOT_READY')
            self.assertIsNone(nr_data['selected_adapter'])
            self.assertEqual(nr_data['selection_error']['reason_code'], 'NO_CONFORMANT_ADAPTER')
        finally:
            srv_nr.stop()

    def test_models_free_is_read_only_and_redacts_secrets(self):
        vault_file = self.creds_dir / 'providers.v1.json'
        self.assertFalse(vault_file.exists())

        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free', headers=self.hdr)
        self.assertEqual(st, 200, b.decode())
        zen = json.loads(b.decode())
        self.assertTrue(zen['ok'])
        self.assertEqual(zen['reason_code'], 'PROVIDER_READY')
        self.assertEqual(zen['models'], ['alpha-free', 'glm-4.5-free'])
        self.assertEqual(zen['models_count'], 2)
        self.assertIsNone(zen['explanation'])
        self.assertFalse(vault_file.exists(), 'GET /api/models/free não deve criar cofre em disco')

        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=local_discovery', headers=self.hdr)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(b.decode())['models'], ['qwen2.5:7b'])

        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=openrouter_free', headers=self.hdr)
        self.assertEqual(st, 200)
        or_unconf = json.loads(b.decode())
        self.assertFalse(or_unconf['ok'])
        self.assertEqual(or_unconf['reason_code'], 'PROVIDER_NOT_CONFIGURED')
        self.assertIsNotNone(or_unconf['explanation'])

        # Configurar openrouter_free desabilitado e depois com eco de segredo (DEF-04)
        secret = 'SK_SECRET_MODEL_ECHO_9999'
        self.server.provider_store.configure_provider('openrouter_free', {'api_key': secret, 'enabled': False})
        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=openrouter_free', headers=self.hdr)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'PROVIDER_DISABLED')

        self.server.provider_store.configure_provider('openrouter_free', {'api_key': secret, 'enabled': True})
        self.server.provider_connection_factories['openrouter_free'] = lambda: _FakeCatalogConn(
            200,
            json.dumps({'data': [{'id': f'{secret}:free', 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode(),
        )
        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=openrouter_free', headers=self.hdr)
        self.assertEqual(st, 200)
        self.assertNotIn(secret, b.decode())
        self.assertEqual(json.loads(b.decode())['reason_code'], 'SECRET_ECHO_BLOCKED')
        self.assertIsNone(self.server.provider_store.get_provider('openrouter_free')['last_tested_at'])

        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=unknown', headers=self.hdr)
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_QUERY')

        # /api/models/free permanece restrita aos 3 provedores gratuitos/locais (recusa openai)
        st, _, b = _http_req(self.server.port, 'GET', '/api/models/free?provider=openai', headers=self.hdr)
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_QUERY')

        # GET /api/models consulta qualquer um dos 7 provedores com campo mode e sem vazar segredo
        st, _, b = _http_req(self.server.port, 'GET', '/api/models?provider=openai', headers=self.hdr)
        self.assertEqual(st, 200)
        oa_unconf = json.loads(b.decode())
        self.assertEqual((oa_unconf['provider_id'], oa_unconf['mode'], oa_unconf['ok'], oa_unconf['reason_code']),
                         ('openai', 'cloud_paid', False, 'PROVIDER_NOT_CONFIGURED'))

        self.server.provider_store.configure_provider('openai', {'api_key': 'SK_OPENAI_MODELS_123456'})
        st, _, b = _http_req(self.server.port, 'GET', '/api/models?provider=openai', headers=self.hdr)
        self.assertEqual(st, 200, b.decode())
        oa_models = json.loads(b.decode())
        self.assertTrue(oa_models['ok'])
        self.assertEqual(oa_models['mode'], 'cloud_paid')
        self.assertEqual(oa_models['models'], ['gpt-4.1', 'gpt-4.1-mini'])
        self.assertNotIn('SK_OPENAI_MODELS_123456', b.decode())

        self.server.provider_store.configure_provider('gemini', {'api_key': 'SK_GEMINI_MODELS_123456'})
        st, _, b = _http_req(self.server.port, 'GET', '/api/models?provider=gemini', headers=self.hdr)
        self.assertEqual(st, 200, b.decode())
        gem_models = json.loads(b.decode())
        self.assertEqual(gem_models['models'], ['gemini-2.5-flash'])

        st, _, b = _http_req(self.server.port, 'GET', '/api/models?provider=unknown_cloud', headers=self.hdr)
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_QUERY')
        self.assertEqual(_http_req(self.server.port, 'POST', '/api/models', headers=self.hdr, body=b'{}')[0], 405)
        self.assertEqual(_http_req(self.server.port, 'GET', '/api/models')[0], 401)

    def test_docs_and_skills_endpoints_and_error_mapping(self):
        # GET /api/docs
        st, _, b = _http_req(self.server.port, 'GET', '/api/docs', headers=self.hdr)
        self.assertEqual(st, 200, b.decode())
        docs_res = json.loads(b.decode())
        self.assertEqual(docs_res['trust_boundary']['trust_level'], 'untrusted')
        self.assertEqual([d['relative_path'] for d in docs_res['docs']], ['guide.md', 'manual.pdf', 'notes.txt', 'two-pages.pdf'])

        # POST /api/docs/read (MD seção + PDF páginas)
        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': 'guide.md', 'section': 'Instalação'}).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        md_ex = json.loads(b.decode())['excerpt']
        self.assertEqual(md_ex['trust_boundary']['trust_level'], 'untrusted')
        self.assertIn('Passo 1.', md_ex['content'])

        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': 'manual.pdf', 'page_start': 1, 'page_end': 1}).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        pdf_ex = json.loads(b.decode())['excerpt']
        self.assertEqual(pdf_ex['media_type'], 'application/pdf')
        self.assertIn('Pagina Um', pdf_ex['content'])

        # POST /api/docs/read-batch
        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read-batch', headers=self.hdr,
            body=json.dumps({
                'queries': [
                    {'rel_path': 'guide.md', 'line_start': 1, 'line_end': 2},
                    {'rel_path': 'notes.txt', 'line_start': 1, 'line_end': 1},
                ],
            }).encode(),
        )
        self.assertEqual(st, 200, b.decode())
        batch = json.loads(b.decode())
        self.assertEqual(len(batch['excerpts']), 2)
        self.assertEqual(batch['trust_boundary']['trust_level'], 'untrusted')

        # Mapeamento de erros de docs (403, 404, 413, 400 bool)
        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': '../secret.txt'}).encode(),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'DOC_PATH_TRAVERSAL_FORBIDDEN')

        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': '.hidden.md'}).encode(),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'DOC_HIDDEN_PATH_FORBIDDEN')

        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': 'absent.md'}).encode(),
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'DOC_NOT_FOUND')

        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': 'guide.md', 'section': 'Inexistente'}).encode(),
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'DOC_SECTION_NOT_FOUND')

        st, _, b = _http_req(
            self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
            body=json.dumps({'rel_path': 'guide.md', 'line_start': True}).encode(),
        )
        self.assertEqual(st, 400)

        with patch(
            'udh.web.routes_knowledge.read_project_doc',
            side_effect=lambda *a, **kw: __import__('udh.knowledge.project_docs', fromlist=['read_project_doc']).read_project_doc(
                *a, **{**kw, 'budget': DocBudget(pdf_budget=PdfBudget(max_pages=1))},
            ),
        ):
            st, _, b = _http_req(
                self.server.port, 'POST', '/api/docs/read', headers=self.hdr,
                body=json.dumps({'rel_path': 'two-pages.pdf', 'page_start': 1, 'page_end': 2}).encode(),
            )
            self.assertEqual(st, 413)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'PDF_EXTRACTION_LIMIT_EXCEEDED')

        # GET /api/skills & GET /api/skills/{skill_id}
        st, _, b = _http_req(
            self.server.port, 'GET', '/api/skills?phase=REVIEW&stack_profile=python3-stdlib-web-v1', headers=self.hdr,
        )
        self.assertEqual(st, 200, b.decode())
        skills_res = json.loads(b.decode())
        self.assertEqual(skills_res['trust_boundary']['trust_level'], 'untrusted')
        self.assertEqual(skills_res['skills'][0]['skill_id'], 'security-best-practices')
        self.assertIsInstance(skills_res['skills'][0]['reference_pins'], list)
        self.assertIn('relative_path', skills_res['skills'][0]['reference_pins'][0])

        st, _, b = _http_req(
            self.server.port,
            'GET',
            '/api/skills/security-best-practices?phase=REVIEW&stack_profile=python3-stdlib-web-v1',
            headers=self.hdr,
        )
        self.assertEqual(st, 200, b.decode())
        loaded = json.loads(b.decode())['skill']
        self.assertEqual(loaded['trust_boundary']['trust_level'], 'untrusted')
        self.assertTrue(loaded['references'])

        st, _, b = _http_req(
            self.server.port, 'GET', '/api/skills/unknown-skill?phase=DISCOVER', headers=self.hdr,
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'SKILL_NOT_ALLOWLISTED')

        st, _, b = _http_req(
            self.server.port, 'GET', '/api/skills/security-best-practices?phase=DISCOVER', headers=self.hdr,
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'SKILL_NOT_ELIGIBLE')

        st, _, b = _http_req(
            self.server.port, 'GET', '/api/skills/BadUpper?phase=DISCOVER', headers=self.hdr,
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'NOT_FOUND')

        with patch('udh.web.routes_knowledge.load_skill', side_effect=SkillCatalogError('SKILL_PLATFORM_UNSUPPORTED')):
            st, _, b = _http_req(
                self.server.port, 'GET', '/api/skills/grill-with-docs-udh?phase=DISCOVER', headers=self.hdr,
            )
            self.assertEqual(st, 501)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'SKILL_PLATFORM_UNSUPPORTED')

    def test_t1_routes_b17_auth_methods_closed_keys_and_duplicate_json(self):
        run = self.core.create('spec-b17', '1', 'b17-run-1')

        # 401 TOKEN_REQUIRED e 403 ORIGIN_DENIED / CROSS_SITE_DENIED
        for path in ('/api/adapters', '/api/models/free', '/api/docs', '/api/skills?phase=REVIEW'):
            st, _, b = _http_req(self.server.port, 'GET', path)
            self.assertEqual(st, 401)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'TOKEN_REQUIRED')

            st, _, b = _http_req(
                self.server.port, 'GET', path,
                headers={'X-UDH-Token': self.token, 'Origin': 'http://evil.localhost:9999'},
            )
            self.assertEqual(st, 403)
            self.assertEqual(json.loads(b.decode())['reason_code'], 'ORIGIN_DENIED')

        st, _, b = _http_req(
            self.server.port, 'POST', f'/api/runs/{run.run_id}/promote',
            headers={**self.hdr, 'Sec-Fetch-Site': 'cross-site'},
            body=json.dumps({'request_id': 'x-site'}).encode(),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(b.decode())['reason_code'], 'CROSS_SITE_DENIED')

        # 405 METHOD_NOT_ALLOWED nas rotas T1
        method_cases = (
            ('GET', f'/api/runs/{run.run_id}/promote'),
            ('POST', f'/api/runs/{run.run_id}/policy?action=READ_RUN'),
            ('POST', f'/api/runs/{run.run_id}/evidence/{uuid4()}'),
            ('GET', f'/api/runs/{run.run_id}/checkpoints'),
            ('GET', f'/api/runs/{run.run_id}/complete'),
            ('POST', '/api/adapters'),
            ('POST', '/api/models/free'),
            ('POST', '/api/docs'),
            ('GET', '/api/docs/read'),
            ('GET', '/api/docs/read-batch'),
            ('POST', '/api/skills?phase=REVIEW'),
            ('POST', '/api/skills/grill-with-docs-udh?phase=DISCOVER'),
        )
        for method, path in method_cases:
            st, _, b = _http_req(
                self.server.port, method, path, headers=self.hdr,
                body=(b'{}' if method == 'POST' else b''),
            )
            self.assertEqual(st, 405, f'Esperado 405 para {method} {path}: {b.decode()}')
            self.assertEqual(json.loads(b.decode())['reason_code'], 'METHOD_NOT_ALLOWED')

        # Chaves desconhecidas (400 CORE_CONTRACT_ERROR) e chaves duplicadas JSON (400 INVALID_JSON)
        for path, payload in (
            (f'/api/runs/{run.run_id}/promote', {'request_id': 'r1', 'extra': True}),
            (f'/api/runs/{run.run_id}/checkpoints', {'expected_revision': 0, 'request_id': 'r2', 'last_confirmed_step': 's', 'extra': 1}),
            (f'/api/runs/{run.run_id}/complete', {'expected_revision': 0, 'request_id': 'r3', 'evidence_id': str(uuid4()), 'extra': 1}),
            ('/api/docs/read', {'rel_path': 'guide.md', 'extra': 1}),
            ('/api/docs/read-batch', {'queries': [{'rel_path': 'guide.md'}], 'extra': 1}),
        ):
            st, _, b = _http_req(self.server.port, 'POST', path, headers=self.hdr, body=json.dumps(payload).encode())
            self.assertEqual(st, 400, f'Esperado 400 para chave extra em {path}')
            self.assertEqual(json.loads(b.decode())['reason_code'], 'CORE_CONTRACT_ERROR')

            st, _, b = _http_req(self.server.port, 'POST', path, headers=self.hdr, body=b'{"request_id":"a","request_id":"b"}')
            self.assertEqual(st, 400, f'Esperado 400 para chave duplicada em {path}')
            self.assertEqual(json.loads(b.decode())['reason_code'], 'INVALID_JSON')


if __name__ == '__main__':
    unittest.main()
