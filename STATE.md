# Estado do projeto

Atualizado: 07/12/2026. **Fase B (`udh-domain-modularization`) verificada na branch `feat/udh-domain-modularization` (`ebc2ade`), aguardando aprovação para fast-forward em `main`** (base `bfd6f0f`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura modular e CLI (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** `udh/` organizado em 4 entrypoints + 9 subpacotes (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`), guarda em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only.
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py)).
- **Imagens OCI dedicadas (`udh/execution/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (reconstruída offline para o layout modular).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).

## Pendente

- **Fechamento do change atual:** aprovação humana para integrar `feat/udh-domain-modularization` em `main` por fast-forward e remover `/tmp/udh-wt-udh-modularization`.
- **Demais itens do produto:** `UX-04` (após modularização), terceiro agente (`Codex`), interop de navegador em `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Integrar `udh-domain-modularization` em `main` após aprovação humana e iniciar Change 9 / `UX-04`.

## Verificação

- **Candidato `udh-domain-modularization` (`ebc2ade`, Debian 13 nativo):** `17/17` estrutura (`0,944 s`), `427/427` complementares (`0` skips, `217,669 s`), `doctor --conformance` `READY` (`./bin/udh` e `scripts/dev.py`), `4/4` POCs (`24,354 s`), `50/50` AT selados (`0` infra, `339,64 s`), `provision` reconstruída offline (`sha256:db48ed46...`) e R2/F-02 `PASS` (`0 BLOCKER`, `0 MAJOR`, `0 MINOR`). [Resumo](openspec/changes/udh-domain-modularization/verification-summary.json)
- **Base em `main` (`bfd6f0f`, Debian 13 nativo):** `app-structure-and-cli-entrypoint` integrado com `15/15` estrutura, `425/425` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json)
- **Correções E2E (`b5446b9`):** `410/410` complementares (`0` skips), `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)
- **Change 8 (`efe6472`):** `406/406` complementares, `50/50` AT selados e R2/F-02 `PASS`. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)
