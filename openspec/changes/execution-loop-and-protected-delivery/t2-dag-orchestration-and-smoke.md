# Delta T2 — Orquestração persistida do DAG até `F-05`, promoção e smoke `B3.4` (`C6-02`)

- **Change:** `execution-loop-and-protected-delivery` (Change 6)
- **Estado:** Delta revisado e validado (todos os achados da rodada 1 e o BLOCKER/MINORs da rodada 2 incorporados), pronto para implementação de T2.
- **Base normativa:** [proposal.md](proposal.md), ADR-011, ADR-014, ADR-025, ADR-026, ADR-028, B3.4, B4.2, F-02, F-03, F-04, F-05.

## Objetivo

Conectar o motor determinístico de T1 (`udh/execution_loop.py`) ao plano de tickets persistido (Change 5) e à promoção/verificação integrada/smoke no perfil `artifact-only` (Change 4), permitindo que o Core conduza um plano multi-ticket de ponta a ponta sem mascarar falhas e sem nunca auto-aprovar revisão independente (`F-02`).

## Arquivos permitidos

- **Código (100% Python 3 stdlib, somente `.py` sob `udh/`):**
  - `udh/plan_orchestrator.py` (novo módulo de orquestração determinística do DAG)
  - `udh/migrations.py` (migração opt-in `v9 → v10`, `_EXPECTED_V10`, `validate_schema_v10`, `check_v10_integrity` preservando `v1–v9`)
  - `udh/store.py` (atualizar `_LEDGER_VERSIONS`, `_validate_schema`, `initialize(schema_version=4)`, `migrate_v10()` e `deep_check()`/`doctor` para suportar `v10`, preservando `Run.schema_version = 4` e `v1–v9`)
  - `udh/ticket_store.py` (persistência transacional append-only de `ticket_execution_attempts` e vínculo único `plan_integration_runs`)
  - `udh/service.py` (expor `migrate(10)` e operações transacionais de leitura/gravação de tentativas e `plan_integration_runs`, sem alterar contratos existentes de `deliver_run`/`delivery_summary`)
- **Testes:**
  - `tests/test_plan_orchestrator.py`
- **Governança (no fechamento de T2, conforme `AGENTS.md`):**
  - `openspec/changes/execution-loop-and-protected-delivery/tasks.md`, `STATE.md`, `MEMORY.md`, `AGENTS.md`
- **Intocados:** `bootstrap/slice1/`, selos `v1–v6`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `udh/ticket_handoff.py`, `udh/ticket_acceptance.py`, `udh/ticket_contract.py`, `udh/web.py`, `udh/web_ui.py`, `runtime/*`.

## Contrato e invariantes de T2

### 1. Migração opt-in `v9 → v10` e integridade (`udh/migrations.py`, `udh/store.py`, `udh/ticket_store.py`)

- **Compatibilidade:** bancos `v1–v9` permanecem válidos sem migração implícita; downgrade é recusado; `SQLiteStore._LEDGER_VERSIONS = (4, 5, 6, 7, 8, 9, 10)`; `initialize(schema_version=4)` e `deep_check()`/`doctor` validam integralmente `v10` mantendo `Run.schema_version = 4`.
- **Imutabilidade:** segue o padrão append-only de `v4–v9` (sem `UPDATE`/`DELETE` expostos na API + conferência estrutural e referencial em `check_v10_integrity`/`deep_check`).
- **Tabela `ticket_execution_attempts` (append-only, vinculada ao schema real `v6`–`v9`):**
  - Colunas e constraints:
    - `id INTEGER PRIMARY KEY AUTOINCREMENT`
    - `run_id TEXT NOT NULL REFERENCES managed_ticket_runs(run_id)`
    - `run_revision INTEGER NOT NULL CHECK (typeof(run_revision) = 'integer' AND run_revision >= 1)` (revisão `IN_PROGRESS` da rodada; evita colisão após `UNBLOCK_RUN` → `start_v4`)
    - `attempt_number INTEGER NOT NULL CHECK (typeof(attempt_number) = 'integer' AND attempt_number BETWEEN 1 AND 5)`
    - `request_id TEXT NOT NULL UNIQUE` (validado com `_NONEMPTY` de `udh/migrations.py`, rejeitando espaços/tabs/quebras nas pontas; replay idempotente para payload idêntico; `ConflictError` para payload divergente)
    - `adapter TEXT NOT NULL CHECK (length(adapter) BETWEEN 1 AND 32 AND adapter NOT GLOB '*[^a-z0-9_-]*')` (persiste o adaptador que executou o ticket, habilitando recuperação de `from_adapter` após pausa `AWAITING_INDEPENDENT_REVIEW` e reabertura do SQLite)
    - `outcome TEXT NOT NULL CHECK (outcome IN ('VERIFIED_PASS', 'VERIFIED_PASS_OVER_BUDGET', 'TEST_FAILED', 'ATTEMPT_TIMEOUT', 'AGENT_POLICY_VIOLATION', 'AGENT_INTEGRITY_VIOLATION', 'AGENT_EXECUTION_ERROR', 'PROTECTED_TEST_TAMPERING', 'VERIFIER_CONTRACT_VIOLATION', 'VERIFIER_POLICY_VIOLATION'))`
    - `phase TEXT NOT NULL CHECK (phase IN ('pre_agent_integrity', 'agent_step', 'post_agent_integrity', 'verify_step', 'post_verify_integrity'))`
    - `summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 512)`
    - `evidence_sha256 TEXT CHECK (evidence_sha256 IS NULL OR (length(evidence_sha256) = 64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'))` (anulável em falhas/timeouts pré-verificação)
    - `failed_checks_json TEXT NOT NULL CHECK (json_valid(failed_checks_json) AND json_type(failed_checks_json) = 'array')`
    - `duration_seconds REAL NOT NULL CHECK (typeof(duration_seconds) IN ('integer', 'real') AND duration_seconds >= 0.0)`
    - `created_at TEXT NOT NULL` (validado com `_UTC_FIELD` padrão de `udh/migrations.py`)
    - `UNIQUE (run_id, run_revision, attempt_number)`
