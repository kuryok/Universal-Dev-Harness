"""Esquemas v2–v4 e migrações explícitas, sem efeitos fora da transação SQLite."""
import hashlib
import json

from .domain import (
    CoreError,
    require_canonical_uuid,
    require_sha256,
    require_text,
    require_timestamp,
    strict_json_loads,
)
import math
import re

_NONEMPTY = "length(trim({field}, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0"
_UTC = "length(created_at) >= 20 AND substr(created_at, -1) = 'Z' AND julianday(created_at) IS NOT NULL"
RUNS_SQL = f'''CREATE TABLE "runs" (
    id TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL UNIQUE CHECK ({_NONEMPTY.format(field='request_id')}),
    spec_id TEXT NOT NULL CHECK ({_NONEMPTY.format(field='spec_id')}),
    spec_version TEXT NOT NULL CHECK ({_NONEMPTY.format(field='spec_version')}),
    state TEXT NOT NULL CHECK (state IN ('PENDING', 'BLOCKED')),
    created_at TEXT NOT NULL CHECK ({_UTC}),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND
        ((state = 'PENDING' AND revision = 0) OR (state = 'BLOCKED' AND revision = 1)))
)'''
EVENTS_SQL = f'''CREATE TABLE "events" (
    sequence INTEGER PRIMARY KEY CHECK (sequence > 0),
    run_id TEXT NOT NULL REFERENCES "runs"(id),
    kind TEXT NOT NULL CHECK (kind IN ('RUN_CREATED', 'RUN_BLOCKED')),
    created_at TEXT NOT NULL CHECK ({_UTC}),
    UNIQUE (run_id, kind)
)'''
BLOCK_REQUESTS_SQL = f'''CREATE TABLE block_requests (
    request_id TEXT PRIMARY KEY NOT NULL CHECK ({_NONEMPTY.format(field='request_id')}),
    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id),
    expected_revision INTEGER NOT NULL CHECK (typeof(expected_revision) = 'integer' AND expected_revision = 0),
    reason TEXT NOT NULL CHECK ({_NONEMPTY.format(field='reason')}),
    event_sequence INTEGER NOT NULL UNIQUE REFERENCES events(sequence),
    authorization_id TEXT NOT NULL UNIQUE,
    controller_route TEXT NOT NULL CHECK (controller_route = 'OPERATOR_LOCAL'),
    core_manifest_sha256 TEXT NOT NULL CHECK (length(core_manifest_sha256) = 64 AND core_manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
    control_sha256 TEXT NOT NULL CHECK (length(control_sha256) = 64 AND control_sha256 NOT GLOB '*[^0-9a-f]*'),
    authorization_rule_version INTEGER NOT NULL CHECK (typeof(authorization_rule_version) = 'integer' AND authorization_rule_version = 1)
)'''


RUNS_V3_SQL = RUNS_SQL.replace("state = 'PENDING' AND revision = 0", "state = 'PENDING' AND revision IN (0, 2)")
EVENTS_V3_SQL = EVENTS_SQL.replace("'RUN_CREATED', 'RUN_BLOCKED'", "'RUN_CREATED', 'RUN_BLOCKED', 'RUN_UNBLOCKED'")
BLOCK_V3_SQL = (BLOCK_REQUESTS_SQL.replace('CREATE TABLE block_requests', 'CREATE TABLE "block_requests"')
    .replace('REFERENCES runs(', 'REFERENCES "runs"(').replace('REFERENCES events(', 'REFERENCES "events"(')
    .replace('authorization_rule_version = 1)\n)', "authorization_rule_version = 1),\n    result_schema_version INTEGER NOT NULL CHECK (typeof(result_schema_version) = 'integer' AND result_schema_version IN (2, 3))\n)"))
UNBLOCK_V3_SQL = f'''CREATE TABLE "unblock_requests" (
    request_id TEXT PRIMARY KEY NOT NULL CHECK ({_NONEMPTY.format(field='request_id')}),
    run_id TEXT NOT NULL UNIQUE REFERENCES "runs"(id),
    expected_revision INTEGER NOT NULL CHECK (typeof(expected_revision) = 'integer' AND expected_revision = 1),
    reason TEXT NOT NULL CHECK ({_NONEMPTY.format(field='reason')}),
    event_sequence INTEGER NOT NULL UNIQUE REFERENCES "events"(sequence),
    blocked_event_sequence INTEGER NOT NULL UNIQUE REFERENCES "events"(sequence),
    authorization_id TEXT NOT NULL UNIQUE,
    controller_route TEXT NOT NULL CHECK (controller_route = 'OPERATOR_LOCAL'),
    core_manifest_sha256 TEXT NOT NULL CHECK (length(core_manifest_sha256) = 64 AND core_manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
    control_sha256 TEXT NOT NULL CHECK (length(control_sha256) = 64 AND control_sha256 NOT GLOB '*[^0-9a-f]*'),
    authorization_rule_version INTEGER NOT NULL CHECK (typeof(authorization_rule_version) = 'integer' AND authorization_rule_version = 1)
)'''


def validate_schema(connection, version=2):
    """Compara SQL final exato; não normaliza conteúdo de literais."""
    objects = connection.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'").fetchall()
    expected = {'runs': RUNS_SQL, 'events': EVENTS_SQL, 'block_requests': BLOCK_REQUESTS_SQL}
    if version == 3:
        expected = {'runs': RUNS_V3_SQL, 'events': EVENTS_V3_SQL, 'block_requests': BLOCK_V3_SQL, 'unblock_requests': UNBLOCK_V3_SQL}
    if (len(objects) != len(expected) or any(row['type'] != 'table' for row in objects)
            or {row['name']: (row['sql'] or '').strip() for row in objects} != expected):
        raise CoreError(f'Esquema SQLite v{version} incompatível.')


def check_integrity(connection, store, version):
    if connection.execute('PRAGMA quick_check').fetchall()[0][0] != 'ok':
        raise CoreError('Banco com dados ou restrições inválidos.')
    if connection.execute('PRAGMA foreign_key_check').fetchall():
        raise CoreError('Banco com referências órfãs.')
    for row in connection.execute('SELECT id FROM runs').fetchall():
        store._load(connection, row['id'], version=version)


