# Modularização Interna de `udh/` por Domínio (`udh-domain-modularization`)

**Estado:** Integrado em `main` (`c8ef041`, candidato de código `ebc2ade`) em 07/12/2026 via fast-forward (`17/17` estrutura, `427/427` complementares `0` skips, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados `0` infra, E2E `4/4` revalidado em `main` e R2/F-02 `PASS` `0/0/0`). [Resumo de verificação](verification-summary.json)
**Branch dedicada:** `feat/udh-domain-modularization` (a partir de `main` em `bfd6f0f`).
**Worktree dedicada:** `/tmp/udh-wt-udh-modularization`.
**Referências:** [tarefas](tasks.md) · [estrutura do repositório](../../../docs/architecture/REPO-STRUCTURE.md) · [governança](../../project.md).

---

## 1. Motivação e Objetivo

Após a Fase A ([app-structure-and-cli-entrypoint](../app-structure-and-cli-entrypoint/proposal.md)), a raiz do repositório foi organizada em uma estrutura clara de aplicação (`13` entradas). Contudo, dentro de `udh/` ainda existem **45 arquivos `.py` planos no mesmo diretório**, misturando núcleo transacional, descoberta, planejamento DAG, runtime OCI, dependências, entrega, leitura documental e servidor HTTP.

Modularizar `udh/` **agora** — antes de iniciar a expansão HTTP (Change 9) e o `frontend/` (Change 10) — evita que os novos módulos nasçam sobre uma estrutura híbrida e elimina o custo exponencial de refatorar imports depois que o projeto crescer.

O objetivo deste change é reorganizar `udh/` em **4 entrypoints na raiz de `udh/` + 9 subpacotes de domínio** (sem deixar arquivos-atalho/shims soltos na raiz de `udh/`), com **zero mudança funcional**, preservando 100% dos testes complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs e `50/50` testes de aceite selados `v1–v6`.

---

## 2. Invariantes e Arquivos Protegidos

### Proibido alterar
1. **`bootstrap/slice1/**`** (harness congelado e selos `v1–v6`): zero alterações.
2. **Os 4 documentos históricos/normativos com SHA-256 fixado** em `tests/test_repo_structure.py`:
   - `docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md`
   - `docs/legacy/relatorio.md`
   - `docs/legacy/SPIKE-SLICE0-PERGUNTAS.md`
   - `docs/legacy/SPIKE-SLICE0-RESULTADOS.md`
3. **Manifestos e scripts das 3 imagens OCI não afetadas:** `runtime/image-manifest.json`, `runtime/opencode-image-manifest.json`, `runtime/artifact-image-manifest.json`, `runtime/Containerfile`, `runtime/Containerfile.opencode`, `runtime/Containerfile.artifact`, `runtime/Containerfile.provision`, `runtime/bridge.mjs`, `runtime/at_runner.py`, `runtime/preview_bridge.py`.
4. **Propostas encerradas em `openspec/changes/*`**: não reescrever histórico fechado.
5. **Regras do pacote `udh/`:**
   - `udh/` continua na raiz do repositório (nunca `src/udh/`).
   - 100% dos arquivos sob `udh/` (em todos os subpacotes) devem ser arquivos regulares `.py` (zero symlinks, zero arquivos não-`.py`, zero dependências externas).
   - **Zero shims/re-exports legados na raiz de `udh/`**: apenas os 4 entrypoints canônicos permanecem no topo de `udh/`.
   - **Zero imports eager nos `__init__.py` dos subpacotes**: todos os `__init__.py` dos 9 subpacotes contêm **apenas docstring** (evita ciclos de importação e mantém `PROVISION_LIBRARY` mínimo na imagem OCI `provision`).
6. **Escopo estrito:** não alterar lógica de negócio, esquemas SQLite, políticas ou comportamento HTTP — apenas movimentação (`git mv`), atualização de imports/caminhos (`__file__`, `patch(...)`, `run_module`, `PROVISION_LIBRARY`), rebuild offline da imagem OCI `provision`, guarda estrutural e sincronização documental.

### Alterações explicitamente autorizadas em arquivos sensíveis
- **`udh/__main__.py` e `udh/operator.py`:** autorizada **exclusivamente** a atualização das linhas de import no topo (`from .core.domain ...`, `from .core.service ...`, `from .core.store ...`, `from .core.transitions ...`), preservando 100% dos parsers, fluxos, mensagens e códigos de retorno exigidos pelos `50/50` ATs selados `v1–v6`.
- **`runtime/build_image.py`, `runtime/provision_worker.py` e `runtime/provision-image-manifest.json`:** autorizados exclusivamente para refletir o novo caminho de `PROVISION_LIBRARY` sob `udh/core/` e `udh/dependencies/` e reconstruir offline a imagem OCI `provision` (`python3 runtime/build_image.py --target provision`).

