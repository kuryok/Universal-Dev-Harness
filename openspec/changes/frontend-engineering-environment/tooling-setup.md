# Delta — Ambiente de engenharia

- ENV-01: git worktree list mostra workspace original em main e worktree irmã em feat/frontend-engineering-environment; candidato frontend-guided-shell-v1 continua 83b1c9d. Verificação Git, árvores limpas ao final e conteúdo AGENTS presente.
- ENV-02: os três diretórios de skills completos existem nos dois perfis com SKILL.md, referências e licenças; registrar versões/revisões e hashes. Não instalar duplicata frontend-design ou hooks.
- ENV-03: Playwright CLI fixado responde a help; shadcn 4.23.1 inicia como MCP com cwd/frontend correto e responde initialize/tools/list. Não instalar componentes nem alterar fonte, CSP ou permissões do produto.
- ENV-04: Context7 configurado para OAuth oficial sem credenciais no repositório. Se exigir autenticação, registrar como pendente e deixar o login ao usuário; não alegar conexão funcional por existir uma entrada de configuração.
- ENV-05: configurações preexistentes preservadas; backups privados fora da descoberta de skills. Mudanças pessoais não entram no Git. Gates do Change 11 não são reclassificados por esta preparação.
- ENV-06: scripts/dev.py structure passa na worktree frontend; checks de build/test quando necessários à transferência dos artefatos. Sem dependências adicionadas ao produto.
