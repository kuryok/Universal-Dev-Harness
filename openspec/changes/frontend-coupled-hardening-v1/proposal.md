# Endurecimento, correções de contrato, layout/CSP e Modo Guiado no workspace acoplado

**Estado:** `APPROVED` — Portão 1 humano em 29/12/2026: “Corriga diretamente no código, passou verde está bom! Se não passou, corriga e teste novamente.” **Branch:** `fix/frontend-coupled-hardening-v1`.

**Base:** `main` `6066224`, [OpenAPI 1.2.0](../../../contracts/udh-api.openapi.json) (`91` rotas / `98` operações). Origem dos achados: bateria completa da Tarefa 2 (ensaio real Firefox ESR contra Core v13 + auditoria independente R2/F-02 `f9ab8d99`).

## Objetivo

Corrigir todos os achados `BLOCKER`, `MAJOR`, `MINOR`, `NIT`, violações CSP, `404` de favicon, overflows desktop/mobile, lacunas de acessibilidade, separação Modo Guiado vs. Engenharia e cobertura de testes do workspace acoplado (`5abc6f2`). O Core entra apenas na emenda de validação transacional abaixo. OpenAPI, dependências e aceites selados permanecem fora do escopo.

## Escopo fechado de arquivos (produto e testes)

- `frontend/index.html`
- `frontend/public/favicon.svg`
- `frontend/src/App.tsx`
- `frontend/src/App.test.tsx`
- `frontend/src/App.coupled.test.tsx`
- `frontend/src/api/client.ts`
- `frontend/src/api/client.test.ts`
- `frontend/src/api/types.ts`
- `frontend/src/api/endpoints/core.ts`
- `frontend/src/api/endpoints/delivery.ts`
- `frontend/src/api/endpoints/dependencies.ts`
- `frontend/src/api/endpoints/discovery.ts`
- `frontend/src/api/endpoints/jobs.ts`
- `frontend/src/api/endpoints/knowledge.ts`
- `frontend/src/api/endpoints/plans.ts`
- `frontend/src/api/endpoints.test.ts`
- `frontend/src/components/udh/shared.tsx`
- `frontend/src/hooks/use-job-tracker.ts`
- `frontend/src/hooks/use-job-tracker.test.tsx`
- `frontend/src/features/runs/RunsWorkspace.tsx`
- `frontend/src/features/runs/RunDetailPanel.tsx`
- `frontend/src/features/discovery/DiscoveryView.tsx`
- `frontend/src/features/plans/PlansView.tsx`
- `frontend/src/features/delivery/DeliveryView.tsx`
- `frontend/src/features/knowledge/KnowledgeView.tsx`
- `frontend/src/features/runtime/RuntimeView.tsx`
- `frontend/src/features/runtime/ProviderSettings.tsx`
- `frontend/src/features/views.test.tsx`
- `frontend/src/features/coupled-hardening.test.tsx`
- `frontend/tests/backend-live.test.ts`

Documentação permitida: este `proposal.md`, `tasks.md`, `verification-summary.json`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`.

## Critérios verificáveis

1. **Segurança (`B1.7`, `B3.6`, `B3.8`, `B2.5`, `DEF-04`):** validação estrita de `launch_url`/`access_url` (origens `p-<24hex>.localhost` e `a-<24hex>.localhost`, sem token/credenciais/fragmento) + fallback manual para popup bloqueado; validação estrita de path/segmento/IDs em `client.ts` e `endpoints/*.ts` (rejeitando `..`, `//`, `%`, controles); `token` privado (`containsToken()`), redação completa de erros/boundary; `user_mode="advanced"` e `script-approvals` restritos ao Modo Engenharia.
2. **Contratos reais do Core:** `KnowledgeView` suporta `.md`/`.txt`, `section` e `.pdf` (`page_start`/`page_end`) sem `400 INVALID_DOC_QUERY`; `ReadError` preserva mensagens de `403` de domínio; `RunDetailPanel` escolhe `AT_RESULT` mais recente compatível com o digest, restringe `"Embutir"` a `embed_mode === "iframe"`, recarrega `deps` pós-job e separa leitura de mutação; `DeliveryView` valida estado/running para abrir app, usa `expected_revision` e `warning` da purga e exibe aviso `B3.9`; `RuntimeView` não envia `run_id` oculto em `POST /api/jobs` e trata erros de `adapters`/`cancelJob`.
3. **Concorrência, confirmações, CSP, layout e acessibilidade:** `useJobTracker` sem polling infinito em `401`/`403` nem sobreposição; `AbortController`/guarda de seleção, trava `busy` contra duplo clique e isolamento de rascunhos/guias por ID; confirmações explícitas para `abandonGit`, `promoteGit`, `removeProtectedApp`, `approveDraft`, `recordReview` e `cancelJob`; `0` violações CSP no `ModalDialog`, `0` `404` (`/favicon.svg`), `0` overflow horizontal em `1280px` e `360px` nas 6 abas, e rótulos acessíveis em todos os inputs e botões ícone.
4. **Modo Guiado (`UX-01`/`UX-03`) e cobertura de testes:** separação efetiva Modo Guiado vs. Engenharia em todas as views, `detail.draft` legível, `PlanRunNextResult` em `PlansView`, `UntrustedNotice` em todo conteúdo não confiável, e testes determinísticos + `backend-live.test.ts` cobrindo todas as 10 lacunas.
5. **Gates e revisão:** frontend `lint`/`format:check`/`typecheck`/`build`/`test` (`0` skips), Firefox ESR offline no Core real (`0` CSP, `0` 404, `0` overflow desktop/mobile, `0` B1.7), gates oficiais do Core (`structure`, `conformance`, `pocs`, `616/616` complementares após a emenda, `50/50` ATs selados) e revisão independente R2/F-02 `PASS` (`0` bloqueantes, `0` maiores).

## Emenda aprovada — redação no React e aceite transacional

**Aprovação humana em 29/12/2026:** “Autorizar as duas correções”, em resposta à ampliação para a saída de erros do React e a validação da evidência vigente no Core.

Arquivos adicionais autorizados:

- `frontend/src/main.tsx` e `frontend/src/main.test.tsx`;
- `udh/web/routes_core.py`, `udh/core/service.py` e `udh/core/transitions.py`;
- `tests/test_web_core_and_knowledge_api.py` (suíte complementar).

Critérios adicionais:

1. A raiz React não entrega objetos ou textos brutos de erro ao console, incluindo erros capturados, não capturados e recuperáveis. O boundary continua apresentando mensagem redigida. → `frontend/src/main.test.tsx`.
2. Em `POST /api/runs/{run_id}/complete` com `AT_RESULT`, a mesma transação que grava `DONE` exige que essa evidência seja o resultado oficial mais recente do artefato promovido. Evidência de digest anterior ou substituída por resultado mais recente retorna `409 STATE_CONFLICT` sem alterar estado/revisão; um resultado `FAIL` mais recente também invalida o `PASS` anterior. → `test_complete_rejects_superseded_at_inside_transaction`.
3. O aceite válido e seu replay idempotente continuam funcionando. Outros tipos de evidência e os caminhos internos de conclusão mantêm seu contrato. Não há alteração de esquema, política, formato HTTP, dependências ou aceites selados. → casos de conclusão e paridade HTTP já existentes, suíte complementar integral e 50 ATs congelados.
