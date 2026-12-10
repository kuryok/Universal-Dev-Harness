"""Aprovação e persistência dos planos e vínculos com execuções gerenciadas."""

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from ..dependencies.package_store import DependencyWorkflowError, require_legacy_path
import hashlib
import json
import math

from ..core.domain import (
    CoreError,
    VALID_MODES,
    require_canonical_uuid,
    require_sha256,
    require_text,
    require_timestamp,
    strict_json_loads,
)
from ..core.migrations import (
    _V10_ADAPTER_RE,
    _V10_EVIDENCE_REQUIRED_OUTCOMES,
    _V10_OUTCOMES_SET,
    _V10_PHASES_SET,
)
from .ticket_contract import normalize_contract, verify_contract_seal
from .ticket_plan import (
    TicketPlanError, _IDENTITY_FIELDS, _approved_pairs, _identity, _normalize_ticket,
    _require_identifier, _require_list, _require_object, _topological_order,
    validate_ticket_plan,
)
from .ticket_acceptance import (
    acceptance_snapshot, completion_evidence, review_details, review_evidence, verified_snapshot, verify_review,
)
from ..core.transitions import ConflictError, EvidenceRequest
from ..core.trust_store import TrustStore


def _reference(ref):
    _require_object(ref, 'identidade da especificação', *_IDENTITY_FIELDS)
    return _identity(ref)


def _revision(value):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise CoreError('Revisão de aprovação inválida.')
    return value


def _require_clean_request_id(value, label='Identificador da requisição'):
    if type(value) is not str or not value.strip() or value != value.strip():
        raise CoreError(f'{label} deve ser texto não vazio sem espaços nas pontas.')
    return value


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _encode(data):
    text = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return text, _digest(text)


def _decode(text, digest, key):
    if _digest(text) != digest:
        raise CoreError('Hash do registro do PLAN diverge do conteúdo persistido.')
    data = strict_json_loads(text, 'Registro do PLAN')
    if type(data) is not dict or tuple(data.get(field) for field in _IDENTITY_FIELDS) != key:
        raise CoreError('Identidade do registro persistido do PLAN incompatível.')
    return data


def _checked_ticket_ids(text, digest, key):
    plan = _decode(text, digest, key)
    tickets = plan.get('tickets')
    if type(tickets) is not list or not 1 <= len(tickets) <= 128:
        raise CoreError('Lista de tickets persistida inválida.')
    ids = set()
    for ticket in tickets:
        if type(ticket) is not dict or type(ticket.get('id')) is not str or ticket['id'] in ids:
            raise CoreError('Identificador de ticket persistido ausente ou repetido.')
        ids.add(ticket['id'])
    return ids


def check_managed_integrity(db, *, allow_started=False):
    rows = db.execute('''SELECT m.*, r.spec_id AS run_spec, r.spec_version AS run_version,
                            r.ticket_id AS run_ticket, r.state, h.revision AS head_revision,
                            h.spec_version AS head_version, h.spec_sha256 AS head_sha256,
                            p.plan_json,
                            EXISTS(SELECT 1 FROM transitions AS t WHERE t.run_id = m.run_id
                                   AND t.operation = 'START_RUN') AS started
                         FROM managed_ticket_runs AS m
                         JOIN runs AS r ON r.id = m.run_id
                         JOIN ticket_plans AS p USING (change_id, spec_version, spec_sha256, plan_sha256)
                         LEFT JOIN ticket_plan_heads AS h ON h.change_id = m.change_id''')
    for row in rows:
        key = (row['change_id'], row['spec_version'], row['spec_sha256'])
        if ((row['run_spec'], row['run_version'], row['run_ticket']) != (*key[:2], row['ticket_id'])
                or row['head_revision'] is None or row['approval_revision'] > row['head_revision']
                or (row['approval_revision'] == row['head_revision']
                    and key[1:] != (row['head_version'], row['head_sha256']))
                or (row['started'] and not allow_started)
                or (not row['started'] and row['state'] not in ('PENDING', 'BLOCKED'))
                or row['ticket_id'] not in _checked_ticket_ids(row['plan_json'], row['plan_sha256'], key)):
            raise CoreError('Vínculo de execução gerenciada incompatível com plano ou ledger.')


_BINDING_FIELDS = (*_IDENTITY_FIELDS, 'approval_revision', 'plan_sha256', 'ticket_id', 'run_id')


def _contract_result(row, binding):
    text, digest = row['contract_json'], row['contract_sha256']
    if _digest(text) != digest:
        raise CoreError('Hash do contrato gerenciado diverge do registro persistido.')
    contract = strict_json_loads(text, 'Contrato gerenciado')
    if type(contract) is not dict or any(contract.get(field) != binding[field] for field in _BINDING_FIELDS):
        raise CoreError('Contrato persistido incompatível com vínculo gerenciado.')
    return {'contract': contract, 'contract_sha256': digest}


def check_contract_integrity(db):
    for row in db.execute('SELECT m.*, c.contract_json, c.contract_sha256 FROM managed_ticket_contracts AS c '
                          'JOIN managed_ticket_runs AS m ON m.run_id = c.run_id'):
        _contract_result(row, row)


def _approved_input(spec):
    _require_object(spec, 'entrada aprovada', *_IDENTITY_FIELDS, 'tasks', 'task_details')
    key = _identity(spec)
    tasks = spec['tasks']
    pairs = _approved_pairs(tasks)
    _require_object(spec['task_details'], 'task_details', *tasks)
    details = {}
    for task, raw in spec['task_details'].items():
        if type(raw) is not dict or raw.get('mode') not in ('direct', 'split'):
            raise TicketPlanError('Modo da tarefa deve ser direct ou split.')
        mode = raw['mode']
        fields = ('objective', 'checks') if mode == 'direct' else ()
        _require_object(raw, 'detalhes da tarefa', 'mode', 'depends_on', *fields)
        _require_list(raw['depends_on'], 'dependências da tarefa', 0, 127)
        for dependency in raw['depends_on']:
            _require_identifier(dependency, 'dependência da tarefa')
        if len(set(raw['depends_on'])) != len(raw['depends_on']):
            raise TicketPlanError('Dependência repetida na tarefa.')
        item = {'mode': mode, 'depends_on': sorted(raw['depends_on'])}
        if mode == 'direct':
            normalized, _ = _normalize_ticket({
                'id': task, 'objective': raw['objective'], 'checks': raw['checks'],
                'coverage': [{'task_id': task, 'criterion_id': c} for c in tasks[task]],
                'depends_on': [],
            }, pairs)
            item.update(objective=normalized['objective'], checks=normalized['checks'])
        details[task] = item
    _topological_order(details)
    return key, {**dict(zip(_IDENTITY_FIELDS, key)), 'tasks': {t: sorted(cs) for t, cs in tasks.items()},
                 'task_details': details}


