# Preparação do ambiente de engenharia do frontend

Status: preparação executada em 13/12/2026; alinhamento de governança verificado em 14/12/2026, com R2/F-02 PASS e integração/publicação em main comprovadas. O usuário aprovou também o Portão 2 do Change 11 e integração/publicação condicionadas aos gates e à revisão independente, condições cumpridas e comprovadas no checkpoint a7904ad.

## Objetivo

Preparar os perfis pessoais e a worktree física do frontend, reconciliar a governança ativa e fechar a entrega preservando Core, contratos, selos e evidências. Não adicionar ferramentas ao produto.

## Escopo autorizado

Worktree `Universal Dev Harness-frontend`, branch `feat/frontend-engineering-environment`, baseada na entrega `83b1c9d` do Change 11. Workspace original em `main`; integração por fast-forward após verificação e R2/F-02. Reconciliar a branch remota do Change 11 por merge normal, preservando o commit documental `9c7b67b` e as evidências posteriores, sem rebase ou force.

Preparação original: skills Impeccable e Security Best Practices completas nos perfis Codex/AGY; Playwright CLI com navegador fixado em cache pessoal; MCP shadcn no cwd do frontend; Context7 inicialmente OAuth. Em 14/12/2026 o usuário autorizou API key pessoal configurada no cliente e ambos os MCPs responderam nesta sessão Codex. Isso não revalida AGY nem implica leitura de configuração privada. Nenhuma credencial foi recebida ou registrada.

Revisões da preparação: Impeccable `6a5c946804d4429fbc04662917b5f1d1cd276be9` (skill 4.13.8/engine 0.1.42); Security Best Practices `49f948faa9258a0c61caceaf225e179651397431`; Playwright CLI 0.1.26; shadcn 4.23.1 já aprovado no frontend; Node 24.22.1 e OpenSpec 2.1.1 pessoais. Sem dependências novas, hooks, extensões experimentais, componentes novos ou alteração de permissões.

## Arquivos e critérios

O [delta original](tooling-setup.md) define a preparação externa. O [delta aprovado de alinhamento](governance-alignment.md) contém a lista fechada ampliada, critérios verificáveis e autorização de integração/publicação. A orientação do kit é referência histórica, não substituto automático de AGENTS.

[Tarefas](tasks.md) e [resumo compacto](verification-summary.json) distinguem instalação histórica, exposição atual, consulta funcional, aprovação humana, verificação e integração efetiva. Nenhuma aprovação substitui evidência.
