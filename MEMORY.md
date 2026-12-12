# UDH — retomada curta

Atualizado em 11/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Changes 1–9 e modularização integrados em main. Core SQLite v1–v13, stdlib, 4 entrypoints e 9 subpacotes. [Governança](openspec/project.md).
- Branch `feat/change10-http-api-full-backend-exposure`: T1–T5 verificadas e fechadas. T5 `5480f65` (fechamento documental `516d54f`), aprovada explicitamente em 11/12: sete rotas, três jobs, OpenAPI 0.10.0-t5 (85/92). [Delta](openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md).
- T5: estrutura 21/21, foco 52/52, full 549/549 (0 skips), conformance READY, POCs 4/4, selados 50/50 (714 chamadas, zero infra, limpeza), R2/F-02 PASS (0/0/0), full independente final 549/549. [Evidências](openspec/changes/http-api-full-backend-exposure/verification-summary.json).

## Próximo passo
- Na mesma branch, obter Portão Humano 1 do [checklist T6](openspec/changes/http-api-full-backend-exposure/t6-release-and-verification.md), revalidado com R2/F-02 documental PASS (0/0/0), antes de implementar. Integração exige Portão 2 separado, com prova do fast-forward antes de registrar MERGED_TO_MAIN. T6 não executada.

## Cuidados
- Usar cópia limpa: diretórios injetados `.agents`, `.aws`, `.codex` violam allowlist. Estrutura antes do teste que gera `oom`; mesmos 549 casos únicos do discovery. Full T5 `/tmp/udh-t5-final-full-tjuel71n`; R2 final `/tmp/udh-t5-r2-review-final-rt5xvjw6`.
- Primeiro full: 1 skip por Node fora do PATH; corrigido no ambiente. Primeira full R2: Pi AGENT_STREAM_INTERRUPTED no doctor, causa exata desconhecida; isolado e full final passaram sem mudar fontes/testes/limites. Não afirmar estabilização comprovada.
- Selados no clone tmpfs `/tmp/udh-t5-sealed-5480f65`, todos passaram com limites originais. Resumos `/tmp/udh-t5-sealed-summary.json`.
- OpenSpec 2.1.1 offline e Node 22.23.3: `/tmp/udh-t4-openspec/node_modules/.bin` deve estar no PATH. `/tmp` é temporário; tarball permanece no cache npm. Nenhuma dependência nova.
- Preservar selos, schema, política e entrypoints protegidos; sem frontend ou novos provedores. Nenhum novo re-pin OCI na T5.
