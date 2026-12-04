# Delta T3 — Execução protegida persistente (`B3.8`, `C6-03`)

- **Change:** `execution-loop-and-protected-delivery` (Change 6)
- **Estado:** Delta revisado e validado em revisão independente R2/F-02 (PASS na rodada 2), aprovado para implementação de T3.
- **Base normativa:** [proposal.md](proposal.md), ADR-011, ADR-025, ADR-028, B3.1, B3.6(e), B3.8.

## Objetivo

Permitir que o Core instale, execute, reinicie, atualize, remova e reinstale um aplicativo oficialmente entregue (`DELIVERED`) no perfil `artifact-only` com um **volume dedicado e persistente de dados do usuário (`/data`)**, estritamente separado do código imutável (`/artifact:ro`), da `TrustStore`, do banco SQLite do Core e dos diretórios descartáveis de preview/smoke (`B3.6(e)`). O contrato garante proteções anti-symlink/anti-escape/anti-hardlink, endurecimento de montagem (`noexec`, `nosuid`, `nodev` quando suportado no Podman rootless, relatado de forma honesta) e **preservação obrigatória dos dados do usuário em reinício, atualização e remoção**, exigindo confirmação explícita verificada para qualquer exclusão permanente de dados.

## Arquivos permitidos

- **Código (100% Python 3 stdlib, somente `.py` sob `udh/`):**
  - `udh/protected_app.py` (novo módulo: validação/armazenamento seguro de volume `/data` anti-symlink/anti-escape via `O_NOFOLLOW`/`dir_fd`, protocolo de confirmação explícita de exclusão de dados, persistência transacional SQLite `v11` em `ProtectedAppStore` e gerenciador de ciclo de vida `ProtectedAppManager`)
  - `udh/runtime.py` (estender `start_artifact_preview` mantendo compatibilidade integral com `demo`/`smoke`: aceitar `preview_mode='protected'`, `DEFAULT_PROTECTED_LIMITS`, recusa de symlink na raiz de `artifact_dir`/`data_dir`/`ipc_dir`, opção `harden_data_mount: bool = False` + `allow_mount_options_fallback: bool = True` usando `--volume <src>:/data:rw,noexec,nosuid,nodev` com fallback restritivo e observação honesta via `podman inspect`, e atributos retrocompatíveis `preview_mode`, `data_mount_options`, `data_mount_hardened` em `ArtifactPreviewProcess`)
  - `udh/migrations.py` (migração opt-in `v10 → v11`, `_PROTECTED_APPS_SQL`, `_PROTECTED_APP_EVENTS_SQL`, `_EXPECTED_V11`, `compute_purge_confirmation_sha256`, `validate_schema_v11` e `check_v11_integrity` com replay determinístico da máquina de estados, preservando `v1–v10`)
  - `udh/store.py` (atualizar `_LEDGER_VERSIONS`, `_validate_schema`, `initialize(schema_version=4)`, `migrate_v11()`, `_check_v11_integrity` e `deep_check()`/`doctor` para suportar `v11`, preservando `Run.schema_version = 4` e `v1–v10`)
  - `udh/service.py` (expor `migrate(11)`, sem alterar `deliver_run`, `delivery_summary` nem contratos existentes)
- **Testes:**
  - `tests/test_protected_app.py` (testes unitários, integração offline e E2E com Podman rootless `artifact-only`)
- **Governança (no fechamento de T3, conforme `AGENTS.md`):**
  - `openspec/changes/execution-loop-and-protected-delivery/t3-protected-execution.md`
  - `openspec/changes/execution-loop-and-protected-delivery/tasks.md`, `STATE.md`, `MEMORY.md`, `AGENTS.md`, `README.md`, `openspec/project.md` (quando afetados)
- **Intocados:** `bootstrap/slice1/`, selos `v1–v6`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `udh/ticket_store.py`, `udh/ticket_handoff.py`, `udh/ticket_acceptance.py`, `udh/ticket_contract.py`, `udh/plan_orchestrator.py`, `udh/execution_loop.py`, `udh/preview.py`, `udh/smoke.py`, `udh/web.py`, `udh/web_ui.py`, `runtime/*` (nenhuma reconstrução de imagem OCI necessária; `runtime/preview_bridge.py` já propaga `UDH_PREVIEW_MODE` e opera com `/artifact`, `/data` e `/preview-ipc/preview.sock`).

## Contrato e invariantes de T3

### 1. Migração opt-in `v10 → v11` e integridade (`udh/migrations.py`, `udh/store.py`, `udh/service.py`)

