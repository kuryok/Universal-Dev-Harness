# Estado do projeto

14/12/2026. **Change 11 e alinhamento de engenharia integrados/publicados em main após aprovação humana, gates atuais e R2/F-02 PASS.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [OpenSpec](openspec/project.md); [entrega e evidências](openspec/changes/frontend-engineering-environment/verification-summary.json).

## Confirmado

- Main e branches feat/frontend-guided-shell-v1 / feat/frontend-engineering-environment sincronizadas localmente e no GitHub no checkpoint a7904ad; fechamento documental posterior da mesma entrega. Ambos os históricos da divergência documental foram preservados, sem rebase/force.
- T1 integrada: overview, lista paginada e detalhe de execuções, com emenda de provisionamento preservada. Produto idêntico à entrega 83b1c9d/f2010c2; OpenAPI 1.0.0, 85 rotas / 92 operações; SQLite v1–v13.
- Gates atuais: estrutura 21/21, frontend 22/22 e lint/formato/tipos/build, full 552/552, 0 skips, ambas conformances READY, POCs 4/4, selados 50/50, 714 chamadas, 0 infra; R2/F-02 PASS, zero achados.
- Full aceita em clone tmpfs com Podman padrão e CLI real em layout suportado. Selados em overlay tmpfs com imagens originais somente leitura. Clone/storages descartáveis e contêiner residual da rodada rejeitada removidos; logs/hashes preservados fora do Git.
- Tentativas rejeitadas e correção do observador v5 registradas. Causas únicas de oscilações de I/O/conformance/PLAN_BLOCKED não comprovadas; não alegar estabilidade estatística do overlay. Ensaio de navegador continua histórico; UI inalterada neste alinhamento.
- AGENTS raiz/frontend orientam consulta dos quatro mapas de docs/frontend por demanda e ferramentas sob demanda; kit externo/ZIP e starter são históricos. Context7 API key autorizado e consultas funcionais, shadcn PASS no Codex, sem ler credenciais; AGY não revalidado.

## Próximo passo

Proposta [frontend-guided-discovery-v1](openspec/changes/frontend-guided-discovery-v1/proposal.md) preparada na branch `feat/frontend-guided-discovery-v1`, baseada em main `26af493`: FE-13 e jobs FE-22 limitados à descoberta até SPEC_READY. Aguardar Portão 1 humano antes de implementar. A preparação não aprova novas telas, componentes, dependências ou mutações. UX-04, FE-23–FE-27, terceiro agente no produto, Memorix, Judge, instalador e Windows/interop continuam fora do recorte. Ainda não é MVP completo.

Preparação documental atual: estrutura/CLI 21/21 em cópia tmpfs limpa; rodadas rejeitadas e limites em [tarefas](openspec/changes/frontend-guided-discovery-v1/tasks.md). Demais gates não executados nesta preparação; resultados acima são históricos da entrega integrada.
