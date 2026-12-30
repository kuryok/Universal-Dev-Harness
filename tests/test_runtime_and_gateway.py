"""Testes complementares do RuntimeManager, Gateway stdlib endurecido e PiAdapter."""
from io import BytesIO
import json
import os
from pathlib import Path
from select import select
import socket
import stat
import tempfile
import threading
import time
import unittest

from udh.adapters.pi import PiAdapter, parse_pi_jsonl
from udh.core.domain import CoreError
from udh.execution.gateway import (
    DEFAULT_STUB_MODEL,
    GatewayConfig,
    GatewayError,
    InferenceGateway,
    OPENCODE_ZEN_PUBLIC_TOKEN,
    SecretWindowScanner,
    build_openai_compatible_payload,
    build_openrouter_payload,
    list_opencode_zen_free_models,
    verify_opencode_zen_free_model,
    verify_openrouter_free_model,
)
from udh.core.policy import policy_v2_sha256
from udh.execution.runtime import BindMount, ContainerResult, RuntimeIsolationError, RuntimeManager, _validate_mounts
from udh.core.trust_store import TrustStore


class _FakeHTTPResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None):
        self.status = status
        self._stream = BytesIO(body)
        self._headers = headers or {}

    def read(self, amt=None):
        return self._stream.read(amt)

    def readline(self, limit=-1):
        return self._stream.readline(limit)

    def getheader(self, name, default=''):
        return self._headers.get(name, default)


class _FakeHTTPSConnection:
    def __init__(self, responses: list[_FakeHTTPResponse]):
        self._responses = list(responses)
        self.requests: list[tuple] = []
        self.sock = None

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, headers or {}))

    def getresponse(self):
        return self._responses.pop(0)

    def close(self):
        pass


def _raw_uds(sock_path: Path, raw: bytes) -> tuple[int, str]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
        cli.settimeout(4.0)
        cli.connect(str(sock_path))
        cli.sendall(raw)
        buf = bytearray()
        while True:
            chunk = cli.recv(8192)
            if not chunk:
                break
            buf.extend(chunk)
    text = buf.decode('utf-8', errors='replace')
    parts = text.split('\r\n', 1)[0].split(' ')
    return (int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0), text


class RuntimeAndGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_runtime_mount_validation_rejects_dangerous_paths_and_artifact_ipc(self):
        ws = self.root / 'ws'
        store = self.root / 'store'
        ipc = self.root / 'ipc'
        for d in (ws, store, ipc):
            d.mkdir()

        # Rejeita caracteres de injeção no destino
        with self.assertRaises(RuntimeIsolationError):
            _validate_mounts((BindMount(ws, '/workspace,readonly=false', readonly=False),), profile='developer')

        # Rejeita montar $HOME
        with self.assertRaises(RuntimeIsolationError):
            _validate_mounts((BindMount(Path.home(), '/workspace', readonly=True),), profile='developer')

        # Rejeita montar /etc
        with self.assertRaises(RuntimeIsolationError):
            _validate_mounts((BindMount(Path('/etc'), '/host-etc', readonly=True),), profile='developer')

        # Rejeita montagem gravável sobre TrustStore
        with self.assertRaises(RuntimeIsolationError):
            _validate_mounts((BindMount(store, '/workspace', readonly=False),), profile='developer', forbidden_rw_roots=(store,))

        # Rejeita /ipc (inclusive variantes não normalizadas //ipc e /./ipc) no perfil artifact
        for forbidden_ipc in ('/ipc', '//ipc', '/./ipc', '/ipc/sub'):
            with self.assertRaises(RuntimeIsolationError):
                _validate_mounts((BindMount(ipc, forbidden_ipc, readonly=True),), profile='artifact')

        # Permite padrão E4 (/udh/agent-config rw + arquivos :ro) no perfil developer
        cfg_file = self.root / 'models.json'
        cfg_file.write_text('{}\n', encoding='utf-8')
        validated = _validate_mounts(
            (
                BindMount(ws, '/workspace', readonly=False),
                BindMount(ipc, '/udh/agent-config', readonly=False),
                BindMount(cfg_file, '/udh/agent-config/models.json', readonly=True),
            ),
            profile='developer',
        )
        self.assertEqual(len(validated), 3)

    def test_gateway_slowloris_concurrency_503_and_framing(self):
        audit = self.root / 'audit.jsonl'
        cfg = GatewayConfig(
            run_id='test-gw',
            policy_sha256=policy_v2_sha256(),
            audit_path=audit,
            backend='stub',
            allowed_models=(DEFAULT_STUB_MODEL,),
            allow_tools=False,
            max_concurrency=1,
            max_calls=3,
            header_timeout_seconds=0.8,
            body_timeout_seconds=1.0,
        )
        with InferenceGateway(cfg) as gw:
            assert gw.ipc_dir is not None and gw.socket_path is not None
            self.assertEqual(stat.S_IMODE(os.stat(gw.ipc_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(gw.socket_path).st_mode), 0o600)
            self.assertLessEqual(len(str(gw.socket_path).encode('utf-8')), 100)

            # Slowloris 1 byte a cada 0.2s deve tomar 408 no deadline absoluto
            slow_status = None
            t0 = time.monotonic()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as slow:
                slow.settimeout(3.0)
                slow.connect(str(gw.socket_path))
                slow.sendall(b'POST /v1/chat/completions HTTP/1.1\r\n')
                # Ocupa o único slot para testar 503 concorrente ao mesmo tempo!
                time.sleep(0.05)
                s503, body503 = _raw_uds(gw.socket_path, b'POST /v1/chat/completions HTTP/1.1\r\n\r\n')
                self.assertEqual(s503, 503)
                self.assertIn('concurrency_limit_exceeded', body503)

                for _ in range(6):
                    try:
                        slow.sendall(b'A')
                    except OSError:
                        break
                    time.sleep(0.2)
                try:
                    resp = slow.recv(4096).decode('utf-8', errors='replace')
                    if resp.startswith('HTTP/1.1 '):
                        slow_status = int(resp.split(' ')[1])
                except OSError:
                    pass
            elapsed = time.monotonic() - t0
            self.assertEqual(slow_status, 408)
            self.assertLess(elapsed, 2.5)

            # Transfer-Encoding deve ser recusado com 400
            te_req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Transfer-Encoding: chunked\r\n\r\n'
            ).encode('utf-8')
            s_te, _ = _raw_uds(gw.socket_path, te_req)
            self.assertEqual(s_te, 400)
            time.sleep(0.05)

            # Requisição válida após liberação do slot funciona (prova release em finally)
            body = json.dumps({'model': DEFAULT_STUB_MODEL, 'stream': True, 'messages': []}).encode('utf-8')
            ok_req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            s_ok, text_ok = _raw_uds(gw.socket_path, ok_req)
            self.assertEqual(s_ok, 200)
            self.assertIn('UDH_CONFO', text_ok)
            self.assertIn('RMANCE_OK', text_ok)
            self.assertIn('data: [DONE]', text_ok)

    def _draft_sse(self, payload):
        model = 'acme/test:free'
        catalog = json.dumps({'data': [{'id': model, 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode()
        responses = [_FakeHTTPResponse(200, catalog),
                     _FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'})]
        path = self.root / 'draft.jsonl'
        config = GatewayConfig(
            run_id='draft', policy_sha256=policy_v2_sha256(), audit_path=path,
            backend='openrouter_free', allowed_models=(model,), max_output_tokens=4096,
            max_response_bytes=512 * 1024, discovery_content_limit=256 * 1024,
            secret_resolver=lambda: 'MARCADOR_DE_TESTE_123',
            openrouter_connection_factory=lambda: _FakeHTTPSConnection([responses.pop(0)]),
        )
        with InferenceGateway(config) as gw:
            body = json.dumps({'model': model, 'stream': True, 'max_tokens': 2048,
                               'messages': [{'role': 'user', 'content': 'oi'}]}).encode()
            req = (f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                   f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body
            _, response = _raw_uds(gw.socket_path, req)
        return response, json.loads(path.read_text().splitlines()[-1])

    def test_single_handler_waits_for_audit_after_last_chunk(self):
        from threading import Event, Thread
        gateway = InferenceGateway(GatewayConfig(
            run_id='one', policy_sha256=policy_v2_sha256(), audit_path=self.root / 'one.jsonl',
            max_concurrency=1,
        ))
        started = Event()
        released = Event()
        self.assertTrue(gateway._slots.acquire(timeout=1))

        def wait():
            started.set()
            gateway.wait_for_single_handler()
            released.set()

        thread = Thread(target=wait)
        thread.start()
        try:
            self.assertTrue(started.wait(1))
            self.assertFalse(released.is_set())
        finally:
            gateway._slots.release()
            thread.join(2)
        self.assertTrue(released.is_set())

    def test_draft_projects_only_content_and_audits_effective_limit(self):
        frames = []
        for i in range(600):
            event = {'choices': [{'index': 0, 'delta': {'content': 'á', 'reasoning': 'privado' * 42},
                                  'finish_reason': 'stop' if i == 599 else None}]}
            if i == 599:
                event['usage'] = {'completion_tokens': 2082, 'completion_tokens_details': {'reasoning_tokens': 1000},
                                  'cost': 0}
            frames.append(b'data: ' + json.dumps(event).encode() + b'\n\n')
        stream = b''.join(frames) + b'data: [DONE]\n\n'
        self.assertLess(len(stream), 262373)
        stream = b':' + b'x' * (262373 - len(stream) - 3) + b'\n\n' + stream
        response, audit = self._draft_sse(stream)
        self.assertEqual(audit['response_bytes'], 262373)
        self.assertEqual(audit['stream_events'], 600)
        self.assertEqual(audit['content_bytes'], 1200)
        self.assertEqual(audit['max_output_tokens'], 2048)
        self.assertTrue(audit['completion_tokens_exceeded'])
        self.assertEqual(audit['usage']['reasoning_tokens'], 1000)
        self.assertEqual(audit['finish_reason'], 'stop')
        self.assertEqual(audit['verdict'], 'real_stream_complete')
        self.assertEqual(response.count('á'), 600)
        self.assertNotIn('privado', response)
        self.assertNotIn('reasoning', response)
        _, without_details = self._draft_sse(
            b'data: {"choices":[],"usage":{"completion_tokens":3,"cost":0}}\n\ndata: [DONE]\n\n')
        self.assertNotIn('reasoning_tokens', without_details['usage'])
        self.assertFalse(without_details['completion_tokens_exceeded'])

    def test_draft_inspects_discarded_fields_and_both_byte_limits(self):
        def event(delta):
            return b'data: ' + json.dumps({'choices': [{'delta': delta}]}).encode() + b'\n\n'

        for payload, verdict in (
                (event({'reasoning': 'MARCADOR_DE'}) + event({'reasoning': '_TESTE_123'}),
                 'secret_in_response_blocked'),
                (event({'content': 'x' * 60000}) * 5, 'response_budget_exceeded'),
                (event({'reasoning': 'x' * 60000}) * 9, 'response_budget_exceeded'),
                (b'data: {"choices":[],"usage":{"cost":1}}\n\n', 'nonzero_cost_blocked')):
            with self.subTest(verdict=verdict):
                response, audit = self._draft_sse(payload + b'data: [DONE]\n\n')
                self.assertEqual(audit['verdict'], verdict)
                self.assertNotIn('MARCADOR_DE', response)
                self.assertNotIn('reasoning', response)
                self.assertNotIn('[DONE]', response)

    def test_openrouter_free_hardening_allowlist_pricing_and_sliding_secret_scan(self):
        # 1. Payload reconstruído por allowlist descarta provider/route/models do contêiner
        rebuilt = build_openrouter_payload(
            {
                'model': 'acme/test:free',
                'stream': True,
                'messages': [{'role': 'user', 'content': 'oi'}],
                'max_tokens': 999999,
                'provider': {'max_price': {'prompt': 999, 'completion': 999}},
                'route': 'fallback',
                'models': ['paid/model'],
                'tools': [{'type': 'function'}],
            },
            allowed_model='acme/test:free',
            allow_tools=False,
        )
        self.assertEqual(rebuilt['provider'], {'max_price': {'prompt': 0, 'completion': 0}})
        self.assertNotIn('route', rebuilt)
        self.assertNotIn('models', rebuilt)
        self.assertNotIn('tools', rebuilt)
        self.assertEqual(rebuilt['max_tokens'], 1024)

        # 1b. Clamp real de max_tokens / max_completion_tokens (sem rebaixar para 256) e validação de GatewayConfig
        rebuilt_completion = build_openrouter_payload(
            {'messages': [{'role': 'user', 'content': 'oi'}], 'max_completion_tokens': 8192},
            allowed_model='acme/test:free',
            max_tokens_cap=4096,
        )
        self.assertEqual(rebuilt_completion['max_tokens'], 4096)

        rebuilt_exact = build_openrouter_payload(
            {'messages': [{'role': 'user', 'content': 'oi'}], 'max_completion_tokens': 2048},
            allowed_model='acme/test:free',
            max_tokens_cap=4096,
        )
        self.assertEqual(rebuilt_exact['max_tokens'], 2048)

        for bad_val in (None, 0, -10, True, '4096'):
            rebuilt_default = build_openrouter_payload(
                {'messages': [{'role': 'user', 'content': 'oi'}], 'max_tokens': bad_val},
                allowed_model='acme/test:free',
                max_tokens_cap=4096,
            )
            self.assertEqual(rebuilt_default['max_tokens'], 4096)

        with self.assertRaises(GatewayError):
            build_openrouter_payload(
                {'messages': [{'role': 'user', 'content': 'oi'}]},
                allowed_model='acme/test:free',
                max_tokens_cap=0,
            )

        with self.assertRaises(GatewayError):
            GatewayConfig(run_id='r', policy_sha256='0' * 64, audit_path=Path('/tmp/a.jsonl'), max_output_tokens=0)
        with self.assertRaises(GatewayError):
            GatewayConfig(run_id='r', policy_sha256='0' * 64, audit_path=Path('/tmp/a.jsonl'), max_output_tokens=True)
        with self.assertRaises(GatewayError):
            GatewayConfig(run_id='r', policy_sha256='0' * 64, audit_path=Path('/tmp/a.jsonl'), max_output_tokens=99999)

        # 2. Catálogo exige :free e todos os campos de pricing == 0 (inclusive request/image)
        free_catalog = json.dumps({
            'data': [
                {'id': 'acme/free-ok:free', 'pricing': {'prompt': '0', 'completion': '0', 'request': '0'}},
                {'id': 'acme/hidden-fee:free', 'pricing': {'prompt': '0', 'completion': '0', 'request': '0.01'}},
                {'id': 'acme/paid-model', 'pricing': {'prompt': '0', 'completion': '0'}},
            ]
        }).encode('utf-8')
        self.assertTrue(verify_openrouter_free_model(
            'acme/free-ok:free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, free_catalog)]),
        ))
        self.assertFalse(verify_openrouter_free_model(
            'acme/hidden-fee:free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, free_catalog)]),
        ))
        self.assertFalse(verify_openrouter_free_model(
            'acme/paid-model',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, free_catalog)]),
        ))
        # Redirect 302 recusado
        self.assertFalse(verify_openrouter_free_model(
            'acme/free-ok:free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(302, b'')]),
        ))

        # 3. Janela deslizante detecta segredo fatiado entre chunks SSE
        scanner = SecretWindowScanner('SUPER_SECRET_KEY_12345')
        self.assertFalse(scanner.contains_secret(b'data: {"delta":"hello SUPER_SEC'))
        self.assertTrue(scanner.contains_secret(b'RET_KEY_12345 world"}\n'))

        # 4. Gateway openrouter_free bloqueia resposta com segredo fatiado e registra auditoria sem segredo
        secret = 'SK_OR_SYNTHETIC_SECRET_9999'
        audit = self.root / 'or-audit.jsonl'
        sse_leak = (
            b'data: {"choices":[{"delta":{"content":"part1 SK_OR_SYNTH"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"ETIC_SECRET_9999"}}]}\n\n'
            b'data: [DONE]\n\n'
        )
        responses = [
            _FakeHTTPResponse(200, free_catalog),
            _FakeHTTPResponse(200, sse_leak, {'Content-Type': 'text/event-stream'}),
        ]
        cfg = GatewayConfig(
            run_id='test-or',
            policy_sha256=policy_v2_sha256(),
            audit_path=audit,
            backend='openrouter_free',
            allowed_models=('acme/free-ok:free',),
            secret_resolver=lambda: secret,
            openrouter_connection_factory=lambda: _FakeHTTPSConnection([responses.pop(0)]),
        )
        with InferenceGateway(cfg) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': 'acme/free-ok:free', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            _status, text = _raw_uds(gw.socket_path, req)
            self.assertNotIn(secret, text)

        audit_text = audit.read_text(encoding='utf-8')
        self.assertIn('secret_in_response_blocked', audit_text)
        self.assertNotIn(secret, audit_text)

    def test_opencode_zen_free_catalog_and_hardening(self):
        catalog = json.dumps({
            'data': [
                {'id': 'deepseek-v4.1-flash-free'},
                {'id': 'paid-model'},
                {'id': 'hidden-fee-free', 'pricing': {'prompt': '0', 'completion': '0.01'}},
                {'id': 'zero-priced-free', 'pricing': {'prompt': '0', 'completion': '0'}},
            ]
        }).encode('utf-8')

        # 1. Catálogo aceita somente -free sem cobrança e recusa 3xx
        self.assertEqual(
            list_opencode_zen_free_models(
                connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
            ),
            ['deepseek-v4.1-flash-free', 'zero-priced-free'],
        )
        self.assertTrue(verify_opencode_zen_free_model(
            'deepseek-v4.1-flash-free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        ))
        self.assertFalse(verify_opencode_zen_free_model(
            'paid-model',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        ))
        self.assertFalse(verify_opencode_zen_free_model(
            'hidden-fee-free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        ))
        self.assertFalse(verify_opencode_zen_free_model(
            'absent-model-free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
        ))
        self.assertFalse(verify_opencode_zen_free_model(
            'deepseek-v4.1-flash-free',
            connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(302, b'')]),
        ))

        # 2. Config fail-closed: recusa tools, modelo não -free e credencial com CR/LF ou curta
        with self.assertRaises(GatewayError):
            InferenceGateway(GatewayConfig(
                run_id='zen-bad-model', policy_sha256=policy_v2_sha256(),
                audit_path=self.root / 'z1.jsonl', backend='opencode_zen_free',
                allowed_models=('paid-model',), secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            ))
        with self.assertRaises(GatewayError):
            InferenceGateway(GatewayConfig(
                run_id='zen-bad-tools', policy_sha256=policy_v2_sha256(),
                audit_path=self.root / 'z2.jsonl', backend='opencode_zen_free',
                allowed_models=('deepseek-v4.1-flash-free',), allow_tools=True,
                secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            ))
        for bad_secret in ('short', 'validkey\r\nX-Evil: 1', 'has space key'):
            with self.subTest(bad_secret=bad_secret), self.assertRaises(GatewayError):
                with InferenceGateway(GatewayConfig(
                    run_id='zen-bad-secret', policy_sha256=policy_v2_sha256(),
                    audit_path=self.root / 'z3.jsonl', backend='opencode_zen_free',
                    allowed_models=('deepseek-v4.1-flash-free',),
                    secret_resolver=lambda s=bad_secret: s,
                    opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]),
                )):
                    pass

        # 3. Operação com 'public': aceita function_call=None, omite reasoning_content e entrega SSE UTF-8
        zen_ok = json.dumps({
            'choices': [{
                'finish_reason': 'stop',
                'message': {
                    'role': 'assistant',
                    'content': '{"gaps":[],"note":"public api ação"}',
                    'reasoning_content': 'INTERNAL_REASONING_NEVER_FORWARD',
                    'function_call': None,
                    'tool_calls': None,
                },
            }],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15, 'cost': 0},
        }, ensure_ascii=False).encode('utf-8')
        ok_responses = [_FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, zen_ok)]
        ok_connections = []

        def zen_upstream():
            upstream = _FakeHTTPSConnection([ok_responses.pop(0)])
            ok_connections.append(upstream)
            return upstream

        audit_ok = self.root / 'zen-ok.jsonl'
        cfg_ok = GatewayConfig(
            run_id='zen-ok', policy_sha256=policy_v2_sha256(), audit_path=audit_ok,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            local_discovery_max_tokens=120, max_output_tokens=4096,
            opencode_zen_connection_factory=zen_upstream,
        )
        with InferenceGateway(cfg_ok) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
                'max_tokens': 4096,
                'messages': [{'role': 'user', 'content': 'oi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            status, text = _raw_uds(gw.socket_path, req)
            self.assertEqual(status, 200)
            self.assertIn('public api ação', text)
            self.assertNotIn('INTERNAL_REASONING_NEVER_FORWARD', text)
            self.assertIn('[DONE]', text)
        self.assertEqual(json.loads(ok_connections[-1].requests[0][2])['max_tokens'], 120)
        self.assertIn('zen_stream_complete', audit_ok.read_text(encoding='utf-8'))

        # 4. Chave pessoal vazada em reasoning_content (inclusive via escape \u) ou custo > 0 -> bloqueados
        personal_secret = 'ZEN_PERSONAL_SECRET_8888'
        escaped_secret = personal_secret[:-1] + '\\u0038'
        leak_body = (
            '{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"ok",'
            f'"reasoning_content":"leak {escaped_secret}"'
            '}}]}'
        ).encode('utf-8')
        leak_responses = [_FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, leak_body)]
        audit_leak = self.root / 'zen-leak.jsonl'
        cfg_leak = GatewayConfig(
            run_id='zen-leak', policy_sha256=policy_v2_sha256(), audit_path=audit_leak,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: personal_secret,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([leak_responses.pop(0)]),
        )
        with InferenceGateway(cfg_leak) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            status, text = _raw_uds(gw.socket_path, req)
            self.assertEqual(status, 502)
            self.assertNotIn(personal_secret, text)
        leak_audit_text = audit_leak.read_text(encoding='utf-8')
        self.assertIn('secret_in_response_blocked', leak_audit_text)
        self.assertNotIn(personal_secret, leak_audit_text)

        # 5. usage.cost > 0 bloqueado
        paid_body = json.dumps({
            'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '{}'}}],
            'usage': {'cost': 0.002},
        }).encode('utf-8')
        paid_responses = [_FakeHTTPResponse(200, catalog), _FakeHTTPResponse(200, paid_body)]
        audit_paid = self.root / 'zen-paid.jsonl'
        cfg_paid = GatewayConfig(
            run_id='zen-paid', policy_sha256=policy_v2_sha256(), audit_path=audit_paid,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([paid_responses.pop(0)]),
        )
        with InferenceGateway(cfg_paid) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            status, _ = _raw_uds(gw.socket_path, req)
            self.assertEqual(status, 502)
        self.assertIn('nonzero_cost_blocked', audit_paid.read_text(encoding='utf-8'))

        # 6. Falhas upstream em /zen/v1/chat/completions: HTTP 302/429, tool_calls, finish_reason=length
        for label, resp_obj, expected_verdict in (
            ('http302', _FakeHTTPResponse(302, b''), 'provider_http_302'),
            ('http429', _FakeHTTPResponse(429, b'{"error":"rate_limit"}'), 'provider_http_429'),
            ('tools', _FakeHTTPResponse(200, json.dumps({
                'choices': [{'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': '{}', 'tool_calls': [{'id': '1'}],
                }}],
            }).encode('utf-8')), 'zen_tools_present'),
            ('length', _FakeHTTPResponse(200, json.dumps({
                'choices': [{'finish_reason': 'length', 'message': {'role': 'assistant', 'content': '{}'}}],
            }).encode('utf-8')), 'zen_finish_length'),
        ):
            with self.subTest(case=label):
                seq = [_FakeHTTPResponse(200, catalog), resp_obj]
                aud = self.root / f'zen-{label}.jsonl'
                cfg_case = GatewayConfig(
                    run_id=f'zen-{label}', policy_sha256=policy_v2_sha256(), audit_path=aud,
                    backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
                    secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
                    opencode_zen_connection_factory=lambda s=seq: _FakeHTTPSConnection([s.pop(0)]),
                )
                with InferenceGateway(cfg_case) as gw:
                    assert gw.socket_path is not None
                    body = json.dumps({
                        'model': 'deepseek-v4.1-flash-free', 'stream': True,
                        'messages': [{'role': 'user', 'content': 'hi'}],
                    }).encode('utf-8')
                    req = (
                        f'POST /v1/chat/completions HTTP/1.1\r\n'
                        f'Authorization: Bearer {gw.capability_token}\r\n'
                        f'X-UDH-Purpose: inference\r\n'
                        f'Content-Length: {len(body)}\r\n\r\n'
                    ).encode('utf-8') + body
                    status, _ = _raw_uds(gw.socket_path, req)
                    self.assertEqual(status, 502)
                self.assertIn(expected_verdict, aud.read_text(encoding='utf-8'))

        # 7. Segredo pessoal fatiado em bytes brutos entre chunks read1 -> bloqueado na leitura
        class _ChunkedResp:
            status = 200

            def __init__(self, chunks):
                self._chunks = list(chunks)

            def read1(self, _n=-1):
                return self._chunks.pop(0) if self._chunks else b''

        raw_secret = 'RAW_CHUNK_SECRET_7777'
        chunked_responses = [
            _FakeHTTPResponse(200, catalog),
            _ChunkedResp([
                b'{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"a RAW_CHUNK_',
                b'SECRET_7777 b"}}]}',
            ]),
        ]
        audit_raw_leak = self.root / 'zen-raw-leak.jsonl'
        cfg_raw_leak = GatewayConfig(
            run_id='zen-raw-leak', policy_sha256=policy_v2_sha256(), audit_path=audit_raw_leak,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: raw_secret,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([chunked_responses.pop(0)]),
        )
        with InferenceGateway(cfg_raw_leak) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            status, text = _raw_uds(gw.socket_path, req)
            self.assertEqual(status, 502)
            self.assertNotIn(raw_secret, text)
        raw_audit = audit_raw_leak.read_text(encoding='utf-8')
        self.assertIn('secret_in_response_blocked', raw_audit)
        self.assertNotIn(raw_secret, raw_audit)

        # 8. Timeout wall-clock (threading.Timer) aborta conexão lenta em /zen/v1/models e /zen/v1/chat/completions
        class _HangingConn:
            def __init__(self):
                self.sock = None
                self.aborted = threading.Event()

            def request(self, *args, **kwargs):
                pass

            def getresponse(self):
                self.aborted.wait(timeout=3.0)
                raise OSError('connection aborted by wall-clock timer')

            def close(self):
                self.aborted.set()

        hang_cat = _HangingConn()
        t0 = time.monotonic()
        with self.assertRaises(GatewayError):
            list_opencode_zen_free_models(connection_factory=lambda: hang_cat, timeout_seconds=0.15)
        self.assertTrue(hang_cat.aborted.is_set())
        self.assertLess(time.monotonic() - t0, 2.0)

        hang_chat = _HangingConn()
        hang_seq = [_FakeHTTPSConnection([_FakeHTTPResponse(200, catalog)]), hang_chat]
        audit_hang = self.root / 'zen-hang.jsonl'
        cfg_hang = GatewayConfig(
            run_id='zen-hang', policy_sha256=policy_v2_sha256(), audit_path=audit_hang,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            call_timeout_seconds=0.2,
            opencode_zen_connection_factory=lambda: hang_seq.pop(0),
        )
        t1 = time.monotonic()
        with InferenceGateway(cfg_hang) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            status, _ = _raw_uds(gw.socket_path, req)
            self.assertEqual(status, 502)
        self.assertTrue(hang_chat.aborted.is_set())
        self.assertLess(time.monotonic() - t1, 2.0)

    def test_pi_jsonl_parser_strict_stop_reason_and_error_detection(self):
        ok_stream = (
            '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"UDH_CONFORMANCE_OK"}],"stopReason":"stop"}}\n'
            '{"type":"agent_end","messages":[{"role":"assistant","stopReason":"stop"}]}\n'
        )
        parsed_ok = parse_pi_jsonl(ok_stream)
        self.assertEqual(parsed_ok['last_stop_reason'], 'stop')
        self.assertFalse(parsed_ok['has_error_event'])
        self.assertEqual(parsed_ok['assistant_text'], 'UDH_CONFORMANCE_OK')

        # Mesmo com exit 0, stopReason=error deve ser detectado
        err_stream = (
            '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"PARCIAL"}],"stopReason":"error","errorMessage":"socket closed"}}\n'
        )
        parsed_err = parse_pi_jsonl(err_stream)
        self.assertTrue(parsed_err['has_error_event'])
        self.assertEqual(parsed_err['last_stop_reason'], 'error')

        # stopReason=length não é tratado como stop pleno
        len_stream = (
            '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"cortado"}],"stopReason":"length"}}\n'
        )
        parsed_len = parse_pi_jsonl(len_stream)
        self.assertEqual(parsed_len['last_stop_reason'], 'length')

    def test_gateway_peer_denied_body_timeout_bare_lf_and_nonzero_cost_variants(self):
        from unittest.mock import patch

        audit = self.root / 'extra-audit.jsonl'
        cfg = GatewayConfig(
            run_id='test-extra-gw',
            policy_sha256=policy_v2_sha256(),
            audit_path=audit,
            backend='stub',
            allowed_models=(DEFAULT_STUB_MODEL,),
            header_timeout_seconds=1.0,
            body_timeout_seconds=0.6,
        )
        with InferenceGateway(cfg) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': DEFAULT_STUB_MODEL, 'stream': True, 'messages': []}).encode('utf-8')

            # 1. SO_PEERCRED com UID diferente -> 403 peer_denied
            with patch('udh.execution.gateway.os.getuid', return_value=os.getuid() + 1):
                req = (
                    f'POST /v1/chat/completions HTTP/1.1\r\n'
                    f'Authorization: Bearer {gw.capability_token}\r\n'
                    f'X-UDH-Purpose: inference\r\n'
                    f'Content-Length: {len(body)}\r\n\r\n'
                ).encode('utf-8') + body
                s_peer, text_peer = _raw_uds(gw.socket_path, req)
                self.assertEqual(s_peer, 403)
                self.assertIn('peer_denied', text_peer)

            # 2. LF nu dentro dos cabeçalhos -> 400 malformed_header
            bare_lf = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\nX-Injected: 1\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: 2\r\n\r\n{{}}'
            ).encode('utf-8')
            s_lf, text_lf = _raw_uds(gw.socket_path, bare_lf)
            self.assertEqual(s_lf, 400)
            self.assertIn('malformed_header', text_lf)

            # 3. request_body_timeout (cabeçalhos completos, corpo lento excede body_deadline -> 408)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
                cli.settimeout(4.0)
                cli.connect(str(gw.socket_path))
                head = (
                    f'POST /v1/chat/completions HTTP/1.1\r\n'
                    f'Authorization: Bearer {gw.capability_token}\r\n'
                    f'X-UDH-Purpose: inference\r\n'
                    f'Content-Length: 100\r\n\r\n'
                ).encode('utf-8')
                cli.sendall(head + b'{')
                time.sleep(1.8)
                resp = cli.recv(4096).decode('utf-8', errors='replace')
                self.assertIn('408', resp)
                self.assertIn('request_body_timeout', resp)

        # 4. nonzero_cost_blocked em openrouter_free tanto para float quanto para string!
        free_catalog = json.dumps({
            'data': [{'id': 'acme/free-ok:free', 'pricing': {'prompt': '0', 'completion': '0'}}]
        }).encode('utf-8')
        for bad_cost_json in ('0.05', '"0.05"'):
            or_audit = self.root / f'cost-{bad_cost_json.strip(chr(34))}.jsonl'
            sse = (
                f'data: {{"choices":[{{"delta":{{"content":"ok"}}}}],"usage":{{"cost":{bad_cost_json}}}}}\n\n'
                f'data: [DONE]\n\n'
            ).encode('utf-8')
            resps = [
                _FakeHTTPResponse(200, free_catalog),
                _FakeHTTPResponse(200, sse, {'Content-Type': 'text/event-stream'}),
            ]
            or_cfg = GatewayConfig(
                run_id='test-cost',
                policy_sha256=policy_v2_sha256(),
                audit_path=or_audit,
                backend='openrouter_free',
                allowed_models=('acme/free-ok:free',),
                secret_resolver=lambda: 'SK_SYNTHETIC_COST_TEST_12345',
                openrouter_connection_factory=lambda: _FakeHTTPSConnection([resps.pop(0)]),
            )
            with InferenceGateway(or_cfg) as gw:
                assert gw.socket_path is not None
                req_body = json.dumps({'model': 'acme/free-ok:free', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode('utf-8')
                req = (
                    f'POST /v1/chat/completions HTTP/1.1\r\n'
                    f'Authorization: Bearer {gw.capability_token}\r\n'
                    f'X-UDH-Purpose: inference\r\n'
                    f'Content-Length: {len(req_body)}\r\n\r\n'
                ).encode('utf-8') + req_body
                _raw_uds(gw.socket_path, req)
            self.assertIn('nonzero_cost_blocked', or_audit.read_text(encoding='utf-8'))

    def test_pi_adapter_remote_tuning_preserves_conformance_and_stub_bounds(self):
        from types import SimpleNamespace

        captured = {}

        class _CaptureRuntime:
            def load_manifest(self):
                return SimpleNamespace(
                    node_bin='/opt/udh/bin/node',
                    pi_entrypoint='/opt/pi/cli.js',
                    bridge_path='/opt/udh/bridge.mjs',
                    image_ref='localhost/udh-runtime@sha256:' + 'a' * 64,
                )

            def run_developer(self, *, mounts, env, **kwargs):
                models_m = next(m for m in mounts if m.destination == '/udh/agent-config/models.json')
                settings_m = next(m for m in mounts if m.destination == '/udh/agent-config/settings.json')
                captured['models'] = json.loads(Path(models_m.source).read_text(encoding='utf-8'))
                captured['settings'] = json.loads(Path(settings_m.source).read_text(encoding='utf-8'))
                captured['env'] = dict(env)
                return ContainerResult(
                    container_name='cap', profile='developer', image_ref=kwargs['image_ref'], returncode=0,
                    stdout=(
                        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"OK"}],"stopReason":"stop"}}\n'
                        '{"type":"agent_end","messages":[{"role":"assistant","stopReason":"stop"}]}\n'
                    ),
                    stderr='', outcome=None, elapsed_seconds=0.01, inspection={}, cleanup_verified=True,
                )

        ws = self.root / 'ws-pi-tune'
        ws.mkdir()
        adapter = PiAdapter(runtime_manager=_CaptureRuntime())

        # 1. Stub em conformance e developer_python_stdlib mantém limites 512 / 16000 / 8000 / 15000
        stub_cfg = GatewayConfig(
            run_id='pi-stub-tune', policy_sha256=policy_v2_sha256(), audit_path=self.root / 'pi-stub.jsonl',
            backend='stub', allowed_models=(DEFAULT_STUB_MODEL,), call_timeout_seconds=60.0, max_output_tokens=4096,
        )
        with InferenceGateway(stub_cfg) as gw_stub:
            for prof in ('conformance', 'developer_python_stdlib'):
                with self.assertRaises(CoreError):
                    adapter.run(workspace=ws, gateway=gw_stub, profile=prof, prompt='hi', max_output_tokens=513)
                res = adapter.run(workspace=ws, gateway=gw_stub, profile=prof, prompt='hi', max_output_tokens=512)
                self.assertTrue(res.ok)
                model_entry = captured['models']['providers']['udh']['models'][0]
                self.assertEqual(model_entry['contextWindow'], 16000)
                self.assertEqual(model_entry['maxTokens'], 512)
                self.assertEqual(captured['settings']['httpIdleTimeoutMs'], 8000)
                self.assertEqual(captured['settings']['retry']['provider']['timeoutMs'], 8000)
                self.assertEqual(captured['env']['UDH_GATEWAY_TIMEOUT_MS'], '15000')

        # 2. Backend remoto em developer_python_stdlib: maxTokens até min(gw, 16384), contextWindow 128000, timeout [15000, 120000]
        for call_timeout, gw_max_out, req_tokens, expected_ms in (
            (1.0, 4096, 4096, 15000),
            (60.0, 8192, 8192, 70000),
            (150.0, 20000, 16384, 120000),
        ):
            with self.subTest(call_timeout=call_timeout, gw_max_out=gw_max_out):
                rem_cfg = GatewayConfig(
                    run_id=f'pi-rem-{int(call_timeout)}', policy_sha256=policy_v2_sha256(),
                    audit_path=self.root / f'pi-rem-{int(call_timeout)}.jsonl',
                    backend='openai', allowed_models=('gpt-4.1-mini',), allow_paid_inference=True,
                    secret_resolver=lambda: 'SK_OPENAI_SYNTHETIC_123456',
                    call_timeout_seconds=call_timeout, max_output_tokens=gw_max_out,
                    allow_tools=True, allowed_tool_names=('read', 'write', 'edit'),
                )
                with InferenceGateway(rem_cfg) as gw_rem:
                    res = adapter.run(
                        workspace=ws, gateway=gw_rem, profile='developer_python_stdlib',
                        prompt='hi', model='gpt-4.1-mini', allowed_tools=('read', 'write', 'edit'),
                        max_output_tokens=req_tokens,
                    )
                    self.assertTrue(res.ok)
                    model_entry = captured['models']['providers']['udh']['models'][0]
                    self.assertEqual(model_entry['contextWindow'], 128000)
                    self.assertEqual(model_entry['maxTokens'], req_tokens)
                    self.assertEqual(captured['settings']['httpIdleTimeoutMs'], expected_ms)
                    self.assertEqual(captured['settings']['retry']['provider']['timeoutMs'], expected_ms)
                    self.assertEqual(captured['env']['UDH_GATEWAY_TIMEOUT_MS'], str(expected_ms))
                    with self.assertRaises(CoreError):
                        adapter.run(
                            workspace=ws, gateway=gw_rem, profile='developer_python_stdlib',
                            prompt='hi', model='gpt-4.1-mini', allowed_tools=('read',),
                            max_output_tokens=min(gw_max_out, 16384) + 1,
                        )

        # 3. Zen segue a sintonia remota de T1 sem habilitar ferramentas.
        zen_catalog = json.dumps({'data': [{'id': 'zen-tune-free'}]}).encode('utf-8')
        zen_cfg = GatewayConfig(
            run_id='pi-zen-tune', policy_sha256=policy_v2_sha256(), audit_path=self.root / 'pi-zen-tune.jsonl',
            backend='opencode_zen_free', allowed_models=('zen-tune-free',),
            secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            call_timeout_seconds=60.0, max_output_tokens=4096,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, zen_catalog)]),
        )
        with InferenceGateway(zen_cfg) as gw_zen:
            res_zen = adapter.run(
                workspace=ws, gateway=gw_zen, profile='developer_python_stdlib',
                prompt='hi', model='zen-tune-free', allowed_tools=(), max_output_tokens=4096,
            )
            self.assertTrue(res_zen.ok)
            zen_model_entry = captured['models']['providers']['udh']['models'][0]
            self.assertEqual(zen_model_entry['contextWindow'], 128000)
            self.assertEqual(zen_model_entry['maxTokens'], 4096)
            self.assertEqual(captured['env']['UDH_GATEWAY_TIMEOUT_MS'], '70000')
            with self.assertRaises(CoreError):
                adapter.run(
                    workspace=ws, gateway=gw_zen, profile='developer_python_stdlib',
                    prompt='hi', model='zen-tune-free', allowed_tools=(), max_output_tokens=4097,
                )
            with self.assertRaises(CoreError):
                adapter.run(
                    workspace=ws, gateway=gw_zen, profile='developer_python_stdlib',
                    prompt='hi', model='zen-tune-free', allowed_tools=('read',), max_output_tokens=512,
                )

    def _openai_request(self, gateway):
        body = b'{"model":"model-x","stream":true,"messages":[{"role":"user","content":"oi"}]}'
        return (
            'POST /v1/chat/completions HTTP/1.1\r\n'
            f'Authorization: Bearer {gateway.capability_token}\r\n'
            'X-UDH-Purpose: inference\r\n'
            f'Content-Length: {len(body)}\r\n\r\n'
        ).encode() + body

    def _infer_openai(self, gateway):
        return _raw_uds(gateway.socket_path, self._openai_request(gateway))

    def _request_openai_sse(self, payload):
        audit = self.root / 'sse-events.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='sse-events', policy_sha256=policy_v2_sha256(), audit_path=audit,
            backend='openai', allowed_models=('model-x',), allow_paid_inference=True,
            secret_resolver=lambda: 'MARCADOR_DE_TESTE_123',
            upstream_connection_factory=lambda: _FakeHTTPSConnection([
                _FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'}),
            ]),
        )) as gateway:
            status, response = self._infer_openai(gateway)
        result = json.loads(audit.read_text(encoding='utf-8').splitlines()[-1])
        return status, response, result

    def test_openai_sse_forwards_complete_json_events(self):
        upstream = (
            ': comentário do provedor\r\n\r\n'
            'id: identificador-não-encaminhado\r\n'
            'data:{"choices":[\r\n'
            'data: {"index":0,"delta":{"content":"olá"}}],\r\n'
            'data: "usage":{"total_tokens":9}}\r\n\r\n'
            'data: [DONE]\r\n\r\n'
        ).encode()
        status, response, audit = self._request_openai_sse(upstream)
        self.assertEqual(status, 200)
        self.assertIn('data: {"choices":[{"index":0,"delta":{"content":"olá"}}]', response)
        self.assertIn('data: [DONE]\n\n', response)
        self.assertNotIn('identificador-não-encaminhado', response)
        self.assertNotIn('comentário do provedor', response)
        self.assertEqual(audit['verdict'], 'real_stream_complete')
        self.assertEqual(audit['stream_events'], 1)
        self.assertEqual(audit['cumulative_total_tokens'], 9)

    def test_openai_sse_inspects_independent_choices_separately(self):
        event = {'choices': [
            {'index': 1, 'delta': {'content': 'MARCADOR_DE'}},
            {'index': 0, 'delta': {'content': '_TESTE_123'}},
        ]}
        upstream = f'data: {json.dumps(event)}\n\ndata: [DONE]\n\n'.encode()
        _, response, audit = self._request_openai_sse(upstream)
        self.assertIn('MARCADOR_DE', response)
        self.assertIn('_TESTE_123', response)
        self.assertEqual(audit['verdict'], 'real_stream_complete')

    def test_openai_sse_does_not_forward_incomplete_or_uninspectable_events(self):
        complete_event = b'data: {"choices":[{"delta":{"content":"texto completo"}}]}\n\n'
        incomplete_event = b'data: {"choices":[{"delta":{"content":"texto incompleto"}}]}\n'
        too_many_choices = {'choices': [
            {'index': index, 'delta': {'content': 'texto acima do limite'}}
            for index in range(257)
        ]}
        for upstream, excluded, verdict in (
            (complete_event + incomplete_event, 'texto incompleto', 'provider_invalid_event'),
            (f'data: {json.dumps(too_many_choices)}\n\ndata: [DONE]\n\n'.encode(),
             'texto acima do limite', 'response_budget_exceeded'),
        ):
            with self.subTest(verdict=verdict):
                _, response, audit = self._request_openai_sse(upstream)
                self.assertNotIn(excluded, response)
                self.assertNotIn('[DONE]', response)
                self.assertFalse(response.endswith('0\r\n\r\n'))
                self.assertEqual(audit['verdict'], verdict)

    def test_paid_gateway_closes_stream_when_metered_usage_is_unconfirmed(self):
        for backend, cost_limit, payload in (
            ('openai', None, b'data: {"choices":[]}\n\ndata: [DONE]\n\n'),
            ('openai', None, b'data: {"choices":[],"usage":{"prompt_tokens":9}}\n\ndata: [DONE]\n\n'),
            ('openai', None, b'data: {"choices":[],"usage":{"total_tokens":9}}\n\n'),
            ('openrouter', 1.0, b'data: {"choices":[],"usage":{"total_tokens":9}}\n\ndata: [DONE]\n\n'),
            ('openrouter', 1.0, (
                b'data: {"choices":[],"usage":{"total_tokens":9,"cost":0.01}}\n\n'
                b'data: {"choices":[{"index":0,"delta":{"content":"continua"}}]}\n\n'
                b'data: [DONE]\n\n'
            )),
        ):
            with self.subTest(backend=backend, payload=payload):
                calls = []

                def upstream():
                    calls.append(None)
                    return _FakeHTTPSConnection([_FakeHTTPResponse(200, payload, {
                        'Content-Type': 'text/event-stream',
                    })])

                with InferenceGateway(GatewayConfig(
                    run_id='unconfirmed', policy_sha256=policy_v2_sha256(), audit_path=self.root / 'unconfirmed.jsonl',
                    backend=backend, allowed_models=('model-x',), allow_paid_inference=True,
                    secret_resolver=lambda: 'MARCADOR_DE_TESTE_123', max_total_tokens=1000,
                    max_cost_usd=cost_limit, upstream_connection_factory=upstream,
                )) as gateway:
                    self.assertNotIn('[DONE]', self._infer_openai(gateway)[1])
                    status, response = self._infer_openai(gateway)
                    self.assertEqual(status, 429)
                    self.assertIn('run_budget_usage_unknown', response)
                self.assertEqual(len(calls), 1)

    def test_paid_gateway_reserves_usage_across_concurrent_calls_and_restarts(self):
        entered, release = threading.Event(), threading.Event()
        payload = b'data: {"choices":[],"usage":{"total_tokens":1000}}\n\ndata: [DONE]\n\n'
        calls = []

        class HeldConnection(_FakeHTTPSConnection):
            def getresponse(self):
                entered.set()
                if not release.wait(timeout=4):
                    raise TimeoutError()
                return super().getresponse()

        def upstream():
            calls.append(None)
            return HeldConnection([_FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'})])

        def config(attempt):
            return GatewayConfig(
                run_id='retry', policy_sha256=policy_v2_sha256(), audit_path=self.root / f'attempt-{attempt}.jsonl',
                budget_path=self.root / 'retry.sqlite3', backend='openai', allowed_models=('model-x',),
                allow_paid_inference=True, secret_resolver=lambda: 'MARCADOR_DE_TESTE_123', max_total_tokens=1000,
                upstream_connection_factory=upstream,
            )

        with InferenceGateway(config(1)) as first:
            results = []
            worker = threading.Thread(target=lambda: results.append(self._infer_openai(first)))
            worker.start()
            try:
                self.assertTrue(entered.wait(timeout=3))
                with InferenceGateway(config(2)) as concurrent:
                    status, response = self._infer_openai(concurrent)
                    self.assertEqual(status, 429)
                    self.assertIn('run_budget_in_flight', response)
            finally:
                release.set()
                worker.join(timeout=5)
            self.assertEqual(len(results), 1)
            self.assertIn('[DONE]', results[0][1])

        with InferenceGateway(config(3)) as retry:
            status, response = self._infer_openai(retry)
            self.assertEqual(status, 429)
            self.assertIn('run_budget_exceeded', response)
        self.assertEqual(len(calls), 1)

    def test_paid_gateway_rechecks_opt_in_for_each_call(self):
        from udh.execution.providers import ProviderCredentialStore

        store = ProviderCredentialStore(self.root / 'provider-vault')
        store.configure_provider('openai', {'api_key': 'MARCADOR_DE_TESTE_123', 'allow_paid_usage': True})
        calls = []

        def upstream():
            calls.append(None)
            payload = b'data: {"choices":[],"usage":{"total_tokens":10}}\n\ndata: [DONE]\n\n'
            return _FakeHTTPSConnection([_FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'})])

        with InferenceGateway(GatewayConfig(
            run_id='provider-opt-in', policy_sha256=policy_v2_sha256(), audit_path=self.root / 'opt-in.jsonl',
            backend='openai', allowed_models=('model-x',), allow_paid_inference=True,
            max_total_tokens=1000, secret_resolver=store.secret_resolver('openai'),
            upstream_connection_factory=upstream,
        )) as gateway:
            self.assertIn('[DONE]', self._infer_openai(gateway)[1])
            store.configure_provider('openai', {'allow_paid_usage': False})
            status, response = self._infer_openai(gateway)
            self.assertEqual(status, 403)
            self.assertIn('provider_authorization_revoked', response)
        self.assertEqual(len(calls), 1)

    def test_paid_revocation_before_dispatch_audits_and_releases_reservation_first(self):
        from udh.execution.providers import ProviderCredentialStore

        store = ProviderCredentialStore(self.root / 'provider-revocation-vault')
        store.configure_provider('openai', {'api_key': 'MARCADOR_DE_TESTE_123', 'allow_paid_usage': True})
        closing, release = threading.Event(), threading.Event()
        cancelled = None
        audit = self.root / 'before-dispatch.jsonl'

        class ObservedConnection(_FakeHTTPSConnection):
            def close(self):
                closing.set()
                if not release.wait(timeout=5):
                    raise TimeoutError()

        def revoke_before_dispatch():
            nonlocal cancelled
            store.configure_provider('openai', {'allow_paid_usage': False})
            cancelled = ObservedConnection([])
            return cancelled

        def config(factory):
            return GatewayConfig(
                run_id='revocation-before-dispatch', policy_sha256=policy_v2_sha256(), audit_path=audit,
                budget_path=self.root / 'before-dispatch.sqlite3', backend='openai', allowed_models=('model-x',),
                allow_paid_inference=True, max_calls=1, max_total_tokens=1000,
                secret_resolver=store.secret_resolver('openai'), upstream_connection_factory=factory,
            )

        with InferenceGateway(config(revoke_before_dispatch)) as gateway:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(5)
                client.connect(str(gateway.socket_path))
                client.sendall(self._openai_request(gateway))
                try:
                    self.assertTrue(closing.wait(timeout=5))
                    self.assertFalse(select([client], [], [], 0)[0])
                finally:
                    release.set()
                with client.makefile('rb') as response:
                    self.assertIn(b'403 Forbidden', response.readline())
                    self.assertIn(b'provider_authorization_revoked', response.read())
            record = json.loads(audit.read_text(encoding='utf-8').splitlines()[-1])
            self.assertEqual((record['status'], record['verdict']), (403, 'provider_authorization_revoked'))
        self.assertEqual(cancelled.requests, [])

        store.configure_provider('openai', {'allow_paid_usage': True})
        payload = b'data: {"choices":[],"usage":{"total_tokens":10}}\n\ndata: [DONE]\n\n'
        connection = _FakeHTTPSConnection([_FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'})])
        with InferenceGateway(config(lambda: connection)) as retry:
            self.assertIn('[DONE]', self._infer_openai(retry)[1])
        self.assertEqual(len(connection.requests), 1)

    def test_paid_backends_fail_closed_payloads_secret_scan_and_cumulative_budgets(self):
        # 1. Validações de GatewayConfig para novos campos
        for bad_kw in (
            {'allow_paid_inference': 1},
            {'max_total_tokens': 0},
            {'max_total_tokens': True},
            {'max_total_tokens': 1_000_001},
            {'max_cost_usd': 0.0},
            {'max_cost_usd': -1.0},
            {'max_cost_usd': True},
            {'max_cost_usd': float('nan')},
            {'max_cost_usd': float('inf')},
            {'max_cost_usd': 25.5},
            {'upstream_connection_factory': 'not-callable'},
        ):
            with self.subTest(bad_kw=bad_kw), self.assertRaises(GatewayError):
                GatewayConfig(run_id='bad', policy_sha256='0' * 64, audit_path=self.root / 'bad.jsonl', **bad_kw)

        # 2. start() falha fechado se backend pago sem allow_paid_inference=True ou sem segredo válido
        for backend in ('openrouter', 'openai', 'anthropic', 'gemini'):
            with self.subTest(fail_closed_backend=backend):
                with self.assertRaises(GatewayError):
                    with InferenceGateway(GatewayConfig(
                        run_id=f'no-optin-{backend}', policy_sha256=policy_v2_sha256(),
                        audit_path=self.root / f'no-optin-{backend}.jsonl',
                        backend=backend, allowed_models=('m1',),
                        allow_paid_inference=False, secret_resolver=lambda: 'SK_SYNTHETIC_PAID_1234',
                    )):
                        pass
                with self.assertRaises(GatewayError):
                    with InferenceGateway(GatewayConfig(
                        run_id=f'no-secret-{backend}', policy_sha256=policy_v2_sha256(),
                        audit_path=self.root / f'no-secret-{backend}.jsonl',
                        backend=backend, allowed_models=('m1',),
                        allow_paid_inference=True, secret_resolver=None,
                    )):
                        pass
                with self.assertRaises(GatewayError):
                    with InferenceGateway(GatewayConfig(
                        run_id=f'bad-secret-{backend}', policy_sha256=policy_v2_sha256(),
                        audit_path=self.root / f'bad-secret-{backend}.jsonl',
                        backend=backend, allowed_models=('m1',),
                        allow_paid_inference=True, secret_resolver=lambda: None,
                    )):
                        pass

        # 3. build_openai_compatible_payload: allowlist estrita por provedor
        dirty_body = {
            'messages': [{'role': 'user', 'content': 'hi'}],
            'max_tokens': 8000,
            'provider': {'max_price': {'prompt': 999}},
            'route': 'fallback',
            'temperature': 0.9,
            'tools': [{'type': 'function', 'function': {'name': 'read', 'parameters': {'type': 'object'}}}],
        }
        p_openai = build_openai_compatible_payload(
            dirty_body, backend='openai', allowed_model='gpt-4.1-mini',
            max_tokens_cap=4096, allow_tools=True, allowed_tool_names=('read',),
        )
        self.assertEqual(p_openai['max_completion_tokens'], 4096)
        self.assertNotIn('max_tokens', p_openai)
        self.assertEqual(p_openai['stream_options'], {'include_usage': True})
        self.assertNotIn('provider', p_openai)
        self.assertNotIn('route', p_openai)
        self.assertNotIn('temperature', p_openai)
        self.assertEqual(len(p_openai['tools']), 1)

        p_or = build_openai_compatible_payload(
            dirty_body, backend='openrouter', allowed_model='anthropic/claude-sonnet-4', max_tokens_cap=2048,
        )
        self.assertEqual(p_or['max_tokens'], 2048)
        self.assertEqual(p_or['stream_options'], {'include_usage': True})
        self.assertNotIn('provider', p_or)

        p_gem = build_openai_compatible_payload(
            dirty_body, backend='gemini', allowed_model='gemini-2.5-flash', max_tokens_cap=2048,
        )
        self.assertEqual(p_gem['max_tokens'], 2048)
        self.assertEqual(p_gem['stream_options'], {'include_usage': True})

        p_anth = build_openai_compatible_payload(
            dirty_body, backend='anthropic', allowed_model='claude-sonnet-4-20250514', max_tokens_cap=2048,
        )
        self.assertEqual(p_anth['max_tokens'], 2048)
        self.assertNotIn('stream_options', p_anth)

        p_or_free = build_openai_compatible_payload(
            dirty_body, backend='openrouter_free', allowed_model='acme/m:free', max_tokens_cap=1024,
        )
        self.assertEqual(p_or_free['provider'], {'max_price': {'prompt': 0, 'completion': 0}})
        self.assertNotIn('stream_options', p_or_free)

        # 4. Streaming nos 4 provedores pagos + paths oficiais + bloqueio de segredo fatiado em tool_calls
        expected_paths = {
            'openrouter': '/api/v1/chat/completions',
            'openai': '/v1/chat/completions',
            'anthropic': '/v1/chat/completions',
            'gemini': '/v1beta/openai/chat/completions',
        }
        for backend, expected_path in expected_paths.items():
            with self.subTest(stream_backend=backend):
                secret = f'SK_{backend.upper()}_SYNTHETIC_987654'
                conns = []
                sse_ok = (
                    'data: {"choices":[{"index":0,"delta":{"content":"HELLO"}}]}\n\n'
                    'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15,"cost":0.01}}\n\n'
                    'data: [DONE]\n\n'
                ).encode('utf-8')

                def make_conn(payload=sse_ok, bucket=conns):
                    c = _FakeHTTPSConnection([_FakeHTTPResponse(200, payload, {'Content-Type': 'text/event-stream'})])
                    bucket.append(c)
                    return c

                aud = self.root / f'paid-{backend}.jsonl'
                cfg = GatewayConfig(
                    run_id=f'paid-{backend}', policy_sha256=policy_v2_sha256(), audit_path=aud,
                    backend=backend, allowed_models=('model-x',), allow_paid_inference=True,
                    secret_resolver=lambda s=secret: s, upstream_connection_factory=make_conn,
                )
                with InferenceGateway(cfg) as gw:
                    assert gw.socket_path is not None
                    body = json.dumps({'model': 'model-x', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
                    req = (
                        f'POST /v1/chat/completions HTTP/1.1\r\n'
                        f'Authorization: Bearer {gw.capability_token}\r\n'
                        f'X-UDH-Purpose: inference\r\n'
                        f'Content-Length: {len(body)}\r\n\r\n'
                    ).encode() + body
                    st, txt = _raw_uds(gw.socket_path, req)
                    self.assertEqual(st, 200)
                    self.assertIn('HELLO', txt)
                    self.assertEqual(conns[0].requests[0][1], expected_path)
                    self.assertEqual(conns[0].requests[0][3].get('Authorization'), 'Bearer ' + secret)
                rec = json.loads(aud.read_text(encoding='utf-8').splitlines()[-1])
                self.assertEqual(rec['verdict'], 'real_stream_complete')
                self.assertEqual(rec['cumulative_total_tokens'], 15)
                self.assertAlmostEqual(rec['cumulative_cost_usd'], 0.01 if backend == 'openrouter' else 0)
                self.assertNotIn(secret, aud.read_text(encoding='utf-8'))

        # 5. Vazamento de segredo fatiado em tool_calls.function.arguments é bloqueado
        tc_secret = 'SK_TOOLCALL_LEAK_SECRET_5555'
        sse_tc_leak = (
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c1","type":"function","function":{"name":"write","arguments":"{\\"a\\":\\"SK_TOOLCALL_"}}]}}]}\n\n'
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"LEAK_SECRET_5555\\"}"}}]}}]}\n\n'
            'data: [DONE]\n\n'
        ).encode('utf-8')
        aud_tc = self.root / 'tc-leak.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='tc-leak', policy_sha256=policy_v2_sha256(), audit_path=aud_tc,
            backend='openai', allowed_models=('gpt-4.1-mini',), allow_paid_inference=True,
            allow_tools=True, allowed_tool_names=('write',),
            secret_resolver=lambda: tc_secret,
            upstream_connection_factory=lambda: _FakeHTTPSConnection([
                _FakeHTTPResponse(200, sse_tc_leak, {'Content-Type': 'text/event-stream'}),
            ]),
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'gpt-4.1-mini', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
                'tools': [{'type': 'function', 'function': {'name': 'write'}}],
            }).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            _st, txt = _raw_uds(gw.socket_path, req)
            self.assertNotIn(tc_secret, txt)
        aud_tc_text = aud_tc.read_text(encoding='utf-8')
        self.assertIn('secret_in_response_blocked', aud_tc_text)
        self.assertNotIn(tc_secret, aud_tc_text)

        # 6. Orçamento cumulativo por tokens bloqueia chamada subsequente com 429 sem acionar upstream
        tok_calls = []

        def tok_factory():
            tok_calls.append(1)
            sse = (
                'data: {"choices":[{"index":0,"delta":{"content":"T"}}]}\n\n'
                'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":60,"completion_tokens":45,"total_tokens":105}}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')
            return _FakeHTTPSConnection([_FakeHTTPResponse(200, sse, {'Content-Type': 'text/event-stream'})])

        aud_tok = self.root / 'budget-tok.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='budget-tok', policy_sha256=policy_v2_sha256(), audit_path=aud_tok,
            backend='openai', allowed_models=('gpt-4.1-mini',), allow_paid_inference=True,
            max_calls=10, max_total_tokens=100,
            secret_resolver=lambda: 'SK_BUDGET_TOK_123456',
            upstream_connection_factory=tok_factory,
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': 'gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            st1, _ = _raw_uds(gw.socket_path, req)
            self.assertEqual(st1, 200)
            st2, txt2 = _raw_uds(gw.socket_path, req)
            self.assertEqual(st2, 429)
            self.assertIn('run_budget_exceeded', txt2)
        self.assertEqual(len(tok_calls), 1)
        tok_records = [json.loads(ln) for ln in aud_tok.read_text(encoding='utf-8').splitlines() if ln.strip()]
        self.assertEqual(tok_records[-1]['verdict'], 'run_budget_exceeded')
        self.assertEqual(tok_records[-1]['cumulative_total_tokens'], 105)

        # 7. Orçamento cumulativo por custo USD bloqueia chamada subsequente com 429 sem acionar upstream
        cost_calls = []

        def cost_factory():
            cost_calls.append(1)
            sse = (
                'data: {"choices":[{"index":0,"delta":{"content":"C"}}]}\n\n'
                'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"total_tokens":50,"cost":"0.60"}}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')
            return _FakeHTTPSConnection([_FakeHTTPResponse(200, sse, {'Content-Type': 'text/event-stream'})])

        aud_cost = self.root / 'budget-cost.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='budget-cost', policy_sha256=policy_v2_sha256(), audit_path=aud_cost,
            backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
            max_calls=10, max_cost_usd=1.0,
            secret_resolver=lambda: 'SK_BUDGET_COST_123456',
            upstream_connection_factory=cost_factory,
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            self.assertEqual(_raw_uds(gw.socket_path, req)[0], 200)
            self.assertEqual(_raw_uds(gw.socket_path, req)[0], 200)
            st3, txt3 = _raw_uds(gw.socket_path, req)
            self.assertEqual(st3, 429)
            self.assertIn('run_budget_exceeded', txt3)
        self.assertEqual(len(cost_calls), 2)
        cost_records = [json.loads(ln) for ln in aud_cost.read_text(encoding='utf-8').splitlines() if ln.strip()]
        self.assertEqual(cost_records[-1]['verdict'], 'run_budget_exceeded')
        self.assertAlmostEqual(cost_records[-1]['cumulative_cost_usd'], 1.2)

        # 8. [R2 Achado 5] Sem deriva de float: 10 chamadas de '0.10' com max_cost_usd=1.0 bloqueiam a 11ª chamada com 429
        dec_calls = []

        def dec_factory():
            dec_calls.append(1)
            sse = (
                'data: {"choices":[{"index":0,"delta":{"content":"D"}}]}\n\n'
                'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"total_tokens":10,"cost":"0.10"}}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')
            return _FakeHTTPSConnection([_FakeHTTPResponse(200, sse, {'Content-Type': 'text/event-stream'})])

        aud_dec = self.root / 'budget-decimal.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='budget-decimal', policy_sha256=policy_v2_sha256(), audit_path=aud_dec,
            backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
            max_calls=20, max_cost_usd=1.0,
            secret_resolver=lambda: 'SK_BUDGET_DEC_123456',
            upstream_connection_factory=dec_factory,
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            for i in range(10):
                st_i, _ = _raw_uds(gw.socket_path, req)
                self.assertEqual(st_i, 200, f'chamada {i + 1}')
            st_11, txt_11 = _raw_uds(gw.socket_path, req)
            self.assertEqual(st_11, 429)
            self.assertIn('run_budget_exceeded', txt_11)
        self.assertEqual(len(dec_calls), 10)
        dec_records = [json.loads(ln) for ln in aud_dec.read_text(encoding='utf-8').splitlines() if ln.strip()]
        self.assertEqual(dec_records[-1]['verdict'], 'run_budget_exceeded')
        self.assertEqual(dec_records[-1]['cumulative_cost_usd'], 1.0)

        # 9. [R2 Achado 6] Dois tool_calls intercalados (index 0 e index 1) fatiando segredo em arguments do index 0 -> bloqueado
        interleaved_secret = 'SK_INTERLEAVED_TC_SECRET_4242'
        sse_interleaved = (
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c0","type":"function","function":{"name":"write","arguments":"{\\"v\\":\\"SK_INTERLEAVED_"}}]}}]}\n\n'
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":1,"id":"c1","type":"function","function":{"name":"read","arguments":"{\\"path\\":\\"benign.py\\"}"}}]}}]}\n\n'
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"TC_SECRET_4242\\"}"}}]}}]}\n\n'
            'data: [DONE]\n\n'
        ).encode('utf-8')
        aud_inter = self.root / 'tc-interleaved-leak.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='tc-interleaved-leak', policy_sha256=policy_v2_sha256(), audit_path=aud_inter,
            backend='openai', allowed_models=('gpt-4.1-mini',), allow_paid_inference=True,
            allow_tools=True, allowed_tool_names=('read', 'write'),
            secret_resolver=lambda: interleaved_secret,
            upstream_connection_factory=lambda: _FakeHTTPSConnection([
                _FakeHTTPResponse(200, sse_interleaved, {'Content-Type': 'text/event-stream'}),
            ]),
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'gpt-4.1-mini', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
                'tools': [
                    {'type': 'function', 'function': {'name': 'read'}},
                    {'type': 'function', 'function': {'name': 'write'}},
                ],
            }).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            _st, txt = _raw_uds(gw.socket_path, req)
            self.assertNotIn(interleaved_secret, txt)
        aud_inter_text = aud_inter.read_text(encoding='utf-8')
        self.assertIn('secret_in_response_blocked', aud_inter_text)
        self.assertNotIn(interleaved_secret, aud_inter_text)

    def test_gateway_audit_records_retry_after_and_finish_reason_safely(self):
        secret = 'SK_AUDIT_META_SYNTH_99999'
        # 1. OpenRouter HTTP 429 com Retry-After numérico válido -> gravado sem corpo bruto
        aud_429 = self.root / 'meta-429.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='meta-429', policy_sha256=policy_v2_sha256(), audit_path=aud_429,
            backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
            secret_resolver=lambda: secret,
            upstream_connection_factory=lambda: _FakeHTTPSConnection([
                _FakeHTTPResponse(429, b'{"error":"private upstream body"}', {'Retry-After': '120'}),
            ]),
        )) as gw:
            assert gw.socket_path is not None
            body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            st, txt = _raw_uds(gw.socket_path, req)
            self.assertEqual(st, 502)
            self.assertNotIn('private upstream body', txt)
        rec_429 = json.loads(aud_429.read_text(encoding='utf-8').strip())
        self.assertEqual(rec_429['verdict'], 'provider_http_429')
        self.assertEqual(rec_429['retry_after_seconds'], 120)
        self.assertNotIn('private upstream body', json.dumps(rec_429))

        # 2. Retry-After inválido, fora da faixa ou gigante (>4300 dígitos) é descartado sem sobrescrever provider_http_429
        for idx, bad_val in enumerate(('-5', '86401', '9' * 5000, '٢', 'Wed, 21 Oct 2026 07:28:00 GMT')):
            aud_bad = self.root / f'meta-429-bad-{idx}.jsonl'
            with InferenceGateway(GatewayConfig(
                run_id=f'meta-429-bad-{idx}', policy_sha256=policy_v2_sha256(), audit_path=aud_bad,
                backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
                secret_resolver=lambda: secret,
                upstream_connection_factory=lambda bv=bad_val: _FakeHTTPSConnection([
                    _FakeHTTPResponse(429, b'{}', {'Retry-After': bv}),
                ]),
            )) as gw:
                body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
                req = (
                    f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                    f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n'
                ).encode() + body
                _raw_uds(gw.socket_path, req)
            rec_bad = json.loads(aud_bad.read_text(encoding='utf-8').strip())
            self.assertEqual(rec_bad['verdict'], 'provider_http_429', bad_val[:20])
            self.assertNotIn('retry_after_seconds', rec_bad, bad_val[:20])

        # 2b. Limites exatos 0 e 86400 são aceitos
        for ok_val in ('0', '86400'):
            aud_ok = self.root / f'meta-429-ok-{ok_val}.jsonl'
            with InferenceGateway(GatewayConfig(
                run_id=f'meta-429-ok-{ok_val}', policy_sha256=policy_v2_sha256(), audit_path=aud_ok,
                backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
                secret_resolver=lambda: secret,
                upstream_connection_factory=lambda ov=ok_val: _FakeHTTPSConnection([
                    _FakeHTTPResponse(429, b'{}', {'Retry-After': ov}),
                ]),
            )) as gw:
                body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
                req = (
                    f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                    f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n'
                ).encode() + body
                _raw_uds(gw.socket_path, req)
            rec_ok = json.loads(aud_ok.read_text(encoding='utf-8').strip())
            self.assertEqual(rec_ok['retry_after_seconds'], int(ok_val))

        # 3. Stream SSE com finish_reason='length' mantém verdict='real_stream_complete' e registra finish_reason
        aud_len = self.root / 'meta-length.jsonl'
        sse_len = (
            'data: {"choices":[{"index":0,"delta":{"content":"{\\"gaps\\":"},"finish_reason":"length"}]}\n\n'
            'data: [DONE]\n\n'
        ).encode('utf-8')
        with InferenceGateway(GatewayConfig(
            run_id='meta-length', policy_sha256=policy_v2_sha256(), audit_path=aud_len,
            backend='openrouter', allowed_models=('openai/gpt-4.1-mini',), allow_paid_inference=True,
            secret_resolver=lambda: secret,
            upstream_connection_factory=lambda: _FakeHTTPSConnection([
                _FakeHTTPResponse(200, sse_len, {'Content-Type': 'text/event-stream'}),
            ]),
        )) as gw:
            body = json.dumps({'model': 'openai/gpt-4.1-mini', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            st_len, _ = _raw_uds(gw.socket_path, req)
            self.assertEqual(st_len, 200)
        rec_len = json.loads(aud_len.read_text(encoding='utf-8').strip())
        self.assertEqual(rec_len['verdict'], 'real_stream_complete')
        self.assertEqual(rec_len['finish_reason'], 'length')

        # 4. OpenCode Zen HTTP 429 também captura retry_after_seconds sanitizado
        zen_cat = json.dumps({'data': [{'id': 'demo-free', 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode('utf-8')
        zen_conns = iter([
            _FakeHTTPSConnection([_FakeHTTPResponse(200, zen_cat)]),
            _FakeHTTPSConnection([_FakeHTTPResponse(429, b'{"error":"zen limit"}', {'Retry-After': '3600'})]),
        ])
        aud_zen = self.root / 'meta-zen-429.jsonl'
        with InferenceGateway(GatewayConfig(
            run_id='meta-zen-429', policy_sha256=policy_v2_sha256(), audit_path=aud_zen,
            backend='opencode_zen_free', allowed_models=('demo-free',),
            secret_resolver=lambda: 'public',
            opencode_zen_connection_factory=lambda: next(zen_conns),
        )) as gw:
            body = json.dumps({'model': 'demo-free', 'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\nAuthorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\nContent-Length: {len(body)}\r\n\r\n'
            ).encode() + body
            st_z, txt_z = _raw_uds(gw.socket_path, req)
            self.assertEqual(st_z, 502)
            self.assertNotIn('zen limit', txt_z)
        rec_zen = json.loads(aud_zen.read_text(encoding='utf-8').strip())
        self.assertEqual(rec_zen['verdict'], 'provider_http_429')
        self.assertEqual(rec_zen['retry_after_seconds'], 3600)


if __name__ == '__main__':
    unittest.main()
