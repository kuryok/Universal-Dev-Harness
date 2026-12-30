"""Registro multi-projeto persistente e isolado (FE-23 T1, 100% Python 3 stdlib).

Cada projeto gerenciado vive sob `<projects_root>/projects/<project_id>/` com
`core/udh.sqlite` (v13), `core/trust_store/` e `workspace/` estritamente disjuntos.
O cofre de credenciais B1.5 permanece global à instância em `<projects_root>/_shared/credentials`.
"""
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from uuid import uuid4

from .domain import CoreError
from .service import CoreService
from .store import SQLiteStore
from .trust_store import TrustStore

MAX_MANAGED_PROJECTS = 64
DEFAULT_PROJECT_ID = 'default'
DEFAULT_PROJECT_NAME = 'Projeto padrão'
INITIAL_PROJECT_NAME = 'Projeto inicial'
INITIAL_PROJECT_REQUEST_ID = 'bootstrap-initial-project'
PROJECT_NAME_MAX_CHARS = 80
PROJECT_DESCRIPTION_MAX_CHARS = 280
REQUEST_ID_MAX_CHARS = 256
PROJECT_ID_RE = re.compile(
    r'^(?:default|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$'
)
UUID_V4_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
)
REGISTRY_SCHEMA_VERSION = 1

_CAPABILITY_KEYS = (
    'has_workspace',
    'has_git_dir',
    'has_docs_root',
    'has_protected_data_root',
    'has_exports_root',
    'discovery_enabled',
)

_PROJECTS_TABLE_SQL = """CREATE TABLE projects (
    project_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    name_normalized TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    request_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK (schema_version = 13)
)"""
_META_TABLE_SQL = """CREATE TABLE registry_meta (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    active_project_id TEXT NOT NULL REFERENCES projects(project_id),
    updated_at TEXT NOT NULL
)"""


