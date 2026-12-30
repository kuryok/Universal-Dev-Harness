# Contrato Estrutural do Repositório (`REPO-STRUCTURE`)

Este documento define a organização oficial de diretórios e arquivos do **Universal Dev Harness (UDH)**, as fronteiras entre Core, runtime, documentação, testes e legado congelado, e as regras verificadas automaticamente por [tests/test_repo_structure.py](../../tests/test_repo_structure.py).

## 1. Allowlist da raiz do repositório

Somente os itens listados abaixo (além de metadados locais `.git/` e caches ignorados `__pycache__/`) são permitidos na raiz do repositório:

| Entrada na raiz | Tipo | Papel |
|---|---|---|
| [README.md](../../README.md) | Arquivo | Porta de entrada enxuta do projeto com comandos reais de uso e verificação |
| [AGENTS.md](../../AGENTS.md) | Arquivo | Instruções operacionais, regras invioláveis e fase atual para agentes |
| [STATE.md](../../STATE.md) | Arquivo | Panorama operacional corrente (`<= 60` linhas e `<= 450` palavras) |
| [MEMORY.md](../../MEMORY.md) | Arquivo | Contexto curto de retomada (`<= 35` linhas e `<= 300` palavras) |
| [pyproject.toml](../../pyproject.toml) | Arquivo | Metadados PEP 621 stdlib-only (`dependencies = []`, script `udh`) |
| `.gitignore` | Arquivo | Exclusões locais de bytecode (`__pycache__/`, `*.pyc`, `*.pyo`) |
| `.gitattributes` | Arquivo | Normalização `eol=lf` para assets sensíveis a digest |
| [bin/](../../bin/) | Pasta | Launchers executáveis do aplicativo (`bin/udh`, 100% Python 3 stdlib) |
| [udh/](../../udh/) | Pasta | Core Python determinístico (100% `.py` regulares, stdlib-only, modularizado em 9 subpacotes) |
| [runtime/](../../runtime/) | Pasta | Containerfiles, manifestos OCI fixados por digest e workers isolados |
| [scripts/](../../scripts/) | Pasta | Scripts de desenvolvimento e verificação (`scripts/dev.py`, stdlib-only) |
| [tests/](../../tests/) | Pasta | Suíte complementar de testes (`unittest`) e guarda estrutural |
| [openspec/](../../openspec/) | Pasta | Governança ([project.md](../../openspec/project.md)), especificações e changes aprovados |
| [docs/](../) | Pasta | Documentação organizada (`architecture/`, `frontend/`, `legacy/`) |
| `bootstrap/` | Pasta | Recorte congelado de aceite ([bootstrap/slice1/](../../bootstrap/slice1/), selos `v1–v6`) |
| [frontend/](../../frontend/) | Pasta | Aplicação React/TypeScript da T1 aprovada no Change 11; assets fora de `udh/`, sem implicar aceite UX-04 |
| [contracts/](../../contracts/) | Pasta | Contratos versionados explícitos fora de `udh/` ([udh-api.openapi.json](../../contracts/udh-api.openapi.json), OpenAPI 3.1) |

Qualquer arquivo solto fora dessa lista (como relatórios temporários, notas avulsas ou logs na raiz) viola o contrato estrutural.

## 2. Papel das pastas principais e subpastas de `docs/`

- **`bin/`**: contém o launcher executável `./bin/udh` (sem necessidade de `pip install`, `setuptools` ou `venv`), delegando para `udh.app:main`.
- **`udh/`**: pacote único do Core na raiz do repositório, organizado em 4 entrypoints no topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e 9 subpacotes de domínio (`core`, `discovery`, `planning`, `execution`, `adapters`, `dependencies`, `delivery`, `knowledge`, `web`).
- **`runtime/`**: infraestrutura OCI rootless offline (imagens `pi`, `opencode`, `artifact-only` e `provision`), `build_image.py` e manifestos `*.json` fixados por digest.
- **`scripts/`**: utilitários de engenharia sem dependências externas; `scripts/dev.py` centraliza execução de `structure`, `test`, `conformance`, `pocs`, `images` e `web`.
- **`tests/`**: suíte complementar `unittest` executada com `PYTHONDONTWRITEBYTECODE=1`.
- **`openspec/`**: fonte normativa dos incrementos aprovados sob `openspec/changes/` e contexto em [openspec/project.md](../../openspec/project.md). Propostas encerradas preservam seus caminhos históricos sem reescrita retroativa.
- **`docs/architecture/`**: abriga o [baseline normativo imutável](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md), a [nota editorial v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) e este contrato estrutural. Novos documentos arquiteturais devem ser criados aqui.
- **`frontend/`**: aplicação e ferramentas de build da T1, com versões aprovadas no OpenSpec, instruções em `frontend/AGENTS.md` e distribuição estática via `--frontend-dist`; sem autoridade sobre estados do Core.
- **`docs/frontend/`**: abriga análises, contratos e matrizes de frontend (incluindo [FRONTEND-ARCHITECTURE.md](../frontend/FRONTEND-ARCHITECTURE.md)).
- **`docs/legacy/`**: abriga artefatos históricos e descartáveis da Slice 0 ([índice e redirecionamentos](../legacy/README.md)). Novos artefatos obsoletos devem ser arquivados aqui.
- **`bootstrap/slice1/`**: harness e selos congelados `v1–v6` para regressão dos 50 testes de aceite selados.

