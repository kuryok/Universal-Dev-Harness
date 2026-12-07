"""Política determinística de dependências, lockfile, scripts (B2.4/B2.5/subcontrato B2.7) e elevação FAST→STANDARD."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import ipaddress
import json
import re
from types import MappingProxyType
import unicodedata

from ..core.domain import CoreError, VALID_MODES, require_sha256, require_timestamp
from ..core.explanations import make_explanation

SUPPORTED_ECOSYSTEM = 'python-wheel-v1'
VALID_USER_MODES = ('beginner', 'advanced')
VALID_ARTIFACT_KINDS = ('wheel', 'sdist')
VALID_SCRIPT_EXCEPTION_SOURCES = ('stack_profile', 'advanced_user_decision')
VALID_ALLOWED_WHEEL_PLATFORMS_T1 = ('any',)
STACK_PROFILE_REGISTRY_SENTINEL = 'stack-profile'

MAX_MANIFEST_TEXT_BYTES = 65536
MAX_MANIFEST_LINES = 1024
MAX_RAW_ENTRIES_ANTI_DOS = 256
MAX_PREINSTALLED_PACKAGES = 128
MAX_PROFILE_SCRIPT_EXCEPTIONS = 64
MAX_ADVANCED_SCRIPT_EXCEPTIONS = 64
MAX_ALLOWED_REGISTRIES = 16
MAX_PACKAGES_LIMIT = 128
MAX_PACKAGE_BYTES_LIMIT = 67108864
MAX_TOTAL_BYTES_LIMIT = 536870912
MAX_VERSION_SPECIFIER_CHARS = 4 * (2 + 64) + 3

FORBIDDEN_UNICODE_CATEGORIES = frozenset({'Cc', 'Cf', 'Cs', 'Zl', 'Zp'})
FORBIDDEN_REGISTRY_SUFFIXES = (
    'localhost',
    'local',
    'internal',
    'localdomain',
    'home.arpa',
    'arpa',
    'invalid',
    'test',
    'example',
)

_STACK_PROFILE_RE = re.compile(r'\A[a-z0-9][a-z0-9._-]{0,127}\Z')
_PACKAGE_NAME_RE = re.compile(r'\A[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?\Z')
_PEP503_COLLAPSE_RE = re.compile(r'[-_.]+')
_REGISTRY_HOST_RE = re.compile(
    r'\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z'
)
_REGISTRY_TLD_RE = re.compile(r'\A[a-z]{2,63}\Z')

STRICT_VERSION_RE = re.compile(
    r'\A(?P<release>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){0,4})'
    r'(?:(?P<pre_type>a|b|rc)(?P<pre_num>0|[1-9][0-9]*))?'
    r'(?:\.post(?P<post_num>0|[1-9][0-9]*))?'
    r'(?:\.dev(?P<dev_num>0|[1-9][0-9]*))?\Z'
)
_SPECIFIER_CLAUSE_RE = re.compile(r'\A(==|!=|>=|<=|~=|<(?!<)|>(?!>))([^\s,]+)\Z')
_REQ_LINE_SPLIT_RE = re.compile(r'\A([A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?)[ \t]*(.*)\Z')
_REQ_CLAUSE_SPACED_RE = re.compile(r'\A(==|!=|>=|<=|~=|<(?!<)|>(?!>))[ \t]*([^\s,]+)\Z')

_FILENAME_RE = re.compile(r'\A[A-Za-z0-9][A-Za-z0-9._+-]{0,199}\Z')
_WHEEL_DIST_RE = re.compile(r'\A[A-Za-z0-9](?:[A-Za-z0-9._]{0,126}[A-Za-z0-9])?\Z')
_WHEEL_BUILD_RE = re.compile(r'\A[0-9][A-Za-z0-9_]*\Z')
_PEP425_TAG_RE = re.compile(r'\A[a-z0-9_]+\Z')

_EDITABLE_FLAG_RE = re.compile(r'\A(?:-e|--editable)(?:\s|\Z|=)', re.IGNORECASE)
_VCS_RE = re.compile(
    r'(?:\A|[\s@=])(?:git|hg|svn|bzr)\+|\.git(?:\Z|[/#@?]|\s+(?!\s|==|!=|>=|<=|~=|[<>]))',
    re.IGNORECASE,
)
_URL_RE = re.compile(r'://|@|(?:\A|[\s=])(?:https?|ftp|file):', re.IGNORECASE)
_LOCAL_PATH_PREFIX_RE = re.compile(r'\A(?:\./|\.\./|/|\\|~|[A-Za-z]:)', re.IGNORECASE)
_LOCAL_ARCHIVE_SUFFIX_RE = re.compile(r'(?:\.whl|\.tar\.gz|\.tgz|\.zip)\Z', re.IGNORECASE)
_LOCAL_PATH_ASSIGN_RE = re.compile(r'(?<![A-Za-z0-9_.-])path\s*=(?!=)', re.IGNORECASE)

_MANIFEST_KEYS = frozenset({'schema_version', 'ecosystem', 'stack_profile', 'dependencies'})
_MANIFEST_DEP_KEYS = frozenset({'name', 'specifier'})
_LOCKFILE_KEYS = frozenset({'schema_version', 'ecosystem', 'stack_profile', 'policy_sha256', 'packages'})
_LOCKFILE_PACKAGE_KEYS = frozenset({
    'name',
    'version',
    'filename',
    'artifact_kind',
    'registry',
    'sha256',
    'size_bytes',
    'requires_install_script',
})
_VIOLATION_PRECEDENCE = {
    'UNSUPPORTED_ARTIFACT_KIND': 0,
    'UNSUPPORTED_NATIVE_PACKAGE': 1,
    'INSTALL_SCRIPT_DENIED': 2,
}
_PRE_STAGE_ORDER = {'a': 0, 'b': 1, 'rc': 2}


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _sha256_canonical(payload: object) -> str:
    return hashlib.sha256(_canonical_json(payload).encode('utf-8')).hexdigest()


def _build_immutable_explanation(
    *,
    category: str,
    reason_code: str,
    what_happened: str,
    why_it_matters: str,
    what_was_verified: str,
    safe_next_action: str,
    severity: str = 'error',
) -> MappingProxyType:
    card = make_explanation(
        category=category,
        reason_code=reason_code,
        what_happened=what_happened,
        why_it_matters=why_it_matters,
        what_was_verified=what_was_verified,
        safe_next_action=safe_next_action,
        severity=severity,
    )
    if card.get('allows_bypass') is not False:
        raise CoreError('Invariante violado: cartão ADR-025 nunca pode permitir bypass.')
    return MappingProxyType(card)


class DependencyPolicyError(CoreError):
    """Erro fail-closed de contrato ou política determinística de dependências."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = 'DEPENDENCY_POLICY_ERROR',
        category: str = 'POLICY_VIOLATION',
        why_it_matters: str | None = None,
        what_was_verified: str | None = None,
        safe_next_action: str | None = None,
        severity: str = 'error',
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.category = category
        self.explanation = _build_immutable_explanation(
            category=category,
            reason_code=reason_code,
            what_happened=message,
            why_it_matters=why_it_matters or (
                'Manifestos, lockfiles e dependências externas são tratados como não confiáveis para '
                'evitar execução de código arbitrário, substituição de pacotes ou quebra de isolamento.'
            ),
            what_was_verified=what_was_verified or (
                f'Validação determinística da política de dependências retornou código {reason_code}.'
            ),
            safe_next_action=safe_next_action or (
                'Use apenas biblioteca padrão ou pacotes compatíveis declarados por nome e versão '
                'dentro da política do perfil de stack.'
            ),
            severity=severity,
        )


def _require_strict_str(value: object, field: str, *, reason_code: str) -> str:
    if type(value) is not str:
        raise DependencyPolicyError(f'{field} deve ser texto (str estrito).', reason_code=reason_code)
    return value


def _require_strict_int(value: object, field: str, minimum: int, maximum: int, *, reason_code: str) -> int:
    if type(value) is not int:
        raise DependencyPolicyError(f'{field} deve ser inteiro estrito.', reason_code=reason_code)
    if value < minimum or value > maximum:
        raise DependencyPolicyError(
            f'{field} fora do intervalo permitido ({minimum}..{maximum}).',
            reason_code=reason_code,
        )
    return value


def _require_strict_bool(value: object, field: str, *, reason_code: str) -> bool:
    if type(value) is not bool:
        raise DependencyPolicyError(f'{field} deve ser booleano estrito.', reason_code=reason_code)
    return value


def _require_strict_sha256(value: object, field: str, *, reason_code: str) -> str:
    if type(value) is not str:
        raise DependencyPolicyError(f'{field} deve ser SHA-256 hexadecimal minúsculo.', reason_code=reason_code)
    try:
        return require_sha256(value, field)
    except CoreError as exc:
        raise DependencyPolicyError(str(exc), reason_code=reason_code) from exc


