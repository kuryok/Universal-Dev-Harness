"""Ledger transacional do fluxo opt-in de dependências."""

from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .dependency_policy import (
    ScriptExceptionApproval, get_builtin_dependency_profile, parse_untrusted_manifest, validate_lockfile,
)
from ..core.domain import CoreError, require_canonical_uuid, require_sha1, require_timestamp, strict_json_loads


class DependencyWorkflowError(CoreError):
    def __init__(self, reason_code):
        super().__init__(reason_code)
        self.reason_code = reason_code


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def safe_path(value):
    if (type(value) is not str or not 0 < len(value) <= 4095
            or any(not re.fullmatch(r'[A-Za-z0-9_.+-]{1,255}', part) or part in ('.', '..')
                   for part in value.split('/'))):
        raise DependencyWorkflowError('INVALID_DEPENDENCY_PATH')
    return value


GENERATION_FIELDS = ('change_id', 'spec_version', 'spec_sha256', 'approval_revision', 'plan_sha256')
CONTRACT_FIELDS = {
    'target_commit_sha', 'requirements_path', 'build_entrypoint', 'artifact_entrypoint',
    'stack_profile', 'user_mode', 'developer_adapter',
}


def validate_contract(value):
    if type(value) is not dict or value.keys() != CONTRACT_FIELDS:
        raise DependencyWorkflowError('INVALID_DEPENDENCY_CONTRACT')
    require_sha1(value['target_commit_sha'], 'Commit do contrato')
    safe_path(value['requirements_path'])
    for key in ('build_entrypoint', 'artifact_entrypoint'):
        if not safe_path(value[key]).endswith('.py'):
            raise DependencyWorkflowError('INVALID_DEPENDENCY_ENTRYPOINT')
    get_builtin_dependency_profile(value['stack_profile'])
    if value['user_mode'] not in ('beginner', 'advanced') or value['developer_adapter'] not in ('pi', 'opencode'):
        raise DependencyWorkflowError('INVALID_DEPENDENCY_CONTRACT')
    return value


def _sha(field, *, nullable=False, length=64):
    check = f"length({field}) = {length} AND {field} NOT GLOB '*[^0-9a-f]*'"
    if nullable:
        check = f'{field} IS NULL OR ({check})'
    return f'TEXT {"" if nullable else "NOT NULL "}CHECK ({check})'


def _utc(field):
    return f"TEXT NOT NULL CHECK (substr({field}, -1) = 'Z' AND julianday({field}) IS NOT NULL)"


