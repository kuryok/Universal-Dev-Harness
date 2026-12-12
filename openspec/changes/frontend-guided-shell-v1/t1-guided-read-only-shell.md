# T1 — Interface guiada de consulta

**Status:** aprovado pelo usuário em 12/12/2026 sobre c8f61b3, incluindo reaproveitamento e versionamento do template privado. Este delta limita a primeira entrega de `frontend-guided-shell-v1`.

## Comportamento verificável

| ID | Critério | Verificação |
| --- | --- | --- |
| C11-01 | O build estático abre em `/` com `udh web --frontend-dist frontend/dist`. A UI existente continua disponível quando a flag está ausente. | Ensaio real contra ambas as entradas e suíte do repositório. |
| C11-02 | A tela mostra saúde do ambiente, uma página da lista de execuções e o detalhe da execução selecionada na mesma página. Os dados vêm das três leituras aprovadas. A lista tem navegação anterior/próxima por `limit` e `offset`. | Testes de cliente e tela com respostas do OpenAPI e ensaio no Core com registros sintéticos suficientes para duas páginas. |
| C11-03 | A UI distingue carregamento, lista vazia, sessão ausente/inválida, execução desaparecida e API indisponível. Uma resposta de detalhe atrasada não substitui a seleção atual. Para uma recusa com explicação `ADR-025`, mostra campos disponíveis em linguagem clara. | Testes com respostas vazias, erro de rede, 401/403, 404 e 503 e seleção concorrente. |
| C11-04 | O cliente extrai o token do fragmento, remove-o da URL e conserva-o apenas em memória. O cabeçalho `X-UDH-Token` fica restrito às três leituras de mesma origem. A UI sem sessão orienta a reabrir a URL fornecida pelo Core. | Testes de URLs, cabeçalhos e storage. Conferir no navegador que o fragmento foi limpo e o token não aparece no storage, nas URLs de API nem em mensagens. |
| C11-05 | Claro, escuro e sistema funcionam com preferência persistida e mantêm os tokens de cor do template. A troca de tema e o primeiro carregamento usam JS e CSS locais compatíveis com a CSP existente. | Testes dos providers e ensaio no navegador com reload, tema de sistema e verificação de ausência de violações CSP. |
| C11-06 | O fluxo principal é operável por teclado, com foco visível e rótulos para controles. O carregamento com rede externa indisponível não perde fontes ou recursos. Sem mocks no build servido. | Ensaio real com Tab/Enter, inspeção de rede e inventário de assets do build. |

### Limites de implementação

- API relativa, mesma origem `127.0.0.1`, sem proxy obrigatório no ensaio de aceite. O Core fornece o token e mantém os controles de `Host`, `Origin` e `Sec-Fetch-Site`. O cliente não deriva permissões nem inventa estados. Renderizar campos textuais como texto.
- Preferências de aparência podem usar `localStorage`. Remover o script inline do template e o `<style>` dinâmico do provider. Preservar a aplicação inicial do tema mediante bootstrap JS local e CSS local. Confirmar no navegador o funcionamento dos controles Radix sob a CSP atual.
- Reutilizar npm e Node 24 do template. Pesquisar ou instalar ferramentas externas, alterar versões, incluir novos arquivos ou alterar requisitos exigem autorização aplicável e delta quando mudarem o recorte. O ensaio de navegador pode ser manual com navegador já disponível, sem acrescentar dependência Playwright.

## Dependências candidatas

As versões abaixo vêm do lockfile do template inspecionado. A aprovação fixa as versões diretas que forem usadas e o candidato mantém suas transitivas congeladas no `package-lock.json`. Qualquer pacote da lista que ficar sem uso pode ser omitido e registrado. O build usa Node 24 e npm >=10, com versões exatas registradas nas evidências.

