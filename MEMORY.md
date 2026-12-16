# UDH — retomada curta

16/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- T1 (`4f38deb`), T2 (`f66d0f0`) e T3 (`b7f17b0`) integradas em `main` (`e58da12`) após gates completos (`583/583` `0` skips, `50/50` ATs selados `0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/managed-local-git/verification-summary.json).
- Branch `feat/managed-local-git-t4` aberta com a proposta OpenSpec da T4 ([delta T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md), [proposta](openspec/changes/managed-local-git/proposal.md), [tarefas](openspec/changes/managed-local-git/tasks.md)); nenhum código ou contrato alterado.
- Changes 1–11 (OpenAPI `1.0.0`, SQLite `v1–v13`) e worktree irmã `Universal Dev Harness-frontend` preservados.

## Próximo item
- **Aprovação humana e implementação da T4 em `feat/managed-local-git-t4`:** registrar aprovação explícita do [delta T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md) (inclusive alteração mínima em `udh/web/server.py`), depois implementar e verificar o candidato isolado aos arquivos permitidos. Não mexer em `frontend/`.
