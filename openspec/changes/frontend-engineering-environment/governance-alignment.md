# Delta — Alinhamento da governança de engenharia do frontend

Status: APROVADO pelo usuário em 14/12/2026. Aprovação explícita do delta, do Portão 2 do Change 11 e da integração/publicação em main quando os gates e a revisão independente permitirem. A autorização não equivale a resultado de verificação.

## Objetivo e decisões

Reconciliar os documentos ativos com o estado comprovado do frontend, estabelecer o roteamento sob demanda das ferramentas de engenharia e distinguir referências externas, proposta arquitetural, requisitos aprovados e entrega integrada. Usar o fluxo OpenSpec documental adaptado, sem especificações paralelas.

- Trabalhar somente na worktree Universal Dev Harness-frontend, branch feat/frontend-engineering-environment. Main somente avança após gates e revisão independente; integração/publicação já autorizadas pelo usuário nesta sessão.
- O kit externo UDH/engineering-kit/ e o starter UDH/vite-shadcn-minimal/ são referências versionadas por seus próprios artefatos, sem herança automática de instruções para esta worktree. Não substituir AGENTS vigente pelo template. O ZIP v0.3.1 permanece snapshot histórico, não manual operacional atualizado.
- Reconciliar no AGENTS raiz uma tabela curta de gatilhos para OpenSpec/plan-spec, implement-verify, write-tests, Impeccable, security-baseline, Security Best Practices, Playwright CLI, Context7 MCP, shadcn MCP e review-change. Carregar somente o necessário; disponibilidade não autoriza novas capacidades ou dependências. Revisão independente exige contexto limpo. AI Elements é referência de composição, sem runtime/SDK adicional.
- O frontend/AGENTS.md aponta para a orientação raiz e acrescenta somente particularidades locais. Ferramentas pessoais de engenharia não integram o catálogo de skills do produto, não decidem estados e não ampliam permissões do Core.
- Registrar que o usuário autorizou Context7 com API key em 14/12/2026; substituir o requisito exclusivo de OAuth por autenticação configurada pelo usuário no cliente. Não ler configurações privadas nem receber/exibir chaves. Distinguir ferramentas expostas na sessão de autenticação e consulta funcional comprovadas.
- Consultas de validação MCP serão somente de leitura: Context7 com consulta mínima de documentação pública e shadcn com leitura dos registros do projeto, sem instalar componentes, executar comandos sugeridos ou alterar configuração pessoal. O delta solicita autorização para esse acesso externo limitado; falha de rede/autenticação será registrada sem contorno.
- Preservar a proveniência do candidato original e registrar a integração efetiva no fechamento. Não repetir contagens antigas como resultados desta sessão. Preservar a divergência documental no histórico por merge normal autorizado; sem rebase ou force. Publicar após gates e revisão. Não classificar FE-01/FE-03 inteiros como entregues: T1 cobre apenas as três leituras aprovadas.
- Corrigir afirmações atuais como “frontend não criado” e “nenhuma biblioteca aprovada” quando usadas como panorama desta branch; preservar achados históricos identificados como tal. Propostas de stack e capacidades futuras continuam sujeitas a change próprio; não aprovar por documentação.

## Lista fechada de arquivos permitidos nesta worktree

1. AGENTS.md
2. frontend/AGENTS.md
3. STATE.md
4. MEMORY.md
5. README.md
6. openspec/project.md
7. docs/architecture/REPO-STRUCTURE.md
8. docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md
9. docs/frontend/FRONTEND-ARCHITECTURE.md
10. docs/frontend/FRONTEND-INTEGRATION-MATRIX.md
11. docs/frontend/FRONTEND-API-CONTRACT.md
12. docs/frontend/BACKEND-CAPABILITY-MAP.md
13. docs/frontend/RELATORIO.MD
14. openspec/changes/frontend-engineering-environment/proposal.md
15. openspec/changes/frontend-engineering-environment/tasks.md
16. openspec/changes/frontend-engineering-environment/tooling-setup.md
17. openspec/changes/frontend-engineering-environment/governance-alignment.md
18. openspec/changes/frontend-engineering-environment/verification-summary.json

19. openspec/changes/frontend-guided-shell-v1/proposal.md
20. openspec/changes/frontend-guided-shell-v1/tasks.md
21. openspec/changes/frontend-guided-shell-v1/verification-summary.json

Extensão autorizada em 14/12/2026: registrar Portão 2 e integração do Change 11 nos três arquivos acima, preservando evidências históricas. Referências locais/remotas main, feat/frontend-guided-shell-v1 e feat/frontend-engineering-environment podem avançar sem force; o workspace original será atualizado por fast-forward, sem edição direta divergente.

