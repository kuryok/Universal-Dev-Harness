# Delta T2 — Orquestração persistida do DAG até `F-05`, promoção e smoke `B3.4` (`C6-02`)

- **Change:** `execution-loop-and-protected-delivery` (Change 6)
- **Estado:** Delta proposto, aguardando aprovação humana antes de iniciar código.
- **Base normativa:** [proposal.md](proposal.md), ADR-011, ADR-014, ADR-025, ADR-026, ADR-028, B3.4, B4.2, F-02, F-03, F-04, F-05.

## Objetivo

Conectar o motor determinístico de T1 (`udh/execution_loop.py`) ao plano de tickets persistido (Change 5) e à promoção/smoke no perfil `artifact-only` (Change 4), permitindo que o Core conduza um plano multi-ticket de ponta a ponta sem mascarar falhas e sem nunca auto-aprovar revisão independente (`F-02`).

## Arquivos permitidos

- **Código (100% Python 3 stdlib, somente `.py` sob `udh/`):**
  - `udh/plan_orchestrator.py` (novo módulo de orquestração do DAG)
  - `udh/migrations.py` (migração opt-in `v9 → v10` preservando `v1–v9`)
  - `udh/ticket_store.py` (persistência transacional de tentativas de execução `ADR-014` e vínculo com o plano)
  - `udh/service.py` (somente se necessário expor helper transacional sem alterar contratos existentes de `deliver_run`/`delivery_summary`)
- **Testes:**
  - `tests/test_plan_orchestrator.py`
- **Intocados:** `bootstrap/slice1/`, selos `v1–v6`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `udh/web.py`, `udh/web_ui.py`, `runtime/*`.

## Contrato e invariantes de T2

1. **Migração opt-in `v9 → v10`:**
   - Adiciona tabela imutável `ticket_execution_attempts` (vinculada a `plan_id`, `ticket_id`, `run_id`, `attempt_number`, `outcome`, `phase`, `summary`, `evidence_sha256`, `failed_checks_json`, `duration_seconds`, `created_at`) com unicidade `(run_id, attempt_number)` e chaves estrangeiras ativas.
   - Bancos `v1–v9` continuam funcionando sem migração implícita; downgrade é recusado.
2. **Seleção determinística e gate de dependências (`TICKET-01`/`TICKET-02`):**
   - O orquestrador consulta o plano persistido, escolhe o próximo ticket elegível em ordem topológica estável (menor ID ASCII entre os elegíveis) e verifica transacionalmente que **todas** as predecessoras têm aceite oficial (`F-04` + `F-02` independente) e contrato protegido B4.2 íntegro.
   - Para tickets com predecessoras, constrói e valida o pacote de handoff gerenciado (`build_managed_handoff_packet` / `verify_managed_handoff_packet`) e aplica seleção de agente conforme `ADR-026` (ex.: `Pi 1.2.0 → OpenCode 1.18.35`).
3. **Execução limitada (`ADR-014`) e pausa obrigatória para `F-02`:**
   - Executa `run_bounded_ticket_loop(...)` e persiste integralmente todas as tentativas em `ticket_execution_attempts` (sem sobrescrever nem mascarar falhas).
   - Se o loop retornar `BLOCKED`: registra o bloqueio estruturado `ADR-025` no run e interrompe a progressão do plano (retornando `PLAN_BLOCKED` com o cartão `ADR-025`).
   - Se o loop retornar `AWAITING_INDEPENDENT_REVIEW`: persiste as tentativas e **retorna `AWAITING_INDEPENDENT_REVIEW`** para o ticket — o orquestrador **nunca** chama `record_ticket_acceptance` por conta própria nem avança dependentes até que a revisão independente `F-02` seja registrada externamente.
4. **Verificação integrada `F-05`, promoção e smoke `B3.4` (`ADR-028`):**
   - Somente quando **todos** os tickets do plano estiverem oficialmente aceitos (`F-04` + `F-02`), o orquestrador:
     1. Promove o artefato candidato final (`promote_run_artifact`) obtendo o `artifact_digest` íntegro;
     2. Executa a **verificação integrada `F-05`** (Executor Confiável F-04 sobre os ATs integrados vinculados ao mesmo `artifact_digest`);
     3. Executa o **smoke test oficial `B3.4`** (`SmokeRunner`) no perfil `artifact-only` sobre o mesmo `artifact_digest` íntegro;
     4. Retorna `READY_FOR_DELIVERY` (ou conclui `deliver_run` quando explicitamente solicitado), vinculando todas as evidências ao mesmo digest.

## Critérios verificáveis (`C6-02`)

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-02a | Migração opt-in `v9 → v10` valida schema, preserva dados `v1–v9` e recusa downgrade. | `tests/test_plan_orchestrator.py` |
| C6-02b | Todas as tentativas de `run_bounded_ticket_loop` (inclusive falhas antes de um retry com `PASS` ou antes de `BLOCKED`) são persistidas de forma atômica e sobreviveram à reabertura do SQLite. | `tests/test_plan_orchestrator.py` |
| C6-02c | Após `F-04` (`PASS`), o orquestrador para em `AWAITING_INDEPENDENT_REVIEW` e recusa iniciar ticket sucessor até registro externo de aceite `F-02`; bloqueio `ADR-025` em qualquer ticket interrompe o plano. | `tests/test_plan_orchestrator.py` |
| C6-02d | Em cenário E2E offline com Podman rootless (`Pi 1.2.0 → OpenCode 1.18.35 + artifact-only`), após aceite oficial dos tickets dependentes, executa `F-05`, promove o artefato e passa no smoke `B3.4` no mesmo `artifact_digest`. | `tests/test_plan_orchestrator.py` |
