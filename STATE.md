# Estado do projeto

30/12/2026. **FE-23 T1 (`frontend-multi-project-v1`) proposta na branch `feat/frontend-multi-project-v1` — aguardando Portão 1.** [Proposta](openspec/changes/frontend-multi-project-v1/proposal.md) · [Delta](openspec/changes/frontend-multi-project-v1/t1-multi-project-registry-and-switch.md) · [Tarefas](openspec/changes/frontend-multi-project-v1/tasks.md).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` e `origin/main` sincronizadas em `8ed976c` com **FE-25 T2** (OpenAPI **`1.4.0`**, `94` rotas / `101` operações).

## Confirmado

- **`main` (`8ed976c`):** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4`, **FE-25 T1** (`5b40360`, OpenAPI `1.3.0`, `93/100`) e **FE-25 T2** (`b8ffaf4`, OpenAPI **`1.4.0`**, `94/101`, job dedicado `DISCOVERY_DRAFT_REVISION`). [Resumo FE-25 T2](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json).
- **Gates FE-25 T2 em `b8ffaf4`:** estrutura `24/24`, frontend `94/94` (`13/13`), conformance `READY`, POCs `4/4`, complementar `623/623` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` infra), Firefox `153.8.0esr` `PASS` e R2/F-02 `PASS` (`0/0/3/4`).

## Próxima tarefa

- **Portão 1 de FE-23 T1:** aprovar proposta, delta (`ProjectRegistry`, `--projects-root`, `GET/POST /api/projects`, `GET /api/projects/{project_id}`, `POST /api/projects/{project_id}/select`, bloqueio `409`, OpenAPI `1.5.0` `97/105`, `ProjectSwitcher` + `NewProjectDialog`), alteração cirúrgica de `udh/web/server.py` protegido e lista fechada de arquivos. Após aprovação, iniciar T1.1.
