# Tarefas — Nova revisão de rascunho OpenSpec (FE-25 T2)

- [x] **T0 — Preparar a proposta.** Registrar o recorte FE-25 T2, os critérios B1–B4, o saneamento pontual da T1 e a lista fechada de arquivos; atualizar os apontadores de retomada.
- [x] **Portão 1.** Obter aprovação humana da [proposta](proposal.md) e do [delta](t2-draft-revision.md).
- [x] **T2.1 — Core.** Implementar `revise_draft`, `draft_revision_attempts`, status `RESOLVED`/`resolved_snapshot_sha256` e saneamento em `discovery_flow.py`. Verificar B2/B3: `TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test tests.test_discovery_flow`.
- [x] **T2.2 — HTTP, job dedicado e OpenAPI `1.4.0`.** Registrar `DISCOVERY_DRAFT_REVISION` em `jobs.py`, expor `POST .../change-requests/revise` em `routes_discovery.py` e atualizar `contracts/udh-api.openapi.json` (`94/101`). Verificar B2–B4: `TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test tests.test_web_discovery_and_specs_api tests.test_openapi_contract`.
- [x] **T2.3 — Modo Guiado.** Estender tipos, cliente e `DiscoveryView.tsx` (incluindo saneamentos `minor` da T1). Cobrir B1/B4 com testes complementares; em `frontend/`, rodar `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test` e `npm run build`.
- [x] **T2.4 — Verificação final.** Verificar B1/B4 no Firefox ESR contra o Core real; executar `structure`, suíte complementar `0` skips, `conformance`, `pocs` e `50` ATs selados sem falhas de infraestrutura. Obter R2/F-02 independente `PASS` e registrar o resumo e a retomada.
- [ ] **Portão 2.** Obter aprovação humana antes de integrar em `main` ou publicar.
