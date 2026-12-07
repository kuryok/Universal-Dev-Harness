# Tarefas — Estrutura de Aplicação, Organização da Raiz e Entrypoint CLI

Branch dedicada: `feat/app-structure-and-cli-entrypoint`
Worktree dedicada: `/tmp/udh-wt-app-structure`
Base: `main` (`e9ff808`) · [Proposta completa](proposal.md)

> **Nota para o orquestrador/implementador:** execute as tarefas em ordem dentro de `/tmp/udh-wt-app-structure`. Nunca altere `bootstrap/slice1/**`, `udh/__main__.py`, `udh/operator.py`, `udh/policy.py`, `udh/web.py`, `runtime/*.json` nem o conteúdo do baseline/registros históricos. Faça commits pequenos e limpos na branch da worktree.

- [x] **T0 — Preparação da worktree e especificação OpenSpec:** criar worktree isolada em `/tmp/udh-wt-app-structure` (branch `feat/app-structure-and-cli-entrypoint` a partir de `main` `e9ff808`) e redigir `proposal.md` + `tasks.md` aprovados.
- [x] **T1 — Reorganização da raiz com `git mv` puro (R1):**
  - Criar `docs/architecture/` e `docs/legacy/`.
  - Executar `git mv` sem editar conteúdo:
    - `Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md` → `docs/architecture/`
    - `UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md` → `docs/architecture/`
    - `relatorio.md`, `SPIKE-SLICE0-PERGUNTAS.md`, `SPIKE-SLICE0-RESULTADOS.md` → `docs/legacy/`
    - `spike/slice0` → `docs/legacy/spike-slice0` (remover pasta `spike/` vazia).
  - Criar `docs/legacy/README.md` com inventário histórico e tabela de redirecionamento de caminhos antigos → novos.
  - Verificar SHA-256 dos 4 arquivos imutáveis contra a tabela da Seção 2 de `proposal.md`.
- [x] **T2 — Contrato de estrutura e empacotamento PEP 621 (R2 + R3):**
  - Criar `docs/architecture/REPO-STRUCTURE.md` documentando allowlist da raiz, papel de cada pasta (incluindo futuras `frontend/` e `contracts/`) e regras invioláveis (`udh/` `.py`-only, `bootstrap/slice1/` congelado, limite `<= 32 KiB`, stdlib-only).
  - Criar `pyproject.toml` válido em `tomllib` (`dependencies = []`, `[project.scripts] udh = "udh.app:main"`).
- [x] **T3 — Entrypoint unificado de aplicação e launcher stdlib (R4):**
  - Implementar `udh/app.py` (100% stdlib) com `default_data_dir()`, `resolve_paths()` e subcomandos `version`, `init`, `status` (somente leitura, sem criar DB), `doctor` e `web` (loopback `127.0.0.1`, init automático v4 preservando bancos v4–v13 existentes).
  - Criar `bin/udh` (`chmod 0755`, `#!/usr/bin/env python3`, `sys.dont_write_bytecode = True`) delegando para `udh.app:main`.
- [x] **T4 — Runner de desenvolvimento stdlib-only (R5):**
  - Implementar `scripts/dev.py` (`#!/usr/bin/env python3`, 100% stdlib) com subcomandos `test`, `structure`, `conformance`, `pocs`, `images` e `web`, propagando `returncode`.
- [x] **T5 — Testes focados e guarda estrutural (R6):**
  - Criar `tests/test_repo_structure.py` (allowlist da raiz, `udh/` somente `.py` regulares, presença dos arquivos obrigatórios e do arquivo legado, SHA-256 dos 4 documentos históricos, validação `tomllib` de `pyproject.toml` e zero links Markdown locais quebrados nos docs ativos).
  - Criar `tests/test_app_cli.py` cobrindo `default_data_dir`, `resolve_paths`, `version`, `status` read-only, `init`, `doctor` (exit `0`/`3`), erros de argumento (exit `2`), ciclo `web` em porta `0` (inclusive preservando DB existente v4–v13) e execução real via subprocess de `bin/udh` e `scripts/dev.py`.
- [x] **T6 — Sincronização dos documentos ativos (R7):**
  - Atualizar links, mapa de pastas e comandos de uso/dev em `README.md`, `AGENTS.md`, `STATE.md` (`<= 60` linhas / `<= 450` palavras), `MEMORY.md` (`<= 35` linhas / `<= 300` palavras) e `openspec/project.md`.
  - Confirmar com `python3 scripts/dev.py structure` que zero links locais estão quebrados.
- [x] **T7 — Verificação integral sobre o commit candidato (`64434c2`):**
  - Confirmar `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/policy.py udh/web.py runtime` vazio.
  - Executar `python3 scripts/dev.py structure` (`PASS`: `15/15`, `0` skips, `1,259 s`).
  - Executar `python3 scripts/dev.py test` (suíte complementar integral `PASS`: `425/425`, `0` skips, `183,951 s`, com `UDH_TEST_OPENSPEC` + `UDH_TEST_DISCOVERY_PI=1`).
  - Executar `python3 scripts/dev.py conformance` e `./bin/udh doctor --conformance` (`READY`: `pi` 1.2.0 + `opencode` 1.18.35).
  - Executar `python3 scripts/dev.py pocs` (`4/4` `PASS` em `26,771 s`).
  - Executar regressão completa dos `50/50` ATs selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16`, `0` infra em `372,54 s`) sobre o commit candidato.
- [ ] **T8 — Revisão independente R2/F-02, resumo de verificação e fechamento:**
  - [x] Executar revisão independente R2/F-02 em sessão limpa (`PASS`, `0 BLOCKER`, `0 MAJOR`, `4 MINOR`).
  - [x] Registrar `openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json` (`<= 32 KiB`) e atualizar checkboxes/evidências neste `tasks.md`.
  - [ ] Integrar em `main` (fast-forward após aprovação humana) e remover a worktree temporária `/tmp/udh-wt-app-structure` somente após integração confirmada.

## Comandos rápidos de verificação (dentro de `/tmp/udh-wt-app-structure`)

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```
