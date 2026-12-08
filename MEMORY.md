# UDH — retomada curta

Atualizado: 08/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Fases A (`bfd6f0f`) e B (`c8ef041`) integradas em `main`:** raiz limpa, `pyproject.toml`/`bin/udh`/`scripts/dev.py` e `udh/` modularizado em 4 entrypoints + 9 subpacotes (`0` shims, `17/17` estrutura, `427/427`, `50/50` ATs, R2/F-02 `PASS` `0/0/0`; [resumo Fase B](openspec/changes/udh-domain-modularization/verification-summary.json)).
- **Correções Gateway/OpenCode (`5b95425`) integradas em `main`:** clamp real de `max_tokens`/`max_completion_tokens` + `max_output_tokens=4096` (`udh/execution/gateway.py`) e `tool_error_count` recuperável (`udh/adapters/opencode.py`); `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra), R2/F-02 `PASS` (`0/0/0`) e validado ao vivo em nuvem via HEL 0.1.3 (`openrouter_free`).
- **Change 9 T1–T4 (`14e21e5`, `READY_FOR_HUMAN_APPROVAL`):** OpenAPI `0.9.0` (`21/24`, [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json)), [`udh/web/jobs.py`](udh/web/jobs.py), [`udh/execution/providers.py`](udh/execution/providers.py); `18/18` estrutura, `458/458` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs (`0` infra), R2/F-02 `PASS` (`0/0/0`, [resumo](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Branch `feat/change9-core-api-hardening-jobs-and-providers` ([proposal.md](openspec/changes/core-api-hardening-jobs-and-providers/proposal.md), [tasks.md](openspec/changes/core-api-hardening-jobs-and-providers/tasks.md), [t4](openspec/changes/core-api-hardening-jobs-and-providers/t4-release-and-verification.md)): T0–T4 concluídos/verificados; próximo passo: **aprovação humana** para merge fast-forward em `main` antes do Change 10+ (`frontend/` em worktree dedicada).

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/__main__.py` nem manifestos OCI não-`provision`; `udh/web/server.py` só muda dentro do escopo aprovado do Change 9; zero arquivos não-`.py` e zero shims em `udh/`.