- **Tabela `plan_integration_runs` (vínculo único do run de integração `F-05`/`B3.4` por geração aprovada):**
  - Colunas e constraints:
    - `change_id TEXT NOT NULL`
    - `spec_version TEXT NOT NULL`
    - `spec_sha256 TEXT NOT NULL`
    - `approval_revision INTEGER NOT NULL CHECK (typeof(approval_revision) = 'integer' AND approval_revision >= 1)`
    - `plan_sha256 TEXT NOT NULL`
    - `integration_run_id TEXT NOT NULL UNIQUE REFERENCES runs(id)`
    - `request_id TEXT NOT NULL UNIQUE` (validado com `_NONEMPTY` de `udh/migrations.py`)
    - `created_at TEXT NOT NULL` (validado com `_UTC_FIELD`)
    - `PRIMARY KEY (change_id, spec_version, spec_sha256, approval_revision)`
    - `FOREIGN KEY (change_id, spec_version, spec_sha256, plan_sha256) REFERENCES ticket_plans(change_id, spec_version, spec_sha256, plan_sha256)`
  - **Invariante de disjunção (verificada na gravação e em `check_v10_integrity`):** `integration_run_id` **nunca** pode existir em `managed_ticket_runs` (evitando a restrição de `TrustedExecutor.verify_run` que bloqueia `at_version` fora do contrato individual do ticket).

### 2. Pré-condições, seleção determinística `ADR-026` e worktree único

- **Pré-condições de entrada:** o orquestrador pressupõe plano materializado em `v10`, contratos protegidos B4.2 selados (`managed_ticket_contracts`) para todos os tickets e worktree gerenciado pelo Core (`init_core_worktree`) em estado limpo (`verify_worktree_clean`). Worktree sujo ou pendência `UNKNOWN` ativa (`UNKNOWN_PENDENCY_ACTIVE`) falham fechado antes de iniciar/retomar qualquer ticket.
- **Ordem determinística e retomada idempotente:** escolhe o próximo ticket não aceito em ordem topológica estável (menor ID ASCII entre os elegíveis).
  - Se o próximo ticket já possuir run vinculado em `DONE` (F-04 concluído com evidência válida e checkpoint F-03 limpo) sem registro em `managed_ticket_acceptances`, o orquestrador **não reexecuta o agente**: retorna `AWAITING_INDEPENDENT_REVIEW` idempotentemente.
  - Se o próximo ticket possuir run em `BLOCKED`, retorna `PLAN_BLOCKED` com o bloqueio persistido (exigindo `UNBLOCK_RUN` explícito fora do orquestrador).
