"""Coordena a resolução efêmera e revalida o resultado antes de publicar na CAS."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
import stat
import struct
import tempfile
from types import MappingProxyType
import uuid

from runtime.provision_worker import (
    FRAME_JSON_LIMIT, JSON_LIMIT, MAGIC, MIB, REQUEST_IDENTITY, NoSolution, WheelIncompatible,
    canonical_json, inspect_wheel, lock_payload, matches, merge_paths,
)

from .dependency_policy import (
    DependencyPolicyError, StackDependencyProfile, ValidatedLockfile, ValidatedManifest,
    get_builtin_dependency_profile, parse_untrusted_manifest, validate_lockfile,
)
from ..core.domain import CoreError, require_canonical_uuid
from ..core.explanations import make_explanation
from .package_mediator import DeliveryReceipt, PackageMediatorError, PackageRoutePolicy
from ..execution.runtime import ProvisionPeer, RuntimeIsolationError
from ..core.trust_store import FORBIDDEN_SHADOW_NAMES


class ProvisionError(CoreError):
    """Falha estruturada de provisionamento, sem dados externos no diagnóstico."""

    def __init__(self, reason_code):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.explanation = None
        if reason_code == 'NO_SUPPORTED_PACKAGE_SOLUTION':
            self.explanation = MappingProxyType(make_explanation(
                category='POLICY_VIOLATION', reason_code=reason_code,
                what_happened='Não foi encontrado um conjunto de pacotes compatível.',
                why_it_matters='Os pacotes precisam funcionar juntos sem executar scripts de instalação.',
                what_was_verified='As versões, os requisitos e os limites disponíveis para esta tentativa.',
                safe_next_action='Use a biblioteca padrão, escolha um pacote compatível ou ajuste a funcionalidade.',
            ))


@dataclass(frozen=True)
class ProvisionBlob:
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class VerifiedProvisionResult:
    schema_version: int
    run_id: str
    attempt_id: str
    manifest_sha256: str
    policy_sha256: str
    route_policy_sha256: str | None
    provision_image_digest: str | None
    target_python_version: str
    consumer_images: tuple[str, str]
    lockfile_sha256: str
    lockfile_payload: bytes
    blobs: tuple[ProvisionBlob, ...]
    receipts: tuple[DeliveryReceipt, ...]
    lockfile: ValidatedLockfile


def _read_exact(stream, size):
    value = stream.read(size)
    if len(value) != size:
        raise ProvisionError('PROVISION_OUTPUT_TRUNCATED')
    return value


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _read_header(stream, snapshot, profile):
    if _read_exact(stream, len(MAGIC)) != MAGIC:
        raise ProvisionError('PROVISION_OUTPUT_INVALID')
    (size,) = struct.unpack('>I', _read_exact(stream, 4))
    if not 0 < size <= FRAME_JSON_LIMIT:
        raise ProvisionError('PROVISION_OUTPUT_LIMIT')
    try:
        raw = json.loads(_read_exact(stream, size).decode('utf-8'), object_pairs_hook=_unique_fields)
        if (type(raw) is not dict or raw.keys() != {*REQUEST_IDENTITY, 'lockfile', 'blobs'}
                or type(raw['schema_version']) is not int
                or any(raw[key] != snapshot[key] for key in REQUEST_IDENTITY)):
            raise ProvisionError('PROVISION_OUTPUT_IDENTITY_MISMATCH')
        if len(canonical_json(raw['lockfile'])) > JSON_LIMIT:
            raise ProvisionError('PROVISION_OUTPUT_LIMIT')
        lockfile = validate_lockfile(raw['lockfile'], profile=profile)
        if raw['lockfile'] != lockfile.to_payload_dict():
            raise ProvisionError('PROVISION_OUTPUT_INVALID')
    except ProvisionError:
        raise
    except (ValueError, RecursionError):
        raise ProvisionError('PROVISION_OUTPUT_INVALID') from None
    if (type(raw['blobs']) is not list or len(raw['blobs']) > 128
            or len(raw['blobs']) != len(lockfile.packages)):
        raise ProvisionError('PROVISION_INVENTORY_MISMATCH')
    expected = sorted((pkg.sha256, pkg.size_bytes) for pkg in lockfile.packages)
    if len({digest for digest, _ in expected}) != len(expected):
        raise ProvisionError('PROVISION_INVENTORY_MISMATCH')
    blobs = []
    for entry, (digest, length) in zip(raw['blobs'], expected, strict=True):
        if (type(entry) is not dict or entry.keys() != {'sha256', 'size_bytes'}
                or type(entry['size_bytes']) is not int or entry != {'sha256': digest, 'size_bytes': length}):
            raise ProvisionError('PROVISION_INVENTORY_MISMATCH')
        blobs.append(ProvisionBlob(digest, length))
    return lockfile, tuple(blobs)


def _bound_receipts(receipts, identity, packages):
    indexed = {}
    if type(receipts) is not tuple or len(receipts) > 128:
        raise ProvisionError('PROVISION_RECEIPT_INVALID')
    for receipt in receipts:
        if (type(receipt) is not DeliveryReceipt
                or type(receipt.audit_sequence) is not int or receipt.audit_sequence <= 0
                or type(receipt.size_bytes) is not int or receipt.size_bytes <= 0
                or any(getattr(receipt, key) != identity[key] for key in REQUEST_IDENTITY[1:6])):
            raise ProvisionError('PROVISION_RECEIPT_INVALID')
        key = (receipt.name, receipt.filename, receipt.registry, receipt.sha256, receipt.size_bytes)
        if key in indexed:
            raise ProvisionError('PROVISION_RECEIPT_INVALID')
        indexed[key] = receipt
    try:
        return tuple(indexed[(pkg.name, pkg.filename, pkg.registry, pkg.sha256, pkg.size_bytes)] for pkg in packages)
    except KeyError as exc:
        raise ProvisionError('PROVISION_RECEIPT_MISSING') from exc


def _stage_blob(directory, blob, source, stack):
    name = f'{blob.sha256}.whl'
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    stream = stack.enter_context(os.fdopen(fd, 'w+b'))
    hashed = hashlib.sha256()
    remaining = blob.size_bytes
    while remaining:
        data = _read_exact(source, min(65536, remaining))
        remaining -= len(data)
        hashed.update(data)
        stream.write(data)
    stream.flush()
    descriptor = os.fstat(fd)
    named = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if (not os.path.samestat(descriptor, named) or not stat.S_ISREG(descriptor.st_mode)
            or descriptor.st_nlink != 1 or descriptor.st_size != blob.size_bytes
            or hashed.hexdigest() != blob.sha256):
        raise ProvisionError('PROVISION_BLOB_INTEGRITY')
    stream.seek(0)
    return stream


def _verify_closure(manifest, lockfile, files, target_version, protected):
    unpacked = arcs = 0
    entries = {}
    paths = {}

    def charge(size):
        nonlocal unpacked
        unpacked += size
        if unpacked > 256 * MIB:
            raise NoSolution

    for package in lockfile.packages:
        if package.artifact_kind != 'wheel' or package.requires_install_script:
            raise WheelIncompatible
        stream = files[package.sha256]
        before = os.fstat(stream.fileno())
        inspection = inspect_wheel(
            stream, name=package.name, filename=package.filename, target_version=target_version,
            protected=protected, charge=charge,
        )
        after = os.fstat(stream.fileno())
        if (before.st_ctime_ns, before.st_mtime_ns, before.st_size, before.st_nlink) != (
                after.st_ctime_ns, after.st_mtime_ns, after.st_size, after.st_nlink):
            raise ProvisionError('PROVISION_BLOB_INTEGRITY')
        merge_paths(paths, inspection.paths)
        arcs += len(inspection.requirements)
        if arcs > 512:
            raise NoSolution
        entries[package.name] = (package.version, inspection.requirements)
    pending = [(dep.name, dep.specifier) for dep in manifest.dependencies]
    reachable = set()
    while pending:
        name, specifier = pending.pop()
        if name not in entries or not matches(entries[name][0], (specifier,)):
            raise NoSolution
        if name not in reachable:
            reachable.add(name)
            pending.extend(entries[name][1])
    if reachable != entries.keys():
        raise NoSolution


def _ingest(stream, snapshot, profile, manifest, receipts, protected, store):
    lockfile, blobs = _read_header(stream, snapshot, profile)
    used = _bound_receipts(receipts, snapshot, lockfile.packages)
    with tempfile.TemporaryDirectory(prefix='udh-provision-stage-') as staging, ExitStack() as opened:
        directory = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        opened.callback(os.close, directory)
        files = {blob.sha256: _stage_blob(directory, blob, stream, opened) for blob in blobs}
        if stream.read(1):
            raise ProvisionError('PROVISION_OUTPUT_TRAILING_BYTES')
        try:
            _verify_closure(manifest, lockfile, files, snapshot['target_python_version'], protected)
        except (WheelIncompatible, NoSolution) as exc:
            raise ProvisionError('NO_SUPPORTED_PACKAGE_SOLUTION') from exc
        for blob in blobs:
            store.publish_package(blob.sha256, blob.size_bytes, files[blob.sha256])
    return lockfile, blobs, used


def provision(*, runtime, mediator, run_id, manifest, profile, developer_adapter='pi', attempt_id=None):
    """Resolve um manifesto T1, com imagens consumidoras vindas dos manifests do Core."""
    require_canonical_uuid(run_id, 'Run de provisionamento')
    attempt = str(uuid.uuid4()) if attempt_id is None else attempt_id
    require_canonical_uuid(attempt, 'Tentativa de provisionamento')
    if type(profile) is not StackDependencyProfile or profile != get_builtin_dependency_profile(profile.stack_profile):
        raise ProvisionError('PROVISION_PROFILE_NOT_ALLOWED')
    if type(manifest) is not ValidatedManifest:
        raise ProvisionError('PROVISION_MANIFEST_INVALID')
    try:
        if parse_untrusted_manifest(manifest.to_payload_dict(), profile=profile) != manifest:
            raise ProvisionError('PROVISION_MANIFEST_INVALID')
    except (AttributeError, DependencyPolicyError, TypeError) as exc:
        raise ProvisionError('PROVISION_MANIFEST_INVALID') from exc

    if developer_adapter == 'pi':
        developer = runtime.load_manifest().image_ref
    elif developer_adapter == 'opencode':
        developer = runtime.load_opencode_manifest().image_ref
    else:
        raise ProvisionError('PROVISION_TARGET_NOT_ALLOWED')
    artifact = runtime.load_artifact_manifest().image_ref
    consumer_images = developer, artifact
    # Sondas independentes; o contexto aguarda ambas e suas limpezas inclusive em erro.
    with ThreadPoolExecutor(max_workers=2) as probes:
        developer_probe = probes.submit(runtime.measure_consumer_python, developer)
        artifact_probe = probes.submit(runtime.measure_consumer_python, artifact)
        target_version, developer_stdlib = developer_probe.result()
        artifact_version, artifact_stdlib = artifact_probe.result()
    if target_version != artifact_version:
        raise ProvisionError('PROVISION_TARGET_PYTHON_MISMATCH')
    protected = {name.casefold().removesuffix('.py') for name in FORBIDDEN_SHADOW_NAMES
                 | developer_stdlib | artifact_stdlib}

    snapshot = {
        'schema_version': 1, 'run_id': run_id, 'attempt_id': attempt,
        'manifest_sha256': manifest.manifest_sha256, 'policy_sha256': profile.policy_sha256,
        'route_policy_sha256': None, 'target_python_version': target_version,
        'manifest_payload': manifest.to_payload_dict(), 'profile_payload': profile.to_dict(),
    }
    image_digest = None
    if not manifest.dependencies:
        lockfile = validate_lockfile(lock_payload(profile, []), profile=profile)
        blobs = receipts = ()
    else:
        image = runtime.load_provision_manifest()
        if image.python_version != target_version:
            raise ProvisionError('PROVISION_TARGET_PYTHON_MISMATCH')
        image_digest = image.image_digest
        route = PackageRoutePolicy(profile)
        snapshot['route_policy_sha256'] = route.route_policy_sha256
        lockfile, blobs, receipts = _provision_external(runtime, mediator, image, route, snapshot, manifest, protected)
    identity = {key: snapshot[key] for key in REQUEST_IDENTITY}
    return VerifiedProvisionResult(
        **identity, provision_image_digest=image_digest, consumer_images=consumer_images,
        lockfile_sha256=lockfile.lockfile_sha256, lockfile_payload=canonical_json(lockfile.to_payload_dict()),
        blobs=blobs, receipts=receipts, lockfile=lockfile,
    )


def _provision_external(runtime, mediator, image, route, snapshot, manifest, protected):
    def inspect(link, stream, deadline, charge):
        def bounded_charge(size):
            if mediator.clock() >= deadline:
                raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')
            charge(size)

        try:
            inspected = inspect_wheel(
                stream, name=link.name, filename=link.filename, target_version=image.python_version,
                protected=protected, charge=bounded_charge,
            )
        except WheelIncompatible:
            # Um candidato incompatível não autoriza arco; o worker pode examinar o seguinte.
            return ()
        except NoSolution:
            raise PackageMediatorError(429, 'PACKAGE_INSPECTION_LIMIT') from None
        return tuple(name for name, _ in inspected.requirements)

    peer = ProvisionPeer()
    with tempfile.TemporaryFile() as output, mediator.open_session(
        run_id=snapshot['run_id'], attempt_id=snapshot['attempt_id'], policy=route, manifest=manifest,
        uid=os.getuid(), gid=os.getgid(), peer_check=peer.matches, inspect_wheel=inspect,
    ) as session:
        try:
            sealed = runtime.run_provision(
                manifest=image, snapshot=canonical_json(snapshot), session=session, peer=peer, output=output,
            )
            output.seek(0)
            return _ingest(output, snapshot, route.profile, manifest, sealed, protected, mediator.trust_store)
        except RuntimeIsolationError as exc:
            session.revoke()
            raise ProvisionError(str(exc)) from exc
        except PackageMediatorError as exc:
            session.revoke()
            code = 'NO_SUPPORTED_PACKAGE_SOLUTION' if exc.status == 429 else exc.reason
            raise ProvisionError(code) from exc
        except OSError:
            session.revoke()
            raise ProvisionError('PROVISION_STAGING_IO') from None
        except BaseException:
            session.revoke()
            raise
        finally:
            peer.close()
