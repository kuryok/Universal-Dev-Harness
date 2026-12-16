"""Seleção determinística de adaptadores (ADR-026) e Handoff F-03 fail-closed com git_dir externo."""
from collections.abc import Sequence
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from ..core.domain import (
    CoreError,
    Run,
    require_canonical_uuid,
    require_sha1,
    require_sha256,
    require_text,
    strict_json_loads,
)
from ..core.service import CoreService
from ..core.trust_store import (
    FORBIDDEN_SHADOW_NAMES,
    TrustStore,
    _canonical_json_bytes,
    _read_regular_nofollow,
)

CANONICAL_ADAPTER_ORDER = ('pi', 'opencode')
HANDOFF_SCHEMA_VERSION = 1
FORBIDDEN_GIT_WORKTREE_NAMES = frozenset({'.git', '.gitmodules', '.gitattributes'})
FORBIDDEN_CONVERSATIONAL_KEYS = frozenset({
    'messages',
    'transcript',
    'chat_history',
    'conversation',
    'assistant_text',
    'raw_stdout',
    'raw_stderr',
    'stdout',
    'stderr',
    'agent_output',
})


class HandoffError(CoreError):
    """Violação de integridade, autorização ou protocolo de handoff F-03."""

    def __init__(self, message: str, *, reason_code: str = 'HANDOFF_INTEGRITY_VIOLATION'):
        super().__init__(message)
        self.reason_code = reason_code


def select_adapter(
    conformant_adapters: Sequence[str],
    *,
    preference_order: Sequence[str] = CANONICAL_ADAPTER_ORDER,
    requested: str | None = None,
    exclude: Sequence[str] = (),
) -> dict:
    """Seleciona deterministicamente um adaptador conforme (ADR-026), sem relaxar conformidade."""
    conformant_set = {str(a) for a in conformant_adapters if isinstance(a, str) and a.strip()}
    exclude_set = {str(a) for a in exclude if isinstance(a, str) and a.strip()}
    ordered_pref = [str(a) for a in preference_order if isinstance(a, str) and a.strip()]

    candidates: list[str] = []
    for name in ordered_pref:
        if name in conformant_set and name not in exclude_set and name not in candidates:
            candidates.append(name)
    for name in sorted(conformant_set):
        if name not in exclude_set and name not in candidates:
            candidates.append(name)

    if requested is not None:
        require_text(requested, 'Adaptador solicitado')
        if requested in conformant_set and requested not in exclude_set:
            return {
                'selected_adapter': requested,
                'reason_code': 'ADAPTER_REQUESTED_SELECTED',
                'candidates': candidates,
                'fallback_used': False,
            }
        raise HandoffError(
            f'Adaptador solicitado "{requested}" não está conforme ou foi excluído.',
            reason_code='REQUESTED_ADAPTER_NOT_CONFORMANT',
        )

    if not candidates:
        raise HandoffError(
            'Nenhum adaptador conforme elegível disponível para seleção.',
            reason_code='NO_CONFORMANT_ADAPTER',
        )

    chosen = candidates[0]
    fallback_used = bool(ordered_pref) and (chosen != ordered_pref[0])
    return {
        'selected_adapter': chosen,
        'reason_code': 'ADAPTER_FALLBACK_SELECTED' if fallback_used else 'ADAPTER_PRIMARY_SELECTED',
        'candidates': candidates,
        'fallback_used': fallback_used,
    }


def _sanitized_git_env() -> dict[str, str]:
    return {
        'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        'GIT_CONFIG_NOSYSTEM': '1',
        'GIT_CONFIG_GLOBAL': '/dev/null',
        'GIT_TERMINAL_PROMPT': '0',
        'GIT_AUTHOR_NAME': 'UDH Core',
        'GIT_AUTHOR_EMAIL': 'core@udh.local',
        'GIT_COMMITTER_NAME': 'UDH Core',
        'GIT_COMMITTER_EMAIL': 'core@udh.local',
        'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z',
        'GIT_COMMITTER_DATE': '2026-01-01T00:00:00Z',
    }


def _ensure_external_git_dir(git_dir: Path, workspace: Path) -> tuple[Path, Path]:
    ws_resolved = Path(workspace).resolve(strict=True)
    if not ws_resolved.is_dir():
        raise HandoffError('Workspace de handoff deve ser um diretório existente.')
    git_resolved = Path(git_dir).resolve()
    if git_resolved == ws_resolved or git_resolved.is_relative_to(ws_resolved) or ws_resolved.is_relative_to(git_resolved):
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: git_dir do Core deve residir estritamente fora do workspace do agente.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    return git_resolved, ws_resolved