## 3. Estrutura interna de `udh/` e tabela de mapeamento

O primeiro nível de `udh/` (ignorado `__pycache__/`) é fechado por `test_udh_top_level_allowlist` e contém **exatamente**:
- **4 arquivos de topo:** `__init__.py`, `__main__.py`, `app.py`, `operator.py` (proibidos novos arquivos soltos ou shims de compatibilidade na raiz de `udh/`).
- **9 subpacotes:** `core/`, `discovery/`, `planning/`, `execution/`, `adapters/`, `dependencies/`, `delivery/`, `knowledge/`, `web/`. Os `__init__.py` dos subpacotes de domínio (exceto `adapters/__init__.py`) contêm apenas docstring, sem imports eager.
- **Entrypoint web preservado:** `python3 -m udh.web` permanece funcional via `udh/web/__main__.py`.

| Domínio / Subpacote | Módulos canônicos | Caminho histórico anterior |
|---|---|---|
| **Topo `udh/`** | `__init__.py`, `__main__.py`, `app.py`, `operator.py` | *(mantidos no topo)* |
| **`udh/core/`** | `domain.py`, `store.py`, `migrations.py`, `transitions.py`, `lifecycle.py`, `policy.py`, `service.py`, `explanations.py`, `trust_store.py`, `project_registry.py` | `udh/<modulo>.py` |
| **`udh/discovery/`** | `discovery.py`, `discovery_flow.py`, `discovery_session.py`, `spec_handoff.py` | `udh/<modulo>.py` |
| **`udh/planning/`** | `ticket_plan.py`, `ticket_store.py`, `ticket_contract.py`, `ticket_handoff.py`, `ticket_acceptance.py`, `plan_orchestrator.py` | `udh/<modulo>.py` |
| **`udh/execution/`** | `runtime.py`, `gateway.py`, `executor.py`, `execution_loop.py`, `handoff.py`, `providers.py`, `doctor.py`, `poc.py` | `udh/<modulo>.py` |
| **`udh/adapters/`** | `__init__.py`, `pi.py`, `opencode.py` | `udh/adapters/<modulo>.py` *(mantidos)* |
| **`udh/dependencies/`** | `dependency_policy.py`, `dependency_workflow.py`, `package_mediator.py`, `package_store.py`, `provision.py` | `udh/<modulo>.py` |
| **`udh/delivery/`** | `preview.py`, `smoke.py`, `protected_app.py`, `export_delivery.py` | `udh/<modulo>.py` |
| **`udh/knowledge/`** | `project_docs.py`, `pdf_extract.py`, `skill_catalog.py`, `reference_context.py` | `udh/<modulo>.py` |
| **`udh/web/`** | `server.py`, `jobs.py`, `ui.py`, `__main__.py`, `routes_core.py`, `routes_discovery.py`, `routes_knowledge.py`, `routes_planning.py`, `routes_delivery.py`, `routes_dependencies.py`, `routes_projects.py`, `protected_access.py` | `udh/web.py`, `udh/web_ui.py` |

## 4. Regras arquiteturais permanentes

1. **`udh/` na raiz, `.py`-only e stdlib-only:** não mover `udh/` para `src/` (o harness congelado em `bootstrap/slice1/integrate_block.py` e `bootstrap/slice1/integrate_policy.py` inspeciona `udh/**/*.py` via `git ls-tree`). Todos os arquivos sob `udh/` (exceto `__pycache__/`) devem ser arquivos regulares `.py`, com zero symlinks, zero assets web/JSON/Markdown soltos e zero dependências externas.
2. **`bootstrap/slice1/` congelado:** não adicionar novos gates, selos (`v7+`) nem editar testes ou controladores sob `bootstrap/slice1/`.
3. **Destinação disciplinada de documentos:** documentos de arquitetura vão para `docs/architecture/`; análises e contratos de frontend para `docs/frontend/`; registros ou protótipos obsoletos para `docs/legacy/`.
4. **Limite de evidências no Git (`<= 32 KiB`):** resumos `verification-summary.json` e demais evidências commitadas em JSON devem permanecer `<= 32 KiB` (`32768` bytes); nunca commitar relatórios crus pesados.
5. **Zero dependência de `make`, `pip` ou pacotes externos:** o Core, `./bin/udh`, `python3 -m udh.app` e `scripts/dev.py` operam exclusivamente com Python 3 stdlib (`>= 3.11`).
6. **Preservação de arquivos protegidos:** `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/web/server.py` e `runtime/*.json` permanecem preservados fora de changes próprios aprovados.
