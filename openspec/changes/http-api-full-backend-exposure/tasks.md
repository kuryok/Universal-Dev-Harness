# Tarefas — Change 10: Exposição HTTP Completa dos Fluxos dos Changes 5–8 e OpenAPI 1.0.0

- **Branch dedicada prevista:** `feat/change10-http-api-full-backend-exposure`
- **Base:** `main` (pós-Change 9) · [Proposta completa](proposal.md)

> **Nota para o implementador/revisor:** este change é **100% backend + contrato OpenAPI 3.1** (proibido criar `frontend/` agora). Nunca altere `bootstrap/slice1/**`, selos `v1–v6`, `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `runtime/*.json`, o schema SQLite (`v1–v13`) nem os 4 arquivos históricos/baseline verificados por SHA-256. Apenas **T1 (`C10-01`)** tem contrato e lista fechada de arquivos permitidos em [proposal.md](proposal.md); **T2–T6** exigem deltas/checklists explícitos com revisão documental R2/F-02 `PASS` e aprovação humana antes de codificar.

- [ ] **T0 — Revisão documental, decisão sobre pendências em `main` e abertura da branch dedicada:**
  - Decidir e registrar em `main` o destino dos 3 arquivos de governança/retomada atualmente modificados localmente (`AGENTS.md`, `MEMORY.md`, `openspec/project.md`).
  - Submeter esta especificação ([proposal.md](proposal.md) e este `tasks.md`) à revisão documental independente **R2/F-02 (`PASS`)**.
  - Obter **aprovação humana explícita** das 6 decisões arquiteturais e do contrato fechado **T1 (`C10-01`)**.
  - Criar a branch dedicada `feat/change10-http-api-full-backend-exposure` a partir de `main` limpa antes de iniciar qualquer implementação.

- [ ] **T1 — Ciclo complementar (`FE-11`), saldo diagnóstico (`FE-12`), Docs/Skills (`FE-21`) e OpenAPI `0.10.0-t1` (`C10-01`, contrato fechado na Seção 5 de [proposal.md](proposal.md)):**
  - [ ] Adicionar `workspace_dir` e `docs_root` em `GuidedWebServer.__init__` (`udh/web/server.py`) com validação anti-symlink e disjunção obrigatória contra `trust_store.root`, `provider_store.root` e `db_path`, além das flags `--workspace` e `--docs-root` em `udh/app.py` (`web`) e `udh/web/server.py` (`main`).
  - [ ] Implementar `ProviderCredentialStore.list_free_models` somente leitura em `udh/execution/providers.py` (sem mutar `providers.v1.json`, respeitando `enabled=False`, `OPENCODE_ZEN_PUBLIC_TOKEN`, `DEF-04` e `SecretWindowScanner`).
  - [ ] Criar `udh/web/routes_core.py` com `POST /api/runs/{run_id}/promote`, `GET /api/runs/{run_id}/policy`, `GET /api/runs/{run_id}/evidence/{evidence_id}`, `POST /api/runs/{run_id}/checkpoints`, `POST /api/runs/{run_id}/complete`, `GET /api/adapters` e `GET /api/models/free`, além de `ServerContextUnconfiguredError`, `EvidenceNotFoundError` e `EvidenceIntegrityError`.
  - [ ] Criar `udh/web/routes_knowledge.py` com `GET /api/docs`, `POST /api/docs/read`, `POST /api/docs/read-batch`, `GET /api/skills` e `GET /api/skills/{skill_id}`, mapeando `ProjectDocsError`, `PdfExtractionError` e `SkillCatalogError` em `udh/web/server.py:_handle_ui` com preservação de `reason_code` e `explanation` `ADR-025`.
  - [ ] Atualizar `API_ROUTE_SPECS` em `udh/web/server.py`, evoluir `contracts/udh-api.openapi.json` para `"0.10.0-t1"` (`33` rotas / `36` operações), estender `tests/test_openapi_contract.py` e `tests/test_app_cli.py`, e criar `tests/test_web_core_and_knowledge_api.py` (100% offline).
  - [ ] Executar `scripts/dev.py structure`, suíte focada, suíte complementar (`0` skips em Linux com `UDH_TEST_OPENSPEC` + `UDH_TEST_DISCOVERY_PI=1`) e revisão independente **R2/F-02 `PASS`**.

- [ ] **T2 — Descoberta `DISC-01` (`FE-13`), validação de snapshot OpenSpec (`FE-14`) e OpenAPI `0.10.0-t2` (`C10-02`):**
  - [ ] Redigir e aprovar delta `t2-discovery-and-spec-validation.md` (R2/F-02 documental `PASS` e aprovação humana).
  - [ ] Implementar `DiscoveryFlow.list_sessions` (leitura de `discovery_sessions` sem alterar schema SQLite), guarda portátil para `resource`/`O_DIRECTORY`, `udh/web/routes_discovery.py`, jobs `DISCOVERY_ROUND` / `DISCOVERY_DRAFT` / `DISCOVERY_HANDOFF` (`202 Accepted`), rotas `/api/discovery/sessions*` + `POST /api/specs/validate`, atualizar `contracts/udh-api.openapi.json` (`0.10.0-t2`), escrever testes focados 100% offline e concluir verificação + R2/F-02 `PASS`.

- [ ] **T3 — Planos, DAG, orquestração `F-05`, revisão `F-02` (`FE-14`–`FE-17`) e OpenAPI `0.10.0-t3` (`C10-03`):**
  - [ ] Redigir e aprovar delta `t3-plans-orchestration-and-review.md` (R2/F-02 documental `PASS` e aprovação humana).
  - [ ] Implementar `TicketStore.list_plans` / `CoreService.list_ticket_plans` (sem alterar schema SQLite), `udh/web/routes_planning.py`, configuração confiável de `git_dir` externo no servidor, job `PLAN_RUN_NEXT` (`202 Accepted`), mapeamento explícito de `TicketPlanError`/`ExecutionLoopError`/`SnapshotError`, rotas `/api/plans*` e `/api/runs/{id}/contract|handoff-context|attempts|review-context|reviews|accept`, atualizar `contracts/udh-api.openapi.json` (`0.10.0-t3`), escrever testes focados e concluir verificação + R2/F-02 `PASS`.

- [ ] **T4 — Protected Apps (`FE-18`), Exportação/Modalidades (`FE-19`) e OpenAPI `0.10.0-t4` (`C10-04`):**
  - [ ] Redigir e aprovar delta `t4-protected-apps-and-deliveries.md` (R2/F-02 documental `PASS` e aprovação humana).
  - [ ] Integrar `ProtectedAppManager` (`stop_all()` no `GuidedWebServer.stop()`) e `DeliveryModalityManager` em `udh/web/routes_delivery.py`, proxy isolado `a-<24hex>.localhost:<port>` (`_udh_protected_session`), job `EXPORT_DELIVERY` (`202 Accepted`) sob `exports_root` confiável do servidor, rotas `/api/protected-apps*` e `/api/deliveries*` (incluindo leitura verificada de `GUIDE.md`), atualizar `contracts/udh-api.openapi.json` (`0.10.0-t4`), escrever testes focados e concluir verificação + R2/F-02 `PASS`.

- [ ] **T5 — Dependências e Provision `v13` (`FE-20`) e OpenAPI `0.10.0-t5` (`C10-05`):**
  - [ ] Redigir e aprovar delta `t5-dependencies-and-provision-api.md` (R2/F-02 documental `PASS` e aprovação humana).
  - [ ] Implementar `udh/web/routes_dependencies.py`, jobs `DEPENDENCY_PREPARE` / `DEPENDENCY_BUILD` / `DEPENDENCY_RUN_ARTIFACT` (`202 Accepted`), rotas `/api/runs/{id}/dependencies*` respeitando `expose_package_list` (`beginner` vs `advanced`) e bloqueio `B2.5` de `script-approvals` em modo iniciante, atualizar `contracts/udh-api.openapi.json` (`0.10.0-t5`), escrever testes focados 100% offline e concluir verificação + R2/F-02 `PASS`.

- [ ] **T6 — Fechamento OpenAPI `1.0.0`, regressão completa e integração em `main` (`C10-06`):**
  - [ ] Redigir e aprovar checklist `t6-release-and-verification.md`.
  - [ ] Congelar `contracts/udh-api.openapi.json` em `"version": "1.0.0"` e confirmar `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py runtime` vazio (e `frontend/` não criado).
  - [ ] Executar em Debian 13 nativo: `scripts/dev.py structure`, `scripts/dev.py test` (`0` skips), `scripts/dev.py conformance` (`READY`), `scripts/dev.py pocs` (`4/4` `PASS`) e os `50/50` ATs selados (`v1/v2/v5/v6`, `0` infra).
  - [ ] Concluir revisão independente final **R2/F-02 `PASS`**, gravar `verification-summary.json` (`<= 32 KiB`), sincronizar `STATE.md`, `MEMORY.md`, `openspec/project.md`, `README.md`, `docs/architecture/REPO-STRUCTURE.md` e `docs/frontend/*`, e integrar em `main` após aprovação humana explícita.

## Comandos rápidos de verificação

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```