def _run_git_core_raw(
    git_dir: Path,
    workspace: Path,
    args: Sequence[str],
    *,
    check: bool = True,
    stdin: str | None = None,
    text: bool = True,
) -> subprocess.CompletedProcess:
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    cmd = [
        'git',
        '-c', 'core.hooksPath=/dev/null',
        '-c', 'core.fsmonitor=false',
        '-c', 'protocol.file.allow=never',
        '-c', 'core.symlinks=false',
        '-c', 'core.quotepath=false',
        '--git-dir', str(git_resolved),
        '--work-tree', str(ws_resolved),
        *args,
    ]
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(ws_resolved),
            input=stdin,
            env=_sanitized_git_env(),
            capture_output=True,
            text=text,
            timeout=20,
            check=False,
        )
    except UnicodeDecodeError as exc:
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: saída Git inválida em UTF-8.') from exc
    if check and completed.returncode != 0:
        err = completed.stderr or completed.stdout
        if isinstance(err, bytes):
            err_text = err.decode('utf-8', errors='replace')
        else:
            err_text = err
        raise HandoffError(
            f'HANDOFF_INTEGRITY_VIOLATION: falha em comando git do Core (rc={completed.returncode}): '
            f'{err_text.strip()[:300]}',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    return completed


def _run_git_core(
    git_dir: Path,
    workspace: Path,
    args: Sequence[str],
    *,
    check: bool = True,
    stdin: str | None = None,
) -> subprocess.CompletedProcess:
    return _run_git_core_raw(git_dir, workspace, args, check=check, stdin=stdin, text=True)


def _run_git_core_bytes(
    git_dir: Path,
    workspace: Path,
    args: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess:
    return _run_git_core_raw(git_dir, workspace, args, check=check, text=False)


def _is_forbidden_shadow_relpath(rel_posix: str) -> bool:
    parts = Path(rel_posix).parts
    if not parts:
        return True
    for part in parts:
        lowered = part.lower()
        if lowered in FORBIDDEN_GIT_WORKTREE_NAMES:
            return True
        if lowered.endswith('.pth'):
            return True
        if lowered in FORBIDDEN_SHADOW_NAMES:
            return True
        if lowered.endswith('.py') and lowered[:-3] in FORBIDDEN_SHADOW_NAMES:
            return True
    return False


def scan_worktree_physical(workspace: Path) -> dict[str, str]:
    """Varre fisicamente o worktree com O_NOFOLLOW rejeitando .git, symlinks, especiais e sombreamentos."""
    ws_resolved = Path(workspace).resolve(strict=True)
    if not ws_resolved.is_dir():
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: workspace inexistente.')
    file_hashes: dict[str, str] = {}

    for current, dirnames, filenames in os.walk(ws_resolved, topdown=True, followlinks=False):
        current_path = Path(current)
        for dirname in list(dirnames):
            dir_path = current_path / dirname
            rel_dir = dir_path.relative_to(ws_resolved).as_posix()
            if _is_forbidden_shadow_relpath(rel_dir):
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: diretório proibido no worktree: {rel_dir}.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
            st = os.lstat(dir_path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: symlink ou entrada especial proibida no worktree: {rel_dir}.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
        dirnames.sort()
        for filename in sorted(filenames):
            file_path = current_path / filename
            rel_posix = file_path.relative_to(ws_resolved).as_posix()
            if _is_forbidden_shadow_relpath(rel_posix):
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: arquivo proibido no worktree: {rel_posix}.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
            st = os.lstat(file_path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: symlink ou arquivo especial no worktree: {rel_posix}.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
            try:
                raw = _read_regular_nofollow(file_path)
            except CoreError as error:
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: leitura segura falhou para {rel_posix}: {error}',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                ) from error
            file_hashes[rel_posix] = hashlib.sha256(raw).hexdigest()

    return dict(sorted(file_hashes.items()))


def _compute_snapshot_sha256(file_hashes: dict[str, str]) -> str:
    return hashlib.sha256(_canonical_json_bytes(file_hashes)).hexdigest()


def _verify_git_index_and_tree_modes(git_dir: Path, workspace: Path) -> set[str]:
    stage = _run_git_core(git_dir, workspace, ['ls-files', '--stage', '--full-name'])
    tracked: set[str] = set()
    for line in stage.stdout.splitlines():
        if not line.strip():
            continue
        meta, rel = line.split('\t', 1)
        mode = meta.split(' ', 1)[0]
        if mode not in ('100644', '100755'):
            raise HandoffError(
                f'HANDOFF_INTEGRITY_VIOLATION: modo Git proibido ({mode}) no índice para {rel}.',
                reason_code='HANDOFF_INTEGRITY_VIOLATION',
            )
        tracked.add(rel)

    tree = _run_git_core(git_dir, workspace, ['ls-tree', '-r', '--full-name', 'HEAD'])
    tree_paths: set[str] = set()
    for line in tree.stdout.splitlines():
        if not line.strip():
            continue
        meta, rel = line.split('\t', 1)
        mode = meta.split(' ', 1)[0]
        if mode not in ('100644', '100755'):
            raise HandoffError(
                f'HANDOFF_INTEGRITY_VIOLATION: modo Git proibido ({mode}) em HEAD para {rel}.',
                reason_code='HANDOFF_INTEGRITY_VIOLATION',
            )
        tree_paths.add(rel)

    if tracked != tree_paths:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: índice Git diverge da árvore HEAD.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    return tracked


def init_core_worktree(git_dir: Path, workspace: Path, *, initial_message: str = 'udh: base snapshot') -> dict:
    """Inicializa git_dir externo ao workspace e grava commit base determinístico."""
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    git_resolved.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        ['git', 'init', '--bare', str(git_resolved)],
        env=_sanitized_git_env(),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if completed.returncode != 0:
        raise HandoffError(
            f'HANDOFF_INTEGRITY_VIOLATION: falha ao inicializar git_dir externo: {completed.stderr}',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    _run_git_core(git_resolved, ws_resolved, ['config', 'core.bare', 'false'])
    _run_git_core(git_resolved, ws_resolved, ['config', 'core.hooksPath', '/dev/null'])
    _run_git_core(git_resolved, ws_resolved, ['config', 'core.fsmonitor', 'false'])

    file_hashes = scan_worktree_physical(ws_resolved)
    _run_git_core(git_resolved, ws_resolved, ['add', '-A', '-f'])
    commit_args = ['commit', '--no-verify', '-m', initial_message]
    if not file_hashes:
        commit_args.append('--allow-empty')
    _run_git_core(git_resolved, ws_resolved, commit_args)
    head_sha = _run_git_core(git_resolved, ws_resolved, ['rev-parse', 'HEAD']).stdout.strip()
    tracked = _verify_git_index_and_tree_modes(git_resolved, ws_resolved)
    if tracked != set(file_hashes.keys()):
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: divergência 1:1 entre worktree físico e git ls-files no commit base.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    return {
        'base_commit_sha': require_sha1(head_sha, 'Commit base'),
        'worktree_snapshot_sha256': _compute_snapshot_sha256(file_hashes),
        'files': file_hashes,
    }


_PLAN_PREFIX = 'refs/heads/udh/plan/'
_BASE_PREFIX = 'refs/udh/plan/'
_PROMOTED_PREFIX = 'refs/udh/promoted/'
_ABANDONED_PREFIX = 'refs/udh/abandoned/'
PLAN_STATUS_MAX_COMMITS = 200
PLAN_STATUS_MAX_FILES = 500


@contextmanager
def lock_plan_git(git_dir: Path, workspace: Path):
    """Serializa run_next no próprio inode do Git externo, sem lockfile residual."""
    import fcntl

    root, _ = _ensure_external_git_dir(git_dir, workspace)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HandoffError('Outra execução já controla este diretório Git.') from exc
        yield
    finally:
        os.close(fd)


def _local_symref(git_dir, workspace, ref='HEAD'):
    head = _run_git_core(git_dir, workspace, ['symbolic-ref', '-q', '--no-recurse', ref], check=False)
    if head.returncode == 1:
        return ''  # detached HEAD
    if head.returncode:
        raise HandoffError('Não foi possível validar HEAD.')
    return head.stdout.rstrip('\n')


def _validate_origin_ref(origin: str) -> str:
    if (not origin.startswith('refs/heads/')
            or len(origin) <= len('refs/heads/')
            or origin.startswith(_PLAN_PREFIX)
            or any(ch.isspace() for ch in origin)):
        raise HandoffError('Git gerenciado exige uma branch local de origem válida.')
    return origin


def _oid_direct(root: Path, ws: Path, ref: str, label: str = 'Commit do plano') -> str:
    if _local_symref(root, ws, ref):
        raise HandoffError('A referência Git do plano não pode ser indireta.')
    oid = _run_git_core(root, ws, ['show-ref', '--verify', '--hash', ref]).stdout.strip()
    return require_sha1(oid, label)


def _parse_plan_record_ref(
    root: Path,
    ws: Path,
    ref_name: str,
    *,
    prefix: str,
    plan_id: str,
    runs_id: str,
) -> dict:
    expected_prefix = prefix + plan_id + '/' + runs_id + '/'
    if not ref_name.startswith(expected_prefix):
        raise HandoffError('Registro Git incompatível com os vínculos do plano.')
    base_raw, sep, origin = ref_name[len(expected_prefix):].partition('/')
    if not sep:
        raise HandoffError('Referência de origem ausente no registro Git do plano.')
    _validate_origin_ref(origin)
    base = require_sha1(base_raw, 'Base registrada do plano')
    tip = _oid_direct(root, ws, ref_name, 'Commit registrado')
    if _run_git_core(root, ws, ['show-ref', '--verify', '--quiet', origin], check=False).returncode == 0:
        if _local_symref(root, ws, origin):
            raise HandoffError('Referência de origem não pode ser simbólica.')
    if _run_git_core(root, ws, ['merge-base', '--is-ancestor', base, tip], check=False).returncode != 0:
        raise HandoffError('Histórico registrado inválido: base não é ancestral do commit registrado.')
    return {
        'origin_ref': origin,
        'plan_ref': _PLAN_PREFIX + plan_id,
        'record_ref': ref_name,
        'base_commit_sha': base,
        'tip_commit_sha': tip,
    }


def _inspect_active_workspace_state(root: Path, ws: Path) -> tuple[dict | None, str, str]:
    all_markers = _run_git_core(root, ws, ['for-each-ref', '--format=%(refname)', _BASE_PREFIX]).stdout.splitlines()
    all_plan_heads = _run_git_core(root, ws, ['for-each-ref', '--format=%(refname)', _PLAN_PREFIX]).stdout.splitlines()
    if len(all_markers) > 1 or len(all_plan_heads) > 1 or bool(all_markers) != bool(all_plan_heads):
        raise HandoffError('Vínculo Git ativo parcial ou corrompido no workspace.')
    if not all_markers:
        head = _local_symref(root, ws, 'HEAD')
        _validate_origin_ref(head)
        head_oid = _oid_direct(root, ws, head, 'Commit HEAD')
        return None, head, head_oid

    marker = all_markers[0]
    parts = marker[len(_BASE_PREFIX):].split('/', 3)
    if len(parts) != 4:
        raise HandoffError('Marcador Git ativo do plano em formato inválido.')
    active_plan_id = require_sha256(parts[0], 'Identidade do plano ativo')
    active_runs_id = require_sha256(parts[1], 'Vínculos do plano ativo')
    active_base = require_sha1(parts[2], 'Base do plano ativo')
    active_origin = _validate_origin_ref(parts[3])
    plan_head = all_plan_heads[0]
    if plan_head != _PLAN_PREFIX + active_plan_id:
        raise HandoffError('Branch de trabalho divergente do marcador ativo.')
    if _local_symref(root, ws, 'HEAD') != plan_head:
        raise HandoffError('HEAD diverge da branch de trabalho ativa do plano.')
    if _oid_direct(root, ws, active_origin, 'Commit da origem') != active_base:
        raise HandoffError('Referência de origem divergiu da base do plano ativo.')
    if _oid_direct(root, ws, marker, 'Commit do marcador') != active_base:
        raise HandoffError('Marcador do plano ativo diverge da base esperada.')
    active_tip = _oid_direct(root, ws, plan_head, 'Ponta do plano ativo')
    if _run_git_core(root, ws, ['merge-base', '--is-ancestor', active_base, active_tip], check=False).returncode != 0:
        raise HandoffError('Histórico ativo inválido: base não é ancestral da ponta do plano.')
    if (_run_git_core(root, ws, ['for-each-ref', '--count=1', _PROMOTED_PREFIX + active_plan_id + '/']).stdout.strip()
            or _run_git_core(root, ws, ['for-each-ref', '--count=1', _ABANDONED_PREFIX + active_plan_id + '/']).stdout.strip()):
        raise HandoffError('Estado Git parcial ou ambíguo: plano ativo já possui registro final.')
    return (
        {
            'plan_id': active_plan_id,
            'runs_id': active_runs_id,
            'origin_ref': active_origin,
            'plan_ref': plan_head,
            'base_commit_sha': active_base,
            'tip_commit_sha': active_tip,
        },
        plan_head,
        active_tip,
    )


def require_unmanaged_head(git_dir, workspace):
    head = _run_git_core(git_dir, workspace, ['symbolic-ref', '-q', 'HEAD'], check=False)
    if head.returncode not in (0, 1):
        raise HandoffError('Não foi possível verificar HEAD.')
    marker = _run_git_core(git_dir, workspace, ['for-each-ref', '--count=1', _BASE_PREFIX])
    plan_heads = _run_git_core(git_dir, workspace, ['for-each-ref', '--count=1', _PLAN_PREFIX])
    if head.stdout.startswith(_PLAN_PREFIX) or marker.stdout.strip() or plan_heads.stdout.strip():
        raise HandoffError('Workspace reservado a um plano. Retome com Git gerenciado.')


def has_active_plan_markers(git_dir: Path, workspace: Path) -> bool:
    """Indica se há vínculo ativo de plano sob refs/udh/plan/ no Git externo."""
    root, ws = _ensure_external_git_dir(git_dir, workspace)
    return bool(_run_git_core(root, ws, ['for-each-ref', '--count=1', _BASE_PREFIX]).stdout.strip())


class PlanBranch:
    """Uma branch de trabalho. A ref privada codifica a origem e fixa seu SHA."""

    def __init__(self, git_dir: Path, workspace: Path, plan_id: str, runs_id: str):
        self.root, self.ws = _ensure_external_git_dir(git_dir, workspace)
        self.plan_id = require_sha256(plan_id, 'Identidade do plano')
        self.runs_id = require_sha256(runs_id, 'Vínculos')
        self.ref = _PLAN_PREFIX + self.plan_id
        prefix = _BASE_PREFIX + self.plan_id + '/' + self.runs_id + '/'
        self._promoted_prefix = _PROMOTED_PREFIX + self.plan_id + '/'
        self._abandoned_prefix = _ABANDONED_PREFIX + self.plan_id + '/'
        head = _local_symref(self.root, self.ws)
        markers = self._markers()
        self.active = bool(markers)
        if self.active:
            if len(markers) != 1 or not markers[0].startswith(prefix):
                raise HandoffError('Vínculo Git parcial ou pertencente a outro plano.')
            base, _, self.origin = markers[0][len(prefix):].partition('/')
            self.base = require_sha1(base, 'Base do vínculo Git')
        else:
            self.origin = head
        _validate_origin_ref(self.origin)
        if not self.active:
            self.base = self._oid(self.origin)
        self.marker = prefix + self.base + '/' + self.origin
        self.tip = self._oid(self.ref) if self.active else self.base
        self.step_base = None
        self.validate()

    def _git(self, *args):
        return _run_git_core(self.root, self.ws, list(args)).stdout.rstrip('\n')

    def _markers(self):
        return self._git('for-each-ref', '--format=%(refname)', _BASE_PREFIX).splitlines()

    def _promoted_refs(self):
        return self._git('for-each-ref', '--format=%(refname)', self._promoted_prefix).splitlines()

    def _abandoned_refs(self):
        return self._git('for-each-ref', '--format=%(refname)', self._abandoned_prefix).splitlines()

    @property
    def promoted_ref(self) -> str:
        return self._promoted_prefix + self.runs_id + '/' + self.base + '/' + self.origin

    @property
    def abandoned_ref(self) -> str:
        return self._abandoned_prefix + self.runs_id + '/' + self.base + '/' + self.origin

    def _oid(self, ref):
        return _oid_direct(self.root, self.ws, ref)

    def validate(self):
        if self._promoted_refs():
            raise HandoffError('Plano já promovido para a referência de origem. Abra um novo plano aprovado.')
        if self._abandoned_refs():
            raise HandoffError('Plano já abandonado no Git gerenciado. Abra uma nova revisão aprovada ou novo plano.')
        expected = self.ref if self.active else self.origin
        if (_local_symref(self.root, self.ws) != expected or self._oid(self.origin) != self.base
                or self._markers() != ([self.marker] if self.active else [])):
            raise HandoffError('HEAD, origem ou vínculo do plano mudou. Inspecione o Git externo.')
        if self.active:
            if self._oid(self.marker) != self.base or self._oid(self.ref) != self.tip:
                raise HandoffError('A ponta ou a base do plano diverge da referência esperada.')
        elif self._git('for-each-ref', '--count=1', _PLAN_PREFIX):
            raise HandoffError('Branch de plano preexistente sem vínculo. Nenhuma alteração permitida.')

    @classmethod
    def read_promoted(cls, git_dir: Path, workspace: Path, plan_id: str, runs_id: str) -> dict | None:
        """Lê e valida o registro imutável de promoção de um plano já promovido."""
        root, ws = _ensure_external_git_dir(git_dir, workspace)
        norm_plan_id = require_sha256(plan_id, 'Identidade do plano')
        norm_runs_id = require_sha256(runs_id, 'Vínculos')
        if (_run_git_core(root, ws, ['for-each-ref', '--count=1', _BASE_PREFIX]).stdout.strip()
                or _run_git_core(root, ws, ['for-each-ref', '--count=1', _PLAN_PREFIX]).stdout.strip()):
            raise HandoffError('Workspace reservado a um plano ativo ou branch pendente.')
        if _run_git_core(
            root, ws, ['for-each-ref', '--count=1', _ABANDONED_PREFIX + norm_plan_id + '/'],
        ).stdout.strip():
            raise HandoffError('Plano já abandonado no Git gerenciado; não pode ser promovido.')
        refs = _run_git_core(
            root, ws, ['for-each-ref', '--format=%(refname)', _PROMOTED_PREFIX + norm_plan_id + '/'],
        ).stdout.splitlines()
        if not refs:
            return None
        if len(refs) != 1:
            raise HandoffError('Registro de promoção Git duplicado ou corrompido.')
        rec = _parse_plan_record_ref(
            root, ws, refs[0], prefix=_PROMOTED_PREFIX, plan_id=norm_plan_id, runs_id=norm_runs_id,
        )
        origin = rec['origin_ref']
        tip = rec['tip_commit_sha']
        origin_oid = _oid_direct(root, ws, origin, 'Commit da origem')
        if _local_symref(root, ws, 'HEAD') != origin or origin_oid != tip:
            raise HandoffError(
                'Plano já promovido anteriormente; HEAD ou referência de origem não corresponde mais à entrega promovida.'
            )
        return {
            'origin_ref': origin,
            'plan_ref': rec['plan_ref'],
            'promoted_ref': rec['record_ref'],
            'base_commit_sha': rec['base_commit_sha'],
            'promoted_commit_sha': tip,
        }

    @classmethod
    def read_abandoned(cls, git_dir: Path, workspace: Path, plan_id: str, runs_id: str) -> dict | None:
        """Lê e valida o registro imutável de abandono de um plano anteriormente abandonado."""
        root, ws = _ensure_external_git_dir(git_dir, workspace)
        norm_plan_id = require_sha256(plan_id, 'Identidade do plano')
        norm_runs_id = require_sha256(runs_id, 'Vínculos')
        active, _, _ = _inspect_active_workspace_state(root, ws)
        promoted_refs = _run_git_core(
            root, ws, ['for-each-ref', '--format=%(refname)', _PROMOTED_PREFIX + norm_plan_id + '/'],
        ).stdout.splitlines()
        abandoned_refs = _run_git_core(
            root, ws, ['for-each-ref', '--format=%(refname)', _ABANDONED_PREFIX + norm_plan_id + '/'],
        ).stdout.splitlines()
        if promoted_refs and abandoned_refs:
            raise HandoffError('Estado Git ambíguo: plano possui registros de promoção e abandono.')
        if not abandoned_refs:
            return None
        if active is not None and active['plan_id'] == norm_plan_id:
            raise HandoffError('Estado Git parcial: plano abandonado ainda possui vínculo ativo.')
        if len(abandoned_refs) != 1:
            raise HandoffError('Registro de abandono Git duplicado ou corrompido.')
        rec = _parse_plan_record_ref(
            root, ws, abandoned_refs[0], prefix=_ABANDONED_PREFIX, plan_id=norm_plan_id, runs_id=norm_runs_id,
        )
        return {
            'origin_ref': rec['origin_ref'],
            'plan_ref': rec['plan_ref'],
            'abandoned_ref': rec['record_ref'],
            'base_commit_sha': rec['base_commit_sha'],
            'abandoned_commit_sha': rec['tip_commit_sha'],
        }

    def activate(self):
        self.validate()
        clean = verify_worktree_clean(self.root, self.ws)
        if clean['head_commit_sha'] != self.tip:
            raise HandoffError('HEAD mudou antes de vincular o plano.')
        if not self.active:
            # Criação condicional das duas refs. Uma interrupção antes da troca
            # de HEAD deixa um vínculo incompleto que validate() recusa.
            _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
                f'verify {self.origin} {self.base}\n'
                f'create {self.marker} {self.base}\n'
                f'create {self.ref} {self.base}\n'
            ))
            if _local_symref(self.root, self.ws) != self.origin:
                raise HandoffError('HEAD mudou durante a criação da branch.')
            self._git('symbolic-ref', 'HEAD', self.ref)
            self.active = True
            self.validate()
        self.step_base = self.tip

    def _advance(self, sha):
        # Nunca mover HEAD implicitamente: mesmo uma troca externa de HEAD
        # não pode redirecionar a escrita para a branch de origem.
        self.validate()
        _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
            f'verify {self.origin} {self.base}\n'
            f'verify {self.marker} {self.base}\n'
            f'update {self.ref} {sha} {self.tip}\n'
        ))
        self.tip = sha
        self.validate()

    def commit_index(self, message):
        tree = self._git('write-tree')
        sha = self._git('commit-tree', tree, '-p', self.tip, '-m', message)
        self._advance(require_sha1(sha, 'Commit da tentativa'))

    def restore(self, sha):
        if not self.active or sha != self.step_base:
            raise HandoffError('Restauração fora da base do passo atual.')
        self._advance(sha)
        self._git('read-tree', '--reset', '-u', sha)
        self.validate()
        self._git('clean', '-fdx')
        self.validate()

    def promote(self) -> dict:
        """Promove a branch do plano por fast-forward estrito, retorna HEAD à origem e grava ref privada."""
        if not self.active:
            raise HandoffError('Plano sem branch de trabalho ativa para promover.')
        self.validate()
        clean = verify_worktree_clean(self.root, self.ws)
        if clean['head_commit_sha'] != self.tip:
            raise HandoffError('HEAD diverge da ponta esperada antes da promoção.')
        expected_snap = clean['worktree_snapshot_sha256']
        if _run_git_core(
            self.root, self.ws, ['merge-base', '--is-ancestor', self.base, self.tip], check=False,
        ).returncode != 0:
            raise HandoffError('Promoção exige fast-forward estrito a partir da referência de origem.')

        promoted = self.promoted_ref
        # Etapa 1: avançar referência de origem (fast-forward estrito; update verifica base).
        _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
            f'verify {self.marker} {self.base}\n'
            f'verify {self.ref} {self.tip}\n'
            f'update {self.origin} {self.tip} {self.base}\n'
        ))
        # Etapa 2: retornar HEAD simbólico para a origem sem alterar árvore/índice.
        if (_local_symref(self.root, self.ws) != self.ref
                or self._oid(self.origin) != self.tip
                or self._oid(self.ref) != self.tip):
            raise HandoffError('Estado Git divergente durante troca de HEAD na promoção.')
        self._git('symbolic-ref', 'HEAD', self.origin)
        # Etapa 3: registrar promoção imutável e remover marcador e branch temporária.
        if _local_symref(self.root, self.ws) != self.origin:
            raise HandoffError('HEAD não aponta para a origem após a troca simbólica.')
        _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
            f'verify {self.origin} {self.tip}\n'
            f'create {promoted} {self.tip}\n'
            f'delete {self.marker} {self.base}\n'
            f'delete {self.ref} {self.tip}\n'
        ))

        self.active = False
        if (_local_symref(self.root, self.ws) != self.origin
                or self._oid(self.origin) != self.tip
                or self._oid(promoted) != self.tip
                or self._markers()
                or self._git('for-each-ref', '--count=1', _PLAN_PREFIX)):
            raise HandoffError('Estado Git inconsistente após finalização da promoção.')
        final_clean = verify_worktree_clean(self.root, self.ws)
        if final_clean['head_commit_sha'] != self.tip or final_clean['worktree_snapshot_sha256'] != expected_snap:
            raise HandoffError('Worktree divergiu após finalização da promoção.')
        return {
            'origin_ref': self.origin,
            'plan_ref': self.ref,
            'promoted_ref': promoted,
            'base_commit_sha': self.base,
            'promoted_commit_sha': self.tip,
        }

    def abandon(self) -> dict:
        """Registra abandono imutável preservando a ponta, retorna HEAD e restaura a cópia de trabalho à origem."""
        if not self.active:
            raise HandoffError('Plano sem branch de trabalho ativa para abandonar.')
        self.validate()
        clean = verify_worktree_clean(self.root, self.ws)
        if clean['head_commit_sha'] != self.tip:
            raise HandoffError('HEAD diverge da ponta esperada antes do abandono.')
        if _run_git_core(
            self.root, self.ws, ['merge-base', '--is-ancestor', self.base, self.tip], check=False,
        ).returncode != 0:
            raise HandoffError('Abandono exige que a referência de origem seja ancestral da ponta do plano.')

        abandoned = self.abandoned_ref
        # Etapa 1: registrar ref imutável de abandono preservando a ponta atual.
        _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
            f'verify {self.origin} {self.base}\n'
            f'verify {self.marker} {self.base}\n'
            f'verify {self.ref} {self.tip}\n'
            f'create {abandoned} {self.tip}\n'
        ))
        # Etapa 2: retornar HEAD simbólico para a referência de origem.
        if (_local_symref(self.root, self.ws) != self.ref
                or self._oid(self.origin) != self.base
                or self._oid(self.ref) != self.tip
                or self._oid(abandoned) != self.tip):
            raise HandoffError('Estado Git divergente durante troca de HEAD no abandono.')
        self._git('symbolic-ref', 'HEAD', self.origin)
        # Etapa 3: restaurar índice e cópia de trabalho para a base original.
        if (_local_symref(self.root, self.ws) != self.origin
                or self._oid(self.origin) != self.base
                or self._oid(abandoned) != self.tip):
            raise HandoffError('Estado Git divergente antes da restauração no abandono.')
        self._git('read-tree', '--reset', '-u', self.base)
        self._git('clean', '-fdx')
        restored = verify_worktree_clean(self.root, self.ws)
        if restored['head_commit_sha'] != self.base:
            raise HandoffError('Worktree não retornou para o commit base durante o abandono.')
        # Etapa 4: remover marcador e branch temporária mantendo o registro imutável.
        if _local_symref(self.root, self.ws) != self.origin:
            raise HandoffError('HEAD não aponta para a origem antes de finalizar o abandono.')
        _run_git_core(self.root, self.ws, ['update-ref', '--no-deref', '--stdin'], stdin=(
            f'verify {self.origin} {self.base}\n'
            f'verify {abandoned} {self.tip}\n'
            f'delete {self.marker} {self.base}\n'
            f'delete {self.ref} {self.tip}\n'
        ))

        self.active = False
        if (_local_symref(self.root, self.ws) != self.origin
                or self._oid(self.origin) != self.base
                or self._oid(abandoned) != self.tip
                or self._markers()
                or self._git('for-each-ref', '--count=1', _PLAN_PREFIX)):
            raise HandoffError('Estado Git inconsistente após finalização do abandono.')
        final_clean = verify_worktree_clean(self.root, self.ws)
        if final_clean['head_commit_sha'] != self.base:
            raise HandoffError('Worktree divergiu após finalização do abandono.')
        return {
            'origin_ref': self.origin,
            'plan_ref': self.ref,
            'abandoned_ref': abandoned,
            'base_commit_sha': self.base,
            'abandoned_commit_sha': self.tip,
        }


