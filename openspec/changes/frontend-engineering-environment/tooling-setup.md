# Delta — Ambiente de engenharia

- ENV-01: git worktree list mostra workspace original em main e worktree irmã em feat/frontend-engineering-environment; candidato de produto preservado em 83b1c9d na preparação original; avanço de branches e main segue o delta posterior aprovado. Verificação Git, árvores limpas ao final e conteúdo AGENTS presente.
- ENV-02: os três diretórios de skills completos existem nos dois perfis com SKILL.md, referências e licenças; registrar versões/revisões e hashes. Não instalar duplicata frontend-design ou hooks.
- ENV-03: Playwright CLI fixado responde a help; shadcn 4.23.1 inicia como MCP com cwd/frontend correto e responde initialize/tools/list. Não instalar componentes nem alterar fonte, CSP ou permissões do produto.
- ENV-04: Context7 com autenticação pessoal configurada pelo usuário, por OAuth ou API key autorizada, sem credenciais no repositório ou leitura da configuração privada. Se exigir autenticação, registrar como pendente; conexão funcional exige retorno de consulta. Atualização autorizada em 14/12/2026.
- ENV-05: configurações preexistentes preservadas; backups privados fora da descoberta de skills. Mudanças pessoais não entram no Git. Gates históricos do Change 11 não são reclassificados por esta preparação; aprovação humana e nova verificação constam separadamente no delta posterior.
- ENV-06: scripts/dev.py structure passa na worktree frontend; checks de build/test quando necessários à transferência dos artefatos. Sem dependências adicionadas ao produto.

O [delta de alinhamento aprovado](governance-alignment.md) complementa esta preparação, com roteamento sob demanda, reconciliação documental e integração/publicação condicionadas às verificações.
