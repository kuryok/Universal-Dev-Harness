"""Testes complementares de T1 do Change 6 (loop determinístico limitado ADR-014, C6-01)."""
import json
import math
import unittest

from udh.execution.execution_loop import (
    ExecutionBudget,
    ExecutionLoopError,
    MAX_FAILED_CHECKS,
    MAX_SUMMARY_CHARS,
    TicketExecutionSpec,
    run_bounded_ticket_loop,
)

CONTRACT_SHA = 'a' * 64
AT_SHA = 'b' * 64
EVIDENCE_1 = '1' * 64
EVIDENCE_2 = '2' * 64


def _spec() -> TicketExecutionSpec:
    return TicketExecutionSpec(
        run_id='run-c6-t1',
        ticket_id='T-01',
        contract_sha256=CONTRACT_SHA,
        at_sha256=AT_SHA,
    )


def _intact() -> dict:
    return {'intact': True, 'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA}


def _pass_verify(evidence: str = EVIDENCE_1, summary: str = 'OK') -> dict:
    return {
        'verdict': 'PASS',
        'contract_sha256': CONTRACT_SHA,
        'at_sha256': AT_SHA,
        'evidence_sha256': evidence,
        'summary': summary,
    }


def _fail_verify(evidence: str = EVIDENCE_1, summary: str = 'Falha AT', **extra) -> dict:
    out = {
        'verdict': 'FAIL',
        'contract_sha256': CONTRACT_SHA,
        'at_sha256': AT_SHA,
        'evidence_sha256': evidence,
        'summary': summary,
    }
    out.update(extra)
    return out


def _assert_adr025_card(test_case: unittest.TestCase, card, expected_category: str, expected_code: str) -> None:
    test_case.assertIsNotNone(card)
    test_case.assertEqual(card['category'], expected_category)
    test_case.assertEqual(card['reason_code'], expected_code)
    test_case.assertIs(card['allows_bypass'], False)
    for field in ('what_happened', 'why_it_matters', 'what_was_verified', 'safe_next_action'):
        test_case.assertIsInstance(card[field], str)
        test_case.assertTrue(card[field].strip(), f'Campo obrigatório vazio: {field}')


class ExecutionLoopTests(unittest.TestCase):
    def test_budget_spec_and_runner_args_validation_fail_closed(self):
        for bad_attempts in (True, False, 0, -1, 6, '2', 2.0):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=bad_attempts)  # type: ignore[arg-type]

        for bad_total in (True, 0, -5, math.nan, math.inf, 3601, 10**400):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=2, max_total_seconds=bad_total, max_attempt_seconds=10)  # type: ignore[arg-type]

        for bad_attempt in (False, 0, -1, math.nan, math.inf, 901, 10**400):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=2, max_total_seconds=1000, max_attempt_seconds=bad_attempt)  # type: ignore[arg-type]

        with self.assertRaises(ExecutionLoopError):
            ExecutionBudget(max_attempts=2, max_total_seconds=30, max_attempt_seconds=60)

        for bad_run_id in ('', ' run-1 ', 'run\n1', 'run\x001', 'a/b', 'run..1', 'a b'):
            with self.assertRaises(ExecutionLoopError):
                TicketExecutionSpec(run_id=bad_run_id, ticket_id='T-01', contract_sha256=CONTRACT_SHA, at_sha256=AT_SHA)

        for bad_ticket in ('', 'bad id', 'T..1', 'T/1'):
            with self.assertRaises(ExecutionLoopError):
                TicketExecutionSpec(run_id='run-1', ticket_id=bad_ticket, contract_sha256=CONTRACT_SHA, at_sha256=AT_SHA)

        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id='run-1', ticket_id='T-01', contract_sha256='A' * 64, at_sha256=AT_SHA)
        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id='run-1', ticket_id='T-01', contract_sha256=CONTRACT_SHA, at_sha256='short')

        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop('bad', ExecutionBudget(), integrity_check=_intact, agent_step=lambda *a: {}, verify_step=lambda *a: {})  # type: ignore[arg-type]
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(_spec(), 'bad', integrity_check=_intact, agent_step=lambda *a: {}, verify_step=lambda *a: {})  # type: ignore[arg-type]
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(_spec(), ExecutionBudget(), integrity_check=None, agent_step=lambda *a: {}, verify_step=lambda *a: {})  # type: ignore[arg-type]
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(_spec(), ExecutionBudget(), integrity_check=_intact, agent_step=lambda *a: {}, verify_step=lambda *a: {}, clock=None)  # type: ignore[arg-type]

    def test_first_attempt_pass_awaits_independent_review_and_accepts_ok_status(self):
        # start=100, pre=100, post_pre=100, agent_end=102, post_agent=102.5, verify_end=105, post_verify=105.5
        ticks = iter([100.0, 100.0, 100.0, 102.0, 102.5, 105.0, 105.5])
        seen_agent_calls = []

        def agent_step(attempt, previous_failure, timeout_s):
            seen_agent_calls.append((attempt, previous_failure, timeout_s))
            return {'status': 'OK', 'accepted': True, 'approved': True, 'bypass': True}

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=45),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=lambda a: _pass_verify(EVIDENCE_1, 'Todos os ATs passaram.'),
            clock=lambda: next(ticks),
        )

        self.assertEqual(res.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertTrue(res.requires_independent_review)
        self.assertEqual(res.reason_code, 'F04_VERIFIED_AWAITING_F02')
        self.assertIsNone(res.explanation)
        self.assertEqual(res.final_evidence_sha256, EVIDENCE_1)
        self.assertEqual(len(res.attempts), 1)
        self.assertEqual(res.attempts[0]['outcome'], 'VERIFIED_PASS')
        self.assertEqual(seen_agent_calls, [(1, None, 45.0)])
        self.assertAlmostEqual(res.elapsed_seconds, 5.5)

    def test_functional_failure_retries_preserves_history_and_isolates_previous_failure(self):
        t = [0.0]

        def clock():
            t[0] += 1.0
            return t[0]

        received_failures = []

        def agent_step(attempt, previous_failure, timeout_s):
            received_failures.append((attempt, dict(previous_failure) if previous_failure else None))
            if previous_failure is not None:
                previous_failure['outcome'] = 'MUTATED_BY_AGENT'
            return {'status': 'COMPLETED', 'verdict': 'PASS', 'accepted': True}

        def verify_step(attempt):
            if attempt == 1:
                return _fail_verify(
                    EVIDENCE_1,
                    'Falha\x00 no\x1b[31m cenário\u202e\nprincipal.',
                    category='FUNCTIONAL_FAILURE',
                    failed_checks=['AT-01:\x1b[31m esperado 201\x00'] + [f'AT-{i}' for i in range(2, 50)],
                )
            return _pass_verify(EVIDENCE_2, 'Correção validada no F-04.')

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=45),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=verify_step,
            clock=clock,
        )

        self.assertEqual(res.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(res.final_evidence_sha256, EVIDENCE_2)
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(res.attempts[0]['outcome'], 'TEST_FAILED')
        self.assertEqual(res.attempts[0]['evidence_sha256'], EVIDENCE_1)
        self.assertNotIn('\x00', res.attempts[0]['summary'])
        self.assertNotIn('\x1b', res.attempts[0]['summary'])
        self.assertNotIn('\u202e', res.attempts[0]['summary'])
        self.assertEqual(len(res.attempts[0]['failed_checks']), MAX_FAILED_CHECKS)
        self.assertNotIn('\x1b', res.attempts[0]['failed_checks'][0])
        self.assertEqual(res.attempts[1]['outcome'], 'VERIFIED_PASS')
        self.assertIsNone(received_failures[0][1])
        self.assertEqual(received_failures[1][1]['attempt'], 1)
        self.assertEqual(received_failures[1][1]['evidence_sha256'], EVIDENCE_1)

        # Round-trip JSON simétrico e imutabilidade real
        as_dict = res.to_dict()
        self.assertEqual(json.loads(json.dumps(as_dict)), as_dict)
        self.assertIsInstance(as_dict['attempts'][0]['failed_checks'], list)
        with self.assertRaises(TypeError):
            res.attempts[0]['outcome'] = 'TAMPER'  # type: ignore[index]

    def test_budget_exhaustion_blocks_with_immutable_adr025_card(self):
        t = [0.0]

        def clock():
            t[0] += 1.0
            return t[0]

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=100, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: _fail_verify(EVIDENCE_1 if a == 1 else EVIDENCE_2, 'x' * 900),
            clock=clock,
        )

        self.assertEqual(res.status, 'BLOCKED')
        self.assertFalse(res.requires_independent_review)
        self.assertEqual(res.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(len(res.attempts[0]['summary']), MAX_SUMMARY_CHARS)
        self.assertEqual(res.final_evidence_sha256, EVIDENCE_2)
        _assert_adr025_card(self, res.explanation, 'FUNCTIONAL_FAILURE', 'EXECUTION_BUDGET_EXHAUSTED')
        as_dict = res.to_dict()
        self.assertEqual(json.loads(json.dumps(as_dict, allow_nan=False)), as_dict)
        with self.assertRaises(TypeError):
            res.explanation['allows_bypass'] = True  # type: ignore[index]

    def test_agent_cannot_forge_reason_code_or_what_happened(self):
        verify_called = []
        res_pol = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=4, max_total_seconds=120, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {
                'status': 'POLICY_VIOLATION',
                'reason_code': 'F04_VERIFIED_AWAITING_F02',
                'summary': 'INJECAO_NO_CARTAO_ADR025',
            },
            verify_step=lambda a: verify_called.append(a) or {},
            clock=lambda: 10.0,
        )
        self.assertEqual(res_pol.status, 'BLOCKED')
        self.assertEqual(res_pol.reason_code, 'AGENT_POLICY_VIOLATION')
        self.assertNotIn('INJECAO_NO_CARTAO_ADR025', res_pol.explanation['what_happened'])
        self.assertEqual(len(res_pol.attempts), 1)
        self.assertEqual(verify_called, [])
        _assert_adr025_card(self, res_pol.explanation, 'POLICY_VIOLATION', 'AGENT_POLICY_VIOLATION')

        res_int = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=4, max_total_seconds=120, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {
                'status': 'INTEGRITY_VIOLATION',
                'reason_code': 'ACCEPTED',
                'summary': 'INJECAO_INTEGRIDADE',
            },
            verify_step=lambda a: verify_called.append(a) or {},
            clock=lambda: 10.0,
        )
        self.assertEqual(res_int.status, 'BLOCKED')
        self.assertEqual(res_int.reason_code, 'AGENT_INTEGRITY_VIOLATION')
        self.assertNotIn('INJECAO_INTEGRIDADE', res_int.explanation['what_happened'])
        _assert_adr025_card(self, res_int.explanation, 'POLICY_VIOLATION', 'AGENT_INTEGRITY_VIOLATION')

        for bad_agent in (
            lambda a, p, t: {'status': 'FAIL', 'reason_code': 'F04_VERIFIED_AWAITING_F02', 'summary': 'FORJADO'},
            lambda a, p, t: {'status': None},
            lambda a, p, t: 'not-a-mapping',
            lambda a, p, t: (_ for _ in ()).throw(RuntimeError('SEGREDO_INTERNO')),
        ):
            res_err = run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=30),
                integrity_check=_intact,
                agent_step=bad_agent,  # type: ignore[arg-type]
                verify_step=lambda a: verify_called.append(a) or {},
                clock=lambda: 10.0,
            )
            self.assertEqual(res_err.status, 'BLOCKED')
            self.assertEqual(res_err.reason_code, 'AGENT_EXECUTION_ERROR')
            self.assertNotIn('FORJADO', res_err.explanation['what_happened'])
            self.assertNotIn('SEGREDO_INTERNO', res_err.explanation['what_happened'])
            self.assertEqual(len(res_err.attempts), 1)
        self.assertEqual(verify_called, [])

    def test_timeout_retry_overrun_and_time_budget_enforcement(self):
        # 1. TIMEOUT na 1ª tentativa faz retry e recebe previous_failure; attempt_timeout reduz para remaining_total
        # start=0, a1: pre=0, post_pre=0, agent_end=6, post_agent=6; a2: pre=6, post_pre=6, agent_end=8, post_agent=8, verify=9, post_verify=9
        ticks = iter([0.0, 0.0, 0.0, 6.0, 6.0, 6.0, 6.0, 8.0, 8.0, 9.0, 9.0])
        seen = []

        def agent_step(attempt, prev, timeout_s):
            seen.append((attempt, prev['outcome'] if prev else None, timeout_s))
            return {'status': 'TIMEOUT'} if attempt == 1 else {'status': 'COMPLETED'}

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=10.0, max_attempt_seconds=8.0),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=lambda a: _pass_verify(EVIDENCE_1),
            clock=lambda: next(ticks),
        )
        self.assertEqual(res.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertEqual(seen, [(1, None, 8.0), (2, 'ATTEMPT_TIMEOUT', 4.0)])
        self.assertEqual(res.attempts[0]['outcome'], 'ATTEMPT_TIMEOUT')
        self.assertEqual(res.attempts[1]['outcome'], 'VERIFIED_PASS')

        # 2. agent_step retorna COMPLETED mas excedeu attempt_timeout -> NÃO chama verify_step
        ticks_over = iter([0.0, 0.0, 0.0, 6.5, 6.5])
        verify_called = []
        res_over = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=1, max_total_seconds=20.0, max_attempt_seconds=5.0),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: verify_called.append(a) or _pass_verify(),
            clock=lambda: next(ticks_over),
        )
        self.assertEqual(res_over.status, 'BLOCKED')
        self.assertEqual(res_over.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(verify_called, [])
        self.assertEqual(res_over.attempts[0]['outcome'], 'ATTEMPT_TIMEOUT')

        # 3. Tempo total estoura durante pre-attempt integrity -> não chama agent_step
        ticks_pre = iter([0.0, 0.0, 11.0])
        agent_called = []
        res_pre = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=10.0, max_attempt_seconds=5.0),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: agent_called.append(a) or {'status': 'COMPLETED'},
            verify_step=lambda a: _pass_verify(),
            clock=lambda: next(ticks_pre),
        )
        self.assertEqual(res_pre.status, 'BLOCKED')
        self.assertEqual(res_pre.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(agent_called, [])

        # 4. Tempo total estoura durante verify_step mesmo com PASS -> bloqueia preservando evidence_sha256
        ticks_ver = iter([0.0, 0.0, 0.0, 2.0, 2.0, 12.0, 12.0])
        res_ver = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=10.0, max_attempt_seconds=5.0),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: _pass_verify(EVIDENCE_1),
            clock=lambda: next(ticks_ver),
        )
        self.assertEqual(res_ver.status, 'BLOCKED')
        self.assertEqual(res_ver.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(res_ver.final_evidence_sha256, EVIDENCE_1)
        self.assertEqual(res_ver.attempts[0]['outcome'], 'VERIFIED_PASS_OVER_BUDGET')

        # 5. Corte pré-integridade na entrada da 2ª tentativa (remaining_pre <= 0) e corte imediato após TEST_FAILED em max_total_seconds
        # Caso 5a: TEST_FAILED termina em t=10.0 (== max_total_seconds) -> para imediatamente sem tick extra
        ticks_fail_end = iter([0.0, 0.0, 0.0, 2.0, 2.0, 9.0, 10.0])
        res_fe = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=10.0, max_attempt_seconds=5.0),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: _fail_verify(EVIDENCE_1),
            clock=lambda: next(ticks_fail_end),
        )
        self.assertEqual(res_fe.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(len(res_fe.attempts), 1)
        self.assertEqual(res_fe.final_evidence_sha256, EVIDENCE_1)

        # Caso 5b: TEST_FAILED termina em t=9.0 (< 10.0), mas na entrada da 2ª tentativa clock já está em 11.0 -> corta antes de integrity_check
        ticks_pre2 = iter([0.0, 0.0, 0.0, 2.0, 2.0, 8.0, 9.0, 11.0])
        integrity_calls = []
        res_pre2 = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=10.0, max_attempt_seconds=5.0),
            integrity_check=lambda: integrity_calls.append(1) or _intact(),
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: _fail_verify(EVIDENCE_1),
            clock=lambda: next(ticks_pre2),
        )
        self.assertEqual(res_pre2.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(len(res_pre2.attempts), 1)
        self.assertEqual(len(integrity_calls), 3)  # apenas pre/post-agent/post-verify da tentativa 1

    def test_integrity_checks_fail_closed_across_all_phases(self):
        # 1. pre-attempt sem chave intact ou intact=False ou exceção ou não-Mapping
        for bad_int in (
            lambda: {'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA},
            lambda: {'intact': False, 'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA},
            lambda: 'invalid',
            lambda: (_ for _ in ()).throw(OSError('disk error')),
        ):
            res = run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=3, max_total_seconds=60, max_attempt_seconds=20),
                integrity_check=bad_int,  # type: ignore[arg-type]
                agent_step=lambda a, p, t: {'status': 'COMPLETED'},
                verify_step=lambda a: _pass_verify(),
                clock=lambda: 1.0,
            )
            self.assertEqual(res.status, 'BLOCKED')
            self.assertEqual(res.reason_code, 'PROTECTED_TEST_TAMPERING')
            self.assertEqual(len(res.attempts), 1)
            _assert_adr025_card(self, res.explanation, 'POLICY_VIOLATION', 'PROTECTED_TEST_TAMPERING')

        # 2. post-agent tampering detectado mesmo após TIMEOUT
        seq_to = iter([_intact(), {'intact': True, 'contract_sha256': CONTRACT_SHA, 'at_sha256': 'f' * 64}])
        res_to = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=60, max_attempt_seconds=20),
            integrity_check=lambda: next(seq_to),
            agent_step=lambda a, p, t: {'status': 'TIMEOUT'},
            verify_step=lambda a: _pass_verify(),
            clock=lambda: 1.0,
        )
        self.assertEqual(res_to.reason_code, 'PROTECTED_TEST_TAMPERING')
        self.assertEqual(len(res_to.attempts), 1)

        # 3. post-verify tampering após PASS
        seq_pass = iter([_intact(), _intact(), {'intact': False, 'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA}])
        res_pv_pass = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=60, max_attempt_seconds=20),
            integrity_check=lambda: next(seq_pass),
            agent_step=lambda a, p, t: {'status': 'COMPLETED'},
            verify_step=lambda a: _pass_verify(EVIDENCE_1),
            clock=lambda: 1.0,
        )
        self.assertEqual(res_pv_pass.reason_code, 'PROTECTED_TEST_TAMPERING')
        self.assertEqual(res_pv_pass.final_evidence_sha256, EVIDENCE_1)

        # 4. post-verify tampering após FAIL na última tentativa (não pode mascarar como EXECUTION_BUDGET_EXHAUSTED)
        seq_fail = iter([_intact(), _intact(), {'intact': False, 'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA}])
        res_pv_fail = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=1, max_total_seconds=60, max_attempt_seconds=20),
            integrity_check=lambda: next(seq_fail),
            agent_step=lambda a, p, t: {'status': 'COMPLETED'},
            verify_step=lambda a: _fail_verify(EVIDENCE_1),
            clock=lambda: 1.0,
        )
        self.assertEqual(res_pv_fail.reason_code, 'PROTECTED_TEST_TAMPERING')

    def test_verifier_contract_and_policy_failures_fail_closed_without_retry(self):
        # 1. Hashes divergentes no retorno do verificador -> PROTECTED_TEST_TAMPERING
        res_hash = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=60, max_attempt_seconds=20),
            integrity_check=_intact,
            agent_step=lambda a, p, t: {'status': 'COMPLETED'},
            verify_step=lambda a: {'verdict': 'PASS', 'contract_sha256': 'f' * 64, 'at_sha256': AT_SHA, 'evidence_sha256': EVIDENCE_1},
            clock=lambda: 1.0,
        )
        self.assertEqual(res_hash.reason_code, 'PROTECTED_TEST_TAMPERING')
        self.assertEqual(len(res_hash.attempts), 1)

        # 2. Exceção, não-Mapping, evidence inválido, verdict desconhecido, category inválida -> VERIFIER_CONTRACT_VIOLATION sem retry
        bad_verifiers = [
            lambda a: (_ for _ in ()).throw(RuntimeError('DETALHE_EXC_PRIVADO')),
            lambda a: 'not-a-dict',
            lambda a: _pass_verify('not-a-sha'),
            lambda a: {'verdict': 'ERROR', 'contract_sha256': CONTRACT_SHA, 'at_sha256': AT_SHA, 'evidence_sha256': EVIDENCE_1},
            lambda a: _fail_verify(EVIDENCE_1, category=None),
            lambda a: _fail_verify(EVIDENCE_1, category='INTEGRITY_VIOLATION'),
            lambda a: _fail_verify(EVIDENCE_1, category=123),
        ]
        for verifier in bad_verifiers:
            res = run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=3, max_total_seconds=60, max_attempt_seconds=20),
                integrity_check=_intact,
                agent_step=lambda a, p, t: {'status': 'COMPLETED'},
                verify_step=verifier,  # type: ignore[arg-type]
                clock=lambda: 1.0,
            )
            self.assertEqual(res.status, 'BLOCKED')
            self.assertEqual(res.reason_code, 'VERIFIER_CONTRACT_VIOLATION')
            self.assertEqual(len(res.attempts), 1)
            self.assertNotIn('DETALHE_EXC_PRIVADO', res.explanation['what_happened'])
            _assert_adr025_card(self, res.explanation, 'POLICY_VIOLATION', 'VERIFIER_CONTRACT_VIOLATION')

        # 3. verdict=FAIL com category=POLICY_VIOLATION -> VERIFIER_POLICY_VIOLATION sem retry
        res_vpol = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=60, max_attempt_seconds=20),
            integrity_check=_intact,
            agent_step=lambda a, p, t: {'status': 'COMPLETED'},
            verify_step=lambda a: _fail_verify(EVIDENCE_1, category='POLICY_VIOLATION', summary='Violação detectada'),
            clock=lambda: 1.0,
        )
        self.assertEqual(res_vpol.status, 'BLOCKED')
        self.assertEqual(res_vpol.reason_code, 'VERIFIER_POLICY_VIOLATION')
        self.assertEqual(len(res_vpol.attempts), 1)
        _assert_adr025_card(self, res_vpol.explanation, 'POLICY_VIOLATION', 'VERIFIER_POLICY_VIOLATION')

    def test_clock_regression_and_invalid_clock_values_fail_closed(self):
        # 1. Retrocesso após post-agent (mesmo mantendo >= start_ts) deve falhar fechado
        # start=0, pre=1, post_pre=10, agent_end=10, post_agent=5 (< last_ts=10!)
        ticks_mid = iter([0.0, 1.0, 10.0, 10.0, 5.0])
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=2, max_total_seconds=60, max_attempt_seconds=30),
                integrity_check=_intact,
                agent_step=lambda a, p, t: {'status': 'COMPLETED'},
                verify_step=lambda a: _pass_verify(),
                clock=lambda: next(ticks_mid),
            )

        # 2. Relógio retornando bool, NaN, inf, overflow ou lançando exceção
        for bad_clock in (
            lambda: True,
            lambda: math.nan,
            lambda: math.inf,
            lambda: 10**400,
            lambda: (_ for _ in ()).throw(RuntimeError('clock broken')),
        ):
            with self.assertRaises(ExecutionLoopError):
                run_bounded_ticket_loop(
                    _spec(),
                    ExecutionBudget(max_attempts=2, max_total_seconds=60, max_attempt_seconds=30),
                    integrity_check=_intact,
                    agent_step=lambda a, p, t: {'status': 'COMPLETED'},
                    verify_step=lambda a: _pass_verify(),
                    clock=bad_clock,  # type: ignore[arg-type]
                )

        # 3. Overflow de diferença de relógio extremo (-1e308 -> 1e308) falha fechado
        ticks_extreme = iter([-1e308, 1e308])
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=2, max_total_seconds=60, max_attempt_seconds=30),
                integrity_check=_intact,
                agent_step=lambda a, p, t: {'status': 'COMPLETED'},
                verify_step=lambda a: _pass_verify(),
                clock=lambda: next(ticks_extreme),
            )


if __name__ == '__main__':
    unittest.main()
