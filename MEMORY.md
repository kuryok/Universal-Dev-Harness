# UDH — retomada curta

17/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` (`eac1ee7`) inclui Changes 1–11 e T1–T4 de `managed-local-git` (`d8f3e66`, `--managed-local-git`, rotas `/api/plans/{change_id}/git*`, OpenAPI `1.1.0` `88/95`, R2/F-02 `PASS`).
- Branch `feat/frontend-guided-discovery-v1` (Portão 1 aprovado, candidato `c9a9c04` reconciliado com `main` em `a23d872`): fluxo de descoberta até `SPEC_READY` preservando T1, sem novas dependências nem alterações de Core/OpenAPI/aceites.
- Gates pós-merge (`a23d872`): frontend `60/60` (`NODE_OPTIONS=--no-experimental-webstorage`) + lint/formato/tipos/build, estrutura `22/22` (cópia limpa), conformance `READY`, POCs `4/4` `PASS`, `591/591` `0` skips (ordem `README.md`), `50/50` ATs selados (`714` auditorias, `0` infra) e R2/F-02 `PASS` (`0/0/0`). [Resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json).

## Próximo item
- Aguardar Portão 2 humano para integrar `feat/frontend-guided-discovery-v1` em `main` (não integrar nem criar botões `/api/plans/{change_id}/git*` neste change).
- Após integração, abrir change OpenSpec dedicado para planos/execução na UI consumindo `/api/plans/{change_id}/git*`.
