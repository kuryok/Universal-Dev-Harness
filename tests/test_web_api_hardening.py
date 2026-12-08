"""Testes focados do endurecimento HTTP, CLI v13/--frontend-dist e contratos de API (Change 9 T1)."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_guided_ui import _http_req
from tests.test_ticket_persistence import approved, identity
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.transitions import NotFoundError
from udh.core.trust_store import TrustStore
from udh.execution import doctor as doctor_mod
from udh.web.server import GuidedWebServer, MAX_STATIC_ASSET_BYTES, load_smoke_checks_file


def _healthy_fake_probes() -> dict:
    return {
        'system': 'Linux',
        'machine': 'x86_64',
        'release': '6.12.0',
        'is_wsl2': False,
        'cgroup_v2_controllers': ['cpu', 'memory', 'pids'],
        'unprivileged_userns_clone': '1',
        'uid': 1000,
        'username': 'tester',
        'has_subuid': True,
        'has_subgid': True,
        'podman': {
            'available': True,
            'binary': '/usr/bin/podman',
            'rootless': True,
            'cgroup_version': 'v2',
            'podman_version': '5.4.2',
        },
    }


class WebApiHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c9-t1-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'state.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=13)
        self.token = 'c9-test-token-0123456789abcdef'
        self.server = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token=self.token,
            doctor_env_probes=_healthy_fake_probes(),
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

    def test_v13_initialization_and_existing_db_rules(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 13)
        finally:
            conn.close()
        self.assertEqual(self.core.initialize(schema_version=13), 13)

        db_v4 = self.root / 'v4.db'
        core_v4 = CoreService(SQLiteStore(db_v4))
        core_v4.initialize(schema_version=4)
        with self.assertRaises(CoreError):
            core_v4.initialize(schema_version=13)
        with self.assertRaises(CoreError):
            core_v4.initialize(schema_version=99)

    def test_start_managed_ticket_run_v13_uses_trust_store(self):
        spec = approved()
        ref = identity(spec)
        self.core.approve_ticket_input(spec)
        plan = self.core.materialize_ticket_plan(ref, expected_revision=1)
        self.core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=plan['plan_sha256'])

        fixtures = self.root / 'at-fixtures'
        fixtures.mkdir()
        (fixtures / 'test_sample.py').write_text(
            'class Example(TestCase):\n    def test_ok(self): pass\n',
            encoding='utf-8',
        )
        at_version = self.trust.seal_at_suite(fixtures)['at_version']
        manifest_sha = hashlib.sha256(
            (self.trust.root / 'sealed_at' / at_version[7:] / 'manifest.json').read_bytes()
        ).hexdigest()

        managed_run = self.core.create_managed_ticket_run(
            ref, approval_revision=1, plan_sha256=plan['plan_sha256'],
            ticket_id='A', request_id='m-managed-start', mode='STANDARD',
        )
        st_deny, _, body_deny = _http_req(
            self.server.port, 'POST', f'/api/runs/{managed_run.run_id}/start',
            headers=self.hdr,
            body=json.dumps({'expected_revision': 0, 'request_id': 'start-no-contract'}).encode(),
        )
        self.assertEqual(st_deny, 409)
        self.assertEqual(json.loads(body_deny.decode())['reason_code'], 'STATE_CONFLICT')

        self.core.register_managed_ticket_contract(
            managed_run.run_id, expected_revision=0, trust_store=self.trust,
            contract={
                'approval_ref': 'human-1',
                'at_version': at_version,
                'at_manifest_sha256': manifest_sha,
                'context_ids': [],
                'allowed_context_ids': [],
                'unresolved_gaps': [],
                'coverage': [{
                    'task_id': 'A',
                    'criterion_id': 'C1',
                    'test_ids': ['test_sample.Example.test_ok'],
                }],
            },
        )
        st_ok, _, body_ok = _http_req(
            self.server.port, 'POST', f'/api/runs/{managed_run.run_id}/start',
            headers=self.hdr,
            body=json.dumps({'expected_revision': 0, 'request_id': 'start-ok'}).encode(),
        )
        self.assertEqual(st_ok, 200, body_ok.decode())
        self.assertEqual(json.loads(body_ok.decode())['to_state'], 'IN_PROGRESS')

    def test_404_run_not_found_and_not_found_error_contract(self):
        missing_uuid = str(uuid4())
        with self.assertRaises(NotFoundError):
            self.core.show(missing_uuid)

        for method, path, payload in (
            ('GET', f'/api/runs/{missing_uuid}', b''),
            ('POST', f'/api/runs/{missing_uuid}/start', json.dumps({'expected_revision': 0, 'request_id': 'x1'}).encode()),
            ('POST', f'/api/runs/{missing_uuid}/block', json.dumps({'expected_revision': 0, 'request_id': 'x2', 'reason': 'r'}).encode()),
            ('POST', f'/api/runs/{missing_uuid}/unblock', json.dumps({'expected_revision': 0, 'request_id': 'x3', 'reason': 'r'}).encode()),
            ('POST', f'/api/runs/{missing_uuid}/deliver', json.dumps({'expected_revision': 0, 'request_id': 'x4'}).encode()),
        ):
            st, _, raw = _http_req(self.server.port, method, path, headers=self.hdr, body=payload)
            self.assertEqual(st, 404, f'Esperado 404 em {method} {path}: {raw.decode()}')
            data = json.loads(raw.decode())
            self.assertEqual(data['reason_code'], 'RUN_NOT_FOUND')
            self.assertEqual(data['explanation']['category'], 'FUNCTIONAL_FAILURE')

        st_bad_uuid, _, body_bad = _http_req(
            self.server.port, 'GET', '/api/runs/00000000-0000-0000-0000-00000000000z',
            headers=self.hdr,
        )
        self.assertEqual(st_bad_uuid, 404)
        self.assertEqual(json.loads(body_bad.decode())['reason_code'], 'NOT_FOUND')

        st_noncanon, _, body_noncanon = _http_req(
            self.server.port, 'GET', '/api/runs/ffffffff-ffff-ffff-ffff-ffffffffffff',
            headers=self.hdr,
        )
        self.assertEqual(st_noncanon, 404)
        self.assertEqual(json.loads(body_noncanon.decode())['reason_code'], 'RUN_NOT_FOUND')

        # Path de 36 chars [0-9a-f-] com hífens deslocados -> require_canonical_uuid -> 400 CORE_CONTRACT_ERROR
        st_bad_hyphen, _, body_bad_hyphen = _http_req(
            self.server.port, 'GET', '/api/runs/000000000000-0000-0000-0000-00000000',
            headers=self.hdr,
        )
        self.assertEqual(st_bad_hyphen, 400)
        self.assertEqual(json.loads(body_bad_hyphen.decode())['reason_code'], 'CORE_CONTRACT_ERROR')

        # Payload inválido em POST /api/runs -> 400 CORE_CONTRACT_ERROR
        st_empty, _, body_empty = _http_req(
            self.server.port, 'POST', '/api/runs', headers=self.hdr, body=b'{}',
        )
        self.assertEqual(st_empty, 400)
        self.assertEqual(json.loads(body_empty.decode())['reason_code'], 'CORE_CONTRACT_ERROR')

    def test_duplicate_json_keys_and_non_finite_rejected_at_http_edge(self):
        for raw_body in (
            b'{"spec_id":"a","spec_id":"b","spec_version":"1","request_id":"r1"}',
            b'{"spec_id":"a","spec_version":"1","request_id":"r2","nested":{"k":1,"k":2}}',
            b'{"spec_id":"a","spec_version":"1","request_id":"r3","x":NaN}',
            b'{"spec_id":"a","spec_version":"1","request_id":"r4","x":Infinity}',
            b'["not-an-object"]',
        ):
            st, _, raw = _http_req(self.server.port, 'POST', '/api/runs', headers=self.hdr, body=raw_body)
            self.assertEqual(st, 400, f'Corpo deveria falhar com 400: {raw_body!r}')
            self.assertEqual(json.loads(raw.decode())['reason_code'], 'INVALID_JSON')

    def test_get_api_runs_filtering_pagination_and_strict_query_validation(self):
        r1 = self.core.create('spec-alpha', '1.0', 'qr-1', ticket_id='T-1', mode='FAST')
        r2 = self.core.create('spec-alpha', '1.0', 'qr-2', ticket_id='T-2', mode='STANDARD')
        r3 = self.core.create('spec-beta', '1.0', 'qr-3', ticket_id='T-1', mode='DEEP')
        self.core.start(r2.run_id, 0, 'qr-start-2')
        self.core.block_v4(
            r3.run_id, 0, 'qr-block-3',
            category='ADMIN_PAUSE', reason_code='PAUSED', reason='Pausa de teste.', next_action='Retomar.',
        )

        st_all, _, b_all = _http_req(self.server.port, 'GET', '/api/runs?limit=2&offset=0', headers=self.hdr)
        self.assertEqual(st_all, 200, b_all.decode())
        p1 = json.loads(b_all.decode())
        self.assertEqual(p1['total'], 3)
        self.assertEqual(p1['limit'], 2)
        self.assertEqual(p1['offset'], 0)
        self.assertTrue(p1['has_more'])
        self.assertEqual(len(p1['runs']), 2)

        st_p2, _, b_p2 = _http_req(self.server.port, 'GET', '/api/runs?limit=2&offset=2', headers=self.hdr)
        self.assertEqual(st_p2, 200)
        p2 = json.loads(b_p2.decode())
        self.assertEqual(p2['total'], 3)
        self.assertFalse(p2['has_more'])
        self.assertEqual(len(p2['runs']), 1)

        seen_ids = [item['run_id'] for item in p1['runs'] + p2['runs']]
        self.assertEqual(set(seen_ids), {r1.run_id, r2.run_id, r3.run_id})

        st_f, _, b_f = _http_req(
            self.server.port, 'GET', '/api/runs?state=IN_PROGRESS&spec_id=spec-alpha&ticket_id=T-2',
            headers=self.hdr,
        )
        self.assertEqual(st_f, 200)
        pf = json.loads(b_f.decode())
        self.assertEqual(pf['total'], 1)
        self.assertEqual(pf['runs'][0]['run_id'], r2.run_id)

        for bad_query in (
            '/api/runs?unknown=1',
            '/api/runs?limit=1&limit=2',
            '/api/runs?limit=0',
            '/api/runs?limit=201',
            '/api/runs?limit=+10',
            '/api/runs?offset=-1',
            '/api/runs?state=INVALID',
            '/api/runs?spec_id=',
            '/api/runs?limit=1&&offset=0',
            '/api/runs?badflag',
            f'/api/runs?limit={"9" * 5000}',
            f'/api/runs?offset={"9" * 5000}',
            '/api/runs?offset=9999999999999999999999999',
            f'/api/runs?offset={(1 << 63)}',
        ):
            st_bad, _, b_bad = _http_req(self.server.port, 'GET', bad_query, headers=self.hdr)
            self.assertEqual(st_bad, 400, f'Esperado 400 para {bad_query[:40]}')
            self.assertEqual(json.loads(b_bad.decode())['reason_code'], 'INVALID_QUERY')

        st_max_off, _, b_max_off = _http_req(self.server.port, 'GET', f'/api/runs?offset={(1 << 63) - 1}', headers=self.hdr)
        self.assertEqual(st_max_off, 200)
        self.assertEqual(json.loads(b_max_off.decode())['runs'], [])
        with self.assertRaises(CoreError):
            self.core.query_runs(offset=(1 << 63))

        st_put, _, _ = _http_req(self.server.port, 'PUT', '/api/runs', headers=self.hdr, body=b'{}')
        self.assertEqual(st_put, 405)

    def test_overview_includes_db_check_and_doctor_endpoint_works_without_pwd(self):
        st_ov, _, b_ov = _http_req(self.server.port, 'GET', '/api/overview', headers=self.hdr)
        self.assertEqual(st_ov, 200)
        ov_health = json.loads(b_ov.decode())['health']
        self.assertEqual(ov_health['checks_total'], 6)
        self.assertEqual(ov_health['checks_ready'], 5)
        self.assertNotIn('DOCTOR_DATABASE_NOT_CONFIGURED', [a['reason_code'] for a in ov_health['alerts']])

        st_doc, _, b_doc = _http_req(self.server.port, 'GET', '/api/doctor?include_db=true', headers=self.hdr)
        self.assertEqual(st_doc, 200)
        doc_payload = json.loads(b_doc.decode())
        self.assertIn('raw', doc_payload)
        self.assertIn('health', doc_payload)
        raw_checks = {c['id']: c for c in doc_payload['raw']['checks']}
        self.assertEqual(raw_checks['database']['status'], 'READY')

        st_nodb, _, b_nodb = _http_req(self.server.port, 'GET', '/api/doctor?include_db=false', headers=self.hdr)
        self.assertEqual(st_nodb, 200)
        nodb_checks = {c['id']: c for c in json.loads(b_nodb.decode())['raw']['checks']}
        self.assertNotIn('database', nodb_checks)

        st_bad, _, b_bad = _http_req(self.server.port, 'GET', '/api/doctor?include_db=yes', headers=self.hdr)
        self.assertEqual(st_bad, 400)
        self.assertEqual(json.loads(b_bad.decode())['reason_code'], 'INVALID_QUERY')

        st_post, _, _ = _http_req(self.server.port, 'POST', '/api/doctor', headers=self.hdr, body=b'{}')
        self.assertEqual(st_post, 405)

        with patch.object(doctor_mod, 'pwd', None):
            probes = doctor_mod._collect_probes(None)
            self.assertIsInstance(probes['username'], str)
            self.assertTrue(probes['username'])

    def test_delivery_summary_environment_verified_is_honest(self):
        run = self.core.create('spec-env', '1.0', 'env-r1')
        self.core.start(run.run_id, 0, 'env-s1')
        summary_before = self.core.delivery_summary(run.run_id, trust_store=self.trust)
        self.assertIsNone(summary_before['environment_verified'])

        src = self.root / 'app-src'
        src.mkdir()
        (src / 'app.py').write_text('print("ok")\n', encoding='utf-8')
        promo = self.core.promote_run_artifact(run.run_id, 'env-promo', src, trust_store=self.trust)
        digest = promo['artifact_manifest']['artifact_digest']

        at_report = {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'env-at',
            'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
        }
        at_path, at_sha = self.trust.save_evidence(run.run_id, 'env-at', at_report)
        self.core.record_evidence(
            run.run_id, 'env-at', kind='AT_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=at_sha,
            collector_route='TRUSTED_EXECUTOR', summary_ref=str(at_path.relative_to(self.trust.root)),
        )

        # Smoke legado sem environment_verified -> deve permanecer None
        smoke_legacy = {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'env-smk-1',
            'kind': 'SMOKE_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
            'restart_verified': True,
        }
        sl_path, sl_sha = self.trust.save_evidence(run.run_id, 'env-smk-1', smoke_legacy)
        self.core.record_evidence(
            run.run_id, 'env-smk-1', kind='SMOKE_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=sl_sha,
            collector_route='TRUSTED_EXECUTOR', summary_ref=str(sl_path.relative_to(self.trust.root)),
        )
        self.assertIsNone(self.core.delivery_summary(run.run_id, trust_store=self.trust)['environment_verified'])

        # Smoke com environment_verified preenchido -> propagado fielmente
        smoke_verified = {
            'schema_version': 1, 'run_id': run.run_id, 'request_id': 'env-smk-2',
            'kind': 'SMOKE_RESULT', 'verdict': 'PASS', 'artifact_digest': digest,
            'restart_verified': True, 'environment_verified': 'linux-x86_64-podman-rootless-offline',
        }
        sv_path, sv_sha = self.trust.save_evidence(run.run_id, 'env-smk-2', smoke_verified)
        self.core.record_evidence(
            run.run_id, 'env-smk-2', kind='SMOKE_RESULT', verdict='PASS',
            artifact_digest=digest, evidence_sha256=sv_sha,
            collector_route='TRUSTED_EXECUTOR', summary_ref=str(sv_path.relative_to(self.trust.root)),
        )
        self.assertEqual(
            self.core.delivery_summary(run.run_id, trust_store=self.trust)['environment_verified'],
            'linux-x86_64-podman-rootless-offline',
        )

    def test_frontend_dist_serving_and_security_negative_matrix(self):
        dist = self.root / 'dist'
        assets = dist / 'assets'
        assets.mkdir(parents=True)
        (dist / 'index.html').write_text('<!doctype html><html><body>UDH Dist</body></html>', encoding='utf-8')
        (assets / 'main.js').write_text('console.log("ok");', encoding='utf-8')
        (assets / 'main.css').write_text('body { margin: 0; }', encoding='utf-8')
        (assets / 'logo.svg').write_text('<svg></svg>', encoding='utf-8')
        (dist / '.env').write_text('SECRET=nope', encoding='utf-8')
        (dist / 'script.py').write_text('print(1)', encoding='utf-8')
        (dist / 'huge.js').write_bytes(b'x' * (MAX_STATIC_ASSET_BYTES + 1))
        (dist / 'api').mkdir()
        (dist / 'api' / 'overview').write_text('fake-static', encoding='utf-8')

        outside = self.root / 'outside.txt'
        outside.write_text('fora-da-raiz', encoding='utf-8')
        os.symlink(outside, dist / 'leak.txt')
        outside_dir = self.root / 'outside_dir'
        outside_dir.mkdir()
        (outside_dir / 'secret.js').write_text('alert(1)', encoding='utf-8')
        os.symlink(outside_dir, dist / 'linked_dir')

        srv = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token=self.token,
            doctor_env_probes=_healthy_fake_probes(),
            frontend_dist_dir=dist,
        )
        srv.start()
        try:
            st_idx, hdr_idx, b_idx = _http_req(srv.port, 'GET', '/')
            self.assertEqual(st_idx, 200)
            self.assertIn(b'UDH Dist', b_idx)
            self.assertIn('content-security-policy', hdr_idx)
            self.assertEqual(hdr_idx['x-content-type-options'], ['nosniff'])

            st_head, _, b_head = _http_req(srv.port, 'HEAD', '/')
            self.assertEqual(st_head, 200)
            self.assertEqual(b_head, b'')

            for path, expected_ct in (
                ('/assets/main.js', 'application/javascript'),
                ('/assets/main.css', 'text/css'),
                ('/assets/logo.svg', 'image/svg+xml'),
            ):
                st, hdrs, _ = _http_req(srv.port, 'GET', path)
                self.assertEqual(st, 200)
                self.assertIn(expected_ct, hdrs['content-type'][0])

            # /api/* nunca é servido a partir de frontend_dist_dir
            st_api_no_tok, _, _ = _http_req(srv.port, 'GET', '/api/overview')
            self.assertEqual(st_api_no_tok, 401)

            # Matriz negativa de caminhos e métodos
            for bad_path in (
                '/leak.txt',
                '/linked_dir/secret.js',
                '/../outside.txt',
                '/%2e%2e/outside.txt',
                '/assets\\main.js',
                '/.env',
                '/script.py',
                '/assets/',
                '/inexistente.js',
            ):
                st_neg, _, _ = _http_req(srv.port, 'GET', bad_path)
                self.assertEqual(st_neg, 404, f'Esperado 404 para {bad_path}')

            st_huge, _, body_huge = _http_req(srv.port, 'GET', '/huge.js')
            self.assertEqual(st_huge, 413)
            self.assertEqual(json.loads(body_huge.decode())['reason_code'], 'PAYLOAD_TOO_LARGE')

            st_post, _, _ = _http_req(srv.port, 'POST', '/', body=b'x')
            self.assertEqual(st_post, 405)
        finally:
            srv.stop()

        # Validação na inicialização: diretório ausente, symlink root ou sem index.html regular
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, frontend_dist_dir=self.root / 'missing')
        sym_root = self.root / 'sym_dist'
        os.symlink(dist, sym_root)
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, frontend_dist_dir=sym_root)

        dist_no_idx = self.root / 'dist_no_idx'
        dist_no_idx.mkdir()
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, frontend_dist_dir=dist_no_idx)
        os.symlink(dist / 'index.html', dist_no_idx / 'index.html')
        with self.assertRaises(CoreError):
            GuidedWebServer(core_service=self.core, trust_store=self.trust, frontend_dist_dir=dist_no_idx)

    def test_smoke_checks_file_and_default_at_version_validation(self):
        checks_file = self.root / 'smoke.json'
        checks_file.write_text(
            json.dumps([{'name': 'home', 'method': 'GET', 'path': '/', 'expected_status': 200}]),
            encoding='utf-8',
        )
        loaded = load_smoke_checks_file(checks_file)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].name, 'home')

        dup_checks = self.root / 'dup_smoke.json'
        dup_checks.write_text('[{"name":"a","name":"b","method":"GET","path":"/","expected_status":200}]', encoding='utf-8')
        with self.assertRaises(CoreError):
            load_smoke_checks_file(dup_checks)

        obj_checks = self.root / 'obj_smoke.json'
        obj_checks.write_text('{"name":"home"}', encoding='utf-8')
        with self.assertRaises(CoreError):
            load_smoke_checks_file(obj_checks)

        sym_checks = self.root / 'sym_smoke.json'
        os.symlink(checks_file, sym_checks)
        with self.assertRaises(CoreError):
            load_smoke_checks_file(sym_checks)

        with self.assertRaises(CoreError):
            GuidedWebServer(
                core_service=self.core,
                trust_store=self.trust,
                default_at_version='invalid-at-version',
            )

        # String vazia explícita em at_version no verify não pode cair silenciosamente para default_at_version
        at_src = self.root / 'at-empty-check'
        at_src.mkdir()
        (at_src / 'test_ok.py').write_text('def test_x(): pass\n', encoding='utf-8')
        sealed_at = self.trust.seal_at_suite(at_src)['at_version']
        app_src = self.root / 'app-empty-check'
        app_src.mkdir()
        (app_src / 'app.py').write_text('print("ok")\n', encoding='utf-8')
        run = self.core.create('spec-empty-at', '1.0', 'r-empty-at')
        self.core.start(run.run_id, 0, 's-empty-at')
        self.core.promote_run_artifact(run.run_id, 'p-empty-at', app_src, trust_store=self.trust)
        srv_at = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token=self.token,
            default_at_version=sealed_at,
            doctor_env_probes=_healthy_fake_probes(),
        )
        srv_at.start()
        try:
            hdr_at = {
                'X-UDH-Token': self.token,
                'Origin': f'http://127.0.0.1:{srv_at.port}',
                'Sec-Fetch-Site': 'same-origin',
            }
            st_empty_at, _, b_empty_at = _http_req(
                srv_at.port, 'POST', f'/api/runs/{run.run_id}/verify',
                headers=hdr_at,
                body=json.dumps({'request_id': 'req-empty-at', 'at_version': ''}).encode(),
            )
            self.assertEqual(st_empty_at, 400)
            self.assertEqual(json.loads(b_empty_at.decode())['reason_code'], 'CORE_CONTRACT_ERROR')
        finally:
            srv_at.stop()


if __name__ == '__main__':
    unittest.main()
