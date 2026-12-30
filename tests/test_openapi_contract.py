"""Testes stdlib anti-drift para o contrato OpenAPI 3.1 (contracts/udh-api.openapi.json)."""
import json
import re
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_guided_ui import _http_req
from tests.test_providers_and_credentials import _FakeCatalogConn
from tests import test_plan_orchestrator as orchestrator_fixtures
from tests.test_ticket_persistence import approved, identity
from tests.test_web_api_hardening import _healthy_fake_probes
from tests.test_web_jobs import _wait_terminal_http
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.delivery import preview as preview_mod
from udh.delivery.smoke import SmokeCheck
from udh.execution.handoff import init_core_worktree
from udh.web.server import API_ROUTE_SPECS, GuidedWebServer

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / 'contracts' / 'udh-api.openapi.json'
HTTP_METHODS = frozenset({'get', 'post', 'put', 'patch', 'delete', 'head', 'options'})


def _load_json_strict(path: Path) -> dict:
    def _reject_const(token: str):
        raise ValueError(f'Constante JSON inválida: {token}')

    def _no_dups(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f'Chave duplicada no OpenAPI: {k}')
            obj[k] = v
        return obj

    return json.loads(
        path.read_text(encoding='utf-8'),
        parse_constant=_reject_const,
        object_pairs_hook=_no_dups,
    )


def _resolve_ref(doc: dict, ref: str):
    if not isinstance(ref, str) or not ref.startswith('#/'):
        raise AssertionError(f'$ref externo ou inválido não permitido: {ref!r}')
    cur = doc
    for part in ref[2:].split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        if not isinstance(cur, dict) or part not in cur:
            raise AssertionError(f'$ref quebrado: {ref!r}')
        cur = cur[part]
    return cur


def _collect_refs(node) -> list[str]:
    refs: list[str] = []
    if isinstance(node, dict):
        if '$ref' in node:
            refs.append(node['$ref'])
        for v in node.values():
            refs.extend(_collect_refs(v))
    elif isinstance(node, list):
        for item in node:
            refs.extend(_collect_refs(item))
    return refs


def _assert_matches_schema(testcase: unittest.TestCase, doc: dict, value, schema: dict, *, ctx: str = ''):
    if '$ref' in schema:
        schema = _resolve_ref(doc, schema['$ref'])
    for child in schema.get('allOf', ()):
        _assert_matches_schema(testcase, doc, value, child, ctx=ctx)
    if 'not' in schema:
        with testcase.assertRaises(AssertionError, msg=ctx):
            _assert_matches_schema(testcase, doc, value, schema['not'], ctx=ctx)
    if 'if' in schema:
        try:
            _assert_matches_schema(testcase, doc, value, schema['if'], ctx=ctx)
        except AssertionError:
            branch = 'else'
        else:
            branch = 'then'
        if branch in schema:
            _assert_matches_schema(testcase, doc, value, schema[branch], ctx=ctx)
    if 'const' in schema:
        testcase.assertEqual(value, schema['const'], ctx)
    if isinstance(value, str) and 'pattern' in schema:
        testcase.assertIsNotNone(re.search(schema['pattern'], value), ctx)
    if isinstance(value, dict) and 'minProperties' in schema:
        testcase.assertGreaterEqual(len(value), schema['minProperties'], ctx)
    if 'anyOf' in schema:
        for alt in schema['anyOf']:
            try:
                _assert_matches_schema(testcase, doc, value, alt, ctx=ctx)
                return
            except AssertionError:
                continue
        testcase.fail(f'{ctx}: valor {value!r} não corresponde a nenhum ramo de anyOf')
    if 'oneOf' in schema:
        matched = 0
        for alt in schema['oneOf']:
            try:
                _assert_matches_schema(testcase, doc, value, alt, ctx=ctx)
            except AssertionError:
                continue
            matched += 1
        testcase.assertEqual(matched, 1, f'{ctx}: esperado um único ramo de oneOf')
    if 'enum' in schema:
        testcase.assertIn(value, schema['enum'], f'{ctx}: valor fora do enum')
    expected_type = schema.get('type')
    if expected_type is not None:
        allowed_types = expected_type if isinstance(expected_type, list) else [expected_type]
        matched = False
        for t in allowed_types:
            if t == 'null' and value is None:
                matched = True
            elif t == 'boolean' and type(value) is bool:
                matched = True
            elif t == 'integer' and type(value) is int:
                matched = True
            elif t == 'number' and isinstance(value, (int, float)) and type(value) is not bool:
                matched = True
            elif t == 'string' and isinstance(value, str):
                matched = True
            elif t == 'array' and isinstance(value, list):
                matched = True
            elif t == 'object' and isinstance(value, dict):
                matched = True
        testcase.assertTrue(matched, f'{ctx}: tipo inválido para {value!r}, esperado {allowed_types}')
    if isinstance(value, (int, float)) and type(value) is not bool:
        if 'minimum' in schema:
            testcase.assertGreaterEqual(value, schema['minimum'], ctx)
        if 'maximum' in schema:
            testcase.assertLessEqual(value, schema['maximum'], ctx)
    if isinstance(value, str) and 'minLength' in schema:
        testcase.assertGreaterEqual(len(value), schema['minLength'], ctx)
    if isinstance(value, dict):
        for req_key in schema.get('required', []):
            testcase.assertIn(req_key, value, f'{ctx}: campo obrigatório ausente: {req_key}')
        props = schema.get('properties', {})
        for k, v in value.items():
            if k in props:
                _assert_matches_schema(testcase, doc, v, props[k], ctx=f'{ctx}.{k}')
            elif schema.get('additionalProperties') is False:
                testcase.fail(f'{ctx}: campo inesperado {k!r}')
            elif isinstance(schema.get('additionalProperties'), dict):
                _assert_matches_schema(testcase, doc, v, schema['additionalProperties'], ctx=f'{ctx}.{k}')
    if isinstance(value, list):
        if 'maxItems' in schema:
            testcase.assertLessEqual(len(value), schema['maxItems'], ctx)
        if 'items' in schema:
            for idx, item in enumerate(value):
                _assert_matches_schema(testcase, doc, item, schema['items'], ctx=f'{ctx}[{idx}]')


