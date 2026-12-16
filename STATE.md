# Estado do projeto

16/12/2026. **T1–T4 de `managed-local-git` integradas em `main` (`d8f3e66`) após autorização humana explícita (Portão 2), gates completos e R2/F-02 `PASS`.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T1–T3 em `main` (`e58da12`):** `PlanBranch` (`refs/udh/plan/`, `refs/udh/promoted/`, `refs/udh/abandoned/`), `promote_plan`, `abandon_plan` e `plan_git_status` (`managed_local_git=False` padrão, sem SQLite).
- **T4 integrada em `main` (candidato `d8f3e66`):** opt-in `--managed-local-git` (`False` padrão em `GuidedWebServer` e CLI), propagação em `PLAN_RUN_NEXT`, rotas síncronas `GET /api/plans/{change_id}/git`, `POST /api/plans/{change_id}/git/promote` e `POST /api/plans/{change_id}/git/abandon` (`409 WORKSPACE_BUSY`, B1.7, DEF-04) e OpenAPI `1.1.0` (`88` rotas / `95` operações; `GET /api/overview` intacto).
- **Gates T4 (`d8f3e66`):** `22/22` estrutura (`5.996s`), `64/64` focados (`30.422s`), ambas conformances `READY` (`pi: PASS`, `opencode: PASS`), POCs `4/4` (`65.741s`), suíte complementar `591/591` (`0` skips em `56` módulos, `752.415s`), `50/50` ATs selados `v1/v2/v5/v6` (`714` chamadas, `0` infra) e R2/F-02 `PASS` (`0/0/0`).
- **Base preservada:** OpenAPI `1.1.0` (`88/95`) vigente em `main`, SQLite `v1–v13` e worktree `Universal Dev Harness-frontend` intactos.

## Pendente

- Especificar e aprovar novo incremento no OpenSpec a partir de `main` em branch dedicada. Terceiro agente no produto, Memorix, Judge, instalador, GitHub/nuvem e `frontend/` seguem fora do recorte.
