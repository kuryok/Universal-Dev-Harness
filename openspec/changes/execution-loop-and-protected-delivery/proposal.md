# Change 6 — Loop de execução limitada e entrega protegida/exportável (`ADR-014`, `B3.8`, `B3.9`)

- **Estado:** Proposta e T1–T4 concluídos, aprovados em revisão independente R2/F-02 (`PASS`) e fechados após verificação completa em 04/12/2026 ([resumo](verification-summary.json)).
- **Branch:** `feat/change6-execution-loop-and-protected-delivery`, a partir de `main` em `5413c37` (`v0.5-change5-discover-plan-tickets`).
- **Base normativa:** [baseline rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, ADR-005, ADR-013, ADR-014, ADR-025, ADR-026, ADR-028, B3.4, B3.8, B3.9, F-02, F-03, F-04, F-05) e [governança do projeto](../../project.md).

## Motivação — por que este change vem antes do frontend

Com os Changes 1–5 integrados em `main`, o UDH possui os blocos individuais (Core SQLite v1–v9, Runtime rootless, Pi + OpenCode, Gateway UDS, TrustStore + Executor F-04, preview isolado `B3.6`, smoke `B3.4`, descoberta `DISC-01` ao vivo e planos/handoff `TICKET-01/02`), mas **ainda não possui um MVP funcional de backend ponta a ponta**.

Ampliar a interface gráfica (`UX-04`) antes de fechar o ciclo real de execução e entrega no backend criaria uma casca visual sem motor completo por trás. Este change fecha o **MVP funcional do backend** para o perfil de stack inicial (Python 3 stdlib, offline/local-first): o Core passa a conduzir um plano aprovado através do loop limitado de implementação, verificação e correção (`ADR-014`), promover o artefato verificado e disponibilizá-lo tanto em **execução protegida persistente (`B3.8`)** quanto em **exportação verificada e rotulada (`B3.9`)**.

## Objetivo e recorte (T1–T4)

Ao final do change, a partir de um plano de tickets aprovado (saída do Change 5), o backend do Core deve conduzir o ciclo de forma determinística e auditável em quatro incrementos (com deltas explícitos de contrato e arquivos permitidos aprovados antes de T2, T3 e T4):

1. **T1 — Loop determinístico limitado por ticket (`ADR-014`):** motor determinístico em [`udh/execution_loop.py`](../../../udh/execution_loop.py) que controla tentativas de implementação + verificação confiável F-04 sob orçamento explícito (`max_attempts`, `max_total_seconds`, `max_attempt_seconds`), distingue violação de política/integridade (bloqueio imediato sem retry) de falha funcional (retry limitado), preserva integralmente o histórico de tentativas e nunca auto-aprova revisão independente (`F-02`).
2. **T2 — Orquestração persistida do DAG até verificação integrada (`F-05`), promoção e smoke (`ADR-026`/`ADR-028`):** conectar o loop de T1 ao plano persistido (`TICKET-01`), migração opt-in do SQLite (`v9 → v10`, preservando `v1–v9`), checkpoint F-03 e troca/seleção de agente (`ADR-026`/`TICKET-02`). **Regras explícitas:** (a) o orquestrador **nunca auto-aprova `F-02`** — após `F-04` (`AT_RESULT=PASS`), o ticket aguarda revisão independente `F-02` registrada externamente antes de liberar dependentes; (b) após todos os tickets aceitos, executa a **verificação integrada `F-05`** (reexecução dos ATs sobre o digest final montado), promove o artefato para o perfil `artifact-only` e executa o smoke test `B3.4` no mesmo digest íntegro.
3. **T3 — Execução protegida persistente (`B3.8`):** manter o aplicativo entregue no perfil `artifact-only` com volume dedicado de **dados do usuário** (`/data`) separado do código (`/artifact:ro`) e do volume descartável de preview (`B3.6e`), com proteções anti-symlink/escape (`noexec`/`nosuid`/`nodev` quando suportado no rootless). Atualizar ou remover o app **preserva o volume de dados do usuário**; exclusão de dados exige confirmação explícita.
4. **T4 — Exportação verificada e entrega por modalidade (`B3.9` + guia prático de execução `ADR-028`):** gerar pacote exportável autocontido com guia prático de execução e manutenção (`ADR-028`/`B3.9`, distinto de `DOC-01` que trata de proveniência de `docs/`) e aviso explícito de que a proteção do Harness não se aplica fora dele; executar smoke test real da forma documentada **sem `preview_bridge.py` nem infraestrutura do Harness** no ambiente declarado (Linux x86_64 + Python 3 stdlib); modelar registros separados de entrega por modalidade (`protected` vs `exported` + ambiente declarado) vinculados ao digest do artefato e perfil de stack, com marcação `STALE` diante de mudança relevante, **sem reabrir `run.state = 'DONE'` nem quebrar `deliver_run`/`delivery_summary` do Change 4**.

