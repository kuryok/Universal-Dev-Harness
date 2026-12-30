"""Execução protegida persistente (B3.8) no perfil artifact-only com volume /data separado."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import os
from pathlib import Path
import secrets
import shutil
import stat
import threading

from ..core.domain import CoreError, require_canonical_uuid, require_sha256, require_text
from ..core.explanations import make_explanation
from ..core.migrations import (
    _V11_APP_ID_RE,
    _V11_VOLUME_ID_RE,
    compute_purge_confirmation_sha256,
)
from .preview import (
    PreviewError,
    UdsHttpResponse,
    allocate_preview_ipc_dir,
    load_app_descriptor,
    uds_http_request,
)
from ..execution.runtime import (
    ArtifactPreviewProcess,
    DEFAULT_PROTECTED_LIMITS,
    FORBIDDEN_HOST_PATHS,
    ResourceLimits,
    RuntimeIsolationError,
    RuntimeManager,
)
from ..core.service import CoreService
from ..core.transitions import ConflictError
from ..core.trust_store import TrustStore, TrustStoreError

PROTECTED_DATA_LABEL = 'dados do usuário (persistentes)'
MAX_DATA_SCAN_DEPTH = 64
MAX_DATA_SCAN_ENTRIES = 10_000

_O_PATH = getattr(os, 'O_PATH', 0o10000000)
_UDS_POLICY_REASON_CODES = frozenset({
    'PREVIEW_UDS_INVALID',
    'PREVIEW_UDS_SYMLINK_OR_MISSING',
    'PREVIEW_UDS_UID_MISMATCH',
    'PREVIEW_UDS_DEV_MISMATCH',
    'PREVIEW_UDS_PEERCRED_MISMATCH',
    'PREVIEW_PEERCRED_DENIED',
    'PREVIEW_NETNS_VIOLATION',
    'PREVIEW_NETNS_UNVERIFIED',
    'INVALID_HTTP_PATH',
    'METHOD_NOT_ALLOWED',
})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


class ProtectedAppError(CoreError):
    """Erro fail-closed do ciclo de vida ou isolamento de aplicativo protegido (B3.8)."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = 'PROTECTED_APP_ERROR',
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
            'O isolamento do aplicativo protegido e a preservação dos dados do usuário dependem de verificações determinísticas no Core.'
            if category == 'POLICY_VIOLATION'
            else 'O aplicativo protegido não respondeu conforme esperado dentro do ambiente isolado.'
        )
        default_verified = f'Verificação determinística do Core retornou código {reason_code}.'
        default_next = 'Revise os pré-requisitos informados e execute a operação segura correspondente.'
        self.explanation = make_explanation(
            category=category,
            reason_code=reason_code,
            what_happened=message,
            why_it_matters=why_it_matters or default_why,
            what_was_verified=what_was_verified or default_verified,
            safe_next_action=safe_next_action or default_next,
            severity=severity or ('error' if category == 'POLICY_VIOLATION' else 'warning'),
        )


def _require_app_id(app_id: object) -> str:
    if type(app_id) is not str or '..' in app_id or not _V11_APP_ID_RE.fullmatch(app_id):
        raise ProtectedAppError(
            'Identificador de aplicativo protegido inválido (use 1..64 caracteres [a-z0-9._-], iniciando em [a-z0-9], sem "..").',
            reason_code='INVALID_APP_ID',
        )
    return app_id


def _require_request_id(request_id: object) -> str:
    if type(request_id) is not str or not request_id.strip() or request_id != request_id.strip():
        raise ProtectedAppError(
            'request_id deve ser texto não vazio sem espaços nas extremidades.',
            reason_code='INVALID_REQUEST_ID',
        )
    return request_id


def _require_expected_revision(expected_revision: object) -> int:
    if type(expected_revision) is not int or expected_revision < 1:
        raise ProtectedAppError(
            'expected_revision deve ser inteiro >= 1.',
            reason_code='INVALID_REVISION',
        )
    return expected_revision


def _require_stack_profile(stack_profile: object) -> str:
    if (type(stack_profile) is not str
            or not 1 <= len(stack_profile) <= 128
            or stack_profile != stack_profile.strip()
            or not stack_profile.strip()):
        raise ProtectedAppError(
            'stack_profile do artefato inválido (esperado 1..128 caracteres sem espaços nas pontas).',
            reason_code='INVALID_STACK_PROFILE',
        )
    return stack_profile


def _require_volume_id(volume_id: object) -> str:
    if type(volume_id) is not str or not _V11_VOLUME_ID_RE.fullmatch(volume_id):
        raise ProtectedAppError(
            'data_volume_id inválido (esperado 24 dígitos hexadecimais minúsculos).',
            reason_code='INVALID_DATA_VOLUME_ID',
        )
    return volume_id


def default_protected_data_root() -> Path:
    xdg = os.environ.get('XDG_DATA_HOME')
    if xdg:
        return Path(xdg) / 'udh' / 'protected_data'
    return Path.home() / '.local' / 'share' / 'udh' / 'protected_data'


def _check_root_boundaries(resolved_root: Path, *, trust_store: TrustStore, db_path: Path) -> None:
    home_raw = os.environ.get('HOME')
    home_path = Path(home_raw).resolve() if home_raw and Path(home_raw).exists() else None
    for forbidden in FORBIDDEN_HOST_PATHS:
        if resolved_root == forbidden or (
            forbidden != Path('/')
            and (resolved_root.is_relative_to(forbidden) or forbidden.is_relative_to(resolved_root))
        ):
            raise ProtectedAppError(
                f'protected_data_root em caminho proibido do host: {resolved_root}.',
                reason_code='DATA_ROOT_FORBIDDEN_PATH',
            )
    if home_path is not None and home_path.is_relative_to(resolved_root):
        raise ProtectedAppError(
            'protected_data_root não pode englobar $HOME do host.',
            reason_code='DATA_ROOT_FORBIDDEN_PATH',
        )
    try:
        trust_store.assert_disjoint_from(resolved_root)
    except TrustStoreError as exc:
        raise ProtectedAppError(
            f'protected_data_root não pode se sobrepor à TrustStore: {exc}',
            reason_code='DATA_ROOT_DOMAIN_OVERLAP',
        ) from exc
    db_resolved = Path(db_path).resolve()
    if (db_resolved == resolved_root
            or db_resolved.is_relative_to(resolved_root)
            or resolved_root.is_relative_to(db_resolved)):
        raise ProtectedAppError(
            'protected_data_root não pode coincidir nem englobar o banco SQLite do Core.',
            reason_code='DATA_ROOT_DOMAIN_OVERLAP',
        )


