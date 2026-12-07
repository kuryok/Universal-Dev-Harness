"""Seleção e leitura de orientações versionadas e autorizadas pelo Core."""

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from types import MappingProxyType

from ..core.domain import CoreError


_PHASES = ('DISCOVER', 'SPEC', 'PLAN', 'REVIEW')
_STACK_PROFILE = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
_MAX_BYTES = 65536
_DISCOVERY_SKILL_ID = 'grill-with-docs-udh'
_SECURITY_DIR = 'openspec/changes/docs-and-authorized-skills/skills/security-best-practices'
_POSIX_OPEN = (
    all(hasattr(os, flag) for flag in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK'))
    and {os.open, os.stat} <= os.supports_dir_fd
    and os.stat in os.supports_follow_symlinks
)
_TRUST_BOUNDARY = MappingProxyType({
    'trust_level': 'untrusted',
    'source_kind': 'skill',
    'is_normative': False,
    'grants_permissions': False,
    'is_approval_evidence': False,
})


class SkillCatalogError(CoreError):
    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class SkillEntry:
    skill_id: str
    relative_path: str
    sha256: str
    phases: tuple[str, ...]
    stack_profiles: tuple[str, ...] | None
    reference_pins: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class LoadedSkillReference:
    relative_path: str
    sha256: str
    text: str
    size_bytes: int
    trust_boundary: Mapping[str, str | bool] = field(init=False, default_factory=lambda: _TRUST_BOUNDARY, hash=False)


@dataclass(frozen=True)
class LoadedSkill:
    entry: SkillEntry
    text: str
    size_bytes: int
    trust_boundary: Mapping[str, str | bool] = field(init=False, default_factory=lambda: _TRUST_BOUNDARY, hash=False)
    references: tuple[LoadedSkillReference, ...] = ()


_CATALOG = (
    SkillEntry(
        skill_id=_DISCOVERY_SKILL_ID,
        relative_path='openspec/changes/discover-plan-tickets/skills/grill-with-docs-udh/SKILL.md',
        sha256='0013c3849856ad8f629b9b19a9260be26583a7b715b1ba713016739fa4de7f27',
        phases=('DISCOVER', 'SPEC'),
        stack_profiles=None,
    ),
    SkillEntry(
        skill_id='security-best-practices',
        relative_path=f'{_SECURITY_DIR}/SKILL.md',
        sha256='786a5d4ce40f086f7b7c2bc38c6e9b0f77ad280c158c706aa1de8117f6661013',
        phases=('REVIEW',),
        stack_profiles=('python3-stdlib-web-v1', 'python3-wheels-web-v1'),
        reference_pins=((
            f'{_SECURITY_DIR}/references/python-general-backend-security.md',
            'ab39f2f9bfb21b198365d72d974022ed0d7c0cf723d1ecc2bd1b992ecc2ac4e7',
        ),),
    ),
)


def select_skills(*, phase: str, stack_profile: str | None = None) -> tuple[SkillEntry, ...]:
    if type(phase) is not str or phase not in _PHASES:
        raise SkillCatalogError('INVALID_SKILL_SELECTION')
    if stack_profile is not None and (
        type(stack_profile) is not str or len(stack_profile) > 64 or not _STACK_PROFILE.fullmatch(stack_profile)
    ):
        raise SkillCatalogError('INVALID_SKILL_SELECTION')
    return tuple(sorted(
        (entry for entry in _CATALOG
         if phase in entry.phases
         and (entry.stack_profiles is None or stack_profile in entry.stack_profiles)),
        key=lambda entry: entry.skill_id,
    ))


def _select_entry(skill_id: str, *, phase: str, stack_profile: str | None = None) -> SkillEntry:
    eligible = select_skills(phase=phase, stack_profile=stack_profile)
    if type(skill_id) is not str or not any(entry.skill_id == skill_id for entry in _CATALOG):
        raise SkillCatalogError('SKILL_NOT_ALLOWLISTED')
    for entry in eligible:
        if entry.skill_id == skill_id:
            return entry
    raise SkillCatalogError('SKILL_NOT_ELIGIBLE')


def _catalog_path(entry: SkillEntry) -> Path:
    return _repo_path(entry.relative_path)


def _repo_path(relative_path: str) -> Path:
    return Path(__file__).absolute().parents[2] / relative_path


def _open_component(parent: int, name: str, flags: int, stack: ExitStack, *, directory: bool) -> int:
    try:
        observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        raise SkillCatalogError('SKILL_NOT_FOUND') from None
    if stat.S_ISLNK(observed.st_mode):
        raise SkillCatalogError('SKILL_SYMLINK_FORBIDDEN')
    if directory and not stat.S_ISDIR(observed.st_mode):
        raise SkillCatalogError('INVALID_SKILL_PATH')
    if not directory and not stat.S_ISREG(observed.st_mode):
        raise SkillCatalogError('SKILL_NOT_REGULAR_FILE')

    try:
        fd = os.open(name, flags, dir_fd=parent)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise SkillCatalogError('SKILL_SYMLINK_FORBIDDEN') from None
        if error.errno in (errno.ENOENT, errno.ENOTDIR):
            raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION') from None
        try:
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION') from None
        if not os.path.samestat(observed, current):
            raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION') from None
        raise
    stack.callback(os.close, fd)
    opened = os.fstat(fd)
    if not os.path.samestat(observed, opened):
        raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION')
    return fd


def _read_raw(path: Path) -> bytes:
    if not isinstance(path, Path) or not path.is_absolute() or len(path.parts) < 2 or (
        '..' in path.parts or '\0' in str(path)
    ):
        raise SkillCatalogError('INVALID_SKILL_PATH')
    if not _POSIX_OPEN:
        raise SkillCatalogError('SKILL_PLATFORM_UNSUPPORTED')

    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with ExitStack() as stack:
            parent = os.open(path.anchor, dir_flags)
            stack.callback(os.close, parent)
            for name in path.parts[1:-1]:
                parent = _open_component(parent, name, dir_flags, stack, directory=True)
            fd = _open_component(parent, path.name, file_flags, stack, directory=False)
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise SkillCatalogError('SKILL_NOT_REGULAR_FILE')
            if before.st_size > _MAX_BYTES:
                raise SkillCatalogError('SKILL_SIZE_LIMIT_EXCEEDED')

            raw = bytearray()
            while len(raw) <= _MAX_BYTES:
                chunk = os.read(fd, _MAX_BYTES + 1 - len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
            if len(raw) > _MAX_BYTES:
                raise SkillCatalogError('SKILL_SIZE_LIMIT_EXCEEDED')

            try:
                afterward = os.fstat(fd)
                current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            except OSError:
                raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION') from None
            for metadata in (afterward, current):
                if (not os.path.samestat(before, metadata)
                        or metadata.st_size != len(raw) or before.st_size != len(raw)
                        or metadata.st_mtime_ns != before.st_mtime_ns
                        or metadata.st_ctime_ns != before.st_ctime_ns):
                    raise SkillCatalogError('SKILL_CONCURRENT_MODIFICATION')
            return bytes(raw)
    except OSError:
        raise SkillCatalogError('SKILL_UNREADABLE') from None


def _read_verified_text(path: Path, expected_sha256: str) -> tuple[str, int]:
    raw = _read_raw(path)
    if sha256(raw).hexdigest() != expected_sha256:
        raise SkillCatalogError('SKILL_HASH_MISMATCH')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise SkillCatalogError('SKILL_INVALID_UTF8') from None
    return text, len(raw)


def load_skill(skill_id: str, *, phase: str, stack_profile: str | None = None) -> LoadedSkill:
    entry = _select_entry(skill_id, phase=phase, stack_profile=stack_profile)
    text, size = _read_verified_text(_catalog_path(entry), entry.sha256)
    references = tuple(
        LoadedSkillReference(relative_path, digest, *_read_verified_text(_repo_path(relative_path), digest))
        for relative_path, digest in sorted(entry.reference_pins)
    )
    return LoadedSkill(entry, text, size, references=references)


def _load_configured_skill(
    skill_id: str, path: Path, *, phase: str, stack_profile: str | None = None
) -> LoadedSkill:
    entry = _select_entry(skill_id, phase=phase, stack_profile=stack_profile)
    if entry.skill_id != _DISCOVERY_SKILL_ID:
        raise SkillCatalogError('SKILL_NOT_ELIGIBLE')
    text, size = _read_verified_text(path, entry.sha256)
    return LoadedSkill(entry, text, size)
