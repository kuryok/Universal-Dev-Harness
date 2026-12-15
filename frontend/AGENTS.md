# Orientação do frontend do UDH

Leia o AGENTS.md da raiz e o change OpenSpec aprovado. Os estados e as decisões pertencem ao Core. A interface exibe respostas do contrato OpenAPI e usa somente a API loopback de mesma origem. Mantenha o token em memória e texto recebido como dados. Preserve CSP, assets locais e o fallback da UI mínima.

Trabalhe com as versões aprovadas no lockfile. Os comandos complementares são npm run lint, npm run format:check, npm run typecheck, npm run test e npm run build. Use o Core real no ensaio de navegador. Os testes complementares não substituem os aceites protegidos.

## Documentação sob demanda

Use este índice para localizar o mapeamento existente antes de rastrear código. Não leia todos os documentos ao iniciar uma sessão; consulte somente as seções necessárias à tarefa. Investigue o código quando precisar confirmar comportamento, resolver divergências ou implementar.

| Necessidade                                               | Referência                                                                                                                                     |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Funcionalidades, prioridades, dependências e integração   | [Matriz de integração](../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md)                                                                        |
| Jornada, composição, navegação e arquitetura da interface | [Arquitetura do frontend](../docs/frontend/FRONTEND-ARCHITECTURE.md)                                                                           |
| Operação HTTP, envelopes e segurança de transporte        | [Contrato comentado](../docs/frontend/FRONTEND-API-CONTRACT.md), conferindo a operação no [OpenAPI vigente](../contracts/udh-api.openapi.json) |
| Capacidade ou limitação do Core                           | [Mapa do backend](../docs/frontend/BACKEND-CAPABILITY-MAP.md)                                                                                  |

Esses documentos incluem análises históricas e propostas: orientam a consulta, sem aprovar requisitos, componentes ou dependências. O change aprovado define o escopo; o OpenAPI vigente define o transporte; STATE/MEMORY apontam o estado e a retomada.

## Ferramentas e continuidade

Use os gatilhos sob demanda do [AGENTS raiz](../AGENTS.md); não carregue todas as skills por padrão. Impeccable orienta UX, shadcn MCP consulta componentes da stack aprovada, Context7 consulta documentação e Playwright CLI ensaia o frontend no Core real. AI Elements é referência de composição, não dependência aprovada. Revisão de segurança e R2/F-02 seguem a orientação raiz.

O kit e o starter externos não substituem estas instruções. A T1 do [Change 11](../openspec/changes/frontend-guided-shell-v1/proposal.md) limita-se a overview, lista e detalhe de execuções; novas telas, mutações, componentes ou dependências exigem o próximo change aprovado. Consulte [STATE](../STATE.md) e a [preparação de engenharia](../openspec/changes/frontend-engineering-environment/proposal.md) para estado atual e autenticação das ferramentas, sem acessar chaves.
