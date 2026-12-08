# Estado do projeto

Atualizado: 08/12/2026. **Fases A (`bfd6f0f`), B (`c8ef041`) e correções de nuvem/OpenCode (`5b95425`) integradas em `main`** (após Changes 1–8 + `e2e-integration-fixes`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).
- **Change 9 T1–T3 na branch (`fb20919`, `52bc9d1`, `aec4936`, `081692d`, `5038e71`):** API HTTP endurecida, [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json) (`21` rotas / `24` ops), [`udh/web/jobs.py`](udh/web/jobs.py) (`202`, eventos, cancelamento) e [`udh/execution/providers.py`](udh/execution/providers.py) (cofre local `0700`/`0600` fora do Git/SQLite, redação `DEF-04`, `/api/settings/providers*`, integração `InferenceGateway`/`doctor`).

## Pendente

- **Change 9 (`T4` na branch):** regressão completa (`doctor --conformance`, `4/4` POCs, `50/50` ATs selados `v1–v6`), revisão R2/F-02 final e integração em `main`.
- **Futuro produto:** Change 10 (`frontend/` em worktree dedicada), `UX-04`, `Codex`, interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Executar **T4 (`C9-04`)** na branch `feat/change9-core-api-hardening-jobs-and-providers` (regressão `50/50` ATs selados, `4/4` POCs, `doctor --conformance`, R2/F-02 final e merge em `main`).

## Verificação

- **Change 9 T2–T3 na branch (`52bc9d1`+`aec4936`, `081692d`+`5038e71`, Debian 13):** T2 (`451/451`, R2/F-02 `PASS`); T3 ([`udh/execution/providers.py`](udh/execution/providers.py), OpenAPI `21/24`, `doctor`/`Gateway`) com `18/18` estrutura (`1,831 s`), `31/31` focados (`7,493 s`), `458/458` complementares (`0` skips, `197,179 s`) e R2/F-02 `PASS` (`0/0/0`).
- **Change 9 T1 na branch (`fb20919`, Debian 13 nativo):** endurecimento HTTP/CLI `v13` + OpenAPI 3.1; `18/18` estrutura, `440/440` (`0` skips), R2/F-02 `PASS` (`0/0/1`).
- **Correções Gateway/OpenCode (`5b95425`, Debian 13 nativo):** clamp de tokens e `tool_error_count`; `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS` (`0/0/0`) e teste live HEL 0.1.3.
- **Fase B integrada em `main` (`c8ef041`, Debian 13 nativo):** `17/17` estrutura, `427/427` complementares, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS`. [Resumo](openspec/changes/udh-domain-modularization/verification-summary.json)
- **Marcos anteriores em `main`:** Fase A (`bfd6f0f`, `425/425`), `e2e-integration-fixes` (`b5446b9`, `410/410`) e Change 8 (`efe6472`, `406/406`).
