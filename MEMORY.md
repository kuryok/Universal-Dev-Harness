# UDH — retomada curta

Atualizado: 07/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Base `main` (`e9ff808` / `b5446b9`):** Changes 1–8 e `e2e-integration-fixes` integrados; `410/410` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS` ([resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)).
- **Change atual (`feat/app-structure-and-cli-entrypoint`):** organização da raiz via `git mv` (`docs/architecture/`, `docs/legacy/`), [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md), `pyproject.toml`, `udh/app.py`, `bin/udh`, `scripts/dev.py` e testes em `tests/test_repo_structure.py` e `tests/test_app_cli.py` ([tarefas](openspec/changes/app-structure-and-cli-entrypoint/tasks.md)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Concluir T7 e revisão R2/F-02 (T8) de `app-structure-and-cli-entrypoint`; após aprovação humana, integrar em `main` e retomar `UX-04`.

## Cuidados
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `udh/web.py` nem `runtime/*.json`; zero arquivos não-`.py` em `udh/`.
