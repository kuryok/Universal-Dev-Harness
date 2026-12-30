# UDH — retomada curta

30/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- **`main` / `origin/main`:** `d6bf0e0` (OpenAPI `1.3.0` `93/100`, **FE-25 T1** integrado).
- **FE-25 T2** em `feat/frontend-guided-openspec-revision-v1` — candidato `b8ffaf43762a902c77d263dd37d594c4458a8e0c` (13 arquivos, OpenAPI `1.4.0` `94/101`, job dedicado `DISCOVERY_DRAFT_REVISION`, `0` deps novas, `0` migração SQLite). [Resumo](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json).
- **Gates em `b8ffaf4`:** estrutura `24/24`, frontend `94/94` (`13/13`), conformance `READY`, POCs `4/4`, complementar `623/623` (`0` skips), `50/50` ATs selados (`0` infra), Firefox `153.8.0esr` `PASS` (Core + `PiAdapter` OCI; headless `document.hasFocus()=false`), R2/F-02 `PASS` (`0/0/3/4`).

## Próximo item
- **Portão 2 de FE-25 T2:** aguardar aprovação humana para integrar `feat/frontend-guided-openspec-revision-v1` em `main` e publicar (não integrar antes da aprovação).
- **Depois (change separado):** `FE-23` (múltiplos projetos/workspaces no Core).
