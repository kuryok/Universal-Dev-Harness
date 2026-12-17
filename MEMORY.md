# UDH — retomada curta

14/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- Main integrado em `26af493`; trabalho atual na branch `feat/frontend-guided-discovery-v1`. [Change](openspec/changes/frontend-guided-discovery-v1/proposal.md) aprovado no Portão 1: “aprovado! faça”. Candidato de produto `c9a9c04`; correções e testes em commits isolados.
- Fluxo frontend de descoberta até SPEC_READY implementado; consulta anterior preservada. Zero dependências novas e zero alterações no Core/OpenAPI/runtime/testes protegidos. AGENTS mantém índice documental sob demanda.
- Gates atuais frontend: 60/60 + lint/formato/tipos/build; estrutura/CLI 21/21 em cópia tmpfs limpa. Firefox + Core real/Pi/Gateway local/OpenSpec real: ciclo completo, confirmação separada, retomada, conflito e falha de job; visual 360/1280 inspecionado. Origin:null do Firefox corrigido no cliente com regressão.
- Full rejeitada duas vezes: primeira 4 problemas, segunda 551/552, 0 skips, mesma falha inspecting.wait(10) do provisionamento. Casos isolados PASS não aceitam full. Conformance READY Pi/OpenCode; POCs3/4 (POC-01 conformance_ok:false); selados50/50,714chamadas,0infra. Não alegar causa única nem mudar limites/testes.

## Próximo item
- Diagnosticar gates full/POC-01 em recorte autorizado; R2 independente RELEASE_BLOCKED,60/60frontend e zeroachados abertos, sem PASS global. [Resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json). Evidências em /tmp/udh-discovery-evidence;12diretórios descartáveis removidos, navegadores/fixture encerrados, zero contêiner residual.
- Atualizar resumo compacto e documentos; Portão 2 humano antes de integrar/publicar. Planejamento/execução/entrega, UX-04 e FE-23–FE-27 fora de escopo. Não ler credenciais nem alterar testes/limites para passar.
