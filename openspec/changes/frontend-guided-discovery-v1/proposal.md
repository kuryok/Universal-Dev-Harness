# Descoberta guiada no frontend — primeiro incremento funcional após T1

- **Status:** READY_FOR_GATE_2 — Portão 1 aprovado explicitamente pelo usuário em 14/12/2026: “aprovado! faça”. Candidato `c9a9c04` reconciliado com `main` (`eac1ee7`) em `a23d872`; frontend `60/60`, estrutura `22/22`, conformance `READY`, POCs `4/4`, suíte complementar `591/591` (`0` skips), `50/50` ATs selados (`0` infra) e revisão independente R2/F-02 `PASS` (`0/0/0`). Aguarda Portão 2 humano para integrar em `main`.
- **Branch:** `feat/frontend-guided-discovery-v1`
- **Base:** `main` em `26af493ee08c0326a78508d8aff0622b7cfa5b80`.
- **Contrato:** OpenAPI `1.0.0`, 85 rotas / 92 operações, sem alteração proposta.
- **Delta único:** [T1 — Descoberta até encaminhamento para SPEC](t1-guided-discovery.md).
- **Execução e verificação:** [tarefas](tasks.md).

## Problema e resultado

A T1 do Change 11 permite consultar saúde e execuções, mas uma pessoa iniciante ainda não consegue registrar sua ideia e percorrer a descoberta na interface React. Este change propõe a primeira parte funcional da jornada guiada: criar ou retomar uma sessão, responder e confirmar lacunas, revisar o rascunho, aprová-lo explicitamente e encaminhá-lo para SPEC pelo Core.

O resultado termina em `SPEC_READY` confirmado pelo servidor. Isso não significa plano aprovado, código produzido, aplicação entregue ou MVP completo. O backend não devolve a ideia/contexto originais no detalhe público; a interface não promete recuperar esses textos após recarregar.

## Base do recorte

- [Matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md): FE-13 e somente a parte de acompanhamento de jobs de FE-22 necessária à descoberta.
- [Arquitetura proposta](../../../docs/frontend/FRONTEND-ARCHITECTURE.md): Modo Guiado e jornada de descoberta; preservar o tema e a composição existente, sem novo workbench.
- [Contrato comentado](../../../docs/frontend/FRONTEND-API-CONTRACT.md), [mapa de capacidades](../../../docs/frontend/BACKEND-CAPABILITY-MAP.md) e [OpenAPI vigente](../../../contracts/udh-api.openapi.json).
- [Exposição HTTP verificada no Change 10](../http-api-full-backend-exposure/t2-discovery-and-spec-validation.md) e [T1 integrada](../frontend-guided-shell-v1/proposal.md).

Os documentos de frontend contêm análises históricas. Por exemplo, os estados históricos de FE-13 não substituem `DISCOVERY`, `DRAFT` e `SPEC_READY` do contrato vigente. As dependências propostas na arquitetura não estão automaticamente aprovadas.

## Decisões aprovadas

1. Priorizar a entrada da jornada do iniciante, reutilizando a consulta de execuções já entregue. O usuário alterna entre “Execuções” e “Minha ideia” no mesmo caminho `/`; não adicionar roteador ou rotas de SPA.
2. Entregar todo o ciclo de descoberta existente, em lotes verificáveis, sem construir planejamento, execução ou entrega neste change. Próximos incrementos terão deltas e aprovação próprios; esta proposta não aprova o MVP inteiro.
3. Usar componentes locais existentes e elementos HTML semânticos. Nenhuma dependência nova, mudança de versão, lockfile, CSP ou backend.
4. Manter decisões no Core. Texto do LLM é dado não confiável. Aprovar o rascunho é uma ação humana distinta de confirmar cada resposta e de solicitar encaminhamento.
5. Ajuste documental de roteamento autorizado explicitamente pelo usuário após a proposta: AGENTS da raiz e do frontend apontam os quatro mapas por demanda, sem leitura integral a cada sessão. Isso não aprova a implementação deste change. Requisitos detalhados ficam neste change; STATE/MEMORY guardam apenas o ponteiro de retomada.
6. Pressupor Debian 13, Core real, SQLite v13 e configuração de descoberta/OpenSpec fornecida pelo operador. A UI explica configuração ausente; não instala ferramentas nem coleta credenciais.

## Fora de escopo

FE-14–FE-21, FE-23–FE-28; criação/início/mutação de runs; plano, DAG, revisão F-02 de produto, preview e entrega; gerenciador genérico de jobs, cancelamento e eventos; chat livre, editor, Markdown com HTML ativo, Modo Engenharia, novos componentes de biblioteca, novos provedores, alterações de contrato/Core/runtime ou testes protegidos. UX-04 e validação Windows/interop permanecem pendentes.

## Portões

Portão 1: aprovação humana explícita desta proposta, delta e lista fechada de arquivos antes de implementar. “Criar a change” autoriza a preparação documental, não aprova seu conteúdo.

Portão 2: candidato isolado, gates oficiais, ensaio no Core real, resumo compacto e R2/F-02 em sessão limpa PASS; integração/publicação somente após aprovação humana explícita. Não reutilizar gates históricos como evidência atual.
