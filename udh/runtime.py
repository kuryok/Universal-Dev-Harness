"""Runtime Manager rootless (Podman) com contratos fail-closed e perfis developer/artifact."""
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import selectors
import shutil
import signal
import subprocess
import stat
import tempfile
import threading
import time
import uuid

from .domain import CoreError, require_sha256, require_text, strict_json_loads

DEFAULT_MANIFEST_PATH = Path(__file__).resolve().parent.parent / 'runtime' / 'image-manifest.json'
DEFAULT_OPENCODE_MANIFEST_PATH = Path(__file__).resolve().parent.parent / 'runtime' / 'opencode-image-manifest.json'
DEFAULT_ARTIFACT_MANIFEST_PATH = Path(__file__).resolve().parent.parent / 'runtime' / 'artifact-image-manifest.json'
DEFAULT_PROVISION_MANIFEST_PATH = Path(__file__).resolve().parent.parent / 'runtime' / 'provision-image-manifest.json'
PROVISION_REPO = 'localhost/udh-runtime-provision'
PROVISION_WORKER = '/opt/udh/provision_worker.py'
PROVISION_LABEL = 'org.udh.runtime.profile'
PROVISION_BYTES = 129 * 2**20
PROVISION_JSON_BYTES = 256 * 2**10
PROVISION_LIBRARY = ('dependency_policy.py', 'domain.py', 'explanations.py')
_PROVISION_ENV = ('PATH=/usr/bin:/bin', 'HOME=/', 'HOSTNAME=udh-provision', 'container=podman')
_PYTHON_VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?')
_PROBE_PYTHON = (
    'import json, platform, sys; print(json.dumps([platform.python_version(), '
    'sorted(sys.stdlib_module_names)]))'
)
VALID_PROFILES = ('developer', 'artifact')
DIGEST_RE = re.compile(r'^sha256:[0-9a-f]{64}$')
IMAGE_REF_RE = re.compile(r'^[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}$')
FORBIDDEN_PATH_CHARS = (':', ',', '\n', '\r', '\x00')
FORBIDDEN_HOST_PATHS = (
    Path('/'),
    Path('/proc'),
    Path('/sys'),
    Path('/etc'),
    Path('/run/podman'),
    Path('/var/run/docker.sock'),
)
ARTIFACT_FORBIDDEN_DESTS = ('/ipc', '/udh/agent-config')


class RuntimeIsolationError(CoreError):
    """Violação de contrato de isolamento, digest ou ciclo de vida do Runtime Manager."""


@dataclass(frozen=True)
class ProvisionImageManifest:
    schema_version: int
    profile: str
    image_digest: str
    image_ref: str
    python_version: str
    worker_path: str
    worker_sha256: str

    def __post_init__(self):
        if (type(self.schema_version) is not int or self.schema_version != 1
                or self.profile != 'provision' or self.worker_path != PROVISION_WORKER
                or not isinstance(self.image_digest, str) or not DIGEST_RE.fullmatch(self.image_digest)
                or self.image_ref != f'{PROVISION_REPO}@{self.image_digest}'
                or not isinstance(self.python_version, str) or not _PYTHON_VERSION.fullmatch(self.python_version)
                or not isinstance(self.worker_sha256, str) or not re.fullmatch('[0-9a-f]{64}', self.worker_sha256)):
            raise RuntimeIsolationError('PROVISION_IMAGE_MANIFEST_INVALID')


class ProvisionPeer:
    """Vínculo entre SO_PEERCRED, encarnação do processo e namespace fixado."""

    def __init__(self):
        self._identity = None

    @staticmethod
    def _birth(proc):
        return (proc / 'stat').read_bytes().rsplit(b')', 1)[1].split()[19]

    def pin(self, pid):
        proc = Path(f'/proc/{pid}')
        birth = self._birth(proc)
        fd = os.open(proc / 'ns/net', os.O_RDONLY | os.O_CLOEXEC)
        try:
            host = os.stat('/proc/self/ns/net')
            peer = os.fstat(fd)
            if ((peer.st_dev, peer.st_ino) == (host.st_dev, host.st_ino)
                    or birth != self._birth(proc) or self._identity is not None):
                raise RuntimeIsolationError('PROVISION_PEER_UNVERIFIED')
            self._identity = (pid, birth, fd)
        except BaseException:
            os.close(fd)
            raise

    def matches(self, pid):
        identity = self._identity
        if identity is None or identity[0] != pid:
            return False
        _, birth, fd = identity
        proc = Path(f'/proc/{pid}')
        try:
            peer = os.stat(proc / 'ns/net')
            pinned = os.fstat(fd)
            return ((peer.st_dev, peer.st_ino) == (pinned.st_dev, pinned.st_ino)
                    and birth == self._birth(proc) and self._identity == identity)
        except (OSError, IndexError):
            return False

    def close(self):
        identity = self._identity
        self._identity = None
        if identity is not None:
            os.close(identity[2])


@dataclass(frozen=True)
class ImageManifest:
    schema_version: int
    stack_profile: str
    image_repository: str
    image_digest: str
    image_ref: str
    pi_version: str
    pi_entrypoint: str
    node_bin: str
    bridge_path: str
    at_runner_path: str
    bridge_sha256: str
    at_runner_sha256: str

    def __post_init__(self):
        if self.schema_version != 1:
            raise RuntimeIsolationError('Versão de manifesto de imagem OCI não suportada.')
        require_text(self.stack_profile, 'Perfil de stack')
        require_text(self.image_repository, 'Repositório da imagem OCI')
        if not isinstance(self.image_digest, str) or not DIGEST_RE.fullmatch(self.image_digest):
            raise RuntimeIsolationError('Digest da imagem OCI inválido; esperado sha256:<64-hex>.')
        expected_ref = f'{self.image_repository}@{self.image_digest}'
        if self.image_ref != expected_ref or not IMAGE_REF_RE.fullmatch(self.image_ref):
            raise RuntimeIsolationError('Referência da imagem OCI não corresponde ao digest fixado.')
        require_text(self.pi_version, 'Versão do Pi')
        require_text(self.pi_entrypoint, 'Entrypoint do Pi')
        require_text(self.node_bin, 'Binário Node na imagem')
        require_text(self.bridge_path, 'Caminho da ponte na imagem')
        require_text(self.at_runner_path, 'Caminho do runner F-04 na imagem')
        require_sha256(self.bridge_sha256, 'Hash SHA-256 da ponte')
        require_sha256(self.at_runner_sha256, 'Hash SHA-256 do runner F-04')


@dataclass(frozen=True)
class OpenCodeImageManifest:
    schema_version: int
    adapter_name: str
    stack_profile: str
    image_repository: str
    image_digest: str
    image_ref: str
    opencode_version: str
    opencode_bin: str
    node_bin: str
    bridge_path: str
    bridge_sha256: str

    def __post_init__(self):
        if self.schema_version != 1:
            raise RuntimeIsolationError('Versão de manifesto de imagem OCI OpenCode não suportada.')
        if self.adapter_name != 'opencode':
            raise RuntimeIsolationError('Manifesto de imagem OCI OpenCode deve declarar adapter_name="opencode".')
        require_text(self.stack_profile, 'Perfil de stack')
        require_text(self.image_repository, 'Repositório da imagem OCI OpenCode')
        if not isinstance(self.image_digest, str) or not DIGEST_RE.fullmatch(self.image_digest):
            raise RuntimeIsolationError('Digest da imagem OCI OpenCode inválido; esperado sha256:<64-hex>.')
        expected_ref = f'{self.image_repository}@{self.image_digest}'
        if self.image_ref != expected_ref or not IMAGE_REF_RE.fullmatch(self.image_ref):
            raise RuntimeIsolationError('Referência da imagem OCI OpenCode não corresponde ao digest fixado.')
        require_text(self.opencode_version, 'Versão do OpenCode')
        require_text(self.opencode_bin, 'Binário OpenCode na imagem')
        require_text(self.node_bin, 'Binário Node na imagem')
        require_text(self.bridge_path, 'Caminho da ponte na imagem')
        require_sha256(self.bridge_sha256, 'Hash SHA-256 da ponte')


