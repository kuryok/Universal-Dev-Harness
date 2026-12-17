# Estado do projeto

14/12/2026. **Descoberta guiada implementada como candidata; fechamento global bloqueado.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [change aprovado](openspec/changes/frontend-guided-discovery-v1/proposal.md).

## Confirmado

- Changes 1–11 e alinhamento de engenharia integrados em main `26af493`. Evidências históricas: [engenharia](openspec/changes/frontend-engineering-environment/verification-summary.json); não são gates desta sessão.
- Branch atual `feat/frontend-guided-discovery-v1`, base main `26af493`; Portão 1 aprovado explicitamente em 14/12/2026. Candidato `c9a9c04`: ideia, descoberta, respostas/confirmações separadas, rascunho, aprovação de snapshot e encaminhamento SPEC_READY. T1 de consulta preservada. Sem novas dependências ou mudanças em Core/OpenAPI/runtime/aceites.
- Frontend atual: lint/formato/tipos/build PASS, 60/60 testes; estrutura/CLI 21/21 em cópia tmpfs limpa. Firefox contra Core real + Pi/Gateway local + OpenSpec 2.1.1: ciclo completo, lacuna bloqueada até confirmação, reabertura/retomada, conflito preservando texto e job com falha. Screenshots 360/1280 inspecionadas; sem overflow, erro JS ou token em storage/fragmento no ciclo completo.
- Firefox revelou Origin:null no POST com no-referrer; cliente corrigido para same-origin com regressão, mantendo B1.7 intacto. Lista lateral agora reconsulta estado e indica seleção; foco segue para detalhe.
- Full: primeira rodada 552/0 skips com 4 problemas; repetição sem navegador/fixture 551/552, 0 skips, mesma falha inspecting.wait(10) do provisionamento. Quatro casos iniciais passaram isoladamente; não aceitam a full. Causa não comprovada. Conformance READY Pi/OpenCode; POCs3/4 (POC-01 conformance_ok:false); selados50/50,714chamadas,0infra. R2 RELEASE_BLOCKED, sem achados de código abertos.
- AGENTS raiz/frontend indexam os quatro mapas de docs/frontend por demanda. Nenhuma leitura integral adicional por sessão. Kit/starter externos históricos; não acessar credenciais.

## Próximo passo

Investigar o bloqueio de provisionamento em recorte autorizado e obter full verde; revisão independente concluída sem PASS global. [Resumo atual](openspec/changes/frontend-guided-discovery-v1/verification-summary.json) registra falhas, correções e limpeza; logs preservados fora do Git. Clones/storages/fixture encerrados e removidos, sem contêiner residual. Portão 2 humano ainda obrigatório antes de integrar/publicar. Não é MVP completo; planejamento/execução/entrega na nova UI, UX-04 e FE-23–FE-27 seguem fora deste recorte.
