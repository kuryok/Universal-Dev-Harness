# Estado do projeto

30/12/2026. **FE-23 T1 (`frontend-multi-project-v1`) integrada em `main` e publicada no GitHub após Portão 2.** [Proposta](openspec/changes/frontend-multi-project-v1/proposal.md) · [Delta](openspec/changes/frontend-multi-project-v1/t1-multi-project-registry-and-switch.md) · [Tarefas](openspec/changes/frontend-multi-project-v1/tasks.md) · [Resumo](openspec/changes/frontend-multi-project-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` sincronizada com `origin/main` via fast-forward a partir de `8ed976c` (OpenAPI **`1.5.0`**, `97` rotas / `105` operações).

## Confirmado

- **`main`:** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4`, **FE-25 T1** (`5b40360`), **FE-25 T2** (`b8ffaf4`, OpenAPI `1.4.0` `94/101`) e **FE-23 T1** (`383e9b6`, OpenAPI **`1.5.0`** `97/105`, `ProjectRegistry`, `--projects-root`, bloqueio `409` fail-closed incluindo `ProtectedAccess`, `ProjectSwitcher` + `NewProjectDialog`, `0` deps novas).
- **Gates FE-23 T1 em `383e9b6`:** estrutura `25/25`, frontend `100/100` (`14/14`, `lint`/`format`/`typecheck`/`build` `PASS`), conformance `READY` (`pi` `1.2.0`, `opencode` `1.18.35`), POCs `4/4`, complementar `633/633` (`58` módulos, `0` skips), `50/50` ATs selados (`714` auditorias, `0` infra), Firefox `153.8.0esr` `PASS` (headless `document.hasFocus()=false`) e R2/F-02 Pass 2 `PASS` (`0/0/3/3`).

## Próxima tarefa

- Escolher e abrir proposta T0 em branch dedicada: **`FE-23 T2`** (ciclo de vida / anexação de `git_dir` e `docs_root` por projeto), **`FE-24`** (explorador/editor de workspace) ou **`FE-26`** (painel Git).