def _build_plan(spec, proposal):
    ref = {field: spec[field] for field in _IDENTITY_FIELDS}
    approved = {**ref, 'tasks': spec['tasks']}
    pairs = _approved_pairs(spec['tasks'])
    details = spec['task_details']
    groups = {task: [] for task in details}
    tickets = {}
    for task, item in details.items():
        if item['mode'] == 'direct':
            groups[task].append(task)
            tickets[task] = {
                'id': task, 'objective': item['objective'], 'checks': item['checks'], 'depends_on': [],
                'coverage': [{'task_id': task, 'criterion_id': c} for c in spec['tasks'][task]],
            }
    if proposal is not None:
        _require_object(proposal, 'proposta de subdivisão', *_IDENTITY_FIELDS, 'tickets')
        if _identity(proposal) != _identity(approved):
            raise TicketPlanError('Identidade da proposta de subdivisão divergente.')
        _require_list(proposal['tickets'], 'tickets propostos', 1, 128)
        for raw in proposal['tickets']:
            item, coverage = _normalize_ticket(raw, pairs)
            task_ids = {task for task, _ in coverage}
            if len(task_ids) != 1:
                raise TicketPlanError('Um ticket deve cobrir apenas uma tarefa.')
            task = next(iter(task_ids))
            if details[task]['mode'] != 'split' or item['id'] in tickets:
                raise TicketPlanError('Subdivisão não aprovada ou ID de ticket repetido.')
            groups[task].append(item['id'])
            tickets[item['id']] = item
    for task, ids in groups.items():
        internal = set(ids)
        external = {item for prior in details[task]['depends_on'] for item in groups[prior]}
        for ticket_id in ids:
            dependencies = tickets[ticket_id]['depends_on']
            if not internal.issuperset(dependencies):
                raise TicketPlanError('A proposta só pode declarar dependências internas da tarefa.')
            tickets[ticket_id]['depends_on'] = sorted(set(dependencies) | external)
    return validate_ticket_plan(approved, {**ref, 'tickets': list(tickets.values())})


class TicketPlanInputError(CoreError):
    """Entrada de planejamento rejeitada pelo domínio."""


class TicketPlanSchemaRequiredError(CoreError):
    """Banco sem a versão mínima exigida pela operação."""


