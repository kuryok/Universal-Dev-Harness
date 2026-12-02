"""Testes complementares de T1 do Change 6 (loop determinístico limitado ADR-014, C6-01)."""
import math
import unittest

from udh.execution_loop import (
    ExecutionBudget,
    ExecutionLoopError,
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


def _assert_adr025_card(test_case: unittest.TestCase, card: dict, expected_category: str, expected_code: str) -> None:
    test_case.assertIsInstance(card, dict)
    test_case.assertEqual(card['category'], expected_category)
    test_case.assertEqual(card['reason_code'], expected_code)
    test_case.assertIs(card['allows_bypass'], False)
    for field in ('what_happened', 'why_it_matters', 'what_was_verified', 'safe_next_action'):
        test_case.assertIsInstance(card[field], str)
        test_case.assertTrue(card[field].strip(), f'Campo obrigatório vazio: {field}')


class ExecutionLoopTests(unittest.TestCase):
    def test_budget_and_spec_validation_fail_closed(self):
        # max_attempts rejeita bool, zero e acima do limite (5)
        for bad_attempts in (True, False, 0, -1, 6, '2', 2.0):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=bad_attempts)  # type: ignore[arg-type]

        # tempos rejeitam bool, <= 0, NaN, inf e acima dos limites
        for bad_total in (True, 0, -5, math.nan, math.inf, 3601):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=2, max_total_seconds=bad_total, max_attempt_seconds=10)  # type: ignore[arg-type]

        for bad_attempt in (False, 0, -1, math.nan, math.inf, 901):
            with self.assertRaises(ExecutionLoopError):
                ExecutionBudget(max_attempts=2, max_total_seconds=1000, max_attempt_seconds=bad_attempt)  # type: ignore[arg-type]

        # max_attempt_seconds > max_total_seconds rejeitado
        with self.assertRaises(ExecutionLoopError):
            ExecutionBudget(max_attempts=2, max_total_seconds=30, max_attempt_seconds=60)

        # TicketExecutionSpec rejeita hashes inválidos e IDs sujos
        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id=' run-1 ', ticket_id='T-01', contract_sha256=CONTRACT_SHA, at_sha256=AT_SHA)
        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id='run-1', ticket_id='bad id', contract_sha256=CONTRACT_SHA, at_sha256=AT_SHA)
        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id='run-1', ticket_id='T-01', contract_sha256='A' * 64, at_sha256=AT_SHA)
        with self.assertRaises(ExecutionLoopError):
            TicketExecutionSpec(run_id='run-1', ticket_id='T-01', contract_sha256=CONTRACT_SHA, at_sha256='short')

    def test_first_attempt_pass_awaits_independent_review_and_never_auto_accepts(self):
        ticks = iter([100.0, 100.0, 100.0, 105.5])
        seen_agent_calls = []

        def agent_step(attempt, previous_failure, timeout_s):
            seen_agent_calls.append((attempt, previous_failure, timeout_s))
            return {'status': 'COMPLETED', 'accepted': True, 'approved': True, 'bypass': True}

        def verify_step(attempt):
            self.assertEqual(attempt, 1)
            return {
                'verdict': 'PASS',
                'contract_sha256': CONTRACT_SHA,
                'at_sha256': AT_SHA,
                'evidence_sha256': EVIDENCE_1,
                'summary': 'Todos os ATs passaram.',
            }

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=45),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=verify_step,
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

    def test_functional_failure_retries_and_preserves_full_attempt_history(self):
        t = [0.0]

        def clock():
            t[0] += 1.0
            return t[0]

        received_failures = []

        def agent_step(attempt, previous_failure, timeout_s):
            received_failures.append((attempt, previous_failure))
            # Mesmo tentando forjar PASS, o agente nunca substitui o verificador
            return {'status': 'COMPLETED', 'verdict': 'PASS', 'accepted': True}

        def verify_step(attempt):
            if attempt == 1:
                return {
                    'verdict': 'FAIL',
                    'category': 'FUNCTIONAL_FAILURE',
                    'contract_sha256': CONTRACT_SHA,
                    'at_sha256': AT_SHA,
                    'evidence_sha256': EVIDENCE_1,
                    'summary': 'Falha no cenário de criação de item.',
                    'failed_checks': ['AT-01: status esperado 201, obtido 500'],
                }
            return {
                'verdict': 'PASS',
                'contract_sha256': CONTRACT_SHA,
                'at_sha256': AT_SHA,
                'evidence_sha256': EVIDENCE_2,
                'summary': 'Correção validada no F-04.',
            }

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=45),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=verify_step,
            clock=clock,
        )

        self.assertEqual(res.status, 'AWAITING_INDEPENDENT_REVIEW')
        self.assertTrue(res.requires_independent_review)
        self.assertEqual(res.final_evidence_sha256, EVIDENCE_2)
        self.assertEqual(len(res.attempts), 2)
        # Falha da tentativa 1 permanece íntegra no histórico (não mascarada)
        self.assertEqual(res.attempts[0]['outcome'], 'TEST_FAILED')
        self.assertEqual(res.attempts[0]['evidence_sha256'], EVIDENCE_1)
        self.assertEqual(res.attempts[1]['outcome'], 'VERIFIED_PASS')
        self.assertEqual(res.attempts[1]['evidence_sha256'], EVIDENCE_2)
        # Tentativa 2 recebeu o resumo sanitizado da falha 1
        self.assertIsNone(received_failures[0][1])
        self.assertEqual(received_failures[1][1]['attempt'], 1)
        self.assertEqual(received_failures[1][1]['evidence_sha256'], EVIDENCE_1)
        self.assertEqual(received_failures[1][1]['failed_checks'], ('AT-01: status esperado 201, obtido 500',))

    def test_budget_exhaustion_blocks_with_adr025_card_and_no_bypass(self):
        t = [0.0]

        def clock():
            t[0] += 2.0
            return t[0]

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=2, max_total_seconds=100, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: {
                'verdict': 'FAIL',
                'category': 'FUNCTIONAL_FAILURE',
                'contract_sha256': CONTRACT_SHA,
                'at_sha256': AT_SHA,
                'evidence_sha256': EVIDENCE_1 if a == 1 else EVIDENCE_2,
                'summary': f'Falha persistente {a}',
            },
            clock=clock,
        )

        self.assertEqual(res.status, 'BLOCKED')
        self.assertFalse(res.requires_independent_review)
        self.assertEqual(res.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(res.final_evidence_sha256, EVIDENCE_2)
        _assert_adr025_card(self, res.explanation, 'FUNCTIONAL_FAILURE', 'EXECUTION_BUDGET_EXHAUSTED')

    def test_total_time_budget_stops_before_next_attempt(self):
        # start=0, pre-1=0, start-1=0, end-1=12 -> remaining_total=-2 antes da tentativa 2
        ticks = iter([0.0, 0.0, 0.0, 12.0, 12.0])
        agent_calls = []

        def agent_step(attempt, prev, timeout_s):
            agent_calls.append((attempt, timeout_s))
            return {'status': 'COMPLETED'}

        res = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=10.0, max_attempt_seconds=10.0),
            integrity_check=_intact,
            agent_step=agent_step,
            verify_step=lambda a: {
                'verdict': 'FAIL',
                'contract_sha256': CONTRACT_SHA,
                'at_sha256': AT_SHA,
                'evidence_sha256': EVIDENCE_1,
            },
            clock=lambda: next(ticks),
        )

        self.assertEqual(res.status, 'BLOCKED')
        self.assertEqual(res.reason_code, 'EXECUTION_BUDGET_EXHAUSTED')
        self.assertEqual(len(agent_calls), 1)
        self.assertEqual(len(res.attempts), 1)
        _assert_adr025_card(self, res.explanation, 'FUNCTIONAL_FAILURE', 'EXECUTION_BUDGET_EXHAUSTED')

    def test_policy_violation_and_tampering_block_immediately_without_retry(self):
        # 1. Violação de política no agente: sem retry, verify_step nunca é chamado
        verify_called = []
        res_pol = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=4, max_total_seconds=120, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {
                'status': 'POLICY_VIOLATION',
                'reason_code': 'NETWORK_EGRESS_DENIED',
                'summary': 'Tentativa bloqueada de acesso externo.',
            },
            verify_step=lambda a: verify_called.append(a) or {},
            clock=lambda: 10.0,
        )
        self.assertEqual(res_pol.status, 'BLOCKED')
        self.assertEqual(res_pol.reason_code, 'NETWORK_EGRESS_DENIED')
        self.assertEqual(len(res_pol.attempts), 1)
        self.assertEqual(verify_called, [])
        _assert_adr025_card(self, res_pol.explanation, 'POLICY_VIOLATION', 'NETWORK_EGRESS_DENIED')

        # 2. Adulteração do AT protegido detectada pós-agente: sem retry, verify_step nunca é chamado
        checks = iter([
            _intact(),
            {'intact': True, 'contract_sha256': CONTRACT_SHA, 'at_sha256': 'f' * 64},
        ])
        res_tamper = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=4, max_total_seconds=120, max_attempt_seconds=30),
            integrity_check=lambda: next(checks),
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: verify_called.append(a) or {},
            clock=lambda: 10.0,
        )
        self.assertEqual(res_tamper.status, 'BLOCKED')
        self.assertEqual(res_tamper.reason_code, 'PROTECTED_TEST_TAMPERING')
        self.assertEqual(len(res_tamper.attempts), 1)
        self.assertEqual(verify_called, [])
        _assert_adr025_card(self, res_tamper.explanation, 'POLICY_VIOLATION', 'PROTECTED_TEST_TAMPERING')

        # 3. Verificador sem evidence_sha256 válido falha fechado sem retry
        res_bad_ver = run_bounded_ticket_loop(
            _spec(),
            ExecutionBudget(max_attempts=3, max_total_seconds=120, max_attempt_seconds=30),
            integrity_check=_intact,
            agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
            verify_step=lambda a: {
                'verdict': 'PASS',
                'contract_sha256': CONTRACT_SHA,
                'at_sha256': AT_SHA,
                'evidence_sha256': 'not-a-sha',
            },
            clock=lambda: 10.0,
        )
        self.assertEqual(res_bad_ver.status, 'BLOCKED')
        self.assertEqual(res_bad_ver.reason_code, 'VERIFIER_CONTRACT_VIOLATION')
        self.assertEqual(len(res_bad_ver.attempts), 1)
        _assert_adr025_card(self, res_bad_ver.explanation, 'POLICY_VIOLATION', 'VERIFIER_CONTRACT_VIOLATION')

    def test_clock_regression_fails_closed(self):
        ticks = iter([50.0, 49.0])
        with self.assertRaises(ExecutionLoopError):
            run_bounded_ticket_loop(
                _spec(),
                ExecutionBudget(max_attempts=2, max_total_seconds=60, max_attempt_seconds=30),
                integrity_check=_intact,
                agent_step=lambda a, prev, tout: {'status': 'COMPLETED'},
                verify_step=lambda a: {},
                clock=lambda: next(ticks),
            )


if __name__ == '__main__':
    unittest.main()
