# Estado do projeto

Atualizado: 08/12/2026. **Fases A (`bfd6f0f`), B (`c8ef041`) e correções de nuvem/OpenCode (`5b95425`) integradas em `main`** (após Changes 1–8 + `e2e-integration-fixes`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).
- **Change 9 T1–T2 na branch (`fb20919`, `52bc9d1`, `aec4936`):** API HTTP endurecida, [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json) (`18` rotas / `20` ops), [`udh/web/jobs.py`](udh/web/jobs.py) (`202`, cancelamento, `/api/events`, `/api/doctor/conformance`, `"async": true` opt-in).

## Pendente

- **Change 9 (`T3–T4` na branch):** delta **T3** ([`t3-providers-and-credentials.md`](openspec/changes/core-api-hardening-jobs-and-providers/t3-providers-and-credentials.md)) com R2/F-02 documental `PASS`, aguardando aprovação para codificar `udh/execution/providers.py`; fechamento (`T4`) pendente.
- **Futuro produto:** Change 10 (`frontend/` em worktree dedicada), `UX-04`, `Codex`, interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Aprovar o [delta T3](openspec/changes/core-api-hardening-jobs-and-providers/t3-providers-and-credentials.md) (R2/F-02 documental `PASS`) para implementar `udh/execution/providers.py`, integração `doctor`/HTTP `/api/settings/providers*`, OpenAPI 3.1 e `tests/test_providers_and_credentials.py` na branch dedicada.

## Verificação

- **Change 9 T2 na branch (`52bc9d1` + `aec4936`, Debian 13 nativo):** [`udh/web/jobs.py`](udh/web/jobs.py), rotas `/api/jobs*`/`events`/`doctor/conformance`, `"async": true` opt-in e OpenAPI `18/20`; `18/18` estrutura (`1,713 s`), `22/22` focados (`4,340 s`), `451/451` complementares (`0` skips, `193,072 s`) e R2/F-02 `PASS` (`0/0/0`).
- **Change 9 T1 na branch (`fb20919`, Debian 13 nativo):** endurecimento HTTP/CLI `v13` + OpenAPI 3.1; `18/18` estrutura, `440/440` (`0` skips), R2/F-02 `PASS` (`0/0/1`).
- **Correções Gateway/OpenCode (`5b95425`, Debian 13 nativo):** clamp de tokens e `tool_error_count`; `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS` (`0/0/0`) e teste live HEL 0.1.3.
- **Fase B integrada em `main` (`c8ef041`, Debian 13 nativo):** `17/17` estrutura, `427/427` complementares, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS`. [Resumo](openspec/changes/udh-domain-modularization/verification-summary.json)
- **Marcos anteriores em `main`:** Fase A (`bfd6f0f`, `425/425`), `e2e-integration-fixes` (`b5446b9`, `410/410`) e Change 8 (`efe6472`, `406/406`).
