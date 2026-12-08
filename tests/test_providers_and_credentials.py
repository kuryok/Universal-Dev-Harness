"""Testes 100% offline do cofre de provedores/credenciais B1.5/§21.2 e rotas HTTP (Change 9 T3, C9-03)."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests.test_guided_ui import _http_req
from tests.test_web_api_hardening import _healthy_fake_probes
from udh.core.domain import CoreError
from udh.core.policy import policy_v2_sha256
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.execution.doctor import run_doctor
from udh.execution.gateway import GatewayConfig, GatewayError, InferenceGateway, OPENCODE_ZEN_PUBLIC_TOKEN
from udh.execution.providers import (
    MAX_PROVIDER_RESPONSE_BYTES,
    MAX_VAULT_BYTES,
    PROVIDER_VAULT_FILENAME,
    ProviderCredentialStore,
    ProviderNotFoundError,
    ProviderVaultError,
    default_credentials_dir,
)
from udh.web.server import GuidedWebServer


class _FakeModelResponse:
    def __init__(self, status: int, body: bytes | list[bytes], headers: dict[str, str] | None = None):
        self.status = status
        self._chunks = [body] if isinstance(body, (bytes, bytearray)) else list(body)
        self._idx = 0
        self._stream = BytesIO(b''.join(self._chunks))
        self._headers = headers or {}

    def read1(self, _limit: int = -1) -> bytes:
        if self._idx >= len(self._chunks):
            return b''
        chunk = self._chunks[self._idx]
        self._idx += 1
        return chunk

    def read(self, _limit: int = -1) -> bytes:
        return self.read1(_limit)

    def readline(self, limit: int = -1) -> bytes:
        return self._stream.readline(limit)

    def getheader(self, name: str, default: str = '') -> str:
        return self._headers.get(name, default)


class _FakeCatalogConn:
    def __init__(
        self,
        status: int = 200,
        body: bytes | list[bytes] = b'{}',
        *,
        headers: dict[str, str] | None = None,
        exc: Exception | None = None,
    ):
        self._status = status
        self._body = body
        self._headers = headers or {}
        self._exc = exc
        self.requests: list[tuple[str, str, dict]] = []
        self.closed = False
        self.sock = None

    def request(self, method: str, path: str, headers: dict | None = None, body=None):
        self.requests.append((method, path, dict(headers or {})))
        if self._exc is not None:
            raise self._exc

    def getresponse(self):
        return _FakeModelResponse(self._status, self._body, headers=self._headers)

    def close(self):
        self.closed = True


def _uds_post_chat(sock_path: Path, capability_token: str, model: str) -> tuple[int, str]:
    body = json.dumps({'model': model, 'stream': True, 'messages': [{'role': 'user', 'content': 'oi'}]}).encode('utf-8')
    req = (
        f'POST /v1/chat/completions HTTP/1.1\r\n'
        f'Authorization: Bearer {capability_token}\r\n'
        f'X-UDH-Purpose: inference\r\n'
        f'Content-Length: {len(body)}\r\n\r\n'
    ).encode('utf-8') + body
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
        cli.settimeout(4.0)
        cli.connect(str(sock_path))
        cli.sendall(req)
        buf = bytearray()
        while True:
            piece = cli.recv(8192)
            if not piece:
                break
            buf.extend(piece)
    text = buf.decode('utf-8', errors='replace')
    parts = text.split('\r\n', 1)[0].split(' ')
    return (int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0), text


class ProviderVaultUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c9-t3-vault-')
        self.root = Path(self.tmp.name)

    def tearDown(self):
        # Restaurar permissoes para permitir cleanup caso algum teste reduza para 0o000
        for cur, dirs, files in os.walk(self.root):
            cur_p = Path(cur)
            if not cur_p.is_symlink():
                try:
                    os.chmod(cur_p, 0o700)
                except OSError:
                    pass
            for name in files:
                fp = cur_p / name
                if not fp.is_symlink():
                    try:
                        os.chmod(fp, 0o600)
                    except OSError:
                        pass
        self.tmp.cleanup()

    def test_default_credentials_dir_and_lazy_no_disk_writes(self):
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': '  /tmp/custom-xdg  '}):
            self.assertEqual(default_credentials_dir(), Path('/tmp/custom-xdg/udh/credentials'))
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': '   '}):
            self.assertEqual(default_credentials_dir(), Path.home() / '.config' / 'udh' / 'credentials')

        vault_dir = self.root / 'never_created' / 'creds'
        store = ProviderCredentialStore(vault_dir)
        self.assertFalse(store.has_vault_on_disk())
        self.assertEqual(len(store.list_providers()), 3)
        self.assertEqual(store.get_provider('openrouter_free')['availability'], 'NOT_CONFIGURED')
        self.assertIsNone(store.secret_resolver('openrouter_free')())
        self.assertEqual(store.delete_provider('openrouter_free')['deleted'], False)
        self.assertEqual(store.test_provider('openrouter_free')['reason_code'], 'PROVIDER_NOT_CONFIGURED')
        self.assertFalse(vault_dir.exists())

    def test_forbidden_paths_symlinks_permissions_and_corrupt_vault_fail_closed(self):
        for bad_arg in ('', '   ', 123):
            with self.assertRaises(CoreError):
                ProviderCredentialStore(bad_arg)  # type: ignore[arg-type]

        ws = self.root / 'workspace'
        ws.mkdir()
        for bad_loc in (ws, ws / 'sub', self.root / 'repo' / '.git' / 'creds'):
            with self.assertRaises(ProviderVaultError) as ctx:
                ProviderCredentialStore(bad_loc, forbidden_roots=(ws,))
            self.assertEqual(ctx.exception.reason_code, 'PROVIDER_VAULT_PATH_FORBIDDEN')
            self.assertEqual(ctx.exception.status_code, 403)

    def test_symlink_parent_blocked_and_posix_permissions_enforced(self):
        ws = self.root / 'workspace'
        ws.mkdir()
        sym_parent = self.root / 'sym_parent'
        os.symlink(ws, sym_parent)
        with self.assertRaises(ProviderVaultError) as ctx_p:
            ProviderCredentialStore(sym_parent / 'creds', forbidden_roots=(ws,))
        self.assertEqual(ctx_p.exception.reason_code, 'PROVIDER_VAULT_PATH_FORBIDDEN')

        # Symlink em diretorio pai fora de forbidden_roots -> PROVIDER_VAULT_SYMLINK_FORBIDDEN
        real_parent = self.root / 'real_parent'
        real_parent.mkdir()
        sym_anc = self.root / 'sym_anc'
        os.symlink(real_parent, sym_anc)
        store_anc = ProviderCredentialStore(sym_anc / 'creds')
        with self.assertRaises(ProviderVaultError) as ctx_anc:
            store_anc.configure_provider('local_discovery', {'port': 11434})
        self.assertEqual(ctx_anc.exception.reason_code, 'PROVIDER_VAULT_SYMLINK_FORBIDDEN')
        self.assertEqual(ctx_anc.exception.status_code, 403)

        # Symlink direto como root_dir
        sym_root = self.root / 'sym_root'
        os.symlink(real_parent, sym_root)
        store_sr = ProviderCredentialStore(sym_root)
        self.assertTrue(store_sr.has_vault_on_disk())
        with self.assertRaises(ProviderVaultError) as ctx_sr:
            store_sr.list_providers()
        self.assertEqual(ctx_sr.exception.reason_code, 'PROVIDER_VAULT_SYMLINK_FORBIDDEN')

        # Escrita atomica cria 0700 / 0600 estritos e rejeita 0755 / 0644 / 0000 / symlink file / corrupcao
        ok_dir = self.root / 'vault'
        store = ProviderCredentialStore(ok_dir)
        store.configure_provider('openrouter_free', {'api_key': 'SK_SYNTHETIC_SECRET_1234'})
        self.assertEqual(stat.S_IMODE(os.stat(ok_dir).st_mode), 0o700)
        vfile = ok_dir / PROVIDER_VAULT_FILENAME
        self.assertEqual(stat.S_IMODE(os.stat(vfile).st_mode), 0o600)

        os.chmod(vfile, 0o644)
        with self.assertRaises(ProviderVaultError) as ctx_perm:
            store.list_providers()
        self.assertEqual(ctx_perm.exception.reason_code, 'PROVIDER_VAULT_INSECURE_PERMISSIONS')
        self.assertEqual(ctx_perm.exception.status_code, 403)
        os.chmod(vfile, 0o600)

        # EACCES no arquivo quando uid==euid? (Testamos via chmod 0o000 quando nao root, senao patch open)
        if os.geteuid() != 0:
            os.chmod(ok_dir, 0o000)
            with self.assertRaises(ProviderVaultError) as ctx_eacces:
                store.list_providers()
            self.assertEqual(ctx_eacces.exception.reason_code, 'PROVIDER_VAULT_INSECURE_PERMISSIONS')
            os.chmod(ok_dir, 0o700)

        # Permissao insegura no diretorio
        os.chmod(ok_dir, 0o755)
        with self.assertRaises(ProviderVaultError) as ctx_dperm:
            store.list_providers()
        self.assertEqual(ctx_dperm.exception.reason_code, 'PROVIDER_VAULT_INSECURE_PERMISSIONS')
        os.chmod(ok_dir, 0o700)

        # Corrupcao: chaves duplicadas / > 64 KiB
        vfile.write_text('{"schema_version":1,"schema_version":1,"providers":{}}', encoding='utf-8')
        with self.assertRaises(ProviderVaultError) as ctx_dup:
            store.list_providers()
        self.assertEqual(ctx_dup.exception.reason_code, 'PROVIDER_VAULT_CORRUPT')
        self.assertEqual(ctx_dup.exception.status_code, 409)

        vfile.write_bytes(b' ' * (MAX_VAULT_BYTES + 10))
        with self.assertRaises(ProviderVaultError) as ctx_big:
            store.list_providers()
        self.assertEqual(ctx_big.exception.reason_code, 'PROVIDER_VAULT_TOO_LARGE')
        self.assertEqual(ctx_big.exception.status_code, 409)

        # Symlink no arquivo providers.v1.json
        vfile.unlink()
        decoy = self.root / 'decoy.json'
        decoy.write_text('{"schema_version":1,"providers":{}}', encoding='utf-8')
        os.chmod(decoy, 0o600)
        os.symlink(decoy, vfile)
        with self.assertRaises(ProviderVaultError) as ctx_sfile:
            store.list_providers()
        self.assertEqual(ctx_sfile.exception.reason_code, 'PROVIDER_VAULT_SYMLINK_FORBIDDEN')

    def test_provider_validation_partial_updates_delete_and_def04_redaction(self):
        store = ProviderCredentialStore(self.root / 'vault')
        secret = 'SK_SYNTH_OPENROUTER_987654321'
        zen_secret = 'SK_SYNTH_OPENCODEZEN_123456789'

        with self.assertRaises(ProviderNotFoundError):
            store.configure_provider('openai', {'api_key': secret})

        # local_discovery
        with self.assertRaises(CoreError):
            store.configure_provider('local_discovery', {'api_key': secret})
        with self.assertRaises(CoreError):
            store.configure_provider('local_discovery', {'port': True})
        with self.assertRaises(CoreError):
            store.configure_provider('local_discovery', {'port': 70000})
        ld = store.configure_provider('local_discovery', {'port': 11435, 'default_model': 'qwen2.5-coder:7b'})
        self.assertEqual((ld['port'], ld['auth_mode'], ld['has_secret'], ld['availability']), (11435, 'none', False, 'UNVERIFIED'))

        # openrouter_free
        with self.assertRaises(CoreError):
            store.configure_provider('openrouter_free', {'default_model': 'x:free'})
        with self.assertRaises(CoreError):
            store.configure_provider('openrouter_free', {'api_key': secret, 'default_model': 'gpt-4o'})
        or_cfg = store.configure_provider(
            'openrouter_free', {'api_key': secret, 'default_model': 'qwen/qwen3-coder:free'},
        )
        self.assertTrue(or_cfg['has_secret'])
        self.assertEqual(or_cfg['auth_mode'], 'api_key')
        self.assertNotIn(secret, json.dumps(or_cfg))

        # Atualizacao parcial preserva segredo e reseta availability para UNVERIFIED
        or_upd = store.configure_provider('openrouter_free', {'enabled': True, 'default_model': None})
        self.assertTrue(or_upd['has_secret'])
        self.assertIsNone(or_upd['default_model'])
        self.assertEqual(store.secret_resolver('openrouter_free')(), secret)

        # opencode_zen_free: public vs api_key mutuamente exclusivos
        with self.assertRaises(CoreError):
            store.configure_provider('opencode_zen_free', {'api_key': zen_secret, 'use_public_token': True})
        with self.assertRaises(CoreError):
            store.configure_provider('opencode_zen_free', {'use_public_token': False})
        zen_pub = store.configure_provider(
            'opencode_zen_free', {'use_public_token': True, 'default_model': 'big-pickle-free'},
        )
        self.assertEqual((zen_pub['auth_mode'], zen_pub['has_secret']), ('public', False))
        self.assertEqual(store.secret_resolver('opencode_zen_free')(), OPENCODE_ZEN_PUBLIC_TOKEN)

        zen_priv = store.configure_provider('opencode_zen_free', {'api_key': zen_secret})
        self.assertEqual((zen_priv['auth_mode'], zen_priv['has_secret']), ('api_key', True))
        self.assertEqual(store.secret_resolver('opencode_zen_free')(), zen_secret)

        # Troca para public remove segredo anterior
        zen_back_pub = store.configure_provider('opencode_zen_free', {'use_public_token': True})
        self.assertEqual((zen_back_pub['auth_mode'], zen_back_pub['has_secret']), ('public', False))
        self.assertEqual(store.secret_resolver('opencode_zen_free')(), OPENCODE_ZEN_PUBLIC_TOKEN)

        listed_dump = json.dumps(store.list_providers())
        self.assertNotIn(secret, listed_dump)
        self.assertNotIn(zen_secret, listed_dump)

        deleted = store.delete_provider('openrouter_free')
        self.assertTrue(deleted['deleted'])
        self.assertFalse(deleted['provider']['configured'])
        self.assertIsNone(store.secret_resolver('openrouter_free')())
        self.assertFalse(store.delete_provider('openrouter_free')['deleted'])

    def test_provider_offline_test_scenarios_secret_echo_timeout_and_lost_update(self):
        store = ProviderCredentialStore(self.root / 'vault')
        secret = 'SK_SYNTH_TEST_SECRET_ABC123'
        store.configure_provider('openrouter_free', {'api_key': secret, 'default_model': 'qwen/free-a:free'})
        store.configure_provider('opencode_zen_free', {'use_public_token': True, 'default_model': 'zen-a-free'})
        store.configure_provider('local_discovery', {'port': 11434, 'default_model': 'llama3'})

        # 1. Sucesso OpenRouter (filtra modelos pagos automaticamente)
        or_payload = json.dumps({
            'data': [
                {'id': 'paid/model:free', 'pricing': {'prompt': '0.001', 'completion': '0'}},
                {'id': 'qwen/free-a:free', 'pricing': {'prompt': '0', 'completion': '0'}},
                {'id': 'z/other:free', 'pricing': {'prompt': 0, 'completion': 0}},
            ]
        }).encode()
        res_ok = store.test_provider('openrouter_free', connection_factory=lambda: _FakeCatalogConn(200, or_payload))
        self.assertTrue(res_ok['ok'])
        self.assertEqual(res_ok['availability'], 'AVAILABLE')
        self.assertEqual(res_ok['reason_code'], 'PROVIDER_READY')
        self.assertEqual(res_ok['models_count'], 2)
        self.assertEqual(res_ok['sample_models'], ['qwen/free-a:free', 'z/other:free'])
        self.assertIsNone(res_ok['explanation'])
        self.assertNotIn(secret, json.dumps(res_ok))

        # 2. Modelo ausente -> mantém models_count/sample_models mas INDISPONÍVEL
        res_missing = store.test_provider(
            'openrouter_free', model='missing/m:free',
            connection_factory=lambda: _FakeCatalogConn(200, or_payload),
        )
        self.assertFalse(res_missing['ok'])
        self.assertEqual(res_missing['reason_code'], 'PROVIDER_MODEL_NOT_FREE_OR_MISSING')
        self.assertEqual(res_missing['models_count'], 2)
        self.assertEqual(store.get_provider('openrouter_free')['availability'], 'INDISPONÍVEL')

        # 3. Matriz de falhas determinísticas
        fail_cases = [
            (lambda: _FakeCatalogConn(401, b'{}'), 'PROVIDER_AUTH_FAILED', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(500, b'err'), 'PROVIDER_HTTP_ERROR', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(exc=TimeoutError('timed out')), 'PROVIDER_TIMEOUT', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(exc=ConnectionRefusedError('refused')), 'PROVIDER_UNREACHABLE', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(200, b'not json'), 'PROVIDER_INVALID_RESPONSE', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(200, b'{"data":[{"id":"x:free","pricing":{"prompt":"1","completion":"0"}}]}'), 'PROVIDER_NO_FREE_MODELS', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(200, [b'x' * (MAX_PROVIDER_RESPONSE_BYTES + 100)]), 'PROVIDER_RESPONSE_TOO_LARGE', 'FUNCTIONAL_FAILURE'),
            (lambda: _FakeCatalogConn(200, [b'{"data":[{"id":"a:free","note":"' + secret[:10].encode(), secret[10:].encode() + b'","pricing":{"prompt":0,"completion":0}}]}']), 'SECRET_ECHO_BLOCKED', 'POLICY_VIOLATION'),
        ]
        for factory, expected_code, expected_cat in fail_cases:
            res_f = store.test_provider('openrouter_free', connection_factory=factory)
            self.assertFalse(res_f['ok'], expected_code)
            self.assertEqual(res_f['availability'], 'INDISPONÍVEL', expected_code)
            self.assertEqual(res_f['reason_code'], expected_code)
            self.assertEqual(res_f['explanation']['category'], expected_cat)
            self.assertNotIn(secret, json.dumps(res_f))

        # 4. Provedor desabilitado não faz request e fica INDISPONÍVEL / PROVIDER_DISABLED
        store.configure_provider('local_discovery', {'enabled': False})
        res_dis = store.test_provider('local_discovery', connection_factory=lambda: (_ for _ in ()).throw(AssertionError('nao deveria conectar')))
        self.assertEqual(res_dis['reason_code'], 'PROVIDER_DISABLED')

        # 5. Lost-update guard: reconfiguracao concorrente durante test_provider nao e sobrescrita
        entered = threading.Event()
        release = threading.Event()

        class _SlowConn(_FakeCatalogConn):
            def request(self, method, path, headers=None, body=None):
                entered.set()
                release.wait(timeout=5.0)
                super().request(method, path, headers=headers, body=body)

        results: list[dict] = []
        t = threading.Thread(
            target=lambda: results.append(
                store.test_provider('opencode_zen_free', connection_factory=lambda: _SlowConn(200, b'{"data":[{"id":"zen-a-free"}]}'))
            )
        )
        t.start()
        self.assertTrue(entered.wait(timeout=5.0))
        store.configure_provider('opencode_zen_free', {'default_model': 'zen-new-free'})
        release.set()
        t.join(timeout=5.0)
        self.assertEqual(store.get_provider('opencode_zen_free')['default_model'], 'zen-new-free')
        self.assertEqual(store.get_provider('opencode_zen_free')['availability'], 'UNVERIFIED')

    def test_gateway_integration_and_doctor_b15_behavior(self):
        store = ProviderCredentialStore(self.root / 'vault')
        secret = 'SK_SYNTH_GW_INT_99887766'
        store.configure_provider('openrouter_free', {'api_key': secret, 'default_model': 'qwen/free-gw:free'})
        store.configure_provider('opencode_zen_free', {'use_public_token': True, 'default_model': 'zen-gw-free'})

        # Gateway openrouter_free consumindo secret_resolver real do store
        or_sse = b'data: {"choices":[{"delta":{"content":"OK_OR"}}]}\n\ndata: [DONE]\n\n'
        or_models = json.dumps({'data': [{'id': 'qwen/free-gw:free', 'pricing': {'prompt': '0', 'completion': '0'}}]}).encode()
        or_conns = [
            _FakeCatalogConn(200, or_models),
            _FakeCatalogConn(200, or_sse, headers={'Content-Type': 'text/event-stream'}),
        ]
        gw = InferenceGateway(GatewayConfig(
            run_id='run-gw-or',
            policy_sha256=policy_v2_sha256(),
            audit_path=self.root / 'audit-or.jsonl',
            backend='openrouter_free',
            allowed_models=('qwen/free-gw:free',),
            secret_resolver=store.secret_resolver('openrouter_free'),
            openrouter_connection_factory=lambda: or_conns.pop(0),
        ))
        with gw:
            assert gw.socket_path is not None
            status, text = _uds_post_chat(gw.socket_path, gw.capability_token, 'qwen/free-gw:free')
            self.assertEqual(status, 200)
            self.assertIn('OK_OR', text)

        # Gateway opencode_zen_free consumindo secret_resolver real (modo public)
        zen_models = json.dumps({'data': [{'id': 'zen-gw-free'}]}).encode()
        zen_chat = json.dumps({
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'OK_ZEN'}, 'finish_reason': 'stop'}],
        }).encode()
        zen_conns = [
            _FakeCatalogConn(200, zen_models),
            _FakeCatalogConn(200, zen_chat),
        ]
        gw_zen = InferenceGateway(GatewayConfig(
            run_id='run-gw-zen',
            policy_sha256=policy_v2_sha256(),
            audit_path=self.root / 'audit-zen.jsonl',
            backend='opencode_zen_free',
            allowed_models=('zen-gw-free',),
            secret_resolver=store.secret_resolver('opencode_zen_free'),
            opencode_zen_connection_factory=lambda: zen_conns.pop(0),
        ))
        with gw_zen:
            assert gw_zen.socket_path is not None
            status_z, text_z = _uds_post_chat(gw_zen.socket_path, gw_zen.capability_token, 'zen-gw-free')
            self.assertEqual(status_z, 200)
            self.assertIn('OK_ZEN', text_z)

        # local_discovery com porta configurada no cofre
        ld = store.configure_provider('local_discovery', {'port': 11439, 'default_model': 'qwen2.5'})
        self.assertEqual(ld['port'], 11439)

        # Desabilitar provedor faz Gateway falhar fechado no start()
        store.configure_provider('openrouter_free', {'enabled': False})
        with self.assertRaises(GatewayError):
            with InferenceGateway(GatewayConfig(
                run_id='run-gw-dis',
                policy_sha256=policy_v2_sha256(),
                audit_path=self.root / 'audit-dis.jsonl',
                backend='openrouter_free',
                allowed_models=('qwen/free-gw:free',),
                secret_resolver=store.secret_resolver('openrouter_free'),
            )):
                pass

        # Doctor B1.5: Policy v2 intacta; provedor INDISPONÍVEL gera LIMITED (READY_WITH_LIMITS); cofre adulterado gera NOT_READY
        pol_before = policy_v2_sha256()
        store.configure_provider('openrouter_free', {'enabled': True, 'api_key': secret})
        store.test_provider('openrouter_free', connection_factory=lambda: _FakeCatalogConn(401, b'{}'))

        rep_lim = run_doctor(env_probes=_healthy_fake_probes(), provider_store=store)
        self.assertEqual(rep_lim['overall_status'], 'READY_WITH_LIMITS')
        by_id = {c['id']: c for c in rep_lim['checks']}
        self.assertEqual(by_id['providers']['status'], 'LIMITED')
        self.assertEqual(by_id['providers']['reason_code'], 'PROVIDER_UNAVAILABLE')
        self.assertEqual(by_id['providers']['details']['unavailable_providers'], ['openrouter_free'])
        self.assertNotIn(secret, json.dumps(rep_lim))
        self.assertEqual(policy_v2_sha256(), pol_before)

        # Precedencia env_probes['providers']
        probes_ov = _healthy_fake_probes()
        probes_ov['providers'] = {'vault_ok': True, 'providers': []}
        rep_ov = run_doctor(env_probes=probes_ov, provider_store=store)
        self.assertEqual({c['id']: c for c in rep_ov['checks']}['providers']['reason_code'], 'PROVIDERS_NONE_CONFIGURED')

        # local_discovery ponta a ponta sobre loopback efemero real + InferenceGateway
        class _LocalHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                body = json.dumps({'data': [{'id': 'qwen2.5'}]}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                self.rfile.read(length)
                body = json.dumps({
                    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'OK_LOCAL'}, 'finish_reason': 'stop'}],
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = HTTPServer(('127.0.0.1', 0), _LocalHandler)
        t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
        t_http.start()
        try:
            ld_port = int(httpd.server_address[1])
            ld_cfg = store.configure_provider('local_discovery', {'port': ld_port, 'default_model': 'qwen2.5'})
            res_ld = store.test_provider('local_discovery')
            self.assertTrue(res_ld['ok'])
            self.assertEqual(res_ld['checked_model'], 'qwen2.5')
            gw_ld = InferenceGateway(GatewayConfig(
                run_id='run-gw-ld',
                policy_sha256=policy_v2_sha256(),
                audit_path=self.root / 'audit-ld.jsonl',
                backend='local_discovery',
                local_discovery_port=ld_cfg['port'],
                allowed_models=('qwen2.5',),
            ))
            with gw_ld:
                assert gw_ld.socket_path is not None
                st_ld, txt_ld = _uds_post_chat(gw_ld.socket_path, gw_ld.capability_token, 'qwen2.5')
                self.assertEqual(st_ld, 200)
                self.assertIn('OK_LOCAL', txt_ld)
        finally:
            httpd.shutdown()
            httpd.server_close()
            t_http.join(timeout=3.0)

        # Adulteracao do cofre -> NOT_READY (inclui credentials_dir dentro de .git capturado no doctor)
        rep_git = run_doctor(env_probes=_healthy_fake_probes(), credentials_dir=self.root / '.git' / 'creds')
        self.assertEqual(rep_git['overall_status'], 'NOT_READY')
        self.assertEqual({c['id']: c for c in rep_git['checks']}['providers']['reason_code'], 'PROVIDER_VAULT_INTEGRITY_FAILED')

        os.chmod(self.root / 'vault', 0o755)
        rep_bad = run_doctor(env_probes=_healthy_fake_probes(), provider_store=store)
        self.assertEqual(rep_bad['overall_status'], 'NOT_READY')
        self.assertEqual({c['id']: c for c in rep_bad['checks']}['providers']['reason_code'], 'PROVIDER_VAULT_INTEGRITY_FAILED')


class WebProvidersHTTPEndpointsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c9-t3-web-')
        self.root = Path(self.tmp.name)
        self.trust = TrustStore(self.root / 'trust_store')
        self.core = CoreService(SQLiteStore(self.root / 'state.db'))
        self.core.initialize(schema_version=13)
        self.token = 'c9-t3-token-0123456789abcdef'
        self.or_secret = 'SK_SYNTH_HTTP_OPENROUTER_5555'
        self.or_catalog = json.dumps({
            'data': [{'id': 'qwen/free-http:free', 'pricing': {'prompt': '0', 'completion': '0'}}]
        }).encode()
        self.server = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token=self.token,
            doctor_env_probes=_healthy_fake_probes(),
            provider_connection_factories={
                'openrouter_free': lambda: _FakeCatalogConn(200, self.or_catalog),
                'local_discovery': lambda: _FakeCatalogConn(200, json.dumps({'data': [{'id': 'qwen2.5'}]}).encode()),
                'opencode_zen_free': lambda: _FakeCatalogConn(200, json.dumps({'data': [{'id': 'zen-free'}]}).encode()),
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

    def test_http_providers_lifecycle_doctor_and_b17_security(self):
        # 1. Sem cofre em disco, GET /api/doctor mantém 6 checks; com include_providers=true inclui providers
        st0, _, b0 = _http_req(self.server.port, 'GET', '/api/doctor', headers=self.hdr)
        self.assertEqual(st0, 200)
        self.assertEqual(json.loads(b0.decode())['health']['checks_total'], 6)

        st_inc, _, b_inc = _http_req(self.server.port, 'GET', '/api/doctor?include_providers=true', headers=self.hdr)
        self.assertEqual(st_inc, 200)
        self.assertEqual(json.loads(b_inc.decode())['health']['checks_total'], 7)
        self.assertFalse(self.server.provider_store.has_vault_on_disk())

        # 2. PUT configura sem expor segredo; GET lista; POST /test valida 100% offline
        st_put, hdr_put, b_put = _http_req(
            self.server.port, 'PUT', '/api/settings/providers/openrouter_free', headers=self.hdr,
            body=json.dumps({'api_key': self.or_secret, 'default_model': 'qwen/free-http:free'}).encode(),
        )
        self.assertEqual(st_put, 200, b_put.decode())
        self.assertNotIn('set-cookie', hdr_put)
        self.assertNotIn(self.or_secret, b_put.decode())
        self.assertTrue(json.loads(b_put.decode())['provider']['has_secret'])

        st_get, _, b_get = _http_req(self.server.port, 'GET', '/api/settings/providers', headers=self.hdr)
        self.assertEqual(st_get, 200)
        self.assertNotIn(self.or_secret, b_get.decode())
        self.assertEqual(json.loads(b_get.decode())['vault_status'], 'READY')

        st_test, _, b_test = _http_req(
            self.server.port, 'POST', '/api/settings/providers/openrouter_free/test', headers=self.hdr, body=b'{}',
        )
        self.assertEqual(st_test, 200, b_test.decode())
        t_payload = json.loads(b_test.decode())
        self.assertTrue(t_payload['ok'])
        self.assertEqual(t_payload['availability'], 'AVAILABLE')
        self.assertNotIn(self.or_secret, b_test.decode())

        # Agora /api/doctor e /api/overview autodetectam o cofre em disco
        st_doc_auto, _, b_doc_auto = _http_req(self.server.port, 'GET', '/api/doctor', headers=self.hdr)
        self.assertEqual(st_doc_auto, 200)
        self.assertEqual(json.loads(b_doc_auto.decode())['health']['checks_total'], 7)

        st_doc_off, _, b_doc_off = _http_req(self.server.port, 'GET', '/api/doctor?include_providers=false', headers=self.hdr)
        self.assertEqual(st_doc_off, 200)
        self.assertEqual(json.loads(b_doc_off.decode())['health']['checks_total'], 6)

        # 3. 404 PROVIDER_NOT_FOUND para provedor nao suportado (ex.: openai)
        for m, p, bd in (
            ('PUT', '/api/settings/providers/openai', b'{}'),
            ('DELETE', '/api/settings/providers/open-ai', b'{}'),
            ('POST', '/api/settings/providers/openai/test', b'{}'),
        ):
            st_404, _, b_404 = _http_req(self.server.port, m, p, headers=self.hdr, body=bd)
            self.assertEqual(st_404, 404, p)
            self.assertEqual(json.loads(b_404.decode())['reason_code'], 'PROVIDER_NOT_FOUND')

        # 4. Validacoes fail-closed e DELETE
        self.assertEqual(
            _http_req(self.server.port, 'POST', '/api/settings/providers/openrouter_free/test', headers=self.hdr, body=b'{"model":null}')[0],
            400,
        )
        self.assertEqual(
            _http_req(self.server.port, 'DELETE', '/api/settings/providers/openrouter_free', headers=self.hdr, body=b'{"x":1}')[0],
            400,
        )
        st_del, _, b_del = _http_req(
            self.server.port, 'DELETE', '/api/settings/providers/openrouter_free', headers=self.hdr, body=b'{}',
        )
        self.assertEqual(st_del, 200)
        self.assertTrue(json.loads(b_del.decode())['deleted'])

        # 5. B1.7 e metodos HTTP
        for method, path in (
            ('GET', '/api/settings/providers'),
            ('PUT', '/api/settings/providers/local_discovery'),
            ('DELETE', '/api/settings/providers/local_discovery'),
            ('POST', '/api/settings/providers/local_discovery/test'),
        ):
            self.assertEqual(_http_req(self.server.port, method, path)[0], 401)
            self.assertEqual(_http_req(self.server.port, method, path, headers={'X-UDH-Token': 'wrong-token-0123456'})[0], 403)
            self.assertEqual(
                _http_req(self.server.port, method, path, headers={'X-UDH-Token': self.token, 'Origin': 'http://evil.example'})[0],
                403,
            )
            self.assertEqual(_http_req(self.server.port, method, path, host='evil.example:9999', headers=self.hdr)[0], 421)

        self.assertEqual(_http_req(self.server.port, 'POST', '/api/settings/providers', headers=self.hdr, body=b'{}')[0], 405)
        self.assertEqual(_http_req(self.server.port, 'GET', '/api/settings/providers/local_discovery', headers=self.hdr)[0], 405)
        self.assertEqual(_http_req(self.server.port, 'GET', '/api/settings/providers/local_discovery/test', headers=self.hdr)[0], 405)
        st_dup, _, b_dup = _http_req(
            self.server.port, 'PUT', '/api/settings/providers/local_discovery', headers=self.hdr,
            body=b'{"port":11434,"port":11435}',
        )
        self.assertEqual(st_dup, 400)
        self.assertEqual(json.loads(b_dup.decode())['reason_code'], 'INVALID_JSON')


if __name__ == '__main__':
    unittest.main()
