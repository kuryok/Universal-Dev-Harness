# UDH — retomada curta

Atualizado: 07/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Base `main` (`bfd6f0f`):** Fase A (`app-structure-and-cli-entrypoint`) integrada após Changes 1–8 + E2E; `425/425` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS` ([resumo](openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json)).
- **Change atual (`feat/udh-domain-modularization`):** modularização interna de `udh/` em 4 entrypoints + 9 subpacotes de domínio (zero shims, `__init__.py` docstring-only, `udh/web/__main__.py` e rebuild offline `provision`) ([tarefas](openspec/changes/udh-domain-modularization/tasks.md)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Concluir T6 e revisão R2/F-02 (T7) de `udh-domain-modularization`; após aprovação humana, integrar em `main` e iniciar `UX-04`.

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/core/policy.py`, `udh/__main__.py`, `udh/web/server.py` nem manifestos OCI não-`provision`; zero arquivos não-`.py` e zero shims em `udh/`.
