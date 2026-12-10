# Estado do projeto

10/12/2026. **Change 10** na branch `feat/change10-http-api-full-backend-exposure`: T1 e T2 verificadas e fechadas (T2 em `21d3a92`, R2/F-02 `PASS`). Change 9 (`14e21e5`) está em `main`.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).
- **Change 9 integrado em `main` (`14e21e5`):** API HTTP endurecida, OpenAPI `0.9.0` ([`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json), `21` rotas / `24` ops), [`udh/web/jobs.py`](udh/web/jobs.py) (`202`, eventos, cancelamento) e [`udh/execution/providers.py`](udh/execution/providers.py) (cofre local `0700`/`0600` fora do Git/SQLite, redação `DEF-04`, `/api/settings/providers*`, `InferenceGateway`/`doctor`).

## Pendente

- **Futuro produto:** concluir exposição HTTP dos Changes 5–8, depois tratar `frontend/` em worktree dedicada, `UX-04`, `Codex`, interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Redigir e aprovar o delta T3 `t3-plans-orchestration-and-review.md` com revisão documental R2/F-02 `PASS` e aprovação humana antes de codificar. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)

## Verificação

- **Change 10 T2 (`21d3a92`):** OpenAPI `0.10.0-t2` (`42` rotas / `46` operações). `19/19` estrutura, `67/67` focados (`0` skips), `483/483` complementares (`0` skips), preflight `READY`, `4/4` POCs, `50/50` ATs selados (`0` infra) e R2/F-02 de código `PASS` (`0` BLOCKER, `0` MAJOR, `2` MINOR não bloqueantes). [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)
- **Change 10 T1 (`f6cb1b7`):** `19/19` estrutura, `56/56` focados e `466/466` complementares (`0` skips), R2/F-02 `PASS`. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)
- **Change 9 integrado em `main` (`14e21e5`, Debian 13 nativo):** `18/18` estrutura (`1,798 s`), `458/458` (`0` skips, `232,518 s`), `doctor --conformance` `READY`, `4/4` POCs (`24,381 s`), `50/50` ATs (`0` infra, `407,48 s`), R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json)
- **T1–T3 anteriores na branch (`fb20919`, `52bc9d1`+`aec4936`, `081692d`+`5038e71`):** endurecimento HTTP/CLI `v13`, jobs `202` e cofre `B1.5` (`440/440`, `451/451`, `458/458` `0` skips, R2/F-02 `PASS`).
- **Correções Gateway/OpenCode (`5b95425`, Debian 13 nativo):** clamp de tokens e `tool_error_count`; `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS` (`0/0/0`) e teste live HEL 0.1.3.
- **Fase B integrada em `main` (`c8ef041`, Debian 13 nativo):** `17/17` estrutura, `427/427` complementares, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS`. [Resumo](openspec/changes/udh-domain-modularization/verification-summary.json)
- **Marcos anteriores em `main`:** Fase A (`bfd6f0f`, `425/425`), `e2e-integration-fixes` (`b5446b9`, `410/410`) e Change 8 (`efe6472`, `406/406`).
