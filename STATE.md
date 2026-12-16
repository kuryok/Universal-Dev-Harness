# Estado do projeto

16/12/2026. **T2 de `managed-local-git` (`f66d0f0` em `feat/managed-local-git-t2`) verificada com gates completos e R2/F-02 `PASS` (`0/0/1`); aguardando autorização humana explícita para integrar em `main`.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); resumo T2 em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T2 de Git local gerenciado pronta para integração (`feat/managed-local-git-t2`):** candidato isolado `f66d0f0` (4 arquivos permitidos, sem mudanças em HTTP/OpenAPI/CLI/SQLite/frontend; `managed_local_git=False` padrão) verificado em Debian 13 nativo: estrutura `21/21`, focados `40/40`, conformances `READY` (`pi` e `opencode`), POCs `4/4` PASS (`oom` removido), complementar `573/573` com `0` skips (ordem do [README](README.md)), `50/50` ATs selados `v1/v2/v5/v6` (`714` chamadas, `0` infra, zero contêineres residuais) e revisão independente R2/F-02 `PASS` (`0` Blocker, `0` Major, `1` Minor documental já sincronizado em [t2-plan-promotion.md](openspec/changes/managed-local-git/t2-plan-promotion.md)).
- **Base em `main` preservada:** T1 (`8f5fb85`), Changes 1–11 (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`) e worktree `Universal Dev Harness-frontend` continuam íntegros; `main` local permanece à frente de `origin/main` sem `git push`.

## Próximo passo

Obter **autorização humana explícita** para integrar `feat/managed-local-git-t2` em `main` (e confirmar se deseja `git push` para `origin/main`). Não iniciar alterações em `frontend/`, HTTP/OpenAPI, CLI ou SQLite sem change próprio. Terceiro agente no produto, Memorix, Judge, instalador, abandono de plano não promovido e Windows/interop seguem fora do recorte.
