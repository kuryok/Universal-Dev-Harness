# Estado do projeto

16/12/2026. **T1, T2 e T3 de `managed-local-git` integradas em `main`; delta T4 proposto na branch dedicada `feat/managed-local-git-t4`, aguardando aprovação humana explícita antes de alterar código.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências de T1–T3 em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T1–T3 integradas em `main` (`e58da12`):** `PlanBranch` (`refs/udh/plan/`, `refs/udh/promoted/`, `refs/udh/abandoned/`), `promote_plan`, `abandon_plan` e `plan_git_status` (`managed_local_git=False` padrão, sem SQLite) verificados em Debian 13 nativo (`21/21` estrutura, `50/50` focados, conformances `READY`, POCs `4/4`, `583/583` complementares `0` skips, `50/50` ATs selados `0` infra, R2/F-02 `PASS` `0/0/0`).
- **Proposta T4 aberta (`feat/managed-local-git-t4`):** [delta T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md) especifica opt-in `--managed-local-git` (`False` padrão), propagação em `PLAN_RUN_NEXT`, rotas síncronas `GET /api/plans/{change_id}/git`, `POST /api/plans/{change_id}/git/promote` e `POST /api/plans/{change_id}/git/abandon` (`409 WORKSPACE_BUSY`) e OpenAPI `1.1.0` (`88/95`, `GET /api/overview` intacto).
- **Base preservada:** nenhum código ou contrato alterado ainda; `udh/web/server.py` (protegido), `contracts/udh-api.openapi.json` (`1.0.0`, `85/92`), SQLite `v1–v13` e worktree `Universal Dev Harness-frontend` seguem intactos.

## Próximo passo

Obter **aprovação humana explícita** do [delta T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md) (incluindo alteração mínima no arquivo protegido `udh/web/server.py`) antes de iniciar a implementação em `feat/managed-local-git-t4`. Terceiro agente no produto, Memorix, Judge, instalador, GitHub/nuvem e `frontend/` seguem fora do recorte.
