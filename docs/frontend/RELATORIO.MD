# Relatório Final — Auditoria de Capacidades e Preparação da Arquitetura do Frontend (UDH)

> **Atualização de governança — 14/12/2026:** o [Change 11](../../openspec/changes/frontend-guided-shell-v1/proposal.md) implementou a T1: saúde do ambiente, lista paginada e detalhe de execuções, por três GETs aprovados. Stack e versões da T1 estão aprovadas no seu delta; bibliotecas e superfícies adicionais desta análise continuam propostas. Portão 2 aprovado e integração/publicação em main comprovadas em 14/12/2026 após gates atuais e revisão independente PASS. Estado operacional em [STATE](../../STATE.md); evidências atuais e ferramentas no [change de engenharia](../../openspec/changes/frontend-engineering-environment/proposal.md). As análises e contagens históricas abaixo não são inventário atual nem requisitos adicionais.


> **Escopo executado na auditoria original:** Exclusivamente investigação, análise, especificação preliminar e documentação sob `docs/frontend/`. Nenhum arquivo do Core (`udh/`), runtime, testes, ADRs, documentos de governança ou trabalhos locais (`security-best-practices-corrigido.zip`, `stash@{0}`) foi alterado, e nenhum commit/push/merge foi realizado.
>
> **Reconciliação pós-`01e9123` (`08/12/2026`, `main` `95e4a24`):** Após a auditoria original (`01e9123`), foram integrados em `main` os changes `e2e-integration-fixes` (`b5446b9`), Fases estruturais A/B (`bfd6f0f`/`c8ef041`) e correções Gateway/OpenCode (`5b95425`), resolvendo `DiscoveryFlow (< 9)`, `SmokeRunner (environment_verified)` e a contradição `B2.4` em `openspec/project.md`. O Change 9 (`core-api-hardening-jobs-and-providers`, 100% backend + `contracts/udh-api.openapi.json`) foi aberto com `Policy v2` preservada e `frontend/` reservado para Change 10+ em worktree dedicada. A Seção 10 é preservada intacta como registro histórico da verificação empírica original em `01e9123`.

---

## 1. Documentos Entregues

1. [BACKEND-CAPABILITY-MAP.md](./BACKEND-CAPABILITY-MAP.md) — Inventário rastreável de 47 módulos sob `udh/` (34.251 linhas), 4 scripts/4 manifestos sob `runtime/`, 22 tabelas SQLite (`v1–v13`), máquinas de estado, políticas, 24 grupos de capacidades (`CAP-01` a `CAP-24`, com os 9 atributos obrigatórios e classificação explícita) e inconsistências encontradas no código.
2. [FRONTEND-API-CONTRACT.md](./FRONTEND-API-CONTRACT.md) — Contratos HTTP existentes (3 rotas estáticas, 12 endpoints `/api/*` e 2 rotas do host de preview `p-<24hex>.localhost`), contratos parcialmente implementados/com quebras, contratos propostos (separados entre exposição de serviços já existentes e novos serviços), avaliação de OpenAPI 3.1 sem dependências no Core e análise comparativa Polling vs SSE vs WebSocket sob as restrições reais de `udh/web/server.py`.
3. [FRONTEND-ARCHITECTURE.md](./FRONTEND-ARCHITECTURE.md) — Proposta arquitetural preliminar para IDE agêntica local-first (Modo Guiado + Modo Engenharia), avaliação crítica das 14 tecnologias listadas (todas marcadas como propostas sujeitas à aprovação humana), organização de diretórios fora de `udh/`, API Client, TanStack Query vs Zustand, tratamento de erros `ADR-025`, MSW por contrato, testes e estratégia de build/integração local.
4. [FRONTEND-INTEGRATION-MATRIX.md](./FRONTEND-INTEGRATION-MATRIX.md) — Matriz de rastreabilidade com 28 funcionalidades (`FE-01` a `FE-28`), todas as 15 colunas exigidas + classificação explícita de integração (`IMEDIATA`, `IMEDIATA_COM_CORRECAO`, `EXPANSAO_HTTP_BACKEND_EXISTENTE`, `NOVO_BACKEND_NECESSARIO`).

---

## 2. Commit de Referência e Estado Efetivo do Repositório