def _require_strict_timestamp(value: object, field: str, *, reason_code: str) -> str:
    if type(value) is not str:
        raise DependencyPolicyError(f'{field} deve ser timestamp UTC RFC 3339 (str estrito).', reason_code=reason_code)
    try:
        return require_timestamp(value)
    except CoreError as exc:
        raise DependencyPolicyError(str(exc), reason_code=reason_code) from exc


def _contains_forbidden_unicode(text: str, *, allow_whitespace_controls: bool = False) -> bool:
    for ch in text:
        if ch == '\x00':
            return True
        if allow_whitespace_controls and ch in ('\n', '\r', '\t'):
            continue
        if unicodedata.category(ch) in FORBIDDEN_UNICODE_CATEGORIES:
            return True
    return False


def normalize_package_name(name: object) -> str:
    """Valida nome de pacote PEP 503/508 fail-closed e normaliza em lowercase com hífens."""
    raw = _require_strict_str(name, 'Nome do pacote', reason_code='INVALID_PACKAGE_NAME')
    if not raw.isascii() or '..' in raw or not _PACKAGE_NAME_RE.fullmatch(raw):
        raise DependencyPolicyError(
            'Nome de pacote fora do padrão PEP 503/508 permitido.',
            reason_code='INVALID_PACKAGE_NAME',
        )
    return _PEP503_COLLAPSE_RE.sub('-', raw).lower()


@dataclass(frozen=True)
class ParsedVersion:
    raw: str
    release: tuple[int, ...]
    release_trim: tuple[int, ...]
    pre: tuple[str, int] | None
    post: int | None
    dev: int | None

    @property
    def sort_key(self) -> tuple:
        if self.pre is None and self.post is None and self.dev is not None:
            pre_key: tuple = (-1,)
        elif self.pre is not None:
            pre_key = (0, _PRE_STAGE_ORDER[self.pre[0]], self.pre[1])
        else:
            pre_key = (1,)
        post_key = (0,) if self.post is None else (1, self.post)
        dev_key = (0, self.dev) if self.dev is not None else (1,)
        return (self.release_trim, pre_key, post_key, dev_key)


def parse_strict_version(version: object, *, reason_code: str = 'INVALID_PACKAGE_VERSION') -> ParsedVersion:
    """Valida versão PEP 440 estrita (sem +local, epochs, prefixo v, curingas ou zeros à esquerda)."""
    raw = _require_strict_str(version, 'Versão do pacote', reason_code=reason_code)
    if not raw.isascii() or not 1 <= len(raw) <= 64:
        raise DependencyPolicyError('Versão do pacote fora do limite ou não ASCII.', reason_code=reason_code)
    match = STRICT_VERSION_RE.fullmatch(raw)
    if match is None:
        raise DependencyPolicyError(
            f'Versão do pacote fora da gramática PEP 440 estrita: {raw!r}.',
            reason_code=reason_code,
        )
    release = tuple(int(part) for part in match.group('release').split('.'))
    trimmed = list(release)
    while len(trimmed) > 1 and trimmed[-1] == 0:
        trimmed.pop()
    pre_type = match.group('pre_type')
    pre_num = match.group('pre_num')
    post_num = match.group('post_num')
    dev_num = match.group('dev_num')
    return ParsedVersion(
        raw=raw,
        release=release,
        release_trim=tuple(trimmed),
        pre=(pre_type, int(pre_num)) if pre_type is not None else None,
        post=int(post_num) if post_num is not None else None,
        dev=int(dev_num) if dev_num is not None else None,
    )


def pep440_key(version: str) -> tuple:
    """Retorna a chave canônica PEP 440 de 4 componentes para comparação determinística."""
    return parse_strict_version(version).sort_key


def parse_version_specifier(
    specifier: object,
    *,
    reason_code: str = 'INVALID_VERSION_SPECIFIER',
) -> tuple[tuple[str, str], ...]:
    """Valida especificador estrito de 1..4 cláusulas PEP 440 sem espaços."""
    raw = _require_strict_str(specifier, 'Especificador de versão', reason_code=reason_code)
    if not raw or not raw.isascii() or len(raw) > MAX_VERSION_SPECIFIER_CHARS or any(ch.isspace() for ch in raw):
        raise DependencyPolicyError(
            'Especificador de versão deve ser ASCII compacto não vazio.',
            reason_code=reason_code,
        )
    clauses = raw.split(',')
    if not 1 <= len(clauses) <= 4:
        raise DependencyPolicyError(
            'Especificador de versão deve conter entre 1 e 4 cláusulas.',
            reason_code=reason_code,
        )
    parsed: list[tuple[str, str]] = []
    for clause in clauses:
        match = _SPECIFIER_CLAUSE_RE.fullmatch(clause)
        if match is None:
            raise DependencyPolicyError(
                f'Cláusula de versão fora do contrato: {clause!r}.',
                reason_code=reason_code,
            )
        op, ver_str = match.group(1), match.group(2)
        ver = parse_strict_version(ver_str, reason_code=reason_code)
        if op == '~=' and len(ver.release) < 2:
            raise DependencyPolicyError(
                'Operador ~= exige ao menos dois segmentos de release (ex.: ~=1.2).',
                reason_code=reason_code,
            )
        parsed.append((op, ver.raw))
    return tuple(parsed)


def version_satisfies_specifier(version: str, specifier: str) -> bool:
    """Avalia deterministicamente se uma versão estrita satisfaz todas as cláusulas do especificador."""
    cand = parse_strict_version(version)
    cand_key = cand.sort_key
    clauses = parse_version_specifier(specifier)
    for op, target_raw in clauses:
        target = parse_strict_version(target_raw)
        target_key = target.sort_key
        if op == '==':
            if cand_key != target_key:
                return False
        elif op == '!=':
            if cand_key == target_key:
                return False
        elif op == '>=':
            if cand_key < target_key:
                return False
        elif op == '<=':
            if cand_key > target_key:
                return False
        elif op == '>':
            if cand_key <= target_key:
                return False
        elif op == '<':
            if cand_key >= target_key:
                return False
        elif op == '~=':
            if cand_key < target_key:
                return False
            prefix_len = len(target.release) - 1
            cand_prefix = cand.release[:prefix_len] + (0,) * max(0, prefix_len - len(cand.release))
            if cand_prefix != target.release[:prefix_len]:
                return False
        else:  # pragma: no cover - guarded by _SPECIFIER_CLAUSE_RE
            raise DependencyPolicyError(f'Operador não suportado: {op!r}.', reason_code='INVALID_VERSION_SPECIFIER')
    return True


def validate_registry_host(host: object) -> str:
    """Valida hostname DNS público de registry em allowlist (bloqueia IPs, localhost e domínios reservados)."""
    raw = _require_strict_str(host, 'Hostname do registry', reason_code='INVALID_REGISTRY_HOST')
    if not raw.isascii() or not 1 <= len(raw) <= 253:
        raise DependencyPolicyError('Hostname do registry inválido ou excede 253 bytes.', reason_code='INVALID_REGISTRY_HOST')
    if not _REGISTRY_HOST_RE.fullmatch(raw):
        raise DependencyPolicyError(
            f'Hostname do registry fora do padrão DNS público em lowercase: {raw!r}.',
            reason_code='INVALID_REGISTRY_HOST',
        )
    labels = raw.split('.')
    if not _REGISTRY_TLD_RE.fullmatch(labels[-1]):
        raise DependencyPolicyError(
            f'TLD do registry deve conter apenas letras ASCII: {raw!r}.',
            reason_code='INVALID_REGISTRY_HOST',
        )
    try:
        ipaddress.ip_address(raw)
    except ValueError:
        pass
    else:
        raise DependencyPolicyError('Endereço IP literal é proibido como registry.', reason_code='INVALID_REGISTRY_HOST')

    for suffix in FORBIDDEN_REGISTRY_SUFFIXES:
        if raw == suffix or raw.endswith('.' + suffix):
            raise DependencyPolicyError(
                f'Domínio local ou reservado não permitido como registry: {raw!r}.',
                reason_code='INVALID_REGISTRY_HOST',
            )
    return raw


@dataclass(frozen=True)
class PinnedPackageRef:
    name: str
    version: str
    sha256: str

    def __post_init__(self) -> None:
        raw_name = _require_strict_str(self.name, 'Nome do pacote pré-instalado', reason_code='INVALID_PACKAGE_NAME')
        canonical = normalize_package_name(raw_name)
        if raw_name != canonical:
            raise DependencyPolicyError(
                f'PinnedPackageRef exige nome já em forma canônica PEP 503 ({canonical!r}).',
                reason_code='INVALID_PACKAGE_NAME',
            )
        parse_strict_version(self.version, reason_code='INVALID_PACKAGE_VERSION')
        _require_strict_sha256(self.sha256, 'SHA-256 do pacote pré-instalado', reason_code='MISSING_OR_INVALID_HASH')

    @property
    def triple(self) -> tuple[str, str, str]:
        return (self.name, self.version, self.sha256)

    def to_dict(self) -> dict:
        return {'name': self.name, 'version': self.version, 'sha256': self.sha256}


