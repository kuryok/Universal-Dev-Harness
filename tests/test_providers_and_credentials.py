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
        self.assertEqual(len(store.list_providers()), 7)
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
            store.configure_provider('unknown_cloud', {'api_key': secret})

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

        # 3. 404 PROVIDER_NOT_FOUND para provedor nao suportado (ex.: unknown_cloud)
        for m, p, bd in (
            ('PUT', '/api/settings/providers/unknown_cloud', b'{}'),
            ('DELETE', '/api/settings/providers/open-ai', b'{}'),
            ('POST', '/api/settings/providers/unknown_cloud/test', b'{}'),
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

    def test_paid_providers_backwards_compat_catalog_headers_gemini_norm_and_budgets(self):
        # 1. Retrocompatibilidade com cofre providers.v1.json legado (apenas 2 provedores antigos)
        legacy_dir = self.root / 'legacy-vault'
        legacy_dir.mkdir(mode=0o700)
        legacy_file = legacy_dir / PROVIDER_VAULT_FILENAME
        legacy_file.write_text(json.dumps({
            'schema_version': 1,
            'providers': {
                'local_discovery': {
                    'enabled': True, 'auth_mode': 'none', 'port': 11434, 'default_model': 'llama3',
                    'availability': 'AVAILABLE', 'updated_at': '2026-01-01T00:00:00.000000Z',
                    'last_tested_at': None, 'last_reason_code': None, 'last_verified_models_count': 1,
                },
                'openrouter_free': {
                    'enabled': True, 'auth_mode': 'api_key', 'api_key': 'SK_LEGACY_KEY_1234',
                    'default_model': 'acme/m:free', 'availability': 'UNVERIFIED',
                    'updated_at': '2026-01-01T00:00:00.000000Z', 'last_tested_at': None,
                    'last_reason_code': None, 'last_verified_models_count': None,
                },
            },
        }), encoding='utf-8')
        os.chmod(legacy_file, 0o600)
        legacy_store = ProviderCredentialStore(legacy_dir)
        listed = {p['provider_id']: p for p in legacy_store.list_providers()}
        self.assertEqual(len(listed), 7)
        self.assertTrue(listed['openrouter_free']['oauth_supported'])
        self.assertTrue(listed['openrouter']['oauth_supported'])
        self.assertFalse(listed['openai']['oauth_supported'])
        self.assertIsNone(listed['openrouter_free']['budget'])
        self.assertEqual(listed['openrouter']['budget']['max_cost_usd_per_run'], 1.0)
        self.assertIsNone(listed['openai']['budget']['max_cost_usd_per_run'])
        self.assertEqual(listed['openai']['budget']['max_calls_per_run'], 16)
        self.assertEqual(listed['openai']['budget']['max_output_tokens'], 4096)
        self.assertEqual(listed['openai']['budget']['max_total_tokens_per_run'], 200000)
        self.assertIsNone(legacy_store.runtime_budget('openai'))
        self.assertIsNone(legacy_store.runtime_budget('openrouter_free'))

        # 2. Configuração, orçamento, allow_paid_usage e secret_resolver dos 4 provedores pagos
        store = ProviderCredentialStore(self.root / 'paid-vault')
        for bad_cfg in (
            {'api_key': 'SK_PAID_12345678', 'allow_paid_usage': 'yes'},
            {'api_key': 'SK_PAID_12345678', 'max_calls_per_run': True},
            {'api_key': 'SK_PAID_12345678', 'max_calls_per_run': 0},
            {'api_key': 'SK_PAID_12345678', 'max_calls_per_run': 65},
            {'api_key': 'SK_PAID_12345678', 'max_output_tokens': 63},
            {'api_key': 'SK_PAID_12345678', 'max_output_tokens': 16385},
            {'api_key': 'SK_PAID_12345678', 'max_total_tokens_per_run': 999},
            {'api_key': 'SK_PAID_12345678', 'max_total_tokens_per_run': 1000001},
            {'api_key': 'SK_PAID_12345678', 'max_cost_usd_per_run': True},
            {'api_key': 'SK_PAID_12345678', 'max_cost_usd_per_run': 0.005},
            {'api_key': 'SK_PAID_12345678', 'max_cost_usd_per_run': 25.1},
            {'api_key': 'SK_PAID_12345678', 'max_cost_usd_per_run': float('nan')},
            {'api_key': 'SK_PAID_12345678', 'max_cost_usd_per_run': float('inf')},
        ):
            with self.subTest(bad_cfg=bad_cfg), self.assertRaises(CoreError):
                pid = 'openrouter' if 'max_cost_usd_per_run' in bad_cfg else 'openai'
                store.configure_provider(pid, bad_cfg)

        oa_sec = 'SK_OPENAI_SYNTH_123456'
        with self.assertRaisesRegex(CoreError, 'medição de custo'):
            store.configure_provider('openai', {'api_key': oa_sec, 'max_cost_usd_per_run': 2.5})
        oa = store.configure_provider('openai', {
            'api_key': oa_sec, 'default_model': 'gpt-4.1-mini',
            'max_calls_per_run': 10, 'max_output_tokens': 8192,
            'max_total_tokens_per_run': 150000,
        })
        self.assertFalse(oa['allow_paid_usage'])
        self.assertEqual(oa['budget'], {
            'max_calls_per_run': 10, 'max_output_tokens': 8192,
            'max_total_tokens_per_run': 150000, 'max_cost_usd_per_run': None,
        })
        self.assertEqual(store.runtime_budget('openai'), oa['budget'])
        # Enquanto allow_paid_usage=False, secret_resolver falha fechado (None)
        self.assertIsNone(store.secret_resolver('openai')())
        store.configure_provider('openai', {'allow_paid_usage': True})
        self.assertEqual(store.secret_resolver('openai')(), oa_sec)
        store.configure_provider('openai', {'enabled': False})
        self.assertIsNone(store.secret_resolver('openai')())

        # 3. Cabeçalhos oficiais Anthropic (x-api-key + anthropic-version) e normalização models/ do Gemini
        anth_sec = 'SK_ANTHROPIC_SYNTH_123456'
        anth_conn = _FakeCatalogConn(200, json.dumps({'data': [{'id': 'claude-sonnet-4-20250514'}]}).encode())
        store.configure_provider('anthropic', {'api_key': anth_sec, 'default_model': 'claude-sonnet-4-20250514'})
        anth_res = store.test_provider('anthropic', connection_factory=lambda: anth_conn)
        self.assertTrue(anth_res['ok'])
        self.assertEqual(anth_conn.requests[0][1], '/v1/models')
        self.assertEqual(anth_conn.requests[0][2].get('x-api-key'), anth_sec)
        self.assertEqual(anth_conn.requests[0][2].get('anthropic-version'), '2023-06-01')
        self.assertNotIn('Authorization', anth_conn.requests[0][2])

        gem_sec = 'SK_GEMINI_SYNTH_123456'
        gem_conn = _FakeCatalogConn(200, json.dumps({
            'data': [{'id': 'models/gemini-2.5-flash'}, {'id': 'gemini-2.5-pro'}],
        }).encode())
        gem_cfg = store.configure_provider('gemini', {'api_key': gem_sec, 'default_model': 'models/gemini-2.5-flash'})
        self.assertEqual(gem_cfg['default_model'], 'gemini-2.5-flash')
        gem_res = store.test_provider('gemini', model='models/gemini-2.5-flash', connection_factory=lambda: gem_conn)
        self.assertTrue(gem_res['ok'])
        self.assertEqual(gem_res['checked_model'], 'gemini-2.5-flash')
        self.assertEqual(gem_res['sample_models'], ['gemini-2.5-flash', 'gemini-2.5-pro'])
        self.assertEqual(gem_conn.requests[0][1], '/v1beta/openai/models')
        self.assertEqual(gem_conn.requests[0][2].get('Authorization'), 'Bearer ' + gem_sec)

        # 4. list_models aceita os 7 provedores; list_free_models permanece restrita aos 3 gratuitos/locais
        gem_list = store.list_models('gemini', connection_factory=lambda: _FakeCatalogConn(
            200, json.dumps({'data': [{'id': 'models/gemini-2.5-flash'}]}).encode(),
        ))
        self.assertTrue(gem_list['ok'])
        self.assertEqual(gem_list['mode'], 'cloud_paid')
        self.assertEqual(gem_list['models'], ['gemini-2.5-flash'])
        with self.assertRaises(CoreError):
            store.list_free_models('gemini')

        # 5. store_oauth_pkce_credential grava 0600, preserva default_model e orçamento
        store.configure_provider('openrouter', {
            'api_key': 'SK_OR_OLD_12345678', 'default_model': 'openai/gpt-4.1-mini', 'max_cost_usd_per_run': 3.5,
        })
        oauth_st = store.store_oauth_pkce_credential('openrouter', 'SK_OR_OAUTH_99887766', confirm_paid_usage=True)
        self.assertEqual(oauth_st['auth_mode'], 'oauth_pkce')
        self.assertTrue(oauth_st['has_secret'])
        self.assertTrue(oauth_st['allow_paid_usage'])
        self.assertEqual(oauth_st['default_model'], 'openai/gpt-4.1-mini')
        self.assertEqual(oauth_st['budget']['max_cost_usd_per_run'], 3.5)
        self.assertEqual(store.secret_resolver('openrouter')(), 'SK_OR_OAUTH_99887766')
        with self.assertRaises(CoreError):
            store.store_oauth_pkce_credential('openai', 'SK_NO_OAUTH_123456')
        with self.assertRaises(CoreError):
            store.store_oauth_pkce_credential('openrouter_free', 'SK_FREE_OAUTH_123456', confirm_paid_usage=True)

        # 6. Cofre adulterado em disco com orçamento inválido falha fechado (409 PROVIDER_VAULT_CORRUPT)
        vfile = store.root / PROVIDER_VAULT_FILENAME
        raw_v = json.loads(vfile.read_text(encoding='utf-8'))
        raw_v['providers']['openrouter']['max_calls_per_run'] = 999
        vfile.write_text(json.dumps(raw_v), encoding='utf-8')
        with self.assertRaises(ProviderVaultError) as ctx_corrupt:
            store.list_providers()
        self.assertEqual(ctx_corrupt.exception.reason_code, 'PROVIDER_VAULT_CORRUPT')
        self.assertEqual(ctx_corrupt.exception.status_code, 409)

    def test_openrouter_oauth_pkce_full_flow_security_and_error_paths(self):
        import base64
        import hashlib
        from urllib.parse import parse_qs, urlsplit

        exchange_requests: list[tuple[str, str, dict, bytes]] = []
        exchange_behavior = {'status': 200, 'body': json.dumps({'key': 'SK_OR_PKCE_ISSUED_0123456789'}).encode(), 'exc': None}

        class _ExchangeConn:
            def __init__(self):
                self.sock = None

            def request(self, method, path, body=None, headers=None):
                exchange_requests.append((method, path, dict(headers or {}), body or b''))
                if exchange_behavior['exc'] is not None:
                    raise exchange_behavior['exc']

            def getresponse(self):
                return _FakeModelResponse(exchange_behavior['status'], exchange_behavior['body'])

            def close(self):
                pass

        now_clock = [1000.0]
        srv = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            credentials_dir=self.root / 'oauth-creds',
            session_token=self.token,
            doctor_env_probes=_healthy_fake_probes(),
            openrouter_oauth_connection_factory=lambda: _ExchangeConn(),
        )
        srv.openrouter_oauth._clock = lambda: now_clock[0]
        srv.start()
        try:
            hdr = {
                'X-UDH-Token': self.token,
                'Origin': f'http://127.0.0.1:{srv.port}',
                'Sec-Fetch-Site': 'same-origin',
            }

            # 1. Start OAuth em openrouter_free (corpo fechado; sem confirm_paid_usage)
            st_bad, _, _ = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter_free/oauth/start',
                headers=hdr, body=json.dumps({'confirm_paid_usage': True}).encode(),
            )
            self.assertEqual(st_bad, 400)

            st_unsup, _, b_unsup = _http_req(
                srv.port, 'POST', '/api/settings/providers/openai/oauth/start', headers=hdr, body=b'{}',
            )
            self.assertEqual(st_unsup, 400)
            self.assertEqual(json.loads(b_unsup.decode())['reason_code'], 'OAUTH_NOT_SUPPORTED')

            st_404, _, b_404 = _http_req(
                srv.port, 'POST', '/api/settings/providers/unknown_cloud/oauth/start', headers=hdr, body=b'{}',
            )
            self.assertEqual(st_404, 404)
            self.assertEqual(json.loads(b_404.decode())['reason_code'], 'PROVIDER_NOT_FOUND')

            st_start, _, b_start = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter_free/oauth/start', headers=hdr, body=b'{}',
            )
            self.assertEqual(st_start, 200, b_start.decode())
            start_data = json.loads(b_start.decode())
            self.assertEqual(start_data['status'], 'PENDING')
            self.assertEqual(start_data['provider_id'], 'openrouter_free')
            self.assertNotIn('code_verifier', b_start.decode())
            auth_parsed = urlsplit(start_data['authorize_url'])
            self.assertEqual(auth_parsed.scheme, 'https')
            self.assertEqual(auth_parsed.netloc, 'openrouter.ai')
            self.assertEqual(auth_parsed.path, '/auth')
            auth_qs = parse_qs(auth_parsed.query)
            self.assertEqual(auth_qs['code_challenge_method'], ['S256'])
            cb_url = auth_qs['callback_url'][0]
            cb_parsed = urlsplit(cb_url)
            self.assertEqual(cb_parsed.netloc, f'127.0.0.1:{srv.port}')
            state_val = cb_parsed.path.rsplit('/', 1)[1]

            # 2. Bloqueios anti-CSRF / sub-recurso / iframe / método no callback
            for bad_hdrs in (
                {'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'cross-site'},
                {'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors', 'Sec-Fetch-Site': 'cross-site'},
                {'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Site': 'cross-site'},
                {'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-site'},
                {'Origin': 'http://evil.example'},
            ):
                st_cb_bad, _, _ = _http_req(srv.port, 'GET', f'{cb_parsed.path}?code=AUTH_CODE_OK', headers=bad_hdrs)
                self.assertEqual(st_cb_bad, 403, bad_hdrs)
            self.assertEqual(_http_req(srv.port, 'POST', f'{cb_parsed.path}?code=AUTH_CODE_OK', body=b'')[0], 405)
            self.assertEqual(
                _http_req(srv.port, 'GET', f'{cb_parsed.path}?code=AUTH_CODE_OK', host='evil.example:9999')[0], 421,
            )

            # 3. Callback top-level válido completa troca PKCE S256 e grava no cofre 0600 sem vazar segredos
            cb_hdrs = {'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'cross-site'}
            st_cb, res_hdrs, b_cb = _http_req(srv.port, 'GET', f'{cb_parsed.path}?code=AUTH_CODE_OK', headers=cb_hdrs)
            self.assertEqual(st_cb, 200, b_cb.decode())
            csp_val = ' '.join(res_hdrs.get('content-security-policy', []))
            self.assertIn("default-src 'none'", csp_val)
            self.assertIn("frame-ancestors 'none'", csp_val)
            self.assertEqual(res_hdrs.get('cache-control'), ['no-store'])
            self.assertEqual(res_hdrs.get('referrer-policy'), ['no-referrer'])
            html_body = b_cb.decode('utf-8')
            self.assertNotIn('AUTH_CODE_OK', html_body)
            self.assertNotIn('SK_OR_PKCE_ISSUED_0123456789', html_body)
            self.assertNotIn(state_val, html_body)
            self.assertNotIn(self.token, html_body)

            # Verifica prova criptográfica S256 enviada para POST /api/v1/auth/keys
            self.assertEqual(len(exchange_requests), 1)
            ex_method, ex_path, _ex_h, ex_body = exchange_requests[0]
            self.assertEqual((ex_method, ex_path), ('POST', '/api/v1/auth/keys'))
            ex_json = json.loads(ex_body.decode('utf-8'))
            self.assertEqual(ex_json['code'], 'AUTH_CODE_OK')
            self.assertEqual(ex_json['code_challenge_method'], 'S256')
            computed_challenge = base64.urlsafe_b64encode(
                hashlib.sha256(ex_json['code_verifier'].encode('ascii')).digest()
            ).rstrip(b'=').decode('ascii')
            self.assertEqual(computed_challenge, auth_qs['code_challenge'][0])

            # Polling GET status -> COMPLETED + provider atualizado (auth_mode='oauth_pkce', 0600)
            st_poll, _, b_poll = _http_req(
                srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{start_data['session_id']}", headers=hdr,
            )
            self.assertEqual(st_poll, 200, b_poll.decode())
            poll_data = json.loads(b_poll.decode())
            self.assertEqual(poll_data['status'], 'COMPLETED')
            self.assertEqual(poll_data['reason_code'], 'OAUTH_CONNECTED')
            self.assertEqual(poll_data['provider']['auth_mode'], 'oauth_pkce')
            self.assertTrue(poll_data['provider']['has_secret'])
            self.assertNotIn('SK_OR_PKCE_ISSUED_0123456789', b_poll.decode())
            self.assertEqual(stat.S_IMODE(os.stat(srv.provider_store.root / PROVIDER_VAULT_FILENAME).st_mode), 0o600)

            # 4. Replay single-use do mesmo state falha fechado com 400
            st_replay, _, _ = _http_req(srv.port, 'GET', f'{cb_parsed.path}?code=AUTH_CODE_OK', headers=cb_hdrs)
            self.assertEqual(st_replay, 400)

            # 5. Cancelamento (?error=access_denied) -> FAILED / OAUTH_CANCELLED
            st_c, _, b_c = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start',
                headers=hdr, body=json.dumps({'confirm_paid_usage': True}).encode(),
            )
            self.assertEqual(st_c, 200)
            c_data = json.loads(b_c.decode())
            c_cb_path = urlsplit(parse_qs(urlsplit(c_data['authorize_url']).query)['callback_url'][0]).path
            st_cancel, _, _ = _http_req(srv.port, 'GET', f'{c_cb_path}?error=access_denied', headers=cb_hdrs)
            self.assertEqual(st_cancel, 200)
            poll_c = json.loads(
                _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter/oauth/{c_data['session_id']}", headers=hdr)[2].decode()
            )
            self.assertEqual(poll_c['status'], 'FAILED')
            self.assertEqual(poll_c['reason_code'], 'OAUTH_CANCELLED')

            # 6. Falha upstream na troca -> 502 e sessão FAILED
            exchange_behavior['status'] = 500
            st_u, _, b_u = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start', headers=hdr, body=b'{}',
            )
            u_data = json.loads(b_u.decode())
            u_cb_path = urlsplit(parse_qs(urlsplit(u_data['authorize_url']).query)['callback_url'][0]).path
            st_u_cb, _, _ = _http_req(srv.port, 'GET', f'{u_cb_path}?code=AUTH_FAIL_500', headers=cb_hdrs)
            self.assertEqual(st_u_cb, 502)
            poll_u = json.loads(
                _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter/oauth/{u_data['session_id']}", headers=hdr)[2].decode()
            )
            self.assertEqual(poll_u['status'], 'FAILED')
            self.assertEqual(poll_u['reason_code'], 'OAUTH_EXCHANGE_HTTP_ERROR')
            exchange_behavior['status'] = 200

            # 7. Expiração TTL (300s) e limite de 8 sessões pendentes (503 OAUTH_SESSION_LIMIT)
            pending_ids = []
            for _ in range(8):
                st_p, _, b_p = _http_req(
                    srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start', headers=hdr, body=b'{}',
                )
                self.assertEqual(st_p, 200)
                pending_ids.append(json.loads(b_p.decode())['session_id'])
            st_lim, _, b_lim = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start', headers=hdr, body=b'{}',
            )
            self.assertEqual(st_lim, 503)
            self.assertEqual(json.loads(b_lim.decode())['reason_code'], 'OAUTH_SESSION_LIMIT')

            now_clock[0] += 301.0
            poll_exp = json.loads(
                _http_req(srv.port, 'GET', f'/api/settings/providers/openrouter/oauth/{pending_ids[0]}', headers=hdr)[2].decode()
            )
            self.assertEqual(poll_exp['status'], 'EXPIRED')
            self.assertEqual(poll_exp['reason_code'], 'OAUTH_SESSION_EXPIRED')

            # 8. Resposta upstream > 64 KiB e timeout na troca falham fechado (502); sessão cruzada/desconhecida -> 404
            exchange_behavior['body'] = b'x' * 70000
            st_big, _, b_big = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start', headers=hdr, body=b'{}',
            )
            big_data = json.loads(b_big.decode())
            big_cb_path = urlsplit(parse_qs(urlsplit(big_data['authorize_url']).query)['callback_url'][0]).path
            self.assertEqual(_http_req(srv.port, 'GET', f'{big_cb_path}?code=AUTH_BIG', headers=cb_hdrs)[0], 502)
            big_poll = json.loads(
                _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter/oauth/{big_data['session_id']}", headers=hdr)[2].decode()
            )
            self.assertEqual(big_poll['reason_code'], 'OAUTH_EXCHANGE_TOO_LARGE')

            exchange_behavior['body'] = json.dumps({'key': 'SK_OR_PKCE_ISSUED_0123456789'}).encode()
            exchange_behavior['exc'] = TimeoutError('timed out')
            st_to, _, b_to = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter/oauth/start', headers=hdr, body=b'{}',
            )
            to_data = json.loads(b_to.decode())
            to_cb_path = urlsplit(parse_qs(urlsplit(to_data['authorize_url']).query)['callback_url'][0]).path
            self.assertEqual(_http_req(srv.port, 'GET', f'{to_cb_path}?code=AUTH_TIMEOUT', headers=cb_hdrs)[0], 502)
            to_poll = json.loads(
                _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter/oauth/{to_data['session_id']}", headers=hdr)[2].decode()
            )
            self.assertEqual(to_poll['reason_code'], 'OAUTH_EXCHANGE_TIMEOUT')
            exchange_behavior['exc'] = None

            # Sessão de outro provider_id -> 404 OAUTH_SESSION_NOT_FOUND
            st_cross, _, b_cross = _http_req(
                srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{to_data['session_id']}", headers=hdr,
            )
            self.assertEqual(st_cross, 404)
            self.assertEqual(json.loads(b_cross.decode())['reason_code'], 'OAUTH_SESSION_NOT_FOUND')

            # B1.7 e 405 nas rotas OAuth
            for method, path in (
                ('POST', '/api/settings/providers/openrouter/oauth/start'),
                ('GET', f"/api/settings/providers/openrouter/oauth/{to_data['session_id']}"),
            ):
                self.assertEqual(_http_req(srv.port, method, path)[0], 401)
                self.assertEqual(_http_req(srv.port, method, path, headers={'X-UDH-Token': 'wrong-token-123456'})[0], 403)
                self.assertEqual(_http_req(srv.port, method, path, host='evil.example:9999', headers=hdr)[0], 421)
            self.assertEqual(
                _http_req(srv.port, 'GET', '/api/settings/providers/openrouter/oauth/start', headers=hdr)[0], 405,
            )
            self.assertEqual(
                _http_req(
                    srv.port, 'POST', f"/api/settings/providers/openrouter/oauth/{to_data['session_id']}",
                    headers=hdr, body=b'{}',
                )[0],
                405,
            )

            # 9. [R2 Achados 1 e 3] Query estrita no callback e Sec-Fetch-* duplicados NÃO consomem state
            st_q, _, b_q = _http_req(
                srv.port, 'POST', '/api/settings/providers/openrouter_free/oauth/start', headers=hdr, body=b'{}',
            )
            self.assertEqual(st_q, 200)
            q_data = json.loads(b_q.decode())
            q_cb_path = urlsplit(parse_qs(urlsplit(q_data['authorize_url']).query)['callback_url'][0]).path

            for bad_qs in (
                '',
                '?code=VALID_1234&evil=1',
                '?code=VALID_1234&&',
                '?code=VALID_1234&code=OTHER_5678',
                '?error=access_denied&error=other',
                '?code=VALID_1234&error=access_denied',
                '?code=',
                '?code=%20%20',
                '?malformed_segment_no_equals',
            ):
                st_b, _, b_b = _http_req(srv.port, 'GET', f'{q_cb_path}{bad_qs}', headers=cb_hdrs)
                self.assertEqual(st_b, 400, f'Esperado 400 para query {bad_qs!r}: {b_b.decode()}')
                self.assertIn('OAUTH_CODE_INVALID', b_b.decode())
                # state permanece pendente (não consumido)
                poll_q = json.loads(
                    _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{q_data['session_id']}", headers=hdr)[2].decode()
                )
                self.assertEqual(poll_q['status'], 'PENDING', bad_qs)

            # Cabeçalhos Sec-Fetch-Dest / Sec-Fetch-Mode duplicados no fio -> 403 sem consumir state
            for dup_headers in (
                'Sec-Fetch-Dest: document\r\nSec-Fetch-Dest: iframe\r\nSec-Fetch-Mode: navigate\r\n',
                'Sec-Fetch-Dest: document\r\nSec-Fetch-Mode: navigate\r\nSec-Fetch-Mode: cors\r\n',
            ):
                raw_req = (
                    f'GET {q_cb_path}?code=VALID_1234 HTTP/1.1\r\n'
                    f'Host: 127.0.0.1:{srv.port}\r\n'
                    f'{dup_headers}'
                    'Sec-Fetch-Site: cross-site\r\n'
                    'Connection: close\r\n\r\n'
                ).encode('ascii')
                with socket.create_connection(('127.0.0.1', srv.port), timeout=4.0) as raw_sock:
                    raw_sock.sendall(raw_req)
                    raw_resp = bytearray()
                    while True:
                        chunk = raw_sock.recv(4096)
                        if not chunk:
                            break
                        raw_resp.extend(chunk)
                status_line = raw_resp.split(b'\r\n', 1)[0].decode('ascii')
                self.assertIn(' 403 ', status_line, dup_headers)
                self.assertIn(b'OAUTH_CALLBACK_FORBIDDEN', raw_resp)
                poll_dup = json.loads(
                    _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{q_data['session_id']}", headers=hdr)[2].decode()
                )
                self.assertEqual(poll_dup['status'], 'PENDING')

            # Após todas as rejeições acima, o mesmo state ainda conclui normalmente com ?code válido
            st_ok_after, _, _ = _http_req(srv.port, 'GET', f'{q_cb_path}?code=VALID_AFTER_BAD_QS', headers=cb_hdrs)
            self.assertEqual(st_ok_after, 200)
            poll_q_done = json.loads(
                _http_req(srv.port, 'GET', f"/api/settings/providers/openrouter_free/oauth/{q_data['session_id']}", headers=hdr)[2].decode()
            )
            self.assertEqual(poll_q_done['status'], 'COMPLETED')
        finally:
            srv.stop()

    def test_oauth_in_flight_ttl_pruning_race_and_vault_error_slot_leak_guard(self):
        from urllib.parse import parse_qs, urlsplit
        from udh.web.routes_providers import OAUTH_MAX_PENDING_SESSIONS, OAUTH_MAX_RETAINED_SESSIONS, OpenRouterOAuthManager

        store = ProviderCredentialStore(self.root / 'oauth-race-vault')

        # 1. [R2 Achado 4] ProviderVaultError em start_session() não consome slots de OAUTH_MAX_PENDING_SESSIONS
        now_t = [500.0]
        mgr_err = OpenRouterOAuthManager(provider_store=store, clock=lambda: now_t[0])
        with patch.object(
            store, 'oauth_configuration',
            side_effect=ProviderVaultError('cofre corrompido', reason_code='PROVIDER_VAULT_CORRUPT', status_code=409),
        ):
            for _ in range(OAUTH_MAX_PENDING_SESSIONS + 2):
                with self.assertRaises(ProviderVaultError):
                    mgr_err.start_session('openrouter_free', callback_port=8000)
        # Após restaurar o cofre, todos os 8 slots continuam disponíveis
        for _ in range(OAUTH_MAX_PENDING_SESSIONS):
            created = mgr_err.start_session('openrouter_free', callback_port=8000)
            self.assertEqual(created['status'], 'PENDING')

        # 2. [R2 Achado 2] Troca em voo não sofre KeyError nem expiração prematura com avanço de TTL + >64 sessões retidas
        for upstream_status, expected_final_status, expected_http in (
            (200, 'COMPLETED', 200),
            (500, 'FAILED', 502),
        ):
            with self.subTest(upstream_status=upstream_status):
                entered = threading.Event()
                release = threading.Event()
                race_clock = [1000.0]

                class _SlowExchangeConn:
                    def __init__(self):
                        self.sock = None

                    def request(self, method, path, body=None, headers=None):
                        entered.set()
                        release.wait(timeout=5.0)

                    def getresponse(self):
                        body = json.dumps({'key': 'SK_OR_RACE_ISSUED_12345678'}).encode()
                        return _FakeModelResponse(upstream_status, body)

                    def close(self):
                        pass

                mgr = OpenRouterOAuthManager(
                    provider_store=store,
                    connection_factory=lambda: _SlowExchangeConn(),
                    clock=lambda: race_clock[0],
                )
                first = mgr.start_session('openrouter_free', callback_port=8000)
                first_state = urlsplit(parse_qs(urlsplit(first['authorize_url']).query)['callback_url'][0]).path.rsplit('/', 1)[1]

                outcome_holder: list[tuple[int, str, str]] = []
                exc_holder: list[BaseException] = []

                def _run_cb():
                    try:
                        outcome_holder.append(mgr.complete_callback(first_state, code='AUTH_IN_FLIGHT_1234'))
                    except BaseException as exc:  # pragma: no cover
                        exc_holder.append(exc)

                t = threading.Thread(target=_run_cb)
                t.start()
                self.assertTrue(entered.wait(timeout=5.0))

                # Avança relógio > TTL (300s) e cria/expira > 64 sessões para forçar expiração + pruning concorrente
                for batch in range(10):
                    race_clock[0] += 350.0
                    for _ in range(7):
                        mgr.start_session('openrouter', callback_port=8000)
                race_clock[0] += 350.0
                mid_poll = mgr.get_session('openrouter_free', first['session_id'])
                self.assertEqual(mid_poll['status'], 'PENDING')
                self.assertGreaterEqual(len(mgr._sessions), OAUTH_MAX_RETAINED_SESSIONS)

                release.set()
                t.join(timeout=5.0)
                self.assertEqual(exc_holder, [])
                self.assertEqual(len(outcome_holder), 1)
                self.assertEqual(outcome_holder[0][0], expected_http)

                after_poll = mgr.get_session('openrouter_free', first['session_id'])
                self.assertEqual(after_poll['status'], expected_final_status)
                self.assertFalse(mgr._sessions[first['session_id']]['in_flight'])


    def test_legacy_unmetered_cost_can_be_read_revoked_and_cleared(self):
        store = ProviderCredentialStore(self.root / 'legacy-unmetered-budget')
        store.configure_provider('openai', {'api_key': 'MARCADOR_V1_123', 'allow_paid_usage': True})
        vault_path = store.root / PROVIDER_VAULT_FILENAME
        legacy = json.loads(vault_path.read_text(encoding='utf-8'))
        legacy['providers']['openai']['max_cost_usd_per_run'] = 2.0
        vault_path.write_text(json.dumps(legacy), encoding='utf-8')

        self.assertEqual(store.get_provider('openai')['budget']['max_cost_usd_per_run'], 2.0)
        with self.assertRaises(ProviderVaultError) as denial:
            store.runtime_budget('openai')
        self.assertEqual(denial.exception.reason_code, 'PROVIDER_COST_LIMIT_UNSUPPORTED')
        store.configure_provider('openai', {'allow_paid_usage': False})
        self.assertIsNone(store.secret_resolver('openai')())
        store.configure_provider('openai', {'max_cost_usd_per_run': None})
        self.assertIsNone(store.runtime_budget('openai')['max_cost_usd_per_run'])

    def test_oauth_exchange_respects_newer_provider_configuration(self):
        from urllib.parse import parse_qs, urlsplit
        from udh.web.routes_providers import OpenRouterOAuthManager

        store = ProviderCredentialStore(self.root / 'oauth-revocation-vault')
        operator = ProviderCredentialStore(store.root)
        for change in ('disable', 'delete', 'replace'):
            with self.subTest(change=change):
                store.configure_provider('openrouter', {
                    'api_key': 'MARCADOR_ANTERIOR_123', 'enabled': True, 'allow_paid_usage': True,
                })

                class Exchange:
                    sock = None

                    def request(self, *args, **kwargs):
                        if change == 'disable':
                            operator.configure_provider('openrouter', {'allow_paid_usage': False})
                        else:
                            operator.delete_provider('openrouter')
                            if change == 'replace':
                                operator.configure_provider('openrouter', {
                                    'api_key': 'MARCADOR_NOVO_123', 'allow_paid_usage': False,
                                })

                    def getresponse(self):
                        return _FakeModelResponse(200, b'{"key":"MARCADOR_OAUTH_123"}')

                    def close(self):
                        pass

                manager = OpenRouterOAuthManager(provider_store=store, connection_factory=Exchange)
                started = manager.start_session('openrouter', callback_port=8000, confirm_paid_usage=True)
                callback = parse_qs(urlsplit(started['authorize_url']).query)['callback_url'][0]
                state = urlsplit(callback).path.rsplit('/', 1)[1]
                status, reason, _ = manager.complete_callback(state, code='CODIGO_LOCAL_DE_TESTE')
                self.assertEqual((status, reason), (409, 'OAUTH_PROVIDER_CHANGED'))
                self.assertEqual(manager.get_session('openrouter', started['session_id'])['status'], 'FAILED')
                self.assertIsNone(store.secret_resolver('openrouter')())
                provider = store.get_provider('openrouter')
                self.assertEqual(provider['configured'], change != 'delete')
                if change != 'delete':
                    self.assertEqual(provider['auth_mode'], 'api_key')


if __name__ == '__main__':
    unittest.main()