class OpenApiContractTests(unittest.TestCase):
    def test_openapi_document_validity_and_route_parity(self):
        self.assertTrue(OPENAPI_PATH.is_file(), 'contracts/udh-api.openapi.json ausente')
        doc = _load_json_strict(OPENAPI_PATH)
        self.assertEqual(doc.get('openapi'), '3.1.0')
        self.assertEqual(doc.get('info', {}).get('version'), '1.6.0')

        schemes = doc.get('components', {}).get('securitySchemes', {})
        self.assertEqual(
            schemes.get('ApiTokenAuth'),
            {'type': 'apiKey', 'in': 'header', 'name': 'X-UDH-Token'},
        )

        for ref in _collect_refs(doc):
            _resolve_ref(doc, ref)

        openapi_pairs: set[tuple[str, str]] = set()
        for path, item in doc.get('paths', {}).items():
            for method, op in item.items():
                if method.lower() in HTTP_METHODS:
                    openapi_pairs.add((path, method.upper()))
                    self.assertIn('responses', op)

        server_pairs = {
            (route, method.upper())
            for route, methods in API_ROUTE_SPECS
            for method in methods
        }
        self.assertEqual(len(doc.get('paths', {})), 97)
        self.assertEqual(len(openapi_pairs), 105)
        self.assertEqual(
            doc['components']['schemas']['SmokeResponse'].get('additionalProperties'),
            False,
        )
        overview_schema = doc['components']['schemas']['OverviewResponse']
        self.assertEqual(
            overview_schema.get('required'),
            ['health', 'counts', 'runs', 'has_default_at', 'has_trusted_smoke_checks'],
        )
        self.assertEqual(
            set(overview_schema.get('properties', {})),
            {'health', 'counts', 'runs', 'has_default_at', 'has_trusted_smoke_checks'},
        )
        self.assertEqual(set(doc['paths']['/api/overview']), {'get'})
        self.assertEqual(openapi_pairs, server_pairs, 'Divergência entre OpenAPI e API_ROUTE_SPECS do servidor')

    def test_new_job_variants_and_checkpoint_pending_items_match_contract(self):
        doc = _load_json_strict(OPENAPI_PATH)
        schemas = doc['components']['schemas']
        pending = {'$ref': schemas['CheckpointRecord']['properties']['unknown_pendencies']['items']['$ref']}
        for value in (' análise ', {'reason': 'aguardando'}):
            _assert_matches_schema(self, doc, value, pending)
        for value in ('', '  	', {}, 12):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, value, pending)

        job = {'kind': 'DISCOVERY_ROUND', 'request_id': 'round',
               'payload': {'session_id': str(uuid4()), 'expected_revision': 2}}
        _assert_matches_schema(self, doc, job, schemas['CreateJobRequest'])
        for invalid in ({'kind': 'SPEC_VALIDATE', 'request_id': 'round'},
                        {'kind': 'PLAN_RUN_NEXT', 'request_id': 'plan'},
                        {**job, 'request_id': 'linha um\r\nlinha dois\x00'},
                        {**job, 'run_id': str(uuid4())}, {**job, 'payload': {}},
                        {**job, 'payload': {**job['payload'], 'path': 'unexpected'}}):
            with self.subTest(invalid=invalid), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, invalid, schemas['CreateJobRequest'])

    def test_live_server_responses_match_openapi_contract(self):
        doc = _load_json_strict(OPENAPI_PATH)
        with tempfile.TemporaryDirectory(prefix='udh-c9-openapi-') as tmpdir:
            root = Path(tmpdir)
            trust = TrustStore(root / 'trust')
            core = CoreService(SQLiteStore(root / 'state.db'))
            core.initialize(schema_version=13)
            at_src = root / 'at_src'
            at_src.mkdir()
            (at_src / 'test_ok.py').write_text('import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n', encoding='utf-8')
            at_ver = trust.seal_at_suite(at_src)['at_version']
            ws_dir = root / 'workspace'
            ws_dir.mkdir()
            (ws_dir / 'app.py').write_text('print("oa")\n', encoding='utf-8')
            docs_dir = ws_dir / 'docs'
            docs_dir.mkdir()
            (docs_dir / 'guide.md').write_text('# Guia\nLinha 1.\n', encoding='utf-8')
            (docs_dir / 'notes.txt').write_text('Nota 1.\n', encoding='utf-8')
            token = 'openapi-contract-token-0123456789'
            srv = GuidedWebServer(
                core_service=core,
                trust_store=trust,
                session_token=token,
                default_at_version=at_ver,
                trusted_smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
                doctor_env_probes=_healthy_fake_probes(),
                require_isolated_netns=False,
                workspace_dir=ws_dir,
                docs_root=docs_dir,
                provider_connection_factories={
                    'openrouter_free': lambda: _FakeCatalogConn(
                        200,
                        json.dumps({'data': [{'id': 'qwen/free-oa:free', 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode(),
                    ),
                    'local_discovery': lambda: _FakeCatalogConn(401, b'{}'),
                    'opencode_zen_free': lambda: _FakeCatalogConn(
                        200,
                        json.dumps({'data': [{'id': 'glm-4.5-free'}]}).encode(),
                    ),
                    'openai': lambda: _FakeCatalogConn(
                        200,
                        json.dumps({'data': [{'id': 'gpt-4.1-mini'}]}).encode(),
                    ),
                },
                openrouter_oauth_connection_factory=lambda: _FakeCatalogConn(
                    200,
                    json.dumps({'key': 'SK_OA_PKCE_CONTRACT_998877'}).encode(),
                ),
            )
            srv.start()
            try:
                hdr = {
                    'X-UDH-Token': token,
                    'Origin': f'http://127.0.0.1:{srv.port}',
                    'Sec-Fetch-Site': 'same-origin',
                }

                def validate_response(openapi_route: str, method: str, status: int, body_bytes: bytes):
                    op = doc['paths'][openapi_route][method.lower()]
                    resp_spec = op['responses'][str(status)]
                    if '$ref' in resp_spec:
                        resp_spec = _resolve_ref(doc, resp_spec['$ref'])
                    schema = resp_spec['content']['application/json']['schema']
                    parsed = json.loads(body_bytes.decode('utf-8'))
                    _assert_matches_schema(self, doc, parsed, schema, ctx=f'{method} {openapi_route} -> {status}')
                    return parsed

                st, _, b = _http_req(srv.port, 'GET', '/api/overview', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/overview', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/doctor', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/doctor', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/runs', headers=hdr,
                    body=json.dumps({'spec_id': 's1', 'spec_version': '1', 'request_id': 'oa-1'}).encode(),
                )
                self.assertEqual(st, 201)
                created = validate_response('/api/runs', 'POST', 201, b)
                run_id = created['run']['run_id']

                st, _, b = _http_req(srv.port, 'GET', '/api/runs?limit=10&offset=0', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/runs', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'GET', f'/api/runs/{run_id}', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/runs/{run_id}', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'GET', f'/api/runs/{uuid4()}', headers=hdr)
                self.assertEqual(st, 404)
                validate_response('/api/runs/{run_id}', 'GET', 404, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/start', headers=hdr,
                    body=json.dumps({'expected_revision': 0, 'request_id': 'oa-st'}).encode(),
                )
                self.assertEqual(st, 200)
                validate_response('/api/runs/{run_id}/start', 'POST', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/block', headers=hdr,
                    body=json.dumps({
                        'expected_revision': 1, 'request_id': 'oa-blk', 'reason': 'Pausa contrato',
                    }).encode(),
                )
                self.assertEqual(st, 200)
                validate_response('/api/runs/{run_id}/block', 'POST', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/unblock', headers=hdr,
                    body=json.dumps({
                        'expected_revision': 2, 'request_id': 'oa-unb', 'reason': 'Retomar contrato',
                    }).encode(),
                )
                self.assertEqual(st, 200)
                validate_response('/api/runs/{run_id}/unblock', 'POST', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/start', headers=hdr,
                    body=json.dumps({'expected_revision': 3, 'request_id': 'oa-st2'}).encode(),
                )
                self.assertEqual(st, 200)
                validate_response('/api/runs/{run_id}/start', 'POST', 200, b)

                app_src = root / 'app_src'
                app_src.mkdir()
                (app_src / 'udh_app.json').write_text(
                    json.dumps({'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py', 'ready_path': '/'}),
                    encoding='utf-8',
                )
                (app_src / 'app.py').write_text('print("ok")\n', encoding='utf-8')
                promo = core.promote_run_artifact(run_id, 'oa-promo', app_src, trust_store=trust)
                digest = promo['artifact_manifest']['artifact_digest']

                def fake_verify_run(rid, *, request_id, artifact_digest, at_version, use_artifact_image=True):
                    return srv.executor._persist_report({
                        'schema_version': 1,
                        'run_id': rid,
                        'request_id': request_id,
                        'kind': 'AT_RESULT',
                        'verdict': 'PASS',
                        'artifact_digest': artifact_digest,
                        'at_version': at_version,
                        'commit_sha': None,
                    })

                def fake_run_smoke(rid, *, request_id, artifact_digest, smoke_checks):
                    return srv.smoke_runner._persist_report({
                        'schema_version': 1,
                        'run_id': rid,
                        'request_id': request_id,
                        'kind': 'SMOKE_RESULT',
                        'verdict': 'PASS',
                        'artifact_digest': artifact_digest,
                        'environment_verified': 'linux-x86_64-podman-rootless-offline',
                        'restart_verified': True,
                        'commit_sha': None,
                    })

                class FakeProc:
                    def stop(self):
                        return True

                with (
                    patch.object(srv.executor, 'verify_run', side_effect=fake_verify_run),
                    patch.object(srv.smoke_runner, 'run_smoke', side_effect=fake_run_smoke),
                    patch.object(srv.preview_manager.runtime_manager, 'start_artifact_preview', return_value=FakeProc()),
                    patch.object(preview_mod, 'uds_http_request', return_value=SimpleNamespace(status=200, reason='OK', headers=[], body=b'ok')),
                ):
                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/runs/{run_id}/verify', headers=hdr,
                        body=json.dumps({'request_id': 'oa-ver'}).encode(),
                    )
                    self.assertEqual(st, 200, b.decode())
                    validate_response('/api/runs/{run_id}/verify', 'POST', 200, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/runs/{run_id}/smoke', headers=hdr,
                        body=json.dumps({'request_id': 'oa-smk'}).encode(),
                    )
                    self.assertEqual(st, 200, b.decode())
                    validate_response('/api/runs/{run_id}/smoke', 'POST', 200, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/runs/{run_id}/preview/start', headers=hdr,
                        body=json.dumps({'embed_mode': 'tab', 'artifact_digest': digest}).encode(),
                    )
                    self.assertEqual(st, 200, b.decode())
                    prev = validate_response('/api/runs/{run_id}/preview/start', 'POST', 200, b)
                    pid = prev['preview_id']

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/previews/{pid}/grant', headers=hdr, body=b'{}',
                    )
                    self.assertEqual(st, 200, b.decode())
                    validate_response('/api/previews/{preview_id}/grant', 'POST', 200, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/previews/{pid}/stop', headers=hdr, body=b'{}',
                    )
                    self.assertEqual(st, 200, b.decode())
                    validate_response('/api/previews/{preview_id}/stop', 'POST', 200, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/previews/{"0" * 24}/grant', headers=hdr, body=b'{}',
                    )
                    self.assertEqual(st, 404)
                    validate_response('/api/previews/{preview_id}/grant', 'POST', 404, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f'/api/previews/{"0" * 24}/stop', headers=hdr, body=b'{}',
                    )
                    self.assertEqual(st, 404)
                    validate_response('/api/previews/{preview_id}/stop', 'POST', 404, b)

                    # Change 9 T2: respostas assíncronas 202 + /api/jobs* + /api/events + /api/doctor/conformance
                    st, _, b = _http_req(
                        srv.port, 'POST', '/api/doctor/conformance', headers=hdr,
                        body=json.dumps({'request_id': 'oa-doc-conf'}).encode(),
                    )
                    self.assertEqual(st, 202, b.decode())
                    doc_job = validate_response('/api/doctor/conformance', 'POST', 202, b)
                    _wait_terminal_http(srv, hdr, doc_job['job']['job_id'])

                    for async_route, async_body in (
                        (f'/api/runs/{run_id}/verify', {'request_id': 'oa-ver-async', 'async': True}),
                        (f'/api/runs/{run_id}/smoke', {'request_id': 'oa-smk-async', 'async': True}),
                        (f'/api/runs/{run_id}/preview/start', {'request_id': 'oa-prv-async', 'async': True, 'artifact_digest': digest}),
                    ):
                        st, _, b = _http_req(
                            srv.port, 'POST', async_route, headers=hdr,
                            body=json.dumps(async_body).encode(),
                        )
                        self.assertEqual(st, 202, b.decode())
                        oa_path = async_route.replace(run_id, '{run_id}')
                        created_async = validate_response(oa_path, 'POST', 202, b)
                        done_async = _wait_terminal_http(srv, hdr, created_async['job']['job_id'])
                        if oa_path.endswith('/preview/start') and done_async['result']:
                            _http_req(srv.port, 'POST', f"/api/previews/{done_async['result']['preview_id']}/stop", headers=hdr, body=b'{}')

                    st, _, b = _http_req(
                        srv.port, 'POST', '/api/jobs', headers=hdr,
                        body=json.dumps({
                            'kind': 'VERIFY_RUN', 'request_id': 'oa-post-job', 'run_id': run_id, 'payload': {},
                        }).encode(),
                    )
                    self.assertEqual(st, 202, b.decode())
                    posted_job = validate_response('/api/jobs', 'POST', 202, b)
                    _wait_terminal_http(srv, hdr, posted_job['job']['job_id'])

                    st, _, b = _http_req(
                        srv.port, 'POST', '/api/jobs', headers=hdr,
                        body=json.dumps({
                            'kind': 'VERIFY_RUN', 'request_id': 'oa-post-job', 'run_id': run_id,
                            'payload': {'at_version': 'sha256:' + ('f' * 64)},
                        }).encode(),
                    )
                    self.assertEqual(st, 409)
                    validate_response('/api/jobs', 'POST', 409, b)

                    st, _, b = _http_req(srv.port, 'GET', '/api/jobs?limit=10&offset=0', headers=hdr)
                    self.assertEqual(st, 200)
                    validate_response('/api/jobs', 'GET', 200, b)

                    st, _, b = _http_req(srv.port, 'GET', f"/api/jobs/{posted_job['job']['job_id']}", headers=hdr)
                    self.assertEqual(st, 200)
                    validate_response('/api/jobs/{job_id}', 'GET', 200, b)

                    st, _, b = _http_req(srv.port, 'GET', f'/api/jobs/{uuid4()}', headers=hdr)
                    self.assertEqual(st, 404)
                    validate_response('/api/jobs/{job_id}', 'GET', 404, b)

                    st, _, b = _http_req(
                        srv.port, 'POST', f"/api/jobs/{posted_job['job']['job_id']}/cancel", headers=hdr, body=b'{}',
                    )
                    self.assertEqual(st, 409)
                    validate_response('/api/jobs/{job_id}/cancel', 'POST', 409, b)

                    st, _, b = _http_req(srv.port, 'POST', f'/api/jobs/{uuid4()}/cancel', headers=hdr, body=b'{}')
                    self.assertEqual(st, 404)
                    validate_response('/api/jobs/{job_id}/cancel', 'POST', 404, b)

                    st, _, b = _http_req(srv.port, 'GET', '/api/events?since_seq=0&limit=50', headers=hdr)
                    self.assertEqual(st, 200)
                    validate_response('/api/events', 'GET', 200, b)

                    # Validar Job cancelado (200) + Job FAILED (error nao nulo) + 503 JSON
                    entered_c = threading.Event()
                    release_c = threading.Event()

                    def slow_verify_c(rid, *, request_id, artifact_digest, at_version, use_artifact_image=True):
                        entered_c.set()
                        release_c.wait(timeout=5.0)
                        raise RuntimeError('boom')

                    with patch.object(srv.executor, 'verify_run', side_effect=slow_verify_c):
                        st, _, b = _http_req(
                            srv.port, 'POST', '/api/jobs', headers=hdr,
                            body=json.dumps({
                                'kind': 'VERIFY_RUN', 'request_id': 'oa-cancel-200', 'run_id': run_id,
                            }).encode(),
                        )
                        self.assertEqual(st, 202)
                        cid = json.loads(b.decode())['job']['job_id']
                        self.assertTrue(entered_c.wait(timeout=5.0))
                        st, _, b = _http_req(srv.port, 'POST', f'/api/jobs/{cid}/cancel', headers=hdr, body=b'{}')
                        self.assertEqual(st, 200)
                        validate_response('/api/jobs/{job_id}/cancel', 'POST', 200, b)
                        release_c.set()
                        _wait_terminal_http(srv, hdr, cid)
                        st, _, b = _http_req(srv.port, 'GET', f'/api/jobs/{cid}', headers=hdr)
                        self.assertEqual(st, 200)
                        validate_response('/api/jobs/{job_id}', 'GET', 200, b)

                    srv.job_manager.shutdown()
                    st, _, b = _http_req(
                        srv.port, 'POST', '/api/jobs', headers=hdr,
                        body=json.dumps({'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'oa-503'}).encode(),
                    )
                    self.assertEqual(st, 503)
                    validate_response('/api/jobs', 'POST', 503, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/deliver', headers=hdr,
                    body=json.dumps({'expected_revision': 4, 'request_id': 'oa-del'}).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/runs/{run_id}/deliver', 'POST', 200, b)

                # Change 9 T3: /api/settings/providers* + GET /api/doctor?include_providers=true
                st, _, b = _http_req(srv.port, 'GET', '/api/settings/providers', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'PUT', '/api/settings/providers/openrouter_free', headers=hdr,
                    body=json.dumps({'api_key': 'SK_OA_CONTRACT_KEY_1234', 'default_model': 'qwen/free-oa:free'}).encode(),
                )
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers/{provider_id}', 'PUT', 200, b)

                st, _, b = _http_req(srv.port, 'POST', '/api/settings/providers/openrouter_free/test', headers=hdr, body=b'{}')
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers/{provider_id}/test', 'POST', 200, b)

                st, _, b = _http_req(srv.port, 'POST', '/api/settings/providers/local_discovery/test', headers=hdr, body=b'{}')
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers/{provider_id}/test', 'POST', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/doctor?include_providers=true', headers=hdr)
                self.assertEqual(st, 200)
                validate_response('/api/doctor', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'DELETE', '/api/settings/providers/openrouter_free', headers=hdr, body=b'{}')
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers/{provider_id}', 'DELETE', 200, b)

                # Change 2: provedores pagos, GET /api/models e OAuth 2.0 PKCE OpenRouter
                st, _, b = _http_req(
                    srv.port, 'PUT', '/api/settings/providers/openai', headers=hdr,
                    body=json.dumps({
                        'api_key': 'SK_OA_OPENAI_CONTRACT_1234',
                        'default_model': 'gpt-4.1-mini',
                        'allow_paid_usage': True,
                        'max_calls_per_run': 8,
                        'max_output_tokens': 4096,
                        'max_total_tokens_per_run': 100000,
                        'max_cost_usd_per_run': None,
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/settings/providers/{provider_id}', 'PUT', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/models?provider=openai', headers=hdr)
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/models', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/settings/providers/openrouter_free/oauth/start', headers=hdr, body=b'{}',
                )
                self.assertEqual(st, 200, b.decode())
                oauth_start = validate_response('/api/settings/providers/{provider_id}/oauth/start', 'POST', 200, b)
                st, _, b = _http_req(
                    srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{oauth_start['session_id']}",
                    headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/settings/providers/{provider_id}/oauth/{session_id}', 'GET', 200, b)

                from urllib.parse import parse_qs, urlsplit
                cb_path = urlsplit(parse_qs(urlsplit(oauth_start['authorize_url']).query)['callback_url'][0]).path
                st, _, _ = _http_req(
                    srv.port, 'GET', f'{cb_path}?code=OA_CONTRACT_CODE_1234',
                    headers={'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'cross-site'},
                )
                self.assertEqual(st, 200)
                st, _, b = _http_req(
                    srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{oauth_start['session_id']}",
                    headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                oauth_done = validate_response('/api/settings/providers/{provider_id}/oauth/{session_id}', 'GET', 200, b)
                self.assertEqual(oauth_done['status'], 'COMPLETED')

                st, _, b = _http_req(srv.port, 'DELETE', '/api/settings/providers/openai', headers=hdr, body=b'{}')
                self.assertEqual(st, 200)
                validate_response('/api/settings/providers/{provider_id}', 'DELETE', 200, b)

                st, _, b = _http_req(srv.port, 'PUT', '/api/settings/providers/unknown_cloud', headers=hdr, body=b'{}')
                self.assertEqual(st, 404)
                validate_response('/api/settings/providers/{provider_id}', 'PUT', 404, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/overview')
                self.assertEqual(st, 401)
                validate_response('/api/overview', 'GET', 401, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/overview', headers={'X-UDH-Token': 'wrong-token-123456'})
                self.assertEqual(st, 403)
                validate_response('/api/overview', 'GET', 403, b)

                st, _, b = _http_req(srv.port, 'POST', '/api/overview', headers=hdr, body=b'{}')
                self.assertEqual(st, 405)
                validate_response('/api/overview', 'GET', 405, b)

                # Change 10 T1: 12 novas rotas FE-11, saldo FE-12 e FE-21
                st, _, b = _http_req(
                    srv.port, 'POST', '/api/runs', headers=hdr,
                    body=json.dumps({'spec_id': 's-c10', 'spec_version': '1', 'request_id': 'oa-c10-run'}).encode(),
                )
                self.assertEqual(st, 201)
                run2_id = json.loads(b.decode())['run']['run_id']
                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run2_id}/start', headers=hdr,
                    body=json.dumps({'expected_revision': 0, 'request_id': 'oa-c10-st'}).encode(),
                )
                self.assertEqual(st, 200)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run2_id}/promote', headers=hdr,
                    body=json.dumps({'request_id': 'oa-c10-promo'}).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                promo2 = validate_response('/api/runs/{run_id}/promote', 'POST', 200, b)
                promo2_ev_id = promo2['evidence']['evidence_id']
                digest2 = promo2['artifact_manifest']['artifact_digest']

                st, _, b = _http_req(
                    srv.port, 'GET', f'/api/runs/{run2_id}/policy?action=READ_RUN', headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/runs/{run_id}/policy', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'GET', f'/api/runs/{run2_id}/evidence/{promo2_ev_id}', headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/runs/{run_id}/evidence/{evidence_id}', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run2_id}/checkpoints', headers=hdr,
                    body=json.dumps({
                        'expected_revision': 1,
                        'request_id': 'oa-c10-chk',
                        'last_confirmed_step': 'PROMOTED',
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/runs/{run_id}/checkpoints', 'POST', 200, b)

                at_path, at_sha = trust.save_evidence(run2_id, 'oa-c10-at', {
                    'schema_version': 1, 'run_id': run2_id, 'request_id': 'oa-c10-at',
                    'kind': 'AT_RESULT', 'verdict': 'PASS', 'artifact_digest': digest2,
                })
                at_rec = core.record_evidence(
                    run2_id, 'oa-c10-at', kind='AT_RESULT', verdict='PASS',
                    artifact_digest=digest2, evidence_sha256=at_sha,
                    collector_route='TRUSTED_EXECUTOR',
                    summary_ref=str(at_path.relative_to(trust.root)),
                )
                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/runs/{run2_id}/complete', headers=hdr,
                    body=json.dumps({
                        'expected_revision': 1,
                        'request_id': 'oa-c10-comp',
                        'evidence_id': at_rec['evidence_id'],
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/runs/{run_id}/complete', 'POST', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/adapters', headers=hdr)
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/adapters', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/models/free', headers=hdr)
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/models/free', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'GET', '/api/docs', headers=hdr)
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/docs', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/docs/read', headers=hdr,
                    body=json.dumps({'rel_path': 'guide.md', 'line_start': 1, 'line_end': 2}).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/docs/read', 'POST', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/docs/read-batch', headers=hdr,
                    body=json.dumps({
                        'queries': [
                            {'rel_path': 'guide.md', 'line_start': 1, 'line_end': 1},
                            {'rel_path': 'notes.txt', 'line_start': 1, 'line_end': 1},
                        ],
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/docs/read-batch', 'POST', 200, b)

                st, _, b = _http_req(
                    srv.port, 'GET', '/api/skills?phase=REVIEW&stack_profile=python3-stdlib-web-v1', headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/skills', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port,
                    'GET',
                    '/api/skills/security-best-practices?phase=REVIEW&stack_profile=python3-stdlib-web-v1',
                    headers=hdr,
                )
                self.assertEqual(st, 200, b.decode())
                validate_response('/api/skills/{skill_id}', 'GET', 200, b)
            finally:
                srv.stop()

    def test_dependency_jobs_have_dedicated_submission_and_closed_public_schemas(self):
        from udh.web.jobs import VALID_JOB_KINDS, RUN_BOUND_JOB_KINDS
        document = _load_json_strict(OPENAPI_PATH)
        schemas = document['components']['schemas']
        for kind in ('DEPENDENCY_PREPARE', 'DEPENDENCY_BUILD', 'DEPENDENCY_RUN_ARTIFACT'):
            self.assertIn(kind, VALID_JOB_KINDS)
            self.assertIn(kind, RUN_BOUND_JOB_KINDS)
            self.assertIn(kind, schemas['JobKind']['enum'])
            with self.assertRaises(AssertionError):
                _assert_matches_schema(self, document, {'kind': kind, 'request_id': 'dedicated'},
                                       schemas['CreateJobRequest'])
        operation = schemas['DependencyOperation']
        self.assertFalse(operation['additionalProperties'])
        self.assertNotIn('container_id', operation['properties'])
        self.assertNotIn('container_name', operation['properties'])
        request = {'expected_revision': 1, 'request_id': 'prepare'}
        _assert_matches_schema(self, document, request, schemas['DependencyPrepareRequest'])
        with self.assertRaises(AssertionError):
            _assert_matches_schema(self, document, {**request, 'mediator': '/tmp/private'},
                                   schemas['DependencyPrepareRequest'])

    def test_managed_local_git_openapi_schemas_and_live_responses(self):
        doc = _load_json_strict(OPENAPI_PATH)
        schemas = doc['components']['schemas']
        expected_schemas = (
            'PlanGitActionRequest',
            'PlanGitChangedFile',
            'PlanGitStatus',
            'PlanGitStatusResponse',
            'PlanGitPromotion',
            'PlanGitPromotionResponse',
            'PlanGitAbandonment',
            'PlanGitAbandonmentResponse',
        )
        for name in expected_schemas:
            self.assertIn(name, schemas)
            self.assertIs(schemas[name].get('additionalProperties'), False, name)

        self.assertEqual(len(schemas['PlanGitStatus']['properties']), 23)
        self.assertEqual(len(schemas['PlanGitPromotion']['properties']), 19)
        self.assertEqual(len(schemas['PlanGitAbandonment']['properties']), 15)
        self.assertEqual(schemas['PlanGitStatus']['properties']['commits'].get('maxItems'), 200)
        self.assertEqual(schemas['PlanGitStatus']['properties']['changed_files'].get('maxItems'), 500)
        self.assertEqual(
            schemas['PlanGitAbandonment']['properties']['ticket_states'].get('additionalProperties'),
            {'$ref': '#/components/schemas/RunState'},
        )

        valid_req = {
            'spec_version': '1',
            'spec_sha256': 'a' * 64,
            'approval_revision': 1,
            'plan_sha256': 'b' * 64,
        }
        _assert_matches_schema(self, doc, valid_req, schemas['PlanGitActionRequest'])
        for bad_req in (
            {**valid_req, 'extra': 1},
            {**valid_req, 'approval_revision': 0},
            {**valid_req, 'approval_revision': True},
            {**valid_req, 'spec_sha256': 'not-sha'},
            {**valid_req, 'plan_sha256': 'z' * 64},
            {k: v for k, v in valid_req.items() if k != 'plan_sha256'},
        ):
            with self.subTest(bad_req=bad_req), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, bad_req, schemas['PlanGitActionRequest'])

        valid_status = {
            'state': 'ACTIVE',
            'change_id': 'change-5',
            'spec_version': '1',
            'spec_sha256': 'a' * 64,
            'approval_revision': 1,
            'plan_sha256': 'b' * 64,
            'plan_id': 'c' * 64,
            'runs_id': 'd' * 64,
            'origin_ref': 'refs/heads/main',
            'plan_ref': 'refs/heads/udh/plan/' + ('c' * 64),
            'record_ref': None,
            'base_commit_sha': '1' * 40,
            'tip_commit_sha': '2' * 40,
            'head_ref': 'refs/heads/udh/plan/' + ('c' * 64),
            'head_commit_sha': '2' * 40,
            'worktree_clean': True,
            'commits': ['2' * 40],
            'commits_truncated': False,
            'changed_files': [{'path': 'app.py', 'status': 'M', 'additions': 2, 'deletions': 1}],
            'files_truncated': False,
            'files_changed': 1,
            'total_additions': 2,
            'total_deletions': 1,
        }
        _assert_matches_schema(self, doc, {'git_status': valid_status}, schemas['PlanGitStatusResponse'])
        for bad_status in (
            {**valid_status, 'extra': True},
            {**valid_status, 'state': 'INVALID_STATE'},
            {**valid_status, 'commits': ['2' * 40] * 201},
            {**valid_status, 'changed_files': [{'path': 'app.py', 'status': 'M', 'additions': -1, 'deletions': 0}]},
            {**valid_status, 'changed_files': [{'path': 'app.py', 'status': 'R', 'additions': 0, 'deletions': 0}]},
        ):
            with self.subTest(bad_status=list(bad_status)[:3]), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, {'git_status': bad_status}, schemas['PlanGitStatusResponse'])

        valid_abandon = {
            'status': 'ABANDONED',
            'change_id': 'change-5',
            'spec_version': '1',
            'spec_sha256': 'a' * 64,
            'approval_revision': 1,
            'plan_sha256': 'b' * 64,
            'reason_code': 'PLAN_BRANCH_ABANDONED',
            'already_abandoned': False,
            'origin_ref': 'refs/heads/main',
            'plan_ref': 'refs/heads/udh/plan/' + ('c' * 64),
            'abandoned_ref': 'refs/udh/abandoned/' + ('c' * 64),
            'base_commit_sha': '1' * 40,
            'abandoned_commit_sha': '2' * 40,
            'ticket_states': {'T1': 'BLOCKED'},
            'integration_state': None,
        }
        _assert_matches_schema(self, doc, {'abandonment': valid_abandon}, schemas['PlanGitAbandonmentResponse'])
        with self.assertRaises(AssertionError):
            _assert_matches_schema(
                self, doc, {'abandonment': {**valid_abandon, 'ticket_states': {'T1': 'BOGUS'}}},
                schemas['PlanGitAbandonmentResponse'],
            )
        with self.assertRaises(AssertionError):
            _assert_matches_schema(
                self, doc, {'abandonment': {**valid_abandon, 'integration_state': 'BOGUS'}},
                schemas['PlanGitAbandonmentResponse'],
            )

        with tempfile.TemporaryDirectory(prefix='udh-mlg-openapi-') as tmpdir:
            root = Path(tmpdir)
            trust = TrustStore(root / 'trust')
            core = CoreService(SQLiteStore(root / 'state.db'))
            core.initialize(schema_version=13)
            spec = approved()
            core.approve_ticket_input(spec)
            ref = identity(spec)
            plan = core.materialize_ticket_plan(ref, expected_revision=1)
            core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=plan['plan_sha256'])
            at, manifest = orchestrator_fixtures._seal_suite(
                trust, root, 'oa_mlg_at',
                'import unittest\nclass TicketTests(unittest.TestCase):\n    def test_ok(self): pass\n',
            )
            test_id = 'test_oa_mlg_at.TicketTests.test_ok'
            for ticket_id, criteria in spec['tasks'].items():
                run = core.create_managed_ticket_run(
                    ref, approval_revision=1, plan_sha256=plan['plan_sha256'],
                    ticket_id=ticket_id, request_id=f'oa-mlg-{ticket_id}', mode='STANDARD',
                )
                core.register_managed_ticket_contract(
                    run.run_id,
                    expected_revision=0,
                    contract={
                        'approval_ref': f'approved-{ticket_id}',
                        'at_version': at['at_version'],
                        'at_manifest_sha256': manifest,
                        'context_ids': [],
                        'allowed_context_ids': [],
                        'unresolved_gaps': [],
                        'coverage': [
                            {'task_id': ticket_id, 'criterion_id': crit, 'test_ids': [test_id]}
                            for crit in criteria
                        ],
                    },
                    trust_store=trust,
                )

            ws_dir = root / 'workspace'
            ws_dir.mkdir()
            (ws_dir / 'app.py').write_text('print("ok")\n', encoding='utf-8')
            git_dir = root / 'git'
            init_core_worktree(git_dir, ws_dir, initial_message='udh: openapi mlg base')

            token = 'openapi-mlg-token-0123456789'
            for enabled in (False, True):
                srv = GuidedWebServer(
                    core_service=core,
                    trust_store=trust,
                    session_token=token,
                    workspace_dir=ws_dir,
                    git_dir=git_dir,
                    managed_local_git=enabled,
                )
                srv.start()
                try:
                    hdr = {
                        'X-UDH-Token': token,
                        'Origin': f'http://127.0.0.1:{srv.port}',
                        'Sec-Fetch-Site': 'same-origin',
                    }
                    q = (
                        f"spec_version={ref['spec_version']}&spec_sha256={ref['spec_sha256']}"
                        f"&approval_revision=1&plan_sha256={plan['plan_sha256']}"
                    )
                    payload = {
                        'spec_version': ref['spec_version'],
                        'spec_sha256': ref['spec_sha256'],
                        'approval_revision': 1,
                        'plan_sha256': plan['plan_sha256'],
                    }

                    def validate_live(openapi_route: str, method: str, status: int, body_bytes: bytes):
                        resp_spec = doc['paths'][openapi_route][method.lower()]['responses'][str(status)]
                        if '$ref' in resp_spec:
                            resp_spec = _resolve_ref(doc, resp_spec['$ref'])
                        schema = resp_spec['content']['application/json']['schema']
                        _assert_matches_schema(
                            self, doc, json.loads(body_bytes.decode('utf-8')), schema,
                            ctx=f'{method} {openapi_route} -> {status} (enabled={enabled})',
                        )

                    st, _, b = _http_req(srv.port, 'GET', f"/api/plans/{ref['change_id']}/git?{q}", headers=hdr)
                    self.assertEqual(st, 200 if enabled else 409)
                    validate_live('/api/plans/{change_id}/git', 'GET', st, b)

                    for action in ('promote', 'abandon'):
                        oa_route = f'/api/plans/{{change_id}}/git/{action}'
                        st_a, _, b_a = _http_req(
                            srv.port, 'POST', f"/api/plans/{ref['change_id']}/git/{action}",
                            headers=hdr, body=json.dumps(payload).encode(),
                        )
                        self.assertEqual(st_a, 409)
                        validate_live(oa_route, 'POST', 409, b_a)

                        st_bad, _, b_bad = _http_req(
                            srv.port, 'POST', f"/api/plans/{ref['change_id']}/git/{action}",
                            headers=hdr, body=b'{}',
                        )
                        self.assertEqual(st_bad, 400)
                        validate_live(oa_route, 'POST', 400, b_bad)
                finally:
                    srv.stop()

    def test_discovery_change_request_openapi_schemas_and_live_responses(self):
        doc = _load_json_strict(OPENAPI_PATH)
        schemas = doc['components']['schemas']
        for name in (
            'DiscoveryChangeRequestStatus',
            'DiscoveryChangeRequest',
            'DiscoveryChangeRequestCreateRequest',
            'DiscoveryChangeRequestWithdrawRequest',
            'DiscoveryDraftRevisionRequest',
        ):
            self.assertIn(name, schemas)
            if schemas[name].get('type') == 'object':
                self.assertIs(schemas[name].get('additionalProperties'), False, name)

        from udh.web.jobs import VALID_JOB_KINDS
        self.assertIn('DISCOVERY_DRAFT_REVISION', VALID_JOB_KINDS)
        self.assertIn('DISCOVERY_DRAFT_REVISION', schemas['JobKind']['enum'])
        with self.assertRaises(AssertionError):
            _assert_matches_schema(
                self, doc, {'kind': 'DISCOVERY_DRAFT_REVISION', 'request_id': 'dedicated'},
                schemas['CreateJobRequest'],
            )

        self.assertIn('change_requests', schemas['DiscoverySession']['required'])
        for name in ('DiscoverySession', 'DiscoverySessionSummary'):
            properties = schemas[name]['properties']
            self.assertEqual(properties['draft_attempts']['maximum'], 2)
            self.assertEqual(properties['draft_retry_allowed']['type'], 'boolean')
            self.assertIn('draft_retry_allowed', schemas[name]['required'])
        self.assertIn('draft_revision_attempts', schemas['DiscoverySession']['required'])
        self.assertEqual(schemas['DiscoverySession']['properties']['draft_revision_attempts']['maximum'], 3)
        self.assertEqual(schemas['DiscoverySession']['properties']['change_requests']['maxItems'], 8)
        self.assertNotIn('change_requests', schemas['DiscoverySessionSummary']['properties'])
        self.assertNotIn('change_requests', schemas['DiscoverySessionSummary']['required'])
        self.assertNotIn('draft_revision_attempts', schemas['DiscoverySessionSummary']['properties'])
        self.assertNotIn('draft_revision_attempts', schemas['DiscoverySessionSummary']['required'])

        valid_cr = {
            'change_request_id': str(uuid4()),
            'snapshot_sha256': 'a' * 64,
            'reason': 'Ajustar critério.',
            'status': 'OPEN',
            'resolved_snapshot_sha256': None,
        }
        _assert_matches_schema(self, doc, valid_cr, schemas['DiscoveryChangeRequest'])
        _assert_matches_schema(
            self, doc, {**valid_cr, 'status': 'RESOLVED', 'resolved_snapshot_sha256': 'b' * 64},
            schemas['DiscoveryChangeRequest'],
        )
        for bad_cr in (
            {**valid_cr, 'extra': 1},
            {**valid_cr, 'status': 'CLOSED'},
            {**valid_cr, 'status': 'RESOLVED', 'resolved_snapshot_sha256': None},
            {**valid_cr, 'status': 'OPEN', 'resolved_snapshot_sha256': 'b' * 64},
            {**valid_cr, 'status': 'WITHDRAWN', 'resolved_snapshot_sha256': 'b' * 64},
            {**valid_cr, 'change_request_id': 'nao-uuid'},
            {**valid_cr, 'reason': ''},
            {**valid_cr, 'snapshot_sha256': 'Z' * 64},
        ):
            with self.subTest(bad_cr=bad_cr), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, bad_cr, schemas['DiscoveryChangeRequest'])

        valid_create_req = {
            'request_id': 'req-1',
            'expected_revision': 1,
            'snapshot_sha256': 'a' * 64,
            'reason': 'Ajustar critério.',
        }
        _assert_matches_schema(self, doc, valid_create_req, schemas['DiscoveryChangeRequestCreateRequest'])
        for bad_create in (
            {**valid_create_req, 'extra': True},
            {**valid_create_req, 'reason': ''},
            {**valid_create_req, 'reason': '   '},
            {**valid_create_req, 'reason': 'ok\x00bad'},
            {**valid_create_req, 'expected_revision': -1},
        ):
            with self.subTest(bad_create=bad_create), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, bad_create, schemas['DiscoveryChangeRequestCreateRequest'])

        valid_withdraw_req = {
            'request_id': 'req-wd-1',
            'expected_revision': 2,
            'snapshot_sha256': 'a' * 64,
            'change_request_id': valid_cr['change_request_id'],
        }
        _assert_matches_schema(self, doc, valid_withdraw_req, schemas['DiscoveryChangeRequestWithdrawRequest'])
        for bad_wd in (
            {**valid_withdraw_req, 'extra': True},
            {**valid_withdraw_req, 'change_request_id': 'nao-uuid'},
        ):
            with self.subTest(bad_wd=bad_wd), self.assertRaises(AssertionError):
                _assert_matches_schema(self, doc, bad_wd, schemas['DiscoveryChangeRequestWithdrawRequest'])

        valid_session_with_9 = {
            'session_id': str(uuid4()),
            'change_id': 'cr-max',
            'revision': 0,
            'status': 'DRAFT',
            'rounds': 1,
            'discovery_attempts': 1,
            'draft_attempts': 1,
            'draft_retry_allowed': False,
            'draft_revision_attempts': 0,
            'ready_for_document_review': True,
            'snapshot_sha256': 'a' * 64,
            'open_gaps': [],
            'draft': None,
            'approval': None,
            'handoff': None,
            'change_requests': [valid_cr] * 9,
        }
        with self.assertRaises(AssertionError):
            _assert_matches_schema(self, doc, valid_session_with_9, schemas['DiscoverySession'])
        with self.assertRaises(AssertionError):
            _assert_matches_schema(
                self, doc, {**valid_session_with_9, 'draft_revision_attempts': 4, 'change_requests': []},
                schemas['DiscoverySession'],
            )

        from udh.discovery.discovery_flow import DiscoveryConfig
        from tests.test_discovery_flow import DRAFT, SKILL, mock_pi

        with tempfile.TemporaryDirectory(prefix='udh-cr-openapi-') as tmpdir:
            root = Path(tmpdir)
            trust = TrustStore(root / 'trust')
            core = CoreService(SQLiteStore(root / 'state.db'))
            core.initialize(schema_version=13)
            cli = root / 'tools' / 'openspec'
            cfg = DiscoveryConfig(SKILL, 11434, 'test-model', trust, cli, cli.parent)
            token = 'openapi-cr-token-0123456789'
            srv = GuidedWebServer(
                core_service=core,
                trust_store=trust,
                session_token=token,
                discovery_config=cfg,
            )
            srv.start()
            try:
                hdr = {
                    'X-UDH-Token': token,
                    'Origin': f'http://127.0.0.1:{srv.port}',
                    'Sec-Fetch-Site': 'same-origin',
                }

                def validate_live(oa_route: str, method: str, status: int, body_bytes: bytes):
                    resp_spec = doc['paths'][oa_route][method.lower()]['responses'][str(status)]
                    if '$ref' in resp_spec:
                        resp_spec = _resolve_ref(doc, resp_spec['$ref'])
                    schema = resp_spec['content']['application/json']['schema']
                    parsed = json.loads(body_bytes.decode('utf-8'))
                    _assert_matches_schema(self, doc, parsed, schema, ctx=f'{method} {oa_route} -> {status}')
                    return parsed

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/discovery/sessions', headers=hdr,
                    body=json.dumps({'change_id': 'cr-oa', 'idea': 'Ideia contrato.'}).encode(),
                )
                self.assertEqual(st, 201)
                created_s = validate_live('/api/discovery/sessions', 'POST', 201, b)['session']
                sid = created_s['session_id']
                with mock_pi(side_effect=[
                    SimpleNamespace(ok=True, assistant_text=json.dumps({'gaps': []})),
                    SimpleNamespace(ok=True, assistant_text=json.dumps(DRAFT)),
                ]):
                    flow = srv.discovery_flow
                    s1 = flow.discover(sid, 0)
                    s2 = flow.draft(sid, s1['revision'])
                snap = s2['snapshot_sha256']
                rev = s2['revision']

                cr_oa = '/api/discovery/sessions/{session_id}/change-requests'
                wd_oa = '/api/discovery/sessions/{session_id}/change-requests/withdraw'
                cr_live = f'/api/discovery/sessions/{sid}/change-requests'
                wd_live = f'/api/discovery/sessions/{sid}/change-requests/withdraw'

                # 200 create
                st, _, b = _http_req(
                    srv.port, 'POST', cr_live, headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-cr-1', 'expected_revision': rev,
                        'snapshot_sha256': snap, 'reason': 'Mudar resumo.',
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                cr_res = validate_live(cr_oa, 'POST', 200, b)['session']
                cr_id = cr_res['change_requests'][0]['change_request_id']

                # 409 second open, 400 invalid, 404 missing
                st, _, b = _http_req(
                    srv.port, 'POST', cr_live, headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-cr-2', 'expected_revision': cr_res['revision'],
                        'snapshot_sha256': snap, 'reason': 'Duplicado.',
                    }).encode(),
                )
                self.assertEqual(st, 409)
                validate_live(cr_oa, 'POST', 409, b)

                st, _, b = _http_req(srv.port, 'POST', cr_live, headers=hdr, body=b'{}')
                self.assertEqual(st, 400)
                validate_live(cr_oa, 'POST', 400, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/discovery/sessions/{uuid4()}/change-requests', headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-cr-404', 'expected_revision': 0,
                        'snapshot_sha256': snap, 'reason': 'Ausente.',
                    }).encode(),
                )
                self.assertEqual(st, 404)
                validate_live(cr_oa, 'POST', 404, b)

                # 200 withdraw, 409 second withdraw, 400 invalid, 404 missing
                st, _, b = _http_req(
                    srv.port, 'POST', wd_live, headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-wd-1', 'expected_revision': cr_res['revision'],
                        'snapshot_sha256': snap, 'change_request_id': cr_id,
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                wd_res = validate_live(wd_oa, 'POST', 200, b)['session']

                st, _, b = _http_req(
                    srv.port, 'POST', wd_live, headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-wd-2', 'expected_revision': wd_res['revision'],
                        'snapshot_sha256': snap, 'change_request_id': cr_id,
                    }).encode(),
                )
                self.assertEqual(st, 409)
                validate_live(wd_oa, 'POST', 409, b)

                st, _, b = _http_req(srv.port, 'POST', wd_live, headers=hdr, body=b'{}')
                self.assertEqual(st, 400)
                validate_live(wd_oa, 'POST', 400, b)

                st, _, b = _http_req(
                    srv.port, 'POST', f'/api/discovery/sessions/{uuid4()}/change-requests/withdraw', headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-wd-404', 'expected_revision': 0,
                        'snapshot_sha256': snap, 'change_request_id': str(uuid4()),
                    }).encode(),
                )
                self.assertEqual(st, 404)
                validate_live(wd_oa, 'POST', 404, b)

                # revise route live validation (202, 400, 409)
                rev_oa = '/api/discovery/sessions/{session_id}/change-requests/revise'
                rev_live = f'/api/discovery/sessions/{sid}/change-requests/revise'
                st, _, b = _http_req(
                    srv.port, 'POST', rev_live, headers=hdr, body=b'{}',
                )
                self.assertEqual(st, 400)
                validate_live(rev_oa, 'POST', 400, b)

                st, _, b = _http_req(
                    srv.port, 'POST', cr_live, headers=hdr,
                    body=json.dumps({
                        'request_id': 'oa-cr-for-rev', 'expected_revision': wd_res['revision'],
                        'snapshot_sha256': snap, 'reason': 'Revisar contrato.',
                    }).encode(),
                )
                self.assertEqual(st, 200, b.decode())
                cr_for_rev = validate_live(cr_oa, 'POST', 200, b)['session']
                rev_cr_id = cr_for_rev['change_requests'][-1]['change_request_id']
                revised_draft = {**DRAFT, 'proposal': '## Why\nProposta revisada contrato.\n'}
                with mock_pi(return_value=SimpleNamespace(
                        ok=True, assistant_text=json.dumps(revised_draft))):
                    st, _, b = _http_req(
                        srv.port, 'POST', rev_live, headers=hdr,
                        body=json.dumps({
                            'request_id': 'oa-rev-1', 'expected_revision': cr_for_rev['revision'],
                            'snapshot_sha256': snap, 'change_request_id': rev_cr_id,
                        }).encode(),
                    )
                    self.assertEqual(st, 202, b.decode())
                    rev_job = validate_live(rev_oa, 'POST', 202, b)['job']
                    _wait_terminal_http(srv, hdr, rev_job['job_id'])
                    st, _, b = _http_req(srv.port, 'GET', f"/api/jobs/{rev_job['job_id']}", headers=hdr)
                    self.assertEqual(st, 200)
                    validate_live('/api/jobs/{job_id}', 'GET', 200, b)
                    st, _, b = _http_req(
                        srv.port, 'POST', rev_live, headers=hdr,
                        body=json.dumps({
                            'request_id': 'oa-rev-1', 'expected_revision': cr_for_rev['revision'] + 1,
                            'snapshot_sha256': snap, 'change_request_id': rev_cr_id,
                        }).encode(),
                    )
                    self.assertEqual(st, 409)
                    validate_live(rev_oa, 'POST', 409, b)

                # Legacy projects endpoints contract validation
                st, _, b = _http_req(srv.port, 'GET', '/api/projects', headers=hdr)
                self.assertEqual(st, 200)
                validate_live('/api/projects', 'GET', 200, b)
                st, _, b = _http_req(srv.port, 'GET', '/api/projects/default', headers=hdr)
                self.assertEqual(st, 200)
                validate_live('/api/projects/{project_id}', 'GET', 200, b)
                st, _, b = _http_req(
                    srv.port, 'POST', '/api/projects', headers=hdr,
                    body=json.dumps({'name': 'Legacy', 'request_id': 'oa-proj-legacy'}).encode(),
                )
                self.assertEqual(st, 409)
                validate_live('/api/projects', 'POST', 409, b)
                st, _, b = _http_req(srv.port, 'POST', '/api/projects/default/select', headers=hdr, body=b'{}')
                self.assertEqual(st, 409)
                validate_live('/api/projects/{project_id}/select', 'POST', 409, b)
            finally:
                srv.stop()

    def test_multi_project_endpoints_match_openapi_contract(self):
        doc = _load_json_strict(OPENAPI_PATH)
        with tempfile.TemporaryDirectory(prefix='udh-oa-proj-') as tmpdir:
            projects_root = Path(tmpdir) / 'projects-root'
            projects_root.mkdir()
            token = 'oa-proj-token-0123456789'
            srv = GuidedWebServer(projects_root=projects_root, session_token=token)
            srv.start()
            try:
                hdr = {
                    'X-UDH-Token': token,
                    'Origin': f'http://127.0.0.1:{srv.port}',
                    'Sec-Fetch-Site': 'same-origin',
                }

                def validate_live(oa_route: str, method: str, status: int, body_bytes: bytes):
                    resp_spec = doc['paths'][oa_route][method.lower()]['responses'][str(status)]
                    if '$ref' in resp_spec:
                        resp_spec = _resolve_ref(doc, resp_spec['$ref'])
                    schema = resp_spec['content']['application/json']['schema']
                    parsed = json.loads(body_bytes.decode('utf-8'))
                    _assert_matches_schema(self, doc, parsed, schema, ctx=f'{method} {oa_route} -> {status}')
                    return parsed

                st, _, b = _http_req(srv.port, 'GET', '/api/projects', headers=hdr)
                self.assertEqual(st, 200)
                validate_live('/api/projects', 'GET', 200, b)

                st, _, b = _http_req(
                    srv.port, 'POST', '/api/projects', headers=hdr,
                    body=json.dumps({'name': 'Projeto OA', 'description': 'Desc', 'request_id': 'oa-p1'}).encode(),
                )
                self.assertEqual(st, 201)
                pid = validate_live('/api/projects', 'POST', 201, b)['project']['project_id']

                st, _, b = _http_req(srv.port, 'GET', f'/api/projects/{pid}', headers=hdr)
                self.assertEqual(st, 200)
                validate_live('/api/projects/{project_id}', 'GET', 200, b)

                st, _, b = _http_req(srv.port, 'POST', f'/api/projects/{pid}/select', headers=hdr, body=b'{}')
                self.assertEqual(st, 200)
                validate_live('/api/projects/{project_id}/select', 'POST', 200, b)
            finally:
                srv.stop()


if __name__ == '__main__':
    unittest.main()
