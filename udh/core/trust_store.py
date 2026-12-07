"""Store oficial protegida fora do workspace (selo de AT, artefatos imutáveis, evidências e conformance)."""
from collections.abc import Sequence
from contextlib import ExitStack, contextmanager
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from .domain import CoreError, require_canonical_uuid, require_sha1, require_sha256, require_text, strict_json_loads

FORBIDDEN_SHADOW_NAMES = frozenset({
    'sitecustomize.py',
    'sitecustomize',
    'usercustomize.py',
    'usercustomize',
    'unittest.py',
    'unittest',
    'udh.py',
    'udh',
})
AT_VERSION_RE = re.compile(r'^sha256:[0-9a-f]{64}$')
ADAPTER_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')
PACKAGE_MAX_BYTES = 32 * 2**20


class TrustStoreError(CoreError):
    """Falha de integridade ou violação na store protegida do Core."""


class TamperingError(TrustStoreError):
    """Adulteração ou sombreamento proibido detectado em artefato ou selo."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def default_store_dir() -> Path:
    xdg = os.environ.get('XDG_DATA_HOME')
    if xdg:
        return Path(xdg) / 'udh' / 'trust_store'
    return Path.home() / '.local' / 'share' / 'udh' / 'trust_store'


def _canonical_json_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def _package_identity(digest, size):
    require_sha256(digest, 'SHA-256 do pacote')
    if type(size) is not int or not 0 < size <= PACKAGE_MAX_BYTES:
        raise TrustStoreError('PACKAGE_CAS_SIZE_INVALID')
    return f'{digest}.whl'


def _hash_package(stream, size, destination=None):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = stream.read(min(65536, remaining))
        if not chunk or len(chunk) > remaining:
            raise TamperingError('PACKAGE_CAS_CONTENT_MISMATCH')
        remaining -= len(chunk)
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    if stream.read(1):
        raise TamperingError('PACKAGE_CAS_CONTENT_MISMATCH')
    return digest.hexdigest()


def _verify_package_at(directory, filename, digest, size):
    try:
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise TamperingError('PACKAGE_CAS_OBJECT_INVALID') from exc
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or stat.S_IMODE(before.st_mode) != 0o444
                or before.st_nlink != 1 or before.st_size != size or before.st_uid != os.getuid()):
            raise TamperingError('PACKAGE_CAS_OBJECT_INVALID')
        if _hash_package(stream, size) != digest:
            raise TamperingError('PACKAGE_CAS_CONTENT_MISMATCH')
        after = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        if (not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
                or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size
                or after.st_nlink != 1):
            raise TamperingError('PACKAGE_CAS_OBJECT_INVALID')


def _read_regular_nofollow(path: Path) -> bytes:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise TamperingError(f'Entrada não regular ou symlink proibido: {path.name}.')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags)
    try:
        chunks: list[bytes] = []
        while True:
            piece = os.read(fd, 65536)
            if not piece:
                break
            chunks.append(piece)
        return b''.join(chunks)
    finally:
        os.close(fd)


@contextmanager
def _dependency_directory(root, components, *, create=False, sealed_last=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = os.open(root, flags)
        stack.callback(os.close, parent)
        last_index = len(components) - 1
        for index, field in enumerate(components):
            if create:
                try:
                    os.mkdir(field, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                os.fsync(parent)
            parent = os.open(field, flags, dir_fd=parent)
            stack.callback(os.close, parent)
            info = os.fstat(parent)
            mode = stat.S_IMODE(info.st_mode)
            if info.st_uid != os.getuid():
                raise TamperingError('DEPENDENCY_STORE_DIRECTORY_INVALID')
            if sealed_last and index == last_index:
                if mode != 0o555:
                    raise TamperingError('DEPENDENCY_STORE_DIRECTORY_INVALID')
            elif index == 0:
                if info.st_mode & 0o022:
                    raise TamperingError('DEPENDENCY_STORE_DIRECTORY_INVALID')
            elif mode != 0o700:
                raise TamperingError('DEPENDENCY_STORE_DIRECTORY_INVALID')
        yield parent


def _read_dependency_file(directory, name, maximum):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o444 or info.st_size > maximum):
            raise TamperingError('DEPENDENCY_STORE_FILE_INVALID')
        data = stream.read(maximum + 1)
        if len(data) != info.st_size or not _same_dependency_file(directory, name, info):
            raise TamperingError('DEPENDENCY_STORE_FILE_CHANGED')
        return data


def _same_dependency_file(directory, name, before):
    after = os.stat(name, follow_symlinks=False, dir_fd=directory)
    return (os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns
            and before.st_mtime_ns == after.st_mtime_ns and before.st_nlink == after.st_nlink)


def _rename_dependency_tree(directory, source, destination):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(source), directory, os.fsencode(destination), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def dependency_inventory(directory: Path | str, *, seal=False, dir_fd=None):
    """Inventaria arquivos regulares por descritor; sela somente staging do Core."""
    from ..dependencies.package_store import safe_path

    inventory = []
    folded = set()
    remaining = 256 * 2**20

    def walk(fd, prefix):
        nonlocal remaining
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or (not seal and stat.S_IMODE(info.st_mode) != 0o555):
            raise TamperingError('DEPENDENCY_TREE_DIRECTORY_INVALID')
        for name in os.listdir(fd):
            rel = safe_path(f'{prefix}{name}')
            if rel.casefold() in folded or len(folded) >= 65536:
                raise TamperingError('DEPENDENCY_TREE_PATH_INVALID')
            folded.add(rel.casefold())
            entry = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                before = os.fstat(entry)
                if stat.S_ISDIR(before.st_mode):
                    walk(entry, rel + '/')
                    if not os.path.samestat(before, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise TamperingError('DEPENDENCY_TREE_DIRECTORY_INVALID')
                    continue
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid()
                        or before.st_size > remaining or (not seal and stat.S_IMODE(before.st_mode) != 0o444)):
                    raise TamperingError('DEPENDENCY_TREE_FILE_INVALID')
                remaining -= before.st_size
                with os.fdopen(os.dup(entry), 'rb') as stream:
                    hashed = _hash_package(stream, before.st_size)
                if not _same_dependency_file(fd, name, before):
                    raise TamperingError('DEPENDENCY_TREE_FILE_CHANGED')
                if seal:
                    os.fchmod(entry, 0o444)
                    os.fsync(entry)
                inventory.append({'path': rel, 'size_bytes': before.st_size, 'sha256': hashed})
            finally:
                os.close(entry)
        if seal:
            os.fchmod(fd, 0o555)
            os.fsync(fd)
        elif before_walk_changed(info, os.fstat(fd)):
            raise TamperingError('DEPENDENCY_TREE_DIRECTORY_INVALID')

    def before_walk_changed(before, after):
        return (before.st_ctime_ns, before.st_mtime_ns) != (after.st_ctime_ns, after.st_mtime_ns)

    open_kwargs = {'dir_fd': dir_fd} if dir_fd is not None else {}
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, **open_kwargs)
    try:
        walk(root, '')
    finally:
        os.close(root)
    return sorted(inventory, key=lambda file: file['path'])


def _scan_and_collect_files(
    root_dir: Path,
    *,
    reject_shadowing: bool,
    ignore_top_git: bool = False,
) -> dict[str, tuple[Path, str]]:
    """Varre recursivamente root_dir com followlinks=False e O_NOFOLLOW."""
    if root_dir.is_symlink():
        raise TamperingError(f'Diretório raiz não pode ser symlink: {root_dir}.')
    root = root_dir.resolve(strict=True)
    if not root.is_dir():
        raise TrustStoreError(f'Diretório inexistente: {root_dir}.')

    collected: dict[str, tuple[Path, str]] = {}
    for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if ignore_top_git and current_path == root and '.git' in dirnames:
            dirnames.remove('.git')
        dirnames.sort()
        filenames.sort()

        for dirname in list(dirnames):
            entry = current_path / dirname
            st = os.lstat(entry)
            if stat.S_ISLNK(st.st_mode):
                raise TamperingError(f'TAMPERING_DETECTED: symlink proibido em {entry.relative_to(root)}.')
            if not stat.S_ISDIR(st.st_mode):
                raise TamperingError(f'TAMPERING_DETECTED: entrada especial proibida em {entry.relative_to(root)}.')
            if reject_shadowing and dirname in FORBIDDEN_SHADOW_NAMES:
                raise TamperingError(f'TAMPERING_DETECTED: pacote sombreado proibido ({entry.relative_to(root)}).')
            if dirname == '__pycache__':
                dirnames.remove(dirname)

        for filename in filenames:
            entry = current_path / filename
            rel = entry.relative_to(root).as_posix()
            st = os.lstat(entry)
            if stat.S_ISLNK(st.st_mode):
                raise TamperingError(f'TAMPERING_DETECTED: symlink proibido em {rel}.')
            if not stat.S_ISREG(st.st_mode):
                raise TamperingError(f'TAMPERING_DETECTED: arquivo especial proibido em {rel}.')
            if reject_shadowing and (filename in FORBIDDEN_SHADOW_NAMES or filename.endswith('.pth')):
                raise TamperingError(f'TAMPERING_DETECTED: arquivo de sombreamento proibido ({rel}).')
            raw = _read_regular_nofollow(entry)
            collected[rel] = (entry, hashlib.sha256(raw).hexdigest())

    return collected


class TrustStore:
    """Armazenamento confiável do Core (0700 na raiz, diretórios 0755, arquivos 0444)."""

    def __init__(self, root: Path | str):
        path = Path(root)
        if path.is_symlink():
            raise TrustStoreError('Raiz da TrustStore não pode ser um symlink.')
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
        self.root = path.resolve(strict=True)
        for subdir in ('sealed_at', 'artifacts', 'evidence', 'audit'):
            sub = self.root / subdir
            sub.mkdir(exist_ok=True)
            os.chmod(sub, 0o755)

    def assert_disjoint_from(self, other: Path) -> None:
        other_resolved = Path(other).resolve()
        if (self.root == other_resolved
                or self.root.is_relative_to(other_resolved)
                or other_resolved.is_relative_to(self.root)):
            raise TrustStoreError('TrustStore não pode se sobrepor ao workspace do agente.')

    def _package_directory(self, digest, stack, *, create):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(self.root, flags)
        stack.callback(os.close, parent)
        for component in ('packages', 'sha256', digest[:2]):
            if create:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                os.fsync(parent)
            child = os.open(component, flags, dir_fd=parent)
            stack.callback(os.close, child)
            metadata = os.fstat(child)
            if metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
                raise TamperingError('PACKAGE_CAS_DIRECTORY_INVALID')
            parent = child
        return parent

    def verify_package(self, sha256: str, size_bytes: int) -> Path:
        """Verifica o objeto canônico, sem seguir links nem confiar no índice."""
        filename = _package_identity(sha256, size_bytes)
        try:
            with ExitStack() as opened:
                directory = self._package_directory(sha256, opened, create=False)
                _verify_package_at(directory, filename, sha256, size_bytes)
        except FileNotFoundError as exc:
            raise TrustStoreError('PACKAGE_CAS_MISSING') from exc
        except OSError as exc:
            raise TamperingError('PACKAGE_CAS_OBJECT_INVALID') from exc
        return self.root / 'packages' / 'sha256' / sha256[:2] / filename

    def publish_package(self, sha256: str, size_bytes: int, source) -> Path:
        """Publica o descritor de staging sem sobrescrita, reutilizando somente objetos íntegros."""
        filename = _package_identity(sha256, size_bytes)
        try:
            with ExitStack() as opened:
                directory = self._package_directory(sha256, opened, create=True)
                try:
                    _verify_package_at(directory, filename, sha256, size_bytes)
                except FileNotFoundError:
                    source.seek(0)
                    # Arquivo anônimo no prefixo final: crash ou escrita parcial não deixa nome publicado.
                    fd = os.open('.', os.O_TMPFILE | os.O_WRONLY, 0o600, dir_fd=directory)
                    with os.fdopen(fd, 'wb') as temporary:
                        if _hash_package(source, size_bytes, temporary) != sha256:
                            raise TamperingError('PACKAGE_CAS_CONTENT_MISMATCH')
                        temporary.flush()
                        os.fchmod(fd, 0o444)
                        os.fsync(fd)
                        try:
                            os.link(f'/proc/self/fd/{fd}', filename, dst_dir_fd=directory, follow_symlinks=True)
                        except FileExistsError:
                            _verify_package_at(directory, filename, sha256, size_bytes)
                os.fsync(directory)
        except OSError as exc:
            raise TrustStoreError('PACKAGE_CAS_PUBLISH_FAILED') from exc
        return self.root / 'packages' / 'sha256' / sha256[:2] / filename

    @contextmanager
    def open_dependency_package(self, sha256, size_bytes):
        name = _package_identity(sha256, size_bytes)
        with ExitStack() as stack:
            directory = self._package_directory(sha256, stack, create=False)
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(fd)
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid()
                        or stat.S_IMODE(before.st_mode) != 0o444 or before.st_size != size_bytes
                        or _hash_package(stream, size_bytes) != sha256
                        or not _same_dependency_file(directory, name, before)):
                    raise TamperingError('PACKAGE_CAS_CONTENT_MISMATCH')
                stream.seek(0)
                yield stream
                if not _same_dependency_file(directory, name, before):
                    raise TamperingError('PACKAGE_CAS_OBJECT_INVALID')

    def save_dependency_evidence(self, run_id, kind, payload):
        if kind not in ('decision', 'started', 'container_created', 'finished'):
            raise TrustStoreError('DEPENDENCY_EVIDENCE_KIND_INVALID')
        require_canonical_uuid(run_id, 'Run de evidência')
        raw = _canonical_json_bytes(payload)
        if len(raw) > 2**20:
            raise TrustStoreError('DEPENDENCY_EVIDENCE_LIMIT')
        digest = hashlib.sha256(raw).hexdigest()
        parents = ('evidence', 'dependencies', run_id, kind)
        name = f'{digest}.json'
        with _dependency_directory(self.root, parents, create=True) as directory:
            fd = os.open('.', os.O_TMPFILE | os.O_WRONLY, 0o600, dir_fd=directory)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fchmod(fd, 0o444)
                os.fsync(fd)
                try:
                    os.link(f'/proc/self/fd/{fd}', name, dst_dir_fd=directory, follow_symlinks=True)
                except FileExistsError:
                    if _read_dependency_file(directory, name, 2**20) != raw:
                        raise TamperingError('DEPENDENCY_EVIDENCE_INVALID')
            os.fsync(directory)
        return '/'.join((*parents, name)), digest

    def read_dependency_evidence(self, run_id, kind, reference, digest):
        if kind not in ('decision', 'started', 'container_created', 'finished'):
            raise TrustStoreError('DEPENDENCY_EVIDENCE_KIND_INVALID')
        require_canonical_uuid(run_id, 'Run de evidência')
        require_sha256(digest, 'Evidência de dependências')
        parents = ('evidence', 'dependencies', run_id, kind)
        name = f'{digest}.json'
        if '/'.join((*parents, name)) != reference:
            raise TamperingError('DEPENDENCY_EVIDENCE_INVALID')
        try:
            with _dependency_directory(self.root, parents) as directory:
                raw = _read_dependency_file(directory, name, 2**20)
        except OSError as error:
            raise TamperingError('DEPENDENCY_EVIDENCE_UNAVAILABLE') from error
        if hashlib.sha256(raw).hexdigest() != digest:
            raise TamperingError('DEPENDENCY_EVIDENCE_INVALID')
        try:
            payload = strict_json_loads(raw.decode('utf-8'), 'Evidência de dependências')
        except (UnicodeError, CoreError) as error:
            raise TamperingError('DEPENDENCY_EVIDENCE_INVALID') from error
        if _canonical_json_bytes(payload) != raw:
            raise TamperingError('DEPENDENCY_EVIDENCE_INVALID')
        return payload

    def verify_dependency_tree(self, kind, digest):
        self._dependency_tree_fields(kind, digest)
        base = self.root / 'packages' / kind / digest
        try:
            with _dependency_directory(self.root, ('packages', kind, digest), sealed_last=True) as directory:
                if set(os.listdir(directory)) != {'manifest.json', 'tree'}:
                    raise TamperingError('DEPENDENCY_TREE_INVALID')
                raw = _read_dependency_file(directory, 'manifest.json', 16 * 2**20)
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise TamperingError('DEPENDENCY_TREE_INVALID')
                payload = strict_json_loads(raw.decode('utf-8'), 'Inventário de dependências')
                if (_canonical_json_bytes(payload) != raw
                        or dependency_inventory('tree', dir_fd=directory) != payload['files']):
                    raise TamperingError('DEPENDENCY_TREE_INVALID')
        except (OSError, KeyError, UnicodeError, CoreError) as error:
            if isinstance(error, TamperingError):
                raise
            raise TamperingError('DEPENDENCY_TREE_INVALID') from error
        return base / 'tree', payload

    @staticmethod
    def _dependency_tree_fields(kind, digest):
        if kind not in ('projections', 'artifacts'):
            raise TrustStoreError('DEPENDENCY_TREE_KIND_INVALID')
        require_sha256(digest, 'Árvore de dependências')

    def publish_dependency_tree(self, kind, identity, source):
        """Publica árvore selada por rename sem substituição no mesmo diretório privado."""
        if kind not in ('projections', 'artifacts'):
            raise TrustStoreError('DEPENDENCY_TREE_KIND_INVALID')
        base = self.root / 'packages' / kind
        with _dependency_directory(self.root, ('packages', kind), create=True) as directory:
            stage = Path(tempfile.mkdtemp(prefix='.stage-', dir=base))
            try:
                # Copia sem seguir symlinks e sela apenas a árvore privada em stage.
                shutil.copytree(source, stage / 'tree', symlinks=True)
                files = dependency_inventory(stage / 'tree', seal=True)
                full_identity = {**identity, 'files': files}
                raw = _canonical_json_bytes(full_identity)
                digest = hashlib.sha256(raw).hexdigest()
                self._dependency_tree_fields(kind, digest)
                with (stage / 'manifest.json').open('xb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fchmod(stream.fileno(), 0o444)
                    os.fsync(stream.fileno())
                fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fchmod(fd, 0o555)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                try:
                    _rename_dependency_tree(directory, stage.name, digest)
                except FileExistsError:
                    self.verify_dependency_tree(kind, digest)
                os.fsync(directory)
            finally:
                if stage.exists():
                    for path, _, _ in os.walk(stage):
                        os.chmod(path, 0o700)
                    shutil.rmtree(stage)
        return digest

    def audit_path_for(self, run_id: str) -> Path:
        safe_id = re.sub(r'[^A-Za-z0-9._-]', '_', require_text(run_id, 'Identificador da execução'))
        return self.root / 'audit' / f'{safe_id}.jsonl'

    def append_package_audit(self, run_id: str, record: dict) -> int:
        """Persiste uma linha redigida do mediador, sem seguir links ou sobrescrever."""
        require_canonical_uuid(run_id, 'Run da auditoria de pacotes')
        if record.get('run_id') != run_id or record.get('purpose') != 'pacotes':
            raise TrustStoreError('Registro de auditoria de pacotes não pertence ao run.')
        import fcntl

        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as stack:
            root_fd = os.open(self.root, directory_flags)
            stack.callback(os.close, root_fd)
            audit_fd = os.open('audit', directory_flags, dir_fd=root_fd)
            stack.callback(os.close, audit_fd)
            try:
                os.mkdir(run_id, 0o700, dir_fd=audit_fd)
            except FileExistsError:
                pass
            run_fd = os.open(run_id, directory_flags, dir_fd=audit_fd)
            stack.callback(os.close, run_fd)
            run_info = os.fstat(run_fd)
            if run_info.st_uid != os.getuid() or stat.S_IMODE(run_info.st_mode) != 0o700:
                raise TamperingError('Diretório de auditoria de pacotes não é privado.')
            flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
            log_fd = os.open('packages.jsonl', flags, 0o600, dir_fd=run_fd)
            stack.callback(os.close, log_fd)
            info = os.fstat(log_fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise TamperingError('Arquivo de auditoria de pacotes não é privado e regular.')
            fcntl.flock(log_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            length = os.fstat(log_fd).st_size
            sequence = 1
            if length:
                start = max(0, length - 4097)
                tail = os.pread(log_fd, length - start, start)
                previous_boundary = tail.rfind(b'\n', 0, len(tail) - 1)
                if not tail.endswith(b'\n') or (start and previous_boundary < 0):
                    raise TamperingError('Auditoria de pacotes possui linha incompleta.')
                try:
                    previous = json.loads(tail[previous_boundary + 1:])
                    if (type(previous) is not dict or previous.get('run_id') != run_id
                            or previous.get('purpose') != 'pacotes'
                            or type(previous.get('sequence')) is not int or previous['sequence'] < 1):
                        raise ValueError
                except ValueError as exc:
                    raise TamperingError('Sequência inválida na auditoria de pacotes.') from exc
                sequence = previous['sequence'] + 1
            line = _canonical_json_bytes({**record, 'sequence': sequence}) + b'\n'
            if len(line) > 4096:
                raise TrustStoreError('Registro de auditoria de pacotes excede 4 KiB.')
            if os.write(log_fd, line) != len(line):
                os.ftruncate(log_fd, length)
                os.fsync(log_fd)
                raise TrustStoreError('Gravação incompleta da auditoria de pacotes.')
            os.fsync(log_fd)
            os.fsync(run_fd)
            os.fsync(audit_fd)
            return sequence

    def seal_at_suite(self, source_dir: Path, *, scenarios: Sequence[str] = ()) -> dict:
        self.assert_disjoint_from(source_dir)
        files_map = _scan_and_collect_files(Path(source_dir), reject_shadowing=True)
        if not any(Path(rel).name.startswith('test_') and rel.endswith('.py') for rel in files_map):
            raise TrustStoreError('Suíte de AT selada deve conter ao menos um arquivo test_*.py.')

        hashes_only = {rel: digest for rel, (_p, digest) in sorted(files_map.items())}
        at_digest = hashlib.sha256(_canonical_json_bytes(hashes_only)).hexdigest()
        at_version = f'sha256:{at_digest}'
        target_root = self.root / 'sealed_at' / at_digest
        tests_dir = target_root / 'tests'
        manifest_file = target_root / 'manifest.json'

        if manifest_file.exists():
            _existing_tests, existing_manifest = self.verify_sealed_at(at_version)
            return existing_manifest

        tmp_root = self.root / 'sealed_at' / f'.tmp-{at_digest}-{os.getpid()}'
        if tmp_root.exists():
            shutil.rmtree(tmp_root)
        try:
            tmp_tests = tmp_root / 'tests'
            tmp_tests.mkdir(parents=True, exist_ok=True)
            os.chmod(tmp_root, 0o755)
            os.chmod(tmp_tests, 0o755)
            for rel, (src_file, _digest) in sorted(files_map.items()):
                dst = tmp_tests / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.chmod(dst.parent, 0o755)
                dst.write_bytes(_read_regular_nofollow(src_file))
                os.chmod(dst, 0o444)
            manifest = {
                'schema_version': 1,
                'at_version': at_version,
                'created_at': _utc_now(),
                'scenarios': list(scenarios),
                'files': hashes_only,
            }
            tmp_manifest = tmp_root / 'manifest.json'
            tmp_manifest.write_bytes(_canonical_json_bytes(manifest) + b'\n')
            os.chmod(tmp_manifest, 0o444)
            os.rename(tmp_root, target_root)
            return manifest
        except BaseException:
            shutil.rmtree(tmp_root, ignore_errors=True)
            raise

    def verify_sealed_at(self, at_version: str, *, expected_manifest_sha256: str | None = None) -> tuple[Path, dict]:
        if not isinstance(at_version, str) or not AT_VERSION_RE.fullmatch(at_version):
            raise TrustStoreError('at_version inválido; esperado sha256:<64-hex>.')
        at_digest = at_version.split(':', 1)[1]
        target_root = self.root / 'sealed_at' / at_digest
        tests_dir = target_root / 'tests'
        manifest_file = target_root / 'manifest.json'
        if not manifest_file.is_file() or not tests_dir.is_dir():
            raise TrustStoreError(f'AT_INTEGRITY_VIOLATION: selo {at_version} não encontrado na TrustStore.')
        raw = _read_regular_nofollow(manifest_file)
        if expected_manifest_sha256 is not None:
            require_sha256(expected_manifest_sha256, 'Hash do manifesto de AT aprovado')
            if hashlib.sha256(raw).hexdigest() != expected_manifest_sha256:
                raise TrustStoreError('AT_INTEGRITY_VIOLATION: hash do manifesto de AT diverge da aprovação.')
        manifest = strict_json_loads(raw.decode('utf-8'), 'Manifesto de AT selado')
        if not isinstance(manifest, dict) or manifest.get('at_version') != at_version:
            raise TrustStoreError('AT_INTEGRITY_VIOLATION: manifesto divergente do at_version.')
        expected_files = manifest.get('files')
        if not isinstance(expected_files, dict) or not expected_files:
            raise TrustStoreError('AT_INTEGRITY_VIOLATION: manifesto de AT sem mapa de arquivos.')
        recomputed_version = 'sha256:' + hashlib.sha256(_canonical_json_bytes(expected_files)).hexdigest()
        if recomputed_version != at_version:
            raise TrustStoreError('AT_INTEGRITY_VIOLATION: hash do manifesto não confere com at_version.')

        actual_map = _scan_and_collect_files(tests_dir, reject_shadowing=True)
        actual_hashes = {rel: digest for rel, (_p, digest) in sorted(actual_map.items())}
        if actual_hashes != expected_files:
            raise TrustStoreError('AT_INTEGRITY_VIOLATION: arquivos de AT selados foram adulterados ou diferem do manifesto.')
        return tests_dir, manifest

    def promote_artifact(
        self,
        source_dir: Path,
        *,
        stack_profile: str = 'python3-stdlib-web-v1',
        commit_sha: str | None = None,
    ) -> dict:
        self.assert_disjoint_from(source_dir)
        require_text(stack_profile, 'Perfil de stack')
        if commit_sha is not None:
            require_sha1(commit_sha, 'Commit SHA')

        files_map = _scan_and_collect_files(Path(source_dir), reject_shadowing=True, ignore_top_git=True)
        if not files_map:
            raise TrustStoreError('Workspace vazio; nenhum arquivo para promover.')

        hashes_only = {rel: digest for rel, (_p, digest) in sorted(files_map.items())}
        artifact_digest = hashlib.sha256(_canonical_json_bytes(hashes_only)).hexdigest()
        target_root = self.root / 'artifacts' / artifact_digest
        manifest_file = target_root / 'manifest.json'

        if manifest_file.exists():
            _tree, existing = self.verify_artifact(artifact_digest)
            if existing.get('stack_profile') != stack_profile:
                raise TrustStoreError(
                    f'Artefato {artifact_digest} já promovido com stack_profile '
                    f'{existing.get("stack_profile")!r} (solicitado: {stack_profile!r}).'
                )
            return existing

        tmp_root = self.root / 'artifacts' / f'.tmp-{artifact_digest}-{os.getpid()}'
        if tmp_root.exists():
            shutil.rmtree(tmp_root)
        try:
            tmp_tree = tmp_root / 'tree'
            tmp_tree.mkdir(parents=True, exist_ok=True)
            os.chmod(tmp_root, 0o755)
            os.chmod(tmp_tree, 0o755)
            for rel, (src_file, _digest) in sorted(files_map.items()):
                dst = tmp_tree / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.chmod(dst.parent, 0o755)
                dst.write_bytes(_read_regular_nofollow(src_file))
                os.chmod(dst, 0o444)
            manifest = {
                'schema_version': 1,
                'artifact_digest': artifact_digest,
                'stack_profile': stack_profile,
                'commit_sha': commit_sha,
                'promoted_at': _utc_now(),
                'files': hashes_only,
            }
            tmp_manifest = tmp_root / 'manifest.json'
            tmp_manifest.write_bytes(_canonical_json_bytes(manifest) + b'\n')
            os.chmod(tmp_manifest, 0o444)
            os.rename(tmp_root, target_root)
            return manifest
        except BaseException:
            shutil.rmtree(tmp_root, ignore_errors=True)
            raise

    def verify_artifact(self, artifact_digest: str) -> tuple[Path, dict]:
        require_sha256(artifact_digest, 'Digest do artefato')
        target_root = self.root / 'artifacts' / artifact_digest
        tree_dir = target_root / 'tree'
        manifest_file = target_root / 'manifest.json'
        if not manifest_file.is_file() or not tree_dir.is_dir():
            raise TrustStoreError(f'ARTIFACT_INTEGRITY_VIOLATION: artefato {artifact_digest} ausente.')
        raw = _read_regular_nofollow(manifest_file)
        manifest = strict_json_loads(raw.decode('utf-8'), 'Manifesto do artefato')
        if not isinstance(manifest, dict) or manifest.get('artifact_digest') != artifact_digest:
            raise TrustStoreError('ARTIFACT_INTEGRITY_VIOLATION: manifesto diverge do artifact_digest.')
        expected_files = manifest.get('files')
        if not isinstance(expected_files, dict) or not expected_files:
            raise TrustStoreError('ARTIFACT_INTEGRITY_VIOLATION: manifesto de artefato sem arquivos.')
        recomputed = hashlib.sha256(_canonical_json_bytes(expected_files)).hexdigest()
        if recomputed != artifact_digest:
            raise TrustStoreError('ARTIFACT_INTEGRITY_VIOLATION: hash do manifesto não confere com artifact_digest.')
        actual_map = _scan_and_collect_files(tree_dir, reject_shadowing=True)
        actual_hashes = {rel: digest for rel, (_p, digest) in sorted(actual_map.items())}
        if actual_hashes != expected_files:
            raise TrustStoreError('ARTIFACT_INTEGRITY_VIOLATION: árvore promovida foi adulterada.')
        return tree_dir, manifest

    def save_evidence(self, run_id: str, request_id: str, report: dict) -> tuple[Path, str]:
        require_canonical_uuid(run_id, 'Identificador da execução')
        require_text(request_id, 'Identificador da requisição de evidência')
        run_dir = self.root / 'evidence' / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(run_dir, 0o755)
        safe_req = hashlib.sha256(request_id.encode('utf-8')).hexdigest()[:16]
        target = run_dir / f'{safe_req}.json'
        raw = _canonical_json_bytes(report) + b'\n'
        digest = hashlib.sha256(raw).hexdigest()
        if target.exists():
            existing_raw = _read_regular_nofollow(target)
            if existing_raw == raw:
                return target, digest
            raise TrustStoreError('Evidência oficial já existe com conteúdo diferente para esta requisição.')
        tmp = run_dir / f'.tmp-{safe_req}-{os.getpid()}.json'
        tmp.write_bytes(raw)
        os.chmod(tmp, 0o444)
        os.replace(tmp, target)
        return target, digest

    def read_evidence(self, run_id: str, request_id: str, summary_ref: str, evidence_sha256: str) -> dict:
        require_canonical_uuid(run_id, 'Identificador da execução')
        require_text(request_id, 'Identificador da requisição de evidência')
        name = hashlib.sha256(request_id.encode('utf-8')).hexdigest()[:16] + '.json'
        if summary_ref != f'evidence/{run_id}/{name}':
            raise TrustStoreError('Referência de evidência fora do local protegido esperado.')
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            root_fd = os.open(self.root, dir_flags)
            try:
                evidence_fd = os.open('evidence', dir_flags, dir_fd=root_fd)
                try:
                    run_fd = os.open(run_id, dir_flags, dir_fd=evidence_fd)
                    try:
                        file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=run_fd)
                        with os.fdopen(file_fd, 'rb') as evidence:
                            if not stat.S_ISREG(os.fstat(evidence.fileno()).st_mode):
                                raise TrustStoreError('Evidência não é um arquivo regular.')
                            raw = evidence.read(4 * 1024 * 1024 + 1)
                    finally:
                        os.close(run_fd)
                finally:
                    os.close(evidence_fd)
            finally:
                os.close(root_fd)
        except OSError as error:
            raise TrustStoreError('Evidência protegida ausente ou inacessível.') from error
        if len(raw) > 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != evidence_sha256:
            raise TrustStoreError('Hash ou tamanho da evidência protegida inválido.')
        try:
            parsed = strict_json_loads(raw.decode('utf-8'), 'Relatório de evidência')
        except UnicodeDecodeError as error:
            raise TrustStoreError('Evidência protegida não é UTF-8.') from error
        if type(parsed) is not dict:
            raise TrustStoreError('Relatório de evidência deve ser um objeto.')
        return parsed

    def save_conformance(
        self,
        *,
        policy_sha256: str,
        image_digest: str,
        adapter_name: str,
        adapter_version: str,
        status: str,
        details: dict | None = None,
    ) -> dict:
        require_sha256(policy_sha256, 'Hash SHA-256 da política')
        if not AT_VERSION_RE.fullmatch(image_digest):
            raise TrustStoreError('image_digest inválido para cache de conformance.')
        require_text(adapter_name, 'Nome do adaptador')
        if not ADAPTER_NAME_RE.fullmatch(adapter_name):
            raise TrustStoreError('Nome de adaptador inválido para cache de conformance.')
        require_text(adapter_version, 'Versão do adaptador')
        if status not in ('PASS', 'FAIL'):
            raise TrustStoreError('Status de conformance inválido.')
        record = {
            'schema_version': 1,
            'policy_sha256': policy_sha256,
            'image_digest': image_digest,
            'adapter_name': adapter_name,
            'adapter_version': adapter_version,
            'status': status,
            'verified_at': _utc_now(),
            'details': details or {},
        }
        payload = _canonical_json_bytes(record) + b'\n'
        target = self.root / f'conformance-{adapter_name}.json'
        tmp = self.root / f'.tmp-conformance-{adapter_name}-{os.getpid()}.json'
        tmp.write_bytes(payload)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
        if adapter_name == 'pi':
            legacy_target = self.root / 'conformance.json'
            legacy_tmp = self.root / f'.tmp-conformance-legacy-{os.getpid()}.json'
            legacy_tmp.write_bytes(payload)
            os.chmod(legacy_tmp, 0o644)
            os.replace(legacy_tmp, legacy_target)
        return record

    def load_conformance(
        self,
        *,
        policy_sha256: str,
        image_digest: str,
        adapter_name: str = 'pi',
    ) -> dict | None:
        require_text(adapter_name, 'Nome do adaptador')
        if not ADAPTER_NAME_RE.fullmatch(adapter_name):
            raise TrustStoreError('Nome de adaptador inválido para cache de conformance.')
        target = self.root / f'conformance-{adapter_name}.json'
        if not target.exists() and not target.is_symlink() and adapter_name == 'pi':
            target = self.root / 'conformance.json'
        if not target.exists() and not target.is_symlink():
            return None
        try:
            raw = _read_regular_nofollow(target)
            parsed = strict_json_loads(raw.decode('utf-8'), 'Cache de conformance')
        except (CoreError, OSError, UnicodeDecodeError):
            return {'status': 'STALE', 'reason': 'corrupt_conformance_cache'}
        if not isinstance(parsed, dict):
            return {'status': 'STALE', 'reason': 'invalid_conformance_cache'}
        if parsed.get('adapter_name') != adapter_name:
            return {
                'status': 'STALE',
                'reason': 'adapter_name_mismatch',
                'cached_adapter_name': parsed.get('adapter_name'),
            }
        if parsed.get('policy_sha256') != policy_sha256 or parsed.get('image_digest') != image_digest:
            return {
                'status': 'STALE',
                'reason': 'policy_or_digest_changed',
                'cached_policy_sha256': parsed.get('policy_sha256'),
                'cached_image_digest': parsed.get('image_digest'),
            }
        return parsed