class TicketStore:
    """Mantém o histórico de entrada e plano e o ponteiro vigente no mesmo SQLite."""

    def __init__(self, store):
        self.store = store

    @contextmanager
    def _transaction(self, *, write=False, minimum_version=5):
        with self.store._connection('rw' if write else 'ro') as db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                version = self.store._validate_schema(db)
                if version < minimum_version:
                    raise TicketPlanSchemaRequiredError(f'Operação do PLAN exige banco SQLite v{minimum_version} ou posterior.')
                yield db
                db.commit()
            except TicketPlanError as error:
                db.rollback()
                raise TicketPlanInputError(str(error)) from error
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _head(db, change_id):
        row = db.execute('SELECT * FROM ticket_plan_heads WHERE change_id = ?', (change_id,)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _require_current(head, key, revision):
        if head is None or _identity(head) != key or head['revision'] != revision:
            raise ConflictError('A identidade ou a revisão aprovada do PLAN mudou.')

    @staticmethod
    def _input(db, key):
        return db.execute('SELECT input_json, input_sha256 FROM ticket_plan_inputs '
                          'WHERE change_id = ? AND spec_version = ? AND spec_sha256 = ?', key).fetchone()

    @staticmethod
    def _plan(db, key):
        return db.execute('SELECT plan_json, plan_sha256 FROM ticket_plans '
                          'WHERE change_id = ? AND spec_version = ? AND spec_sha256 = ?', key).fetchone()

    def approve(self, spec, *, expected=None):
        with self._transaction(write=True) as db:
            key, normalized = _approved_input(spec)
            text, digest = _encode(normalized)
            head = self._head(db, key[0])
            if expected is None:
                if head is not None:
                    raise ConflictError('Já existe uma aprovação para este change.')
            else:
                if type(expected) is not tuple or len(expected) != 2:
                    raise CoreError('Expectativa de aprovação inválida.')
                self._require_current(head, _reference(expected[0]), _revision(expected[1]))
            saved = self._input(db, key)
            if saved is None:
                db.execute('INSERT INTO ticket_plan_inputs '
                           '(change_id, spec_version, spec_sha256, input_json, input_sha256) '
                           'VALUES (?, ?, ?, ?, ?)', (*key, text, digest))
            elif (saved['input_json'], saved['input_sha256']) != (text, digest):
                raise ConflictError('A entrada aprovada desta identidade já está fixada.')
            if head is None:
                db.execute('INSERT INTO ticket_plan_heads (change_id, spec_version, spec_sha256, revision) '
                           'VALUES (?, ?, ?, 1)', key)
            elif _identity(head) != key:
                db.execute('UPDATE ticket_plan_heads SET spec_version = ?, spec_sha256 = ?, '
                           'revision = revision + 1, active_plan_sha256 = NULL WHERE change_id = ?',
                           (key[1], key[2], key[0]))
            return self._head(db, key[0])

    def materialize(self, ref, *, expected_revision, proposal=None):
        with self._transaction(write=True) as db:
            key, revision = _reference(ref), _revision(expected_revision)
            saved = self._input(db, key)
            if saved is None:
                raise ConflictError('Não há entrada aprovada para esta identidade.')
            spec = _decode(saved['input_json'], saved['input_sha256'], key)
            plan = _build_plan(spec, proposal)
            text, digest = _encode(plan)
            existing = self._plan(db, key)
            if existing is None:
                self._require_current(self._head(db, key[0]), key, revision)
                db.execute('INSERT INTO ticket_plans (change_id, spec_version, spec_sha256, plan_json, plan_sha256) '
                           'VALUES (?, ?, ?, ?, ?)', (*key, text, digest))
            elif (existing['plan_json'], existing['plan_sha256']) != (text, digest):
                raise ConflictError('Já existe outro plano para a mesma identidade aprovada.')
            return {'plan': plan, 'plan_sha256': digest}

    def reconcile(self, ref, *, expected_revision, plan_sha256):
        with self._transaction(write=True) as db:
            key, revision = _reference(ref), _revision(expected_revision)
            self._require_current(self._head(db, key[0]), key, revision)
            row = self._plan(db, key)
            if row is None or type(plan_sha256) is not str or row['plan_sha256'] != plan_sha256:
                raise ConflictError('O digest não identifica o plano persistido vigente.')
            _decode(row['plan_json'], plan_sha256, key)
            db.execute('UPDATE ticket_plan_heads SET active_plan_sha256 = ? WHERE change_id = ?',
                       (plan_sha256, key[0]))
            return self._head(db, key[0])

    def create_managed_run(self, ref, *, approval_revision, plan_sha256, ticket_id, request_id, mode,
                           run_id, created_at):
        with self._transaction(write=True, minimum_version=6) as db:
            key, revision = _reference(ref), _revision(approval_revision)
            _require_identifier(ticket_id, 'ticket_id')
            require_sha256(plan_sha256, 'Digest do plano')
            require_text(request_id, 'Identificador da requisição')
            if type(mode) is not str or mode not in VALID_MODES:
                raise CoreError('Modo adaptativo inválido; use FAST, STANDARD ou DEEP.')

            existing = db.execute('''SELECT r.id, r.mode, m.change_id, m.spec_version, m.spec_sha256,
                                            m.approval_revision, m.ticket_id, m.plan_sha256
                                     FROM runs AS r LEFT JOIN managed_ticket_runs AS m ON m.run_id = r.id
                                     WHERE r.request_id = ?''', (request_id,)).fetchone()
            binding = (*key, revision, ticket_id, plan_sha256)
            if existing is not None:
                if tuple(existing)[1:] != (mode, *binding):
                    raise ConflictError('Requisição já utilizada com outro vínculo ou modo de execução.')
                return self.store._load_v4(db, existing['id'])

            head = self._head(db, key[0])
            self._require_current(head, key, revision)
            if head['active_plan_sha256'] != plan_sha256:
                raise ConflictError('O digest não identifica o plano ativo da revisão aprovada.')
            row = self._plan(db, key)
            if row is None or row['plan_sha256'] != plan_sha256:
                raise CoreError('Plano ativo não corresponde ao registro persistido.')
            if ticket_id not in _checked_ticket_ids(row['plan_json'], plan_sha256, key):
                raise ConflictError('Ticket não encontrado no plano ativo.')
            if db.execute('''SELECT 1 FROM managed_ticket_runs WHERE change_id = ? AND spec_version = ?
                             AND spec_sha256 = ? AND approval_revision = ? AND ticket_id = ?''',
                          binding[:-1]).fetchone() is not None:
                raise ConflictError('Já existe uma execução gerenciada para este ticket e revisão.')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version >= 10 and db.execute(
                'SELECT 1 FROM plan_integration_runs WHERE integration_run_id = ?', (run_id,),
            ).fetchone() is not None:
                raise ConflictError('run_id já pertence a plan_integration_runs.')

            self.store._insert_ledger_run(db, run_id=run_id, request_id=request_id, spec_id=key[0],
                                          spec_version=key[1], created_at=created_at, ticket_id=ticket_id, mode=mode)
            db.execute('''INSERT INTO managed_ticket_runs (change_id, spec_version, spec_sha256,
                          approval_revision, ticket_id, plan_sha256, run_id) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                       (*binding, run_id))
            return self.store._load_v4(db, run_id)

    @staticmethod
    def _contract(db, run_id):
        return db.execute('SELECT contract_json, contract_sha256 FROM managed_ticket_contracts WHERE run_id = ?',
                          (run_id,)).fetchone()

    @staticmethod
    def _binding(db, run_id):
        return db.execute('SELECT * FROM managed_ticket_runs WHERE run_id = ?', (run_id,)).fetchone()

    @classmethod
    def _plan_ticket(cls, db, key, digest, ticket_id):
        row, source = cls._plan(db, key), cls._input(db, key)
        if row is None or row['plan_sha256'] != digest or source is None:
            raise CoreError('Plano ou entrada aprovada inválidos para o contrato.')
        spec = _decode(source['input_json'], source['input_sha256'], key)
        plan = _decode(row['plan_json'], row['plan_sha256'], key)
        try:
            validated = validate_ticket_plan({**dict(zip(_IDENTITY_FIELDS, key)), 'tasks': spec.get('tasks')}, plan)
        except TicketPlanError as error:
            raise CoreError(str(error)) from error
        ticket = next((item for item in validated['tickets'] if item['id'] == ticket_id), None)
        if ticket is None:
            raise CoreError('Ticket ausente do plano aprovado.')
        return ticket

    @staticmethod
    def require_start_context(version, trust_store):
        if version < 8 or not isinstance(trust_store, TrustStore):
            raise ConflictError('Gate de início gerenciado exige SQLite v8 e TrustStore do Core.')

    def authorize_start(self, db, run, trust_store):
        """Exige contrato e aceites vigentes dentro da transação de START_RUN."""
        bound = self.bound_contract(db, 8, run, require_current=True)
        if bound is None:
            raise ConflictError('A execução não possui vínculo gerenciado.')
        contract = bound['contract']
        key = tuple(contract[field] for field in _IDENTITY_FIELDS)
        ticket = self._plan_ticket(db, key, contract['plan_sha256'], contract['ticket_id'])
        payload = {field: value for field, value in contract.items() if field not in _BINDING_FIELDS}
        pairs = {(item['task_id'], item['criterion_id']) for item in ticket['coverage']}
        if normalize_contract(payload, pairs) != payload:
            raise CoreError('Contrato de início diverge da cobertura aprovada.')
        verify_contract_seal(contract, trust_store)

        for prior in ticket['depends_on']:
            accepted = db.execute('''SELECT a.* FROM managed_ticket_runs AS m
                                    JOIN managed_ticket_acceptances AS a ON a.run_id = m.run_id
                                    WHERE m.change_id = ? AND m.spec_version = ? AND m.spec_sha256 = ?
                                    AND m.approval_revision = ? AND m.plan_sha256 = ? AND m.ticket_id = ?''',
                                  (*key, contract['approval_revision'], contract['plan_sha256'], prior)).fetchone()
            if accepted is None:
                raise ConflictError(f'Predecessora {prior} sem aceite oficial nesta geração.')
            snapshot = self._verified_acceptance_snapshot(
                db, accepted['run_id'], accepted['run_revision'], accepted['at_evidence_id'],
                accepted['review_evidence_id'], trust_store,
            )
            if _encode(snapshot) != (accepted['snapshot_json'], accepted['snapshot_sha256']):
                raise CoreError(f'Aceite oficial da predecessora {prior} diverge das evidências verificadas.')

    @classmethod
    def bound_contract(cls, db, version, run, *, require_current):
        """Lê e confere o contrato dentro da transação do chamador."""
        binding = cls._binding(db, run.run_id) if version >= 6 else None
        if binding is None:
            return None
        saved = cls._contract(db, run.run_id) if version >= 7 else None
        if saved is None:
            raise ConflictError('Execução gerenciada sem contrato protegido.')
        key = tuple(binding[field] for field in _IDENTITY_FIELDS)
        if (run.spec_id, run.spec_version, run.ticket_id) != (*key[:2], binding['ticket_id']):
            raise CoreError('Vínculo gerenciado incompatível com a execução.')
        if require_current:
            head = cls._head(db, key[0])
            cls._require_current(head, key, binding['approval_revision'])
            if head['active_plan_sha256'] != binding['plan_sha256']:
                raise ConflictError('O contrato exige o plano ativo da revisão aprovada.')
        return _contract_result(saved, binding)

    def verification_contract(self, run_id, *, expected_revision):
        with self._transaction(minimum_version=4) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            require_legacy_path(db, run_id, version)
            run = self.store._load_v4(db, run_id)
            if run.state != 'IN_PROGRESS' or run.revision != expected_revision or run.has_unknown_pendencies:
                raise ConflictError('Execução mudou antes da verificação oficial.')
            return self.bound_contract(db, version, run, require_current=True)

    def register_contract(self, run_id, *, expected_revision, contract, trust_store):
        with self._transaction(write=True, minimum_version=7) as db:
            require_canonical_uuid(run_id, 'Identificador da execução')
            if type(expected_revision) is not int or not 0 <= expected_revision <= 2**63 - 1:
                raise CoreError('Revisão esperada da execução inválida.')
            binding = self._binding(db, run_id)
            if binding is None:
                raise ConflictError('A execução não possui vínculo gerenciado.')
            run = self.store._load_v4(db, run_id)
            if run.state != 'PENDING' or run.revision != expected_revision:
                raise ConflictError('Registro exige execução PENDING na revisão esperada.')
            key = tuple(binding[field] for field in _IDENTITY_FIELDS)
            head = self._head(db, key[0])
            self._require_current(head, key, binding['approval_revision'])
            if head['active_plan_sha256'] != binding['plan_sha256']:
                raise ConflictError('O contrato exige o plano ativo da revisão aprovada.')

            if (run.spec_id, run.spec_version, run.ticket_id) != (*key[:2], binding['ticket_id']):
                raise CoreError('Vínculo inválido para o contrato.')
            ticket = self._plan_ticket(db, key, binding['plan_sha256'], binding['ticket_id'])
            pairs = {(item['task_id'], item['criterion_id']) for item in ticket['coverage']}
            content = {**{field: binding[field] for field in _BINDING_FIELDS}, **normalize_contract(contract, pairs)}
            text, digest = _encode(content)
            if len(text.encode('utf-8')) > 65536:
                raise CoreError('O contrato excede 64 KiB.')
            saved = self._contract(db, run_id)
            if saved is not None and (saved['contract_json'], saved['contract_sha256']) != (text, digest):
                raise ConflictError('Já existe outro contrato para esta execução gerenciada.')
            verify_contract_seal(content, trust_store)
            if saved is None:
                db.execute('INSERT INTO managed_ticket_contracts (run_id, contract_json, contract_sha256) '
                           'VALUES (?, ?, ?)', (run_id, text, digest))
            return {'contract': content, 'contract_sha256': digest}

    def get_contract(self, run_id):
        with self._transaction(minimum_version=7) as db:
            require_canonical_uuid(run_id, 'Identificador da execução')
            saved = self._contract(db, run_id)
            if saved is None:
                return None
            binding = self._binding(db, run_id)
            if binding is None:
                raise CoreError('Contrato sem vínculo gerenciado.')
            return _contract_result(saved, binding)

    @staticmethod
    def _acceptance_inputs(run_id, expected_revision, request_id, at_evidence_id, trust_store):
        require_canonical_uuid(run_id, 'Identificador da execução')
        require_canonical_uuid(at_evidence_id, 'Identificador da evidência F-04')
        _revision(expected_revision)
        require_text(request_id, 'Identificador da requisição')
        if not isinstance(trust_store, TrustStore):
            raise CoreError('TrustStore confiável é obrigatória.')

    def _acceptance_at(self, db, run_id, expected_revision, at_evidence_id):
        run = self.store._load_v4(db, run_id)
        if run.revision != expected_revision:
            raise ConflictError('A revisão da execução mudou antes do aceite.')
        bound = self.bound_contract(db, 8, run, require_current=True)
        if bound is None:
            raise ConflictError('A execução não possui vínculo gerenciado.')
        return run, bound, completion_evidence(run, bound['contract'], at_evidence_id)

    def record_review(self, run_id, *, expected_revision, request_id, at_evidence_id, independent_context,
                      review_context_ref, confirmation_ref, findings, trust_store, evidence_id, created_at):
        self._acceptance_inputs(run_id, expected_revision, request_id, at_evidence_id, trust_store)
        details = review_details(independent_context=independent_context, review_context_ref=review_context_ref,
                                 confirmation_ref=confirmation_ref, findings=findings)
        with self._transaction(write=True, minimum_version=8) as db:
            require_legacy_path(db, run_id)
            run, bound, at = self._acceptance_at(db, run_id, expected_revision, at_evidence_id)
            snapshot = verified_snapshot(run, bound, at, trust_store)
            report = {**snapshot, **details, 'schema_version': 1, 'request_id': request_id,
                      'kind': 'REVIEW_REPORT', 'verdict': 'PASS'}
            existing = db.execute('SELECT * FROM evidence_refs WHERE request_id = ?', (request_id,)).fetchone()
            if existing is not None:
                review = review_evidence(run, at, existing['evidence_id'])
                if trust_store.read_evidence(run_id, request_id, review.summary_ref, review.evidence_sha256) != report:
                    raise ConflictError('Requisição de revisão já utilizada com outro conteúdo.')
                return {**review.to_dict(), 'schema_version': 4}
            path, digest = trust_store.save_evidence(run_id, request_id, report)
            request = EvidenceRequest(
                run_id=run_id, request_id=request_id, kind='REVIEW_REPORT', verdict='PASS',
                artifact_digest=at.artifact_digest, evidence_sha256=digest, collector_route='OPERATOR_LOCAL',
                summary_ref=str(path.relative_to(trust_store.root)), at_version=at.at_version, commit_sha=at.commit_sha,
            )
            return self.store._write_evidence(db, request, evidence_id, created_at)

    @staticmethod
    def _accepted(row):
        raw = row['snapshot_json']
        if _digest(raw) != row['snapshot_sha256']:
            raise CoreError('Hash do registro de aceite incompatível.')
        snapshot = strict_json_loads(raw, 'Snapshot de aceite')
        if type(snapshot) is not dict or any(snapshot.get(key) != row[key] for key in (
                'run_id', 'run_revision', 'at_evidence_id', 'review_evidence_id')):
            raise CoreError('Snapshot de aceite diverge das referências persistidas.')
        return {**snapshot, 'request_id': row['request_id'], 'created_at': row['created_at'],
                'snapshot_sha256': row['snapshot_sha256']}

    def _verified_acceptance_snapshot(self, db, run_id, expected_revision, at_evidence_id, review_evidence_id,
                                      trust_store):
        run, bound, at = self._acceptance_at(db, run_id, expected_revision, at_evidence_id)
        review = review_evidence(run, at, review_evidence_id)
        snapshot = verified_snapshot(run, bound, at, trust_store)
        verify_review(trust_store, review, snapshot)
        return {**snapshot, 'review_evidence_id': review.evidence_id, 'review_evidence_sha256': review.evidence_sha256}

    def accept(self, run_id, *, expected_revision, request_id, at_evidence_id, review_evidence_id,
               trust_store, created_at):
        self._acceptance_inputs(run_id, expected_revision, request_id, at_evidence_id, trust_store)
        require_canonical_uuid(review_evidence_id, 'Identificador da evidência F-02')
        with self._transaction(write=True, minimum_version=8) as db:
            require_legacy_path(db, run_id)
            row = db.execute('SELECT * FROM managed_ticket_acceptances WHERE request_id = ?', (request_id,)).fetchone()
            if row is not None:
                if (row['run_id'], row['run_revision'], row['at_evidence_id'], row['review_evidence_id']) != (
                        run_id, expected_revision, at_evidence_id, review_evidence_id):
                    raise ConflictError('Requisição de aceite já utilizada com outro conteúdo.')
                return self._accepted(row)
            if db.execute('SELECT 1 FROM managed_ticket_acceptances WHERE run_id = ?', (run_id,)).fetchone():
                raise ConflictError('A execução já possui aceite oficial imutável.')
            snapshot = self._verified_acceptance_snapshot(
                db, run_id, expected_revision, at_evidence_id, review_evidence_id, trust_store,
            )
            raw, digest = _encode(snapshot)
            db.execute('''INSERT INTO managed_ticket_acceptances (run_id, request_id, run_revision, at_evidence_id,
                          review_evidence_id, snapshot_json, snapshot_sha256, created_at)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                       (run_id, request_id, expected_revision, at_evidence_id, review_evidence_id, raw, digest, created_at))
            return {**snapshot, 'request_id': request_id, 'created_at': created_at, 'snapshot_sha256': digest}

    def check_acceptance_integrity(self, db):
        for row in db.execute('SELECT * FROM managed_ticket_acceptances'):
            saved = self._accepted(row)
            run = self.store._load_v4(db, row['run_id'])
            bound = self.bound_contract(db, 8, run, require_current=False)
            if bound is None:
                raise CoreError('Aceite sem contrato gerenciado.')
            at = completion_evidence(run, bound['contract'], saved['at_evidence_id'])
            review = review_evidence(run, at, saved['review_evidence_id'])
            snapshot = acceptance_snapshot(run, bound, at, saved.get('policy_sha256'))
            snapshot.update(review_evidence_id=review.evidence_id, review_evidence_sha256=review.evidence_sha256)
            if _encode(snapshot) != (row['snapshot_json'], row['snapshot_sha256']):
                raise CoreError('Aceite incompatível com o contrato ou ledger.')

    def get_plan(self, ref):
        with self._transaction() as db:
            key = _reference(ref)
            row = self._plan(db, key)
            if row is None:
                return None
            digest = row['plan_sha256']
            return {'plan': _decode(row['plan_json'], digest, key), 'plan_sha256': digest}

    def get_head(self, change_id):
        with self._transaction() as db:
            _require_identifier(change_id, 'change_id')
            return self._head(db, change_id)

    def list_plans(self, *, limit=50, after_change_id=None):
        with self._transaction() as db:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise TicketPlanError('Limite deve ser um inteiro entre 1 e 100.')
            if after_change_id is not None:
                _require_identifier(after_change_id, 'after_change_id')
            rows = db.execute(
                'SELECT change_id, spec_version, spec_sha256, revision, active_plan_sha256 '
                'FROM ticket_plan_heads WHERE change_id COLLATE BINARY > ? '
                'ORDER BY change_id COLLATE BINARY ASC LIMIT ?',
                (after_change_id or '', limit + 1),
            ).fetchall()
            return {'plans': [dict(row) for row in rows[:limit]],
                    'next_after_change_id': rows[limit - 1]['change_id'] if len(rows) > limit else None}

    def managed_handoff_context(self, run_id, *, trust_store):
        """Lê e revalida atomicamente estado persistido, contrato B4.2 e aceites/checkpoints das predecessoras."""
        def _tagged(exc_cls, message, reason_code):
            err = exc_cls(message)
            err.handoff_reason_code = reason_code
            return err

        try:
            require_canonical_uuid(run_id, 'Identificador da execução')
        except CoreError as error:
            raise _tagged(CoreError, str(error), 'HANDOFF_INTEGRITY_VIOLATION') from error
        if not isinstance(trust_store, TrustStore):
            raise _tagged(CoreError, 'TrustStore confiável é obrigatória.', 'HANDOFF_INTEGRITY_VIOLATION')
        with self._transaction(minimum_version=8) as db:
            try:
                require_legacy_path(db, run_id)
            except DependencyWorkflowError as error:
                raise _tagged(ConflictError, str(error), error.reason_code) from error
            run = self.store._load_v4(db, run_id)
            if run.schema_version != 4 or run.state != 'IN_PROGRESS':
                raise _tagged(ConflictError, 'Handoff gerenciado exige execução IN_PROGRESS.', 'HANDOFF_PRECONDITION_FAILED')
            if run.has_unknown_pendencies:
                raise _tagged(ConflictError, 'Pendência UNKNOWN ativa impede handoff gerenciado.', 'UNKNOWN_PENDENCY_ACTIVE')
            bound = self.bound_contract(db, 8, run, require_current=True)
            if bound is None:
                raise _tagged(ConflictError, 'A execução não possui vínculo gerenciado.', 'HANDOFF_PRECONDITION_FAILED')
            contract = bound['contract']
            key = tuple(contract[field] for field in _IDENTITY_FIELDS)
            ticket = self._plan_ticket(db, key, contract['plan_sha256'], contract['ticket_id'])
            payload = {field: value for field, value in contract.items() if field not in _BINDING_FIELDS}
            pairs = {(item['task_id'], item['criterion_id']) for item in ticket['coverage']}
            if normalize_contract(payload, pairs) != payload:
                raise _tagged(CoreError, 'Contrato de handoff diverge da cobertura aprovada.', 'HANDOFF_INTEGRITY_VIOLATION')
            verify_contract_seal(contract, trust_store)
            if not ticket['depends_on']:
                raise _tagged(
                    ConflictError,
                    'Handoff entre tickets exige ao menos uma predecessora direta no plano persistido.',
                    'HANDOFF_PRECONDITION_FAILED',
                )

            predecessors = []
            for prior in sorted(ticket['depends_on']):
                accepted = db.execute('''SELECT a.* FROM managed_ticket_runs AS m
                                         JOIN managed_ticket_acceptances AS a ON a.run_id = m.run_id
                                         WHERE m.change_id = ? AND m.spec_version = ? AND m.spec_sha256 = ?
                                         AND m.approval_revision = ? AND m.plan_sha256 = ? AND m.ticket_id = ?''',
                                      (*key, contract['approval_revision'], contract['plan_sha256'], prior)).fetchone()
                if accepted is None:
                    raise _tagged(
                        ConflictError,
                        f'Predecessora {prior} sem aceite oficial nesta geração.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                prior_run = self.store._load_v4(db, accepted['run_id'])
                if prior_run.has_unknown_pendencies:
                    raise _tagged(
                        ConflictError,
                        f'Predecessora {prior} possui pendência UNKNOWN ativa.',
                        'UNKNOWN_PENDENCY_ACTIVE',
                    )
                if prior_run.state != 'DONE':
                    raise _tagged(
                        ConflictError,
                        f'Predecessora {prior} não está em estado DONE.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                try:
                    snapshot = self._verified_acceptance_snapshot(
                        db, accepted['run_id'], accepted['run_revision'], accepted['at_evidence_id'],
                        accepted['review_evidence_id'], trust_store,
                    )
                except (CoreError, ConflictError) as error:
                    raise _tagged(ConflictError, str(error), 'HANDOFF_EVIDENCE_MISMATCH') from error
                if _encode(snapshot) != (accepted['snapshot_json'], accepted['snapshot_sha256']):
                    raise _tagged(
                        CoreError,
                        f'Aceite oficial da predecessora {prior} diverge das evidências verificadas.',
                        'HANDOFF_EVIDENCE_MISMATCH',
                    )
                if not prior_run.checkpoints:
                    raise _tagged(
                        ConflictError,
                        f'Predecessora {prior} sem checkpoint F-03 registrado.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                latest = prior_run.checkpoints[-1]
                if latest.run_revision != accepted['run_revision']:
                    raise _tagged(
                        ConflictError,
                        f'Último checkpoint F-03 da predecessora {prior} diverge da revisão aceita.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                if latest.has_unknown_pendencies:
                    raise _tagged(
                        ConflictError,
                        f'Predecessora {prior} possui pendência UNKNOWN ativa no checkpoint F-03.',
                        'UNKNOWN_PENDENCY_ACTIVE',
                    )
                if not (latest.base_commit_sha and latest.head_commit_sha and latest.worktree_snapshot_sha256):
                    raise _tagged(
                        ConflictError,
                        f'Checkpoint F-03 da predecessora {prior} incompleto.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                if latest.head_commit_sha != snapshot['commit_sha']:
                    raise _tagged(
                        ConflictError,
                        f'Commit do checkpoint F-03 da predecessora {prior} diverge do commit aceito.',
                        'HANDOFF_INTEGRITY_VIOLATION',
                    )
                if snapshot['at_evidence_sha256'] not in latest.evidence_hashes:
                    raise _tagged(
                        ConflictError,
                        f'Checkpoint F-03 da predecessora {prior} não referencia o AT_RESULT aceito.',
                        'HANDOFF_PRECONDITION_FAILED',
                    )
                predecessors.append({
                    'ticket_id': prior,
                    'run': prior_run,
                    'checkpoint': latest,
                    'acceptance': {
                        **snapshot,
                        'request_id': accepted['request_id'],
                        'created_at': accepted['created_at'],
                        'snapshot_sha256': accepted['snapshot_sha256'],
                    },
                })
            return {
                'run': run,
                'contract': contract,
                'contract_sha256': bound['contract_sha256'],
                'ticket': ticket,
                'predecessors': predecessors,
            }

    @staticmethod
    def _attempt_row_to_dict(row) -> dict:
        return {
            'id': row['id'],
            'run_id': row['run_id'],
            'run_revision': row['run_revision'],
            'attempt_number': row['attempt_number'],
            'request_id': row['request_id'],
            'adapter': row['adapter'],
            'outcome': row['outcome'],
            'phase': row['phase'],
            'summary': row['summary'],
            'evidence_sha256': row['evidence_sha256'],
            'failed_checks': strict_json_loads(row['failed_checks_json'], 'failed_checks_json'),
            'duration_seconds': float(row['duration_seconds']),
            'created_at': row['created_at'],
        }

    def record_execution_attempts(
        self,
        run_id: str,
        *,
        run_revision: int,
        adapter: str,
        attempts: Sequence[Mapping],
        created_at: str,
        request_id_prefix: str | None = None,
    ) -> list[dict]:
        require_canonical_uuid(run_id, 'Identificador da execução')
        if type(run_revision) is not int or not 1 <= run_revision <= 2**63 - 1:
            raise CoreError('Revisão da execução inválida para tentativa.')
        if type(adapter) is not str or not _V10_ADAPTER_RE.fullmatch(adapter):
            raise CoreError('Adaptador inválido para tentativa de execução.')
        if request_id_prefix is not None:
            _require_clean_request_id(request_id_prefix, 'Prefixo de requisição')
        if isinstance(attempts, (str, bytes)) or not isinstance(attempts, Sequence) or not 1 <= len(attempts) <= 5:
            raise CoreError('Lote de tentativas deve conter entre 1 e 5 itens.')
        require_timestamp(created_at)

        normalized: list[dict] = []
        seen_numbers: set[int] = set()
        seen_req_ids: set[str] = set()
        for item in attempts:
            if not isinstance(item, Mapping):
                raise CoreError('Entrada de tentativa deve ser um mapeamento.')
            attempt_number = item.get('attempt_number', item.get('attempt'))
            if type(attempt_number) is not int or not 1 <= attempt_number <= 5:
                raise CoreError('attempt_number deve ser inteiro entre 1 e 5.')
            if attempt_number in seen_numbers:
                raise CoreError('attempt_number duplicado no lote de tentativas.')
            seen_numbers.add(attempt_number)

            if 'request_id' in item and item['request_id'] is not None:
                req_id = _require_clean_request_id(item['request_id'], 'request_id da tentativa')
            elif request_id_prefix is not None:
                req_id = f'{request_id_prefix}:attempt:{attempt_number}'
            else:
                raise CoreError('Cada tentativa exige request_id ou request_id_prefix explícito.')
            if req_id in seen_req_ids:
                raise CoreError('request_id duplicado no lote de tentativas.')
            seen_req_ids.add(req_id)

            outcome = item.get('outcome')
            phase = item.get('phase')
            if outcome not in _V10_OUTCOMES_SET:
                raise CoreError(f'outcome inválido na tentativa: {outcome!r}.')
            if phase not in _V10_PHASES_SET:
                raise CoreError(f'phase inválida na tentativa: {phase!r}.')

            summary = item.get('summary')
            if type(summary) is not str or not summary.strip() or len(summary) > 512:
                raise CoreError('summary da tentativa deve ter entre 1 e 512 caracteres não vazios.')

            ev_sha = item.get('evidence_sha256')
            if ev_sha is not None:
                require_sha256(ev_sha, 'evidence_sha256 da tentativa')
            elif outcome in _V10_EVIDENCE_REQUIRED_OUTCOMES:
                raise CoreError(f'outcome {outcome} exige evidence_sha256 válido.')

            raw_fc = item.get('failed_checks', ())
            if isinstance(raw_fc, (str, bytes)) or not isinstance(raw_fc, (list, tuple)) or len(raw_fc) > 32:
                raise CoreError('failed_checks deve ser lista ou tupla com até 32 itens.')
            fc_list: list[str] = []
            for entry in raw_fc:
                if type(entry) is not str or not entry.strip() or len(entry) > 512:
                    raise CoreError('Item de failed_checks deve ser texto não vazio até 512 caracteres.')
                fc_list.append(entry)
            fc_json = json.dumps(fc_list, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)

            dur = item.get('duration_seconds')
            if type(dur) not in (int, float) or not math.isfinite(float(dur)) or float(dur) < 0.0:
                raise CoreError('duration_seconds deve ser número finito não negativo.')
            dur_val = float(dur)

            normalized.append({
                'attempt_number': attempt_number,
                'request_id': req_id,
                'outcome': outcome,
                'phase': phase,
                'summary': summary,
                'evidence_sha256': ev_sha,
                'failed_checks_json': fc_json,
                'duration_seconds': dur_val,
            })

        with self._transaction(write=True, minimum_version=10) as db:
            if self._binding(db, run_id) is None:
                raise ConflictError('Tentativas de execução exigem vínculo em managed_ticket_runs.')
            run = self.store._load_v4(db, run_id)
            if run_revision > run.revision or not any(
                ev.revision == run_revision and ev.operation == 'START_RUN' for ev in run.events
            ):
                raise ConflictError('run_revision da tentativa não corresponde a uma transição START_RUN válida.')

            results: list[dict] = []
            for entry in normalized:
                existing_req = db.execute(
                    'SELECT * FROM ticket_execution_attempts WHERE request_id = ?',
                    (entry['request_id'],),
                ).fetchone()
                if existing_req is not None:
                    expected = (
                        run_id,
                        run_revision,
                        entry['attempt_number'],
                        adapter,
                        entry['outcome'],
                        entry['phase'],
                        entry['summary'],
                        entry['evidence_sha256'],
                        entry['failed_checks_json'],
                        entry['duration_seconds'],
                    )
                    stored = (
                        existing_req['run_id'],
                        existing_req['run_revision'],
                        existing_req['attempt_number'],
                        existing_req['adapter'],
                        existing_req['outcome'],
                        existing_req['phase'],
                        existing_req['summary'],
                        existing_req['evidence_sha256'],
                        existing_req['failed_checks_json'],
                        float(existing_req['duration_seconds']),
                    )
                    if expected != stored:
                        raise ConflictError('request_id de tentativa já utilizado com outro conteúdo.')
                    results.append(self._attempt_row_to_dict(existing_req))
                    continue

                if run.state != 'IN_PROGRESS' or run.revision != run_revision:
                    raise ConflictError('Gravação de nova tentativa exige execução IN_PROGRESS na revisão correspondente.')
                if db.execute(
                    'SELECT 1 FROM ticket_execution_attempts WHERE run_id = ? AND run_revision = ? AND attempt_number = ?',
                    (run_id, run_revision, entry['attempt_number']),
                ).fetchone() is not None:
                    raise ConflictError('Já existe tentativa persistida para esta execução, revisão e número.')

                cursor = db.execute(
                    '''INSERT INTO ticket_execution_attempts (
                           run_id, run_revision, attempt_number, request_id, adapter, outcome, phase,
                           summary, evidence_sha256, failed_checks_json, duration_seconds, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (
                        run_id,
                        run_revision,
                        entry['attempt_number'],
                        entry['request_id'],
                        adapter,
                        entry['outcome'],
                        entry['phase'],
                        entry['summary'],
                        entry['evidence_sha256'],
                        entry['failed_checks_json'],
                        entry['duration_seconds'],
                        created_at,
                    ),
                )
                row = db.execute(
                    'SELECT * FROM ticket_execution_attempts WHERE id = ?',
                    (cursor.lastrowid,),
                ).fetchone()
                results.append(self._attempt_row_to_dict(row))

            nums = [
                r['attempt_number']
                for r in db.execute(
                    'SELECT attempt_number FROM ticket_execution_attempts WHERE run_id = ? AND run_revision = ? '
                    'ORDER BY attempt_number ASC',
                    (run_id, run_revision),
                ).fetchall()
            ]
            if nums != list(range(1, len(nums) + 1)):
                raise CoreError('Numeração de tentativas em ticket_execution_attempts deve ser contígua a partir de 1.')
            return results

    def list_execution_attempts(self, run_id: str, *, run_revision: int | None = None) -> list[dict]:
        require_canonical_uuid(run_id, 'Identificador da execução')
        if run_revision is not None and (type(run_revision) is not int or run_revision < 1):
            raise CoreError('Revisão da execução inválida para listagem de tentativas.')
        with self._transaction(write=False, minimum_version=10) as db:
            self.store._load_v4(db, run_id)
            if run_revision is not None:
                rows = db.execute(
                    'SELECT * FROM ticket_execution_attempts WHERE run_id = ? AND run_revision = ? '
                    'ORDER BY attempt_number ASC',
                    (run_id, run_revision),
                ).fetchall()
            else:
                rows = db.execute(
                    'SELECT * FROM ticket_execution_attempts WHERE run_id = ? '
                    'ORDER BY run_revision ASC, attempt_number ASC',
                    (run_id,),
                ).fetchall()
            return [self._attempt_row_to_dict(row) for row in rows]

    def create_plan_integration_run(
        self,
        ref,
        *,
        approval_revision: int,
        plan_sha256: str,
        request_id: str,
        mode: str = 'STANDARD',
        run_id: str,
        created_at: str,
    ):
        with self._transaction(write=True, minimum_version=10) as db:
            key, revision = _reference(ref), _revision(approval_revision)
            require_sha256(plan_sha256, 'Digest do plano')
            _require_clean_request_id(request_id)
            if type(mode) is not str or mode not in VALID_MODES:
                raise CoreError('Modo adaptativo inválido; use FAST, STANDARD ou DEEP.')
            require_canonical_uuid(run_id, 'Identificador da execução')
            require_timestamp(created_at)

            existing_int = db.execute(
                'SELECT * FROM plan_integration_runs WHERE request_id = ?',
                (request_id,),
            ).fetchone()
            existing_run = db.execute(
                'SELECT id, mode FROM runs WHERE request_id = ?',
                (request_id,),
            ).fetchone()
            if existing_int is not None:
                if self._binding(db, existing_int['integration_run_id']) is not None:
                    raise CoreError('integration_run_id não pode estar em managed_ticket_runs.')
                loaded = self.store._load_v4(db, existing_int['integration_run_id'])
                stored = (
                    existing_int['change_id'],
                    existing_int['spec_version'],
                    existing_int['spec_sha256'],
                    existing_int['approval_revision'],
                    existing_int['plan_sha256'],
                    loaded.mode,
                )
                if stored != (*key, revision, plan_sha256, mode):
                    raise ConflictError('Requisição de run de integração já utilizada com outro vínculo ou modo.')
                return loaded
            if existing_run is not None:
                raise ConflictError('Requisição já utilizada para criar outra execução.')

            if db.execute(
                'SELECT 1 FROM plan_integration_runs WHERE change_id = ? AND spec_version = ? '
                'AND spec_sha256 = ? AND approval_revision = ?',
                (*key, revision),
            ).fetchone() is not None:
                raise ConflictError('Já existe um run de integração vinculado a esta geração aprovada.')

            head = self._head(db, key[0])
            self._require_current(head, key, revision)
            if head['active_plan_sha256'] != plan_sha256:
                raise ConflictError('O digest não identifica o plano ativo da revisão aprovada.')
            plan_row = self._plan(db, key)
            if plan_row is None or plan_row['plan_sha256'] != plan_sha256:
                raise CoreError('Plano ativo não corresponde ao registro persistido.')
            if self._binding(db, run_id) is not None:
                raise ConflictError('integration_run_id nunca pode pertencer a managed_ticket_runs.')

            self.store._insert_ledger_run(
                db,
                run_id=run_id,
                request_id=request_id,
                spec_id=key[0],
                spec_version=key[1],
                created_at=created_at,
                ticket_id=None,
                mode=mode,
            )
            db.execute(
                '''INSERT INTO plan_integration_runs (
                       change_id, spec_version, spec_sha256, approval_revision,
                       plan_sha256, integration_run_id, request_id, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (*key, revision, plan_sha256, run_id, request_id, created_at),
            )
            return self.store._load_v4(db, run_id)

    def get_plan_integration_run(self, ref, *, approval_revision: int) -> dict | None:
        with self._transaction(write=False, minimum_version=10) as db:
            key, revision = _reference(ref), _revision(approval_revision)
            row = db.execute(
                'SELECT * FROM plan_integration_runs WHERE change_id = ? AND spec_version = ? '
                'AND spec_sha256 = ? AND approval_revision = ?',
                (*key, revision),
            ).fetchone()
            if row is None:
                return None
            if self._binding(db, row['integration_run_id']) is not None:
                raise CoreError('integration_run_id não pode estar em managed_ticket_runs.')
            return {**dict(row), 'run': self.store._load_v4(db, row['integration_run_id'])}

    def plan_execution_snapshot(self, ref, *, approval_revision: int, plan_sha256: str) -> dict:
        """Lê plano aprovado, vínculos gerenciados, contratos, aceites, tentativas e integração em transação única."""
        with self._transaction(write=False, minimum_version=10) as db:
            key, revision = _reference(ref), _revision(approval_revision)
            require_sha256(plan_sha256, 'Digest do plano')
            head = self._head(db, key[0])
            self._require_current(head, key, revision)
            if head['active_plan_sha256'] != plan_sha256:
                raise ConflictError('O digest não identifica o plano ativo da revisão aprovada.')

            plan_row, input_row = self._plan(db, key), self._input(db, key)
            if plan_row is None or plan_row['plan_sha256'] != plan_sha256 or input_row is None:
                raise CoreError('Plano ativo ou entrada aprovada ausente.')
            spec = _decode(input_row['input_json'], input_row['input_sha256'], key)
            plan = _decode(plan_row['plan_json'], plan_row['plan_sha256'], key)
            try:
                validated = validate_ticket_plan({**dict(zip(_IDENTITY_FIELDS, key)), 'tasks': spec.get('tasks')}, plan)
            except TicketPlanError as error:
                raise CoreError(str(error)) from error

            tickets_out: list[dict] = []
            by_id: dict[str, dict] = {}
            for ticket in validated['tickets']:
                tid = ticket['id']
                binding = db.execute(
                    '''SELECT * FROM managed_ticket_runs
                       WHERE change_id = ? AND spec_version = ? AND spec_sha256 = ?
                       AND approval_revision = ? AND ticket_id = ?''',
                    (*key, revision, tid),
                ).fetchone()
                if binding is None or binding['plan_sha256'] != plan_sha256:
                    raise ConflictError(f'Ticket {tid} sem execução gerenciada vinculada ao plano ativo.')
                run = self.store._load_v4(db, binding['run_id'])
                bound = self.bound_contract(db, 10, run, require_current=True)
                if bound is None:
                    raise ConflictError(f'Ticket {tid} sem contrato protegido B4.2.')
                acc_row = db.execute(
                    'SELECT * FROM managed_ticket_acceptances WHERE run_id = ?',
                    (run.run_id,),
                ).fetchone()
                attempt_rows = db.execute(
                    'SELECT * FROM ticket_execution_attempts WHERE run_id = ? ORDER BY run_revision ASC, attempt_number ASC',
                    (run.run_id,),
                ).fetchall()
                entry = {
                    'ticket': ticket,
                    'run': run,
                    'contract': bound['contract'],
                    'contract_sha256': bound['contract_sha256'],
                    'acceptance': self._accepted(acc_row) if acc_row is not None else None,
                    'attempts': [self._attempt_row_to_dict(r) for r in attempt_rows],
                }
                tickets_out.append(entry)
                by_id[tid] = entry

            int_row = db.execute(
                'SELECT * FROM plan_integration_runs WHERE change_id = ? AND spec_version = ? '
                'AND spec_sha256 = ? AND approval_revision = ?',
                (*key, revision),
            ).fetchone()
            integration = None
            if int_row is not None:
                if self._binding(db, int_row['integration_run_id']) is not None:
                    raise CoreError('integration_run_id não pode estar em managed_ticket_runs.')
                integration = {**dict(int_row), 'run': self.store._load_v4(db, int_row['integration_run_id'])}

            return {
                'head': head,
                'plan': validated,
                'plan_sha256': plan_sha256,
                'tickets': tickets_out,
                'tickets_by_id': by_id,
                'integration': integration,
            }
