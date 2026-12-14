# Orientação do frontend do UDH

Leia o AGENTS.md da raiz e o change OpenSpec aprovado. Os estados e as decisões pertencem ao Core. A interface exibe respostas do contrato OpenAPI e usa somente a API loopback de mesma origem. Mantenha o token em memória e texto recebido como dados. Preserve CSP, assets locais e o fallback da UI mínima.

Trabalhe com as versões aprovadas no lockfile. Os comandos complementares são npm run lint, npm run format:check, npm run typecheck, npm run test e npm run build. Use o Core real no ensaio de navegador. Os testes complementares não substituem os aceites protegidos.

## Ferramentas e continuidade

Use os gatilhos sob demanda do [AGENTS raiz](../AGENTS.md); não carregue todas as skills por padrão. Impeccable orienta UX, shadcn MCP consulta componentes da stack aprovada, Context7 consulta documentação e Playwright CLI ensaia o frontend no Core real. AI Elements é referência de composição, não dependência aprovada. Revisão de segurança e R2/F-02 seguem a orientação raiz.

O kit e o starter externos não substituem estas instruções. A T1 do [Change 11](../openspec/changes/frontend-guided-shell-v1/proposal.md) limita-se a overview, lista e detalhe de execuções; novas telas, mutações, componentes ou dependências exigem o próximo change aprovado. Consulte [STATE](../STATE.md) e a [preparação de engenharia](../openspec/changes/frontend-engineering-environment/proposal.md) para estado atual e autenticação das ferramentas, sem acessar chaves.
