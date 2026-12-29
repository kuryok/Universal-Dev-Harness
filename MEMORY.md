# UDH — retomada curta

29/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local intacta em `1557a1a` (OpenAPI `1.2.0`, `91/98`, Core `758135d`). Worktree WIP `feat/frontend-coupled-workspace-v1` preservada.
- [FE-28](openspec/changes/frontend-provider-settings-v1/proposal.md) implementado no candidato isolado `b2f4126` (`feat/frontend-provider-settings-v1`, worktree `/tmp/opencode/udh-frontend-provider-settings`, 8 arquivos permitidos, 0 deps novas, sobre base `5abc6f2`).
- Gates de `b2f4126`: frontend `lint`/`format:check`/`typecheck`/`build` + `48/48` testes (`98/98` OpenAPI `1.2.0`), Firefox ESR offline no Core real `PASS` (`13s`), estrutura `24/24`, conformance `READY` (`pi`, `opencode`), POCs `4/4`, complementares `615/615` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` infra na rodada verificada, clone `/tmp` removido) e R2/F-02 `PASS` (`0/0/1/3`, `02fb500f`). [Evidências](openspec/changes/frontend-provider-settings-v1/verification-summary.json)

## Próximo item
- Aguardando aprovação humana do **Portão 2** para integrar `feat/frontend-provider-settings-v1` em `main` (sem push automático).
- Publicação de `main` em `origin/main` aguarda comando explícito do usuário.
