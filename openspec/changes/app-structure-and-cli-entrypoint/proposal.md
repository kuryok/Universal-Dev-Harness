# Estrutura de Aplicação, Organização da Raiz e Entrypoint CLI (`app-structure-and-cli-entrypoint`)

**Estado:** Aprovado pelo usuário em 07/12/2026; worktree e especificação criados para execução pelo orquestrador/implementador.
**Branch dedicada:** `feat/app-structure-and-cli-entrypoint` (a partir de `main` em `e9ff808`).
**Worktree dedicada:** `/tmp/udh-wt-app-structure`.
**Referências:** [tarefas](tasks.md) · [governança](../../project.md) · [arquitetura preliminar de frontend](../../../docs/frontend/FRONTEND-ARCHITECTURE.md).

---

## 1. Motivação e Objetivo

O backend do UDH completou os Changes 1–8 e as correções E2E (`410/410` testes complementares, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` testes de aceite selados `v1–v6` `PASS`), porém o repositório ainda apresentava aparência de laboratório experimental:

- Raiz poluída com 9 documentos Markdown (incluindo baseline, nota derivada, relatório de auditoria e relatórios do spike) misturados a código descartável (`spike/slice0/`).
- Ausência de empacotamento padrão Python (`pyproject.toml`), ausência de comando unificado de aplicação (`udh` / `bin/udh`) e ausência de runner de desenvolvimento compatível com ambientes sem `make` ou `pip`.
- Ausência de um contrato formal de organização de pastas e de um teste automatizado que impeça o retorno de arquivos soltos na raiz ou violações de fronteira em `udh/`.

Este change transforma o repositório em uma **estrutura sólida de aplicação local-first**, 100% compatível com Python 3 stdlib (sem exigir `pip`, `setuptools` ou `make` no host), preservando integralmente todas as invariantes de segurança, os 50 ATs selados `v1–v6` e o histórico byte-a-byte dos documentos normativos e registros históricos.

---

## 2. Invariantes e Arquivos Protegidos (PROIBIDO ALTERAR)

O implementador/orquestrador **NÃO PODE**:

1. **Mover, renomear ou editar qualquer arquivo sob `bootstrap/slice1/**`** (harness e selos congelados `v1–v6`).
2. **Mover `udh/` para fora da raiz** (ex.: não usar `src/udh/`): `bootstrap/slice1/integrate_block.py` e `bootstrap/slice1/integrate_policy.py` executam `git ls-tree -r --name-only <ref> -- udh` e validam `name.startswith('udh/') and name.endswith('.py')`.
3. **Adicionar qualquer arquivo não-`.py` dentro de `udh/`** (zero `.json`, `.md`, `.html`, `.js`, `.css`, `.toml`, etc. sob `udh/`).
4. **Editar `udh/__main__.py`, `udh/operator.py`, `udh/policy.py`, `udh/web.py` ou `runtime/*.json`** (manifestos OCI fixados por digest).
5. **Reorganizar os 44 módulos de teste existentes sob `tests/` em subpastas** ou dividir os 45 módulos existentes sob `udh/` em subpacotes neste change (evita quebrar 16 imports cruzados em `tests/` e 9 referências a `parents[1]`, mantendo o change focado e de baixo risco).
6. **Adicionar qualquer dependência externa de runtime ou build** (Core e scripts 100% Python 3 stdlib).
7. **Editar 1 único byte do conteúdo** do baseline normativo nem dos registros históricos movidos (apenas `git mv` puro, validado por SHA-256 abaixo).
8. **Reescrever propostas encerradas em `openspec/changes/*`** (apenas novos documentos e os documentos ativos de governança são atualizados).
9. **Alterar `main` diretamente** ou commitar relatórios JSON pesados (`> 32 KiB`).

### Hashes SHA-256 obrigatórios de preservação integral (antes e depois do `git mv`)

| Arquivo original | Destino obrigatório | SHA-256 imutável |
|---|---|---|
| `Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md` | `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md` | `7bd379de9d71787d53327f7695ccdc37f3f1d5368cb654dc7a5bbb2f8419b282` |
| `relatorio.md` | `docs/legacy/relatorio.md` | `5743b10d14f5373d5a9b328cde171434477fb5f191eebd75e195a136abe45b19` |
| `SPIKE-SLICE0-PERGUNTAS.md` | `docs/legacy/SPIKE-SLICE0-PERGUNTAS.md` | `b4bec3ff4883682c4b49b786be5d9cbeaac6d88ff898c1e4b82ee88de196a070` |
| `SPIKE-SLICE0-RESULTADOS.md` | `docs/legacy/SPIKE-SLICE0-RESULTADOS.md` | `745ceb3f951be75212520bed64417c42917bd90b9618abdd1937936171bd87a1` |

---

## 3. Estrutura Alvo do Repositório

```text
Universal-Dev-Harness/
├── README.md                  # Entrada enxuta do projeto com comandos reais
├── AGENTS.md                  # Instruções e regras operacionais do agente
├── STATE.md                   # Estado atual do projeto (<= 60 linhas, <= 450 palavras)
├── MEMORY.md                  # Retomada curta (<= 35 linhas, <= 300 palavras)
├── pyproject.toml             # Metadados PEP 621 (zero deps no Core, script `udh`)
├── .gitignore
├── .gitattributes
├── bin/
│   └── udh                    # Launcher executável 100% Python 3 stdlib (`chmod +x`)
├── udh/                       # Core Python (100% .py, stdlib-only)
│   ├── app.py                 # NOVO: CLI unificada de aplicação (`web`, `doctor`, `init`, `status`, `version`)
│   └── ...                    # Módulos existentes intactos
├── runtime/                   # Infraestrutura OCI (Containerfiles, manifestos, workers)
├── scripts/
│   └── dev.py                 # NOVO: runner de dev/verificação 100% Python 3 stdlib
├── tests/                     # Suíte complementar + NOVOS `test_repo_structure.py` e `test_app_cli.py`
├── openspec/                  # Requisitos, governança e changes aprovados
├── docs/
│   ├── architecture/          # Baseline normativo (intocado), v2.5.1 e REPO-STRUCTURE.md
│   ├── frontend/              # Arquitetura, contratos e matriz do frontend (existente)
│   └── legacy/                # README.md + relatorio.md + SPIKE-SLICE0-*.md + spike-slice0/
└── bootstrap/                 # Legado congelado de regressão dos 50 ATs selados v1–v6 (intocado)
```

*(Diretórios futuros reservados no contrato `docs/architecture/REPO-STRUCTURE.md`, sem criar pastas vazias agora: `frontend/` e `contracts/`.)*

---

## 4. Requisitos Detalhados

### R1 — Reorganização da raiz via `git mv` puro
1. Criar `docs/architecture/` e `docs/legacy/`.
2. Mover via `git mv` sem modificar conteúdo:
   - `Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md` → `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md`
   - `UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md` → `docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md`
   - `relatorio.md` → `docs/legacy/relatorio.md`
   - `SPIKE-SLICE0-PERGUNTAS.md` → `docs/legacy/SPIKE-SLICE0-PERGUNTAS.md`
   - `SPIKE-SLICE0-RESULTADOS.md` → `docs/legacy/SPIKE-SLICE0-RESULTADOS.md`
   - `spike/slice0` → `docs/legacy/spike-slice0` (removendo o diretório `spike/` vazio da raiz).
3. Criar `docs/legacy/README.md` explicando:
   - O caráter histórico/descartável dos artefatos arquivados (`relatorio.md`, `SPIKE-SLICE0-*`, `spike-slice0/`).
   - A tabela de redirecionamento de caminhos antigos → novos, deixando explícito que propostas encerradas anteriores em `openspec/changes/*` preservam seus caminhos históricos sem reescrita retroativa.

### R2 — Contrato formal de estrutura (`docs/architecture/REPO-STRUCTURE.md`)
Documentar de forma objetiva e verificável:
1. A allowlist exata de arquivos e pastas permitidos na raiz do repositório.
2. O papel de cada pasta de primeiro nível (`bin/`, `udh/`, `runtime/`, `scripts/`, `tests/`, `openspec/`, `docs/`, `bootstrap/`) e das pastas reservadas para futuros changes (`frontend/`, `contracts/`).
3. As regras arquiteturais permanentes:
   - `udh/` contém exclusivamente arquivos `.py` e 100% biblioteca padrão Python 3; zero symlinks e zero assets web soltos.
   - `bootstrap/slice1/` permanece congelado para regressão dos 50 ATs selados `v1–v6`.
   - Novos documentos de arquitetura vão para `docs/architecture/`; análises de frontend para `docs/frontend/`; artefatos obsoletos para `docs/legacy/`.
   - Evidências em JSON commitadas no Git obedecem ao limite `<= 32 KiB`.
   - Nenhum código de aplicação depende de `make`, `pip` ou pacotes externos para operar o Core.

### R3 — Empacotamento PEP 621 stdlib-only (`pyproject.toml`)
Criar `pyproject.toml` na raiz contendo:
- `[project]`:
  - `name = "universal-dev-harness"`
  - `version = "0.8.0-dev"`
  - `description = "Sistema local-first deterministico para conduzir ideias a software funcional, testado e utilizavel."`
  - `readme = "README.md"`
  - `requires-python = ">=3.11"`
  - `dependencies = []`
- `[project.scripts]`:
  - `udh = "udh.app:main"`
- Comentário claro explicando que o Core é 100% stdlib e executável diretamente via `./bin/udh` ou `python3 -m udh.app` sem exigir `pip`/`setuptools`.
- Deve fazer parse limpo com `tomllib` (stdlib Python 3.11+).

### R4 — Entrypoint unificado de aplicação (`udh/app.py` + `bin/udh`)
Criar `udh/app.py` (fachada fina, determinística, 100% stdlib, sem criar autoridade paralela nem modificar `udh/__main__.py` ou `udh/web.py`):

1. **Constantes e resolução de caminhos:**
   - `APP_NAME = 'universal-dev-harness'`
   - `APP_VERSION = '0.8.0-dev'`
   - `default_data_dir() -> Path`: retorna `Path(xdg) / 'udh'` se `os.environ.get('XDG_DATA_HOME', '').strip()` existir, caso contrário `Path.home() / '.local' / 'share' / 'udh'`.
   - `resolve_paths(*, data_dir: str | Path | None = None, db: str | Path | None = None, store: str | Path | None = None) -> tuple[Path, Path]`:
     - `base = Path(data_dir).expanduser() if data_dir is not None else default_data_dir()`
     - `db_path = Path(db).expanduser() if db is not None else base / 'udh.sqlite'`
     - `store_path = Path(store).expanduser() if store is not None else base / 'trust_store'`
     - Retorna `(db_path, store_path)` (coerente com `udh.trust_store.default_store_dir()`).
2. **Subcomandos da CLI (`python3 -m udh.app` e `./bin/udh`):**
   - `version`: imprime JSON `{"name": APP_NAME, "version": APP_VERSION, "python_version": ..., "core_stdlib_only": true}` e retorna `0`.
   - `init [--data-dir PATH] [--db PATH] [--store PATH] [--schema-version {1,4}]`:
     - Padrão `--schema-version 4`.
     - Cria `db_path.parent` (`mkdir(parents=True, exist_ok=True)`), inicializa o banco via `CoreService(SQLiteStore(str(db_path))).initialize(schema_version=int(args.schema_version))` e garante inicialização do diretório da `TrustStore(store_path)`.
     - Imprime JSON `{"db_path": str(db_path), "store_dir": str(store_path), "schema_version": version}` e retorna `0`.
   - `status [--data-dir PATH] [--db PATH] [--store PATH] [--limit N]`:
     - **Somente leitura** (nunca cria arquivo SQLite nem pasta `trust_store` se ainda não existirem!).
     - `--limit` inteiro `1..1000` (padrão `100`; rejeitar valores fora do intervalo com exit code `2`).
     - Se `db_path.is_file()`: abre `CoreService(SQLiteStore(str(db_path)))`, chama `list_runs(limit=args.limit)` e contabiliza estados `PENDING`, `IN_PROGRESS`, `BLOCKED`, `DONE`.
     - Imprime JSON com `db_path`, `db_exists`, `store_dir`, `store_exists`, `runs_count` e `counts` (`PENDING`, `IN_PROGRESS`, `BLOCKED`, `DONE`). Retorna `0`.
   - `doctor [--data-dir PATH] [--db PATH] [--store PATH] [--conformance] [--adapter {pi,opencode,all}]`:
     - Determina `effective_db`: se `--db` foi informado, passa `str(db_path)` (falhando fechado se inválido); caso contrário, passa `str(db_path)` apenas se `db_path.is_file()` (senão `None`, evitando erro quando o usuário roda `udh doctor` antes de `udh init`).
     - Delega para `CoreService.doctor(db_path=effective_db, store_dir=str(store_path), run_conformance=args.conformance, adapters=selected_adapters)`.
     - Imprime JSON e retorna `3` se `payload['overall_status'] == 'NOT_READY'`, senão `0`.
   - `web [--data-dir PATH] [--db PATH] [--store PATH] [--port PORT]`:
     - `--port` inteiro `0..65535` (padrão `0`, efêmera; rejeitar valores fora do intervalo com exit code `2`).
     - Cria `db_path.parent` se necessário; se `not db_path.exists()`, inicializa via `core.initialize(schema_version=4)`. Se já existir banco compatível (`v4–v13`), reutiliza sem alterar a versão.
     - Sobe `GuidedWebServer(core_service=core, trust_store=TrustStore(store_path), host='127.0.0.1', port=args.port)` (sempre loopback `127.0.0.1`, preservando `B1.7` e `B3.6`).
     - Trata `SIGINT`/`SIGTERM`, imprime a URL de entrada com `flush=True`, aguarda parada e encerra `server.stop()` em bloco `finally`. Retorna `0`.
   - Tratamento de erros: `CoreError`, `OSError` e `ValueError` de domínio imprimem mensagem clara em `stderr` e retornam `1`. Argumentos inválidos retornam `2`.
3. **Launcher `bin/udh`:**
   - Script executável (`chmod 0755`), shebang `#!/usr/bin/env python3`, 100% stdlib.
   - Define `sys.dont_write_bytecode = True`.
   - Insere `str(Path(__file__).resolve().parents[1])` no início de `sys.path` caso ausente.
   - Chama `from udh.app import main; raise SystemExit(main())`.

### R5 — Runner de desenvolvimento stdlib-only (`scripts/dev.py`)
Criar `scripts/dev.py` (`#!/usr/bin/env python3`, 100% stdlib, sem exigir `make` nem `pip`) com os subcomandos:
- `test [args...]`: executa `sys.executable -m unittest discover -s tests` (ou `sys.executable -m unittest <args>` quando um alvo explícito for passado após `--` ou argumentos posicionais de teste) com `PYTHONDONTWRITEBYTECODE=1` e `TMPDIR=<repo>/bootstrap/slice1` (respeitando `TMPDIR` se já estiver definido no ambiente).
- `structure`: executa `sys.executable -m unittest tests.test_repo_structure tests.test_app_cli` com `PYTHONDONTWRITEBYTECODE=1`.
- `conformance [--adapter {pi,opencode,all}]`: executa `sys.executable -m udh doctor --conformance` (+ `--adapter`).
- `pocs`: executa `sys.executable -m udh.poc`.
- `images [--target {all,provision,pi,opencode,artifact}]`: executa `sys.executable runtime/build_image.py --target <target>` (padrão `all`).
- `web [args...]`: delega para `sys.executable -m udh.app web <args...>`.
- Propaga exatamente o `returncode` do processo filho.

### R6 — Testes focados e guarda estrutural
1. **`tests/test_repo_structure.py`:**
   - `test_root_directory_allowlist`: verifica que os itens na raiz do repositório (ignorando `.git` e `__pycache__`) são um subconjunto exato da allowlist documentada (`README.md`, `AGENTS.md`, `STATE.md`, `MEMORY.md`, `pyproject.toml`, `.gitignore`, `.gitattributes`, `bin`, `udh`, `runtime`, `scripts`, `tests`, `openspec`, `docs`, `bootstrap`, e opcionais futuros `frontend`, `contracts`).
   - `test_udh_package_contains_only_regular_py_files`: percorre `udh/` recursivamente (ignorando `__pycache__`) e garante que todos os arquivos são regulares (sem symlinks) e terminam em `.py`.
   - `test_required_app_files_and_legacy_archive_exist`: verifica presença de `pyproject.toml`, `bin/udh` (executável em POSIX), `udh/app.py`, `scripts/dev.py`, `docs/architecture/REPO-STRUCTURE.md`, `docs/legacy/README.md`, `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md`, `docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md`, `docs/legacy/relatorio.md`, `docs/legacy/SPIKE-SLICE0-PERGUNTAS.md`, `docs/legacy/SPIKE-SLICE0-RESULTADOS.md`, `docs/legacy/spike-slice0/` e ausência de `spike/` na raiz.
   - `test_preserved_historical_hashes`: valida os 4 SHA-256 exatos listados na Seção 2.
   - `test_pyproject_toml_is_valid_stdlib_only`: faz parse com `tomllib`, exige `dependencies == []` e `[project.scripts]["udh"] == "udh.app:main"`.
   - `test_active_docs_have_no_broken_local_markdown_links`: extrai links Markdown relativos de `README.md`, `AGENTS.md`, `STATE.md`, `MEMORY.md`, `openspec/project.md`, `docs/architecture/REPO-STRUCTURE.md` e `docs/legacy/README.md` (ignorando `http://`, `https://`, `#ancora` pura e links com âncora após remover `#...`), garantindo que todo alvo local existe no repositório.
2. **`tests/test_app_cli.py`:**
   - Testa `default_data_dir()` (com e sem `XDG_DATA_HOME`) e `resolve_paths()`.
   - Testa `udh.app.main` para `version`, `status` em diretório vazio (confirmando que **não cria** o arquivo SQLite), `init` (v4 padrão e v1 explícito), `status` após `init` + criação de run, `doctor` (com mock de `CoreService.doctor` testando exit `0` e exit `3` em `NOT_READY` e comportamento de `effective_db`), validação de `--port` e `--limit` inválidos (exit `2`), e inicialização/encerramento real de `GuidedWebServer` via `udh.app` sobre `--data-dir` temporário com porta `0` (verificando preservação de banco existente `v13` se já migrado).
   - Testa invocação real via `subprocess.run` de `bin/udh version`, `bin/udh status --data-dir <tmp>` e `python3 scripts/dev.py --help`.

### R7 — Sincronização documental obrigatória
Atualizar caminhos e referências em:
- `README.md` (incluir seção clara "Como usar" com `./bin/udh web`, `./bin/udh doctor`, `python3 scripts/dev.py test`, e atualizar tabela "Onde fica cada coisa").
- `AGENTS.md` (atualizar link do baseline para `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md`, referenciar `docs/architecture/REPO-STRUCTURE.md` e atualizar referências a `docs/legacy/`).
- `STATE.md` (respeitar teto `<= 60` linhas e `<= 450` palavras; atualizar links para `docs/architecture/...`).
- `MEMORY.md` (respeitar teto `<= 35` linhas e `<= 300` palavras; atualizar estado confirmado).
- `openspec/project.md` (atualizar links relativos para `../docs/architecture/...`).
- `docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md` (atualizar links internos quebrados se houver, mantendo seu status de nota derivada).
- Criar `openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json` (`<= 32 KiB`) ao concluir a verificação.

---

## 5. Arquivos Permitidos

**Novos arquivos:**
- `openspec/changes/app-structure-and-cli-entrypoint/proposal.md`
- `openspec/changes/app-structure-and-cli-entrypoint/tasks.md`
- `openspec/changes/app-structure-and-cli-entrypoint/verification-summary.json` *(ao concluir)*
- `pyproject.toml`
- `bin/udh`
- `udh/app.py`
- `scripts/dev.py`
- `docs/architecture/REPO-STRUCTURE.md`
- `docs/legacy/README.md`
- `tests/test_repo_structure.py`
- `tests/test_app_cli.py`

**Movimentações puras (`git mv`, sem editar conteúdo dos registros históricos/baseline):**
- `Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md` → `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md`
- `UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md` → `docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md`
- `relatorio.md` → `docs/legacy/relatorio.md`
- `SPIKE-SLICE0-PERGUNTAS.md` → `docs/legacy/SPIKE-SLICE0-PERGUNTAS.md`
- `SPIKE-SLICE0-RESULTADOS.md` → `docs/legacy/SPIKE-SLICE0-RESULTADOS.md`
- `spike/slice0/**` → `docs/legacy/spike-slice0/**`

**Documentos ativos atualizados (links/estado/instruções):**
- `README.md`
- `AGENTS.md`
- `STATE.md`
- `MEMORY.md`
- `openspec/project.md`

---

## 6. Critérios de Pronto (Gates Obrigatórios antes de integrar em `main`)

1. **Testes focados verdes:** `python3 scripts/dev.py structure` → `PASS` (`0` falhas, `0` erros, `0` skips).
2. **Suíte complementar completa verde:** `python3 scripts/dev.py test` → `410+` testes `PASS` (`0` falhas, `0` erros, `0` skips).
3. **Preflight multi-agente verde:** `python3 scripts/dev.py conformance` (e `./bin/udh doctor --conformance`) → `READY`.
4. **POCs fundacionais verdes:** `python3 scripts/dev.py pocs` → `4/4` `PASS`.
5. **Regressão selada congelada verde:** `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16`, `0` infra) executados sobre o commit candidato da branch.
6. **Integridade histórica e arquivos protegidos confirmados:** `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/policy.py udh/web.py runtime` vazio; SHA-256 dos 4 documentos históricos/baseline idênticos.
7. **Revisão independente R2/F-02 `PASS`** (em sessão limpa sem memória da escrita do código) sobre o commit candidato.
8. **Sincronização documental completa** respeitando limites de `STATE.md` (`<= 60` linhas / `<= 450` palavras), `MEMORY.md` (`<= 35` linhas / `<= 300` palavras) e `verification-summary.json` (`<= 32 KiB`).
