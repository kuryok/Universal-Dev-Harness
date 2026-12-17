# UDH — retomada curta

16/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` (`eac1ee7`) inclui Changes 1–11 e T1–T4 de `managed-local-git` (`d8f3e66`, `--managed-local-git`, rotas `/api/plans/{change_id}/git*`, OpenAPI `1.1.0` `88/95`, R2/F-02 `PASS` em [resumo T4](openspec/changes/managed-local-git/verification-summary.json)).
- Branch `feat/frontend-guided-discovery-v1` (Portão 1 aprovado em 14/12/2026, candidato `c9a9c04`) reconciliada com `main` (`eac1ee7`) via merge normal: fluxo de descoberta até `SPEC_READY` preservando T1, sem novas dependências nem alterações de Core/OpenAPI/aceites.
- Rodada pré-merge (`c9a9c04`): frontend `60/60` + lint/formato/tipos/build e Firefox real PASS; full (`551/552`) e `POC-01` (`conformance_ok:false`) reprovaram (`RELEASE_BLOCKED` em [resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json)).

## Próximo item
- Revalidar checks do frontend, gates completos do Core (`structure`, `test`, `conformance`, `pocs`, `50` ATs selados) e revisão R2/F-02 pós-merge para preparar Portão 2.
- Não integrar em `main` nem criar botões `/api/plans/{change_id}/git*` neste change (próximo change OpenSpec após integração).
