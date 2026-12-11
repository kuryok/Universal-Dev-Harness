# Estado do projeto

11/12/2026. **Change 10** em `feat/change10-http-api-full-backend-exposure`. T1–T4 verificadas e fechadas na branch. T4 em `db7d761` (código `07920f7` + re-pin OCI aprovado), OpenAPI `0.10.0-t4` (78 rotas / 85 operações). Change 9 (`14e21e5`) integrado em `main`. Fechamento documental da T4 em `d0b824c`.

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

Aprovar o [delta T5](openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md) de dependências/Provision HTTP (7 rotas, 3 jobs; contrato proposto 85/92). R2/F-02 documental PASS em 11/12 (0/0/0); aprovação humana pendente. Implementação T5/T6 e integração em main não executadas. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)

## Verificação

- **Documentação T5 (11/12):** estrutura 21/21 e OpenAPI 3/3 em cópia limpa; loopback exigiu permissão fora do sandbox. R2/F-02 documental PASS (0/0/0); gates de implementação não executados.
- **T4 (`db7d761`, 11/12):** `21/21` estrutura, `66/66` focados, `525/525` complementares (`0` skips, `617,797 s`), conformance `READY`, POCs `4/4`, aceites selados `50/50` (`714` chamadas, `0` infra, limpeza) e R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/http-api-full-backend-exposure/verification-summary.json)
- **Ambiente:** re-pin aprovado dos manifestos OpenCode/Provision em `db7d761`; OpenSpec 2.1.1 recuperado offline do cache, Node 22.23.3. Suíte completa em cópia limpa, guarda estrutural antes do teste que gera `oom`; mesmos 525 casos do discover. Primeira rodada: duas falhas (resíduo e espera Provision de 10 s); ambas passaram na rodada completa final, sem alterar testes. Diretórios do ambiente no workspace preservados.

- **Change 9 integrado em `main` (`14e21e5`, Debian 13 nativo):** `18/18` estrutura (`1,798 s`), `458/458` (`0` skips, `232,518 s`), `doctor --conformance` `READY`, `4/4` POCs (`24,381 s`), `50/50` ATs (`0` infra, `407,48 s`), R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json)