def migrate(store):
    """Reconstrói v1 em v2, preservando valores e sem desligar FKs."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = store._validate_schema(connection)
            if version >= 3:
                raise CoreError(f'Migração v2 não permite downgrade de v{version}.')
            if version == 2:
                connection.commit()
                return {'schema_version': 2, 'migrated': False}
            extras = connection.execute("SELECT name FROM sqlite_master WHERE type != 'table' AND name NOT GLOB 'sqlite_*'").fetchall()
            if extras or connection.execute('PRAGMA legacy_alter_table').fetchone()[0] != 0:
                raise CoreError('Migração exige esquema v1 sem objetos adicionais e renomeação segura.')
            check_integrity(connection, store, 1)
            runs = [tuple(row) for row in connection.execute('SELECT * FROM runs ORDER BY id')]
            events = [tuple(row) for row in connection.execute('SELECT * FROM events ORDER BY sequence')]
            connection.execute(RUNS_SQL.replace('CREATE TABLE "runs"', 'CREATE TABLE runs_v2', 1))
            connection.execute('INSERT INTO runs_v2 SELECT id, request_id, spec_id, spec_version, state, created_at, 0 FROM runs')
            connection.execute(EVENTS_SQL.replace('CREATE TABLE "events"', 'CREATE TABLE events_v2', 1).replace('REFERENCES "runs"', 'REFERENCES runs_v2'))
            connection.execute('INSERT INTO events_v2 SELECT sequence, run_id, kind, created_at FROM events')
            connection.execute('DROP TABLE events')
            connection.execute('DROP TABLE runs')
            connection.execute('ALTER TABLE runs_v2 RENAME TO runs')
            connection.execute('ALTER TABLE events_v2 RENAME TO events')
            connection.execute(BLOCK_REQUESTS_SQL)
            validate_schema(connection)
            check_integrity(connection, store, 2)
            if (runs != [tuple(row)[:-1] for row in connection.execute('SELECT * FROM runs ORDER BY id')]
                    or events != [tuple(row) for row in connection.execute('SELECT * FROM events ORDER BY sequence')]):
                raise CoreError('Migração não preservou os dados originais.')
            connection.execute('PRAGMA user_version = 2')
            connection.commit()
            return {'schema_version': 2, 'migrated': True}
        except BaseException:
            connection.rollback()
            raise


def migrate_v3(store):
    """Reconstrói v2 integralmente sob uma única transação."""
    with store._connection('rw') as connection:
        connection.execute('PRAGMA legacy_alter_table = OFF')
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = store._validate_schema(connection)
            if version == 3:
                connection.commit()
                return {'schema_version': 3, 'migrated': False}
            if version != 2:
                raise CoreError('Migração v3 exige banco v2 íntegro.')
            snapshots = {name: [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY {order}')]
                         for name, order in (('runs', 'id'), ('events', 'sequence'), ('block_requests', 'request_id'))}
            connection.execute(RUNS_V3_SQL.replace('"runs"', '"runs_v3"'))
            connection.execute('INSERT INTO "runs_v3" SELECT * FROM "runs"')
            connection.execute(EVENTS_V3_SQL.replace('"events"', '"events_v3"').replace('"runs"', '"runs_v3"'))
            connection.execute('INSERT INTO "events_v3" SELECT * FROM "events"')
            connection.execute(BLOCK_V3_SQL.replace('"block_requests"', '"block_requests_v3"').replace('"runs"', '"runs_v3"').replace('"events"', '"events_v3"'))
            connection.execute('INSERT INTO "block_requests_v3" SELECT *, 2 FROM "block_requests"')
            for name in ('block_requests', 'events', 'runs'):
                connection.execute(f'DROP TABLE "{name}"')
            for name in ('runs', 'events', 'block_requests'):
                connection.execute(f'ALTER TABLE "{name}_v3" RENAME TO "{name}"')
            connection.execute(UNBLOCK_V3_SQL)
            validate_schema(connection, 3)
            check_integrity(connection, store, 3)
            for name, order in (('runs', 'id'), ('events', 'sequence'), ('block_requests', 'request_id')):
                rows = [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY {order}')]
                if name == 'block_requests':
                    if any(row[-1] != 2 for row in rows):
                        raise CoreError('Versão histórica de bloqueio inválida.')
                    rows = [row[:-1] for row in rows]
                if rows != snapshots[name]:
                    raise CoreError('Migração não preservou os dados originais.')
            connection.execute('PRAGMA user_version = 3')
            connection.commit()
            return {'schema_version': 3, 'migrated': True}
        except BaseException:
            connection.rollback()
            raise


_UTC_FIELD = "length({field}) >= 20 AND substr({field}, -1) = 'Z' AND julianday({field}) IS NOT NULL"
_SHA256_FIELD = "length({field}) = 64 AND {field} NOT GLOB '*[^0-9a-f]*'"
_SHA1_FIELD = "length({field}) = 40 AND {field} NOT GLOB '*[^0-9a-f]*'"

RUNS_V4_SQL = f'''CREATE TABLE "runs" (
    id TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL UNIQUE CHECK ({_NONEMPTY.format(field='request_id')}),
    spec_id TEXT NOT NULL CHECK ({_NONEMPTY.format(field='spec_id')}),
    spec_version TEXT NOT NULL CHECK ({_NONEMPTY.format(field='spec_version')}),
    ticket_id TEXT CHECK (ticket_id IS NULL OR {_NONEMPTY.format(field='ticket_id')}),
    mode TEXT NOT NULL CHECK (mode IN ('FAST', 'STANDARD', 'DEEP')),
    state TEXT NOT NULL CHECK (state IN ('PENDING', 'IN_PROGRESS', 'BLOCKED', 'DONE')),
    created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')}),
    updated_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='updated_at')}),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 0)
)'''

EVIDENCE_V4_SQL = f'''CREATE TABLE "evidence_refs" (
    evidence_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES "runs"(id),
    request_id TEXT NOT NULL UNIQUE CHECK ({_NONEMPTY.format(field='request_id')}),
    kind TEXT NOT NULL CHECK (kind IN ('AT_RESULT', 'SMOKE_RESULT', 'POC_RESULT', 'REVIEW_REPORT', 'ARTIFACT_PROMOTION')),
    verdict TEXT NOT NULL CHECK (verdict IN ('PASS', 'FAIL', 'ERROR', 'STALE')),
    artifact_digest TEXT NOT NULL CHECK ({_SHA256_FIELD.format(field='artifact_digest')}),
    evidence_sha256 TEXT NOT NULL CHECK ({_SHA256_FIELD.format(field='evidence_sha256')}),
    at_version TEXT CHECK (at_version IS NULL OR {_NONEMPTY.format(field='at_version')}),
    commit_sha TEXT CHECK (commit_sha IS NULL OR ({_SHA1_FIELD.format(field='commit_sha')})),
    collector_route TEXT NOT NULL CHECK (collector_route IN ('TRUSTED_EXECUTOR', 'OPERATOR_LOCAL')),
    summary_ref TEXT NOT NULL CHECK ({_NONEMPTY.format(field='summary_ref')}),
    created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')})
)'''

TRANSITIONS_V4_SQL = f'''CREATE TABLE "transitions" (
    sequence INTEGER PRIMARY KEY CHECK (sequence > 0),
    run_id TEXT NOT NULL REFERENCES "runs"(id),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 0),
    operation TEXT NOT NULL CHECK (operation IN ('CREATE_RUN', 'START_RUN', 'BLOCK_RUN', 'UNBLOCK_RUN', 'COMPLETE_RUN')),
    kind TEXT NOT NULL CHECK (kind IN ('RUN_CREATED', 'RUN_STARTED', 'RUN_BLOCKED', 'RUN_UNBLOCKED', 'RUN_COMPLETED')),
    from_state TEXT CHECK (from_state IS NULL OR from_state IN ('PENDING', 'IN_PROGRESS', 'BLOCKED')),
    to_state TEXT NOT NULL CHECK (to_state IN ('PENDING', 'IN_PROGRESS', 'BLOCKED', 'DONE')),
    request_id TEXT NOT NULL CHECK ({_NONEMPTY.format(field='request_id')}),
    created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')}),
    reason TEXT CHECK (reason IS NULL OR {_NONEMPTY.format(field='reason')}),
    reason_code TEXT CHECK (reason_code IS NULL OR {_NONEMPTY.format(field='reason_code')}),
    block_category TEXT CHECK (block_category IS NULL OR block_category IN ('POLICY_VIOLATION', 'FUNCTIONAL_FAILURE', 'ADMIN_PAUSE')),
    next_action TEXT CHECK (next_action IS NULL OR {_NONEMPTY.format(field='next_action')}),
    authorization_id TEXT UNIQUE,
    actor_route TEXT NOT NULL CHECK (actor_route IN ('CORE_LOCAL', 'OPERATOR_LOCAL', 'TRUSTED_EXECUTOR')),
    evidence_id TEXT REFERENCES "evidence_refs"(evidence_id),
    legacy_meta_json TEXT,
    CHECK ((operation = 'CREATE_RUN' AND kind = 'RUN_CREATED' AND from_state IS NULL AND to_state = 'PENDING' AND revision = 0 AND block_category IS NULL AND evidence_id IS NULL)
        OR (operation = 'START_RUN' AND kind = 'RUN_STARTED' AND from_state = 'PENDING' AND to_state = 'IN_PROGRESS' AND revision > 0 AND block_category IS NULL AND evidence_id IS NULL)
        OR (operation = 'BLOCK_RUN' AND kind = 'RUN_BLOCKED' AND from_state IN ('PENDING', 'IN_PROGRESS') AND to_state = 'BLOCKED' AND revision > 0 AND block_category IS NOT NULL AND reason IS NOT NULL AND reason_code IS NOT NULL AND next_action IS NOT NULL AND evidence_id IS NULL)
        OR (operation = 'UNBLOCK_RUN' AND kind = 'RUN_UNBLOCKED' AND from_state = 'BLOCKED' AND to_state = 'PENDING' AND revision > 0 AND reason IS NOT NULL AND block_category IS NULL AND evidence_id IS NULL)
        OR (operation = 'COMPLETE_RUN' AND kind = 'RUN_COMPLETED' AND from_state = 'IN_PROGRESS' AND to_state = 'DONE' AND revision > 0 AND block_category IS NULL AND evidence_id IS NOT NULL)),
    UNIQUE (run_id, revision),
    UNIQUE (operation, request_id)
)'''

CHECKPOINTS_V4_SQL = f'''CREATE TABLE "checkpoints" (
    checkpoint_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES "runs"(id),
    run_revision INTEGER NOT NULL CHECK (typeof(run_revision) = 'integer' AND run_revision >= 0),
    request_id TEXT NOT NULL UNIQUE CHECK ({_NONEMPTY.format(field='request_id')}),
    last_confirmed_step TEXT NOT NULL CHECK ({_NONEMPTY.format(field='last_confirmed_step')}),
    base_commit_sha TEXT CHECK (base_commit_sha IS NULL OR ({_SHA1_FIELD.format(field='base_commit_sha')})),
    head_commit_sha TEXT CHECK (head_commit_sha IS NULL OR ({_SHA1_FIELD.format(field='head_commit_sha')})),
    worktree_snapshot_sha256 TEXT CHECK (worktree_snapshot_sha256 IS NULL OR ({_SHA256_FIELD.format(field='worktree_snapshot_sha256')})),
    evidence_hashes_json TEXT NOT NULL,
    external_idempotency_keys_json TEXT NOT NULL,
    unknown_pendencies_json TEXT NOT NULL,
    created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')})
)'''

IDX_EVIDENCE_V4_SQL = 'CREATE INDEX "idx_evidence_refs_run_id" ON "evidence_refs" (run_id, created_at)'
IDX_CHECKPOINTS_V4_SQL = 'CREATE INDEX "idx_checkpoints_run_id" ON "checkpoints" (run_id, run_revision, created_at)'

_EXPECTED_V4 = {
    ('table', 'runs'): RUNS_V4_SQL.strip(),
    ('table', 'evidence_refs'): EVIDENCE_V4_SQL.strip(),
    ('table', 'transitions'): TRANSITIONS_V4_SQL.strip(),
    ('table', 'checkpoints'): CHECKPOINTS_V4_SQL.strip(),
    ('index', 'idx_evidence_refs_run_id'): IDX_EVIDENCE_V4_SQL.strip(),
    ('index', 'idx_checkpoints_run_id'): IDX_CHECKPOINTS_V4_SQL.strip(),
}

_V5_TABLES = {
    'ticket_plan_inputs': '''CREATE TABLE "ticket_plan_inputs" (
 change_id TEXT NOT NULL, spec_version TEXT NOT NULL, spec_sha256 TEXT NOT NULL,
 input_json TEXT NOT NULL, input_sha256 TEXT NOT NULL,
 PRIMARY KEY (change_id, spec_version, spec_sha256)
)''',
    'ticket_plans': '''CREATE TABLE "ticket_plans" (
 change_id TEXT NOT NULL, spec_version TEXT NOT NULL, spec_sha256 TEXT NOT NULL,
 plan_json TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
 PRIMARY KEY (change_id, spec_version, spec_sha256),
 UNIQUE (change_id, spec_version, spec_sha256, plan_sha256),
 FOREIGN KEY (change_id, spec_version, spec_sha256)
 REFERENCES ticket_plan_inputs (change_id, spec_version, spec_sha256)
)''',
    'ticket_plan_heads': '''CREATE TABLE "ticket_plan_heads" (
 change_id TEXT PRIMARY KEY NOT NULL, spec_version TEXT NOT NULL, spec_sha256 TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
 active_plan_sha256 TEXT,
 FOREIGN KEY (change_id, spec_version, spec_sha256)
 REFERENCES ticket_plan_inputs (change_id, spec_version, spec_sha256),
 FOREIGN KEY (change_id, spec_version, spec_sha256, active_plan_sha256)
 REFERENCES ticket_plans (change_id, spec_version, spec_sha256, plan_sha256)
)''',
}
_EXPECTED_V5 = {**_EXPECTED_V4, **{('table', name): sql for name, sql in _V5_TABLES.items()}}
_MANAGED_RUNS_SQL = '''CREATE TABLE "managed_ticket_runs" (
 change_id TEXT NOT NULL, spec_version TEXT NOT NULL, spec_sha256 TEXT NOT NULL,
 approval_revision INTEGER NOT NULL CHECK (typeof(approval_revision) = 'integer' AND approval_revision >= 1),
 ticket_id TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
 run_id TEXT NOT NULL UNIQUE REFERENCES runs (id),
 PRIMARY KEY (change_id, spec_version, spec_sha256, approval_revision, ticket_id),
 FOREIGN KEY (change_id, spec_version, spec_sha256, plan_sha256)
 REFERENCES ticket_plans (change_id, spec_version, spec_sha256, plan_sha256)
)'''
_EXPECTED_V6 = {**_EXPECTED_V5, ('table', 'managed_ticket_runs'): _MANAGED_RUNS_SQL}
_MANAGED_CONTRACTS_SQL = '''CREATE TABLE "managed_ticket_contracts" (
 run_id TEXT PRIMARY KEY NOT NULL REFERENCES managed_ticket_runs (run_id),
 contract_json TEXT NOT NULL CHECK (length(CAST(contract_json AS BLOB)) BETWEEN 1 AND 65536),
 contract_sha256 TEXT NOT NULL CHECK (length(contract_sha256) = 64 AND contract_sha256 NOT GLOB '*[^0-9a-f]*')
)'''
_EXPECTED_V7 = {**_EXPECTED_V6, ('table', 'managed_ticket_contracts'): _MANAGED_CONTRACTS_SQL}
_MANAGED_ACCEPTANCES_SQL = '''CREATE TABLE "managed_ticket_acceptances" (
 run_id TEXT PRIMARY KEY NOT NULL REFERENCES managed_ticket_contracts (run_id),
 request_id TEXT NOT NULL UNIQUE,
 run_revision INTEGER NOT NULL CHECK (typeof(run_revision) = 'integer' AND run_revision >= 1),
 at_evidence_id TEXT NOT NULL REFERENCES evidence_refs (evidence_id),
 review_evidence_id TEXT NOT NULL REFERENCES evidence_refs (evidence_id),
 snapshot_json TEXT NOT NULL CHECK (length(CAST(snapshot_json AS BLOB)) BETWEEN 1 AND 65536),
 snapshot_sha256 TEXT NOT NULL CHECK (length(snapshot_sha256) = 64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
 created_at TEXT NOT NULL
)'''
_EXPECTED_V8 = {**_EXPECTED_V7, ('table', 'managed_ticket_acceptances'): _MANAGED_ACCEPTANCES_SQL}
_DISCOVERY_SESSIONS_SQL = '''CREATE TABLE "discovery_sessions" (
 session_id TEXT PRIMARY KEY NOT NULL,
 change_id TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 0),
 payload_json TEXT NOT NULL CHECK (length(CAST(payload_json AS BLOB)) BETWEEN 1 AND 2097152)
)'''
_EXPECTED_V9 = {**_EXPECTED_V8, ('table', 'discovery_sessions'): _DISCOVERY_SESSIONS_SQL}

_V10_OUTCOMES = (
    "'VERIFIED_PASS', 'VERIFIED_PASS_OVER_BUDGET', 'TEST_FAILED', 'ATTEMPT_TIMEOUT', "
    "'AGENT_POLICY_VIOLATION', 'AGENT_INTEGRITY_VIOLATION', 'AGENT_EXECUTION_ERROR', "
    "'PROTECTED_TEST_TAMPERING', 'VERIFIER_CONTRACT_VIOLATION', 'VERIFIER_POLICY_VIOLATION'"
)
_V10_PHASES = (
    "'pre_agent_integrity', 'agent_step', 'post_agent_integrity', "
    "'verify_step', 'post_verify_integrity'"
)
_V10_REQUEST_ID_CHECK = (
    f"{_NONEMPTY.format(field='request_id')} AND "
    "request_id = trim(request_id, char(9)||char(10)||char(11)||char(12)||char(13)||' ')"
)
_V10_ADAPTER_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')
_V10_OUTCOMES_SET = frozenset({
    'VERIFIED_PASS',
    'VERIFIED_PASS_OVER_BUDGET',
    'TEST_FAILED',
    'ATTEMPT_TIMEOUT',
    'AGENT_POLICY_VIOLATION',
    'AGENT_INTEGRITY_VIOLATION',
    'AGENT_EXECUTION_ERROR',
    'PROTECTED_TEST_TAMPERING',
    'VERIFIER_CONTRACT_VIOLATION',
    'VERIFIER_POLICY_VIOLATION',
})
_V10_PHASES_SET = frozenset({
    'pre_agent_integrity',
    'agent_step',
    'post_agent_integrity',
    'verify_step',
    'post_verify_integrity',
})
_V10_EVIDENCE_REQUIRED_OUTCOMES = frozenset({
    'VERIFIED_PASS',
    'VERIFIED_PASS_OVER_BUDGET',
    'TEST_FAILED',
    'VERIFIER_POLICY_VIOLATION',
})

_TICKET_EXECUTION_ATTEMPTS_SQL = f'''CREATE TABLE "ticket_execution_attempts" (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 run_id TEXT NOT NULL REFERENCES managed_ticket_runs (run_id),
 run_revision INTEGER NOT NULL CHECK (typeof(run_revision) = 'integer' AND run_revision >= 1),
 attempt_number INTEGER NOT NULL CHECK (typeof(attempt_number) = 'integer' AND attempt_number BETWEEN 1 AND 5),
 request_id TEXT NOT NULL UNIQUE CHECK ({_V10_REQUEST_ID_CHECK}),
 adapter TEXT NOT NULL CHECK (length(adapter) BETWEEN 1 AND 32 AND adapter NOT GLOB '*[^a-z0-9_-]*'),
 outcome TEXT NOT NULL CHECK (outcome IN ({_V10_OUTCOMES})),
 phase TEXT NOT NULL CHECK (phase IN ({_V10_PHASES})),
 summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 512),
 evidence_sha256 TEXT CHECK (evidence_sha256 IS NULL OR ({_SHA256_FIELD.format(field='evidence_sha256')})),
 failed_checks_json TEXT NOT NULL CHECK (json_valid(failed_checks_json) AND json_type(failed_checks_json) = 'array'),
 duration_seconds REAL NOT NULL CHECK (typeof(duration_seconds) IN ('integer', 'real') AND duration_seconds >= 0.0),
 created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')}),
 UNIQUE (run_id, run_revision, attempt_number)
)'''

_PLAN_INTEGRATION_RUNS_SQL = f'''CREATE TABLE "plan_integration_runs" (
 change_id TEXT NOT NULL,
 spec_version TEXT NOT NULL,
 spec_sha256 TEXT NOT NULL,
 approval_revision INTEGER NOT NULL CHECK (typeof(approval_revision) = 'integer' AND approval_revision >= 1),
 plan_sha256 TEXT NOT NULL,
 integration_run_id TEXT NOT NULL UNIQUE REFERENCES runs (id),
 request_id TEXT NOT NULL UNIQUE CHECK ({_V10_REQUEST_ID_CHECK}),
 created_at TEXT NOT NULL CHECK ({_UTC_FIELD.format(field='created_at')}),
 PRIMARY KEY (change_id, spec_version, spec_sha256, approval_revision),
 FOREIGN KEY (change_id, spec_version, spec_sha256, plan_sha256)
 REFERENCES ticket_plans (change_id, spec_version, spec_sha256, plan_sha256)
)'''

_EXPECTED_V10 = {
    **_EXPECTED_V9,
    ('table', 'ticket_execution_attempts'): _TICKET_EXECUTION_ATTEMPTS_SQL.strip(),
    ('table', 'plan_integration_runs'): _PLAN_INTEGRATION_RUNS_SQL.strip(),
}

_V11_APP_ID_RE = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')
_V11_VOLUME_ID_RE = re.compile(r'^[0-9a-f]{24}$')
_V11_STATUSES = frozenset({'INSTALLED', 'REMOVED'})
_V11_DATA_STATUSES = frozenset({'PRESENT', 'PURGED'})
_V11_OPERATIONS = frozenset({'INSTALL_APP', 'UPDATE_APP', 'REMOVE_APP', 'REINSTALL_APP', 'PURGE_DATA'})
_V11_APP_ID_CHECK = (
    "typeof(app_id) = 'text' AND length(app_id) BETWEEN 1 AND 64 "
    "AND substr(app_id, 1, 1) GLOB '[a-z0-9]' AND app_id NOT GLOB '*[^a-z0-9._-]*' "
    "AND instr(app_id, '..') = 0"
)
_V11_STACK_PROFILE_CHECK = (
    f"typeof(stack_profile) = 'text' AND length(stack_profile) BETWEEN 1 AND 128 AND "
    f"{_NONEMPTY.format(field='stack_profile')} AND "
    "stack_profile = trim(stack_profile, char(9)||char(10)||char(11)||char(12)||char(13)||' ')"
)
_V11_REQUEST_ID_CHECK = f"typeof(request_id) = 'text' AND {_V10_REQUEST_ID_CHECK}"
_V11_SHA256_FIELD = "typeof({field}) = 'text' AND " + _SHA256_FIELD
_V11_VOL_ID_CHECK = (
    "typeof(data_volume_id) = 'text' AND length(data_volume_id) = 24 "
    "AND data_volume_id NOT GLOB '*[^0-9a-f]*'"
)

_PROTECTED_APPS_SQL = f'''CREATE TABLE "protected_apps" (
 app_id TEXT PRIMARY KEY NOT NULL CHECK ({_V11_APP_ID_CHECK}),
 run_id TEXT NOT NULL REFERENCES runs (id) CHECK (typeof(run_id) = 'text'),
 artifact_digest TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='artifact_digest')}),
 stack_profile TEXT NOT NULL CHECK ({_V11_STACK_PROFILE_CHECK}),
 data_volume_id TEXT NOT NULL UNIQUE CHECK ({_V11_VOL_ID_CHECK}),
 status TEXT NOT NULL CHECK (typeof(status) = 'text' AND status IN ('INSTALLED', 'REMOVED')),
 data_status TEXT NOT NULL CHECK (typeof(data_status) = 'text' AND data_status IN ('PRESENT', 'PURGED')),
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
 created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text' AND {_UTC_FIELD.format(field='created_at')}),
 updated_at TEXT NOT NULL CHECK (typeof(updated_at) = 'text' AND {_UTC_FIELD.format(field='updated_at')}),
 CHECK (NOT (status = 'INSTALLED' AND data_status = 'PURGED'))
)'''

_PROTECTED_APP_EVENTS_SQL = f'''CREATE TABLE "protected_app_events" (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 app_id TEXT NOT NULL REFERENCES protected_apps (app_id) CHECK ({_V11_APP_ID_CHECK}),
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
 operation TEXT NOT NULL CHECK (typeof(operation) = 'text' AND operation IN ('INSTALL_APP', 'UPDATE_APP', 'REMOVE_APP', 'REINSTALL_APP', 'PURGE_DATA')),
 run_id TEXT NOT NULL REFERENCES runs (id) CHECK (typeof(run_id) = 'text'),
 artifact_digest TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='artifact_digest')}),
 stack_profile TEXT NOT NULL CHECK ({_V11_STACK_PROFILE_CHECK}),
 data_volume_id TEXT NOT NULL CHECK ({_V11_VOL_ID_CHECK}),
 request_id TEXT NOT NULL UNIQUE CHECK ({_V11_REQUEST_ID_CHECK}),
 confirmation_sha256 TEXT CHECK (confirmation_sha256 IS NULL OR ({_V11_SHA256_FIELD.format(field='confirmation_sha256')})),
 created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text' AND {_UTC_FIELD.format(field='created_at')}),
 UNIQUE (app_id, revision),
 CHECK ((operation = 'PURGE_DATA' AND confirmation_sha256 IS NOT NULL) OR (operation != 'PURGE_DATA' AND confirmation_sha256 IS NULL))
)'''

_EXPECTED_V11 = {
    **_EXPECTED_V10,
    ('table', 'protected_apps'): _PROTECTED_APPS_SQL.strip(),
    ('table', 'protected_app_events'): _PROTECTED_APP_EVENTS_SQL.strip(),
}

_V12_TARGET_ENV_RE = re.compile(r'^[a-z0-9][a-z0-9._-]{0,127}$')
_V12_REASON_CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{0,63}$')
_V12_TRIM_SQL = "trim({field}, char(9)||char(10)||char(11)||char(12)||char(13)||' ')"
_V12_PROTECTED_APP_ID_CHECK = (
    "typeof(protected_app_id) = 'text' AND length(protected_app_id) BETWEEN 1 AND 64 "
    "AND substr(protected_app_id, 1, 1) GLOB '[a-z0-9]' AND protected_app_id NOT GLOB '*[^a-z0-9._-]*' "
    "AND instr(protected_app_id, '..') = 0"
)
_V12_TARGET_ENV_CHECK = (
    "typeof(target_environment) = 'text' AND length(target_environment) BETWEEN 1 AND 128 "
    "AND substr(target_environment, 1, 1) GLOB '[a-z0-9]' AND target_environment NOT GLOB '*[^a-z0-9._-]*' "
    "AND instr(target_environment, '..') = 0"
)
_V12_REASON_CODE_CHECK = (
    "typeof({field}) = 'text' AND length({field}) BETWEEN 1 AND 64 "
    "AND substr({field}, 1, 1) GLOB '[A-Z]' AND {field} NOT GLOB '*[^A-Z0-9_]*'"
)
_V12_DETAIL_CHECK = (
    "typeof({field}) = 'text' AND length({field}) BETWEEN 1 AND 512 "
    "AND {field} = trim({field}, char(9)||char(10)||char(11)||char(12)||char(13)||' ') "
    "AND length(trim({field}, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0"
)

_DELIVERY_RECORDS_SQL = f'''CREATE TABLE "delivery_records" (
 delivery_id TEXT PRIMARY KEY NOT NULL CHECK (typeof(delivery_id) = 'text' AND length(delivery_id) = 36),
 run_id TEXT NOT NULL REFERENCES runs (id) CHECK (typeof(run_id) = 'text'),
 modality TEXT NOT NULL CHECK (typeof(modality) = 'text' AND modality IN ('protected', 'exported')),
 target_environment TEXT NOT NULL CHECK ({_V12_TARGET_ENV_CHECK}),
 environment_fingerprint_sha256 TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='environment_fingerprint_sha256')}),
 artifact_digest TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='artifact_digest')}),
 stack_profile TEXT NOT NULL CHECK ({_V11_STACK_PROFILE_CHECK}),
 stack_profile_sha256 TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='stack_profile_sha256')}),
 status TEXT NOT NULL CHECK (typeof(status) = 'text' AND status IN ('DELIVERED', 'STALE')),
 harness_protection_applies INTEGER NOT NULL CHECK (typeof(harness_protection_applies) = 'integer' AND ((modality = 'protected' AND harness_protection_applies = 1) OR (modality = 'exported' AND harness_protection_applies = 0))),
 protected_app_id TEXT REFERENCES protected_apps (app_id) CHECK ((modality = 'protected' AND protected_app_id IS NOT NULL AND {_V12_PROTECTED_APP_ID_CHECK}) OR (modality = 'exported' AND protected_app_id IS NULL)),
 bundle_sha256 TEXT CHECK ((modality = 'exported' AND bundle_sha256 IS NOT NULL AND {_V11_SHA256_FIELD.format(field='bundle_sha256')}) OR (modality = 'protected' AND bundle_sha256 IS NULL)),
 guide_sha256 TEXT CHECK ((modality = 'exported' AND guide_sha256 IS NOT NULL AND {_V11_SHA256_FIELD.format(field='guide_sha256')}) OR (modality = 'protected' AND guide_sha256 IS NULL)),
 smoke_spec_sha256 TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='smoke_spec_sha256')}),
 smoke_evidence_sha256 TEXT NOT NULL CHECK ({_V11_SHA256_FIELD.format(field='smoke_evidence_sha256')}),
 smoke_summary_ref TEXT NOT NULL CHECK (typeof(smoke_summary_ref) = 'text' AND length(smoke_summary_ref) BETWEEN 1 AND 256 AND smoke_summary_ref = {_V12_TRIM_SQL.format(field='smoke_summary_ref')} AND substr(smoke_summary_ref, 1, 9) = 'evidence/' AND instr(smoke_summary_ref, '..') = 0 AND instr(smoke_summary_ref, char(92)) = 0),
 unverified_integrations_json TEXT NOT NULL CHECK (typeof(unverified_integrations_json) = 'text' AND json_valid(unverified_integrations_json) AND json_type(unverified_integrations_json) = 'array'),
 stale_reason_code TEXT CHECK ((status = 'DELIVERED' AND stale_reason_code IS NULL) OR (status = 'STALE' AND stale_reason_code IS NOT NULL AND {_V12_REASON_CODE_CHECK.format(field='stale_reason_code')})),
 stale_detail TEXT CHECK ((status = 'DELIVERED' AND stale_detail IS NULL) OR (status = 'STALE' AND stale_detail IS NOT NULL AND {_V12_DETAIL_CHECK.format(field='stale_detail')})),
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND ((status = 'DELIVERED' AND revision = 1) OR (status = 'STALE' AND revision = 2))),
 created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text' AND {_UTC_FIELD.format(field='created_at')}),
 updated_at TEXT NOT NULL CHECK (typeof(updated_at) = 'text' AND {_UTC_FIELD.format(field='updated_at')})
)'''

_DELIVERY_RECORD_EVENTS_SQL = f'''CREATE TABLE "delivery_record_events" (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 delivery_id TEXT NOT NULL REFERENCES delivery_records (delivery_id) CHECK (typeof(delivery_id) = 'text' AND length(delivery_id) = 36),
 revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision IN (1, 2)),
 operation TEXT NOT NULL CHECK (typeof(operation) = 'text' AND ((revision = 1 AND operation = 'RECORD_DELIVERED') OR (revision = 2 AND operation = 'MARK_STALE'))),
 request_id TEXT NOT NULL UNIQUE CHECK ({_V11_REQUEST_ID_CHECK}),
 reason_code TEXT CHECK ((operation = 'RECORD_DELIVERED' AND reason_code IS NULL) OR (operation = 'MARK_STALE' AND reason_code IS NOT NULL AND {_V12_REASON_CODE_CHECK.format(field='reason_code')})),
 detail TEXT CHECK ((operation = 'RECORD_DELIVERED' AND detail IS NULL) OR (operation = 'MARK_STALE' AND detail IS NOT NULL AND {_V12_DETAIL_CHECK.format(field='detail')})),
 created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text' AND {_UTC_FIELD.format(field='created_at')}),
 UNIQUE (delivery_id, revision)
)'''

_IDX_DELIVERY_RECORDS_ACTIVE_EXPORTED_SQL = (
    'CREATE UNIQUE INDEX "idx_delivery_records_active_exported_slot" '
    'ON "delivery_records" (run_id, target_environment) '
    "WHERE status = 'DELIVERED' AND modality = 'exported'"
)
_IDX_DELIVERY_RECORDS_ACTIVE_PROTECTED_SQL = (
    'CREATE UNIQUE INDEX "idx_delivery_records_active_protected_app" '
    'ON "delivery_records" (protected_app_id, target_environment) '
    "WHERE status = 'DELIVERED' AND protected_app_id IS NOT NULL"
)

_EXPECTED_V12 = {
    **_EXPECTED_V11,
    ('table', 'delivery_records'): _DELIVERY_RECORDS_SQL.strip(),
    ('table', 'delivery_record_events'): _DELIVERY_RECORD_EVENTS_SQL.strip(),
    ('index', 'idx_delivery_records_active_exported_slot'): _IDX_DELIVERY_RECORDS_ACTIVE_EXPORTED_SQL.strip(),
    ('index', 'idx_delivery_records_active_protected_app'): _IDX_DELIVERY_RECORDS_ACTIVE_PROTECTED_SQL.strip(),
}


def compute_purge_confirmation_sha256(app_id: str, data_volume_id: str, expected_revision: int) -> str:
    """Calcula SHA-256 canônico da confirmação explícita para exclusão permanente de /data."""
    if type(app_id) is not str or '..' in app_id or not _V11_APP_ID_RE.fullmatch(app_id):
        raise CoreError('app_id inválido para confirmação de exclusão de dados.')
    if type(data_volume_id) is not str or not _V11_VOLUME_ID_RE.fullmatch(data_volume_id):
        raise CoreError('data_volume_id inválido para confirmação de exclusão de dados.')
    if type(expected_revision) is not int or expected_revision < 1:
        raise CoreError('expected_revision inválido para confirmação de exclusão de dados.')
    payload = {
        'action': 'PURGE_PROTECTED_APP_DATA',
        'app_id': app_id,
        'data_volume_id': data_volume_id,
        'expected_revision': expected_revision,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def init_v4(connection):
    for sql in (
        RUNS_V4_SQL,
        EVIDENCE_V4_SQL,
        TRANSITIONS_V4_SQL,
        CHECKPOINTS_V4_SQL,
        IDX_EVIDENCE_V4_SQL,
        IDX_CHECKPOINTS_V4_SQL,
    ):
        connection.execute(sql)
    connection.execute('PRAGMA user_version = 4')


def _validate_ledger_schema(connection, expected, version):
    objects = connection.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"
    ).fetchall()
    actual = {(row['type'], row['name']): (row['sql'] or '').strip() for row in objects}
    if len(objects) != len(expected) or actual != expected:
        raise CoreError(f'Esquema SQLite v{version} incompatível.')


def validate_schema_v4(connection):
    """Valida o esquema exato sem varrer dados do ledger."""
    _validate_ledger_schema(connection, _EXPECTED_V4, 4)


def validate_schema_v5(connection):
    _validate_ledger_schema(connection, _EXPECTED_V5, 5)


def validate_schema_v6(connection):
    _validate_ledger_schema(connection, _EXPECTED_V6, 6)


def validate_schema_v7(connection):
    _validate_ledger_schema(connection, _EXPECTED_V7, 7)


def validate_schema_v8(connection):
    _validate_ledger_schema(connection, _EXPECTED_V8, 8)


def validate_schema_v9(connection):
    _validate_ledger_schema(connection, _EXPECTED_V9, 9)


def validate_schema_v10(connection):
    _validate_ledger_schema(connection, _EXPECTED_V10, 10)


def validate_schema_v11(connection):
    _validate_ledger_schema(connection, _EXPECTED_V11, 11)


def validate_schema_v12(connection):
    _validate_ledger_schema(connection, _EXPECTED_V12, 12)


def validate_schema_v13(connection):
    from ..dependencies.package_store import DDL

    _validate_ledger_schema(connection, {**_EXPECTED_V12, **DDL}, 13)


def migrate_v13(store):
    """Adesão explícita ao ledger de dependências, preservando o esquema anterior."""
    from ..dependencies.package_store import DDL, check_integrity

    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (12, 13):
                raise CoreError('Migração para v13 exige banco SQLite v12 válido.')
            (validate_schema_v12 if version == 12 else validate_schema_v13)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=True)
            store._check_contract_integrity(connection)
            store._check_acceptance_integrity(connection)
            check_v10_integrity(connection, store)
            check_v11_integrity(connection, store)
            check_v12_integrity(connection, store)
            if version == 12:
                for sql in DDL.values():
                    connection.execute(sql)
                connection.execute('PRAGMA user_version = 13')
                validate_schema_v13(connection)
            check_integrity(connection)
            connection.commit()
            return {'schema_version': 13, 'changed': version == 12}
        except BaseException:
            connection.rollback()
            raise


def _validate_v11_stack_profile(value: object) -> str:
    if type(value) is not str or not 1 <= len(value) <= 128 or value != value.strip() or not value.strip():
        raise CoreError('stack_profile inválido em registro de aplicativo protegido.')
    return value


def check_v11_integrity(connection, store) -> None:
    """Valida integridade estrutural e reproduz a máquina de estados de protected_apps (v11)."""
    app_rows = connection.execute('SELECT * FROM "protected_apps" ORDER BY app_id').fetchall()
    event_rows = connection.execute('SELECT * FROM "protected_app_events" ORDER BY app_id, revision').fetchall()

    apps_by_id: dict[str, object] = {}
    for row in app_rows:
        app_id = row['app_id']
        if type(app_id) is not str or '..' in app_id or not _V11_APP_ID_RE.fullmatch(app_id):
            raise CoreError('app_id inválido em protected_apps.')
        store._load_v4(connection, row['run_id'])
        require_sha256(row['artifact_digest'], 'artifact_digest em protected_apps')
        _validate_v11_stack_profile(row['stack_profile'])
        if type(row['data_volume_id']) is not str or not _V11_VOLUME_ID_RE.fullmatch(row['data_volume_id']):
            raise CoreError('data_volume_id inválido em protected_apps.')
        if row['status'] not in _V11_STATUSES or row['data_status'] not in _V11_DATA_STATUSES:
            raise CoreError('status ou data_status inválido em protected_apps.')
        if row['status'] == 'INSTALLED' and row['data_status'] == 'PURGED':
            raise CoreError('Estado inconsistente em protected_apps (INSTALLED com PURGED).')
        if type(row['revision']) is not int or row['revision'] < 1:
            raise CoreError('revision inválida em protected_apps.')
        require_timestamp(row['created_at'])
        require_timestamp(row['updated_at'])
        apps_by_id[app_id] = row

    events_by_app: dict[str, list] = {}
    for ev in event_rows:
        app_id = ev['app_id']
        if app_id not in apps_by_id:
            raise CoreError('Evento órfão em protected_app_events.')
        events_by_app.setdefault(app_id, []).append(ev)

    if set(events_by_app) != set(apps_by_id):
        raise CoreError('protected_apps possui aplicativo sem eventos correspondentes.')

    for app_id, app in apps_by_id.items():
        evs = events_by_app[app_id]
        if len(evs) != app['revision'] or [e['revision'] for e in evs] != list(range(1, len(evs) + 1)):
            raise CoreError('Sequência de revisões inconsistente em protected_app_events.')

        cur_status = None
        cur_data_status = None
        cur_run_id = None
        cur_digest = None
        cur_stack = None

        for ev in evs:
            op = ev['operation']
            if op not in _V11_OPERATIONS:
                raise CoreError('Operação inválida em protected_app_events.')
            store._load_v4(connection, ev['run_id'])
            require_sha256(ev['artifact_digest'], 'artifact_digest em protected_app_events')
            _validate_v11_stack_profile(ev['stack_profile'])
            if ev['data_volume_id'] != app['data_volume_id']:
                raise CoreError('data_volume_id alterado no histórico de protected_app_events.')
            req_id = ev['request_id']
            if type(req_id) is not str or not req_id.strip() or req_id != req_id.strip():
                raise CoreError('request_id inválido em protected_app_events.')
            require_timestamp(ev['created_at'])

            rev = ev['revision']
            conf = ev['confirmation_sha256']
            if rev == 1:
                if op != 'INSTALL_APP' or conf is not None:
                    raise CoreError('Primeiro evento de aplicativo protegido deve ser INSTALL_APP sem confirmação.')
                cur_status = 'INSTALLED'
                cur_data_status = 'PRESENT'
                cur_run_id = ev['run_id']
                cur_digest = ev['artifact_digest']
                cur_stack = ev['stack_profile']
            elif op == 'UPDATE_APP':
                if (cur_status, cur_data_status) != ('INSTALLED', 'PRESENT') or conf is not None:
                    raise CoreError('Transição UPDATE_APP inválida no histórico v11.')
                cur_run_id = ev['run_id']
                cur_digest = ev['artifact_digest']
                cur_stack = ev['stack_profile']
            elif op == 'REMOVE_APP':
                if ((cur_status, cur_data_status) != ('INSTALLED', 'PRESENT')
                        or conf is not None
                        or (ev['run_id'], ev['artifact_digest'], ev['stack_profile']) != (cur_run_id, cur_digest, cur_stack)):
                    raise CoreError('Transição REMOVE_APP inválida no histórico v11.')
                cur_status = 'REMOVED'
            elif op == 'REINSTALL_APP':
                if (cur_status, cur_data_status) != ('REMOVED', 'PRESENT') or conf is not None:
                    raise CoreError('Transição REINSTALL_APP inválida no histórico v11.')
                cur_status = 'INSTALLED'
                cur_run_id = ev['run_id']
                cur_digest = ev['artifact_digest']
                cur_stack = ev['stack_profile']
            elif op == 'PURGE_DATA':
                if ((cur_status, cur_data_status) != ('REMOVED', 'PRESENT')
                        or (ev['run_id'], ev['artifact_digest'], ev['stack_profile']) != (cur_run_id, cur_digest, cur_stack)):
                    raise CoreError('Transição PURGE_DATA inválida no histórico v11.')
                expected_conf = compute_purge_confirmation_sha256(app_id, app['data_volume_id'], rev - 1)
                if type(conf) is not str or conf != expected_conf:
                    raise CoreError('confirmation_sha256 inválido em PURGE_DATA.')
                cur_data_status = 'PURGED'
            else:
                raise CoreError('Transição desconhecida em protected_app_events.')

        if ((cur_status, cur_data_status, cur_run_id, cur_digest, cur_stack)
                != (app['status'], app['data_status'], app['run_id'], app['artifact_digest'], app['stack_profile'])
                or app['created_at'] != evs[0]['created_at']
                or app['updated_at'] != evs[-1]['created_at']):
            raise CoreError('Cabeça protected_apps diverge do histórico de eventos v11.')


def check_v10_integrity(connection, store) -> None:
    """Confere disjunção de plan_integration_runs e integridade estrutural de v10."""
    overlap = connection.execute(
        'SELECT p.integration_run_id FROM "plan_integration_runs" AS p '
        'JOIN "managed_ticket_runs" AS m ON m.run_id = p.integration_run_id'
    ).fetchall()
    if overlap:
        raise CoreError('integration_run_id não pode existir em managed_ticket_runs.')

    int_rows = connection.execute(
        '''SELECT p.*, r.spec_id AS run_spec, r.spec_version AS run_version, r.ticket_id AS run_ticket,
                  h.revision AS head_revision, h.spec_version AS head_version, h.spec_sha256 AS head_sha256
           FROM "plan_integration_runs" AS p
           JOIN "runs" AS r ON r.id = p.integration_run_id
           LEFT JOIN "ticket_plan_heads" AS h ON h.change_id = p.change_id'''
    ).fetchall()
    for row in int_rows:
        if (type(row['request_id']) is not str or not row['request_id'].strip()
                or row['request_id'] != row['request_id'].strip()):
            raise CoreError('request_id de plan_integration_runs inválido.')
        require_sha256(row['spec_sha256'], 'spec_sha256 em plan_integration_runs')
        require_sha256(row['plan_sha256'], 'plan_sha256 em plan_integration_runs')
        require_timestamp(row['created_at'])
        if type(row['approval_revision']) is not int or row['approval_revision'] < 1:
            raise CoreError('approval_revision em plan_integration_runs inválido.')
        if ((row['run_spec'], row['run_version']) != (row['change_id'], row['spec_version'])
                or row['run_ticket'] is not None):
            raise CoreError('Vínculo de run de integração incompatível com o plano ou ledger.')
        if (row['head_revision'] is None or row['approval_revision'] > row['head_revision']
                or (row['approval_revision'] == row['head_revision']
                    and (row['spec_version'], row['spec_sha256']) != (row['head_version'], row['head_sha256']))):
            raise CoreError('Vínculo de run de integração diverge da revisão aprovada do plano.')

    attempt_rows = connection.execute(
        'SELECT * FROM "ticket_execution_attempts" ORDER BY run_id, run_revision, attempt_number'
    ).fetchall()
    groups: dict[tuple[str, int], list] = {}
    for row in attempt_rows:
        groups.setdefault((row['run_id'], row['run_revision']), []).append(row)

    for (run_id, run_rev), rows in groups.items():
        run = store._load_v4(connection, run_id)
        if type(run_rev) is not int or run_rev < 1 or run_rev > run.revision:
            raise CoreError('run_revision de tentativa de execução incompatível com o ledger.')
        if not any(ev.revision == run_rev and ev.operation == 'START_RUN' for ev in run.events):
            raise CoreError('Tentativa de execução não corresponde a uma transição START_RUN válida.')
        if len(rows) > 5 or [r['attempt_number'] for r in rows] != list(range(1, len(rows) + 1)):
            raise CoreError('Numeração de tentativas em ticket_execution_attempts inconsistente.')
        for row in rows:
            req_id = row['request_id']
            if type(req_id) is not str or not req_id.strip() or req_id != req_id.strip():
                raise CoreError('request_id de tentativa de execução inválido.')
            adapter = row['adapter']
            if type(adapter) is not str or not _V10_ADAPTER_RE.fullmatch(adapter):
                raise CoreError('adapter de tentativa de execução inválido.')
            outcome = row['outcome']
            if outcome not in _V10_OUTCOMES_SET or row['phase'] not in _V10_PHASES_SET:
                raise CoreError('outcome ou phase de tentativa de execução inválido.')
            require_text(row['summary'], 'Resumo da tentativa de execução')
            if len(row['summary']) > 512:
                raise CoreError('Resumo da tentativa de execução excede 512 caracteres.')
            ev_sha = row['evidence_sha256']
            if ev_sha is not None:
                require_sha256(ev_sha, 'evidence_sha256 da tentativa')
            elif outcome in _V10_EVIDENCE_REQUIRED_OUTCOMES:
                raise CoreError('Tentativa verificada sem evidence_sha256 obrigatório.')
            checks = strict_json_loads(row['failed_checks_json'], 'failed_checks_json')
            if (type(checks) is not list or len(checks) > 32
                    or any(type(item) is not str or not item.strip() or len(item) > 512 for item in checks)):
                raise CoreError('failed_checks_json inválido em ticket_execution_attempts.')
            dur = row['duration_seconds']
            if type(dur) not in (int, float) or not math.isfinite(float(dur)) or float(dur) < 0.0:
                raise CoreError('duration_seconds inválido em ticket_execution_attempts.')
            require_timestamp(row['created_at'])


def check_v12_integrity(connection, store) -> None:
    """Valida integridade estrutural e replay determinístico de delivery_records (v12)."""
    record_rows = connection.execute('SELECT * FROM "delivery_records" ORDER BY delivery_id').fetchall()
    event_rows = connection.execute('SELECT * FROM "delivery_record_events" ORDER BY delivery_id, revision').fetchall()

    records_by_id: dict[str, object] = {}
    for row in record_rows:
        delivery_id = require_canonical_uuid(row['delivery_id'], 'delivery_id em delivery_records')
        run = store._load_v4(connection, row['run_id'])
        if run.state != 'DONE':
            raise CoreError('delivery_records exige run em estado DONE.')
        modality = row['modality']
        if modality not in ('protected', 'exported'):
            raise CoreError('modality inválido em delivery_records.')
        target_env = row['target_environment']
        if type(target_env) is not str or '..' in target_env or not _V12_TARGET_ENV_RE.fullmatch(target_env):
            raise CoreError('target_environment inválido em delivery_records.')
        require_sha256(row['environment_fingerprint_sha256'], 'environment_fingerprint_sha256 em delivery_records')
        require_sha256(row['artifact_digest'], 'artifact_digest em delivery_records')
        _validate_v11_stack_profile(row['stack_profile'])
        require_sha256(row['stack_profile_sha256'], 'stack_profile_sha256 em delivery_records')
        status = row['status']
        if status not in ('DELIVERED', 'STALE'):
            raise CoreError('status inválido em delivery_records.')
        hpa = row['harness_protection_applies']
        if type(hpa) is not int or hpa != (1 if modality == 'protected' else 0):
            raise CoreError('harness_protection_applies inconsistente em delivery_records.')
        if modality == 'protected':
            app_id = row['protected_app_id']
            if type(app_id) is not str or '..' in app_id or not _V11_APP_ID_RE.fullmatch(app_id):
                raise CoreError('protected_app_id inválido em delivery_records.')
            if row['bundle_sha256'] is not None or row['guide_sha256'] is not None:
                raise CoreError('bundle_sha256/guide_sha256 devem ser NULL em modalidade protected.')
        else:
            if row['protected_app_id'] is not None:
                raise CoreError('protected_app_id deve ser NULL em modalidade exported.')
            require_sha256(row['bundle_sha256'], 'bundle_sha256 em delivery_records')
            require_sha256(row['guide_sha256'], 'guide_sha256 em delivery_records')
        require_sha256(row['smoke_spec_sha256'], 'smoke_spec_sha256 em delivery_records')
        require_sha256(row['smoke_evidence_sha256'], 'smoke_evidence_sha256 em delivery_records')
        ref = row['smoke_summary_ref']
        ref_re = re.compile(rf'^evidence/{re.escape(run.run_id)}/[0-9a-f]{{16}}\.json$')
        if type(ref) is not str or len(ref) > 256 or not ref_re.fullmatch(ref):
            raise CoreError('smoke_summary_ref inválido em delivery_records.')
        unverified = strict_json_loads(row['unverified_integrations_json'], 'unverified_integrations_json em delivery_records')
        if (type(unverified) is not list or len(unverified) > 32
                or any(type(item) is not str or not 1 <= len(item) <= 128 or item != item.strip() or not item.strip()
                       for item in unverified)):
            raise CoreError('unverified_integrations_json inválido em delivery_records.')
        if status == 'DELIVERED':
            if row['revision'] != 1 or row['stale_reason_code'] is not None or row['stale_detail'] is not None:
                raise CoreError('Campos stale inconsistentes para registro DELIVERED.')
        else:
            rc = row['stale_reason_code']
            det = row['stale_detail']
            if (row['revision'] != 2
                    or type(rc) is not str or not _V12_REASON_CODE_RE.fullmatch(rc)
                    or type(det) is not str or not 1 <= len(det) <= 512 or det != det.strip() or not det.strip()):
                raise CoreError('Campos stale inconsistentes para registro STALE.')
        require_timestamp(row['created_at'])
        require_timestamp(row['updated_at'])
        records_by_id[delivery_id] = row

    events_by_delivery: dict[str, list] = {}
    for ev in event_rows:
        delivery_id = require_canonical_uuid(ev['delivery_id'], 'delivery_id em delivery_record_events')
        if delivery_id not in records_by_id:
            raise CoreError('Evento órfão em delivery_record_events.')
        req_id = ev['request_id']
        if type(req_id) is not str or not req_id.strip() or req_id != req_id.strip():
            raise CoreError('request_id inválido em delivery_record_events.')
        require_timestamp(ev['created_at'])
        events_by_delivery.setdefault(delivery_id, []).append(ev)

    for delivery_id, row in records_by_id.items():
        events = events_by_delivery.get(delivery_id, [])
        expected_revisions = [1] if row['status'] == 'DELIVERED' else [1, 2]
        if [ev['revision'] for ev in events] != expected_revisions:
            raise CoreError('Sequência de revisões inválida em delivery_record_events.')
        ev0 = events[0]
        if ev0['operation'] != 'RECORD_DELIVERED' or ev0['reason_code'] is not None or ev0['detail'] is not None:
            raise CoreError('Evento inicial inválido em delivery_record_events.')
        if row['status'] == 'STALE':
            ev1 = events[1]
            if (ev1['operation'] != 'MARK_STALE'
                    or ev1['reason_code'] != row['stale_reason_code']
                    or ev1['detail'] != row['stale_detail']):
                raise CoreError('Evento MARK_STALE divergente em delivery_record_events.')
        if row['created_at'] != events[0]['created_at'] or row['updated_at'] != events[-1]['created_at']:
            raise CoreError('Timestamps de delivery_records divergem do ledger de eventos.')


def migrate_v12(store):
    """Migração opt-in v11 → v12 para entregas por modalidade (protected vs exported/STALE)."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (11, 12):
                raise CoreError('Migração para v12 exige banco SQLite v11 válido.')
            (validate_schema_v11 if version == 11 else validate_schema_v12)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=True)
            store._check_contract_integrity(connection)
            store._check_acceptance_integrity(connection)
            check_v10_integrity(connection, store)
            check_v11_integrity(connection, store)
            if version == 11:
                connection.execute(_DELIVERY_RECORDS_SQL)
                connection.execute(_DELIVERY_RECORD_EVENTS_SQL)
                connection.execute(_IDX_DELIVERY_RECORDS_ACTIVE_EXPORTED_SQL)
                connection.execute(_IDX_DELIVERY_RECORDS_ACTIVE_PROTECTED_SQL)
                connection.execute('PRAGMA user_version = 12')
                validate_schema_v12(connection)
            check_v12_integrity(connection, store)
            connection.commit()
            return {'schema_version': 12, 'changed': version == 11}
        except BaseException:
            connection.rollback()
            raise