---

## 3. Mapa Exaustivo da Nova Estrutura de `udh/` (48 arquivos mapeados)

### Topo de `udh/` (EXATAMENTE 4 arquivos + 9 subpacotes)
```text
udh/
├── __init__.py
├── __main__.py          # CLI técnica (selos v1–v6)
├── operator.py          # Entrada administrativa (selos v1–v6)
├── app.py               # CLI unificada da aplicação (`./bin/udh`)
├── core/
├── discovery/
├── planning/
├── execution/
├── adapters/
├── dependencies/
├── delivery/
├── knowledge/
└── web/
```

### Tabela completa de movimentação (`git mv`)

| Domínio / Subpacote | Arquivo atual | Destino canônico |
|---|---|---|
| **Raiz `udh/` (4)** | `udh/__init__.py` | `udh/__init__.py` *(mantido)* |
| | `udh/__main__.py` | `udh/__main__.py` *(mantido; atualizar 3 imports)* |
| | `udh/operator.py` | `udh/operator.py` *(mantido; atualizar 4 imports)* |
| | `udh/app.py` | `udh/app.py` *(mantido; atualizar imports)* |
| **`udh/core/` (9)** | `udh/domain.py` | `udh/core/domain.py` |
| | `udh/store.py` | `udh/core/store.py` |
| | `udh/migrations.py` | `udh/core/migrations.py` |
| | `udh/transitions.py` | `udh/core/transitions.py` |
| | `udh/lifecycle.py` | `udh/core/lifecycle.py` |
| | `udh/policy.py` | `udh/core/policy.py` |
| | `udh/service.py` | `udh/core/service.py` |
| | `udh/explanations.py` | `udh/core/explanations.py` |
| | `udh/trust_store.py` | `udh/core/trust_store.py` |
| **`udh/discovery/` (4)** | `udh/discovery.py` | `udh/discovery/discovery.py` |
| | `udh/discovery_flow.py` | `udh/discovery/discovery_flow.py` |
| | `udh/discovery_session.py` | `udh/discovery/discovery_session.py` |
| | `udh/spec_handoff.py` | `udh/discovery/spec_handoff.py` |
| **`udh/planning/` (6)** | `udh/ticket_plan.py` | `udh/planning/ticket_plan.py` |
| | `udh/ticket_store.py` | `udh/planning/ticket_store.py` |
| | `udh/ticket_contract.py` | `udh/planning/ticket_contract.py` |
| | `udh/ticket_handoff.py` | `udh/planning/ticket_handoff.py` |
| | `udh/ticket_acceptance.py` | `udh/planning/ticket_acceptance.py` |
| | `udh/plan_orchestrator.py` | `udh/planning/plan_orchestrator.py` |
| **`udh/execution/` (7)** | `udh/runtime.py` | `udh/execution/runtime.py` |
| | `udh/gateway.py` | `udh/execution/gateway.py` |
| | `udh/executor.py` | `udh/execution/executor.py` |
| | `udh/execution_loop.py` | `udh/execution/execution_loop.py` |
| | `udh/handoff.py` | `udh/execution/handoff.py` |
| | `udh/doctor.py` | `udh/execution/doctor.py` |
| | `udh/poc.py` | `udh/execution/poc.py` |
| **`udh/adapters/` (3)** | `udh/adapters/__init__.py` | `udh/adapters/__init__.py` *(mantido)* |
| | `udh/adapters/pi.py` | `udh/adapters/pi.py` *(mantido; atualizar imports)* |
| | `udh/adapters/opencode.py` | `udh/adapters/opencode.py` *(mantido; atualizar imports)* |
| **`udh/dependencies/` (5)** | `udh/dependency_policy.py` | `udh/dependencies/dependency_policy.py` |
| | `udh/dependency_workflow.py` | `udh/dependencies/dependency_workflow.py` |
| | `udh/package_mediator.py` | `udh/dependencies/package_mediator.py` |
| | `udh/package_store.py` | `udh/dependencies/package_store.py` |
| | `udh/provision.py` | `udh/dependencies/provision.py` |
| **`udh/delivery/` (4)** | `udh/preview.py` | `udh/delivery/preview.py` |
| | `udh/smoke.py` | `udh/delivery/smoke.py` |
| | `udh/protected_app.py` | `udh/delivery/protected_app.py` |
| | `udh/export_delivery.py` | `udh/delivery/export_delivery.py` |
| **`udh/knowledge/` (4)** | `udh/project_docs.py` | `udh/knowledge/project_docs.py` |
| | `udh/pdf_extract.py` | `udh/knowledge/pdf_extract.py` |
| | `udh/skill_catalog.py` | `udh/knowledge/skill_catalog.py` |
| | `udh/reference_context.py` | `udh/knowledge/reference_context.py` |
| **`udh/web/` (2 + `__main__.py`)** | `udh/web.py` | `udh/web/server.py` |
| | `udh/web_ui.py` | `udh/web/ui.py` |
| | *(novo)* | `udh/web/__main__.py` (`from .server import main; raise SystemExit(main())` para preservar `python3 -m udh.web`) |