_RUN = 'run_id TEXT NOT NULL REFERENCES runs(id), run_revision INTEGER NOT NULL CHECK (run_revision >= 0)'
_EVIDENCE = f'evidence_ref TEXT NOT NULL, evidence_sha256 {_sha("evidence_sha256")}'
_CONTRACTS = f"""CREATE TABLE run_dependency_contracts (
    {_RUN}, request_id TEXT NOT NULL UNIQUE, request_sha256 {_sha('request_sha256')},
    spec_generation_sha256 {_sha('spec_generation_sha256')}, build_contract_sha256 {_sha('build_contract_sha256')},
    build_contract_json TEXT NOT NULL, created_at {_utc('created_at')}, PRIMARY KEY (run_id),
    CHECK (run_revision = 0)
) STRICT"""
_APPROVALS = f"""CREATE TABLE dependency_script_approvals (
    {_RUN}, request_id TEXT NOT NULL UNIQUE, request_sha256 {_sha('request_sha256')},
    name TEXT NOT NULL, version TEXT NOT NULL, sha256 {_sha('sha256')},
    source TEXT NOT NULL CHECK (source = 'advanced_user_decision'),
    actor_route TEXT NOT NULL CHECK (actor_route = 'OPERATOR_LOCAL'),
    reason TEXT NOT NULL, approved_at {_utc('approved_at')},
    PRIMARY KEY (run_id, run_revision, name, version, sha256)
) STRICT"""
_DECISIONS = f"""CREATE TABLE run_dependency_decisions (
    decision_id INTEGER PRIMARY KEY, {_RUN}, attempt_id TEXT NOT NULL UNIQUE,
    spec_generation_sha256 {_sha('spec_generation_sha256')}, build_contract_sha256 {_sha('build_contract_sha256')},
    stack_profile TEXT NOT NULL CHECK (stack_profile IN ('python3-stdlib-web-v1','python3-wheels-web-v1')),
    profile_policy_sha256 {_sha('profile_policy_sha256')}, route_policy_sha256 {_sha('route_policy_sha256', nullable=True)},
    manifest_sha256 {_sha('manifest_sha256')}, manifest_payload_json TEXT NOT NULL,
    lockfile_sha256 {_sha('lockfile_sha256', nullable=True)}, lockfile_payload_json TEXT,
    baseline_decision_id INTEGER REFERENCES run_dependency_decisions(decision_id),
    user_mode TEXT NOT NULL CHECK (user_mode IN ('beginner','advanced')),
    requested_mode TEXT NOT NULL CHECK (requested_mode IN ('FAST','STANDARD','DEEP')),
    effective_mode TEXT NOT NULL CHECK (effective_mode IN ('FAST','STANDARD','DEEP')),
    mode_elevated INTEGER NOT NULL CHECK (mode_elevated IN (0,1)), elevation_reason_code TEXT,
    verdict TEXT NOT NULL CHECK (verdict IN ('ALLOW','DENY')), reason_code TEXT NOT NULL,
    target_python_version TEXT, developer_image_digest {_sha('developer_image_digest')},
    artifact_image_digest {_sha('artifact_image_digest')}, provision_image_digest {_sha('provision_image_digest', nullable=True)},
    projection_sha256 {_sha('projection_sha256', nullable=True)}, {_EVIDENCE}, created_at {_utc('created_at')},
    CHECK ((lockfile_sha256 IS NULL) = (lockfile_payload_json IS NULL)),
    CHECK ((verdict = 'ALLOW' AND lockfile_sha256 IS NOT NULL AND projection_sha256 IS NOT NULL
            AND target_python_version IS NOT NULL) OR (verdict = 'DENY' AND projection_sha256 IS NULL)),
    CHECK (baseline_decision_id IS NULL OR baseline_decision_id < decision_id),
    CHECK ((mode_elevated = 0 AND effective_mode = requested_mode AND elevation_reason_code IS NULL)
        OR (mode_elevated = 1 AND requested_mode = 'FAST' AND effective_mode = 'STANDARD'
            AND elevation_reason_code IS 'NEW_PACKAGE_ELEVATES_FAST_TO_STANDARD'))
) STRICT"""
_OPERATIONS = f"""CREATE TABLE run_dependency_operations (
    {_RUN}, request_id TEXT NOT NULL, request_sha256 {_sha('request_sha256')}, attempt_id TEXT NOT NULL,
    prepare_ordinal INTEGER, phase TEXT NOT NULL CHECK (phase IN ('PREPARE','BUILD','ARTIFACT')),
    record_type TEXT NOT NULL CHECK (record_type IN ('STARTED','CONTAINER_CREATED','FINISHED')),
    container_name TEXT, container_id {_sha('container_id', nullable=True)},
    boot_id TEXT NOT NULL, pid INTEGER NOT NULL CHECK (pid > 0),
    process_start_ticks INTEGER NOT NULL CHECK (process_start_ticks > 0),
    commit_sha {_sha('commit_sha', length=40)}, decision_id INTEGER REFERENCES run_dependency_decisions(decision_id),
    baseline_decision_id INTEGER REFERENCES run_dependency_decisions(decision_id),
    artifact_digest {_sha('artifact_digest', nullable=True)}, image_digest {_sha('image_digest', nullable=True)},
    projection_sha256 {_sha('projection_sha256', nullable=True)},
    verdict TEXT CHECK (verdict IN ('PASS','FAIL','ERROR')), reason_code TEXT,
    reconcile_request_id TEXT UNIQUE, reconcile_request_sha256 {_sha('reconcile_request_sha256', nullable=True)},
    {_EVIDENCE}, created_at {_utc('created_at')},
    PRIMARY KEY (request_id, record_type), UNIQUE (attempt_id, record_type),
    CHECK ((phase = 'PREPARE' AND prepare_ordinal IS NOT NULL AND prepare_ordinal IN (1,2))
        OR (phase <> 'PREPARE' AND prepare_ordinal IS NULL)),
    CHECK ((record_type = 'FINISHED') = (verdict IS NOT NULL)),
    CHECK ((verdict IS NULL) = (reason_code IS NULL)),
    CHECK (record_type <> 'CONTAINER_CREATED' OR (container_id IS NOT NULL AND container_name IS NOT NULL)),
    CHECK (record_type <> 'STARTED' OR container_id IS NULL),
    CHECK ((reconcile_request_id IS NULL) = (reconcile_request_sha256 IS NULL)),
    CHECK (reconcile_request_id IS NULL OR verdict IS 'ERROR')
) STRICT"""
_INDEXES = {
    'dep_decisions_run': 'ON run_dependency_decisions(run_id, run_revision, decision_id)',
    'dep_operations_run': 'ON run_dependency_operations(run_id, run_revision)',
    'dep_baseline': 'ON run_dependency_decisions(spec_generation_sha256, stack_profile, profile_policy_sha256, decision_id)',
}
DDL = {
    ('table', 'run_dependency_contracts'): _CONTRACTS,
    ('table', 'dependency_script_approvals'): _APPROVALS,
    ('table', 'run_dependency_decisions'): _DECISIONS,
    ('table', 'run_dependency_operations'): _OPERATIONS,
    **{('index', name): f'CREATE INDEX {name} {sql}' for name, sql in _INDEXES.items()},
    ('index', 'dep_allow_once'): """CREATE UNIQUE INDEX dep_allow_once
ON run_dependency_decisions(run_id, run_revision) WHERE verdict = 'ALLOW'""",
    ('index', 'dep_prepare_budget'): """CREATE UNIQUE INDEX dep_prepare_budget
ON run_dependency_operations(run_id, prepare_ordinal) WHERE phase = 'PREPARE' AND record_type = 'STARTED'""",
}


