# Tarefas — `frontend-coupled-hardening-v1`

**Estado:** `APPROVED` — Portão 1 humano em 29/12/2026. [Proposta e lista fechada](proposal.md)

- [x] **T0 — Abrir branch e registrar escopo fechado.** Branch `fix/frontend-coupled-hardening-v1` sobre `main` `6066224`; aprovação humana registrada.
- [x] **T1 — Segurança, contratos críticos e ciclo de vida (Ondas 1 + 2a).** Implementadas as correções de URLs, fallback, borda HTTP, token, `403`, documentos, polling, seleção, evidência na interface e confirmações, incluindo a emenda T1a.
- [x] **T2 — CSP, favicon local, layout e acessibilidade (Onda 2b).** Modal sem `<style>` injetado, favicon local, layout desktop/mobile e rótulos. Firefox ESR no Core real: seis abas a `1280px`/`360px`, diálogos, favicon `200`, `0` violações CSP, `0` HTTP 404, `0` overflow e `0` controles sem nome nos estados medidos.
- [x] **T3 — Modo Guiado (`UX-01`/`UX-03`) e recomposição de testes (Onda 3).** Formulários técnicos em Engenharia, rascunho legível, resultado persistido por geração do plano durante a sessão e avisos de conteúdo não confiável. Frontend `91/91` em 13 arquivos, incluindo `backend-live.test.ts` e paridade `98/98` do OpenAPI.
- [x] **T4 — Verificação completa.** Candidato `6bf10c4`: frontend `91/91`, Firefox ESR `PASS` nas seis abas com `0` CSP/404/overflow nos cenários verificados, R2/F-02 `PASS` (`0` bloqueantes, `0` maiores, `1` menor não bloqueante). Core `616/616`, conformance `READY`, POCs `4/4` e `50/50` ATs selados em `d917cf3`, idêntico fora do frontend; `v6` isolado com `0` falhas de infraestrutura. [Resumo](verification-summary.json).
- [x] **Portão 2 — Integração.** Aprovado pelo operador em 29/12/2026 (“Aprovo o gate 2”). `main` integrada por fast-forward `6066224` → `5bfd3b1`; ambas as branches publicadas no GitHub em `579e7f0`.

As revisões anteriores e seus achados estão no [resumo de verificação](verification-summary.json). O candidato `6bf10c4` inclui os ajustes do feed de jobs: consulta de ativos por status, distinção entre histórico e conclusões observadas e leitura dos eventos terminais na mesma atualização, inclusive durante a montagem.

- [x] **T1a — Emenda aprovada:** configurar a saída de erros do React sem mensagens brutas e validar o AT vigente dentro da transação de conclusão HTTP, preservando a idempotência e os demais caminhos. Candidato `d917cf3`, regressões focadas aprovadas, gates integrais em T4. [Escopo e critérios](proposal.md#emenda-aprovada--redação-no-react-e-aceite-transacional)