- **Commit de referência:** `01e912393c306e4a5d368040b5792959acbcf1ef` (`01e9123` — `docs(change8): fechar aceite selado e revisao independente`).
- **Branch na auditoria original:** `feat/change8-docs-and-authorized-skills`, apontando para o mesmo commit de `main` e `origin/main` (`git branch --no-merged main` vazio).
- **Tags existentes:** `v0.5-change5-discover-plan-tickets`, `v0.6-change6-execution-loop-and-protected-delivery`, `v0.7-change7-provision-profile-and-external-dependencies` *(não há tag `v0.8-*` para o Change 8)*.
- **Change 8:** Efetivamente integrado em `main` (`01e9123`, candidato `efe6472`), com evidência registrada em [verification-summary.json](../../openspec/changes/docs-and-authorized-skills/verification-summary.json) (`406/406` complementares sem skips, `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs selados `v1–v6` e R2/F-02 `PASS` em Debian/WSL2; consulta documental sem skills validada no Windows nativo).
- **Trabalhos locais preservados (intocados):** `security-best-practices-corrigido.zip` (não rastreado na raiz) e `stash@{0}`.

---

## 3. Resumo das Capacidades Verificadas no Backend

- **Core e ciclo de vida (`IMPLEMENTED_VERIFIED`):** Ledger SQLite transacional `v1–v13` (`22` tabelas), leitura `O(1)`, `CoreService` (`49` métodos públicos), checkpoints `F-03`, `TrustStore`, explicações `ADR-025` e 6 CLIs dedicadas.
- **Runtime, agentes e execução (`IMPLEMENTED_VERIFIED` em Debian/WSL2):** Podman rootless `--network=none` com 4 imagens imutáveis por digest (`pi` 1.2.0, `opencode` 1.18.35, `artifact`, `provision`), `InferenceGateway` (UDS + `SO_PEERCRED`), seleção `ADR-026`, handoff `F-03` com `git_dir` externo, loop limitado `ADR-014` (`1..5` tentativas), Executor `F-04` (`PR_SET_DUMPABLE=0`), `PlanOrchestrator` (`F-05`).
- **Entrega, dependências e referências (`IMPLEMENTED_VERIFIED` em Debian/WSL2):** Preview `B3.6`, Smoke `B3.4`, Apps Protegidos `B3.8` (`v11`), Exportação `B3.9` + `GUIDE.md` + staleness (`v12`), política/mediador/provisão/CAS/consumo offline `UDHBUILD1` (`v13`, contra fixture HTTPS local), `docs/` MD/TXT/PDF (`DOC-01/02`) e skills autorizadas por SHA-256 (`SKILL-01/02`).
- **Parciais (`PARTIAL`) ou ausentes (`NOT_IMPLEMENTED` / `PLANNED`):** `Policy v2` (`DELIVER_ARTIFACT` retorna `DENY` — preservada no Change 9 por decisão aprovada para manter `policy_v2_sha256()`), `udh/web/server.py` (`start` sem `trust_store`, `overview` sem `db_path`/`conformance`, inicialização fixa em `v4`), portabilidade Windows (`pwd`, `resource`, `os.O_DIRECTORY`, `TrustStore`, `SKILL_PLATFORM_UNSUPPORTED`), além da ausência completa de multi-projeto/workspace, explorador/editor de arquivos de código, navegador Git, chat conversacional livre, jobs assíncronos/eventos HTTP, cofre de credenciais `B1.5` e preview não-web `B3.7`. *(Nota: `DiscoveryFlow` `schema < 9` e `SmokeRunner` `environment_verified` já foram resolvidos em `b5446b9`.)*

---

## 4. Inventário de Lacunas e Inconsistências Reais da API

1. **Superfície HTTP mínima:** [udh/web/server.py](../../udh/web/server.py) expõe apenas **12 rotas `/api/*`**; nenhuma capacidade dos Changes 5, 6, 7 e 8 possui endpoint HTTP.
2. **Defeitos verificados em contratos existentes/internos (não corrigidos silenciosamente):**
   - [udh/discovery/discovery_flow.py](../../udh/discovery/discovery_flow.py#L176): **RESOLVIDO em `b5446b9`** — agora exige `schema < 9`, compatível com bancos `v9–v13`.
   - [udh/web/server.py](../../udh/web/server.py#L451-L457): `POST /api/runs/{id}/start` omite `trust_store`, causando `409 STATE_CONFLICT` garantido em runs gerenciados (`v6+`, [udh/core/store.py](../../udh/core/store.py#L695-L701)).
   - [udh/delivery/smoke.py](../../udh/delivery/smoke.py#L371-L377) vs [udh/delivery/export_delivery.py](../../udh/delivery/export_delivery.py#L1371-L1376): **RESOLVIDO em `b5446b9`** — `SmokeRunner.run_smoke` agora grava `environment_verified` de forma fail-closed quando `verdict == 'PASS'`.
   - [udh/core/policy.py](../../udh/core/policy.py#L161-L162): `DELIVER_ARTIFACT` retorna `DENY / DELIVERY_GATE_UNAVAILABLE` apesar de `CoreService.deliver_run` e `DeliveryModalityManager` existirem *(decisão aprovada do Change 9: manter `udh/core/policy.py` intocada para preservar `policy_v2_sha256()`)*.
   - [udh/core/service.py](../../udh/core/service.py#L291-L293): `delivery_summary` retorna literais fixos (`environment_verified`, `delivery_mode`, `unverified_targets`).
   - [udh/web/server.py](../../udh/web/server.py#L423-L438): `GET /api/runs/{id}` retorna `400 CORE_CONTRACT_ERROR` (e não `404`) para run inexistente; `verify`/`smoke`/`preview/start` executam Podman sincronamente na thread HTTP (`SOCKET_TIMEOUT_SECONDS=15.0`, `MAX_CONCURRENT_REQUESTS=32`); `main()` inicializa banco novo apenas em `v4`.
   - **Portabilidade Windows nativo:** `import pwd` em [udh/execution/doctor.py](../../udh/execution/doctor.py#L7) derruba `GET /api/overview`; `import resource` em [udh/discovery/discovery_flow.py](../../udh/discovery/discovery_flow.py#L13); `os.O_DIRECTORY` em [udh/discovery/spec_handoff.py](../../udh/discovery/spec_handoff.py#L26); `SKILL_PLATFORM_UNSUPPORTED` em [udh/knowledge/skill_catalog.py](../../udh/knowledge/skill_catalog.py#L163-L164); BOM UTF-8 em [udh/knowledge/pdf_extract.py](../../udh/knowledge/pdf_extract.py#L1).
   - **Contradição documental:** [openspec/project.md](../../openspec/project.md#L12) listava `B2.4` como `NOT_RUN` — **RESOLVIDO na reconciliação de 08/12/2026** (apenas egress ao vivo no PyPI público segue `NOT_RUN`).

---

## 5. Funcionalidades Imediatamente Integráveis (10 de 28)

- **Imediatas (`6`):** `FE-02` (criar run), `FE-03` (detalhe de run, estágio `ADR-028`, timeline, checkpoints, explicações `ADR-025`), `FE-05` (`block`), `FE-06` (`unblock` — observando que sempre retorna a `PENDING`), `FE-09` (Preview isolado `B3.6` `start`/`grant`/`stop`/`tab`/`iframe`) e `FE-10` (entrega v4 `deliver`).
- **Imediatas com correção/atenção pontual (`4`):** `FE-01` (`/api/overview` — sem `db_path`, limite 100, quebra em Windows por `pwd`), `FE-04` (`start` — funciona para run simples, mas exige passar `trust_store` para runs gerenciados), `FE-07` (`verify`) e `FE-08` (`smoke` — síncronos, dependem de promoção prévia e configuração via construtor Python).

---

## 6. Funcionalidades que Exigem Expansão do Backend (18 de 28)

- **Exposição HTTP de serviços já existentes (`11`):** `FE-11` (`promote`, `policy`, `read_evidence`, `checkpoint`, `complete`), `FE-12` (`doctor --db`, `--conformance`, adaptadores/modelos), `FE-13` (Descoberta `DISC-01` — `v9–v13` já compatível desde `b5446b9`), `FE-14` (`spec_handoff` + `approve_ticket_input`), `FE-15` (Planos/Tickets/DAG/Contratos `B4.2`/Handoff), `FE-16` (`PlanOrchestrator` + tentativas `ADR-014` + `F-05`), `FE-17` (Revisão independente `F-02` + aceite), `FE-18` (Protected Apps `B3.8` `v11`), `FE-19` (Exportação `B3.9` + `GUIDE.md` + `STALE` `v12` — `SmokeRunner` `environment_verified` já resolvido em `b5446b9`), `FE-20` (Dependências/Provision/Offline `v13`), `FE-21` (`docs/` MD/TXT/PDF + skills autorizadas).
- **Novas capacidades no Core (`7`):** `FE-22` (fila de jobs `202` + feed de eventos), `FE-23` (registro multi-projeto/workspace), `FE-24` (explorador/editor seguro de arquivos do workspace), `FE-25` (leitura HTTP de `openspec/` + fluxo `UX-02`), `FE-26` (API de inspeção Git/diff/branches/worktrees sobre `git_dir` externo), `FE-27` (chat contextual consultivo), `FE-28` (gestão segura de provedores/credenciais `B1.5`).

---

## 7. Riscos Arquiteturais Principais

1. **Bloqueio de threads e timeout no servidor atual:** `verify`, `smoke`, `conformance`, `PlanOrchestrator.run_next`, `discovery` e `provision` excedem facilmente `SOCKET_TIMEOUT_SECONDS=15.0` e esgotam o semáforo `MAX_CONCURRENT_REQUESTS=32` se mantidos síncronos.
2. **Incompatibilidade de `EventSource` e `WebSocket` nativos com `B1.7`:** Browsers não enviam o cabeçalho `X-UDH-Token` nessas APIs; usar cookie ou query string violaria `B1.7(b)-(c)`. Qualquer streaming futuro deve usar `fetch()` + `ReadableStream` com `X-UDH-Token` em pool separado de conexões.
3. **Conflito de CSP estrita com bibliotecas pesadas de IDE:** `udh/web/server.py` impõe `script-src 'self'; style-src 'self'`. `Monaco Editor` (workers `blob:` + `<style>` inline) e, potencialmente, `Dockview`/`React Flow` exigem verificação rigorosa em navegador real (ou alternativa mais leve como CodeMirror 6).
4. **Risco de drift e segundo orquestrador:** Simular lógica de transição, política ou encadeamento no frontend criaria autoridade paralela (violação da Regra 1).
5. **Quebra de jornada contínua em banco único:** Enquanto `DiscoveryFlow` exigir `schema == 9`, não é possível operar `DISCOVER` e `EXECUTE/DELIVER` (`v10–v13`) no mesmo SQLite.

---

## 8. Decisões Pendentes de Aprovação Humana

1. **Stack base do frontend (Proposta):** Aprovar React + TypeScript + Vite + `shadcn/ui` + TanStack Query + Zustand + Zod + MSW (dev/test) + Vitest + Playwright em diretório `frontend/` (fora de `udh/`).
2. **Componentes pesados de engenharia (Proposta):** Aprovar `React Flow` lazy-loaded na Fase 2; decidir entre adiar `Dockview`/`Monaco` para Fase 3 ou avaliar `react-resizable-panels` + `CodeMirror 6`; adiar `AI Elements` até existir chat no backend.
3. **Contrato OpenAPI 3.1 (Proposta):** Adotar `openapi.json` versionado fora de `udh/` validado por teste stdlib contra `udh/web/server.py` (zero dependências no Core).
4. **Estratégia de eventos (Proposta):** Fase 1 com polling adaptativo + invalidação pós-mutação; Fase 2 com `202 Accepted` + `GET /api/events?since_seq=N` e (opcional) SSE via `fetch()` autenticado por `X-UDH-Token`; descartar WebSocket.
5. **Distribuição local (Proposta):** Servir `frontend/dist/` via flag `--frontend-dist` em `udh/web/server.py` mantendo fallback para `udh/web/ui.py` (sem colocar assets não-`.py` dentro de `udh/`).
6. **Modelo de multi-projeto e credenciais (`B1.5`/`§21.2`):** Definir se a IDE abrirá 1 projeto por processo ou terá um registro multi-projeto no Core, e qual backend seguro armazenará chaves de provedores fora do SQLite/Git.

---

## 9. Sequência Sugerida de Futuros Changes OpenSpec

1. **Change 9 — [`core-api-hardening-jobs-and-providers`](../../openspec/changes/core-api-hardening-jobs-and-providers/proposal.md) (100% Backend + Contrato):** Endurecer API existente (`start` com `trust_store`, `404 RUN_NOT_FOUND`, JSON sem chaves duplicadas, `GET /api/runs`, `GET /api/doctor`, `delivery_summary` honesto, guarda `pwd`, CLI `v13`/`--frontend-dist`, `contracts/udh-api.openapi.json` — preservando `udh/core/policy.py`), introduzir fila limitada de jobs `202` + `GET /api/events?since_seq=N` (opt-in `"async": true` / `POST /api/jobs` e `POST /api/doctor/conformance`), e cofre local de provedores/credenciais `B1.5`/`§21.2` (`local_discovery`, `openrouter_free`, `opencode_zen_free`).
2. **Change 10 — `frontend-guided-shell-v1` (Frontend em worktree dedicada):** Criar `frontend/` (React/TS/Vite/shadcn/TanStack Query/Zustand/Zod/MSW/Vitest/Playwright) integrado aos endpoints existentes + jobs `202` + provedores `B1.5` (Modo Guiado + Preview `B3.6`), com validação real sob CSP.
3. **Change 11 — `http-exposure-discovery-plan-and-docs` (Backend + Frontend):** Expor HTTP para `FE-11` a `FE-17` e `FE-21` (Descoberta `DISC-01`, OpenSpec snapshot/aprovação, Planos/DAG com React Flow, Loop `ADR-014`/`F-05`, Revisão `F-02`, `docs/` e skills).
4. **Change 12 — `http-exposure-delivery-and-dependencies` (Backend + Frontend):** Expor HTTP para `FE-18`, `FE-19` e `FE-20` (Apps Protegidos `v11` com proxy local dedicado, Exportação `B3.9`/`GUIDE.md`/`STALE` `v12`, Dependências/Provision `v13` respeitando `expose_package_list`).
5. **Change 13 — `agentic-ide-workspace-git-and-providers` (Backend + Frontend):** Implementar novos serviços de Core `FE-23` a `FE-28` (multi-projeto, explorador/editor seguro, inspeção Git sobre `git_dir` externo, `UX-02`, cofre de credenciais `B1.5`, chat consultivo) + Modo Engenharia modular.
6. **Change 14 — `ux04-usability-and-wsl2-interop`:** Validação empírica com iniciantes (`UX-04`), portabilidade/bridge WSL2 e alvos pendentes (`B1.1b`, `B1.4`).

---

## 10. Evidências de Validação Executadas Nesta Sessão

1. **Validação automatizada de rastreabilidade, símbolos, constantes e servidor HTTP real:**
   - Verificados **505** vínculos `arquivo:linha` nos 4 documentos (`324` em `BACKEND-CAPABILITY-MAP.md`, `76` em `FRONTEND-API-CONTRACT.md`, `9` em `FRONTEND-ARCHITECTURE.md`, `96` em `FRONTEND-INTEGRATION-MATRIX.md`) e **31** símbolos `Classe.membro` contra o AST completo — **0 erros**.
   - Verificadas todas as **24** seções `CAP-*` (9 atributos + taxonomia) e **28** linhas `FE-*` (16 colunas válidas + classificação de integração) — **0 erros**.
   - **Sondagem ao vivo em loopback contra `GuidedWebServer` real (`udh/web/server.py`):** confirmou `GET /` (200 + CSP), `Host` inválido (421 `INVALID_HOST`), `OPTIONS` (405), sem token (401 `TOKEN_REQUIRED`), token inválido (403 `TOKEN_INVALID`), `GET /api/overview` (200), `POST /api/runs` (201), `GET /api/runs/{id}` (200 + `unverified_targets`), UUID inexistente (`400 CORE_CONTRACT_ERROR`), `start → block → unblock` (confirmou que `unblock_v4` **sempre retorna a `PENDING`** e devolve `Transition.to_dict()` + `schema_version: 4`), `deliver` sem evidências (409 `STATE_CONFLICT`), `Policy v2 DELIVER_ARTIFACT` (`DENY`), `doctor()` sem mock no Windows (`ModuleNotFoundError: No module named 'pwd'`) e `load_skill` no Windows (`SKILL_PLATFORM_UNSUPPORTED`).
2. **Execução real de suítes `unittest` pertinentes no host Windows (Python 3.13):**
   - **Executadas (`27` módulos, `241` testes rodados):** `158` `PASS`, `10` `SKIP` (POSIX/Podman), `0` falhas de asserção lógica, `73` erros de ambiente POSIX/Windows e `3` erros de importação POSIX (`test_policy_v2_and_doctor` por `pwd`, `test_discovery_flow` por `resource`, `test_spec_handoff` por `os.O_DIRECTORY`).
   - **12 suítes 100% verdes no Windows nativo:** `test_policy` (2/2), `test_v4_ledger` (7/7), `test_discovery` (3/3), `test_discovery_session` (4/4), `test_ticket_plan` (6/6), `test_execution_loop` (9/9), `test_dependency_policy` (24/24), `test_project_docs` (19/19), `test_pdf_extract` (16/16), `test_security_skill_assets` (3/3), `test_skill_catalog` (5 ok / 8 skips POSIX), `test_review_reference_context` (4 ok / 1 skip POSIX).
   - **`test_guided_ui` no Windows:** `4` ok, `1` skip (Podman), `2` erros exatamente no `GET /api/overview → udh/execution/doctor.py:7 (No module named 'pwd')`.
   - **Suítes NÃO executadas nesta sessão (com motivo):**
     - `15` suítes dependentes de Linux/POSIX (`AF_UNIX`/`SO_PEERCRED`/`O_NOFOLLOW`/chmod `0o555`) e/ou Podman rootless (`test_artifact_preview`, `test_export_delivery`, `test_managed_ticket_handoff`, `test_oci_mount_masks`, `test_offline_dependencies`, `test_opencode_and_handoff`, `test_package_mediator`, `test_plan_orchestrator`, `test_poc03`, `test_poc_live_handshake`, `test_pocs_change2`, `test_protected_app`, `test_provision`, `test_runtime_and_gateway`, `test_trust_store_and_executor`) — indisponíveis no host Windows nativo; último resultado consolidado (`406/406` `PASS` em Debian/WSL2) consta em `verification-summary.json` do commit `01e9123`.
     - `50/50` ATs selados `v1–v6` (`bootstrap/slice1/`) — não executados no Windows nativo (exigem ambiente Linux/WSL2; último `PASS` registrado no commit `01e9123`).
3. **Estado final do Git (`git status --short` e `git diff --stat`):** apenas `docs/frontend/*` e `security-best-practices-corrigido.zip` preservado; `0` arquivos rastreados modificados.

---

## 11. Limitações da Auditoria e Suposições

- **Ambiente de execução:** A auditoria rodou em host Windows nativo (sem Podman rootless/WSL2 ativo nesta sessão); portanto, a verificação empírica de contêineres OCI, `AF_UNIX`/`SO_PEERCRED` e `50/50` ATs selados baseou-se na inspeção direta do código-fonte + registros verificados em `openspec/changes/*/verification-summary.json` no commit `01e9123`, complementada por sondagem HTTP ao vivo e execução de 27 suítes Python no Windows.
- **Governança preservada sem mutação:** Em respeito à restrição de não alterar arquivos existentes nem realizar commits, `STATE.md`, `MEMORY.md`, `README.md` e `AGENTS.md` não foram modificados.
- **Suposição explícita:** Assumiu-se que o futuro frontend será servido localmente em `127.0.0.1:<port>` (mesmo modelo loopback de `B1.7`, sem SaaS ou backend remoto) e que a adoção de qualquer tecnologia, endpoint ou change listado dependerá de aprovação humana explícita no fluxo OpenSpec.

### Como verificar o resultado
1. Conferir `git status --short` e `git diff` (deve exibir apenas `?? docs/` e `?? security-best-practices-corrigido.zip`, sem alterações em arquivos rastreados).
2. Revisar os documentos em `docs/frontend/` e validar as decisões pendentes da Seção 8 antes de abrir o primeiro change OpenSpec de preparação da API/frontend.
