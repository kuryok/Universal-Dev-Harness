# Estado do projeto

16/12/2026. **T1, T2 e T3 de `managed-local-git` integradas em `main` com publicação em `origin/main` autorizada; pronto para especificar T4 em nova branch dedicada.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências em [verification-summary.json](openspec/changes/managed-local-git/verification-summary.json).

## Confirmado

- **T3 de Git local gerenciado integrada em `main`:** candidato isolado `b7f17b0` (`PlanOrchestrator.abandon_plan`, `plan_git_status`, `PlanBranch.abandon`/`read_abandoned`/`refs/udh/abandoned/...` sem SQLite, árvore limpa obrigatória, `managed_local_git=False` padrão) verificado em Debian 13 nativo (estrutura `21/21`, focados `50/50`, conformances `READY`, POCs `4/4`, complementar `583/583` `0` skips na ordem do [README](README.md), `50/50` ATs selados `714` chamadas `0` infra, R2/F-02 `PASS` `0/0/0`) e integrado por fast-forward em `main` (`0f45477`).
- **Base de produto e frontend preservada:** Changes 1–11 (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`) e worktree `Universal Dev Harness-frontend` continuam íntegros sem alterações.

## Próximo passo

Abrir **nova branch dedicada** a partir de `main` (ex.: `feat/managed-local-git-t4`) em sessão limpa para especificar e aprovar no OpenSpec a **T4 de `managed-local-git`** (ligação e exposição controlada na API HTTP/OpenAPI). Terceiro agente no produto, Memorix, Judge, instalador, GitHub/nuvem e Windows/interop seguem fora do recorte.
