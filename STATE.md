# Estado do projeto

11/12/2026. **Change 10** em `feat/change10-http-api-full-backend-exposure`: T1–T5 verificadas e fechadas. T5: código `5480f65`, fechamento documental `516d54f`; Change 9 (`14e21e5`) permanece integrado em `main`. T6 e integração do Change 10 não executadas.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).
- **Change 9 integrado em `main` (`14e21e5`):** API HTTP endurecida, OpenAPI `0.9.0` ([`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json), `21` rotas / `24` ops), [`udh/web/jobs.py`](udh/web/jobs.py) (`202`, eventos, cancelamento) e [`udh/execution/providers.py`](udh/execution/providers.py) (cofre local `0700`/`0600` fora do Git/SQLite, redação `DEF-04`, `/api/settings/providers*`, `InferenceGateway`/`doctor`).

- **Change 10 T1–T5 na branch:** API dos fluxos de descoberta, planos, revisão, aplicativos/entregas e dependências; OpenAPI `0.10.0-t5` (85 rotas / 92 operações). T5 em `5480f65`: mediador opt-in, três jobs e projeções por modo.

## Pendente

Concluir Change 10/T6 (contrato 1.0.0 e integração), depois frontend em worktree dedicada, UX-04, Codex, interop WSL2, Chromium/Chrome, Memorix, Judge e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

[Checklist T6](openspec/changes/http-api-full-backend-exposure/t6-release-and-verification.md) revalidado com R2/F-02 documental PASS (0/0/0), pronto para aprovação humana. Portão 1 para execução/gates T6 pendente; Portão 2 para integração em main é posterior e separado. O contrato vigente permanece 0.10.0-t5. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)

## Verificação

- **Preparação T6:** R2 documental PASS (0/0/0), estrutura 21/21 e OpenAPI vigente 4/4; links íntegros e zero `.pyc`. Execução T6 não autorizada.
- **T5 (`5480f65`):** estrutura 21/21, focados 52/52, complementares 549/549 (0 skips), conformance READY, POCs 4/4, selados 50/50 (714 chamadas, 0 infra, limpeza) e R2/F-02 PASS (0/0/0). Full independente final 549/549 (0 skips; 649,380 s). [Resumo](openspec/changes/http-api-full-backend-exposure/verification-summary.json)
- **Incidentes preservados:** primeiro full com 1 skip por Node fora do PATH; primeira full independente 548/549, com Pi AGENT_STREAM_INTERRUPTED no doctor (causa não determinada). Isolado e full independente final passaram sem alterar fontes/testes/limites; sem afirmar estabilização comprovada.
- **Ambiente:** Debian 13 rootless offline; Node 22.23.3 e OpenSpec 2.1.1 locais. Cópias limpas, estrutura antes de `oom`, 549 casos únicos iguais ao discovery. Diretórios injetados do workspace preservados. Manifestos OCI permanecem no re-pin T4 aprovado; nenhuma alteração T5.