A lista é um limite, não obrigação de reescrever todos os arquivos. Na nota v2.5.1 e nos relatórios, alterar somente enquadramento editorial e ponteiros afetados, preservando requisitos e proveniência. Não reclassificar evidências históricas do Change 11 como produzidas nesta sessão; acrescentar somente aprovação, reconciliação e integração atuais.

## Critérios de aceite e verificação

- GOV-01: AGENTS raiz contém gatilhos de uso sob demanda e distingue ferramentas de engenharia do produto; frontend/AGENTS referencia essa orientação sem duplicação extensa. → leitura cruzada e revisão independente do diff.
- GOV-02: cada documento ativo afetado distingue main (Changes 1–10), T1 candidata do Change 11 e preparação de engenharia; nenhuma atualização aprova integração, amplia dependências ou transforma proposta futura em requisito. → busca de afirmações contraditórias e conferência com Git/OpenSpec/OpenAPI.
- GOV-03: o kit externo e o ZIP são identificados como referências; instruções vigentes vêm do repositório e do escopo aprovado. → leitura dos ponteiros e hashes dos artefatos, sem alterá-los.
- GOV-04: autenticação por API key é aceita documentalmente; o resultado de cada consulta MCP é registrado como PASS, FAIL ou não executado com motivo, sem dados sensíveis. → retorno das ferramentas e resumo compacto.
- GOV-05: preservar a alteração local preexistente em verification-summary.json; examinar o diff sem sobrescrever conteúdo desconhecido. Resumo final <= 32 KiB. → diff antes/depois e tamanho do arquivo.
- GOV-06: nenhum arquivo fora da allowlist, código, lockfile, contrato, runtime, teste protegido, selo ou harness é modificado. Somente avanço Git autorizado, sem force; código e demais fronteiras protegidas permanecem intactos. → git diff --name-only, git status e conferência dos SHAs.
- GOV-07: STATE <= 60 linhas/450 palavras e MEMORY <= 35 linhas/300 palavras; documentação sem links locais quebrados introduzidos. → contagem determinística e verificação dos links alterados.
- GOV-08: executar PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure após cada lote documental. Antes do fechamento, executar suíte complementar, conformance, POCs e 50 ATs selados pelos comandos oficiais já estabelecidos; não modificar gates nem testes. Falhas e verificações não executadas permanecem explícitas e impedem alegação de entrega aceita. → resultados desta sessão e resumo compacto.
- GOV-09: candidato isolado revisado em sessão/subagente limpo R2/F-02; sincronização final e commit pequeno. Aprovação humana específica de integração concedida em 14/12/2026; integrar somente se os gates e a revisão permitirem. → parecer independente sobre o candidato e Git.

## Tarefas

1. Aprovação concedida em 14/12/2026 para o delta ampliado, consultas mínimas, Portão 2 e integração/publicação condicionadas.
2. Conferir alteração local preexistente; validar MCPs e consolidar fatos sem ler credenciais.
3. Reconciliar AGENTS, orientação local, change de preparação e documentação ativa em lotes pequenos; verificar estrutura após cada lote.
4. Verificar consistência, limites, links, escopo e gates oficiais; registrar resultados atuais separados das evidências históricas.
5. Gerar candidato documental isolado, obter revisão independente, sincronizar retomada e registrar o fechamento do Portão 2 e o próximo incremento.

## Fora de escopo, riscos e dependências

Sem código ou dependência nova. Sem configurações pessoais, credenciais, alterações no kit externo/ZIP/starter ou baseline congelado, contratos, runtime, harness, testes ou selos. Sem rebase, force push ou tag. Merge normal da divergência documental, fast-forward de main e publicação autorizados após gates e revisão. A autorização posterior amplia o escopo para reconciliar a divergência documental preservando ambos os históricos por merge normal, atualizar as branches de entrega por fast-forward e publicar sem force. Riscos: confundir snapshot histórico com estado corrente, reclassificar evidências antigas ou sobrescrever alteração local; mitigados pelos critérios acima. Falhas de infraestrutura não autorizam alterar proteções.

## Fechamento comprovado — 14/12/2026

GOV-01–GOV-09 verificados: orientação sob demanda, escopo documental fechado, referências históricas identificadas, MCPs consultados sem credenciais, alteração local preservada, limites/links conferidos, gates atuais e R2/F-02 PASS. Integração por fast-forward e publicação atômica das três branches comprovadas no checkpoint a7904ad; fechamento documental posterior sem alteração de produto. Contagens, hashes, rodadas rejeitadas, perfis e limpeza no [resumo](verification-summary.json). Próximo trabalho: especificar novo incremento funcional do frontend.