def migrate_v11(store):
    """Migração opt-in v10 → v11 para aplicativos protegidos persistentes (B3.8)."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (10, 11):
                raise CoreError('Migração para v11 exige banco SQLite v10 válido.')
            (validate_schema_v10 if version == 10 else validate_schema_v11)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=True)
            store._check_contract_integrity(connection)
            store._check_acceptance_integrity(connection)
            check_v10_integrity(connection, store)
            if version == 10:
                connection.execute(_PROTECTED_APPS_SQL)
                connection.execute(_PROTECTED_APP_EVENTS_SQL)
                connection.execute('PRAGMA user_version = 11')
                validate_schema_v11(connection)
            check_v11_integrity(connection, store)
            connection.commit()
            return {'schema_version': 11, 'changed': version == 10}
        except BaseException:
            connection.rollback()
            raise


def migrate_v10(store):
    """Migração opt-in v9 → v10 para tentativas de execução e vínculo único de integração."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (9, 10):
                raise CoreError('Migração para v10 exige banco SQLite v9 válido.')
            (validate_schema_v9 if version == 9 else validate_schema_v10)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=True)
            store._check_contract_integrity(connection)
            store._check_acceptance_integrity(connection)
            if version == 9:
                connection.execute(_TICKET_EXECUTION_ATTEMPTS_SQL)
                connection.execute(_PLAN_INTEGRATION_RUNS_SQL)
                connection.execute('PRAGMA user_version = 10')
                validate_schema_v10(connection)
            check_v10_integrity(connection, store)
            connection.commit()
            return {'schema_version': 10, 'changed': version == 9}
        except BaseException:
            connection.rollback()
            raise


