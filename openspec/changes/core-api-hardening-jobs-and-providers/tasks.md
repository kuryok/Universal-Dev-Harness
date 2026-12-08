# Tarefas — Change 9: Endurecimento da API HTTP, Jobs Assíncronos, OpenAPI 3.1 e Provedores (`B1.5`)

- **Branch dedicada:** `feat/change9-core-api-hardening-jobs-and-providers`
- **Base:** `main` (`95e4a24`) · [Proposta completa](proposal.md)

> **Nota para o implementador/revisor:** este change é **100% backend + contrato** (não criar `frontend/` agora). Nunca altere `bootstrap/slice1/**`, selos `v1–v6`, `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `runtime/*.json` nem os arquivos históricos/baseline verificados por SHA-256. Apenas **T1** tem contrato e arquivos fechados em [proposal.md](proposal.md); **T2–T4** exigem deltas explícitos aprovados antes de codificar.

- [x] **T0 — Reconciliação documental e abertura da especificação OpenSpec:**
  - Criar a branch dedicada `feat/change9-core-api-hardening-jobs-and-providers` a partir de `main` limpa (`95e4a24`).
  - Corrigir divergências reais em `openspec/project.md` (`B2.4` em fixture local vs egress público PyPI) e reconciliar `docs/frontend/*` com `main` (`b5446b9`, `bfd6f0f`, `c8ef041`, `5b95425`) e o erro factual de `strict_json_loads`.
  - Redigir `proposal.md` + este `tasks.md` com as 4 decisões aprovadas e contrato fechado `C9-01` para T1.
  - Sincronizar `STATE.md`, `MEMORY.md`, `AGENTS.md` e `README.md` respeitando limites estritos de linhas/palavras e validar links locais + `scripts/dev.py structure`.

- [x] **T1 — Endurecimento da API HTTP existente, CLI `v13`/`--frontend-dist` e OpenAPI 3.1 (`C9-01`, candidatos `8063358` + `fb20919`):**
  - [x] Definir `NotFoundError(CoreError)` em `udh/core/transitions.py`, lançá-la em `SQLiteStore._load_v4` quando run canônico não existir e mapear para `404 RUN_NOT_FOUND` em `udh/web/server.py`.
  - [x] Passar `trust_store=self.app.trust_store` em `POST /api/runs/{id}/start` (`udh/web/server.py`) para destravar runs gerenciados (`v6+`).
  - [x] Rejeitar chaves JSON duplicadas na borda HTTP (`udh/web/server.py:_read_json_body`) com `400 INVALID_JSON`, sem editar `udh/core/domain.py`.
  - [x] Implementar `query_runs` (`SQLiteStore`/`CoreService`), `GET /api/runs` paginado/filtrado (com limites int64/dígitos antes do `int()` e SQLite), `GET /api/doctor`, passagem de `db_path` em `GET /api/overview` e guarda de `import pwd` em `udh/execution/doctor.py`.
  - [x] Tornar `environment_verified` em `CoreService.delivery_summary` derivado honestamente de `smoke_report` verificado (`None` quando ausente).
  - [x] Estender `udh/app.py` (`init --schema-version 13`, `web --schema-version/--at-version/--smoke-checks-file/--frontend-dist`) e `GuidedWebServer(..., frontend_dist_dir=...)` com leitura estática segura anti-symlink/anti-traversal/allowlist MIME e fallback integral em `udh/web/ui.py`.
  - [x] Criar `contracts/udh-api.openapi.json` (OpenAPI 3.1 JSON) e `tests/test_openapi_contract.py` + `tests/test_web_api_hardening.py` + adições em `tests/test_guided_ui.py` e `tests/test_app_cli.py`.
  - [x] Rodar guarda estrutural (`18/18`), suíte focada (`29/29`), suíte complementar completa (`440/440` `PASS`, `0` skips com `UDH_TEST_OPENSPEC` + `UDH_TEST_DISCOVERY_PI=1`, `192,099s`) e revisão independente R2/F-02 `PASS` (`0` BLOCKER, `0` MAJOR, `1` MINOR).

- [x] **T2 — Fila limitada de Jobs Assíncronos (`202 Accepted`) e Feed de Eventos (`C9-02`, candidatos `52bc9d1` + `aec4936`):**
  - [x] Redigir e aprovar delta T2 ([`t2-async-jobs-and-events.md`](t2-async-jobs-and-events.md), R2/F-02 documental `PASS` `0/0/0` e aprovação humana).
  - [x] Implementar [`udh/web/jobs.py`](../../../udh/web/jobs.py), rotas em [`udh/web/server.py`](../../../udh/web/server.py), atualizar [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) (`18` rotas / `20` operações, `SmokeResponse.additionalProperties=false`), escrever [`tests/test_web_jobs.py`](../../../tests/test_web_jobs.py), estender [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py) e concluir verificação (`18/18` estrutura, `22/22` focados, `451/451` complementares `0` skips em `193,072s`) + R2/F-02 `PASS` (`0/0/0`).

- [x] **T3 — Provedores e Cofre Local de Credenciais (`B1.5`, `§21.2`, `C9-03`):**
  - [x] Redigir e aprovar delta T3 ([`t3-providers-and-credentials.md`](t3-providers-and-credentials.md) com **R2/F-02 documental `PASS`** e aprovação humana).
  - [x] Implementar [`udh/execution/providers.py`](../../../udh/execution/providers.py), integração `InferenceGateway`/`doctor`/HTTP, atualizar [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) (`21` rotas / `24` ops), escrever [`tests/test_providers_and_credentials.py`](../../../tests/test_providers_and_credentials.py) (100% offline) e concluir verificação + R2/F-02 `PASS` (`081692d` + `5038e71`: `18/18` estrutura, `31/31` focados, `458/458` complementares `0` skips, R2/F-02 `PASS` `0/0/0`).

- [ ] **T4 — Integração final, regressão completa e fechamento do Change 9 (`C9-04`, candidato `14e21e5` `READY_FOR_HUMAN_APPROVAL`):**
  - [x] Confirmar `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py udh/execution/gateway.py runtime` vazio e OpenAPI finalizado em `"version": "0.9.0"` (`21` rotas / `24` operações).
  - [x] Executar `python3 scripts/dev.py structure` (`18/18`, `1,798 s`), `python3 scripts/dev.py test` (`458/458`, `0` skips, `232,518 s`), `./bin/udh doctor --conformance` & `python3 scripts/dev.py conformance` (`READY`: `pi` + `opencode`), `python3 scripts/dev.py pocs` (`4/4` `PASS`, `24,381 s`) e `50/50` ATs selados (`v1–v6`, `0` infra, `407,48 s`) em Debian 13 nativo.
  - [ ] Executar revisão independente final R2/F-02 `PASS` (`0/0/0` concluído em `14e21e5`), registrar [`verification-summary.json`](verification-summary.json) (`<= 32 KiB` concluído), sincronizar documentos ativos (concluído) e integrar em `main` após aprovação humana *(pendente: aprovação humana para merge em `main`)*.

## Comandos rápidos de verificação

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```
