# Estado do projeto

15/12/2026. **T1 de `managed-local-git` integrada em `main` (`8f5fb85`, local); branch `feat/managed-local-git-t2` aberta com o [delta T2](openspec/changes/managed-local-git/t2-plan-promotion.md) aguardando aprovação humana explícita.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); proposta T2 em [managed-local-git](openspec/changes/managed-local-git/proposal.md); evidências T1 em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T1 de Git local gerenciado integrada em `main`:** candidato `4f38deb` (`managed_local_git=False` padrão, sem alterações de API/CLI/frontend) verificado em Debian 13 nativo (estrutura `21/21`, focados `31/31`, conformances `READY`, POCs `4/4`, complementar `564/564` `0` skips na ordem do [README](README.md), `50/50` ATs selados `0` infra, R2/F-02 `PASS`). Integrada em `main` por fast-forward local (`8f5fb85`); `main` local à frente de `origin/main` (sem `git push` automático).
- **T2 especificada em `feat/managed-local-git-t2`:** [delta T2](openspec/changes/managed-local-git/t2-plan-promotion.md) define promoção explícita pós-`DELIVERED` (`PlanOrchestrator.promote_plan`), fast-forward estrito na origem, `refs/udh/promoted/...` e abertura de próximo plano nos mesmos 4 arquivos permitidos da T1, sem código implementado ainda.
- **Base de produto e frontend preservada:** Changes 1–11 e alinhamento de engenharia continuam íntegros em `main` (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`; worktree `Universal Dev Harness-frontend` separada e intocada).

## Próximo passo

Obter **aprovação humana explícita** do [delta T2](openspec/changes/managed-local-git/t2-plan-promotion.md) antes de implementar o candidato nos 4 arquivos permitidos (`udh/execution/handoff.py`, `udh/planning/plan_orchestrator.py`, `tests/test_managed_local_git.py`, `tests/test_plan_orchestrator.py`). Não mexer em `frontend/`, HTTP/OpenAPI, CLI ou SQLite. Publicação de `main` no GitHub (`git push`) permanece adiada. Terceiro agente no produto, Memorix, Judge, instalador e Windows/interop seguem fora do recorte.