def ensure_and_validate_protected_data_root(
    root_path: Path | str,
    *,
    trust_store: TrustStore,
    db_path: Path | str,
) -> Path:
    """Valida fail-closed (sem chmod silencioso se pré-existente) ou cria protected_data_root 0700."""
    path = Path(root_path)
    uid = os.getuid()
    db_resolved = Path(db_path)

    try:
        st = os.lstat(path)
        exists = True
    except FileNotFoundError:
        st = None
        exists = False
    except OSError as exc:
        raise ProtectedAppError(
            f'Falha ao inspecionar protected_data_root: {exc}',
            reason_code='DATA_ROOT_INVALID',
        ) from exc

    if not exists:
        if path.is_symlink():
            raise ProtectedAppError(
                'protected_data_root não pode ser symlink.',
                reason_code='DATA_ROOT_SYMLINK_FORBIDDEN',
            )
        candidate_resolved = path.resolve()
        _check_root_boundaries(candidate_resolved, trust_store=trust_store, db_path=db_resolved)
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.chmod(path, 0o700)
        except OSError as exc:
            raise ProtectedAppError(
                f'Falha ao criar protected_data_root: {exc}',
                reason_code='DATA_ROOT_INVALID',
            ) from exc
    else:
        assert st is not None
        if stat.S_ISLNK(st.st_mode):
            raise ProtectedAppError(
                'protected_data_root não pode ser symlink.',
                reason_code='DATA_ROOT_SYMLINK_FORBIDDEN',
            )
        if not stat.S_ISDIR(st.st_mode):
            raise ProtectedAppError(
                'protected_data_root deve ser um diretório.',
                reason_code='DATA_ROOT_INVALID',
            )
        if st.st_uid != uid:
            raise ProtectedAppError(
                'protected_data_root pertence a outro usuário.',
                reason_code='DATA_ROOT_OWNERSHIP_INVALID',
            )
        if (st.st_mode & 0o077) != 0:
            raise ProtectedAppError(
                'protected_data_root pré-existente possui permissões abertas (esperado 0700, sem grupo/outros).',
                reason_code='DATA_ROOT_PERMISSIONS_TOO_OPEN',
            )

    try:
        dir_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ProtectedAppError(
            f'protected_data_root inacessível ou symlink detectado: {exc}',
            reason_code='DATA_ROOT_SYMLINK_FORBIDDEN' if path.is_symlink() else 'DATA_ROOT_INVALID',
        ) from exc

    try:
        fst = os.fstat(dir_fd)
        if not stat.S_ISDIR(fst.st_mode):
            raise ProtectedAppError('protected_data_root inválido.', reason_code='DATA_ROOT_INVALID')
        if fst.st_uid != uid:
            raise ProtectedAppError('protected_data_root pertence a outro usuário.', reason_code='DATA_ROOT_OWNERSHIP_INVALID')
        if (fst.st_mode & 0o077) != 0:
            raise ProtectedAppError(
                'protected_data_root possui permissões abertas (esperado 0700).',
                reason_code='DATA_ROOT_PERMISSIONS_TOO_OPEN',
            )
        resolved = path.resolve(strict=True)
        _check_root_boundaries(resolved, trust_store=trust_store, db_path=db_resolved)
        return resolved
    finally:
        os.close(dir_fd)