def require_legacy_path(db, run_id, version=None):
    if version is None:
        version = db.execute('PRAGMA user_version').fetchone()[0]
    if version >= 13 and contract_row(db, run_id) is not None:
        raise DependencyWorkflowError('DEPENDENCY_WORKFLOW_REQUIRED')


def contract_row(db, run_id):
    return db.execute('SELECT * FROM run_dependency_contracts WHERE run_id = ?', (run_id,)).fetchone()


def decode_payload(raw, expected):
    value = strict_json_loads(raw, 'Payload de dependências')
    if canonical(value) != raw or digest(value) != expected:
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    return value


def decode_decision(row):
    from .package_mediator import PackageRoutePolicy

    profile = get_builtin_dependency_profile(row['stack_profile'])
    manifest = parse_untrusted_manifest(
        decode_payload(row['manifest_payload_json'], row['manifest_sha256']), profile=profile,
    )
    lock = None
    if row['lockfile_sha256'] is not None:
        lock = validate_lockfile(
            decode_payload(row['lockfile_payload_json'], row['lockfile_sha256']), profile=profile,
        )
    if (manifest.manifest_sha256 != row['manifest_sha256'] or profile.policy_sha256 != row['profile_policy_sha256']
            or (lock is not None and lock.lockfile_sha256 != row['lockfile_sha256'])):
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    if not manifest.dependencies:
        if row['route_policy_sha256'] is not None:
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    else:
        expected_route = PackageRoutePolicy(profile).route_policy_sha256
        if row['verdict'] == 'ALLOW' and row['route_policy_sha256'] != expected_route:
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        if row['route_policy_sha256'] is not None and row['route_policy_sha256'] != expected_route:
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    return profile, manifest, lock


def operation_rows(db, attempt_id):
    return {row['record_type']: dict(row) for row in db.execute(
        'SELECT * FROM run_dependency_operations WHERE attempt_id = ? ORDER BY rowid', (attempt_id,),
    )}


def pending(db, run_id):
    return db.execute("""SELECT s.* FROM run_dependency_operations s
        WHERE s.run_id = ? AND s.record_type = 'STARTED' AND NOT EXISTS (
            SELECT 1 FROM run_dependency_operations f WHERE f.attempt_id = s.attempt_id AND f.record_type = 'FINISHED'
        )""", (run_id,)).fetchone()