- **Política `ADR-026` e `TICKET-02`:**
  - **Ticket raiz (`depends_on == []`):** seleciona via `select_conformant_adapter` na ordem canônica (`('pi', 'opencode')`), recebe prompt mínimo determinístico (objetivo do ticket, critérios de aceite e `context_refs` confiáveis fornecidos pelo Core) e `allowed_tools` explícitos da política do ticket.
  - **Ticket dependente (`depends_on != []`):** determina `from_adapter` a partir do último registro persistido em `ticket_execution_attempts` da predecessora direta correspondente ao `HEAD` atual do worktree; seleciona `to_adapter` com `select_conformant_adapter(..., exclude=(from_adapter,))`. Se houver menos de 2 adaptadores conformes no host, falha fechado com `NO_CONFORMANT_ADAPTER` (preservando `TICKET-02` e `from_adapter != to_adapter` de `udh/ticket_handoff.py`). Constrói e valida o pacote com `build_managed_handoff_packet` + `verify_managed_handoff_packet`.
  - **Restrição explícita de worktree único:** em um worktree compartilhado, a execução sequencial exige que o `HEAD` atual corresponda ao `head_commit_sha` de uma predecessora direta (`depends_on`) aceita; DAGs com ramos desconexos sem junção ou worktree dedicado falham fechado com `HANDOFF_INTEGRITY_VIOLATION` (conforme `_verify_predecessors_worktree`).

### 3. Ponte `udh/execution_loop.py` (`T1`) ↔ adaptadores/executores e pausa obrigatória `F-02`

- **`TicketExecutionSpec`:** `at_sha256` recebe `contract['at_manifest_sha256']` (64 hex); `contract_sha256` recebe o SHA-256 do contrato protegido B4.2.
- **Wrapper `integrity_check()`:** valida `managed_verification_contract(require_current=True)` + `verify_contract_seal` + `scan_worktree_physical` (rejeitando `.git`, symlinks, `.pth` e sombreamentos) e retorna `{'intact': True, 'contract_sha256': ..., 'at_sha256': ...}` somente se tudo estiver íntegro.
- **Wrapper `agent_step(attempt, previous_failure, attempt_timeout_seconds)`:** verifica Política v2 (`EXECUTE_AGENT`) antes de lançar o contêiner, força `forbidden_rw_roots=(trust_store.root, git_dir)` e traduz `AgentExecutionResult` para o contrato de T1: `AGENT_RUN_OK` → `COMPLETED`; `CONTAINER_TIMEOUT` → `TIMEOUT`; `CONFIG_INTEGRITY_VIOLATION` → `INTEGRITY_VIOLATION`; violações de política/gateway → `POLICY_VIOLATION`; demais falhas → `ERROR`.
- **Wrapper `verify_step(attempt)`:** executa `commit_handoff_snapshot(git_dir, workspace)` + `trust_store.promote_artifact(..., commit_sha=...)` + `TrustedExecutor.verify_run(..., use_artifact_image=True)`; extrai `evidence['evidence_sha256']` do registro oficial retornado; traduz `report['verdict'] == 'PASS'` → `PASS`, `FAIL` → `FAIL` (`FUNCTIONAL_FAILURE` ou `POLICY_VIOLATION` em violação de segurança), e `ERROR` (ou adulteração) para falha fechada (`POLICY_VIOLATION` / erro de contrato do verificador).
- **Persistência atômica de tentativas:** todas as tentativas retornadas por `run_bounded_ticket_loop` são persistidas em lote atômico em `ticket_execution_attempts` (com `run_revision`, `adapter` e `request_id` determinístico por `(run_id, run_revision, attempt_number)`), preservando integralmente falhas anteriores.
- **Desfecho por ticket:**
  - **`BLOCKED`:** persiste tentativas + chama `block_v4(..., actor_route='CORE_LOCAL')` mapeando o cartão `ADR-025` de `ExecutionLoopResult.explanation` + retorna `PLAN_BLOCKED` com o cartão `ADR-025` (`allows_bypass=False`).
  - **`AWAITING_INDEPENDENT_REVIEW`:** persiste tentativas + chama `complete_verified_run` (`IN_PROGRESS → DONE` vinculado ao `at_evidence_id` da última tentativa `PASS`) + grava checkpoint `F-03` limpo (`record_checkpoint` com `base_commit_sha`, `head_commit_sha`, `worktree_snapshot_sha256` e `at_evidence_sha256` em `evidence_hashes`) + retorna `AWAITING_INDEPENDENT_REVIEW`.
  - **Proibição absoluta de auto-aprovação `F-02`:** o orquestrador **nunca** chama `CoreService.record_managed_ticket_review(...)` nem `CoreService.accept_managed_ticket(...)`. Ticket dependente só inicia após revisão independente `F-02` e aceite registrados externamente.

### 4. Estágio final do plano: `F-05`, promoção e smoke `B3.4` (`ADR-028`)

