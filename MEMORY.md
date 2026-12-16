# UDH — retomada curta

16/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- T1 (`4f38deb`), T2 (`f66d0f0`), T3 (`b7f17b0`) e T4 (`d8f3e66`) integradas em `main`.
- T4 (`d8f3e66` sobre aprovação `57b127b`, [delta T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md)) integrada em `main` após Portão 2 em 16/12/2026: opt-in `--managed-local-git`, 3 rotas `/api/plans/{change_id}/git*` (`409 WORKSPACE_BUSY`), OpenAPI `1.1.0` (`88/95`, `GET /api/overview` intacto); `22/22` estrutura, `64/64` focados, conformances `READY`, POCs `4/4`, `591/591` `0` skips, `50/50` ATs selados `0` infra, R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/managed-local-git/verification-summary.json).
- OpenAPI `1.1.0` (`88/95`), SQLite `v1–v13` e worktree `Universal Dev Harness-frontend` preservados.

## Próximo item
- Especificar e aprovar novo incremento no OpenSpec em branch dedicada a partir de `main`. Não mexer em `frontend/` sem change aprovado.