def _is_worktree_clean_readonly(root: Path, ws: Path, expected_head_sha: str) -> bool:
    file_hashes = scan_worktree_physical(ws)
    status_bytes = _run_git_core_bytes(root, ws, ['--no-optional-locks', 'status', '--porcelain', '--ignored']).stdout
    try:
        status_text = status_bytes.decode('utf-8', errors='strict')
    except UnicodeDecodeError as exc:
        raise HandoffError('Caminho Git inválido em UTF-8.') from exc
    if status_text.strip():
        return False
    tracked = _verify_git_index_and_tree_modes(root, ws)
    if tracked != set(file_hashes.keys()):
        return False
    head_sha = require_sha1(
        _run_git_core(root, ws, ['rev-parse', 'HEAD']).stdout.strip(),
        'Commit HEAD',
    )
    if head_sha != expected_head_sha:
        raise HandoffError('HEAD diverge da ponta esperada na leitura de estado.')
    return True


def _decode_git_z_path(raw: bytes) -> str:
    try:
        path = raw.decode('utf-8', errors='strict')
    except UnicodeDecodeError as exc:
        raise HandoffError('Caminho Git inválido em UTF-8.') from exc
    if not path:
        raise HandoffError('Caminho Git vazio em diff.')
    return path


def _read_plan_diff_summary(
    root: Path,
    ws: Path,
    base_sha: str,
    tip_sha: str,
    *,
    max_commits: int,
    max_files: int,
) -> dict:
    if base_sha == tip_sha:
        return {
            'commits': (),
            'commits_truncated': False,
            'changed_files': (),
            'files_truncated': False,
            'files_changed': 0,
            'total_additions': 0,
            'total_deletions': 0,
        }

    rev_lines = _run_git_core(
        root, ws, ['rev-list', '--topo-order', '--reverse', f'{base_sha}..{tip_sha}'],
    ).stdout.splitlines()
    all_commits = [require_sha1(line.strip(), 'Commit do histórico do plano') for line in rev_lines if line.strip()]
    commits_truncated = len(all_commits) > max_commits
    commits = tuple(all_commits[:max_commits])

    ns_raw = _run_git_core_bytes(
        root, ws, ['diff-tree', '-r', '--no-commit-id', '--no-renames', '-z', '--name-status', base_sha, tip_sha],
    ).stdout
    nu_raw = _run_git_core_bytes(
        root, ws, ['diff-tree', '-r', '--no-commit-id', '--no-renames', '-z', '--numstat', base_sha, tip_sha],
    ).stdout

    status_by_path: dict[str, str] = {}
    if ns_raw:
        if not ns_raw.endswith(b'\x00'):
            raise HandoffError('Saída inválida de git diff-tree --name-status.')
        tokens = ns_raw[:-1].split(b'\x00')
        if len(tokens) % 2 != 0:
            raise HandoffError('Saída desalinhada de git diff-tree --name-status.')
        for idx in range(0, len(tokens), 2):
            try:
                st = tokens[idx].decode('ascii', errors='strict')
            except UnicodeDecodeError as exc:
                raise HandoffError('Status inválido em git diff-tree --name-status.') from exc
            if st not in ('A', 'M', 'D', 'T'):
                raise HandoffError(f'Status de arquivo inesperado em diff-tree: {st}')
            path = _decode_git_z_path(tokens[idx + 1])
            if path in status_by_path:
                raise HandoffError(f'Caminho duplicado em diff-tree --name-status: {path}')
            status_by_path[path] = st

    stats_by_path: dict[str, tuple[int | None, int | None]] = {}
    if nu_raw:
        if not nu_raw.endswith(b'\x00'):
            raise HandoffError('Saída inválida de git diff-tree --numstat.')
        for rec in nu_raw[:-1].split(b'\x00'):
            parts = rec.split(b'\t', 2)
            if len(parts) != 3:
                raise HandoffError('Saída desalinhada de git diff-tree --numstat.')
            add_b, del_b, path_b = parts
            path = _decode_git_z_path(path_b)
            if path in stats_by_path:
                raise HandoffError(f'Caminho duplicado em diff-tree --numstat: {path}')
            if add_b == b'-' and del_b == b'-':
                stats_by_path[path] = (None, None)
            elif add_b.isdigit() and del_b.isdigit():
                stats_by_path[path] = (int(add_b), int(del_b))
            else:
                raise HandoffError('Contadores inválidos em git diff-tree --numstat.')

    if set(status_by_path.keys()) != set(stats_by_path.keys()):
        raise HandoffError('Divergência entre name-status e numstat no diff do plano.')

    sorted_paths = sorted(status_by_path.keys())
    files_changed = len(sorted_paths)
    total_additions = sum(a for a, _ in stats_by_path.values() if a is not None)
    total_deletions = sum(d for _, d in stats_by_path.values() if d is not None)
    files_truncated = files_changed > max_files
    changed_files = tuple(
        {
            'path': path,
            'status': status_by_path[path],
            'additions': stats_by_path[path][0],
            'deletions': stats_by_path[path][1],
        }
        for path in sorted_paths[:max_files]
    )
    return {
        'commits': commits,
        'commits_truncated': commits_truncated,
        'changed_files': changed_files,
        'files_truncated': files_truncated,
        'files_changed': files_changed,
        'total_additions': total_additions,
        'total_deletions': total_deletions,
    }


