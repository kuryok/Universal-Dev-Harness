# UDH — Mapa de Capacidades do Backend (`BACKEND-CAPABILITY-MAP.md`)

> **Atualização de governança — 14/12/2026:** o [Change 11](../../openspec/changes/frontend-guided-shell-v1/proposal.md) implementou a T1: saúde do ambiente, lista paginada e detalhe de execuções, por três GETs aprovados. Stack e versões da T1 estão aprovadas no seu delta; bibliotecas e superfícies adicionais desta análise continuam propostas. Portão 2 aprovado e integração/publicação em main comprovadas em 14/12/2026 após gates atuais e revisão independente PASS. Estado operacional em [STATE](../../STATE.md); evidências atuais e ferramentas no [change de engenharia](../../openspec/changes/frontend-engineering-environment/proposal.md). As análises e contagens históricas abaixo não são inventário atual nem requisitos adicionais.


> **Natureza deste documento:** Auditoria técnica rastreável do estado real do backend do Universal Dev Harness (UDH), preparada como base documental preliminar para o projeto de um frontend de IDE agêntica local-first. Este documento **não substitui** o [baseline normativo](../architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md), nem os changes aprovados sob `openspec/`, nem aprova requisitos ou decisões arquiteturais novas. *(Nota: os caminhos de módulos `udh/*.py` neste snapshot foram realinhados aos subpacotes canônicos de `udh-domain-modularization`.)*

> **Reconciliação T6 (12/12/2026):** contrato vigente [OpenAPI 1.0.0](../../contracts/udh-api.openapi.json), 85 rotas / 92 operações, candidato `bbee896`, integrado em main pelo fast-forward `e654da2`, após Portão 2 aprovado em 12/12/2026. Inventários e números de linha da auditoria original abaixo são históricos; os acessos HTTP das capacidades foram reconciliados com Changes 9–10. T1 implementada no Change 11; consultar a atualização de governança acima. Evidências atuais no [resumo T6](../../openspec/changes/http-api-full-backend-exposure/verification-summary.json).

## 1. Metadados e Escopo da Auditoria

