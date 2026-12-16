# Estado do projeto

16/12/2026. **T1 e T2 de `managed-local-git` integradas em `main` com publicação em `origin/main` autorizada; pronto para especificar T3 em nova branch dedicada.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T2 de Git local gerenciado integrada em `main`:** candidato isolado `f66d0f0` (`PlanOrchestrator.promote_plan` pós-`DELIVERED` e próximo plano no workspace, `managed_local_git=False` padrão, sem mudanças em HTTP/OpenAPI/CLI/SQLite/frontend) verificado em Debian 13 nativo (estrutura `21/21`, focados `40/40`, conformances `READY`, POCs `4/4` PASS, complementar `573/573` `0` skips na ordem do [README](README.md), `50/50` ATs selados `714` chamadas `0` infra, R2/F-02 `PASS` `0/0/1`) e integrado por fast-forward em `main` (`c8f10b9`).
- **Base de produto e frontend preservada:** Changes 1–11 (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`) e worktree `Universal Dev Harness-frontend` continuam íntegros sem alterações.

## Próximo passo

Abrir **nova branch dedicada** a partir de `main` (ex.: `feat/managed-local-git-t3`) em sessão limpa para especificar e aprovar no OpenSpec a **T3 de `managed-local-git`** (abandono/descarte explícito de plano não promovido com registro privado e leitura determinística de estado/diff local), preparando o terreno para a **T4** (ligação na API HTTP/OpenAPI). Terceiro agente no produto, Memorix, Judge, instalador, GitHub/nuvem e Windows/interop seguem fora do recorte.
