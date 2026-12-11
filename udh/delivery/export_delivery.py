"""Exportação verificada (B3.9), guia prático (ADR-028) e ciclo DELIVERED/STALE por modalidade (SQLite v12)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
import errno
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import time
import uuid

from ..core.domain import (
    CoreError,
    require_canonical_uuid,
    require_sha256,
    require_text,
    strict_json_loads,
)
from ..core.explanations import make_explanation
from ..core.migrations import _V11_APP_ID_RE, _V12_REASON_CODE_RE, _V12_TARGET_ENV_RE
from .preview import load_app_descriptor
from ..execution.runtime import FORBIDDEN_HOST_PATHS
from ..core.service import CoreService
from .smoke import SmokeCheck, parse_trusted_smoke_checks, smoke_spec_sha256
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStore, TrustStoreError

MAX_EXPORT_FILE_BYTES = 16 * 1024 * 1024
MAX_EXPORT_SCAN_DEPTH = 64
MAX_EXPORT_SCAN_ENTRIES = 10_000
MAX_STANDALONE_RESPONSE_BYTES = 4 * 1024 * 1024

_O_PATH = getattr(os, 'O_PATH', 0o10000000)
_SAFE_SEGMENT_RE = re.compile(r'^[A-Za-z0-9._-]+$')
_SAFE_READY_PATH_RE = re.compile(r'^/[A-Za-z0-9._/~%-]*$')
_IMAGE_DIGEST_RE = re.compile(r'^sha256:[0-9a-f]{64}$')
_DEFAULT_UNVERIFIED_INTEGRATIONS = ('wsl2', 'external_services_b3_5')

FORBIDDEN_EXPORT_NAMES = frozenset({
    'preview_bridge.py',
    'at_runner.py',
    'bridge.mjs',
    'udh',
    'udh.py',
    'sitecustomize.py',
    'sitecustomize',
    'usercustomize.py',
    'usercustomize',
    'unittest.py',
    'unittest',
    '__pycache__',
})

EXPORT_SECURITY_NOTICE = (
    'AVISO DE SEGURANÇA (B3.9): A proteção do Universal Dev Harness NÃO se aplica '
    'fora do Harness (sem contêiner artifact-only, sem --network=none, sem --read-only '
    'e sem proxy UDS).'
)

SUPPORTED_EXPORT_STACK_PROFILES: dict[str, dict] = {
    'python3-stdlib-web-v1': {
        'stack_profile': 'python3-stdlib-web-v1',
        'target_environment': 'linux-x86_64-python3-stdlib-offline',
        'os_name': 'linux',
        'arch': 'x86_64',
        'python_min_version': [3, 10],
        'requires_external_packages': False,
        'default_unverified_integrations': list(_DEFAULT_UNVERIFIED_INTEGRATIONS),
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _sha256_json(payload: object) -> str:
    return hashlib.sha256(_canonical_json(payload).encode('utf-8')).hexdigest()


def _is_forbidden_export_name(name: str) -> bool:
    return name in FORBIDDEN_EXPORT_NAMES or name.endswith('.pth')


class ExportDeliveryError(CoreError):
    """Erro fail-closed da exportação verificada (B3.9) ou ciclo de entrega por modalidade."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = 'EXPORT_DELIVERY_ERROR',
        category: str = 'POLICY_VIOLATION',
        why_it_matters: str | None = None,
        what_was_verified: str | None = None,
        safe_next_action: str | None = None,
        severity: str | None = None,
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.category = category
        default_why = (
            'A entrega por modalidade e a exportação fora do Harness exigem integridade verificada, '
            'ambiente declarado e aviso explícito de segurança.'
            if category == 'POLICY_VIOLATION'
            else 'O aplicativo exportado não passou no smoke test standalone fora do Harness.'
        )
        default_verified = f'Verificação determinística do Core retornou código {reason_code}.'
        default_next = 'Corrija os pré-requisitos apontados e execute uma nova entrega verificada.'
        self.explanation = make_explanation(
            category=category,
            reason_code=reason_code,
            what_happened=message,
            why_it_matters=why_it_matters or default_why,
            what_was_verified=what_was_verified or default_verified,
            safe_next_action=safe_next_action or default_next,
            severity=severity or ('error' if category == 'POLICY_VIOLATION' else 'warning'),
        )


def compute_stack_profile_sha256(stack_profile: str, *, modality: str) -> str:
    """Calcula SHA-256 determinístico da especificação do perfil de stack por modalidade."""
    if type(stack_profile) is not str or not 1 <= len(stack_profile) <= 128 or stack_profile != stack_profile.strip() or not stack_profile.strip():
        raise ExportDeliveryError(
            'stack_profile inválido.',
            reason_code='INVALID_STACK_PROFILE',
        )
    if modality == 'exported':
        spec = SUPPORTED_EXPORT_STACK_PROFILES.get(stack_profile)
        if spec is None:
            raise ExportDeliveryError(
                f'Perfil de stack não suportado para exportação B3.9: {stack_profile}.',
                reason_code='UNSUPPORTED_EXPORT_STACK_PROFILE',
            )
        return _sha256_json(spec)
    if modality == 'protected':
        return _sha256_json({'modality': 'protected', 'stack_profile': stack_profile})
    raise ExportDeliveryError(f'Modalidade de entrega inválida: {modality}.', reason_code='INVALID_DELIVERY_MODALITY')


def compute_protected_environment_fingerprint_sha256(
    *,
    target_environment: str,
    image_digest: str,
    preview_bridge_sha256: str,
    policy_sha256: str,
) -> str:
    """Calcula SHA-256 determinístico do ambiente protegido (Podman + artifact-only)."""
    return _sha256_json({
        'target_environment': target_environment,
        'image_digest': image_digest,
        'preview_bridge_sha256': preview_bridge_sha256,
        'policy_sha256': policy_sha256,
    })


def compute_exported_environment_fingerprint_sha256(
    *,
    target_environment: str,
    os_name: str,
    arch: str,
    python_minor: str,
) -> str:
    """Calcula SHA-256 determinístico do ambiente exportado standalone."""
    return _sha256_json({
        'target_environment': target_environment,
        'os': os_name,
        'arch': arch,
        'python_minor': python_minor,
    })


def normalize_unverified_integrations(
    extra: Sequence[str] | None = None,
    *,
    defaults: Sequence[str] = _DEFAULT_UNVERIFIED_INTEGRATIONS,
) -> tuple[str, ...]:
    """Une defaults obrigatórios e integrações extras sem permitir supressão de wsl2/external_services_b3_5."""
    items: set[str] = set()
    for base in defaults:
        if type(base) is not str or not 1 <= len(base) <= 128 or base != base.strip() or not base.strip():
            raise ExportDeliveryError('Integração não verificada padrão inválida.', reason_code='INVALID_UNVERIFIED_INTEGRATIONS')
        items.add(base)
    if extra is not None:
        if isinstance(extra, (str, bytes)) or not isinstance(extra, Sequence):
            raise ExportDeliveryError('unverified_integrations deve ser uma sequência de textos.', reason_code='INVALID_UNVERIFIED_INTEGRATIONS')
        for item in extra:
            if type(item) is not str or not 1 <= len(item) <= 128 or item != item.strip() or not item.strip():
                raise ExportDeliveryError(
                    'Cada item de unverified_integrations deve ser texto trimmed não vazio (1..128 chars).',
                    reason_code='INVALID_UNVERIFIED_INTEGRATIONS',
                )
            items.add(item)
    if len(items) > 32:
        raise ExportDeliveryError('unverified_integrations excede o limite de 32 itens.', reason_code='INVALID_UNVERIFIED_INTEGRATIONS')
    return tuple(sorted(items))


def _read_proc_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def _default_env_probe() -> dict:
    proc_version = _read_proc_text(Path('/proc/version')).lower()
    osrelease = _read_proc_text(Path('/proc/sys/kernel/osrelease')).lower()
    is_wsl2 = (
        'microsoft' in proc_version
        or 'wsl' in proc_version
        or 'microsoft' in osrelease
        or 'wsl' in osrelease
        or bool(os.environ.get('WSL_DISTRO_NAME'))
        or bool(os.environ.get('WSL_INTEROP'))
    )
    return {
        'os_name': platform.system().lower(),
        'arch': platform.machine().lower(),
        'python_version': (int(sys.version_info[0]), int(sys.version_info[1])),
        'is_wsl2': is_wsl2,
    }


