# Change 9 — Endurecimento da API HTTP, Jobs Assíncronos, Contrato OpenAPI 3.1 e Provedores/Credenciais (`B1.5`)

- **Estado:** **T1–T4 concluídos e verificados na branch dedicada (candidato `14e21e5`, `READY_FOR_HUMAN_APPROVAL`)** — `18/18` estrutura, `458/458` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` ATs selados (`0` infra), R2/F-02 final `PASS` (`0/0/0`) e [`verification-summary.json`](verification-summary.json); aguardando aprovação humana explícita para merge em `main`.
- **Branch dedicada:** `feat/change9-core-api-hardening-jobs-and-providers` (a partir de `main` em `95e4a24`).
- **Base normativa:** [baseline rastreado](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, `ADR-001`, `ADR-004`, `ADR-007`, `ADR-014`, `ADR-018`, `ADR-025`, `ADR-028`, `B1.3`, `B1.5`, `B1.7`, `B3.4`, `B3.6`, `§21.2`, `DEF-04`), [governança do projeto](../../project.md) e [contrato estrutural](../../../docs/architecture/REPO-STRUCTURE.md).
- **Referências:** [tarefas](tasks.md) · [contrato HTTP auditado](../../../docs/frontend/FRONTEND-API-CONTRACT.md) · [relatório de auditoria](../../../docs/frontend/RELATORIO.MD).

---

## 1. Motivação

Com os Changes 1–8, `e2e-integration-fixes` (`b5446b9`), as Fases estruturais A/B (`bfd6f0f`/`c8ef041`) e as correções Gateway/OpenCode (`5b95425`) integrados em `main`, o núcleo determinístico está modularizado e verificado em CLI/Python (`427/427` complementares, `4/4` POCs, `50/50` ATs selados `v1–v6`). Contudo, antes de abrir a construção do `frontend/` (planejada para o Change 10+ em worktree dedicada), a superfície HTTP/CLI e a gestão segura de credenciais do backend ainda apresentam lacunas reais verificadas em [udh/web/server.py](../../../udh/web/server.py), [udh/app.py](../../../udh/app.py), [udh/core/service.py](../../../udh/core/service.py) e [udh/execution/doctor.py](../../../udh/execution/doctor.py):

1. `POST /api/runs/{id}/start` omite `trust_store=self.app.trust_store`, quebrando runs gerenciados (`v6+`) com `409 STATE_CONFLICT`.
2. `GET /api/runs/{id}` devolve `400 CORE_CONTRACT_ERROR` para run canônico inexistente em vez de `404 RUN_NOT_FOUND`; não há `GET /api/runs` paginado/filtrado nem `GET /api/doctor`; `GET /api/overview` não passa `db_path` para `doctor()` e `udh/execution/doctor.py` importa `pwd` sem guarda fora de POSIX.
3. `strict_json_loads` rejeita `NaN`/`Infinity`, porém a borda HTTP ainda aceita chaves JSON duplicadas; `delivery_summary` retorna `environment_verified` hardcoded; e `udh/web/server.py` / `udh/app.py web` inicializam apenas `v4` sem flags para `--schema-version`, `--at-version`, `--smoke-checks-file` ou `--frontend-dist`.
4. Operações Podman/LLM longas (`verify`, `smoke`, `preview/start`, `doctor --conformance`) competem com `SOCKET_TIMEOUT_SECONDS = 15.0` e `MAX_CONCURRENT_REQUESTS = 32` por ausência de fila limitada de jobs (`202 Accepted`) e feed de eventos `since_seq`.
5. Falta um contrato OpenAPI 3.1 JSON versionado fora de `udh/` (`contracts/udh-api.openapi.json`) com verificação anti-drift stdlib-only.
6. Falta persistência local segura de credenciais/provedores (`B1.5`, `§21.2`) fora do SQLite, workspace e Git, com endpoints seguros que nunca exponham segredos em texto claro.

Este change é **100% backend + contrato** (não cria `frontend/` nem altera `bootstrap/slice1/`).

---

## 2. Decisões de Recorte Aprovadas (08/12/2026)

1. **Escopo `T1–T4` 100% backend + contrato, sem `frontend/`:**
   - **T1:** endurecimento da API HTTP existente + flags CLI (`v13`, `--at-version`, `--smoke-checks-file`, `--frontend-dist`) + contrato `contracts/udh-api.openapi.json` + teste anti-drift stdlib.
   - **T2:** fila limitada de jobs assíncronos (`202 Accepted`) + feed de eventos `GET /api/events?since_seq=N` + `POST /api/doctor/conformance`.
   - **T3:** cofre local de provedores/credenciais (`B1.5`, `§21.2`) fora do SQLite/workspace/Git + endpoints `/api/settings/providers*`.
   - **T4:** integração final, regressão completa, R2/F-02 `PASS` e fechamento documental.
   - A exposição HTTP de Changes 5–8 (`FE-11`–`FE-21`) e a criação de `frontend/` ficam para changes subsequentes (com `frontend/` desenvolvido em worktree dedicada).
2. **Retrocompatibilidade de `verify` / `smoke` / `preview/start` com Jobs `202`:**
   - Preservar o comportamento síncrono padrão quando chamados sem opt-in (mantendo 100% de compatibilidade com [tests/test_guided_ui.py](../../../tests/test_guided_ui.py)).
   - Habilitar `202 Accepted` explicitamente via `"async": true` no corpo **ou** via `POST /api/jobs` (com `POST /api/doctor/conformance` já nascendo `202 Accepted` por padrão).
3. **Preservação integral de `Policy v2` ([udh/core/policy.py](../../../udh/core/policy.py)):**
   - Manter `udh/core/policy.py` intocada no Change 9 para não alterar `policy_v2_sha256()`, evitando invalidar conformances (`STALE`, conforme `B1.5`) e preservando [tests/test_policy_v2_and_doctor.py](../../../tests/test_policy_v2_and_doctor.py).
   - O gate autoritativo de entrega continua em `CoreService.delivery_summary()['can_deliver']` + `CoreService.deliver_run()`.
4. **Provedores suportados em T3 (`B1.5` / `§21.2`):**
   - Restrito aos 3 backends reais já existentes no `InferenceGateway`: `local_discovery` (Ollama loopback), `openrouter_free` e `opencode_zen_free`, sem abrir provedores pagos ou novos endpoints upstream no gateway.
   - Verificação 100% offline nos testes via `connection_factory` injetável, sem credenciais reais e sem rede aberta.

---

## 3. Visão Geral dos Incrementos (`T1–T4`)

> **Regra de processo:** Apenas **T1** possui contrato fechado e lista fechada de arquivos permitidos nesta proposta. **T2**, **T3** e **T4** exigem deltas explícitos de contrato e arquivos permitidos aprovados (com revisão R2/F-02 documental) antes de iniciar a respectiva implementação.

1. **T1 — Endurecimento da API HTTP existente, CLI `web`/`init`, `--frontend-dist` e OpenAPI 3.1 (`C9-01`):** especificado integralmente na Seção 5 abaixo.
2. **T2 — Fila limitada de Jobs Assíncronos (`202 Accepted`) e Feed de Eventos (`C9-02`, [delta T2](t2-async-jobs-and-events.md), concluído e verificado em `52bc9d1` + `aec4936`):** novo módulo [`udh/web/jobs.py`](../../../udh/web/jobs.py) com `JobManager` limitado (`503 JOB_QUEUE_FULL`/`JOB_MANAGER_STOPPING`), estados fechados (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`), idempotência por `(kind, request_id)`, cancelamento cooperativo/rollback de preview e parada limpa no `GuidedWebServer.stop()`, buffer monotônico de eventos (`GET /api/events?since_seq=N`), `GET/POST /api/jobs`, `GET /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/cancel`, `POST /api/doctor/conformance` (`202`) e suporte opt-in `"async": true` em `verify`/`smoke`/`preview/start` sob `Host`/`Origin`/`Sec-Fetch-Site`/`X-UDH-Token` (sem `EventSource`, WebSocket ou cookie), além da paridade OpenAPI `18` rotas / `20` operações e `SmokeResponse.additionalProperties=false`.
3. **T3 — Provedores e Cofre Local de Credenciais (`B1.5`, `§21.2`, `C9-03`, concluído e verificado em `081692d` + `5038e71` com [delta T3](t3-providers-and-credentials.md)):** módulo `udh/execution/providers.py` (100% stdlib) com `ProviderCredentialStore` fora do SQLite/workspace/Git (`0700`/`0600`, `O_NOFOLLOW`, escrita atômica, falha fechada em symlink ou permissão insegura), integração com `InferenceGateway` (`secret_resolver`) e `doctor` (`INDISPONÍVEL` sem relaxar política quando auth/endpoint falhar), redação estrita `DEF-04` (nenhum segredo em texto claro em respostas, logs ou erros) e endpoints `/api/settings/providers`, `/api/settings/providers/{provider_id}` (`PUT`/`DELETE`) e `/api/settings/providers/{provider_id}/test`.
4. **T4 — Integração final, regressão completa e fechamento (`C9-04`, [checklist T4](t4-release-and-verification.md), candidato `14e21e5` `READY_FOR_HUMAN_APPROVAL`):** versão final `"0.9.0"` em `contracts/udh-api.openapi.json` e `tests/test_openapi_contract.py`, verificação integral em Debian 13 nativo (`18/18` estrutura, `458/458` complementares `0` skips, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` ATs selados `0` infra), revisão independente final R2/F-02 `PASS` (`0/0/0`), sincronização documental e [`verification-summary.json`](verification-summary.json) (`<= 32 KiB`); aguardando aprovação humana explícita para merge em `main`.

---

## 4. Fora de Escopo e Invariantes de Preservação

### Fora de escopo neste change
- Criação de `frontend/` ou qualquer código React/TypeScript/Node/Vite (planejado para Change 10+ em worktree dedicada).
- Exposição HTTP dos fluxos dos Changes 5–8 (`FE-11` a `FE-21`: discovery, planos/DAG, protected apps `v11`, exportação `v12`, dependências `v13`, `docs/` e skills).
- Multi-projeto/workspace, explorador/editor de arquivos, navegador Git, chat contextual, `UX-02` (`FE-23`–`FE-27`).
- SSE/WebSocket no servidor HTTP da UI, provedores pagos, terceiro agente (`Codex`), `Memorix`, `LLM Judge` consultivo, instalador `B1.4` e estudo `UX-04`.

### Arquivos e invariantes protegidos (PROIBIDO ALTERAR)
1. **`bootstrap/slice1/**` e selos `v1–v6`:** rigorosamente intocados.
2. **Arquivos protegidos do Core e manifestos OCI:** `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py` e `runtime/*.json` permanecem intocados.
3. **Documentos históricos/baseline:** os 4 arquivos verificados por SHA-256 em `tests/test_repo_structure.py` permanecem intocados.
4. **Fronteiras estruturais (`REPO-STRUCTURE.md`):**
   - `udh/` mantém exatamente os 4 arquivos de topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e os 9 subpacotes existentes (zero novos subpacotes na raiz de `udh/`, zero shims, zero arquivos não-`.py` sob `udh/`).
   - Zero dependências externas (`pyproject.toml` com `dependencies = []`; 100% Python 3 stdlib).
   - `contracts/udh-api.openapi.json` fica fora de `udh/`, sob `contracts/` (entrada já prevista na allowlist de `tests/test_repo_structure.py`), sem criar pasta `frontend/` vazia.
5. **Segurança `B1.7` e `B3.6`:** jamais relaxar validação de `Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token` (nunca cookie nem query string em `/api/*`), `Transfer-Encoding`, `DUPLICATE_CHECK_HEADERS` ou isolamento do preview `p-<24hex>.localhost`.

---

## 5. Contrato Fechado e Critérios Verificáveis de T1 (`C9-01`)

### 5.1 Arquivos permitidos em T1
- **Modificados:**
  - `udh/core/transitions.py`
  - `udh/core/store.py`
  - `udh/core/service.py`
  - `udh/execution/doctor.py`
  - `udh/web/server.py`
  - `udh/app.py`
  - `tests/test_guided_ui.py` *(apenas adições de cobertura; proibido enfraquecer ou remover asserções existentes)*
  - `tests/test_app_cli.py` *(apenas adições de cobertura; proibido enfraquecer ou remover asserções existentes)*
- **Novos:**
  - `contracts/udh-api.openapi.json`
  - `tests/test_openapi_contract.py`
  - `tests/test_web_api_hardening.py`

### 5.2 Requisitos fechados de T1

1. **`POST /api/runs/{id}/start` com `trust_store`:**
   - Em `udh/web/server.py`, passar `trust_store=self.app.trust_store` em `self.app.core_service.start(...)`, habilitando início via HTTP de runs gerenciados (`v6+`) com autorização `TicketStore.authorize_start` (mantendo `409 STATE_CONFLICT` quando pré-condições de ticket/seal não forem satisfeitas).
2. **`404 RUN_NOT_FOUND` para run inexistente (`v4+`):**
   - Definir `NotFoundError(CoreError)` em `udh/core/transitions.py`.
   - Em `SQLiteStore._load_v4` (`udh/core/store.py`), lançar `NotFoundError('Execução não encontrada.')` quando `SELECT * FROM "runs" WHERE id = ?` não retornar linha (preservando `CoreError` puro nos caminhos legados `v1–v3`).
   - Em `udh/web/server.py:_handle_ui`, capturar `NotFoundError` antes de `CoreError` e responder `404` com `reason_code='RUN_NOT_FOUND'` e `category='FUNCTIONAL_FAILURE'` no envelope padrão `ADR-025` (`{error, reason_code, explanation}`).
   - UUID malformado (não canônico) continua retornando `400 CORE_CONTRACT_ERROR`.
3. **JSON estrito contra chaves duplicadas na borda HTTP (`_read_json_body`):**
   - Sem alterar `udh/core/domain.py:strict_json_loads`, implementar em `udh/web/server.py` verificação estrita de chaves duplicadas via `object_pairs_hook` fail-closed antes ou após validação contra `NaN`/`Infinity`/`-Infinity`, retornando `400 INVALID_JSON` (`category='FUNCTIONAL_FAILURE'`) para objetos JSON com chaves repetidas em qualquer nível.
4. **`GET /api/runs` paginado/filtrado, `GET /api/doctor`, `db_path` em `/api/overview` e guarda `pwd`:**
   - Em `udh/core/store.py` e `udh/core/service.py`, adicionar `query_runs(*, state=None, spec_id=None, ticket_id=None, limit=50, offset=0) -> dict`:
     - Validações fail-closed (`CoreError`): `state` em `VALID_V4_STATES` quando fornecido; `spec_id` e `ticket_id` texto não vazio quando fornecidos; `limit` inteiro estrito `1..200`; `offset` inteiro estrito `>= 0`.
     - Suporta bancos `v1–v13` em leitura consistente; ordenação determinística `created_at DESC, id DESC`; retorna `{'runs': list[Run], 'total': int, 'limit': int, 'offset': int, 'has_more': bool}`.
     - `SQLiteStore.list_runs(limit=100)` e `CoreService.list_runs(limit=100)` permanecem intactos para retrocompatibilidade.
   - Em `udh/web/server.py`, adicionar `GET /api/runs`:
     - Query params permitidos apenas: `state`, `spec_id`, `ticket_id`, `limit`, `offset`. Parâmetro desconhecido, repetido, vazio inválido ou fora de faixa retorna `400 INVALID_QUERY` (envelope `ADR-025`).
     - Retorna `200 OK` com `{'runs': [<resumo de run>], 'total': int, 'limit': int, 'offset': int, 'has_more': bool}` (mesmos campos de item de `/api/overview`: `run_id`, `spec_id`, `spec_version`, `ticket_id`, `mode`, `state`, `revision`, `created_at`). Métodos diferentes de `GET` → `405 METHOD_NOT_ALLOWED`.
   - Em `GET /api/overview` (`udh/web/server.py`):
     - Passar `db_path=str(self.app.core_service.store.path)` se `self.app.core_service.store.path.is_file()` (senão `None`) para `self.app.core_service.doctor(...)`, mantendo exatamente as mesmas chaves do payload JSON de `200 OK`.
   - Em `udh/web/server.py`, adicionar `GET /api/doctor`:
     - Query param permitido apenas: `include_db` em `('true', 'false')` (padrão `'true'`). Qualquer parâmetro extra, repetido ou inválido retorna `400 INVALID_QUERY`.
     - Quando `include_db=true` e o arquivo DB existir, passa `db_path`; caso contrário `db_path=None`.
     - Retorna `200 OK` com `{'raw': doctor_raw, 'health': explain_doctor_report(doctor_raw)}`. Métodos diferentes de `GET` → `405 METHOD_NOT_ALLOWED`.
   - Em `udh/execution/doctor.py`:
     - Tornar `import pwd` seguro fora de POSIX (`try: import pwd except ImportError: pwd = None`), mantendo comportamento inalterado em Linux e retornando diagnóstico estruturado (sem `ModuleNotFoundError` ao importar) fora de POSIX.
5. **`delivery_summary` honesto (`ADR-028`):**
   - Em `udh/core/service.py:delivery_summary`: derivar `environment_verified` de `smoke_report.get('environment_verified')` quando `smoke_verified is True` e `isinstance(..., str)` não vazio; caso contrário retornar `None` (nunca retornar literal fixo `'linux-x86_64-podman-rootless-offline'` quando nenhum smoke passou).
6. **CLIs `udh.app` (`init`/`web`) e `udh.web.server` + `--frontend-dist` seguro:**
   - `udh/app.py`:
     - `udh init --schema-version`: aceitar `('1', '4', '13')` (mantendo padrão `'4'`). Quando `'13'`, inicializar `v4` em banco novo e executar `migrate_v5`..`migrate_v13` em sequência (se já existir banco, validar compatibilidade sem downgrade).
     - `udh web`: adicionar `--schema-version` `('4', '13')` (padrão `'4'` ao criar DB novo; preserva bancos existentes `v4–v13`), `--at-version` (`AT_VERSION_RE`), `--smoke-checks-file` (arquivo regular sem symlink validado por `parse_trusted_smoke_checks`), `--frontend-dist` (diretório estático validado).
   - `udh/web/server.py`:
     - `GuidedWebServer.__init__` aceita `frontend_dist_dir: str | Path | None = None`. Quando informado: valida que não é symlink e é diretório real contendo `index.html` regular (não symlink), senão lança `CoreError`.
     - Servir estáticos em `_handle_ui` quando `frontend_dist_dir` estiver definido: somente `GET`/`HEAD`, nunca interceptando `/api/*`; `/` resolve `index.html`; demais caminhos mapeiam de forma relativa estrita dentro de `frontend_dist_dir` (rejeitando `..`, `\`, NUL, segmentos vazios/ocultos iniciados por `.` e symlinks via `os.O_NOFOLLOW` / `lstat` em cada componente), limite máximo de `4 MiB` por arquivo e allowlist fechada de extensões/MIME (`.html`, `.js`, `.mjs`, `.css`, `.svg`, `.png`, `.ico`, `.woff2`, `.json`, `.txt`), aplicando `_ui_security_headers()` em todas as respostas `200`. Caminhos ausentes ou fora da allowlist retornam `404 NOT_FOUND` (sem listar diretórios).
     - Quando `frontend_dist_dir is None`, mantém fallback integral para `udh/web/ui.py` (`/`, `/assets/app.css`, `/assets/app.js`).
     - `udh/web/server.py:main` ganha as mesmas flags `--schema-version {4,13}` (padrão `'4'`), `--at-version`, `--smoke-checks-file` e `--frontend-dist`.
7. **Contrato OpenAPI 3.1 JSON (`contracts/udh-api.openapi.json`) + `tests/test_openapi_contract.py`:**
   - Criar `contracts/udh-api.openapi.json` em JSON puro OpenAPI `3.1.0`, documentando todas as rotas `/api/*` ativas após T1 (`/api/overview`, `/api/doctor`, `/api/runs`, `/api/runs/{run_id}`, `/api/runs/{run_id}/start|block|unblock|verify|smoke|deliver|preview/start`, `/api/previews/{preview_id}/grant|stop`), esquema de segurança `ApiTokenAuth` (`type: apiKey`, `in: header`, `name: X-UDH-Token`), parâmetros, request bodies e responses com envelope `ADR-025`.
   - Criar `tests/test_openapi_contract.py` (100% stdlib) verificando: JSON válido sem chaves duplicadas/NaN, `openapi == "3.1.0"`, integridade de todos os `$ref` locais, cobertura exata das rotas/métodos reais servidos por `GuidedWebServer` (zero rota fantasma, zero rota `/api/*` descoberta no código fora do OpenAPI) e validação de respostas ao vivo contra o contrato.

### Critérios de entrega do Change 9

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C9-01 | Endurecimento HTTP (`start` com `trust_store` em managed run `v6+`, `404 RUN_NOT_FOUND`, JSON estrito sem chaves duplicadas, `GET /api/runs` paginado/filtrado, `GET /api/doctor`, `overview` com `db_path`, guarda `pwd`, `delivery_summary` honesto, `init/web` `v13` + `--at-version` + `--smoke-checks-file` + `--frontend-dist` anti-symlink/anti-traversal) + `contracts/udh-api.openapi.json` validado sem drift. | `tests/test_web_api_hardening.py`, `tests/test_openapi_contract.py`, `tests/test_guided_ui.py`, `tests/test_app_cli.py` |
| C9-02 | Fila limitada de jobs `202 Accepted` (`GET/POST /api/jobs`, `cancel`, `GET /api/events?since_seq=N`, `POST /api/doctor/conformance`, `"async": true` opt-in mantendo retrocompatibilidade síncrona). | Delta T2 + `tests/test_web_jobs.py` + atualização OpenAPI |
| C9-03 | Cofre local seguro de provedores/credenciais `B1.5`/`§21.2` (`local_discovery`, `openrouter_free`, `opencode_zen_free`), redação `DEF-04`, integração `doctor`/`InferenceGateway` e endpoints `/api/settings/providers*` testados 100% offline. | Delta T3 + `tests/test_providers_and_credentials.py` + atualização OpenAPI |
| C9-04 | Regressão integral na branch dedicada e fechamento sincronizado. | Delta/checklist T4 + suíte completa `0` skips + `doctor --conformance` + `4/4` POCs + `50/50` ATs + R2/F-02 `PASS` + `verification-summary.json <= 32 KiB` |

---

## 6. Condições para Fechar o Change

1. Todos os incrementos **T1–T4** aprovados (com deltas explícitos antes de T2, T3 e T4) e verificados por testes complementares.
2. **Guarda estrutural:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → `PASS` (`0` falhas, `0` skips).
3. **Suíte complementar completa:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test` → `427+` + novos testes `PASS` (`0` skips).
4. **Conformance e POCs:** `python3 scripts/dev.py conformance` (`READY`) e `python3 scripts/dev.py pocs` (`4/4` `PASS`).
5. **Regressão selada congelada:** `50/50` AT selados (`v1–v6`, `0` infra) executados sobre o commit candidato em Debian 13 nativo.
6. **Preservação confirmada:** `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py runtime` vazio, e SHA-256 dos 4 arquivos históricos/baseline intactos.
7. **Revisão independente R2/F-02 `PASS`** em cada marco e no fechamento (sessão limpa sem memória da escrita do código).
8. **Sincronização documental completa** (`STATE.md`, `MEMORY.md`, `README.md`, `AGENTS.md`, `openspec/project.md`, `docs/architecture/REPO-STRUCTURE.md` se aplicável e `openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json <= 32 KiB`) antes da integração em `main`.
