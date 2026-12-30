# T1 — Registro multi-projeto e troca segura de workspace

## Modos de operação e CLI (`--projects-root`)

- **Modo legado (sem `--projects-root`):** preserva integralmente o comportamento atual (`--db`, `--store`, `--workspace`, etc.) sem criar catálogo ou alterar o fluxo single-project. `GET /api/projects` retorna `200` com `multi_project_enabled: false`, `active_project_id: "default"` e um único registro implícito (`managed: false`, `active: true`, `name: "Projeto padrão"`, zero caminhos do host). `GET /api/projects/default` retorna `200`; outro ID válido retorna `404 PROJECT_NOT_FOUND`. `POST /api/projects` e `POST /api/projects/{project_id}/select` retornam `409 PROJECTS_ROOT_UNCONFIGURED`.
- **Modo multi-projeto (`--projects-root <dir>`):** exige diretório absoluto existente, real, sem symlinks (`O_NOFOLLOW`), disjunto de `provider_store.root`, `frontend_dist_dir`, `openspec_cli_path` e `openspec_node_dir`. Exclusão mútua fail-closed na CLI com `--db`, `--store`, `--workspace`, `--git-dir`, `--managed-local-git`, `--docs-root`, `--protected-data-root` e `--exports-root`.
- **Cofre global e inicialização:** `ProviderCredentialStore` (`B1.5`) e `OpenRouterOAuthManager` permanecem globais à instância (`<projects_root>/_shared/credentials` com permissão `0700`/`0600`, ou `--credentials-dir` disjunto quando informado). No primeiro boot sobre `--projects-root` vazio, o Core cria `<projects_root>/registry.sqlite` (`0600`, transações `BEGIN IMMEDIATE`, SQL parametrizado) e provisiona automaticamente `"Projeto inicial"` (`v13`) como projeto ativo.

## Isolamento de diretórios e segurança (`udh/core/project_registry.py`)

- Layout fechado por projeto (UUIDv4 canônico gerado pelo Core; entrada do usuário nunca participa da composição de caminhos):
  - `<projects_root>/projects/<project_id>/core/udh.sqlite` (`v13`, `0600`)
  - `<projects_root>/projects/<project_id>/core/trust_store/` (`0700`)
  - `<projects_root>/projects/<project_id>/workspace/` (`0700`, irmão estritamente disjunto de `core/` e `_shared/`)
- Validação anti-symlink (`O_NOFOLLOW`), anti-escape e disjunção em toda abertura, criação e seleção.
- Cota fechada de `64` projetos por raiz (`409 PROJECT_LIMIT_EXCEEDED`).
- Todos os caminhos internos entram em `*_private_text` / redação `DEF-04`: zero caminhos absolutos do host em respostas JSON ou mensagens de erro.

## Contrato HTTP e OpenAPI `1.5.0` (`97` rotas / `105` operações)

- **`ProjectRecord` (`additionalProperties: false`):** `project_id`, `name`, `description`, `managed`, `active`, `created_at` (`string | null`), `schema_version` (`int | null`) e `capabilities` (`{ has_workspace, has_git_dir, has_docs_root, has_protected_data_root, has_exports_root, discovery_enabled }` — somente booleanos).
- **`GET /api/projects`:** sem query params; retorna `200` `{ multi_project_enabled, active_project_id, projects, total }`.
- **`POST /api/projects`:** corpo fechado `{ name, description?, request_id }`; `name` de 1 a 80 chars (trim, sem caracteres de controle), `description` de 0 a 280 chars (sem controle), `request_id` de 1 a 256 chars (sem controle). Idempotente por `request_id` persistido em `registry.sqlite` (replay exato retorna `201`; payload divergente retorna `409 STATE_CONFLICT`). Nome normalizado duplicado (case-insensitive) retorna `409 PROJECT_NAME_CONFLICT`. Cota `> 64` retorna `409 PROJECT_LIMIT_EXCEEDED`. Modo legado retorna `409 PROJECTS_ROOT_UNCONFIGURED`. **Não** troca o projeto ativo automaticamente; retorna `201` `{ project, active_project_id }`.
- **`GET /api/projects/{project_id}`:** aceita UUID canônico ou `"default"`; formato inválido retorna `400 INVALID_PROJECT_ID`; inexistente retorna `404 PROJECT_NOT_FOUND`; sucesso retorna `200` `{ project, multi_project_enabled, active_project_id }`.
- **`POST /api/projects/{project_id}/select`:** corpo fechado `{}` ou vazio; modo legado retorna `409 PROJECTS_ROOT_UNCONFIGURED`; inexistente retorna `404 PROJECT_NOT_FOUND`; se já ativo retorna no-op idempotente `200` `{ project, active_project_id, switched: false }`. Se diferente do ativo:
  1. Adquire gate exclusivo de troca em `GuidedWebServer` (`_ProjectContextGate`). Recusa fail-closed sem alterar estado nem cancelar operações quando houver troca concorrente (`409 PROJECT_SWITCH_IN_PROGRESS`), mutação HTTP em curso em rota de projeto, job `QUEUED`/`RUNNING` no `JobManager`, preview ativo (`PreviewManager.has_active_sessions()`), app protegido ativo (`ProtectedAppManager.has_active_sessions()`) ou host ativo em `ProtectedAccess`, operação de dependências ativa (`dependency_active > 0`) ou `workspace_operation_lock` ocupado (`409 PROJECT_SWITCH_BUSY`).
  2. Drena leituras `GET`/`HEAD` curtas sob o gate com timeout limitado (se não drenarem, retorna `409 PROJECT_SWITCH_BUSY`).
  3. Revalida o projeto alvo, executa `JobManager.reset_for_project_switch()` e `ProtectedAccess.clear()`, troca atomicamente todo o contexto por projeto (`core_service`, `trust_store`, `executor`, `smoke_runner`, `preview_manager`, `workspace_dir`, `git_dir`, `docs_root`, `discovery_config`/`discovery_flow` reconstruído com `trust_store` do projeto, `delivery_manager`, `protected_app_manager=None`, `package_mediator` reconstruído quando habilitado, `*_private_text` e `active_project_id`).
  4. Persiste `active_project_id` em `registry.sqlite` (com rollback em memória em caso de falha) e retorna `200` `{ project, active_project_id, switched: true }`.

