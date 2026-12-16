# Estado do projeto

16/12/2026. **T3 de `managed-local-git` especificada na branch `feat/managed-local-git-t3`, aguardando aprovação humana antes de qualquer código.** T1 e T2 seguem integradas em `main` (`725e823`, publicado em `origin/main`).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências T1/T2 em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T2 de Git local gerenciado integrada em `main`:** candidato `f66d0f0` (`promote_plan` pós-`DELIVERED` e próximo plano, `managed_local_git=False` padrão) verificado em Debian 13 nativo (estrutura `21/21`, focados `40/40`, conformances `READY`, POCs `4/4`, complementar `573/573` `0` skips, `50/50` ATs selados `0` infra, R2/F-02 `PASS` `0/0/1`) e integrado por fast-forward (`c8f10b9`).
- **Base de produto e frontend preservada:** Changes 1–11 (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`) e worktree `Universal Dev Harness-frontend` sem alterações.

## Pendente

- **Aprovação humana do [delta T3](openspec/changes/managed-local-git/t3-plan-abandonment.md):** `abandon_plan` (plano vigente não promovido, árvore limpa obrigatória, ponta preservada em `refs/udh/abandoned/...`, sem SQLite) e `plan_git_status` (estado/diff somente leitura). Arquivos permitidos: `handoff.py`, `plan_orchestrator.py`, `test_managed_local_git.py`, `test_plan_orchestrator.py`.
- Risco conhecido fora da T3: branch ativa de revisão substituída continua travando o workspace.

## Próximo passo

Após aprovação explícita da T3, registrar a aprovação no OpenSpec e implementar em `feat/managed-local-git-t3` (testes primeiro), com candidato isolado, gates completos e R2/F-02. T4 (HTTP/OpenAPI) só depois. Terceiro agente, Memorix, Judge, instalador, GitHub/nuvem e Windows/interop seguem fora do recorte.

## Verificação

Nenhum código alterado nesta etapa (somente documentação OpenSpec); gates não reexecutados.