def inspect_plan_git_status(
    git_dir: Path,
    workspace: Path,
    plan_id: str,
    runs_id: str,
    *,
    max_commits: int = PLAN_STATUS_MAX_COMMITS,
    max_files: int = PLAN_STATUS_MAX_FILES,
) -> dict:
    """Lê deterministicamente o estado e o resumo de diff do plano no Git externo sem mutações."""
    root, ws = _ensure_external_git_dir(git_dir, workspace)
    norm_plan_id = require_sha256(plan_id, 'Identidade do plano')
    norm_runs_id = require_sha256(runs_id, 'Vínculos')
    if type(max_commits) is not int or max_commits <= 0 or type(max_files) is not int or max_files <= 0:
        raise HandoffError('Limites de leitura de status Git devem ser inteiros positivos.')

    active, raw_head, raw_head_oid = _inspect_active_workspace_state(root, ws)
    promoted_refs = _run_git_core(
        root, ws, ['for-each-ref', '--format=%(refname)', _PROMOTED_PREFIX + norm_plan_id + '/'],
    ).stdout.splitlines()
    abandoned_refs = _run_git_core(
        root, ws, ['for-each-ref', '--format=%(refname)', _ABANDONED_PREFIX + norm_plan_id + '/'],
    ).stdout.splitlines()

    if promoted_refs and abandoned_refs:
        raise HandoffError('Estado Git ambíguo: plano possui registros de promoção e abandono.')
    if len(promoted_refs) > 1 or len(abandoned_refs) > 1:
        raise HandoffError('Registro Git duplicado ou corrompido para o plano.')

    empty_diff = {
        'commits': (),
        'commits_truncated': False,
        'changed_files': (),
        'files_truncated': False,
        'files_changed': 0,
        'total_additions': 0,
        'total_deletions': 0,
    }
    plan_ref = _PLAN_PREFIX + norm_plan_id

    if active is not None and active['plan_id'] == norm_plan_id:
        if active['runs_id'] != norm_runs_id or promoted_refs or abandoned_refs:
            raise HandoffError('Vínculo ativo incompatível ou estado ambíguo do plano.')
        worktree_clean = _is_worktree_clean_readonly(root, ws, active['tip_commit_sha'])
        diff = _read_plan_diff_summary(
            root, ws, active['base_commit_sha'], active['tip_commit_sha'],
            max_commits=max_commits, max_files=max_files,
        )
        return {
            'state': 'ACTIVE',
            'plan_id': norm_plan_id,
            'runs_id': norm_runs_id,
            'origin_ref': active['origin_ref'],
            'plan_ref': plan_ref,
            'record_ref': None,
            'base_commit_sha': active['base_commit_sha'],
            'tip_commit_sha': active['tip_commit_sha'],
            'head_ref': active['plan_ref'],
            'head_commit_sha': active['tip_commit_sha'],
            'worktree_clean': worktree_clean,
            **diff,
        }

    if promoted_refs or abandoned_refs:
        is_promoted = bool(promoted_refs)
        prefix = _PROMOTED_PREFIX if is_promoted else _ABANDONED_PREFIX
        ref_name = promoted_refs[0] if is_promoted else abandoned_refs[0]
        rec = _parse_plan_record_ref(root, ws, ref_name, prefix=prefix, plan_id=norm_plan_id, runs_id=norm_runs_id)
        diff = _read_plan_diff_summary(
            root, ws, rec['base_commit_sha'], rec['tip_commit_sha'],
            max_commits=max_commits, max_files=max_files,
        )
        return {
            'state': 'PROMOTED' if is_promoted else 'ABANDONED',
            'plan_id': norm_plan_id,
            'runs_id': norm_runs_id,
            'origin_ref': rec['origin_ref'],
            'plan_ref': plan_ref,
            'record_ref': rec['record_ref'],
            'base_commit_sha': rec['base_commit_sha'],
            'tip_commit_sha': rec['tip_commit_sha'],
            'head_ref': None if active is not None else raw_head,
            'head_commit_sha': None if active is not None else raw_head_oid,
            'worktree_clean': None,
            **diff,
        }

    if active is not None:
        return {
            'state': 'OTHER_PLAN_ACTIVE',
            'plan_id': norm_plan_id,
            'runs_id': norm_runs_id,
            'origin_ref': None,
            'plan_ref': plan_ref,
            'record_ref': None,
            'base_commit_sha': None,
            'tip_commit_sha': None,
            'head_ref': None,
            'head_commit_sha': None,
            'worktree_clean': None,
            **empty_diff,
        }

    return {
        'state': 'NOT_STARTED',
        'plan_id': norm_plan_id,
        'runs_id': norm_runs_id,
        'origin_ref': raw_head,
        'plan_ref': plan_ref,
        'record_ref': None,
        'base_commit_sha': raw_head_oid,
        'tip_commit_sha': None,
        'head_ref': raw_head,
        'head_commit_sha': raw_head_oid,
        'worktree_clean': None,
        **empty_diff,
    }