## Frontend (`ProjectSwitcher` + `NewProjectDialog`)

- **Modo legado:** indicador discreto somente leitura (`Projeto padrão`).
- **Modo multi-projeto:** seletor acessível no cabeçalho (`ProjectSwitcher`) e modal **Novo projeto** (`NewProjectDialog` reutilizando `ModalDialog`, com `request_id` idempotente). No Modo Engenharia, exibe `project_id`, `schema_version` e badges booleanos de `capabilities` (zero caminhos do host).
- **Erros de troca:** `409 PROJECT_SWITCH_BUSY` e `409 PROJECT_SWITCH_IN_PROGRESS` exibem alerta claro preservando o projeto atual.
- **Reset de escopo:** quando `switched: true`, `App.tsx` incrementa a chave de escopo do projeto, remonta a seção ativa (`key`), limpa `selectedRunId`, `lastSettledJob`, `planResults` e `submittedPlanJobs`, e reinicia `useJobTracker` (`scopeKey`), impedindo vazamento visual entre projetos. Todo texto recebido é renderizado como dado inerte (zero XSS).

## Critérios de aceite propostos

| ID | Comportamento verificável | Verificação |
| --- | --- | --- |
| B1 | Com `--projects-root`, listar projetos, criar o 2º projeto, criar estado no Projeto A, trocar para o Projeto B sem vazamento de runs/sessões/jobs/eventos e manter a seleção ativa após recarregar. | Vitest, `backend-live.test.ts` e Firefox ESR no Core real |
| B2 | Troca bloqueada fail-closed (`409 PROJECT_SWITCH_BUSY`) com job ativo, preview ativo, app protegido ativo, dependência ativa, lock de workspace ou mutação concorrente; `409 PROJECT_SWITCH_IN_PROGRESS` em troca simultânea; no-op `200` (`switched: false`) no mesmo projeto; troca liberada após término com reset limpo de jobs/eventos. | `test_web_projects_api.py`, `test_project_registry.py`, Vitest e Firefox ESR |
| B3 | Isolamento em disco (`0700`/`0600`, `O_NOFOLLOW`, disjunção), cota `64`, nome duplicado `409`, idempotência por `request_id` (`201` replay / `409` divergente), exclusão mútua CLI, redação `DEF-04` (zero caminhos do host), compatibilidade legado (`409 PROJECTS_ROOT_UNCONFIGURED`, `50/50` ATs selados e suíte existente verdes) e OpenAPI `1.5.0` (`97/105`). | `test_project_registry.py`, `test_web_projects_api.py`, `test_app_cli.py` e `test_openapi_contract.py` |
| B4 | Transporte `B1.7` (`401`/`403`/`405`/`413`/`421`), JSON estrito (`400`), `INVALID_PROJECT_ID` (`400`), `PROJECT_NOT_FOUND` (`404`), renderização inerte (zero XSS), operação por teclado e responsividade (`1280px`/`360px`, zero overflow/console/CSP/404). | `test_web_projects_api.py`, `ProjectSwitcher.test.tsx` e Firefox ESR |

## Lista fechada de arquivos proposta para implementação

- Core, HTTP e contrato: `udh/core/project_registry.py` *(novo)*, `udh/web/routes_projects.py` *(novo)*, `udh/web/server.py` *(protegido — aprovação explícita no Portão 1)*, `udh/web/jobs.py`, `udh/delivery/preview.py`, `udh/delivery/protected_app.py`, `udh/app.py`, `contracts/udh-api.openapi.json`.
- Frontend: `frontend/src/api/types.ts`, `frontend/src/api/endpoints/projects.ts` *(novo)*, `frontend/src/api/endpoints/index.ts`, `frontend/src/hooks/use-job-tracker.ts`, `frontend/src/features/projects/ProjectSwitcher.tsx` *(novo)*, `frontend/src/App.tsx`.
- Testes complementares: `tests/test_project_registry.py` *(novo)*, `tests/test_web_projects_api.py` *(novo)*, `tests/test_openapi_contract.py`, `tests/test_app_cli.py`, `frontend/src/App.test.tsx` *(emenda aprovada: stub de `GET /api/projects` em `start()`, espelhando `/api/jobs?` e `/api/events?`)*, `frontend/src/api/endpoints.test.ts`, `frontend/src/features/projects/ProjectSwitcher.test.tsx` *(novo)*, `frontend/tests/backend-live.test.ts`.
- Fechamento documental: `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`, `docs/architecture/REPO-STRUCTURE.md`, `openspec/changes/frontend-multi-project-v1/tasks.md`, `openspec/changes/frontend-multi-project-v1/verification-summary.json`.

Qualquer arquivo adicional ou mudança de comportamento fora deste delta exige emenda aprovada antes da implementação.
