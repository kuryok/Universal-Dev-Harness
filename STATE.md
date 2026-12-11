# Estado do projeto

10/12/2026. **Change 10** em `feat/change10-http-api-full-backend-exposure`. T1–T3 fechadas. T4 candidata em `07920f7`, OpenAPI `0.10.0-t4` (78 rotas / 85 operações), sem aceite final. Change 9 (`14e21e5`) integrado em `main`.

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

Concluir gates no código final após aprovar correção do ambiente da [T4](openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md), autorizada em 10/12. Implementação em `5c31981`, correções R2 em `d80e07b`, proxy final `07920f7`. Sem integração em main. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)

## Verificação

- **T4 candidata (10/12):** `21/21` estrutura em cópia limpa e `66/66` focados; loopback permitido em execução ampliada. Conformance `NOT_READY` (Pi PASS; OpenCode `AGENT_MALFORMED_STREAM`). Full em cópia limpa (`744efb6`): 523 testes, 14 falhas, 5 erros, 6 skips. Node 22.23.3 localizado; falta OpenSpec 2.1.1. POCs abortaram no POC-03. Código revalidado sem achados; base anterior reproduz falhas OpenCode/Provision. Gates finais pendentes; sem PASS formal R2.
- **Selados T4 (`3046ef1`):** 50/50, 714 chamadas, zero infra, limpeza confirmada. Regressão não executada no último ajuste HTTP `07920f7`. Workspace contém diretórios de ambiente fora da allowlist; não alterados.

- **Change 10 T3 (`8cfd4b5`):** `20/20` estrutura, `495/495` complementares (`0` skips), conformance `READY`, `4/4` POCs, `50/50` aceites selados (`0` infra), R2/F-02 `PASS` (`0/0/2`). [Resumo](openspec/changes/http-api-full-backend-exposure/verification-summary.json)
- **Change 9 integrado em `main` (`14e21e5`, Debian 13 nativo):** `18/18` estrutura (`1,798 s`), `458/458` (`0` skips, `232,518 s`), `doctor --conformance` `READY`, `4/4` POCs (`24,381 s`), `50/50` ATs (`0` infra, `407,48 s`), R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json)
