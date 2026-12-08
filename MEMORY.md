# UDH — retomada curta

Atualizado: 08/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Fases A (`bfd6f0f`) e B (`c8ef041`) integradas em `main`:** raiz limpa, `pyproject.toml`/`bin/udh`/`scripts/dev.py` e `udh/` modularizado em 4 entrypoints + 9 subpacotes (`0` shims, `17/17` estrutura, `427/427`, `50/50` ATs, R2/F-02 `PASS` `0/0/0`; [resumo Fase B](openspec/changes/udh-domain-modularization/verification-summary.json)).
- **Correções Gateway/OpenCode (`5b95425`) integradas em `main`:** clamp real de `max_tokens`/`max_completion_tokens` + `max_output_tokens=4096` (`udh/execution/gateway.py`) e `tool_error_count` recuperável (`udh/adapters/opencode.py`); `427/427` (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra), R2/F-02 `PASS` (`0/0/0`) e validado ao vivo em nuvem via HEL 0.1.3 (`openrouter_free`).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Iniciar a especificação do Change 9 (API HTTP/jobs + provedores `B1.5`) / Change 10 (`frontend/`) / `UX-04` a partir de `main` limpa (ver [docs/frontend/RELATORIO.MD](docs/frontend/RELATORIO.MD)).

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/__main__.py`, `udh/web/server.py` nem manifestos OCI não-`provision`; zero arquivos não-`.py` e zero shims em `udh/`.