### Fora de escopo e invariantes de preservação

- **Perfil `provision` e dependências externas (`B2.4`/`B2.5`):** reservado para o Change 7.
- **Expansão da interface guiada (`UX-04`):** reservado para o Change 8, após o backend ponta a ponta estar verificado.
- **`DOC-01/02` (proveniência de leitura de `docs/`), terceiro agente (Codex), Memorix, Judge consultivo (`shadow/advisory`), `SKILL-01/02`, PR/release automatizado, WSL2 (`B1.1b`), Chromium/Chrome e instalador.**
- **Preservação obrigatória:** não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/image-manifest.json` nem `runtime/opencode-image-manifest.json`; manter compatibilidade integral de `v1–v9` e dos contratos existentes de `deliver_run`/`delivery_summary` (Change 4). Zero dependências externas no Core (100% Python 3 stdlib, somente `.py` sob `udh/`).

## Contrato fechado e critérios verificáveis de T1 (`C6-01`)

**Arquivos permitidos em T1:** apenas `udh/execution_loop.py` e `tests/test_execution_loop.py` (sem migração SQLite, sem edição em `udh/service.py`, `udh/store.py`, `udh/executor.py` ou `udh/web.py`).

- **Entrada de orçamento (`ExecutionBudget`):**
  - `max_attempts`: inteiro estrito (`bool` rejeitado) entre `1` e `5`.
  - `max_total_seconds`: `int`/`float` finito (`bool`/`NaN`/`inf`/overflow rejeitados) em `(0, 3600]`.
  - `max_attempt_seconds`: `int`/`float` finito em `(0, 900]` e `<= max_total_seconds`.
  - Qualquer valor fora do contrato falha fechado com `ExecutionLoopError(ValueError)`.
- **Identidade protegida (`TicketExecutionSpec`):**
  - `run_id`: `str` em `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, sem `..`.
  - `ticket_id`: `str` em `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, sem `..`.
  - `contract_sha256` e `at_sha256`: `str` 64 hex minúsculos (`^[0-9a-f]{64}$`).
- **Relógio monotônico (`clock`) e orçamento temporal:**
  - Cada leitura valida monotonicidade estrita contra o **último timestamp lido** (`now >= last_ts`), rejeitando retrocesso, não-numérico, não-finito ou overflow com `ExecutionLoopError`.
  - `remaining_total` é recalculado após a verificação pré-tentativa de integridade e antes de chamar `agent_step`; `attempt_timeout = min(max_attempt_seconds, remaining_total)`.
  - Se `agent_step` exceder `attempt_timeout` ou `max_total_seconds` (mesmo retornando `COMPLETED`/`OK`), o Core **não avança para `verify_step`**: registra `ATTEMPT_TIMEOUT` e faz retry somente se restar orçamento de tentativas e tempo.
  - Se `elapsed_seconds > max_total_seconds` após `verify_step`, o Core bloqueia com `EXECUTION_BUDGET_EXHAUSTED` (preservando `final_evidence_sha256`), nunca retornando `AWAITING_INDEPENDENT_REVIEW` acima do limite.
- **Verificação de integridade (`integrity_check()`):**
  - Exige `Mapping` com `intact is True`, `contract_sha256 == spec.contract_sha256` e `at_sha256 == spec.at_sha256` (fail-closed).
  - Executada **antes** de `agent_step`, **depois** de `agent_step` (inclusive após `TIMEOUT`) e **depois** de `verify_step` (tanto em `PASS` quanto em `FAIL`). Qualquer falha aborta imediatamente sem retry com `status='BLOCKED'`, `category='POLICY_VIOLATION'`, `reason_code='PROTECTED_TEST_TAMPERING'`.
- **Etapa do agente (`agent_step(attempt, previous_failure, attempt_timeout_seconds)` — conteúdo não confiável):**
  - Retorno nunca define `reason_code` oficial nem `what_happened` do cartão `ADR-025` (ambos são gerados deterministicamente pelo Core) e alegações de aprovação/bypass são ignoradas.
  - `status == 'POLICY_VIOLATION'` → bloqueio imediato sem retry (`POLICY_VIOLATION` / `AGENT_POLICY_VIOLATION`).
  - `status == 'INTEGRITY_VIOLATION'` → bloqueio imediato sem retry (`POLICY_VIOLATION` / `AGENT_INTEGRITY_VIOLATION`).
  - `status == 'TIMEOUT'` → registra `ATTEMPT_TIMEOUT`, revalida integridade e faz retry apenas se houver orçamento; caso contrário, `EXECUTION_BUDGET_EXHAUSTED`.
  - `status in ('COMPLETED', 'OK')` → valida tempo e integridade e segue para `verify_step`.
  - Qualquer outro status, formato inválido ou exceção → bloqueio imediato sem retry (`FUNCTIONAL_FAILURE` / `AGENT_EXECUTION_ERROR`).
- **Etapa de verificação (`verify_step(attempt)` — Executor Confiável F-04):**
  - Exige `Mapping` com `verdict in ('PASS', 'FAIL')`, `contract_sha256 == spec.contract_sha256`, `at_sha256 == spec.at_sha256` e `evidence_sha256` válido (64 hex). Qualquer desvio de hash → `PROTECTED_TEST_TAMPERING`; formato/veredito/evidência inválidos ou exceção → `VERIFIER_CONTRACT_VIOLATION` (sem retry).
  - `verdict == 'PASS'` (com integridade pós-verificação e tempo dentro do orçamento) → encerra em **`status='AWAITING_INDEPENDENT_REVIEW'`**, `requires_independent_review=True`, `reason_code='F04_VERIFIED_AWAITING_F02'`, `explanation=None` (nunca auto-aprova `F-02`).
  - `verdict == 'FAIL'`: `category` ausente assume `'FUNCTIONAL_FAILURE'`; se presente, só aceita `'FUNCTIONAL_FAILURE'` ou `'POLICY_VIOLATION'` (`type is str`), falhando fechado em `VERIFIER_CONTRACT_VIOLATION` para qualquer outro valor. `POLICY_VIOLATION` bloqueia sem retry (`VERIFIER_POLICY_VIOLATION`); `FUNCTIONAL_FAILURE` registra `TEST_FAILED`, preserva `previous_failure` sanitizado (sem caracteres de controle) e repete até esgotar orçamento (`EXECUTION_BUDGET_EXHAUSTED`).
- **Imutabilidade e serialização (`ExecutionLoopResult`):**
  - `attempts` e `explanation` são imutáveis (`MappingProxyType` + `tuple`); `to_dict()` produz novos `dict`/`list` com round-trip JSON exato; todos os bloqueios trazem cartão `ADR-025` com `allows_bypass=False`.

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-01 | Loop `ADR-014` valida orçamento/relógio/integridade fail-closed, impede forjamento de `reason_code`/`what_happened` pelo agente, conclui em `AWAITING_INDEPENDENT_REVIEW` no `PASS` dentro do limite, bloqueia sem retry em política/integridade/contrato inválido, bloqueia em `EXECUTION_BUDGET_EXHAUSTED` ao esgotar tentativas ou tempo e preserva histórico imutável + cartão `ADR-025` (`allows_bypass=False`). | `tests/test_execution_loop.py` |
| C6-02 | Orquestrador de plano (delta T2) percorre DAG multi-ticket dependente com recuperação F-03 / troca `Pi → OpenCode`, recusa avançar sem aceite oficial (`F-04` + `F-02` independente), executa verificação integrada `F-05`, promove o artefato e executa smoke `B3.4`. | Delta T2 + E2E offline com Podman rootless (`Pi` + `OpenCode` + `artifact-only`). |
| C6-03 | Entrega protegida `B3.8` (delta T3) executa artefato com volume `/data` persistente separado de `/artifact:ro` e do preview descartável, com proteção anti-symlink; reinício e remoção do app preservam dados até confirmação explícita. | Delta T3 + integração com Podman rootless (`artifact-only`). |
| C6-04 | Exportação `B3.9` (delta T4) gera pacote + guia prático (`ADR-028`/`B3.9`) + aviso de perda da proteção do Harness, passa no smoke fora do Harness (`preview_bridge.py` ausente) no ambiente declarado, registra `DELIVERED` por modalidade (`protected` vs `exported`) em registros próprios sem reabrir `DONE` nem quebrar `deliver_run` do Change 4, e marca `STALE` em mudança relevante. | Delta T4 + testes unitários e de integração offline. |

## Condições para fechar o change

- Todos os incrementos T1–T4 aprovados (com deltas de contrato/arquivos antes de T2, T3 e T4) e verificados por testes complementares.
- Regressão verde: `doctor --conformance` `READY`, `4/4` POCs fundacionais (`POC-01`–`POC-04`) `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS`.
- Sincronização documental completa e resumo compacto (`<= 32 KiB`) em `openspec/changes/execution-loop-and-protected-delivery/verification-summary.json`.
