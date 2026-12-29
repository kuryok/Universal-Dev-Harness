# Tarefas — Revisão guiada de rascunhos OpenSpec

- [x] **T0 — Preparar a proposta.** Registrar o recorte FE-25, os critérios e os limites da T1 e atualizar os apontadores de retomada.
- [x] **Portão 1.** Obter aprovação humana da [proposta](proposal.md) e do [delta](t1-draft-change-request.md).
- [x] **T1.1 — Core.** Persistir pedidos e retiradas em `discovery_flow.py`, com guarda de aprovação, concorrência e idempotência. Verificar A2/A3: `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test tests.test_discovery_flow`.
- [x] **T1.2 — HTTP e contrato.** Expor as ações em `routes_discovery.py`, atualizar o OpenAPI e verificar A2–A4: `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test tests.test_web_discovery_and_specs_api tests.test_openapi_contract`.
- [x] **T1.3 — Modo Guiado.** Estender tipos, cliente e Descoberta. Cobrir A1/A4 com testes complementares de API e UI; em `frontend/`, rodar `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test` e `npm run build`.
- [x] **T1.4 — Verificação final.** Verificar A1/A4 no Firefox ESR contra o Core real; executar `structure`, suíte complementar sem skips, `conformance`, `pocs` e 50 aceites selados sem falhas de infraestrutura. Obter R2/F-02 independente `PASS` e registrar o resumo e a retomada.
- [x] **Portão 2.** Obter aprovação humana antes de integrar em `main` ou publicar.
