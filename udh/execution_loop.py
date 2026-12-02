"""Motor determinístico do loop limitado de execução, verificação e correção (ADR-014, Change 6 T1)."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import time
from typing import Callable, Mapping

from .explanations import make_explanation

HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
IDENTIFIER_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
REASON_CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{1,63}$')

MAX_ATTEMPTS_LIMIT = 5
MAX_TOTAL_SECONDS_LIMIT = 3600.0
MAX_ATTEMPT_SECONDS_LIMIT = 900.0
MAX_SUMMARY_CHARS = 512
MAX_FAILED_CHECKS = 32


class ExecutionLoopError(ValueError):
    """Erro determinístico de contrato ou configuração do loop de execução."""


def _require_strict_int(value: object, field: str, minimum: int, maximum: int) -> int:
    if type(value) is not int:
        raise ExecutionLoopError(f'{field} deve ser inteiro estrito.')
    if value < minimum or value > maximum:
        raise ExecutionLoopError(f'{field} deve estar entre {minimum} e {maximum}.')
    return value


def _require_strict_positive_number(value: object, field: str, maximum: float) -> float:
    if type(value) not in (int, float):
        raise ExecutionLoopError(f'{field} deve ser número finito positivo.')
    num = float(value)
    if not math.isfinite(num) or num <= 0.0 or num > maximum:
        raise ExecutionLoopError(f'{field} deve estar em (0, {maximum}].')
    return num


def _require_clean_id(value: object, field: str, *, max_len: int = 128) -> str:
    if type(value) is not str or not value or value != value.strip() or len(value) > max_len:
        raise ExecutionLoopError(f'{field} inválido.')
    return value


def _require_ticket_id(value: object, field: str) -> str:
    if type(value) is not str or not IDENTIFIER_RE.fullmatch(value):
        raise ExecutionLoopError(f'{field} inválido.')
    return value


def _require_hex64(value: object, field: str) -> str:
    if type(value) is not str or not HEX64_RE.fullmatch(value):
        raise ExecutionLoopError(f'{field} deve ser SHA-256 hexadecimal minúsculo de 64 caracteres.')
    return value


def _sanitize_text(value: object, default: str = '') -> str:
    if type(value) is not str:
        return default
    cleaned = ' '.join(value.split())
    if not cleaned:
        return default
    return cleaned[:MAX_SUMMARY_CHARS]


def _sanitize_reason_code(value: object, default: str) -> str:
    if type(value) is str and REASON_CODE_RE.fullmatch(value):
        return value
    return default


def _sanitize_failed_checks(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    out: list[str] = []
    for item in value[:MAX_FAILED_CHECKS]:
        text = _sanitize_text(item)
        if text:
            out.append(text)
    return tuple(out)


def _read_clock(clock: Callable[[], float], start: float | None = None) -> float:
    try:
        raw = clock()
    except Exception as exc:  # noqa: BLE001
        raise ExecutionLoopError('Relógio monotônico falhou.') from exc
    if type(raw) not in (int, float):
        raise ExecutionLoopError('Relógio monotônico retornou valor não numérico.')
    now = float(raw)
    if not math.isfinite(now):
        raise ExecutionLoopError('Relógio monotônico retornou valor não finito.')
    if start is not None and now < start:
        raise ExecutionLoopError('Relógio monotônico retrocedeu durante a execução.')
    return now


@dataclass(frozen=True)
class ExecutionBudget:
    """Orçamento explícito de tentativas e tempo do loop ADR-014."""

    max_attempts: int = 3
    max_total_seconds: float = 300.0
    max_attempt_seconds: float = 120.0

    def __post_init__(self) -> None:
        max_attempts = _require_strict_int(self.max_attempts, 'max_attempts', 1, MAX_ATTEMPTS_LIMIT)
        max_total = _require_strict_positive_number(
            self.max_total_seconds, 'max_total_seconds', MAX_TOTAL_SECONDS_LIMIT
        )
        max_attempt = _require_strict_positive_number(
            self.max_attempt_seconds, 'max_attempt_seconds', MAX_ATTEMPT_SECONDS_LIMIT
        )
        if max_attempt > max_total:
            raise ExecutionLoopError('max_attempt_seconds não pode exceder max_total_seconds.')
        object.__setattr__(self, 'max_attempts', max_attempts)
        object.__setattr__(self, 'max_total_seconds', max_total)
        object.__setattr__(self, 'max_attempt_seconds', max_attempt)


@dataclass(frozen=True)
class TicketExecutionSpec:
    """Identidade protegida e imutável de um ticket autorizado a executar."""

    run_id: str
    ticket_id: str
    contract_sha256: str
    at_sha256: str

    def __post_init__(self) -> None:
        run_id = _require_clean_id(self.run_id, 'run_id')
        ticket_id = _require_ticket_id(self.ticket_id, 'ticket_id')
        contract_sha = _require_hex64(self.contract_sha256, 'contract_sha256')
        at_sha = _require_hex64(self.at_sha256, 'at_sha256')
        object.__setattr__(self, 'run_id', run_id)
        object.__setattr__(self, 'ticket_id', ticket_id)
        object.__setattr__(self, 'contract_sha256', contract_sha)
        object.__setattr__(self, 'at_sha256', at_sha)


@dataclass(frozen=True)
class ExecutionLoopResult:
    """Resultado determinístico imutável de uma execução do loop ADR-014."""

    status: str
    run_id: str
    ticket_id: str
    contract_sha256: str
    at_sha256: str
    attempts: tuple[dict, ...]
    final_evidence_sha256: str | None
    requires_independent_review: bool
    reason_code: str
    explanation: dict | None
    elapsed_seconds: float

    def to_dict(self) -> dict:
        return {
            'status': self.status,
            'run_id': self.run_id,
            'ticket_id': self.ticket_id,
            'contract_sha256': self.contract_sha256,
            'at_sha256': self.at_sha256,
            'attempts': [dict(a) for a in self.attempts],
            'final_evidence_sha256': self.final_evidence_sha256,
            'requires_independent_review': self.requires_independent_review,
            'reason_code': self.reason_code,
            'explanation': dict(self.explanation) if self.explanation is not None else None,
            'elapsed_seconds': self.elapsed_seconds,
        }


def _check_protected_integrity(
    spec: TicketExecutionSpec,
    integrity_check: Callable[[], Mapping[str, object]],
    phase: str,
) -> tuple[bool, str]:
    try:
        raw = integrity_check()
    except Exception:  # noqa: BLE001
        return False, f'Falha ao verificar integridade protegida na fase {phase}.'
    if not isinstance(raw, Mapping):
        return False, f'Resposta de integridade inválida na fase {phase}.'
    if 'intact' in raw and raw['intact'] is not True:
        return False, f'Integridade marcada como violada na fase {phase}.'
    got_contract = raw.get('contract_sha256')
    got_at = raw.get('at_sha256')
    if got_contract != spec.contract_sha256 or got_at != spec.at_sha256:
        return (
            False,
            f'Divergência detectada no contrato ou teste de aceite protegido na fase {phase}.',
        )
    return True, ''


def _blocked_result(
    *,
    spec: TicketExecutionSpec,
    attempts: list[dict],
    category: str,
    reason_code: str,
    what_happened: str,
    why_it_matters: str,
    what_was_verified: str,
    safe_next_action: str,
    severity: str,
    elapsed_seconds: float,
    final_evidence_sha256: str | None = None,
) -> ExecutionLoopResult:
    card = make_explanation(
        category=category,
        reason_code=reason_code,
        what_happened=what_happened,
        why_it_matters=why_it_matters,
        what_was_verified=what_was_verified,
        safe_next_action=safe_next_action,
        severity=severity,
    )
    return ExecutionLoopResult(
        status='BLOCKED',
        run_id=spec.run_id,
        ticket_id=spec.ticket_id,
        contract_sha256=spec.contract_sha256,
        at_sha256=spec.at_sha256,
        attempts=tuple(attempts),
        final_evidence_sha256=final_evidence_sha256,
        requires_independent_review=False,
        reason_code=reason_code,
        explanation=card,
        elapsed_seconds=elapsed_seconds,
    )


def run_bounded_ticket_loop(
    spec: TicketExecutionSpec,
    budget: ExecutionBudget,
    *,
    integrity_check: Callable[[], Mapping[str, object]],
    agent_step: Callable[[int, Mapping[str, object] | None, float], Mapping[str, object]],
    verify_step: Callable[[int], Mapping[str, object]],
    clock: Callable[[], float] = time.monotonic,
) -> ExecutionLoopResult:
    """Executa o loop determinístico limitado ADR-014 para um único ticket autorizado.

    - Rejeita falhas de integridade ou política imediatamente (sem retry).
    - Permite retry apenas para falhas funcionais dentro do orçamento.
    - Em PASS íntegro do verificador F-04, retorna AWAITING_INDEPENDENT_REVIEW (nunca auto-aprova F-02).
    """
    if not isinstance(spec, TicketExecutionSpec):
        raise ExecutionLoopError('spec deve ser TicketExecutionSpec.')
    if not isinstance(budget, ExecutionBudget):
        raise ExecutionLoopError('budget deve ser ExecutionBudget.')
    if not callable(integrity_check) or not callable(agent_step) or not callable(verify_step):
        raise ExecutionLoopError('integrity_check, agent_step e verify_step devem ser chamáveis.')
    if not callable(clock):
        raise ExecutionLoopError('clock deve ser chamável.')

    start_ts = _read_clock(clock)
    attempts: list[dict] = []
    previous_failure: dict | None = None

    for attempt_num in range(1, budget.max_attempts + 1):
        now = _read_clock(clock, start_ts)
        elapsed = now - start_ts
        remaining_total = budget.max_total_seconds - elapsed
        if remaining_total <= 0.0:
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='FUNCTIONAL_FAILURE',
                reason_code='EXECUTION_BUDGET_EXHAUSTED',
                what_happened=(
                    f'O tempo total autorizado ({budget.max_total_seconds:.1f}s) foi esgotado '
                    f'antes da tentativa {attempt_num} do ticket {spec.ticket_id}.'
                ),
                why_it_matters=(
                    'Limites determinísticos impedem loops infinitos e consumo descontrolado de recursos.'
                ),
                what_was_verified=(
                    f'{len(attempts)} tentativa(s) registrada(s) sem aprovação integral no Executor F-04.'
                ),
                safe_next_action=(
                    'Revise as falhas registradas nas tentativas anteriores ou divida o ticket antes de tentar novamente.'
                ),
                severity='error',
                elapsed_seconds=elapsed,
                final_evidence_sha256=(attempts[-1].get('evidence_sha256') if attempts else None),
            )

        ok_pre, msg_pre = _check_protected_integrity(spec, integrity_check, f'pre-attempt-{attempt_num}')
        if not ok_pre:
            elapsed = _read_clock(clock, start_ts) - start_ts
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'PROTECTED_TEST_TAMPERING',
                'phase': 'pre_agent_integrity',
                'summary': msg_pre,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': 0.0,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='PROTECTED_TEST_TAMPERING',
                what_happened=msg_pre,
                why_it_matters=(
                    'Testes de aceite e contratos protegidos são a fonte de verdade da verificação e não podem mudar durante a execução.'
                ),
                what_was_verified='A conferência de SHA-256 do contrato/AT protegido falhou antes da execução do agente.',
                safe_next_action='Restaure o contrato e os testes protegidos a partir da fonte confiável e revalide o ambiente.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        attempt_start = _read_clock(clock, start_ts)
        attempt_timeout = min(budget.max_attempt_seconds, remaining_total)

        try:
            agent_raw = agent_step(
                attempt_num,
                dict(previous_failure) if previous_failure is not None else None,
                attempt_timeout,
            )
        except Exception as exc:  # noqa: BLE001
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            summary = _sanitize_text(str(exc), 'Erro interno ao acionar agente.')
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'AGENT_EXECUTION_ERROR',
                'phase': 'agent_step',
                'summary': summary,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='FUNCTIONAL_FAILURE',
                reason_code='AGENT_EXECUTION_ERROR',
                what_happened=f'Falha inesperada na execução do agente na tentativa {attempt_num}.',
                why_it_matters='O Core não continua nem mascara falhas operacionais do executor do agente.',
                what_was_verified='A execução do agente foi interrompida antes da coleta oficial de evidências F-04.',
                safe_next_action='Inspecione o erro operacional do runtime/agente e reinicie após corrigir a causa.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        if not isinstance(agent_raw, Mapping):
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'AGENT_EXECUTION_ERROR',
                'phase': 'agent_step',
                'summary': 'Resposta estruturada inválida retornada pelo adaptador do agente.',
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='FUNCTIONAL_FAILURE',
                reason_code='AGENT_EXECUTION_ERROR',
                what_happened=f'O adaptador do agente retornou formato inválido na tentativa {attempt_num}.',
                why_it_matters='A saída do agente é não confiável e precisa obedecer ao envelope esperado pelo Core.',
                what_was_verified='Nenhuma evidência F-04 foi aceita nesta tentativa.',
                safe_next_action='Verifique a conformidade do adaptador com python3 -m udh doctor --conformance.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        agent_status = agent_raw.get('status')
        if agent_status in ('POLICY_VIOLATION', 'INTEGRITY_VIOLATION'):
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            rc = _sanitize_reason_code(agent_raw.get('reason_code'), str(agent_status))
            summary = _sanitize_text(agent_raw.get('summary'), f'Bloqueio imediato por {rc}.')
            attempts.append({
                'attempt': attempt_num,
                'outcome': rc,
                'phase': 'agent_step',
                'summary': summary,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code=rc,
                what_happened=summary,
                why_it_matters='Violações de política ou integridade interrompem o loop imediatamente sem novas tentativas.',
                what_was_verified='A tentativa foi barrada pela política de segurança antes da verificação F-04.',
                safe_next_action='Revise o escopo do ticket e remova a ação bloqueada pela política.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        if agent_status == 'TIMEOUT':
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            summary = _sanitize_text(
                agent_raw.get('summary'),
                f'Tentativa {attempt_num} atingiu o limite de tempo ({attempt_timeout:.1f}s).',
            )
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'ATTEMPT_TIMEOUT',
                'phase': 'agent_step',
                'summary': summary,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            previous_failure = {
                'attempt': attempt_num,
                'outcome': 'ATTEMPT_TIMEOUT',
                'summary': summary,
                'failed_checks': (),
            }
            if attempt_num < budget.max_attempts and (budget.max_total_seconds - elapsed) > 0.0:
                continue
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='FUNCTIONAL_FAILURE',
                reason_code='EXECUTION_BUDGET_EXHAUSTED',
                what_happened=f'O ticket {spec.ticket_id} esgotou o orçamento após timeout na tentativa {attempt_num}.',
                why_it_matters='Limites de tentativa e tempo impedem execução sem fim e preservam previsibilidade.',
                what_was_verified=f'{len(attempts)} tentativa(s) registrada(s) sem aprovação F-04.',
                safe_next_action='Simplifique o ticket ou revise o motivo da lentidão antes de iniciar nova rodada.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        if agent_status not in ('COMPLETED', 'OK'):
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            rc = _sanitize_reason_code(agent_raw.get('reason_code'), 'AGENT_EXECUTION_ERROR')
            summary = _sanitize_text(agent_raw.get('summary'), 'Agente encerrado sem concluir a tentativa.')
            attempts.append({
                'attempt': attempt_num,
                'outcome': rc,
                'phase': 'agent_step',
                'summary': summary,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='FUNCTIONAL_FAILURE',
                reason_code=rc,
                what_happened=summary,
                why_it_matters='Erros operacionais do agente interrompem a rodada sem mascarar o estado do workspace.',
                what_was_verified='A etapa do agente falhou antes da verificação oficial F-04.',
                safe_next_action='Verifique os logs do runtime/adaptador e corrija o erro antes de tentar novamente.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        ok_post, msg_post = _check_protected_integrity(spec, integrity_check, f'post-agent-{attempt_num}')
        if not ok_post:
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'PROTECTED_TEST_TAMPERING',
                'phase': 'post_agent_integrity',
                'summary': msg_post,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='PROTECTED_TEST_TAMPERING',
                what_happened=msg_post,
                why_it_matters=(
                    'Qualquer alteração no contrato ou nos testes protegidos invalida imediatamente a tentativa.'
                ),
                what_was_verified='A conferência de integridade pós-agente detectou divergência de SHA-256.',
                safe_next_action='Restaure os artefatos protegidos íntegros e investigue a tentativa de alteração.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        try:
            verify_raw = verify_step(attempt_num)
        except Exception as exc:  # noqa: BLE001
            attempt_end = _read_clock(clock, attempt_start)
            elapsed = attempt_end - start_ts
            summary = _sanitize_text(str(exc), 'Falha ao executar verificador confiável F-04.')
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'VERIFIER_CONTRACT_VIOLATION',
                'phase': 'verify_step',
                'summary': summary,
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': attempt_end - attempt_start,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='VERIFIER_CONTRACT_VIOLATION',
                what_happened=f'O verificador confiável falhou na tentativa {attempt_num}: {summary}',
                why_it_matters='Sem evidência íntegra coletada fora do agente, o Core recusa concluir ou prosseguir.',
                what_was_verified='Nenhuma evidência oficial válida foi registrada nesta tentativa.',
                safe_next_action='Verifique a integridade do Executor Confiável F-04 e do TrustStore.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        attempt_end = _read_clock(clock, attempt_start)
        elapsed = attempt_end - start_ts
        duration = attempt_end - attempt_start

        if not isinstance(verify_raw, Mapping):
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'VERIFIER_CONTRACT_VIOLATION',
                'phase': 'verify_step',
                'summary': 'Verificador retornou estrutura inválida.',
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': duration,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='VERIFIER_CONTRACT_VIOLATION',
                what_happened='O verificador confiável retornou um formato fora do contrato.',
                why_it_matters='O Core só aceita vereditos estruturados e íntegros do Executor Confiável.',
                what_was_verified='Resultado descartado por violação de contrato do verificador.',
                safe_next_action='Corrija a integração com o Executor Confiável F-04.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        got_contract = verify_raw.get('contract_sha256')
        got_at = verify_raw.get('at_sha256')
        if got_contract != spec.contract_sha256 or got_at != spec.at_sha256:
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'PROTECTED_TEST_TAMPERING',
                'phase': 'verify_step',
                'summary': 'Hashes retornados pelo verificador divergem do contrato/AT protegido.',
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': duration,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='PROTECTED_TEST_TAMPERING',
                what_happened='A evidência retornada pelo verificador não corresponde ao contrato ou AT protegido.',
                why_it_matters='Aceitar evidência de outro contrato ou AT quebraria o gate B4.2.',
                what_was_verified='Divergência de SHA-256 detectada no retorno do verificador.',
                safe_next_action='Revalide o selo do contrato protegido e do conjunto de testes de aceite.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        evidence_sha = verify_raw.get('evidence_sha256')
        if type(evidence_sha) is not str or not HEX64_RE.fullmatch(evidence_sha):
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'VERIFIER_CONTRACT_VIOLATION',
                'phase': 'verify_step',
                'summary': 'Evidência sem SHA-256 válido.',
                'evidence_sha256': None,
                'failed_checks': (),
                'duration_seconds': duration,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='VERIFIER_CONTRACT_VIOLATION',
                what_happened='A verificação terminou sem hash SHA-256 válido de evidência oficial.',
                why_it_matters='Conclusão e bloqueios precisam estar vinculados a evidência verificável (ADR-016).',
                what_was_verified='O verificador não forneceu evidence_sha256 válido.',
                safe_next_action='Verifique a gravação de evidências no TrustStore antes de reexecutar.',
                severity='error',
                elapsed_seconds=elapsed,
            )

        verdict = verify_raw.get('verdict')
        if verdict == 'PASS':
            ok_final, msg_final = _check_protected_integrity(spec, integrity_check, f'post-verify-{attempt_num}')
            if not ok_final:
                attempts.append({
                    'attempt': attempt_num,
                    'outcome': 'PROTECTED_TEST_TAMPERING',
                    'phase': 'post_verify_integrity',
                    'summary': msg_final,
                    'evidence_sha256': evidence_sha,
                    'failed_checks': (),
                    'duration_seconds': duration,
                })
                return _blocked_result(
                    spec=spec,
                    attempts=attempts,
                    category='POLICY_VIOLATION',
                    reason_code='PROTECTED_TEST_TAMPERING',
                    what_happened=msg_final,
                    why_it_matters='Um PASS seguido de divergência de integridade nos testes protegidos não pode ser aceito.',
                    what_was_verified='Falha na conferência final de integridade após o verificador F-04.',
                    safe_next_action='Restaure o contrato/AT protegido e reexecute a verificação do zero.',
                    severity='error',
                    elapsed_seconds=elapsed,
                    final_evidence_sha256=evidence_sha,
                )

            attempts.append({
                'attempt': attempt_num,
                'outcome': 'VERIFIED_PASS',
                'phase': 'verify_step',
                'summary': _sanitize_text(verify_raw.get('summary'), 'Verificação F-04 aprovada.'),
                'evidence_sha256': evidence_sha,
                'failed_checks': (),
                'duration_seconds': duration,
            })
            return ExecutionLoopResult(
                status='AWAITING_INDEPENDENT_REVIEW',
                run_id=spec.run_id,
                ticket_id=spec.ticket_id,
                contract_sha256=spec.contract_sha256,
                at_sha256=spec.at_sha256,
                attempts=tuple(attempts),
                final_evidence_sha256=evidence_sha,
                requires_independent_review=True,
                reason_code='F04_VERIFIED_AWAITING_F02',
                explanation=None,
                elapsed_seconds=elapsed,
            )

        if verdict != 'FAIL':
            attempts.append({
                'attempt': attempt_num,
                'outcome': 'VERIFIER_CONTRACT_VIOLATION',
                'phase': 'verify_step',
                'summary': 'Veredito desconhecido retornado pelo verificador.',
                'evidence_sha256': evidence_sha,
                'failed_checks': (),
                'duration_seconds': duration,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code='VERIFIER_CONTRACT_VIOLATION',
                what_happened='O verificador retornou um veredito fora de PASS/FAIL.',
                why_it_matters='Vereditos ambíguos falham fechado para evitar aprovação indevida.',
                what_was_verified='Veredito descartado pelo Core.',
                safe_next_action='Corrija o contrato de retorno do Executor Confiável F-04.',
                severity='error',
                elapsed_seconds=elapsed,
                final_evidence_sha256=evidence_sha,
            )

        verify_category = verify_raw.get('category', 'FUNCTIONAL_FAILURE')
        summary = _sanitize_text(
            verify_raw.get('summary'),
            f'Falha na verificação F-04 na tentativa {attempt_num}.',
        )
        failed_checks = _sanitize_failed_checks(verify_raw.get('failed_checks'))

        if verify_category == 'POLICY_VIOLATION':
            rc = _sanitize_reason_code(verify_raw.get('reason_code'), 'POLICY_VIOLATION')
            attempts.append({
                'attempt': attempt_num,
                'outcome': rc,
                'phase': 'verify_step',
                'summary': summary,
                'evidence_sha256': evidence_sha,
                'failed_checks': failed_checks,
                'duration_seconds': duration,
            })
            return _blocked_result(
                spec=spec,
                attempts=attempts,
                category='POLICY_VIOLATION',
                reason_code=rc,
                what_happened=summary,
                why_it_matters='Violações de política detectadas na verificação encerram o loop imediatamente.',
                what_was_verified=f'Evidência oficial {evidence_sha[:12]} registrada com bloqueio de política.',
                safe_next_action='Corrija a violação de política indicada antes de autorizar nova execução.',
                severity='error',
                elapsed_seconds=elapsed,
                final_evidence_sha256=evidence_sha,
            )

        attempts.append({
            'attempt': attempt_num,
            'outcome': 'TEST_FAILED',
            'phase': 'verify_step',
            'summary': summary,
            'evidence_sha256': evidence_sha,
            'failed_checks': failed_checks,
            'duration_seconds': duration,
        })
        previous_failure = {
            'attempt': attempt_num,
            'outcome': 'TEST_FAILED',
            'summary': summary,
            'failed_checks': failed_checks,
            'evidence_sha256': evidence_sha,
        }

    final_elapsed = _read_clock(clock, start_ts) - start_ts
    return _blocked_result(
        spec=spec,
        attempts=attempts,
        category='FUNCTIONAL_FAILURE',
        reason_code='EXECUTION_BUDGET_EXHAUSTED',
        what_happened=(
            f'O ticket {spec.ticket_id} falhou nas {budget.max_attempts} tentativa(s) autorizadas.'
        ),
        why_it_matters=(
            'O loop limitado (ADR-014) impede mascarar falhas persistentes ou insistir indefinidamente.'
        ),
        what_was_verified=(
            f'{len(attempts)} tentativa(s) verificada(s) no Executor F-04 com evidências preservadas.'
        ),
        safe_next_action=(
            'Revise as falhas dos testes de aceite registradas e ajuste a especificação ou a abordagem antes de retomar.'
        ),
        severity='error',
        elapsed_seconds=final_elapsed,
        final_evidence_sha256=(attempts[-1].get('evidence_sha256') if attempts else None),
    )