def commit_handoff_snapshot(
    git_dir: Path,
    workspace: Path,
    *,
    message: str = 'udh: handoff snapshot',
    branch: PlanBranch | None = None,
) -> dict:
    """Valida fisicamente o worktree, cria commit de handoff determinístico no Core e calcula snapshot 1:1."""
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    if branch is None:
        require_unmanaged_head(git_resolved, ws_resolved)
    else:
        if not branch.active or (branch.root, branch.ws) != (git_resolved, ws_resolved):
            raise HandoffError('Branch inativa ou de outro workspace.')
        branch.validate()
    scan_worktree_physical(ws_resolved)
    _run_git_core(git_resolved, ws_resolved, ['add', '-A', '-f'])
    diff_cached = _run_git_core(git_resolved, ws_resolved, ['diff', '--cached', '--quiet'], check=False)
    if diff_cached.returncode == 1:
        if branch is None:
            require_unmanaged_head(git_resolved, ws_resolved)
            _run_git_core(git_resolved, ws_resolved, ['commit', '--no-verify', '-m', message])
        else:
            branch.commit_index(message)
    elif diff_cached.returncode != 0:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: erro ao inspecionar diff staged de handoff.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )

    clean = verify_worktree_clean(git_resolved, ws_resolved)
    if branch is not None:
        branch.validate()
        if branch.tip != clean['head_commit_sha']:
            raise HandoffError('HEAD mudou durante a captura do snapshot.')
    return clean


