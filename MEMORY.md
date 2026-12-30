# UDH — retomada curta

30/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- **`main` / `origin/main`:** `FE-25 T2` (`b8ffaf4`, OpenAPI **`1.4.0`** `94/101`, job dedicado `DISCOVERY_DRAFT_REVISION`) integrado via fast-forward a partir de `d6bf0e0` e publicado após Portão 2. [Resumo](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json).
- **Gates em `b8ffaf4`:** estrutura `24/24`, frontend `94/94` (`13/13`), conformance `READY`, POCs `4/4`, complementar `623/623` (`0` skips), `50/50` ATs selados (`0` infra), Firefox `153.8.0esr` `PASS` (Core + `PiAdapter` OCI; headless `document.hasFocus()=false`), R2/F-02 `PASS` (`0/0/3/4`).

## Próximo item
- **FE-23 (P2):** alinhar fronteiras (`udh/web/server.py`, registro `ProjectRegistry`, isolamento e recorte T1/T2) antes de criar proposta T0 em branch dedicada.