- **Pré-condição:** todos os tickets do plano estão oficialmente aceitos (`managed_ticket_acceptances`); o worktree está limpo (`verify_worktree_clean`) e seu `HEAD` coincide com o topo aceito do DAG (rejeitando qualquer alteração pós-aceite com `WORKTREE_DIRTY_AFTER_ACCEPTANCE` / `PLAN_BLOCKED`).
- **Entradas confiáveis obrigatórias do estágio final:**
  - `integrated_at_version` e `integrated_at_manifest_sha256` (validado antes via `trust_store.verify_sealed_at`, suíte consolidada única — nunca múltiplos `verify_run` por ticket em sequência que mascarariam falhas em `delivery_summary`);
  - `smoke_checks` confiáveis não vazios (`parse_trusted_smoke_checks`, `len >= 1`);
  - `stack_profile` declarado.
- **Execução determinística sobre `integration_run_id` (vinculado em `plan_integration_runs`):**
  1. Cria ou recupera (idempotentemente) o `integration_run_id` vinculado à geração aprovada em `plan_integration_runs`. Se já estiver em `BLOCKED`, retorna `PLAN_BLOCKED` sem auto-desbloquear (exigindo `UNBLOCK_RUN` externo); se já estiver em `DONE` com `delivery_summary()['delivery_stage'] == 'DELIVERED'` no mesmo digest, retorna idempotentemente; se em `PENDING`/`UNBLOCKED`, transiciona para `IN_PROGRESS`. Todas as operações (`promote_run_artifact`, `verify_run`, `run_smoke`) usam `request_id` vinculado à revisão corrente do `integration_run_id` para evitar colisão pós-`UNBLOCK_RUN`;
  2. Promove o artefato candidato final (`promote_run_artifact`) obtendo o `artifact_digest` íntegro;
  3. Executa a **verificação integrada `F-05`** via `TrustedExecutor.verify_run(..., use_artifact_image=True)` sobre o mesmo `artifact_digest`;
  4. Executa o **smoke test oficial `B3.4`** via `SmokeRunner.run_smoke(...)` no perfil `artifact-only` sobre o mesmo `artifact_digest`;
  5. **Tratamento de falha (`FAIL`/`ERROR` em promoção, `F-05` ou `B3.4`):** registra `block_v4(..., actor_route='CORE_LOCAL')` — com categoria `POLICY_VIOLATION` para adulteração/integridade/netns/UDS e `FUNCTIONAL_FAILURE` para falha de teste/smoke/descritor — e retorna `PLAN_BLOCKED` com cartão `ADR-025` (`allows_bypass=False`), recusando `READY_FOR_DELIVERY` e `deliver_run`;
  6. **Sucesso (`F-05 == PASS` e `B3.4 == PASS` no mesmo `artifact_digest` íntegro):** retorna `READY_FOR_DELIVERY` (ou conclui `deliver_run` somente quando explicitamente solicitado pelo chamador).

## Critérios verificáveis (`C6-02`)

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-02a | Migração opt-in `v9 → v10` valida schema (`initialize(schema_version=4)`, `deep_check()`/`doctor` em `v10`), preserva `v1–v9`, recusa downgrade, rejeita `integration_run_id` presente em `managed_ticket_runs` e aceita replay idempotente vs `ConflictError`. | `tests/test_plan_orchestrator.py` |
| C6-02b | Todas as tentativas de `run_bounded_ticket_loop` (inclusive falhas antes de retry com `PASS`, bloqueios e segunda rodada pós-`UNBLOCK_RUN` com novo `run_revision`) são persistidas com `adapter` e sobreviveram à reabertura do SQLite. | `tests/test_plan_orchestrator.py` |
| C6-02c | Após `F-04` (`PASS`), o orquestrador conclui `DONE` + grava checkpoint `F-03` e para em `AWAITING_INDEPENDENT_REVIEW` (retomada idempotente sem reexecutar); recusa iniciar sucessor sem `record_managed_ticket_review` + `accept_managed_ticket` externos; bloqueia em `PLAN_BLOCKED` (`ADR-025`) diante de falha de ticket, worktree sujo pós-aceite, `F-05` `FAIL`/`ERROR` ou `B3.4` `FAIL`/`ERROR`. | `tests/test_plan_orchestrator.py` |
| C6-02d | Em cenário E2E offline com Podman rootless (`Pi 1.2.0 → OpenCode 1.18.35 + artifact-only`), após aceite oficial dos tickets dependentes, promove o artefato, executa `F-05` (`use_artifact_image=True`) e passa no smoke `B3.4` no mesmo `artifact_digest` íntegro (`READY_FOR_DELIVERY`). | `tests/test_plan_orchestrator.py` |