def verify_worktree_clean(git_dir: Path, workspace: Path) -> dict:
    """Confere árvore 100% limpa, correspondência física 1:1 com git ls-files e ausência de entradas proibidas."""
    git_resolved, ws_resolved = _ensure_external_git_dir(git_dir, workspace)
    file_hashes = scan_worktree_physical(ws_resolved)
    status = _run_git_core(git_resolved, ws_resolved, ['--no-optional-locks', 'status', '--porcelain', '--ignored'])
    if status.stdout.strip():
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: worktree sujo ou contendo arquivos não rastreados/ignorados.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    tracked = _verify_git_index_and_tree_modes(git_resolved, ws_resolved)
    if tracked != set(file_hashes.keys()):
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: worktree físico diverge de git ls-files.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    head_sha = require_sha1(
        _run_git_core(git_resolved, ws_resolved, ['rev-parse', 'HEAD']).stdout.strip(),
        'Commit HEAD',
    )
    return {
        'head_commit_sha': head_sha,
        'worktree_snapshot_sha256': _compute_snapshot_sha256(file_hashes),
        'files': file_hashes,
    }


def _changed_files_between(git_dir: Path, workspace: Path, base_sha: str, head_sha: str) -> list[str]:
    if base_sha == head_sha:
        return []
    diff = _run_git_core(git_dir, workspace, ['diff', '--name-only', f'{base_sha}..{head_sha}'])
    return sorted(line.strip() for line in diff.stdout.splitlines() if line.strip())


