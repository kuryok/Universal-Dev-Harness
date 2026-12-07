# Tarefas — Modularização Interna de `udh/` por Domínio

Branch dedicada: `feat/udh-domain-modularization`
Worktree dedicada: `/tmp/udh-wt-udh-modularization`
Base: `main` (`bfd6f0f`) · [Proposta completa](proposal.md)

> **Nota para o orquestrador/implementador:** execute em ordem dentro de `/tmp/udh-wt-udh-modularization`. Não deixe shims soltos na raiz de `udh/`, não coloque imports eager nos `__init__.py` dos subpacotes, não altere `bootstrap/slice1/**` nem os 3 manifestos OCI não-provision, e pare antes de integrar em `main`.

- [x] **T0 — Preparação da worktree e especificação OpenSpec:** criar worktree `/tmp/udh-wt-udh-modularization` (branch `feat/udh-domain-modularization` a partir de `main` `bfd6f0f`) e commitar `proposal.md` + `tasks.md`.
- [x] **T1 — Mover módulos de `udh/` para os 9 subpacotes de domínio (R1):**
  - Criar os 8 novos subpacotes (`core`, `discovery`, `planning`, `execution`, `dependencies`, `delivery`, `knowledge`, `web`) com `__init__.py` contendo apenas docstring.
  - Criar `udh/web/__main__.py` (`from .server import main; raise SystemExit(main())`).
  - Executar `git mv` exato dos 41 módulos conforme tabela da Seção 3 de `proposal.md` (zero shims na raiz de `udh/`).
- [x] **T2 — Atualizar imports internos em `udh/` e os 3 pontos de `__file__` (R1 + R2):**
  - Atualizar todos os imports em `udh/` (incluindo imports tardios dentro de métodos e apenas as linhas de import em `udh/__main__.py` e `udh/operator.py`).
  - Corrigir `__file__` em `udh/knowledge/skill_catalog.py`, `udh/discovery/discovery_flow.py` e `udh/execution/runtime.py` (`parents[2]` para raiz do repo e `UDH_ROOT = Path(__file__).resolve().parents[1]` para `PROVISION_LIBRARY`).
  - Validar que todos os módulos de `udh/` compilam e importam sem erros nem ciclos (`python3 -m compileall -q udh`).
- [x] **T3 — Atualizar acoplamento `provision` e reconstruir imagem OCI `provision` offline (R3):**
  - Atualizar `PROVISION_LIBRARY` em `udh/execution/runtime.py` para os 5 caminhos sob `core/` e `dependencies/`.
  - Atualizar imports em `runtime/build_image.py` e `runtime/provision_worker.py`.
  - Executar `PYTHONDONTWRITEBYTECODE=1 python3 runtime/build_image.py --target provision` (offline) e confirmar `PROVISION_STDLIB_OK` + atualização de `runtime/provision-image-manifest.json` (sem tocar nos outros 3 manifestos OCI).
- [x] **T4 — Atualizar `scripts/dev.py`, todos os testes em `tests/` e guarda estrutural (R4 + R5):**
  - Atualizar `scripts/dev.py` (`udh.execution.poc`).
  - Atualizar todos os imports, `patch('udh....')`, `run_module('udh....')` e chamadas `-m udh....` em `tests/`.
  - Adicionar `test_udh_top_level_allowlist` em `tests/test_repo_structure.py` (e garantir que `test_app_cli.py` cobre `python3 -m udh.web --help` ou entrypoint preservado).
  - Verificar via `grep` que não restam referências órfãs a módulos antigos `udh.<modulo_movido>` em `udh/`, `tests/`, `scripts/` ou `runtime/`.
- [x] **T5 — Sincronização documental completa (R6):**
  - Atualizar `docs/architecture/REPO-STRUCTURE.md` (nova árvore de `udh/` com os 9 subpacotes + allowlist do topo de `udh/` + tabela de mapeamento).
  - Atualizar links e caminhos em `README.md`, `AGENTS.md`, `STATE.md` (`<= 60` linhas / `<= 450` palavras), `MEMORY.md` (`<= 35` linhas / `<= 300` palavras), `openspec/project.md` e `docs/frontend/*.md`.
- [x] **T6 — Verificação integral sobre o commit candidato (`ebc2ade`):**
  - Conferir diff vazio nos arquivos protegidos (`bootstrap/slice1`, outros 3 manifestos OCI, Containerfiles, scripts OCI não-provision) e conferir que `udh/__main__.py` e `udh/operator.py` têm apenas alterações de import.
  - Conferir `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` (`PASS`: `17/17`, `0` skips, `0,944 s`).
  - Conferir `PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test` (`427/427` `PASS`, `0` skips em `217,669 s`).
  - Conferir `PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance` e `python3 scripts/dev.py conformance` (`READY`: `pi` 1.2.0 + `opencode` 1.18.35).
  - Conferir `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs` (`4/4` `PASS` em `24,354 s`).
  - Conferir regressão completa dos `50/50` ATs selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16`, `0` infra em `339,64 s`) sobre o commit candidato.
- [x] **T7 — Revisão independente R2/F-02, resumo de verificação e integração em `main`:**
  - [x] Executar revisão independente R2/F-02 em contexto/subagente limpo (`PASS`, `0 BLOCKER`, `0 MAJOR`, `0 MINOR`).
  - [x] Gravar `openspec/changes/udh-domain-modularization/verification-summary.json` (`<= 32 KiB`) e atualizar checkboxes/evidências neste `tasks.md`.
  - [x] Integrado em `main` (`c8ef041`) por fast-forward após aprovação humana explícita, worktree `/tmp/udh-wt-udh-modularization` removida e E2E completo (`tests.test_e2e_integration_fixes`) revalidado diretamente em `main` (`4/4 OK` em `20,474 s`, `0` skips).

## Comandos rápidos de verificação (dentro de `/tmp/udh-wt-udh-modularization`)

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=1 UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```
