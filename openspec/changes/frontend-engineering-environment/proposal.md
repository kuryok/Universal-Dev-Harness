# Preparação do ambiente de engenharia do frontend

Status: execução solicitada pelo usuário em 13/12/2026 ao reafirmar a preparação já definida no Engineering Kit v0.3.1 e a worktree separada. Escopo exclusivamente de engenharia; não aprova o Portão 2 do Change 11.

## Objetivo

Preparar a worktree física de frontend e os perfis pessoais Codex/AGY conforme o kit, com revisões identificadas, sem dependências no produto, hooks ou novos artefatos na raiz. O candidato 83b1c9d do Change 11 permanece preservado. Main continua d7832f9.

## Escopo autorizado

Worktree irmã Universal Dev Harness-frontend, branch feat/frontend-engineering-environment baseada em 83b1c9d; workspace original retorna a main. Transportar somente node_modules/dist gerados nesta sessão. Aplicar os AGENTS já versionados, sem substituir instruções por um template antigo.

Instalar Impeccable e Security Best Practices completos nos perfis pessoais Codex/AGY, com referências/licenças. Preparar Playwright CLI, Context7 OAuth e shadcn MCP com cwd explícito no frontend. Nenhuma chave real será recebida; autenticação OAuth é tarefa do usuário. Instalar, quando ausente, somente o navegador fixado pela versão do Playwright na cache pessoal para tornar a ferramenta utilizável. Não instalar dependências de sistema, hooks, extensões experimentais, Next.js, Vercel SDK ou componentes novos.

Revisões selecionadas: Impeccable 6a5c946804d4429fbc04662917b5f1d1cd276be9 (skill 4.13.8/engine 0.1.42); Security Best Practices 49f948faa9258a0c61caceaf225e179651397431; @playwright/cli 0.1.26; shadcn 4.23.1 já aprovado no frontend; Node 24.22.1 e OpenSpec 2.1.1 preservados em localização pessoal persistente. Configurações/instalações ficam fora do repositório. O Context7 usa o endpoint OAuth oficial, sem pacote ou chave no projeto.

## Arquivos rastreados permitidos

Somente esta pasta OpenSpec, STATE.md/MEMORY.md, README.md e openspec/project.md desta branch, para sincronização documental. Nenhuma alteração de produto, contrato, policy, testes, selos, harness, CI ou lockfile. Artefatos pessoais e backups privados nunca entram no Git.

## Critério de pronto

[Delta](tooling-setup.md) e [tarefas](tasks.md). Resultado por ferramenta deve distinguir instalado/configurado, teste funcional e ativação/autenticação pendente. A preparação não prova que novos MCPs já foram carregados nesta conversa.

## Delta de alinhamento documental proposto em 14/12/2026

O usuário solicitou alinhamento completo da governança. O [delta de alinhamento](governance-alignment.md) define arquivos, gatilhos sob demanda, atualização da autenticação do Context7 e verificação; aprovado pelo usuário em 14/12/2026, com extensão de escopo para reconciliação documental, Portão 2 e integração/publicação condicionadas aos gates e à revisão independente. A autorização de API key já foi dada pelo usuário; este registro não afirma consulta funcional nem integração do Change 11.