def baseline(db, run_id, generation, profile):
    return db.execute("""SELECT d.* FROM run_dependency_decisions d
        JOIN runs r ON r.id = d.run_id
        WHERE d.run_id <> ? AND d.spec_generation_sha256 = ? AND d.stack_profile = ?
          AND d.profile_policy_sha256 = ? AND d.verdict = 'ALLOW'
          AND EXISTS (SELECT 1 FROM run_dependency_operations b WHERE b.decision_id = d.decision_id
                      AND b.phase = 'BUILD' AND b.verdict = 'PASS')
          AND NOT EXISTS (SELECT 1 FROM run_dependency_operations s WHERE s.run_id = d.run_id
                          AND s.record_type = 'STARTED' AND NOT EXISTS (
                              SELECT 1 FROM run_dependency_operations f WHERE f.attempt_id = s.attempt_id
                              AND f.record_type = 'FINISHED'))
        ORDER BY d.decision_id DESC""", (run_id, generation, profile.stack_profile, profile.policy_sha256))


def check_reference(row, kind):
    ref = f"evidence/dependencies/{row['run_id']}/{kind}/{row['evidence_sha256']}.json"
    if row['evidence_ref'] != ref:
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')


def _check_operation(db, records):
    started = records.get('STARTED')
    if not started or next(iter(records)) != 'STARTED':
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    contract = contract_row(db, started['run_id'])
    if contract is None:
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    build_contract = decode_payload(contract['build_contract_json'], contract['build_contract_sha256'])
    if started['commit_sha'] != build_contract['target_commit_sha']:
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    created, finished = records.get('CONTAINER_CREATED'), records.get('FINISHED')
    if created and finished and list(records)[-1] != 'FINISHED':
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    for record in records.values():
        for field in (
            'run_id', 'run_revision', 'request_id', 'request_sha256', 'attempt_id', 'prepare_ordinal',
            'phase', 'container_name', 'boot_id', 'pid', 'process_start_ticks', 'commit_sha',
            'image_digest', 'baseline_decision_id',
        ):
            if record[field] != started[field]:
                raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        require_timestamp(record['created_at'])
        check_reference(record, record['record_type'].lower())
    if finished:
        if finished['container_id'] != (created['container_id'] if created else None):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        if finished['verdict'] == 'PASS' and not created and (
                started['phase'] != 'PREPARE' or started['container_name'] is not None):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    if started['phase'] == 'PREPARE':
        if (started['decision_id'] is not None or (created and created['decision_id'] is not None)
                or any(record['artifact_digest'] is not None for record in records.values())
                or started['projection_sha256'] is not None
                or (created and created['projection_sha256'] is not None)
                or (started['container_name'] is None) != (started['image_digest'] is None)):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        return
    if started['baseline_decision_id'] is not None or started['container_name'] is None:
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    for record in records.values():
        decision = db.execute('SELECT * FROM run_dependency_decisions WHERE decision_id = ?',
                              (record['decision_id'],)).fetchone()
        if (not decision or decision['verdict'] != 'ALLOW'
                or any(record[key] != decision[key] for key in ('run_id', 'run_revision', 'projection_sha256'))
                or decision['decision_id'] != started['decision_id']
                or record['image_digest'] != decision[
                    'developer_image_digest' if started['phase'] == 'BUILD' else 'artifact_image_digest']):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    if started['phase'] == 'ARTIFACT':
        build = db.execute("""SELECT 1 FROM run_dependency_operations
            WHERE phase = 'BUILD' AND verdict = 'PASS' AND decision_id = ? AND artifact_digest = ?""",
                           (started['decision_id'], started['artifact_digest'])).fetchone()
        if not build or any(record['artifact_digest'] != started['artifact_digest'] for record in records.values()):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        check_request(started, 'ARTIFACT', {
            'decision_id': started['decision_id'],
            'commit_sha': started['commit_sha'],
            'entrypoint': build_contract['artifact_entrypoint'],
            'artifact_image_digest': started['image_digest'],
            'artifact_digest': started['artifact_digest'],
            'projection_sha256': started['projection_sha256'],
        }, contract['build_contract_sha256'])
    elif (started['artifact_digest'] is not None
          or (created and created['artifact_digest'] is not None)
          or (finished and (finished['artifact_digest'] is not None) != (finished['verdict'] == 'PASS'))):
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    else:
        check_request(started, 'BUILD', {
            'decision_id': started['decision_id'],
            'commit_sha': started['commit_sha'],
            'entrypoint': build_contract['build_entrypoint'],
            'developer_image_digest': started['image_digest'],
            'projection_sha256': started['projection_sha256'],
        }, contract['build_contract_sha256'])


