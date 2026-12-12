# Interface guiada do UDH

Primeira interface de consulta do Change 11. O build usa Node 24 e as dependências registradas no lockfile. Com as dependências disponíveis no cache npm, execute npm ci --offline no diretório frontend e depois npm run build.

Sirva o build a partir da raiz com o comando web do UDH, passando --frontend-dist frontend/dist e as opções do seu banco. Abra o endereço fornecido pelo Core. A consulta usa a sessão do UDH e a API de mesma origem.

Verificações complementares no diretório frontend:

- npm run lint
- npm run format:check
- npm run typecheck
- npm run test
- npm run build
