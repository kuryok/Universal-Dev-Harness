"""Cofre local seguro de provedores e credenciais (B1.5, §21.2, Change 9 T3 C9-03 + Change 2).

Segregação estrita fora do SQLite, workspace e Git (0700/0600, O_NOFOLLOW, escrita atômica),
suportando os 7 provedores oficiais do InferenceGateway (local, cloud_free e cloud_paid).
100% Python 3 stdlib; redação estrita DEF-04 sem expor segredos em texto claro.
"""
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import threading
import time

from ..core.domain import CoreError
from ..core.explanations import make_explanation
from .gateway import (
    ANTHROPIC_API_VERSION,
    ANTHROPIC_HOST,
    ANTHROPIC_MODELS_PATH,
    COST_METERED_BACKENDS,
    GEMINI_HOST,
    GEMINI_MODELS_PATH,
    OPENAI_HOST,
    OPENAI_MODELS_PATH,
    OPENCODE_ZEN_HOST,
    OPENCODE_ZEN_MODELS_PATH,
    OPENCODE_ZEN_PUBLIC_TOKEN,
    OPENROUTER_HOST,
    OPENROUTER_MODELS_PATH,
    SecretWindowScanner,
    _abort_http_connection,
    _is_zero_decimal,
)

FREE_PROVIDER_IDS = ('local_discovery', 'openrouter_free', 'opencode_zen_free')
PAID_PROVIDER_IDS = ('openrouter', 'openai', 'anthropic', 'gemini')
VALID_PROVIDER_IDS = (*FREE_PROVIDER_IDS, *PAID_PROVIDER_IDS)
CLOUD_PROVIDER_IDS = ('openrouter_free', 'opencode_zen_free', *PAID_PROVIDER_IDS)
OAUTH_PKCE_PROVIDER_IDS = ('openrouter_free', 'openrouter')
_NO_OAUTH_REVISION_CHECK = object()
VALID_PROVIDER_AVAILABILITY = ('NOT_CONFIGURED', 'UNVERIFIED', 'AVAILABLE', 'INDISPONÍVEL')
VALID_AUTH_MODES = ('none', 'public', 'api_key', 'oauth_pkce')
PROVIDER_VAULT_FILENAME = 'providers.v1.json'
PROVIDER_VAULT_SCHEMA_VERSION = 1
MAX_VAULT_BYTES = 65536
MAX_PROVIDER_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_SAMPLE_MODELS = 50
MAX_ERROR_TEXT_CHARS = 500
DEFAULT_LOCAL_DISCOVERY_PORT = 11434
DEFAULT_TEST_TIMEOUT_SECONDS = 5.0
DEFAULT_PAID_MAX_CALLS = 16
DEFAULT_PAID_MAX_OUTPUT_TOKENS = 4096
DEFAULT_PAID_MAX_TOTAL_TOKENS = 200000
DEFAULT_OPENROUTER_MAX_COST_USD = 1.0
SECRET_RE = re.compile(r'^[A-Za-z0-9._~+/-]{8,1024}=*$')
MODEL_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$')

_PAID_ALLOWED_CONFIG_KEYS = frozenset({
    'api_key',
    'default_model',
    'enabled',
    'allow_paid_usage',
    'max_calls_per_run',
    'max_output_tokens',
    'max_total_tokens_per_run',
    'max_cost_usd_per_run',
})

_PROVIDER_META = {
    'local_discovery': {
        'label': 'Descoberta Local (Ollama loopback)',
        'mode': 'local',
        'host': '127.0.0.1',
        'models_path': '/v1/models',
        'oauth_supported': False,
        'allowed_config_keys': frozenset({'port', 'default_model', 'enabled'}),
    },
    'openrouter_free': {
        'label': 'OpenRouter Free',
        'mode': 'cloud_free',
        'host': OPENROUTER_HOST,
        'models_path': OPENROUTER_MODELS_PATH,
        'oauth_supported': True,
        'allowed_config_keys': frozenset({'api_key', 'default_model', 'enabled'}),
    },
    'opencode_zen_free': {
        'label': 'OpenCode Zen Free',
        'mode': 'cloud_free',
        'host': OPENCODE_ZEN_HOST,
        'models_path': OPENCODE_ZEN_MODELS_PATH,
        'oauth_supported': False,
        'allowed_config_keys': frozenset({'api_key', 'use_public_token', 'default_model', 'enabled'}),
    },
    'openrouter': {
        'label': 'OpenRouter',
        'mode': 'cloud_paid',
        'host': OPENROUTER_HOST,
        'models_path': OPENROUTER_MODELS_PATH,
        'oauth_supported': True,
        'allowed_config_keys': _PAID_ALLOWED_CONFIG_KEYS,
    },
    'openai': {
        'label': 'OpenAI',
        'mode': 'cloud_paid',
        'host': OPENAI_HOST,
        'models_path': OPENAI_MODELS_PATH,
        'oauth_supported': False,
        'allowed_config_keys': _PAID_ALLOWED_CONFIG_KEYS,
    },
    'anthropic': {
        'label': 'Anthropic',
        'mode': 'cloud_paid',
        'host': ANTHROPIC_HOST,
        'models_path': ANTHROPIC_MODELS_PATH,
        'oauth_supported': False,
        'allowed_config_keys': _PAID_ALLOWED_CONFIG_KEYS,
    },
    'gemini': {
        'label': 'Google Gemini',
        'mode': 'cloud_paid',
        'host': GEMINI_HOST,
        'models_path': GEMINI_MODELS_PATH,
        'oauth_supported': False,
        'allowed_config_keys': _PAID_ALLOWED_CONFIG_KEYS,
    },
}


class ProviderNotFoundError(CoreError):
    """Provedor desconhecido ou fora da lista suportada (HTTP 404 PROVIDER_NOT_FOUND)."""


class ProviderVaultError(CoreError):
    """Violação de segurança física ou integridade do cofre de credenciais."""

    def __init__(self, message: str, *, reason_code: str, status_code: int = 403):
        super().__init__(message)
        self.reason_code = reason_code
        self.status_code = status_code


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _sanitize_text(text: str, *, redact_tokens: Sequence[str] = ()) -> str:
    cleaned = ''.join(ch for ch in (text or '') if not (ord(ch) < 0x20 or ord(ch) == 0x7F))
    for token in redact_tokens:
        if isinstance(token, str) and token:
            cleaned = cleaned.replace(token, '[REDACTED]')
    return cleaned[:MAX_ERROR_TEXT_CHARS]