- **Compatibilidade e exigência de versão:**
  - Bancos `v1–v10` permanecem válidos sem migração implícita; downgrade é recusado; `CoreService.migrate(11)` recusa contexto administrativo legado (`AuthorizationError`).
  - `SQLiteStore._LEDGER_VERSIONS = (4, 5, 6, 7, 8, 9, 10, 11)`; `initialize(schema_version=4)` e `deep_check()`/`doctor` validam integralmente `v11` mantendo `Run.schema_version = 4`.
  - `migrate_v11(store)` executa a cadeia completa de integridade antes de migrar/confirmar (`check_integrity_v4`, `_check_managed_integrity(..., allow_started=True)`, `_check_contract_integrity`, `_check_acceptance_integrity`, `check_v10_integrity` e `check_v11_integrity`).
  - Toda operação de `ProtectedAppStore`/`ProtectedAppManager` exige banco em `v11` (`PRAGMA user_version == 11` + `validate_schema_v11`); bancos em `v1–v10` falham fechado com `ProtectedAppError` (`reason_code='PROTECTED_APP_SCHEMA_REQUIRED'`) sem migração implícita.
- **Tabela `protected_apps` (cabeça de estado operacional com concorrência otimista):**
  - `app_id TEXT PRIMARY KEY NOT NULL` (`typeof(app_id) = 'text'`, tamanho 1..64, começa com `[a-z0-9]`, apenas `[a-z0-9._-]`, `instr(app_id, '..') = 0`).
  - `run_id TEXT NOT NULL REFERENCES runs (id)` (`typeof(run_id) = 'text'`).
  - `artifact_digest TEXT NOT NULL` (`typeof(artifact_digest) = 'text'`, 64 hex minúsculos).
  - `stack_profile TEXT NOT NULL` (`typeof(stack_profile) = 'text'`, tamanho 1..128, não vazio e sem espaços/tabs/quebras nas pontas; sempre derivado/validado contra `art_manifest['stack_profile']` da `TrustStore`, validado em 1..128 trimmed antes de gravar).
  - `data_volume_id TEXT NOT NULL UNIQUE` (`typeof(data_volume_id) = 'text'`, 24 hex minúsculos, imutável por toda a vida do `app_id`; nunca aceito como caminho arbitrário do chamador).
  - `status TEXT NOT NULL CHECK (typeof(status) = 'text' AND status IN ('INSTALLED', 'REMOVED'))`.
  - `data_status TEXT NOT NULL CHECK (typeof(data_status) = 'text' AND data_status IN ('PRESENT', 'PURGED'))`.
  - `revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1)`.
  - `created_at TEXT NOT NULL` e `updated_at TEXT NOT NULL` (`typeof(...) = 'text'` e `_UTC_FIELD`).
  - Restrição de tabela: `CHECK (NOT (status = 'INSTALLED' AND data_status = 'PURGED'))`.
- **Tabela `protected_app_events` (ledger append-only de auditoria e idempotência):**
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `app_id TEXT NOT NULL REFERENCES protected_apps (app_id)` (`typeof(app_id) = 'text'`)
  - `revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1)`
  - `operation TEXT NOT NULL CHECK (typeof(operation) = 'text' AND operation IN ('INSTALL_APP', 'UPDATE_APP', 'REMOVE_APP', 'REINSTALL_APP', 'PURGE_DATA'))`
  - `run_id TEXT NOT NULL REFERENCES runs (id)` (`typeof(run_id) = 'text'`)
  - `artifact_digest TEXT NOT NULL` (`typeof(artifact_digest) = 'text'`, 64 hex minúsculos)
  - `stack_profile TEXT NOT NULL` (`typeof(stack_profile) = 'text'`, tamanho 1..128, trimmed não vazio)
  - `data_volume_id TEXT NOT NULL` (`typeof(data_volume_id) = 'text'`, 24 hex minúsculos)
  - `request_id TEXT NOT NULL UNIQUE` (`typeof(request_id) = 'text'` e `_V10_REQUEST_ID_CHECK`, trimmed não vazio)
  - `confirmation_sha256 TEXT CHECK (confirmation_sha256 IS NULL OR (typeof(confirmation_sha256) = 'text' AND length(confirmation_sha256) = 64 AND confirmation_sha256 NOT GLOB '*[^0-9a-f]*'))`
  - `created_at TEXT NOT NULL` (`typeof(created_at) = 'text'` e `_UTC_FIELD`)
  - `UNIQUE (app_id, revision)`
  - Restrição de tabela: `CHECK ((operation = 'PURGE_DATA' AND confirmation_sha256 IS NOT NULL) OR (operation != 'PURGE_DATA' AND confirmation_sha256 IS NULL))`.
- **Helper canônico `compute_purge_confirmation_sha256(app_id, data_volume_id, expected_revision)`:**
  - Valida `app_id`, `data_volume_id` (24 hex) e `type(expected_revision) is int and expected_revision >= 1` (rejeitando `bool`).
  - Calcula SHA-256 do JSON canônico `{"action":"PURGE_PROTECTED_APP_DATA","app_id":...,"data_volume_id":...,"expected_revision":...}` (`sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False`).