*(Cada um dos 8 novos subpacotes — `core`, `discovery`, `planning`, `execution`, `dependencies`, `delivery`, `knowledge`, `web` — recebe um `__init__.py` contendo apenas docstring, sem imports eager.)*

---

## 4. Requisitos Técnicos Detalhados

### R1 — Movimentação e reescrita limpa de imports em `udh/`
1. Mover os 41 módulos listados na Seção 3 via `git mv`, preservando histórico Git.
2. Criar os 8 `__init__.py` (somente docstring) e `udh/web/__main__.py` (garantindo que `python3 -m udh.web` funcione exatamente como antes).
3. Atualizar **todos** os imports internos entre módulos de `udh/` (imports relativos e absolutos `udh.*`), usando caminhos canônicos (`from udh.<dominio>.<modulo> import ...` ou relativos claros dentro do mesmo subpacote `from .<modulo> import ...`).
4. **Conferir imports tardios dentro de funções/métodos** (ex.: `udh/core/service.py` importa `doctor`, `runtime`, `trust_store`, etc. dentro de métodos — varrer todo o código por `from .` e `udh.` via grep/AST!).

### R2 — Correção dos 3 pontos dependentes de `__file__`
Atualizar todos os caminhos baseados em `__file__` que desceram 1 nível de diretório:
1. `udh/knowledge/skill_catalog.py`: `Path(__file__).absolute().parent.parent` → `Path(__file__).absolute().parents[2]` (raiz do repo).
2. `udh/discovery/discovery_flow.py`: `Path(__file__).resolve().parent.parent` → `Path(__file__).resolve().parents[2]` (raiz do repo).
3. `udh/execution/runtime.py`:
   - Os 4 `DEFAULT_*_MANIFEST_PATH`: `Path(__file__).resolve().parent.parent` → `Path(__file__).resolve().parents[2]`.
   - `verify_provision_image`: usar `UDH_ROOT = Path(__file__).resolve().parents[1]` (pasta `udh/`) ao calcular `_sha256_file(UDH_ROOT / name)` para cada item de `PROVISION_LIBRARY`.

### R3 — Acoplamento e rebuild offline da imagem OCI `provision`
1. Em `udh/execution/runtime.py`, atualizar `PROVISION_LIBRARY` para incluir os 5 arquivos necessários dentro de `/opt/udh/provision_lib/udh/`:
   ```python
   PROVISION_LIBRARY = (
       'core/__init__.py',
       'core/domain.py',
       'core/explanations.py',
       'dependencies/__init__.py',
       'dependencies/dependency_policy.py',
   )
   ```
2. Em `runtime/build_image.py` (`build_provision_image()`):
   - Atualizar o import `from udh.runtime import ...` → `from udh.execution.runtime import ...`.
   - Confirmar que `_stage_file(ROOT / 'udh' / source, stage / 'opt/udh/provision_lib/udh' / source, mode=0o444)` cria automaticamente as subpastas `core/` e `dependencies/`.
3. Em `runtime/provision_worker.py`:
   - Atualizar `from udh.dependency_policy import ...` → `from udh.dependencies.dependency_policy import ...`.
   - Atualizar `from udh.domain import ...` → `from udh.core.domain import ...`.
4. Executar `PYTHONDONTWRITEBYTECODE=1 python3 runtime/build_image.py --target provision` (100% offline) para gerar a nova imagem `localhost/udh-runtime-provision@sha256:...`, verificar o probe interno `PROVISION_STDLIB_OK` + `verify_provision_image()` e gravar `runtime/provision-image-manifest.json` atualizado.
5. **Não** reconstruir nem alterar `runtime/image-manifest.json`, `runtime/opencode-image-manifest.json` ou `runtime/artifact-image-manifest.json`.

