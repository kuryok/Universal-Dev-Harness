# UDH — retomada curta

Atualizado em 10/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Changes 1–9 e modularização integrados em main. Core SQLite v1–v13, stdlib, 4 entrypoints e 9 subpacotes. [Governança](openspec/project.md).
- Branch `feat/change10-http-api-full-backend-exposure`: T1 `f6cb1b7`, T2 `21d3a92` e T3 `8cfd4b5` fechadas. T3: 495/495 complementares, 50/50 aceites e R2/F-02 PASS. [Resumo](openspec/changes/http-api-full-backend-exposure/verification-summary.json).
- T4 autorizada em 10/12: candidato `5c31981`, correções R2 em `d80e07b`, proxy final `07920f7`; OpenAPI `0.10.0-t4` (78/85). [Delta](openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md).

## Próximo passo
- Aprovar escopo de correção do ambiente OpenCode/Provision/OpenSpec 2.1.1; reexecutar gates no código final. Não fechar T4 nem integrar main sem aceite.
- Selados em `3046ef1`: 50/50, 714 chamadas, zero infra, limpeza. Não executados em `07920f7` (ajuste posterior de headers). Código final revalidado sem achados; sem PASS formal dos gates.
- Evidência atual: estrutura 21/21 em cópia limpa, 66/66 focados; conformance NOT_READY (Pi PASS, OpenCode AGENT_MALFORMED_STREAM). Full limpo (`744efb6`): 523 testes, 14 falhas, 5 erros, 6 skips. POC-03 falhou. Node 22.23.3 localizado; falta OpenSpec 2.1.1. Falhas OpenCode/Provision reproduzidas em `a3e9334`.

## Cuidados
- Diretórios `.agents`, `.aws`, `.codex` do ambiente quebram allowlist. Cópia limpa: `/tmp/udh-t4-verify-1avr5i_b`. Loopback exige execução ampliada; não alterar gates.
- Preservar selos v1–v6, schema, política, entrypoints protegidos e runtime. Mudanças HTTP apenas no escopo aprovado; zero dependências/frontend.
- No WSL2, usar clone LF no ext4; CRLF quebra digests e sockets UDS.
