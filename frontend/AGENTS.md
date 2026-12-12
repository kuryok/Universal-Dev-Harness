# Orientação do frontend do UDH

Leia o AGENTS.md da raiz e o change OpenSpec aprovado. Os estados e as decisões pertencem ao Core. A interface exibe respostas do contrato OpenAPI e usa somente a API loopback de mesma origem. Mantenha o token em memória e texto recebido como dados. Preserve CSP, assets locais e o fallback da UI mínima.

Trabalhe com as versões aprovadas no lockfile. Os comandos complementares são npm run lint, npm run format:check, npm run typecheck, npm run test e npm run build. Use o Core real no ensaio de navegador. Os testes complementares não substituem os aceites protegidos.