def migrate_v9(store):
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (8, 9):
                raise CoreError('Migração para v9 exige banco SQLite v8 válido.')
            (validate_schema_v8 if version == 8 else validate_schema_v9)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=True)
            store._check_contract_integrity(connection)
            store._check_acceptance_integrity(connection)
            if version == 8:
                connection.execute(_DISCOVERY_SESSIONS_SQL)
                connection.execute('PRAGMA user_version = 9')
                validate_schema_v9(connection)
            connection.commit()
            return {'schema_version': 9, 'changed': version == 8}
        except BaseException:
            connection.rollback()
            raise


def migrate_v8(store):
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (7, 8):
                raise CoreError('Migração para v8 exige banco SQLite v7 válido.')
            (validate_schema_v7 if version == 7 else validate_schema_v8)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection, allow_started=version == 8)
            store._check_contract_integrity(connection)
            if version == 7:
                connection.execute(_MANAGED_ACCEPTANCES_SQL)
                connection.execute('PRAGMA user_version = 8')
                validate_schema_v8(connection)
            else:
                store._check_acceptance_integrity(connection)
            connection.commit()
            return {'schema_version': 8, 'changed': version == 7}
        except BaseException:
            connection.rollback()
            raise


def migrate_v7(store):
    """Acrescenta os contratos de execução sem modificar vínculos existentes."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (6, 7):
                raise CoreError('Migração para v7 exige banco SQLite v6 válido.')
            (validate_schema_v6 if version == 6 else validate_schema_v7)(connection)
            check_integrity_v4(connection, store)
            store._check_managed_integrity(connection)
            if version == 6:
                connection.execute(_MANAGED_CONTRACTS_SQL)
                connection.execute('PRAGMA user_version = 7')
                validate_schema_v7(connection)
            else:
                store._check_contract_integrity(connection)
            connection.commit()
            return {'schema_version': 7, 'changed': version == 6}
        except BaseException:
            connection.rollback()
            raise


def migrate_v6(store):
    """Acrescenta vínculos de tickets, sem reescrever o ledger nem os planos."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version == 5:
                validate_schema_v5(connection)
                check_integrity_v4(connection, store)
                connection.execute(_MANAGED_RUNS_SQL)
                connection.execute('PRAGMA user_version = 6')
                validate_schema_v6(connection)
            elif version == 6:
                validate_schema_v6(connection)
                check_integrity_v4(connection, store)
                store._check_managed_integrity(connection)
            else:
                raise CoreError('Migração para v6 exige banco SQLite v5 válido.')
            connection.commit()
            return {'schema_version': 6, 'changed': version == 5}
        except BaseException:
            connection.rollback()
            raise


