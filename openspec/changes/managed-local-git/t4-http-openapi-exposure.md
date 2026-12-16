# T4 — Exposição HTTP local e contrato OpenAPI do Git local gerenciado

**Estado:** Aprovada pelo usuário em 16/12/2026 (sobre `c24b14b`, registro `57b127b`, incluindo alteração mínima no arquivo protegido `udh/web/server.py`) e **verificada no candidato isolado `d8f3e66`** na branch `feat/managed-local-git-t4` (`22/22` estrutura, `64/64` focados, conformances `READY`, POCs `4/4`, `591/591` complementares `0` skips, `50/50` ATs selados `0` infra, R2/F-02 `PASS` `0/0/0`), aguardando autorização humana explícita para integração em `main`. Depende de T1 (`4f38deb`), T2 (`f66d0f0`) e T3 (`b7f17b0`) integradas em `main` (`e58da12`).

## Decisões fechadas (escolhas do usuário em 16/12/2026)

- **Opt-in explícito no servidor e CLI:** `GuidedWebServer(..., managed_local_git: bool = False)` exige `type(managed_local_git) is bool` (caso contrário lança `CoreError`) e mantém `False` por padrão para preservar 100% de retrocompatibilidade. A flag CLI `--managed-local-git` (`action='store_true'`) é adicionada em `add_planning_flags` / `planning_cli_options` (`udh/web/routes_planning.py`), sendo herdada automaticamente por `udh web` (`udh/app.py`) e `python3 -m udh.web.server` (`udh/web/server.py`). Quando `managed_local_git=True`, o startup exige `workspace_dir` e `git_dir` configurados e válidos (fail-closed com `CoreError`).
- **Propagação no job existente `PLAN_RUN_NEXT`:** `POST /api/plans/{change_id}/run-next` passa `managed_local_git=app.managed_local_git` ao instanciar `PlanOrchestrator` no worker. Não há campo per-request para ativar ou desativar o modo, nem novos `JobKind` no `JobManager`. `deliver=False` permanece inalterado; o fluxo HTTP até `DELIVERED` continua usando `POST /api/runs/{integration_run_id}/deliver`, seguido de promoção explícita via `POST /api/plans/{change_id}/git/promote`.
- **Rotas síncronas (`200 OK`) sob `/api/plans/{change_id}/git`:** adiciona 3 rotas / 3 operações ao OpenAPI `1.1.0` (`88` rotas / `95` operações no total), mantendo `GET /api/overview` e todas as `85` rotas / `92` operações anteriores intactas. Aproveita a idempotência nativa do Core (`ALREADY_PROMOTED` e `ALREADY_ABANDONED`) sem polling de jobs.
- **Lock não-bloqueante e estado ocupado:** as 3 rotas tentam `app.workspace_operation_lock.acquire(blocking=False)` antes de tocar o workspace/Git; se ocupado por `PLAN_RUN_NEXT`, `POST /api/runs/{run_id}/promote` ou outra chamada concorrente, devolvem `409 WORKSPACE_BUSY` sem espera. Sob o lock, revalidam `app.validate_plan_paths()` antes de chamar o orquestrador e liberam o lock em `finally`. Disputa de `flock` com processo externo (`HandoffError` cujo `__cause__` é `BlockingIOError`, originado em `lock_plan_git`) também é classificada como `WORKSPACE_BUSY` (`409` nas rotas síncronas e job `FAILED` com `reason_code='WORKSPACE_BUSY'` em `PLAN_RUN_NEXT`).
- **Segurança B1.7 e DEF-04:** todas as rotas passam pelo dispatcher e pelas guardas B1.7 existentes (`127.0.0.1`, `Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`, CSP). O padrão `_PLAN_GIT` é incluído em `is_planning_path(route)` para ativar `_planning_request = True` e a redação DEF-04 de `app.planning_private_text` em entradas, respostas (`validate_planning_text`) e erros. O mapeamento de `HandoffError` utiliza mensagens públicas fixas (nunca ecoa caminhos do host ou `stderr` do Git). Compatibilidade com `change_id` legado literal `approve-input` (`/api/plans/approve-input/git`, `/api/plans/approve-input/git/promote`, `/api/plans/approve-input/git/abandon`) é preservada.

## Contrato HTTP e OpenAPI `1.1.0`

Todas as rotas validam `change_id` e `spec_version` no padrão `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`, `spec_sha256` e `plan_sha256` em `^[0-9a-f]{64}$`, e `approval_revision` inteiro em `1..9223372036854775807` (booleanos rejeitados como inteiros). Queries e corpos JSON são estritamente fechados (`additionalProperties: false`, sem parâmetros repetidos, sem chaves duplicadas ou desconhecidas).

