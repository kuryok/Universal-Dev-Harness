"""Testes complementares do RuntimeManager, Gateway stdlib endurecido e PiAdapter."""
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
import time
import unittest

from udh.adapters.pi import PiAdapter, parse_pi_jsonl
from udh.gateway import (
    DEFAULT_STUB_MODEL,
    GatewayConfig,
    GatewayError,
    InferenceGateway,
    OPENCODE_ZEN_PUBLIC_TOKEN,
    SecretWindowScanner,
    build_openrouter_payload,
    list_opencode_zen_free_models,
    list_openrouter_free_models,
    verify_opencode_zen_free_model,
    verify_openrouter_free_model,
)
from udh.policy import policy_v2_sha256
from udh.runtime import BindMount, RuntimeIsolationError, RuntimeManager, _validate_mounts
from udh.trust_store import TrustStore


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
        self.assertLessEqual(rebuilt['max_tokens'], 1024)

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
            b'data: {"choices":[{"delta":{"content":"part1 SK_OR_SYNTH"}}]}\n'
            b'data: {"choices":[{"delta":{"content":"ETIC_SECRET_9999"}}]}\n'
            b'data: [DONE]\n'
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

        # 5. list_openrouter_free_models, max_completion_tokens <= 2048, normalização de texto e bloqueio de tool_calls upstream
        mixed_catalog = json.dumps({
            'data': [
                {'id': 'acme/free-ok:free', 'pricing': {'prompt': '0', 'completion': '0', 'request': '0'}},
                {'id': 'acme/dup:free', 'pricing': {'prompt': '0', 'completion': '0'}},
                {'id': 'acme/dup:free', 'pricing': {'prompt': '0.01', 'completion': '0'}},
                {'id': 'acme/paid-model', 'pricing': {'prompt': '0', 'completion': '0'}},
            ]
        }).encode('utf-8')
        self.assertEqual(
            list_openrouter_free_models(
                connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, mixed_catalog)]),
            ),
            ['acme/free-ok:free'],
        )
        # 3xx, timeout inválido, catálogo > 8 MiB e timeout wall-clock falham fechado
        with self.assertRaises(GatewayError):
            list_openrouter_free_models(
                connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(302, b'')]),
            )
        for bad_to in (0, -1, True, float('nan')):
            with self.subTest(bad_timeout=bad_to), self.assertRaises(GatewayError):
                list_openrouter_free_models(timeout_seconds=bad_to)
        with self.assertRaises(GatewayError):
            list_openrouter_free_models(
                connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, b'x' * (8388608 + 5))]),
            )

        class _HangingOrConn:
            def __init__(self):
                self.sock = None
                self.aborted = threading.Event()

            def request(self, *args, **kwargs):
                pass

            def getresponse(self):
                self.aborted.wait(timeout=3.0)
                raise OSError('aborted by wall-clock timer')

            def close(self):
                self.aborted.set()

        hang_or = _HangingOrConn()
        t_or = time.monotonic()
        with self.assertRaises(GatewayError):
            list_openrouter_free_models(connection_factory=lambda: hang_or, timeout_seconds=0.15)
        self.assertTrue(hang_or.aborted.is_set())
        self.assertLess(time.monotonic() - t_or, 2.0)

        rebuilt_disc = build_openrouter_payload(
            {
                'model': 'acme/free-ok:free',
                'stream': True,
                'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'olá '}, {'type': 'text', 'text': 'mundo'}]}],
                'max_completion_tokens': 2048,
            },
            allowed_model='acme/free-ok:free',
            max_tokens_cap=2048,
            allow_tools=False,
        )
        self.assertEqual(rebuilt_disc['max_tokens'], 2048)
        self.assertEqual(rebuilt_disc['messages'], [{'role': 'user', 'content': 'olá mundo'}])

        # max_completion_tokens: null faz fallback para max_tokens (não colapsa para 256)
        rebuilt_null = build_openrouter_payload(
            {
                'model': 'acme/free-ok:free',
                'stream': True,
                'messages': [{'role': 'user', 'content': 'oi'}],
                'max_completion_tokens': None,
                'max_tokens': 2048,
            },
            allowed_model='acme/free-ok:free',
            max_tokens_cap=2048,
            allow_tools=False,
        )
        self.assertEqual(rebuilt_null['max_tokens'], 2048)

        # Caps inválidos e mensagens inseguras em allow_tools=False são recusados fail-closed
        for bad_cap in (True, 0, -5, 2049):
            with self.subTest(bad_cap=bad_cap), self.assertRaises(GatewayError):
                build_openrouter_payload(
                    {'messages': [{'role': 'user', 'content': 'oi'}]},
                    allowed_model='acme/free-ok:free',
                    max_tokens_cap=bad_cap,
                    allow_tools=False,
                )
        for bad_msgs in (
            [{'role': 'tool', 'content': 'x'}],
            [{'role': 'assistant', 'content': 'x', 'tool_calls': [{'id': '1'}]}],
            [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'https://evil'}}]}],
        ):
            with self.subTest(bad_msgs=bad_msgs), self.assertRaises(GatewayError):
                build_openrouter_payload(
                    {'messages': bad_msgs},
                    allowed_model='acme/free-ok:free',
                    allow_tools=False,
                )

        with self.assertRaises(GatewayError):
            InferenceGateway(GatewayConfig(
                run_id='or-bad-cap', policy_sha256=policy_v2_sha256(),
                audit_path=self.root / 'or-cap.jsonl', backend='openrouter_free',
                allowed_models=('acme/free-ok:free',), openrouter_max_tokens_cap=4096,
                secret_resolver=lambda: secret,
            ))

        # Mensagem insegura em _serve_openrouter_free -> HTTP 400 + auditoria messages_denied
        audit_bad_msg = self.root / 'or-bad-msg.jsonl'
        cfg_bad_msg = GatewayConfig(
            run_id='test-or-bad-msg', policy_sha256=policy_v2_sha256(), audit_path=audit_bad_msg,
            backend='openrouter_free', allowed_models=('acme/free-ok:free',), allow_tools=False,
            secret_resolver=lambda: secret,
            openrouter_connection_factory=lambda: _FakeHTTPSConnection([_FakeHTTPResponse(200, free_catalog)]),
        )
        with InferenceGateway(cfg_bad_msg) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'acme/free-ok:free', 'stream': True,
                'messages': [{'role': 'tool', 'content': 'smuggled'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            s_bad, txt_bad = _raw_uds(gw.socket_path, req)
            self.assertEqual(s_bad, 400)
            self.assertIn('messages_denied', txt_bad)
        self.assertIn('messages_denied', audit_bad_msg.read_text(encoding='utf-8'))

        # Bloqueio de tool_calls/function_call upstream (inclusive sem espaço após data:) e não vazamento ao cliente
        for label, sse_payload, expected_verdict, forbidden_marker in (
            (
                'delta_tool_calls',
                b'data: {"choices":[{"delta":{"tool_calls":[{"id":"1","function":{"name":"bash"}}]}}]}\ndata: [DONE]\n',
                'tools_in_response_blocked',
                'bash',
            ),
            (
                'finish_function_call_nospace',
                b'data:{"choices":[{"delta":{"content":""},"finish_reason":"function_call"}]}\ndata:[DONE]\n',
                'tools_in_response_blocked',
                '[DONE]',
            ),
            (
                'nospace_nonzero_cost',
                b'data:{"choices":[],"usage":{"cost":0.01}}\ndata:[DONE]\n',
                'nonzero_cost_blocked',
                '[DONE]',
            ),
            (
                'interleaved_reasoning_secret',
                (
                    b'data: {"choices":[{"delta":{"content":"SK_OR_SYNTH"}}]}\n'
                    b'data: {"choices":[{"delta":{"reasoning":"unrelated thinking token"}}]}\n'
                    b'data: {"choices":[{"delta":{"content":"ETIC_SECRET_9999"}}]}\n'
                    b'data: [DONE]\n'
                ),
                'secret_in_response_blocked',
                secret,
            ),
            (
                'reasoning_details_split_secret',
                (
                    b'data: {"choices":[{"delta":{"reasoning_details":[{"type":"reasoning.text","text":"SK_OR_SYNTH","format":"unknown","index":0}]}}]}\n'
                    b'data: {"choices":[{"delta":{"reasoning_details":[{"type":"reasoning.text","text":"ETIC_SECRET_9999","format":"unknown","index":0}]}}]}\n'
                    b'data: [DONE]\n'
                ),
                'secret_in_response_blocked',
                secret,
            ),
        ):
            with self.subTest(case=label):
                case_resps = [
                    _FakeHTTPResponse(200, free_catalog),
                    _FakeHTTPResponse(200, sse_payload, {'Content-Type': 'text/event-stream; charset=utf-8'}),
                ]
                audit_case = self.root / f'or-{label}.jsonl'
                cfg_case = GatewayConfig(
                    run_id=f'test-or-{label}', policy_sha256=policy_v2_sha256(), audit_path=audit_case,
                    backend='openrouter_free', allowed_models=('acme/free-ok:free',),
                    allow_tools=False, openrouter_max_tokens_cap=2048, secret_resolver=lambda: secret,
                    openrouter_connection_factory=lambda r=case_resps: _FakeHTTPSConnection([r.pop(0)]),
                )
                with InferenceGateway(cfg_case) as gw:
                    assert gw.socket_path is not None
                    body = json.dumps({
                        'model': 'acme/free-ok:free', 'stream': True, 'max_completion_tokens': 2048,
                        'messages': [{'role': 'user', 'content': 'hi'}],
                    }).encode('utf-8')
                    req = (
                        f'POST /v1/chat/completions HTTP/1.1\r\n'
                        f'Authorization: Bearer {gw.capability_token}\r\n'
                        f'X-UDH-Purpose: inference\r\n'
                        f'Content-Length: {len(body)}\r\n\r\n'
                    ).encode('utf-8') + body
                    _st, txt = _raw_uds(gw.socket_path, req)
                    self.assertNotIn(forbidden_marker, txt)
                    self.assertNotIn('[DONE]', txt)
                self.assertIn(expected_verdict, audit_case.read_text(encoding='utf-8'))

        # Fluxo válido com function_call=null, tool_calls=[], reasoning omitido, múltiplos chunks coalescidos e usage(cost=0) com choices=[]
        valid_sse = (
            b': OPENROUTER PROCESSING\n'
            b'data: {"choices":[{"index":0,"delta":{"role":"assistant","reasoning":"INTERNAL_OR_REASONING_OMIT","reasoning_details":[{"type":"reasoning.text","text":"INTERNAL_DET_OMIT"}]}}]}\n'
            b'data: {"choices":[{"index":0,"delta":{"content":"{\\"gaps\\":","function_call":null,"tool_calls":[]}}]}\n'
            b'data: {"choices":[{"index":0,"delta":{"content":"[]}"},"finish_reason":"stop"}]}\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7,"cost":0}}\n'
            b'data: [DONE]\n'
        )
        ok_resps = [
            _FakeHTTPResponse(200, free_catalog),
            _FakeHTTPResponse(200, valid_sse, {'Content-Type': 'text/event-stream; charset=utf-8'}),
        ]
        audit_ok = self.root / 'or-valid-empty-choices.jsonl'
        cfg_ok = GatewayConfig(
            run_id='test-or-valid', policy_sha256=policy_v2_sha256(), audit_path=audit_ok,
            backend='openrouter_free', allowed_models=('acme/free-ok:free',),
            allow_tools=False, openrouter_max_tokens_cap=2048, secret_resolver=lambda: secret,
            openrouter_connection_factory=lambda: _FakeHTTPSConnection([ok_resps.pop(0)]),
        )
        with InferenceGateway(cfg_ok) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'acme/free-ok:free', 'stream': True,
                'messages': [{'role': 'user', 'content': 'hi'}],
            }).encode('utf-8')
            req = (
                f'POST /v1/chat/completions HTTP/1.1\r\n'
                f'Authorization: Bearer {gw.capability_token}\r\n'
                f'X-UDH-Purpose: inference\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'
            ).encode('utf-8') + body
            st_ok, txt_ok = _raw_uds(gw.socket_path, req)
            self.assertEqual(st_ok, 200)
            self.assertIn('[DONE]', txt_ok)
            self.assertIn('{\\"gaps\\":[]}', txt_ok)
            self.assertNotIn('INTERNAL_OR_REASONING_OMIT', txt_ok)
            self.assertNotIn('INTERNAL_DET_OMIT', txt_ok)
            # Coalescido em apenas 2 eventos JSON (conteúdo + stop) + [DONE]
            self.assertEqual(txt_ok.count('data: {'), 2)
        self.assertIn('real_stream_complete', audit_ok.read_text(encoding='utf-8'))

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
        audit_ok = self.root / 'zen-ok.jsonl'
        cfg_ok = GatewayConfig(
            run_id='zen-ok', policy_sha256=policy_v2_sha256(), audit_path=audit_ok,
            backend='opencode_zen_free', allowed_models=('deepseek-v4.1-flash-free',),
            secret_resolver=lambda: OPENCODE_ZEN_PUBLIC_TOKEN,
            opencode_zen_connection_factory=lambda: _FakeHTTPSConnection([ok_responses.pop(0)]),
        )
        with InferenceGateway(cfg_ok) as gw:
            assert gw.socket_path is not None
            body = json.dumps({
                'model': 'deepseek-v4.1-flash-free', 'stream': True,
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
            with patch('udh.gateway.os.getuid', return_value=os.getuid() + 1):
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
                f'data: {{"choices":[{{"delta":{{"content":"ok"}}}}],"usage":{{"cost":{bad_cost_json}}}}}\n'
                f'data: [DONE]\n'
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


if __name__ == '__main__':
    unittest.main()
