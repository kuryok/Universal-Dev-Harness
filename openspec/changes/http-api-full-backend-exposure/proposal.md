# Change 10 — Exposição HTTP Completa dos Fluxos dos Changes 5–8 e Fechamento do Contrato OpenAPI 1.0.0

- **Estado:** **Em execução.** T1–T5 verificadas e fechadas na branch. T5 em `5480f65`, aprovada em 11/12/2026, com OpenAPI `0.10.0-t5` (85/92), 21/21 estrutura, 52/52 focados, 549/549 complementares (0 skips), conformance READY, POCs 4/4, selados 50/50 (714 chamadas, 0 infra, limpeza) e R2/F-02 PASS (0/0/0; full independente final 549/549). Emenda OCI T4 permanece limitada aos dois manifestos aprovados em 11/12. Checklist T6 redigido e revalidado com R2/F-02 documental PASS (0/0/0); Portões Humanos 1 e 2 pendentes. T6 e integração em main não executadas. [Checklist](t6-release-and-verification.md) · [Evidências T5](verification-summary.json)
- **Branch dedicada:** `feat/change10-http-api-full-backend-exposure` (criada a partir de `main` pós-Change 9)
- **Base normativa:** [baseline rastreado](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, `ADR-001`, `ADR-002`, `ADR-004`, `ADR-012`, `ADR-014`, `ADR-018`, `ADR-025`, `ADR-026`, `ADR-028`, `B1.3`, `B1.5`, `B1.7`, `B2.1`–`B2.5`, `B3.4`, `B3.6`, `B3.8`, `B3.9`, `B4.2`, `DISC-01`, `DOC-01/02`, `F-02`, `F-03`, `F-04`, `F-05`, `SKILL-01/02`, `TICKET-01/02`, `DEF-04`), [governança do projeto](../../project.md), [contrato estrutural](../../../docs/architecture/REPO-STRUCTURE.md) e [Change 9](../../../openspec/changes/core-api-hardening-jobs-and-providers/proposal.md).
- **Referências:** [tarefas](tasks.md) · [contrato HTTP auditado](../../../docs/frontend/FRONTEND-API-CONTRACT.md) · [matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md) · [mapa de capacidades](../../../docs/frontend/BACKEND-CAPABILITY-MAP.md) · [contrato OpenAPI atual (`0.10.0-t5`)](../../../contracts/udh-api.openapi.json).

---

## 1. Motivação