def check_integrity(db):
    from ..planning.ticket_store import TicketStore

    for row in db.execute('SELECT * FROM run_dependency_contracts'):
        contract = validate_contract(decode_payload(row['build_contract_json'], row['build_contract_sha256']))
        binding = TicketStore._binding(db, row['run_id'])
        run = db.execute('SELECT revision, mode FROM runs WHERE id = ?', (row['run_id'],)).fetchone()
        if (not binding or run['mode'] is None or TicketStore._contract(db, row['run_id']) is None
                or digest({key: binding[key] for key in GENERATION_FIELDS}) != row['spec_generation_sha256']):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        require_timestamp(row['created_at'])
        check_request(row, 'REGISTER', contract, row['build_contract_sha256'])
    for row in db.execute('SELECT * FROM dependency_script_approvals'):
        approval = {key: row[key] for key in ('name', 'version', 'sha256', 'source', 'actor_route', 'reason', 'approved_at')}
        ScriptExceptionApproval(**approval)
        contract = contract_row(db, row['run_id'])
        if not contract or decode_payload(contract['build_contract_json'], contract['build_contract_sha256'])[
                'user_mode'] != 'advanced':
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        check_request(row, 'APPROVE', {k: approval[k] for k in ('name', 'version', 'sha256', 'reason')},
                      contract['build_contract_sha256'])
    for row in db.execute('SELECT * FROM run_dependency_decisions'):
        decode_decision(row)
        check_reference(row, 'decision')
        require_timestamp(row['created_at'])
        contract = contract_row(db, row['run_id'])
        run = db.execute('SELECT mode FROM runs WHERE id = ?', (row['run_id'],)).fetchone()
        records = operation_rows(db, row['attempt_id'])
        started, finished = records.get('STARTED'), records.get('FINISHED')
        if not contract or not run or not started or not finished or started['phase'] != 'PREPARE':
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        build_contract = decode_payload(contract['build_contract_json'], contract['build_contract_sha256'])
        expected_fin_verdict = 'PASS' if row['verdict'] == 'ALLOW' else 'FAIL'
        if (finished['decision_id'] != row['decision_id']
                or finished['verdict'] != expected_fin_verdict
                or row['stack_profile'] != build_contract['stack_profile']
                or row['user_mode'] != build_contract['user_mode']
                or row['requested_mode'] != run['mode']
                or any(row[key] != finished[key] for key in ('run_id', 'run_revision', 'projection_sha256'))
                or any(row[key] != contract[key] for key in ('spec_generation_sha256', 'build_contract_sha256'))
                or row['baseline_decision_id'] != started['baseline_decision_id']):
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        if row['baseline_decision_id'] is not None:
            prior = db.execute('SELECT * FROM run_dependency_decisions WHERE decision_id = ?',
                               (row['baseline_decision_id'],)).fetchone()
            if (not prior or prior['run_id'] == row['run_id'] or prior['verdict'] != 'ALLOW'
                    or any(row[key] != prior[key] for key in (
                        'spec_generation_sha256', 'stack_profile', 'profile_policy_sha256',
                    )) or not db.execute("""SELECT 1 FROM run_dependency_operations
                        WHERE phase = 'BUILD' AND verdict = 'PASS' AND decision_id = ?""",
                                         (prior['decision_id'],)).fetchone()):
                raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
    budgets = {}
    first_attempts = {}
    for attempt in db.execute(
        'SELECT attempt_id FROM run_dependency_operations GROUP BY attempt_id ORDER BY MIN(rowid)',
    ):
        require_canonical_uuid(attempt[0], 'Tentativa de dependências')
        records = operation_rows(db, attempt[0])
        _check_operation(db, records)
        started, finished = records['STARTED'], records.get('FINISHED')
        require_canonical_uuid(started['boot_id'], 'Inicialização do supervisor')
        run = db.execute('SELECT revision FROM runs WHERE id = ?', (started['run_id'],)).fetchone()
        if started['run_revision'] > run['revision']:
            raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
        if started['phase'] == 'PREPARE':
            ordinal = budgets.get(started['run_id'], 0) + 1
            if ordinal != started['prepare_ordinal']:
                raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
            budgets[started['run_id']] = ordinal
            contract = contract_row(db, started['run_id'])
            expected_retry = None if ordinal == 1 else first_attempts.get(started['run_id'])
            check_request(started, 'PREPARE', {'retry_of_attempt_id': expected_retry}, contract['build_contract_sha256'])
            if ordinal == 1:
                first_attempts[started['run_id']] = started['attempt_id']
            if finished:
                decision = db.execute(
                    'SELECT attempt_id, verdict FROM run_dependency_decisions WHERE decision_id = ?',
                    (finished['decision_id'],),
                ).fetchone()
                if finished['verdict'] == 'PASS':
                    if not decision or decision['verdict'] != 'ALLOW' or decision['attempt_id'] != started['attempt_id']:
                        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
                elif finished['verdict'] == 'FAIL':
                    if not decision or decision['verdict'] != 'DENY' or decision['attempt_id'] != started['attempt_id']:
                        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')
                elif finished['decision_id'] is not None or finished['projection_sha256'] is not None:
                    raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')


