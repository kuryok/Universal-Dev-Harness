# Estado do projeto

16/12/2026. **T3 de `managed-local-git` implementada (`b7f17b0`) e verificada na branch `feat/managed-local-git-t3` com gates completos + R2/F-02 `PASS` (`0/0/0`), aguardando autorização humana explícita para integrar em `main`.** T1 e T2 seguem integradas em `main` (`725e823`, publicado em `origin/main`).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T3 de Git local gerenciado verificada (`feat/managed-local-git-t3`):** candidato isolado `b7f17b0` (`PlanOrchestrator.abandon_plan`, `plan_git_status`, `PlanBranch.abandon`/`read_abandoned`/`refs/udh/abandoned/...` sem SQLite, árvore limpa obrigatória, `managed_local_git=False` padrão) verificado em Debian 13 nativo (estrutura `21/21`, focados `50/50`, conformances `READY`, POCs `4/4`, complementar `583/583` `0` skips na ordem do [README](README.md), `50/50` ATs selados `v1/v2/v5/v6` `714` chamadas `0` infra, R2/F-02 `PASS` `0/0/0`).
- **Base de produto e frontend preservada:** T1/T2 em `main`, Changes 1–11 (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`) e worktree `Universal Dev Harness-frontend` sem alterações.

## Pendente

- **Autorização humana explícita** para integrar `feat/managed-local-git-t3` em `main` (e eventual `git push`).
- Risco conhecido fora da T3: branch ativa de revisão substituída continua travando o workspace.

## Próximo passo

Após autorização e integração da T3 em `main`, abrir nova branch dedicada para especificar e aprovar no OpenSpec a **T4** (ligação na API HTTP/OpenAPI). Terceiro agente, Memorix, Judge, instalador, GitHub/nuvem e Windows/interop seguem fora do recorte.
