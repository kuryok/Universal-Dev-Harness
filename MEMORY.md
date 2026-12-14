# UDH — retomada curta

Atualizado em 14/12/2026. Ler AGENTS.md/STATE.md e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Preparação publicada em `origin/feat/frontend-engineering-environment`. Remota `feat/frontend-guided-shell-v1` tem `9c7b67b` independente e diverge da local `83b1c9d`; preservar ambas, sem force/rebase automático.
- Workspace original `Universal Dev Harness` em main `d7832f9`, limpo. Trabalhar no frontend em `/home/debian/Área de trabalho/Universal Dev Harness-frontend`, branch `feat/frontend-engineering-environment`, baseada em `83b1c9d`.
- `feat/frontend-guided-shell-v1` preservada em `83b1c9d`; código f2010c2. Gate 2 pronto para aprovação humana, sem merge/push. [Evidências produto](openspec/changes/frontend-guided-shell-v1/verification-summary.json).
- [Preparação de engenharia](openspec/changes/frontend-engineering-environment/verification-summary.json): skills Impeccable/Security Best Practices/Playwright CLI completas nos perfis Codex/AGY; já reconhecidas no catálogo Codex desta conversa. Impeccable engine0.1.42 PASS; Playwright0.1.26 abriu/fechou Firefox162.0 headless em cache pessoal. Sem hooks ou pacotes do sistema.
- Shadcn4.23.1 MCP configurado nos dois clientes e validado (7 ferramentas), cwd fixado no frontend. Context7 OAuth configurado, mas HTTP401 sem login; consulta funcional não executada. MCPs precisam de recarregamento nos clientes.
- Node24.22.1/npm11.19.1/OpenSpec2.1.1 persistentes em `~/.local/share/udh-engineering/`, comandos no perfil. Não executar openspec init/update nem ferramentas geradoras na raiz.
- Estrutura21/21 após timeout inicial; frontend lint/formato/tipos/22testes/build PASS. Código do produto inalterado; full/conformance/POCs/selados não repetidos nesta preparação externa. Verificações anteriores e limitações VFS/tmpfs preservadas.

## Próximo passo e cuidados
- Próximo item: execução do [delta de alinhamento](openspec/changes/frontend-engineering-environment/governance-alignment.md) na branch `feat/frontend-engineering-environment`; somente depois aplicar a lista fechada. Usuário autorizou API key do Context7; MCPs expostos nesta sessão, consulta funcional pendente. Nunca ler/solicitar chaves. Alteração local preexistente no resumo preservada.
- Configurações pessoais também expõem ferramentas a outros projetos; o cwd de shadcn está preso a esta worktree. Backups privados fora do Git. Nenhuma credencial, dependência de produto, contrato, policy, schema, manifest ou selo alterado.
- Aprovação da preparação não aprova Portão 2 ou integração de 83b1c9d em main.
