# UDH — retomada curta

Atualizado: 07/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Fase A integrada em `main` (`bfd6f0f`):** `app-structure-and-cli-entrypoint` após Changes 1–8 + E2E (`425/425`, `50/50` ATs, R2/F-02 `PASS`, [resumo](openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json)).
- **Fase B integrada em `main` (`c8ef041`, candidato `ebc2ade`):** `udh-domain-modularization` (4 entrypoints + 9 subpacotes de domínio, `0` shims, `__init__.py` docstring-only, `udh/web/__main__.py`, rebuild offline `provision` `sha256:db48ed46...`); `17/17` estrutura + `4/4` E2E `v13` revalidados em `main`, `427/427` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS` (`0/0/0`) ([tarefas](openspec/changes/udh-domain-modularization/tasks.md), [resumo](openspec/changes/udh-domain-modularization/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Iniciar a especificação do Change 9 (API HTTP/jobs) / Change 10 (`frontend/`) / `UX-04` a partir de `main` limpa (ver [docs/frontend/RELATORIO.MD](docs/frontend/RELATORIO.MD)).

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/__main__.py`, `udh/web/server.py` nem manifestos OCI não-`provision`; zero arquivos não-`.py` e zero shims em `udh/`.