| Método e rota | `operationId` | Entrada | Resposta e operação |
| --- | --- | --- | --- |
| `GET /api/plans/{change_id}/git` | `getPlanGitStatus` | Query fechada obrigatória: `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256` | `200 {"git_status": PlanGitStatus}` via `PlanOrchestrator.plan_git_status(...)`. Erros: `400`, `401`, `403`, `405`, `409`, `421`. |
| `POST /api/plans/{change_id}/git/promote` | `promotePlanGitBranch` | Query vazia; corpo JSON fechado obrigatório `{spec_version, spec_sha256, approval_revision, plan_sha256}` | `200 {"promotion": PlanGitPromotion}` via `PlanOrchestrator.promote_plan(...)` (`PROMOTED` ou `ALREADY_PROMOTED`). Erros: `400`, `401`, `403`, `405`, `409`, `413`, `421`. |
| `POST /api/plans/{change_id}/git/abandon` | `abandonPlanGitBranch` | Query vazia; corpo JSON fechado obrigatório `{spec_version, spec_sha256, approval_revision, plan_sha256}` | `200 {"abandonment": PlanGitAbandonment}` via `PlanOrchestrator.abandon_plan(...)` (`ABANDONED` ou `ALREADY_ABANDONED`). Erros: `400`, `401`, `403`, `405`, `409`, `413`, `421`. |

### Schemas fechados em `contracts/udh-api.openapi.json` (`1.1.0`)

Todos os objetos declarados abaixo usam `additionalProperties: false` (exceto o mapa de valores tipados `ticket_states`):

- **`PlanGitActionRequest`:** objeto obrigatório com `spec_version` (`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`), `spec_sha256` (`^[0-9a-f]{64}$`), `approval_revision` (`integer`, `1..9223372036854775807`) e `plan_sha256` (`^[0-9a-f]{64}$`).
- **`PlanGitChangedFile`:** `{path: string (minLength: 1), status: enum['A', 'M', 'D', 'T'], additions: integer >= 0 | null, deletions: integer >= 0 | null}`.
- **`PlanGitStatus` e `PlanGitStatusResponse` (`{"git_status": PlanGitStatus}`):** todos os 23 campos de `PlanGitStatus.to_dict()`:
  - `state` (`enum['NOT_STARTED', 'ACTIVE', 'PROMOTED', 'ABANDONED', 'OTHER_PLAN_ACTIVE']`)
  - `change_id`, `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256`
  - `plan_id` (`^[0-9a-f]{64}$`), `runs_id` (`^[0-9a-f]{64}$`)
  - `origin_ref` (`string | null`), `plan_ref` (`string`), `record_ref` (`string | null`)
  - `base_commit_sha`, `tip_commit_sha`, `head_commit_sha` (`^[0-9a-f]{40}$` ou `null`), `head_ref` (`string | null`)
  - `worktree_clean` (`boolean | null`)
  - `commits` (`array` de `^[0-9a-f]{40}$`, `maxItems: 200`), `commits_truncated` (`boolean`)
  - `changed_files` (`array` de `PlanGitChangedFile`, `maxItems: 500`), `files_truncated` (`boolean`)
  - `files_changed` (`integer >= 0`), `total_additions` (`integer >= 0`), `total_deletions` (`integer >= 0`).
- **`PlanGitPromotion` e `PlanGitPromotionResponse` (`{"promotion": PlanGitPromotion}`):** todos os 19 campos de `PlanPromotionResult.to_dict()`:
  - `status` (`enum['PROMOTED', 'ALREADY_PROMOTED']`), `reason_code` (`enum['PLAN_BRANCH_PROMOTED', 'PLAN_BRANCH_ALREADY_PROMOTED']`), `already_promoted` (`boolean`)
  - `change_id`, `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256`
  - `origin_ref`, `plan_ref`, `promoted_ref`, `base_commit_sha` (`^[0-9a-f]{40}$`), `promoted_commit_sha` (`^[0-9a-f]{40}$`)
  - `integration_run_id` (`uuid`), `integration_run_revision` (`integer >= 0`), `artifact_digest` (`^[0-9a-f]{64}$`)
  - `f05_evidence_id` (`uuid`), `smoke_evidence_id` (`uuid`), `delivery` (`$ref: #/components/schemas/DeliverySummary`).