### R4 — Atualização de `scripts/dev.py` e `tests/` (incluindo `patch()` e `run_module`)
1. Em `scripts/dev.py`: atualizar o subcomando `pocs` de `udh.poc` para `udh.execution.poc`.
2. Em todos os arquivos sob `tests/`:
   - Atualizar todos os `from udh.<antigo>` e `import udh.<antigo>` para `udh.<dominio>.<modulo>`.
   - Atualizar **todas** as strings de alvo em `unittest.mock.patch('udh.<antigo>...')`, `runpy.run_module('udh.<antigo>')` e chamadas subprocess `['-m', 'udh.<antigo>']` (exceto `python3 -m udh`, `python3 -m udh.operator`, `python3 -m udh.app` e `python3 -m udh.web`, que continuam válidos).
   - Conferir via `grep` após a migração que **zero** referências órfãs a módulos antigos `udh.<modulo_movido>` restam em `udh/`, `tests/`, `scripts/` ou `runtime/`.

### R5 — Reforço da guarda estrutural em `tests/test_repo_structure.py`
Adicionar teste explícito `test_udh_top_level_allowlist` garantindo que o primeiro nível de `udh/` (ignorando `__pycache__`) contenha **exatamente**:
- Arquivos permitidos: `{'__init__.py', '__main__.py', 'app.py', 'operator.py'}`
- Subpacotes permitidos: `{'core', 'discovery', 'planning', 'execution', 'adapters', 'dependencies', 'delivery', 'knowledge', 'web'}`
- Cada subpacote contém `__init__.py` (arquivo regular).
- `udh/web/__main__.py` existe.

### R6 — Sincronização documental e mapa de compatibilidade
1. Atualizar `docs/architecture/REPO-STRUCTURE.md` documentando os 9 subpacotes de `udh/`, a regra de allowlist no topo de `udh/`, a proibição de novos arquivos soltos em `udh/` e a tabela de mapeamento antigo → novo.
2. Atualizar caminhos/referências em `README.md`, `AGENTS.md`, `STATE.md` (`<= 60` linhas / `<= 450` palavras), `MEMORY.md` (`<= 35` linhas / `<= 300` palavras) e `openspec/project.md`.
3. Atualizar referências de caminhos `udh/*.py` nos documentos de `docs/frontend/` (`BACKEND-CAPABILITY-MAP.md`, `FRONTEND-API-CONTRACT.md`, `FRONTEND-ARCHITECTURE.md`, `FRONTEND-INTEGRATION-MATRIX.md`, `RELATORIO.MD`) para refletir os caminhos canônicos de `udh/<dominio>/` e corrigir o link antigo do baseline em `docs/frontend/BACKEND-CAPABILITY-MAP.md` (registrando em nota que o snapshot foi realinhado aos caminhos da modularização).
4. Gravar `openspec/changes/udh-domain-modularization/verification-summary.json` (`<= 32 KiB`) ao concluir.

---

## 5. Critérios de Pronto (Gates Obrigatórios antes de integrar em `main`)

1. **Zero referências órfãs a caminhos antigos de `udh/`** em `udh/`, `tests/`, `scripts/` e `runtime/`.
2. **Integridade dos arquivos protegidos:**
   - `git diff main -- bootstrap/slice1 runtime/image-manifest.json runtime/opencode-image-manifest.json runtime/artifact-image-manifest.json runtime/Containerfile runtime/Containerfile.opencode runtime/Containerfile.artifact runtime/Containerfile.provision runtime/bridge.mjs runtime/at_runner.py runtime/preview_bridge.py` vazio.
   - Os 4 SHA-256 históricos/baseline idênticos (validados por `test_repo_structure.py`).
   - Em `udh/__main__.py` e `udh/operator.py`, apenas linhas de import alteradas.
3. **Guarda estrutural e CLI verdes:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → `PASS` (`0` skips), incluindo `test_udh_top_level_allowlist`.
4. **Suíte complementar integral verde:** `PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=1 UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test` → `426+` testes `PASS` (`0` falhas, `0` erros, `0` skips), incluindo `test_provision.py` e `test_offline_dependencies.py` contra a imagem OCI `provision` reconstruída.
5. **Preflight multi-agente verde:** `PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance` e `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py conformance` → `READY`.
6. **POCs fundacionais verdes:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs` → `4/4` `PASS`.
7. **Regressão selada congelada verde:** `50/50` ATs selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16`, `0` infra) sobre o commit candidato.
8. **Revisão independente R2/F-02 `PASS`** em subagente/contexto limpo (`0 BLOCKER`, `0 MAJOR`).
9. **Parar antes de integrar em `main`** e aguardar aprovação humana explícita.
