# UDH — retomada curta

30/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- **`main` / `origin/main`:** `8ed976c` (**FE-25 T2**, OpenAPI `1.4.0` `94/101`).
- **FE-23 T1 (`feat/frontend-multi-project-v1`, candidato `383e9b6`, OpenAPI `1.5.0` `97/105`):** `ProjectRegistry`, `--projects-root`, troca `409` fail-closed (`ProtectedAccess` incluído) e `ProjectSwitcher`/`NewProjectDialog`, `0` deps novas. [Resumo](openspec/changes/frontend-multi-project-v1/verification-summary.json).
- **Gates em `383e9b6`:** estrutura `25/25`, frontend `100/100` (`14/14`), conformance `READY`, POCs `4/4`, complementar `633/633` (`0` skips), `50/50` ATs selados (`0` infra), Firefox `153.8.0esr` `PASS` e R2/F-02 Pass 2 `PASS` (`0/0/3/3`).

## Próximo item
- **Portão 2 de FE-23 T1:** aguardar aprovação humana antes de integrar `feat/frontend-multi-project-v1` em `main` ou publicar.