@dataclass(frozen=True)
class ArtifactImageManifest:
    schema_version: int
    profile: str
    stack_profile: str
    image_repository: str
    image_tag: str
    image_digest: str
    image_ref: str
    at_runner_path: str
    at_runner_sha256: str
    preview_bridge_path: str
    preview_bridge_sha256: str

    def __post_init__(self):
        if self.schema_version != 1:
            raise RuntimeIsolationError('Versão de manifesto de imagem OCI artifact não suportada.')
        if self.profile != 'artifact':
            raise RuntimeIsolationError('Manifesto de imagem OCI artifact deve declarar profile="artifact".')
        require_text(self.stack_profile, 'Perfil de stack da imagem artifact')
        require_text(self.image_repository, 'Repositório da imagem OCI artifact')
        require_text(self.image_tag, 'Tag da imagem OCI artifact')
        if not isinstance(self.image_digest, str) or not DIGEST_RE.fullmatch(self.image_digest):
            raise RuntimeIsolationError('Digest da imagem OCI artifact inválido; esperado sha256:<64-hex>.')
        expected_ref = f'{self.image_repository}@{self.image_digest}'
        if self.image_ref != expected_ref or not IMAGE_REF_RE.fullmatch(self.image_ref):
            raise RuntimeIsolationError('Referência da imagem OCI artifact não corresponde ao digest fixado.')
        require_text(self.at_runner_path, 'Caminho do runner F-04 na imagem artifact')
        require_sha256(self.at_runner_sha256, 'Hash SHA-256 do runner F-04 na imagem artifact')
        require_text(self.preview_bridge_path, 'Caminho da ponte de preview na imagem artifact')
        require_sha256(self.preview_bridge_sha256, 'Hash SHA-256 da ponte de preview na imagem artifact')


@dataclass(frozen=True)
class BindMount:
    source: Path
    destination: str
    readonly: bool = True


@dataclass(frozen=True)
class ResourceLimits:
    memory_mb: int
    pids_limit: int
    cpus: float
    timeout_seconds: float
    output_limit_bytes: int = 262144

    def __post_init__(self):
        if type(self.memory_mb) is not int or self.memory_mb < 16 or self.memory_mb > 4096:
            raise RuntimeIsolationError('Limite de memória inválido (esperado 16..4096 MiB).')
        if type(self.pids_limit) is not int or self.pids_limit < 8 or self.pids_limit > 1024:
            raise RuntimeIsolationError('Limite de processos inválido (esperado 8..1024).')
        if not isinstance(self.cpus, (int, float)) or isinstance(self.cpus, bool) or self.cpus <= 0 or self.cpus > 8:
            raise RuntimeIsolationError('Limite de CPU inválido (esperado 0 < cpus <= 8).')
        if (not isinstance(self.timeout_seconds, (int, float)) or isinstance(self.timeout_seconds, bool)
                or self.timeout_seconds <= 0 or self.timeout_seconds > 600):
            raise RuntimeIsolationError('Timeout inválido (esperado 0 < timeout <= 600s).')
        if type(self.output_limit_bytes) is not int or self.output_limit_bytes < 1024 or self.output_limit_bytes > 4 * 1024 * 1024:
            raise RuntimeIsolationError('Limite de saída inválido.')


DEFAULT_DEVELOPER_LIMITS = ResourceLimits(memory_mb=512, pids_limit=96, cpus=1.0, timeout_seconds=60.0)
DEFAULT_ARTIFACT_LIMITS = ResourceLimits(memory_mb=256, pids_limit=64, cpus=1.0, timeout_seconds=30.0)
DEFAULT_PREVIEW_LIMITS = ResourceLimits(memory_mb=256, pids_limit=64, cpus=1.0, timeout_seconds=300.0)
DEFAULT_PROTECTED_LIMITS = ResourceLimits(memory_mb=256, pids_limit=64, cpus=1.0, timeout_seconds=600.0)

_MOUNT_OPT_REJECTION_MARKERS = (
    'noexec',
    'nosuid',
    'nodev',
    'mount option',
    'invalid mount',
    'remount',
    'invalid argument',
    'operation not permitted',
    'einval',
    'eperm',
    'unsupported option',
)


def _is_mount_option_rejection(stderr: str) -> bool:
    low = (stderr or '').lower()
    return any(marker in low for marker in _MOUNT_OPT_REJECTION_MARKERS)


def _extract_data_mount_options(inspection: dict | None) -> tuple[tuple[str, ...], bool]:
    if not isinstance(inspection, dict):
        return (), False
    mounts = inspection.get('Mounts')
    if not isinstance(mounts, list):
        return (), False
    target_mount: dict | None = None
    for entry in mounts:
        if isinstance(entry, dict) and entry.get('Destination') == '/data':
            target_mount = entry
            break
    if target_mount is None:
        return (), False

    opts: list[str] = []
    seen: set[str] = set()

    def _add(opt: str) -> None:
        clean = opt.strip().lower()
        if clean and clean not in seen:
            seen.add(clean)
            opts.append(clean)

    raw_opts = target_mount.get('Options')
    if isinstance(raw_opts, (list, tuple)):
        for item in raw_opts:
            if isinstance(item, str):
                for part in item.split(','):
                    _add(part)
    elif isinstance(raw_opts, str):
        for part in raw_opts.split(','):
            _add(part)

    rw_flag = target_mount.get('RW')
    if rw_flag is True:
        _add('rw')
    elif rw_flag is False:
        _add('ro')

    hardened = {'noexec', 'nosuid', 'nodev'}.issubset(seen)
    return tuple(opts), hardened


@dataclass(frozen=True)
class ContainerResult:
    container_name: str
    profile: str
    image_ref: str
    returncode: int | None
    stdout: str
    stderr: str
    outcome: str | None
    elapsed_seconds: float
    inspection: dict | None
    cleanup_verified: bool


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def load_image_manifest(manifest_path: Path = DEFAULT_MANIFEST_PATH, *, verify_local_sources: bool = True) -> ImageManifest:
    path = Path(manifest_path)
    if not path.is_file():
        raise RuntimeIsolationError(f'IMAGE_DIGEST_UNAVAILABLE: manifesto de imagem ausente em {path}.')
    raw = strict_json_loads(path.read_text(encoding='utf-8'), 'Manifesto de imagem OCI')
    if not isinstance(raw, dict):
        raise RuntimeIsolationError('Manifesto de imagem OCI deve ser um objeto JSON.')
    manifest = ImageManifest(
        schema_version=raw.get('schema_version'),
        stack_profile=raw.get('stack_profile', ''),
        image_repository=raw.get('image_repository', ''),
        image_digest=raw.get('image_digest', ''),
        image_ref=raw.get('image_ref', ''),
        pi_version=raw.get('pi_version', ''),
        pi_entrypoint=raw.get('pi_entrypoint', ''),
        node_bin=raw.get('node_bin', ''),
        bridge_path=raw.get('bridge_path', ''),
        at_runner_path=raw.get('at_runner_path', ''),
        bridge_sha256=raw.get('bridge_sha256', ''),
        at_runner_sha256=raw.get('at_runner_sha256', ''),
    )
    if verify_local_sources:
        runtime_dir = path.parent
        bridge_local = runtime_dir / 'bridge.mjs'
        runner_local = runtime_dir / 'at_runner.py'
        if bridge_local.is_file() and _sha256_file(bridge_local) != manifest.bridge_sha256:
            raise RuntimeIsolationError('IMAGE_DIGEST_STALE: runtime/bridge.mjs diverge do manifesto da imagem.')
        if runner_local.is_file() and _sha256_file(runner_local) != manifest.at_runner_sha256:
            raise RuntimeIsolationError('IMAGE_DIGEST_STALE: runtime/at_runner.py diverge do manifesto da imagem.')
    return manifest


def load_opencode_manifest(
    manifest_path: Path = DEFAULT_OPENCODE_MANIFEST_PATH,
    *,
    verify_local_sources: bool = True,
) -> OpenCodeImageManifest:
    path = Path(manifest_path)
    if not path.is_file():
        raise RuntimeIsolationError(f'IMAGE_DIGEST_UNAVAILABLE: manifesto de imagem OpenCode ausente em {path}.')
    raw = strict_json_loads(path.read_text(encoding='utf-8'), 'Manifesto de imagem OCI OpenCode')
    if not isinstance(raw, dict):
        raise RuntimeIsolationError('Manifesto de imagem OCI OpenCode deve ser um objeto JSON.')
    manifest = OpenCodeImageManifest(
        schema_version=raw.get('schema_version'),
        adapter_name=raw.get('adapter_name', ''),
        stack_profile=raw.get('stack_profile', ''),
        image_repository=raw.get('image_repository', ''),
        image_digest=raw.get('image_digest', ''),
        image_ref=raw.get('image_ref', ''),
        opencode_version=raw.get('opencode_version', ''),
        opencode_bin=raw.get('opencode_bin', ''),
        node_bin=raw.get('node_bin', ''),
        bridge_path=raw.get('bridge_path', ''),
        bridge_sha256=raw.get('bridge_sha256', ''),
    )
    if verify_local_sources:
        bridge_local = path.parent / 'bridge.mjs'
        if bridge_local.is_file() and _sha256_file(bridge_local) != manifest.bridge_sha256:
            raise RuntimeIsolationError('IMAGE_DIGEST_STALE: runtime/bridge.mjs diverge do manifesto da imagem OpenCode.')
    return manifest