class ProjectRegistryError(CoreError):
    """Erro determinístico do registro multi-projeto sem expor caminhos do host."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = 'PROJECT_REGISTRY_ERROR',
        status_code: int = 400,
        category: str = 'FUNCTIONAL_FAILURE',
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.status_code = status_code
        self.category = category


@dataclass(frozen=True)
class ManagedProjectPaths:
    project_id: str
    root_dir: Path
    core_dir: Path
    db_path: Path
    trust_store_dir: Path
    workspace_dir: Path


@dataclass(frozen=True)
class ProjectEntry:
    project_id: str
    name: str
    description: str
    managed: bool
    created_at: str | None
    schema_version: int | None
    paths: ManagedProjectPaths | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def validate_project_id(raw, *, allow_default: bool = True) -> str:
    if type(raw) is not str or not PROJECT_ID_RE.fullmatch(raw):
        raise ProjectRegistryError(
            'Identificador de projeto inválido.',
            reason_code='INVALID_PROJECT_ID',
            status_code=400,
        )
    if not allow_default and raw == DEFAULT_PROJECT_ID:
        raise ProjectRegistryError(
            'Identificador de projeto reservado.',
            reason_code='INVALID_PROJECT_ID',
            status_code=400,
        )
    return raw


def validate_project_name(raw) -> str:
    if type(raw) is not str or _has_control_chars(raw):
        raise ProjectRegistryError(
            'Nome do projeto inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > PROJECT_NAME_MAX_CHARS:
        raise ProjectRegistryError(
            f'Nome do projeto deve ter entre 1 e {PROJECT_NAME_MAX_CHARS} caracteres.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    return cleaned


def validate_project_description(raw) -> str:
    if type(raw) is not str or _has_control_chars(raw):
        raise ProjectRegistryError(
            'Descrição do projeto inválida.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    cleaned = raw.strip()
    if len(cleaned) > PROJECT_DESCRIPTION_MAX_CHARS:
        raise ProjectRegistryError(
            f'Descrição do projeto excede {PROJECT_DESCRIPTION_MAX_CHARS} caracteres.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    return cleaned


def validate_project_request_id(raw) -> str:
    if type(raw) is not str or _has_control_chars(raw):
        raise ProjectRegistryError(
            'Identificador da requisição inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    if not raw or raw != raw.strip() or len(raw) > REQUEST_ID_MAX_CHARS:
        raise ProjectRegistryError(
            f'Identificador da requisição deve ter entre 1 e {REQUEST_ID_MAX_CHARS} caracteres sem espaços externos.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    return raw


def validate_existing_real_dir(raw: str | Path, label: str) -> Path:
    """Valida diretório absoluto existente sem symlinks em nenhum componente."""
    if not isinstance(raw, (str, Path)):
        raise ProjectRegistryError(
            f'{label} inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    raw_str = os.fspath(raw)
    if not raw_str or '\x00' in raw_str:
        raise ProjectRegistryError(
            f'{label} vazio ou inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    raw_segments = [seg for chunk in raw_str.split('/') for seg in chunk.split('\\')]
    candidate = Path(raw_str)
    if not candidate.is_absolute():
        raise ProjectRegistryError(
            f'{label} deve ser um caminho absoluto.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    if any(seg in ('.', '..') for seg in raw_segments) or any(part in ('.', '..') for part in candidate.parts):
        raise ProjectRegistryError(
            f'{label} contém segmento inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    parts = candidate.parts
    if not parts:
        raise ProjectRegistryError(
            f'{label} inválido.',
            reason_code='INVALID_PROJECT_INPUT',
            status_code=400,
        )
    prefix = Path(parts[0])
    last_stat = None
    for part in (None, *parts[1:]):
        if part is not None:
            prefix = prefix / part
        try:
            st = os.lstat(prefix)
        except OSError as exc:
            raise ProjectRegistryError(
                f'{label} ausente ou inacessível.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            raise ProjectRegistryError(
                f'{label} não pode conter links simbólicos.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
        last_stat = st
    if last_stat is None or not stat.S_ISDIR(last_stat.st_mode):
        raise ProjectRegistryError(
            f'{label} deve ser um diretório regular existente.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        )
    if hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'):
        try:
            fd = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise ProjectRegistryError(
                f'{label} inacessível ou com link simbólico proibido.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            ) from exc
        os.close(fd)
        if os.path.realpath(candidate) != str(candidate):
            raise ProjectRegistryError(
                f'Resolução real de {label} diverge do caminho esperado.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
    return candidate.resolve(strict=True)


def _validate_regular_file_nofollow(path: Path, label: str, *, allow_missing: bool = False) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if allow_missing:
            return False
        raise ProjectRegistryError(
            f'{label} ausente.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        ) from None
    except OSError as exc:
        raise ProjectRegistryError(
            f'{label} inacessível.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        ) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise ProjectRegistryError(
            f'{label} deve ser um arquivo regular sem links simbólicos.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        )
    if os.name == 'posix' and st.st_uid != os.getuid():
        raise ProjectRegistryError(
            f'{label} pertence a outro usuário.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        )
    return True


def _ensure_dir_0700(parent: Path, name: str, label: str) -> Path:
    target = parent / name
    if os.path.lexists(target):
        st = os.lstat(target)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ProjectRegistryError(
                f'{label} inválido ou link simbólico proibido.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
    else:
        try:
            target.mkdir(mode=0o700, exist_ok=False)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ProjectRegistryError(
                f'Não foi possível criar {label}.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            ) from exc
    if hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'):
        try:
            fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise ProjectRegistryError(
                f'{label} inacessível ou link simbólico proibido.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            ) from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISDIR(st.st_mode):
                raise ProjectRegistryError(
                    f'{label} deve ser um diretório regular.',
                    reason_code='PROJECT_PATH_DENIED',
                    status_code=403,
                    category='POLICY_VIOLATION',
                )
            if os.name == 'posix' and st.st_uid != os.getuid():
                raise ProjectRegistryError(
                    f'{label} pertence a outro usuário.',
                    reason_code='PROJECT_PATH_DENIED',
                    status_code=403,
                    category='POLICY_VIOLATION',
                )
            if os.name == 'posix' and stat.S_IMODE(st.st_mode) != 0o700:
                os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    return target.resolve(strict=True)


def assert_disjoint_paths(a: Path, b: Path, label_a: str, label_b: str) -> None:
    ra = a.resolve()
    rb = b.resolve()
    if ra == rb or ra.is_relative_to(rb) or rb.is_relative_to(ra):
        raise ProjectRegistryError(
            f'{label_a} deve ser estritamente disjunto de {label_b}.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        )


def default_shared_credentials_dir(projects_root: str | Path) -> Path:
    """Garante `<projects_root>/_shared` (0700) e retorna o caminho do cofre global."""
    root = validate_existing_real_dir(projects_root, 'projects_root')
    shared = _ensure_dir_0700(root, '_shared', 'diretório compartilhado do registro')
    creds = shared / 'credentials'
    if os.path.lexists(creds):
        st = os.lstat(creds)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ProjectRegistryError(
                'Diretório do cofre compartilhado inválido ou symlink proibido.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
    return creds


def serialize_project_record(
    entry: ProjectEntry,
    *,
    active: bool,
    capabilities: Mapping[str, bool],
) -> dict:
    """Serializa ProjectRecord fechado sem qualquer caminho do host."""
    caps = {key: bool(capabilities.get(key, False)) for key in _CAPABILITY_KEYS}
    return {
        'project_id': entry.project_id,
        'name': entry.name,
        'description': entry.description,
        'managed': bool(entry.managed),
        'active': bool(active),
        'created_at': entry.created_at,
        'schema_version': entry.schema_version,
        'capabilities': caps,
    }


def _chmod_0600_nofollow(path: Path, label: str) -> None:
    if os.name != 'posix':
        return
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ProjectRegistryError(
            f'{label} inacessível ou link simbólico proibido.',
            reason_code='PROJECT_PATH_DENIED',
            status_code=403,
            category='POLICY_VIOLATION',
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ProjectRegistryError(
                f'{label} deve ser um arquivo regular.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
        if stat.S_IMODE(st.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


class ProjectRegistry:
    """Catálogo SQLite local de projetos isolados sob `--projects-root`."""

    def __init__(
        self,
        root: str | Path,
        *,
        forbidden_overlap_paths: Sequence[Path] = (),
        allowed_shared_credentials_dir: Path | None = None,
    ):
        self.root = validate_existing_real_dir(root, 'projects_root')
        self.projects_dir = _ensure_dir_0700(self.root, 'projects', 'diretório de projetos')
        self.registry_db_path = self.root / 'registry.sqlite'
        self._forbidden_overlap_paths: tuple[Path, ...] = tuple(
            Path(p).resolve() for p in forbidden_overlap_paths if p is not None
        )
        self._allowed_shared_credentials_dir: Path | None = (
            Path(allowed_shared_credentials_dir).resolve()
            if allowed_shared_credentials_dir is not None
            else None
        )
        self._check_root_overlaps()
        _validate_regular_file_nofollow(self.registry_db_path, 'catálogo de projetos', allow_missing=True)
        self._init_or_verify_catalog()

    def _check_root_overlaps(self) -> None:
        for other in self._forbidden_overlap_paths:
            assert_disjoint_paths(self.projects_dir, other, 'diretório de projetos', 'diretório protegido do servidor')
            assert_disjoint_paths(self.registry_db_path, other, 'catálogo de projetos', 'diretório protegido do servidor')
            is_allowed_shared_creds = (
                self._allowed_shared_credentials_dir is not None
                and other == self._allowed_shared_credentials_dir
            )
            if not is_allowed_shared_creds:
                assert_disjoint_paths(self.root, other, 'projects_root', 'diretório protegido do servidor')

    @contextmanager
    def _connection(self, mode: str):
        _validate_regular_file_nofollow(
            self.registry_db_path,
            'catálogo de projetos',
            allow_missing=(mode == 'rwc'),
        )
        conn = None
        try:
            uri = self.registry_db_path.absolute().as_uri() + '?mode=' + mode
            conn = sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys = ON')
            yield conn
        except sqlite3.Error as exc:
            raise ProjectRegistryError(
                'Não foi possível acessar o catálogo de projetos.',
                reason_code='PROJECT_REGISTRY_ERROR',
                status_code=500,
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def _row_to_entry(self, row: sqlite3.Row, *, paths: ManagedProjectPaths | None = None) -> ProjectEntry:
        return ProjectEntry(
            project_id=str(row['project_id']),
            name=str(row['name']),
            description=str(row['description']),
            managed=True,
            created_at=str(row['created_at']),
            schema_version=int(row['schema_version']),
            paths=paths,
        )

    def _provision_project_dirs(self, project_id: str) -> ManagedProjectPaths:
        validate_project_id(project_id, allow_default=False)
        project_root = _ensure_dir_0700(self.projects_dir, project_id, 'diretório do projeto')
        try:
            core_dir = _ensure_dir_0700(project_root, 'core', 'diretório core do projeto')
            workspace_dir = _ensure_dir_0700(project_root, 'workspace', 'workspace do projeto')
            db_path = core_dir / 'udh.sqlite'
            trust_dir = core_dir / 'trust_store'
            if db_path.exists() or os.path.lexists(db_path):
                raise ProjectRegistryError(
                    'Banco do projeto já existe.',
                    reason_code='PROJECT_PATH_DENIED',
                    status_code=403,
                    category='POLICY_VIOLATION',
                )
            CoreService(SQLiteStore(str(db_path))).initialize(schema_version=13)
            _chmod_0600_nofollow(db_path, 'banco do projeto')
            TrustStore(trust_dir)
            paths = ManagedProjectPaths(
                project_id=project_id,
                root_dir=project_root,
                core_dir=core_dir,
                db_path=db_path.resolve(strict=True),
                trust_store_dir=trust_dir.resolve(strict=True),
                workspace_dir=workspace_dir,
            )
            return self.validate_project_paths(project_id, _expected=paths)
        except BaseException:
            shutil.rmtree(project_root, ignore_errors=True)
            raise

    def _init_or_verify_catalog(self) -> None:
        needs_bootstrap = False
        with self._connection('rwc') as conn:
            _chmod_0600_nofollow(self.registry_db_path, 'catálogo de projetos')
            conn.execute('BEGIN IMMEDIATE')
            try:
                version = int(conn.execute('PRAGMA user_version').fetchone()[0])
                tables = {
                    row['name']
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                }
                if version == 0 and not tables:
                    conn.execute(_PROJECTS_TABLE_SQL)
                    conn.execute(_META_TABLE_SQL)
                    conn.execute(f'PRAGMA user_version = {REGISTRY_SCHEMA_VERSION}')
                    needs_bootstrap = True
                elif version != REGISTRY_SCHEMA_VERSION or not {'projects', 'registry_meta'}.issubset(tables):
                    raise ProjectRegistryError(
                        'Catálogo de projetos com esquema inválido ou incompatível.',
                        reason_code='PROJECT_REGISTRY_INVALID',
                        status_code=409,
                    )
                else:
                    rows = conn.execute('SELECT project_id FROM projects').fetchall()
                    meta = conn.execute(
                        'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
                    ).fetchone()
                    if not rows or meta is None:
                        raise ProjectRegistryError(
                            'Catálogo de projetos corrompido ou sem projeto ativo.',
                            reason_code='PROJECT_REGISTRY_INVALID',
                            status_code=409,
                        )
                    known_ids = {str(r['project_id']) for r in rows}
                    if str(meta['active_project_id']) not in known_ids:
                        raise ProjectRegistryError(
                            'Projeto ativo no catálogo é inválido.',
                            reason_code='PROJECT_REGISTRY_INVALID',
                            status_code=409,
                        )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

        if needs_bootstrap:
            self.create_project(
                name=INITIAL_PROJECT_NAME,
                description='',
                request_id=INITIAL_PROJECT_REQUEST_ID,
                _make_active=True,
            )
        else:
            _, entries = self.list_projects()
            for entry in entries:
                self.validate_project_paths(entry.project_id)

    def validate_project_paths(
        self,
        project_id: str,
        *,
        _expected: ManagedProjectPaths | None = None,
    ) -> ManagedProjectPaths:
        pid = validate_project_id(project_id, allow_default=False)
        project_root = validate_existing_real_dir(self.projects_dir / pid, 'diretório do projeto')
        core_dir = validate_existing_real_dir(project_root / 'core', 'diretório core do projeto')
        workspace_dir = validate_existing_real_dir(project_root / 'workspace', 'workspace do projeto')
        trust_dir = validate_existing_real_dir(core_dir / 'trust_store', 'TrustStore do projeto')
        db_path = core_dir / 'udh.sqlite'
        _validate_regular_file_nofollow(db_path, 'banco do projeto', allow_missing=False)
        resolved_db = db_path.resolve(strict=True)

        assert_disjoint_paths(workspace_dir, core_dir, 'workspace do projeto', 'core do projeto')
        assert_disjoint_paths(workspace_dir, trust_dir, 'workspace do projeto', 'TrustStore do projeto')
        assert_disjoint_paths(workspace_dir, resolved_db, 'workspace do projeto', 'banco do projeto')
        assert_disjoint_paths(workspace_dir, self.registry_db_path, 'workspace do projeto', 'catálogo de projetos')
        assert_disjoint_paths(project_root, self.registry_db_path, 'diretório do projeto', 'catálogo de projetos')
        if not project_root.is_relative_to(self.projects_dir):
            raise ProjectRegistryError(
                'Diretório do projeto fora da raiz autorizada.',
                reason_code='PROJECT_PATH_DENIED',
                status_code=403,
                category='POLICY_VIOLATION',
            )
        for other in self._forbidden_overlap_paths:
            assert_disjoint_paths(project_root, other, 'diretório do projeto', 'diretório protegido do servidor')
            assert_disjoint_paths(workspace_dir, other, 'workspace do projeto', 'diretório protegido do servidor')
            assert_disjoint_paths(trust_dir, other, 'TrustStore do projeto', 'diretório protegido do servidor')
            assert_disjoint_paths(resolved_db, other, 'banco do projeto', 'diretório protegido do servidor')

        result = _expected or ManagedProjectPaths(
            project_id=pid,
            root_dir=project_root,
            core_dir=core_dir,
            db_path=resolved_db,
            trust_store_dir=trust_dir,
            workspace_dir=workspace_dir,
        )
        return result

    def active_project_id(self) -> str:
        with self._connection('ro') as conn:
            row = conn.execute(
                'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
            ).fetchone()
            if row is None:
                raise ProjectRegistryError(
                    'Projeto ativo não encontrado no catálogo.',
                    reason_code='PROJECT_REGISTRY_INVALID',
                    status_code=409,
                )
            return str(row['active_project_id'])

    def list_projects(self) -> tuple[str, list[ProjectEntry]]:
        with self._connection('ro') as conn:
            meta = conn.execute(
                'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
            ).fetchone()
            if meta is None:
                raise ProjectRegistryError(
                    'Catálogo de projetos sem projeto ativo.',
                    reason_code='PROJECT_REGISTRY_INVALID',
                    status_code=409,
                )
            active_id = str(meta['active_project_id'])
            rows = conn.execute(
                'SELECT project_id, name, description, created_at, schema_version '
                'FROM projects ORDER BY created_at ASC, project_id ASC'
            ).fetchall()
        entries = [self._row_to_entry(row) for row in rows]
        return active_id, entries

    def get_project(self, project_id: str) -> tuple[str, ProjectEntry]:
        pid = validate_project_id(project_id, allow_default=True)
        if pid == DEFAULT_PROJECT_ID:
            raise ProjectRegistryError(
                'Projeto não encontrado.',
                reason_code='PROJECT_NOT_FOUND',
                status_code=404,
            )
        with self._connection('ro') as conn:
            meta = conn.execute(
                'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
            ).fetchone()
            row = conn.execute(
                'SELECT project_id, name, description, created_at, schema_version '
                'FROM projects WHERE project_id = ?',
                (pid,),
            ).fetchone()
        if meta is None:
            raise ProjectRegistryError(
                'Catálogo de projetos sem projeto ativo.',
                reason_code='PROJECT_REGISTRY_INVALID',
                status_code=409,
            )
        if row is None:
            raise ProjectRegistryError(
                'Projeto não encontrado.',
                reason_code='PROJECT_NOT_FOUND',
                status_code=404,
            )
        paths = self.validate_project_paths(pid)
        return str(meta['active_project_id']), self._row_to_entry(row, paths=paths)

    def create_project(
        self,
        *,
        name,
        description='',
        request_id,
        _make_active: bool = False,
    ) -> tuple[ProjectEntry, str]:
        clean_name = validate_project_name(name)
        clean_desc = validate_project_description(description)
        clean_req_id = validate_project_request_id(request_id)
        normalized_name = clean_name.casefold()

        # Pre-check fast-path for replay, conflict, or quota before creating files.
        with self._connection('ro') as conn:
            meta = conn.execute(
                'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
            ).fetchone()
            active_id = str(meta['active_project_id']) if meta is not None else ''
            existing_req = conn.execute(
                'SELECT project_id, name, description, created_at, schema_version '
                'FROM projects WHERE request_id = ?',
                (clean_req_id,),
            ).fetchone()
            if existing_req is not None:
                if (
                    str(existing_req['name']) != clean_name
                    or str(existing_req['description']) != clean_desc
                ):
                    raise ProjectRegistryError(
                        'request_id já utilizado para outro projeto ou com parâmetros divergentes.',
                        reason_code='STATE_CONFLICT',
                        status_code=409,
                    )
                paths = self.validate_project_paths(str(existing_req['project_id']))
                return self._row_to_entry(existing_req, paths=paths), active_id
            existing_name = conn.execute(
                'SELECT project_id FROM projects WHERE name_normalized = ?',
                (normalized_name,),
            ).fetchone()
            if existing_name is not None:
                raise ProjectRegistryError(
                    'Já existe um projeto com este nome.',
                    reason_code='PROJECT_NAME_CONFLICT',
                    status_code=409,
                )
            count = int(conn.execute('SELECT COUNT(*) FROM projects').fetchone()[0])
            if count >= MAX_MANAGED_PROJECTS:
                raise ProjectRegistryError(
                    f'Limite máximo de {MAX_MANAGED_PROJECTS} projetos atingido.',
                    reason_code='PROJECT_LIMIT_EXCEEDED',
                    status_code=409,
                )

        new_id = str(uuid4())
        created_at = _utc_now()
        provisioned = self._provision_project_dirs(new_id)
        committed = False
        try:
            with self._connection('rw') as conn:
                conn.execute('BEGIN IMMEDIATE')
                try:
                    meta = conn.execute(
                        'SELECT active_project_id FROM registry_meta WHERE singleton = 1'
                    ).fetchone()
                    existing_req = conn.execute(
                        'SELECT project_id, name, description, created_at, schema_version '
                        'FROM projects WHERE request_id = ?',
                        (clean_req_id,),
                    ).fetchone()
                    if existing_req is not None:
                        if (
                            str(existing_req['name']) != clean_name
                            or str(existing_req['description']) != clean_desc
                        ):
                            raise ProjectRegistryError(
                                'request_id já utilizado para outro projeto ou com parâmetros divergentes.',
                                reason_code='STATE_CONFLICT',
                                status_code=409,
                            )
                        active_id = str(meta['active_project_id']) if meta is not None else str(existing_req['project_id'])
                        conn.rollback()
                        paths = self.validate_project_paths(str(existing_req['project_id']))
                        return self._row_to_entry(existing_req, paths=paths), active_id
                    existing_name = conn.execute(
                        'SELECT project_id FROM projects WHERE name_normalized = ?',
                        (normalized_name,),
                    ).fetchone()
                    if existing_name is not None:
                        raise ProjectRegistryError(
                            'Já existe um projeto com este nome.',
                            reason_code='PROJECT_NAME_CONFLICT',
                            status_code=409,
                        )
                    count = int(conn.execute('SELECT COUNT(*) FROM projects').fetchone()[0])
                    if count >= MAX_MANAGED_PROJECTS:
                        raise ProjectRegistryError(
                            f'Limite máximo de {MAX_MANAGED_PROJECTS} projetos atingido.',
                            reason_code='PROJECT_LIMIT_EXCEEDED',
                            status_code=409,
                        )
                    conn.execute(
                        'INSERT INTO projects '
                        '(project_id, name, name_normalized, description, request_id, created_at, schema_version) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?)',
                        (new_id, clean_name, normalized_name, clean_desc, clean_req_id, created_at, 13),
                    )
                    if _make_active or meta is None:
                        conn.execute(
                            'INSERT INTO registry_meta (singleton, active_project_id, updated_at) '
                            'VALUES (1, ?, ?) '
                            'ON CONFLICT(singleton) DO UPDATE SET active_project_id = excluded.active_project_id, '
                            'updated_at = excluded.updated_at',
                            (new_id, created_at),
                        )
                        active_id = new_id
                    else:
                        active_id = str(meta['active_project_id'])
                    conn.commit()
                    committed = True
                except BaseException:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
        finally:
            if not committed:
                shutil.rmtree(provisioned.root_dir, ignore_errors=True)

        entry = ProjectEntry(
            project_id=new_id,
            name=clean_name,
            description=clean_desc,
            managed=True,
            created_at=created_at,
            schema_version=13,
            paths=provisioned,
        )
        return entry, active_id

    def set_active_project(self, project_id: str) -> ProjectEntry:
        pid = validate_project_id(project_id, allow_default=True)
        if pid == DEFAULT_PROJECT_ID:
            raise ProjectRegistryError(
                'Projeto não encontrado.',
                reason_code='PROJECT_NOT_FOUND',
                status_code=404,
            )
        with self._connection('rw') as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                row = conn.execute(
                    'SELECT project_id, name, description, created_at, schema_version '
                    'FROM projects WHERE project_id = ?',
                    (pid,),
                ).fetchone()
                if row is None:
                    raise ProjectRegistryError(
                        'Projeto não encontrado.',
                        reason_code='PROJECT_NOT_FOUND',
                        status_code=404,
                    )
                paths = self.validate_project_paths(pid)
                conn.execute(
                    'UPDATE registry_meta SET active_project_id = ?, updated_at = ? WHERE singleton = 1',
                    (pid, _utc_now()),
                )
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
        return self._row_to_entry(row, paths=paths)

    def private_paths(self) -> tuple[str, ...]:
        """Retorna todos os caminhos internos do registro para redação DEF-04."""
        items: list[str] = [str(self.root), str(self.projects_dir), str(self.registry_db_path)]
        shared_dir = self.root / '_shared'
        if shared_dir.exists():
            items.append(str(shared_dir))
        try:
            _, entries = self.list_projects()
        except ProjectRegistryError:
            entries = []
        for entry in entries:
            base = self.projects_dir / entry.project_id
            items.extend((
                str(base),
                str(base / 'core'),
                str(base / 'core' / 'udh.sqlite'),
                str(base / 'core' / 'trust_store'),
                str(base / 'workspace'),
            ))
        return tuple(dict.fromkeys(items))