def migrate_v5(store):
    """Acrescenta a persistência do PLAN, sem reescrever o ledger v4."""
    with store._connection('rw') as connection:
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version == 4:
                validate_schema_v4(connection)
                check_integrity_v4(connection, store)
                for sql in _V5_TABLES.values():
                    connection.execute(sql)
                connection.execute('PRAGMA user_version = 5')
                validate_schema_v5(connection)
            elif version == 5:
                validate_schema_v5(connection)
                check_integrity_v4(connection, store)
            else:
                raise CoreError('Migração para v5 exige banco SQLite v4 válido.')
            connection.commit()
            return {'schema_version': 5, 'changed': version == 4}
        except BaseException:
            connection.rollback()
            raise


def check_integrity_v4(connection, store) -> int:
    """Verificação profunda v4 (usada por doctor e migrate_v4, nunca em show/policy)."""
    if connection.execute('PRAGMA quick_check').fetchall()[0][0] != 'ok':
        raise CoreError('Banco v4 com dados ou restrições inválidos.')
    if connection.execute('PRAGMA foreign_key_check').fetchall():
        raise CoreError('Banco v4 com referências órfãs.')
    run_rows = connection.execute('SELECT id FROM "runs" ORDER BY id').fetchall()
    total_transitions = 0
    total_evidence = 0
    total_checkpoints = 0
    for row in run_rows:
        loaded = store._load_v4(connection, row['id'])
        total_transitions += len(loaded.events)
        total_evidence += len(loaded.evidence_refs)
        total_checkpoints += len(loaded.checkpoints)
    if (total_transitions != connection.execute('SELECT count(*) FROM "transitions"').fetchone()[0]
            or total_evidence != connection.execute('SELECT count(*) FROM "evidence_refs"').fetchone()[0]
            or total_checkpoints != connection.execute('SELECT count(*) FROM "checkpoints"').fetchone()[0]):
        raise CoreError('Banco v4 contém registros órfãos fora do conjunto de execuções.')
    return len(run_rows)