- **Verificação profunda `check_v11_integrity(connection, store)`:**
  - Valida todas as linhas de `protected_apps` e `protected_app_events` (incluindo `require_timestamp` RFC 3339 estrito, `require_sha256`, formato de `app_id`/`data_volume_id`/`stack_profile`/`request_id`) e garante ausência de eventos órfãos ou apps sem eventos.
  - Reproduz deterministicamente a máquina de estados de `revision = 1..N` (contíguo):
    - `revision == 1` exige `INSTALL_APP` → `('INSTALLED', 'PRESENT')`;
    - `UPDATE_APP`: somente de `('INSTALLED', 'PRESENT')` → `('INSTALLED', 'PRESENT')`;
    - `REMOVE_APP`: somente de `('INSTALLED', 'PRESENT')` → `('REMOVED', 'PRESENT')`, preservando exatamente `(run_id, artifact_digest, stack_profile)` do evento anterior;
    - `REINSTALL_APP`: somente de `('REMOVED', 'PRESENT')` → `('INSTALLED', 'PRESENT')`;
    - `PURGE_DATA`: somente de `('REMOVED', 'PRESENT')` → `('REMOVED', 'PURGED')` (**estado terminal irreversível**), preservando exatamente `(run_id, artifact_digest, stack_profile)` do evento anterior e exigindo `confirmation_sha256 == compute_purge_confirmation_sha256(app_id, data_volume_id, event.revision - 1)`.
  - Confirma que todos os eventos de um `app_id` compartilham exatamente o mesmo `data_volume_id` imutável e que o estado final reproduzido coincide em `status`, `data_status`, `run_id`, `artifact_digest`, `stack_profile`, `revision`, `created_at` (do evento 1) e `updated_at` (do último evento) com `protected_apps`.

### 2. Separação de domínios e proteção física do volume `/data` (`udh/protected_app.py`, `udh/runtime.py`)

- **Inicialização e validação fail-closed de `protected_data_root`:**
  - `protected_data_root` é o diretório dedicado `0700` para volumes persistentes de dados do usuário, fora de `trust_store.root` e sem englobar `store.path`.
  - **Quando `protected_data_root` ainda não existe:** antes de criar qualquer diretório, valida que o caminho alvo não é symlink pendente (`not path.is_symlink()`), que o caminho resolvido não viola caminhos proibidos do host (`/`, `/proc`, `/sys`, `/etc`, `/run/podman`, `/var/run/docker.sock`, ancestral de `$HOME`), que é estritamente disjunto de `trust_store.root` (`trust_store.assert_disjoint_from`) e que não engloba nem coincide com o arquivo do banco SQLite (`db_resolved = store.path.resolve(); not db_resolved.is_relative_to(root_resolved) and not root_resolved.is_relative_to(db_resolved)`). Só então cria o diretório com permissão `0o700` (aplicando `os.chmod(..., 0o700)` no diretório recém-criado para compensar `umask`).
  - **Quando `protected_data_root` já existe:** valida fail-closed **sem fazer `chmod` silencioso**, rejeitando com `ProtectedAppError` + cartão `ADR-025` (`category='POLICY_VIOLATION'`, `allows_bypass=False`) qualquer violação: symlink (`DATA_ROOT_SYMLINK_FORBIDDEN`), não-diretório (`DATA_ROOT_INVALID`), `st_uid != os.getuid()` (`DATA_ROOT_OWNERSHIP_INVALID`), `(st_mode & 0o077) != 0` (`DATA_ROOT_PERMISSIONS_TOO_OPEN`), sobreposição com `trust_store.root` ou `store.path` (`DATA_ROOT_DOMAIN_OVERLAP`) ou caminho proibido do host (`DATA_ROOT_FORBIDDEN_PATH`).
  - Ao acionar `RuntimeManager.start_artifact_preview`, passa `forbidden_rw_roots=(trust_store.root, store.path)` (o arquivo do banco, não `store.path.parent`, permitindo layouts legítimos onde `core.db`, `trust_store/` e `protected_data/` são irmãos no mesmo diretório).
  - Cada app recebe `<protected_data_root>/<data_volume_id>` (`0700`, nome derivado exclusivamente do `data_volume_id` 24-hex persistido no SQLite), separado de `/artifact:ro` (`trust_store/artifacts/<digest>/tree`), dos diretórios descartáveis de preview (`udh-demo-data-*`) e do diretório IPC efêmero (`udh-prot-ipc-*`).
