# Estado do projeto

30/12/2026. **FE-23 T1 (`frontend-multi-project-v1`) verificada na branch `feat/frontend-multi-project-v1` — aguardando Portão 2.** [Proposta](openspec/changes/frontend-multi-project-v1/proposal.md) · [Delta](openspec/changes/frontend-multi-project-v1/t1-multi-project-registry-and-switch.md) · [Tarefas](openspec/changes/frontend-multi-project-v1/tasks.md) · [Resumo](openspec/changes/frontend-multi-project-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` e `origin/main` seguem em `8ed976c` (OpenAPI `1.4.0`, `94/101`) até aprovação do Portão 2 da FE-23 T1 (OpenAPI `1.5.0`, `97/105`).

## Confirmado

- **`main` (`8ed976c`):** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4`, **FE-25 T1** (`5b40360`) e **FE-25 T2** (`b8ffaf4`, OpenAPI `1.4.0` `94/101`).
- **Candidato FE-23 T1 (`383e9b6`, OpenAPI `1.5.0` `97/105`):** `ProjectRegistry`, `--projects-root`, isolamento `core/udh.sqlite` `v13` + `core/trust_store/` + `workspace/`, bloqueio `409 PROJECT_SWITCH_BUSY` (incluindo `ProtectedAccess`), `ProjectSwitcher` + `NewProjectDialog`, `0` deps novas.
- **Gates de `383e9b6`:** estrutura `25/25`, frontend `100/100` (`14/14`, `lint`/`format`/`typecheck`/`build` `PASS`), conformance `READY` (`pi` `1.2.0`, `opencode` `1.18.35`), POCs `4/4`, complementar `633/633` (`58` módulos, `0` skips), `50/50` ATs selados (`714` auditorias, `0` infra), Firefox `153.8.0esr` `PASS` e R2/F-02 Pass 2 `PASS` (`0/0/3/3`).

## Próxima tarefa

- **Portão 2 de FE-23 T1:** aprovar integração (fast-forward em `main`) e publicação de `feat/frontend-multi-project-v1` (`383e9b6` + fechamento documental). Depois, planejar `FE-23 T2`, `FE-24` ou `FE-26`.
