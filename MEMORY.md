# UDH — retomada curta

15/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- T1 de `managed-local-git` (`4f38deb`, opt-in `managed_local_git=False`) integrada em `main` (`8f5fb85`) via fast-forward local após gates completos (`21/21` estrutura, `31/31` focados, conformances `READY`, POCs `4/4`, full `564/564` `0` skips, selados `50/50` / `0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/managed-local-git/verification-summary.json).
- Branch `feat/managed-local-git-t2` criada a partir de `main` (`8f5fb85`) com especificação documental da T2 ([proposal.md](openspec/changes/managed-local-git/proposal.md), [t2-plan-promotion.md](openspec/changes/managed-local-git/t2-plan-promotion.md), [tasks.md](openspec/changes/managed-local-git/tasks.md)), sem alteração de código. `main` local sem `git push`.

## Próximo item
- **Aprovação humana da T2 em `feat/managed-local-git-t2`:** aguardar aprovação explícita do [delta T2](openspec/changes/managed-local-git/t2-plan-promotion.md) antes de implementar promoção pós-`DELIVERED` e abertura de próximo plano nos 4 arquivos permitidos (`handoff.py`, `plan_orchestrator.py`, `test_managed_local_git.py`, `test_plan_orchestrator.py`). Não mexer em `frontend/`, HTTP, CLI ou SQLite. `git push` de `main` adiado.
