"""Coordenação do fluxo protegido de dependências, projeção offline e SQLite v13."""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import uuid
import zipfile
import zlib

from runtime.provision_worker import (
    MIB,
    NATIVE_MAGIC,
    NoSolution,
    WheelIncompatible,
    _decompress,
    _payload_layout,
    canonical_json,
    inspect_wheel,
    lock_payload,
)

from .dependency_policy import (
    DependencyPolicyError,
    ScriptExceptionApproval,
    evaluate_dependency_decision,
    get_builtin_dependency_profile,
    parse_requirements_text,
    validate_lockfile,
)
from ..core.domain import (
    CoreError,
    require_canonical_uuid,
    require_sha256,
    require_text,
)
from ..core.explanations import make_explanation
from ..execution.handoff import (
    _ensure_external_git_dir,
    _is_forbidden_shadow_relpath,
    _run_git_core,
    _sanitized_git_env,
    _verify_git_index_and_tree_modes,
    scan_worktree_physical,
)
from .package_mediator import PackageMediator, PackageMediatorError, PackageRoutePolicy
from .package_store import (
    GENERATION_FIELDS,
    DependencyWorkflowError,
    baseline as query_baseline_decisions,
    canonical,
    contract_row,
    decode_decision,
    decode_payload,
    digest,
    insert,
    operation_rows,
    pending as query_pending_operation,
    replay as query_replay,
    request_digest,
    run_lock,
    safe_path,
    validate_contract,
)
from .provision import ProvisionError, _ingest, _verify_closure
from ..execution.runtime import (
    ProvisionPeer,
    RuntimeIsolationError,
    RuntimeManager,
    dependency_container_labels,
    dependency_container_name,
)
from ..planning.ticket_store import TicketStore
from ..core.transitions import AuthorizationError, ConflictError
from ..core.trust_store import FORBIDDEN_SHADOW_NAMES, TamperingError, TrustStore


RETRY_COOLDOWN_SECONDS = 60
_TRANSIENT_PREPARE_REASONS = frozenset({
    'UPSTREAM_TIMEOUT',
    'RUNTIME_INFRA_ERROR',
    'DEPENDENCY_OPERATION_RECONCILED',
})
_MAX_COMMIT_FILES = 2048
_MAX_COMMIT_BYTES = 64 * MIB


def _utc_now(clock=None) -> str:
    dt = clock() if clock is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _strip_sha256(value: str) -> str:
    if type(value) is not str or not value.startswith('sha256:'):
        raise DependencyWorkflowError('DEPENDENCY_IMAGE_DIGEST_INVALID')
    return require_sha256(value.removeprefix('sha256:'), 'Digest da imagem')


def current_supervisor_identity() -> tuple[str, int, int]:
    """Lê identidade do supervisor atual (boot_id, pid, process_start_ticks)."""
    boot_id = Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip().lower()
    require_canonical_uuid(boot_id, 'boot_id do supervisor')
    pid = os.getpid()
    ticks = _read_process_start_ticks(pid)
    if ticks is None or ticks <= 0:
        raise DependencyWorkflowError('RUNTIME_INFRA_ERROR')
    return boot_id, pid, ticks


def _read_process_start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f'/proc/{pid}/stat').read_text(encoding='ascii', errors='replace')
    except OSError:
        return None
    marker = raw.rfind(')')
    if marker < 0:
        return None
    fields = raw[marker + 1:].split()
    if len(fields) < 20 or fields[0] == 'Z':
        return None
    try:
        value = int(fields[19])
    except ValueError:
        return None
    return value if value > 0 else None


def process_is_same(pid: int, expected_ticks: int) -> bool:
    observed = _read_process_start_ticks(pid)
    return observed is not None and observed == expected_ticks


def _no_solution_card() -> dict:
    return make_explanation(
        category='POLICY_VIOLATION',
        reason_code='NO_SUPPORTED_PACKAGE_SOLUTION',
        what_happened='Não foi encontrado um conjunto de pacotes compatível.',
        why_it_matters='Os pacotes precisam funcionar juntos sem executar scripts de instalação.',
        what_was_verified='As versões, os requisitos e os limites disponíveis para esta tentativa.',
        safe_next_action='Use a biblioteca padrão, escolha um pacote compatível ou ajuste a funcionalidade.',
    )


def _retry_exhausted_card() -> dict:
    return make_explanation(
        category='POLICY_VIOLATION',
        reason_code='DEPENDENCY_RETRY_EXHAUSTED',
        what_happened='As duas tentativas de preparação de dependências desta execução já foram usadas.',
        why_it_matters='O orçamento de tentativas impede repetições automáticas sem nova aprovação.',
        what_was_verified='O histórico persistido de tentativas desta execução no SQLite v13.',
        safe_next_action='Revise o plano para uma nova geração aprovada antes de criar uma nova execução.',
    )


def _make_workflow_error(reason_code: str, explanation: dict | None = None) -> DependencyWorkflowError:
    error = DependencyWorkflowError(reason_code)
    error.explanation = explanation
    return error


def _require_v13(store, db) -> int:
    version = store._validate_schema(db)
    if version != 13:
        raise DependencyWorkflowError('DEPENDENCY_SCHEMA_V13_REQUIRED')
    return version


def _require_trust_store(trust_store) -> TrustStore:
    if not isinstance(trust_store, TrustStore):
        raise DependencyWorkflowError('DEPENDENCY_TRUST_STORE_REQUIRED')
    return trust_store


def _require_revision(value) -> int:
    if type(value) is not int or value < 0:
        raise DependencyWorkflowError('INVALID_EXPECTED_REVISION')
    return value


