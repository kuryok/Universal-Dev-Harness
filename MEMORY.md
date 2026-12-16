# UDH — retomada curta

16/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- T1 (`4f38deb`) e T2 (`f66d0f0`) integradas em `main` (`725e823`) após gates completos e R2/F-02 `PASS`. [Resumo](openspec/changes/managed-local-git/verification-summary.json).
- [Delta T3](openspec/changes/managed-local-git/t3-plan-abandonment.md) proposto na branch `feat/managed-local-git-t3` (decisões do usuário: ref Git privada `refs/udh/abandoned/...` sem SQLite, árvore limpa obrigatória, somente plano vigente).

## Próximo item
- **Aguardar aprovação humana da T3.** Depois: registrar aprovação em `proposal.md`/`t3-plan-abandonment.md`/`tasks.md`, escrever testes complementares e implementar só nos 4 arquivos permitidos.

## Cuidados
- `.git` é somente leitura no sandbox: operações Git de escrita exigem permissão explícita.
- Não mexer em `frontend/`, SQLite, HTTP/OpenAPI ou CLI na T3.
