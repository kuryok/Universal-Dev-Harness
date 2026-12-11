# UDH — retomada curta

Atualizado em 10/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Fases A (`bfd6f0f`) e B (`c8ef041`) integradas em `main`:** raiz limpa, `pyproject.toml`/`bin/udh`/`scripts/dev.py` e `udh/` modularizado em 4 entrypoints + 9 subpacotes (`0` shims, `17/17` estrutura, `427/427`, `50/50` ATs, R2/F-02 `PASS` `0/0/0`; [resumo Fase B](openspec/changes/udh-domain-modularization/verification-summary.json)).
- **Correções Gateway/OpenCode (`5b95425`) integradas em `main`:** clamp real de `max_tokens`/`max_completion_tokens` + `max_output_tokens=4096` (`udh/execution/gateway.py`) e `tool_error_count` recuperável (`udh/adapters/opencode.py`); `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra), R2/F-02 `PASS` (`0/0/0`) e validado ao vivo em nuvem via HEL 0.1.3 (`openrouter_free`).
- **Change 9 integrado em `main` (`14e21e5`):** OpenAPI `0.9.0` (`21/24`, [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json)), [`udh/web/jobs.py`](udh/web/jobs.py), [`udh/execution/providers.py`](udh/execution/providers.py); `18/18` estrutura, `458/458` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS` (`0/0/0`, [resumo](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Branch `feat/change10-http-api-full-backend-exposure`. T1 (`f6cb1b7`) e T2 (`21d3a92`) verificadas e fechadas. T2: `19/19` estrutura, `67/67` focados (`0` skips), `483/483` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs selados (`0` infra) e R2/F-02 `PASS` (`0/0/2` MINOR não bloqueantes). [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md)
- T3 fechada em `8cfd4b5` (`495/495`, `50/50` aceites e R2/F-02 `PASS`). Delta T4 [redigido](openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md), sem implementação. Replay entre runs e encerramento síncrono corrigidos; revalidação documental `PASS` (`0/0/0`). Aguardar aprovação humana. [Resumo T3](openspec/changes/http-api-full-backend-exposure/verification-summary.json)

## Cuidados
- T4 documental: `structure` 16/20; raiz com diretórios de ambiente e startups web falharam. Loopback: `PermissionError`. Demais gates não reexecutados.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/__main__.py` nem `runtime/*.json`; `udh/web/server.py` só muda dentro de change OpenSpec aprovado; zero arquivos não-`.py` e zero shims em `udh/`.
