# Estado do projeto

Atualizado: 08/12/2026. **Fases A (`bfd6f0f`), B (`c8ef041`) e correções de nuvem/OpenCode (`5b95425`) integradas em `main`** (após Changes 1–8 + `e2e-integration-fixes`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).
- **Change 9 T1 na branch dedicada (`fb20919`):** API HTTP endurecida (`start` com `trust_store`, `404 RUN_NOT_FOUND`, JSON estrito, `GET /api/runs`, `GET /api/doctor`, `--frontend-dist`, CLI `v13`) e [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json).

## Pendente

- **Change 9 (`T2–T4` na branch):** delta **T2** ([`t2-async-jobs-and-events.md`](openspec/changes/core-api-hardening-jobs-and-providers/t2-async-jobs-and-events.md)) com R2/F-02 documental `PASS`, aguardando aprovação para codificar `udh/web/jobs.py`; provedores `B1.5` (`T3`) e fechamento (`T4`) pendentes.
- **Futuro produto:** Change 10 (`frontend/` em worktree dedicada), `UX-04`, `Codex`, interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Aprovar o [delta T2](openspec/changes/core-api-hardening-jobs-and-providers/t2-async-jobs-and-events.md) (R2/F-02 documental `PASS`) para implementar `udh/web/jobs.py`, rotas `/api/jobs*` / `/api/events` / `/api/doctor/conformance`, OpenAPI 3.1 e `tests/test_web_jobs.py` na branch dedicada.

## Verificação

- **Change 9 T1 na branch dedicada (`fb20919`, Debian 13 nativo):** endurecimento HTTP (`start` com `trust_store`, `404 RUN_NOT_FOUND`, JSON sem chaves duplicadas, `GET /api/runs`, `GET /api/doctor`, guarda `pwd`, `delivery_summary` honesto, `init/web` `v13` + `--frontend-dist`) e [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json); `18/18` estrutura (`1,712 s`), `29/29` focados (`4,481 s`), `440/440` complementares (`0` skips, `192,099 s`) e R2/F-02 `PASS` (`0/0/1`).
- **Correções Gateway/OpenCode (`5b95425`, Debian 13 nativo):** clamp real de `max_tokens`/`max_completion_tokens` + `max_output_tokens=4096` (`udh/execution/gateway.py`) e `tool_error_count` recuperável (`udh/adapters/opencode.py`); `427/427` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra), R2/F-02 `PASS` (`0/0/0`) e validação live via HEL 0.1.3 (`openrouter_free`).
- **Fase B integrada em `main` (`c8ef041`, candidato `ebc2ade`, Debian 13 nativo):** `17/17` estrutura, `4/4` E2E completo em SQLite `v13`, `427/427` complementares, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/udh-domain-modularization/verification-summary.json)
- **Marcos anteriores em `main`:** Fase A (`bfd6f0f`, `425/425`, `50/50` ATs), `e2e-integration-fixes` (`b5446b9`, `410/410`, `50/50` ATs) e Change 8 (`efe6472`, `406/406`, `50/50` ATs).