def migrate_v4(store):
    """Migra banco v3 íntegro para ledger unificado v4 em uma única transação."""
    with store._connection('rw') as connection:
        connection.execute('PRAGMA legacy_alter_table = OFF')
        connection.execute('BEGIN IMMEDIATE')
        try:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version == 4:
                validate_schema_v4(connection)
                check_integrity_v4(connection, store)
                connection.commit()
                return {'schema_version': 4, 'migrated': False}
            if version != 3:
                raise CoreError('Migração v4 exige banco v3 íntegro.')
            validate_schema(connection, 3)
            check_integrity(connection, store, 3)

            runs = connection.execute('SELECT * FROM "runs" ORDER BY id').fetchall()
            events = connection.execute('SELECT * FROM "events" ORDER BY sequence').fetchall()
            blocks = {row['run_id']: row for row in connection.execute('SELECT * FROM "block_requests"').fetchall()}
            unblocks = {row['run_id']: row for row in connection.execute('SELECT * FROM "unblock_requests"').fetchall()}

            connection.execute(RUNS_V4_SQL.replace('"runs"', '"runs_v4"', 1))
            runs_by_id = {row['id']: row for row in runs}
            events_by_run: dict[str, list] = {row['id']: [] for row in runs}
            for event in events:
                events_by_run[event['run_id']].append(event)

            for run in runs:
                updated_at = events_by_run[run['id']][-1]['created_at']
                connection.execute(
                    'INSERT INTO "runs_v4" (id, request_id, spec_id, spec_version, ticket_id, mode, state, created_at, updated_at, revision) '
                    'VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)',
                    (run['id'], run['request_id'], run['spec_id'], run['spec_version'],
                     'STANDARD', run['state'], run['created_at'], updated_at, run['revision']),
                )

            connection.execute(EVIDENCE_V4_SQL.replace('"runs"', '"runs_v4"'))
            connection.execute(TRANSITIONS_V4_SQL.replace('"runs"', '"runs_v4"'))
            connection.execute(CHECKPOINTS_V4_SQL.replace('"runs"', '"runs_v4"'))

            for event in events:
                rid = event['run_id']
                if event['kind'] == 'RUN_CREATED':
                    connection.execute(
                        'INSERT INTO "transitions" (sequence, run_id, revision, operation, kind, from_state, to_state, '
                        'request_id, created_at, actor_route) VALUES (?, ?, 0, ?, ?, NULL, ?, ?, ?, ?)',
                        (event['sequence'], rid, 'CREATE_RUN', 'RUN_CREATED', 'PENDING',
                         runs_by_id[rid]['request_id'], event['created_at'], 'CORE_LOCAL'),
                    )
                elif event['kind'] == 'RUN_BLOCKED':
                    block = blocks[rid]
                    meta = json.dumps({
                        'core_manifest_sha256': block['core_manifest_sha256'],
                        'control_sha256': block['control_sha256'],
                        'authorization_rule_version': block['authorization_rule_version'],
                        'result_schema_version': block['result_schema_version'],
                    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
                    connection.execute(
                        'INSERT INTO "transitions" (sequence, run_id, revision, operation, kind, from_state, to_state, '
                        'request_id, created_at, reason, reason_code, block_category, next_action, authorization_id, '
                        'actor_route, legacy_meta_json) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (event['sequence'], rid, 'BLOCK_RUN', 'RUN_BLOCKED', 'PENDING', 'BLOCKED',
                         block['request_id'], event['created_at'], block['reason'], 'ADMIN_PAUSE', 'ADMIN_PAUSE',
                         'Retire a pausa administrativa quando for seguro continuar.',
                         block['authorization_id'], block['controller_route'], meta),
                    )
                elif event['kind'] == 'RUN_UNBLOCKED':
                    unblock = unblocks[rid]
                    meta = json.dumps({
                        'core_manifest_sha256': unblock['core_manifest_sha256'],
                        'control_sha256': unblock['control_sha256'],
                        'authorization_rule_version': unblock['authorization_rule_version'],
                        'blocked_event_sequence': unblock['blocked_event_sequence'],
                    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
                    connection.execute(
                        'INSERT INTO "transitions" (sequence, run_id, revision, operation, kind, from_state, to_state, '
                        'request_id, created_at, reason, authorization_id, actor_route, legacy_meta_json) '
                        'VALUES (?, ?, 2, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (event['sequence'], rid, 'UNBLOCK_RUN', 'RUN_UNBLOCKED', 'BLOCKED', 'PENDING',
                         unblock['request_id'], event['created_at'], unblock['reason'],
                         unblock['authorization_id'], unblock['controller_route'], meta),
                    )
                else:
                    raise CoreError('Tipo de evento v3 desconhecido durante migração v4.')

            for old in ('unblock_requests', 'block_requests', 'events', 'runs'):
                connection.execute(f'DROP TABLE "{old}"')
            connection.execute('ALTER TABLE "runs_v4" RENAME TO "runs"')
            connection.execute(IDX_EVIDENCE_V4_SQL)
            connection.execute(IDX_CHECKPOINTS_V4_SQL)

            validate_schema_v4(connection)
            checked_runs = check_integrity_v4(connection, store)
            if (checked_runs != len(runs)
                    or connection.execute('SELECT count(*) FROM "transitions"').fetchone()[0] != len(events)):
                raise CoreError('Migração v4 não preservou a contagem original de dados.')
            connection.execute('PRAGMA user_version = 4')
            connection.commit()
            return {'schema_version': 4, 'migrated': True, 'migrated_runs': checked_runs, 'migrated_transitions': len(events)}
        except BaseException:
            connection.rollback()
            raise