| Uso | Pacotes e versões |
| --- | --- |
| UI e ícones | `react@19.3.1`, `react-dom@19.3.1`, `radix-ui@1.8.1`, `lucide-react@1.86.0` |
| Tema e composição | `@fontsource-variable/inter@5.3.0`, `class-variance-authority@0.7.1`, `clsx@2.1.1`, `tailwind-merge@3.7.3`, `tailwindcss@4.3.5`, `@tailwindcss/vite@4.3.5`, `shadcn@4.23.1` (CSS do preset no build), `tw-animate-css@1.4.0` |
| Build e tipos | `vite@8.4.1`, `@vitejs/plugin-react@6.3.1`, `typescript@6.0.3`, `@types/node@24.19.4`, `@types/react@19.3.3`, `@types/react-dom@19.3.0` |
| Testes | `vitest@4.1.12`, `jsdom@29.1.1`, `@testing-library/react@16.3.3`, `@testing-library/jest-dom@6.9.1`, `@testing-library/user-event@14.6.14` |
| Lint e formatação | `eslint@10.16.0`, `@eslint/js@10.0.1`, `eslint-plugin-react-hooks@7.1.1`, `eslint-plugin-react-refresh@0.5.8`, `globals@17.15.0`, `typescript-eslint@8.74.0`, `prettier@3.10.1`, `prettier-plugin-tailwindcss@0.7.4` |

## Lista fechada do candidato de implementação

Cada entrada da lista abaixo é relativa à raiz do repositório. Arquivos de documentação de aprovação e fechamento ficam em commits separados do candidato.

~~~text
frontend/.gitignore
frontend/.node-version
frontend/.nvmrc
frontend/.prettierignore
frontend/.prettierrc
frontend/AGENTS.md
frontend/README.md
frontend/components.json
frontend/eslint.config.js
frontend/index.html
frontend/package.json
frontend/package-lock.json
frontend/tsconfig.app.json
frontend/tsconfig.json
frontend/tsconfig.node.json
frontend/vite.config.ts
frontend/vitest.config.ts
frontend/public/theme-init.js
frontend/src/App.tsx
frontend/src/App.test.tsx
frontend/src/index.css
frontend/src/main.tsx
frontend/src/api/client.ts
frontend/src/api/client.test.ts
frontend/src/api/session.ts
frontend/src/api/session.test.ts
frontend/src/components/accent-theme-context.ts
frontend/src/components/accent-theme-provider.tsx
frontend/src/components/accent-theme-provider.test.tsx
frontend/src/components/accent-theme-toggle.tsx
frontend/src/components/mode-toggle.tsx
frontend/src/components/theme-context.ts
frontend/src/components/theme-provider.tsx
frontend/src/components/theme-provider.test.tsx
frontend/src/components/ui/button.tsx
frontend/src/components/ui/dropdown-menu.tsx
frontend/src/hooks/use-accent-theme.ts
frontend/src/hooks/use-theme.ts
frontend/src/lib/utils.ts
frontend/src/test/setup.ts
~~~

`dist/`, caches, dependências instaladas e dados de ensaio são artefatos locais. Não incluir fontes externas, amostras do dashboard, arquivos pessoais, configurações de ferramentas do agente ou credenciais. No encerramento, registrar evidências compactas em `verification-summary.json` e sincronizar os documentos ativos afetados conforme as regras do repositório.

## Verificação do candidato

1. Em `frontend/`, com dependências aprovadas disponíveis localmente: `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test` e `npm run build`.
2. No Debian 13, rodar o ensaio C11-01–06 com banco descartável, navegador local e build real servido pelo Core. Registrar comandos, versões, commit e resultados, sem gravar token nas evidências.
3. Na raiz, aplicar os gates oficiais de [AGENTS.md](../../../AGENTS.md): estrutura, complementares sem skips, conformance, POCs e 50 aceites selados únicos sem falhas de infraestrutura. Revisão independente R2/F-02 e resumo compacto antes do Portão 2.