- **`PlanGitAbandonment` e `PlanGitAbandonmentResponse` (`{"abandonment": PlanGitAbandonment}`):** todos os 15 campos de `PlanAbandonResult.to_dict()`:
  - `status` (`enum['ABANDONED', 'ALREADY_ABANDONED']`), `reason_code` (`enum['PLAN_BRANCH_ABANDONED', 'PLAN_BRANCH_ALREADY_ABANDONED']`), `already_abandoned` (`boolean`)
  - `change_id`, `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256`
  - `origin_ref`, `plan_ref`, `abandoned_ref`, `base_commit_sha` (`^[0-9a-f]{40}$`), `abandoned_commit_sha` (`^[0-9a-f]{40}$`)
  - `ticket_states` (`object`, `additionalProperties` usando `$ref: #/components/schemas/RunState`)
  - `integration_state` (`$ref: #/components/schemas/RunState` ou `null`).

## Política de erros determinística (HTTP e `PLAN_RUN_NEXT`)

- `managed_local_git=False` no servidor → `409 MANAGED_LOCAL_GIT_DISABLED` (antes de adquirir lock ou consultar Git/SQLite). Defensivamente: `workspace_dir` ausente → `409 WORKSPACE_UNCONFIGURED`; `git_dir` ausente → `409 GIT_DIR_UNCONFIGURED`.
- Lock em processo (`workspace_operation_lock`) ocupado ou `HandoffError` cujo `__cause__` é `BlockingIOError` → `409 WORKSPACE_BUSY` nas rotas HTTP e job `FAILED` com `reason_code='WORKSPACE_BUSY'` em `PLAN_RUN_NEXT`, com mensagem pública fixa.
- `validate_plan_paths()` falho sob lock → `409 HANDOFF_INTEGRITY_VIOLATION` com mensagem pública fixa.
- Outros `HandoffError` → `409` com `reason_code` validado no padrão `^[A-Z][A-Z0-9_]{0,95}$` (fallback `HANDOFF_INTEGRITY_VIOLATION`) e mensagem pública fixa (sem caminhos internos ou `stderr` do Git), tanto nas rotas HTTP quanto em `JobManager._classify_exception` para `PLAN_RUN_NEXT`.
- `ConflictError` (plano não `DELIVERED`, plano não iniciado no abandono, pendência `UNKNOWN`, revisão substituída ou digest não vigente) → `409 STATE_CONFLICT` (HTTP e job).
- `TicketPlanSchemaRequiredError` → `409 PLAN_SCHEMA_REQUIRED`; `PlanOrchestrationError` → `409 PLAN_EXECUTION_ERROR`.
- Entradas inválidas → `400` (`INVALID_QUERY`, `INVALID_JSON`, `INVALID_TICKET_PLAN`, `CORE_CONTRACT_ERROR`, `PLAN_PRIVATE_TEXT`); método errado → `405 METHOD_NOT_ALLOWED`; corpo acima do limite → `413`; falhas B1.7 → `401` / `403` / `421`.

## Critérios observáveis