def _ensure_dir_nofollow(root_fd: int, parts: list[str]) -> int:
    parent = os.dup(root_fd)
    try:
        for part in parts:
            try:
                os.mkdir(part, mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        return parent
    except BaseException:
        os.close(parent)
        raise


def _write_file_nofollow(root_fd: int, rel_path: str, data: bytes) -> None:
    *dirs, filename = rel_path.split('/')
    parent = _ensure_dir_nofollow(root_fd, dirs)
    try:
        fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
    finally:
        os.close(parent)


def _run_git_raw(git_dir: Path, args: list[str]) -> bytes:
    cmd = [
        'git',
        '-c', 'core.hooksPath=/dev/null',
        '-c', 'core.fsmonitor=false',
        '-c', 'protocol.file.allow=never',
        '-c', 'core.symlinks=false',
        '-c', 'core.quotepath=false',
        '-c', 'core.autocrlf=false',
        '--git-dir', str(git_dir),
        *args,
    ]
    completed = subprocess.run(
        cmd, env=_sanitized_git_env(), stdin=subprocess.DEVNULL,
        capture_output=True, timeout=20, check=False,
    )
    if completed.returncode != 0:
        raise DependencyWorkflowError('DEPENDENCY_GIT_OBJECT_INVALID')
    return completed.stdout


def _verify_commit_exists(git_dir: Path, workspace: Path, commit_sha: str) -> None:
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    obj_type = _run_git_core(git_resolved, ws_resolved, ['cat-file', '-t', commit_sha], check=False)
    if obj_type.returncode != 0 or obj_type.stdout.strip() != 'commit':
        raise DependencyWorkflowError('DEPENDENCY_COMMIT_NOT_FOUND')
    resolved = _run_git_core(git_resolved, ws_resolved, ['rev-parse', '--verify', f'{commit_sha}^{{commit}}'], check=False)
    if resolved.returncode != 0 or resolved.stdout.strip() != commit_sha:
        raise DependencyWorkflowError('DEPENDENCY_COMMIT_NOT_FOUND')


def _materialize_commit_snapshot(
    git_dir: Path,
    workspace: Path,
    commit_sha: str,
    target_dir: Path,
) -> dict[str, bytes]:
    """Confirma worktree limpo e HEAD == commit, e materializa a árvore direto dos objetos Git."""
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    head = _run_git_core(git_resolved, ws_resolved, ['rev-parse', '--verify', 'HEAD'], check=False)
    if head.returncode != 0 or head.stdout.strip() != commit_sha:
        raise DependencyWorkflowError('DEPENDENCY_COMMIT_MISMATCH')
    scan_worktree_physical(ws_resolved)
    _verify_git_index_and_tree_modes(git_resolved, ws_resolved)
    status = _run_git_core(git_resolved, ws_resolved, ['status', '--porcelain=v1', '--untracked-files=all'])
    if status.stdout.strip():
        raise DependencyWorkflowError('DEPENDENCY_WORKTREE_DIRTY')

    raw_tree = _run_git_raw(git_resolved, ['ls-tree', '-r', '-z', '--full-name', commit_sha])
    entries = [item for item in raw_tree.split(b'\0') if item]
    if len(entries) > _MAX_COMMIT_FILES:
        raise DependencyWorkflowError('DEPENDENCY_COMMIT_LIMIT')

    folded: set[str] = set()
    dir_spelling: dict[str, str] = {}
    file_paths: set[str] = set()
    parsed: list[tuple[str, str]] = []
    for entry in entries:
        meta, sep, path_bytes = entry.partition(b'\t')
        if not sep:
            raise DependencyWorkflowError('DEPENDENCY_GIT_OBJECT_INVALID')
        meta_parts = meta.split(b' ')
        if len(meta_parts) != 3:
            raise DependencyWorkflowError('DEPENDENCY_GIT_OBJECT_INVALID')
        mode, obj_type, oid_bytes = meta_parts
        if mode not in (b'100644', b'100755') or obj_type != b'blob':
            raise DependencyWorkflowError('DEPENDENCY_GIT_MODE_FORBIDDEN')
        try:
            rel = path_bytes.decode('utf-8', errors='strict')
            oid = oid_bytes.decode('ascii', errors='strict')
        except UnicodeError as exc:
            raise DependencyWorkflowError('DEPENDENCY_GIT_PATH_INVALID') from exc
        safe_path(rel)
        if _is_forbidden_shadow_relpath(rel):
            raise DependencyWorkflowError('DEPENDENCY_GIT_PATH_FORBIDDEN')
        key = rel.casefold()
        if key in folded or key in dir_spelling:
            raise DependencyWorkflowError('DEPENDENCY_GIT_PATH_COLLISION')
        parts = rel.split('/')
        for idx in range(1, len(parts)):
            prefix = '/'.join(parts[:idx])
            pkey = prefix.casefold()
            if pkey in file_paths or (pkey in dir_spelling and dir_spelling[pkey] != prefix):
                raise DependencyWorkflowError('DEPENDENCY_GIT_PATH_COLLISION')
            dir_spelling[pkey] = prefix
        folded.add(key)
        file_paths.add(key)
        parsed.append((rel, oid))

    blobs: dict[str, bytes] = {}
    total = 0
    root_fd = os.open(target_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for rel, oid in sorted(parsed):
            size_raw = _run_git_raw(git_resolved, ['cat-file', '-s', oid]).strip()
            try:
                blob_size = int(size_raw.decode('ascii'))
            except (UnicodeError, ValueError) as exc:
                raise DependencyWorkflowError('DEPENDENCY_GIT_OBJECT_INVALID') from exc
            if blob_size < 0 or total + blob_size > _MAX_COMMIT_BYTES:
                raise DependencyWorkflowError('DEPENDENCY_COMMIT_LIMIT')
            data = _run_git_raw(git_resolved, ['cat-file', 'blob', oid])
            if len(data) != blob_size:
                raise DependencyWorkflowError('DEPENDENCY_GIT_OBJECT_INVALID')
            total += len(data)
            _write_file_nofollow(root_fd, rel, data)
            blobs[rel] = data
    finally:
        os.close(root_fd)
    return blobs


def _parse_commit_manifest(blobs: dict[str, bytes], requirements_path: str, profile):
    if requirements_path not in blobs:
        raise DependencyWorkflowError('DEPENDENCY_MANIFEST_MISSING')
    try:
        text = blobs[requirements_path].decode('utf-8', errors='strict')
    except UnicodeError as exc:
        raise DependencyPolicyError(
            'O arquivo de dependências não é UTF-8 válido.',
            reason_code='INVALID_MANIFEST_ENCODING',
        ) from exc
    return parse_requirements_text(text, profile=profile)


def _resolve_pinned_images(runtime: RuntimeManager, developer_adapter: str):
    if developer_adapter == 'pi':
        dev_manifest = runtime.load_manifest()
    elif developer_adapter == 'opencode':
        dev_manifest = runtime.load_opencode_manifest()
    else:
        raise DependencyWorkflowError('INVALID_DEPENDENCY_CONTRACT')
    art_manifest = runtime.load_artifact_manifest()
    return dev_manifest, art_manifest


def _extract_wheels_to_purelib(streams: dict[str, object], lockfile, purelib_dir: Path) -> list[dict]:
    """Extrai somente membros purelib validados via streaming de descritores CAS abertos."""
    root_fd = os.open(purelib_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    seen_folded: set[str] = set()
    total_bytes = 0
    extracted: list[dict] = []
    try:
        for pkg in lockfile.packages:
            stream = streams[pkg.sha256]
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    rel = safe_path(info.orig_filename)
                    key = rel.casefold()
                    if key in seen_folded:
                        raise DependencyWorkflowError('DEPENDENCY_PROJECTION_COLLISION')
                    seen_folded.add(key)
                    _payload_layout(stream, info)
                    *dirs, filename = rel.split('/')
                    parent = _ensure_dir_nofollow(root_fd, dirs)
                    try:
                        fd = os.open(
                            filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent,
                        )
                        size = 0
                        crc = 0
                        head = bytearray()
                        hashed = hashlib.sha256()
                        with os.fdopen(fd, 'wb') as out:
                            for chunk in _decompress(stream, info):
                                size += len(chunk)
                                total_bytes += len(chunk)
                                if size > info.file_size or total_bytes > 256 * MIB:
                                    raise DependencyWorkflowError('DEPENDENCY_PROJECTION_LIMIT')
                                crc = zlib.crc32(chunk, crc)
                                hashed.update(chunk)
                                if len(head) < 8:
                                    head.extend(chunk[:8 - len(head)])
                                out.write(chunk)
                        if size != info.file_size or crc != info.CRC or head.startswith(NATIVE_MAGIC):
                            raise DependencyWorkflowError('DEPENDENCY_PROJECTION_INVALID')
                        extracted.append({
                            'path': f'purelib/{rel}', 'size_bytes': size, 'sha256': hashed.hexdigest(),
                        })
                    finally:
                        os.close(parent)
    finally:
        os.close(root_fd)
    return sorted(extracted, key=lambda item: item['path'])


def _compute_expected_purelib_inventory(streams: dict[str, object], lockfile) -> list[dict]:
    """Recalcula o inventário purelib esperado diretamente a partir dos streams CAS abertos."""
    seen_folded: set[str] = set()
    total_bytes = 0
    expected: list[dict] = []
    for pkg in lockfile.packages:
        stream = streams[pkg.sha256]
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                rel = safe_path(info.orig_filename)
                key = rel.casefold()
                if key in seen_folded:
                    raise DependencyWorkflowError('DEPENDENCY_PROJECTION_COLLISION')
                seen_folded.add(key)
                _payload_layout(stream, info)
                size = 0
                crc = 0
                head = bytearray()
                hashed = hashlib.sha256()
                for chunk in _decompress(stream, info):
                    size += len(chunk)
                    total_bytes += len(chunk)
                    if size > info.file_size or total_bytes > 256 * MIB:
                        raise DependencyWorkflowError('DEPENDENCY_PROJECTION_LIMIT')
                    crc = zlib.crc32(chunk, crc)
                    hashed.update(chunk)
                    if len(head) < 8:
                        head.extend(chunk[:8 - len(head)])
                if size != info.file_size or crc != info.CRC or head.startswith(NATIVE_MAGIC):
                    raise DependencyWorkflowError('DEPENDENCY_PROJECTION_INVALID')
                expected.append({
                    'path': f'purelib/{rel}', 'size_bytes': size, 'sha256': hashed.hexdigest(),
                })
    return sorted(expected, key=lambda item: item['path'])


def _materialize_projection(
    trust_store: TrustStore,
    manifest,
    lockfile,
    profile,
    target_python_version: str,
    protected: frozenset[str],
) -> str:
    """Revalida blobs CAS + grafo de fechamento e publica projeção imutável."""
    with tempfile.TemporaryDirectory(prefix='udh-proj-stage-') as tmp, ExitStack() as stack:
        stage_root = Path(tmp)
        purelib = stage_root / 'purelib'
        purelib.mkdir(mode=0o700)
        streams = {}
        for pkg in lockfile.packages:
            streams[pkg.sha256] = stack.enter_context(
                trust_store.open_dependency_package(pkg.sha256, pkg.size_bytes),
            )
        if lockfile.packages:
            try:
                _verify_closure(manifest, lockfile, streams, target_python_version, protected)
            except (WheelIncompatible, NoSolution) as exc:
                raise DependencyWorkflowError('DEPENDENCY_PROJECTION_INVALID') from exc
            _extract_wheels_to_purelib(streams, lockfile, purelib)
        projection_sha = trust_store.publish_dependency_tree(
            'projections',
            {
                'schema_version': 1,
                'lockfile_sha256': lockfile.lockfile_sha256,
                'policy_sha256': profile.policy_sha256,
                'target_python_version': target_python_version,
            },
            stage_root,
        )
    tree, payload = trust_store.verify_dependency_tree('projections', projection_sha)
    if (payload.get('lockfile_sha256') != lockfile.lockfile_sha256
            or payload.get('policy_sha256') != profile.policy_sha256
            or payload.get('target_python_version') != target_python_version
            or not (tree / 'purelib').is_dir()):
        raise DependencyWorkflowError('DEPENDENCY_PROJECTION_INVALID')
    return projection_sha


def _verify_decision_evidence_and_projection(
    trust_store: TrustStore,
    decision_row,
    *,
    require_allow: bool = True,
    verify_cas: bool = True,
):
    profile, manifest, lock = decode_decision(decision_row)
    ev = trust_store.read_dependency_evidence(
        decision_row['run_id'], 'decision', decision_row['evidence_ref'], decision_row['evidence_sha256'],
    )
    if (type(ev) is not dict or ev.get('schema_version') != 1
            or ev.get('run_id') != decision_row['run_id']
            or ev.get('run_revision') != decision_row['run_revision']
            or ev.get('attempt_id') != decision_row['attempt_id']
            or ev.get('spec_generation_sha256') != decision_row['spec_generation_sha256']
            or ev.get('build_contract_sha256') != decision_row['build_contract_sha256']
            or ev.get('manifest_sha256') != decision_row['manifest_sha256']
            or ev.get('profile_policy_sha256') != decision_row['profile_policy_sha256']
            or ev.get('route_policy_sha256') != decision_row['route_policy_sha256']
            or ev.get('lockfile_sha256') != decision_row['lockfile_sha256']
            or ev.get('verdict') != decision_row['verdict']
            or ev.get('reason_code') != decision_row['reason_code']
            or ev.get('effective_mode') != decision_row['effective_mode']
            or ev.get('requested_mode') != decision_row['requested_mode']
            or ev.get('mode_elevated') != bool(decision_row['mode_elevated'])
            or ev.get('developer_image_digest') != decision_row['developer_image_digest']
            or ev.get('artifact_image_digest') != decision_row['artifact_image_digest']
            or ev.get('provision_image_digest') != decision_row['provision_image_digest']
            or ev.get('target_python_version') != decision_row['target_python_version']
            or ev.get('projection_sha256') != decision_row['projection_sha256']):
        raise TamperingError('DEPENDENCY_DECISION_EVIDENCE_MISMATCH')
    if require_allow and decision_row['verdict'] != 'ALLOW':
        raise DependencyWorkflowError('DEPENDENCY_DECISION_NOT_ALLOW')
    projection_tree = None
    proj_payload = None
    if decision_row['verdict'] == 'ALLOW':
        projection_tree, proj_payload = trust_store.verify_dependency_tree(
            'projections', decision_row['projection_sha256'],
        )
        if (proj_payload.get('schema_version') != 1
                or proj_payload.get('lockfile_sha256') != decision_row['lockfile_sha256']
                or proj_payload.get('policy_sha256') != decision_row['profile_policy_sha256']
                or proj_payload.get('target_python_version') != decision_row['target_python_version']):
            raise TamperingError('DEPENDENCY_PROJECTION_MISMATCH')
        purelib_fd = os.open(
            projection_tree / 'purelib', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )
        try:
            if stat.S_IMODE(os.fstat(purelib_fd).st_mode) != 0o555:
                raise TamperingError('DEPENDENCY_PROJECTION_INVALID')
        finally:
            os.close(purelib_fd)
        if verify_cas and lock is not None:
            protected = frozenset(
                name.casefold().removesuffix('.py')
                for name in FORBIDDEN_SHADOW_NAMES | frozenset(sys.stdlib_module_names)
            )
            with ExitStack() as stack:
                streams = {
                    pkg.sha256: stack.enter_context(
                        trust_store.open_dependency_package(pkg.sha256, pkg.size_bytes),
                    )
                    for pkg in lock.packages
                }
                if lock.packages:
                    try:
                        _verify_closure(
                            manifest, lock, streams, decision_row['target_python_version'], protected,
                        )
                    except (WheelIncompatible, NoSolution) as exc:
                        raise TamperingError('DEPENDENCY_CLOSURE_INVALID') from exc
                    expected_files = _compute_expected_purelib_inventory(streams, lock)
                else:
                    expected_files = []
                if proj_payload.get('files') != expected_files:
                    raise TamperingError('DEPENDENCY_PROJECTION_CONTENT_MISMATCH')
    return profile, manifest, lock, ev, projection_tree, proj_payload


def _map_provision_error(exc: Exception) -> tuple[str, bool]:
    """Classifica falha de T2/T3: (reason_code, is_deterministic_deny)."""
    code = getattr(exc, 'reason_code', None) or getattr(exc, 'reason', None) or str(exc)
    if code == 'NO_SUPPORTED_PACKAGE_SOLUTION':
        return code, True
    if code in ('PROVISION_TIMEOUT', 'PACKAGE_REQUEST_TIMEOUT', 'UPSTREAM_TIMEOUT'):
        return 'UPSTREAM_TIMEOUT', False
    if code in (
        'PROVISION_PODMAN_UNAVAILABLE', 'PROVISION_LIFECYCLE_FAILED',
        'PROVISION_CREATE_FAILED', 'PROVISION_START_FAILED', 'PROVISION_INSPECT_FAILED',
        'PROVISION_INSPECT_MISMATCH', 'PROVISION_PROCESS_MISMATCH', 'PROVISION_CGROUP_UNVERIFIED',
        'PROVISION_MOUNT_UNVERIFIED', 'PACKAGE_INFRA_ERROR', 'PACKAGE_UPSTREAM_UNAVAILABLE',
        'PACKAGE_ORIGIN_UNAVAILABLE', 'PROVISION_STAGING_IO', 'RUNTIME_INFRA_ERROR',
    ):
        return 'RUNTIME_INFRA_ERROR', False
    return 'RUNTIME_INFRA_ERROR', False


def _format_decision_view(row, evidence: dict | None, *, user_mode: str) -> dict:
    view = {
        'decision_id': row['decision_id'],
        'run_id': row['run_id'],
        'run_revision': row['run_revision'],
        'attempt_id': row['attempt_id'],
        'spec_generation_sha256': row['spec_generation_sha256'],
        'build_contract_sha256': row['build_contract_sha256'],
        'stack_profile': row['stack_profile'],
        'profile_policy_sha256': row['profile_policy_sha256'],
        'route_policy_sha256': row['route_policy_sha256'],
        'manifest_sha256': row['manifest_sha256'],
        'lockfile_sha256': row['lockfile_sha256'],
        'baseline_decision_id': row['baseline_decision_id'],
        'user_mode': row['user_mode'],
        'requested_mode': row['requested_mode'],
        'effective_mode': row['effective_mode'],
        'mode_elevated': bool(row['mode_elevated']),
        'elevation_reason_code': row['elevation_reason_code'],
        'verdict': row['verdict'],
        'reason_code': row['reason_code'],
        'target_python_version': row['target_python_version'],
        'developer_image_digest': row['developer_image_digest'],
        'artifact_image_digest': row['artifact_image_digest'],
        'provision_image_digest': row['provision_image_digest'],
        'projection_sha256': row['projection_sha256'],
        'evidence_ref': row['evidence_ref'],
        'evidence_sha256': row['evidence_sha256'],
        'created_at': row['created_at'],
        'expose_package_list': user_mode == 'advanced',
    }
    if evidence is not None:
        view['applied_script_exceptions'] = evidence.get('applied_script_exceptions', [])
        if evidence.get('explanation') is not None:
            view['explanation'] = evidence['explanation']
        if user_mode == 'advanced':
            view['packages'] = evidence.get('packages', [])
    return view


def _format_operation_view(row, evidence: dict | None = None) -> dict:
    view = {
        'run_id': row['run_id'],
        'run_revision': row['run_revision'],
        'request_id': row['request_id'],
        'attempt_id': row['attempt_id'],
        'prepare_ordinal': row['prepare_ordinal'],
        'phase': row['phase'],
        'record_type': row['record_type'],
        'container_name': row['container_name'],
        'container_id': row['container_id'],
        'commit_sha': row['commit_sha'],
        'decision_id': row['decision_id'],
        'baseline_decision_id': row['baseline_decision_id'],
        'artifact_digest': row['artifact_digest'],
        'image_digest': row['image_digest'],
        'projection_sha256': row['projection_sha256'],
        'verdict': row['verdict'],
        'reason_code': row['reason_code'],
        'reconcile_request_id': row['reconcile_request_id'],
        'evidence_ref': row['evidence_ref'],
        'evidence_sha256': row['evidence_sha256'],
        'created_at': row['created_at'],
    }
    if evidence is not None and 'cleanup_verified' in evidence:
        view['cleanup_verified'] = evidence['cleanup_verified']
    return view


def _verify_current_generation(db, version: int, run, expected_generation: str) -> dict:
    bound = TicketStore.bound_contract(db, version, run, require_current=True)
    if bound is None:
        raise ConflictError('DEPENDENCY_RUN_NOT_MANAGED')
    binding = TicketStore._binding(db, run.run_id)
    if binding is None or digest({k: binding[k] for k in GENERATION_FIELDS}) != expected_generation:
        raise ConflictError('DEPENDENCY_GENERATION_CHANGED')
    return bound


def _check_new_run_no_legacy_history(db, run) -> None:
    if run.state != 'PENDING' or run.revision != 0 or run.mode is None:
        raise ConflictError('DEPENDENCY_OPT_IN_REQUIRES_NEW_PENDING_RUN')
    if len(run.events) != 1 or run.events[0].operation != 'CREATE_RUN' or run.events[0].revision != 0:
        raise ConflictError('DEPENDENCY_OPT_IN_REQUIRES_NEW_PENDING_RUN')
    if run.evidence_refs or run.checkpoints:
        raise ConflictError('DEPENDENCY_OPT_IN_LEGACY_HISTORY_FORBIDDEN')
    for query in (
        'SELECT 1 FROM ticket_execution_attempts WHERE run_id = ? LIMIT 1',
        'SELECT 1 FROM managed_ticket_acceptances WHERE run_id = ? LIMIT 1',
        'SELECT 1 FROM plan_integration_runs WHERE integration_run_id = ? LIMIT 1',
        'SELECT 1 FROM protected_apps WHERE run_id = ? LIMIT 1',
        'SELECT 1 FROM delivery_records WHERE run_id = ? LIMIT 1',
    ):
        if db.execute(query, (run.run_id,)).fetchone() is not None:
            raise ConflictError('DEPENDENCY_OPT_IN_LEGACY_HISTORY_FORBIDDEN')


def register_dependency_build_contract(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    target_commit_sha: str,
    requirements_path: str,
    build_entrypoint: str,
    artifact_entrypoint: str,
    stack_profile: str,
    user_mode: str,
    developer_adapter: str,
    git_dir: Path | str,
    workspace: Path | str,
    actor_route: str = 'OPERATOR_LOCAL',
    clock=None,
) -> dict:
    if actor_route != 'OPERATOR_LOCAL':
        raise AuthorizationError('DEPENDENCY_OPERATOR_LOCAL_REQUIRED')
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    contract = validate_contract({
        'target_commit_sha': target_commit_sha,
        'requirements_path': requirements_path,
        'build_entrypoint': build_entrypoint,
        'artifact_entrypoint': artifact_entrypoint,
        'stack_profile': stack_profile,
        'user_mode': user_mode,
        'developer_adapter': developer_adapter,
    })
    _verify_commit_exists(Path(git_dir), Path(workspace), contract['target_commit_sha'])
    contract_json = canonical(contract)
    contract_sha = digest(contract)
    req_sha = request_digest('REGISTER', run_id, expected_revision, contract_sha, contract)

    with run_lock(store.path, run_id):
        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                version = _require_v13(store, db)
                existing = query_replay(db, request_id, req_sha, 'contract')
                if existing is not None:
                    if existing['run_id'] != run_id:
                        raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                    saved_contract = decode_payload(existing['build_contract_json'], existing['build_contract_sha256'])
                    db.commit()
                    return {
                        'run_id': existing['run_id'],
                        'run_revision': existing['run_revision'],
                        'request_id': existing['request_id'],
                        'spec_generation_sha256': existing['spec_generation_sha256'],
                        'build_contract_sha256': existing['build_contract_sha256'],
                        'build_contract': saved_contract,
                        'created_at': existing['created_at'],
                    }
                if contract_row(db, run_id) is not None:
                    raise ConflictError('DEPENDENCY_CONTRACT_ALREADY_REGISTERED')
                if expected_revision != 0:
                    raise ConflictError('DEPENDENCY_OPT_IN_REQUIRES_NEW_PENDING_RUN')
                run = store._load_v4(db, run_id)
                _check_new_run_no_legacy_history(db, run)
                bound = TicketStore.bound_contract(db, version, run, require_current=True)
                if bound is None:
                    raise ConflictError('DEPENDENCY_RUN_NOT_MANAGED')
                binding = TicketStore._binding(db, run_id)
                generation = digest({key: binding[key] for key in GENERATION_FIELDS})
                created_at = _utc_now(clock)
                insert(db, 'run_dependency_contracts', {
                    'run_id': run_id,
                    'run_revision': 0,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'spec_generation_sha256': generation,
                    'build_contract_sha256': contract_sha,
                    'build_contract_json': contract_json,
                    'created_at': created_at,
                })
                db.commit()
                return {
                    'run_id': run_id,
                    'run_revision': 0,
                    'request_id': request_id,
                    'spec_generation_sha256': generation,
                    'build_contract_sha256': contract_sha,
                    'build_contract': contract,
                    'created_at': created_at,
                }
            except BaseException:
                db.rollback()
                raise


def record_dependency_script_approval(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    name: str,
    version: str,
    sha256: str,
    reason: str,
    actor_route: str = 'OPERATOR_LOCAL',
    clock=None,
) -> dict:
    if actor_route != 'OPERATOR_LOCAL':
        raise AuthorizationError('DEPENDENCY_OPERATOR_LOCAL_REQUIRED')
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    approved_at = _utc_now(clock)
    approval = ScriptExceptionApproval(
        name=name,
        version=version,
        sha256=sha256,
        source='advanced_user_decision',
        actor_route='OPERATOR_LOCAL',
        reason=reason,
        approved_at=approved_at,
    )
    inputs = {
        'name': approval.name,
        'version': approval.version,
        'sha256': approval.sha256,
        'reason': approval.reason,
    }

    with run_lock(store.path, run_id):
        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                schema_ver = _require_v13(store, db)
                c_row = contract_row(db, run_id)
                if c_row is None:
                    raise DependencyWorkflowError('DEPENDENCY_CONTRACT_MISSING')
                contract = validate_contract(decode_payload(c_row['build_contract_json'], c_row['build_contract_sha256']))
                if contract['user_mode'] != 'advanced':
                    raise DependencyPolicyError(
                        'Exceções locais de script de instalação são proibidas no modo iniciante (B2.5(d)(e)).',
                        reason_code='BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN',
                    )
                req_sha = request_digest('APPROVE', run_id, expected_revision, c_row['build_contract_sha256'], inputs)
                existing = query_replay(db, request_id, req_sha, 'approval')
                if existing is not None:
                    if existing['run_id'] != run_id:
                        raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                    db.commit()
                    return {
                        'run_id': existing['run_id'],
                        'run_revision': existing['run_revision'],
                        'request_id': existing['request_id'],
                        'name': existing['name'],
                        'version': existing['version'],
                        'sha256': existing['sha256'],
                        'source': existing['source'],
                        'actor_route': existing['actor_route'],
                        'reason': existing['reason'],
                        'approved_at': existing['approved_at'],
                        'recorded_only': True,
                        'applied': False,
                    }
                run = store._load_v4(db, run_id)
                if run.revision != expected_revision or run.state not in ('PENDING', 'IN_PROGRESS') or run.has_unknown_pendencies:
                    raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
                if query_pending_operation(db, run_id) is not None:
                    raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
                _verify_current_generation(db, schema_ver, run, c_row['spec_generation_sha256'])
                dup = db.execute(
                    '''SELECT 1 FROM dependency_script_approvals
                       WHERE run_id = ? AND run_revision = ? AND name = ? AND version = ? AND sha256 = ?''',
                    (run_id, expected_revision, approval.name, approval.version, approval.sha256),
                ).fetchone()
                if dup is not None:
                    raise DependencyWorkflowError('DUPLICATE_SCRIPT_EXCEPTION')
                insert(db, 'dependency_script_approvals', {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'name': approval.name,
                    'version': approval.version,
                    'sha256': approval.sha256,
                    'source': approval.source,
                    'actor_route': approval.actor_route,
                    'reason': approval.reason,
                    'approved_at': approved_at,
                })
                db.commit()
                return {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'name': approval.name,
                    'version': approval.version,
                    'sha256': approval.sha256,
                    'source': approval.source,
                    'actor_route': approval.actor_route,
                    'reason': approval.reason,
                    'approved_at': approved_at,
                    'recorded_only': True,
                    'applied': False,
                }
            except BaseException:
                db.rollback()
                raise


def _load_replay_prepare(db, finished_row, trust_store: TrustStore, user_mode: str) -> dict:
    fin_ev = trust_store.read_dependency_evidence(
        finished_row['run_id'], 'finished', finished_row['evidence_ref'], finished_row['evidence_sha256'],
    )
    decision_view = None
    if finished_row['decision_id'] is not None:
        d_row = db.execute(
            'SELECT * FROM run_dependency_decisions WHERE decision_id = ?', (finished_row['decision_id'],),
        ).fetchone()
        if d_row is None:
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        _, _, _, dec_ev, _, _ = _verify_decision_evidence_and_projection(
            trust_store, d_row, require_allow=False, verify_cas=False,
        )
        decision_view = _format_decision_view(d_row, dec_ev, user_mode=user_mode)
    return {
        'replayed': True,
        'operation': _format_operation_view(finished_row, fin_ev),
        'decision': decision_view,
    }


def _select_baseline_id(store, db, run_id: str, generation: str, profile) -> int | None:
    for row in query_baseline_decisions(db, run_id, generation, profile):
        other_run = store._load_v4(db, row['run_id'])
        if not other_run.has_unknown_pendencies:
            return row['decision_id']
    return None


def prepare_run_dependencies(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    git_dir: Path | str,
    workspace: Path | str,
    trust_store: TrustStore,
    runtime: RuntimeManager | None = None,
    mediator: PackageMediator | None = None,
    retry_of_attempt_id: str | None = None,
    clock=None,
) -> dict:
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    trust_store = _require_trust_store(trust_store)
    if mediator is not None and mediator.trust_store.root.resolve() != trust_store.root.resolve():
        raise DependencyWorkflowError('DEPENDENCY_TRUST_STORE_MISMATCH')
    if retry_of_attempt_id is not None:
        retry_of_attempt_id = require_canonical_uuid(retry_of_attempt_id, 'retry_of_attempt_id')
    rt = runtime if runtime is not None else RuntimeManager()
    req_inputs = {'retry_of_attempt_id': retry_of_attempt_id}

    with run_lock(store.path, run_id) as lock_fd:
        # Passo 1: leitura do contrato e checagem de replay/pré-condições antes de tocar Git ou Podman.
        with store._connection('ro') as db:
            db.execute('BEGIN')
            schema_ver = _require_v13(store, db)
            c_row = contract_row(db, run_id)
            if c_row is None:
                raise DependencyWorkflowError('DEPENDENCY_CONTRACT_MISSING')
            contract = validate_contract(decode_payload(c_row['build_contract_json'], c_row['build_contract_sha256']))
            contract_sha = c_row['build_contract_sha256']
            generation = c_row['spec_generation_sha256']
            req_sha = request_digest('PREPARE', run_id, expected_revision, contract_sha, req_inputs)
            replayed = query_replay(db, request_id, req_sha, 'operation')
            if replayed is not None:
                if replayed['run_id'] != run_id:
                    raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                return _load_replay_prepare(db, replayed, trust_store, contract['user_mode'])
            run = store._load_v4(db, run_id)
            if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
            if query_pending_operation(db, run_id) is not None:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
            _verify_current_generation(db, schema_ver, run, generation)
            profile = get_builtin_dependency_profile(contract['stack_profile'])

        # Passo 2: materializar commit Git em staging privado e validar manifesto via T1.
        with tempfile.TemporaryDirectory(prefix='udh-prepare-commit-') as commit_tmp:
            blobs = _materialize_commit_snapshot(
                Path(git_dir), Path(workspace), contract['target_commit_sha'], Path(commit_tmp),
            )
            manifest = _parse_commit_manifest(blobs, contract['requirements_path'], profile)

        has_external = bool(manifest.dependencies)
        dev_manifest, art_manifest = _resolve_pinned_images(rt, contract['developer_adapter'])
        dev_digest = _strip_sha256(dev_manifest.image_digest)
        art_digest = _strip_sha256(art_manifest.image_digest)
        provision_manifest = rt.load_provision_manifest() if has_external else None
        prov_digest = _strip_sha256(provision_manifest.image_digest) if provision_manifest is not None else None

        attempt_id = str(uuid.uuid4())
        container_name = dependency_container_name('PREPARE', run_id, attempt_id) if has_external else None
        op_image_digest = prov_digest if has_external else None
        boot_id, pid, start_ticks = current_supervisor_identity()

        # Passo 3: BEGIN IMMEDIATE para reservar orçamento/ordinal, congelar baseline e persistir STARTED.
        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                schema_ver = _require_v13(store, db)
                replayed = query_replay(db, request_id, req_sha, 'operation')
                if replayed is not None:
                    if replayed['run_id'] != run_id:
                        raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                    result = _load_replay_prepare(db, replayed, trust_store, contract['user_mode'])
                    db.commit()
                    return result
                run = store._load_v4(db, run_id)
                if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                    raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
                if query_pending_operation(db, run_id) is not None:
                    raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
                _verify_current_generation(db, schema_ver, run, generation)
                prior_starts = db.execute(
                    '''SELECT * FROM run_dependency_operations
                       WHERE run_id = ? AND phase = 'PREPARE' AND record_type = 'STARTED'
                       ORDER BY prepare_ordinal''',
                    (run_id,),
                ).fetchall()
                now_str = _utc_now(clock)
                now_dt = _parse_utc(now_str)
                if len(prior_starts) == 0:
                    if retry_of_attempt_id is not None:
                        raise DependencyWorkflowError('DEPENDENCY_RETRY_INVALID')
                    prepare_ordinal = 1
                elif len(prior_starts) == 1:
                    first = prior_starts[0]
                    if retry_of_attempt_id != first['attempt_id']:
                        raise DependencyWorkflowError('DEPENDENCY_RETRY_REQUIRED')
                    first_fin = db.execute(
                        '''SELECT * FROM run_dependency_operations
                           WHERE attempt_id = ? AND record_type = 'FINISHED' ''',
                        (first['attempt_id'],),
                    ).fetchone()
                    if first_fin is None:
                        raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
                    stale_revision = first_fin['decision_id'] is not None and first_fin['run_revision'] < run.revision
                    transient_error = (
                        first_fin['verdict'] == 'ERROR'
                        and first_fin['reason_code'] in _TRANSIENT_PREPARE_REASONS
                    )
                    if not (stale_revision or transient_error):
                        raise DependencyWorkflowError('DEPENDENCY_RETRY_NOT_ELIGIBLE')
                    if first['container_name'] is not None:
                        elapsed = (now_dt - _parse_utc(first_fin['created_at'])).total_seconds()
                        if elapsed < RETRY_COOLDOWN_SECONDS:
                            raise DependencyWorkflowError('DEPENDENCY_RETRY_COOLDOWN')
                    prepare_ordinal = 2
                else:
                    raise _make_workflow_error('DEPENDENCY_RETRY_EXHAUSTED', _retry_exhausted_card())

                baseline_id = _select_baseline_id(store, db, run_id, generation, profile)
                approvals_rows = db.execute(
                    '''SELECT * FROM dependency_script_approvals
                       WHERE run_id = ? AND run_revision = ? ORDER BY name, version, sha256''',
                    (run_id, expected_revision),
                ).fetchall()
                approvals = tuple(
                    ScriptExceptionApproval(
                        name=r['name'], version=r['version'], sha256=r['sha256'],
                        source=r['source'], actor_route=r['actor_route'],
                        reason=r['reason'], approved_at=r['approved_at'],
                    )
                    for r in approvals_rows
                )
                started_payload = {
                    'schema_version': 1,
                    'record_type': 'STARTED',
                    'phase': 'PREPARE',
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': prepare_ordinal,
                    'spec_generation_sha256': generation,
                    'build_contract_sha256': contract_sha,
                    'commit_sha': contract['target_commit_sha'],
                    'manifest_sha256': manifest.manifest_sha256,
                    'baseline_decision_id': baseline_id,
                    'container_name': container_name,
                    'image_digest': op_image_digest,
                    'supervisor': {'boot_id': boot_id, 'pid': pid, 'process_start_ticks': start_ticks},
                    'created_at': now_str,
                }
                start_ref, start_sha = trust_store.save_dependency_evidence(run_id, 'started', started_payload)
                insert(db, 'run_dependency_operations', {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': prepare_ordinal,
                    'phase': 'PREPARE',
                    'record_type': 'STARTED',
                    'container_name': container_name,
                    'container_id': None,
                    'boot_id': boot_id,
                    'pid': pid,
                    'process_start_ticks': start_ticks,
                    'commit_sha': contract['target_commit_sha'],
                    'decision_id': None,
                    'baseline_decision_id': baseline_id,
                    'artifact_digest': None,
                    'image_digest': op_image_digest,
                    'projection_sha256': None,
                    'verdict': None,
                    'reason_code': None,
                    'reconcile_request_id': None,
                    'reconcile_request_sha256': None,
                    'evidence_ref': start_ref,
                    'evidence_sha256': start_sha,
                    'created_at': now_str,
                })
                db.commit()
            except BaseException:
                db.rollback()
                raise

        # Passo 4: executar preparação (revalidando baseline, T3 se externo, T1).
        observed_container_id: str | None = None
        cleanup_verified = True
        route_policy_sha256: str | None = None
        target_python_version: str | None = None
        lockfile = None
        protected = frozenset(
            name.casefold().removesuffix('.py')
            for name in FORBIDDEN_SHADOW_NAMES | frozenset(sys.stdlib_module_names)
        )
        receipts = ()
        policy_decision = None
        projection_sha256: str | None = None
        terminal_verdict: str = 'ERROR'
        terminal_reason: str = 'RUNTIME_INFRA_ERROR'
        create_decision_row = False
        decision_verdict: str | None = None
        decision_reason: str | None = None
        decision_explanation: dict | None = None

        try:
            # Revalidar baseline congelado antes de avaliar.
            baseline_lockfile = None
            if baseline_id is not None:
                with store._connection('ro') as db:
                    b_row = db.execute(
                        'SELECT * FROM run_dependency_decisions WHERE decision_id = ?', (baseline_id,),
                    ).fetchone()
                    if b_row is None or b_row['run_id'] == run_id or b_row['verdict'] != 'ALLOW':
                        raise TamperingError('DEPENDENCY_BASELINE_INVALID')
                    if (b_row['spec_generation_sha256'] != generation
                            or b_row['stack_profile'] != profile.stack_profile
                            or b_row['profile_policy_sha256'] != profile.policy_sha256):
                        raise TamperingError('DEPENDENCY_BASELINE_INVALID')
                    has_build = db.execute(
                        '''SELECT 1 FROM run_dependency_operations
                           WHERE decision_id = ? AND phase = 'BUILD' AND verdict = 'PASS' ''',
                        (baseline_id,),
                    ).fetchone()
                    if has_build is None:
                        raise TamperingError('DEPENDENCY_BASELINE_INVALID')
                _, _, baseline_lockfile, _, _, _ = _verify_decision_evidence_and_projection(
                    trust_store, b_row, require_allow=True, verify_cas=True,
                )

            if not has_external:
                target_python_version, _ = rt.resolve_consumer_python(
                    dev_manifest.image_ref, art_manifest.image_ref, allow_cached=True,
                )
                lockfile = validate_lockfile(lock_payload(profile, []), profile=profile)
            else:
                target_python_version, measured_stdlib = rt.resolve_consumer_python(
                    dev_manifest.image_ref, art_manifest.image_ref, allow_cached=False,
                )
                if provision_manifest.python_version != target_python_version:
                    raise ProvisionError('PROVISION_TARGET_PYTHON_MISMATCH')
                protected = frozenset(
                    name.casefold().removesuffix('.py')
                    for name in FORBIDDEN_SHADOW_NAMES | (measured_stdlib or frozenset())
                )
                route = PackageRoutePolicy(profile)
                route_policy_sha256 = route.route_policy_sha256
                snapshot = {
                    'schema_version': 1,
                    'run_id': run_id,
                    'attempt_id': attempt_id,
                    'manifest_sha256': manifest.manifest_sha256,
                    'policy_sha256': profile.policy_sha256,
                    'route_policy_sha256': route_policy_sha256,
                    'target_python_version': target_python_version,
                    'manifest_payload': manifest.to_payload_dict(),
                    'profile_payload': profile.to_dict(),
                }
                active_mediator = mediator if mediator is not None else PackageMediator(trust_store)
                labels = dependency_container_labels('PREPARE', run_id, attempt_id)

                def on_created(container_id: str) -> None:
                    nonlocal observed_container_id
                    created_at_c = _utc_now(clock)
                    ev_c = {
                        'schema_version': 1,
                        'record_type': 'CONTAINER_CREATED',
                        'phase': 'PREPARE',
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'attempt_id': attempt_id,
                        'prepare_ordinal': prepare_ordinal,
                        'container_name': container_name,
                        'container_id': container_id,
                        'image_digest': op_image_digest,
                        'created_at': created_at_c,
                    }
                    c_ref, c_sha = trust_store.save_dependency_evidence(run_id, 'container_created', ev_c)
                    with store._connection('rw') as db_c:
                        db_c.execute('BEGIN IMMEDIATE')
                        try:
                            insert(db_c, 'run_dependency_operations', {
                                'run_id': run_id,
                                'run_revision': expected_revision,
                                'request_id': request_id,
                                'request_sha256': req_sha,
                                'attempt_id': attempt_id,
                                'prepare_ordinal': prepare_ordinal,
                                'phase': 'PREPARE',
                                'record_type': 'CONTAINER_CREATED',
                                'container_name': container_name,
                                'container_id': container_id,
                                'boot_id': boot_id,
                                'pid': pid,
                                'process_start_ticks': start_ticks,
                                'commit_sha': contract['target_commit_sha'],
                                'decision_id': None,
                                'baseline_decision_id': baseline_id,
                                'artifact_digest': None,
                                'image_digest': op_image_digest,
                                'projection_sha256': None,
                                'verdict': None,
                                'reason_code': None,
                                'reconcile_request_id': None,
                                'reconcile_request_sha256': None,
                                'evidence_ref': c_ref,
                                'evidence_sha256': c_sha,
                                'created_at': created_at_c,
                            })
                            db_c.commit()
                        except BaseException:
                            db_c.rollback()
                            raise
                    observed_container_id = container_id

                def inspect_cb(link, stream, deadline, charge):
                    def bounded_charge(size):
                        if active_mediator.clock() >= deadline:
                            raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')
                        charge(size)

                    try:
                        inspected = inspect_wheel(
                            stream, name=link.name, filename=link.filename,
                            target_version=provision_manifest.python_version,
                            protected=protected, charge=bounded_charge,
                        )
                    except WheelIncompatible:
                        return ()
                    except NoSolution:
                        raise PackageMediatorError(429, 'PACKAGE_INSPECTION_LIMIT') from None
                    return tuple(name for name, _ in inspected.requirements)

                peer = ProvisionPeer()
                cleanup_verified = False
                with tempfile.TemporaryFile() as output, active_mediator.open_session(
                    run_id=run_id, attempt_id=attempt_id, policy=route, manifest=manifest,
                    uid=os.getuid(), gid=os.getgid(), peer_check=peer.matches, inspect_wheel=inspect_cb,
                ) as session:
                    try:
                        sealed = rt.run_provision(
                            manifest=provision_manifest,
                            snapshot=canonical_json(snapshot),
                            session=session,
                            peer=peer,
                            output=output,
                            container_name=container_name,
                            labels=labels,
                            lock_fd=lock_fd,
                            on_created=on_created,
                        )
                        cleanup_verified = True
                        output.seek(0)
                        lockfile, _, receipts = _ingest(
                            output, snapshot, profile, manifest, sealed, protected, trust_store,
                        )
                    except RuntimeIsolationError as exc:
                        session.revoke()
                        if str(exc) != 'PROVISION_CLEANUP_UNVERIFIED':
                            cleanup_verified = True
                        raise ProvisionError(str(exc)) from exc
                    except PackageMediatorError as exc:
                        session.revoke()
                        cleanup_verified = True
                        code = 'NO_SUPPORTED_PACKAGE_SOLUTION' if exc.status == 429 else exc.reason
                        raise ProvisionError(code) from exc
                    finally:
                        peer.close()

            # Avaliação determinística T1.
            policy_decision = evaluate_dependency_decision(
                profile=profile,
                requested_mode=run.mode,
                user_mode=contract['user_mode'],
                candidate_lockfile=lockfile,
                approved_baseline_lockfile=baseline_lockfile,
                advanced_script_exceptions=approvals,
            )
            create_decision_row = True
            decision_verdict = policy_decision.decision
            decision_reason = policy_decision.reason_code
            decision_explanation = dict(policy_decision.explanation) if policy_decision.explanation is not None else None
            if policy_decision.decision == 'ALLOW':
                terminal_verdict = 'PASS'
                terminal_reason = policy_decision.reason_code
            else:
                projection_sha256 = None
                terminal_verdict = 'FAIL'
                terminal_reason = policy_decision.reason_code

        except (ProvisionError, RuntimeIsolationError, PackageMediatorError) as exc:
            if not cleanup_verified:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
            mapped_reason, is_deny = _map_provision_error(exc)
            if is_deny:
                create_decision_row = True
                decision_verdict = 'DENY'
                decision_reason = mapped_reason
                decision_explanation = (
                    dict(exc.explanation) if getattr(exc, 'explanation', None) is not None else _no_solution_card()
                )
                lockfile = None
                projection_sha256 = None
                terminal_verdict = 'FAIL'
                terminal_reason = mapped_reason
            else:
                create_decision_row = False
                terminal_verdict = 'ERROR'
                terminal_reason = mapped_reason
        except DependencyPolicyError as exc:
            create_decision_row = True
            decision_verdict = 'DENY'
            decision_reason = exc.reason_code
            decision_explanation = dict(exc.explanation)
            lockfile = None
            projection_sha256 = None
            terminal_verdict = 'FAIL'
            terminal_reason = exc.reason_code
        except (TamperingError, DependencyWorkflowError) as exc:
            if not cleanup_verified:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
            create_decision_row = False
            terminal_verdict = 'ERROR'
            terminal_reason = getattr(exc, 'reason_code', None) or str(exc)

        if not cleanup_verified:
            raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')

        # Passo 5: commit atômico de decisão (publicando projeção só após binding_ok) + FINISHED.
        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                schema_ver = _require_v13(store, db)
                current_run = store._load_v4(db, run_id)
                binding_ok = True
                try:
                    if (current_run.state != 'IN_PROGRESS'
                            or current_run.revision != expected_revision
                            or current_run.has_unknown_pendencies):
                        binding_ok = False
                    else:
                        _verify_current_generation(db, schema_ver, current_run, generation)
                except CoreError:
                    binding_ok = False

                finished_at = _utc_now(clock)
                if not binding_ok:
                    create_decision_row = False
                    terminal_verdict = 'ERROR'
                    terminal_reason = 'DEPENDENCY_BINDING_CHANGED'
                    projection_sha256 = None
                elif create_decision_row and decision_verdict == 'ALLOW':
                    try:
                        projection_sha256 = _materialize_projection(
                            trust_store, manifest, lockfile, profile, target_python_version, protected,
                        )
                    except (CoreError, OSError) as exc:
                        create_decision_row = False
                        terminal_verdict = 'ERROR'
                        terminal_reason = getattr(exc, 'reason_code', None) or 'DEPENDENCY_PROJECTION_INVALID'
                        projection_sha256 = None

                decision_id: int | None = None
                decision_row_dict: dict | None = None
                decision_evidence_payload: dict | None = None
                if create_decision_row:
                    effective_mode = policy_decision.effective_mode if policy_decision is not None else run.mode
                    mode_elevated = bool(policy_decision.mode_elevated) if policy_decision is not None else False
                    elevation_reason = policy_decision.elevation_reason_code if policy_decision is not None else None
                    packages_ev = (
                        [dict(item) for item in policy_decision.packages_evidence]
                        if policy_decision is not None else []
                    )
                    applied_exc = (
                        [dict(item) for item in policy_decision.applied_script_exceptions]
                        if policy_decision is not None else []
                    )
                    receipts_ev = [
                        {
                            'name': r.name, 'filename': r.filename, 'registry': r.registry,
                            'sha256': r.sha256, 'size_bytes': r.size_bytes, 'audit_sequence': r.audit_sequence,
                        }
                        for r in receipts
                    ]
                    lockfile_json = canonical(lockfile.to_payload_dict()) if lockfile is not None else None
                    lockfile_sha = lockfile.lockfile_sha256 if lockfile is not None else None
                    decision_evidence_payload = {
                        'schema_version': 1,
                        'attempt_id': attempt_id,
                        'request_id': request_id,
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'spec_generation_sha256': generation,
                        'build_contract_sha256': contract_sha,
                        'commit_sha': contract['target_commit_sha'],
                        'stack_profile': profile.stack_profile,
                        'manifest_sha256': manifest.manifest_sha256,
                        'manifest_payload': manifest.to_payload_dict(),
                        'profile_policy_sha256': profile.policy_sha256,
                        'route_policy_sha256': route_policy_sha256,
                        'lockfile_sha256': lockfile_sha,
                        'lockfile_payload': lockfile.to_payload_dict() if lockfile is not None else None,
                        'target_python_version': target_python_version,
                        'developer_image_digest': dev_digest,
                        'artifact_image_digest': art_digest,
                        'provision_image_digest': prov_digest,
                        'receipts': receipts_ev,
                        'baseline_decision_id': baseline_id,
                        'user_mode': contract['user_mode'],
                        'requested_mode': run.mode,
                        'effective_mode': effective_mode,
                        'mode_elevated': mode_elevated,
                        'elevation_reason_code': elevation_reason,
                        'verdict': decision_verdict,
                        'reason_code': decision_reason,
                        'packages': packages_ev,
                        'applied_script_exceptions': applied_exc,
                        'projection_sha256': projection_sha256,
                        'explanation': decision_explanation,
                        'created_at': finished_at,
                    }
                    dec_ref, dec_sha = trust_store.save_dependency_evidence(
                        run_id, 'decision', decision_evidence_payload,
                    )
                    cursor = insert(db, 'run_dependency_decisions', {
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'attempt_id': attempt_id,
                        'spec_generation_sha256': generation,
                        'build_contract_sha256': contract_sha,
                        'stack_profile': profile.stack_profile,
                        'profile_policy_sha256': profile.policy_sha256,
                        'route_policy_sha256': route_policy_sha256,
                        'manifest_sha256': manifest.manifest_sha256,
                        'manifest_payload_json': canonical(manifest.to_payload_dict()),
                        'lockfile_sha256': lockfile_sha,
                        'lockfile_payload_json': lockfile_json,
                        'baseline_decision_id': baseline_id,
                        'user_mode': contract['user_mode'],
                        'requested_mode': run.mode,
                        'effective_mode': effective_mode,
                        'mode_elevated': 1 if mode_elevated else 0,
                        'elevation_reason_code': elevation_reason,
                        'verdict': decision_verdict,
                        'reason_code': decision_reason,
                        'target_python_version': target_python_version,
                        'developer_image_digest': dev_digest,
                        'artifact_image_digest': art_digest,
                        'provision_image_digest': prov_digest,
                        'projection_sha256': projection_sha256,
                        'evidence_ref': dec_ref,
                        'evidence_sha256': dec_sha,
                        'created_at': finished_at,
                    })
                    decision_id = cursor.lastrowid
                    decision_row_dict = dict(db.execute(
                        'SELECT * FROM run_dependency_decisions WHERE decision_id = ?', (decision_id,),
                    ).fetchone())

                fin_payload = {
                    'schema_version': 1,
                    'record_type': 'FINISHED',
                    'phase': 'PREPARE',
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': prepare_ordinal,
                    'commit_sha': contract['target_commit_sha'],
                    'decision_id': decision_id,
                    'baseline_decision_id': baseline_id,
                    'container_name': container_name,
                    'container_id': observed_container_id,
                    'image_digest': op_image_digest,
                    'projection_sha256': projection_sha256,
                    'verdict': terminal_verdict,
                    'reason_code': terminal_reason,
                    'cleanup_verified': cleanup_verified,
                    'created_at': finished_at,
                }
                fin_ref, fin_sha = trust_store.save_dependency_evidence(run_id, 'finished', fin_payload)
                insert(db, 'run_dependency_operations', {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': prepare_ordinal,
                    'phase': 'PREPARE',
                    'record_type': 'FINISHED',
                    'container_name': container_name,
                    'container_id': observed_container_id,
                    'boot_id': boot_id,
                    'pid': pid,
                    'process_start_ticks': start_ticks,
                    'commit_sha': contract['target_commit_sha'],
                    'decision_id': decision_id,
                    'baseline_decision_id': baseline_id,
                    'artifact_digest': None,
                    'image_digest': op_image_digest,
                    'projection_sha256': projection_sha256,
                    'verdict': terminal_verdict,
                    'reason_code': terminal_reason,
                    'reconcile_request_id': None,
                    'reconcile_request_sha256': None,
                    'evidence_ref': fin_ref,
                    'evidence_sha256': fin_sha,
                    'created_at': finished_at,
                })
                fin_row = dict(db.execute(
                    '''SELECT * FROM run_dependency_operations
                       WHERE attempt_id = ? AND record_type = 'FINISHED' ''',
                    (attempt_id,),
                ).fetchone())
                db.commit()
            except BaseException:
                db.rollback()
                raise

        if not binding_ok:
            raise ConflictError('DEPENDENCY_BINDING_CHANGED')

        return {
            'replayed': False,
            'operation': _format_operation_view(fin_row, fin_payload),
            'decision': (
                _format_decision_view(decision_row_dict, decision_evidence_payload, user_mode=contract['user_mode'])
                if decision_row_dict is not None else None
            ),
        }


def get_run_dependencies(store, run_id: str, *, trust_store: TrustStore | None = None) -> dict:
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    if trust_store is not None:
        _require_trust_store(trust_store)
    with store._connection('ro') as db:
        db.execute('BEGIN')
        _require_v13(store, db)
        run = store._load_v4(db, run_id)
        c_row = contract_row(db, run_id)
        if c_row is None:
            return {
                'run_id': run_id,
                'run_revision': run.revision,
                'opted_in': False,
                'contract': None,
                'script_approvals': [],
                'decisions': [],
                'operations': [],
                'pending_operation': None,
            }
        contract = validate_contract(decode_payload(c_row['build_contract_json'], c_row['build_contract_sha256']))
        user_mode = contract['user_mode']
        approvals = [
            {
                'run_revision': r['run_revision'], 'request_id': r['request_id'],
                'name': r['name'], 'version': r['version'], 'sha256': r['sha256'],
                'source': r['source'], 'actor_route': r['actor_route'],
                'reason': r['reason'], 'approved_at': r['approved_at'],
            }
            for r in db.execute(
                'SELECT * FROM dependency_script_approvals WHERE run_id = ? ORDER BY run_revision, name, version',
                (run_id,),
            ).fetchall()
        ]
        decisions = []
        for d_row in db.execute(
            'SELECT * FROM run_dependency_decisions WHERE run_id = ? ORDER BY decision_id', (run_id,),
        ).fetchall():
            dec_ev = None
            if trust_store is not None:
                _, _, _, dec_ev, _, _ = _verify_decision_evidence_and_projection(
                    trust_store, d_row, require_allow=False, verify_cas=False,
                )
            decisions.append(_format_decision_view(d_row, dec_ev, user_mode=user_mode))
        operations = []
        for o_row in db.execute(
            'SELECT * FROM run_dependency_operations WHERE run_id = ? ORDER BY rowid', (run_id,),
        ).fetchall():
            op_ev = None
            if trust_store is not None:
                op_ev = trust_store.read_dependency_evidence(
                    run_id, o_row['record_type'].lower(), o_row['evidence_ref'], o_row['evidence_sha256'],
                )
            operations.append(_format_operation_view(o_row, op_ev))
        pend = query_pending_operation(db, run_id)
        return {
            'run_id': run_id,
            'run_revision': run.revision,
            'opted_in': True,
            'expose_package_list': user_mode == 'advanced',
            'contract': {
                'spec_generation_sha256': c_row['spec_generation_sha256'],
                'build_contract_sha256': c_row['build_contract_sha256'],
                'build_contract': contract,
                'created_at': c_row['created_at'],
            },
            'script_approvals': approvals,
            'decisions': decisions,
            'operations': operations,
            'pending_operation': _format_operation_view(pend) if pend is not None else None,
        }


def build_with_run_dependencies(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    git_dir: Path | str,
    workspace: Path | str,
    trust_store: TrustStore,
    runtime: RuntimeManager | None = None,
    timeout: int = 120,
    clock=None,
) -> dict:
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise DependencyWorkflowError('DEPENDENCY_TIMEOUT_INVALID')
    trust_store = _require_trust_store(trust_store)
    rt = runtime if runtime is not None else RuntimeManager()

    with run_lock(store.path, run_id) as lock_fd:
        with store._connection('ro') as db:
            db.execute('BEGIN')
            schema_ver = _require_v13(store, db)
            c_row = contract_row(db, run_id)
            if c_row is None:
                raise DependencyWorkflowError('DEPENDENCY_CONTRACT_MISSING')
            contract = validate_contract(decode_payload(c_row['build_contract_json'], c_row['build_contract_sha256']))
            contract_sha = c_row['build_contract_sha256']
            generation = c_row['spec_generation_sha256']
            d_row = db.execute(
                '''SELECT * FROM run_dependency_decisions
                   WHERE run_id = ? AND run_revision = ? AND verdict = 'ALLOW' ''',
                (run_id, expected_revision),
            ).fetchone()
            if d_row is None:
                raise DependencyWorkflowError('DEPENDENCY_DECISION_REQUIRED')
            req_inputs = {
                'decision_id': d_row['decision_id'],
                'commit_sha': contract['target_commit_sha'],
                'entrypoint': contract['build_entrypoint'],
                'developer_image_digest': d_row['developer_image_digest'],
                'projection_sha256': d_row['projection_sha256'],
            }
            req_sha = request_digest('BUILD', run_id, expected_revision, contract_sha, req_inputs)
            replayed = query_replay(db, request_id, req_sha, 'operation')
            if replayed is not None:
                if replayed['run_id'] != run_id:
                    raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                ev = trust_store.read_dependency_evidence(
                    run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                )
                if replayed['verdict'] == 'PASS' and replayed['artifact_digest'] is not None:
                    trust_store.verify_dependency_tree('artifacts', replayed['artifact_digest'])
                return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
            run = store._load_v4(db, run_id)
            if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
            if query_pending_operation(db, run_id) is not None:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
            _verify_current_generation(db, schema_ver, run, generation)
            d_row_dict = dict(d_row)

        dev_manifest, art_manifest = _resolve_pinned_images(rt, contract['developer_adapter'])
        if (_strip_sha256(dev_manifest.image_digest) != d_row_dict['developer_image_digest']
                or _strip_sha256(art_manifest.image_digest) != d_row_dict['artifact_image_digest']):
            raise DependencyWorkflowError('DEPENDENCY_IMAGE_DIGEST_CHANGED')
        pinned_python, _ = rt.resolve_consumer_python(
            dev_manifest.image_ref, art_manifest.image_ref, allow_cached=True,
        )
        if pinned_python != d_row_dict['target_python_version']:
            raise DependencyWorkflowError('DEPENDENCY_TARGET_PYTHON_MISMATCH')

        profile, _, _, _, projection_tree, _ = _verify_decision_evidence_and_projection(
            trust_store, d_row_dict, require_allow=True, verify_cas=True,
        )

        with tempfile.TemporaryDirectory(prefix='udh-build-snap-') as snap_tmp, \
                tempfile.TemporaryDirectory(prefix='udh-build-stage-') as stage_tmp:
            snap_dir = Path(snap_tmp)
            blobs = _materialize_commit_snapshot(
                Path(git_dir), Path(workspace), contract['target_commit_sha'], snap_dir,
            )
            recheck_manifest = _parse_commit_manifest(blobs, contract['requirements_path'], profile)
            if recheck_manifest.manifest_sha256 != d_row_dict['manifest_sha256']:
                raise DependencyWorkflowError('DEPENDENCY_MANIFEST_CHANGED')
            if contract['build_entrypoint'] not in blobs:
                raise DependencyWorkflowError('DEPENDENCY_ENTRYPOINT_MISSING')

            attempt_id = str(uuid.uuid4())
            container_name = dependency_container_name('BUILD', run_id, attempt_id)
            labels = dependency_container_labels('BUILD', run_id, attempt_id)
            boot_id, pid, start_ticks = current_supervisor_identity()

            with store._connection('rw') as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    schema_ver = _require_v13(store, db)
                    replayed = query_replay(db, request_id, req_sha, 'operation')
                    if replayed is not None:
                        if replayed['run_id'] != run_id:
                            raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                        ev = trust_store.read_dependency_evidence(
                            run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                        )
                        if replayed['verdict'] == 'PASS' and replayed['artifact_digest'] is not None:
                            trust_store.verify_dependency_tree('artifacts', replayed['artifact_digest'])
                        db.commit()
                        return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
                    run = store._load_v4(db, run_id)
                    if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                        raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
                    if query_pending_operation(db, run_id) is not None:
                        raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
                    _verify_current_generation(db, schema_ver, run, generation)
                    now_str = _utc_now(clock)
                    started_payload = {
                        'schema_version': 1,
                        'record_type': 'STARTED',
                        'phase': 'BUILD',
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'request_sha256': req_sha,
                        'attempt_id': attempt_id,
                        'decision_id': d_row_dict['decision_id'],
                        'commit_sha': contract['target_commit_sha'],
                        'entrypoint': contract['build_entrypoint'],
                        'effective_mode': d_row_dict['effective_mode'],
                        'projection_sha256': d_row_dict['projection_sha256'],
                        'container_name': container_name,
                        'image_digest': d_row_dict['developer_image_digest'],
                        'supervisor': {'boot_id': boot_id, 'pid': pid, 'process_start_ticks': start_ticks},
                        'created_at': now_str,
                    }
                    s_ref, s_sha = trust_store.save_dependency_evidence(run_id, 'started', started_payload)
                    insert(db, 'run_dependency_operations', {
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'request_sha256': req_sha,
                        'attempt_id': attempt_id,
                        'prepare_ordinal': None,
                        'phase': 'BUILD',
                        'record_type': 'STARTED',
                        'container_name': container_name,
                        'container_id': None,
                        'boot_id': boot_id,
                        'pid': pid,
                        'process_start_ticks': start_ticks,
                        'commit_sha': contract['target_commit_sha'],
                        'decision_id': d_row_dict['decision_id'],
                        'baseline_decision_id': None,
                        'artifact_digest': None,
                        'image_digest': d_row_dict['developer_image_digest'],
                        'projection_sha256': d_row_dict['projection_sha256'],
                        'verdict': None,
                        'reason_code': None,
                        'reconcile_request_id': None,
                        'reconcile_request_sha256': None,
                        'evidence_ref': s_ref,
                        'evidence_sha256': s_sha,
                        'created_at': now_str,
                    })
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise

            observed_container_id: str | None = None
            cleanup_verified = False
            artifact_digest: str | None = None
            pending_art_identity: dict | None = None
            terminal_verdict = 'ERROR'
            terminal_reason = 'RUNTIME_INFRA_ERROR'
            run_metrics: dict = {}

            def on_created(container_id: str) -> None:
                nonlocal observed_container_id
                created_at_c = _utc_now(clock)
                ev_c = {
                    'schema_version': 1,
                    'record_type': 'CONTAINER_CREATED',
                    'phase': 'BUILD',
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'attempt_id': attempt_id,
                    'decision_id': d_row_dict['decision_id'],
                    'container_name': container_name,
                    'container_id': container_id,
                    'image_digest': d_row_dict['developer_image_digest'],
                    'projection_sha256': d_row_dict['projection_sha256'],
                    'created_at': created_at_c,
                }
                c_ref, c_sha = trust_store.save_dependency_evidence(run_id, 'container_created', ev_c)
                with store._connection('rw') as db_c:
                    db_c.execute('BEGIN IMMEDIATE')
                    try:
                        insert(db_c, 'run_dependency_operations', {
                            'run_id': run_id,
                            'run_revision': expected_revision,
                            'request_id': request_id,
                            'request_sha256': req_sha,
                            'attempt_id': attempt_id,
                            'prepare_ordinal': None,
                            'phase': 'BUILD',
                            'record_type': 'CONTAINER_CREATED',
                            'container_name': container_name,
                            'container_id': container_id,
                            'boot_id': boot_id,
                            'pid': pid,
                            'process_start_ticks': start_ticks,
                            'commit_sha': contract['target_commit_sha'],
                            'decision_id': d_row_dict['decision_id'],
                            'baseline_decision_id': None,
                            'artifact_digest': None,
                            'image_digest': d_row_dict['developer_image_digest'],
                            'projection_sha256': d_row_dict['projection_sha256'],
                            'verdict': None,
                            'reason_code': None,
                            'reconcile_request_id': None,
                            'reconcile_request_sha256': None,
                            'evidence_ref': c_ref,
                            'evidence_sha256': c_sha,
                            'created_at': created_at_c,
                        })
                        db_c.commit()
                    except BaseException:
                        db_c.rollback()
                        raise
                observed_container_id = container_id

            try:
                stage_dir = Path(stage_tmp)
                result = rt.run_dependency_build(
                    image_ref=dev_manifest.image_ref,
                    workspace_snapshot=snap_dir,
                    projection_tree=projection_tree,
                    build_entrypoint=contract['build_entrypoint'],
                    target_python_version=d_row_dict['target_python_version'],
                    staging_dir=stage_dir,
                    container_name=container_name,
                    labels=labels,
                    lock_fd=lock_fd,
                    on_created=on_created,
                    timeout=timeout,
                )
                cleanup_verified = bool(result.get('cleanup_verified'))
                run_metrics = {
                    'exit_code': result.get('exit_code'),
                    'oom_killed': result.get('oom_killed'),
                    'stdout_bytes': result.get('stdout_bytes'),
                    'stderr_bytes': result.get('stderr_bytes'),
                    'diagnostics_sha256': result.get('diagnostics_sha256'),
                }
                if result['ok'] and cleanup_verified:
                    entry_rel = contract['artifact_entrypoint']
                    entry_path = stage_dir.joinpath(*entry_rel.split('/'))
                    expected_resolved = stage_dir.resolve().joinpath(*entry_rel.split('/'))
                    produced_paths = {item['path'] for item in result['files']}
                    if (entry_rel not in produced_paths or entry_path.is_symlink()
                            or not entry_path.is_file() or entry_path.resolve() != expected_resolved):
                        terminal_verdict = 'FAIL'
                        terminal_reason = 'DEPENDENCY_ARTIFACT_ENTRYPOINT_MISSING'
                    else:
                        pending_art_identity = {
                            'commit_sha': contract['target_commit_sha'],
                            'decision_id': d_row_dict['decision_id'],
                            'projection_sha256': d_row_dict['projection_sha256'],
                            'developer_image_digest': d_row_dict['developer_image_digest'],
                            'artifact_image_digest': d_row_dict['artifact_image_digest'],
                            'artifact_entrypoint': entry_rel,
                        }
                        terminal_verdict = 'PASS'
                        terminal_reason = 'PASS'
                else:
                    terminal_verdict = 'FAIL'
                    terminal_reason = result.get('reason_code') or 'DEPENDENCY_BUILD_FAILED'
            except RuntimeIsolationError as exc:
                code = str(exc)
                cleanup_verified = code != 'DEPENDENCY_CLEANUP_UNVERIFIED'
                if not cleanup_verified:
                    raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
                terminal_verdict = 'FAIL' if code.startswith('DEPENDENCY_BUILD_') or code in (
                    'DEPENDENCY_EXECUTION_TIMEOUT', 'DEPENDENCY_OUTPUT_LIMIT',
                ) else 'ERROR'
                terminal_reason = code
            except (CoreError, OSError) as exc:
                if not cleanup_verified:
                    raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
                terminal_verdict = 'ERROR'
                terminal_reason = getattr(exc, 'reason_code', None) or 'RUNTIME_INFRA_ERROR'

            if not cleanup_verified:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')

            with store._connection('rw') as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    schema_ver = _require_v13(store, db)
                    current_run = store._load_v4(db, run_id)
                    binding_ok = True
                    try:
                        if (current_run.state != 'IN_PROGRESS'
                                or current_run.revision != expected_revision
                                or current_run.has_unknown_pendencies):
                            binding_ok = False
                        else:
                            _verify_current_generation(db, schema_ver, current_run, generation)
                    except CoreError:
                        binding_ok = False

                    if not binding_ok:
                        terminal_verdict = 'ERROR'
                        terminal_reason = 'DEPENDENCY_BINDING_CHANGED'
                        artifact_digest = None
                    elif pending_art_identity is not None:
                        try:
                            candidate_digest = trust_store.publish_dependency_tree(
                                'artifacts', pending_art_identity, stage_dir,
                            )
                            trust_store.verify_dependency_tree('artifacts', candidate_digest)
                            artifact_digest = candidate_digest
                        except (CoreError, OSError) as exc:
                            terminal_verdict = 'ERROR'
                            terminal_reason = getattr(exc, 'reason_code', None) or 'DEPENDENCY_ARTIFACT_PUBLISH_FAILED'
                            artifact_digest = None

                    finished_at = _utc_now(clock)
                    fin_payload = {
                        'schema_version': 1,
                        'record_type': 'FINISHED',
                        'phase': 'BUILD',
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'request_sha256': req_sha,
                        'attempt_id': attempt_id,
                        'decision_id': d_row_dict['decision_id'],
                        'commit_sha': contract['target_commit_sha'],
                        'entrypoint': contract['build_entrypoint'],
                        'artifact_entrypoint': contract['artifact_entrypoint'],
                        'effective_mode': d_row_dict['effective_mode'],
                        'projection_sha256': d_row_dict['projection_sha256'],
                        'container_name': container_name,
                        'container_id': observed_container_id,
                        'image_digest': d_row_dict['developer_image_digest'],
                        'artifact_digest': artifact_digest,
                        'limits': {
                            'cpus': 1, 'memory_bytes': 256 * MIB, 'pids_limit': 32,
                            'timeout_seconds': timeout, 'output_bytes': 64 * MIB,
                        },
                        'result': run_metrics,
                        'verdict': terminal_verdict,
                        'reason_code': terminal_reason,
                        'cleanup_verified': cleanup_verified,
                        'created_at': finished_at,
                    }
                    fin_ref, fin_sha = trust_store.save_dependency_evidence(run_id, 'finished', fin_payload)
                    insert(db, 'run_dependency_operations', {
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'request_sha256': req_sha,
                        'attempt_id': attempt_id,
                        'prepare_ordinal': None,
                        'phase': 'BUILD',
                        'record_type': 'FINISHED',
                        'container_name': container_name,
                        'container_id': observed_container_id,
                        'boot_id': boot_id,
                        'pid': pid,
                        'process_start_ticks': start_ticks,
                        'commit_sha': contract['target_commit_sha'],
                        'decision_id': d_row_dict['decision_id'],
                        'baseline_decision_id': None,
                        'artifact_digest': artifact_digest,
                        'image_digest': d_row_dict['developer_image_digest'],
                        'projection_sha256': d_row_dict['projection_sha256'],
                        'verdict': terminal_verdict,
                        'reason_code': terminal_reason,
                        'reconcile_request_id': None,
                        'reconcile_request_sha256': None,
                        'evidence_ref': fin_ref,
                        'evidence_sha256': fin_sha,
                        'created_at': finished_at,
                    })
                    fin_row = dict(db.execute(
                        '''SELECT * FROM run_dependency_operations
                           WHERE attempt_id = ? AND record_type = 'FINISHED' ''',
                        (attempt_id,),
                    ).fetchone())
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise

            if not binding_ok:
                raise ConflictError('DEPENDENCY_BINDING_CHANGED')

            return {'replayed': False, 'operation': _format_operation_view(fin_row, fin_payload)}


def run_artifact_with_dependencies(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    artifact_digest: str,
    trust_store: TrustStore,
    runtime: RuntimeManager | None = None,
    timeout: int = 60,
    clock=None,
) -> dict:
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise DependencyWorkflowError('DEPENDENCY_TIMEOUT_INVALID')
    artifact_digest = require_sha256(artifact_digest, 'Digest do artefato de dependências')
    trust_store = _require_trust_store(trust_store)
    rt = runtime if runtime is not None else RuntimeManager()

    with run_lock(store.path, run_id) as lock_fd:
        with store._connection('ro') as db:
            db.execute('BEGIN')
            schema_ver = _require_v13(store, db)
            c_row = contract_row(db, run_id)
            if c_row is None:
                raise DependencyWorkflowError('DEPENDENCY_CONTRACT_MISSING')
            contract = validate_contract(decode_payload(c_row['build_contract_json'], c_row['build_contract_sha256']))
            contract_sha = c_row['build_contract_sha256']
            generation = c_row['spec_generation_sha256']
            d_row = db.execute(
                '''SELECT * FROM run_dependency_decisions
                   WHERE run_id = ? AND run_revision = ? AND verdict = 'ALLOW' ''',
                (run_id, expected_revision),
            ).fetchone()
            if d_row is None:
                raise DependencyWorkflowError('DEPENDENCY_DECISION_REQUIRED')
            req_inputs = {
                'decision_id': d_row['decision_id'],
                'commit_sha': contract['target_commit_sha'],
                'entrypoint': contract['artifact_entrypoint'],
                'artifact_image_digest': d_row['artifact_image_digest'],
                'artifact_digest': artifact_digest,
                'projection_sha256': d_row['projection_sha256'],
            }
            req_sha = request_digest('ARTIFACT', run_id, expected_revision, contract_sha, req_inputs)
            replayed = query_replay(db, request_id, req_sha, 'operation')
            if replayed is not None:
                if replayed['run_id'] != run_id:
                    raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                ev = trust_store.read_dependency_evidence(
                    run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                )
                return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
            run = store._load_v4(db, run_id)
            if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
            if query_pending_operation(db, run_id) is not None:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
            _verify_current_generation(db, schema_ver, run, generation)
            build_row = db.execute(
                '''SELECT * FROM run_dependency_operations
                   WHERE run_id = ? AND run_revision = ? AND phase = 'BUILD'
                     AND record_type = 'FINISHED' AND verdict = 'PASS'
                     AND decision_id = ? AND artifact_digest = ?''',
                (run_id, expected_revision, d_row['decision_id'], artifact_digest),
            ).fetchone()
            if build_row is None:
                raise DependencyWorkflowError('DEPENDENCY_BUILD_PASS_REQUIRED')
            d_row_dict = dict(d_row)
            build_row_dict = dict(build_row)

        dev_manifest, art_manifest = _resolve_pinned_images(rt, contract['developer_adapter'])
        if (_strip_sha256(dev_manifest.image_digest) != d_row_dict['developer_image_digest']
                or _strip_sha256(art_manifest.image_digest) != d_row_dict['artifact_image_digest']):
            raise DependencyWorkflowError('DEPENDENCY_IMAGE_DIGEST_CHANGED')
        pinned_python, _ = rt.resolve_consumer_python(
            dev_manifest.image_ref, art_manifest.image_ref, allow_cached=True,
        )
        if pinned_python != d_row_dict['target_python_version']:
            raise DependencyWorkflowError('DEPENDENCY_TARGET_PYTHON_MISMATCH')

        # Revalidar evidência de build PASS, decisão, projeção + blobs CAS e artefato imutável antes do mount.
        build_ev = trust_store.read_dependency_evidence(
            run_id, 'finished', build_row_dict['evidence_ref'], build_row_dict['evidence_sha256'],
        )
        if (build_ev.get('verdict') != 'PASS' or build_ev.get('artifact_digest') != artifact_digest
                or build_ev.get('decision_id') != d_row_dict['decision_id']
                or not build_ev.get('cleanup_verified')):
            raise TamperingError('DEPENDENCY_BUILD_EVIDENCE_INVALID')

        _, _, _, _, projection_tree, _ = _verify_decision_evidence_and_projection(
            trust_store, d_row_dict, require_allow=True, verify_cas=True,
        )
        artifact_tree, art_payload = trust_store.verify_dependency_tree('artifacts', artifact_digest)
        expected_art_identity = {
            'commit_sha': contract['target_commit_sha'],
            'decision_id': d_row_dict['decision_id'],
            'projection_sha256': d_row_dict['projection_sha256'],
            'developer_image_digest': d_row_dict['developer_image_digest'],
            'artifact_image_digest': d_row_dict['artifact_image_digest'],
            'artifact_entrypoint': contract['artifact_entrypoint'],
        }
        if any(art_payload.get(k) != v for k, v in expected_art_identity.items()):
            raise TamperingError('DEPENDENCY_ARTIFACT_IDENTITY_MISMATCH')
        if contract['artifact_entrypoint'] not in {item['path'] for item in art_payload.get('files', [])}:
            raise TamperingError('DEPENDENCY_ARTIFACT_ENTRYPOINT_MISSING')

        attempt_id = str(uuid.uuid4())
        container_name = dependency_container_name('ARTIFACT', run_id, attempt_id)
        labels = dependency_container_labels('ARTIFACT', run_id, attempt_id)
        boot_id, pid, start_ticks = current_supervisor_identity()

        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                schema_ver = _require_v13(store, db)
                replayed = query_replay(db, request_id, req_sha, 'operation')
                if replayed is not None:
                    if replayed['run_id'] != run_id:
                        raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                    ev = trust_store.read_dependency_evidence(
                        run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                    )
                    db.commit()
                    return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
                run = store._load_v4(db, run_id)
                if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                    raise ConflictError('DEPENDENCY_PRECONDITION_FAILED')
                if query_pending_operation(db, run_id) is not None:
                    raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
                _verify_current_generation(db, schema_ver, run, generation)
                now_str = _utc_now(clock)
                started_payload = {
                    'schema_version': 1,
                    'record_type': 'STARTED',
                    'phase': 'ARTIFACT',
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'decision_id': d_row_dict['decision_id'],
                    'commit_sha': contract['target_commit_sha'],
                    'entrypoint': contract['artifact_entrypoint'],
                    'artifact_digest': artifact_digest,
                    'effective_mode': d_row_dict['effective_mode'],
                    'projection_sha256': d_row_dict['projection_sha256'],
                    'container_name': container_name,
                    'image_digest': d_row_dict['artifact_image_digest'],
                    'supervisor': {'boot_id': boot_id, 'pid': pid, 'process_start_ticks': start_ticks},
                    'created_at': now_str,
                }
                s_ref, s_sha = trust_store.save_dependency_evidence(run_id, 'started', started_payload)
                insert(db, 'run_dependency_operations', {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': None,
                    'phase': 'ARTIFACT',
                    'record_type': 'STARTED',
                    'container_name': container_name,
                    'container_id': None,
                    'boot_id': boot_id,
                    'pid': pid,
                    'process_start_ticks': start_ticks,
                    'commit_sha': contract['target_commit_sha'],
                    'decision_id': d_row_dict['decision_id'],
                    'baseline_decision_id': None,
                    'artifact_digest': artifact_digest,
                    'image_digest': d_row_dict['artifact_image_digest'],
                    'projection_sha256': d_row_dict['projection_sha256'],
                    'verdict': None,
                    'reason_code': None,
                    'reconcile_request_id': None,
                    'reconcile_request_sha256': None,
                    'evidence_ref': s_ref,
                    'evidence_sha256': s_sha,
                    'created_at': now_str,
                })
                db.commit()
            except BaseException:
                db.rollback()
                raise

        observed_container_id: str | None = None
        cleanup_verified = False
        terminal_verdict = 'ERROR'
        terminal_reason = 'RUNTIME_INFRA_ERROR'
        run_metrics: dict = {}

        def on_created(container_id: str) -> None:
            nonlocal observed_container_id
            created_at_c = _utc_now(clock)
            ev_c = {
                'schema_version': 1,
                'record_type': 'CONTAINER_CREATED',
                'phase': 'ARTIFACT',
                'run_id': run_id,
                'run_revision': expected_revision,
                'request_id': request_id,
                'attempt_id': attempt_id,
                'decision_id': d_row_dict['decision_id'],
                'artifact_digest': artifact_digest,
                'container_name': container_name,
                'container_id': container_id,
                'image_digest': d_row_dict['artifact_image_digest'],
                'projection_sha256': d_row_dict['projection_sha256'],
                'created_at': created_at_c,
            }
            c_ref, c_sha = trust_store.save_dependency_evidence(run_id, 'container_created', ev_c)
            with store._connection('rw') as db_c:
                db_c.execute('BEGIN IMMEDIATE')
                try:
                    insert(db_c, 'run_dependency_operations', {
                        'run_id': run_id,
                        'run_revision': expected_revision,
                        'request_id': request_id,
                        'request_sha256': req_sha,
                        'attempt_id': attempt_id,
                        'prepare_ordinal': None,
                        'phase': 'ARTIFACT',
                        'record_type': 'CONTAINER_CREATED',
                        'container_name': container_name,
                        'container_id': container_id,
                        'boot_id': boot_id,
                        'pid': pid,
                        'process_start_ticks': start_ticks,
                        'commit_sha': contract['target_commit_sha'],
                        'decision_id': d_row_dict['decision_id'],
                        'baseline_decision_id': None,
                        'artifact_digest': artifact_digest,
                        'image_digest': d_row_dict['artifact_image_digest'],
                        'projection_sha256': d_row_dict['projection_sha256'],
                        'verdict': None,
                        'reason_code': None,
                        'reconcile_request_id': None,
                        'reconcile_request_sha256': None,
                        'evidence_ref': c_ref,
                        'evidence_sha256': c_sha,
                        'created_at': created_at_c,
                    })
                    db_c.commit()
                except BaseException:
                    db_c.rollback()
                    raise
            observed_container_id = container_id

        try:
            result = rt.run_dependency_artifact(
                image_ref=art_manifest.image_ref,
                artifact_tree=artifact_tree,
                projection_tree=projection_tree,
                artifact_entrypoint=contract['artifact_entrypoint'],
                target_python_version=d_row_dict['target_python_version'],
                container_name=container_name,
                labels=labels,
                lock_fd=lock_fd,
                on_created=on_created,
                timeout=timeout,
            )
            cleanup_verified = bool(result.get('cleanup_verified'))
            run_metrics = {
                'exit_code': result.get('exit_code'),
                'oom_killed': result.get('oom_killed'),
                'stdout_bytes': result.get('stdout_bytes'),
                'stderr_bytes': result.get('stderr_bytes'),
                'diagnostics_sha256': result.get('diagnostics_sha256'),
            }
            if result['ok'] and cleanup_verified:
                terminal_verdict = 'PASS'
                terminal_reason = 'PASS'
            else:
                terminal_verdict = 'FAIL'
                terminal_reason = result.get('reason_code') or 'DEPENDENCY_ARTIFACT_FAILED'
        except RuntimeIsolationError as exc:
            code = str(exc)
            cleanup_verified = code != 'DEPENDENCY_CLEANUP_UNVERIFIED'
            if not cleanup_verified:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
            terminal_verdict = 'FAIL' if code in (
                'DEPENDENCY_EXECUTION_TIMEOUT', 'DEPENDENCY_OUTPUT_LIMIT',
            ) else 'ERROR'
            terminal_reason = code
        except (CoreError, OSError) as exc:
            if not cleanup_verified:
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN') from exc
            terminal_verdict = 'ERROR'
            terminal_reason = getattr(exc, 'reason_code', None) or 'RUNTIME_INFRA_ERROR'

        if not cleanup_verified:
            raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')

        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                schema_ver = _require_v13(store, db)
                current_run = store._load_v4(db, run_id)
                binding_ok = True
                try:
                    if (current_run.state != 'IN_PROGRESS'
                            or current_run.revision != expected_revision
                            or current_run.has_unknown_pendencies):
                        binding_ok = False
                    else:
                        _verify_current_generation(db, schema_ver, current_run, generation)
                except CoreError:
                    binding_ok = False

                if not binding_ok:
                    terminal_verdict = 'ERROR'
                    terminal_reason = 'DEPENDENCY_BINDING_CHANGED'

                finished_at = _utc_now(clock)
                fin_payload = {
                    'schema_version': 1,
                    'record_type': 'FINISHED',
                    'phase': 'ARTIFACT',
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'decision_id': d_row_dict['decision_id'],
                    'commit_sha': contract['target_commit_sha'],
                    'entrypoint': contract['artifact_entrypoint'],
                    'effective_mode': d_row_dict['effective_mode'],
                    'projection_sha256': d_row_dict['projection_sha256'],
                    'container_name': container_name,
                    'container_id': observed_container_id,
                    'image_digest': d_row_dict['artifact_image_digest'],
                    'artifact_digest': artifact_digest,
                    'limits': {
                        'cpus': 1, 'memory_bytes': 128 * MIB, 'pids_limit': 24,
                        'timeout_seconds': timeout, 'diagnostics_bytes': 256 * 2**10,
                    },
                    'result': run_metrics,
                    'verdict': terminal_verdict,
                    'reason_code': terminal_reason,
                    'cleanup_verified': cleanup_verified,
                    'created_at': finished_at,
                }
                fin_ref, fin_sha = trust_store.save_dependency_evidence(run_id, 'finished', fin_payload)
                insert(db, 'run_dependency_operations', {
                    'run_id': run_id,
                    'run_revision': expected_revision,
                    'request_id': request_id,
                    'request_sha256': req_sha,
                    'attempt_id': attempt_id,
                    'prepare_ordinal': None,
                    'phase': 'ARTIFACT',
                    'record_type': 'FINISHED',
                    'container_name': container_name,
                    'container_id': observed_container_id,
                    'boot_id': boot_id,
                    'pid': pid,
                    'process_start_ticks': start_ticks,
                    'commit_sha': contract['target_commit_sha'],
                    'decision_id': d_row_dict['decision_id'],
                    'baseline_decision_id': None,
                    'artifact_digest': artifact_digest,
                    'image_digest': d_row_dict['artifact_image_digest'],
                    'projection_sha256': d_row_dict['projection_sha256'],
                    'verdict': terminal_verdict,
                    'reason_code': terminal_reason,
                    'reconcile_request_id': None,
                    'reconcile_request_sha256': None,
                    'evidence_ref': fin_ref,
                    'evidence_sha256': fin_sha,
                    'created_at': finished_at,
                })
                fin_row = dict(db.execute(
                    '''SELECT * FROM run_dependency_operations
                       WHERE attempt_id = ? AND record_type = 'FINISHED' ''',
                    (attempt_id,),
                ).fetchone())
                db.commit()
            except BaseException:
                db.rollback()
                raise

        if not binding_ok:
            raise ConflictError('DEPENDENCY_BINDING_CHANGED')

        return {'replayed': False, 'operation': _format_operation_view(fin_row, fin_payload)}


def reconcile_run_dependency_operation(
    store,
    run_id: str,
    *,
    expected_revision: int,
    request_id: str,
    attempt_id: str,
    reconciliation_key: str,
    trust_store: TrustStore,
    runtime: RuntimeManager | None = None,
    actor_route: str = 'OPERATOR_LOCAL',
    clock=None,
) -> dict:
    if actor_route != 'OPERATOR_LOCAL':
        raise AuthorizationError('DEPENDENCY_OPERATOR_LOCAL_REQUIRED')
    run_id = require_canonical_uuid(run_id, 'Run de dependências')
    expected_revision = _require_revision(expected_revision)
    require_text(request_id, 'request_id')
    attempt_id = require_canonical_uuid(attempt_id, 'attempt_id')
    require_text(reconciliation_key, 'reconciliation_key')
    trust_store = _require_trust_store(trust_store)
    rt = runtime if runtime is not None else RuntimeManager()
    req_inputs = {'attempt_id': attempt_id, 'reconciliation_key': reconciliation_key}

    with run_lock(store.path, run_id) as lock_fd:
        with store._connection('ro') as db:
            db.execute('BEGIN')
            _require_v13(store, db)
            c_row = contract_row(db, run_id)
            if c_row is None:
                raise DependencyWorkflowError('DEPENDENCY_CONTRACT_MISSING')
            req_sha = request_digest('RECONCILE', run_id, expected_revision, c_row['build_contract_sha256'], req_inputs)
            replayed = query_replay(db, request_id, req_sha, 'reconcile')
            if replayed is not None:
                if replayed['run_id'] != run_id:
                    raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                ev = trust_store.read_dependency_evidence(
                    run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                )
                return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
            run = store._load_v4(db, run_id)
            if run.revision != expected_revision:
                raise ConflictError('DEPENDENCY_REVISION_MISMATCH')
            records = operation_rows(db, attempt_id)
            started = records.get('STARTED')
            if started is None or started['run_id'] != run_id:
                raise DependencyWorkflowError('DEPENDENCY_OPERATION_NOT_FOUND')
            if 'FINISHED' in records:
                raise DependencyWorkflowError('DEPENDENCY_OPERATION_ALREADY_FINISHED')
            created = records.get('CONTAINER_CREATED')

        cur_boot_id, _, _ = current_supervisor_identity()
        same_boot = cur_boot_id == started['boot_id']
        if same_boot and process_is_same(started['pid'], started['process_start_ticks']):
            raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')

        if started['container_name'] is not None:
            labels = dependency_container_labels(started['phase'], run_id, attempt_id)
            try:
                cleanup = rt.reconcile_dependency_container(
                    container_name=started['container_name'],
                    expected_container_id=(created['container_id'] if created is not None else None),
                    expected_image_digest=started['image_digest'],
                    expected_labels=labels,
                    same_boot=same_boot,
                    lock_fd=lock_fd,
                )
            except RuntimeIsolationError as exc:
                raise DependencyWorkflowError(str(exc)) from exc
        else:
            cleanup = {'status': 'NO_CONTAINER', 'observed_container_id': None}

        with store._connection('rw') as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                _require_v13(store, db)
                replayed = query_replay(db, request_id, req_sha, 'reconcile')
                if replayed is not None:
                    if replayed['run_id'] != run_id:
                        raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
                    ev = trust_store.read_dependency_evidence(
                        run_id, 'finished', replayed['evidence_ref'], replayed['evidence_sha256'],
                    )
                    db.commit()
                    return {'replayed': True, 'operation': _format_operation_view(replayed, ev)}
                run = store._load_v4(db, run_id)
                if run.revision != expected_revision:
                    raise ConflictError('DEPENDENCY_REVISION_MISMATCH')
                records = operation_rows(db, attempt_id)
                if 'FINISHED' in records:
                    raise DependencyWorkflowError('DEPENDENCY_OPERATION_ALREADY_FINISHED')
                finished_at = _utc_now(clock)
                recorded_container_id = created['container_id'] if created is not None else None
                fin_payload = {
                    'schema_version': 1,
                    'record_type': 'FINISHED',
                    'phase': started['phase'],
                    'run_id': run_id,
                    'run_revision': started['run_revision'],
                    'request_id': started['request_id'],
                    'request_sha256': started['request_sha256'],
                    'attempt_id': attempt_id,
                    'prepare_ordinal': started['prepare_ordinal'],
                    'commit_sha': started['commit_sha'],
                    'decision_id': started['decision_id'],
                    'baseline_decision_id': started['baseline_decision_id'],
                    'artifact_digest': started['artifact_digest'],
                    'container_name': started['container_name'],
                    'container_id': recorded_container_id,
                    'image_digest': started['image_digest'],
                    'projection_sha256': started['projection_sha256'],
                    'verdict': 'ERROR',
                    'reason_code': 'DEPENDENCY_OPERATION_RECONCILED',
                    'reconcile_request_id': request_id,
                    'reconcile_request_sha256': req_sha,
                    'reconcile_revision': expected_revision,
                    'original_revision': started['run_revision'],
                    'reconciliation_key': reconciliation_key,
                    'cleanup_status': cleanup['status'],
                    'observed_container_id': cleanup['observed_container_id'],
                    'cleanup_verified': True,
                    'created_at': finished_at,
                }
                fin_ref, fin_sha = trust_store.save_dependency_evidence(run_id, 'finished', fin_payload)
                insert(db, 'run_dependency_operations', {
                    'run_id': run_id,
                    'run_revision': started['run_revision'],
                    'request_id': started['request_id'],
                    'request_sha256': started['request_sha256'],
                    'attempt_id': attempt_id,
                    'prepare_ordinal': started['prepare_ordinal'],
                    'phase': started['phase'],
                    'record_type': 'FINISHED',
                    'container_name': started['container_name'],
                    'container_id': recorded_container_id,
                    'boot_id': started['boot_id'],
                    'pid': started['pid'],
                    'process_start_ticks': started['process_start_ticks'],
                    'commit_sha': started['commit_sha'],
                    'decision_id': started['decision_id'],
                    'baseline_decision_id': started['baseline_decision_id'],
                    'artifact_digest': started['artifact_digest'],
                    'image_digest': started['image_digest'],
                    'projection_sha256': started['projection_sha256'],
                    'verdict': 'ERROR',
                    'reason_code': 'DEPENDENCY_OPERATION_RECONCILED',
                    'reconcile_request_id': request_id,
                    'reconcile_request_sha256': req_sha,
                    'evidence_ref': fin_ref,
                    'evidence_sha256': fin_sha,
                    'created_at': finished_at,
                })
                fin_row = dict(db.execute(
                    '''SELECT * FROM run_dependency_operations
                       WHERE attempt_id = ? AND record_type = 'FINISHED' ''',
                    (attempt_id,),
                ).fetchone())
                db.commit()
                return {'replayed': False, 'operation': _format_operation_view(fin_row, fin_payload)}
            except BaseException:
                db.rollback()
                raise