def validate_and_scan_protected_data_dir(data_root: Path, data_volume_id: str) -> dict:
    """Varre o volume /data via dir_fd + O_NOFOLLOW rejeitando symlinks, especiais, hardlinks e chmod hostil."""
    _require_volume_id(data_volume_id)
    uid = os.getuid()
    try:
        root_fd = os.open(data_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ProtectedAppError(
            f'protected_data_root inválido ou symlink: {exc}',
            reason_code='DATA_ROOT_INVALID',
        ) from exc

    open_fds: list[int] = []
    try:
        root_stat = os.fstat(root_fd)
        if root_stat.st_uid != uid or (root_stat.st_mode & 0o077) != 0:
            raise ProtectedAppError(
                'protected_data_root com posse ou permissões inválidas.',
                reason_code='DATA_ROOT_PERMISSIONS_TOO_OPEN',
            )

        try:
            vol_lstat = os.lstat(data_volume_id, dir_fd=root_fd)
        except FileNotFoundError as exc:
            raise ProtectedAppError(
                f'Volume persistente de dados ausente ({data_volume_id}).',
                reason_code='DATA_VOLUME_MISSING',
            ) from exc
        except OSError as exc:
            raise ProtectedAppError(
                f'Falha ao inspecionar volume de dados ({data_volume_id}): {exc}',
                reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
            ) from exc

        if stat.S_ISLNK(vol_lstat.st_mode):
            raise ProtectedAppError(
                f'Symlink proibido na raiz do volume de dados ({data_volume_id}).',
                reason_code='DATA_VOLUME_SYMLINK_DETECTED',
            )
        if (not stat.S_ISDIR(vol_lstat.st_mode)
                or vol_lstat.st_uid != uid
                or vol_lstat.st_dev != root_stat.st_dev
                or (vol_lstat.st_mode & 0o077) != 0):
            raise ProtectedAppError(
                f'Volume de dados ({data_volume_id}) com tipo, posse, dispositivo ou permissão inválida.',
                reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
            )

        try:
            vol_fd = os.open(data_volume_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        except OSError as exc:
            raise ProtectedAppError(
                f'Falha ao abrir volume de dados ({data_volume_id}): {exc}',
                reason_code='DATA_VOLUME_UNREADABLE_OR_TAMPERED',
            ) from exc
        open_fds.append(vol_fd)

        vol_fstat = os.fstat(vol_fd)
        if (vol_fstat.st_dev, vol_fstat.st_ino) != (vol_lstat.st_dev, vol_lstat.st_ino):
            raise ProtectedAppError(
                'Desvio de inode detectado ao abrir volume de dados (TOCTOU bloqueado).',
                reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
            )

        files_count = 0
        dirs_count = 0
        entries_scanned = 0

        try:
            root_entries = sorted(os.listdir(vol_fd))
        except OSError as exc:
            raise ProtectedAppError(
                f'Diretório de dados ilegível ou adulterado: {exc}',
                reason_code='DATA_VOLUME_UNREADABLE_OR_TAMPERED',
            ) from exc

        # Pilha DFS iterativa: [dir_fd, names, index, depth] (mantém <= MAX_DATA_SCAN_DEPTH + 1 fds abertos)
        stack: list[list] = [[vol_fd, root_entries, 0, 0]]
        while stack:
            frame = stack[-1]
            cur_fd, names, idx, depth = frame
            if idx >= len(names):
                stack.pop()
                closed_fd = open_fds.pop()
                os.close(closed_fd)
                continue

            name = names[idx]
            frame[2] = idx + 1
            entries_scanned += 1
            if entries_scanned > MAX_DATA_SCAN_ENTRIES:
                raise ProtectedAppError(
                    f'Volume de dados excede o limite de {MAX_DATA_SCAN_ENTRIES} entradas.',
                    reason_code='DATA_VOLUME_SCAN_LIMIT_EXCEEDED',
                )

            try:
                st = os.lstat(name, dir_fd=cur_fd)
            except OSError as exc:
                raise ProtectedAppError(
                    f'Entrada ilegível no volume de dados ({name}): {exc}',
                    reason_code='DATA_VOLUME_UNREADABLE_OR_TAMPERED',
                ) from exc

            if stat.S_ISLNK(st.st_mode):
                raise ProtectedAppError(
                    f'Symlink proibido detectado no volume de dados ({name}).',
                    reason_code='DATA_VOLUME_SYMLINK_DETECTED',
                )
            if st.st_uid != uid or st.st_dev != root_stat.st_dev:
                raise ProtectedAppError(
                    f'Violação de posse ou dispositivo no volume de dados ({name}).',
                    reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
                )
            if stat.S_ISDIR(st.st_mode):
                if depth + 1 > MAX_DATA_SCAN_DEPTH:
                    raise ProtectedAppError(
                        f'Volume de dados excede profundidade máxima ({MAX_DATA_SCAN_DEPTH}).',
                        reason_code='DATA_VOLUME_SCAN_LIMIT_EXCEEDED',
                    )
                try:
                    child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                except OSError as exc:
                    raise ProtectedAppError(
                        f'Subdiretório ilegível ou alterado no volume de dados ({name}): {exc}',
                        reason_code='DATA_VOLUME_UNREADABLE_OR_TAMPERED',
                    ) from exc
                open_fds.append(child_fd)
                cst = os.fstat(child_fd)
                if not stat.S_ISDIR(cst.st_mode) or cst.st_uid != uid or cst.st_dev != root_stat.st_dev:
                    raise ProtectedAppError(
                        f'Violação de posse ou dispositivo ao abrir subdiretório ({name}).',
                        reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
                    )
                try:
                    child_names = sorted(os.listdir(child_fd))
                except OSError as exc:
                    raise ProtectedAppError(
                        f'Subdiretório ilegível no volume de dados ({name}): {exc}',
                        reason_code='DATA_VOLUME_UNREADABLE_OR_TAMPERED',
                    ) from exc
                dirs_count += 1
                stack.append([child_fd, child_names, 0, depth + 1])
            elif stat.S_ISREG(st.st_mode):
                if st.st_nlink > 1:
                    raise ProtectedAppError(
                        f'Hardlink proibido detectado no volume de dados ({name}).',
                        reason_code='DATA_VOLUME_HARDLINK_DETECTED',
                    )
                files_count += 1
            else:
                raise ProtectedAppError(
                    f'Arquivo especial proibido (FIFO/socket/dispositivo) no volume de dados ({name}).',
                    reason_code='DATA_VOLUME_SPECIAL_FILE_DETECTED',
                )

        return {
            'data_volume_id': data_volume_id,
            'volume_path': str((data_root / data_volume_id).resolve()),
            'files_count': files_count,
            'dirs_count': dirs_count,
        }
    finally:
        while open_fds:
            fd = open_fds.pop()
            try:
                os.close(fd)
            except OSError:
                pass
        os.close(root_fd)


def _open_quarantine_dir(parent_fd: int, name: str, *, root_dev: int, uid: int) -> int:
    """Abre subdiretório real da quarentena restaurando 0700 via O_PATH/fstat sem seguir symlinks."""
    st = os.lstat(name, dir_fd=parent_fd)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ProtectedAppError(
            f'Entrada inesperada durante limpeza da quarentena ({name}).',
            reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
        )
    if st.st_uid != uid or st.st_dev != root_dev:
        raise ProtectedAppError(
            f'Violação de posse/dispositivo na limpeza da quarentena ({name}).',
            reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
        )
    if (st.st_mode & 0o700) != 0o700:
        pfd = os.open(name, _O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        try:
            fst = os.fstat(pfd)
            if not stat.S_ISDIR(fst.st_mode) or fst.st_uid != uid or fst.st_dev != root_dev:
                raise ProtectedAppError(
                    f'Violação de tipo/posse ao restaurar permissão na quarentena ({name}).',
                    reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
                )
            os.chmod(f'/proc/self/fd/{pfd}', 0o700)
        finally:
            os.close(pfd)

    try:
        dir_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except PermissionError:
        pfd = os.open(name, _O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        try:
            fst = os.fstat(pfd)
            if not stat.S_ISDIR(fst.st_mode) or fst.st_uid != uid or fst.st_dev != root_dev:
                raise ProtectedAppError(
                    f'Violação de tipo/posse na quarentena ({name}).',
                    reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
                )
            os.chmod(f'/proc/self/fd/{pfd}', 0o700)
        finally:
            os.close(pfd)
        dir_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)

    fst2 = os.fstat(dir_fd)
    if not stat.S_ISDIR(fst2.st_mode) or fst2.st_uid != uid or fst2.st_dev != root_dev:
        os.close(dir_fd)
        raise ProtectedAppError(
            f'Violação de posse/dispositivo após abrir quarentena ({name}).',
            reason_code='DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION',
        )
    return dir_fd


def _safe_purge_quarantined_dir(root_fd: int, quarantine_name: str, *, root_dev: int, uid: int) -> None:
    """Remove árvore quarentenada em pós-ordem via dir_fd/O_NOFOLLOW sem jamais seguir symlinks."""
    q_fd = _open_quarantine_dir(root_fd, quarantine_name, root_dev=root_dev, uid=uid)
    open_fds: list[int] = [q_fd]
    try:
        stack: list[list] = [[root_fd, quarantine_name, q_fd, sorted(os.listdir(q_fd)), 0]]
        while stack:
            frame = stack[-1]
            parent_fd, dir_name, cur_fd, names, idx = frame
            if idx >= len(names):
                stack.pop()
                closed_fd = open_fds.pop()
                os.close(closed_fd)
                os.rmdir(dir_name, dir_fd=parent_fd)
                continue

            cname = names[idx]
            frame[4] = idx + 1
            cst = os.lstat(cname, dir_fd=cur_fd)
            if stat.S_ISDIR(cst.st_mode):
                child_fd = _open_quarantine_dir(cur_fd, cname, root_dev=root_dev, uid=uid)
                open_fds.append(child_fd)
                stack.append([cur_fd, cname, child_fd, sorted(os.listdir(child_fd)), 0])
            else:
                os.unlink(cname, dir_fd=cur_fd)
    finally:
        while open_fds:
            fd = open_fds.pop()
            try:
                os.close(fd)
            except OSError:
                pass


class ProtectedAppStore:
    """Persistência transacional autoritativa v11 para aplicativos protegidos (B3.8)."""

    def __init__(self, core_service: CoreService, data_root: Path):
        self.core_service = core_service
        self.store = core_service.store
        self.data_root = Path(data_root)

    def _require_v11(self, connection) -> None:
        version = self.store._validate_schema(connection)
        if version < 11:
            raise ProtectedAppError(
                f'Execução protegida B3.8 exige banco SQLite v11+ (atual: v{version}). Execute migrate(11) explicitamente.',
                reason_code='PROTECTED_APP_SCHEMA_REQUIRED',
            )

    @staticmethod
    def _row_to_app(row, *, data_root: Path) -> dict:
        vol_id = row['data_volume_id']
        vol_path = data_root / vol_id
        return {
            'app_id': row['app_id'],
            'run_id': row['run_id'],
            'artifact_digest': row['artifact_digest'],
            'stack_profile': row['stack_profile'],
            'data_volume_id': vol_id,
            'status': row['status'],
            'data_status': row['data_status'],
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'data_label': PROTECTED_DATA_LABEL,
            'data_dir_exists': row['data_status'] == 'PRESENT' and vol_path.is_dir() and not vol_path.is_symlink(),
        }

    @staticmethod
    def _row_to_event(row) -> dict:
        return {
            'id': int(row['id']),
            'app_id': row['app_id'],
            'revision': int(row['revision']),
            'operation': row['operation'],
            'run_id': row['run_id'],
            'artifact_digest': row['artifact_digest'],
            'stack_profile': row['stack_profile'],
            'data_volume_id': row['data_volume_id'],
            'request_id': row['request_id'],
            'confirmation_sha256': row['confirmation_sha256'],
            'created_at': row['created_at'],
        }

    def get_app(self, app_id: str) -> dict | None:
        _require_app_id(app_id)
        with self.store._connection('ro') as connection:
            connection.execute('BEGIN')
            try:
                self._require_v11(connection)
                row = connection.execute(
                    'SELECT * FROM "protected_apps" WHERE app_id = ?',
                    (app_id,),
                ).fetchone()
                connection.commit()
                return self._row_to_app(row, data_root=self.data_root) if row is not None else None
            except BaseException:
                connection.rollback()
                raise

    def list_apps(self) -> list[dict]:
        with self.store._connection('ro') as connection:
            connection.execute('BEGIN')
            try:
                self._require_v11(connection)
                rows = connection.execute('SELECT * FROM "protected_apps" ORDER BY app_id').fetchall()
                connection.commit()
                return [self._row_to_app(r, data_root=self.data_root) for r in rows]
            except BaseException:
                connection.rollback()
                raise

    def list_app_events(self, app_id: str) -> list[dict]:
        _require_app_id(app_id)
        with self.store._connection('ro') as connection:
            connection.execute('BEGIN')
            try:
                self._require_v11(connection)
                rows = connection.execute(
                    'SELECT * FROM "protected_app_events" WHERE app_id = ? ORDER BY revision',
                    (app_id,),
                ).fetchall()
                connection.commit()
                return [self._row_to_event(r) for r in rows]
            except BaseException:
                connection.rollback()
                raise

    @staticmethod
    def _load_existing_app_or_fail(connection, app_id: str):
        row = connection.execute('SELECT * FROM "protected_apps" WHERE app_id = ?', (app_id,)).fetchone()
        if row is None:
            raise ProtectedAppError(
                f'Aplicativo protegido não encontrado: {app_id}.',
                reason_code='PROTECTED_APP_NOT_FOUND',
            )
        return row

    @staticmethod
    def _check_replay_non_purge(
        connection,
        *,
        operation: str,
        app_id: str,
        request_id: str,
        expected_revision: int | None,
        run_id: str | None = None,
        artifact_digest: str | None = None,
        stack_profile: str | None = None,
    ):
        existing = connection.execute(
            'SELECT * FROM "protected_app_events" WHERE request_id = ?',
            (request_id,),
        ).fetchone()
        if existing is None:
            return None
        if existing['operation'] != operation or existing['app_id'] != app_id:
            raise ConflictError('request_id já utilizado por outra operação ou aplicativo protegido.')
        if operation == 'INSTALL_APP':
            if (existing['run_id'], existing['artifact_digest'], existing['stack_profile']) != (
                run_id, artifact_digest, stack_profile
            ):
                raise ConflictError('request_id de instalação reutilizado com payload divergente.')
        elif operation == 'REMOVE_APP':
            if expected_revision != int(existing['revision']) - 1:
                raise ConflictError('request_id de remoção reutilizado com revisão divergente.')
        elif operation in ('UPDATE_APP', 'REINSTALL_APP'):
            if (expected_revision != int(existing['revision']) - 1
                    or (existing['run_id'], existing['artifact_digest'], existing['stack_profile']) != (
                        run_id, artifact_digest, stack_profile
                    )):
                raise ConflictError(f'request_id de {operation} reutilizado com payload divergente.')
        app_row = connection.execute('SELECT * FROM "protected_apps" WHERE app_id = ?', (app_id,)).fetchone()
        return app_row

    @staticmethod
    def _assert_transition_allowed(app_row, *, operation: str, expected_revision: int | None) -> None:
        status = app_row['status']
        data_status = app_row['data_status']
        if data_status == 'PURGED':
            raise ProtectedAppError(
                f'Os dados do aplicativo {app_row["app_id"]} já foram excluídos permanentemente (estado terminal).',
                reason_code='APP_DATA_ALREADY_PURGED',
            )
        if operation in ('UPDATE_APP', 'REMOVE_APP'):
            if status != 'INSTALLED':
                code = 'PROTECTED_APP_ALREADY_REMOVED' if operation == 'REMOVE_APP' else 'PROTECTED_APP_REMOVED'
                raise ProtectedAppError(
                    f'Aplicativo {app_row["app_id"]} está REMOVED; reinstale antes desta operação.',
                    reason_code=code,
                )
        elif operation == 'REINSTALL_APP':
            if status != 'REMOVED':
                raise ProtectedAppError(
                    f'Aplicativo {app_row["app_id"]} já está INSTALLED.',
                    reason_code='PROTECTED_APP_ALREADY_INSTALLED',
                )
        elif operation == 'PURGE_DATA':
            if status != 'REMOVED':
                raise ProtectedAppError(
                    f'Remova o aplicativo {app_row["app_id"]} antes de excluir permanentemente seus dados.',
                    reason_code='APP_MUST_BE_REMOVED_BEFORE_PURGE',
                )
        if expected_revision is not None and int(app_row['revision']) != expected_revision:
            raise ConflictError(
                f'Revisão divergente para {app_row["app_id"]}: esperado {expected_revision}, atual {app_row["revision"]}.'
            )

    def install_app(
        self,
        app_id: str,
        *,
        run_id: str,
        artifact_digest: str,
        stack_profile: str,
        request_id: str,
        created_at: str,
    ) -> tuple[dict, bool]:
        _require_app_id(app_id)
        require_canonical_uuid(run_id, 'Identificador da execução')
        require_sha256(artifact_digest, 'Digest do artefato')
        _require_stack_profile(stack_profile)
        _require_request_id(request_id)

        with self.store._connection('rw') as connection:
            connection.execute('BEGIN IMMEDIATE')
            created_vol_id: str | None = None
            root_fd: int | None = None
            try:
                self._require_v11(connection)
                replayed = self._check_replay_non_purge(
                    connection,
                    operation='INSTALL_APP',
                    app_id=app_id,
                    request_id=request_id,
                    expected_revision=None,
                    run_id=run_id,
                    artifact_digest=artifact_digest,
                    stack_profile=stack_profile,
                )
                if replayed is not None:
                    connection.commit()
                    return self._row_to_app(replayed, data_root=self.data_root), True

                existing_app = connection.execute(
                    'SELECT app_id FROM "protected_apps" WHERE app_id = ?',
                    (app_id,),
                ).fetchone()
                if existing_app is not None:
                    raise ConflictError(f'Aplicativo {app_id} já existe no registro protegido.')

                volume_id = secrets.token_hex(12)
                root_fd = os.open(self.data_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                os.mkdir(volume_id, 0o700, dir_fd=root_fd)
                try:
                    vol_fd = os.open(volume_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
                    try:
                        os.chmod(f'/proc/self/fd/{vol_fd}', 0o700)
                    finally:
                        os.close(vol_fd)
                except OSError:
                    os.chmod(self.data_root / volume_id, 0o700)
                created_vol_id = volume_id

                connection.execute(
                    'INSERT INTO "protected_apps" '
                    '(app_id, run_id, artifact_digest, stack_profile, data_volume_id, status, data_status, revision, created_at, updated_at) '
                    "VALUES (?, ?, ?, ?, ?, 'INSTALLED', 'PRESENT', 1, ?, ?)",
                    (app_id, run_id, artifact_digest, stack_profile, volume_id, created_at, created_at),
                )
                connection.execute(
                    'INSERT INTO "protected_app_events" '
                    '(app_id, revision, operation, run_id, artifact_digest, stack_profile, data_volume_id, request_id, confirmation_sha256, created_at) '
                    "VALUES (?, 1, 'INSTALL_APP', ?, ?, ?, ?, ?, NULL, ?)",
                    (app_id, run_id, artifact_digest, stack_profile, volume_id, request_id, created_at),
                )
                row = connection.execute('SELECT * FROM "protected_apps" WHERE app_id = ?', (app_id,)).fetchone()
                connection.commit()
                return self._row_to_app(row, data_root=self.data_root), False
            except BaseException:
                connection.rollback()
                if created_vol_id is not None and root_fd is not None:
                    try:
                        os.rmdir(created_vol_id, dir_fd=root_fd)
                    except OSError:
                        pass
                raise
            finally:
                if root_fd is not None:
                    os.close(root_fd)

    def preflight_transition(
        self,
        *,
        operation: str,
        app_id: str,
        expected_revision: int,
        request_id: str,
        run_id: str | None = None,
        artifact_digest: str | None = None,
        stack_profile: str | None = None,
    ) -> dict | None:
        """Valida replay/ConflictError/estado/revisão sem parar contêiner nem mutar banco ou disco."""
        with self.store._connection('ro') as connection:
            connection.execute('BEGIN')
            try:
                self._require_v11(connection)
                replayed = self._check_replay_non_purge(
                    connection,
                    operation=operation,
                    app_id=app_id,
                    request_id=request_id,
                    expected_revision=expected_revision,
                    run_id=run_id,
                    artifact_digest=artifact_digest,
                    stack_profile=stack_profile,
                )
                if replayed is not None:
                    connection.commit()
                    return self._row_to_app(replayed, data_root=self.data_root)
                app_row = self._load_existing_app_or_fail(connection, app_id)
                self._assert_transition_allowed(app_row, operation=operation, expected_revision=expected_revision)
                connection.commit()
                return None
            except BaseException:
                connection.rollback()
                raise

    def apply_transition(
        self,
        *,
        operation: str,
        app_id: str,
        expected_revision: int,
        request_id: str,
        created_at: str,
        run_id: str | None = None,
        artifact_digest: str | None = None,
        stack_profile: str | None = None,
    ) -> tuple[dict, bool]:
        with self.store._connection('rw') as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                self._require_v11(connection)
                replayed = self._check_replay_non_purge(
                    connection,
                    operation=operation,
                    app_id=app_id,
                    request_id=request_id,
                    expected_revision=expected_revision,
                    run_id=run_id,
                    artifact_digest=artifact_digest,
                    stack_profile=stack_profile,
                )
                if replayed is not None:
                    connection.commit()
                    return self._row_to_app(replayed, data_root=self.data_root), True

                app_row = self._load_existing_app_or_fail(connection, app_id)
                self._assert_transition_allowed(app_row, operation=operation, expected_revision=expected_revision)

                next_rev = expected_revision + 1
                vol_id = app_row['data_volume_id']
                if operation == 'REMOVE_APP':
                    eff_run_id = app_row['run_id']
                    eff_digest = app_row['artifact_digest']
                    eff_stack = app_row['stack_profile']
                    next_status = 'REMOVED'
                elif operation in ('UPDATE_APP', 'REINSTALL_APP'):
                    eff_run_id = run_id
                    eff_digest = artifact_digest
                    eff_stack = stack_profile
                    next_status = 'INSTALLED'
                else:
                    raise ProtectedAppError(f'Operação não suportada: {operation}.', reason_code='INVALID_OPERATION')

                changed = connection.execute(
                    'UPDATE "protected_apps" '
                    'SET run_id = ?, artifact_digest = ?, stack_profile = ?, status = ?, revision = ?, updated_at = ? '
                    'WHERE app_id = ? AND revision = ?',
                    (eff_run_id, eff_digest, eff_stack, next_status, next_rev, created_at, app_id, expected_revision),
                ).rowcount
                if changed != 1:
                    raise ConflictError(f'Conflito concorrente ao atualizar {app_id}.')

                connection.execute(
                    'INSERT INTO "protected_app_events" '
                    '(app_id, revision, operation, run_id, artifact_digest, stack_profile, data_volume_id, request_id, confirmation_sha256, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)',
                    (app_id, next_rev, operation, eff_run_id, eff_digest, eff_stack, vol_id, request_id, created_at),
                )
                row = connection.execute('SELECT * FROM "protected_apps" WHERE app_id = ?', (app_id,)).fetchone()
                connection.commit()
                return self._row_to_app(row, data_root=self.data_root), False
            except BaseException:
                connection.rollback()
                raise

    def purge_data(
        self,
        app_id: str,
        *,
        expected_revision: int,
        request_id: str,
        confirmation_phrase: object,
        confirmation_sha256: object,
        created_at: str,
    ) -> tuple[dict, bool]:
        _require_app_id(app_id)
        _require_expected_revision(expected_revision)
        _require_request_id(request_id)
        uid = os.getuid()

        with self.store._connection('rw') as connection:
            connection.execute('BEGIN IMMEDIATE')
            root_fd: int | None = None
            quarantined_name: str | None = None
            vol_id_for_rollback: str | None = None
            root_dev: int | None = None
            committed = False
            try:
                self._require_v11(connection)
                existing = connection.execute(
                    'SELECT * FROM "protected_app_events" WHERE request_id = ?',
                    (request_id,),
                ).fetchone()
                if existing is not None:
                    if existing['operation'] != 'PURGE_DATA' or existing['app_id'] != app_id:
                        raise ConflictError('request_id já utilizado por outra operação ou aplicativo protegido.')
                    if expected_revision != int(existing['revision']) - 1:
                        raise ConflictError('request_id de PURGE_DATA reutilizado com revisão divergente.')
                    if not isinstance(confirmation_phrase, str) or not isinstance(confirmation_sha256, str):
                        raise ConflictError('request_id de PURGE_DATA reutilizado com confirmação ausente ou inválida.')
                    expected_phrase = f"DELETE-USER-DATA:{app_id}:{existing['data_volume_id']}"
                    if (not hmac.compare_digest(confirmation_sha256, existing['confirmation_sha256'])
                            or not hmac.compare_digest(confirmation_phrase, expected_phrase)):
                        raise ConflictError('request_id de PURGE_DATA reutilizado com confirmação divergente.')
                    app_row = connection.execute(
                        'SELECT * FROM "protected_apps" WHERE app_id = ?',
                        (app_id,),
                    ).fetchone()
                    connection.commit()
                    committed = True
                    return self._row_to_app(app_row, data_root=self.data_root), True

                app_row = self._load_existing_app_or_fail(connection, app_id)
                self._assert_transition_allowed(app_row, operation='PURGE_DATA', expected_revision=expected_revision)

                vol_id = app_row['data_volume_id']
                expected_phrase = f'DELETE-USER-DATA:{app_id}:{vol_id}'
                expected_sha = compute_purge_confirmation_sha256(app_id, vol_id, expected_revision)

                if (not isinstance(confirmation_phrase, str)
                        or not confirmation_phrase.strip()
                        or not isinstance(confirmation_sha256, str)
                        or not confirmation_sha256.strip()):
                    raise ProtectedAppError(
                        'Exclusão permanente de dados exige confirmation_phrase e confirmation_sha256 explícitos.',
                        reason_code='DATA_PURGE_CONFIRMATION_REQUIRED',
                    )
                if (not hmac.compare_digest(confirmation_phrase, expected_phrase)
                        or not hmac.compare_digest(confirmation_sha256, expected_sha)):
                    raise ProtectedAppError(
                        'Confirmação explícita para exclusão de dados não confere com o desafio emitido pelo Core.',
                        reason_code='DATA_PURGE_CONFIRMATION_MISMATCH',
                    )

                # Passo 2: quarentena atômica via dir_fd antes do commit
                try:
                    root_fd = os.open(self.data_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                except OSError as exc:
                    raise ProtectedAppError(
                        f'protected_data_root inválido ou symlink: {exc}',
                        reason_code='DATA_ROOT_INVALID',
                    ) from exc
                root_stat = os.fstat(root_fd)
                if root_stat.st_uid != uid or (root_stat.st_mode & 0o077) != 0:
                    raise ProtectedAppError(
                        'protected_data_root com posse ou permissões inválidas.',
                        reason_code='DATA_ROOT_PERMISSIONS_TOO_OPEN',
                    )
                root_dev = root_stat.st_dev

                try:
                    vol_st = os.lstat(vol_id, dir_fd=root_fd)
                except FileNotFoundError:
                    vol_st = None
                except OSError as exc:
                    raise ProtectedAppError(
                        f'Falha ao inspecionar volume antes da purga: {exc}',
                        reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
                    ) from exc

                if vol_st is not None:
                    if stat.S_ISLNK(vol_st.st_mode):
                        raise ProtectedAppError(
                            f'Symlink proibido no volume de dados ({vol_id}).',
                            reason_code='DATA_VOLUME_SYMLINK_DETECTED',
                        )
                    if not stat.S_ISDIR(vol_st.st_mode) or vol_st.st_uid != uid or vol_st.st_dev != root_dev:
                        raise ProtectedAppError(
                            f'Volume de dados ({vol_id}) possui tipo, posse ou dispositivo inválido.',
                            reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
                        )
                    q_name = f'.purging-{vol_id}-{secrets.token_hex(6)}'
                    os.rename(vol_id, q_name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                    quarantined_name = q_name
                    vol_id_for_rollback = vol_id
                    q_st = os.lstat(q_name, dir_fd=root_fd)
                    if (not stat.S_ISDIR(q_st.st_mode)
                            or (q_st.st_dev, q_st.st_ino) != (vol_st.st_dev, vol_st.st_ino)):
                        raise ProtectedAppError(
                            'Inode ou tipo divergiu após quarentena do volume de dados.',
                            reason_code='DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION',
                        )

                next_rev = expected_revision + 1
                changed = connection.execute(
                    "UPDATE \"protected_apps\" SET data_status = 'PURGED', revision = ?, updated_at = ? "
                    "WHERE app_id = ? AND revision = ? AND status = 'REMOVED' AND data_status = 'PRESENT'",
                    (next_rev, created_at, app_id, expected_revision),
                ).rowcount
                if changed != 1:
                    raise ConflictError(f'Conflito concorrente ao registrar purga de dados para {app_id}.')

                connection.execute(
                    'INSERT INTO "protected_app_events" '
                    '(app_id, revision, operation, run_id, artifact_digest, stack_profile, data_volume_id, request_id, confirmation_sha256, created_at) '
                    "VALUES (?, ?, 'PURGE_DATA', ?, ?, ?, ?, ?, ?, ?)",
                    (
                        app_id,
                        next_rev,
                        app_row['run_id'],
                        app_row['artifact_digest'],
                        app_row['stack_profile'],
                        vol_id,
                        request_id,
                        expected_sha,
                        created_at,
                    ),
                )
                updated_row = connection.execute(
                    'SELECT * FROM "protected_apps" WHERE app_id = ?',
                    (app_id,),
                ).fetchone()
                connection.commit()
                committed = True
                result = self._row_to_app(updated_row, data_root=self.data_root)
            except BaseException:
                connection.rollback()
                if not committed and quarantined_name is not None and vol_id_for_rollback is not None and root_fd is not None:
                    try:
                        os.rename(quarantined_name, vol_id_for_rollback, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                    except OSError:
                        pass
                raise
            finally:
                if not committed and root_fd is not None:
                    os.close(root_fd)
                    root_fd = None

        # Passo 3: somente após commit bem-sucedido, remove a árvore quarentenada sem seguir symlinks
        try:
            if quarantined_name is not None and root_fd is not None and root_dev is not None:
                _safe_purge_quarantined_dir(root_fd, quarantined_name, root_dev=root_dev, uid=uid)
        finally:
            if root_fd is not None:
                os.close(root_fd)

        result['data_dir_exists'] = False
        return result, False


@dataclass
class _ActiveProtectedSession:
    app_id: str
    artifact_digest: str
    data_volume_id: str
    data_dir: Path
    ipc_dir: Path
    process: ArtifactPreviewProcess


class ProtectedAppManager:
    """Gerencia instalação, execução, atualização, remoção e exclusão segura de apps B3.8."""

    def __init__(
        self,
        *,
        core_service: CoreService,
        trust_store: TrustStore,
        data_root: Path | str | None = None,
        runtime_manager: RuntimeManager | None = None,
        require_isolated_netns: bool = True,
    ):
        self.core_service = core_service
        self.trust_store = trust_store
        self.runtime_manager = runtime_manager or RuntimeManager()
        self.require_isolated_netns = require_isolated_netns
        target_root = Path(data_root) if data_root is not None else default_protected_data_root()
        self.data_root = ensure_and_validate_protected_data_root(
            target_root,
            trust_store=trust_store,
            db_path=core_service.store.path,
        )
        self._app_store = ProtectedAppStore(core_service, self.data_root)
        self._lock = threading.Lock()
        self._sessions: dict[str, _ActiveProtectedSession] = {}

    def __enter__(self) -> 'ProtectedAppManager':
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.stop_all()

    def _cleanup_session_runtime_only(self, session: _ActiveProtectedSession) -> bool:
        cleanup_ok = False
        try:
            cleanup_ok = session.process.stop()
        finally:
            shutil.rmtree(session.ipc_dir, ignore_errors=True)
        return cleanup_ok

    def has_active_sessions(self) -> bool:
        """Retorna True se houver app protegido em execução neste processo."""
        with self._lock:
            return any(sess.process.is_running() for sess in self._sessions.values())

    def _stop_session_if_active_locked(self, app_id: str) -> bool:
        session = self._sessions.pop(app_id, None)
        if session is None:
            return False
        was_running = session.process.is_running()
        self._cleanup_session_runtime_only(session)
        return was_running

    def _enrich_app(self, app: dict | None) -> dict | None:
        if app is None:
            return None
        sess = self._sessions.get(app['app_id'])
        running = bool(
            sess is not None
            and app['status'] == 'INSTALLED'
            and app['data_status'] == 'PRESENT'
            and sess.artifact_digest == app['artifact_digest']
            and sess.process.is_running()
        )
        out = dict(app)
        out['running'] = running
        if running and sess is not None:
            out['data_mount_options'] = list(sess.process.data_mount_options)
            out['data_mount_hardened'] = bool(sess.process.data_mount_hardened)
        return out

    def _require_delivered_artifact(
        self,
        *,
        run_id: str,
        artifact_digest: str,
        expected_stack_profile: str | None = None,
    ) -> tuple[Path, object, str]:
        require_canonical_uuid(run_id, 'Identificador da execução')
        require_sha256(artifact_digest, 'Digest do artefato')
        if expected_stack_profile is not None:
            _require_stack_profile(expected_stack_profile)

        try:
            summary = self.core_service.delivery_summary(run_id, trust_store=self.trust_store)
        except CoreError as exc:
            raise ProtectedAppError(
                f'Execução não elegível para entrega protegida: {exc}',
                reason_code='ARTIFACT_NOT_DELIVERED',
            ) from exc

        if (summary.get('delivery_stage') != 'DELIVERED'
                or summary.get('run_state') != 'DONE'
                or not summary.get('artifact_intact')
                or not summary.get('at_passed')
                or not summary.get('smoke_passed')
                or summary.get('has_unknown_pendencies')
                or summary.get('current_artifact_digest') != artifact_digest):
            raise ProtectedAppError(
                f'Execução {run_id} não está oficialmente DELIVERED para o artefato {artifact_digest}.',
                reason_code='ARTIFACT_NOT_DELIVERED',
            )

        try:
            artifact_dir, art_manifest = self.trust_store.verify_artifact(artifact_digest)
        except TrustStoreError as exc:
            raise ProtectedAppError(
                f'Falha de integridade do artefato entregue: {exc}',
                reason_code='ARTIFACT_INTEGRITY_VIOLATION',
            ) from exc

        try:
            descriptor = load_app_descriptor(artifact_dir)
        except PreviewError as exc:
            raise ProtectedAppError(
                f'Descritor do artefato entregue inválido: {exc}',
                reason_code=exc.reason_code,
            ) from exc

        manifest_stack = _require_stack_profile(art_manifest.get('stack_profile'))
        if expected_stack_profile is not None and expected_stack_profile != manifest_stack:
            raise ProtectedAppError(
                f'stack_profile informado ({expected_stack_profile}) diverge do manifesto ({manifest_stack}).',
                reason_code='STACK_PROFILE_MISMATCH',
            )
        return artifact_dir, descriptor, manifest_stack

    def install_app(
        self,
        app_id: str,
        *,
        run_id: str,
        artifact_digest: str,
        request_id: str,
        stack_profile: str | None = None,
    ) -> dict:
        _require_app_id(app_id)
        _require_request_id(request_id)
        with self._lock:
            self.data_root = ensure_and_validate_protected_data_root(
                self.data_root,
                trust_store=self.trust_store,
                db_path=self.core_service.store.path,
            )
            _artifact_dir, _desc, resolved_stack = self._require_delivered_artifact(
                run_id=run_id,
                artifact_digest=artifact_digest,
                expected_stack_profile=stack_profile,
            )
            app, replayed = self._app_store.install_app(
                app_id,
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=resolved_stack,
                request_id=request_id,
                created_at=_utc_now(),
            )
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {**enriched, 'operation': 'INSTALL_APP', 'replayed': replayed, 'data_preserved': True}

    def update_app(
        self,
        app_id: str,
        *,
        expected_revision: int,
        run_id: str,
        artifact_digest: str,
        request_id: str,
        stack_profile: str | None = None,
    ) -> dict:
        _require_app_id(app_id)
        _require_expected_revision(expected_revision)
        _require_request_id(request_id)
        with self._lock:
            # 1. Pré-checagens sem parar contêiner nem tocar disco (MAJOR-1)
            _artifact_dir, _desc, resolved_stack = self._require_delivered_artifact(
                run_id=run_id,
                artifact_digest=artifact_digest,
                expected_stack_profile=stack_profile,
            )
            replayed_app = self._app_store.preflight_transition(
                operation='UPDATE_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=resolved_stack,
            )
            if replayed_app is not None:
                enriched = self._enrich_app(replayed_app)
                assert enriched is not None
                return {**enriched, 'operation': 'UPDATE_APP', 'replayed': True, 'data_preserved': True}

            # 2. Somente após validações passarem: parar contêiner ativo (se houver) e validar /data
            self._stop_session_if_active_locked(app_id)
            current = self._app_store.get_app(app_id)
            if current is None:
                raise ProtectedAppError(f'Aplicativo protegido não encontrado: {app_id}.', reason_code='PROTECTED_APP_NOT_FOUND')
            validate_and_scan_protected_data_dir(self.data_root, current['data_volume_id'])

            # 3. Persistir transição; mantém app parado até start_app explícito
            app, replayed = self._app_store.apply_transition(
                operation='UPDATE_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                created_at=_utc_now(),
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=resolved_stack,
            )
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {**enriched, 'operation': 'UPDATE_APP', 'replayed': replayed, 'data_preserved': True}

    def start_app(
        self,
        app_id: str,
        *,
        ready_timeout: float = 12.0,
        limits: ResourceLimits | None = None,
    ) -> dict:
        _require_app_id(app_id)
        with self._lock:
            app = self._app_store.get_app(app_id)
            if app is None:
                raise ProtectedAppError(
                    f'Aplicativo protegido não encontrado: {app_id}.',
                    reason_code='PROTECTED_APP_NOT_FOUND',
                )
            if app['data_status'] == 'PURGED':
                self._stop_session_if_active_locked(app_id)
                raise ProtectedAppError(
                    f'Os dados do aplicativo {app_id} já foram excluídos permanentemente (estado terminal).',
                    reason_code='APP_DATA_ALREADY_PURGED',
                )
            if app['status'] == 'REMOVED':
                self._stop_session_if_active_locked(app_id)
                raise ProtectedAppError(
                    f'Aplicativo {app_id} está REMOVED; reinstale antes de iniciar.',
                    reason_code='PROTECTED_APP_REMOVED',
                )

            existing_sess = self._sessions.get(app_id)
            if existing_sess is not None:
                if existing_sess.artifact_digest == app['artifact_digest'] and existing_sess.process.is_running():
                    self._require_delivered_artifact(
                        run_id=app['run_id'],
                        artifact_digest=app['artifact_digest'],
                        expected_stack_profile=app['stack_profile'],
                    )
                    enriched = self._enrich_app(app)
                    assert enriched is not None
                    return {
                        **enriched,
                        'already_running': True,
                        'preview_mode': 'protected',
                        'data_preserved': True,
                        'container_name': existing_sess.process.container_name,
                    }
                self._sessions.pop(app_id, None)
                self._cleanup_session_runtime_only(existing_sess)

            self.data_root = ensure_and_validate_protected_data_root(
                self.data_root,
                trust_store=self.trust_store,
                db_path=self.core_service.store.path,
            )
            artifact_dir, descriptor, _stack = self._require_delivered_artifact(
                run_id=app['run_id'],
                artifact_digest=app['artifact_digest'],
                expected_stack_profile=app['stack_profile'],
            )
            validate_and_scan_protected_data_dir(self.data_root, app['data_volume_id'])

            data_dir = (self.data_root / app['data_volume_id']).resolve(strict=True)
            ipc_dir = allocate_preview_ipc_dir(prefix='udh-prot-ipc-')
            proc: ArtifactPreviewProcess | None = None
            try:
                effective_limits = limits or DEFAULT_PROTECTED_LIMITS
                proc = self.runtime_manager.start_artifact_preview(
                    artifact_dir=artifact_dir,
                    data_dir=data_dir,
                    ipc_dir=ipc_dir,
                    entrypoint=descriptor.entrypoint,
                    preview_mode='protected',
                    limits=effective_limits,
                    ready_timeout=ready_timeout,
                    forbidden_rw_roots=(self.trust_store.root, self.core_service.store.path),
                    harden_data_mount=True,
                    allow_mount_options_fallback=True,
                )
                ready_resp = uds_http_request(
                    ipc_dir,
                    method='GET',
                    path=descriptor.ready_path,
                    timeout=min(ready_timeout, 10.0),
                    require_isolated_netns=self.require_isolated_netns,
                )
                if ready_resp.status < 200 or ready_resp.status >= 400:
                    raise ProtectedAppError(
                        f'App protegido não respondeu prontidão saudável em {descriptor.ready_path} (HTTP {ready_resp.status}).',
                        reason_code='PROTECTED_APP_NOT_READY',
                        category='FUNCTIONAL_FAILURE',
                    )
            except BaseException as exc:
                try:
                    if proc is not None:
                        proc.stop()
                finally:
                    shutil.rmtree(ipc_dir, ignore_errors=True)
                if isinstance(exc, (ProtectedAppError, ConflictError)):
                    raise
                if isinstance(exc, (RuntimeIsolationError, PreviewError)):
                    cat = 'POLICY_VIOLATION' if (
                        isinstance(exc, RuntimeIsolationError)
                        or getattr(exc, 'reason_code', '') in _UDS_POLICY_REASON_CODES
                    ) else 'FUNCTIONAL_FAILURE'
                    raise ProtectedAppError(
                        str(exc),
                        reason_code=getattr(exc, 'reason_code', 'PROTECTED_APP_START_FAILED'),
                        category=cat,
                    ) from exc
                raise

            session = _ActiveProtectedSession(
                app_id=app_id,
                artifact_digest=app['artifact_digest'],
                data_volume_id=app['data_volume_id'],
                data_dir=data_dir,
                ipc_dir=ipc_dir,
                process=proc,
            )
            self._sessions[app_id] = session
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {
                **enriched,
                'already_running': False,
                'preview_mode': 'protected',
                'data_preserved': True,
                'container_name': proc.container_name,
            }

    def request_app(
        self,
        app_id: str,
        *,
        method: str = 'GET',
        path: str = '/',
        headers: Sequence[tuple[str, str]] = (),
        body: bytes = b'',
        timeout: float = 15.0,
    ) -> UdsHttpResponse:
        _require_app_id(app_id)
        with self._lock:
            session = self._sessions.get(app_id)
            if session is None or not session.process.is_running():
                if session is not None:
                    self._sessions.pop(app_id, None)
                    self._cleanup_session_runtime_only(session)
                raise ProtectedAppError(
                    f'Aplicativo protegido {app_id} não está em execução.',
                    reason_code='PROTECTED_APP_NOT_RUNNING',
                    category='FUNCTIONAL_FAILURE',
                )
            ipc_dir = session.ipc_dir

        try:
            return uds_http_request(
                ipc_dir,
                method=method,
                path=path,
                headers=headers,
                body=body,
                timeout=timeout,
                require_isolated_netns=self.require_isolated_netns,
            )
        except PreviewError as exc:
            cat = 'POLICY_VIOLATION' if exc.reason_code in _UDS_POLICY_REASON_CODES else 'FUNCTIONAL_FAILURE'
            raise ProtectedAppError(str(exc), reason_code=exc.reason_code, category=cat) from exc

    def _stop_app_locked(self, app_id: str) -> dict:
        app = self._app_store.get_app(app_id)
        if app is None:
            raise ProtectedAppError(
                f'Aplicativo protegido não encontrado: {app_id}.',
                reason_code='PROTECTED_APP_NOT_FOUND',
            )
        was_running = self._stop_session_if_active_locked(app_id)
        if app['data_status'] == 'PRESENT':
            data_preserved = True
            try:
                validate_and_scan_protected_data_dir(self.data_root, app['data_volume_id'])
                data_integrity_ok = True
                data_integrity_reason = None
            except ProtectedAppError as exc:
                data_integrity_ok = False
                data_integrity_reason = exc.reason_code
        else:
            data_preserved = False
            data_integrity_ok = False
            data_integrity_reason = 'APP_DATA_ALREADY_PURGED'

        enriched = self._enrich_app(app)
        assert enriched is not None
        return {
            **enriched,
            'stopped': True,
            'was_running': was_running,
            'running': False,
            'data_preserved': data_preserved,
            'data_integrity_ok': data_integrity_ok,
            'data_integrity_reason': data_integrity_reason,
        }

    def stop_app(self, app_id: str) -> dict:
        _require_app_id(app_id)
        with self._lock:
            return self._stop_app_locked(app_id)

    def restart_app(
        self,
        app_id: str,
        *,
        ready_timeout: float = 12.0,
        limits: ResourceLimits | None = None,
    ) -> dict:
        _require_app_id(app_id)
        with self._lock:
            stop_info = self._stop_app_locked(app_id)
            if stop_info['data_status'] == 'PRESENT' and not stop_info['data_integrity_ok']:
                raise ProtectedAppError(
                    f'Integridade de /data comprometida após parada ({stop_info["data_integrity_reason"]}).',
                    reason_code=stop_info['data_integrity_reason'] or 'DATA_VOLUME_UNREADABLE_OR_TAMPERED',
                )
        started = self.start_app(app_id, ready_timeout=ready_timeout, limits=limits)
        return {**started, 'restarted': True, 'previous_stopped': stop_info['was_running']}

    def remove_app(self, app_id: str, *, expected_revision: int, request_id: str) -> dict:
        _require_app_id(app_id)
        _require_expected_revision(expected_revision)
        _require_request_id(request_id)
        with self._lock:
            # 1. Pré-checagens sem parar contêiner nem tocar disco (MAJOR-1)
            replayed_app = self._app_store.preflight_transition(
                operation='REMOVE_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
            )
            if replayed_app is not None:
                enriched = self._enrich_app(replayed_app)
                assert enriched is not None
                return {**enriched, 'operation': 'REMOVE_APP', 'replayed': True, 'data_preserved': True}

            # 2. Encerrar contêiner ativo e remover apenas ipc_dir, preservando /data
            self._stop_session_if_active_locked(app_id)

            # 3. Registrar remoção preservando data_status='PRESENT'
            app, replayed = self._app_store.apply_transition(
                operation='REMOVE_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                created_at=_utc_now(),
            )
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {**enriched, 'operation': 'REMOVE_APP', 'replayed': replayed, 'data_preserved': True}

    def reinstall_app(
        self,
        app_id: str,
        *,
        expected_revision: int,
        run_id: str,
        artifact_digest: str,
        request_id: str,
        stack_profile: str | None = None,
    ) -> dict:
        _require_app_id(app_id)
        _require_expected_revision(expected_revision)
        _require_request_id(request_id)
        with self._lock:
            _artifact_dir, _desc, resolved_stack = self._require_delivered_artifact(
                run_id=run_id,
                artifact_digest=artifact_digest,
                expected_stack_profile=stack_profile,
            )
            replayed_app = self._app_store.preflight_transition(
                operation='REINSTALL_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=resolved_stack,
            )
            if replayed_app is not None:
                enriched = self._enrich_app(replayed_app)
                assert enriched is not None
                return {**enriched, 'operation': 'REINSTALL_APP', 'replayed': True, 'data_preserved': True}

            current = self._app_store.get_app(app_id)
            if current is None:
                raise ProtectedAppError(f'Aplicativo protegido não encontrado: {app_id}.', reason_code='PROTECTED_APP_NOT_FOUND')
            validate_and_scan_protected_data_dir(self.data_root, current['data_volume_id'])

            app, replayed = self._app_store.apply_transition(
                operation='REINSTALL_APP',
                app_id=app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                created_at=_utc_now(),
                run_id=run_id,
                artifact_digest=artifact_digest,
                stack_profile=resolved_stack,
            )
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {**enriched, 'operation': 'REINSTALL_APP', 'replayed': replayed, 'data_preserved': True}

    def issue_data_purge_confirmation(self, app_id: str) -> dict:
        _require_app_id(app_id)
        with self._lock:
            app = self._app_store.get_app(app_id)
            if app is None:
                raise ProtectedAppError(
                    f'Aplicativo protegido não encontrado: {app_id}.',
                    reason_code='PROTECTED_APP_NOT_FOUND',
                )
            if app['data_status'] == 'PURGED':
                raise ProtectedAppError(
                    f'Os dados do aplicativo {app_id} já foram excluídos permanentemente.',
                    reason_code='APP_DATA_ALREADY_PURGED',
                )
            if app['status'] != 'REMOVED':
                raise ProtectedAppError(
                    f'Remova o aplicativo {app_id} antes de solicitar exclusão de dados.',
                    reason_code='APP_MUST_BE_REMOVED_BEFORE_PURGE',
                )
            vol_id = app['data_volume_id']
            rev = app['revision']
            return {
                'app_id': app_id,
                'data_volume_id': vol_id,
                'expected_revision': rev,
                'confirmation_phrase': f'DELETE-USER-DATA:{app_id}:{vol_id}',
                'confirmation_sha256': compute_purge_confirmation_sha256(app_id, vol_id, rev),
                'warning': 'A exclusão de dados do usuário é permanente e irreversível.',
            }

    def purge_app_data(
        self,
        app_id: str,
        *,
        expected_revision: int,
        request_id: str,
        confirmation_phrase: object,
        confirmation_sha256: object,
    ) -> dict:
        _require_app_id(app_id)
        _require_expected_revision(expected_revision)
        _require_request_id(request_id)
        with self._lock:
            session = self._sessions.get(app_id)
            if session is not None and session.process.is_running():
                raise ProtectedAppError(
                    f'Aplicativo {app_id} possui contêiner ativo; remova-o antes de purgar os dados.',
                    reason_code='APP_MUST_BE_REMOVED_BEFORE_PURGE',
                )
            app, replayed = self._app_store.purge_data(
                app_id,
                expected_revision=expected_revision,
                request_id=request_id,
                confirmation_phrase=confirmation_phrase,
                confirmation_sha256=confirmation_sha256,
                created_at=_utc_now(),
            )
            enriched = self._enrich_app(app)
            assert enriched is not None
            return {
                **enriched,
                'operation': 'PURGE_DATA',
                'replayed': replayed,
                'data_purged': True,
                'data_dir_exists': False,
            }

    def get_app(self, app_id: str) -> dict | None:
        _require_app_id(app_id)
        with self._lock:
            return self._enrich_app(self._app_store.get_app(app_id))

    def list_apps(self) -> list[dict]:
        with self._lock:
            return [self._enrich_app(item) for item in self._app_store.list_apps()]

    def list_app_events(self, app_id: str) -> list[dict]:
        _require_app_id(app_id)
        with self._lock:
            return self._app_store.list_app_events(app_id)

    def stop_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._cleanup_session_runtime_only(session)
