# UDH — retomada curta

Atualizado em 12/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Base `main` (`d7832f9`): Change 10 T1–T6 integrado em `e654da2`, fechamento `475a404`; candidato T6 `bbee896`, pai documental `b995e63`. OpenAPI 1.0.0, 85 rotas / 92 operações; somente metadados + asserção alterados na T6.
- Estrutura 21/21, OpenAPI 4/4, full 549/549 (0 skips), conformance READY pelas duas entradas, POCs 4/4, selados 50 únicos/714 chamadas/0 infra na rodada aprovada/limpeza integral e R2/F-02 PASS. [Evidências](openspec/changes/http-api-full-backend-exposure/verification-summary.json).
- Portão 2 aprovado em 12/12 (“Sim, aprovo!”) sobre `e110cda`; fast-forward comprovado para `e654da2`, árvore limpa antes da documentação posterior. MERGED_TO_MAIN. Portão 1 aprovado em 11/12.

## Próximo passo
- Branch de retomada: `feat/frontend-guided-shell-v1`. T1 implementada no candidato `cf8ef4e`, revisão de código sem achados. Próximo item: obter as quatro imagens pelos digests fixados ou usar o host que as possui. Repetir os gates pendentes antes do Portão 2. [Tarefas](openspec/changes/frontend-guided-shell-v1/tasks.md) · [Verificação](openspec/changes/frontend-guided-shell-v1/verification-summary.json).

## Cuidados
- Primeira full T6 falhou em inspecting.wait(10), depois isolado e full nova passaram. v1/v5 tiveram rejeições de infraestrutura/auditoria antes das rodadas aprovadas; causa específica não preservada. Não afirmar estabilização. Incidentes T5 e dívidas MINOR T2/T3 no resumo.
- Usar cópia limpa e estrutura antes de POC gerar oom; mesmos 549 casos do discovery. Sem bytecode. Preservar diretórios injetados e arquivos congelados/protegidos; sem alterações nos contratos e arquivos protegidos.
- OpenSpec offline/Node: `/tmp/udh-t4-openspec/node_modules/.bin` no PATH e node co-localizado. Evidências temporárias prefixo `/tmp/udh-t6-`; clone dos selados removido após coleta. `/tmp` é temporário; hashes/referências duráveis no Git.

- Referência para a próxima sessão de frontend: [UDH Engineering Kit v0.3.1](docs/frontend/UDH-Engineering-Kit-v0.3.1.zip).