- **Varredura anti-symlink / anti-escape / anti-hardlink com limites (`validate_and_scan_protected_data_dir`):**
  - Limites explícitos: `MAX_DATA_SCAN_DEPTH = 64` e `MAX_DATA_SCAN_ENTRIES = 10_000`.
  - Travessia iterativa com fechamento imediato de descritores (`dir_fd`) para evitar `RecursionError` e `EMFILE`.
  - Abre `protected_data_root` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (`root_fd`) e valida a raiz `<data_volume_id>` via `os.lstat(volume_id, dir_fd=root_fd)` + abertura com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`:
    - ausente → `DATA_VOLUME_MISSING`;
    - symlink → `DATA_VOLUME_SYMLINK_DETECTED`;
    - não-diretório, `st_uid != os.getuid()`, `st_dev != root_stat.st_dev` ou `(st_mode & 0o077) != 0` → `DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION`.
  - Percorre o conteúdo do volume via `dir_fd`, rejeitando fail-closed com `ProtectedAppError` + cartão `ADR-025` (`category='POLICY_VIOLATION'`, `allows_bypass=False`):
    - qualquer symlink (`S_ISLNK`) → `DATA_VOLUME_SYMLINK_DETECTED`;
    - qualquer arquivo especial (`FIFO`, socket, char/block device) → `DATA_VOLUME_SPECIAL_FILE_DETECTED`;
    - qualquer arquivo regular com `st_nlink > 1` (hardlink escape) → `DATA_VOLUME_HARDLINK_DETECTED`;
    - qualquer entrada com `st_uid != os.getuid()` ou `st_dev != root_stat.st_dev` (submount/escape) → `DATA_VOLUME_OWNERSHIP_OR_DEV_VIOLATION`;
    - profundidade `> MAX_DATA_SCAN_DEPTH` ou entradas `> MAX_DATA_SCAN_ENTRIES` → `DATA_VOLUME_SCAN_LIMIT_EXCEEDED`;
    - qualquer `PermissionError`/`OSError` (ex.: `chmod 000` feito por artefato hostil em subdiretório de `/data`) → `DATA_VOLUME_UNREADABLE_OR_TAMPERED`.
  - Executada **antes** de `start_app`/`restart_app`, **após** `stop_app` (relatando `data_integrity_ok` e `data_integrity_reason` sem apagar `/data`), e **antes** do commit em `update_app`/`reinstall_app`.
- **Endurecimento do runtime `artifact-only` (`udh/runtime.py`):**
  - `RuntimeManager.start_artifact_preview` aceita `preview_mode in ('demo', 'smoke', 'protected')` (padrão `'demo'`, 100% retrocompatível) e `harden_data_mount: bool = False`, `allow_mount_options_fallback: bool = True`.
  - `ArtifactPreviewProcess.__init__` adiciona atributos opcionais retrocompatíveis: `preview_mode: str = 'demo'`, `data_mount_options: tuple[str, ...] = ('rw',)`, `data_mount_hardened: bool = False`.
  - Recusa fail-closed (`RuntimeIsolationError`) se `artifact_dir`, `data_dir` ou `ipc_dir` for symlink (`Path(...).is_symlink()`).
  - Em `preview_mode == 'protected'`, usa prefixo de contêiner `udh-artifact-prot-`, limites `DEFAULT_PROTECTED_LIMITS` (`memory_mb=256, pids_limit=64, cpus=1.0, timeout_seconds=600.0`), imagem `artifact-only` por digest, `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--userns=keep-id`, `/artifact:ro`, `/preview-ipc` efêmero com UDS anti-TOCTOU + `SO_PEERCRED` + `ns/net` isolado, e `forbidden_rw_roots=(trust_store.root, store.path)`.
  - **Política estrita de `harden_data_mount=True`:**
    - Monta `/data` com `--volume <src>:/data:rw,noexec,nosuid,nodev`.
    - Fallback para `--mount type=bind,source=<src>,destination=/data` só é permitido quando `allow_mount_options_fallback=True` **e** o `stderr` de `podman create` ou `podman start` indicar explicitamente rejeição de opção/permissão de montagem (`noexec`, `nosuid`, `nodev`, `mount option`, `invalid mount`, `remount`, `invalid argument`, `operation not permitted`, `einval`, `eperm`, `unsupported option`, case-insensitive) — nunca diante de erro de imagem, entrypoint, limite ou timeout. Antes de tentar fallback, o contêiner falho é removido e o resultado registra honestamente `data_mount_hardened=False`, `data_mount_options=('rw',)`.
    - Quando `podman create` + `podman start` com `--volume ...:rw,noexec,nosuid,nodev` têm sucesso, normaliza as opções reais de `/data` a partir de `proc.inspect()` (`Mounts` onde `Destination == '/data'`: combinando `Options` e adicionando `'rw'` quando `RW is True`, ou `'ro'` quando `RW is False`), definindo `data_mount_hardened = {'noexec', 'nosuid', 'nodev'}.issubset(set(observed_options))`. Se `proc.inspect()` falhar ou não listar `/data`, `data_mount_hardened = False`.
    - Se `harden_data_mount=True` e `allow_mount_options_fallback=False`, qualquer rejeição no `create`/`start` **ou** ausência de `{'noexec', 'nosuid', 'nodev'}` confirmados em `podman inspect` encerra/remove o contêiner e levanta `RuntimeIsolationError('DATA_MOUNT_HARDENING_FAILED: ...')`.

### 3. Hierarquia de exceções, pré-condições e ciclo de vida (`ProtectedAppManager`)

- **Hierarquia de erros e modelo de processo:**
  - `class ProtectedAppError(CoreError)`: sempre carrega `.reason_code`, `.category` (`'POLICY_VIOLATION'`, `'FUNCTIONAL_FAILURE'` ou `'ADMIN_PAUSE'`) e `.explanation` (cartão estruturado `ADR-025` com 4 campos obrigatórios e `allows_bypass=False`, construído via `make_explanation`).
  - `ConflictError` (`udh.transitions.ConflictError`): usado para divergência de payload no replay de `request_id`, divergência de `expected_revision`, tentativa de `install_app` em `app_id` já existente com outro `request_id` e transições de revisão incompatíveis.
  - O estado autoritativo dos apps vive no SQLite `v11`; o rastreamento de contêineres ativos é em memória por instância de `ProtectedAppManager` (modelo processo único do Core, igual ao `PreviewManager`). `ProtectedAppManager` implementa context manager (`__enter__`/`__exit__` chamando `stop_all()`).
- **Pré-condição `DELIVERED` obrigatória (fail-closed):**
  - `install_app`, `update_app`, `reinstall_app` e `start_app` exigem que `CoreService.delivery_summary(run_id, trust_store=trust_store)` retorne `delivery_stage == 'DELIVERED'`, `run_state == 'DONE'`, `artifact_intact is True`, `at_passed is True`, `smoke_passed is True`, `has_unknown_pendencies is False` e `current_artifact_digest == artifact_digest`; além disso revalidam `trust_store.verify_artifact(artifact_digest)` e `load_app_descriptor(artifact_dir)`. Qualquer violação falha fechado com `ProtectedAppError` (`ARTIFACT_NOT_DELIVERED` / `ARTIFACT_INTEGRITY_VIOLATION` / `INVALID_APP_DESCRIPTOR`).
  - `stack_profile` é extraído de `art_manifest['stack_profile']` (validado em 1..128 trimmed); se fornecido pelo chamador, divergência falha fechado (`STACK_PROFILE_MISMATCH`).
- **Matriz de replay idempotente por `request_id` (payload exato comparado; divergência → `ConflictError` sem parar contêiner nem tocar disco):**
  - `INSTALL_APP`: `(operation, app_id, run_id, artifact_digest, stack_profile)`.
  - `UPDATE_APP`: `(operation, app_id, expected_revision == row['revision'] - 1, run_id, artifact_digest, stack_profile)`.
  - `REMOVE_APP`: `(operation, app_id, expected_revision == row['revision'] - 1)`.
  - `REINSTALL_APP`: `(operation, app_id, expected_revision == row['revision'] - 1, run_id, artifact_digest, stack_profile)`.
  - `PURGE_DATA`: validar `isinstance(confirmation_phrase, str)` e `isinstance(confirmation_sha256, str)` antes de `hmac.compare_digest` (qualquer não-`str` levanta `ConflictError` sem `TypeError`), comparando `(operation, app_id, expected_revision == row['revision'] - 1, hmac.compare_digest(confirmation_sha256, row['confirmation_sha256']), hmac.compare_digest(confirmation_phrase, f"DELETE-USER-DATA:{app_id}:{row['data_volume_id']}"))`.
- **Estado terminal irreversível:**
  - `('REMOVED', 'PURGED')` é terminal para aquele `app_id`. Qualquer tentativa posterior de `update_app`, `start_app`, `remove_app`, `reinstall_app`, `issue_data_purge_confirmation` ou `purge_app_data` (com novo `request_id`) falha fechado com `ProtectedAppError(reason_code='APP_DATA_ALREADY_PURGED')`; `install_app` com novo `request_id` levanta `ConflictError` (exige novo `app_id`).
- **Operações do ciclo de vida:**
  - `install_app(app_id, *, run_id, artifact_digest, request_id, stack_profile=None)`: valida entradas, pré-condição `DELIVERED` + artefato + `stack_profile` e `protected_data_root`; sob lock + SQLite `BEGIN IMMEDIATE`, verifica replay/conflito de `request_id` e ausência de `app_id` **antes** de criar `<data_volume_id>` via `os.mkdir(volume_id, 0o700, dir_fd=root_fd)` + `os.chmod` (removendo via `os.rmdir(volume_id, dir_fd=root_fd)` em caso de rollback). Deixa `status='INSTALLED'`, `data_status='PRESENT'`, `revision=1`, `running=False`.
  - `update_app(app_id, *, expected_revision, run_id, artifact_digest, request_id, stack_profile=None)`: sob lock do manager, (1) valida entradas, verifica primeiro replay idempotente / `ConflictError` por `request_id`, existência do app (`PROTECTED_APP_NOT_FOUND`), estado `('INSTALLED', 'PRESENT')` (ou `APP_DATA_ALREADY_PURGED`/`PROTECTED_APP_REMOVED`), `expected_revision` e pré-condição `DELIVERED` + `verify_artifact` + `load_app_descriptor` + `stack_profile` **sem parar contêiner nem tocar disco**; (2) somente após essas checagens passarem, encerra contêiner ativo (se houver), remove `ipc_dir` e valida `/data` via `validate_and_scan_protected_data_dir`; (3) grava `UPDATE_APP` em `BEGIN IMMEDIATE` revalidando estado/revisão/idempotência. **Preserva integralmente `data_volume_id` e `/data`** e deixa o app parado (`running=False`) até `start_app` explícito.
  - `start_app(app_id, *, ready_timeout=12.0, limits=None)`: exige app existente (`PROTECTED_APP_NOT_FOUND`), `status='INSTALLED'` e `data_status='PRESENT'` (se `REMOVED` → encerra qualquer sessão obsoleta em memória preservando `/data` e levanta `PROTECTED_APP_REMOVED` ou `APP_DATA_ALREADY_PURGED`). Se já houver sessão viva em memória (`is_running()`) com o **mesmo** `artifact_digest`, revalida integridade mínima/estado `DELIVERED` e retorna idempotentemente (`already_running=True`); se o contêiner morreu ou estiver com `artifact_digest` divergente do SQLite `v11`, encerra/limpa contêiner e `ipc_dir` obsoletos (preservando `/data`) antes de subir novo. Revalida `DELIVERED`, artefato, descritor e `validate_and_scan_protected_data_dir`; inicia contêiner `artifact-only` (`preview_mode='protected'`, `harden_data_mount=True`) e valida prontidão HTTP em `descriptor.ready_path` via `uds_http_request` endurecido (`SO_PEERCRED` + `ns/net`). Em falha de startup, encerra contêiner e remove apenas `ipc_dir`, **nunca** tocando em `/data`.
  - `request_app(app_id, *, method='GET', path='/', headers=(), body=b'', timeout=15.0) -> UdsHttpResponse`: encaminha HTTP/1.1 pelo UDS endurecido da sessão ativa (`PROTECTED_APP_NOT_RUNNING` se parado/ausente); traduz `PreviewError` para `ProtectedAppError` preservando `reason_code` com cartão `ADR-025` (`category='POLICY_VIOLATION'` em violações UDS/`SO_PEERCRED`/`ns/net`/symlink e `'FUNCTIONAL_FAILURE'` em falhas upstream HTTP).
  - `stop_app(app_id)`: exige app existente (`PROTECTED_APP_NOT_FOUND`); se rodando, encerra contêiner e remove apenas `ipc_dir`, **preservando `/data`**; executa `validate_and_scan_protected_data_dir` pós-parada e reporta `stopped`, `data_preserved=True`, `data_integrity_ok` e `data_integrity_reason`.
  - `restart_app(app_id, *, ready_timeout=12.0, limits=None)`: executa `stop_app` (se rodando), falha fechado com `ProtectedAppError` se `data_integrity_ok is False`, e executa `start_app` sobre o mesmo volume `/data`.
  - `remove_app(app_id, *, expected_revision, request_id)`: sob lock do manager, (1) valida entradas, verifica primeiro replay idempotente / `ConflictError` por `request_id`, existência do app (`PROTECTED_APP_NOT_FOUND`), estado `('INSTALLED', 'PRESENT')` (ou `APP_DATA_ALREADY_PURGED`/`PROTECTED_APP_ALREADY_REMOVED`) e `expected_revision` **sem parar contêiner nem tocar disco**; (2) somente após essas checagens passarem, encerra contêiner ativo e remove apenas `ipc_dir`; (3) grava `REMOVE_APP` em `BEGIN IMMEDIATE` revalidando estado/revisão/idempotência, mantendo `data_status='PRESENT'` e **preservando integralmente `/data` no disco** (`data_preserved=True`).
  - `reinstall_app(app_id, *, expected_revision, run_id, artifact_digest, request_id, stack_profile=None)`: sob lock do manager, verifica replay idempotente / `ConflictError`, existência do app, estado `('REMOVED', 'PRESENT')` (falhando fechado em `APP_DATA_ALREADY_PURGED` ou `PROTECTED_APP_ALREADY_INSTALLED`), `expected_revision`, `DELIVERED` + `verify_artifact` + `load_app_descriptor` + `stack_profile` e `validate_and_scan_protected_data_dir` sobre o `/data` preservado; grava `REINSTALL_APP` em `BEGIN IMMEDIATE` reanexando o mesmo `data_volume_id` e deixando `running=False` até `start_app` explícito.
  - `get_app(app_id) -> dict | None`, `list_apps() -> list[dict]`, `list_app_events(app_id) -> list[dict]`, `stop_all() -> None`: consultas autoritativas ao SQLite `v11`; `get_app`/`list_apps` verificam `is_running()` vivo da sessão em memória e retornam `running`, `data_dir_exists` e `data_label='dados do usuário (persistentes)'`; `get_app` retorna `None` e `list_app_events` retorna `[]` para `app_id` válido inexistente; `stop_all()` encerra todos os contêineres e IPCs ativos preservando todos os volumes `/data`.

### 4. Protocolo fail-closed de confirmação explícita para exclusão de dados (`B3.8`)

- **Desafio determinístico (`issue_data_purge_confirmation(app_id)`):**
  - Exige app existente (`PROTECTED_APP_NOT_FOUND`), `status == 'REMOVED'` (se `INSTALLED` → `APP_MUST_BE_REMOVED_BEFORE_PURGE`) e `data_status == 'PRESENT'` (se `PURGED` → `APP_DATA_ALREADY_PURGED`).
  - Retorna `app_id`, `data_volume_id`, `expected_revision`, `confirmation_phrase = f'DELETE-USER-DATA:{app_id}:{data_volume_id}'`, `confirmation_sha256 = compute_purge_confirmation_sha256(app_id, data_volume_id, expected_revision)` e aviso explícito de perda irreversível.
- **Execução segura e crash-safe (`purge_app_data(app_id, *, expected_revision, request_id, confirmation_phrase, confirmation_sha256)`):**
  - **Passo 1 (antes de tocar o disco):** sob lock do manager e transação `BEGIN IMMEDIATE` no SQLite `v11`:
    1. Verifica primeiro replay idempotente por `request_id` (validando `isinstance(confirmation_phrase, str)` e `isinstance(confirmation_sha256, str)` antes de `hmac.compare_digest` e comparando `operation == 'PURGE_DATA'`, `app_id`, `expected_revision == existing['revision'] - 1`, `hmac.compare_digest(confirmation_sha256, existing['confirmation_sha256'])` e `hmac.compare_digest(confirmation_phrase, f"DELETE-USER-DATA:{app_id}:{existing['data_volume_id']}")`): se tudo coincidir, retorna idempotentemente sem tocar o disco; qualquer divergência levanta `ConflictError` sem tocar o disco.
    2. Valida existência do app (`PROTECTED_APP_NOT_FOUND`), `status == 'REMOVED'` (`APP_MUST_BE_REMOVED_BEFORE_PURGE`), `data_status == 'PRESENT'` (`APP_DATA_ALREADY_PURGED`), `revision == expected_revision` (`ConflictError`) e ausência de contêiner ativo.
    3. Valida em tempo constante (`hmac.compare_digest`) `confirmation_phrase` e `confirmation_sha256`. Ausência, tipo inválido ou divergência falha fechado com `ProtectedAppError` (`DATA_PURGE_CONFIRMATION_REQUIRED` / `DATA_PURGE_CONFIRMATION_MISMATCH`) + cartão `ADR-025` (`allows_bypass=False`), deixando `/data` intacto.
  - **Passo 2 (quarentena atômica via `dir_fd` antes do commit):**
    - Abre `protected_data_root` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (`root_fd`), verifica `st_uid == os.getuid()` e `(st_mode & 0o077) == 0`.
    - Inspeciona `<data_volume_id>` via `os.lstat(volume_id, dir_fd=root_fd)`: se symlink → falha fechado (`DATA_VOLUME_SYMLINK_DETECTED`); se existir no disco e não for diretório → falha fechado (`DATA_VOLUME_PERMISSION_OR_TYPE_VIOLATION`) antes do commit; se diretório real, valida `st_uid == os.getuid()` e `st_dev == root_stat.st_dev`, guarda `(orig_dev, orig_ino)`, renomeia atomicamente com `os.rename(volume_id, quarantine_name, src_dir_fd=root_fd, dst_dir_fd=root_fd)` e confirma que `os.lstat(quarantine_name, dir_fd=root_fd)` preserva `(orig_dev, orig_ino)` e `S_ISDIR`. (Se `<data_volume_id>` já não existir no disco, pula a quarentena.)
    - Grava `PURGE_DATA` + `data_status='PURGED'` no SQLite e executa `commit()`. Em caso de falha no commit, desfaz `os.rename(quarantine_name, volume_id, src_dir_fd=root_fd, dst_dir_fd=root_fd)` sem perda de dados.
  - **Passo 3 (remoção segura anti-symlink e resistente a `chmod 000/0500`):**
    - Após o commit bem-sucedido, remove iterativamente a árvore quarentenada usando exclusivamente `dir_fd` (`O_NOFOLLOW`, `os.unlink(..., dir_fd=...)`, `os.rmdir(..., dir_fd=...)`), nunca seguindo symlinks.
    - Quando encontrar um subdiretório real (nunca symlink) dentro da quarentena sem bits `0o700` (ex.: `chmod 000` ou `0500` criado por artefato hostil sob `--userns=keep-id`), abre com `O_PATH | O_DIRECTORY | O_NOFOLLOW`, valida `S_ISDIR`, `st_uid == os.getuid()` e `st_dev == root_stat.st_dev` via `os.fstat(pfd)`, e restaura `0o700` via `os.chmod(f'/proc/self/fd/{pfd}', 0o700)` antes de abrir com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` para esvaziar e remover seus filhos.