def _strict_vault_json_loads(raw_text: str) -> dict:
    def _reject_non_finite(token: str):
        raise ProviderVaultError(
            f'Constante JSON não finita no cofre de credenciais: {token}.',
            reason_code='PROVIDER_VAULT_CORRUPT',
            status_code=409,
        )

    def _no_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict:
        obj: dict = {}
        for key, val in pairs:
            if key in obj:
                raise ProviderVaultError(
                    'Chave JSON duplicada no cofre de credenciais.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            obj[key] = val
        return obj

    try:
        parsed = json.loads(
            raw_text,
            parse_constant=_reject_non_finite,
            object_pairs_hook=_no_duplicate_pairs,
        )
    except ProviderVaultError:
        raise
    except ValueError as error:
        raise ProviderVaultError(
            'Arquivo do cofre de credenciais contém JSON inválido.',
            reason_code='PROVIDER_VAULT_CORRUPT',
            status_code=409,
        ) from error
    if (not isinstance(parsed, dict)
            or parsed.get('schema_version') != PROVIDER_VAULT_SCHEMA_VERSION
            or not isinstance(parsed.get('providers'), dict)):
        raise ProviderVaultError(
            'Estrutura do cofre de credenciais incompatível ou corrompida.',
            reason_code='PROVIDER_VAULT_CORRUPT',
            status_code=409,
        )
    revisions = parsed.get('oauth_revisions', {})
    if (not isinstance(revisions, dict)
            or any(pid not in OAUTH_PKCE_PROVIDER_IDS or not isinstance(revision, str)
                   or not re.fullmatch(r'[0-9a-f]{32}', revision) for pid, revision in revisions.items())):
        raise ProviderVaultError(
            'Revisões OAuth inválidas no cofre.',
            reason_code='PROVIDER_VAULT_CORRUPT',
            status_code=409,
        )
    return parsed


def default_credentials_dir() -> Path:
    """Retorna diretório padrão isolado de credenciais fora do workspace/Git/SQLite."""
    xdg = os.environ.get('XDG_CONFIG_HOME', '').strip()
    if xdg:
        return Path(xdg) / 'udh' / 'credentials'
    return Path.home() / '.config' / 'udh' / 'credentials'


def _require_valid_provider_id(provider_id) -> str:
    if not isinstance(provider_id, str) or provider_id not in VALID_PROVIDER_IDS:
        raise ProviderNotFoundError(
            f'Provedor não suportado; use apenas {", ".join(VALID_PROVIDER_IDS)}.'
        )
    return provider_id


def _normalize_model_id(provider_id: str, model_id: str) -> str:
    if provider_id == 'gemini' and model_id.startswith('models/'):
        return model_id[len('models/'):]
    return model_id


def _validate_model_id(provider_id: str, model_id, *, field: str = 'Modelo') -> str:
    if not isinstance(model_id, str):
        raise CoreError(f'{field} inválido (esperado identificador ASCII curto sem espaços).')
    normalized = _normalize_model_id(provider_id, model_id)
    if not MODEL_ID_RE.fullmatch(normalized):
        raise CoreError(f'{field} inválido (esperado identificador ASCII curto sem espaços).')
    if provider_id == 'openrouter_free' and not normalized.endswith(':free'):
        raise CoreError(f'{field} do OpenRouter exige modelo gratuito com sufixo :free.')
    if provider_id == 'opencode_zen_free' and not normalized.endswith('-free'):
        raise CoreError(f'{field} do OpenCode Zen exige modelo gratuito com sufixo -free.')
    return normalized


def _default_paid_budget(provider_id: str) -> dict:
    return {
        'max_calls_per_run': DEFAULT_PAID_MAX_CALLS,
        'max_output_tokens': DEFAULT_PAID_MAX_OUTPUT_TOKENS,
        'max_total_tokens_per_run': DEFAULT_PAID_MAX_TOTAL_TOKENS,
        'max_cost_usd_per_run': DEFAULT_OPENROUTER_MAX_COST_USD if provider_id == 'openrouter' else None,
    }


def _validate_budget_int(value, *, low: int, high: int, field: str, for_vault: bool = False) -> int:
    if type(value) is not int or not (low <= value <= high):
        if for_vault:
            raise ProviderVaultError(
                f'{field} inválido no cofre de credenciais.',
                reason_code='PROVIDER_VAULT_CORRUPT',
                status_code=409,
            )
        raise CoreError(f'{field} deve ser inteiro entre {low} e {high}.')
    return value


def _validate_budget_cost(value, *, field: str = 'max_cost_usd_per_run', for_vault: bool = False) -> float | None:
    if value is None:
        return None
    if (isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not (0.01 <= float(value) <= 25.0)):
        if for_vault:
            raise ProviderVaultError(
                f'{field} inválido no cofre de credenciais.',
                reason_code='PROVIDER_VAULT_CORRUPT',
                status_code=409,
            )
        raise CoreError(f'{field} deve ser null ou número finito entre 0.01 e 25.0.')
    return float(value)


def _extract_paid_budget(provider_id: str, entry: Mapping[str, object] | None, *, for_vault: bool = False) -> dict:
    defaults = _default_paid_budget(provider_id)
    if entry is None:
        return defaults
    return {
        'max_calls_per_run': _validate_budget_int(
            entry.get('max_calls_per_run', defaults['max_calls_per_run']),
            low=1, high=64, field='max_calls_per_run', for_vault=for_vault,
        ),
        'max_output_tokens': _validate_budget_int(
            entry.get('max_output_tokens', defaults['max_output_tokens']),
            low=64, high=16384, field='max_output_tokens', for_vault=for_vault,
        ),
        'max_total_tokens_per_run': _validate_budget_int(
            entry.get('max_total_tokens_per_run', defaults['max_total_tokens_per_run']),
            low=1000, high=1000000, field='max_total_tokens_per_run', for_vault=for_vault,
        ),
        'max_cost_usd_per_run': _validate_budget_cost(
            entry.get('max_cost_usd_per_run', defaults['max_cost_usd_per_run']),
            field='max_cost_usd_per_run', for_vault=for_vault,
        ),
    }


def _path_has_forbidden_location(candidate: Path, resolved_forbidden: tuple[Path, ...]) -> bool:
    if '.git' in candidate.parts:
        return True
    for forbidden in resolved_forbidden:
        if candidate == forbidden or candidate.is_relative_to(forbidden):
            return True
    return False


def _deepest_existing_ancestor(path: Path) -> Path:
    cur = path
    while not os.path.lexists(cur):
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return cur


def _map_open_error(error: OSError, label: str) -> ProviderVaultError:
    if error.errno in (errno.ELOOP, errno.ENOTDIR):
        return ProviderVaultError(
            f'Symlink ou caminho inválido proibido em {label}.',
            reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
            status_code=403,
        )
    if error.errno in (errno.EACCES, errno.EPERM):
        return ProviderVaultError(
            f'Permissões inseguras ou acesso recusado em {label}.',
            reason_code='PROVIDER_VAULT_INSECURE_PERMISSIONS',
            status_code=403,
        )
    return ProviderVaultError(
        f'Falha de integridade ou E/S ao acessar {label}.',
        reason_code='PROVIDER_VAULT_CORRUPT',
        status_code=409,
    )


def _diagnostic_explanation(reason_code: str, detail: str) -> dict:
    category = 'POLICY_VIOLATION' if reason_code == 'SECRET_ECHO_BLOCKED' else 'FUNCTIONAL_FAILURE'
    next_actions = {
        'PROVIDER_NOT_CONFIGURED': 'Configure este provedor antes de executar o teste de conectividade.',
        'PROVIDER_DISABLED': 'Habilite o provedor na configuração para permitir uso e diagnóstico.',
        'PROVIDER_SECRET_MISSING': 'Informe uma chave de API válida para este provedor.',
        'PROVIDER_AUTH_FAILED': 'Verifique se a chave informada é válida e possui permissão no provedor.',
        'PROVIDER_TIMEOUT': 'Verifique conectividade local/upstream e tente novamente.',
        'PROVIDER_UNREACHABLE': 'Verifique se o serviço local ou endpoint do provedor está acessível.',
        'SECRET_ECHO_BLOCKED': 'A resposta do endpoint ecoou o segredo configurado e foi bloqueada.',
    }
    return make_explanation(
        category=category,
        reason_code=reason_code,
        what_happened=detail,
        why_it_matters='Um provedor indisponível ou mal configurado não pode ser autorizado sem evidência.',
        what_was_verified=f'Diagnóstico determinístico de provedor retornou {reason_code}.',
        safe_next_action=next_actions.get(reason_code, 'Revise a configuração do provedor e repita o teste.'),
        severity='error' if category == 'POLICY_VIOLATION' else 'warning',
    )


class ProviderCredentialStore:
    """Cofre local seguro de provedores e credenciais fora do SQLite/workspace/Git."""

    def __init__(
        self,
        root_dir: str | Path | None = None,
        *,
        forbidden_roots: Sequence[str | Path] = (),
    ):
        if root_dir is None:
            raw_path = default_credentials_dir()
        elif isinstance(root_dir, Path):
            if not str(root_dir).strip():
                raise CoreError('Diretório do cofre de credenciais não pode ser vazio.')
            raw_path = root_dir
        elif isinstance(root_dir, str):
            if not root_dir.strip():
                raise CoreError('Diretório do cofre de credenciais não pode ser vazio.')
            raw_path = Path(root_dir)
        else:
            raise CoreError('Diretório do cofre de credenciais inválido.')

        expanded = Path(os.path.abspath(raw_path.expanduser()))
        resolved_forbidden: list[Path] = []
        for item in forbidden_roots:
            if not isinstance(item, (str, Path)) or not str(item).strip():
                raise CoreError('forbidden_roots deve conter caminhos válidos.')
            resolved_forbidden.append(Path(item).expanduser().resolve())
        self._forbidden_roots = tuple(resolved_forbidden)
        self.root = expanded
        self._lock = threading.RLock()
        self._assert_safe_location()

    def _assert_safe_location(self) -> None:
        if _path_has_forbidden_location(self.root, self._forbidden_roots):
            raise ProviderVaultError(
                'Diretório de credenciais proibido dentro do workspace ou diretório .git.',
                reason_code='PROVIDER_VAULT_PATH_FORBIDDEN',
                status_code=403,
            )
        ancestor = _deepest_existing_ancestor(self.root)
        try:
            resolved_ancestor = ancestor.resolve()
        except OSError as error:
            raise _map_open_error(error, 'ancestral do cofre') from error
        if _path_has_forbidden_location(resolved_ancestor, self._forbidden_roots):
            raise ProviderVaultError(
                'Ancestral resolvido do cofre reside dentro de raiz proibida ou .git.',
                reason_code='PROVIDER_VAULT_PATH_FORBIDDEN',
                status_code=403,
            )

    def _check_no_symlink_components(self, *, stop_before_root: bool = False) -> None:
        # Percorre os prefixos existentes sem seguir symlinks (rejeita symlink em raiz ou pais).
        parts = self.root.parts
        limit = len(parts) - 1 if stop_before_root else len(parts)
        cur = Path(parts[0])
        for seg in parts[1:limit]:
            cur = cur / seg
            if os.path.lexists(cur):
                try:
                    st = os.lstat(cur)
                except OSError as error:
                    raise _map_open_error(error, 'cofre de credenciais') from error
                if stat.S_ISLNK(st.st_mode):
                    raise ProviderVaultError(
                        f'Symlink proibido no caminho do cofre: {cur.name}.',
                        reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                        status_code=403,
                    )

    def _validate_dir_stat(self, st: os.stat_result) -> None:
        if not stat.S_ISDIR(st.st_mode):
            raise ProviderVaultError(
                'Caminho do cofre deve ser um diretório.',
                reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                status_code=403,
            )
        if hasattr(os, 'getuid') and st.st_uid != os.getuid():
            raise ProviderVaultError(
                'Proprietário do diretório do cofre diverge do usuário atual.',
                reason_code='PROVIDER_VAULT_OWNER_MISMATCH',
                status_code=403,
            )
        if os.name == 'posix' and (stat.S_IMODE(st.st_mode) & 0o077) != 0:
            raise ProviderVaultError(
                'Diretório do cofre possui permissões inseguras (exige 0700).',
                reason_code='PROVIDER_VAULT_INSECURE_PERMISSIONS',
                status_code=403,
            )

    def _validate_file_stat(self, st: os.stat_result) -> None:
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ProviderVaultError(
                'Arquivo do cofre deve ser regular sem symlinks ou hardlinks extras.',
                reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                status_code=403,
            )
        if hasattr(os, 'getuid') and st.st_uid != os.getuid():
            raise ProviderVaultError(
                'Proprietário do arquivo do cofre diverge do usuário atual.',
                reason_code='PROVIDER_VAULT_OWNER_MISMATCH',
                status_code=403,
            )
        if os.name == 'posix' and (stat.S_IMODE(st.st_mode) & 0o077) != 0:
            raise ProviderVaultError(
                'Arquivo do cofre possui permissões inseguras (exige 0600).',
                reason_code='PROVIDER_VAULT_INSECURE_PERMISSIONS',
                status_code=403,
            )
        if st.st_size > MAX_VAULT_BYTES:
            raise ProviderVaultError(
                'Arquivo do cofre excede o limite de 64 KiB.',
                reason_code='PROVIDER_VAULT_TOO_LARGE',
                status_code=409,
            )

    def has_vault_on_disk(self) -> bool:
        """Retorna True se o caminho do cofre existir no disco (inclui symlinks plantados)."""
        return os.path.lexists(self.root)

    def _open_existing_dir_fd(self) -> int:
        self._assert_safe_location()
        self._check_no_symlink_components()
        flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(self.root, flags)
        except OSError as error:
            raise _map_open_error(error, 'diretório do cofre') from error
        try:
            st = os.fstat(fd)
            self._validate_dir_stat(st)
            resolved = self.root.resolve()
            if _path_has_forbidden_location(resolved, self._forbidden_roots):
                raise ProviderVaultError(
                    'Diretório resolvido do cofre reside dentro de local proibido.',
                    reason_code='PROVIDER_VAULT_PATH_FORBIDDEN',
                    status_code=403,
                )
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _ensure_dir_fd(self) -> int:
        self._assert_safe_location()
        self._check_no_symlink_components()
        if not os.path.lexists(self.root):
            # Cria pais ausentes com 0700 validando cada passo antes de criar a raiz.
            anchor = _deepest_existing_ancestor(self.root)
            rel_parts = self.root.relative_to(anchor).parts
            cur = anchor
            for part in rel_parts:
                cur = cur / part
                try:
                    if not os.path.lexists(cur):
                        os.mkdir(cur, mode=0o700)
                        if os.name == 'posix':
                            os.chmod(cur, 0o700)
                    else:
                        st = os.lstat(cur)
                        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                            raise ProviderVaultError(
                                f'Entrada não-diretório ou symlink no caminho do cofre: {cur.name}.',
                                reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                                status_code=403,
                            )
                except OSError as error:
                    raise _map_open_error(error, 'diretório do cofre') from error
        return self._open_existing_dir_fd()

    def _read_vault_locked(self) -> tuple[dict, bool]:
        """Lê cofre existente em modo somente leitura; retorna ({schema_version, providers}, existed_on_disk)."""
        self._assert_safe_location()
        self._check_no_symlink_components(stop_before_root=True)
        if not os.path.lexists(self.root):
            return {'schema_version': PROVIDER_VAULT_SCHEMA_VERSION, 'providers': {}}, False
        dir_fd = self._open_existing_dir_fd()
        try:
            if hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY'):
                try:
                    st_entry = os.stat(PROVIDER_VAULT_FILENAME, dir_fd=dir_fd, follow_symlinks=False)
                except FileNotFoundError:
                    return {'schema_version': PROVIDER_VAULT_SCHEMA_VERSION, 'providers': {}}, False
                except OSError as error:
                    raise _map_open_error(error, PROVIDER_VAULT_FILENAME) from error
                if stat.S_ISLNK(st_entry.st_mode):
                    raise ProviderVaultError(
                        'Symlink proibido no arquivo do cofre.',
                        reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                        status_code=403,
                    )
                try:
                    file_fd = os.open(
                        PROVIDER_VAULT_FILENAME,
                        os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0),
                        dir_fd=dir_fd,
                    )
                except FileNotFoundError:
                    return {'schema_version': PROVIDER_VAULT_SCHEMA_VERSION, 'providers': {}}, False
                except OSError as error:
                    raise _map_open_error(error, PROVIDER_VAULT_FILENAME) from error
            else:
                target = self.root / PROVIDER_VAULT_FILENAME
                if not os.path.lexists(target):
                    return {'schema_version': PROVIDER_VAULT_SCHEMA_VERSION, 'providers': {}}, False
                st_entry = os.lstat(target)
                if stat.S_ISLNK(st_entry.st_mode):
                    raise ProviderVaultError(
                        'Symlink proibido no arquivo do cofre.',
                        reason_code='PROVIDER_VAULT_SYMLINK_FORBIDDEN',
                        status_code=403,
                    )
                try:
                    file_fd = os.open(target, os.O_RDONLY)
                except OSError as error:
                    raise _map_open_error(error, PROVIDER_VAULT_FILENAME) from error

            with os.fdopen(file_fd, 'rb') as stream:
                st = os.fstat(stream.fileno())
                self._validate_file_stat(st)
                raw = stream.read(MAX_VAULT_BYTES + 1)
                if len(raw) > MAX_VAULT_BYTES:
                    raise ProviderVaultError(
                        'Arquivo do cofre excede o limite de 64 KiB.',
                        reason_code='PROVIDER_VAULT_TOO_LARGE',
                        status_code=409,
                    )
        finally:
            os.close(dir_fd)

        try:
            decoded = raw.decode('utf-8')
        except UnicodeDecodeError as error:
            raise ProviderVaultError(
                'Cofre de credenciais não é UTF-8 válido.',
                reason_code='PROVIDER_VAULT_CORRUPT',
                status_code=409,
            ) from error
        parsed = _strict_vault_json_loads(decoded)
        self._validate_vault_entries(parsed['providers'])
        return parsed, True

    @staticmethod
    def _validate_vault_entries(providers_map: dict) -> None:
        for pid, entry in providers_map.items():
            if pid not in VALID_PROVIDER_IDS or not isinstance(entry, dict):
                raise ProviderVaultError(
                    'Entrada de provedor inválida no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            auth_mode = entry.get('auth_mode')
            if auth_mode not in VALID_AUTH_MODES:
                raise ProviderVaultError(
                    'auth_mode inválido no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            if entry.get('availability') not in VALID_PROVIDER_AVAILABILITY:
                raise ProviderVaultError(
                    'availability inválida no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            if type(entry.get('enabled')) is not bool:
                raise ProviderVaultError(
                    'enabled inválido no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            updated_at = entry.get('updated_at')
            if not isinstance(updated_at, str) or not updated_at.strip():
                raise ProviderVaultError(
                    'updated_at inválido no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            if entry.get('default_model') is not None and not isinstance(entry.get('default_model'), str):
                raise ProviderVaultError(
                    'default_model inválido no cofre.',
                    reason_code='PROVIDER_VAULT_CORRUPT',
                    status_code=409,
                )
            if pid == 'local_discovery':
                port = entry.get('port')
                if auth_mode != 'none' or type(port) is not int or not (1 <= port <= 65535):
                    raise ProviderVaultError(
                        'Configuração de local_discovery inválida no cofre.',
                        reason_code='PROVIDER_VAULT_CORRUPT',
                        status_code=409,
                    )
            elif pid == 'openrouter_free':
                if auth_mode not in ('api_key', 'oauth_pkce'):
                    raise ProviderVaultError(
                        'auth_mode inválido para openrouter_free no cofre.',
                        reason_code='PROVIDER_VAULT_CORRUPT',
                        status_code=409,
                    )
            elif pid == 'opencode_zen_free':
                if auth_mode not in ('public', 'api_key'):
                    raise ProviderVaultError(
                        'auth_mode inválido para opencode_zen_free no cofre.',
                        reason_code='PROVIDER_VAULT_CORRUPT',
                        status_code=409,
                    )
            elif pid in PAID_PROVIDER_IDS:
                allowed_modes = ('api_key', 'oauth_pkce') if pid == 'openrouter' else ('api_key',)
                if auth_mode not in allowed_modes:
                    raise ProviderVaultError(
                        f'auth_mode inválido para {pid} no cofre.',
                        reason_code='PROVIDER_VAULT_CORRUPT',
                        status_code=409,
                    )
                if 'allow_paid_usage' in entry and type(entry.get('allow_paid_usage')) is not bool:
                    raise ProviderVaultError(
                        f'allow_paid_usage inválido para {pid} no cofre.',
                        reason_code='PROVIDER_VAULT_CORRUPT',
                        status_code=409,
                    )
                _extract_paid_budget(pid, entry, for_vault=True)

    @contextmanager
    def _mutation(self, *, create: bool = True):
        with self._lock:
            self._assert_safe_location()
            self._check_no_symlink_components(stop_before_root=True)
            if not create and not os.path.lexists(self.root):
                yield False
                return
            if os.name != 'posix':
                yield True
                return
            import fcntl

            fd = self._ensure_dir_fd() if create else self._open_existing_dir_fd()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield True
            finally:
                os.close(fd)

    @staticmethod
    def _advance_oauth_revision(vault: dict, provider_id: str) -> None:
        if provider_id in OAUTH_PKCE_PROVIDER_IDS:
            vault.setdefault('oauth_revisions', {})[provider_id] = secrets.token_hex(16)

    def _write_vault_locked(self, data: dict) -> None:
        payload = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(payload) > MAX_VAULT_BYTES:
            raise ProviderVaultError(
                'Cofre excede o limite máximo de 64 KiB.',
                reason_code='PROVIDER_VAULT_TOO_LARGE',
                status_code=409,
            )
        dir_fd = self._ensure_dir_fd()
        tmp_name = f'.tmp-providers-{os.getpid()}-{secrets.token_hex(6)}.json'
        use_dir_fd = hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY')
        try:
            open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
            try:
                if use_dir_fd:
                    fd = os.open(tmp_name, open_flags, 0o600, dir_fd=dir_fd)
                else:
                    fd = os.open(self.root / tmp_name, open_flags, 0o600)
            except OSError as error:
                raise _map_open_error(error, 'arquivo temporário do cofre') from error
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(payload)
                    stream.flush()
                    if os.name == 'posix':
                        os.fchmod(stream.fileno(), 0o600)
                    os.fsync(stream.fileno())
                if use_dir_fd:
                    os.replace(tmp_name, PROVIDER_VAULT_FILENAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                else:
                    os.replace(self.root / tmp_name, self.root / PROVIDER_VAULT_FILENAME)
                if os.name == 'posix':
                    os.fsync(dir_fd)
            except OSError as error:
                raise _map_open_error(error, PROVIDER_VAULT_FILENAME) from error
            finally:
                try:
                    if use_dir_fd:
                        os.unlink(tmp_name, dir_fd=dir_fd)
                    else:
                        os.unlink(self.root / tmp_name)
                except OSError:
                    pass
        finally:
            os.close(dir_fd)

    # ------------------------------------------------------------------ projeção segura

    @staticmethod
    def _public_status(provider_id: str, entry: dict | None) -> dict:
        meta = _PROVIDER_META[provider_id]
        is_paid = provider_id in PAID_PROVIDER_IDS
        if entry is None:
            return {
                'provider_id': provider_id,
                'label': meta['label'],
                'mode': meta['mode'],
                'host': meta['host'],
                'configured': False,
                'enabled': False,
                'auth_mode': 'none',
                'has_secret': False,
                'port': DEFAULT_LOCAL_DISCOVERY_PORT if provider_id == 'local_discovery' else None,
                'default_model': None,
                'availability': 'NOT_CONFIGURED',
                'updated_at': None,
                'last_tested_at': None,
                'last_reason_code': None,
                'last_verified_models_count': None,
                'oauth_supported': bool(meta['oauth_supported']),
                'allow_paid_usage': False,
                'budget': _default_paid_budget(provider_id) if is_paid else None,
            }
        auth_mode = entry['auth_mode']
        api_key = entry.get('api_key')
        has_secret = (auth_mode in ('api_key', 'oauth_pkce')) and isinstance(api_key, str) and bool(api_key)
        return {
            'provider_id': provider_id,
            'label': meta['label'],
            'mode': meta['mode'],
            'host': meta['host'],
            'configured': True,
            'enabled': bool(entry.get('enabled', True)),
            'auth_mode': auth_mode,
            'has_secret': has_secret,
            'port': entry.get('port') if provider_id == 'local_discovery' else None,
            'default_model': entry.get('default_model'),
            'availability': entry.get('availability', 'UNVERIFIED'),
            'updated_at': entry.get('updated_at'),
            'last_tested_at': entry.get('last_tested_at'),
            'last_reason_code': entry.get('last_reason_code'),
            'last_verified_models_count': entry.get('last_verified_models_count'),
            'oauth_supported': bool(meta['oauth_supported']),
            'allow_paid_usage': bool(entry.get('allow_paid_usage', False)) if is_paid else False,
            'budget': _extract_paid_budget(provider_id, entry, for_vault=True) if is_paid else None,
        }

    # ------------------------------------------------------------------ operações públicas

    def list_providers(self) -> list[dict]:
        with self._lock:
            vault, _ = self._read_vault_locked()
            entries = vault['providers']
            return [self._public_status(pid, entries.get(pid)) for pid in VALID_PROVIDER_IDS]

    def get_provider(self, provider_id: str) -> dict:
        pid = _require_valid_provider_id(provider_id)
        with self._lock:
            vault, _ = self._read_vault_locked()
            return self._public_status(pid, vault['providers'].get(pid))

    def oauth_configuration(self, provider_id: str) -> tuple[dict, str | None]:
        pid = _require_valid_provider_id(provider_id)
        with self._lock:
            vault, _ = self._read_vault_locked()
            return self._public_status(pid, vault['providers'].get(pid)), vault.get('oauth_revisions', {}).get(pid)

    def configure_provider(self, provider_id: str, config: Mapping[str, object]) -> dict:
        pid = _require_valid_provider_id(provider_id)
        if not isinstance(config, Mapping):
            raise CoreError('Configuração do provedor deve ser um objeto JSON.')
        allowed_keys = _PROVIDER_META[pid]['allowed_config_keys']
        unknown = sorted(set(config) - allowed_keys)
        if unknown:
            raise CoreError(f'Chaves não permitidas para {pid}: {", ".join(unknown)}.')
        if config.get('max_cost_usd_per_run') is not None and pid not in COST_METERED_BACKENDS:
            raise CoreError('Teto em USD exige um provedor com medição de custo verificável.')

        with self._mutation():
            vault, _ = self._read_vault_locked()
            existing = vault['providers'].get(pid)

            if 'enabled' in config:
                enabled = config['enabled']
                if type(enabled) is not bool:
                    raise CoreError('enabled deve ser booleano estrito.')
            else:
                enabled = bool(existing.get('enabled', True)) if existing is not None else True

            if 'default_model' in config:
                raw_model = config['default_model']
                default_model = (
                    None if raw_model is None else _validate_model_id(pid, raw_model, field='default_model')
                )
            else:
                default_model = existing.get('default_model') if existing is not None else None

            if pid == 'local_discovery':
                if 'port' in config:
                    port = config['port']
                    if type(port) is not int or not 1 <= port <= 65535:
                        raise CoreError('port de local_discovery deve ser inteiro entre 1 e 65535.')
                else:
                    port = int(existing.get('port', DEFAULT_LOCAL_DISCOVERY_PORT)) if existing else DEFAULT_LOCAL_DISCOVERY_PORT
                new_entry = {
                    'enabled': enabled,
                    'auth_mode': 'none',
                    'port': port,
                    'default_model': default_model,
                    'availability': 'UNVERIFIED',
                    'updated_at': _utc_now(),
                    'last_tested_at': None,
                    'last_reason_code': None,
                    'last_verified_models_count': None,
                }
            elif pid == 'openrouter_free':
                if 'api_key' in config:
                    api_key = config['api_key']
                    if not isinstance(api_key, str) or not SECRET_RE.fullmatch(api_key):
                        raise CoreError('api_key do OpenRouter ausente ou em formato inválido.')
                    auth_mode = 'api_key'
                elif existing is not None and isinstance(existing.get('api_key'), str) and existing['api_key']:
                    api_key = existing['api_key']
                    auth_mode = existing.get('auth_mode', 'api_key')
                else:
                    raise CoreError('api_key é obrigatória na configuração inicial do OpenRouter Free.')
                new_entry = {
                    'enabled': enabled,
                    'auth_mode': auth_mode,
                    'api_key': api_key,
                    'default_model': default_model,
                    'availability': 'UNVERIFIED',
                    'updated_at': _utc_now(),
                    'last_tested_at': None,
                    'last_reason_code': None,
                    'last_verified_models_count': None,
                }
            elif pid == 'opencode_zen_free':
                has_use_pub = 'use_public_token' in config
                has_api_key = 'api_key' in config
                if has_use_pub and type(config['use_public_token']) is not bool:
                    raise CoreError('use_public_token deve ser booleano estrito.')
                use_pub = config.get('use_public_token')
                if has_api_key:
                    api_key_in = config['api_key']
                    if not isinstance(api_key_in, str) or not SECRET_RE.fullmatch(api_key_in):
                        raise CoreError('api_key do OpenCode Zen inválida.')
                    if use_pub is True:
                        raise CoreError('Proibido informar api_key e use_public_token=true simultaneamente.')
                    auth_mode = 'api_key'
                    stored_secret: str | None = api_key_in
                elif use_pub is True:
                    auth_mode = 'public'
                    stored_secret = None
                elif use_pub is False:
                    if existing is not None and existing.get('auth_mode') == 'api_key' and existing.get('api_key'):
                        auth_mode = 'api_key'
                        stored_secret = existing['api_key']
                    else:
                        raise CoreError('use_public_token=false exige api_key pessoal configurada.')
                elif existing is not None:
                    auth_mode = existing['auth_mode']
                    stored_secret = existing.get('api_key')
                else:
                    raise CoreError('OpenCode Zen Free exige api_key pessoal ou use_public_token=true.')

                new_entry = {
                    'enabled': enabled,
                    'auth_mode': auth_mode,
                    'default_model': default_model,
                    'availability': 'UNVERIFIED',
                    'updated_at': _utc_now(),
                    'last_tested_at': None,
                    'last_reason_code': None,
                    'last_verified_models_count': None,
                }
                if stored_secret is not None:
                    new_entry['api_key'] = stored_secret
            else:  # cloud_paid: openrouter, openai, anthropic, gemini
                if 'api_key' in config:
                    api_key = config['api_key']
                    if not isinstance(api_key, str) or not SECRET_RE.fullmatch(api_key):
                        raise CoreError(f'api_key de {pid} ausente ou em formato inválido.')
                    auth_mode = 'api_key'
                elif existing is not None and isinstance(existing.get('api_key'), str) and existing['api_key']:
                    api_key = existing['api_key']
                    auth_mode = existing.get('auth_mode', 'api_key')
                else:
                    raise CoreError(f'api_key é obrigatória na configuração inicial de {pid}.')

                if 'allow_paid_usage' in config:
                    allow_paid_usage = config['allow_paid_usage']
                    if type(allow_paid_usage) is not bool:
                        raise CoreError('allow_paid_usage deve ser booleano estrito.')
                else:
                    allow_paid_usage = bool(existing.get('allow_paid_usage', False)) if existing is not None else False

                base_budget = _extract_paid_budget(pid, existing, for_vault=False)
                merged_budget_input = {
                    'max_calls_per_run': config['max_calls_per_run'] if 'max_calls_per_run' in config else base_budget['max_calls_per_run'],
                    'max_output_tokens': config['max_output_tokens'] if 'max_output_tokens' in config else base_budget['max_output_tokens'],
                    'max_total_tokens_per_run': (
                        config['max_total_tokens_per_run']
                        if 'max_total_tokens_per_run' in config
                        else base_budget['max_total_tokens_per_run']
                    ),
                    'max_cost_usd_per_run': (
                        config['max_cost_usd_per_run']
                        if 'max_cost_usd_per_run' in config
                        else base_budget['max_cost_usd_per_run']
                    ),
                }
                validated_budget = _extract_paid_budget(pid, merged_budget_input, for_vault=False)
                new_entry = {
                    'enabled': enabled,
                    'auth_mode': auth_mode,
                    'api_key': api_key,
                    'default_model': default_model,
                    'allow_paid_usage': allow_paid_usage,
                    **validated_budget,
                    'availability': 'UNVERIFIED',
                    'updated_at': _utc_now(),
                    'last_tested_at': None,
                    'last_reason_code': None,
                    'last_verified_models_count': None,
                }

            vault['providers'][pid] = new_entry
            self._advance_oauth_revision(vault, pid)
            self._write_vault_locked(vault)
            return self._public_status(pid, new_entry)

    def store_oauth_pkce_credential(
        self,
        provider_id: str,
        api_key: str,
        *,
        confirm_paid_usage: bool = False,
        expected_revision=_NO_OAUTH_REVISION_CHECK,
    ) -> dict:
        """Grava atomicamente (0600) chave emitida via OAuth 2.0 PKCE preservando default_model/orçamentos."""
        pid = _require_valid_provider_id(provider_id)
        if pid not in OAUTH_PKCE_PROVIDER_IDS:
            raise CoreError(f'OAuth PKCE não é suportado para {pid}.')
        if not isinstance(api_key, str) or not SECRET_RE.fullmatch(api_key):
            raise CoreError('Chave emitida por OAuth PKCE em formato inválido.')
        if type(confirm_paid_usage) is not bool:
            raise CoreError('confirm_paid_usage deve ser booleano estrito.')
        if pid == 'openrouter_free' and confirm_paid_usage:
            raise CoreError('confirm_paid_usage não é aceito para openrouter_free.')

        with self._mutation():
            vault, _ = self._read_vault_locked()
            if (expected_revision is not _NO_OAUTH_REVISION_CHECK
                    and vault.get('oauth_revisions', {}).get(pid) != expected_revision):
                raise ProviderVaultError(
                    'A configuração do provedor mudou durante a autorização. Inicie uma nova sessão.',
                    reason_code='OAUTH_PROVIDER_CHANGED',
                    status_code=409,
                )
            existing = vault['providers'].get(pid)
            default_model = existing.get('default_model') if existing is not None else None
            new_entry: dict = {
                'enabled': True,
                'auth_mode': 'oauth_pkce',
                'api_key': api_key,
                'default_model': default_model,
                'availability': 'UNVERIFIED',
                'updated_at': _utc_now(),
                'last_tested_at': None,
                'last_reason_code': None,
                'last_verified_models_count': None,
            }
            if pid == 'openrouter':
                prev_paid = bool(existing.get('allow_paid_usage', False)) if existing is not None else False
                new_entry['allow_paid_usage'] = True if confirm_paid_usage else prev_paid
                new_entry.update(_extract_paid_budget(pid, existing, for_vault=False))
            vault['providers'][pid] = new_entry
            self._advance_oauth_revision(vault, pid)
            self._write_vault_locked(vault)
            return self._public_status(pid, new_entry)

    def delete_provider(self, provider_id: str) -> dict:
        pid = _require_valid_provider_id(provider_id)
        with self._mutation(create=False) as available:
            if not available:
                return {'provider': self._public_status(pid, None), 'deleted': False}
            vault, existed_on_disk = self._read_vault_locked()
            if not existed_on_disk:
                return {'provider': self._public_status(pid, None), 'deleted': False}
            deleted = pid in vault['providers']
            if deleted:
                vault['providers'].pop(pid, None)
                self._advance_oauth_revision(vault, pid)
                self._write_vault_locked(vault)
            return {'provider': self._public_status(pid, None), 'deleted': deleted}

    def secret_resolver(self, provider_id: str) -> Callable[[], str | None]:
        """Retorna resolvedor dinâmico compatível com GatewayConfig.secret_resolver."""
        if provider_id not in CLOUD_PROVIDER_IDS:
            raise CoreError(
                f'secret_resolver aceita apenas provedores cloud: {", ".join(CLOUD_PROVIDER_IDS)}.'
            )

        def _resolve() -> str | None:
            with self._lock:
                vault, _ = self._read_vault_locked()
                entry = vault['providers'].get(provider_id)
                if not isinstance(entry, dict) or not entry.get('enabled', True):
                    return None
                if provider_id in PAID_PROVIDER_IDS and entry.get('allow_paid_usage') is not True:
                    return None
                if entry.get('auth_mode') == 'public' and provider_id == 'opencode_zen_free':
                    return OPENCODE_ZEN_PUBLIC_TOKEN
                if entry.get('auth_mode') in ('api_key', 'oauth_pkce'):
                    secret = entry.get('api_key')
                    return secret if isinstance(secret, str) and secret else None
                return None

        return _resolve

    def runtime_budget(self, provider_id: str) -> dict | None:
        """Retorna limites validados de orçamento para provedor pago configurado, ou None."""
        pid = _require_valid_provider_id(provider_id)
        if pid not in PAID_PROVIDER_IDS:
            return None
        with self._lock:
            vault, _ = self._read_vault_locked()
            entry = vault['providers'].get(pid)
            if entry is None:
                return None
            budget = _extract_paid_budget(pid, entry, for_vault=True)
            if budget['max_cost_usd_per_run'] is not None and pid not in COST_METERED_BACKENDS:
                raise ProviderVaultError(
                    'Remova o teto em USD deste provedor antes de usá-lo.',
                    reason_code='PROVIDER_COST_LIMIT_UNSUPPORTED',
                    status_code=409,
                )
            return budget

    # ------------------------------------------------------------------ teste offline/injetável

    def _persist_test_outcome(
        self,
        pid: str,
        *,
        expected_updated_at: str,
        availability: str,
        reason_code: str,
        models_count: int,
    ) -> dict:
        with self._mutation(create=False) as available:
            if not available:
                return self._public_status(pid, None)
            vault, existed = self._read_vault_locked()
            current = vault['providers'].get(pid) if existed else None
            if current is None or current.get('updated_at') != expected_updated_at:
                return self._public_status(pid, current)
            current['availability'] = availability
            current['last_tested_at'] = _utc_now()
            current['last_reason_code'] = reason_code
            current['last_verified_models_count'] = models_count
            self._write_vault_locked(vault)
            return self._public_status(pid, current)

    def _query_models_catalog(
        self,
        pid: str,
        *,
        port: int | None,
        secret: str | None,
        connection_factory: Callable[[], http.client.HTTPConnection] | None,
        timeout_seconds: float,
    ) -> tuple[str | None, str, int, list[str]]:
        """Retorna (error_reason_code, detail, models_count, sample_models) com redação DEF-04."""
        started = time.monotonic()
        deadline = started + timeout_seconds
        timed_out = threading.Event()
        meta = _PROVIDER_META[pid]
        if connection_factory is not None:
            conn = connection_factory()
        elif pid == 'local_discovery':
            conn = http.client.HTTPConnection('127.0.0.1', port or DEFAULT_LOCAL_DISCOVERY_PORT, timeout=timeout_seconds)
        else:
            conn = http.client.HTTPSConnection(meta['host'], timeout=timeout_seconds, context=ssl.create_default_context())

        path = meta['models_path']
        headers = {'Accept': 'application/json', 'Accept-Encoding': 'identity', 'Connection': 'close'}
        if pid == 'anthropic' and secret:
            headers['x-api-key'] = secret
            headers['anthropic-version'] = ANTHROPIC_API_VERSION
        elif pid != 'local_discovery' and secret:
            headers['Authorization'] = f'Bearer {secret}'

        def _on_timeout():
            timed_out.set()
            _abort_http_connection(conn)

        timer = threading.Timer(timeout_seconds, _on_timeout)
        timer.daemon = True
        timer.start()
        scanner = SecretWindowScanner(secret) if secret and pid != 'local_discovery' and secret != OPENCODE_ZEN_PUBLIC_TOKEN else None
        try:
            conn.request('GET', path, headers=headers)
            resp = conn.getresponse()
            if resp.status in (401, 403):
                return 'PROVIDER_AUTH_FAILED', f'Autenticação recusada pelo provedor (HTTP {resp.status}).', 0, []
            if resp.status != 200:
                return 'PROVIDER_HTTP_ERROR', f'Endpoint do provedor retornou HTTP {resp.status}.', 0, []

            buf = bytearray()
            while len(buf) <= MAX_PROVIDER_RESPONSE_BYTES:
                if timed_out.is_set() or time.monotonic() >= deadline:
                    return 'PROVIDER_TIMEOUT', 'Tempo limite excedido ao ler catálogo de modelos.', 0, []
                lim = min(65536, MAX_PROVIDER_RESPONSE_BYTES - len(buf) + 1)
                chunk = resp.read1(lim) if hasattr(resp, 'read1') else resp.read(lim)
                if not chunk:
                    break
                if scanner is not None and scanner.contains_secret(chunk):
                    return 'SECRET_ECHO_BLOCKED', 'Resposta do endpoint ecoou o segredo configurado.', 0, []
                buf.extend(chunk)
            if timed_out.is_set() or time.monotonic() >= deadline:
                return 'PROVIDER_TIMEOUT', 'Tempo limite excedido ao ler catálogo de modelos.', 0, []
            if len(buf) > MAX_PROVIDER_RESPONSE_BYTES:
                return 'PROVIDER_RESPONSE_TOO_LARGE', 'Resposta do endpoint excedeu 4 MiB.', 0, []

            try:
                decoded = buf.decode('utf-8')
                parsed = json.loads(decoded, parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(tok)))
            except (UnicodeDecodeError, ValueError):
                return 'PROVIDER_INVALID_RESPONSE', 'Catálogo retornado pelo provedor não é JSON válido.', 0, []

            if scanner is not None:
                parsed_scanner = SecretWindowScanner(secret or '')
                if parsed_scanner.contains_secret(json.dumps(parsed, ensure_ascii=False).encode('utf-8')):
                    return 'SECRET_ECHO_BLOCKED', 'Resposta do endpoint ecoou o segredo configurado.', 0, []

            if not isinstance(parsed, dict) or not isinstance(parsed.get('data'), list):
                return 'PROVIDER_INVALID_RESPONSE', 'Formato de catálogo inesperado (lista data ausente).', 0, []

            verified = self._extract_verified_models(pid, parsed['data'])
            if not verified:
                if pid in PAID_PROVIDER_IDS:
                    return 'PROVIDER_NO_MODELS', 'Nenhum modelo compatível verificado no catálogo.', 0, []
                return 'PROVIDER_NO_FREE_MODELS', 'Nenhum modelo compatível/gratuito verificado no catálogo.', 0, []
            return None, '', len(verified), verified
        except (TimeoutError, socket.timeout):
            return 'PROVIDER_TIMEOUT', 'Tempo limite excedido ao consultar provedor.', 0, []
        except (OSError, http.client.HTTPException, ValueError):
            if timed_out.is_set() or time.monotonic() >= deadline:
                return 'PROVIDER_TIMEOUT', 'Tempo limite excedido ao consultar provedor.', 0, []
            return 'PROVIDER_UNREACHABLE', 'Não foi possível alcançar o endpoint do provedor.', 0, []
        finally:
            timer.cancel()
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _extract_verified_models(pid: str, entries: list) -> list[str]:
        valid: set[str] = set()
        for item in entries:
            if not isinstance(item, dict):
                continue
            raw_mid = item.get('id')
            if not isinstance(raw_mid, str):
                continue
            mid = _normalize_model_id(pid, raw_mid)
            if not MODEL_ID_RE.fullmatch(mid):
                continue
            if pid == 'openrouter_free':
                if not mid.endswith(':free'):
                    continue
                pricing = item.get('pricing')
                if (not isinstance(pricing, dict) or not pricing
                        or 'prompt' not in pricing or 'completion' not in pricing
                        or not all(_is_zero_decimal(v) for v in pricing.values())):
                    continue
                valid.add(mid)
            elif pid == 'opencode_zen_free':
                if not mid.endswith('-free'):
                    continue
                if 'pricing' in item and item['pricing'] is not None:
                    pricing = item['pricing']
                    if not isinstance(pricing, dict) or not all(_is_zero_decimal(v) for v in pricing.values()):
                        continue
                valid.add(mid)
            else:  # local_discovery, openrouter, openai, anthropic, gemini
                valid.add(mid)
        return sorted(valid)

    def test_provider(
        self,
        provider_id: str,
        *,
        model: str | None = None,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
    ) -> dict:
        pid = _require_valid_provider_id(provider_id)
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not (0.05 <= timeout_seconds <= 10.0)):
            raise CoreError('timeout_seconds deve estar entre 0.05 e 10.0 segundos.')
        timeout_val = float(timeout_seconds)
        explicit_model = _validate_model_id(pid, model, field='model') if model is not None else None

        with self._lock:
            vault, _ = self._read_vault_locked()
            entry = vault['providers'].get(pid)
            if entry is None:
                status = self._public_status(pid, None)
                return {
                    'provider': status,
                    'ok': False,
                    'availability': 'INDISPONÍVEL',
                    'reason_code': 'PROVIDER_NOT_CONFIGURED',
                    'checked_model': explicit_model,
                    'models_count': 0,
                    'sample_models': [],
                    'explanation': _diagnostic_explanation(
                        'PROVIDER_NOT_CONFIGURED', f'Provedor {pid} ainda não configurado.',
                    ),
                }
            snapshot = dict(entry)

        raw_target = explicit_model if explicit_model is not None else snapshot.get('default_model')
        target_model = _normalize_model_id(pid, raw_target) if isinstance(raw_target, str) else None
        expected_updated_at = snapshot['updated_at']
        redact: tuple[str, ...] = (
            (snapshot['api_key'],) if isinstance(snapshot.get('api_key'), str) and snapshot['api_key'] else ()
        )

        if not snapshot.get('enabled', True):
            updated = self._persist_test_outcome(
                pid, expected_updated_at=expected_updated_at,
                availability='INDISPONÍVEL', reason_code='PROVIDER_DISABLED', models_count=0,
            )
            return {
                'provider': updated,
                'ok': False,
                'availability': 'INDISPONÍVEL',
                'reason_code': 'PROVIDER_DISABLED',
                'checked_model': target_model,
                'models_count': 0,
                'sample_models': [],
                'explanation': _diagnostic_explanation('PROVIDER_DISABLED', f'Provedor {pid} está desabilitado.'),
            }

        secret: str | None = None
        if pid != 'local_discovery':
            if snapshot.get('auth_mode') == 'public' and pid == 'opencode_zen_free':
                secret = OPENCODE_ZEN_PUBLIC_TOKEN
            elif snapshot.get('auth_mode') in ('api_key', 'oauth_pkce'):
                secret = snapshot.get('api_key')
            if not isinstance(secret, str) or not secret:
                updated = self._persist_test_outcome(
                    pid, expected_updated_at=expected_updated_at,
                    availability='INDISPONÍVEL', reason_code='PROVIDER_SECRET_MISSING', models_count=0,
                )
                return {
                    'provider': updated,
                    'ok': False,
                    'availability': 'INDISPONÍVEL',
                    'reason_code': 'PROVIDER_SECRET_MISSING',
                    'checked_model': target_model,
                    'models_count': 0,
                    'sample_models': [],
                    'explanation': _diagnostic_explanation(
                        'PROVIDER_SECRET_MISSING', f'Credencial do provedor {pid} ausente.',
                    ),
                }

        err_code, err_detail, models_count, verified = self._query_models_catalog(
            pid,
            port=snapshot.get('port'),
            secret=secret,
            connection_factory=connection_factory,
            timeout_seconds=timeout_val,
        )
        sample = verified[:MAX_SAMPLE_MODELS]

        if err_code is None and target_model is not None and target_model not in verified:
            if pid in PAID_PROVIDER_IDS:
                err_code = 'PROVIDER_MODEL_MISSING'
                err_detail = f'Modelo {target_model} ausente no catálogo oficial do provedor.'
            else:
                err_code = 'PROVIDER_MODEL_NOT_FREE_OR_MISSING'
                err_detail = f'Modelo {target_model} ausente ou não comprovado como compatível/gratuito no catálogo.'

        if err_code is not None:
            safe_detail = _sanitize_text(err_detail, redact_tokens=redact) or f'Falha ao testar {pid}.'
            updated = self._persist_test_outcome(
                pid, expected_updated_at=expected_updated_at,
                availability='INDISPONÍVEL', reason_code=err_code, models_count=models_count,
            )
            return {
                'provider': updated,
                'ok': False,
                'availability': 'INDISPONÍVEL',
                'reason_code': err_code,
                'checked_model': target_model,
                'models_count': models_count,
                'sample_models': sample,
                'explanation': _diagnostic_explanation(err_code, safe_detail),
            }

        updated = self._persist_test_outcome(
            pid, expected_updated_at=expected_updated_at,
            availability='AVAILABLE', reason_code='PROVIDER_READY', models_count=models_count,
        )
        return {
            'provider': updated,
            'ok': True,
            'availability': 'AVAILABLE',
            'reason_code': 'PROVIDER_READY',
            'checked_model': target_model,
            'models_count': models_count,
            'sample_models': sample,
            'explanation': None,
        }

    def list_models(
        self,
        provider_id: str,
        *,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
    ) -> dict:
        """Consulta somente leitura de modelos disponíveis para qualquer um dos 7 provedores (sem gravar no cofre)."""
        pid = _require_valid_provider_id(provider_id)
        mode = _PROVIDER_META[pid]['mode']
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not (0.05 <= timeout_seconds <= 10.0)):
            raise CoreError('timeout_seconds deve estar entre 0.05 e 10.0 segundos.')
        timeout_val = float(timeout_seconds)

        with self._lock:
            vault, _ = self._read_vault_locked()
            entry = vault['providers'].get(pid)
            snapshot = dict(entry) if entry is not None else None

        if snapshot is not None and not snapshot.get('enabled', True):
            return {
                'provider_id': pid,
                'mode': mode,
                'ok': False,
                'reason_code': 'PROVIDER_DISABLED',
                'models': [],
                'models_count': 0,
                'explanation': _diagnostic_explanation('PROVIDER_DISABLED', f'Provedor {pid} está desabilitado.'),
            }

        port: int | None = None
        secret: str | None = None
        redact: tuple[str, ...] = ()

        if pid == 'local_discovery':
            port = snapshot.get('port', DEFAULT_LOCAL_DISCOVERY_PORT) if snapshot is not None else DEFAULT_LOCAL_DISCOVERY_PORT
        elif pid == 'opencode_zen_free':
            if snapshot is None or snapshot.get('auth_mode') == 'public':
                secret = OPENCODE_ZEN_PUBLIC_TOKEN
            else:
                raw_secret = snapshot.get('api_key')
                if not isinstance(raw_secret, str) or not raw_secret:
                    return {
                        'provider_id': pid,
                        'mode': mode,
                        'ok': False,
                        'reason_code': 'PROVIDER_SECRET_MISSING',
                        'models': [],
                        'models_count': 0,
                        'explanation': _diagnostic_explanation(
                            'PROVIDER_SECRET_MISSING', f'Credencial do provedor {pid} ausente.',
                        ),
                    }
                secret = raw_secret
                redact = (raw_secret,)
        else:  # openrouter_free + cloud_paid
            if snapshot is None:
                return {
                    'provider_id': pid,
                    'mode': mode,
                    'ok': False,
                    'reason_code': 'PROVIDER_NOT_CONFIGURED',
                    'models': [],
                    'models_count': 0,
                    'explanation': _diagnostic_explanation(
                        'PROVIDER_NOT_CONFIGURED', f'Provedor {pid} ainda não configurado.',
                    ),
                }
            raw_secret = snapshot.get('api_key')
            if snapshot.get('auth_mode') not in ('api_key', 'oauth_pkce') or not isinstance(raw_secret, str) or not raw_secret:
                return {
                    'provider_id': pid,
                    'mode': mode,
                    'ok': False,
                    'reason_code': 'PROVIDER_SECRET_MISSING',
                    'models': [],
                    'models_count': 0,
                    'explanation': _diagnostic_explanation(
                        'PROVIDER_SECRET_MISSING', f'Credencial do provedor {pid} ausente.',
                    ),
                }
            secret = raw_secret
            redact = (raw_secret,)

        err_code, err_detail, models_count, verified = self._query_models_catalog(
            pid,
            port=port,
            secret=secret,
            connection_factory=connection_factory,
            timeout_seconds=timeout_val,
        )
        if err_code is not None:
            safe_detail = _sanitize_text(err_detail, redact_tokens=redact) or f'Falha ao consultar modelos de {pid}.'
            return {
                'provider_id': pid,
                'mode': mode,
                'ok': False,
                'reason_code': err_code,
                'models': [],
                'models_count': 0,
                'explanation': _diagnostic_explanation(err_code, safe_detail),
            }

        return {
            'provider_id': pid,
            'mode': mode,
            'ok': True,
            'reason_code': 'PROVIDER_READY',
            'models': list(verified),
            'models_count': models_count,
            'explanation': None,
        }

    def list_free_models(
        self,
        provider_id: str,
        *,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
        timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
    ) -> dict:
        """Consulta somente leitura de modelos gratuitos disponíveis nos 3 provedores gratuitos/locais."""
        if not isinstance(provider_id, str) or provider_id not in FREE_PROVIDER_IDS:
            raise CoreError(
                'list_free_models aceita apenas local_discovery, openrouter_free ou opencode_zen_free.'
            )
        result = self.list_models(
            provider_id,
            connection_factory=connection_factory,
            timeout_seconds=timeout_seconds,
        )
        result.pop('mode', None)
        return result
