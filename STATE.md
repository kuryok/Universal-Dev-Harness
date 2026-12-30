# Estado do projeto

30/12/2026. **FE-25 T2 (`frontend-guided-openspec-revision-v1`) proposta na branch `feat/frontend-guided-openspec-revision-v1` — aguardando Portão 1.** [Proposta](openspec/changes/frontend-guided-openspec-revision-v1/proposal.md) · [Delta](openspec/changes/frontend-guided-openspec-revision-v1/t2-draft-revision.md) · [Tarefas](openspec/changes/frontend-guided-openspec-revision-v1/tasks.md).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` permanece sincronizada com `origin/main` em `d6bf0e0` (OpenAPI `1.3.0`, `93` rotas / `100` operações).

## Confirmado

- **`main` (`d6bf0e0`):** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4` e **FE-25 T1** (`5b40360`, OpenAPI `1.3.0`, `93/100`). [Evidências FE-25 T1](openspec/changes/frontend-guided-openspec-review-v1/verification-summary.json).
- **Gates de FE-25 T1 em `5b40360`:** estrutura `24/24`, conformance `READY` (`pi`, `opencode`), POCs `4/4`, suíte complementar `621/621` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` infra), frontend `93/93`, Firefox `153.8.0esr` `PASS` e R2/F-02 `PASS` (`0/0/6/3`).

## Próxima tarefa

- **Portão 1 de FE-25 T2:** aprovar proposta, delta (`POST .../change-requests/revise`, job `DISCOVERY_DRAFT_REVISION`, OpenAPI `1.4.0` `94/101`) e lista fechada; após aprovação, iniciar T2.1 no Core.
- **Na sequência (change separado após Portão 2 de T2):** `FE-23` (múltiplos projetos/workspaces no Core).