### 5. Fronteira explícita com T4 (`B3.9`) e itens fora de escopo

- T3 **não** altera `CoreService.deliver_run` nem `CoreService.delivery_summary` do Change 4, nem cria ainda os registros de modalidade `protected` vs `exported`/`STALE` (que pertencem ao delta T4 / `B3.9`), nem altera `udh/web.py`/`udh/web_ui.py` (`UX-04` pertence ao Change 8).
- Todos os erros de política/pré-condição/confirmação em `ProtectedAppError` carregam `reason_code`, `category` e cartão estruturado `explanation` (`ADR-025`, 4 campos obrigatórios, `allows_bypass=False`).

## Critérios verificáveis (`C6-03`)

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-03a | Migração opt-in `v10 → v11` valida schema (`initialize(schema_version=4)`, `deep_check()`/`doctor` em `v11`), preserva `v1–v10`, recusa downgrade e contexto legado, rejeita operações protegidas em banco `v1–v10`, rejeita violações de máquina de estados ou `confirmation_sha256` adulterado em `check_v11_integrity`, e aceita replay idempotente vs `ConflictError` (incluindo validação de `confirmation_phrase` no replay de `PURGE_DATA`). | `tests/test_protected_app.py` |
| C6-03b | Separação de domínios e proteção anti-symlink: recusa `protected_data_root` pré-existente com permissões abertas (`0755`) sem `chmod` silencioso, symlink ou sobrepondo `trust_store.root`/`store.path`; aceita layout irmão `core.db` + `trust_store/` + `protected_data/`; bloqueia fail-closed (`ADR-025`, `allows_bypass=False`) quando há symlink, FIFO/socket, hardlink, `chmod 000` ou excesso de profundidade em `/data`; `install`/`update`/`reinstall`/`start` rejeitam artefato não `DELIVERED` ou adulterado; fallback restritivo e falha fechada (`allow_mount_options_fallback=False`) de `noexec`/`nosuid`/`nodev` em `RuntimeManager` são verificados de forma determinística. | `tests/test_protected_app.py` |
| C6-03c | Ciclo de vida sem perda de dados e confirmação explícita: `update_app` e `remove_app` com `request_id` conflitante, `expected_revision` obsoleto ou v2 não-`DELIVERED` **não** derrubam contêiner ativo; `update_app` deixa `running=False`; `remove_app` preserva `/data` no disco (`data_status='PRESENT'`) e bloqueia `start_app`; `reinstall_app` reanexa o mesmo volume preservando dados; `purge_app_data` falha fechado sem remoção prévia ou sem `confirmation_phrase` + `confirmation_sha256` exatos; com confirmação válida, remove `/data` mesmo contendo subdiretórios `chmod 000` e symlinks plantados sem jamais seguir nem alterar o alvo externo, deixando `('REMOVED', 'PURGED')` terminal irreversível. | `tests/test_protected_app.py` |
| C6-03d | Integração E2E offline com Podman rootless (`artifact-only`): instala app web `DELIVERED`, grava dados de usuário via UDS em `/data`, confirma que `/artifact` é somente leitura e separado do preview descartável `B3.6(e)`, valida opções de montagem (`noexec`/`nosuid`/`nodev` observadas em `podman inspect` quando suportado), reinicia contêiner (`restart_app`) e reabre `ProtectedAppManager` (simulando reinício do Core) comprovando persistência, atualiza o app para v2 (`update_app`) preservando dados de v1, remove o app (`remove_app`) mantendo dados e purga somente após confirmação explícita. | `tests/test_protected_app.py` |
