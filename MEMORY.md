# UDH — retomada curta

29/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local integrada com `e2e-protected-access-and-openrouter-wiring` (candidato `b0e997b`, Portão 2 aprovado em 29/12/2026): correção de navegação top-level em App Protegido B3.8 (`GET /_udh/auth`) e encanamento ponta a ponta de `openrouter_free` em Discovery e `PLAN_RUN_NEXT` (`0` deps novas; OpenAPI `1.1.0` `88/95` e `policy_v2_sha256` intactos).
- Gates de `b0e997b`: estrutura `23/23`, conformance `READY` (`pi`, `opencode`), POCs `4/4`, `596/596` `0` skips, `50/50` ATs selados (`0` infra em clone `/tmp`), Firefox real em `a-<id>.localhost` e R2/F-02 `PASS` (`0/0/3`, `1d4596d5`). [Resumo](openspec/changes/e2e-protected-access-and-openrouter-wiring/verification-summary.json).

## Próximo item
- Retomar o [Change 2](openspec/changes/external-llm-providers-oauth-and-remote-tuning/tasks.md), branch `feat/external-llm-providers-oauth-and-remote-tuning` (worktree `/tmp/udh-change2-wt`, candidato `d9a8e1a`). R2/F-02 `CHANGES_REQUESTED` (1 bloqueante, 6 maiores, 2 menores); Portão 2 bloqueado. Resolver redação SSE, orçamento por execução, revogação e divergências de contrato antes de novo candidato. [Achados e gates](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json)
- `main` local está à frente de `origin/main` (não fazer `git push` sem autorização explícita). Worktree de frontend (`feat/frontend-coupled-workspace-v1`) preserva trabalho local desvinculado.