def request_digest(phase, run_id, revision, contract_sha, inputs):
    return digest({
        'operation': phase, 'run_id': run_id, 'expected_revision': revision,
        'build_contract_sha256': contract_sha, 'entrada_normalizada': inputs,
    })


def check_request(row, phase, inputs, contract_sha):
    if row['request_sha256'] != request_digest(phase, row['run_id'], row['run_revision'], contract_sha, inputs):
        raise DependencyWorkflowError('DEPENDENCY_LEDGER_INVALID')


def replay(db, request_id, request_sha, table):
    # O identificador pertence a um único pedido, inclusive entre fases distintas.
    for source, row in (
        ('contract', db.execute('SELECT * FROM run_dependency_contracts WHERE request_id = ?', (request_id,)).fetchone()),
        ('approval', db.execute('SELECT * FROM dependency_script_approvals WHERE request_id = ?', (request_id,)).fetchone()),
        ('operation', db.execute("""SELECT * FROM run_dependency_operations WHERE request_id = ?
            ORDER BY CASE record_type WHEN 'FINISHED' THEN 0 ELSE 1 END LIMIT 1""", (request_id,)).fetchone()),
        ('reconcile', db.execute('SELECT * FROM run_dependency_operations WHERE reconcile_request_id = ?',
                                 (request_id,)).fetchone()),
    ):
        if row is not None:
            key = 'reconcile_request_sha256' if source == 'reconcile' else 'request_sha256'
            if source != table or row[key] != request_sha:
                raise DependencyWorkflowError('DEPENDENCY_REQUEST_CONFLICT')
            if source == 'operation' and row['record_type'] != 'FINISHED':
                raise DependencyWorkflowError('RUN_DEPENDENCY_UNKNOWN')
            return dict(row)
    return None


def insert(db, table, values):
    # Tabelas e colunas vêm exclusivamente das projeções internas do Core.
    return db.execute(f'INSERT INTO {table} ({", ".join(values)}) VALUES ({", ".join("?" for _ in values)})',
                      tuple(values.values()))


@contextmanager
def run_lock(path, run_id):
    require_canonical_uuid(run_id, 'Run de dependências')
    import fcntl

    absolute = Path(path).absolute()
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        if absolute.resolve(strict=True) != absolute:
            raise DependencyWorkflowError('DEPENDENCY_DB_ALIAS')
        parent = os.open(absolute.parent, directory_flags)
        stack.callback(os.close, parent)
        database = os.open(absolute.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, database)
        original = os.fstat(database)
        if not stat.S_ISREG(original.st_mode) or original.st_nlink != 1 or original.st_uid != os.getuid():
            raise DependencyWorkflowError('DEPENDENCY_DB_ALIAS')
        directory_name = f'.{absolute.name}.dependency-locks'
        try:
            os.mkdir(directory_name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
        directory = os.open(directory_name, directory_flags, dir_fd=parent)
        stack.callback(os.close, directory)
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise DependencyWorkflowError('DEPENDENCY_LOCK_INVALID')
        lock = os.open(run_id, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        stack.callback(os.close, lock)
        info = os.fstat(lock)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise DependencyWorkflowError('DEPENDENCY_LOCK_INVALID')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DependencyWorkflowError('RUN_DEPENDENCY_BUSY') from None
        if not os.path.samestat(original, os.stat(absolute.name, dir_fd=parent, follow_symlinks=False)):
            raise DependencyWorkflowError('DEPENDENCY_DB_ALIAS')
        yield lock
