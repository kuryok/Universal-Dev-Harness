# Change 6 — Loop de execução limitada e entrega protegida/exportável (`ADR-014`, `B3.8`, `B3.9`)

- **Estado:** Proposta documental revisada (com contrato fechado de T1), aguardando aprovação humana. Nenhum código de produção foi implementado.
- **Branch:** `feat/change6-execution-loop-and-protected-delivery`, a partir de `main` em `5413c37` (`v0.5-change5-discover-plan-tickets`).
- **Base normativa:** [baseline rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, ADR-005, ADR-013, ADR-014, ADR-025, ADR-026, ADR-028, B3.4, B3.8, B3.9, F-02, F-03, F-04) e [governança do projeto](../../project.md).

## Motivação — por que este change vem antes do frontend

Com os Changes 1–5 integrados em `main`, o UDH possui os blocos individuais (Core SQLite v1–v9, Runtime rootless, Pi + OpenCode, Gateway UDS, TrustStore + Executor F-04, preview isolado `B3.6`, smoke `B3.4`, descoberta `DISC-01` ao vivo e planos/handoff `TICKET-01/02`), mas **ainda não possui um MVP funcional de backend ponta a ponta**.

Ampliar a interface gráfica (`UX-04`) antes de fechar o ciclo real de execução e entrega no backend criaria uma casca visual sem motor completo por trás. Este change fecha o **MVP funcional do backend** para o perfil de stack inicial (Python 3 stdlib, offline/local-first): o Core passa a conduzir um plano aprovado através do loop limitado de implementação, verificação e correção (`ADR-014`), promover o artefato verificado e disponibilizá-lo tanto em **execução protegida persistente (`B3.8`)** quanto em **exportação verificada e rotulada (`B3.9`)**.

## Objetivo e recorte (T1–T4)

Ao final do change, a partir de um plano de tickets aprovado (saída do Change 5), o backend do Core deve conduzir o ciclo de forma determinística e auditável em quatro incrementos (com deltas explícitos de contrato e arquivos permitidos aprovados antes de T2, T3 e T4):

1. **T1 — Loop determinístico limitado por ticket (`ADR-014`):** motor determinístico em [`udh/execution_loop.py`](../../../udh/execution_loop.py) que controla tentativas de implementação + verificação confiável F-04 sob orçamento explícito (`max_attempts`, `max_total_seconds`, `max_attempt_seconds`), distingue violação de política/integridade (bloqueio imediato sem retry) de falha funcional (retry limitado), preserva integralmente o histórico de tentativas e nunca auto-aprova revisão independente (`F-02`).
2. **T2 — Orquestração persistida do DAG até promoção e smoke (`ADR-026`/`ADR-028`):** conectar o loop de T1 ao plano persistido (`TICKET-01`), migração opt-in do SQLite (`v9 → v10`, preservando `v1–v9`), checkpoint F-03 e troca/seleção de agente (`ADR-026`/`TICKET-02`). **Regra explícita F-02:** o orquestrador **nunca auto-aprova `F-02`**; após `F-04` (`AT_RESULT=PASS`), o ticket entra em espera por revisão independente `F-02` registrada externamente antes de liberar dependentes. Após todos os tickets aceitos, promove o artefato para o perfil `artifact-only` e executa o smoke test `B3.4`.
3. **T3 — Execução protegida persistente (`B3.8`):** manter o aplicativo entregue no perfil `artifact-only` com volume dedicado de **dados do usuário** (`/data`) separado do código (`/artifact:ro`) e do volume descartável de preview (`B3.6e`), com proteções anti-symlink/escape (`noexec`/`nosuid`/`nodev` quando suportado no rootless). Atualizar ou remover o app **preserva o volume de dados do usuário**; exclusão de dados exige confirmação explícita.
4. **T4 — Exportação verificada e entrega por modalidade (`B3.9` + `DOC-01` mínimo):** gerar pacote exportável autocontido com instruções práticas de execução (`DOC-01`) e aviso explícito de que a proteção do Harness não se aplica fora dele; executar smoke test real da forma documentada **sem `preview_bridge.py` nem infraestrutura do Harness** no ambiente declarado (Linux x86_64 + Python 3 stdlib); **estender** (sem quebrar `deliver_run`/`delivery_summary` do Change 4) o registro de `DELIVERED` por modalidade (`protected` vs `exported` + ambiente declarado) vinculado ao digest do artefato e perfil de stack, marcando entregas anteriores como `STALE` diante de mudança relevante.

### Fora de escopo e invariantes de preservação