@dataclass(frozen=True)
class ScriptExceptionApproval:
    name: str
    version: str
    sha256: str
    source: str
    actor_route: str
    reason: str
    approved_at: str

    def __post_init__(self) -> None:
        raw_name = _require_strict_str(self.name, 'Nome do pacote na exceção', reason_code='INVALID_SCRIPT_EXCEPTION')
        try:
            canonical = normalize_package_name(raw_name)
        except DependencyPolicyError as exc:
            raise DependencyPolicyError(str(exc), reason_code='INVALID_SCRIPT_EXCEPTION') from exc
        if raw_name != canonical:
            raise DependencyPolicyError(
                f'ScriptExceptionApproval exige nome em forma canônica PEP 503 ({canonical!r}).',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        parse_strict_version(self.version, reason_code='INVALID_SCRIPT_EXCEPTION')
        _require_strict_sha256(self.sha256, 'SHA-256 da exceção de script', reason_code='INVALID_SCRIPT_EXCEPTION')
        source = _require_strict_str(self.source, 'Origem da exceção', reason_code='INVALID_SCRIPT_EXCEPTION')
        if source not in VALID_SCRIPT_EXCEPTION_SOURCES:
            raise DependencyPolicyError(
                'Origem da exceção de script deve ser stack_profile ou advanced_user_decision.',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        actor_route = _require_strict_str(self.actor_route, 'Rota do ator da exceção', reason_code='INVALID_SCRIPT_EXCEPTION')
        expected_route = 'STACK_PROFILE_RELEASE' if source == 'stack_profile' else 'OPERATOR_LOCAL'
        if actor_route != expected_route:
            raise DependencyPolicyError(
                f'Exceção {source} exige actor_route={expected_route!r}.',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        reason = _require_strict_str(self.reason, 'Justificativa da exceção', reason_code='INVALID_SCRIPT_EXCEPTION')
        if not 1 <= len(reason) <= 512 or reason != reason.strip() or _contains_forbidden_unicode(reason):
            raise DependencyPolicyError(
                'Justificativa da exceção deve ser texto trimmed de 1..512 caracteres sem controles/surrogates.',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        _require_strict_timestamp(self.approved_at, 'Timestamp da exceção', reason_code='INVALID_SCRIPT_EXCEPTION')

    @property
    def triple(self) -> tuple[str, str, str]:
        return (self.name, self.version, self.sha256)

    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'version': self.version,
            'sha256': self.sha256,
            'source': self.source,
            'actor_route': self.actor_route,
            'reason': self.reason,
            'approved_at': self.approved_at,
        }


@dataclass(frozen=True)
class StackDependencyProfile:
    stack_profile: str
    ecosystem: str
    allow_external_packages: bool
    allowed_registries: tuple[str, ...]
    allowed_artifact_kinds: tuple[str, ...]
    allowed_wheel_platforms: tuple[str, ...]
    preinstalled_packages: tuple[PinnedPackageRef, ...]
    script_exceptions: tuple[ScriptExceptionApproval, ...]
    max_packages: int
    max_package_bytes: int
    max_total_bytes: int

    def __post_init__(self) -> None:
        sp = _require_strict_str(self.stack_profile, 'Identificador do perfil de stack', reason_code='INVALID_STACK_PROFILE')
        if not sp.isascii() or '..' in sp or not _STACK_PROFILE_RE.fullmatch(sp):
            raise DependencyPolicyError('Identificador de perfil de stack inválido.', reason_code='INVALID_STACK_PROFILE')

        eco = _require_strict_str(self.ecosystem, 'Ecossistema do perfil', reason_code='INVALID_STACK_PROFILE')
        if eco != SUPPORTED_ECOSYSTEM:
            raise DependencyPolicyError(
                f'Ecossistema não suportado: {eco!r} (esperado {SUPPORTED_ECOSYSTEM!r}).',
                reason_code='INVALID_STACK_PROFILE',
            )

        allow_ext = _require_strict_bool(self.allow_external_packages, 'allow_external_packages', reason_code='INVALID_STACK_PROFILE')

        if type(self.allowed_registries) is not tuple:
            raise DependencyPolicyError('allowed_registries deve ser tupla imutável.', reason_code='INVALID_STACK_PROFILE')
        seen_regs: set[str] = set()
        for reg in self.allowed_registries:
            validated_reg = validate_registry_host(reg)
            if validated_reg in seen_regs:
                raise DependencyPolicyError('Registry duplicado em allowed_registries.', reason_code='INVALID_STACK_PROFILE')
            seen_regs.add(validated_reg)
        if allow_ext:
            if not 1 <= len(self.allowed_registries) <= MAX_ALLOWED_REGISTRIES:
                raise DependencyPolicyError(
                    f'allow_external_packages=True exige 1..{MAX_ALLOWED_REGISTRIES} registries em allowlist.',
                    reason_code='INVALID_STACK_PROFILE',
                )
        else:
            if len(self.allowed_registries) != 0:
                raise DependencyPolicyError(
                    'allow_external_packages=False exige allowed_registries vazia.',
                    reason_code='INVALID_STACK_PROFILE',
                )

        if type(self.allowed_artifact_kinds) is not tuple or not self.allowed_artifact_kinds:
            raise DependencyPolicyError('allowed_artifact_kinds deve ser tupla não vazia.', reason_code='INVALID_STACK_PROFILE')
        seen_kinds: set[str] = set()
        for kind in self.allowed_artifact_kinds:
            if type(kind) is not str or kind not in VALID_ARTIFACT_KINDS or kind in seen_kinds:
                raise DependencyPolicyError('allowed_artifact_kinds contém tipo inválido ou duplicado.', reason_code='INVALID_STACK_PROFILE')
            seen_kinds.add(kind)

        if (
            type(self.allowed_wheel_platforms) is not tuple
            or not all(type(plat) is str for plat in self.allowed_wheel_platforms)
            or self.allowed_wheel_platforms != VALID_ALLOWED_WHEEL_PLATFORMS_T1
        ):
            raise DependencyPolicyError(
                "No recorte T1, allowed_wheel_platforms é restrito fail-closed a ('any',).",
                reason_code='INVALID_STACK_PROFILE',
            )

        if type(self.preinstalled_packages) is not tuple or len(self.preinstalled_packages) > MAX_PREINSTALLED_PACKAGES:
            raise DependencyPolicyError(
                f'preinstalled_packages deve ser tupla com 0..{MAX_PREINSTALLED_PACKAGES} itens.',
                reason_code='INVALID_STACK_PROFILE',
            )
        seen_pre_names: set[str] = set()
        for item in self.preinstalled_packages:
            if not isinstance(item, PinnedPackageRef):
                raise DependencyPolicyError('Item inválido em preinstalled_packages.', reason_code='INVALID_STACK_PROFILE')
            if item.name in seen_pre_names:
                raise DependencyPolicyError('Pacote duplicado em preinstalled_packages.', reason_code='INVALID_STACK_PROFILE')
            seen_pre_names.add(item.name)

        if type(self.script_exceptions) is not tuple or len(self.script_exceptions) > MAX_PROFILE_SCRIPT_EXCEPTIONS:
            raise DependencyPolicyError(
                f'script_exceptions deve ser tupla com 0..{MAX_PROFILE_SCRIPT_EXCEPTIONS} itens.',
                reason_code='INVALID_STACK_PROFILE',
            )
        seen_exc: set[tuple[str, str, str]] = set()
        for exc_item in self.script_exceptions:
            if not isinstance(exc_item, ScriptExceptionApproval):
                raise DependencyPolicyError('Item inválido em script_exceptions.', reason_code='INVALID_STACK_PROFILE')
            if exc_item.source != 'stack_profile' or exc_item.actor_route != 'STACK_PROFILE_RELEASE':
                raise DependencyPolicyError(
                    'Exceções do perfil devem ter source="stack_profile" e actor_route="STACK_PROFILE_RELEASE".',
                    reason_code='INVALID_STACK_PROFILE',
                )
            if exc_item.triple in seen_exc:
                raise DependencyPolicyError('Exceção de script duplicada no perfil.', reason_code='INVALID_STACK_PROFILE')
            seen_exc.add(exc_item.triple)

        if allow_ext:
            _require_strict_int(self.max_packages, 'max_packages', 1, MAX_PACKAGES_LIMIT, reason_code='INVALID_STACK_PROFILE')
        else:
            _require_strict_int(self.max_packages, 'max_packages', 0, 0, reason_code='INVALID_STACK_PROFILE')

        max_pkg_b = _require_strict_int(
            self.max_package_bytes, 'max_package_bytes', 1, MAX_PACKAGE_BYTES_LIMIT, reason_code='INVALID_STACK_PROFILE'
        )
        max_tot_b = _require_strict_int(
            self.max_total_bytes, 'max_total_bytes', 1, MAX_TOTAL_BYTES_LIMIT, reason_code='INVALID_STACK_PROFILE'
        )
        if max_tot_b < max_pkg_b:
            raise DependencyPolicyError(
                'max_total_bytes não pode ser menor que max_package_bytes.',
                reason_code='INVALID_STACK_PROFILE',
            )

    def to_dict(self) -> dict:
        return {
            'stack_profile': self.stack_profile,
            'ecosystem': self.ecosystem,
            'allow_external_packages': self.allow_external_packages,
            'allowed_registries': list(self.allowed_registries),
            'allowed_artifact_kinds': list(self.allowed_artifact_kinds),
            'allowed_wheel_platforms': list(self.allowed_wheel_platforms),
            'preinstalled_packages': [item.to_dict() for item in self.preinstalled_packages],
            'script_exceptions': [item.to_dict() for item in self.script_exceptions],
            'max_packages': self.max_packages,
            'max_package_bytes': self.max_package_bytes,
            'max_total_bytes': self.max_total_bytes,
        }

    @property
    def policy_sha256(self) -> str:
        return _sha256_canonical(self.to_dict())


BUILTIN_DEPENDENCY_PROFILES: MappingProxyType[str, StackDependencyProfile] = MappingProxyType({
    'python3-stdlib-web-v1': StackDependencyProfile(
        stack_profile='python3-stdlib-web-v1',
        ecosystem=SUPPORTED_ECOSYSTEM,
        allow_external_packages=False,
        allowed_registries=(),
        allowed_artifact_kinds=('wheel',),
        allowed_wheel_platforms=('any',),
        preinstalled_packages=(),
        script_exceptions=(),
        max_packages=0,
        max_package_bytes=33554432,
        max_total_bytes=134217728,
    ),
    'python3-wheels-web-v1': StackDependencyProfile(
        stack_profile='python3-wheels-web-v1',
        ecosystem=SUPPORTED_ECOSYSTEM,
        allow_external_packages=True,
        allowed_registries=('pypi.org', 'files.pythonhosted.org'),
        allowed_artifact_kinds=('wheel',),
        allowed_wheel_platforms=('any',),
        preinstalled_packages=(),
        script_exceptions=(),
        max_packages=64,
        max_package_bytes=33554432,
        max_total_bytes=134217728,
    ),
})


def get_builtin_dependency_profile(stack_profile: object) -> StackDependencyProfile:
    """Retorna um perfil de dependências embutido pelo identificador exato."""
    key = _require_strict_str(stack_profile, 'Identificador do perfil de stack', reason_code='UNKNOWN_STACK_PROFILE')
    profile = BUILTIN_DEPENDENCY_PROFILES.get(key)
    if profile is None:
        raise DependencyPolicyError(
            f'Perfil de stack não encontrado na política embutida: {key!r}.',
            reason_code='UNKNOWN_STACK_PROFILE',
        )
    return profile


@dataclass(frozen=True)
class ManifestDependency:
    name: str
    specifier: str

    def to_dict(self) -> dict:
        return {'name': self.name, 'specifier': self.specifier}


@dataclass(frozen=True)
class ValidatedManifest:
    schema_version: int
    ecosystem: str
    stack_profile: str
    dependencies: tuple[ManifestDependency, ...]
    manifest_sha256: str

    def to_payload_dict(self) -> dict:
        return {
            'schema_version': self.schema_version,
            'ecosystem': self.ecosystem,
            'stack_profile': self.stack_profile,
            'dependencies': [dep.to_dict() for dep in self.dependencies],
        }

    def to_dict(self) -> dict:
        payload = self.to_payload_dict()
        payload['manifest_sha256'] = self.manifest_sha256
        return payload


@dataclass(frozen=True)
class LockfilePackage:
    name: str
    version: str
    filename: str
    artifact_kind: str
    registry: str
    sha256: str
    size_bytes: int
    requires_install_script: bool

    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'version': self.version,
            'filename': self.filename,
            'artifact_kind': self.artifact_kind,
            'registry': self.registry,
            'sha256': self.sha256,
            'size_bytes': self.size_bytes,
            'requires_install_script': self.requires_install_script,
        }


@dataclass(frozen=True)
class ValidatedLockfile:
    schema_version: int
    ecosystem: str
    stack_profile: str
    policy_sha256: str
    packages: tuple[LockfilePackage, ...]
    lockfile_sha256: str

    def _payload_with_packages(self, packages: object) -> dict:
        return {
            'schema_version': self.schema_version,
            'ecosystem': self.ecosystem,
            'stack_profile': self.stack_profile,
            'policy_sha256': self.policy_sha256,
            'packages': packages,
        }

    def to_payload_dict(self) -> dict:
        return self._payload_with_packages([pkg.to_dict() for pkg in self.packages])

    def to_dict(self) -> dict:
        payload = self.to_payload_dict()
        payload['lockfile_sha256'] = self.lockfile_sha256
        return payload


def _require_profile(profile: object) -> StackDependencyProfile:
    if not isinstance(profile, StackDependencyProfile):
        raise DependencyPolicyError('profile deve ser uma instância válida de StackDependencyProfile.', reason_code='INVALID_STACK_PROFILE')
    return profile


def parse_untrusted_manifest(raw_manifest: object, *, profile: StackDependencyProfile) -> ValidatedManifest:
    """Valida e normaliza manifesto estruturado não confiável do workspace (B2.4(a)(d))."""
    prof = _require_profile(profile)
    if not isinstance(raw_manifest, Mapping) or any(type(k) is not str for k in raw_manifest.keys()):
        raise DependencyPolicyError('Manifesto deve ser um objeto com chaves textuais.', reason_code='INVALID_MANIFEST_SCHEMA')
    if set(raw_manifest.keys()) != _MANIFEST_KEYS:
        raise DependencyPolicyError(
            'Manifesto possui chaves ausentes ou extras não permitidas.',
            reason_code='INVALID_MANIFEST_SCHEMA',
        )
    if type(raw_manifest['schema_version']) is not int or raw_manifest['schema_version'] != 1:
        raise DependencyPolicyError('schema_version do manifesto deve ser inteiro estrito igual a 1.', reason_code='INVALID_MANIFEST_SCHEMA')
    if type(raw_manifest['ecosystem']) is not str or raw_manifest['ecosystem'] != prof.ecosystem:
        raise DependencyPolicyError('Ecossistema do manifesto diverge do perfil de stack.', reason_code='INVALID_MANIFEST_SCHEMA')
    if type(raw_manifest['stack_profile']) is not str or raw_manifest['stack_profile'] != prof.stack_profile:
        raise DependencyPolicyError('stack_profile do manifesto diverge do perfil de stack.', reason_code='INVALID_MANIFEST_SCHEMA')
    raw_deps = raw_manifest['dependencies']
    if type(raw_deps) is not list:
        raise DependencyPolicyError('dependencies do manifesto deve ser uma lista.', reason_code='INVALID_MANIFEST_SCHEMA')
    if len(raw_deps) > MAX_RAW_ENTRIES_ANTI_DOS:
        raise DependencyPolicyError(
            f'Manifesto excede o teto anti-DoS de {MAX_RAW_ENTRIES_ANTI_DOS} entradas.',
            reason_code='PACKAGE_LIMIT_EXCEEDED',
        )

    preinstalled_by_name = {ref.name: ref for ref in prof.preinstalled_packages}
    seen_names: set[str] = set()
    normalized: list[ManifestDependency] = []
    external_count = 0

    for item in raw_deps:
        if not isinstance(item, Mapping) or any(type(k) is not str for k in item.keys()):
            raise DependencyPolicyError('Entrada de dependência inválida no manifesto.', reason_code='INVALID_MANIFEST_SCHEMA')
        if set(item.keys()) != _MANIFEST_DEP_KEYS:
            raise DependencyPolicyError('Entrada de dependência deve conter exatamente name e specifier.', reason_code='INVALID_MANIFEST_SCHEMA')
        norm_name = normalize_package_name(item['name'])
        if norm_name in seen_names:
            raise DependencyPolicyError(
                f'Dependência duplicada após normalização PEP 503: {norm_name!r}.',
                reason_code='DUPLICATE_PACKAGE_NAME',
            )
        seen_names.add(norm_name)
        clauses = parse_version_specifier(item['specifier'])
        compact_spec = ','.join(f'{op}{ver}' for op, ver in clauses)

        pre_ref = preinstalled_by_name.get(norm_name)
        satisfied_by_preinstalled = pre_ref is not None and version_satisfies_specifier(pre_ref.version, compact_spec)
        if not prof.allow_external_packages:
            if not satisfied_by_preinstalled:
                raise DependencyPolicyError(
                    f'O perfil {prof.stack_profile} não permite dependências externas ({norm_name}).',
                    reason_code='EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE',
                    safe_next_action=(
                        'Use apenas a biblioteca padrão ou troque para um perfil de stack que permita '
                        'pacotes externos compatíveis.'
                    ),
                )
        elif not satisfied_by_preinstalled:
            external_count += 1
            if external_count > prof.max_packages:
                raise DependencyPolicyError(
                    f'Quantidade de dependências externas excede o limite do perfil ({prof.max_packages}).',
                    reason_code='PACKAGE_LIMIT_EXCEEDED',
                )

        normalized.append(ManifestDependency(name=norm_name, specifier=compact_spec))

    ordered = tuple(sorted(normalized, key=lambda dep: (dep.name, dep.specifier)))
    payload = {
        'schema_version': 1,
        'ecosystem': prof.ecosystem,
        'stack_profile': prof.stack_profile,
        'dependencies': [dep.to_dict() for dep in ordered],
    }
    return ValidatedManifest(
        schema_version=1,
        ecosystem=prof.ecosystem,
        stack_profile=prof.stack_profile,
        dependencies=ordered,
        manifest_sha256=_sha256_canonical(payload),
    )


def parse_requirements_text(raw_text: object, *, profile: StackDependencyProfile) -> ValidatedManifest:
    """Analisa texto bruto tipo requirements.txt fail-closed rejeitando URL/VCS/path/flags/smuggling."""
    prof = _require_profile(profile)
    if type(raw_text) is not str:
        raise DependencyPolicyError('Texto do manifesto deve ser str estrito.', reason_code='INVALID_MANIFEST_ENTRY')
    if _contains_forbidden_unicode(raw_text, allow_whitespace_controls=True):
        raise DependencyPolicyError(
            'Manifesto contém caractere de controle, formato Unicode ou surrogate proibido.',
            reason_code='INVALID_MANIFEST_ENTRY',
        )
    normalized_text = raw_text.replace('\r\n', '\n')
    if '\r' in normalized_text:
        raise DependencyPolicyError(
            'Manifesto contém retorno de carro (CR) isolado proibido.',
            reason_code='INVALID_MANIFEST_ENTRY',
        )
    if len(raw_text.encode('utf-8')) > MAX_MANIFEST_TEXT_BYTES:
        raise DependencyPolicyError(
            f'Manifesto excede o limite de {MAX_MANIFEST_TEXT_BYTES} bytes UTF-8.',
            reason_code='MANIFEST_LIMIT_EXCEEDED',
        )
    lines = normalized_text.split('\n')
    if len(lines) > MAX_MANIFEST_LINES:
        raise DependencyPolicyError(
            f'Manifesto excede o limite de {MAX_MANIFEST_LINES} linhas.',
            reason_code='MANIFEST_LIMIT_EXCEEDED',
        )

    deps: list[dict[str, str]] = []
    for raw_line in lines:
        line = raw_line.strip(' \t')
        if not line:
            continue
        # Passo 1: continuação de linha '\' verificada ANTES do descarte de '#' (anti-smuggling)
        if line.endswith('\\'):
            raise DependencyPolicyError(
                'Continuação de linha com barra invertida (\\) é proibida no manifesto.',
                reason_code='MANIFEST_LINE_CONTINUATION_FORBIDDEN',
            )
        # Passo 2: comentário de linha inteira
        if line.startswith('#'):
            continue
        # Passo 3: flag editable (-e / --editable)
        if _EDITABLE_FLAG_RE.search(line):
            if _VCS_RE.search(line):
                raise DependencyPolicyError(
                    'Dependência editable via VCS/git é proibida (B2.4(d)).',
                    reason_code='DEPENDENCY_VCS_FORBIDDEN',
                )
            raise DependencyPolicyError(
                'Dependência editable ou por caminho local é proibida (B2.4(d)).',
                reason_code='DEPENDENCY_LOCAL_PATH_FORBIDDEN',
            )
        # Passo 4: opções/flags de cliente de pacotes
        if line.startswith('-'):
            raise DependencyPolicyError(
                'Opções/flags de cliente de pacotes não são permitidas no manifesto.',
                reason_code='MANIFEST_OPTION_FORBIDDEN',
            )
        # Passo 5: referências VCS/git
        if _VCS_RE.search(line):
            raise DependencyPolicyError(
                'Dependência por repositório VCS/git é proibida (B2.4(d)).',
                reason_code='DEPENDENCY_VCS_FORBIDDEN',
            )
        # Passo 6: URL / PEP 508 direct ref
        if _URL_RE.search(line):
            raise DependencyPolicyError(
                'Dependência por URL direta é proibida (B2.4(d)).',
                reason_code='DEPENDENCY_URL_FORBIDDEN',
            )
        # Passo 7: caminho local / arquivo local
        if (
            line == '.'
            or _LOCAL_PATH_PREFIX_RE.search(line)
            or '/' in line
            or '\\' in line
            or '..' in line
            or _LOCAL_ARCHIVE_SUFFIX_RE.search(line)
            or _LOCAL_PATH_ASSIGN_RE.search(line)
        ):
            raise DependencyPolicyError(
                'Dependência por caminho local ou arquivo local é proibida (B2.4(d)).',
                reason_code='DEPENDENCY_LOCAL_PATH_FORBIDDEN',
            )
        # Passo 8: comentários inline, marcadores de ambiente e extras
        if '#' in line or ';' in line or '[' in line or ']' in line:
            raise DependencyPolicyError(
                'Comentários inline, marcadores de ambiente e extras não são permitidos neste contrato.',
                reason_code='INVALID_MANIFEST_ENTRY',
            )
        # Passo 9: separação estrita <raw_name> + <specifier>
        if not line.isascii():
            raise DependencyPolicyError('Linha de dependência deve conter apenas caracteres ASCII.', reason_code='INVALID_MANIFEST_ENTRY')
        split_match = _REQ_LINE_SPLIT_RE.fullmatch(line)
        if split_match is None:
            raise DependencyPolicyError(f'Entrada de dependência inválida: {line!r}.', reason_code='INVALID_MANIFEST_ENTRY')
        raw_name, raw_spec = split_match.group(1), split_match.group(2)
        if not raw_spec:
            raise DependencyPolicyError(
                f'Dependência sem especificador de versão explícito não é permitida: {raw_name!r}.',
                reason_code='INVALID_MANIFEST_ENTRY',
            )
        raw_clauses = raw_spec.split(',')
        if not 1 <= len(raw_clauses) <= 4:
            raise DependencyPolicyError(
                'Especificador de versão deve conter entre 1 e 4 cláusulas.',
                reason_code='INVALID_MANIFEST_ENTRY',
            )
        compact_parts: list[str] = []
        for raw_clause in raw_clauses:
            clause = raw_clause.strip(' \t')
            clause_match = _REQ_CLAUSE_SPACED_RE.fullmatch(clause)
            if clause_match is None:
                raise DependencyPolicyError(
                    f'Sintaxe de especificador inválida: {line!r}.',
                    reason_code='INVALID_MANIFEST_ENTRY',
                )
            op, ver_str = clause_match.group(1), clause_match.group(2)
            try:
                ver = parse_strict_version(ver_str, reason_code='INVALID_MANIFEST_ENTRY')
            except DependencyPolicyError as exc:
                raise DependencyPolicyError(str(exc), reason_code='INVALID_MANIFEST_ENTRY') from exc
            if op == '~=' and len(ver.release) < 2:
                raise DependencyPolicyError(
                    'Operador ~= exige ao menos dois segmentos de release.',
                    reason_code='INVALID_MANIFEST_ENTRY',
                )
            compact_parts.append(f'{op}{ver.raw}')
        deps.append({'name': raw_name, 'specifier': ','.join(compact_parts)})

    return parse_untrusted_manifest(
        {
            'schema_version': 1,
            'ecosystem': prof.ecosystem,
            'stack_profile': prof.stack_profile,
            'dependencies': deps,
        },
        profile=prof,
    )


def _parse_wheel_tags(filename: str, *, expected_name: str, expected_version: str) -> tuple[str, str, str]:
    if not filename.endswith('.whl'):
        raise DependencyPolicyError('Arquivo wheel deve terminar com .whl.', reason_code='INVALID_LOCKFILE_SCHEMA')
    stem = filename[:-4]
    parts = stem.split('-')
    if len(parts) not in (5, 6) or any(not part for part in parts):
        raise DependencyPolicyError(
            'Nome de arquivo wheel fora do formato PEP 427 ({dist}-{ver}(-{build})?-{py}-{abi}-{plat}.whl).',
            reason_code='INVALID_LOCKFILE_SCHEMA',
        )
    if len(parts) == 5:
        dist, ver, py_tag, abi_tag, plat_tag = parts
        build_tag = None
    else:
        dist, ver, build_tag, py_tag, abi_tag, plat_tag = parts

    if '..' in dist or not _WHEEL_DIST_RE.fullmatch(dist):
        raise DependencyPolicyError('Segmento de distribuição inválido no nome do wheel.', reason_code='INVALID_LOCKFILE_SCHEMA')
    try:
        norm_dist = normalize_package_name(dist)
    except DependencyPolicyError as exc:
        raise DependencyPolicyError(
            'Segmento de distribuição inválido no nome do wheel.',
            reason_code='INVALID_LOCKFILE_SCHEMA',
        ) from exc
    if norm_dist != expected_name or ver != expected_version:
        raise DependencyPolicyError(
            'Nome do arquivo wheel diverge de name/version declarados no lockfile.',
            reason_code='INVALID_LOCKFILE_SCHEMA',
        )
    if build_tag is not None and not _WHEEL_BUILD_RE.fullmatch(build_tag):
        raise DependencyPolicyError('Build tag PEP 427 inválida no nome do wheel.', reason_code='INVALID_LOCKFILE_SCHEMA')
    for tag_group in (py_tag, abi_tag, plat_tag):
        subtags = tag_group.split('.')
        if not subtags or any(not _PEP425_TAG_RE.fullmatch(sub) for sub in subtags):
            raise DependencyPolicyError('Tag PEP 425 inválida no nome do wheel.', reason_code='INVALID_LOCKFILE_SCHEMA')
    return py_tag, abi_tag, plat_tag


def _validate_sdist_filename(filename: str, *, expected_name: str, expected_version: str) -> None:
    if filename.endswith('.tar.gz'):
        stem = filename[:-7]
    elif filename.endswith('.zip'):
        stem = filename[:-4]
    else:
        raise DependencyPolicyError('Arquivo sdist deve terminar com .tar.gz ou .zip.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if '-' not in stem:
        raise DependencyPolicyError('Nome de arquivo sdist deve seguir o formato <dist>-<ver>.', reason_code='INVALID_LOCKFILE_SCHEMA')
    dist, ver = stem.rsplit('-', 1)
    if not dist or ver != expected_version:
        raise DependencyPolicyError('Nome do arquivo sdist diverge da versão declarada.', reason_code='INVALID_LOCKFILE_SCHEMA')
    try:
        norm_dist = normalize_package_name(dist)
    except DependencyPolicyError as exc:
        raise DependencyPolicyError('Distribuição inválida no nome do arquivo sdist.', reason_code='INVALID_LOCKFILE_SCHEMA') from exc
    if norm_dist != expected_name:
        raise DependencyPolicyError('Nome do arquivo sdist diverge do pacote declarado.', reason_code='INVALID_LOCKFILE_SCHEMA')


def validate_lockfile(raw_lockfile: object, *, profile: StackDependencyProfile) -> ValidatedLockfile:
    """Valida e normaliza lockfile canônico de forma estrita e determinística (B2.4(a)(c)(d))."""
    prof = _require_profile(profile)
    source_mapping = raw_lockfile
    is_validated_lockfile = isinstance(raw_lockfile, ValidatedLockfile)
    if is_validated_lockfile:
        # Revalida o mesmo payload sem serializar itens antes de verificar sua forma e quantidade.
        source_mapping = raw_lockfile._payload_with_packages(raw_lockfile.packages)

    if not isinstance(source_mapping, Mapping) or any(type(k) is not str for k in source_mapping.keys()):
        raise DependencyPolicyError('Lockfile deve ser um objeto com chaves textuais.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if set(source_mapping.keys()) != _LOCKFILE_KEYS:
        raise DependencyPolicyError('Lockfile possui chaves ausentes ou extras não permitidas.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if type(source_mapping['schema_version']) is not int or source_mapping['schema_version'] != 1:
        raise DependencyPolicyError('schema_version do lockfile deve ser inteiro estrito igual a 1.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if type(source_mapping['ecosystem']) is not str or source_mapping['ecosystem'] != prof.ecosystem:
        raise DependencyPolicyError('Ecossistema do lockfile diverge do perfil de stack.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if type(source_mapping['stack_profile']) is not str or source_mapping['stack_profile'] != prof.stack_profile:
        raise DependencyPolicyError('stack_profile do lockfile diverge do perfil de stack.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if type(source_mapping['policy_sha256']) is not str or source_mapping['policy_sha256'] != prof.policy_sha256:
        raise DependencyPolicyError('policy_sha256 do lockfile diverge da política ativa do perfil.', reason_code='INVALID_LOCKFILE_SCHEMA')

    raw_packages = source_mapping['packages']
    expected_packages_type = tuple if is_validated_lockfile else list
    if type(raw_packages) is not expected_packages_type:
        raise DependencyPolicyError('Coleção de pacotes inválida no lockfile.', reason_code='INVALID_LOCKFILE_SCHEMA')
    if len(raw_packages) > MAX_RAW_ENTRIES_ANTI_DOS:
        raise DependencyPolicyError(
            f'Lockfile excede o teto anti-DoS de {MAX_RAW_ENTRIES_ANTI_DOS} pacotes.',
            reason_code='PACKAGE_LIMIT_EXCEEDED',
        )

    seen_names: set[str] = set()
    seen_filenames: set[str] = set()
    parsed_packages: list[LockfilePackage] = []

    for raw_entry in raw_packages:
        entry = raw_entry
        if is_validated_lockfile:
            if type(raw_entry) is not LockfilePackage:
                raise DependencyPolicyError(
                    'Entrada de pacote inválida no lockfile validado.',
                    reason_code='INVALID_LOCKFILE_SCHEMA',
                )
            entry = raw_entry.to_dict()
        if not isinstance(entry, Mapping) or any(type(k) is not str for k in entry.keys()):
            raise DependencyPolicyError('Entrada de pacote inválida no lockfile.', reason_code='INVALID_LOCKFILE_SCHEMA')
        entry_keys = set(entry.keys())
        if entry_keys - _LOCKFILE_PACKAGE_KEYS:
            raise DependencyPolicyError('Entrada de pacote contém campos extras proibidos.', reason_code='INVALID_LOCKFILE_SCHEMA')
        # Verificar sha256 antes das demais chaves ausentes para nunca sombrear MISSING_OR_INVALID_HASH
        if 'sha256' not in entry:
            raise DependencyPolicyError('Hash SHA-256 obrigatório ausente no lockfile (B2.4(d)).', reason_code='MISSING_OR_INVALID_HASH')
        sha256 = _require_strict_sha256(entry['sha256'], 'SHA-256 do pacote', reason_code='MISSING_OR_INVALID_HASH')
        if _LOCKFILE_PACKAGE_KEYS - entry_keys:
            raise DependencyPolicyError('Entrada de pacote com campos obrigatórios ausentes.', reason_code='INVALID_LOCKFILE_SCHEMA')

        norm_name = normalize_package_name(entry['name'])
        if norm_name in seen_names:
            raise DependencyPolicyError(
                f'Pacote duplicado no lockfile após normalização PEP 503: {norm_name!r}.',
                reason_code='DUPLICATE_PACKAGE_NAME',
            )
        seen_names.add(norm_name)

        version = parse_strict_version(entry['version'], reason_code='INVALID_PACKAGE_VERSION').raw

        size_bytes = entry['size_bytes']
        if type(size_bytes) is not int or size_bytes < 1:
            raise DependencyPolicyError('size_bytes deve ser inteiro estrito >= 1.', reason_code='INVALID_LOCKFILE_SCHEMA')
        if size_bytes > prof.max_package_bytes:
            raise DependencyPolicyError(
                f'Pacote {norm_name} excede o limite de tamanho por pacote ({prof.max_package_bytes} bytes).',
                reason_code='PACKAGE_SIZE_LIMIT_EXCEEDED',
            )

        artifact_kind = entry['artifact_kind']
        if type(artifact_kind) is not str or artifact_kind not in VALID_ARTIFACT_KINDS:
            raise DependencyPolicyError('artifact_kind deve ser "wheel" ou "sdist".', reason_code='INVALID_LOCKFILE_SCHEMA')

        requires_script = _require_strict_bool(
            entry['requires_install_script'], 'requires_install_script', reason_code='INVALID_LOCKFILE_SCHEMA'
        )
        if artifact_kind == 'sdist' and requires_script is False:
            raise DependencyPolicyError(
                'Artefato sdist sempre requer execução de script/build e não pode declarar requires_install_script=False.',
                reason_code='LOCKFILE_CONTRACT_INCONSISTENT',
            )

        filename = _require_strict_str(entry['filename'], 'filename do pacote', reason_code='INVALID_LOCKFILE_SCHEMA')
        if (
            not filename.isascii()
            or '..' in filename
            or '/' in filename
            or '\\' in filename
            or '://' in filename
            or not _FILENAME_RE.fullmatch(filename)
        ):
            raise DependencyPolicyError('Nome de arquivo inválido ou inseguro no lockfile.', reason_code='INVALID_LOCKFILE_SCHEMA')
        if filename in seen_filenames:
            raise DependencyPolicyError(f'Nome de arquivo duplicado no lockfile: {filename!r}.', reason_code='DUPLICATE_PACKAGE_FILENAME')
        seen_filenames.add(filename)

        if artifact_kind == 'wheel':
            _parse_wheel_tags(filename, expected_name=norm_name, expected_version=version)
        else:
            _validate_sdist_filename(filename, expected_name=norm_name, expected_version=version)

        parsed_packages.append(
            LockfilePackage(
                name=norm_name,
                version=version,
                filename=filename,
                artifact_kind=artifact_kind,
                registry=entry['registry'],
                sha256=sha256,
                size_bytes=size_bytes,
                requires_install_script=requires_script,
            )
        )

    preinstalled_triples = {ref.triple for ref in prof.preinstalled_packages}
    allowed_reg_set = set(prof.allowed_registries)
    external_count = 0
    for pkg in parsed_packages:
        is_preinstalled = (pkg.name, pkg.version, pkg.sha256) in preinstalled_triples
        if not is_preinstalled and not prof.allow_external_packages:
            raise DependencyPolicyError(
                f'O perfil {prof.stack_profile} não permite pacotes externos ({pkg.name}).',
                reason_code='EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE',
                safe_next_action=(
                    'Use apenas a biblioteca padrão ou troque para um perfil de stack que permita '
                    'pacotes externos compatíveis.'
                ),
            )
        registry = _require_strict_str(pkg.registry, 'registry do pacote', reason_code='REGISTRY_NOT_ALLOWED')
        if not is_preinstalled:
            if registry not in allowed_reg_set:
                raise DependencyPolicyError(
                    f'Registry fora da allowlist do perfil ({registry!r}) para {pkg.name}.',
                    reason_code='REGISTRY_NOT_ALLOWED',
                )
            external_count += 1
            if external_count > prof.max_packages:
                raise DependencyPolicyError(
                    f'Quantidade de pacotes externos excede o limite do perfil ({prof.max_packages}).',
                    reason_code='PACKAGE_LIMIT_EXCEEDED',
                )
        elif registry != STACK_PROFILE_REGISTRY_SENTINEL and registry not in allowed_reg_set:
            raise DependencyPolicyError(
                f'Registry inválido ({registry!r}) para pacote pré-instalado {pkg.name}.',
                reason_code='REGISTRY_NOT_ALLOWED',
            )

    total_bytes = sum(pkg.size_bytes for pkg in parsed_packages)
    if total_bytes > prof.max_total_bytes:
        raise DependencyPolicyError(
            f'Tamanho total dos pacotes excede o limite do perfil ({prof.max_total_bytes} bytes).',
            reason_code='PACKAGE_SIZE_LIMIT_EXCEEDED',
        )

    ordered = tuple(sorted(parsed_packages, key=lambda pkg: (pkg.name, pkg.version, pkg.filename)))
    payload = {
        'schema_version': 1,
        'ecosystem': prof.ecosystem,
        'stack_profile': prof.stack_profile,
        'policy_sha256': prof.policy_sha256,
        'packages': [pkg.to_dict() for pkg in ordered],
    }
    return ValidatedLockfile(
        schema_version=1,
        ecosystem=prof.ecosystem,
        stack_profile=prof.stack_profile,
        policy_sha256=prof.policy_sha256,
        packages=ordered,
        lockfile_sha256=_sha256_canonical(payload),
    )


@dataclass(frozen=True)
class DependencyPolicyDecision:
    decision: str
    reason_code: str
    category: str | None
    stack_profile: str
    policy_sha256: str
    lockfile_sha256: str
    requested_mode: str
    effective_mode: str
    mode_elevated: bool
    elevation_reason_code: str | None
    requires_user_confirmation: bool
    requires_user_package_prompt: bool
    user_mode: str
    expose_package_list: bool
    new_packages: tuple[str, ...]
    violations: tuple[MappingProxyType, ...]
    applied_script_exceptions: tuple[MappingProxyType, ...]
    packages_evidence: tuple[MappingProxyType, ...]
    explanation: MappingProxyType | None

    def __post_init__(self) -> None:
        object.__setattr__(self, 'new_packages', tuple(self.new_packages))
        object.__setattr__(self, 'violations', tuple(MappingProxyType(dict(v)) for v in self.violations))
        object.__setattr__(
            self,
            'applied_script_exceptions',
            tuple(MappingProxyType(dict(item)) for item in self.applied_script_exceptions),
        )
        object.__setattr__(
            self,
            'packages_evidence',
            tuple(MappingProxyType(dict(item)) for item in self.packages_evidence),
        )
        object.__setattr__(
            self,
            'explanation',
            MappingProxyType(dict(self.explanation)) if self.explanation is not None else None,
        )

    def to_dict(self) -> dict:
        return {
            'decision': self.decision,
            'reason_code': self.reason_code,
            'category': self.category,
            'stack_profile': self.stack_profile,
            'policy_sha256': self.policy_sha256,
            'lockfile_sha256': self.lockfile_sha256,
            'requested_mode': self.requested_mode,
            'effective_mode': self.effective_mode,
            'mode_elevated': self.mode_elevated,
            'elevation_reason_code': self.elevation_reason_code,
            'requires_user_confirmation': self.requires_user_confirmation,
            'requires_user_package_prompt': self.requires_user_package_prompt,
            'user_mode': self.user_mode,
            'expose_package_list': self.expose_package_list,
            'new_packages': list(self.new_packages),
            'violations': [dict(v) for v in self.violations],
            'applied_script_exceptions': [dict(item) for item in self.applied_script_exceptions],
            'packages_evidence': [dict(item) for item in self.packages_evidence],
            'explanation': dict(self.explanation) if self.explanation is not None else None,
        }


def _build_denial_explanation(
    *,
    primary_reason_code: str,
    user_mode: str,
    violations: Sequence[Mapping[str, str]],
) -> MappingProxyType:
    affected = sorted({item['name'] for item in violations if item['reason_code'] == primary_reason_code})
    if not affected:  # pragma: no cover - defensive fallback
        affected = sorted({item['name'] for item in violations})
    affected_label = ', '.join(affected[:5]) + ('...' if len(affected) > 5 else '')

    if primary_reason_code == 'UNSUPPORTED_ARTIFACT_KIND':
        what_happened = (
            f'O pacote solicitado ({affected_label}) exige distribuição fonte/artefato fora do formato '
            'suportado por este perfil de stack.'
        )
        why_it_matters = (
            'Artefatos fonte exigem etapas de compilação ou scripts que comprometem a previsibilidade e '
            'a segurança do aplicativo entregue fora do Harness.'
        )
        safe_next_action = (
            'Substitua por biblioteca padrão ou por um pacote disponível em wheel pure-Python compatível '
            'com o perfil atual, ou ajuste o escopo da funcionalidade.'
        )
    elif primary_reason_code == 'UNSUPPORTED_NATIVE_PACKAGE':
        what_happened = (
            f'O pacote solicitado ({affected_label}) depende de binário nativo ou plataforma incompatível '
            'com o perfil pure-Python atual.'
        )
        why_it_matters = (
            'Binários nativos não pré-preparados no perfil de stack quebram a portabilidade e ampliam a '
            'superfície de risco do artefato gerado.'
        )
        safe_next_action = (
            'Use a biblioteca padrão ou escolha um pacote pure-Python compatível com Python 3 '
            '(wheel *-py3-none-any.whl), ou ajuste o escopo.'
        )
    else:  # INSTALL_SCRIPT_DENIED
        what_happened = (
            f'O pacote solicitado ({affected_label}) requer script de instalação, o que é negado por padrão '
            'pela política de segurança (B2.5).'
        )
        why_it_matters = (
            'Scripts de instalação podem executar código arbitrário no artefato resultante, inclusive '
            'quando exportado e executado fora das proteções do Harness.'
        )
        if user_mode == 'beginner':
            safe_next_action = (
                'Prefira usar a biblioteca padrão ou um pacote equivalente sem script de instalação, '
                'ou ajuste o escopo para evitar essa dependência.'
            )
        else:
            safe_next_action = (
                'Substitua por biblioteca padrão ou wheel pure-Python sem script de instalação, ou '
                'registre uma exceção externa auditada (B2.5(d)) vinculada exatamente à tripla '
                '(pacote, versão, SHA-256).'
            )

    if user_mode == 'beginner' and primary_reason_code != 'INSTALL_SCRIPT_DENIED':
        safe_next_action = (
            'Use um recurso que já vem com o Python ou adapte a funcionalidade para dispensar esse pacote.'
        )

    return _build_immutable_explanation(
        category='POLICY_VIOLATION',
        reason_code=primary_reason_code,
        what_happened=what_happened,
        why_it_matters=why_it_matters,
        what_was_verified=(
            f'Avaliação determinística da política de dependências identificou {len(violations)} '
            f'violação(ões) (código primário {primary_reason_code}).'
        ),
        safe_next_action=safe_next_action,
        severity='error',
    )


def evaluate_dependency_decision(
    *,
    profile: StackDependencyProfile,
    requested_mode: str,
    user_mode: str,
    candidate_lockfile: object,
    approved_baseline_lockfile: object | None = None,
    advanced_script_exceptions: Sequence[ScriptExceptionApproval] = (),
) -> DependencyPolicyDecision:
    """Avalia lockfile frente à política de stack, scripts B2.5 e elevação FAST→STANDARD (B2.4(g)(h))."""
    prof = _require_profile(profile)
    if type(requested_mode) is not str or requested_mode not in VALID_MODES:
        raise DependencyPolicyError('requested_mode inválido; use FAST, STANDARD ou DEEP.', reason_code='INVALID_RISK_MODE')
    if type(user_mode) is not str or user_mode not in VALID_USER_MODES:
        raise DependencyPolicyError('user_mode inválido; use "beginner" ou "advanced".', reason_code='INVALID_USER_MODE')

    candidate = validate_lockfile(candidate_lockfile, profile=prof)
    baseline = (
        validate_lockfile(approved_baseline_lockfile, profile=prof)
        if approved_baseline_lockfile is not None
        else None
    )

    if (
        not isinstance(advanced_script_exceptions, Sequence)
        or isinstance(advanced_script_exceptions, (str, bytes, bytearray, memoryview, Mapping))
    ):
        raise DependencyPolicyError(
            'advanced_script_exceptions deve ser uma sequência de ScriptExceptionApproval.',
            reason_code='INVALID_SCRIPT_EXCEPTION',
        )
    if len(advanced_script_exceptions) > MAX_ADVANCED_SCRIPT_EXCEPTIONS:
        raise DependencyPolicyError(
            f'advanced_script_exceptions excede o limite de {MAX_ADVANCED_SCRIPT_EXCEPTIONS} itens.',
            reason_code='INVALID_SCRIPT_EXCEPTION',
        )
    if user_mode == 'beginner' and len(advanced_script_exceptions) > 0:
        raise DependencyPolicyError(
            'Exceções locais de script de instalação são proibidas no modo iniciante (B2.5(d)(e)).',
            reason_code='BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN',
        )

    profile_exceptions = {item.triple: item for item in prof.script_exceptions}
    advanced_exceptions: dict[tuple[str, str, str], ScriptExceptionApproval] = {}
    for exc_item in advanced_script_exceptions:
        if not isinstance(exc_item, ScriptExceptionApproval):
            raise DependencyPolicyError(
                'Item inválido em advanced_script_exceptions.',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        if exc_item.source != 'advanced_user_decision' or exc_item.actor_route != 'OPERATOR_LOCAL':
            raise DependencyPolicyError(
                'Exceção em advanced_script_exceptions exige source="advanced_user_decision" e actor_route="OPERATOR_LOCAL".',
                reason_code='INVALID_SCRIPT_EXCEPTION',
            )
        if exc_item.triple in advanced_exceptions or exc_item.triple in profile_exceptions:
            raise DependencyPolicyError(
                f'Exceção de script duplicada ou sobreposta para {exc_item.name}=={exc_item.version}.',
                reason_code='DUPLICATE_SCRIPT_EXCEPTION',
            )
        advanced_exceptions[exc_item.triple] = exc_item

    preinstalled_triples = {ref.triple for ref in prof.preinstalled_packages}
    baseline_triples = (
        {(pkg.name, pkg.version, pkg.sha256) for pkg in baseline.packages}
        if baseline is not None
        else set()
    )

    new_packages_list: list[str] = []
    violations_list: list[MappingProxyType] = []
    applied_exceptions_list: list[MappingProxyType] = []
    packages_evidence_list: list[MappingProxyType] = []

    for pkg in candidate.packages:
        triple = (pkg.name, pkg.version, pkg.sha256)
        is_preinstalled = triple in preinstalled_triples
        if is_preinstalled:
            source_classification = 'preinstalled'
        elif triple in baseline_triples:
            source_classification = 'baseline_approved'
        else:
            source_classification = 'new_package'
            new_packages_list.append(pkg.name)

        step1_or_2_failed = False

        # Passo 1: artifact_kind permitido pelo perfil
        if not is_preinstalled and pkg.artifact_kind not in prof.allowed_artifact_kinds:
            step1_or_2_failed = True
            violations_list.append(MappingProxyType({
                'name': pkg.name,
                'version': pkg.version,
                'sha256': pkg.sha256,
                'reason_code': 'UNSUPPORTED_ARTIFACT_KIND',
                'detail': (
                    f'Artefato {pkg.artifact_kind!r} não é suportado pelo perfil {prof.stack_profile}.'
                ),
            }))

        # Passo 2: plataforma/ABI do wheel compatível com o perfil (em T1: pure-Python py3-none-any)
        if not is_preinstalled and pkg.artifact_kind == 'wheel':
            py_tag, abi_tag, plat_tag = _parse_wheel_tags(
                pkg.filename, expected_name=pkg.name, expected_version=pkg.version
            )
            is_pure_py3 = (
                'py3' in py_tag.split('.')
                and abi_tag.split('.') == ['none']
                and plat_tag.split('.') == ['any']
            )
            if not is_pure_py3:
                step1_or_2_failed = True
                violations_list.append(MappingProxyType({
                    'name': pkg.name,
                    'version': pkg.version,
                    'sha256': pkg.sha256,
                    'reason_code': 'UNSUPPORTED_NATIVE_PACKAGE',
                    'detail': (
                        f'Wheel {pkg.filename!r} não satisfaz o contrato pure-Python 3 (py3-none-any).'
                    ),
                }))

        # Passo 3: política B2.5 de scripts de instalação (exceção nunca aplicada se passo 1 ou 2 falhou)
        script_exception_source: str | None = None
        if pkg.requires_install_script:
            matched_exc: ScriptExceptionApproval | None = profile_exceptions.get(triple)
            if matched_exc is None and user_mode == 'advanced':
                matched_exc = advanced_exceptions.get(triple)

            if not step1_or_2_failed and matched_exc is not None:
                script_exception_source = matched_exc.source
                applied_exceptions_list.append(MappingProxyType(matched_exc.to_dict()))
            elif matched_exc is None:
                violations_list.append(MappingProxyType({
                    'name': pkg.name,
                    'version': pkg.version,
                    'sha256': pkg.sha256,
                    'reason_code': 'INSTALL_SCRIPT_DENIED',
                    'detail': (
                        f'Pacote {pkg.name}=={pkg.version} requer script de instalação sem exceção '
                        'válida por tripla exata (pacote, versão, SHA-256).'
                    ),
                }))

        packages_evidence_list.append(MappingProxyType({
            'name': pkg.name,
            'version': pkg.version,
            'filename': pkg.filename,
            'artifact_kind': pkg.artifact_kind,
            'registry': pkg.registry,
            'sha256': pkg.sha256,
            'size_bytes': pkg.size_bytes,
            'requires_install_script': pkg.requires_install_script,
            'source_classification': source_classification,
            'script_exception_source': script_exception_source,
        }))

    new_packages = tuple(sorted(new_packages_list))
    if requested_mode == 'FAST' and new_packages:
        effective_mode = 'STANDARD'
        mode_elevated = True
        elevation_reason_code: str | None = 'NEW_PACKAGE_ELEVATES_FAST_TO_STANDARD'
    else:
        effective_mode = requested_mode
        mode_elevated = False
        elevation_reason_code = None

    if violations_list:
        primary_reason_code = min(
            (v['reason_code'] for v in violations_list),
            key=lambda code: _VIOLATION_PRECEDENCE[code],
        )
        return DependencyPolicyDecision(
            decision='DENY',
            reason_code=primary_reason_code,
            category='POLICY_VIOLATION',
            stack_profile=prof.stack_profile,
            policy_sha256=prof.policy_sha256,
            lockfile_sha256=candidate.lockfile_sha256,
            requested_mode=requested_mode,
            effective_mode=effective_mode,
            mode_elevated=mode_elevated,
            elevation_reason_code=elevation_reason_code,
            requires_user_confirmation=False,
            requires_user_package_prompt=False,
            user_mode=user_mode,
            expose_package_list=(user_mode == 'advanced'),
            new_packages=new_packages,
            violations=tuple(violations_list),
            applied_script_exceptions=tuple(applied_exceptions_list),
            packages_evidence=tuple(packages_evidence_list),
            explanation=_build_denial_explanation(
                primary_reason_code=primary_reason_code,
                user_mode=user_mode,
                violations=violations_list,
            ),
        )

    return DependencyPolicyDecision(
        decision='ALLOW',
        reason_code=(
            'DEPENDENCIES_ALLOWED_FAST_ELEVATED_TO_STANDARD'
            if mode_elevated
            else 'DEPENDENCIES_ALLOWED'
        ),
        category=None,
        stack_profile=prof.stack_profile,
        policy_sha256=prof.policy_sha256,
        lockfile_sha256=candidate.lockfile_sha256,
        requested_mode=requested_mode,
        effective_mode=effective_mode,
        mode_elevated=mode_elevated,
        elevation_reason_code=elevation_reason_code,
        requires_user_confirmation=False,
        requires_user_package_prompt=False,
        user_mode=user_mode,
        expose_package_list=(user_mode == 'advanced'),
        new_packages=new_packages,
        violations=(),
        applied_script_exceptions=tuple(applied_exceptions_list),
        packages_evidence=tuple(packages_evidence_list),
        explanation=None,
    )
