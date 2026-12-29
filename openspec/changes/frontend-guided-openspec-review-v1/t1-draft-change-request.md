# T1 — Solicitar alterações antes da aprovação

## Contrato proposto

- Usar a sessão de Descoberta existente, sem acesso a arquivos pelo navegador. Adicionar dois `POST` sob `/api/discovery/sessions/{session_id}`: `/change-requests` (`request_id`, `revision`, `snapshot_sha256`, `reason`) e `/change-requests/withdraw` (`request_id`, `revision`, `snapshot_sha256`, `change_request_id`). Ambos retornam o detalhe atualizado. No detalhe, incluir `change_requests` com identificador, hash, justificativa e situação (`OPEN`/`WITHDRAWN`); a lista resumida de sessões permanece igual.
- Guardar os registros no payload SQLite da sessão. Sessões legadas sem o campo retornam lista vazia. Aceitar justificativa de 1 a 1.000 caracteres após retirar espaços das extremidades, manter até 8 pedidos por sessão e apenas 1 aberto por vez. A interface explica o limite e informa que registrar o pedido não gera um novo rascunho.
- Validar estado, revisão e hash na transação do Core. Somente rascunho vigente sem aprovação ou handoff aceita um pedido. A retirada exige confirmação explícita na interface e o ID do pedido aberto. Ambas as mutações são idempotentes: repetição com mesmo `request_id` e mesmos dados não reaplica a mudança; reutilização com dados diferentes retorna conflito. A aprovação verifica na própria transação que não há pedido aberto para o snapshot.
- Manter o transporte B1.7 e os envelopes HTTP vigentes. Entrada inválida recebe `400`, sessão inexistente `404` e conflito de estado, identidade ou limite `409`. Justificativas são dados não confiáveis: validar pela camada existente, exibir como texto, sem HTML ativo e sem incluir o conteúdo em logs ou prompts.

## Critérios de aceite propostos

| ID | Comportamento verificável | Verificação |
| --- | --- | --- |
| A1 | Na aba Descoberta, ler o rascunho, registrar um pedido e recarregar; o mesmo hash e a justificativa persistem, o pedido está aberto e a aprovação está indisponível. | Teste de UI e Firefox ESR no Core real |
| A2 | O Core recusa aprovar com pedido aberto. Retirá-lo mantém o registro; aprovar depois usa a revisão e o hash vigentes. Se pedido e aprovação concorrerem, apenas a primeira mutação válida vence, e a outra recebe conflito. | Testes complementares de fluxo e HTTP |
| A3 | Sessões legadas retornam lista vazia. Revisão/hash desatualizados, sessão já aprovada/encaminhada, segundo pedido aberto, retirada com ID incorreto e limite excedido retornam conflito, sem mudar o estado. Repetições idempotentes não criam registros nem incrementam novamente a revisão. | Testes complementares de fluxo, HTTP e OpenAPI |
| A4 | Justificativa vazia, longa ou payload com campo extra é recusado; as novas rotas passam pela proteção HTTP existente. Conteúdo recebido não é executado, e abertura, envio e confirmação de retirada são operáveis por teclado. | Testes HTTP e UI; Firefox ESR |

## Lista fechada de arquivos proposta para implementação

- Core e contrato: `udh/discovery/discovery_flow.py`, `udh/web/routes_discovery.py`, `contracts/udh-api.openapi.json`.
- Frontend: `frontend/src/api/types.ts`, `frontend/src/api/endpoints/discovery.ts`, `frontend/src/features/discovery/DiscoveryView.tsx`.
- Testes complementares: `tests/test_discovery_flow.py`, `tests/test_web_discovery_and_specs_api.py`, `tests/test_openapi_contract.py`, `frontend/src/api/endpoints.test.ts`, `frontend/src/features/coupled-hardening.test.tsx`, `frontend/tests/backend-live.test.ts`.
- Fechamento documental: `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`, `openspec/changes/frontend-guided-openspec-review-v1/tasks.md` e `openspec/changes/frontend-guided-openspec-review-v1/verification-summary.json`.

Qualquer arquivo adicional ou mudança de comportamento fora deste delta exige emenda aprovada antes da implementação.