- **Perfil `provision` e dependências externas (`B2.4`/`B2.5`):** reservado para o Change 7.
- **Expansão da interface guiada (`UX-04`):** reservado para o Change 8, após o backend ponta a ponta estar verificado.
- **Terceiro agente (Codex), Memorix, Judge consultivo (`shadow/advisory`), `SKILL-01/02`, `DOC-02` completo, PR/release automatizado, WSL2 (`B1.1b`), Chromium/Chrome e instalador.**
- **Preservação obrigatória:** não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/image-manifest.json` nem `runtime/opencode-image-manifest.json`; manter compatibilidade integral de `v1–v9` e dos contratos existentes de `deliver_run`/`delivery_summary` (Change 4). Zero dependências externas no Core (100% Python 3 stdlib, somente `.py` sob `udh/`).

## Contrato fechado e critérios verificáveis de T1 (`C6-01`)

**Arquivos permitidos em T1:** apenas `udh/execution_loop.py` e `tests/test_execution_loop.py` (sem migração SQLite, sem edição em `udh/service.py`, `udh/store.py`, `udh/executor.py` ou `udh/web.py`).

- **Entrada de orçamento (`ExecutionBudget`):**
  - `max_attempts`: inteiro estrito (`bool` rejeitado) entre `1` e `5`.
  - `max_total_seconds`: inteiro/float finito (`bool`/`NaN`/`inf` rejeitados) em `(0, 3600]`.
  - `max_attempt_seconds`: inteiro/float finito em `(0, 900]` e `<= max_total_seconds`.
  - Qualquer valor fora do contrato falha fechado com `ExecutionLoopError(ValueError)`.
- **Identidade protegida (`TicketExecutionSpec`):**
  - `run_id`, `ticket_id`, `contract_sha256` (64 hex), `at_sha256` (64 hex) obrigatórios e validados antes da 1ª tentativa.
  - Um verificador de integridade (`integrity_check`) é consultado **antes e depois** de cada tentativa; se `contract_sha256` ou `at_sha256` divergir, o loop aborta imediatamente com `status='BLOCKED'`, categoria `POLICY_VIOLATION`, `reason_code='PROTECTED_TEST_TAMPERING'`, sem novas tentativas.
- **Execução por tentativa (ciclo `ADR-014`):**
  - Antes de iniciar tentativa `k`, verifica se o tempo decorrido (relógio monotônico injetável) ainda está abaixo de `max_total_seconds`; caso contrário, encerra com `status='BLOCKED'`, categoria `FUNCTIONAL_FAILURE`, `reason_code='EXECUTION_BUDGET_EXHAUSTED'`.
  - Invoca `agent_step(attempt, previous_failure)` (conteúdo não confiável). Se o passo do agente retornar violação de política (`POLICY_VIOLATION`) ou erro de integridade (`INTEGRITY_VIOLATION`), **não faz retry**: encerra imediatamente em `BLOCKED` com cartão `ADR-025` (`make_explanation`, `allows_bypass=False`).
  - Invoca `verify_step(attempt)` (Executor Confiável F-04). Apenas um resultado estruturado com `verdict='PASS'`, `contract_sha256` e `at_sha256` idênticos aos da spec e `evidence_sha256` válido (64 hex) é aceito como sucesso da verificação.
  - Se `verify_step` retornar `PASS` íntegro → encerra com **`status='AWAITING_INDEPENDENT_REVIEW'`** (nunca `ACCEPTED` nem `DELIVERED`), preservando a separação `F-04` vs `F-02`.
  - Se `verify_step` retornar `FAIL` funcional (`FUNCTIONAL_FAILURE`) e ainda houver orçamento (`attempt < max_attempts` e tempo restante > 0) → registra integralmente a tentativa falhada (sem sobrescrever nem mascarar) e avança para `attempt + 1` fornecendo resumo sanitizado da falha.
  - Esgotadas as `max_attempts` ou o tempo total sem `PASS` → encerra com `status='BLOCKED'`, categoria `FUNCTIONAL_FAILURE`, `reason_code='EXECUTION_BUDGET_EXHAUSTED'`, cartão `ADR-025` com `allows_bypass=False` e histórico completo das tentativas.

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-01 | Loop `ADR-014` valida orçamento fail-closed, conclui em `AWAITING_INDEPENDENT_REVIEW` no `PASS` (1ª tentativa ou após correção dentro do limite), bloqueia imediatamente sem retry em `POLICY_VIOLATION`/`PROTECTED_TEST_TAMPERING`, bloqueia com `EXECUTION_BUDGET_EXHAUSTED` ao esgotar tentativas ou tempo e preserva todas as tentativas + cartão `ADR-025` (`allows_bypass=False`). | `tests/test_execution_loop.py` |
| C6-02 | Orquestrador de plano (delta T2) percorre DAG multi-ticket dependente com recuperação F-03 / troca `Pi → OpenCode`, recusa avançar sem aceite oficial (`F-04` + `F-02` independente), promove o artefato e executa smoke `B3.4`. | Delta T2 + E2E offline com Podman rootless (`Pi` + `OpenCode` + `artifact-only`). |
| C6-03 | Entrega protegida `B3.8` (delta T3) executa artefato com volume `/data` persistente separado de `/artifact:ro` e do preview descartável, com proteção anti-symlink; reinício e remoção do app preservam dados até confirmação explícita. | Delta T3 + integração com Podman rootless (`artifact-only`). |
| C6-04 | Exportação `B3.9` (delta T4) gera pacote + guia `DOC-01` + aviso de perda da proteção do Harness, passa no smoke fora do Harness (`preview_bridge.py` ausente) no ambiente declarado, registra `DELIVERED` por modalidade (`protected` vs `exported`) vinculado ao digest/perfil e marca `STALE` em mudança relevante sem quebrar `deliver_run` do Change 4. | Delta T4 + testes unitários e de integração offline. |

## Condições para fechar o change

- Todos os incrementos T1–T4 aprovados (com deltas de contrato/arquivos antes de T2, T3 e T4) e verificados por testes complementares.
- Regressão verde: `doctor --conformance` `READY`, `4/4` POCs fundacionais (`POC-01`–`POC-04`) `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS`.
- Sincronização documental completa e resumo compacto (`<= 32 KiB`) em `openspec/changes/execution-loop-and-protected-delivery/verification-summary.json`.