def _validate_export_environment(profile: Mapping, env_probe: Callable[[], Mapping]) -> dict:
    try:
        raw = env_probe()
    except Exception as exc:
        raise ExportDeliveryError(
            f'Falha ao sondar ambiente de exportação: {exc}',
            reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT',
        ) from exc
    if not isinstance(raw, Mapping):
        raise ExportDeliveryError('Sonda de ambiente retornou payload inválido.', reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT')
    os_name_raw = raw.get('os_name')
    arch_raw = raw.get('arch')
    py_ver = raw.get('python_version')
    is_wsl2 = raw.get('is_wsl2')
    if type(os_name_raw) is not str or type(arch_raw) is not str or type(is_wsl2) is not bool:
        raise ExportDeliveryError('Campos da sonda de ambiente inválidos.', reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT')
    os_name = os_name_raw.strip().lower()
    arch = arch_raw.strip().lower()
    if arch == 'amd64':
        arch = 'x86_64'
    if (not isinstance(py_ver, (tuple, list)) or len(py_ver) < 2
            or type(py_ver[0]) is not int or type(py_ver[1]) is not int):
        raise ExportDeliveryError('python_version inválido na sonda de ambiente.', reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT')
    py_tuple = (py_ver[0], py_ver[1])
    min_ver = tuple(profile['python_min_version'])
    if os_name != profile['os_name'] or arch != profile['arch'] or py_tuple < min_ver or is_wsl2:
        raise ExportDeliveryError(
            f'Ambiente atual incompatível com perfil {profile["stack_profile"]} '
            f'(os={os_name}, arch={arch}, python={py_tuple[0]}.{py_tuple[1]}, is_wsl2={is_wsl2}).',
            reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT',
        )
    python_minor = f'{py_tuple[0]}.{py_tuple[1]}'
    target_environment = profile['target_environment']
    fingerprint = compute_exported_environment_fingerprint_sha256(
        target_environment=target_environment,
        os_name=os_name,
        arch=arch,
        python_minor=python_minor,
    )
    return {
        'target_environment': target_environment,
        'os_name': os_name,
        'arch': arch,
        'python_minor': python_minor,
        'is_wsl2': False,
        'environment_fingerprint_sha256': fingerprint,
    }


def _require_safe_rel_path(rel_path: str, label: str) -> str:
    if type(rel_path) is not str or not rel_path or rel_path.startswith('/') or '\\' in rel_path:
        raise ExportDeliveryError(
            f'{label} inseguro para exportação: {rel_path!r}.',
            reason_code='UNSAFE_EXPORT_DESCRIPTOR',
        )
    segments = rel_path.split('/')
    for seg in segments:
        if seg in ('', '.', '..') or not _SAFE_SEGMENT_RE.fullmatch(seg):
            raise ExportDeliveryError(
                f'Segmento inseguro em {label}: {seg!r}.',
                reason_code='UNSAFE_EXPORT_DESCRIPTOR',
            )
    return rel_path


def _validate_safe_descriptor(descriptor) -> None:
    _require_safe_rel_path(descriptor.entrypoint, 'entrypoint')
    for doc_file in descriptor.docs_files:
        _require_safe_rel_path(doc_file, 'docs_files')
    ready_path = descriptor.ready_path
    if type(ready_path) is not str or '//' in ready_path or not _SAFE_READY_PATH_RE.fullmatch(ready_path):
        raise ExportDeliveryError(
            f'ready_path inseguro para exportação: {ready_path!r}.',
            reason_code='UNSAFE_EXPORT_DESCRIPTOR',
        )


def _require_request_id(request_id: object) -> str:
    if type(request_id) is not str or not request_id.strip() or request_id != request_id.strip():
        raise ExportDeliveryError('request_id deve ser texto não vazio sem espaços nas pontas.', reason_code='INVALID_REQUEST_ID')
    return request_id


def _require_target_env(target_environment: object) -> str:
    if type(target_environment) is not str or '..' in target_environment or not _V12_TARGET_ENV_RE.fullmatch(target_environment):
        raise ExportDeliveryError('target_environment inválido.', reason_code='INVALID_TARGET_ENVIRONMENT')
    return target_environment


def _require_reason_code(reason_code: object) -> str:
    if type(reason_code) is not str or not _V12_REASON_CODE_RE.fullmatch(reason_code):
        raise ExportDeliveryError('reason_code inválido para marcação STALE.', reason_code='INVALID_REASON_CODE')
    return reason_code


def _require_detail(detail: object) -> str:
    if type(detail) is not str or not 1 <= len(detail) <= 512 or detail != detail.strip() or not detail.strip():
        raise ExportDeliveryError('detail inválido para marcação STALE (1..512 chars trimmed).', reason_code='INVALID_STALE_DETAIL')
    return detail


def _check_export_output_boundaries(
    output_dir: Path | str,
    *,
    trust_store: TrustStore,
    db_path: Path | str,
    protected_data_root: Path | str | None = None,
) -> tuple[Path, Path, str]:
    raw_str = os.fspath(output_dir) if isinstance(output_dir, Path) else output_dir
    if type(raw_str) is not str or not raw_str.strip():
        raise ExportDeliveryError('output_dir inválido.', reason_code='INVALID_EXPORT_TARGET')
    path = Path(raw_str)
    if not path.name or path.name in ('.', '..'):
        raise ExportDeliveryError('output_dir deve apontar para um diretório alvo nomeado.', reason_code='INVALID_EXPORT_TARGET')

    # Rejeita symlinks no caminho existente
    cur = Path('/') if path.is_absolute() else Path.cwd()
    for part in (path.parts[1:] if path.is_absolute() else path.parts):
        cur = cur / part
        if cur.is_symlink():
            raise ExportDeliveryError(
                f'output_dir não pode atravessar nem apontar para symlink: {cur}.',
                reason_code='EXPORT_TARGET_SYMLINK',
            )

    parent = path.parent
    if not parent.exists() or not parent.is_dir() or parent.is_symlink():
        raise ExportDeliveryError(
            f'Diretório pai de output_dir inexistente ou inválido: {parent}.',
            reason_code='INVALID_EXPORT_TARGET_PARENT',
        )
    resolved_parent = parent.resolve()
    resolved_target = resolved_parent / path.name
    if resolved_target.exists() or resolved_target.is_symlink():
        raise ExportDeliveryError(
            f'Destino de exportação já existe: {resolved_target}.',
            reason_code='EXPORT_TARGET_ALREADY_EXISTS',
        )

    home_raw = os.environ.get('HOME')
    home_path = Path(home_raw).resolve() if home_raw and Path(home_raw).exists() else None
    for forbidden in FORBIDDEN_HOST_PATHS:
        if resolved_target == forbidden or (
            forbidden != Path('/')
            and (resolved_target.is_relative_to(forbidden) or forbidden.is_relative_to(resolved_target))
        ):
            raise ExportDeliveryError(
                f'output_dir em caminho proibido do host: {resolved_target}.',
                reason_code='EXPORT_TARGET_FORBIDDEN_PATH',
            )
    if home_path is not None and home_path.is_relative_to(resolved_target):
        raise ExportDeliveryError(
            'output_dir não pode englobar $HOME do host.',
            reason_code='EXPORT_TARGET_FORBIDDEN_PATH',
        )
    try:
        trust_store.assert_disjoint_from(resolved_target)
    except TrustStoreError as exc:
        raise ExportDeliveryError(
            f'output_dir não pode se sobrepor à TrustStore: {exc}',
            reason_code='EXPORT_TARGET_DOMAIN_OVERLAP',
        ) from exc
    db_resolved = Path(db_path).resolve()
    if (db_resolved == resolved_target
            or db_resolved.is_relative_to(resolved_target)
            or resolved_target.is_relative_to(db_resolved)):
        raise ExportDeliveryError(
            'output_dir não pode coincidir nem englobar o banco SQLite do Core.',
            reason_code='EXPORT_TARGET_DOMAIN_OVERLAP',
        )
    if protected_data_root is not None:
        prot_resolved = Path(protected_data_root).resolve()
        if (prot_resolved == resolved_target
                or prot_resolved.is_relative_to(resolved_target)
                or resolved_target.is_relative_to(prot_resolved)):
            raise ExportDeliveryError(
                'output_dir não pode coincidir nem sobrepor protected_data_root.',
                reason_code='EXPORT_TARGET_DOMAIN_OVERLAP',
            )
    return resolved_target, resolved_parent, path.name


def _rmtree_safe_nofollow(target_dir: Path) -> None:
    """Remove árvore temporária iterativamente via dir_fd/O_NOFOLLOW sem seguir symlinks e tolerando chmod 000."""
    if not target_dir.exists() and not target_dir.is_symlink():
        return
    if target_dir.is_symlink():
        target_dir.unlink(missing_ok=True)
        return
    root_fd = os.open(target_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        stack: list[tuple[int, str | None, int]] = [(root_fd, None, 0)]
        while stack:
            dir_fd, parent_fd, phase = stack[-1]
            if phase == 0:
                stack[-1] = (dir_fd, parent_fd, 1)
                try:
                    os.fchmod(dir_fd, 0o700)
                except OSError:
                    pass
                with os.scandir(dir_fd) as it:
                    entries = list(it)
                for entry in entries:
                    if entry.is_symlink():
                        os.unlink(entry.name, dir_fd=dir_fd)
                    elif entry.is_dir(follow_symlinks=False):
                        sub_fd = None
                        try:
                            sub_fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                        except PermissionError:
                            pfd = os.open(entry.name, _O_PATH | os.O_NOFOLLOW, dir_fd=dir_fd)
                            try:
                                os.chmod(f'/proc/self/fd/{pfd}', 0o700)
                            finally:
                                os.close(pfd)
                            sub_fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                        stack.append((sub_fd, dir_fd, 0))
                    else:
                        os.unlink(entry.name, dir_fd=dir_fd)
            else:
                stack.pop()
                if parent_fd is not None:
                    os.close(dir_fd)
        # Segunda passada para remover subdiretórios em pós-ordem pelo nome
        _rmdir_children_postorder(root_fd)
    finally:
        os.close(root_fd)
    os.rmdir(target_dir)


def _rmdir_children_postorder(root_fd: int) -> None:
    stack: list[tuple[int, int | None, str | None, int]] = [(root_fd, None, None, 0)]
    while stack:
        dir_fd, parent_fd, name, phase = stack[-1]
        if phase == 0:
            stack[-1] = (dir_fd, parent_fd, name, 1)
            with os.scandir(dir_fd) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        sub_fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                        stack.append((sub_fd, dir_fd, entry.name, 0))
        else:
            stack.pop()
            if parent_fd is not None and name is not None:
                os.close(dir_fd)
                os.rmdir(name, dir_fd=parent_fd)


def _open_regular_nofollow_dirfd(dir_fd: int, name: str, *, expected_uid: int, expected_dev: int) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ExportDeliveryError(
                f'Symlink proibido no pacote exportado: {name}.',
                reason_code='EXPORT_BUNDLE_SYMLINK_FORBIDDEN',
            ) from exc
        raise ExportDeliveryError(
            f'Falha ao abrir arquivo do pacote exportado ({name}): {exc}',
            reason_code='EXPORT_BUNDLE_INVALID',
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ExportDeliveryError(
                f'Entrada não regular proibida no pacote exportado: {name}.',
                reason_code='EXPORT_BUNDLE_SPECIAL_FILE_FORBIDDEN',
            )
        if st.st_nlink != 1:
            raise ExportDeliveryError(
                f'Hardlink proibido no pacote exportado: {name}.',
                reason_code='EXPORT_BUNDLE_HARDLINK_FORBIDDEN',
            )
        if st.st_uid != expected_uid:
            raise ExportDeliveryError(
                f'Proprietário inesperado no pacote exportado: {name}.',
                reason_code='EXPORT_BUNDLE_UID_MISMATCH',
            )
        if st.st_dev != expected_dev:
            raise ExportDeliveryError(
                f'Dispositivo inesperado no pacote exportado: {name}.',
                reason_code='EXPORT_BUNDLE_DEV_MISMATCH',
            )
        if st.st_size > MAX_EXPORT_FILE_BYTES:
            raise ExportDeliveryError(
                f'Arquivo excede limite de {MAX_EXPORT_FILE_BYTES} bytes: {name}.',
                reason_code='EXPORT_BUNDLE_FILE_TOO_LARGE',
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_EXPORT_FILE_BYTES:
                raise ExportDeliveryError(
                    f'Arquivo excede limite de {MAX_EXPORT_FILE_BYTES} bytes na leitura: {name}.',
                    reason_code='EXPORT_BUNDLE_FILE_TOO_LARGE',
                )
            chunks.append(chunk)
        return b''.join(chunks)
    finally:
        os.close(fd)


def _render_guide_markdown(
    *,
    run_id: str,
    artifact_digest: str,
    stack_profile: str,
    env_info: Mapping,
    unverified_integrations: tuple[str, ...],
    entrypoint: str,
    ready_path: str,
    docs_files: tuple[str, ...],
) -> str:
    documented_cmd = (
        f'mkdir -p ../app-data && HOST=127.0.0.1 PORT=8000 '
        f'UDH_ARTIFACT_DIR="$(pwd)/app" UDH_DATA_DIR="$(pwd)/../app-data" '
        f'python3 -I -B app/{entrypoint}'
    )
    unverified_lines = '\n'.join(f'- `{item}`' for item in unverified_integrations)
    docs_lines = '\n'.join(f'- `app/{doc}`' for doc in docs_files) if docs_files else '- (nenhum documento extra declarado no descritor)'
    return (
        f'# Guia Prático de Execução e Manutenção (ADR-028 / B3.9)\n\n'
        f'> {EXPORT_SECURITY_NOTICE}\n\n'
        f'## 1. Identificação e Ambiente Testado\n\n'
        f'- **Execução (`run_id`):** `{run_id}`\n'
        f'- **Digest do artefato:** `{artifact_digest}`\n'
        f'- **Perfil de stack:** `{stack_profile}`\n'
        f'- **Ambiente testado:** `{env_info["target_environment"]}` '
        f'(OS: `{env_info["os_name"]}`, arquitetura: `{env_info["arch"]}`, Python: `{env_info["python_minor"]}`)\n\n'
        f'## 2. Integrações e Alvos NÃO Verificados\n\n'
        f'{unverified_lines}\n\n'
        f'## 3. Como Executar Fora do Harness\n\n'
        f'Execute dentro da pasta do pacote mantendo os dados em `../app-data` (fora desta árvore imutável):\n\n'
        f'```sh\n{documented_cmd}\n```\n\n'
        f'## 4. Prontidão, Dados, Backup e Atualização\n\n'
        f'- **Checagem de prontidão:** `GET http://127.0.0.1:8000{ready_path}`\n'
        f'- **Dados persistentes:** armazenados em `../app-data` (`UDH_DATA_DIR`).\n'
        f'- **Backup:** interrompa o processo e copie `../app-data` para local seguro.\n'
        f'- **Atualização:** substitua esta pasta do pacote pela nova versão exportada sem apagar `../app-data`.\n\n'
        f'## 5. Documentação Original do Aplicativo\n\n'
        f'{docs_lines}\n'
    )


def _copy_artifact_to_stage(artifact_dir: Path, app_stage_dir: Path) -> dict[str, str]:
    """Copia fisicamente o artefato sem seguir symlinks e bloqueando infra do Harness."""
    if artifact_dir.is_symlink() or not artifact_dir.is_dir():
        raise ExportDeliveryError('artifact_dir inválido ou symlink.', reason_code='INVALID_ARTIFACT_DIR')
    root_fd = os.open(artifact_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    expected_uid = os.getuid()
    files_sha: dict[str, str] = {}
    entries_seen = 0
    try:
        root_stat = os.fstat(root_fd)
        app_stage_dir.mkdir(mode=0o755)
        stack: list[tuple[int, Path, str, int, bool]] = [(root_fd, app_stage_dir, '', 0, False)]
        while stack:
            cur_fd, dst_dir, rel_prefix, depth, close_fd = stack.pop()
            try:
                if depth > MAX_EXPORT_SCAN_DEPTH:
                    raise ExportDeliveryError('Profundidade máxima excedida no artefato.', reason_code='EXPORT_SCAN_LIMIT_EXCEEDED')
                with os.scandir(cur_fd) as it:
                    entries = sorted(it, key=lambda e: e.name)
                for entry in entries:
                    entries_seen += 1
                    if entries_seen > MAX_EXPORT_SCAN_ENTRIES:
                        raise ExportDeliveryError('Limite de entradas excedido no artefato.', reason_code='EXPORT_SCAN_LIMIT_EXCEEDED')
                    if _is_forbidden_export_name(entry.name):
                        raise ExportDeliveryError(
                            f'Infraestrutura do Harness proibida no pacote exportado: {entry.name}.',
                            reason_code='HARNESS_INFRA_LEAKED_INTO_EXPORT',
                        )
                    if entry.is_symlink():
                        raise ExportDeliveryError(
                            f'Symlink proibido no artefato exportável: {entry.name}.',
                            reason_code='EXPORT_BUNDLE_SYMLINK_FORBIDDEN',
                        )
                    rel_child = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                    if entry.is_dir(follow_symlinks=False):
                        sub_fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                        sub_stat = os.fstat(sub_fd)
                        if sub_stat.st_uid != expected_uid or sub_stat.st_dev != root_stat.st_dev:
                            os.close(sub_fd)
                            raise ExportDeliveryError(
                                f'Diretório com uid/dev inválido no artefato: {rel_child}.',
                                reason_code='EXPORT_BUNDLE_INVALID',
                            )
                        dst_sub = dst_dir / entry.name
                        dst_sub.mkdir(mode=0o755)
                        stack.append((sub_fd, dst_sub, rel_child, depth + 1, True))
                    else:
                        data = _open_regular_nofollow_dirfd(
                            cur_fd, entry.name, expected_uid=expected_uid, expected_dev=root_stat.st_dev,
                        )
                        dst_file = dst_dir / entry.name
                        fd_out = os.open(dst_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444)
                        try:
                            view = memoryview(data)
                            written = 0
                            while written < len(data):
                                written += os.write(fd_out, view[written:])
                            os.fchmod(fd_out, 0o444)
                        finally:
                            os.close(fd_out)
                        files_sha[f'app/{rel_child}'] = hashlib.sha256(data).hexdigest()
            finally:
                if close_fd:
                    os.close(cur_fd)
    finally:
        os.close(root_fd)
    return files_sha


def _write_readonly_file(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444)
    try:
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
        os.fchmod(fd, 0o444)
    finally:
        os.close(fd)


def verify_export_bundle(bundle_dir: Path | str | None = None, *, bundle_fd: int | None = None) -> dict:
    """Valida pacote por descritor; preserva a API de caminhos para chamadores existentes."""
    if bundle_fd is not None:
        if bundle_dir is not None:
            raise ExportDeliveryError('Informe caminho ou descritor, nunca ambos.', reason_code='EXPORT_BUNDLE_INVALID')
        root_fd = os.dup(bundle_fd)
    else:
        path = Path(bundle_dir)
        if path.is_symlink():
            raise ExportDeliveryError('bundle_dir não pode ser symlink.', reason_code='EXPORT_BUNDLE_SYMLINK_FORBIDDEN')
        try:
            root_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            code = 'EXPORT_BUNDLE_SYMLINK_FORBIDDEN' if exc.errno == errno.ELOOP else 'EXPORT_BUNDLE_INVALID'
            raise ExportDeliveryError('Falha ao abrir bundle_dir.', reason_code=code) from exc

    expected_uid = os.getuid()
    try:
        root_stat = os.fstat(root_fd)
        if root_stat.st_uid != expected_uid:
            raise ExportDeliveryError('Proprietário inválido em bundle_dir.', reason_code='EXPORT_BUNDLE_UID_MISMATCH')

        manifest_bytes = _open_regular_nofollow_dirfd(
            root_fd, 'export_manifest.json', expected_uid=expected_uid, expected_dev=root_stat.st_dev,
        )
        manifest = strict_json_loads(manifest_bytes.decode('utf-8'), 'export_manifest.json')
        if not isinstance(manifest, dict):
            raise ExportDeliveryError('export_manifest.json deve ser objeto JSON.', reason_code='EXPORT_BUNDLE_INVALID')
        if type(manifest.get('schema_version')) is not int or manifest['schema_version'] != 1:
            raise ExportDeliveryError('schema_version inválido em export_manifest.json.', reason_code='EXPORT_BUNDLE_INVALID')
        if type(manifest.get('harness_protection_applies')) is not bool or manifest['harness_protection_applies'] is not False:
            raise ExportDeliveryError('harness_protection_applies deve ser False em export_manifest.json.', reason_code='EXPORT_BUNDLE_INVALID')
        if manifest.get('modality') != 'exported' or manifest.get('guide_file') != 'GUIDE.md':
            raise ExportDeliveryError('Metadados de modalidade/guia inválidos em export_manifest.json.', reason_code='EXPORT_BUNDLE_INVALID')
        manifest_files = manifest.get('files')
        if not isinstance(manifest_files, dict) or 'GUIDE.md' not in manifest_files:
            raise ExportDeliveryError('Mapa files inválido em export_manifest.json.', reason_code='EXPORT_BUNDLE_INVALID')
        for rel_k, digest_v in manifest_files.items():
            if type(rel_k) is not str or type(digest_v) is not str:
                raise ExportDeliveryError('Entrada inválida em manifest.files.', reason_code='EXPORT_BUNDLE_INVALID')
            require_sha256(digest_v, f'manifest.files[{rel_k}]')
        expected_bundle_sha = _sha256_json(manifest_files)
        if manifest.get('bundle_sha256') != expected_bundle_sha:
            raise ExportDeliveryError('bundle_sha256 divergente em export_manifest.json.', reason_code='EXPORT_BUNDLE_TAMPERED')

        allowed_dirs: set[str] = {'', 'app'}
        for rel_path in manifest_files:
            parts = rel_path.split('/')
            for idx in range(1, len(parts)):
                allowed_dirs.add('/'.join(parts[:idx]))

        actual_files: dict[str, str] = {}
        entries_seen = 0
        stack: list[tuple[int, str, int, bool]] = [(root_fd, '', 0, False)]
        while stack:
            cur_fd, rel_prefix, depth, close_fd = stack.pop()
            try:
                if depth > MAX_EXPORT_SCAN_DEPTH:
                    raise ExportDeliveryError('Profundidade máxima excedida no bundle.', reason_code='EXPORT_SCAN_LIMIT_EXCEEDED')
                with os.scandir(cur_fd) as it:
                    entries = sorted(it, key=lambda e: e.name)
                for entry in entries:
                    entries_seen += 1
                    if entries_seen > MAX_EXPORT_SCAN_ENTRIES:
                        raise ExportDeliveryError('Limite de entradas excedido no bundle.', reason_code='EXPORT_SCAN_LIMIT_EXCEEDED')
                    if _is_forbidden_export_name(entry.name):
                        raise ExportDeliveryError(
                            f'Infraestrutura do Harness proibida no pacote: {entry.name}.',
                            reason_code='HARNESS_INFRA_LEAKED_INTO_EXPORT',
                        )
                    if entry.is_symlink():
                        raise ExportDeliveryError(
                            f'Symlink proibido no pacote: {entry.name}.',
                            reason_code='EXPORT_BUNDLE_SYMLINK_FORBIDDEN',
                        )
                    rel_child = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if rel_child not in allowed_dirs:
                            raise ExportDeliveryError(
                                f'Diretório extra não declarado no pacote: {rel_child}.',
                                reason_code='EXPORT_BUNDLE_EXTRA_DIR',
                            )
                        sub_fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                        sub_stat = os.fstat(sub_fd)
                        if sub_stat.st_uid != expected_uid or sub_stat.st_dev != root_stat.st_dev:
                            os.close(sub_fd)
                            raise ExportDeliveryError(
                                f'Diretório com uid/dev inválido no pacote: {rel_child}.',
                                reason_code='EXPORT_BUNDLE_INVALID',
                            )
                        stack.append((sub_fd, rel_child, depth + 1, True))
                    else:
                        if rel_child == 'export_manifest.json':
                            continue
                        data = _open_regular_nofollow_dirfd(
                            cur_fd, entry.name, expected_uid=expected_uid, expected_dev=root_stat.st_dev,
                        )
                        actual_files[rel_child] = hashlib.sha256(data).hexdigest()
                        if rel_child == 'GUIDE.md':
                            guide_bytes = data
            finally:
                if close_fd:
                    os.close(cur_fd)

        if actual_files != manifest_files:
            raise ExportDeliveryError(
                'Conteúdo físico do pacote diverge de export_manifest.json.',
                reason_code='EXPORT_BUNDLE_TAMPERED',
            )
        guide_sha = actual_files.get('GUIDE.md')
        if manifest.get('guide_sha256') != guide_sha:
            raise ExportDeliveryError('guide_sha256 divergente em export_manifest.json.', reason_code='EXPORT_BUNDLE_TAMPERED')
        guide_text = guide_bytes.decode('utf-8')
        documented_cmd = manifest.get('documented_command')
        if (EXPORT_SECURITY_NOTICE not in guide_text
                or type(documented_cmd) is not str
                or not documented_cmd
                or documented_cmd not in guide_text):
            raise ExportDeliveryError(
                'GUIDE.md não contém aviso de segurança B3.9 ou comando documentado esperado.',
                reason_code='EXPORT_GUIDE_INVALID',
            )
        return manifest
    finally:
        os.close(root_fd)


def _allocate_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


def _terminate_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def _http_request_standalone(
    *,
    port: int,
    method: str,
    path: str,
    body: str | None,
    headers: tuple[tuple[str, str], ...],
    timeout: float,
    proc: subprocess.Popen,
) -> tuple[int, str]:
    if proc.poll() is not None:
        raise RuntimeError(f'Processo standalone encerrou prematuramente (returncode={proc.returncode}).')
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        hdrs = dict(headers)
        raw_body = body.encode('utf-8') if body is not None else None
        if raw_body is not None and 'Content-Length' not in hdrs:
            hdrs['Content-Length'] = str(len(raw_body))
        conn.request(method, path, body=raw_body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read(MAX_STANDALONE_RESPONSE_BYTES + 1)
        if len(data) > MAX_STANDALONE_RESPONSE_BYTES:
            raise RuntimeError(f'Resposta HTTP standalone excedeu {MAX_STANDALONE_RESPONSE_BYTES} bytes.')
        if proc.poll() is not None:
            raise RuntimeError(f'Processo standalone encerrou durante requisição (returncode={proc.returncode}).')
        return resp.status, data.decode('utf-8', errors='replace')
    finally:
        conn.close()


def _start_and_wait_standalone(
    *,
    python_bin: str,
    staged_dir: Path,
    entrypoint: str,
    temp_data_dir: Path,
    ready_path: str,
    ready_timeout: float,
    request_timeout: float,
) -> tuple[subprocess.Popen, int]:
    last_err: Exception | None = None
    for _ in range(3):
        port = _allocate_loopback_port()
        env = {
            'PATH': '/usr/bin:/bin',
            'HOST': '127.0.0.1',
            'PORT': str(port),
            'UDH_ARTIFACT_DIR': str(staged_dir / 'app'),
            'UDH_DATA_DIR': str(temp_data_dir),
            'HOME': str(temp_data_dir),
            'TMPDIR': str(temp_data_dir),
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONNOUSERSITE': '1',
        }
        proc = subprocess.Popen(
            [python_bin, '-I', '-B', f'app/{entrypoint}'],
            cwd=str(staged_dir),
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + ready_timeout
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f'Processo standalone saiu na inicialização (rc={proc.returncode}).')
                try:
                    status, _ = _http_request_standalone(
                        port=port,
                        method='GET',
                        path=ready_path,
                        body=None,
                        headers=(),
                        timeout=min(request_timeout, 1.0),
                        proc=proc,
                    )
                    if 200 <= status < 500:
                        return proc, port
                except OSError:
                    time.sleep(0.05)
            raise TimeoutError(f'Timeout ({ready_timeout}s) aguardando prontidão standalone em {ready_path}.')
        except Exception as exc:
            last_err = exc
            _terminate_process_group(proc)
    raise RuntimeError(f'Falha ao iniciar processo standalone: {last_err}')


def run_standalone_export_smoke(
    *,
    staged_dir: Path,
    manifest: Mapping,
    checks: tuple[SmokeCheck, ...],
    python_bin: str,
    ready_timeout: float = 12.0,
    request_timeout: float = 10.0,
) -> dict:
    """Executa smoke test real fora do Harness (python3 -I -B, sem preview_bridge.py nem Podman)."""
    verify_export_bundle(staged_dir)
    entrypoint = str(manifest['app_entrypoint'])
    ready_path = str(manifest['ready_path'])
    pre_checks = tuple(c for c in checks if not c.after_restart)
    post_checks = tuple(c for c in checks if c.after_restart)

    temp_data_dir = staged_dir.parent / f'.udh-export-data-{secrets.token_hex(8)}'
    os.mkdir(temp_data_dir, 0o700)
    os.chmod(temp_data_dir, 0o700)

    steps: list[dict] = []
    verdict = 'PASS'
    reason_code = 'PASS'
    proc: subprocess.Popen | None = None
    try:
        proc, port = _start_and_wait_standalone(
            python_bin=python_bin,
            staged_dir=staged_dir,
            entrypoint=entrypoint,
            temp_data_dir=temp_data_dir,
            ready_path=ready_path,
            ready_timeout=ready_timeout,
            request_timeout=request_timeout,
        )
        steps.append({'phase': 'ready_initial', 'status': 'PASS', 'path': ready_path})
        for chk in pre_checks:
            status, text = _http_request_standalone(
                port=port,
                method=chk.method,
                path=chk.path,
                body=chk.body,
                headers=chk.headers,
                timeout=request_timeout,
                proc=proc,
            )
            ok = (status == chk.expected_status) and (
                chk.expected_substring is None or chk.expected_substring in text
            )
            steps.append({
                'phase': 'pre_restart',
                'name': chk.name,
                'status_code': status,
                'passed': ok,
            })
            if not ok:
                verdict = 'FAIL'
                reason_code = 'STANDALONE_SMOKE_CHECK_FAILED'
                break
        _terminate_process_group(proc)
        proc = None

        if verdict == 'PASS' and post_checks:
            proc, port = _start_and_wait_standalone(
                python_bin=python_bin,
                staged_dir=staged_dir,
                entrypoint=entrypoint,
                temp_data_dir=temp_data_dir,
                ready_path=ready_path,
                ready_timeout=ready_timeout,
                request_timeout=request_timeout,
            )
            steps.append({'phase': 'ready_after_restart', 'status': 'PASS', 'path': ready_path})
            for chk in post_checks:
                status, text = _http_request_standalone(
                    port=port,
                    method=chk.method,
                    path=chk.path,
                    body=chk.body,
                    headers=chk.headers,
                    timeout=request_timeout,
                    proc=proc,
                )
                ok = (status == chk.expected_status) and (
                    chk.expected_substring is None or chk.expected_substring in text
                )
                steps.append({
                    'phase': 'post_restart',
                    'name': chk.name,
                    'status_code': status,
                    'passed': ok,
                })
                if not ok:
                    verdict = 'FAIL'
                    reason_code = 'STANDALONE_SMOKE_POST_RESTART_FAILED'
                    break
    except Exception as exc:
        verdict = 'FAIL'
        reason_code = 'STANDALONE_SMOKE_RUNTIME_ERROR'
        steps.append({'phase': 'error', 'detail': str(exc)[:300]})
    finally:
        if proc is not None:
            _terminate_process_group(proc)
        _rmtree_safe_nofollow(temp_data_dir)

    return {
        'verdict': verdict,
        'reason_code': reason_code,
        'run_id': manifest['run_id'],
        'artifact_digest': manifest['artifact_digest'],
        'bundle_sha256': manifest['bundle_sha256'],
        'guide_sha256': manifest['guide_sha256'],
        'stack_profile': manifest['stack_profile'],
        'stack_profile_sha256': manifest['stack_profile_sha256'],
        'target_environment': manifest['target_environment'],
        'environment_fingerprint_sha256': manifest['environment_fingerprint_sha256'],
        'smoke_spec_sha256': smoke_spec_sha256(checks),
        'documented_command': manifest['documented_command'],
        'preview_bridge_absent': True,
        'restart_verified': bool(post_checks),
        'steps': steps,
        'collected_at': _utc_now(),
    }


class DeliveryModalityStore:
    """Persistência SQLite v12+ para registros separados de entrega por modalidade."""

    def __init__(self, core_service: CoreService):
        self.core_service = core_service
        self.store = core_service.store

    def _require_v12(self, connection) -> None:
        version = self.store._validate_schema(connection)
        if version < 12:
            raise ExportDeliveryError(
                f'Entrega por modalidade (B3.9) exige banco SQLite v12+ (atual: v{version}). Execute migrate(12) explicitamente.',
                reason_code='DELIVERY_MODALITY_SCHEMA_REQUIRED',
            )

    @staticmethod
    def _row_to_record(row) -> dict:
        return {
            'delivery_id': row['delivery_id'],
            'run_id': row['run_id'],
            'modality': row['modality'],
            'target_environment': row['target_environment'],
            'environment_fingerprint_sha256': row['environment_fingerprint_sha256'],
            'artifact_digest': row['artifact_digest'],
            'stack_profile': row['stack_profile'],
            'stack_profile_sha256': row['stack_profile_sha256'],
            'status': row['status'],
            'harness_protection_applies': bool(row['harness_protection_applies']),
            'protected_app_id': row['protected_app_id'],
            'bundle_sha256': row['bundle_sha256'],
            'guide_sha256': row['guide_sha256'],
            'smoke_spec_sha256': row['smoke_spec_sha256'],
            'smoke_evidence_sha256': row['smoke_evidence_sha256'],
            'smoke_summary_ref': row['smoke_summary_ref'],
            'unverified_integrations': tuple(strict_json_loads(row['unverified_integrations_json'], 'unverified_integrations_json')),
            'stale_reason_code': row['stale_reason_code'],
            'stale_detail': row['stale_detail'],
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    @staticmethod
    def _row_to_event(row) -> dict:
        return {
            'id': int(row['id']),
            'delivery_id': row['delivery_id'],
            'revision': int(row['revision']),
            'operation': row['operation'],
            'request_id': row['request_id'],
            'reason_code': row['reason_code'],
            'detail': row['detail'],
            'created_at': row['created_at'],
        }

    def check_request_id(self, request_id: str) -> tuple[dict, dict] | None:
        with self.store._connection('rw') as connection:
            self._require_v12(connection)
            ev = connection.execute(
                'SELECT * FROM "delivery_record_events" WHERE request_id = ?',
                (request_id,),
            ).fetchone()
            if ev is None:
                return None
            rec = connection.execute(
                'SELECT * FROM "delivery_records" WHERE delivery_id = ?',
                (ev['delivery_id'],),
            ).fetchone()
            return self._row_to_event(ev), self._row_to_record(rec)

    def get_delivery(self, delivery_id: str) -> dict | None:
        require_canonical_uuid(delivery_id, 'delivery_id')
        with self.store._connection('rw') as connection:
            self._require_v12(connection)
            row = connection.execute(
                'SELECT * FROM "delivery_records" WHERE delivery_id = ?',
                (delivery_id,),
            ).fetchone()
            return None if row is None else self._row_to_record(row)

    def list_deliveries(
        self,
        *,
        run_id: str | None = None,
        modality: str | None = None,
        protected_app_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[object] = []
        if run_id is not None:
            require_canonical_uuid(run_id, 'run_id')
            clauses.append('run_id = ?')
            params.append(run_id)
        if modality is not None:
            if modality not in ('protected', 'exported'):
                raise ExportDeliveryError('Filtro modality inválido.', reason_code='INVALID_FILTER')
            clauses.append('modality = ?')
            params.append(modality)
        if protected_app_id is not None:
            if type(protected_app_id) is not str or '..' in protected_app_id or not _V11_APP_ID_RE.fullmatch(protected_app_id):
                raise ExportDeliveryError('Filtro protected_app_id inválido.', reason_code='INVALID_FILTER')
            clauses.append('protected_app_id = ?')
            params.append(protected_app_id)
        if status is not None:
            if status not in ('DELIVERED', 'STALE'):
                raise ExportDeliveryError('Filtro status inválido.', reason_code='INVALID_FILTER')
            clauses.append('status = ?')
            params.append(status)
        where_sql = f' WHERE {" AND ".join(clauses)}' if clauses else ''
        with self.store._connection('rw') as connection:
            self._require_v12(connection)
            rows = connection.execute(
                f'SELECT * FROM "delivery_records"{where_sql} ORDER BY created_at, delivery_id',
                tuple(params),
            ).fetchall()
            return [self._row_to_record(row) for row in rows]

    def list_delivery_events(self, delivery_id: str) -> list[dict]:
        require_canonical_uuid(delivery_id, 'delivery_id')
        with self.store._connection('rw') as connection:
            self._require_v12(connection)
            rows = connection.execute(
                'SELECT * FROM "delivery_record_events" WHERE delivery_id = ? ORDER BY revision',
                (delivery_id,),
            ).fetchall()
            return [self._row_to_event(row) for row in rows]


class DeliveryModalityManager:
    """Fachada de entrega por modalidade (protected vs exported) e ciclo DELIVERED -> STALE."""

    def __init__(
        self,
        *,
        core_service: CoreService,
        trust_store: TrustStore,
        protected_data_root: Path | str | None = None,
        env_probe: Callable[[], Mapping] | None = None,
        python_bin: str | None = None,
    ):
        self.core_service = core_service
        self.trust_store = trust_store
        self.protected_data_root = protected_data_root
        self.env_probe = env_probe or _default_env_probe
        self.python_bin = python_bin or sys.executable
        self.store = DeliveryModalityStore(core_service)

    @staticmethod
    def _replay_or_conflict_record_protected(
        ev: dict,
        rec: dict,
        *,
        protected_app_id: str,
        target_environment: str,
        unverified_tuple: tuple[str, ...],
    ) -> dict:
        if (ev['operation'] != 'RECORD_DELIVERED'
                or rec['modality'] != 'protected'
                or rec['protected_app_id'] != protected_app_id
                or rec['target_environment'] != target_environment
                or rec['unverified_integrations'] != unverified_tuple):
            raise ConflictError(f'request_id {ev["request_id"]!r} já utilizado com parâmetros divergentes.')
        return {**rec, 'replayed': True}

    @staticmethod
    def _replay_or_conflict_record_exported(
        ev: dict,
        rec: dict,
        *,
        run_id: str,
        artifact_digest: str,
        stack_profile: str,
        stack_profile_sha256: str,
        target_environment: str,
        smoke_spec_sha: str,
        unverified_tuple: tuple[str, ...],
    ) -> dict:
        if (ev['operation'] != 'RECORD_DELIVERED'
                or rec['modality'] != 'exported'
                or rec['run_id'] != run_id
                or rec['artifact_digest'] != artifact_digest
                or rec['stack_profile'] != stack_profile
                or rec['stack_profile_sha256'] != stack_profile_sha256
                or rec['target_environment'] != target_environment
                or rec['smoke_spec_sha256'] != smoke_spec_sha
                or rec['unverified_integrations'] != unverified_tuple):
            raise ConflictError(f'request_id {ev["request_id"]!r} já utilizado com parâmetros divergentes.')
        return {**rec, 'replayed': True}

    @staticmethod
    def _replay_or_conflict_mark_stale(
        ev: dict,
        rec: dict,
        *,
        delivery_id: str,
        expected_revision: int,
        reason_code: str,
        detail: str,
    ) -> dict:
        if (ev['operation'] != 'MARK_STALE'
                or rec['delivery_id'] != delivery_id
                or expected_revision != 1
                or ev['reason_code'] != reason_code
                or ev['detail'] != detail):
            raise ConflictError(f'request_id {ev["request_id"]!r} já utilizado com parâmetros divergentes.')
        return {**rec, 'replayed': True}

    def _read_and_verify_latest_smoke_evidence(
        self,
        *,
        run_id: str,
        smoke_summary_ref: str,
        expected_evidence_sha256: str,
    ) -> dict:
        m = re.fullmatch(rf'evidence/{re.escape(run_id)}/([0-9a-f]{{16}}\.json)', smoke_summary_ref)
        if not m:
            raise ExportDeliveryError(
                f'Referência de evidência de smoke inválida: {smoke_summary_ref!r}.',
                reason_code='SMOKE_EVIDENCE_INVALID',
            )
        name = m.group(1)
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            root_fd = os.open(self.trust_store.root, dir_flags)
            try:
                evidence_fd = os.open('evidence', dir_flags, dir_fd=root_fd)
                try:
                    run_fd = os.open(run_id, dir_flags, dir_fd=evidence_fd)
                    try:
                        file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), dir_fd=run_fd)
                        with os.fdopen(file_fd, 'rb') as fp:
                            if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):
                                raise ExportDeliveryError('Evidência de smoke não é arquivo regular.', reason_code='SMOKE_EVIDENCE_INVALID')
                            raw = fp.read(MAX_STANDALONE_RESPONSE_BYTES + 1)
                    finally:
                        os.close(run_fd)
                finally:
                    os.close(evidence_fd)
            finally:
                os.close(root_fd)
        except OSError as exc:
            raise ExportDeliveryError(
                f'Evidência de smoke ausente ou inacessível na TrustStore: {exc}',
                reason_code='SMOKE_EVIDENCE_INVALID',
            ) from exc
        if len(raw) > MAX_STANDALONE_RESPONSE_BYTES or hashlib.sha256(raw).hexdigest() != expected_evidence_sha256:
            raise ExportDeliveryError(
                'Digest ou tamanho da evidência de smoke diverge da TrustStore.',
                reason_code='SMOKE_EVIDENCE_INVALID',
            )
        try:
            payload = strict_json_loads(raw.decode('utf-8'), 'Relatório de evidência de smoke')
        except (UnicodeDecodeError, CoreError) as exc:
            raise ExportDeliveryError(f'JSON inválido na evidência de smoke: {exc}', reason_code='SMOKE_EVIDENCE_INVALID') from exc
        if not isinstance(payload, dict) or payload.get('run_id') != run_id:
            raise ExportDeliveryError('Payload ou run_id da evidência de smoke diverge.', reason_code='SMOKE_EVIDENCE_INVALID')
        return payload

    def record_protected_delivery(
        self,
        app_id: str,
        *,
        request_id: str,
        target_environment: str = 'linux-x86_64-podman-rootless-offline',
        unverified_integrations: Sequence[str] | None = None,
    ) -> dict:
        if type(app_id) is not str or '..' in app_id or not _V11_APP_ID_RE.fullmatch(app_id):
            raise ExportDeliveryError('protected_app_id inválido.', reason_code='INVALID_APP_ID')
        req_id = _require_request_id(request_id)
        target_env = _require_target_env(target_environment)
        unverified_tuple = normalize_unverified_integrations(unverified_integrations)

        existing = self.store.check_request_id(req_id)
        if existing is not None:
            ev, rec = existing
            return self._replay_or_conflict_record_protected(
                ev, rec,
                protected_app_id=app_id,
                target_environment=target_env,
                unverified_tuple=unverified_tuple,
            )

        with self.store.store._connection('rw') as connection:
            self.store._require_v12(connection)
            app_row = connection.execute(
                'SELECT * FROM "protected_apps" WHERE app_id = ?',
                (app_id,),
            ).fetchone()
        if app_row is None or app_row['status'] != 'INSTALLED' or app_row['data_status'] != 'PRESENT':
            raise ExportDeliveryError(
                f'Aplicativo protegido {app_id!r} não está ativo (INSTALLED/PRESENT).',
                reason_code='PROTECTED_APP_NOT_ACTIVE',
            )

        run_id = app_row['run_id']
        artifact_digest = app_row['artifact_digest']
        stack_profile = app_row['stack_profile']
        summary = self.core_service.delivery_summary(run_id, trust_store=self.trust_store)
        if (summary.get('delivery_stage') != 'DELIVERED'
                or summary.get('run_state') != 'DONE'
                or summary.get('artifact_intact') is not True
                or summary.get('at_passed') is not True
                or summary.get('smoke_passed') is not True
                or summary.get('has_unknown_pendencies') is not False
                or summary.get('current_artifact_digest') != artifact_digest):
            raise ExportDeliveryError(
                f'Execução {run_id} não está em estado DELIVERED íntegro para {artifact_digest}.',
                reason_code='DELIVERY_PRECONDITION_FAILED',
            )

        try:
            artifact_dir, art_manifest = self.trust_store.verify_artifact(artifact_digest)
        except TrustStoreError as exc:
            raise ExportDeliveryError(f'Artefato inválido na TrustStore: {exc}', reason_code='ARTIFACT_INTEGRITY_FAILED') from exc
        if art_manifest.get('stack_profile') != stack_profile:
            raise ExportDeliveryError('stack_profile do artefato diverge do aplicativo protegido.', reason_code='STACK_PROFILE_MISMATCH')

        latest_smoke = summary.get('latest_smoke') or {}
        latest_smoke_id = latest_smoke.get('evidence_id')
        run_obj = self.core_service.show(run_id)
        smoke_ev_obj = next((ev for ev in run_obj.evidence_refs if ev.evidence_id == latest_smoke_id), None)
        if smoke_ev_obj is None:
            raise ExportDeliveryError('Referência de evidência de smoke ausente no resumo.', reason_code='SMOKE_EVIDENCE_INVALID')
        smoke_ref = smoke_ev_obj.summary_ref
        smoke_sha = smoke_ev_obj.evidence_sha256
        smoke_payload = self._read_and_verify_latest_smoke_evidence(
            run_id=run_id,
            smoke_summary_ref=smoke_ref,
            expected_evidence_sha256=smoke_sha,
        )
        verified_env = smoke_payload.get('environment_verified')
        if target_env != verified_env:
            raise ExportDeliveryError(
                f'Ambiente {target_env!r} diverge do verificado ({verified_env!r}).',
                reason_code='UNSUPPORTED_PROTECTED_ENVIRONMENT',
            )
        smoke_spec = smoke_payload.get('smoke_spec_sha256')
        image_digest = smoke_payload.get('image_digest')
        preview_bridge_sha = smoke_payload.get('preview_bridge_sha256')
        policy_sha = smoke_payload.get('policy_sha256')
        try:
            require_sha256(smoke_spec, 'smoke_spec_sha256')
            if type(image_digest) is not str or not _IMAGE_DIGEST_RE.fullmatch(image_digest):
                raise CoreError('image_digest inválido')
            require_sha256(preview_bridge_sha, 'preview_bridge_sha256')
            require_sha256(policy_sha, 'policy_sha256')
        except CoreError as exc:
            raise ExportDeliveryError(f'Metadados de SMOKE_RESULT inválidos: {exc}', reason_code='SMOKE_EVIDENCE_INVALID') from exc

        stack_sha = compute_stack_profile_sha256(stack_profile, modality='protected')
        env_fp = compute_protected_environment_fingerprint_sha256(
            target_environment=target_env,
            image_digest=image_digest,
            preview_bridge_sha256=preview_bridge_sha,
            policy_sha256=policy_sha,
        )
        unverified_json = _canonical_json(list(unverified_tuple))
        now = _utc_now()
        new_id = str(uuid.uuid4())

        with self.store.store._connection('rw') as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                self.store._require_v12(connection)
                ev = connection.execute('SELECT * FROM "delivery_record_events" WHERE request_id = ?', (req_id,)).fetchone()
                if ev is not None:
                    rec = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (ev['delivery_id'],)).fetchone()
                    connection.rollback()
                    return self._replay_or_conflict_record_protected(
                        self.store._row_to_event(ev), self.store._row_to_record(rec),
                        protected_app_id=app_id, target_environment=target_env, unverified_tuple=unverified_tuple,
                    )
                active = connection.execute(
                    'SELECT * FROM "delivery_records" WHERE protected_app_id = ? AND target_environment = ? AND status = ?',
                    (app_id, target_env, 'DELIVERED'),
                ).fetchone()
                if active is not None:
                    same_payload = (
                        active['run_id'] == run_id
                        and active['artifact_digest'] == artifact_digest
                        and active['stack_profile'] == stack_profile
                        and active['stack_profile_sha256'] == stack_sha
                        and active['smoke_spec_sha256'] == smoke_spec
                        and active['smoke_evidence_sha256'] == smoke_sha
                        and active['environment_fingerprint_sha256'] == env_fp
                        and active['unverified_integrations_json'] == unverified_json
                    )
                    if same_payload:
                        raise ConflictError(f'Já existe entrega protegida DELIVERED ativa para {app_id!r} em {target_env!r}.')
                    old_id = active['delivery_id']
                    stale_reason = 'SUPERSEDED_BY_NEW_DELIVERY'
                    stale_detail = f'Substituída por nova entrega protegida {new_id}.'
                    connection.execute(
                        'UPDATE "delivery_records" SET status = ?, stale_reason_code = ?, stale_detail = ?, revision = 2, updated_at = ? '
                        'WHERE delivery_id = ? AND revision = 1',
                        ('STALE', stale_reason, stale_detail, now, old_id),
                    )
                    connection.execute(
                        'INSERT INTO "delivery_record_events" (delivery_id, revision, operation, request_id, reason_code, detail, created_at) '
                        'VALUES (?, 2, ?, ?, ?, ?, ?)',
                        (old_id, 'MARK_STALE', f'auto-stale:{old_id}:{new_id}', stale_reason, stale_detail, now),
                    )

                connection.execute(
                    'INSERT INTO "delivery_records" ('
                    'delivery_id, run_id, modality, target_environment, environment_fingerprint_sha256, '
                    'artifact_digest, stack_profile, stack_profile_sha256, status, harness_protection_applies, '
                    'protected_app_id, bundle_sha256, guide_sha256, smoke_spec_sha256, smoke_evidence_sha256, '
                    'smoke_summary_ref, unverified_integrations_json, stale_reason_code, stale_detail, revision, created_at, updated_at'
                    ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, NULL, NULL, ?, ?, ?, ?, NULL, NULL, 1, ?, ?)',
                    (
                        new_id, run_id, 'protected', target_env, env_fp,
                        artifact_digest, stack_profile, stack_sha, 'DELIVERED',
                        app_id, smoke_spec, smoke_sha, smoke_ref, unverified_json, now, now,
                    ),
                )
                connection.execute(
                    'INSERT INTO "delivery_record_events" (delivery_id, revision, operation, request_id, reason_code, detail, created_at) '
                    'VALUES (?, 1, ?, ?, NULL, NULL, ?)',
                    (new_id, 'RECORD_DELIVERED', req_id, now),
                )
                row = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (new_id,)).fetchone()
                connection.commit()
                return {**self.store._row_to_record(row), 'replayed': False}
            except BaseException:
                connection.rollback()
                raise

    def export_and_verify_delivery(
        self,
        run_id: str,
        *,
        artifact_digest: str,
        output_dir: Path | str,
        smoke_checks: Sequence[SmokeCheck | Mapping],
        request_id: str,
        unverified_integrations: Sequence[str] | None = None,
        ready_timeout: float = 12.0,
        request_timeout: float = 10.0,
    ) -> dict:
        require_canonical_uuid(run_id, 'run_id')
        require_sha256(artifact_digest, 'artifact_digest')
        req_id = _require_request_id(request_id)
        unverified_tuple = normalize_unverified_integrations(unverified_integrations)

        try:
            trusted_checks = parse_trusted_smoke_checks(smoke_checks)
        except CoreError as exc:
            raise ExportDeliveryError(str(exc), reason_code='INVALID_SMOKE_CHECKS') from exc
        smoke_spec = smoke_spec_sha256(trusted_checks)

        # Replay / Conflict check ANTES de tocar TrustStore ou disco
        existing = self.store.check_request_id(req_id)

        summary = self.core_service.delivery_summary(run_id, trust_store=self.trust_store)
        if (summary.get('delivery_stage') != 'DELIVERED'
                or summary.get('run_state') != 'DONE'
                or summary.get('artifact_intact') is not True
                or summary.get('at_passed') is not True
                or summary.get('smoke_passed') is not True
                or summary.get('has_unknown_pendencies') is not False
                or summary.get('current_artifact_digest') != artifact_digest):
            raise ExportDeliveryError(
                f'Execução {run_id} não está em estado DELIVERED íntegro para exportação.',
                reason_code='DELIVERY_PRECONDITION_FAILED',
            )

        try:
            artifact_dir, art_manifest = self.trust_store.verify_artifact(artifact_digest)
        except TrustStoreError as exc:
            raise ExportDeliveryError(f'Artefato inválido na TrustStore: {exc}', reason_code='ARTIFACT_INTEGRITY_FAILED') from exc

        stack_profile = art_manifest.get('stack_profile')
        stack_sha = compute_stack_profile_sha256(str(stack_profile), modality='exported')
        profile = SUPPORTED_EXPORT_STACK_PROFILES[str(stack_profile)]
        env_info = _validate_export_environment(profile, self.env_probe)

        if existing is not None:
            ev, rec = existing
            return self._replay_or_conflict_record_exported(
                ev, rec,
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=str(stack_profile),
                stack_profile_sha256=stack_sha,
                target_environment=env_info['target_environment'],
                smoke_spec_sha=smoke_spec,
                unverified_tuple=unverified_tuple,
            )

        # Pré-checagem de duplicidade no slot ativo (run_id, 'exported', target_environment)
        target_env = env_info['target_environment']
        env_fp = env_info['environment_fingerprint_sha256']
        unverified_json = _canonical_json(list(unverified_tuple))
        with self.store.store._connection('rw') as connection:
            self.store._require_v12(connection)
            active_pre = connection.execute(
                'SELECT * FROM "delivery_records" WHERE run_id = ? AND target_environment = ? AND modality = ? AND status = ?',
                (run_id, target_env, 'exported', 'DELIVERED'),
            ).fetchone()
            if active_pre is not None and (
                active_pre['artifact_digest'] == artifact_digest
                and active_pre['stack_profile'] == str(stack_profile)
                and active_pre['stack_profile_sha256'] == stack_sha
                and active_pre['smoke_spec_sha256'] == smoke_spec
                and active_pre['environment_fingerprint_sha256'] == env_fp
                and active_pre['unverified_integrations_json'] == unverified_json
            ):
                raise ConflictError(f'Já existe entrega exportada DELIVERED ativa para {run_id} em {target_env!r}.')

        # Pré-checagem de colisão de evidência de smoke na TrustStore (evita TrustStoreError cru em reuso de request_id falho)
        evidence_key = f'export-smoke:{req_id}'
        safe_req = hashlib.sha256(evidence_key.encode('utf-8')).hexdigest()[:16]
        expected_ref = f'evidence/{run_id}/{safe_req}.json'
        if (self.trust_store.root / expected_ref).exists():
            raise ConflictError(f'EXPORT_SMOKE_REQUEST_ID_ALREADY_USED: request_id {req_id!r} já foi usado em tentativa anterior.')

        descriptor = load_app_descriptor(artifact_dir)
        if descriptor.app_type != 'web':
            raise ExportDeliveryError('Exportação B3.9 suporta apenas app_type="web".', reason_code='UNSUPPORTED_APP_TYPE')
        _validate_safe_descriptor(descriptor)

        resolved_target, resolved_parent, dst_name = _check_export_output_boundaries(
            output_dir,
            trust_store=self.trust_store,
            db_path=self.store.store.path,
            protected_data_root=self.protected_data_root,
        )

        staged_name = f'.udh-export-stage-{secrets.token_hex(8)}'
        staged_dir = resolved_parent / staged_name
        os.mkdir(staged_dir, 0o755)
        os.chmod(staged_dir, 0o755)
        moved_to_target = False
        try:
            files_sha = _copy_artifact_to_stage(artifact_dir, staged_dir / 'app')
            guide_text = _render_guide_markdown(
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=str(stack_profile),
                env_info=env_info,
                unverified_integrations=unverified_tuple,
                entrypoint=descriptor.entrypoint,
                ready_path=descriptor.ready_path,
                docs_files=descriptor.docs_files,
            )
            guide_bytes = guide_text.encode('utf-8')
            _write_readonly_file(staged_dir / 'GUIDE.md', guide_bytes)
            guide_sha = hashlib.sha256(guide_bytes).hexdigest()
            files_sha['GUIDE.md'] = guide_sha
            bundle_sha = _sha256_json(files_sha)

            documented_cmd = (
                f'mkdir -p ../app-data && HOST=127.0.0.1 PORT=8000 '
                f'UDH_ARTIFACT_DIR="$(pwd)/app" UDH_DATA_DIR="$(pwd)/../app-data" '
                f'python3 -I -B app/{descriptor.entrypoint}'
            )
            manifest = {
                'schema_version': 1,
                'modality': 'exported',
                'harness_protection_applies': False,
                'security_notice': EXPORT_SECURITY_NOTICE,
                'run_id': run_id,
                'artifact_digest': artifact_digest,
                'stack_profile': str(stack_profile),
                'stack_profile_sha256': stack_sha,
                'target_environment': env_info['target_environment'],
                'environment_tested': {
                    'os': env_info['os_name'],
                    'arch': env_info['arch'],
                    'python_minor': env_info['python_minor'],
                    'is_wsl2': False,
                },
                'environment_fingerprint_sha256': env_info['environment_fingerprint_sha256'],
                'unverified_integrations': list(unverified_tuple),
                'app_entrypoint': descriptor.entrypoint,
                'ready_path': descriptor.ready_path,
                'documented_command': documented_cmd,
                'guide_file': 'GUIDE.md',
                'guide_sha256': guide_sha,
                'files': dict(sorted(files_sha.items())),
                'bundle_sha256': bundle_sha,
            }
            _write_readonly_file(staged_dir / 'export_manifest.json', _canonical_json(manifest).encode('utf-8'))

            smoke_report = run_standalone_export_smoke(
                staged_dir=staged_dir,
                manifest=manifest,
                checks=trusted_checks,
                python_bin=self.python_bin,
                ready_timeout=ready_timeout,
                request_timeout=request_timeout,
            )
            smoke_path, smoke_ev_sha = self.trust_store.save_evidence(run_id, evidence_key, smoke_report)
            smoke_ref = str(smoke_path.relative_to(self.trust_store.root))
            if smoke_report['verdict'] != 'PASS':
                raise ExportDeliveryError(
                    f'Smoke test standalone fora do Harness falhou ({smoke_report["reason_code"]}).',
                    reason_code='EXPORT_SMOKE_FAILED',
                    category='FUNCTIONAL_FAILURE',
                    what_was_verified=f'Smoke standalone gravado em {smoke_ref} ({smoke_ev_sha}).',
                )

            verify_export_bundle(staged_dir)
            unverified_json = _canonical_json(list(unverified_tuple))
            now = _utc_now()
            new_id = str(uuid.uuid4())
            target_env = env_info['target_environment']
            env_fp = env_info['environment_fingerprint_sha256']

            with self.store.store._connection('rw') as connection:
                connection.execute('BEGIN IMMEDIATE')
                try:
                    self.store._require_v12(connection)
                    ev = connection.execute('SELECT * FROM "delivery_record_events" WHERE request_id = ?', (req_id,)).fetchone()
                    if ev is not None:
                        rec = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (ev['delivery_id'],)).fetchone()
                        connection.rollback()
                        return self._replay_or_conflict_record_exported(
                            self.store._row_to_event(ev), self.store._row_to_record(rec),
                            run_id=run_id, artifact_digest=artifact_digest, stack_profile=str(stack_profile),
                            stack_profile_sha256=stack_sha, target_environment=target_env,
                            smoke_spec_sha=smoke_spec, unverified_tuple=unverified_tuple,
                        )
                    active = connection.execute(
                        'SELECT * FROM "delivery_records" WHERE run_id = ? AND target_environment = ? AND modality = ? AND status = ?',
                        (run_id, target_env, 'exported', 'DELIVERED'),
                    ).fetchone()
                    if active is not None:
                        same_payload = (
                            active['artifact_digest'] == artifact_digest
                            and active['stack_profile'] == str(stack_profile)
                            and active['stack_profile_sha256'] == stack_sha
                            and active['smoke_spec_sha256'] == smoke_spec
                            and active['environment_fingerprint_sha256'] == env_fp
                            and active['unverified_integrations_json'] == unverified_json
                        )
                        if same_payload:
                            raise ConflictError(f'Já existe entrega exportada DELIVERED ativa para {run_id} em {target_env!r}.')
                        old_id = active['delivery_id']
                        stale_reason = 'SUPERSEDED_BY_NEW_DELIVERY'
                        stale_detail = f'Substituída por nova entrega exportada {new_id}.'
                        connection.execute(
                            'UPDATE "delivery_records" SET status = ?, stale_reason_code = ?, stale_detail = ?, revision = 2, updated_at = ? '
                            'WHERE delivery_id = ? AND revision = 1',
                            ('STALE', stale_reason, stale_detail, now, old_id),
                        )
                        connection.execute(
                            'INSERT INTO "delivery_record_events" (delivery_id, revision, operation, request_id, reason_code, detail, created_at) '
                            'VALUES (?, 2, ?, ?, ?, ?, ?)',
                            (old_id, 'MARK_STALE', f'auto-stale:{old_id}:{new_id}', stale_reason, stale_detail, now),
                        )

                    connection.execute(
                        'INSERT INTO "delivery_records" ('
                        'delivery_id, run_id, modality, target_environment, environment_fingerprint_sha256, '
                        'artifact_digest, stack_profile, stack_profile_sha256, status, harness_protection_applies, '
                        'protected_app_id, bundle_sha256, guide_sha256, smoke_spec_sha256, smoke_evidence_sha256, '
                        'smoke_summary_ref, unverified_integrations_json, stale_reason_code, stale_detail, revision, created_at, updated_at'
                        ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?, ?, ?, ?, NULL, NULL, 1, ?, ?)',
                        (
                            new_id, run_id, 'exported', target_env, env_fp,
                            artifact_digest, str(stack_profile), stack_sha, 'DELIVERED',
                            bundle_sha, guide_sha, smoke_spec, smoke_ev_sha, smoke_ref, unverified_json, now, now,
                        ),
                    )
                    connection.execute(
                        'INSERT INTO "delivery_record_events" (delivery_id, revision, operation, request_id, reason_code, detail, created_at) '
                        'VALUES (?, 1, ?, ?, NULL, NULL, ?)',
                        (new_id, 'RECORD_DELIVERED', req_id, now),
                    )
                    row = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (new_id,)).fetchone()

                    parent_fd = os.open(resolved_parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                    try:
                        try:
                            os.lstat(dst_name, dir_fd=parent_fd)
                            raise ExportDeliveryError(
                                f'Destino de exportação já existe: {resolved_target}.',
                                reason_code='EXPORT_TARGET_ALREADY_EXISTS',
                            )
                        except FileNotFoundError:
                            pass
                        os.rename(staged_name, dst_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                        moved_to_target = True
                        try:
                            connection.commit()
                        except BaseException:
                            os.rename(dst_name, staged_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                            moved_to_target = False
                            raise
                    finally:
                        os.close(parent_fd)
                    return {**self.store._row_to_record(row), 'output_dir': str(resolved_target), 'replayed': False}
                except BaseException:
                    connection.rollback()
                    raise
        finally:
            if not moved_to_target and (staged_dir.exists() or staged_dir.is_symlink()):
                _rmtree_safe_nofollow(staged_dir)

    def mark_delivery_stale(
        self,
        delivery_id: str,
        *,
        expected_revision: int = 1,
        request_id: str,
        reason_code: str,
        detail: str,
    ) -> dict:
        require_canonical_uuid(delivery_id, 'delivery_id')
        if type(expected_revision) is not int or expected_revision < 1:
            raise ExportDeliveryError('expected_revision inválido.', reason_code='INVALID_EXPECTED_REVISION')
        req_id = _require_request_id(request_id)
        rc = _require_reason_code(reason_code)
        det = _require_detail(detail)

        existing = self.store.check_request_id(req_id)
        if existing is not None:
            ev, rec = existing
            return self._replay_or_conflict_mark_stale(
                ev, rec,
                delivery_id=delivery_id,
                expected_revision=expected_revision,
                reason_code=rc,
                detail=det,
            )

        now = _utc_now()
        with self.store.store._connection('rw') as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                self.store._require_v12(connection)
                ev = connection.execute('SELECT * FROM "delivery_record_events" WHERE request_id = ?', (req_id,)).fetchone()
                if ev is not None:
                    rec = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (ev['delivery_id'],)).fetchone()
                    connection.rollback()
                    return self._replay_or_conflict_mark_stale(
                        self.store._row_to_event(ev), self.store._row_to_record(rec),
                        delivery_id=delivery_id, expected_revision=expected_revision, reason_code=rc, detail=det,
                    )
                rec = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (delivery_id,)).fetchone()
                if rec is None:
                    raise ExportDeliveryError(f'Registro de entrega não encontrado: {delivery_id}.', reason_code='DELIVERY_RECORD_NOT_FOUND')
                if rec['status'] == 'STALE':
                    raise ExportDeliveryError(f'Registro {delivery_id} já está em estado STALE.', reason_code='DELIVERY_ALREADY_STALE')
                if int(rec['revision']) != expected_revision:
                    raise ConflictError(f'expected_revision={expected_revision} diverge da revisão atual {rec["revision"]}.')

                connection.execute(
                    'UPDATE "delivery_records" SET status = ?, stale_reason_code = ?, stale_detail = ?, revision = 2, updated_at = ? '
                    'WHERE delivery_id = ? AND revision = 1',
                    ('STALE', rc, det, now, delivery_id),
                )
                connection.execute(
                    'INSERT INTO "delivery_record_events" (delivery_id, revision, operation, request_id, reason_code, detail, created_at) '
                    'VALUES (?, 2, ?, ?, ?, ?, ?)',
                    (delivery_id, 'MARK_STALE', req_id, rc, det, now),
                )
                updated = connection.execute('SELECT * FROM "delivery_records" WHERE delivery_id = ?', (delivery_id,)).fetchone()
                connection.commit()
                return {**self.store._row_to_record(updated), 'replayed': False}
            except BaseException:
                connection.rollback()
                raise

    def reconcile_delivery_staleness(
        self,
        delivery_id: str,
        *,
        request_id: str,
        current_artifact_digest: str | None = None,
        current_stack_profile_sha256: str | None = None,
        current_smoke_spec_sha256: str | None = None,
        current_environment_fingerprint_sha256: str | None = None,
        export_bundle_dir: Path | str | None = None,
    ) -> dict:
        require_canonical_uuid(delivery_id, 'delivery_id')
        req_id = _require_request_id(request_id)
        for digest_val, label in (
            (current_artifact_digest, 'current_artifact_digest'),
            (current_stack_profile_sha256, 'current_stack_profile_sha256'),
            (current_smoke_spec_sha256, 'current_smoke_spec_sha256'),
            (current_environment_fingerprint_sha256, 'current_environment_fingerprint_sha256'),
        ):
            if digest_val is not None:
                try:
                    require_sha256(digest_val, label)
                except CoreError as exc:
                    raise ExportDeliveryError(str(exc), reason_code='INVALID_RECONCILE_DIGEST') from exc

        existing = self.store.check_request_id(req_id)
        if existing is not None:
            ev, rec = existing
            if ev['operation'] != 'MARK_STALE' or rec['delivery_id'] != delivery_id:
                raise ConflictError(f'request_id {req_id!r} já utilizado em operação ou entrega divergente.')
            return {**rec, 'became_stale': False, 'already_stale': True, 'replayed': True}

        rec = self.store.get_delivery(delivery_id)
        if rec is None:
            raise ExportDeliveryError(f'Registro de entrega não encontrado: {delivery_id}.', reason_code='DELIVERY_RECORD_NOT_FOUND')
        if rec['status'] == 'STALE':
            return {**rec, 'became_stale': False, 'already_stale': True, 'replayed': False}

        trigger: tuple[str, str] | None = None

        # 1. Integridade do artefato
        try:
            self.trust_store.verify_artifact(rec['artifact_digest'])
        except TrustStoreError as exc:
            trigger = ('ARTIFACT_INTEGRITY_FAILED', f'Artefato {rec["artifact_digest"]} falhou verificação: {exc}'[:512])

        # 2. Integridade da evidência de smoke
        if trigger is None:
            try:
                self._read_and_verify_latest_smoke_evidence(
                    run_id=rec['run_id'],
                    smoke_summary_ref=rec['smoke_summary_ref'],
                    expected_evidence_sha256=rec['smoke_evidence_sha256'],
                )
            except ExportDeliveryError as exc:
                trigger = ('EVIDENCE_INTEGRITY_FAILED', str(exc)[:512])

        # 3-5 para protected_apps
        app_row = None
        if trigger is None and rec['modality'] == 'protected':
            with self.store.store._connection('rw') as connection:
                self.store._require_v12(connection)
                app_row = connection.execute(
                    'SELECT * FROM "protected_apps" WHERE app_id = ?',
                    (rec['protected_app_id'],),
                ).fetchone()
            if (app_row is None
                    or app_row['status'] != 'INSTALLED'
                    or app_row['data_status'] != 'PRESENT'
                    or (app_row['run_id'] != rec['run_id']
                        and app_row['artifact_digest'] == rec['artifact_digest']
                        and app_row['stack_profile'] == rec['stack_profile'])):
                trigger = ('PROTECTED_APP_STATE_CHANGED', f'Aplicativo protegido {rec["protected_app_id"]!r} ausente ou não ativo.')

        # 4. ARTIFACT_DIGEST_CHANGED
        if trigger is None:
            if (rec['modality'] == 'protected' and app_row is not None and app_row['artifact_digest'] != rec['artifact_digest']) or (
                current_artifact_digest is not None and current_artifact_digest != rec['artifact_digest']
            ):
                trigger = ('ARTIFACT_DIGEST_CHANGED', 'Digest do artefato mudou desde a entrega registrada.')

        # 5. STACK_PROFILE_CHANGED
        if trigger is None:
            if (rec['modality'] == 'protected' and app_row is not None and (
                app_row['stack_profile'] != rec['stack_profile']
                or compute_stack_profile_sha256(app_row['stack_profile'], modality='protected') != rec['stack_profile_sha256']
            )) or (current_stack_profile_sha256 is not None and current_stack_profile_sha256 != rec['stack_profile_sha256']):
                trigger = ('STACK_PROFILE_CHANGED', 'Perfil de stack mudou desde a entrega registrada.')

        # 6. SMOKE_SPEC_CHANGED
        if trigger is None and current_smoke_spec_sha256 is not None and current_smoke_spec_sha256 != rec['smoke_spec_sha256']:
            trigger = ('SMOKE_SPEC_CHANGED', 'Especificação de smoke checks mudou desde a entrega registrada.')

        # 7. TARGET_ENVIRONMENT_CHANGED
        if (trigger is None and current_environment_fingerprint_sha256 is not None
                and current_environment_fingerprint_sha256 != rec['environment_fingerprint_sha256']):
            trigger = ('TARGET_ENVIRONMENT_CHANGED', 'Fingerprint do ambiente alvo mudou desde a entrega registrada.')

        # 8. EXPORT_BUNDLE_INTEGRITY_FAILED
        if trigger is None and rec['modality'] == 'exported' and export_bundle_dir is not None:
            try:
                manifest = verify_export_bundle(export_bundle_dir)
                mismatches = [
                    field for field in (
                        'bundle_sha256',
                        'guide_sha256',
                        'artifact_digest',
                        'run_id',
                        'stack_profile',
                        'stack_profile_sha256',
                        'target_environment',
                        'environment_fingerprint_sha256',
                    )
                    if manifest.get(field) != rec[field]
                ]
                if mismatches:
                    trigger = (
                        'EXPORT_BUNDLE_INTEGRITY_FAILED',
                        f'Manifesto do pacote exportado diverge em: {", ".join(mismatches)}.',
                    )
            except ExportDeliveryError as exc:
                trigger = ('EXPORT_BUNDLE_INTEGRITY_FAILED', str(exc)[:512])

        if trigger is None:
            return {**rec, 'became_stale': False, 'already_stale': False, 'replayed': False}

        reason_code, detail = trigger
        updated = self.mark_delivery_stale(
            delivery_id,
            expected_revision=1,
            request_id=req_id,
            reason_code=reason_code,
            detail=detail,
        )
        return {**updated, 'became_stale': True, 'already_stale': False, 'replayed': False}

    def get_delivery(self, delivery_id: str) -> dict | None:
        return self.store.get_delivery(delivery_id)

    def list_deliveries(
        self,
        *,
        run_id: str | None = None,
        modality: str | None = None,
        protected_app_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        return self.store.list_deliveries(
            run_id=run_id,
            modality=modality,
            protected_app_id=protected_app_id,
            status=status,
        )

    def list_delivery_events(self, delivery_id: str) -> list[dict]:
        return self.store.list_delivery_events(delivery_id)
