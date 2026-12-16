# Estado do projeto

15/12/2026. **T1 de `managed-local-git` integrada em `main` via fast-forward local após autorização humana, gates completos e R2/F-02 PASS; pronto para especificar T2 em sessão limpa.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); evidências em [managed-local-git](openspec/changes/managed-local-git/verification-summary.json) e [engenharia frontend](openspec/changes/frontend-engineering-environment/verification-summary.json).

## Confirmado

- **T1 de Git local gerenciado integrada em `main`:** candidato `4f38deb` (`managed_local_git=False` padrão, sem alterações de API/CLI/frontend) verificado em Debian 13 nativo (Podman 5.4.2 rootless, Python 3.13.5, OpenSpec 2.1.1): estrutura `21/21`, focados `31/31`, conformances `READY` (`pi` e `opencode`), POCs `4/4` PASS, complementar `564/564` com `0` skips (estrutura/CLI antes das POCs conforme [README](README.md); marcador `oom` removido), `50/50` ATs selados `v1/v2/v5/v6` (`714` chamadas, `0` infra, zero contêineres residuais) e R2/F-02 `PASS` (`0` Blocker, `0` Major, `2` Minor). Integrada em `main` por fast-forward local; `main` local à frente de `origin/main` (sem `git push` automático).
- **Base de produto e frontend preservada:** Changes 1–11 e alinhamento de engenharia continuam íntegros em `main` (OpenAPI `1.0.0`, 85 rotas / 92 operações; SQLite `v1–v13`; T1 frontend cobre três GETs; worktree `Universal Dev Harness-frontend` separada e intocada). Ferramentas pessoais (skills, Context7/shadcn/Playwright) permanecem sob demanda via AGENTS.

## Próximo passo

Abrir **nova sessão com contexto limpo** a partir de `main` em branch dedicada para especificar e aprovar no OpenSpec a **T2 de `managed-local-git`** (promoção explícita da branch do plano verificado para a referência de origem e abertura de próximo plano no mesmo workspace), sem mexer em `frontend/`. Publicação de `main` no GitHub (`git push`) permanece pendente de confirmação explícita. Incrementos futuros de frontend seguem em sua worktree dedicada. Terceiro agente no produto, Memorix, Judge, instalador e Windows/interop seguem fora do recorte.
