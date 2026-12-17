# UDH — retomada curta

17/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local (`c2be5c1` / `b9be58d`) inclui Changes 1–11, T1–T4 de `managed-local-git` (OpenAPI `1.1.0` `88/95`, `/api/plans/{change_id}/git*`) e `frontend-guided-discovery-v1` (FE-13 + jobs FE-22 até `SPEC_READY`; `origin/main` em `eac1ee7`).
- Gates da base em `a23d872`: frontend `60/60` (`NODE_OPTIONS=--no-experimental-webstorage`) + lint/formato/tipos/build, estrutura `22/22`, conformance `READY`, POCs `4/4` `PASS`, `591/591` `0` skips, `50/50` ATs selados (`714` auditorias, `0` infra) e R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json).

## Próximo item
- Branch `feat/frontend-guided-plans-v1`: revisão e aprovação humana do **Portão 1** para [proposta](openspec/changes/frontend-guided-plans-v1/proposal.md), [delta](openspec/changes/frontend-guided-plans-v1/t1-guided-plans-and-git.md) e [tarefas](openspec/changes/frontend-guided-plans-v1/tasks.md) (aba `"Planos"`, leitura FE-15, FE-16 `PLAN_RUN_NEXT`/`deliver`, `/git*`, sem novas dependências) antes de iniciar `T1.1`.
- Nenhum código de produto alterado nesta preparação. `FE-14`, `FE-17` e `FE-23–FE-27` seguem fora do recorte.