def _verify_evidence_in_trust_store(
    trust_store: TrustStore,
    run: Run,
    evidence_hashes: Sequence[str],
) -> list[dict]:
    by_hash = {
        ev.evidence_sha256: ev
        for ev in run.evidence_refs
        if ev.collector_route == 'TRUSTED_EXECUTOR'
    }
    run_ev_root = (trust_store.root / 'evidence' / run.run_id).resolve()
    verified: list[dict] = []

    for ev_hash in evidence_hashes:
        ev = by_hash.get(ev_hash)
        if ev is None:
            raise HandoffError(
                f'HANDOFF_EVIDENCE_MISMATCH: hash de evidência {ev_hash} ausente ou sem rota TRUSTED_EXECUTOR.',
                reason_code='HANDOFF_EVIDENCE_MISMATCH',
            )
        raw_ref = Path(ev.summary_ref)
        ref_path = raw_ref if raw_ref.is_absolute() else (trust_store.root / raw_ref)
        try:
            resolved_ref = ref_path.resolve(strict=True)
        except OSError as error:
            raise HandoffError(
                f'HANDOFF_EVIDENCE_MISMATCH: arquivo oficial de evidência ausente em {ev.summary_ref}.',
                reason_code='HANDOFF_EVIDENCE_MISMATCH',
            ) from error
        if not resolved_ref.is_relative_to(run_ev_root):
            raise HandoffError(
                'HANDOFF_EVIDENCE_MISMATCH: referência de evidência fora do domínio oficial da TrustStore.',
                reason_code='HANDOFF_EVIDENCE_MISMATCH',
            )
        try:
            raw = _read_regular_nofollow(ref_path)
            actual_hash = hashlib.sha256(raw).hexdigest()
            parsed = strict_json_loads(raw.decode('utf-8'), 'Relatório oficial de evidência')
        except (CoreError, OSError, UnicodeDecodeError) as error:
            raise HandoffError(
                f'HANDOFF_EVIDENCE_MISMATCH: falha ao verificar evidência oficial na TrustStore: {error}',
                reason_code='HANDOFF_EVIDENCE_MISMATCH',
            ) from error
        if actual_hash != ev.evidence_sha256 or not isinstance(parsed, dict):
            raise HandoffError(
                'HANDOFF_EVIDENCE_MISMATCH: SHA-256 do arquivo na TrustStore diverge da evidência registrada.',
                reason_code='HANDOFF_EVIDENCE_MISMATCH',
            )
        verified.append({
            'evidence_id': ev.evidence_id,
            'kind': ev.kind,
            'verdict': ev.verdict,
            'evidence_sha256': ev.evidence_sha256,
            'artifact_digest': ev.artifact_digest,
            'at_version': ev.at_version,
            'summary_ref': ev.summary_ref,
        })
    return verified


def _assert_no_conversational_keys(obj, *, path: str = '$') -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(key, str) and key.lower() in FORBIDDEN_CONVERSATIONAL_KEYS:
                raise HandoffError(
                    f'HANDOFF_INTEGRITY_VIOLATION: chave conversacional proibida no HandoffPacket: {path}.{key}.',
                    reason_code='HANDOFF_INTEGRITY_VIOLATION',
                )
            _assert_no_conversational_keys(value, path=f'{path}.{key}')
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_conversational_keys(item, path=f'{path}[{idx}]')