Com o [Change 9](../core-api-hardening-jobs-and-providers/proposal.md) integrado em `main` (`14e21e5`/`07f08e9`), o servidor loopback do UDH ([`udh/web/server.py`](../../../udh/web/server.py)) já conta com endurecimento de borda (`B1.7`), `NotFoundError` (`404 RUN_NOT_FOUND`), `GET /api/runs`, `GET /api/doctor`, fila limitada de jobs assíncronos (`202 Accepted`) + feed `GET /api/events?since_seq=N` ([`udh/web/jobs.py`](../../../udh/web/jobs.py)), cofre local de provedores/credenciais `B1.5` ([`udh/execution/providers.py`](../../../udh/execution/providers.py)) e contrato OpenAPI 3.1 `0.9.0` ([`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json), `21` rotas / `24` operações).

Contudo, todas as **11 funcionalidades do Grupo B (`FE-11` a `FE-21`)** implementadas nos Changes 1–8 continuam acessíveis exclusivamente por chamadas Python internas ou CLIs esparsas:

1. **`FE-11` (Ciclo complementar e evidências):** `promote_run_artifact`, consulta de `Policy v2`, leitura íntegra de payload de evidência na `TrustStore`, `record_checkpoint` (`F-03`) e `complete`.
2. **`FE-12` (Saldo de diagnóstico e catálogo gratuito):** seleção determinística de adaptadores conformantes (`ADR-026`) e consulta somente leitura de modelos gratuitos disponíveis (`local_discovery`, `openrouter_free`, `opencode_zen_free`).
3. **`FE-13` e `FE-14` (Descoberta `DISC-01` + OpenSpec):** sessões persistidas em `v9+` (`DiscoveryFlow`) e validação fail-closed de snapshot OpenSpec (`validate_spec_snapshot`) + aprovação de entrada de plano (`approve_ticket_input`).
4. **`FE-15`, `FE-16` e `FE-17` (Planos, DAG, Orquestração `F-05` e Revisão `F-02`):** listagem/snapshot de planos, materialização/reconciliação, runs gerenciados, contratos `B4.2`, handoff `TICKET-02`, execução do próximo passo no DAG (`PlanOrchestrator.run_next`), histórico de tentativas (`ADR-014`), contexto de referência (`docs/` + skills), registro de revisão independente `F-02` e aceite formal.
5. **`FE-18` e `FE-19` (Protected Apps `v11` e Exportação `v12`):** ciclo de vida de aplicativos protegidos persistentes (`B3.8`, incluindo purga de `/data` em 2 etapas e acesso web isolado local) e modalidades de entrega (`protected` vs `exported` `B3.9`, leitura verificada de `GUIDE.md`, marcação e reconciliação de `STALE`).
6. **`FE-20` (Dependências e Provision `v13`):** contrato de build, aprovação de script em modo avançado (`B2.5`), `prepare`, `build`, `run-artifact` e reconciliação `F-03`.
7. **`FE-21` (Documentação e Skills `DOC-01/02`, `SKILL-01/02`):** catálogo e leitura por linha/seção/página de `docs/` (MD/TXT/PDF) e catálogo/leitura verificada por SHA-256 de skills autorizadas, sempre sob `trust_level: "untrusted"`.

Este change é **100% backend + contrato OpenAPI 3.1**: não cria `frontend/` nem altera `bootstrap/slice1/`. Seu objetivo é fechar integralmente a superfície HTTP de todo o backend existente (atingindo a versão **`1.0.0`** de [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json)) antes de iniciar a construção do `frontend/` no Change 11+ em worktree dedicada.

---

## 2. Decisões Arquiteturais e de Segurança (Sujeitas à Aprovação Humana)

1. **Zero caminhos de filesystem vindos de clientes HTTP (Anti-Traversal / Anti-LFI):**
   - Nenhum endpoint HTTP aceita `source_dir`, `workspace`, `git_dir`, `docs_root`, `output_dir`, `protected_data_root`, `cli_path`, `node_dir` ou `skill_path` no corpo JSON ou na query string.
   - Todas as raízes confiáveis do projeto/ambiente são configuradas exclusivamente no servidor (`GuidedWebServer` e flags CLI de `udh web` / `udh.web.server`), com validação anti-symlink e disjunção obrigatória contra `trust_store.root`, `provider_store.root` e `db_path`. O [delta T2](t2-discovery-and-spec-validation.md) propõe aceitar o atalho final do executável OpenSpec no layout npm, com execução pelo alvo canônico verificado.
   - Quando uma raiz necessária não estiver configurada no servidor, o endpoint falha fechado com **HTTP `409`** (`category='FUNCTIONAL_FAILURE'`) e `reason_code` específico: `WORKSPACE_UNCONFIGURED`, `DOCS_ROOT_UNCONFIGURED`, `GIT_DIR_UNCONFIGURED`, `DISCOVERY_UNCONFIGURED`, `EXPORTS_ROOT_UNCONFIGURED` ou `OPENSPEC_CLI_UNCONFIGURED`.

2. **Modularização sob `udh/web/` sem violar o contrato estrutural:**
   - Para evitar transformar [`udh/web/server.py`](../../../udh/web/server.py) (~`1.617` linhas) em um monolito difícil de manter, os novos grupos de rotas são distribuídos em módulos `.py` coesos dentro do subpacote existente `udh/web/`:
     - Em **T1 (`C10-01`)**: `udh/web/routes_core.py` (`FE-11` e saldo `FE-12`) e `udh/web/routes_knowledge.py` (`FE-21`).
     - Nos deltas **T2–T5**: `udh/web/routes_discovery.py` (`T2`), `udh/web/routes_planning.py` (`T3`), `udh/web/routes_delivery.py` (`T4`) e `udh/web/routes_dependencies.py` (`T5`).
   - Preserva integralmente os 4 arquivos de topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e os 9 subpacotes de `udh/`, 100% Python 3 stdlib (`dependencies = []`) e zero arquivos não-`.py` sob `udh/`.

3. **Preservação integral de `Policy v2`, `domain.py`, `bootstrap/slice1/**`, `runtime/*.json` e schema SQLite `v1–v13`:**
   - `udh/core/policy.py` permanece intocada para preservar `policy_v2_sha256()`, mantendo validade de conformances gravadas (`B1.5`).
   - Nenhuma nova versão de schema SQLite (`v14+`) é criada: `DiscoveryFlow.list_sessions` (em `T2`) e `TicketStore.list_plans` (em `T3`) leem exclusivamente as tabelas existentes `discovery_sessions` (`v9+`) e `ticket_plan_heads` (`v5+`).
   - `bootstrap/slice1/**`, selos `v1–v6`, `udh/__main__.py`, `udh/operator.py`, `udh/core/domain.py`, os demais `runtime/*.json` e os 4 documentos protegidos por SHA-256 em [`tests/test_repo_structure.py`](../../../tests/test_repo_structure.py) permanecem intocados. A única exceção aprovada em 11/12/2026 é o re-pin dos manifestos `runtime/opencode-image-manifest.json` e `runtime/provision-image-manifest.json`, detalhado no delta T4.

4. **Operações longas sobre `JobManager` (`202 Accepted` + `GET /api/events`):**
   - Operações de LLM, Podman ou CLI longa executam no [`JobManager`](../../../udh/web/jobs.py) retornando `202 Accepted` e emitindo eventos monotônicos consultáveis via `GET /api/events?since_seq=N`:
     - `T2`: `DISCOVERY_ROUND` (`discover`), `DISCOVERY_DRAFT` (`draft`), `DISCOVERY_HANDOFF` (`handoff`) e `SPEC_VALIDATE` (validação diagnóstica conforme o [delta T2](t2-discovery-and-spec-validation.md)).
     - `T3`: `PLAN_RUN_NEXT` (`plans/{change_id}/run-next`).
     - `T4`: `EXPORT_DELIVERY` (`runs/{run_id}/deliveries/export`) e opt-in `"async": true` em `protected-apps/{app_id}/start` e `restart` (`PROTECTED_APP_START` / `PROTECTED_APP_RESTART`).
     - `T5`: `DEPENDENCY_PREPARE`, `DEPENDENCY_BUILD`, `DEPENDENCY_RUN_ARTIFACT`.
   - Mantém integralmente `B1.7` (`Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`, sem `EventSource`, WebSocket ou cookie em `/api/*`).

5. **Acesso local isolado a Protected Apps em T4 (`a-<24hex>.localhost:<port>`):**
   - Para que a futura UI possa abrir aplicativos protegidos (`B3.8`, `v11`) no navegador sem misturar origens com a UI (`127.0.0.1:<port>`) ou com previews efêmeros (`p-<24hex>.localhost:<port>`), T4 introduzirá roteamento por host dedicado `a-<24hex>.localhost:<port>` (disjunto de `p-<24hex>.localhost`), usando grant one-time obtido via `POST /api/protected-apps/{app_id}/access-grant`, cookie host-only `_udh_protected_session`, bloqueio `B1.7(d)` contra `X-UDH-Token` / `session_token` e endurecimento `harden_preview_response` (já compatível com a diretiva CSP `frame-src http://*.localhost:<port>`).

6. **Verificação 100% offline e mapeamento explícito de exceções `ValueError`:**
   - Todos os testes automatizados operam 100% offline, sem credenciais reais nem rede aberta (usando `provider_connection_factories`, `PackageMediator` contra fixture local, stubs/mocks e Podman rootless offline).
   - Exceções de domínio que herdam de `ValueError` (e não de `CoreError`) — especificamente `TicketPlanError`, `SnapshotError`, `DiscoveryProposalError`, `DiscoverySessionError` e `ExecutionLoopError` — serão mapeadas explicitamente para envelopes `ADR-025` (`400`/`409`) tanto no dispatcher HTTP `_handle_ui` quanto em `JobManager._classify_exception`.

---

## 3. Visão Geral dos Incrementos (`T1–T6`) e Matriz de Cobertura `FE-11`–`FE-21`

> **Regra de processo:** Apenas **T1 (`C10-01`)** possui contrato fechado e lista fechada de arquivos permitidos nesta proposta (Seção 5). Os incrementos **T2–T6** exigem cada qual o seu documento de delta/checklist explícito com revisão documental **R2/F-02 `PASS`** e **aprovação humana** antes de iniciar a respectiva implementação.

| Incremento | Identificador / OpenAPI | Escopo `FE-*` | Principais capacidades e entregas | Delta / Checklist previsto |
|---|---|---|---|---|
| **T1 (`C10-01`)** | `0.10.0-t1` (`33` rotas / `36` ops) | `FE-11`, saldo `FE-12`, `FE-21` | `workspace_dir` e `docs_root` no servidor (`--workspace`, `--docs-root`); `POST /api/runs/{id}/promote`, `GET /api/runs/{id}/policy`, `GET /api/runs/{id}/evidence/{evidence_id}`, `POST /api/runs/{id}/checkpoints`, `POST /api/runs/{id}/complete`; `GET /api/adapters`, `GET /api/models/free`; `GET /api/docs`, `POST /api/docs/read`, `POST /api/docs/read-batch`, `GET /api/skills`, `GET /api/skills/{skill_id}` | Contrato fechado na **Seção 5** desta proposta |
| **T2 (`C10-02`)** | `0.10.0-t2` | `FE-13`, `FE-14` (validação OpenSpec) | `DiscoveryFlow.list_sessions` (leitura de `discovery_sessions` sem alterar schema); `GET/POST /api/discovery/sessions`, `GET /api/discovery/sessions/{session_id}`, `POST .../discover` (`202` `DISCOVERY_ROUND`), `POST .../answers`, `POST .../confirm`, `POST .../draft` (`202` `DISCOVERY_DRAFT`), `POST .../approve`, `POST .../handoff` (`202` `DISCOVERY_HANDOFF`); `POST /api/specs/validate` (`cli_path`/`node_dir` no servidor); guarda portátil para `resource` em `discovery_flow.py` e flags `O_DIRECTORY`/`O_NOFOLLOW` em `spec_handoff.py` | Delta `t2-discovery-and-spec-validation.md` |
| **T3 (`C10-03`)** | `0.10.0-t3` | `FE-14` (`approve-input`), `FE-15`, `FE-16`, `FE-17` | `TicketStore.list_plans` / `CoreService.list_ticket_plans` (leitura de `ticket_plan_heads` sem alterar schema); `POST /api/plans/approve-input`, `GET /api/plans`, `GET /api/plans/{change_id}`, `GET .../head`, `GET .../snapshot`, `POST .../materialize`, `POST .../reconcile`, `POST .../tickets/{ticket_id}/runs`; `GET/POST /api/runs/{id}/contract`, `GET /api/runs/{id}/handoff-context`, `GET /api/runs/{id}/attempts`; `POST /api/plans/{change_id}/run-next` (`202` `PLAN_RUN_NEXT`), `GET /api/plans/{change_id}/integration-run`; `POST /api/runs/{id}/review-context`, `POST /api/runs/{id}/reviews`, `POST /api/runs/{id}/accept` (`git_dir` externo configurado no servidor) | Delta `t3-plans-orchestration-and-review.md` |
| **T4 (`C10-04`)** | `0.10.0-t4` | `FE-18`, `FE-19` | `ProtectedAppManager` integrado ao `GuidedWebServer` (`stop_all()` em `GuidedWebServer.stop()`), `GET/POST /api/protected-apps`, `GET .../{app_id}`, `GET .../events`, `POST .../update`, `.../start`, `.../stop`, `.../restart`, `.../remove`, `.../reinstall`, `.../purge-confirmation`, `.../purge-data`, `POST .../access-grant` + proxy host `a-<24hex>.localhost:<port>` (`_udh_protected_session`); `DeliveryModalityManager` (`GET /api/deliveries`, `GET .../{delivery_id}`, `GET .../events`, `GET .../guide` com verificação `guide_sha256` e `O_NOFOLLOW`, `POST /api/runs/{id}/deliveries/protected`, `POST /api/runs/{id}/deliveries/export` `202` `EXPORT_DELIVERY` sob `exports_root` do servidor, `POST /api/deliveries/{id}/mark-stale`, `POST /api/deliveries/{id}/reconcile-staleness`) | Delta `t4-protected-apps-and-deliveries.md` |
| **T5 (`C10-05`)** | `0.10.0-t5` | `FE-20` | Exposição HTTP de `v13` (`GET /api/runs/{id}/dependencies` respeitando `expose_package_list`, `POST .../contract`, `POST .../script-approvals` bloqueado em `user_mode=beginner` conforme `B2.5`, `POST .../prepare` `202` `DEPENDENCY_PREPARE`, `POST .../build` `202` `DEPENDENCY_BUILD`, `POST .../run-artifact` `202` `DEPENDENCY_RUN_ARTIFACT`, `POST .../reconcile`) usando `git_dir`, `workspace_dir` e `PackageMediator` configurados no servidor | [Delta T5](t5-dependencies-and-provision-api.md), aprovação humana 11/12; candidato `5480f65`, gates e R2/F-02 PASS |
| **T6 (`C10-06`)** | `1.0.0` | Fechamento backend | Congelamento de `contracts/udh-api.openapi.json` em `"version": "1.0.0"`, verificação integral em Debian 13 nativo (`structure`, suíte complementar `0` skips, `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs selados `v1/v2/v5/v6` `0` infra), revisão independente final R2/F-02 `PASS`, registro de `verification-summary.json` (`<= 32 KiB`), sincronização documental e integração em `main` após aprovação humana | [Checklist T6](t6-release-and-verification.md), R2/F-02 documental PASS; dois portões humanos pendentes |

---

## 4. Fora de Escopo e Invariantes de Preservação

### Fora de escopo neste change
- Criação de `frontend/` ou qualquer código React/TypeScript/Node/Vite/npm (planejado para o Change 11+ em worktree dedicada após fechamento do OpenAPI `1.0.0`).
- Novas capacidades de IDE do Grupo C que exigem serviços inexistentes no Core (`FE-23` registro multi-projeto/workspace, `FE-24` explorador/editor de código-fonte, `FE-25` visualizador HTTP de `openspec/` e pedidos `UX-02`, `FE-26` inspeção Git/diff/branches/worktrees e `FE-27` chat contextual com agentes).
- SSE/WebSocket na borda HTTP da UI, provedores pagos, preview não-web (`B3.7`), bridge MCP (`B2.6`), perfil `release` / PRs (`ADR-007`), terceiro agente (`Codex`), `Memorix`, `LLM Judge` consultivo, instalador (`B1.4`), interop `WSL2` (`B1.1b`) e estudo empírico `UX-04`.

### Arquivos e invariantes protegidos (PROIBIDO ALTERAR)
1. **`bootstrap/slice1/**` e selos `v1–v6`:** rigorosamente intocados.
2. **Arquivos protegidos do Core e manifestos OCI:** `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py` e `runtime/*.json` permanecem intocados, exceto os dois manifestos re-pinados pela emenda aprovada em 11/12/2026 (`runtime/opencode-image-manifest.json` e `runtime/provision-image-manifest.json`).
3. **Documentos históricos/baseline:** os 4 arquivos com SHA-256 verificado em [`tests/test_repo_structure.py`](../../../tests/test_repo_structure.py) permanecem intocados.
4. **Fronteiras estruturais ([`REPO-STRUCTURE.md`](../../../docs/architecture/REPO-STRUCTURE.md)):**
   - `udh/` mantém exatamente os 4 arquivos de topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e os 9 subpacotes existentes (zero novos subpacotes na raiz de `udh/`, zero shims, zero arquivos não-`.py` sob `udh/`).
   - Zero dependências externas no Core (`pyproject.toml` com `dependencies = []`; 100% Python 3 stdlib).
   - `frontend/` permanece não criado neste change.
5. **Segurança `B1.7`, `B3.6` e `DEF-04`:** jamais relaxar `Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token` (nunca cookie nem query string em `/api/*`), `Transfer-Encoding`, `DUPLICATE_CHECK_HEADERS`, CSP ou sigilo de segredos/caminhos internos do host.

---

## 5. Contrato Fechado e Critérios Verificáveis de T1 (`C10-01`)

### 5.1 Lista fechada de arquivos permitidos em T1
- **Novos:**
  - `udh/web/routes_core.py` *(endpoints `FE-11` e saldo `FE-12`)*
  - `udh/web/routes_knowledge.py` *(endpoints `FE-21`: `docs/` e skills autorizadas)*
  - `tests/test_web_core_and_knowledge_api.py` *(suíte focada de contratos HTTP, segurança anti-traversal/`DEF-04`/`B1.7`, falhas fechadas e mapeamento de erros de T1)*
- **Modificados:**
  - `udh/execution/providers.py` *(exclusivamente adição do método somente leitura `ProviderCredentialStore.list_free_models`)*
  - `udh/web/server.py` *(configuração confiável de `workspace_dir` e `docs_root`, registro em `API_ROUTE_SPECS`, delegação para `routes_core` e `routes_knowledge`, mapeamento das exceções T1 em `_handle_ui` e flags CLI `--workspace`/`--docs-root` em `udh.web.server:main`)*
  - `udh/app.py` *(flags `--workspace` e `--docs-root` no subcomando `udh web`, repassadas a `GuidedWebServer`)*
  - `contracts/udh-api.openapi.json` *(adição das 12 rotas / 12 operações de T1, totalizando `33` rotas / `36` operações, schemas fechados e versão `"0.10.0-t1"`)*
  - `tests/test_openapi_contract.py` *(atualização da contagem esperada `33` rotas / `36` operações, versão `"0.10.0-t1"`, injeção offline de `opencode_zen_free` em `provider_connection_factories` e validação ao vivo das respostas de T1 contra o OpenAPI)*
  - `tests/test_app_cli.py` *(apenas adições de cobertura para `--workspace` e `--docs-root` em `udh web`; proibido remover ou enfraquecer asserções existentes)*
  - `tests/test_guided_ui.py` *(apenas adições de retrocompatibilidade se necessário; proibido remover ou enfraquecer asserções existentes)*

### 5.2 Configuração confiável de `workspace_dir` e `docs_root` no servidor
- Adicionar parâmetros opcionais em `GuidedWebServer.__init__`:
  - `workspace_dir: str | Path | None = None`
  - `docs_root: str | Path | None = None`
- Adicionar flags opcionais em `udh/app.py` (`web`) e `udh/web/server.py` (`main`):
  - `--workspace` (caminho do diretório de workspace do projeto)
  - `--docs-root` (caminho do diretório `docs/` do projeto)
- Política de caminhos e normalização na CLI vs `GuidedWebServer.__init__`:
  - `GuidedWebServer.__init__` exige que `workspace_dir` e `docs_root` (quando informados) sejam caminhos absolutos sem segmentos `.`/`..` e sem symlinks em nenhum componente do caminho (alinhado a `validate_docs_root`).
  - As CLIs (`udh/app.py` `web` e `udh/web/server.py` `main`) normalizam `--workspace` e `--docs-root` via `os.path.abspath(os.path.expanduser(...))` (sem dereferenciar symlinks) antes de instanciar `GuidedWebServer`, de modo que caminhos com `~` ou relativos passados na CLI funcionem com segurança enquanto symlinks continuam sendo rejeitados na validação.
- Validação fail-closed na inicialização de `GuidedWebServer`:
  - **Disjunção obrigatória para todas as raízes configuradas:** tanto `workspace_dir` quanto `docs_root` devem ser disjuntos bidirecionalmente (`not a.is_relative_to(b) and not b.is_relative_to(a)`) comparando `.resolve()` contra `trust_store.root.resolve()`, `provider_store.root.resolve()` e `core_service.store.path.resolve()` (permitindo que residam como diretórios irmãos sob um mesmo diretório pai, como em testes temporários, e permitindo que `docs_root` resida dentro de `workspace_dir`, ex.: `<workspace>/docs`).
  - **`workspace_dir`:** se informado, nenhum componente até o diretório pode ser symlink ou deixar de ser diretório real (`lstat` / `S_ISDIR`); resolver caminho canônico (`resolve(strict=True)`) e validar a disjunção obrigatória acima. Rejeitar com `CoreError` na inicialização caso viole caminho absoluto, symlink ou disjunção.
  - **`docs_root`:** se informado, validar obrigatoriamente com `udh.knowledge.project_docs.validate_docs_root(docs_root)` (caminho absoluto sem `.`/`..`, anti-symlink em todos os componentes, diretório real) e, em seguida, validar a disjunção obrigatória contra `trust_store.root.resolve()`, `provider_store.root.resolve()` e `core_service.store.path.resolve()`. Caso `validate_docs_root` lance `ProjectDocsError`, converter ou propagar como `CoreError` na inicialização da CLI/servidor.
  - Nenhum endpoint de `routes_core.py` ou `routes_knowledge.py` lê caminhos enviados por cliente HTTP: utilizam exclusivamente `self.app.workspace_dir` e `self.app.docs_root`.

### 5.3 Exceções e mapeamento HTTP em T1

Novas exceções em `udh/web/routes_core.py` (todas subclasses de `CoreError`) e mapeamento em `udh/web/server.py:_handle_ui` (capturadas **antes** de `CoreError`):

| Exceção / Condição | Status HTTP | `reason_code` | `category` (`ADR-025`) | Quando ocorre |
|---|---:|---|---|---|
| `ServerContextUnconfiguredError(CoreError)` | `409` | `exc.reason_code` (`WORKSPACE_UNCONFIGURED` \| `DOCS_ROOT_UNCONFIGURED`) | `FUNCTIONAL_FAILURE` | Endpoint exige `app.workspace_dir` ou `app.docs_root` e o servidor iniciou sem ele |
| `EvidenceNotFoundError(CoreError)` | `404` | `EVIDENCE_NOT_FOUND` | `FUNCTIONAL_FAILURE` | `evidence_id` canônico não pertence a `run.evidence_refs` |
| `EvidenceIntegrityError(CoreError)` | `409` | `EVIDENCE_INTEGRITY_VIOLATION` | `POLICY_VIOLATION` | Evidência adulterada, ausente na `TrustStore` ou fora do padrão confiável exigido para `complete` |
| `ProjectDocsError` / `PdfExtractionError` | `404` / `403` / `409` / `413` / `400` | `exc.reason_code` (preservado) | `exc.category` (`POLICY_VIOLATION`) | Ver tabela de mapeamento de `DOC_*` / `PDF_*` abaixo; preserva `exc.explanation` original |
| `SkillCatalogError` | `404` / `403` / `409` / `501` / `400` | `exc.reason_code` (preservado) | `POLICY_VIOLATION` | Ver tabela de mapeamento de `SKILL_*` abaixo |

Mapeamento fechado por `reason_code` (preservando códigos originais):
- **`ProjectDocsError` / `PdfExtractionError`:**
  - `404`: `DOC_NOT_FOUND`, `DOC_SECTION_NOT_FOUND`
  - `403`: `DOC_SYMLINK_FORBIDDEN`, `DOC_PATH_TRAVERSAL_FORBIDDEN`, `DOC_HIDDEN_PATH_FORBIDDEN`, `PDF_ENCRYPTED_FORBIDDEN`
  - `409`: `DOC_CONCURRENT_MODIFICATION`
  - `413`: `DOC_SIZE_LIMIT_EXCEEDED`, `DOC_BUDGET_EXCEEDED`, `PDF_EXTRACTION_LIMIT_EXCEEDED`
  - `400`: demais códigos de `ProjectDocsError` / `PdfExtractionError` (`INVALID_DOC_QUERY`, `INVALID_DOC_PATH`, `DOC_LINE_RANGE_INVALID`, `DOC_PAGE_RANGE_INVALID`, `UNSUPPORTED_DOC_FORMAT`, `UNREADABLE_DOC_CONTENT`, `DOC_DEPTH_EXCEEDED`, `DOC_SCAN_LIMIT_EXCEEDED`, `DOC_QUERY_LIMIT_EXCEEDED`, `DUPLICATE_DOC_QUERY`, etc.)
- **`SkillCatalogError`:**
  - `404`: `SKILL_NOT_ALLOWLISTED`, `SKILL_NOT_FOUND`
  - `403`: `SKILL_SYMLINK_FORBIDDEN`, `SKILL_HASH_MISMATCH`
  - `409`: `SKILL_NOT_ELIGIBLE`, `SKILL_CONCURRENT_MODIFICATION`
  - `501`: `SKILL_PLATFORM_UNSUPPORTED`
  - `400`: demais códigos (`INVALID_SKILL_SELECTION`, `INVALID_SKILL_PATH`, `SKILL_NOT_REGULAR_FILE`, `SKILL_SIZE_LIMIT_EXCEEDED`, `SKILL_INVALID_UTF8`, `SKILL_UNREADABLE`)
- Sempre que `ProjectDocsError` ou `PdfExtractionError` já possuir `.explanation` válido (`ADR-025`), o servidor envia `{error: str(exc), reason_code: exc.reason_code, explanation: dict(exc.explanation)}` diretamente sem perder o detalhamento original.

### 5.4 Especificação detalhada dos 12 endpoints T1 (`C10-01`)

Todos exigem `Host: 127.0.0.1:<port>`, `Origin`/`Sec-Fetch-Site` válidos (`B1.7`), `X-UDH-Token` válido, query string vazia quando não listada (`_parse_strict_query`), corpo JSON sem chaves duplicadas e chaves fechadas (`_require_closed_keys`).

1. **`POST /api/runs/{run_id}/promote`** (`RUN_EXTRA_ACTION_RE`, `FE-11`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'request_id', 'stack_profile', 'commit_sha'}` (`request_id` obrigatório; `stack_profile` opcional, padrão `'python3-stdlib-web-v1'`; `commit_sha` opcional `str | None`).
   - **Comportamento:** exige `app.workspace_dir` configurado (`409 WORKSPACE_UNCONFIGURED` se `None`); valida previamente `request_id` (`require_text`), `stack_profile` (`str` não vazio) e `commit_sha` (`str | None`) antes de chamar `app.core_service.promote_run_artifact(run_id, request_id, app.workspace_dir, trust_store=app.trust_store, stack_profile=..., commit_sha=...)`. Caso `TrustStoreError` ocorra durante a varredura/promoção, sanitizar `str(app.workspace_dir)` e `str(app.trust_store.root)` na mensagem de erro (`DEF-04`) para nunca expor caminhos absolutos do host.
   - **Resposta `200 OK`:** `{'artifact_manifest': dict, 'evidence': dict, 'report': dict}` — **omitir `evidence_path` absoluto do host** (higienização `DEF-04`, pois `evidence['summary_ref']` já carrega o caminho relativo protegido na `TrustStore`).
   - **Erros:** `400`, `401`, `403`, `404 RUN_NOT_FOUND`, `405`, `409` (`WORKSPACE_UNCONFIGURED`, `STATE_CONFLICT`).

2. **`GET /api/runs/{run_id}/policy`** (`FE-11`):
   - **Query fechada:** `{'action', 'adapter'}` (`action` obrigatório em `('READ_RUN', 'TRANSITION_RUN', 'EXECUTE_AGENT', 'ACCEPT_ARTIFACT', 'DELIVER_ARTIFACT')`; `adapter` opcional em `('pi', 'opencode')`, padrão `'pi'`; query inválida → `400 INVALID_QUERY`).
   - **Comportamento:** quando `action == 'EXECUTE_AGENT'`, delega a `app.core_service.authorize_agent_execution(run_id, store_dir=app.trust_store.root, adapter=adapter, env_probes=app.doctor_env_probes)`; nos demais casos, delega a `app.core_service.policy(run_id, action, adapter=adapter)`. Mantém [`udh/core/policy.py`](../../../udh/core/policy.py) intocada.
   - **Resposta `200 OK`:** `{'policy': <dict retornado por evaluate/policy>}`.
   - **Erros:** `400 INVALID_QUERY` / `CORE_CONTRACT_ERROR`, `401`, `403`, `404 RUN_NOT_FOUND`, `405`.

3. **`GET /api/runs/{run_id}/evidence/{evidence_id}`** (`FE-11`):
   - **Rota regex:** `^/api/runs/([0-9a-f-]{36})/evidence/([0-9a-f-]{36})$` (ambos validados com `require_canonical_uuid` → `400` se malformados).
   - **Query:** vazia.
   - **Comportamento:** carrega `run = app.core_service.show(run_id)` (`404 RUN_NOT_FOUND` se inexistente); localiza `ev` em `run.evidence_refs` (`404 EVIDENCE_NOT_FOUND` se ausente); lê e verifica assinatura/hash na `TrustStore` via `app.trust_store.read_evidence(run.run_id, ev.request_id, ev.summary_ref, ev.evidence_sha256)`. Se `TrustStoreError` ocorrer por arquivo ausente/adulterado/hash divergente, levanta `EvidenceIntegrityError` (`409 EVIDENCE_INTEGRITY_VIOLATION`).
   - **Resposta `200 OK`:** `{'evidence_ref': ev.to_dict(), 'payload': <dict JSON verificado>}`.
   - **Erros:** `400`, `401`, `403`, `404` (`RUN_NOT_FOUND`, `EVIDENCE_NOT_FOUND`), `405`, `409 EVIDENCE_INTEGRITY_VIOLATION`.

4. **`POST /api/runs/{run_id}/checkpoints`** (`FE-11`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'request_id', 'last_confirmed_step', 'base_commit_sha', 'head_commit_sha', 'worktree_snapshot_sha256', 'evidence_hashes', 'external_idempotency_keys', 'unknown_pendencies'}` (`expected_revision`, `request_id` e `last_confirmed_step` obrigatórios).
   - **Comportamento:** delega a `app.core_service.record_checkpoint(...)`.
   - **Resposta `200 OK`:** `{'checkpoint': <dict retornado por record_checkpoint>}`.
   - **Erros:** `400`, `401`, `403`, `404 RUN_NOT_FOUND`, `405`, `409 STATE_CONFLICT`.

5. **`POST /api/runs/{run_id}/complete`** (`FE-11`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'request_id', 'evidence_id'}` (todos obrigatórios).
   - **Comportamento:** valida `expected_revision` (inteiro exato `>= 0`), `request_id` e `evidence_id` (UUID canônico). Carrega `run = app.core_service.show(run_id)`. Quando `run.state == 'IN_PROGRESS'`, exige antes da transição que `evidence_id` exista em `run.evidence_refs` (levantando `ConflictError` → `409 STATE_CONFLICT` se ausente) e que `CoreService._verify_trusted_evidence_file(app.trust_store, ev)` retorne um payload válido (garantindo `collector_route == 'TRUSTED_EXECUTOR'` e arquivo físico íntegro na `TrustStore` — falhando fechado com `409 EVIDENCE_INTEGRITY_VIOLATION` se o arquivo foi adulterado/ausente ou com `409 STATE_CONFLICT` se o `collector_route` não for confiável). Quando `run.state != 'IN_PROGRESS'` (incluindo replay idempotente quando já `DONE`), delega diretamente a `app.core_service.complete(run_id, expected_revision, request_id, evidence_id, actor_route='TRUSTED_EXECUTOR')`.
   - **Resposta `200 OK`:** `{'completion': <dict COMPLETE_RUN>, 'run': <Run.to_dict() atualizado>}`.
   - **Erros:** `400`, `401`, `403`, `404 RUN_NOT_FOUND`, `405`, `409` (`STATE_CONFLICT`, `EVIDENCE_INTEGRITY_VIOLATION`).

6. **`GET /api/adapters`** (`FE-12`):
   - **Query fechada:** `{'preferred'}` (opcional; quando fornecido deve estar em `('pi', 'opencode')`, senão `400 INVALID_QUERY`).
   - **Comportamento:** executa `doctor_raw = app.core_service.doctor(db_path=self._effective_db_path(), store_dir=app.trust_store.root, env_probes=app.doctor_env_probes, provider_store=(app.provider_store if app.provider_store.has_vault_on_disk() else None))` (somente leitura, sem `--conformance`); lê `runtime_components` e `conformant_adapters`. **Guarda fail-closed (`ADR-026`):** se `doctor_raw['overall_status'] == 'NOT_READY'`, não chama `select_adapter` e retorna `selected_adapter: None` e `selection_error: {'reason_code': 'NO_CONFORMANT_ADAPTER', 'message': 'Preflight retornou NOT_READY; seleção de adaptador bloqueada (fail-closed).'}`; caso contrário (`READY` ou `READY_WITH_LIMITS`), chama `select_adapter(conformant, preference_order=CANONICAL_ADAPTER_ORDER, requested=preferred)` capturando `HandoffError` para devolver `selected_adapter: None` e `selection_error: {'reason_code': exc.reason_code, 'message': str(exc)}` sem falhar a consulta de catálogo.
   - **Resposta `200 OK`:** `{'overall_status': str, 'canonical_order': list[str], 'conformant_adapters': list[str], 'adapters': list[dict], 'selected_adapter': dict | None, 'selection_error': dict | None}` *(cada item em `adapters` segue o formato fechado `{'adapter': str, 'conformant': bool, 'preferred_default': bool, 'conformance_details': dict}`, com `preferred_default: bool` verdadeiro para `CANONICAL_ADAPTER_ORDER[0]` e `conformance_details` igual ao dicionário da entrada em `runtime_components.details.adapters[name]` ou `{}` quando ausente)*.
   - **Erros:** `400 INVALID_QUERY`, `401`, `403`, `405`.

7. **`GET /api/models/free`** (`FE-12`):
   - **Query fechada:** `{'provider'}` (opcional; padrão `'opencode_zen_free'`; enum fechado `VALID_PROVIDER_IDS = ('local_discovery', 'openrouter_free', 'opencode_zen_free')`; fora do enum → `400 INVALID_QUERY`).
   - **Comportamento:** adiciona em `ProviderCredentialStore` (`udh/execution/providers.py`) o método **somente leitura** `list_free_models(self, provider_id: str, *, connection_factory=None, timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS) -> dict`:
     - **Não** grava nem altera o arquivo `providers.v1.json` no disco (diferente de `test_provider`, que atualiza `last_tested_at`).
     - Lê o cofre se existir (falhando fechado com `ProviderVaultError` `403`/`409` se o cofre estiver corrompido ou com permissões/symlink inválidos).
     - Se o provedor estiver configurado com `enabled=False`, retorna `ok=False, reason_code='PROVIDER_DISABLED', models=[], models_count=0, explanation=_diagnostic_explanation('PROVIDER_DISABLED', ...)`.
     - Para `opencode_zen_free`: se não configurado ou em `auth_mode='public'`, usa `OPENCODE_ZEN_PUBLIC_TOKEN`; se `auth_mode='api_key'`, exige `api_key` configurada (`ok=False, reason_code='PROVIDER_SECRET_MISSING', models=[], models_count=0, explanation=_diagnostic_explanation(...)` se ausente).
     - Para `local_discovery`: usa a porta configurada ou `DEFAULT_LOCAL_DISCOVERY_PORT` (`11434`).
     - Para `openrouter_free`: se não configurado ou sem `api_key`, retorna `ok=False, reason_code='PROVIDER_NOT_CONFIGURED'` (ou `'PROVIDER_SECRET_MISSING'`), `models=[], models_count=0` e cartão `ADR-025` em `explanation`, sem chamada externa.
     - Reaproveita `_query_models_catalog` com limite de tempo (`<= 10.0s`), limite de payload (`4 MiB`), `SecretWindowScanner` (`SECRET_ECHO_BLOCKED`) e filtro estrito de preço zero (`:free` / `-free`); retorna a lista ordenada completa de modelos gratuitos verificados (`models_count == len(models)`).
     - Em sucesso (`ok=True`): `reason_code='PROVIDER_READY'` e `explanation=None`; em falha (`ok=False`): `reason_code` do erro de provedor e `explanation` cartão `ADR-025` via `_diagnostic_explanation(...)`.
     - Passa `connection_factory=app.provider_connection_factories.get(provider_id)`.
   - **Resposta `200 OK`:** `{'provider_id': str, 'ok': bool, 'reason_code': str, 'models': list[str], 'models_count': int, 'explanation': dict | None}` *(nunca inclui segredo `DEF-04`)*.
   - **Erros:** `400 INVALID_QUERY`, `401`, `403`, `405`, `409 PROVIDER_VAULT_CORRUPT`.

8. **`GET /api/docs`** (`FE-21`):
   - **Query:** vazia.
   - **Comportamento:** exige `app.docs_root` configurado (`409 DOCS_ROOT_UNCONFIGURED` se `None`); delega a `list_project_docs(app.docs_root)`.
   - **Resposta `200 OK`:** `{'docs': [entry.to_dict() ...], 'trust_boundary': dict(DOC_TRUST_BOUNDARY)}`.
   - **Erros:** `400`, `401`, `403`, `405`, `409 DOCS_ROOT_UNCONFIGURED`, `413`.

9. **`POST /api/docs/read`** (`FE-21`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'rel_path', 'line_start', 'line_end', 'section', 'page_start', 'page_end'}` (`rel_path` obrigatório `str`; `line_start` padrão `1`; `line_end`, `section`, `page_start`, `page_end` opcionais com validação estrita de tipo antes de chamar o leitor: `int` rejeitando `bool`).
   - **Comportamento:** exige `app.docs_root` configurado (`409 DOCS_ROOT_UNCONFIGURED`); delega a `read_project_doc(...)`.
   - **Resposta `200 OK`:** `{'excerpt': excerpt.to_dict()}` *(preserva `sha256` e `trust_boundary: {'trust_level': 'untrusted', ...}`)*.
   - **Erros:** `400`, `401`, `403`, `404` (`DOC_NOT_FOUND`, `DOC_SECTION_NOT_FOUND`), `405`, `409` (`DOCS_ROOT_UNCONFIGURED`, `DOC_CONCURRENT_MODIFICATION`), `413`.

10. **`POST /api/docs/read-batch`** (`FE-21`):
    - **Query:** vazia.
    - **Corpo JSON fechado:** `{'queries'}` (`list` não vazia de objetos JSON, cada um com chaves fechadas `{'rel_path', 'line_start', 'line_end', 'section', 'page_start', 'page_end'}`).
    - **Comportamento:** exige `app.docs_root` configurado (`409 DOCS_ROOT_UNCONFIGURED`); constrói `DocReadQuery(...)` por item (validando `type(...) is int` para inteiros) e delega a `read_project_docs_batch(app.docs_root, queries)`.
    - **Resposta `200 OK`:** `batch.to_dict()` (`{'excerpts': [...], 'total_chars': int, 'trust_boundary': dict(DOC_TRUST_BOUNDARY)}`).
    - **Erros:** mesmos de `/api/docs/read`.

11. **`GET /api/skills`** (`FE-21`):
    - **Query fechada:** `{'phase', 'stack_profile'}` (`phase` obrigatório em `('DISCOVER', 'SPEC', 'PLAN', 'REVIEW')`; `stack_profile` opcional).
    - **Comportamento:** delega a `select_skills(phase=phase, stack_profile=stack_profile)`.
    - **Resposta `200 OK`:** `{'phase': phase, 'stack_profile': stack_profile, 'skills': [ {'skill_id': str, 'relative_path': str, 'sha256': str, 'phases': list[str], 'stack_profiles': list[str] | None, 'reference_pins': [{'relative_path': str, 'sha256': str}]} ... ], 'trust_boundary': dict(_TRUST_BOUNDARY)}`.
    - **Erros:** `400` (`INVALID_QUERY`, `INVALID_SKILL_SELECTION`), `401`, `403`, `405`.

12. **`GET /api/skills/{skill_id}`** (`FE-21`):
    - **Rota regex:** `^/api/skills/([a-z0-9][a-z0-9-]{0,63})$` (fora do padrão → `404 NOT_FOUND`).
    - **Query fechada:** `{'phase', 'stack_profile'}` (`phase` obrigatório; `stack_profile` opcional).
    - **Comportamento:** delega a `load_skill(skill_id, phase=phase, stack_profile=stack_profile)`.
    - **Resposta `200 OK`:** `{'skill': {skill_id, relative_path, sha256, size_bytes, text, trust_boundary, references: [{relative_path, sha256, size_bytes, text, trust_boundary} ...]}}`.
    - **Erros:** `400`, `401`, `403` (`SKILL_SYMLINK_FORBIDDEN`, `SKILL_HASH_MISMATCH`), `404` (`SKILL_NOT_ALLOWLISTED`, `SKILL_NOT_FOUND`, `NOT_FOUND`), `405`, `409` (`SKILL_NOT_ELIGIBLE`, `SKILL_CONCURRENT_MODIFICATION`), `501 SKILL_PLATFORM_UNSUPPORTED`.

### 5.5 Critérios verificáveis de T1 (`C10-01`)
1. `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → `>= 18` testes (`100%` `PASS`, `0` falhas).
2. `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests/test_web_core_and_knowledge_api.py tests/test_openapi_contract.py tests/test_web_api_hardening.py tests/test_web_jobs.py tests/test_providers_and_credentials.py tests/test_guided_ui.py tests/test_app_cli.py` → `100%` `PASS` (`0` skips em Linux).
3. `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp UDH_TEST_OPENSPEC=<caminho-openspec> UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test` → `100%` `PASS` com `0` skips.
4. `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py runtime` vazio e `frontend/` ausente.
5. Revisão independente de código **R2/F-02 `PASS`** em subagente/sessão limpa sobre o commit candidato de T1.
