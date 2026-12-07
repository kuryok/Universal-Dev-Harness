# Estado do projeto

Atualizado: 07/12/2026. **Change `app-structure-and-cli-entrypoint` verificado na branch `feat/app-structure-and-cli-entrypoint` (`64434c2`), aguardando aprovação para fast-forward em `main`** (após Change 8 + `e2e-integration-fixes` em `main`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada; estrutura em [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- **Estrutura de aplicação e CLI unificada (`udh/app.py`, `bin/udh`, `scripts/dev.py`, `pyproject.toml`):** raiz limpa com [arquivo histórico](docs/legacy/README.md), guarda estrutural em [`tests/test_repo_structure.py`](tests/test_repo_structure.py) e CLI stdlib-only (`version`, `init`, `status`, `doctor`, `web`).
- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/package_store.py`](udh/package_store.py)).
- **Imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (manifestos separados fixados por digest).
- **Ciclo backend (`Change 5`–`Change 8`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9`, dependências offline (`B2.4`/`B2.5`) e leitura documental/skills (`DOC-01/02`, `SKILL-01/02`).

## Pendente

- **Fechamento do change atual:** aprovação humana para integrar `feat/app-structure-and-cli-entrypoint` em `main` por fast-forward e remover `/tmp/udh-wt-app-structure`.
- **Demais itens do produto:** `UX-04` (após estrutura/backend), terceiro agente (`Codex`), interop de navegador em `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Integrar `app-structure-and-cli-entrypoint` em `main` após aprovação humana e retomar `UX-04`.

## Verificação

- **Candidato `app-structure-and-cli-entrypoint` (`64434c2`, Debian 13 nativo):** `15/15` estrutura (`1,259 s`), `425/425` complementares (`0` skips, `183,951 s`), `doctor --conformance` `READY` (`scripts/dev.py` e `./bin/udh`), `4/4` POCs (`26,771 s`), `50/50` AT selados (`0` infra, `372,54 s`), 4 SHA-256 preservados e R2/F-02 `PASS` (`0 BLOCKER`, `0 MAJOR`, `4 MINOR`). [Resumo](openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json)
- **Base em `main` (`b5446b9`, Debian 13 nativo):** `410/410` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)
- **Change 8 (`efe6472`):** `406/406` complementares, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados e R2/F-02 `PASS`. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)
- **Change 7 (`bef127e`):** `341/341` complementares, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados e R2/F-02 `PASS`. [Resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)