| Campo | Valor verificado |
|---|---|
| **Commit de referência original** | `01e912393c306e4a5d368040b5792959acbcf1ef` (`01e9123` — `docs(change8): fechar aceite selado e revisao independente`) |
| **Reconciliação pós-`01e9123`** | Reconciliado em `08/12/2026` contra `main` (`95e4a24`: `e2e-integration-fixes` `b5446b9`, Fases A/B `bfd6f0f`/`c8ef041`, Gateway/OpenCode `5b95425`) e Change 9 ([`core-api-hardening-jobs-and-providers`](../../openspec/changes/core-api-hardening-jobs-and-providers/proposal.md)) |
| **Branch na reconciliação T6** | `main`, Change 10 integrado em `e654da2`; candidato T6 `bbee896` |
| **Integração comprovada** | Change 10 em main (`e654da2`), Portão 2 aprovado em 12/12/2026 |
| **Tags anotadas presentes** | `v0.5-change5-discover-plan-tickets`, `v0.6-change6-execution-loop-and-protected-delivery`, `v0.7-change7-provision-profile-and-external-dependencies` *(observação: não existe tag `v0.8-*` para o Change 8)* |
| **Trabalhos locais na auditoria original (registro histórico)** | Arquivo não rastreado `security-best-practices-corrigido.zip` na raiz (mantido em custódia do Change 8) e `stash@{0}` (`On feat/change8-docs-and-authorized-skills: change8: backup local antes da sincronizacao`) |
| **Estado efetivo do Change 8** | Integrado em `main` (`01e9123`, candidato `efe6472`): `406/406` testes complementares sem skips, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` ATs selados `v1–v6` `PASS` e revisão R2/F-02 `PASS` em Debian/WSL2; consulta documental sem skills validada também em Windows nativo (`openspec/changes/docs-and-authorized-skills/verification-summary.json`) |
| **Inventário de código auditado** | `47` módulos `.py` sob `udh/` (`34.251` linhas), `4` scripts `.py` (`2.102` linhas) + `bridge.mjs` + `4` manifestos OCI sob `runtime/`, `43` arquivos sob `tests/` (`406` métodos `test_*`) |
| **Restrição estrutural do Core** | 100% biblioteca padrão Python 3 (`stdlib`); somente arquivos `.py` sob `udh/`; autoridade exclusiva e determinística do Core sobre estados, políticas, gates e evidências |

### Taxonomia de Classificação Utilizada

Cada capacidade auditada recebe exatamente um estado explícito:

- **`IMPLEMENTED_VERIFIED`**: Implementada em código real **e** comprovada por evidência de execução real no runtime/perfil aplicável (ex.: testes integrados/live em Podman/SQLite/Ollama/OpenCode Zen registrados em `openspec/changes/*/verification-summary.json` ou execuções verificadas nesta auditoria).
- **`IMPLEMENTED_UNVERIFIED`**: Implementada em código real, porém coberta apenas por testes simulados/stubs, ou não verificada no ambiente-alvo (ex.: Windows nativo, egress público PyPI, ou fluxo que não tem evidência integrada ponta a ponta).
- **`PARTIAL`**: Implementação incompleta, restrita a um subconjunto de casos, com acoplamento quebrado entre camadas (ex.: serviço interno existe, mas endpoint HTTP falha ou omite parâmetro obrigatório) ou com cobertura parcial dos requisitos do baseline.
- **`PLANNED`**: Prevista explicitamente no baseline normativo/ADRs ou marcada como próximo incremento em `AGENTS.md`/`STATE.md`/`openspec/project.md`, sem código implementado.
- **`NOT_IMPLEMENTED`**: Ausente no código-fonte atual (incluindo capacidades típicas de IDE agêntica não presentes no backend).
- **`UNKNOWN`**: Evidência insuficiente para confirmar comportamento real no ambiente atual.

---

## 2. Arquitetura Real do Backend Existente

O backend atual do UDH é um **monólito modular local-first** em Python 3 puro (`stdlib`), sem framework web de terceiros, sem ORM e sem fila assíncrona distribuída. A autoridade determinística concentra-se em `udh/`, dividida em camadas por responsabilidade:

1. **Domínio, Ledger e Transições (`udh/core/domain.py`, `udh/core/transitions.py`, `udh/core/migrations.py`, `udh/core/store.py`)**: máquina de estados de `Run`, banco SQLite transacional (`v1` a `v13`, 22 tabelas no estado atual), otimismo por `revision` e idempotência por `request_id`.
2. **Fachada de Casos de Uso (`udh/core/service.py`)**: classe `CoreService` (`49` métodos públicos), ponto de entrada programático unificado sobre `SQLiteStore`, política, descoberta, planos/tickets, entregas e dependências.
3. **Políticas e Explicabilidade (`udh/core/policy.py`, `udh/dependencies/dependency_policy.py`, `udh/core/explanations.py`)**: avaliação determinística sem I/O (`Policy v1/v2` e política de dependências `B2.4/B2.5`) e tradução em 4 campos obrigatórios (`ADR-025`).
4. **TrustStore e Isolamento OCI (`udh/core/trust_store.py`, `udh/execution/runtime.py`, `runtime/*`)**: armazenamento protegido fora do workspace (ATs selados, artefatos promovidos imutáveis, evidências, conformance, CAS de wheels e projeções) e orquestração rootless Podman em 4 imagens imutáveis por digest (`pi`, `opencode`, `artifact`, `provision`).
5. **Execução Agêntica, Gateway e Handoff (`udh/execution/gateway.py`, `udh/adapters/*`, `udh/execution/handoff.py`, `udh/execution/execution_loop.py`, `udh/planning/plan_orchestrator.py`)**: gateway de inferência UDS com `SO_PEERCRED`, adaptadores `Pi 1.2.0` e `OpenCode 1.18.35`, seleção determinística `ADR-026`, `git_dir` externo `F-03`, loop limitado `ADR-014` e orquestração do DAG até `F-05`.
6. **Descoberta, Spec e Planejamento (`udh/discovery/*.py`, `udh/discovery/spec_handoff.py`, `udh/planning/ticket_*.py`)**: descoberta estruturada de até 3 rodadas, validação de snapshots OpenSpec, validação/materialização de DAG de tickets, contratos `B4.2` e aceites `F-02`/`F-04`.
7. **Verificação, Preview e Entrega (`udh/execution/executor.py`, `udh/delivery/smoke.py`, `udh/delivery/preview.py`, `udh/delivery/protected_app.py`, `udh/delivery/export_delivery.py`)**: runner `F-04` isolado (`PR_SET_DUMPABLE=0`), smoke `B3.4`, preview isolado `B3.6` (`p-<24hex>.localhost` + UDS), apps protegidos `B3.8` (`v11`) e exportação verificada `B3.9` + `GUIDE.md` + staleness (`v12`).
8. **Dependências Externas e Referências (`udh/dependencies/package_mediator.py`, `udh/dependencies/provision.py`, `udh/dependencies/package_store.py`, `udh/dependencies/dependency_workflow.py`, `udh/knowledge/project_docs.py`, `udh/knowledge/pdf_extract.py`, `udh/knowledge/skill_catalog.py`, `udh/knowledge/reference_context.py`)**: mediador somente leitura via UDS, worker declarativo `provision`, consumo offline `UDHBUILD1`, leitura segura de `docs/` (MD/TXT/PDF) e catálogo de skills autorizadas com pinning SHA-256.
9. **Superfície HTTP Loopback (`udh/web/server.py`, `udh/web/ui.py`)**: servidor `BaseHTTPRequestHandler` + `ThreadingMixIn` em `127.0.0.1:<port>` expondo **apenas 12 endpoints `/api/*`**, 3 assets estáticos e 2 rotas no host de preview.

```mermaid
flowchart TD
    Browser["Browser Local (127.0.0.1:port / p-id.localhost:port)"]
    Web["udh/web/server.py (GuidedWebServer: 12 rotas /api/* + proxy preview)"]
    CLI["CLIs Python (udh.__main__, lifecycle, operator, discovery_flow, poc, web)"]
    Core["udh/core/service.py (CoreService) + Serviços Internos"]
    Store["SQLiteStore (v1-v13, 22 tabelas)"]
    Trust["TrustStore (ATs selados, Artefatos, Evidências, CAS)"]
    Runtime["RuntimeManager (Podman rootless --network=none)"]
    Gateway["InferenceGateway (UDS + SO_PEERCRED)"]
    Mediator["PackageMediator (UDS RO -> HTTPS allowlist)"]
    Docs["ProjectDocs / PdfExtract / SkillCatalog (fs local)"]

    Browser -->|"HTTP + X-UDH-Token / Cookie Preview"| Web
    Web -->|"Subconjunto mínimo (runs, verify, smoke, deliver, preview)"| Core
    CLI -->|"Acesso direto local"| Core
    Core --> Store
    Core --> Trust
    Core --> Runtime
    Core --> Gateway
    Core --> Mediator
    Core --> Docs
    Runtime -->|"dev-pi / dev-opencode"| Gateway
    Runtime -->|"provision worker"| Mediator
    Runtime -->|"artifact (AT/Smoke/Preview/Protected)"| Trust
```

---

## 3. Mapa Completo de Módulos e Responsabilidades

### 3.1 Pacote `udh/` (47 módulos, 34.251 linhas)

| Módulo | Linhas | Responsabilidade | Símbolos Públicos Principais | Acesso Atual |
|---|---:|---|---|---|
| `udh/__init__.py` | 1 | Marcador de pacote do Core | — | Interno |
| `udh/__main__.py` | 105 | CLI técnica: `init`, `create`, `show`, `policy`, `doctor` | `Parser`, `parser`, `main` | CLI |
| `udh/core/domain.py` | 523 | Tipos imutáveis, invariantes e validadores (`v1–v4`) | `CoreError`, `Run`, `Transition`, `Event`, `EvidenceRef`, `Checkpoint`, `require_*`, `strict_json_loads` | Interno |
| `udh/core/transitions.py` | 307 | Regras puras de transição, replay e `operator_context_valid` | `ConflictError`, `AuthorizationError`, `*Request` (8 dataclasses) | Interno |
| `udh/core/migrations.py` | 1.255 | DDL e migrações explícitas `v2`–`v13` + checagens de integridade | `init_v4`, `validate_schema_v4..v13`, `migrate`..`migrate_v13`, `check_*_integrity` | Interno / CLI (`lifecycle`, `operator`) |
| `udh/core/store.py` | 971 | Persistência transacional SQLite (`O(1)` em leituras por run) | `SQLiteStore` (`initialize`, `create`, `get`, `list_runs`, `deep_check`, `start_v4`, `block_v4`, `unblock_v4`, `record_evidence_v4`, `complete_v4`, `record_checkpoint_v4`, `migrate_v*`) | Interno |
| `udh/core/service.py` | 898 | Fachada de casos de uso do Core (49 métodos) | `CoreService` | Interno / HTTP parcial / CLI |
| `udh/core/policy.py` | 208 | Política determinística `v1` (`v1–v3`) e `v2` (`v4+`) sem I/O | `POLICY_VERSION`, `POLICY_VERSION_V2`, `policy_v2_sha256`, `evaluate` | Interno / CLI |
| `udh/core/explanations.py` | 214 | Tradução determinística ADR-025 (4 campos obrigatórios) | `make_explanation`, `explain_doctor_report`, `explain_run_block`, `explain_delivery_block`, `explain_action_error` | Interno / HTTP |
| `udh/execution/doctor.py` | 698 | Preflight `B1.3/B1.5`, integridade profunda e `--conformance` | `CANONICAL_ADAPTER_ORDER`, `run_doctor` | CLI / HTTP parcial |
| `udh/core/lifecycle.py` | 158 | CLI autoritativa do ciclo de vida `v4` | `parser`, `main` | CLI |
| `udh/operator.py` | 65 | CLI administrativa v2/v3 (requer `operator_context_valid`) | `main` | CLI |
| `udh/core/trust_store.py` | 850 | Store oficial fora do workspace (ATs, artefatos, evidências, CAS) | `TrustStore`, `TrustStoreError`, `TamperingError`, `default_store_dir`, `dependency_inventory` | Interno |
| `udh/execution/runtime.py` | 2.346 | Runtime Manager Podman rootless (`developer`, `artifact`, `provision`) | `RuntimeManager`, `ArtifactPreviewProcess`, `BindMount`, `ResourceLimits`, `ContainerResult`, `load_*_manifest`, `read_dependency_build` | Interno |
| `udh/execution/gateway.py` | 1.297 | Gateway de inferência UDS + `SO_PEERCRED` (`stub`, `local`, `openrouter_free`, `opencode_zen_free`) | `InferenceGateway`, `GatewayConfig`, `SecretWindowScanner`, `list_opencode_zen_free_models`, `verify_*_free_model`, `build_openrouter_payload` | Interno |
| `udh/adapters/__init__.py` | 30 | Contrato declarativo de adaptadores | `AdapterCapabilities`, `AgentExecutionResult` | Interno |
| `udh/adapters/pi.py` | 373 | Adaptador Pi 1.2.0 em imagem OCI dedicada + parser JSONL | `PiAdapter`, `PI_CAPABILITIES`, `parse_pi_jsonl` | Interno |
| `udh/adapters/opencode.py` | 542 | Adaptador OpenCode 1.18.35 + E3 honesto + allowlist de ferramentas | `OpenCodeAdapter`, `OPENCODE_CAPABILITIES`, `parse_opencode_jsonl` | Interno |
| `udh/execution/handoff.py` | 641 | Seleção `ADR-026` + handoff `F-03` + `git_dir` externo | `select_adapter`, `scan_worktree_physical`, `init_core_worktree`, `commit_handoff_snapshot`, `verify_worktree_clean`, `build_handoff_packet`, `verify_handoff_packet`, `render_handoff_prompt` | Interno |
| `udh/execution/executor.py` | 347 | Executor Confiável `F-04` (AT isolado + nonce + `complete_verified_run`) | `TrustedExecutor` (`verify_run`, `complete_verified_run`) | Interno / HTTP parcial |
| `udh/delivery/smoke.py` | 341 | Smoke test oficial `B3.4` no perfil `artifact` com reinício real | `SmokeCheck`, `SmokeRunner`, `parse_trusted_smoke_checks`, `smoke_spec_sha256` | Interno / HTTP parcial |
| `udh/delivery/preview.py` | 920 | Preview web local isolado `B3.6` (`udh_app.json`, UDS anti-TOCTOU, proxy) | `PreviewManager`, `PreviewSession`, `AppDescriptor`, `load_app_descriptor`, `connect_preview_uds`, `uds_http_request`, `harden_preview_response` | Interno / HTTP |
| `udh/web/server.py` | 830 | Servidor loopback único: UI `B1.7` (12 rotas) + proxy preview `B3.6` | `GuidedWebServer`, `main`, `RUN_DETAIL_RE`, `RUN_ACTION_RE`, `PREVIEW_ACTION_RE` | HTTP / CLI |
| `udh/web/ui.py` | 707 | Assets estáticos Python puros (HTML/CSS/JS) da UI mínima `B1.7` | `INDEX_HTML`, `APP_CSS`, `APP_JS` | HTTP |
| `udh/execution/poc.py` | 1.248 | Executor verificável das POCs fundacionais `POC-01` a `POC-04` | `run_poc_01..04`, `run_all_pocs`, `main` | CLI / Interno |
| `udh/discovery/discovery.py` | 44 | Seleção determinística de até 3 perguntas por rodada (`DISC-01`) | `DiscoveryProposalError`, `select_discovery_questions` | Interno |
| `udh/discovery/discovery_session.py` | 93 | Acompanhamento em memória de lacunas de descoberta | `DiscoverySession`, `DiscoveryGap`, `DiscoverySessionError` | Interno |
| `udh/discovery/discovery_flow.py` | 671 | Orquestração persistida de descoberta (`v9`) + ensaio OpenCode Zen | `DiscoveryFlow`, `DiscoveryConfig`, `DiscoveryFlowError`, `run_opencode_zen_trial`, `main` | Interno / CLI |
| `udh/discovery/spec_handoff.py` | 251 | Validação fail-closed de snapshot OpenSpec aprovado (`SPEC`) | `SnapshotError`, `SpecValidationResult`, `snapshot_digest`, `validate_spec_snapshot` | Interno |
| `udh/planning/ticket_plan.py` | 147 | Validação estrutural de propostas de tickets e DAG acíclico | `TicketPlanError`, `validate_ticket_plan` | Interno |
| `udh/planning/ticket_contract.py` | 106 | Descoberta AST de testes AT e contrato `B4.2` | `discover_at_tests`, `normalize_contract`, `verify_contract_seal` | Interno |
| `udh/planning/ticket_acceptance.py` | 100 | Regras de vínculo AT + revisão independente `F-02` para aceite | `RULE_VERSION`, `review_details`, `completion_evidence`, `acceptance_snapshot`, `verified_snapshot`, `review_evidence`, `verify_review` | Interno |
| `udh/planning/ticket_store.py` | 1.115 | Persistência de planos, runs gerenciados, contratos, revisões, aceites, tentativas `v10` | `TicketStore`, `check_managed_integrity`, `check_contract_integrity` | Interno |
| `udh/planning/ticket_handoff.py` | 647 | Pacote determinístico de handoff entre tickets (`TICKET-02`) | `build_managed_handoff_packet`, `verify_managed_handoff_packet`, `render_managed_handoff_prompt` | Interno |
| `udh/execution/execution_loop.py` | 950 | Loop limitado de execução, verificação e correção (`ADR-014`, máx 5 tentativas) | `ExecutionLoopError`, `ExecutionBudget`, `TicketExecutionSpec`, `ExecutionLoopResult`, `run_bounded_ticket_loop` | Interno |
| `udh/planning/plan_orchestrator.py` | 1.810 | Orquestrador do DAG persistido até `F-05`, promoção e smoke `B3.4` | `PlanOrchestrator`, `PlanOrchestrationResult`, `PlanOrchestrationError`, `DEFAULT_ADAPTER_ALLOWED_TOOLS` | Interno |
| `udh/delivery/protected_app.py` | 1.690 | Execução protegida persistente `B3.8` (`artifact-only`, `/data`, `v11`) | `ProtectedAppManager`, `ProtectedAppStore`, `ProtectedAppError`, `default_protected_data_root`, `ensure_and_validate_protected_data_root`, `validate_and_scan_protected_data_dir` | Interno |
| `udh/delivery/export_delivery.py` | 1.962 | Exportação verificada `B3.9`, `GUIDE.md` `ADR-028` e staleness (`v12`) | `DeliveryModalityManager`, `DeliveryModalityStore`, `ExportDeliveryError`, `verify_export_bundle`, `run_standalone_export_smoke`, `compute_*_sha256` | Interno |
| `udh/dependencies/dependency_policy.py` | 1.573 | Política determinística de dependências, lockfile, scripts `B2.5` e elevação `FAST→STANDARD` | `StackDependencyProfile`, `BUILTIN_DEPENDENCY_PROFILES`, `ValidatedManifest`, `ValidatedLockfile`, `DependencyPolicyDecision`, `parse_requirements_text`, `parse_untrusted_manifest`, `validate_lockfile`, `evaluate_dependency_decision` | Interno |
| `udh/dependencies/package_mediator.py` | 1.080 | Mediador somente leitura UDS → HTTPS allowlist (`pypi.org`, `files.pythonhosted.org`) | `PackageMediator`, `PackageRoutePolicy`, `WheelLink`, `DeliveryReceipt`, `PackageMediatorError` | Interno |
| `udh/dependencies/provision.py` | 322 | Coordenação da resolução efêmera e ingestão revalidada na CAS | `provision`, `VerifiedProvisionResult`, `ProvisionBlob`, `ProvisionError` | Interno |
| `udh/dependencies/package_store.py` | 474 | Ledger transacional de dependências `v13` + lock por run | `DDL`, `DependencyWorkflowError`, `validate_contract`, `require_legacy_path`, `check_integrity`, `run_lock`, `replay`, `insert` | Interno |
| `udh/dependencies/dependency_workflow.py` | 2.596 | Fluxo opt-in completo de dependências, projeção offline `UDHBUILD1` e reconciliação `F-03` | `register_dependency_build_contract`, `record_dependency_script_approval`, `prepare_run_dependencies`, `get_run_dependencies`, `build_with_run_dependencies`, `run_artifact_with_dependencies`, `reconcile_run_dependency_operation` | Interno |
| `udh/knowledge/project_docs.py` | 1.158 | Consulta sob demanda de `docs/` (MD/TXT/PDF) com orçamentos e `DOC_TRUST_BOUNDARY` | `DocBudget`, `DocCatalogEntry`, `DocReadQuery`, `DocExcerpt`, `DocBatchResult`, `validate_docs_root`, `normalize_doc_relpath`, `list_project_docs`, `read_project_doc`, `read_project_docs_batch` | Interno |
| `udh/knowledge/pdf_extract.py` | 1.275 | Extrator offline limitado em Python puro para subconjunto PDF (`DOC-02`) | `PdfBudget`, `PdfPageText`, `PdfExtractionResult`, `PdfExtractionError`, `extract_pdf_pages` | Interno |
| `udh/knowledge/skill_catalog.py` | 234 | Seleção e leitura verificada por SHA-256 de skills autorizadas (`SKILL-01/02`) | `SkillEntry`, `LoadedSkill`, `LoadedSkillReference`, `SkillCatalogError`, `select_skills`, `load_skill` | Interno |
| `udh/knowledge/reference_context.py` | 78 | Montagem do contexto local de referência (`docs/` + skills) para revisão `F-02` | `ReferenceContextError`, `build_review_reference_context` | Interno |

### 3.2 Artefatos de Runtime (`runtime/`)

| Arquivo | Linhas | Papel | Digest / Versão Fixada |
|---|---:|---|---|
| `runtime/at_runner.py` | 360 | Runner oficial `F-04` (`python3 -I -B`, `PR_SET_DUMPABLE=0`, inventário AST, worker sem nonce) | Embutido em `udh-runtime` e `udh-runtime-artifact` |
| `runtime/preview_bridge.py` | 322 | Ponte reversa HTTP/1.1 sobre `/preview-ipc/preview.sock` (0600) dentro do contêiner `artifact` | Embutido em `udh-runtime-artifact` |
| `runtime/provision_worker.py` | 730 | Resolvedor declarativo de wheels `py3-none-any` + inspeção ZIP + protocolo `UDHPROV1` | Embutido em `udh-runtime-provision` |
| `runtime/build_image.py` | 690 | Construtor local 100% offline das 4 imagens OCI + gravador dos manifestos JSON | CLI (`python3 runtime/build_image.py`) |
| `runtime/bridge.mjs` | — | Ponte Node/HTTP→UDS entre agentes (`Pi`/`OpenCode`) e `InferenceGateway` | Verificado por `bridge_sha256` nos manifestos |
| `runtime/image-manifest.json` | — | Manifesto imagem `developer` Pi 1.2.0 (`localhost/udh-runtime@sha256:bed9a71a...`) | `python3-stdlib-web-v1`, Python `3.13.5` |
| `runtime/opencode-image-manifest.json` | — | Manifesto imagem `developer` OpenCode 1.18.35 (`localhost/udh-runtime-opencode@sha256:4e0b42d9...`) | `python3-stdlib-web-v1`, Python `3.13.5` |
| `runtime/artifact-image-manifest.json` | — | Manifesto imagem `artifact-only` sem agentes (`localhost/udh-runtime-artifact@sha256:0eda5898...`) | `python3-stdlib-web-v1`, Python `3.13.5` |
| `runtime/provision-image-manifest.json` | — | Manifesto imagem `provision` (`localhost/udh-runtime-provision@sha256:4a15f828...`) | `python3-wheels-web-v1` |

---

## 4. Persistência SQLite (`v1`–`v13`) e TrustStore

O SQLite (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA user_version`) é a **única fonte de verdade do estado operacional**. O frontend **nunca** pode abrir o arquivo `.sqlite` diretamente; toda leitura/mutação deve atravessar o Core.

| Versão | Migração (`udh/core/migrations.py`) | Tabelas / Índices Introduzidos | Finalidade |
|---|---|---|---|
| `v1–v3` | `migrate`, `migrate_v3` | Legado (`runs`, `events`, `block_requests`, `unblock_requests`) | Compatibilidade com ATs selados `v1–v3` |
| `v4` | `init_v4`, `migrate_v4` | `runs`, `evidence_refs`, `transitions`, `checkpoints` + 2 índices | Ledger unificado v4 com leitura `O(1)` e F-03 |
| `v5` | `migrate_v5` | `ticket_plan_inputs`, `ticket_plans`, `ticket_plan_heads` | Persistência de planos de tickets aprovados |
| `v6` | `migrate_v6` | `managed_ticket_runs` | Vínculo entre tickets do plano e execuções `runs` |
| `v7` | `migrate_v7` | `managed_ticket_contracts` | Contratos `B4.2` (cobertura de ATs por ticket) |
| `v8` | `migrate_v8` | `managed_ticket_acceptances` | Aceite formal vinculando AT `PASS` + revisão `F-02` `PASS` |
| `v9` | `migrate_v9` | `discovery_sessions` | Sessões persistidas de descoberta `DISC-01` |
| `v10` | `migrate_v10` | `ticket_execution_attempts`, `plan_integration_runs` | Tentativas limitadas `ADR-014` (1..5) e run único de integração `F-05` |
| `v11` | `migrate_v11` | `protected_apps`, `protected_app_events` | Aplicativos protegidos persistentes `B3.8` com `/data` |
| `v12` | `migrate_v12` | `delivery_records`, `delivery_record_events` + 2 índices parciais | Entregas por modalidade (`protected` vs `exported`) e staleness |
| `v13` | `migrate_v13` (`udh/dependencies/package_store.py:DDL`) | `run_dependency_contracts`, `dependency_script_approvals`, `run_dependency_decisions`, `run_dependency_operations` + 5 índices | Fluxo opt-in de dependências externas, CAS, projeções e reconciliação `F-03` |

**TrustStore (`udh/core/trust_store.py:283-850`):** estrutura protegida fora do workspace contendo `sealed-at/`, `artifacts/`, `evidence/`, `audit/`, `conformance/`, `packages/` (CAS de wheels) e `dependency-trees/` (`projections/` e artefatos de build offline com permissões `0o555`/`0o444`).

---

## 5. Máquinas de Estado Implementadas

### 5.1 Execução (`Run` v4+, `udh/core/domain.py` e `udh/core/transitions.py`)

```mermaid
stateDiagram-v2
    [*] --> PENDING : CREATE_RUN (rev=0)
    PENDING --> IN_PROGRESS : START_RUN
    PENDING --> BLOCKED : BLOCK_RUN
    IN_PROGRESS --> BLOCKED : BLOCK_RUN
    IN_PROGRESS --> DONE : COMPLETE_RUN (exige evidência oficial PASS + sem pendência UNKNOWN)
    BLOCKED --> PENDING : UNBLOCK_RUN (sempre retorna a PENDING; exige novo START_RUN para IN_PROGRESS)
    DONE --> [*]
```

*Nota:* Transições `RECORD_EVIDENCE` e `RECORD_CHECKPOINT` preservam o estado corrente e **não** incrementam `Run.revision` (`store.py:810-965`), mas registram eventos auditáveis; `CHECKPOINT` com `unknown_pendencies` não vazia trava `COMPLETE_RUN` e `Policy v2` (`UNKNOWN_PENDENCY_PRESENT`).

### 5.2 Outras Máquinas de Estado do Backend

| Entidade | Estados Reais | Transições / Restrições | Fonte |
|---|---|---|---|
| **Entrega `ADR-028` (`delivery_summary`)** | `PENDING` → `IMPLEMENTED` → `TESTED` → `ACCEPTED` → `DELIVERED` | Derivada dinamicamente de `evidence_refs` íntegras na `TrustStore` + `run.state == 'DONE'`; `DELIVERED` exige AT `PASS` + smoke `PASS` no mesmo `artifact_digest` | `udh/core/service.py:167-326` |
| **Modalidade de Entrega (`v12`)** | `DELIVERED` → `STALE` | `revision=1` (`RECORD_DELIVERED`) → `revision=2` (`MARK_STALE` irreversível); índice único impede 2 registros `DELIVERED` no mesmo slot | `udh/delivery/export_delivery.py:1169-1962`, `udh/core/migrations.py:475-529` |
| **App Protegido (`v11`)** | `status ∈ {INSTALLED, REMOVED}` × `data_status ∈ {PRESENT, PURGED}` | `INSTALL_APP`, `UPDATE_APP`, `REMOVE_APP`, `REINSTALL_APP`, `PURGE_DATA` (exige `REMOVED` + `confirmation_sha256` canônico); `(INSTALLED, PURGED)` proibido por `CHECK` SQL | `udh/delivery/protected_app.py:534-1690`, `udh/core/migrations.py:416-445` |
| **Sessão de Descoberta (`v9`)** | `DRAFT` → `READY_FOR_SPEC` → `APPROVED` → `HANDED_OFF` | Máx. 3 rodadas de até 3 perguntas; `approve` exige revisão pronta; `handoff` valida snapshot OpenSpec | `udh/discovery/discovery_flow.py:164-395`, `udh/discovery/discovery_session.py:35-93` |
| **Plano de Tickets (`v5–v8`)** | `approved_input` → `materialized_plan` → `managed_run` (`PENDING`..`DONE`) → `accepted` | `approve` permite nova revisão; `reconcile` detecta divergência; `accept` exige `at_evidence_id` (`PASS`) + `review_evidence_id` (`PASS`, ator independente) | `udh/planning/ticket_store.py:200-593` |
| **Operação de Dependências (`v13`)** | `STARTED` → `FINISHED` (fases `PREPARE`, `BUILD`, `ARTIFACT`) | Exclusão mútua por `run_lock`; no máx. 1 `ALLOW` por `(run_id, run_revision)`; `STARTED` órfão bloqueia o run (`RUN_DEPENDENCY_UNKNOWN`) até `reconcile_run_dependency_operation` | `udh/dependencies/dependency_workflow.py:686-2596`, `udh/dependencies/package_store.py:140-474` |

---

## 6. Inventário Rastreável de Capacidades do Backend

Para manter rigor total, cada capacidade abaixo apresenta os **9 atributos obrigatórios** da auditoria: **(1) Localização**, **(2) Contrato E/S**, **(3) Pré-condições e estados**, **(4) Efeitos colaterais e transições**, **(5) Erros e bloqueios**, **(6) Testes e evidências**, **(7) Acesso atual**, **(8) Integração com frontend** e **(9) Lacunas**.

### CAP-01 — Ciclo de Vida de Execuções (`Run` v1–v4) e Fachada `CoreService`
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/core/domain.py:397-523` (`Run`), `udh/core/transitions.py:47-307` (`*Request`), `udh/core/store.py:413-971` (`SQLiteStore`), `udh/core/service.py:48-898` (`CoreService`).
- **2. Contrato E/S:** `create(spec_id, spec_version, request_id, ticket_id=None, mode=None) -> Run`; `show(run_id) -> Run`; `list_runs(limit=100) -> list[Run]`; `count_runs_by_state() -> dict[str, int]`; `start / block_v4 / unblock_v4 / complete / record_evidence / record_checkpoint -> dict`.
- **3. Pré-condições e estados:** UUID v4 canônico (`require_canonical_uuid`), `expected_revision` exato, `request_id` único; `START_RUN` exige `PENDING`; `BLOCK_RUN` exige `PENDING|IN_PROGRESS`; `UNBLOCK_RUN` exige `BLOCKED`; `COMPLETE_RUN` exige `IN_PROGRESS`, evidência `PASS` compatível e zero pendências `UNKNOWN`.
- **4. Efeitos colaterais e transições:** Transação SQLite `BEGIN IMMEDIATE` gravando `runs`, `transitions`, `evidence_refs` ou `checkpoints`; replay idempotente devolve o mesmo resultado para `request_id` + payload idênticos.
- **5. Erros e bloqueios:** `CoreError` (validação), `ConflictError` (revisão/estado/replay divergente ou sem evidência `PASS`), `AuthorizationError` (contexto/ator inválido).
- **6. Testes e evidências:** `tests/test_core_state.py` (9), `tests/test_transitions.py` (6), `tests/test_v4_ledger.py` (7), `tests/test_block_infrastructure.py` (6), `tests/test_unblock.py` (10), `tests/test_evidence_storage.py` (52), `50/50` ATs selados `v1–v6` `PASS`.
- **7. Acesso atual:** Serviço interno (`CoreService`), CLI (`udh/__main__.py`, `udh/core/lifecycle.py`, `udh/operator.py`), HTTP parcial (`POST /api/runs`, `GET /api/runs/{id}`, `start`, `block`, `unblock` em `udh/web/server.py`).
- **8. Integração com frontend:** **Imediata** para runs legados/simples (`create`, `show`, `list`, `start`, `block`, `unblock`); **requer correção** para `start` de managed runs e **expansão** para `complete`, `record_checkpoint`, `record_evidence`, paginação e filtros.
- **9. Lacunas:** `list_runs` limitado a `limit=100` sem cursor/filtro; `POST /api/runs/{id}/start` omite `trust_store` (ver Seção 7).

### CAP-02 — Persistência SQLite (`v1–v13`), Migrações e Integridade Profunda
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/core/migrations.py:69-1255` (`validate_schema_v4..v13`, `migrate_v4..v13`, `check_v10..v12_integrity`, `check_integrity_v4`), `udh/core/store.py:143-195,535-576` (`SQLiteStore.migrate*`, `deep_check`), `udh/core/service.py:53-55,421-471` (`initialize`, `migrate`), `udh/dependencies/package_store.py:140-396` (`DDL`, `check_integrity`).
- **2. Contrato E/S:** `initialize(schema_version=4)` cria v4; `migrate(target_version: 2..13)` executa passo único explícito (ex.: `v4->v5`, ..., `v12->v13`); `deep_check()` retorna contagem e valida `quick_check`, `foreign_key_check` e integridade de cada versão até a ativa.
- **3. Pré-condições e estados:** Banco íntegro na versão imediatamente anterior `N-1` (ou já em `N`, idempotente); `v1->v2` e `v2->v3` exigem `operator_context_valid`.
- **4. Efeitos colaterais e transições:** DDL transacional + atualização de `PRAGMA user_version`; zero efeito fora da transação SQLite.
- **5. Erros e bloqueios:** `CoreError` em schema divergente, corrupção, órfãos ou salto de versão não suportado.
- **6. Testes e evidências:** `tests/test_migrations.py` (8), `tests/test_unblock.py`, `tests/test_v4_ledger.py`, `tests/test_ticket_persistence.py`, `tests/test_plan_orchestrator.py`, `tests/test_protected_app.py`, `tests/test_export_delivery.py`, `tests/test_offline_dependencies.py`.
- **7. Acesso atual:** Serviço interno (`CoreService.initialize/migrate`), CLI (`udh/__main__.py init`, `udh/core/lifecycle.py migrate --to 4`, `udh/operator.py`).
- **8. Integração com frontend:** Somente via endpoints administrativos/diagnóstico do Core (nunca acesso direto ao SQLite).
- **9. Lacunas:** `udh/web/server.py:807` inicializa banco novo apenas em `v4`; CLI `lifecycle.py` só migra até `v4` (`choices=(4,)` em `udh/core/lifecycle.py:34`); não há API HTTP de status/migração controlada de schema.

### CAP-03 — Políticas Determinísticas (`Policy v1/v2`) e Explicações `ADR-025`
- **Classificação:** `PARTIAL` *(Policy v2 implementada e verificada para `EXECUTE_AGENT`/`ACCEPT_ARTIFACT`/`CONTINUE_AFTER_BLOCK`; `DELIVER_ARTIFACT` retorna `DENY` fixo — preservado no Change 9 por decisão aprovada para não alterar `policy_v2_sha256()`)*
- **1. Localização:** `udh/core/policy.py:7-208` (`evaluate`, `policy_v2_sha256`), `udh/core/service.py:328-384` (`policy`, `authorize_agent_execution`), `udh/core/explanations.py:18-214` (`make_explanation`, `explain_*`).
- **2. Contrato E/S:** `evaluate(run, action) -> dict` com `{policy_version, action, decision: ALLOW|DENY, reason_code, explanation, ...}`; `authorize_agent_execution(run_id, ..., policy_sha256) -> dict`; `explain_* -> dict` com os 4 campos ADR-025 (`what_happened`, `why_it_matters`, `what_was_verified`, `safe_next_action`).
- **3. Pré-condições e estados:** Sem I/O em `policy.evaluate`; `authorize_agent_execution` exige `run` existente, `schema_version >= 4`, `IN_PROGRESS` e política compatível.
- **4. Efeitos colaterais e transições:** Nenhum (somente leitura / avaliação pura).
- **5. Erros e bloqueios:** `CoreError` para ação inválida; `DENY` com `reason_code` (`UNKNOWN_PENDENCY_PRESENT`, `MISSING_PASSING_EVIDENCE`, `DELIVERY_GATE_UNAVAILABLE`, etc.).
- **6. Testes e evidências:** `tests/test_policy.py` (2), `tests/test_policy_infrastructure.py` (5), `tests/test_policy_v2_and_doctor.py` (7), `tests/test_guided_ui.py` (7).
- **7. Acesso atual:** Serviço interno, CLI (`udh policy`), HTTP indireto (em `GET /api/runs/{id}` e envelopes de erro).
- **8. Integração com frontend:** Explicações `ADR-025` já chegam em `/api/overview`, `/api/runs/{id}` e erros HTTP; consulta direta `GET /api/runs/{id}/policy` exige novo endpoint.
- **9. Lacunas:** `udh/core/policy.py:161-162` nega `DELIVER_ARTIFACT` (`DELIVERY_GATE_UNAVAILABLE`), enquanto `CoreService.deliver_run` (`udh/core/service.py:296-326`) libera entrega por lógica própria *(decisão aprovada do Change 9: manter `udh/core/policy.py` intocada para preservar `policy_v2_sha256()`)*.

### CAP-04 — Preflight `doctor`, Conformance Multi-Agente e Diagnósticos (`B1.3/B1.5`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(em Debian/WSL2)* / `PARTIAL` *(no Windows nativo, onde `import pwd` no topo de `udh/execution/doctor.py:7` impede importação)*
- **1. Localização:** `udh/execution/doctor.py:24-698` (`run_doctor`), `udh/core/service.py:878-898` (`CoreService.doctor`), `udh/__main__.py:51-67` (CLI `doctor`).
- **2. Contrato E/S:** `run_doctor(db_path=None, store_dir=None, run_conformance=False, adapter='all', env_probes=None, ...) -> dict` contendo `overall_status` (`READY|READY_WITH_LIMITS|NOT_READY`), `checks[]`, `summary`, `recommendations`.
- **3. Pré-condições e estados:** Modo passivo é somente leitura; `--conformance` exige Podman rootless + imagens OCI `pi` e `opencode` presentes + `store_dir` gravável para persistir `conformance/*.json`.
- **4. Efeitos colaterais e transições:** Nenhum no modo passivo; `--conformance` executa contêineres efêmeros e grava resumo de conformance na `TrustStore`.
- **5. Erros e bloqueios:** Reporta `NOT_READY` / `READY_WITH_LIMITS` com códigos estruturados; `ModuleNotFoundError: No module named 'pwd'` ao importar em Windows nativo.
- **6. Testes e evidências:** `tests/test_policy_v2_and_doctor.py` (7), `tests/test_poc03.py` (2), `openspec/changes/*/verification-summary.json` (`READY` em Changes 2–8 sob Debian/WSL2).
- **7. Acesso atual:** CLI (`python3 -m udh doctor [--db ...] [--store ...] [--conformance] [--adapter ...]`), HTTP parcial (`GET /api/overview` chama `doctor` passivo sem `db_path`).
- **8. Integração com frontend:** Leitura passiva imediata via `GET /api/overview`; execução sob demanda de `doctor --db` e `--conformance` exige endpoints dedicados (e guard de `pwd` para Windows em change futuro).
- **9. Lacunas:** `GET /api/overview` não passa `db_path` (omite `deep_check`), não expõe `--conformance` e falha no Windows nativo sem mock de `doctor`.

### CAP-05 — Servidor HTTP Loopback e Interface Guiada Mínima (`B1.7`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(em Debian/WSL2 com Firefox 153.7.0esr e testes HTTP)* / `PARTIAL` *(para escopo de IDE agêntica e para Windows nativo)*
- **1. Localização:** `udh/web/server.py:41-830` (`GuidedWebServer`, `_HardenedThreadingHTTPServer`, `_GuidedRequestHandler`, `main`), `udh/web/ui.py:7-707` (`INDEX_HTML`, `APP_CSS`, `APP_JS`).
- **2. Contrato E/S:** `12` rotas `/api/*`, `3` estáticas (`/`, `/assets/app.css`, `/assets/app.js`), `2` rotas no host `p-<24hex>.localhost:<port>`. Detalhamento integral em [FRONTEND-API-CONTRACT.md](./FRONTEND-API-CONTRACT.md).
- **3. Pré-condições e estados:** `Host` único permitido, `Origin` igual, `Sec-Fetch-Site` válido, `X-UDH-Token` obrigatório em `/api/*`, semáforo de `32` conexões, timeout `15.0s`, corpo UI <= `256 KiB`.
- **4. Efeitos colaterais e transições:** Delega ao `CoreService`, `TrustedExecutor`, `SmokeRunner` e `PreviewManager`.
- **5. Erros e bloqueios:** `400/401/403/404/405/409/413/421/503` em envelope JSON `{error, reason_code, explanation}` na UI ou `text/plain` endurecido no preview.
- **6. Testes e evidências:** `tests/test_guided_ui.py` (7), `openspec/changes/artifact-preview-and-guided-ui/verification-summary.json` (incluindo checagem offline Firefox 153.7.0esr).
- **7. Acesso atual:** HTTP loopback (`python3 -m udh.web --db ... --store ... --port ...`).
- **8. Integração com frontend:** Base HTTP ativa, porém cobre menos de 15% das capacidades reais do backend.
- **9. Lacunas:** Sem SSE/WebSocket, sem jobs assíncronos, `Connection: close`, `15s` timeout de socket, `main()` inicia DB em `v4`, assets JS/CSS embutidos como strings Python em `udh/web/ui.py`.

### CAP-06 — Operações Disponíveis Exclusivamente por CLI
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/__main__.py:22-105` (`init`, `create`, `show`, `policy`, `doctor`), `udh/core/lifecycle.py:27-158` (`migrate --to 4`, `start`, `block`, `unblock`, `record-evidence`, `complete`, `checkpoint`), `udh/operator.py:12-65` (`migrate`, `block`, `unblock` v2/v3), `udh/discovery/discovery_flow.py:629-671` (`--list-free-models`, `--run-opencode-zen-trial`), `udh/execution/poc.py:1228-1248` (`--poc 01|02|03|04|all`), `udh/web/server.py:797-830`, `runtime/build_image.py:652-690`.
- **2. Contrato E/S:** Argumentos `argparse` -> saída JSON em `stdout` e código de retorno POSIX (`0` sucesso, não-zero falha).
- **3. Pré-condições e estados:** Variam por comando (`operator.py` exige `operator_context_valid`; `poc.py` e `build_image.py` exigem Podman rootless Linux/WSL2).
- **4. Efeitos colaterais e transições:** Inicialização/migração SQLite, transições v1–v4, execução de POCs/ensaios ao vivo, construção de imagens OCI e gravação de manifestos.
- **5. Erros e bloqueios:** JSON de erro em `stderr`/exceção de contrato, exit code != 0.
- **6. Testes e evidências:** Cobertos em `tests/test_core_state.py`, `tests/test_v4_ledger.py`, `tests/test_unblock.py`, `tests/test_discovery_flow.py`, `tests/test_pocs_change2.py`, `tests/test_poc03.py`, `tests/test_guided_ui.py`.
- **7. Acesso atual:** Exclusivo por CLI (exceto subconjunto de `runs` e `doctor` passivo em `udh/web/server.py`).
- **8. Integração com frontend:** Requer exposição controlada via HTTP no Core para `policy`, `doctor --conformance`, `checkpoint`, `complete`, `discovery`, `migrate` (nunca expor `build_image.py` ou `operator.py` sem gate explícito).
- **9. Lacunas:** Não existe CLI unificada para Changes 5–8 (planos, tickets, DAG, protected apps, exportação, dependências, docs/skills só são acessíveis via API Python!).

### CAP-07 — Eventos, Logs, Auditoria e `TrustStore`
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/core/trust_store.py:283-850` (`TrustStore`), `udh/core/store.py:475-534,810-965` (`transitions`, `evidence_refs`, `checkpoints`), `udh/execution/gateway.py:424-476` (auditoria JSONL de inferência), `udh/dependencies/package_mediator.py:522-800` (`append_package_audit`).
- **2. Contrato E/S:** `TrustStore.seal_at_suite`, `verify_sealed_at`, `promote_artifact`, `verify_artifact`, `save_evidence`, `read_evidence`, `save_conformance`, `load_conformance`, `append_package_audit`, `save_dependency_evidence`, `read_dependency_evidence`.
- **3. Pré-condições e estados:** `TrustStore.assert_disjoint_from(workspace)` obrigatório; hashes SHA-256 verificados em cada leitura/escrita; nenhum segredo ou token é gravado em auditoria (`SecretWindowScanner`, `log_message` silencioso em `udh/web/server.py:115`).
- **4. Efeitos colaterais e transições:** Escrita atômica/imutável (`0o444`/`0o555`) na `TrustStore` e append-only nos arquivos de auditoria JSONL.
- **5. Erros e bloqueios:** `TrustStoreError`, `TamperingError` (symlinks, `.pth`, sombreamento `unittest`/`udh`/`sitecustomize`, bit-flip/hash mismatch).
- **6. Testes e evidências:** `tests/test_trust_store_and_executor.py` (5), `tests/test_evidence_storage.py` (52), `tests/test_runtime_and_gateway.py` (6), `tests/test_package_mediator.py` (20), `POC-01/02/04` `PASS`.
- **7. Acesso atual:** Serviço interno; leitura indireta de `events`/`evidence_refs`/`checkpoints` dentro de `GET /api/runs/{id}`.
- **8. Integração com frontend:** Exibição de timeline de eventos, evidências e checkpoints de um run já é possível parcialmente via `GET /api/runs/{id}`; leitura do payload JSON detalhado da evidência (`read_evidence`) e logs de auditoria do gateway/mediador exigem novos endpoints somente leitura.
- **9. Lacunas:** Sem endpoint para ler conteúdo de `evidence_ref` na `TrustStore`, sem stream/timeline unificada entre SQLite + auditoria de inferência + auditoria de pacotes, sem endpoint de `promote_run_artifact`.

### CAP-08 — Descoberta Guiada e Perguntas ao Usuário (`DISC-01`, `v9+`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(em Debian/WSL2 com ensaio ao vivo via Ollama local e OpenSpec 2.1.1; compatível com `v9–v13` desde `b5446b9`)* / `PARTIAL` *(no Windows nativo por `import resource` em `udh/discovery/discovery_flow.py:13`)*
- **1. Localização:** `udh/discovery/discovery.py:20-44` (`select_discovery_questions`), `udh/discovery/discovery_session.py:35-93` (`DiscoverySession`, `DiscoveryGap`), `udh/discovery/discovery_flow.py:51-485` (`DiscoveryConfig`, `DiscoveryFlow`), `udh/core/service.py:473-477` (`CoreService.discovery_flow`).
- **2. Contrato E/S:** `DiscoveryFlow.create(change_id, summary, *, session_id=...)`; `discover(session_id, expected_revision, ...)` (gera até 3 perguntas com `options`); `answer(session_id, expected_revision, gap_id, answer)`; `confirm(session_id, expected_revision, gap_id)`; `draft(...)`; `approve(...)`; `handoff(...)`; `show(session_id)`.
- **3. Pré-condições e estados:** Banco `>= v9` (`udh/discovery/discovery_flow.py:176`: `if self._store._validate_schema(db) < 9:`, corrigido em `b5446b9`); até 3 rodadas de até 3 perguntas; `DiscoveryConfig` exige backend `stub`, `local` (loopback) ou `opencode_zen_free`.
- **4. Efeitos colaterais e transições:** Persiste JSON canônico em `discovery_sessions` com `revision` otimista; invoca `PiAdapter` (ou stub) via `InferenceGateway` sem ferramentas (`allow_tools=False`) e com skill `grill-with-docs-udh` em `discover`/`draft`; `handoff` escreve/valida snapshot OpenSpec.
- **5. Erros e bloqueios:** `DiscoveryProposalError`, `DiscoverySessionError`, `DiscoveryFlowError` (incluindo schema `< 9`, exceder 3 rodadas, lacuna não confirmada, falha de inferência).
- **6. Testes e evidências:** `tests/test_discovery.py` (3), `tests/test_discovery_session.py` (4), `tests/test_discovery_flow.py` (10), `tests/test_e2e_integration_fixes.py`, ensaio ao vivo via Ollama local (`openspec/changes/discover-plan-tickets/verification-summary.json`).
- **7. Acesso atual:** `CoreService.discovery_flow` e HTTP em `routes_discovery.py`: `/api/discovery/sessions` e ações por sessão (T2).
- **8. Integração com frontend:** Consumir sessões com revisão otimista e jobs de descoberta/rascunho; aprovação humana explícita após diagnóstico.
- **9. Lacunas:** Chat conversacional aberto segue fora de escopo; sessões legadas privadas são lidas de forma fail-closed. Dívidas MINOR T2 preservadas no resumo.

### CAP-09 — Artefatos OpenSpec, Validação de Snapshot e Aprovação Humana
- **Classificação:** `IMPLEMENTED_VERIFIED` *(validação fail-closed de snapshot e aprovação de entrada de plano)* / `NOT_IMPLEMENTED` *(edição visual, diff interativo ou solicitações estruturadas de alteração `UX-02`)*
- **1. Localização:** `udh/discovery/spec_handoff.py:29-251` (`validate_spec_snapshot`, `snapshot_digest`, `SpecValidationResult`), `udh/planning/ticket_store.py:243-270` (`TicketStore.approve`), `udh/core/service.py:479-481` (`approve_ticket_input`).
- **2. Contrato E/S:** `validate_spec_snapshot(change_dir, *, expected_change_id=None, expected_spec_version=None) -> SpecValidationResult` (retorna `change_id`, `spec_version`, `spec_sha256`, `files`); `approve_ticket_input(change_id, spec_version, spec_sha256, input_payload, *, expected_revision=None) -> dict`.
- **3. Pré-condições e estados:** Diretório `change_dir` sem symlinks, contendo `proposal.md`, `tasks.md` e `specs/` válidos dentro de limites de bytes; `approve_ticket_input` exige SQLite `>= v5`.
- **4. Efeitos colaterais e transições:** `validate_spec_snapshot` é somente leitura; `approve` grava `ticket_plan_inputs` e atualiza/incrementa `ticket_plan_heads.revision`.
- **5. Erros e bloqueios:** `SnapshotError` (arquivos obrigatórios ausentes, symlink, encoding inválido, traversal), `ConflictError`/`CoreError` em conflito de revisão.
- **6. Testes e evidências:** `tests/test_spec_handoff.py` (6), `tests/test_ticket_persistence.py` (7), Change 5 `PASS`.
- **7. Acesso atual:** HTTP `POST /api/specs/validate` (diagnóstico assíncrono T2) e `GET/POST /api/plans/approve-input` (T3).
- **8. Integração com frontend:** Submeter identificadores e hashes do snapshot aprovado; os caminhos são resolvidos pelo Core, sem caminhos livres de cliente.
- **9. Lacunas:** Leitura/edição visual de arquivos OpenSpec e solicitações estruturadas UX-02 ainda não implementadas (FE-25).

### CAP-10 — Planejamento, Tickets, Contratos `B4.2` e DAG (`TICKET-01/02`)
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/planning/ticket_plan.py:124-147` (`validate_ticket_plan`), `udh/planning/ticket_contract.py:21-106` (`discover_at_tests`, `normalize_contract`, `verify_contract_seal`), `udh/planning/ticket_store.py:200-1115` (`TicketStore`), `udh/planning/ticket_handoff.py:319-647` (`build/verify/render_managed_handoff_packet`), `udh/core/service.py:483-604`.
- **2. Contrato E/S:** `materialize_ticket_plan`, `reconcile_ticket_plan`, `get_ticket_plan`, `get_ticket_plan_head`, `create_managed_ticket_run`, `register_managed_ticket_contract`, `get_managed_ticket_contract`, `managed_verification_contract`, `managed_ticket_handoff_context`, `plan_execution_snapshot`.
- **3. Pré-condições e estados:** SQLite `>= v5` (planos), `>= v6` (runs gerenciados), `>= v7` (contratos), `>= v8` (aceite), `>= v10` (tentativas/integração); DAG estritamente acíclico; contrato `B4.2` exige AT selado na `TrustStore` cobrindo os testes declarados.
- **4. Efeitos colaterais e transições:** Persiste `ticket_plans`, `ticket_plan_heads`, `managed_ticket_runs`, `managed_ticket_contracts`; bloqueia `START_RUN` de ticket dependente enquanto predecessores não forem formalmente aceitos (`authorize_start`).
- **5. Erros e bloqueios:** `TicketPlanError` (ciclo no DAG, dependência desconhecida, schema inválido), `ConflictError` (dependência não aceita, revisão obsoleta, contrato ausente), `TamperingError` (AT selado divergente).
- **6. Testes e evidências:** `tests/test_ticket_plan.py` (6), `tests/test_ticket_persistence.py` (7), `tests/test_managed_ticket_runs.py` (12), `tests/test_managed_ticket_contract.py` (11), `tests/test_managed_ticket_handoff.py` (7), Change 5 `PASS`.
- **7. Acesso atual:** HTTP em `routes_planning.py`: planos, head, snapshot, materialize, reconcile, runs de tickets, contrato e handoff-context (T3).
- **8. Integração com frontend:** Listar planos com paginação e consultar o DAG; respeitar revisão, contrato B4.2 e aceite dos predecessores.
- **9. Lacunas:** Visualização gráfica é frontend futuro; frontend desta linha não implica implementação da superfície completa; T1 limitada no Change 11.

### CAP-11 — Projetos, Git, Workspaces e Worktrees
- **Classificação:** `PARTIAL` *(Git com `git_dir` externo existe para handoff F-03 em `udh/execution/handoff.py`; **NÃO** existem cadastro multi-projeto, gerenciador de worktrees paralelos, navegador de branches ou explorador de arquivos de projeto)*
- **1. Localização:** `udh/execution/handoff.py:184-445` (`scan_worktree_physical`, `init_core_worktree`, `commit_handoff_snapshot`, `verify_worktree_clean`), `udh/dependencies/dependency_workflow.py:241-330` (`_verify_commit_exists`, `_materialize_commit_snapshot`).
- **2. Contrato E/S:** `init_core_worktree(git_dir, workspace, initial_message=...) -> dict`; `commit_handoff_snapshot(git_dir, workspace, message=...) -> dict`; `verify_worktree_clean(git_dir, workspace, expected_head=..., expected_snapshot_sha256=...) -> dict`; `scan_worktree_physical(workspace)`.
- **3. Pré-condições e estados:** `git_dir` estritamente externo e disjunto do `workspace`; proibição de `.git` interno, symlinks, submódulos, hooks (`core.hooksPath=/dev/null`), `core.symlinks=false`.
- **4. Efeitos colaterais e transições:** Cria/commita snapshots no `git_dir` externo controlado pelo Core; nunca expõe `.git` ao contêiner do agente.
- **5. Erros e bloqueios:** `HandoffError` (`WORKTREE_DIRTY`, `FORBIDDEN_WORKTREE_ENTRY`, `GIT_DIR_INSIDE_WORKSPACE`, `SYMLINK_FORBIDDEN`, `HEAD_MISMATCH`).
- **6. Testes e evidências:** `tests/test_opencode_and_handoff.py` (12), `tests/test_managed_ticket_handoff.py` (7), `POC-03` `PASS`.
- **7. Acesso atual:** Serviço interno apenas.
- **8. Integração com frontend:** Insuficiente para IDE agêntica sem novos serviços de backend (registro de projetos/workspaces, leitura segura da árvore de arquivos, leitura de diff/log/branches/worktrees).
- **9. Lacunas:** Ausência total de multi-projeto/workspaces persistidos, árvore de arquivos, editor/diff API, gestão de branches/worktrees/PRs.

### CAP-12 — Checkpoints e Recuperação `F-03`
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/core/domain.py:233-285` (`Checkpoint`), `udh/core/transitions.py:262-307` (`CheckpointRequest`), `udh/core/store.py:925-971` (`record_checkpoint_v4`), `udh/core/service.py:668-692` (`record_checkpoint`), `udh/execution/handoff.py:446-641` (`build/verify_handoff_packet`), `udh/dependencies/dependency_workflow.py:2435-2596` (`reconcile_run_dependency_operation`).
- **2. Contrato E/S:** `record_checkpoint(run_id, expected_revision, request_id, *, last_confirmed_step, base_commit_sha, head_commit_sha, worktree_snapshot_sha256, evidence_hashes=(), external_idempotency_keys=(), unknown_pendencies=()) -> dict`.
- **3. Pré-condições e estados:** `run.state in ('PENDING', 'IN_PROGRESS', 'BLOCKED')`, `expected_revision` exato, hashes SHA-1/SHA-256 canônicos.
- **4. Efeitos colaterais e transições:** Persiste checkpoint na tabela `checkpoints`; presença de `unknown_pendencies` trava `Policy v2` e `COMPLETE_RUN` até checkpoint subsequente limpo ou reconciliação.
- **5. Erros e bloqueios:** `ConflictError` (revisão/estado/replay divergente), `CoreError` (formato de hash), `HandoffError` (divergência entre checkpoint e worktree).
- **6. Testes e evidências:** `tests/test_v4_ledger.py` (7), `tests/test_opencode_and_handoff.py` (12), `tests/test_managed_ticket_handoff.py` (7), `tests/test_offline_dependencies.py` (15), `POC-03` `PASS`.
- **7. Acesso atual:** CLI (`udh/core/lifecycle.py checkpoint`), serviço interno; leitura passiva via `GET /api/runs/{id}` (`run.checkpoints`).
- **8. Integração com frontend:** Leitura de checkpoints de um run já disponível em `GET /api/runs/{id}`; criação de checkpoint, inspeção de diff/snapshot, rollback/recuperação e reconciliação de pendências `UNKNOWN` exigem novos endpoints.
- **9. Lacunas:** Não há endpoint HTTP para criar checkpoint, restaurar worktree a um checkpoint ou reconciliar operação `STARTED` órfã (`reconcile_run_dependency_operation`).

### CAP-13 — Agentes, Adaptadores (`Pi`, `OpenCode`), Seleção `ADR-026` e Gateway de Inferência
- **Classificação:** `IMPLEMENTED_VERIFIED` *(Pi 1.2.0 + OpenCode 1.18.35 + Gateway `stub`/`local`/`opencode_zen_free`/`openrouter_free` em Debian/WSL2)* / `PLANNED` *(Codex / 3º agente)*
- **1. Localização:** `udh/adapters/__init__.py:8-30`, `udh/adapters/pi.py:16-373` (`PiAdapter`), `udh/adapters/opencode.py:17-542` (`OpenCodeAdapter`), `udh/execution/handoff.py:52-182` (`select_adapter`), `udh/core/service.py:386-419` (`select_conformant_adapter`), `udh/execution/gateway.py:43-1297` (`InferenceGateway`, `GatewayConfig`, `list_opencode_zen_free_models`, `verify_opencode_zen_free_model`, `verify_openrouter_free_model`).
- **2. Contrato E/S:** `adapter.run(workspace, gateway, profile, prompt, limits, ...) -> AgentExecutionResult`; `adapter.run_conformance(trust_store, policy_sha256)`; `select_adapter(conformance_records, ..., preferred_adapter=None)`; `InferenceGateway` serve `POST /v1/chat/completions` sobre UDS `0600` com `SO_PEERCRED`, bearer efêmero, `allowed_models`, `allow_tools` + `allowed_tool_names`, `max_calls`, `SecretWindowScanner` e filtro anti-custo (`cost == 0` para backends gratuitos).
- **3. Pré-condições e estados:** Imagens OCI verificadas por digest, `conformance` `PASS` na `TrustStore`, política `ALLOW` via `authorize_agent_execution`.
- **4. Efeitos colaterais e transições:** Contêiner efêmero `--network=none` + socket UDS do gateway; auditoria JSONL em `TrustStore`; modificações confinadas a `/workspace`.
- **5. Erros e bloqueios:** `GatewayError` (`401`, `403`, `408`, `413`, `429`, `502` — slowloris, modelo/tool negados, vazamento de segredo bloqueado, custo não zero), `RuntimeIsolationError`, `HandoffError` (`NO_CONFORMANT_ADAPTER`), `AGENT_STREAM_INTERRUPTED`.
- **6. Testes e evidências:** `tests/test_runtime_and_gateway.py` (6), `tests/test_opencode_and_handoff.py` (12), `tests/test_pocs_change2.py` (4), `tests/test_poc03.py` (2), `POC-01` e `POC-03` `PASS`.
- **7. Acesso atual:** Serviço interno apenas (e `--list-free-models` em `udh/discovery/discovery_flow.py`).
- **8. Integração com frontend:** Exige endpoints para consultar adaptadores conformantes, status/auditoria de execuções de agente, catálogo de modelos permitidos e telemetria de atividade.
- **9. Lacunas:** Sem exposição HTTP; credenciais de provedores não têm fluxo seguro de configuração pela UI (`B1.5`/`§21.2`); 3º agente (`Codex`) não implementado; nenhum streaming de eventos de execução do agente para o browser.

### CAP-14 — Runtime OCI Rootless (Podman) e Provisionamento de Imagens
- **Classificação:** `IMPLEMENTED_VERIFIED` *(em Linux/Debian/WSL2 rootless Podman)* / `NOT_IMPLEMENTED` *(Windows nativo sem WSL2)*
- **1. Localização:** `udh/execution/runtime.py:24-2346` (`RuntimeManager`, `ArtifactPreviewProcess`, `load_*_manifest`, `verify_image_present`, `run_container`, `run_developer`, `run_artifact`, `start_artifact_preview`, `run_provision`, `run_dependency_build`, `run_dependency_artifact`, `reconcile_dependency_container`), `runtime/build_image.py:266-690`, `runtime/*-manifest.json`.
- **2. Contrato E/S:** Contêineres efêmeros ou de preview com `--pull=never`, `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--userns=keep-id`, cgroups v2 (`memory`, `memory-swap`, `pids-limit`, `cpus`), verificação de digest `sha256` local + hashes de `bridge.mjs`/`at_runner.py`/`preview_bridge.py`/`provision_worker.py`.
- **3. Pré-condições e estados:** Linux/WSL2 rootless (`os.getuid() != 0`), Podman local (`--remote=false`), imagens pré-construídas com digests exatos dos 4 manifestos.
- **4. Efeitos colaterais e transições:** Criação, execução, inspeção e remoção verificada (`cleanup_verified=True`) de contêineres Podman.
- **5. Erros e bloqueios:** `RuntimeIsolationError` (`IMAGE_DIGEST_UNAVAILABLE`, `IMAGE_DIGEST_STALE`, `IMAGE_DIGEST_MISMATCH`, `PROVISION_EXCLUSIVE_ENTRYPOINT`, `SYMLINK_FORBIDDEN`, `DATA_MOUNT_HARDENING_FAILED`, `DEPENDENCY_EXECUTION_TIMEOUT`, etc.).
- **6. Testes e evidências:** `tests/test_runtime_and_gateway.py` (6), `tests/test_oci_mount_masks.py` (2), `tests/test_pocs_change2.py` (4), `tests/test_poc_live_handshake.py` (3), `tests/test_provision.py` (19), `POC-01..04` `PASS`.
- **7. Acesso atual:** Serviço interno + CLI `runtime/build_image.py`.
- **8. Integração com frontend:** Exibição somente leitura de status de runtime/imagens/digests via `doctor`; nenhuma operação de `build_image` ou parâmetro bruto de contêiner deve ser exposta livremente ao frontend.
- **9. Lacunas:** Dependência estrita de Podman Linux/WSL2; não há bridge automática Windows→WSL2; nenhum endpoint para listar contêineres ativos de preview/protected/dependency.

### CAP-15 — Dependências Externas, Mediador UDS, Provisionamento e Consumo Offline (`B2.1–B2.5`, `v13`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(contra fixture HTTPS local + Podman rootless real em Change 7; egress público PyPI permanece `NOT_RUN`)*
- **1. Localização:** `udh/dependencies/dependency_policy.py:1-1573`, `udh/dependencies/package_mediator.py:75-1080` (`PackageMediator`), `udh/dependencies/provision.py:29-322` (`provision`), `udh/dependencies/package_store.py:17-474`, `udh/dependencies/dependency_workflow.py:84-2596` (7 funções públicas), `udh/core/service.py:694-876` (7 métodos em `CoreService`), `runtime/provision_worker.py:1-730`.
- **2. Contrato E/S:** `register_dependency_build_contract`, `record_dependency_script_approval` (somente `user_mode='advanced'`), `prepare_run_dependencies` (resolução via `PackageMediator` + worker `provision` -> política -> CAS -> projeção imutável `0o555`), `get_run_dependencies`, `build_with_run_dependencies` (protocolo binário `UDHBUILD1` offline), `run_artifact_with_dependencies` (`python3 -I -B` offline), `reconcile_run_dependency_operation`.
- **3. Pré-condições e estados:** SQLite `v13`; opt-in exige `Run` novo em `PENDING`, `revision=0`, gerenciado, sem histórico legado; perfis embutidos: `python3-stdlib-web-v1` (`allow_external_packages=False`) e `python3-wheels-web-v1` (wheels `py3-none-any`, `pypi.org` / `files.pythonhosted.org`, máx. 64 pacotes, 32 MiB/pacote, 128 MiB total); `FAST` + pacote novo eleva automaticamente para `STANDARD`.
- **4. Efeitos colaterais e transições:** Persiste contratos/aprovações/decisões/operações nas 4 tabelas `v13`, grava blobs CAS e árvores de projeção/artefato na `TrustStore`, grava auditoria em `append_package_audit`; operações em curso registram `STARTED` antes de iniciar contêiner (`F-03`).
- **5. Erros e bloqueios:** `DependencyPolicyError` (`EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE`, `DEPENDENCY_VCS/URL/LOCAL_PATH_FORBIDDEN`, `UNSUPPORTED_NATIVE_PACKAGE`, `INSTALL_SCRIPT_DENIED`, `BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN`), `PackageMediatorError` (`401/403/405/429/502/503/504`), `ProvisionError`, `DependencyWorkflowError` (`RUN_DEPENDENCY_UNKNOWN`, `DEPENDENCY_WORKFLOW_REQUIRED`), `ConflictError`, `AuthorizationError`.
- **6. Testes e evidências:** `tests/test_dependency_policy.py` (24), `tests/test_package_mediator.py` (20), `tests/test_provision.py` (19), `tests/test_offline_dependencies.py` (15), `openspec/changes/provision-profile-and-external-dependencies/verification-summary.json` (`PASS`).
- **7. Acesso atual:** Serviço interno (`CoreService`) e sete rotas HTTP implementadas na T5 (`5480f65`), integradas em main pela T6 (`e654da2`); gates completos e R2/F-02 de código PASS (0/0/0).
- **8. Integração com frontend:** Consumir rotas dedicadas de `routes_dependencies.py`, respeitando projeções por modo e os três jobs; configuração e limites no delta T5 aprovado.
- **9. Lacunas:** Frontend pendente; somente ecossistema Python `py3-none-any` (sem Node/npm ou wheels nativos no recorte atual); testes live contra PyPI público `NOT_RUN` (validado contra origem HTTPS local com TLS verificado).

### CAP-16 — Loop Limitado de Implementação, Verificação e Correção (`ADR-014`)
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/execution/execution_loop.py:14-950` (`ExecutionBudget`, `TicketExecutionSpec`, `ExecutionLoopResult`, `run_bounded_ticket_loop`), `udh/planning/ticket_store.py:748-945` (`record_execution_attempts`, `list_execution_attempts`), `udh/core/service.py:552-574`.
- **2. Contrato E/S:** `run_bounded_ticket_loop(spec, budget, *, agent_step, verify_step, pre_agent_integrity_check=..., post_agent_integrity_check=..., post_verify_integrity_check=...) -> ExecutionLoopResult` (`outcome`, `attempts[]`, `total_duration_seconds`, `stop_reason`, `block_category`).
- **3. Pré-condições e estados:** `max_attempts` entre `1..5`, `max_total_seconds`, `max_attempt_seconds`; bloqueio imediato em violação de integridade/política ou esgotamento de orçamento (`ATTEMPT_BUDGET_EXHAUSTED`, `TIME_BUDGET_EXHAUSTED`).
- **4. Efeitos colaterais e transições:** Executa callbacks determinísticos de agente e verificador; `PlanOrchestrator` persiste `ticket_execution_attempts` (`v10`) e transiciona `Run` para `BLOCKED` em falha ou prepara aceite em `VERIFIED_PASS`.
- **5. Erros e bloqueios:** `ExecutionLoopError`; 10 outcomes fechados (`VERIFIED_PASS`, `VERIFIED_PASS_OVER_BUDGET`, `TEST_FAILED`, `ATTEMPT_TIMEOUT`, `AGENT_POLICY_VIOLATION`, `AGENT_INTEGRITY_VIOLATION`, `AGENT_EXECUTION_ERROR`, `PROTECTED_TEST_TAMPERING`, `VERIFIER_CONTRACT_VIOLATION`, `VERIFIER_POLICY_VIOLATION`).
- **6. Testes e evidências:** `tests/test_execution_loop.py` (9), `tests/test_plan_orchestrator.py` (13), Change 6 `PASS`.
- **7. Acesso atual:** HTTP `GET /api/runs/{run_id}/attempts` e job `POST /api/plans/{change_id}/run-next` em `routes_planning.py` (T3).
- **8. Integração com frontend:** Consultar tentativas e acompanhar PLAN_RUN_NEXT por jobs/eventos; novo request_id para cada passo desejado.
- **9. Lacunas:** Não há execução arbitrária de shell por HTTP; o ciclo é limitado e autorizado pelo Core.

### CAP-17 — Testes Protegidos `F-04` (`TrustedExecutor` + `at_runner.py`)
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/execution/executor.py:23-347` (`TrustedExecutor.verify_run`, `complete_verified_run`), `runtime/at_runner.py:1-360`, `udh/core/trust_store.py:558-634` (`seal_at_suite`, `verify_sealed_at`), `udh/web/server.py:480-494` (`POST /api/runs/{id}/verify`).
- **2. Contrato E/S:** `verify_run(run_id, *, request_id, artifact_digest, at_version, commit_sha=None, use_artifact_image=True) -> dict` (`evidence`, `report`, `container_outcome`, `cleanup_verified`).
- **3. Pré-condições e estados:** Run em `IN_PROGRESS` (para registro e posterior `complete`), artefato promovido íntegro na `TrustStore`, AT selado íntegro (`sha256:<64-hex>`), Podman rootless + imagem `artifact` (ou `developer`).
- **4. Efeitos colaterais e transições:** Executa contêiner `--network=none` com `PR_SET_DUMPABLE=0` em pai e worker, nonce por stdin fechado antes de ler `/artifact`, cobertura AST estática de todos os testes `test_*.py`; salva evidência na `TrustStore` e chama `record_evidence` (ou `record_managed_at_report`).
- **5. Erros e bloqueios:** `AT_INTEGRITY_VIOLATION`, `NONCE_MISMATCH`, `INCOMPLETE_TEST_COVERAGE`, `TamperingError`, `ConflictError`, `RuntimeIsolationError`.
- **6. Testes e evidências:** `tests/test_trust_store_and_executor.py` (5), `tests/test_guided_ui.py` (7), `POC-02` e `POC-04` `PASS`.
- **7. Acesso atual:** HTTP (`POST /api/runs/{id}/verify`), serviço interno (`TrustedExecutor`).
- **8. Integração com frontend:** **Imediata** para disparar `verify` quando já há artefato promovido e `default_at_version` configurado no servidor; **requer expansão** para listar ATs selados, consultar relatório completo de falhas e rodar assincronamente (evitando timeout HTTP de 15s).
- **9. Lacunas:** `POST /api/runs/{id}/verify` é síncrono (bloqueia thread HTTP durante toda a execução Podman); não há endpoint para selar/listar versões de ATs ou promover workspace antes do `verify`.

### CAP-18 — Revisão Independente `F-02` e Aceite de Ticket Gerenciado
- **Classificação:** `IMPLEMENTED_VERIFIED` *(contrato determinístico de registro, validação de independência de ator, contexto de referência `docs/`+skills e aceite transacional)* / `PARTIAL` *(não há adaptador automático dedicado de revisor independente orquestrado por UI; o registro ocorre via serviço interno `record_managed_ticket_review`)*
- **1. Localização:** `udh/planning/ticket_acceptance.py:19-100`, `udh/planning/ticket_store.py:497-565` (`record_review`, `accept`), `udh/core/service.py:522-547` (`record_managed_ticket_review`, `review_reference_context`, `accept_managed_ticket`), `udh/knowledge/reference_context.py:22-78`.
- **2. Contrato E/S:** `record_managed_ticket_review(run_id, request_id, verdict, review_payload, *, reviewer_actor, trust_store, ...)` -> grava evidência `REVIEW_REPORT`; `accept_managed_ticket(run_id, expected_revision, request_id, at_evidence_id, review_evidence_id, *, trust_store)` -> grava `managed_ticket_acceptances` e conclui run (`DONE`).
- **3. Pré-condições e estados:** SQLite `>= v8`; `reviewer_actor` obrigatoriamente distinto do agente implementador (`F-02`); `at_evidence_id` `PASS` cobrindo o contrato `B4.2` no mesmo `artifact_digest`/`commit_sha` que a revisão `PASS`.
- **4. Efeitos colaterais e transições:** Persiste evidência de revisão na `TrustStore` e `evidence_refs`; `accept_managed_ticket` grava `managed_ticket_acceptances` e conclui `Run` para `DONE` atomicamente.
- **5. Erros e bloqueios:** `ConflictError`, `AuthorizationError`, `CoreError` (mesmo ator, veredicto != `PASS`, digest divergente, contrato não coberto), `ReferenceContextError`.
- **6. Testes e evidências:** `tests/test_managed_ticket_acceptance.py` (5), `tests/test_review_reference_context.py` (5), `tests/test_plan_orchestrator.py` (13).
- **7. Acesso atual:** HTTP T3 em `routes_planning.py`: `POST /api/runs/{run_id}/review-context`, `/reviews` e `/accept`; contexto e aceite retornados pelo Core.
- **8. Integração com frontend:** Montar contexto docs/skills não confiável, registrar revisão independente e solicitar aceite formal; revisor distinto do implementador.
- **9. Lacunas:** Não existe LLM Judge consultivo; não há endpoint separado para disparar um novo agente revisor ou catálogo de achados.

### CAP-19 — Verificação Integrada `F-05` e Orquestração do DAG (`PlanOrchestrator`)
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/planning/plan_orchestrator.py:49-1810` (`PlanOrchestrator`, `PlanOrchestrationResult`, `run_next`), `udh/planning/ticket_store.py:946-1115` (`create_plan_integration_run`, `get_plan_integration_run`, `plan_execution_snapshot`), `udh/core/service.py:575-604`.
- **2. Contrato E/S:** `PlanOrchestrator.run_next(change_id, *, request_id, workspace, git_dir, ...) -> PlanOrchestrationResult` avança deterministicamente o próximo ticket elegível no DAG (execução em loop `ADR-014` → revisão `F-02` → aceite) ou, quando todos os tickets foram aceitos, cria/executa o `plan_integration_run` (`F-05`: AT integrado + promoção + smoke `B3.4`).
- **3. Pré-condições e estados:** SQLite `>= v10`, plano materializado e íntegro, `git_dir` externo limpo, `TrustStore` com ATs selados e conformance válido.
- **4. Efeitos colaterais e transições:** Cria `managed_ticket_runs` ou `plan_integration_runs`, executa adaptadores e verificadores em Podman, grava `ticket_execution_attempts`, evidências, checkpoints, revisões e conclusões no SQLite.
- **5. Erros e bloqueios:** `PlanOrchestrationError`, `ConflictError`, bloqueio do run em falha de orçamento/integridade/revisão/smoke.
- **6. Testes e evidências:** `tests/test_plan_orchestrator.py` (13, incluindo `PlanOrchestratorPodmanE2ETests`), Change 6 `PASS`.
- **7. Acesso atual:** HTTP T3: `POST /api/plans/{change_id}/run-next` (job PLAN_RUN_NEXT), `GET .../snapshot` e `GET .../integration-run`.
- **8. Integração com frontend:** Acompanhar jobs e eventos; configuração confiável de workspace/Git externo pelo operador; o Core serializa operações.
- **9. Lacunas:** Frontend não implementado; dívidas MINOR T3 preservadas, sem alteração de código na T6.

### CAP-20 — Preview Local Isolado (`B3.6`) e Smoke Test Oficial (`B3.4`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(web apps Python no perfil `artifact-only`)* / `NOT_IMPLEMENTED` *(CLI/API/biblioteca `B3.7`)*
- **1. Localização:** `udh/delivery/preview.py:23-920` (`PreviewManager`, `load_app_descriptor`, `connect_preview_uds`, `uds_http_request`, `harden_preview_response`), `udh/delivery/smoke.py:32-341` (`SmokeCheck`, `SmokeRunner`), `runtime/preview_bridge.py:1-322`, `udh/web/server.py:495-550,577-676`.
- **2. Contrato E/S:** `POST /api/runs/{id}/smoke` (`request_id`, `artifact_digest?`) -> executa checks antes e depois de reinício real do contêiner, grava evidência `SMOKE_RESULT`; `POST /api/runs/{id}/preview/start` (`embed_mode: tab|iframe`, `artifact_digest?`) -> retorna `preview_id`, `hostname: p-<24hex>.localhost`, `grant` (TTL 60s), `launch_url`; `POST /api/previews/{id}/grant`; `POST /api/previews/{id}/stop`; proxy em `http://p-<24hex>.localhost:<port>/*`.
- **3. Pré-condições e estados:** Artefato promovido contendo `udh_app.json` válido (`app_type == 'web'`, `entrypoint`, `internal_port`); `smoke` exige `trusted_smoke_checks` configurado no servidor; preview usa dados efêmeros `/tmp` (`DEMO_DATA_LABEL`), TTL padrão 1800s (máx 3600s), cookie host-only `_udh_preview_session`.
- **4. Efeitos colaterais e transições:** Inicia contêiner `udh-artifact-prev-*` com `--network=none` e `/preview-ipc/preview.sock`; `stop` encerra contêiner e apaga `/tmp` demo + IPC; `smoke` grava evidência `SMOKE_RESULT` no ledger.
- **5. Erros e bloqueios:** `PreviewError` (`400/403/404/405/413/421/502/504`), `UI_TOKEN_FORBIDDEN_IN_PREVIEW`, `PREVIEW_GRANT_INVALID`, `PREVIEW_UNAUTHORIZED`, `SMOKE_SPEC_UNCONFIGURED`.
- **6. Testes e evidências:** `tests/test_artifact_preview.py` (10), `tests/test_guided_ui.py` (7), Change 4 `PASS` (inclusive Firefox 153.7.0esr).
- **7. Acesso atual:** HTTP (`udh/web/server.py`) e serviço interno.
- **8. Integração com frontend:** **Imediata!** Todos os endpoints de ciclo de vida do preview (`start`, `grant`, `stop`, proxy `tab`/`iframe`) e `smoke` já existem via HTTP.
- **9. Lacunas:** Apenas `app_type == 'web'` (`B3.7` CLI/API/lib não existe); `smoke` é síncrono na thread HTTP (risco com timeout de 15s em apps lentos). *(`environment_verified` no `SmokeRunner` já resolvido em `b5446b9`.)*

### CAP-21 — Execução Protegida Persistente (`B3.8`, `v11`)
- **Classificação:** `IMPLEMENTED_VERIFIED`
- **1. Localização:** `udh/delivery/protected_app.py:41-1690` (`ProtectedAppStore`, `ProtectedAppManager`, `ProtectedAppError`), `udh/core/migrations.py:416-450,532-549,652-757,957-982`.
- **2. Contrato E/S:** `install_app`, `update_app`, `start_app`, `request_app`, `stop_app`, `restart_app`, `remove_app` (preserva `/data`), `reinstall_app`, `issue_data_purge_confirmation`, `purge_app_data` (exige `confirmation_sha256`), `get_app`, `list_apps`, `list_app_events`, `stop_all`.
- **3. Pré-condições e estados:** SQLite `>= v11`; `Run` em estado `DONE` com artefato íntegro e smoke válido; volume `/data` sob `default_protected_data_root()` disjunto da `TrustStore` e sem symlinks; `PURGE_DATA` exige `status == 'REMOVED'` + `confirmation_sha256` exato.
- **4. Efeitos colaterais e transições:** Grava `protected_apps` e `protected_app_events` (revisão monotônica + `request_id` único), executa contêiner `udh-artifact-prot-*` com tentativa de hardening `rw,noexec,nosuid,nodev` em `/data` (com fallback auditado se kernel/Podman rejeitar) e persistência real entre reinícios/atualizações.
- **5. Erros e bloqueios:** `ProtectedAppError` (`APP_ALREADY_EXISTS`, `APP_NOT_FOUND`, `DATA_PURGE_CONFIRMATION_INVALID`, `APP_MUST_BE_REMOVED_BEFORE_PURGE`, `DATA_MOUNT_HARDENING_FAILED`, etc.), `ConflictError`.
- **6. Testes e evidências:** `tests/test_protected_app.py` (10, incluindo `ProtectedAppPodmanE2ETests`), Change 6 `PASS`.
- **7. Acesso atual:** HTTP T4 em `routes_delivery.py`: catálogo, ciclo de vida, eventos, purge-confirmation, purge-data e access-grant.
- **8. Integração com frontend:** Abrir access_url no host isolado a-<24hex>.localhost em janela própria, sem iframe; raízes de dados e exportação configuradas pelo operador.
- **9. Lacunas:** Purge exige confirmação em duas etapas; remove preserva /data; apps não web permanecem fora do perfil suportado.

### CAP-22 — Exportação Verificada (`B3.9`), `GUIDE.md` (`ADR-028`) e Staleness por Modalidade (`v12`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(com ressalva de incompatibilidade no contrato `record_protected_delivery` vs `SmokeRunner` — ver Seção 7)*
- **1. Localização:** `udh/delivery/export_delivery.py:39-1962` (`DeliveryModalityStore`, `DeliveryModalityManager`, `verify_export_bundle`, `run_standalone_export_smoke`), `udh/core/migrations.py:452-529,835-955`.
- **2. Contrato E/S:** `record_protected_delivery(...)`, `export_and_verify_delivery(run_id, target_dir, ..., guide_context)` (gera bundle limpo sem internals do UDH, gera `GUIDE.md` com `EXPORT_SECURITY_NOTICE`, executa `run_standalone_export_smoke` fora do Podman, registra `delivery_records`), `mark_delivery_stale`, `reconcile_delivery_staleness`, `get_delivery`, `list_deliveries`, `list_delivery_events`.
- **3. Pré-condições e estados:** SQLite `>= v12`, `Run` em `DONE`, artefato íntegro na `TrustStore`, stack profile suportado (`python3-stdlib-web-v1`), `target_dir` seguro e vazio.
- **4. Efeitos colaterais e transições:** Escreve bundle exportado + `GUIDE.md` no diretório alvo, persiste `delivery_records` (`DELIVERED`, `harness_protection_applies=0` para `exported`, `=1` para `protected`) e `delivery_record_events`; detecta mudança de ambiente/fingerprint/artefato e transiciona para `STALE`.
- **5. Erros e bloqueios:** `ExportDeliveryError` (`UNSUPPORTED_PROTECTED_ENVIRONMENT`, `EXPORT_BUNDLE_CONTAINS_FORBIDDEN_NAME`, `STANDALONE_SMOKE_FAILED`, `DELIVERY_ALREADY_STALE`, etc.).
- **6. Testes e evidências:** `tests/test_export_delivery.py` (6), Change 6 `PASS`.
- **7. Acesso atual:** HTTP T4 em `routes_delivery.py`: catálogo/detalhe/eventos, leitura íntegra de guide, protected/export, mark-stale e reconcile-staleness.
- **8. Integração com frontend:** Exportação por job EXPORT_DELIVERY; consultar veredito de domínio e guia marcado untrusted; destinos resolvidos pelo Core.
- **9. Lacunas:** Exportação restrita a python3-stdlib-web-v1; o endpoint legado /deliver continua separado das modalidades v12.

### CAP-23 — Documentos do Projeto (`DOC-01/02`) e Skills Autorizadas (`SKILL-01/02`)
- **Classificação:** `IMPLEMENTED_VERIFIED` *(em Debian/WSL2; no Windows nativo, `project_docs` + `pdf_extract` funcionam em modo fallback sem atomicidade POSIX, enquanto `skill_catalog.load_skill` falha propositalmente com `SKILL_PLATFORM_UNSUPPORTED`)*
- **1. Localização:** `udh/knowledge/project_docs.py:20-1158` (`list_project_docs`, `read_project_doc`, `read_project_docs_batch`, `validate_docs_root`, `normalize_doc_relpath`, `DocBudget`), `udh/knowledge/pdf_extract.py:17-1275` (`extract_pdf_pages`, `PdfBudget`), `udh/knowledge/skill_catalog.py:17-234` (`select_skills`, `load_skill`, `_CATALOG`), `udh/knowledge/reference_context.py:16-78` (`build_review_reference_context`), `udh/core/service.py:533-538`.
- **2. Contrato E/S:** `list_project_docs(docs_root, budget) -> tuple[DocCatalogEntry, ...]`; `read_project_doc(docs_root, rel_path, line_start/line_end | section | page_start/page_end, budget) -> DocExcerpt` (com `sha256` e `DOC_TRUST_BOUNDARY`); `read_project_docs_batch(...) -> DocBatchResult`; `select_skills(phase, stack_profile) -> tuple[SkillEntry, ...]`; `load_skill(skill_id, phase, stack_profile) -> LoadedSkill`; `build_review_reference_context(...) -> dict` (<= 64 KiB).
- **3. Pré-condições e estados:** Formatos suportados: `.md`, `.markdown`, `.txt`, `.pdf` (subconjunto PDF offline sem criptografia e com orçamento de memória/tempo/operações); sem symlinks, arquivos ocultos (`.`), traversal ou NUL; 2 skills no catálogo fixo (`grill-with-docs-udh` para `DISCOVER`/`SPEC`; `security-best-practices` + referência Python para `REVIEW`).
- **4. Efeitos colaterais e transições:** Somente leitura. Todo conteúdo é marcado `trust_level: 'untrusted'`, `is_normative: False`, `grants_permissions: False`, `is_approval_evidence: False`.
- **5. Erros e bloqueios:** `ProjectDocsError` (`DOC_SYMLINK_FORBIDDEN`, `DOC_PATH_TRAVERSAL_FORBIDDEN`, `DOC_HIDDEN_PATH_FORBIDDEN`, `DOC_SIZE_LIMIT_EXCEEDED`, `DOC_CONCURRENT_MODIFICATION`, `UNSUPPORTED_DOC_FORMAT`, `DOC_SECTION_NOT_FOUND`, `DOC_BUDGET_EXCEEDED`), `PdfExtractionError` (`PDF_ENCRYPTED_FORBIDDEN`, `PDF_NO_EXTRACTABLE_TEXT`, etc.), `SkillCatalogError` (`SKILL_PLATFORM_UNSUPPORTED`, `SKILL_HASH_MISMATCH`, `SKILL_NOT_ELIGIBLE`), `ReferenceContextError`.
- **6. Testes e evidências:** `tests/test_project_docs.py` (19), `tests/test_pdf_extract.py` (16), `tests/test_skill_catalog.py` (13), `tests/test_security_skill_assets.py` (3), `tests/test_review_reference_context.py` (5), `openspec/changes/docs-and-authorized-skills/verification-summary.json` (`PASS`).
- **7. Acesso atual:** HTTP T1 em `routes_knowledge.py`: `GET /api/docs`, `POST /api/docs/read`, `/read-batch`, `GET /api/skills` e `GET /api/skills/{skill_id}`.
- **8. Integração com frontend:** Consumir catálogo e trechos limitados por linha/seção/página, preservando SHA-256 e fronteira untrusted.
- **9. Lacunas:** Catálogo de skills estático; skills exigem POSIX; leitura HTTP não autoriza execução nem altera estado normativo.

### CAP-24 — Capacidades Ausentes no Backend (Necessárias à IDE Agêntica ou Previstas no Baseline)

| ID | Capacidade | Requisito / ADR | Classificação | Observação Verificada no Código |
|---|---|---|---|---|
| **GAP-01** | Registro multi-projeto / seletor de workspace | IDE / `B1` | `NOT_IMPLEMENTED` | `GuidedWebServer` vincula-se a um único `--db` e `--store`; não existe entidade `Project` ou `Workspace` no SQLite. |
| **GAP-02** | Explorador de arquivos e leitura/edição de código-fonte do projeto | IDE | `NOT_IMPLEMENTED` | Existe apenas leitor `docs/` (`project_docs.py`); não há API para listar/ler/editar/buscar arquivos de um workspace de código. |
| **GAP-03** | Navegador Git (branches, worktrees paralelos, `git diff`, histórico de commits) | IDE / `ADR-013` | `NOT_IMPLEMENTED` | `handoff.py` só oferece `init_core_worktree`, `commit_handoff_snapshot`, `verify_worktree_clean` para o Core; zero API de inspeção Git para UI. |
| **GAP-04** | Chat conversacional contextual multi-turno com agentes | IDE / `UX-01` | `NOT_IMPLEMENTED` | Existe apenas `DiscoveryFlow` (máx. 3 rodadas estruturadas de lacunas); não há sessão de chat livre contextual sobre código/ticket/evidência. |
| **GAP-05** | Fluxo estruturado de "Solicitar alterações" (`UX-02`) | `UX-02` | `PARTIAL` | `TicketStore.approve` aceita nova revisão de spec, mas não existe registro de mudança solicitada, reabertura controlada nem impacto calculado no DAG. |
| **GAP-06** | Preview de apps CLI, APIs e bibliotecas (`B3.7`) | `B3.7` | `NOT_IMPLEMENTED` | `udh/delivery/preview.py:181` rejeita qualquer `app_type != 'web'`. |
| **GAP-07** | Geração de ATs via LLM (`B4.4`) e atualização por defeito/não-semântica (`B4.8(2)-(3)`) | `B4.4`, `B4.8` | `PLANNED` | `TrustStore.seal_at_suite` sela diretório pronto; sem fluxo de geração/revisão/atualização controlada de ATs. |
| **GAP-08** | Bridge MCP (`Context7`, `GitHub`, `Playwright` — `B2.6`) | `B2.6`, `ADR-015` | `PLANNED` | Sem cliente/mediador MCP em `udh/`. |
| **GAP-09** | Perfil `release`, publicação GitHub / PRs (`ADR-007`) | `ADR-007` | `PLANNED` | Apenas `developer`, `artifact` e `provision` existem em `udh/execution/runtime.py`. |
| **GAP-10** | 3º agente (`Codex`), memória `Memorix`, `LLM Judge` consultivo | `AGENTS.md`, `ADR-006/019/022` | `PLANNED` | Explicitamente vedados até especificação em changes OpenSpec futuros. |
| **GAP-11** | Cofre / configuração segura de credenciais de provedores pela UI | `B1.5`, `§21.2` | `NOT_IMPLEMENTED` | `InferenceGateway` aceita segredo via parâmetro/env no backend; sem API de status/configuração segura pela UI. |
| **GAP-12** | Reparo guiado de ambiente / instalador (`B1.4`) e validação WSL2/Chromium (`B1.1b`) | `B1.4`, `B1.1b` | `PLANNED` | `doctor` apenas diagnostica; `unverified_targets` mantém `wsl2` e `external_services_b3_5` em aberto em `service.py:293`. |
| **GAP-13** | Validação de usabilidade com iniciantes (`UX-04`) | `UX-04` | `PLANNED` | Registrada em `STATE.md` e `AGENTS.md` como posterior ao backend. |

---

## 7. Achados da auditoria original e reconciliação atual

> Registro histórico de `01e9123`: não descreve integralmente o estado T6. O Change 9 corrigiu start com TrustStore, doctor com db_path, leitura de run ausente e operações longas via jobs. O Change 10 expôs evidências, promoção e modalidades v11/v12. Limitações de Windows, Policy v2 preservada, resumo legado e FE-23–FE-27 continuam fora do escopo. Contratos atuais: OpenAPI 1.0.0. Os detalhes abaixo preservam o diagnóstico original.

1. **Bloqueio de `DiscoveryFlow` em bancos `v10–v13` (`udh/discovery/discovery_flow.py:176`) — RESOLVIDO em `b5446b9`:**
   - Na auditoria `01e9123`, `_transaction()` validava `!= 9`; desde `b5446b9`, valida `self._store._validate_schema(db) < 9`, liberando uso no mesmo SQLite de `v9–v13`.
2. **Quebra de `POST /api/runs/{id}/start` para runs gerenciados (`udh/web/server.py:451-457` vs `udh/core/store.py:695-701`):**
   - `udh/web/server.py:452` chama `self.app.core_service.start(run_id, expected_revision, request_id)` **sem** passar `trust_store=self.app.trust_store`.
   - Em `udh/core/store.py:695-701`, quando o run é gerenciado (`v6+`), `TicketStore.require_start_context(version, trust_store)` exige `trust_store` não nulo e lança `ConflictError` (HTTP `409`).
3. **Incompatibilidade de contrato entre `SmokeRunner.run_smoke` (`udh/delivery/smoke.py:371-377`) e `DeliveryModalityManager.record_protected_delivery` (`udh/delivery/export_delivery.py:1371-1376`) — RESOLVIDO em `b5446b9`:**
   - Desde `b5446b9`, `SmokeRunner.run_smoke()` grava `environment_verified` de forma fail-closed quando `verdict == 'PASS'` (verificado em `tests/test_e2e_integration_fixes.py`).
4. **Divergência entre `Policy v2` (`udh/core/policy.py:161-162`) e `CoreService.deliver_run` (`udh/core/service.py:296-326`):**
   - `evaluate(run, 'DELIVER_ARTIFACT')` em `udh/core/policy.py:161-162` retorna sempre `DENY / DELIVERY_GATE_UNAVAILABLE`, enquanto `CoreService.deliver_run` e `DeliveryModalityManager` implementam a entrega por lógica própria *(decisão aprovada do Change 9: preservar `udh/core/policy.py` intocada para não invalidar `policy_v2_sha256()` / `B1.5`)*.
5. **Strings de escopo hardcoded em `delivery_summary` e `web_ui.py` (`udh/core/service.py:291-293`, `udh/web/ui.py:453-454`):**
   - `delivery_summary` retorna valores literais fixos (`environment_verified: 'linux-x86_64-podman-rootless-offline'`, `delivery_mode: 'preview-protected-demo'`, `unverified_targets: ['wsl2', 'external_services_b3_5']`), desconectados do registro real `v12` (`delivery_records`) e do ambiente efetivo.
6. **Portabilidade parcial no Windows nativo (comprovada em execução real nesta auditoria):**
   - `udh/execution/doctor.py:7` faz `import pwd` no topo do módulo (impede importar `doctor` no Windows nativo e derruba `GET /api/overview` em `udh/web/server.py:378` sem mock — reproduzido diretamente em `tests/test_guided_ui.py`).
   - `udh/discovery/discovery_flow.py:13` faz `import resource` no topo do módulo (impede importar `DiscoveryFlow` no Windows nativo).
   - `udh/discovery/spec_handoff.py:26` avalia `os.O_DIRECTORY | os.O_NOFOLLOW` no tempo de importação (lança `AttributeError` no Windows nativo).
   - `udh/knowledge/skill_catalog.py:163-164` falha intencionalmente com `SKILL_PLATFORM_UNSUPPORTED` sem `dir_fd`/`O_NOFOLLOW` POSIX.
   - `udh/core/trust_store.py` apresenta rejeição de referências de evidência em Windows nativo (`TrustStoreError: Referência de evidência fora do local protegido esperado.` observado em `test_managed_ticket_runs` e `test_managed_ticket_acceptance`).
   - `udh/knowledge/pdf_extract.py:1` inicia com BOM UTF-8 (`U+FEFF`), exigindo `utf-8-sig` em leitores estritos.
7. **Contradições documentais observadas:**
   - `openspec/project.md:12` afirmava que `B2.4` seguia `NOT_RUN`, contradizendo as linhas `22` e `42` do mesmo arquivo — **RESOLVIDO em `08/12/2026`** (apenas egress ao vivo no PyPI público segue `NOT_RUN`).
   - `udh/core/migrations.py:1` documenta `"Esquemas v2–v4"` embora implemente até `v13`; `udh/core/domain.py:1` menciona `v1–v4` e normaliza `Run.schema_version` de `v4..v13` para `4`; `udh/web/server.py:799,807` menciona e inicializa bancos novos apenas em `v4`.

---

## 8. Síntese de Evidências de Verificação (Changes 1–8)

| Change OpenSpec | Escopo Principal | Resumo de Evidências (`verification-summary.json`) |
|---|---|---|
| Change 1 — `v4-state-ledger-and-preflight` | SQLite `v1–v4`, `O(1)`, F-03, Policy v2, `doctor` | `50/50` ATs selados `v1–v6` `PASS` (base consolidada em `main`) |
| Change 2 — `vertical-runtime-pi-gateway-poc` | Podman rootless, Pi 1.2.0, Gateway UDS, TrustStore, Executor `F-04` | `POC-01/02/04` `PASS`, `doctor --conformance` `READY` |
| Change 3 — `opencode-handoff-poc03` | OpenCode 1.18.35, `allowed_tool_names`, Handoff `F-03` (`git_dir`), `ADR-026` | `POC-03` `PASS`, `doctor --conformance` `pi+opencode` `READY` |
| Change 4 — `artifact-preview-and-guided-ui` | Imagem `artifact-only`, Preview `B3.6`, Smoke `B3.4`, UI mínima `B1.7` | Firefox 153.7.0esr offline `PASS`, `50/50` ATs `PASS` |
| Change 5 — `discover-plan-tickets` | `DISC-01` (`v9`), OpenSpec snapshot, `TICKET-01/02` (`v5–v8`), `B4.2` | Ensaio live Ollama + OpenSpec 2.1.1 `PASS`, R2/F-02 `PASS` |
| Change 6 — `execution-loop-and-protected-delivery` | Loop `ADR-014` (`v10`), DAG `F-05`, Protected Apps `B3.8` (`v11`), Export `B3.9` (`v12`) | Podman E2E + `50/50` ATs + R2/F-02 `PASS` |
| Change 7 — `provision-profile-and-external-dependencies` | `dependency_policy`, `PackageMediator`, `provision` OCI, CAS, `UDHBUILD1` (`v13`) | `341/341` complementares (`0` skips), `4/4` POCs, `50/50` ATs, R2/F-02 `PASS` (fixture HTTPS local) |
| Change 8 — `docs-and-authorized-skills` | `DOC-01/02` (`project_docs`, `pdf_extract`), `SKILL-01/02` (`skill_catalog`), `reference_context` | `406/406` complementares (`0` skips), `4/4` POCs, `50/50` ATs, R2/F-02 `PASS` em Debian/WSL2; docs sem skills validado em Windows nativo (`01e9123`) |


Atualização CAP-15 no Change 10 integrado em main (`e654da2`): `udh/web/routes_dependencies.py` expõe os sete métodos de dependências v13 pelo candidato `5480f65` (OpenAPI `1.0.0`, 85/92). Frontend segue pendente. [Delta T5](../../openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md). Gates completos e R2/F-02 de código PASS (0/0/0).
