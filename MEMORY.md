# UDH — retomada curta

17/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local (`c2be5c1`) contém Changes 1–11, T1–T4 `managed-local-git` (OpenAPI `1.1.0` `88/95`) e `frontend-guided-discovery-v1`; `origin/main` permanece em `eac1ee7`.
- Branch `feat/frontend-guided-plans-v1`, candidato `d858787` (`13` arquivos `frontend/src/`, `0` deps novas): frontend `93/93` + lint/formato/tipos/build, estrutura `22/22`, conformance `READY` (`pi`, `opencode`), POCs `4/4`, `591/591` `0` skips, `50/50` ATs selados (`0` infra em clone `/tmp`), Firefox real no Core e R2/F-02 `PASS` (`0/0/1`, `71ff9563`). [Resumo](openspec/changes/frontend-guided-plans-v1/verification-summary.json).

## Próximo item
- **Portão 2 (`feat/frontend-guided-plans-v1`):** aguardar aprovação humana explícita para integrar `d858787` + fechamento documental em `main`.
- Em [tasks](openspec/changes/frontend-guided-plans-v1/tasks.md): `T1.1`–`T1.5` concluídos; dívida `minor` (`plans-workspace.tsx` refresh após `401`/`403`) registrada no resumo. `FE-14`, `FE-17` e `FE-23–FE-27` fora do recorte.
