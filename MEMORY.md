# UDH — retomada curta

Atualizado: 08/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Fases A (`bfd6f0f`) e B (`c8ef041`) integradas em `main`:** raiz limpa, `pyproject.toml`/`bin/udh`/`scripts/dev.py` e `udh/` modularizado em 4 entrypoints + 9 subpacotes (`0` shims, `17/17` estrutura, `427/427`, `50/50` ATs, R2/F-02 `PASS` `0/0/0`; [resumo Fase B](openspec/changes/udh-domain-modularization/verification-summary.json)).
- **Correções Gateway/OpenCode (`5b95425`) integradas em `main`:** clamp real de `max_tokens`/`max_completion_tokens` + `max_output_tokens=4096` (`udh/execution/gateway.py`) e `tool_error_count` recuperável (`udh/adapters/opencode.py`); `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra), R2/F-02 `PASS` (`0/0/0`) e validado ao vivo em nuvem via HEL 0.1.3 (`openrouter_free`).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Branch `feat/change9-core-api-hardening-jobs-and-providers` (base `main` `95e4a24`), Change 9 ([proposal.md](openspec/changes/core-api-hardening-jobs-and-providers/proposal.md), [tasks.md](openspec/changes/core-api-hardening-jobs-and-providers/tasks.md)): T0 concluído (`docs/frontend/` e `openspec/project.md` reconciliados); revisar/aprovar contrato T1 (`C9-01`) e iniciar T1 (100% backend + `contracts/udh-api.openapi.json`; `frontend/` apenas no Change 10+ em worktree).

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/__main__.py` nem manifestos OCI não-`provision`; `udh/web/server.py` só muda dentro do escopo aprovado do Change 9; zero arquivos não-`.py` e zero shims em `udh/`.
