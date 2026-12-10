# Delta T2 — Descoberta Guiada DISC-01 (`FE-13`), Validação de Snapshot OpenSpec (`FE-14`) e OpenAPI `0.10.0-t2` (`C10-02`)

- **Estado:** R2/F-02 documental `PASS` em 10/12/2026 (`0 BLOCKER`, `0 MAJOR`). Aprovação humana explícita em 10/12/2026. Implementação verificada no candidato `21d3a92` e R2/F-02 de código `PASS` (`0 BLOCKER`, `0 MAJOR`, `2 MINOR` não bloqueantes).
- **Branch dedicada:** `feat/change10-http-api-full-backend-exposure`
- **Base:** [proposta do Change 10](proposal.md), [lista de tarefas](tasks.md), [T1 verificado (`f6cb1b7` / `8c43d4b`)](proposal.md#5-contrato-fechado-e-critérios-verificáveis-de-t1-c10-01), [baseline normativo rastreado](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (`ADR-001`, `ADR-004`, `ADR-012`, `ADR-014`, `ADR-025`, `B1.5`, `B1.7`, `DISC-01`, `F-02`, `DEF-04`), [governança do projeto](../../project.md), [contrato estrutural](../../../docs/architecture/REPO-STRUCTURE.md) e [Delta T2 do Change 9](../core-api-hardening-jobs-and-providers/t2-async-jobs-and-events.md).
- **Referências de código/contrato atuais:** [`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py), [`udh/discovery/discovery_session.py`](../../../udh/discovery/discovery_session.py), [`udh/discovery/discovery.py`](../../../udh/discovery/discovery.py), [`udh/discovery/spec_handoff.py`](../../../udh/discovery/spec_handoff.py), [`udh/core/migrations.py`](../../../udh/core/migrations.py), [`udh/core/domain.py`](../../../udh/core/domain.py), [`udh/web/jobs.py`](../../../udh/web/jobs.py), [`udh/web/server.py`](../../../udh/web/server.py), [`udh/web/routes_core.py`](../../../udh/web/routes_core.py), [`udh/app.py`](../../../udh/app.py), [`udh/execution/providers.py`](../../../udh/execution/providers.py) e [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json).

---

## 1. Recorte, decisões fechadas e arquivos permitidos

### 1.1 Recorte de T2 (`C10-02`)

Este incremento expõe sobre HTTP autenticado (`B1.7`) as capacidades de descoberta guiada (`FE-13`, `DISC-01` sobre SQLite `v9+` `discovery_sessions`) e de validação diagnóstica de snapshot OpenSpec (`FE-14`), evoluindo [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) de `0.10.0-t1` (`33` rotas / `36` operações) para **`0.10.0-t2` (`42` rotas / `46` operações)**, além de:

1. **Zero alteração de schema SQLite (`v1–v13`):** `DiscoveryFlow.list_sessions` lê exclusivamente a tabela existente `discovery_sessions` (`v9+`, colunas `session_id`, `change_id`, `revision`, `payload_json`), sem criar colunas, índices ou migração `v14+`.
2. **Operações longas sobre `JobManager` (`202 Accepted` + `GET /api/events?since_seq=N`):** `discover` (`DISCOVERY_ROUND`), `draft` (`DISCOVERY_DRAFT`) e `handoff` (`DISCOVERY_HANDOFF`) executam no pool limitado de workers sem bloquear threads HTTP nem alterar o protocolo de `GET /api/events`. Os três jobs de descoberta aceitam submissão tanto pelas rotas de recurso `/api/discovery/sessions/{session_id}/discover|draft|handoff` quanto por `POST /api/jobs` com idempotência entre rotas por `(kind, request_id)` e fingerprint canônico. A validação diagnóstica usa o mesmo pool no job `SPEC_VALIDATE`, submetido somente por `POST /api/specs/validate` e consultado pelos endpoints existentes de jobs e eventos.
3. **Zero caminhos de filesystem aceitos de clientes HTTP:** nenhum payload JSON ou query string de descoberta/validação aceita `cli_path`, `node_dir` ou `skill_path`; todas as configurações confiáveis vêm exclusivamente de parâmetros do `GuidedWebServer` ou das flags CLI de `udh web` / `udh.web.server:main`.
4. **Guardas de portabilidade não-POSIX:** proteção explícita de `import resource` em [`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py) e de flags `os.O_DIRECTORY` / `os.O_NOFOLLOW` / `os.killpg` em [`udh/discovery/spec_handoff.py`](../../../udh/discovery/spec_handoff.py).
5. **Fechamento do `MINOR` de T1 no OpenAPI:** itens de `unknown_pendencies` aceitam texto com algum caractere não branco ou objeto JSON não vazio, conforme [`require_checkpoint_lists`](../../../udh/core/domain.py#L77-L101).

### 1.2 Lista fechada de arquivos permitidos em T2 (`C10-02`)

- **Novos (`2`):**
  - `udh/web/routes_discovery.py` *(módulo coeso sob `udh/web/` com `DISCOVERY_ROUTE_SPECS`, `route_discovery_api`, submissão de jobs de descoberta e helper compartilhado `build_cli_discovery_config`)*
  - `tests/test_web_discovery_and_specs_api.py` *(suíte focada 100% offline cobrindo as 9 novas rotas / 10 novas operações, ciclo completo de sessão `DISCOVERY -> DRAFT -> SPEC_READY`, idempotência cross-endpoint com `POST /api/jobs`, falhas fechadas `409`/`404`/`400`, mapeamento de exceções `ValueError` e segurança `B1.7` / `DEF-04`)*
- **Modificados (`11`):**
  - [`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py) *(exceções `DiscoverySessionNotFoundError` e `DiscoverySchemaRequiredError` subclasses de `DiscoveryFlowError`, constante `VALID_DISCOVERY_STATUSES`, leitura `list_sessions` somente leitura com resumo compacto e guarda portátil de `resource`. Preserva `ProviderVaultError` antes da captura genérica, conforme §3.3)*
  - [`udh/discovery/spec_handoff.py`](../../../udh/discovery/spec_handoff.py) *(guarda portátil `_POSIX_SNAPSHOT_SUPPORTED` e `_DIR_FLAGS` fail-closed para plataformas sem `O_DIRECTORY`/`O_NOFOLLOW`/`os.supports_dir_fd`/`os.killpg`, e função diagnóstica que reutiliza a rotina de validação da CLI)*
  - [`udh/web/jobs.py`](../../../udh/web/jobs.py) *(extensão de `VALID_JOB_KINDS` com `DISCOVERY_ROUND`, `DISCOVERY_DRAFT`, `DISCOVERY_HANDOFF` e `SPEC_VALIDATE`, generalização retrocompatível da rejeição de `run_id` para jobs não vinculados e classificação determinística das novas exceções T2 em `_classify_exception`)*
  - [`udh/web/server.py`](../../../udh/web/server.py) *(configuração confiável server-side `openspec_cli_path`, `openspec_node_dir`, `discovery_config`, flags CLI correspondentes em `udh.web.server:main`, extensão de `JOB_PAYLOAD_KEYS` / `_handle_create_job`, inclusão de `DISCOVERY_ROUTE_SPECS` em `API_ROUTE_SPECS`, delegação em `_route_api` e captura ordenada das exceções T2 em `_handle_ui`)*
  - [`udh/app.py`](../../../udh/app.py) *(flags CLI `--openspec-cli`, `--node-dir`, `--discovery-backend`, `--discovery-model`, `--discovery-port`, `--discovery-skill`, `--discovery-timeout` em `udh web`, compartilhando a mesma instância de `ProviderCredentialStore` com `GuidedWebServer` via `build_cli_discovery_config`)*
  - [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) *(versão `"0.10.0-t2"`, `42` rotas / `46` operações, extensão de `JobKind`, schemas fechados de T2 e correção de `CheckpointRequest`/`CheckpointRecord.unknown_pendencies.items`)*
  - [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py) *(atualização para `"0.10.0-t2"` e `42` rotas / `46` operações, além da validação ao vivo 100% offline das novas rotas e schemas de T2)*
  - [`tests/test_web_jobs.py`](../../../tests/test_web_jobs.py) *(apenas adições de cobertura para os quatro novos `JobKind` e classificação das exceções de descoberta/snapshot/cofre no `JobManager`; proibido remover ou enfraquecer asserções existentes)*
  - [`tests/test_discovery_flow.py`](../../../tests/test_discovery_flow.py) *(apenas adições para `list_sessions`, `DiscoverySessionNotFoundError`, `DiscoverySchemaRequiredError` e guarda de `resource`; proibido remover ou enfraquecer asserções existentes)*
  - [`tests/test_spec_handoff.py`](../../../tests/test_spec_handoff.py) *(apenas adições para guarda portátil `_POSIX_SNAPSHOT_SUPPORTED`; proibido remover ou enfraquecer asserções existentes)*
  - [`tests/test_app_cli.py`](../../../tests/test_app_cli.py) *(apenas adições para as flags CLI `--openspec-cli`, `--node-dir` e `--discovery-*` em `udh web`; proibido remover ou enfraquecer asserções existentes)*

### 1.3 Arquivos e fronteiras protegidas (PROIBIDO ALTERAR em T2)

- `bootstrap/slice1/**`, selos `v1–v6` e os 4 documentos com SHA-256 travado em [`tests/test_repo_structure.py`](../../../tests/test_repo_structure.py);
- `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/core/migrations.py`, `udh/core/store.py`, `udh/core/service.py`, `udh/web/routes_core.py`, `udh/web/routes_knowledge.py`, `udh/web/ui.py`, `udh/execution/providers.py`, `udh/discovery/discovery_session.py`, `udh/discovery/discovery.py`;
- `runtime/*.json`, `pyproject.toml` (`dependencies = []`, 100% Python 3 stdlib);
- Estrutura de `udh/`: manter exatamente os 4 arquivos de topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e os 9 subpacotes existentes (zero novos subpacotes, zero symlinks/assets/shims);
- `frontend/`: **não criar** neste change.

---

## 2. Configuração confiável no servidor, CLI, portabilidade e sigilo (`DEF-04`)

### 2.1 Parâmetros de `GuidedWebServer.__init__` e validação fail-closed

Novos parâmetros opcionais em [`GuidedWebServer.__init__`](../../../udh/web/server.py#L1526-L1653):

- `openspec_cli_path: str | Path | None = None`
- `openspec_node_dir: str | Path | None = None`
- `discovery_config: DiscoveryConfig | None = None`

Regras fechadas de validação na inicialização (levantando `CoreError` em caso de violação):

1. **`openspec_cli_path` e `openspec_node_dir`:**
   - Se `openspec_node_dir is not None` e `openspec_cli_path is None` → rejeitar com `CoreError` (`openspec_node_dir exige openspec_cli_path configurado.`).
   - Quando `openspec_cli_path is not None`: validar tipo (`str | Path`), não vazio, ausência de `\x00`, caminho absoluto (`Path(raw).is_absolute()`) e ausência de segmentos `.` ou `..` em `raw_segments` e `parts`.
   - **Preservação do layout NVM/npm:** aceitar um único symlink no componente final do executável `openspec` (por exemplo, o atalho `bin/openspec` do npm). Quando `openspec_node_dir is None`, derivar `effective_node_dir` do pai lexical da CLI antes de resolver o atalho. Rejeitar symlinks em componentes ancestrais, no diretório de Node e no caminho do alvo do atalho. Um alvo inexistente em caminho regular é permitido para o resultado `CLI_MISSING`.
   - Quando `openspec_node_dir` for explicitamente informado: validar tipo (`str | Path`), não vazio, ausência de `\x00`, ausência de `.`/`..`, caminho absoluto e **ausência de `:`** (`':' in str(raw_node)`, alinhado a [`validate_spec_snapshot`](../../../udh/discovery/spec_handoff.py#L214)); verificar a mesma ausência de `:` no `effective_node_dir` derivado.
   - **Disjunção obrigatória:** comparar o caminho absoluto lexical da CLI com as três raízes protegidas canônicas antes de dereferenciar o último componente, rejeitando igualdade ou relação de ancestralidade em ambas as direções. Usar `_assert_disjoint_from_core_paths` para o alvo efetivo e `effective_node_dir` contra `trust_store.root`, `provider_store.root` e `core_service.store.path`. Se `effective_node_dir` existir, exigir diretório. Armazenar e executar somente com o alvo e o diretório canônicos verificados. Fornecer à rotina compartilhada uma guarda opcional de configuração confiável que revalida a disjunção e a ausência de symlinks antes de cada subprocesso OpenSpec. `SPEC_VALIDATE` passa a guarda do servidor ao diagnóstico. O servidor inclui a guarda na cópia de `DiscoveryConfig`, e `DiscoveryFlow.handoff` a repassa na chamada de validação após verificar a aprovação persistida. Uma guarda que falha produz `CLI_INCOMPATIBLE` sem caminhos na saída. Um replay que devolve resultado existente dispensa essa checagem porque não invoca o binário. Manter retrocompatibilidade para os chamadores atuais sem guarda. Testar nos dois jobs a substituição de um caminho canônico após a inicialização e, com stub, entre chamadas da CLI. Testar também o atalho situado em raiz protegida, a troca do destino do atalho após a inicialização e a rejeição de symlinks nos ancestrais, no diretório de Node e no alvo.
   - **Desacoplamento explícito:** `POST /api/specs/validate` consulta exclusivamente `(self.app.openspec_cli_path, self.app.openspec_node_dir)`; nunca herda implicitamente caminhos de `discovery_config`, falhando fechado com `409 OPENSPEC_CLI_UNCONFIGURED` se `app.openspec_cli_path is None`. As CLIs (`udh web` e `udh.web.server:main`) preenchem explicitamente ambos os campos quando `--openspec-cli` é informado.

2. **`discovery_config`:**
   - Se `discovery_config is None`: `self.discovery_config = None` e `self.discovery_flow = None`; qualquer requisição a `/api/discovery/sessions*` falha fechado com `409 DISCOVERY_UNCONFIGURED`.
   - Se `discovery_config is not None`:
     - Deve ser instância de `DiscoveryConfig` (`isinstance(discovery_config, DiscoveryConfig)`).
     - Exigir que `discovery_config.trust_store.root.resolve() == trust_store.root.resolve()` para impedir divergência entre a `TrustStore` do servidor e a `TrustStore` das auditorias do `InferenceGateway` da descoberta (`CoreError` caso divirja).
     - Aplicar as mesmas validações de caminho absoluto, disjunção e resolução de `cli_path` e `node_dir`. Para `skill_path`, exigir caminho absoluto sem symlinks, sem `\x00`, sem segmentos `.`/`..` e disjunto das três raízes protegidas.
     - Usar uma cópia de `discovery_config` com os caminhos canônicos para construir `self.discovery_flow`, preservando os demais campos e a retrocompatibilidade do chamador original.

### 2.2 Flags CLI e helper compartilhado `build_cli_discovery_config`

Adicionar em `udh/app.py` (subcomando `web`) e em `udh/web/server.py` (`main`):

- `--openspec-cli` (caminho da CLI `openspec`, normalizado com `os.path.abspath(os.path.expanduser(raw))` sem dereferenciar symlinks NVM)
- `--node-dir` (diretório contendo `node`, normalizado com `os.path.abspath(os.path.expanduser(raw))` sem dereferenciar symlinks)
- `--discovery-backend` (`choices=('local_discovery', 'opencode_zen_free')`, padrão `None`)
- `--discovery-model` (string de identificador de modelo, padrão `None`)
- `--discovery-port` (inteiro `1..65535`, padrão `None` — efetivamente `11434` quando `--discovery-backend local_discovery`)
- `--discovery-skill` (caminho alternativo da skill `grill-with-docs-udh`, normalizado via `_normalize_cli_dir_path`; padrão quando omitido: `skill_catalog._catalog_path(skill_catalog._select_entry('grill-with-docs-udh', phase='DISCOVER'))`)
- `--discovery-timeout` (inteiro `1..90`, padrão `None` — efetivamente `30` para `local_discovery` e `60` para `opencode_zen_free`)

Helper compartilhado `build_cli_discovery_config(...)` em `udh/web/routes_discovery.py` (reutilizado por `udh/app.py:_cmd_web` e `udh/web/server.py:main`):

- Se `--discovery-backend is None`: rejeitar com `CoreError` se qualquer uma das flags `--discovery-model`, `--discovery-port`, `--discovery-skill` ou `--discovery-timeout` tiver sido informada isoladamente. Retorna `None`.
- Se `--discovery-backend` for informado:
  - Exigir `--discovery-model` não vazio e `--openspec-cli` configurado (falhando fechado com `CoreError` se qualquer um estiver ausente).
  - Se `--discovery-backend == 'local_discovery'`: usar `port = discovery_port if discovery_port is not None else 11434`; validar `timeout` em `1..60` (padrão `30`); construir `DiscoveryConfig(...)`.
  - Se `--discovery-backend == 'opencode_zen_free'`: proibir `--discovery-port is not None` (`CoreError`); validar `timeout` em `1..90` (padrão `60`); resolver o segredo dinamicamente usando a **mesma instância de `ProviderCredentialStore`** passada a `GuidedWebServer`:
    - O resolvedor `_resolve_zen_from_store()` consulta `provider_store.get_provider('opencode_zen_free')`: se o cofre falhar (ex.: `ProviderVaultError` por corrupção/permissão/symlink), propaga a falha fechada; se o registro não estiver configurado no cofre (`availability == 'NOT_CONFIGURED'`), retorna `OPENCODE_ZEN_PUBLIC_TOKEN` (`'public'`); caso contrário delega a `provider_store.secret_resolver('opencode_zen_free')()`, respeitando `enabled=False` (`None`), `auth_mode='public'` (`'public'`) e `auth_mode='api_key'` pessoal sem cachear credencial em memória nem em objeto persistido.
    - Construir `DiscoveryConfig.for_opencode_zen_free(..., secret_resolver=_resolve_zen_from_store, ...)`.
- Para manter coerência única nas CLIs, `udh/app.py:_cmd_web` e `udh/web/server.py:main` instanciam `ProviderCredentialStore(trust_store.root / 'credentials')` explicitamente, passam-no a `build_cli_discovery_config(...)` e repassam a mesma instância via `provider_store=...` para `GuidedWebServer(...)`.

### 2.3 Guardas de portabilidade não-POSIX e higiene `DEF-04`

- **Guarda em [`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py#L13-L625):**
  - Substituir `import resource` por:
    ```python
    try:
        import resource
    except ImportError:
        resource = None
    ```
  - Em `run_opencode_zen_trial`, calcular `'peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource is not None else None`.
- **Guarda em [`udh/discovery/spec_handoff.py`](../../../udh/discovery/spec_handoff.py#L26-L251):**
  - Definir `_DIR_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)` e:
    ```python
    _POSIX_SNAPSHOT_SUPPORTED = (
        all(hasattr(os, flag) for flag in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK'))
        and os.open in os.supports_dir_fd
        and os.scandir in os.supports_fd
        and hasattr(os, 'killpg')
        and hasattr(signal, 'SIGKILL')
    )
    ```
  - Em `_matches_snapshot(root, expected)`: retornar `False` imediatamente se `not _POSIX_SNAPSHOT_SUPPORTED`.
  - Na rotina de validação compartilhada: depois de validar a identidade e de comparar os digests, retornar `CLI_INCOMPATIBLE` se `not _POSIX_SNAPSHOT_SUPPORTED`. A rotina compartilhada mantém os limites existentes de tempo, saída, diretório temporário e integridade.
  - Preservar os argumentos existentes, os códigos e a exigência de aprovação confiável de `validate_spec_snapshot`, expondo a guarda do servidor apenas como argumento opcional por nome. A nova entrada `diagnose_spec_snapshot` recebe `change_id`, `revision`, `artifacts`, `expected_snapshot_sha256`, `cli_path` e `node_dir`, com a mesma guarda opcional. Confere o digest informado pelo cliente e devolve `SNAPSHOT_DIGEST_MISMATCH` em caso de divergência, sem invocar a CLI.
- **Higiene `DEF-04`:**
  - Nenhuma resposta HTTP, envelope `ADR-025`, `job['error']` ou `JobEvent` pode expor `session_token`, segredos de provedores, nem caminhos absolutos de `openspec_cli_path`, `openspec_node_dir`, `skill_path`, `trust_store.root`, `provider_store.root` ou `temporary` do snapshot OpenSpec.
  - Em `_invoke`, `_generate` e `handoff`, quando ocorrer erro dentro de worker ou rota HTTP, sanitizar sempre via `_sanitize_host_paths` / `_sanitize_error_text` caso qualquer caminho interno do servidor possa aparecer na mensagem (ex.: `DiscoveryFlowError` contendo caminho configurado).
  - Nenhuma resposta pública de `/api/discovery/sessions*` nem de `/api/specs/validate` devolve `skill_path`, `cli_path` ou `node_dir`.

---

## 3. Exceções, precedência HTTP (`_handle_ui`) e classificação no `JobManager`

### 3.1 Novas exceções e hierarquia

Em [`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py):

- `DiscoverySessionNotFoundError(DiscoveryFlowError)` *(subclasse de `DiscoveryFlowError`, que já herda `CoreError` — preserva `assertRaises(DiscoveryFlowError)` e `assertRaises(CoreError)` em testes legados)*: lançada por `DiscoveryFlow._load(db, sid)` quando a consulta em `discovery_sessions` não encontra `session_id` válido.
- `DiscoverySchemaRequiredError(DiscoveryFlowError)` *(subclasse de `DiscoveryFlowError`)*: lançada por `DiscoveryFlow._transaction` quando `self._store._validate_schema(db) < 9` (retrocompatível com `assertRaises(CoreError)` em [`tests/test_discovery_flow.py`](../../../tests/test_discovery_flow.py#L120)).

### 3.2 Tabela de mapeamento HTTP e precedência em `_handle_ui`

Capturar no bloco `try/except` de [`udh/web/server.py:_handle_ui`](../../../udh/web/server.py#L719-L763), **obrigatoriamente antes de `CoreError`**:

| Exceção | Status HTTP | `reason_code` | `category` (`ADR-025`) | Quando ocorre |
|---|---:|---|---|---|
| `ServerContextUnconfiguredError(CoreError)` | `409` | `exc.reason_code` (`DISCOVERY_UNCONFIGURED` \| `OPENSPEC_CLI_UNCONFIGURED`) | `FUNCTIONAL_FAILURE` | `/api/discovery/sessions*` sem `discovery_flow`, ou `/api/specs/validate` sem `openspec_cli_path` |
| `DiscoverySessionNotFoundError(DiscoveryFlowError)` | `404` | `DISCOVERY_SESSION_NOT_FOUND` | `FUNCTIONAL_FAILURE` | `session_id` canônico inexistente em `discovery_sessions` |
| `DiscoverySchemaRequiredError(DiscoveryFlowError)` | `409` | `DISCOVERY_SCHEMA_REQUIRED` | `FUNCTIONAL_FAILURE` | Banco SQLite com `schema_version < 9` |
| `DiscoveryFlowError(CoreError)` | `400` | `DISCOVERY_FLOW_ERROR` | `FUNCTIONAL_FAILURE` | Contrato inválido do fluxo (`create`, `answer`, `confirm`, `approve`, `list_sessions`, `SKILL_*`, erro de execução/CLI em `handoff`) |
| `SnapshotError(ValueError)` | `400` | `SPEC_SNAPSHOT_INVALID` | `FUNCTIONAL_FAILURE` | Artefatos/capacidades/revision/slug OpenSpec inválidos em `POST /api/specs/validate` (`<= 64 KiB/arq`, `<= 256 KiB` total, UTF-8, `ADDED Requirements` apenas) |
| `DiscoveryProposalError(ValueError)` | `400` | `DISCOVERY_PROPOSAL_INVALID` | `FUNCTIONAL_FAILURE` | Proposta do agente incompatível com o contrato `DISC-01` |
| `DiscoverySessionError(ValueError)` | `400` | `DISCOVERY_SESSION_INVALID` | `FUNCTIONAL_FAILURE` | Estado/resposta/lacuna inválido em `DiscoverySession` |

> **Ordem estrita em `_handle_ui`:** `DiscoverySessionNotFoundError` e `DiscoverySchemaRequiredError` **devem** aparecer antes de `DiscoveryFlowError`, que **deve** aparecer antes de `CoreError`. As subclasses de `ValueError` (`SnapshotError`, `DiscoveryProposalError`, `DiscoverySessionError`) são capturadas explicitamente no mesmo bloco antes de qualquer fallback, garantindo que **nunca** escapem como erro HTTP 500 não tratado.

### 3.3 Classificação no `JobManager` ([`udh/web/jobs.py`](../../../udh/web/jobs.py#L213-L225))

Estender `JobManager._classify_exception(self, exc)` na ordem exata abaixo (antes de `CoreError`):

1. `PreviewError` → `exc.reason_code`, `'POLICY_VIOLATION'`
2. `ProviderVaultError` → `exc.reason_code`, `'POLICY_VIOLATION'` se `exc.status_code == 403` senão `'FUNCTIONAL_FAILURE'` *(cobre `ProviderVaultError` levantado pelo `secret_resolver` dinâmico dentro de um job de `opencode_zen_free`!)*
   - Preservar `ProviderVaultError` de `InferenceGateway.start()` em `DiscoveryFlow._invoke` com captura específica antes de `(CoreError, OSError)`. O envelope do job usa mensagem fixa para falhas do cofre e preserva o `reason_code`. Testar com o cofre simulado no fluxo real do job.
3. `DiscoverySessionNotFoundError` → `'DISCOVERY_SESSION_NOT_FOUND'`, `'FUNCTIONAL_FAILURE'`
4. `DiscoverySchemaRequiredError` → `'DISCOVERY_SCHEMA_REQUIRED'`, `'FUNCTIONAL_FAILURE'`
5. `DiscoveryFlowError` → `'DISCOVERY_FLOW_ERROR'`, `'FUNCTIONAL_FAILURE'`
6. `SnapshotError` → `'SPEC_SNAPSHOT_INVALID'`, `'FUNCTIONAL_FAILURE'`
7. `DiscoveryProposalError` → `'DISCOVERY_PROPOSAL_INVALID'`, `'FUNCTIONAL_FAILURE'`
8. `DiscoverySessionError` → `'DISCOVERY_SESSION_INVALID'`, `'FUNCTIONAL_FAILURE'`
9. `NotFoundError` → `'RUN_NOT_FOUND'`, `'FUNCTIONAL_FAILURE'`
10. `ConflictError` → `'STATE_CONFLICT'`, `'FUNCTIONAL_FAILURE'`
11. `AuthorizationError` → `'AUTHORIZATION_DENIED'`, `'POLICY_VIOLATION'`
12. `(CoreError, TrustStoreError, RuntimeIsolationError)` → `'CORE_CONTRACT_ERROR'`, `'FUNCTIONAL_FAILURE'`
13. Demais exceções inesperadas → `'JOB_EXECUTION_ERROR'` com mensagem fixa `GENERIC_JOB_FAILURE_MESSAGE`.

---

## 4. Contrato de `DiscoveryFlow.list_sessions` e extensão de `JobManager` / `POST /api/jobs`

### 4.1 `DiscoveryFlow.list_sessions` ([`udh/discovery/discovery_flow.py`](../../../udh/discovery/discovery_flow.py))

Sem alterar o schema `v9` de `discovery_sessions`, adicionar:

- Constante: `VALID_DISCOVERY_STATUSES = ('DISCOVERY', 'DRAFT', 'SPEC_READY')`
- Método privado `_summary(cls, row, data) -> dict` produzindo **13 campos fechados** (`DiscoverySessionSummary`, evitando trafegar múltiplos corpos `draft` de até 256 KiB em listagens):
  ```python
  {
      'session_id': str,                # UUID canônico
      'change_id': str,                 # slug 1..64
      'revision': int,                  # >= 0
      'status': str,                    # DISCOVERY | DRAFT | SPEC_READY
      'rounds': int,                    # >= 0
      'discovery_attempts': int,        # 0..3
      'draft_attempts': int,            # 0..1
      'open_gaps_count': int,           # len(state.open_gaps)
      'ready_for_document_review': bool,
      'has_draft': bool,                # bool(data['draft'])
      'snapshot_sha256': str | None,
      'has_approval': bool,             # bool(data['approval'])
      'has_handoff': bool,              # bool(data['handoff'])
  }
  ```
- Assinatura pública:
  ```python
  def list_sessions(
      self,
      *,
      change_id: str | None = None,
      status: str | None = None,
      limit: int = 50,
      offset: int = 0,
  ) -> dict:
  ```
- Validações fail-closed (todas levantando `DiscoveryFlowError` em caso inválido):
  - `change_id` (quando não `None`): `type(change_id) is str`, `1 <= len(change_id) <= 64`, `_CHANGE_ID.fullmatch(change_id)`.
  - `status` (quando não `None`): `type(status) is str` e `status in VALID_DISCOVERY_STATUSES`.
  - `limit`: `type(limit) is int` e `1 <= limit <= 200`.
  - `offset`: `type(offset) is int` e `0 <= offset <= (1 << 63) - 1`.
- Consulta SQL somente leitura dentro de `with self._transaction() as db:` (`schema >= 9`, senão `DiscoverySchemaRequiredError`):
  - Selecionar `session_id, change_id, revision, payload_json FROM discovery_sessions` (com `WHERE change_id = ?` quando filtrado por `change_id`), ordenado deterministicamente por `ORDER BY rowid DESC, session_id DESC` (sem necessidade de coluna `created_at` inexistente no DDL `v9`).
  - Decodificar `payload_json` com `strict_json_loads(row['payload_json'], 'Sessão de descoberta')`, computar `_summary(row, data)`, filtrar `status` se informado e aplicar paginação `offset` / `limit` retornando:
    ```python
    {
        'sessions': page,
        'total': total,
        'limit': limit,
        'offset': offset,
        'has_more': offset + len(page) < total,
    }
    ```

### 4.2 Extensão de `JobManager` (`udh/web/jobs.py`) e `POST /api/jobs` (`udh/web/server.py`)

- Em `udh/web/jobs.py`:
  - `VALID_JOB_KINDS = ('VERIFY_RUN', 'SMOKE_RUN', 'PREVIEW_START', 'DOCTOR_CONFORMANCE', 'DISCOVERY_ROUND', 'DISCOVERY_DRAFT', 'DISCOVERY_HANDOFF', 'SPEC_VALIDATE')`
  - `RUN_BOUND_JOB_KINDS = frozenset({'VERIFY_RUN', 'SMOKE_RUN', 'PREVIEW_START'})` *(inalterado — garante que os quatro novos tipos não são vinculados a `run_id`, portanto exigem `run_id is None`)*
  - Em `submit()`: ajustar mensagem de `elif run_id is not None:` para `raise CoreError(f'Job {kind} não aceita run_id.')` (preserva status `400 CORE_CONTRACT_ERROR` nos testes existentes de `DOCTOR_CONFORMANCE`).
- Em `udh/web/server.py`:
  - Atualizar `JOB_PAYLOAD_KEYS`:
    ```python
    JOB_PAYLOAD_KEYS = {
        'VERIFY_RUN': frozenset({'artifact_digest', 'at_version'}),
        'SMOKE_RUN': frozenset({'artifact_digest'}),
        'PREVIEW_START': frozenset({'artifact_digest', 'embed_mode'}),
        'DOCTOR_CONFORMANCE': frozenset({'adapter', 'include_db'}),
        'DISCOVERY_ROUND': frozenset({'session_id', 'expected_revision'}),
        'DISCOVERY_DRAFT': frozenset({'session_id', 'expected_revision'}),
        'DISCOVERY_HANDOFF': frozenset({'session_id', 'expected_revision'}),
    }
    ```
  - Em `_handle_create_job`:
    - Rejeita `SPEC_VALIDATE` com `CoreError` antes de consultar `JOB_PAYLOAD_KEYS`. Esse tipo só é submetido pela rota de diagnóstico.
    - Se `kind == 'DOCTOR_CONFORMANCE'`: exige `body.get('run_id') is None` e chama `self._submit_doctor_job(request_id, payload)`.
    - Se `kind in ('DISCOVERY_ROUND', 'DISCOVERY_DRAFT', 'DISCOVERY_HANDOFF')`: exige `body.get('run_id') is None` (`CoreError('Job de descoberta não aceita run_id.')`) e delega ao helper compartilhado `submit_discovery_job(self.app, kind=kind, session_id=payload.get('session_id'), expected_revision=payload.get('expected_revision'), request_id=request_id)` definido em `udh/web/routes_discovery.py`.
    - Caso contrário, segue o fluxo existente de jobs vinculados a `run_id`.
- **Pré-validação e execução dentro de `submit_discovery_job`:**
  1. Verifica `app.discovery_flow is not None` (`409 DISCOVERY_UNCONFIGURED` se ausente).
  2. Valida `session_id` via `require_canonical_uuid` (`400 CORE_CONTRACT_ERROR`), `expected_revision` como inteiro exato (`type(v) is int` e `0 <= v <= MAX_INT64`, rejeitando `bool`/string/negativo com `400 CORE_CONTRACT_ERROR`) e `request_id` via `_validate_discovery_request_id` (`require_text` e `<= 256` chars, sem `\r`/`\n`/`\x00` → `400 CORE_CONTRACT_ERROR`).
  3. Submete ao `JobManager` após validar a forma da requisição. Existência, schema, revisão e fase são verificados pelas operações do `DiscoveryFlow` no worker. Em uma primeira submissão bem formada, `202` indica que o job foi aceito. Uma sessão ausente, um schema `< 9` ou uma revisão/fase incompatível resulta em job `FAILED`, com `DISCOVERY_SESSION_NOT_FOUND`, `DISCOVERY_SCHEMA_REQUIRED` ou `STATE_CONFLICT`, respectivamente.
  4. **Fingerprint canônico compartilhado:** `fingerprint_payload = {'session_id': session_id, 'expected_revision': expected_revision}` garante idempotência e detecção de conflito (`409 STATE_CONFLICT`) entre as rotas de recurso e `POST /api/jobs` durante a retenção do job. A idempotência persistida de `DiscoveryFlow.handoff` mantém seu contrato após a expiração do registro do job.
     Testar replay idêntico depois de o worker avançar a revisão, conflito entre as duas entradas com um `session_id` divergente e inexistente, e primeira submissão para sessão inexistente (`202`, depois `FAILED`).
  5. **Worker cooperativo (`task_fn`):**
     ```python
     def task(cancel_event):
         if cancel_event.is_set():
             raise JobCancelledError('Job de descoberta cancelado antes da execução.')
         if kind == 'DISCOVERY_ROUND':
             session = flow.discover(session_id, expected_revision)
         elif kind == 'DISCOVERY_DRAFT':
             session = flow.draft(session_id, expected_revision)
         else:
             session = flow.handoff(session_id, expected_revision, req_id)
         return {'session': session}
     ```
     *Nota:* caso o cancelamento seja solicitado durante a espera em fila ou antes do início do worker, o worker aborta antes de chamar o agente/CLI; após a invocação ter concluído a mutação no SQLite, o resultado `{'session': session}` é preservado conforme regra existente do `JobManager` (`verify_cancel_after_completion`).

---

## 5. Especificação detalhada das 9 rotas / 10 operações de T2 (`0.10.0-t2`)

O leitor JSON responde primeiro a falhas de parsing. Chaves duplicadas, UTF-8 inválido nos bytes da requisição ou aninhamento que cause `RecursionError` resultam em `400 INVALID_JSON` com mensagem fixa, inclusive quando uma chave duplicada contém um substituto Unicode. Em objetos parseados, validar recursivamente as chaves e os valores textuais dos corpos JSON da T2, inclusive nas três variantes de descoberta de `POST /api/jobs`. Fazer essa validação antes dos campos fechados, da composição de mensagens de erro, da fila e do SQLite. Rejeitar substitutos Unicode isolados em chaves ou valores de `artifacts` com `400 SPEC_SNAPSHOT_INVALID`, e no restante do corpo com `400 CORE_CONTRACT_ERROR`. Converter `RecursionError` dessa validação também em `400 INVALID_JSON` fixo. Testar substitutos em chave no topo, em chave do mapa `specs` e em valores de sessão e requisição. Incluir chave duplicada inválida no topo e em `artifacts`, e JSON excessivamente aninhado abaixo de 256 KiB. Verificar os envelopes e a ausência de efeitos. Toda operação POST com JSON pode retornar `413 PAYLOAD_TOO_LARGE` pelo limite comum de leitura do corpo.

Todas as rotas exigem borda `B1.7` completa (`Host: 127.0.0.1:<port>`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`), `_parse_strict_query`, JSON estrito sem chaves duplicadas nem `NaN`/`Infinity`, `_require_closed_keys` e mapeamento de erros `ADR-025`.

### 5.1 Resumo de contagem OpenAPI (`33 -> 42` rotas, `36 -> 46` operações)

| # | Método e Caminho | Operação OpenAPI (`operationId`) | Status Sucesso | Schema de Sucesso |
|---:|---|---|---:|---|
| 1 | `GET /api/discovery/sessions` | `listDiscoverySessions` | `200 OK` | `DiscoverySessionListResponse` |
| 2 | `POST /api/discovery/sessions` | `createDiscoverySession` | `201 Created` | `DiscoverySessionResponse` |
| 3 | `GET /api/discovery/sessions/{session_id}` | `getDiscoverySession` | `200 OK` | `DiscoverySessionResponse` |
| 4 | `POST /api/discovery/sessions/{session_id}/discover` | `startDiscoveryRound` | `202 Accepted` | `JobResponse` (`kind='DISCOVERY_ROUND'`) |
| 5 | `POST /api/discovery/sessions/{session_id}/answers` | `recordDiscoveryAnswer` | `200 OK` | `DiscoverySessionResponse` |
| 6 | `POST /api/discovery/sessions/{session_id}/confirm` | `confirmDiscoveryGap` | `200 OK` | `DiscoverySessionResponse` |
| 7 | `POST /api/discovery/sessions/{session_id}/draft` | `startDiscoveryDraft` | `202 Accepted` | `JobResponse` (`kind='DISCOVERY_DRAFT'`) |
| 8 | `POST /api/discovery/sessions/{session_id}/approve` | `approveDiscoveryDraft` | `200 OK` | `DiscoverySessionResponse` |
| 9 | `POST /api/discovery/sessions/{session_id}/handoff` | `startDiscoveryHandoff` | `202 Accepted` | `JobResponse` (`kind='DISCOVERY_HANDOFF'`) |
| 10 | `POST /api/specs/validate` | `validateSpecSnapshot` | `202 Accepted` | `JobResponse` (`kind='SPEC_VALIDATE'`) |

### 5.2 Contratos individuais fechados

1. **`GET /api/discovery/sessions`** (`listDiscoverySessions`, `FE-13`):
   - **Query fechada:** `{'change_id', 'status', 'limit', 'offset'}`:
     - `change_id` (opcional): slug `1..64` em `[a-z0-9]+(?:-[a-z0-9]+)*` (inválido → `400 INVALID_QUERY`).
     - `status` (opcional): em `('DISCOVERY', 'DRAFT', 'SPEC_READY')` (inválido → `400 INVALID_QUERY`).
     - `limit` (opcional, padrão `'50'`): inteiro em `1..200` (`_parse_bounded_query_int`, inválido → `400 INVALID_QUERY`).
     - `offset` (opcional, padrão `'0'`): inteiro em `0..MAX_INT64` (`_parse_bounded_query_int`, inválido → `400 INVALID_QUERY`).
   - **Comportamento:** exige `app.discovery_flow` configurado (`409 DISCOVERY_UNCONFIGURED` se `None`); delega a `app.discovery_flow.list_sessions(...)`.
   - **Resposta `200 OK`:** `{'sessions': [<DiscoverySessionSummary>...], 'total': int, 'limit': int, 'offset': int, 'has_more': bool}`.
   - **Erros:** `400 INVALID_QUERY`, `401`, `403`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`), `421`.

2. **`POST /api/discovery/sessions`** (`createDiscoverySession`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'change_id', 'idea', 'context'}` (`change_id` e `idea` obrigatórios; `context` opcional com padrão `''`).
   - **Comportamento:** exige `app.discovery_flow` (`409 DISCOVERY_UNCONFIGURED`); valida `change_id`, `idea` (`str`) e `context` (`str`) chamando `app.discovery_flow.create(change_id, idea, context=context)`.
   - **Resposta `201 Created`:** `{'session': <DiscoverySession>}`.
   - **Erros:** `400` (`CORE_CONTRACT_ERROR`, `DISCOVERY_FLOW_ERROR`, `INVALID_JSON`, `INVALID_QUERY`), `401`, `403`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`), `413`, `421`.

3. **`GET /api/discovery/sessions/{session_id}`** (`getDiscoverySession`, `FE-13`):
   - **Rota regex:** `^/api/discovery/sessions/([0-9a-f-]{36})$` (qualquer outra forma antes de subrotas → `404 NOT_FOUND`; `36` chars hex/hífen malformados validados por `require_canonical_uuid` → `400 CORE_CONTRACT_ERROR`).
   - **Query:** vazia.
   - **Comportamento:** exige `app.discovery_flow` (`409 DISCOVERY_UNCONFIGURED`); delega a `app.discovery_flow.show(session_id)`.
   - **Resposta `200 OK`:** `{'session': <DiscoverySession>}`.
   - **Erros:** `400`, `401`, `403`, `404 DISCOVERY_SESSION_NOT_FOUND`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`), `421`.

4. **`POST /api/discovery/sessions/{session_id}/discover`** (`startDiscoveryRound`, `FE-13`):
   - **Rota regex:** `^/api/discovery/sessions/([0-9a-f-]{36})/(discover|answers|confirm|draft|approve|handoff)$`.
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'request_id'}` (ambos obrigatórios).
   - **Comportamento:** delega a `submit_discovery_job(app, kind='DISCOVERY_ROUND', session_id=session_id, expected_revision=body.get('expected_revision'), request_id=body.get('request_id', ''))`.
   - **Resposta `202 Accepted`:** `{'job': <Job>}` (`kind='DISCOVERY_ROUND'`, `run_id=null`; ao concluir `SUCCEEDED`, `job['result']` contém `{'session': <DiscoverySession>}`).
   - **Erros de submissão:** `400`, `401`, `403`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `STATE_CONFLICT`), `413`, `421`, `503` (`JOB_QUEUE_FULL`, `JOB_MANAGER_STOPPING`). Falhas de estado da sessão são devolvidas no resultado do job conforme §4.2.

5. **`POST /api/discovery/sessions/{session_id}/answers`** (`recordDiscoveryAnswer`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'gap_id', 'answer'}` (todos obrigatórios; pré-valida `expected_revision` como inteiro estrito `0 <= v <= MAX_INT64` antes de chamar `answer`, preservando `400 CORE_CONTRACT_ERROR` para tipo inválido).
   - **Comportamento:** exige `app.discovery_flow` (`409 DISCOVERY_UNCONFIGURED`); valida `gap_id` (`type(gap_id) is str`, `1..64`) e `answer` (`type(answer) is str`) e delega a `app.discovery_flow.answer(session_id, expected_revision, gap_id, answer)`.
   - **Resposta `200 OK`:** `{'session': <DiscoverySession>}`.
   - **Erros:** `400` (`CORE_CONTRACT_ERROR`, `DISCOVERY_SESSION_INVALID` — inclui resposta vazia/com espaços nas pontas/>1024 chars/gap desconhecido), `401`, `403`, `404 DISCOVERY_SESSION_NOT_FOUND`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`, `STATE_CONFLICT`), `413`, `421`.

6. **`POST /api/discovery/sessions/{session_id}/confirm`** (`confirmDiscoveryGap`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'gap_id', 'answer_sha256'}` (todos obrigatórios; pré-valida `expected_revision` como inteiro estrito `0 <= v <= MAX_INT64`, `gap_id` `str` e `answer_sha256` via `require_sha256`).
   - **Comportamento:** exige `app.discovery_flow` (`409 DISCOVERY_UNCONFIGURED`); delega a `app.discovery_flow.confirm(session_id, expected_revision, gap_id, answer_sha256)`.
   - **Resposta `200 OK`:** `{'session': <DiscoverySession>}`.
   - **Erros:** `400` (`CORE_CONTRACT_ERROR`, `DISCOVERY_SESSION_INVALID`), `401`, `403`, `404 DISCOVERY_SESSION_NOT_FOUND`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`, `STATE_CONFLICT`), `413`, `421`.

7. **`POST /api/discovery/sessions/{session_id}/draft`** (`startDiscoveryDraft`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'request_id'}` (ambos obrigatórios).
   - **Comportamento:** delega a `submit_discovery_job(app, kind='DISCOVERY_DRAFT', session_id=session_id, expected_revision=body.get('expected_revision'), request_id=body.get('request_id', ''))`.
   - **Resposta `202 Accepted`:** `{'job': <Job>}` (`kind='DISCOVERY_DRAFT'`, `run_id=null`; ao concluir `SUCCEEDED`, `job['result']` contém `{'session': <DiscoverySession>}`).
   - **Erros:** idênticos aos do item 4 (`discover`).

8. **`POST /api/discovery/sessions/{session_id}/approve`** (`approveDiscoveryDraft`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'snapshot_sha256', 'approval_ref'}` (todos obrigatórios; pré-valida `expected_revision` como inteiro estrito `0 <= v <= MAX_INT64`, `snapshot_sha256` via `require_sha256` e `approval_ref` via `require_text`).
   - **Comportamento:** exige `app.discovery_flow` (`409 DISCOVERY_UNCONFIGURED`); delega a `app.discovery_flow.approve(session_id, expected_revision, snapshot_sha256, approval_ref)`.
   - **Resposta `200 OK`:** `{'session': <DiscoverySession>}`.
   - **Erros:** `400`, `401`, `403`, `404 DISCOVERY_SESSION_NOT_FOUND`, `405`, `409` (`DISCOVERY_UNCONFIGURED`, `DISCOVERY_SCHEMA_REQUIRED`, `STATE_CONFLICT`), `413`, `421`.

9. **`POST /api/discovery/sessions/{session_id}/handoff`** (`startDiscoveryHandoff`, `FE-13`):
   - **Query:** vazia.
   - **Corpo JSON fechado:** `{'expected_revision', 'request_id'}` (ambos obrigatórios).
   - **Comportamento:** delega a `submit_discovery_job(app, kind='DISCOVERY_HANDOFF', session_id=session_id, expected_revision=body.get('expected_revision'), request_id=body.get('request_id', ''))`.
   - **Resposta `202 Accepted`:** `{'job': <Job>}` (`kind='DISCOVERY_HANDOFF'`, `run_id=null`; ao concluir `SUCCEEDED`, `job['result']` contém `{'session': <DiscoverySession>}`).
   - **Erros:** idênticos aos do item 4 (`discover`).

10. **`POST /api/specs/validate`** (`validateSpecSnapshot`, `FE-14`):
    - **Query:** vazia.
    - **Corpo JSON fechado:** `request_id`, `change_id`, `revision`, `artifacts` e `expected_snapshot_sha256`, todos obrigatórios. Usar a validação comum de `request_id`, slug `change_id` de 1 a 64 caracteres, `revision` conforme `_REVISION` e digest canônico de 64 hexadecimais minúsculos.
    - `artifacts` tem `proposal`, `tasks` e `specs` obrigatórios e `design` opcional. `specs` mapeia slugs de capacidade para Markdown. Converter apenas textos UTF-8. Preservar o limite HTTP de 256 KiB e as cotas internas de 1–65.536 bytes por artefato, 262.144 bytes combinados e 1–16 capacidades.
    - **Submissão:** exigir os caminhos configurados no servidor (§2.1), validar estrutura, cotas e identidade sem chamar a CLI e submeter `SPEC_VALIDATE` sem `run_id`. O fingerprint usa `change_id`, `revision`, o digest calculado dos artefatos e `expected_snapshot_sha256`. Repetição idêntica devolve o mesmo job e divergência com o mesmo `request_id` retorna `409 STATE_CONFLICT` enquanto o job estiver retido. `POST /api/jobs` rejeita submissão de `SPEC_VALIDATE` com `400 CORE_CONTRACT_ERROR`.
    - **Resposta `202 Accepted`:** `{'job': <Job>}`. O worker executa `diagnose_spec_snapshot` dentro do pool existente. O resultado de um job concluído contém `change_id`, `revision`, `snapshot_sha256`, `code`, `cli_version` e `valid`. `valid` equivale a `code == 'VALIDATED'`. Os códigos de diagnóstico estão na §5.3. Um diagnóstico negativo é resultado válido do job e tem `valid: false`. Falhas internas usam o envelope de job sanitizado.
    - **Autoridade:** a validação diagnóstica apenas relata a integridade e a conformidade dos bytes enviados. O digest esperado vem do cliente e serve à comparação. O endpoint jamais registra aprovação, transição ou elegibilidade para execução. O handoff continua exigindo a aprovação vigente gravada pela operação explícita do operador na sessão, vinculada à revisão e ao digest. Testar que uma resposta `VALIDATED` para bytes fornecidos pelo cliente não altera a sessão nem habilita handoff.
    - **Erros de submissão:** `400` (`SPEC_SNAPSHOT_INVALID`, `CORE_CONTRACT_ERROR`, `INVALID_JSON`, `INVALID_QUERY`), `401`, `403`, `405`, `409` (`OPENSPEC_CLI_UNCONFIGURED`, `STATE_CONFLICT`), `413`, `421`, `503` (`JOB_QUEUE_FULL`, `JOB_MANAGER_STOPPING`).

### 5.3 Schemas fechados adicionados em `contracts/udh-api.openapi.json` (`0.10.0-t2`)

Os novos objetos de campos fixos exigem `"additionalProperties": false`. Os mapas `specs` são a exceção com chaves dinâmicas:

- Enums atualizados/novos:
  - `JobKind`: acrescentar `'DISCOVERY_ROUND'`, `'DISCOVERY_DRAFT'`, `'DISCOVERY_HANDOFF'` e `'SPEC_VALIDATE'`.
  - `DiscoveryStatus`: `['DISCOVERY', 'DRAFT', 'SPEC_READY']`.
  - `DiscoveryGapImpact`: `['behavior', 'data', 'delivery', 'cosmetic']`.
  - `SpecValidationCode`: `['VALIDATED', 'VALIDATION_REJECTED', 'SNAPSHOT_DIGEST_MISMATCH', 'CLI_MISSING', 'CLI_INCOMPATIBLE', 'CLI_TIMEOUT', 'CLI_OUTPUT_LIMIT', 'CLI_OUTPUT_INVALID', 'SNAPSHOT_CHANGED']`.
- Correção do `MINOR` de T1:
  - Em `CheckpointRequest.properties.unknown_pendencies` e `CheckpointRecord.properties.unknown_pendencies`: usar `anyOf` com string cujo `pattern` exija ao menos um caractere que sobreviva ao `str.strip()` de Python e objeto com `minProperties: 1`. Testar string em branco, string válida e objeto não vazio.
- Schemas de objetos de descoberta (`DiscoveryGap`, `DiscoveryDraft`, `DiscoveryApproval`, `DiscoveryHandoff`, `DiscoverySession`, `DiscoverySessionSummary`, `DiscoverySessionResponse`, `DiscoverySessionListResponse`, `DiscoveryCreateRequest`, `DiscoveryAsyncActionRequest`, `DiscoveryAnswerRequest`, `DiscoveryConfirmRequest`, `DiscoveryApproveRequest`) espelhando exatamente as chaves de `DiscoveryFlow._public` (`rounds`, `discovery_attempts`, `draft_attempts`, `draft`, `snapshot_sha256`, `approval`, `handoff`, `session_id`, `change_id`, `revision`, `open_gaps`, `ready_for_document_review`, `status`) e `DiscoveryFlow._summary`.
  - `DiscoveryDraft` exige `proposal`, `tasks` e `specs` e permite `design`. O mapa `specs`, também usado por `SpecArtifactsRequest`, usa `additionalProperties: {"type": "string"}`, `propertyNames` com o padrão de slug e 1–64 caracteres, `minProperties: 1` e `maxProperties: 16`. Descrever as cotas em bytes UTF-8 no OpenAPI e validá-las no servidor.
- Schemas de validação OpenSpec: `SpecArtifactsRequest`, `SpecValidateRequest`, `SpecValidationResult`.
- `CreateJobRequest` discrimina as variantes novas por `kind`: os jobs de descoberta exigem `payload` fechado com `session_id` e `expected_revision`, e `run_id` ausente ou nulo; `SPEC_VALIDATE` fica fora dos tipos aceitos nesse endpoint. `Job` discrimina por `kind` e exige o resultado fechado correspondente para jobs novos em `SUCCEEDED` (`DiscoverySessionResponse` ou `SpecValidationResult`). Preservar os formatos das variantes existentes.

---

## 6. Critérios verificáveis de aceite de T2 (`C10-02`)

1. **Estrutura e proteção de artefatos congelados:**
   - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → **`>= 19` testes (`100% PASS`, `0` falhas)**.
   - `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py udh/core/migrations.py udh/core/store.py udh/core/service.py runtime` vazio, `pyproject.toml` com `dependencies = []` e `frontend/` ausente.
   - Commit candidato de T2 restrito estritamente à lista fechada da Seção 1.2 (13 arquivos no máximo).
2. **Suíte focada T2 (100% offline):**
   - `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests/test_web_discovery_and_specs_api.py tests/test_openapi_contract.py tests/test_web_jobs.py tests/test_discovery_flow.py tests/test_spec_handoff.py tests/test_app_cli.py tests/test_web_api_hardening.py` → **`100% PASS`** (`0` skips quando executado com `UDH_TEST_OPENSPEC` e `UDH_TEST_DISCOVERY_PI=1`).
   - Inclui testes com `openspec` real (`UDH_TEST_OPENSPEC`) tanto via `POST /api/specs/validate` quanto via `POST /api/discovery/sessions/{session_id}/handoff`, além de testes com stub/mock offline para `DISCOVERY_ROUND`, `DISCOVERY_DRAFT`, `SNAPSHOT_DIGEST_MISMATCH`, `CLI_MISSING`, `CLI_TIMEOUT`, falha `429` do gateway, cofre `opencode_zen_free`, disjunção/NVMsymlink de `--openspec-cli` e rejeição de `B1.7`/`DEF-04`. Incluir fila cheia, resposta `202` sem esperar pela CLI, replay e conflito de `SPEC_VALIDATE`, `413` em todos os POSTs, substitutos Unicode em campos de sessão e a ausência de aprovação/transição após diagnóstico positivo.
3. **Suíte complementar completa:**
   - `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp UDH_TEST_OPENSPEC="$UDH_TEST_OPENSPEC" UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test` → **`100% PASS` com `0` skips**, em host com o binário OpenSpec configurado em `UDH_TEST_OPENSPEC` e a imagem Pi local.
4. **Revisão independente de código R2/F-02:**
   - Submissão do commit candidato isolado de T2 à revisão cética em sessão/subagente limpo com veredito **`PASS` (`0 BLOCKER`, `0 MAJOR`)**.