def verify_handoff_packet(packet: dict) -> dict:
    """Valida integridade estrutural, packet_sha256 e ausência programática de chaves conversacionais."""
    if not isinstance(packet, dict):
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: HandoffPacket deve ser objeto JSON.')
    if type(packet.get('schema_version')) is not int or packet.get('schema_version') != HANDOFF_SCHEMA_VERSION:
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: schema_version do HandoffPacket inválido.')
    _assert_no_conversational_keys(packet)

    required_keys = {
        'schema_version', 'packet_sha256', 'run_id', 'run_revision', 'checkpoint_id',
        'spec_id', 'spec_version', 'ticket_id', 'last_confirmed_step',
        'from_adapter', 'to_adapter', 'git', 'evidence', 'task_contract',
    }
    if set(packet.keys()) != required_keys:
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: conjunto de chaves do HandoffPacket fora do contrato.')

    try:
        require_canonical_uuid(packet['run_id'], 'run_id no HandoffPacket')
        require_canonical_uuid(packet['checkpoint_id'], 'checkpoint_id no HandoffPacket')
        if type(packet['run_revision']) is not int or packet['run_revision'] < 0:
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: run_revision inválido no HandoffPacket.')
        require_text(packet['spec_id'], 'spec_id no HandoffPacket')
        require_text(packet['spec_version'], 'spec_version no HandoffPacket')
        if packet['ticket_id'] is not None:
            require_text(packet['ticket_id'], 'ticket_id no HandoffPacket')
        require_text(packet['last_confirmed_step'], 'last_confirmed_step no HandoffPacket')
        require_text(packet['from_adapter'], 'from_adapter no HandoffPacket')
        require_text(packet['to_adapter'], 'to_adapter no HandoffPacket')

        git_info = packet['git']
        if not isinstance(git_info, dict):
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: bloco git inválido no HandoffPacket.')
        require_sha1(git_info.get('base_commit_sha'), 'base_commit_sha')
        require_sha1(git_info.get('head_commit_sha'), 'head_commit_sha')
        require_sha256(git_info.get('worktree_snapshot_sha256'), 'worktree_snapshot_sha256')
        if not isinstance(git_info.get('changed_files'), list):
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: changed_files inválido no HandoffPacket.')

        if not isinstance(packet['evidence'], list):
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: evidence inválido no HandoffPacket.')
        task_contract = packet['task_contract']
        if not isinstance(task_contract, dict):
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: task_contract inválido no HandoffPacket.')
        require_text(task_contract.get('objective'), 'task_contract.objective')
        if not isinstance(task_contract.get('acceptance_criteria'), list) or not task_contract['acceptance_criteria']:
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: acceptance_criteria obrigatório no HandoffPacket.')
        if not isinstance(task_contract.get('allowed_tools'), list):
            raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: allowed_tools inválido no HandoffPacket.')

        expected_sha = require_sha256(packet['packet_sha256'], 'packet_sha256')
    except HandoffError:
        raise
    except CoreError as error:
        raise HandoffError(f'HANDOFF_INTEGRITY_VIOLATION: {error}', reason_code='HANDOFF_INTEGRITY_VIOLATION') from error
    without_hash = {k: v for k, v in packet.items() if k != 'packet_sha256'}
    recomputed = hashlib.sha256(_canonical_json_bytes(without_hash)).hexdigest()
    if recomputed != expected_sha:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: packet_sha256 não confere com o conteúdo canônico do HandoffPacket.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    return packet


def build_handoff_packet(
    *,
    core_service: CoreService,
    trust_store: TrustStore,
    run_id: str,
    git_dir: Path,
    workspace: Path,
    from_adapter: str,
    to_adapter: str,
    objective: str,
    acceptance_criteria: Sequence[str],
    allowed_tools: Sequence[str],
    conformant_adapters: Sequence[str] | None = None,
    env_probes=None,
    manifest_path: Path | None = None,
    opencode_manifest_path: Path | None = None,
) -> dict:
    """Valida estado autoritativo (SQLite v4 + Git externo + TrustStore + Política v2) e monta HandoffPacket."""
    run = core_service.show(run_id)
    if run.schema_version != 4 or run.state != 'IN_PROGRESS':
        raise HandoffError(
            f'HANDOFF_INTEGRITY_VIOLATION: handoff exige banco v4 em IN_PROGRESS (atual: v{run.schema_version}, {run.state}).',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    if not run.checkpoints:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: nenhum checkpoint F-03 registrado para a execução.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    latest = run.checkpoints[-1]
    if latest.run_revision != run.revision:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: último checkpoint F-03 está obsoleto em relação à revisão da execução.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    if latest.has_unknown_pendencies:
        raise HandoffError(
            'UNKNOWN_PENDENCY_ACTIVE: existe pendência UNKNOWN ativa no último checkpoint F-03.',
            reason_code='UNKNOWN_PENDENCY_ACTIVE',
        )
    if not latest.base_commit_sha or not latest.head_commit_sha or not latest.worktree_snapshot_sha256:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: checkpoint F-03 incompleto (base/head/snapshot ausente).',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )

    clean = verify_worktree_clean(git_dir, workspace)
    if clean['head_commit_sha'] != latest.head_commit_sha:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: HEAD do worktree diverge de head_commit_sha do checkpoint F-03.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )
    if clean['worktree_snapshot_sha256'] != latest.worktree_snapshot_sha256:
        raise HandoffError(
            'HANDOFF_INTEGRITY_VIOLATION: snapshot físico do worktree diverge do checkpoint F-03.',
            reason_code='HANDOFF_INTEGRITY_VIOLATION',
        )

    verified_evidence = _verify_evidence_in_trust_store(trust_store, run, latest.evidence_hashes)

    # Verifica autorização de execução do adaptador de destino sob Política v2 e ADR-026
    if conformant_adapters is not None:
        select_adapter(conformant_adapters, requested=to_adapter)
        auth = core_service.policy(
            run.run_id,
            'EXECUTE_AGENT',
            preflight_status='READY',
            conformant_adapters=tuple(conformant_adapters),
            adapter=to_adapter,
        )
    else:
        auth = core_service.authorize_agent_execution(
            run.run_id,
            store_dir=trust_store.root,
            adapter=to_adapter,
            env_probes=env_probes,
            manifest_path=manifest_path,
            opencode_manifest_path=opencode_manifest_path,
        )
    if auth.get('decision') != 'ALLOW':
        raise HandoffError(
            f"HANDOFF_UNAUTHORIZED: adaptador de destino '{to_adapter}' não autorizado ({auth.get('reason_code')}).",
            reason_code='HANDOFF_UNAUTHORIZED',
        )

    require_text(from_adapter, 'Adaptador de origem')
    require_text(to_adapter, 'Adaptador de destino')
    require_text(objective, 'Objetivo da tarefa')
    criteria_list = [require_text(item, 'Critério de aceite') for item in acceptance_criteria]
    if not criteria_list:
        raise HandoffError('HANDOFF_INTEGRITY_VIOLATION: acceptance_criteria não pode ser vazio.')
    tools_list = [require_text(item, 'Ferramenta autorizada') for item in allowed_tools]

    changed_files = _changed_files_between(git_dir, workspace, latest.base_commit_sha, latest.head_commit_sha)
    body = {
        'schema_version': HANDOFF_SCHEMA_VERSION,
        'run_id': run.run_id,
        'run_revision': run.revision,
        'checkpoint_id': latest.checkpoint_id,
        'spec_id': run.spec_id,
        'spec_version': run.spec_version,
        'ticket_id': run.ticket_id,
        'last_confirmed_step': latest.last_confirmed_step,
        'from_adapter': from_adapter,
        'to_adapter': to_adapter,
        'git': {
            'base_commit_sha': latest.base_commit_sha,
            'head_commit_sha': latest.head_commit_sha,
            'worktree_snapshot_sha256': latest.worktree_snapshot_sha256,
            'changed_files': changed_files,
        },
        'evidence': verified_evidence,
        'task_contract': {
            'objective': objective,
            'acceptance_criteria': criteria_list,
            'allowed_tools': tools_list,
        },
    }
    packet_sha256 = hashlib.sha256(_canonical_json_bytes(body)).hexdigest()
    packet = {**body, 'packet_sha256': packet_sha256}
    return verify_handoff_packet(packet)


def render_handoff_prompt(packet: dict) -> str:
    """Gera prompt determinístico e mínimo para o 2º agente apenas com estado autoritativo verificado."""
    verified = verify_handoff_packet(packet)
    serialized = json.dumps(verified, sort_keys=True, indent=2, ensure_ascii=False)
    return (
        'Pacote de handoff autoritativo UDH (ADR-011/ADR-027; sem histórico conversacional anterior).\n'
        'Continue o trabalho a partir do worktree verificado abaixo para satisfazer o task_contract:\n\n'
        f'{serialized}\n'
    )