def load_artifact_manifest(
    manifest_path: Path = DEFAULT_ARTIFACT_MANIFEST_PATH,
    *,
    verify_local_sources: bool = True,
) -> ArtifactImageManifest:
    path = Path(manifest_path)
    if not path.is_file():
        raise RuntimeIsolationError(f'IMAGE_DIGEST_UNAVAILABLE: manifesto de imagem artifact ausente em {path}.')
    raw = strict_json_loads(path.read_text(encoding='utf-8'), 'Manifesto de imagem OCI artifact')
    if not isinstance(raw, dict):
        raise RuntimeIsolationError('Manifesto de imagem OCI artifact deve ser um objeto JSON.')
    manifest = ArtifactImageManifest(
        schema_version=raw.get('schema_version'),
        profile=raw.get('profile', ''),
        stack_profile=raw.get('stack_profile', ''),
        image_repository=raw.get('image_repository', ''),
        image_tag=raw.get('image_tag', ''),
        image_digest=raw.get('image_digest', ''),
        image_ref=raw.get('image_ref', ''),
        at_runner_path=raw.get('at_runner_path', ''),
        at_runner_sha256=raw.get('at_runner_sha256', ''),
        preview_bridge_path=raw.get('preview_bridge_path', ''),
        preview_bridge_sha256=raw.get('preview_bridge_sha256', ''),
    )
    if verify_local_sources:
        runtime_dir = path.parent
        runner_local = runtime_dir / 'at_runner.py'
        bridge_local = runtime_dir / 'preview_bridge.py'
        if runner_local.is_file() and _sha256_file(runner_local) != manifest.at_runner_sha256:
            raise RuntimeIsolationError('IMAGE_DIGEST_STALE: runtime/at_runner.py diverge do manifesto artifact.')
        if bridge_local.is_file() and _sha256_file(bridge_local) != manifest.preview_bridge_sha256:
            raise RuntimeIsolationError('IMAGE_DIGEST_STALE: runtime/preview_bridge.py diverge do manifesto artifact.')
    return manifest


def load_provision_manifest(manifest_path: Path = DEFAULT_PROVISION_MANIFEST_PATH) -> ProvisionImageManifest:
    path = Path(manifest_path)
    try:
        raw = strict_json_loads(path.read_text(encoding='utf-8'), 'Manifesto provision')
        manifest = ProvisionImageManifest(**raw)
        if _sha256_file(path.with_name('provision_worker.py')) != manifest.worker_sha256:
            raise RuntimeIsolationError('PROVISION_IMAGE_DIGEST_STALE')
    except RuntimeIsolationError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeIsolationError('PROVISION_IMAGE_MANIFEST_INVALID') from exc
    return manifest


def _provision_podman_env():
    # Endereços locais necessários ao storage rootless e ao gerenciador de cgroups.
    import pwd

    uid = os.getuid()
    if uid == 0:
        raise RuntimeIsolationError('PROVISION_ROOTLESS_REQUIRED')
    runtime_dir = Path(f'/run/user/{uid}')
    return {
        'HOME': pwd.getpwuid(uid).pw_dir,
        'PATH': '/usr/bin:/bin',
        'XDG_RUNTIME_DIR': str(runtime_dir),
        'DBUS_SESSION_BUS_ADDRESS': f'unix:path={runtime_dir / "bus"}',
        'CONTAINERS_CONF': '/dev/null',
    }