1. **Startup e CLI (ambos os entrypoints):** `udh web --help` e `python3 -m udh.web.server --help` documentam `--managed-local-git`; `GuidedWebServer(managed_local_git=...)` rejeita valor não booleano e falha fechado no startup quando `managed_local_git=True` sem `workspace_dir` ou sem `git_dir`; o padrão é `False` → `tests/test_app_cli.py`, `tests/test_web_planning_api.py`.
2. **Modo desligado (padrão):** com `managed_local_git=False`, `GET .../git`, `POST .../git/promote` e `POST .../git/abandon` retornam `409 MANAGED_LOCAL_GIT_DISABLED` sem mutação, e `PLAN_RUN_NEXT` preserva o fluxo não gerenciado (recusando com `HANDOFF_INTEGRITY_VIOLATION` no job se `HEAD` estiver em branch gerenciada) → `tests/test_web_planning_api.py`.
3. **Fluxo HTTP completo até promoção e idempotência:** com `managed_local_git=True`, exercitar via HTTP `GET .../git` (`NOT_STARTED`), `POST .../run-next` (T1 → review/accept → `GET .../git` `ACTIVE` com `commits`, `changed_files` e `worktree_clean=True` enquanto `origin` permanece em `base`), T2 → review/accept → integração (`READY_FOR_DELIVERY`), recusa `409 STATE_CONFLICT` em `POST .../git/promote` antes de `deliver`, `POST /api/runs/{integration_run_id}/deliver`, `POST .../git/promote` (`200 PROMOTED`, `origin == tip`, `HEAD == origin`), repetição idempotente (`200 ALREADY_PROMOTED`), `GET .../git` (`PROMOTED` com `record_ref`) e recusa de reexecução `PLAN_RUN_NEXT` no plano promovido (`FAILED` com `HANDOFF_INTEGRITY_VIOLATION`), validando todas as respostas contra o OpenAPI `1.1.0` → `tests/test_web_planning_api.py`.
4. **Fluxo HTTP de abandono, bloqueio e próximo plano:** com `managed_local_git=True`, iniciar P1, consultar `GET .../git` (`ACTIVE` e `OTHER_PLAN_ACTIVE` para P2), executar `POST .../git/abandon` (`200 ABANDONED`, `HEAD == origin == base`, SQLite preservado), repetir (`200 ALREADY_ABANDONED`), confirmar `GET .../git` (`ABANDONED`), recusar `POST .../git/promote` (`409`) e `run-next` (`FAILED` `HANDOFF_INTEGRITY_VIOLATION`) em P1, e abrir/executar P2 no mesmo workspace → `tests/test_web_planning_api.py`.
5. **Concorrência e estado ocupado (`409 WORKSPACE_BUSY`):** ocupar `workspace_operation_lock` durante `PLAN_RUN_NEXT` em andamento e verificar `409 WORKSPACE_BUSY` sem espera nas 3 rotas `/git*`; segurar `fcntl.flock` em processo filho sobre `git_dir` e verificar `409 WORKSPACE_BUSY` nas 3 rotas síncronas e job `FAILED` `WORKSPACE_BUSY` em `PLAN_RUN_NEXT`, sem vazamento de caminhos → `tests/test_web_planning_api.py`, `tests/test_web_jobs.py`.
6. **B1.7, validação fechada, `405`, integridade e DEF-04:** validar `401`/`403`/`421` sem token/origem/host, `405` em métodos incorretos, `400` em query/corpo inválidos ou campos extras, compatibilidade de `change_id` literal `approve-input`, `409 PLAN_SCHEMA_REQUIRED` em banco v4, `409 HANDOFF_INTEGRITY_VIOLATION` em worktree sujo/estado adulterado sem vazar `git_dir`/`workspace_dir`/`session_token` nas respostas ou erros, e recusa DEF-04 se texto protegido aparecer na resposta → `tests/test_web_planning_api.py`.
7. **Paridade estrita OpenAPI `1.1.0` e regressão completa:** `contracts/udh-api.openapi.json` em `1.1.0` com `88` rotas / `95` operações em paridade exata com `API_ROUTE_SPECS`, todos os novos schemas fechados validados, `GET /api/overview` preservado, estrutura `21/21`, suíte complementar completa (`0` skips), conformances `READY`, POCs `4/4`, `50/50` ATs selados (`0` infra) e revisão independente R2/F-02 `PASS` → `tests/test_openapi_contract.py` + gates completos.

## Arquivos permitidos para o candidato T4 (lista fechada)

- `udh/web/server.py` *(arquivo protegido — alteração mínima explicitamente autorizada: somente parâmetro `managed_local_git: bool = False`, validação booleana estrita e pré-condição de startup com `workspace_dir`/`git_dir` em `GuidedWebServer.__init__`)*
- `udh/web/routes_planning.py`
- `udh/web/jobs.py`
- `contracts/udh-api.openapi.json`
- `tests/test_web_planning_api.py`
- `tests/test_openapi_contract.py`
- `tests/test_app_cli.py`
- `tests/test_web_jobs.py`

Documentação separada do candidato: `proposal.md`, este delta, `tasks.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json`.

## Fora de escopo

Alteração em `udh/app.py`, `udh/operator.py`, `udh/__main__.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/execution/handoff.py`, `udh/planning/plan_orchestrator.py` ou `runtime/*.json`; novos tipos de job (`JobKind`); alterações em `GET /api/overview`; qualquer alteração em `frontend/` (inclusive worktree irmã); migração SQLite (`v14+`); dependências novas (`pyproject.toml` permanece 100% stdlib); rotas genéricas `/api/git/*` (FE-26); conteúdo de patch ou diff de arquivos não commitados; recuperação de estado parcial ou revisão substituída; comandos CLI de promoção/abandono; e GitHub/rede.

## Riscos e dependências novas

- **Zero dependências novas.** `pyproject.toml` permanece somente com Python 3 stdlib.
- **Alteração no arquivo protegido `udh/web/server.py`:** mitigada pelo recorte mínimo restrito ao construtor (`managed_local_git: bool = False`) sem tocar em B1.7, `B3.6`, CSP ou rotas existentes.
- **Vazamento de caminhos do host em erros de `HandoffError` ou `ConflictError`:** mitigado por mensagens públicas fixas no mapeamento de `HandoffError`, inclusão de `_PLAN_GIT` em `is_planning_path` (guarda DEF-04 automática em `_send_json`) e testes dedicados.
- **Operações síncronas sob `workspace_operation_lock`:** mitigado por aquisição estritamente não-bloqueante (`409 WORKSPACE_BUSY`) sem prender threads HTTP durante `PLAN_RUN_NEXT`.
