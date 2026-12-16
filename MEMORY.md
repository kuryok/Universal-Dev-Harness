# UDH — retomada curta

16/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- T1 (`4f38deb`) e T2 (`f66d0f0`) integradas em `main` (`725e823`).
- T3 (`b7f17b0`, `abandon_plan` + `plan_git_status` com `refs/udh/abandoned/...` sem SQLite, `managed_local_git=False` padrão) verificada na branch `feat/managed-local-git-t3`: `21/21` estrutura, `50/50` focados, conformances `READY`, POCs `4/4`, complementar `583/583` (`0` skips), `50/50` ATs selados (`714` chamadas, `0` infra) e R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/managed-local-git/verification-summary.json).
- Changes 1–11 (OpenAPI `1.0.0`, SQLite `v1–v13`) e worktree irmã `Universal Dev Harness-frontend` preservados sem alterações.

## Próximo item
- **Aguardar autorização humana explícita** para integrar `feat/managed-local-git-t3` em `main` (e eventual `git push`). Depois: especificar T4 (HTTP/OpenAPI) no OpenSpec.

## Cuidados
- `.git` é somente leitura no sandbox: operações Git de escrita e Podman rootless exigem permissão explícita fora do sandbox.
- Não mexer em `frontend/` até incremento aprovado.