def _provision_streams(process, output, deadline):
    counts = {'stdout': 0, 'stderr': 0}
    limits = {'stdout': PROVISION_BYTES, 'stderr': PROVISION_JSON_BYTES}
    diagnostic = bytearray()
    with selectors.DefaultSelector() as selector:
        for channel in counts:
            stream = getattr(process, channel)
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, channel)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeIsolationError('PROVISION_TIMEOUT')
            for key, _ in selector.select(remaining):
                try:
                    chunk = os.read(key.fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                channel = key.data
                counts[channel] += len(chunk)
                if counts[channel] > limits[channel]:
                    raise RuntimeIsolationError('PROVISION_OUTPUT_LIMIT')
                if channel == 'stdout':
                    output.write(chunk)
                else:
                    diagnostic.extend(chunk)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeIsolationError('PROVISION_TIMEOUT')
    return process.wait(timeout=remaining), bytes(diagnostic)


def _check_provision_inspect(entry, image_ref, args, mounts, uid, gid):
    config = entry['Config']
    host = entry['HostConfig']
    binds = entry['Mounts'] or []
    declared = {mount['Destination']: mount['Source'] for mount in binds
                if mount['Type'] == 'bind' and mount['RW'] is False
                and mount['Propagation'] == 'private'
                and set(mount['Options']) == {'bind', 'nosuid', 'nodev'}}
    tmpfs = host.get('Tmpfs') or {}
    expected_tmpfs = {'/provision-out': {
        f'size={PROVISION_BYTES}', 'mode=1777', 'nosuid', 'nodev', 'noexec', 'rw', 'rprivate',
    }} if mounts else {}
    if (entry['ImageDigest'] != image_ref.split('@')[1]
            or entry['Path'] != '/usr/bin/python3' or entry['Args'] != args
            or config['User'] != f'{uid}:{gid}' or config['Tty'] or not config['OpenStdin']
            or sorted(config['Env']) != sorted(_PROVISION_ENV) or config.get('Volumes')
            or (image_ref.startswith(PROVISION_REPO + '@')
                and (config.get('Labels') or {}).get(PROVISION_LABEL) != 'provision')
            or host['NetworkMode'] != 'none' or not host['ReadonlyRootfs'] or host['Privileged']
            or host.get('Devices') or host.get('PortBindings') or host['PublishAllPorts']
            or host.get('GroupAdd') or host['PidMode'] != 'private' or host['IpcMode'] != 'none'
            or host['CgroupMode'] != 'private' or host['LogConfig']['Type'] != 'none'
            or 'no-new-privileges' not in host['SecurityOpt']
            or host['Annotations'].get('io.podman.annotations.userns') != 'keep-id'
            or host['Memory'] != 256 * 2**20 or host['MemorySwap'] != 256 * 2**20
            or host['PidsLimit'] != 32 or host['NanoCpus'] != 10**9
            or len(binds) != len(mounts) or declared != mounts
            or {path: set(options.split(',')) for path, options in tmpfs.items()} != expected_tmpfs):
        raise RuntimeIsolationError('PROVISION_INSPECT_MISMATCH')


def _check_provision_process(pid, container, mounts, uid, gid):
    proc = Path(f'/proc/{pid}')
    environ = (proc / 'environ').read_bytes().rstrip(b'\0').split(b'\0')
    status = dict(line.split(':', 1) for line in (proc / 'status').read_text().splitlines())
    if (sorted(environ) != sorted(item.encode() for item in _PROVISION_ENV)
            or status['Uid'].split() != [str(uid)] * 4 or status['Gid'].split() != [str(gid)] * 4
            or status['NoNewPrivs'].strip() != '1' or status['NSpid'].split() != [str(pid), '1']
            or any(int(status[key], 16) for key in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'))):
        raise RuntimeIsolationError('PROVISION_PROCESS_MISMATCH')

    cgroup = (proc / 'cgroup').read_text().strip()
    if not cgroup.startswith('0::/') or len(cgroup.splitlines()) != 1:
        raise RuntimeIsolationError('PROVISION_CGROUP_UNVERIFIED')
    cgroup_path = Path('/sys/fs/cgroup') / cgroup.removeprefix('0::/')
    for filename, expected in (
        ('memory.max', str(256 * 2**20)), ('memory.swap.max', '0'),
        ('cpu.max', '100000 100000'), ('pids.max', '32'),
    ):
        if (cgroup_path / filename).read_text().strip() != expected:
            raise RuntimeIsolationError('PROVISION_CGROUP_UNVERIFIED')

    # Só pseudo-filesystems padrão e o arquivo vazio gerado pelo Podman.
    standard = {
        '/proc': ('proc', '/', 'rw'),
        '/dev': ('tmpfs', '/', 'ro'),
        '/sys': ('sysfs', '/', 'ro'),
        '/dev/pts': ('devpts', '/', 'rw'),
        '/dev/mqueue': ('mqueue', '/', 'rw'),
        '/sys/fs/cgroup': ('cgroup2', cgroup.removeprefix('0::'), 'ro'),
    }
    standard.update((f'/dev/{name}', ('devtmpfs', f'/{name}', 'rw'))
                    for name in ('null', 'zero', 'full', 'tty', 'random', 'urandom'))
    standard.update((f'/proc/{name}', ('proc', f'/{name}', 'ro'))
                    for name in ('bus', 'fs', 'irq', 'sys', 'sysrq-trigger'))
    null_masks = {'/proc/kcore', '/proc/keys', '/proc/timer_list', '/proc/latency_stats',
                  '/proc/sched_debug', '/proc/interrupts'}
    empty_masks = {'/proc/acpi', '/proc/asound', '/proc/scsi', '/sys/firmware',
                   '/sys/devices/virtual/powercap'}
    observed = set()
    for line in (proc / 'mountinfo').read_text().splitlines():
        before, after = line.split(' - ', 1)
        _, _, _, root, dest, options, *_ = before.split()
        fstype, _, fs_options = after.split()
        flags = set(options.split(','))
        if dest in observed:
            raise RuntimeIsolationError('PROVISION_MOUNT_UNVERIFIED')
        observed.add(dest)
        if dest in mounts:
            valid = {'ro', 'nosuid', 'nodev'} <= flags and os.path.samestat(
                os.stat(mounts[dest]), (proc / 'root' / dest[1:]).stat(),
            )
        elif dest == '/provision-out' and mounts:
            valid = (fstype == 'tmpfs' and root == '/' and {'rw', 'nosuid', 'nodev', 'noexec'} <= flags
                     and 'size=132096k' in fs_options.split(',')
                     and stat.S_IMODE((proc / 'root/provision-out').stat().st_mode) == 0o1777)
        elif dest == '/':
            valid = 'ro' in flags
        elif dest == '/run/.containerenv':
            valid = ('ro' in flags and root.endswith(f'/{container}/userdata/.containerenv')
                     and (proc / 'root/run/.containerenv').stat().st_size == 0)
        elif dest in ('/etc/passwd', '/etc/group'):
            filename = dest.rsplit('/', 1)[1]
            identity = proc / 'root' / dest[1:]
            valid = ('ro' in flags and root.endswith(f'/{container}/userdata/{filename}')
                     and identity.stat().st_size <= 32768
                     and all(line.split(':')[1] in ('', 'x', '*', '!', '!!')
                             for line in identity.read_text().splitlines() if line))
        elif dest in null_masks:
            valid = fstype == 'devtmpfs' and root == '/null' and 'ro' in flags
        elif dest in empty_masks:
            valid = fstype == 'tmpfs' and root == '/' and 'ro' in flags and 'size=0k' in fs_options.split(',')
        else:
            expected = standard.get(dest)
            valid = expected is not None and (fstype, root) == expected[:2] and expected[2] in flags
        if not valid:
            raise RuntimeIsolationError('PROVISION_MOUNT_UNVERIFIED')
    required = {'/', '/proc', '/dev', '/sys/fs/cgroup', *mounts}
    if mounts:
        required.add('/provision-out')
    if not required <= observed:
        raise RuntimeIsolationError('PROVISION_MOUNT_UNVERIFIED')


def _check_clean_path_string(value: str, label: str) -> None:
    require_text(value, label)
    if any(ch in value for ch in FORBIDDEN_PATH_CHARS):
        raise RuntimeIsolationError(f'{label} contém caractere proibido para montagem segura.')


def _validate_destination(dest: str) -> str:
    _check_clean_path_string(dest, 'Destino do mount')
    if not dest.startswith('/'):
        raise RuntimeIsolationError('Destino do mount deve ser caminho absoluto.')
    parts = Path(dest).parts
    if '..' in parts:
        raise RuntimeIsolationError('Destino do mount não pode conter traversal (..).')
    normalized = posixpath.normpath(dest)
    if normalized.startswith('//'):
        normalized = '/' + normalized.lstrip('/')
    return normalized


def _validate_mounts(
    mounts: Sequence[BindMount],
    *,
    profile: str,
    forbidden_rw_roots: Sequence[Path] = (),
) -> list[tuple[Path, str, bool]]:
    home_raw = os.environ.get('HOME')
    home_path = Path(home_raw).resolve() if home_raw and Path(home_raw).exists() else None
    resolved_forbidden_rw = [Path(p).resolve() for p in forbidden_rw_roots]
    validated: list[tuple[Path, str, bool]] = []
    seen_dests: set[str] = set()

    for mount in mounts:
        dest = _validate_destination(mount.destination)
        if dest in seen_dests:
            raise RuntimeIsolationError(f'Destino de mount duplicado: {dest}.')
        seen_dests.add(dest)

        if profile == 'artifact':
            for forbidden_dest in ARTIFACT_FORBIDDEN_DESTS:
                if dest == forbidden_dest or dest.startswith(forbidden_dest + '/'):
                    raise RuntimeIsolationError(f'Perfil artifact proíbe montagem em {dest}.')

        src_raw = str(mount.source)
        _check_clean_path_string(src_raw, 'Origem do mount')
        try:
            src = Path(mount.source).resolve(strict=True)
        except OSError as error:
            raise RuntimeIsolationError(f'Origem de mount inacessível: {mount.source}.') from error
        _check_clean_path_string(str(src), 'Origem resolvida do mount')

        for forbidden in FORBIDDEN_HOST_PATHS:
            if src == forbidden or (forbidden != Path('/') and (src.is_relative_to(forbidden) or forbidden.is_relative_to(src))):
                raise RuntimeIsolationError(f'Origem de mount proibida: {src}.')
        if home_path is not None and home_path.is_relative_to(src):
            raise RuntimeIsolationError('Montagem que engloba $HOME do host é proibida.')
        if not mount.readonly:
            for protected_root in resolved_forbidden_rw:
                if src == protected_root or src.is_relative_to(protected_root) or protected_root.is_relative_to(src):
                    raise RuntimeIsolationError('Montagem gravável sobrepondo domínio confiável é proibida.')
        validated.append((src, dest, bool(mount.readonly)))

    # Verifica sobreposição indevida entre mounts rw distintos (permitindo apenas
    # arquivos individuais :ro montados sob /udh/agent-config :rw para proteção E4).
    for i, (src_a, dest_a, ro_a) in enumerate(validated):
        for src_b, dest_b, ro_b in validated[i + 1:]:
            if not ro_a and not ro_b:
                if src_a == src_b or src_a.is_relative_to(src_b) or src_b.is_relative_to(src_a):
                    raise RuntimeIsolationError('Sobreposição entre montagens graváveis não é permitida.')
            if (dest_a.startswith('/udh/agent-config/') and ro_a and dest_b == '/udh/agent-config') or (
                dest_b.startswith('/udh/agent-config/') and ro_b and dest_a == '/udh/agent-config'
            ):
                continue
            if dest_a != dest_b and (
                dest_a.startswith(dest_b.rstrip('/') + '/') or dest_b.startswith(dest_a.rstrip('/') + '/')
            ):
                raise RuntimeIsolationError(f'Sobreposição de destinos de mount não autorizada: {dest_a} e {dest_b}.')

    return validated


def _stop_process_group(process: subprocess.Popen) -> None:
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def _collect_streams(
    process: subprocess.Popen,
    *,
    deadline: float,
    output_limit_bytes: int,
) -> tuple[int | None, str, str, str | None]:
    buffers = {'stdout': bytearray(), 'stderr': bytearray()}
    outcome: str | None = None
    with selectors.DefaultSelector() as selector:
        for name in ('stdout', 'stderr'):
            stream = getattr(process, name)
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                outcome = 'TIMEOUT'
                break
            for key, _ in selector.select(min(remaining, 0.05)):
                try:
                    chunk = os.read(key.fileobj.fileno(), 8192)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                buf = buffers[key.data]
                available = output_limit_bytes - len(buf)
                if available > 0:
                    buf.extend(chunk[:available])
                if len(chunk) > available:
                    outcome = 'OUTPUT_LIMIT'
                    break
            if outcome:
                break
        if outcome:
            _stop_process_group(process)
        else:
            try:
                process.wait(timeout=max(0.05, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                outcome = 'TIMEOUT'
                _stop_process_group(process)
    for name in ('stdout', 'stderr'):
        try:
            getattr(process, name).close()
        except OSError:
            pass
    return (
        process.returncode if outcome is None else None,
        buffers['stdout'].decode('utf-8', errors='replace'),
        buffers['stderr'].decode('utf-8', errors='replace'),
        outcome,
    )


class ArtifactPreviewProcess:
    """Ciclo de vida gerenciado para contêiner isolado do perfil artifact em modo preview/smoke."""

    def __init__(
        self,
        *,
        container_name: str,
        image_ref: str,
        socket_path: Path,
        ipc_dir: Path,
        data_dir: Path,
        podman_bin: str,
        max_lifetime_seconds: float,
        preview_mode: str = 'demo',
        data_mount_options: tuple[str, ...] = ('rw',),
        data_mount_hardened: bool = False,
    ):
        self.container_name = container_name
        self.image_ref = image_ref
        self.socket_path = Path(socket_path)
        self.ipc_dir = Path(ipc_dir)
        self.data_dir = Path(data_dir)
        self.podman_bin = podman_bin
        self.max_lifetime_seconds = max_lifetime_seconds
        self.preview_mode = preview_mode
        self.data_mount_options = tuple(data_mount_options)
        self.data_mount_hardened = bool(data_mount_hardened)
        self.started_monotonic = time.monotonic()
        self._lock = threading.Lock()
        self._stopped = False
        self.cleanup_verified = False

    def is_running(self) -> bool:
        with self._lock:
            if self._stopped:
                return False
        insp = subprocess.run(
            [self.podman_bin, 'inspect', '--format', '{{.State.Running}}', self.container_name],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return insp.returncode == 0 and insp.stdout.strip() == 'true'

    def inspect(self) -> dict | None:
        insp = subprocess.run(
            [self.podman_bin, 'inspect', self.container_name],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if insp.returncode != 0:
            return None
        try:
            parsed = json.loads(insp.stdout)
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                return parsed[0]
        except ValueError:
            return None
        return None

    def stop(self) -> bool:
        with self._lock:
            if self._stopped:
                return self.cleanup_verified
            self._stopped = True
        subprocess.run(
            [self.podman_bin, 'stop', '--time=2', self.container_name],
            capture_output=True, text=True, timeout=10, check=False,
        )
        subprocess.run(
            [self.podman_bin, 'rm', '--force', '--time=0', self.container_name],
            capture_output=True, text=True, timeout=10, check=False,
        )
        exists = subprocess.run(
            [self.podman_bin, 'container', 'exists', self.container_name],
            capture_output=True, text=True, timeout=5, check=False,
        )
        self.cleanup_verified = exists.returncode == 1
        return self.cleanup_verified

    def __enter__(self) -> 'ArtifactPreviewProcess':
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.stop()


class RuntimeManager:
    """Gerencia contêineres Podman rootless sob contratos fail-closed."""

    def __init__(
        self,
        *,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
        opencode_manifest_path: Path = DEFAULT_OPENCODE_MANIFEST_PATH,
        artifact_manifest_path: Path = DEFAULT_ARTIFACT_MANIFEST_PATH,
        provision_manifest_path: Path = DEFAULT_PROVISION_MANIFEST_PATH,
        podman_bin: str = 'podman',
    ):
        self.manifest_path = Path(manifest_path)
        self.opencode_manifest_path = Path(opencode_manifest_path)
        self.artifact_manifest_path = Path(artifact_manifest_path)
        self.provision_manifest_path = Path(provision_manifest_path)
        self.podman_bin = podman_bin

    def load_manifest(self, *, verify_local_sources: bool = True) -> ImageManifest:
        return load_image_manifest(self.manifest_path, verify_local_sources=verify_local_sources)

    def load_opencode_manifest(
        self,
        *,
        manifest_path: Path | None = None,
        verify_local_sources: bool = True,
    ) -> OpenCodeImageManifest:
        target = Path(manifest_path) if manifest_path is not None else self.opencode_manifest_path
        return load_opencode_manifest(target, verify_local_sources=verify_local_sources)

    def load_artifact_manifest(
        self,
        *,
        manifest_path: Path | None = None,
        verify_local_sources: bool = True,
    ) -> ArtifactImageManifest:
        target = Path(manifest_path) if manifest_path is not None else self.artifact_manifest_path
        return load_artifact_manifest(target, verify_local_sources=verify_local_sources)

    def load_provision_manifest(self) -> ProvisionImageManifest:
        return load_provision_manifest(self.provision_manifest_path)

    def measure_consumer_python(self, image_ref: str) -> tuple[str, frozenset[str]]:
        """Mede a imagem consumidora sem acesso a mounts ou rede."""
        raw = self._provision_image_probe(image_ref, _PROBE_PYTHON)
        try:
            version, names = json.loads(raw)
            if (not _PYTHON_VERSION.fullmatch(version) or type(names) is not list or not names
                    or any(type(name) is not str or not name.isascii() or not name.isidentifier()
                           for name in names) or names != sorted(set(names))):
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise RuntimeIsolationError('PROVISION_TARGET_PYTHON_UNVERIFIED') from exc
        return version, frozenset(names)

    def verify_provision_image(self, manifest: ProvisionImageManifest) -> None:
        """Compara o worker e as cópias das fontes de T1 dentro da imagem fixada."""
        paths = [PROVISION_WORKER, *(f'/opt/udh/provision_lib/udh/{name}' for name in PROVISION_LIBRARY)]
        command = (
            'import hashlib, json, pathlib, platform; '
            f'paths = {paths!r}; '
            'print(json.dumps([platform.python_version(), *'
            '(hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest() for path in paths)]))'
        )
        expected = [
            manifest.python_version, manifest.worker_sha256,
            *(_sha256_file(Path(__file__).parent / name) for name in PROVISION_LIBRARY),
        ]
        try:
            if json.loads(self._provision_image_probe(manifest.image_ref, command)) != expected:
                raise RuntimeIsolationError('PROVISION_IMAGE_DIGEST_STALE')
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeIsolationError('PROVISION_IMAGE_UNVERIFIED') from exc

    def _provision_image_probe(self, image_ref, command):
        # A confirmação trava a sonda até o Core checar o processo e os mounts efetivos.
        args = ['-I', '-B', '-c', 'import sys; assert sys.stdin.buffer.read(2) == b"1\\n"; ' + command]
        with tempfile.TemporaryFile() as output:
            self._run_provision_process(image_ref, args, {}, b'1\n', output, timeout=20)
            output.seek(0)
            return output.read(PROVISION_JSON_BYTES)

    def run_provision(self, *, manifest, snapshot, session, peer, output):
        """Executa somente o worker fixado, e só devolve o inventário final após cleanup."""
        try:
            if manifest != self.load_provision_manifest():
                raise RuntimeIsolationError('PROVISION_IMAGE_DIGEST_STALE')
            self.verify_provision_image(manifest)
            if type(snapshot) is not bytes or not 0 < len(snapshot) <= PROVISION_JSON_BYTES:
                raise RuntimeIsolationError('PROVISION_SNAPSHOT_INVALID')
            attempt_id = session.attempt_id
            try:
                request_fields = strict_json_loads(snapshot.decode(), 'Pedido de provisionamento')
                if any(request_fields[key] != expected for key, expected in (
                    ('run_id', session.run_id), ('attempt_id', attempt_id),
                    ('manifest_sha256', session.manifest.manifest_sha256),
                    ('policy_sha256', session.policy_sha), ('route_policy_sha256', session.route_sha),
                    ('target_python_version', manifest.python_version),
                )):
                    raise ValueError
            except (ValueError, KeyError, TypeError, RecursionError):
                raise RuntimeIsolationError('PROVISION_SNAPSHOT_INVALID') from None
            token = session.token
            if type(token) is not str or not re.fullmatch('[0-9a-f]{64}', token):
                raise RuntimeIsolationError('PROVISION_GRANT_INVALID')
            ipc = session.socket_path.parent
            if (set(ipc.iterdir()) != {session.socket_path}
                    or stat.S_IMODE(ipc.lstat().st_mode) != 0o700
                    or not stat.S_ISDIR(ipc.lstat().st_mode)
                    or not stat.S_ISSOCK(session.socket_path.lstat().st_mode)
                    or stat.S_IMODE(session.socket_path.lstat().st_mode) != 0o600
                    or {ipc.lstat().st_uid, session.socket_path.lstat().st_uid} != {os.getuid()}):
                raise RuntimeIsolationError('PROVISION_IPC_INVALID')
            grant = json.dumps({
                'schema_version': 1, 'attempt_id': attempt_id, 'token': token,
            }, sort_keys=True, separators=(',', ':')).encode() + b'\n'
            with tempfile.TemporaryDirectory(prefix='udh-provision-input-') as directory:
                input_path = Path(directory).resolve()
                request = input_path / 'request.json'
                with request.open('xb') as stream:
                    stream.write(snapshot)
                    os.fchmod(stream.fileno(), 0o400)
                return self._run_provision_process(
                    manifest.image_ref, ['-I', '-B', PROVISION_WORKER],
                    {'/provision-input': str(input_path), '/provision-ipc': str(ipc.resolve(strict=True))},
                    grant, output, timeout=300, peer=peer, session=session,
                )
        except BaseException:
            session.revoke()
            raise

    def _run_provision_process(self, image_ref, args, mounts, grant, output, *, timeout,
                               peer=None, session=None):
        if not isinstance(image_ref, str) or not IMAGE_REF_RE.fullmatch(image_ref):
            raise RuntimeIsolationError('IMAGE_DIGEST_INVALID')
        uid, gid = os.getuid(), os.getgid()
        env = _provision_podman_env()
        name = f'udh-provision-{uuid.uuid4().hex}'
        deadline = time.monotonic() + timeout
        pid_binding = peer if peer is not None else ProvisionPeer()
        executable = shutil.which(self.podman_bin, path=env['PATH'])
        if executable is None:
            raise RuntimeIsolationError('PROVISION_PODMAN_UNAVAILABLE')
        with tempfile.TemporaryDirectory(prefix='udh-provision-hooks-') as hooks:
            podman = [executable, '--remote=false', f'--hooks-dir={hooks}']

            def call(*arguments, max_seconds=5, cleanup=False):
                remaining = max_seconds if cleanup else deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeIsolationError('PROVISION_TIMEOUT')
                return subprocess.run(podman + list(arguments), env=env, stdin=subprocess.DEVNULL,
                                      capture_output=True, check=False, timeout=min(remaining, max_seconds))

            def inspect(container):
                completed = call('inspect', '--type', 'container', container)
                if completed.returncode:
                    raise RuntimeIsolationError('PROVISION_INSPECT_FAILED')
                data = json.loads(completed.stdout)
                if type(data) is not list or len(data) != 1 or data[0]['Id'] != container:
                    raise RuntimeIsolationError('PROVISION_INSPECT_FAILED')
                return data[0]

            cmd = [
                'create', '--name', name, '--pull=never', '--network=none',
                '--read-only', '--read-only-tmpfs=false', '--cap-drop=ALL',
                '--security-opt=no-new-privileges', '--userns=keep-id', f'--user={uid}:{gid}',
                f'--timeout={timeout}', '--pid=private', '--uts=private', '--cgroups=enabled', '--init=false',
                '--pids-limit=32', '--memory=256m', '--memory-swap=256m', '--cpus=1',
                '--interactive', '--http-proxy=false', '--env-host=false', '--unsetenv-all',
                '--hostname=udh-provision', '--no-hostname', '--no-hosts',
                f'--passwd-entry=udh-provision:x:{uid}:{gid}:UDH:/:/sbin/nologin',
                f'--group-entry=udh-provision:x:{gid}:',
                '--log-driver=none', '--image-volume=ignore', '--systemd=false', '--ipc=none',
                '--sdnotify=ignore', '--no-healthcheck', '--workdir=/', '--entrypoint=/usr/bin/python3',
            ]
            for variable in _PROVISION_ENV:
                cmd.extend(['--env', variable])
            for destination, source in mounts.items():
                _check_clean_path_string(source, 'Origem provision')
                cmd.extend(['--mount', f'type=bind,source={source},destination={destination},'
                            'readonly=true,bind-nonrecursive'])
            if mounts:
                cmd.extend(['--mount', f'type=tmpfs,destination=/provision-out,tmpfs-size={PROVISION_BYTES},'
                            'tmpfs-mode=1777,nosuid,nodev,noexec,notmpcopyup'])
            process = None
            container = name
            grant_sent = False
            try:
                created = call(*cmd, image_ref, *args, max_seconds=20)
                identity = created.stdout.strip().decode('ascii')
                if created.returncode or not re.fullmatch('[0-9a-f]{64}', identity):
                    raise RuntimeIsolationError('PROVISION_CREATE_FAILED')
                container = identity
                entry = inspect(container)
                _check_provision_inspect(entry, image_ref, args, mounts, uid, gid)
                process = subprocess.Popen(
                    podman + ['start', '--attach', '--interactive', container], env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    start_new_session=True,
                )
                cmdline = b'\0'.join(os.fsencode(arg) for arg in ['/usr/bin/python3', *args]) + b'\0'
                startup_deadline = min(deadline, time.monotonic() + 10)
                while True:
                    if process.poll() is not None or time.monotonic() >= startup_deadline:
                        raise RuntimeIsolationError('PROVISION_START_FAILED')
                    state = inspect(container)['State']
                    pid = state['Pid']
                    if state['Running'] and type(pid) is int and pid > 0:
                        if Path(f'/proc/{pid}/cmdline').read_bytes() == cmdline:
                            break
                    time.sleep(0.02)
                pid_binding.pin(pid)
                _check_provision_process(pid, container, mounts, uid, gid)
                if not pid_binding.matches(pid):
                    raise RuntimeIsolationError('PROVISION_PEER_UNVERIFIED')
                process.stdin.write(grant)
                process.stdin.close()
                grant_sent = True
                returncode, diagnostic = _provision_streams(process, output, deadline)
                state = inspect(container)['State']
                if (returncode == state['ExitCode'] == 20 and not state['Running'] and not state['OOMKilled']
                        and diagnostic == b'NO_SUPPORTED_PACKAGE_SOLUTION\n'):
                    raise RuntimeIsolationError('NO_SUPPORTED_PACKAGE_SOLUTION')
                if returncode or state['Running'] or state['OOMKilled'] or state['ExitCode'] != 0 or diagnostic:
                    raise RuntimeIsolationError('PROVISION_WORKER_FAILED')
                receipts = session.finish() if session is not None else None
                if deadline <= time.monotonic():
                    raise RuntimeIsolationError('PROVISION_TIMEOUT')
                return receipts
            except BaseException as exc:
                if session is not None:
                    recorded_failure = None
                    if grant_sent and isinstance(exc, (RuntimeIsolationError, subprocess.TimeoutExpired)):
                        # A revogação local sobrescreve a ausência de falha com um código genérico.
                        # Leia o diagnóstico confiável de T2 sob o lock antes de revogar.
                        with session._condition:
                            recorded_failure = session._failure
                    session.revoke()
                    if recorded_failure is not None:
                        raise recorded_failure from None
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise RuntimeIsolationError('PROVISION_TIMEOUT') from None
                if isinstance(exc, (OSError, IndexError, KeyError, TypeError, UnicodeError, json.JSONDecodeError)):
                    raise RuntimeIsolationError('PROVISION_LIFECYCLE_FAILED') from None
                raise
            finally:
                try:
                    if process is not None:
                        with suppress(OSError, subprocess.TimeoutExpired):
                            _stop_process_group(process)
                    call('rm', '--force', '--time=0', container, max_seconds=10, cleanup=True)
                    if call('container', 'exists', container, cleanup=True).returncode != 1:
                        raise RuntimeIsolationError('PROVISION_CLEANUP_UNVERIFIED')
                except (OSError, subprocess.TimeoutExpired):
                    raise RuntimeIsolationError('PROVISION_CLEANUP_UNVERIFIED') from None
                finally:
                    pid_binding.close()
                    if process is not None:
                        for stream in (process.stdin, process.stdout, process.stderr):
                            with suppress(OSError):
                                stream.close()

    def verify_image_present(self, image_ref: str) -> dict:
        if not isinstance(image_ref, str) or not IMAGE_REF_RE.fullmatch(image_ref):
            raise RuntimeIsolationError('IMAGE_DIGEST_INVALID: imagem deve usar referência imutável <repo>@sha256:<64-hex>.')
        expected_digest = image_ref.split('@', 1)[1]
        try:
            completed = subprocess.run(
                [self.podman_bin, 'image', 'inspect', image_ref],
                capture_output=True, text=True, timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeIsolationError(f'IMAGE_DIGEST_UNAVAILABLE: falha ao inspecionar imagem ({error}).') from error
        if completed.returncode != 0:
            raise RuntimeIsolationError(
                f'IMAGE_DIGEST_UNAVAILABLE: imagem {image_ref} não encontrada no storage local do Podman.'
            )
        try:
            parsed = json.loads(completed.stdout)
        except ValueError as error:
            raise RuntimeIsolationError('IMAGE_DIGEST_UNAVAILABLE: resposta JSON inválida de podman image inspect.') from error
        if not isinstance(parsed, list) or not parsed or not isinstance(parsed[0], dict):
            raise RuntimeIsolationError('IMAGE_DIGEST_UNAVAILABLE: inspeção de imagem vazia.')
        entry = parsed[0]
        actual_digest = entry.get('Digest')
        repo_digests = entry.get('RepoDigests') or ()
        matched = (actual_digest == expected_digest) or any(
            isinstance(rd, str) and rd.endswith('@' + expected_digest) for rd in repo_digests
        )
        if not matched:
            raise RuntimeIsolationError(
                f'IMAGE_DIGEST_MISMATCH: digest local ({actual_digest}) diverge do esperado ({expected_digest}).'
            )
        return entry

    def _cleanup_container(self, name: str) -> bool:
        subprocess.run(
            [self.podman_bin, 'rm', '--force', '--time=0', name],
            capture_output=True, text=True, timeout=10, check=False,
        )
        exists = subprocess.run(
            [self.podman_bin, 'container', 'exists', name],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return exists.returncode == 1

    def run_container(
        self,
        *,
        profile: str,
        command: Sequence[str],
        image_ref: str | None = None,
        mounts: Sequence[BindMount] = (),
        env: Mapping[str, str] | None = None,
        workdir: str = '/workspace',
        limits: ResourceLimits | None = None,
        stdin_bytes: bytes | None = None,
        on_started: Callable[[str], None] | None = None,
        forbidden_rw_roots: Sequence[Path] = (),
    ) -> ContainerResult:
        if profile == 'provision' or (isinstance(image_ref, str) and image_ref.startswith(PROVISION_REPO + '@')):
            raise RuntimeIsolationError('PROVISION_EXCLUSIVE_ENTRYPOINT')
        if profile not in VALID_PROFILES:
            raise RuntimeIsolationError(f'Perfil de runtime inválido: {profile}.')
        if not command or not all(isinstance(arg, str) and arg != '' for arg in command):
            raise RuntimeIsolationError('Comando do contêiner deve conter argumentos válidos.')
        _validate_destination(workdir)

        resolved_image_ref = image_ref or self.load_manifest().image_ref
        image = self.verify_image_present(resolved_image_ref)
        if (image.get('Labels') or {}).get(PROVISION_LABEL) == 'provision':
            raise RuntimeIsolationError('PROVISION_EXCLUSIVE_ENTRYPOINT')

        effective_limits = limits or (DEFAULT_DEVELOPER_LIMITS if profile == 'developer' else DEFAULT_ARTIFACT_LIMITS)
        validated_mounts = _validate_mounts(mounts, profile=profile, forbidden_rw_roots=forbidden_rw_roots)

        name = f'udh-{profile}-{uuid.uuid4().hex[:16]}'
        uid = os.getuid()
        gid = os.getgid()

        create_cmd = [
            self.podman_bin, 'create',
            '--name', name,
            '--pull=never',
            '--network=none',
            '--read-only',
            '--read-only-tmpfs=false',
            '--cap-drop=ALL',
            '--security-opt=no-new-privileges',
            '--userns=keep-id',
            f'--user={uid}:{gid}',
            f'--pids-limit={effective_limits.pids_limit}',
            f'--memory={effective_limits.memory_mb}m',
            f'--memory-swap={effective_limits.memory_mb}m',
            f'--cpus={effective_limits.cpus}',
            f'--workdir={workdir}',
        ]
        if stdin_bytes is not None:
            create_cmd.append('--interactive')
        for src, dst, readonly in validated_mounts:
            spec = f'type=bind,source={src},destination={dst}'
            if readonly:
                spec += ',readonly=true'
            create_cmd.extend(['--mount', spec])
        if env:
            for key, value in sorted(env.items()):
                require_text(key, 'Nome de variável de ambiente')
                if '=' in key or '\x00' in key or '\x00' in str(value):
                    raise RuntimeIsolationError('Variável de ambiente contém caractere proibido.')
                create_cmd.extend(['--env', f'{key}={value}'])
        create_cmd.append(resolved_image_ref)
        create_cmd.extend(command)

        created = subprocess.run(create_cmd, capture_output=True, text=True, timeout=20, check=False)
        if created.returncode != 0:
            raise RuntimeIsolationError(f'Falha ao criar contêiner isolado: {created.stderr.strip()[:400]}')

        started = time.monotonic()
        deadline = started + effective_limits.timeout_seconds
        inspection: dict | None = None
        cleanup_ok = False
        try:
            start_cmd = [self.podman_bin, 'start', '--attach']
            if stdin_bytes is not None:
                start_cmd.append('--interactive')
            start_cmd.append(name)
            process = subprocess.Popen(
                start_cmd,
                stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            if stdin_bytes is not None and process.stdin is not None:
                def _feed_stdin():
                    try:
                        process.stdin.write(stdin_bytes)
                        process.stdin.flush()
                    except OSError:
                        pass
                    finally:
                        try:
                            process.stdin.close()
                        except OSError:
                            pass
                feeder = threading.Thread(target=_feed_stdin, daemon=True)
                feeder.start()
            if on_started is not None:
                def _watch_started():
                    watch_deadline = min(deadline, time.monotonic() + 5.0)
                    while time.monotonic() < watch_deadline and process.poll() is None:
                        insp = subprocess.run(
                            [self.podman_bin, 'inspect', '--format', '{{.State.Running}}', name],
                            capture_output=True, text=True, timeout=3, check=False,
                        )
                        if insp.returncode == 0 and insp.stdout.strip() == 'true':
                            on_started(name)
                            return
                        time.sleep(0.05)
                watcher = threading.Thread(target=_watch_started, daemon=True)
                watcher.start()
            else:
                watcher = None

            returncode, stdout, stderr, outcome = _collect_streams(
                process, deadline=deadline, output_limit_bytes=effective_limits.output_limit_bytes,
            )
            if watcher is not None:
                watcher.join(timeout=2.0)

            if outcome in ('TIMEOUT', 'OUTPUT_LIMIT'):
                subprocess.run(
                    [self.podman_bin, 'kill', name],
                    capture_output=True, text=True, timeout=5, check=False,
                )

            insp_final = subprocess.run(
                [self.podman_bin, 'inspect', name],
                capture_output=True, text=True, timeout=10, check=False,
            )
            if insp_final.returncode == 0:
                try:
                    data = json.loads(insp_final.stdout)
                    if isinstance(data, list) and data and isinstance(data[0], dict):
                        inspection = data[0]
                except ValueError:
                    inspection = None
        finally:
            cleanup_ok = self._cleanup_container(name)

        if not cleanup_ok:
            raise RuntimeIsolationError(f'Falha ao confirmar remoção do contêiner {name}.')

        return ContainerResult(
            container_name=name,
            profile=profile,
            image_ref=resolved_image_ref,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            outcome=outcome,
            elapsed_seconds=round(time.monotonic() - started, 4),
            inspection=inspection,
            cleanup_verified=cleanup_ok,
        )

    def run_developer(
        self,
        *,
        command: Sequence[str],
        mounts: Sequence[BindMount],
        env: Mapping[str, str] | None = None,
        workdir: str = '/workspace',
        limits: ResourceLimits | None = None,
        image_ref: str | None = None,
        on_started: Callable[[str], None] | None = None,
        forbidden_rw_roots: Sequence[Path] = (),
    ) -> ContainerResult:
        return self.run_container(
            profile='developer',
            command=command,
            image_ref=image_ref,
            mounts=mounts,
            env=env,
            workdir=workdir,
            limits=limits or DEFAULT_DEVELOPER_LIMITS,
            on_started=on_started,
            forbidden_rw_roots=forbidden_rw_roots,
        )

    def run_artifact(
        self,
        *,
        command: Sequence[str],
        artifact_dir: Path,
        at_dir: Path,
        work_dir: Path,
        env: Mapping[str, str] | None = None,
        limits: ResourceLimits | None = None,
        image_ref: str | None = None,
        stdin_bytes: bytes | None = None,
        forbidden_rw_roots: Sequence[Path] = (),
    ) -> ContainerResult:
        mounts = (
            BindMount(artifact_dir, '/artifact', readonly=True),
            BindMount(at_dir, '/sealed-at', readonly=True),
            BindMount(work_dir, '/work', readonly=False),
        )
        return self.run_container(
            profile='artifact',
            command=command,
            image_ref=image_ref,
            mounts=mounts,
            env=env,
            workdir='/work',
            limits=limits or DEFAULT_ARTIFACT_LIMITS,
            stdin_bytes=stdin_bytes,
            forbidden_rw_roots=forbidden_rw_roots,
        )

    def start_artifact_preview(
        self,
        *,
        artifact_dir: Path,
        data_dir: Path,
        ipc_dir: Path,
        entrypoint: str,
        internal_port: int = 8000,
        preview_mode: str = 'demo',
        limits: ResourceLimits | None = None,
        image_ref: str | None = None,
        bridge_path: str | None = None,
        ready_timeout: float = 12.0,
        forbidden_rw_roots: Sequence[Path] = (),
        harden_data_mount: bool = False,
        allow_mount_options_fallback: bool = True,
    ) -> ArtifactPreviewProcess:
        """Inicia contêiner isolado do perfil artifact com ponte reversa em /preview-ipc/preview.sock."""
        if preview_mode not in ('demo', 'smoke', 'protected'):
            raise RuntimeIsolationError('preview_mode inválido; esperado "demo", "smoke" ou "protected".')
        if type(internal_port) is not int or internal_port < 1024 or internal_port > 65535:
            raise RuntimeIsolationError('internal_port inválido (esperado 1024..65535).')
        require_text(entrypoint, 'Entrypoint do artefato')

        for label, raw_path in (('artifact_dir', artifact_dir), ('data_dir', data_dir), ('ipc_dir', ipc_dir)):
            if Path(raw_path).is_symlink():
                raise RuntimeIsolationError(f'SYMLINK_FORBIDDEN: {label} não pode ser symlink.')

        if image_ref is None or bridge_path is None:
            manifest = self.load_artifact_manifest()
            resolved_image_ref = image_ref or manifest.image_ref
            resolved_bridge_path = bridge_path or manifest.preview_bridge_path
        else:
            resolved_image_ref = image_ref
            resolved_bridge_path = bridge_path
        self.verify_image_present(resolved_image_ref)

        default_limits = DEFAULT_PROTECTED_LIMITS if preview_mode == 'protected' else DEFAULT_PREVIEW_LIMITS
        effective_limits = limits or default_limits
        mounts = (
            BindMount(Path(artifact_dir), '/artifact', readonly=True),
            BindMount(Path(data_dir), '/data', readonly=False),
            BindMount(Path(ipc_dir), '/preview-ipc', readonly=False),
        )
        validated_mounts = _validate_mounts(mounts, profile='artifact', forbidden_rw_roots=forbidden_rw_roots)

        uid = os.getuid()
        gid = os.getgid()
        name_prefix = 'udh-artifact-prot-' if preview_mode == 'protected' else 'udh-artifact-prev-'

        command = [
            'python3', '-I', '-B', resolved_bridge_path,
            '--socket', '/preview-ipc/preview.sock',
            '--artifact', '/artifact',
            '--data', '/data',
            '--entrypoint', entrypoint,
            '--internal-port', str(internal_port),
            '--ready-timeout', str(max(2.0, min(ready_timeout, 30.0))),
        ]
        env = {
            'HOME': '/data',
            'TMPDIR': '/data',
            'UDH_ARTIFACT_DIR': '/artifact',
            'UDH_DATA_DIR': '/data',
            'UDH_PREVIEW_MODE': preview_mode,
        }

        def _create_and_start(use_hardened_data: bool) -> tuple[str | None, str]:
            container_name = f'{name_prefix}{uuid.uuid4().hex[:16]}'
            create_cmd = [
                self.podman_bin, 'create',
                '--name', container_name,
                '--pull=never',
                '--network=none',
                '--read-only',
                '--read-only-tmpfs=false',
                '--cap-drop=ALL',
                '--security-opt=no-new-privileges',
                '--userns=keep-id',
                f'--user={uid}:{gid}',
                f'--pids-limit={effective_limits.pids_limit}',
                f'--memory={effective_limits.memory_mb}m',
                f'--memory-swap={effective_limits.memory_mb}m',
                f'--cpus={effective_limits.cpus}',
                '--workdir=/data',
            ]
            for src, dst, readonly in validated_mounts:
                if use_hardened_data and dst == '/data':
                    create_cmd.extend(['--volume', f'{src}:{dst}:rw,noexec,nosuid,nodev'])
                else:
                    spec = f'type=bind,source={src},destination={dst}'
                    if readonly:
                        spec += ',readonly=true'
                    create_cmd.extend(['--mount', spec])
            for key, value in sorted(env.items()):
                create_cmd.extend(['--env', f'{key}={value}'])
            create_cmd.append(resolved_image_ref)
            create_cmd.extend(command)

            created = subprocess.run(create_cmd, capture_output=True, text=True, timeout=20, check=False)
            if created.returncode != 0:
                return None, created.stderr.strip()

            started = subprocess.run(
                [self.podman_bin, 'start', container_name],
                capture_output=True, text=True, timeout=20, check=False,
            )
            if started.returncode != 0:
                self._cleanup_container(container_name)
                return None, started.stderr.strip()
            return container_name, ''

        used_fallback = False
        name, err_detail = _create_and_start(bool(harden_data_mount))
        if name is None:
            if harden_data_mount and allow_mount_options_fallback and _is_mount_option_rejection(err_detail):
                used_fallback = True
                name, fallback_err = _create_and_start(False)
                if name is None:
                    raise RuntimeIsolationError(
                        f'Falha ao iniciar contêiner {preview_mode} artifact após fallback: {fallback_err[:400]}'
                    )
            else:
                prefix = 'DATA_MOUNT_HARDENING_FAILED: ' if (harden_data_mount and not allow_mount_options_fallback) else ''
                raise RuntimeIsolationError(
                    f'{prefix}Falha ao iniciar contêiner de preview artifact: {err_detail[:400]}'
                )

        resolved_ipc = Path(ipc_dir).resolve(strict=True)
        resolved_data = Path(data_dir).resolve(strict=True)
        sock_path = resolved_ipc / 'preview.sock'

        proc = ArtifactPreviewProcess(
            container_name=name,
            image_ref=resolved_image_ref,
            socket_path=sock_path,
            ipc_dir=resolved_ipc,
            data_dir=resolved_data,
            podman_bin=self.podman_bin,
            max_lifetime_seconds=effective_limits.timeout_seconds,
            preview_mode=preview_mode,
            data_mount_options=('rw',),
            data_mount_hardened=False,
        )

        deadline = time.monotonic() + ready_timeout
        while time.monotonic() < deadline:
            if sock_path.exists() and not sock_path.is_symlink():
                if harden_data_mount and not used_fallback:
                    observed_opts, hardened = _extract_data_mount_options(proc.inspect())
                    if not hardened and not allow_mount_options_fallback:
                        proc.stop()
                        raise RuntimeIsolationError(
                            'DATA_MOUNT_HARDENING_FAILED: podman inspect não confirmou noexec/nosuid/nodev em /data.'
                        )
                    proc.data_mount_options = observed_opts or ('rw',)
                    proc.data_mount_hardened = hardened
                return proc
            if not proc.is_running():
                logs = subprocess.run(
                    [self.podman_bin, 'logs', '--tail', '40', name],
                    capture_output=True, text=True, timeout=5, check=False,
                )
                proc.stop()
                detail = (logs.stderr or logs.stdout or '').strip()[:400]
                raise RuntimeIsolationError(f'Contêiner de preview encerrou antes de expor preview.sock: {detail}')
            time.sleep(0.05)

        logs = subprocess.run(
            [self.podman_bin, 'logs', '--tail', '40', name],
            capture_output=True, text=True, timeout=5, check=False,
        )
        proc.stop()
        detail = (logs.stderr or logs.stdout or '').strip()[:400]
        raise RuntimeIsolationError(f'Timeout aguardando /preview-ipc/preview.sock do contêiner artifact: {detail}')
