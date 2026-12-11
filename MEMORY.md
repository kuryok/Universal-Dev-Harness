# UDH — retomada curta

Atualizado em 11/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Changes 1–9 e modularização integrados em main. Core SQLite v1–v13, stdlib, 4 entrypoints e 9 subpacotes. [Governança](openspec/project.md).
- Branch `feat/change10-http-api-full-backend-exposure`: T1 `f6cb1b7`, T2 `21d3a92`, T3 `8cfd4b5` e T4 `db7d761` verificadas e fechadas. Fechamento documental `d0b824c`. Sem integração do Change 10 em main.
- T4: código `07920f7`, re-pin OpenCode/Provision aprovado em `db7d761`; OpenAPI `0.10.0-t4` (78/85). [Delta](openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md).
- Gates T4 (sessão anterior, 11/12): estrutura 21/21, focados 66/66, full 525/525 (0 skips), conformance READY, POCs 4/4, selados 50/50 (714 chamadas, zero infra, limpeza), revisão independente R2/F-02 PASS (0/0/0). [Evidências](openspec/changes/http-api-full-backend-exposure/verification-summary.json).

## Próximo passo
- Branch de retomada: `feat/change10-http-api-full-backend-exposure`. [Delta T5](openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md): 7 rotas, 3 jobs e OpenAPI proposto 85/92. R2/F-02 documental PASS em 11/12 (0/0/0). Próximo item: aprovação humana antes de implementar T5. T5/T6 não implementadas; integração em main exige aprovação posterior.
- Documentação T5 verificada: estrutura 21/21 e OpenAPI 3/3 em cópia limpa, com loopback habilitado após bloqueio inicial do sandbox.

## Cuidados
- Usar cópia limpa: diretórios injetados `.agents`, `.aws`, `.codex` violam allowlist no workspace. Full passou em `/tmp/udh-t4-full-4nbk9eho`, com estrutura primeiro e todos os 525 casos preservados. `test_poc_01_live` gera `oom` na pasta de execução. Uma espera de Provision falhou na primeira rodada e passou na rodada completa final, sem relaxamento.
- Selado v6 passou em clone Git tmpfs `/tmp/udh-t4-sealed-tmpfs`, após timeout de limpeza no ext4. Os limites originais foram preservados e os resíduos próprios removidos.
- OpenSpec 2.1.1 offline: `/tmp/udh-t4-openspec/node_modules/.bin/openspec`, Node 22.23.3 na mesma pasta via symlink. `/tmp` é temporário; tarball íntegro permanece no cache npm local. Nenhuma dependência nova no projeto.
- Preservar selos, schema, política e entrypoints protegidos. Apenas os dois manifestos OCI receberam a exceção aprovada. Sem frontend ou novos provedores.
