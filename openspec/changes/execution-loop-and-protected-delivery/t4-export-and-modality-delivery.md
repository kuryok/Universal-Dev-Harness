# Delta T4 — Exportação verificada, guia prático (`ADR-028`/`B3.9`) e `DELIVERED`/`STALE` por modalidade (`C6-04`)

- **Change:** `execution-loop-and-protected-delivery` (Change 6)
- **Estado:** Delta revisado e validado em revisão independente R2/F-02 em contexto limpo (PASS na rodada 2), pronto para implementação de T4.
- **Pré-requisito de branch:** T3 (`B3.8`, SQLite `v11`) revisado (R2/F-02 `PASS`) e commitado na branch `feat/change6-execution-loop-and-protected-delivery`.
- **Base normativa:** [proposal.md](proposal.md), [t3-protected-execution.md](t3-protected-execution.md), ADR-011, ADR-025, ADR-028, B3.4, B3.8, B3.9, §21.4.

## Objetivo

Completar o ciclo de entrega do backend (Change 6) implementando a cláusula **B3.9 (Exportação)** e o contrato **ADR-028** por modalidade de entrega:
1. Gerar pacote exportável autocontido para perfis de stack explicitamente suportados (inicialmente `python3-stdlib-web-v1`), contendo cópia íntegra do artefato (sem `preview_bridge.py` nem infraestrutura do Harness), `export_manifest.json` verificável e **guia prático de execução e manutenção (`GUIDE.md`)** com aviso explícito de que a proteção do Harness não se aplica fora dele, declaração honesta do ambiente testado e integrações não verificadas, e comando seguro anti-injeção criando diretório de dados **fora** da árvore imutável do pacote;
2. Exercitar o **smoke test real da forma documentada fora do Harness** (processo standalone `python3 -I -B`, sem `preview_bridge.py`, sem Podman, sem `PYTHONPATH`/`UDH_PREVIEW_MODE`, com `PATH` fixo, checagem de liveness do filho antes/após cada requisição e reinício real sobre diretório de dados isolado) antes de publicar o pacote e registrar `DELIVERED`;
3. Persistir registros separados de entrega por modalidade (`protected` vs `exported` + ambiente declarado) em SQLite `v12` (migração opt-in `v11 → v12`), vinculados ao `artifact_digest`, `stack_profile`/`stack_profile_sha256`, `environment_fingerprint_sha256` e evidência de smoke na `TrustStore`, com transição terminal para `STALE` diante de mudança relevante — **sem reabrir `run.state = 'DONE'` nem quebrar `CoreService.deliver_run` ou `CoreService.delivery_summary` do Change 4**.

## Arquivos permitidos

- **Código (100% Python 3 stdlib, somente `.py` sob `udh/`):**
  - `udh/export_delivery.py` (novo módulo: catálogo `SUPPORTED_EXPORT_STACK_PROFILES`, helpers determinísticos de `stack_profile_sha256` e `environment_fingerprint_sha256`, gerador determinístico de pacote autocontido + `GUIDE.md` + `export_manifest.json`, verificação física anti-symlink/TOCTOU `verify_export_bundle`, executor de smoke standalone fora do Harness `run_standalone_export_smoke`, persistência SQLite `v12` `DeliveryModalityStore` e fachada `DeliveryModalityManager`)
  - `udh/protected_app.py` (ajuste mínimo pontual em `ProtectedAppStore._require_v11`: validar o esquema via `version = self.store._validate_schema(connection)` exigindo `version >= 11` em vez de `version == 11` + `validate_schema_v11`, preservando falha fechada `PROTECTED_APP_SCHEMA_REQUIRED` em `v1–v10` e permitindo coexistência de `ProtectedAppManager` em bancos `v11`/`v12+`)
  - `udh/migrations.py` (migração opt-in `v11 → v12`, `_DELIVERY_RECORDS_SQL`, `_DELIVERY_RECORD_EVENTS_SQL`, índices parciais `idx_delivery_records_active_exported_slot` e `idx_delivery_records_active_protected_app`, `_EXPECTED_V12`, `validate_schema_v12` e `check_v12_integrity` com replay determinístico `DELIVERED → STALE`, preservando `v1–v11`)
  - `udh/store.py` (atualizar `_LEDGER_VERSIONS` para `(4..12)`, `_validate_schema`, `initialize(schema_version=4)`, `migrate_v12()`, `_check_v12_integrity` e `deep_check()`/`doctor` para suportar `v12`, preservando `Run.schema_version = 4` e `v1–v11`)
  - `udh/service.py` (expor exclusivamente `migrate(12)` recusando contexto legado, sem alterar `deliver_run`, `delivery_summary` nem contratos existentes)
- **Testes:**
  - `tests/test_export_delivery.py` (testes unitários, integração offline, verificação de `STALE`, coexistência `v12` com `ProtectedAppManager` e smoke standalone real fora do Harness)
- **Governança (no fechamento de T4, conforme `AGENTS.md`):**
  - `openspec/changes/execution-loop-and-protected-delivery/t4-export-and-modality-delivery.md`
  - `openspec/changes/execution-loop-and-protected-delivery/tasks.md`, `STATE.md`, `MEMORY.md`, `AGENTS.md`, `README.md`, `openspec/project.md` (quando afetados)
- **Intocados:** `bootstrap/slice1/`, selos `v1–v6`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `udh/domain.py`, `udh/ticket_store.py`, `udh/ticket_handoff.py`, `udh/ticket_acceptance.py`, `udh/ticket_contract.py`, `udh/plan_orchestrator.py`, `udh/execution_loop.py`, `udh/preview.py`, `udh/smoke.py`, `udh/runtime.py`, `udh/web.py`, `udh/web_ui.py`, `runtime/*`.

## Contrato e invariantes de T4

### 1. Migração opt-in `v11 → v12` e integridade (`udh/migrations.py`, `udh/store.py`, `udh/service.py`, `udh/protected_app.py`)

- **Compatibilidade e exigência de versão (`v11+` / `v12+`):**
  - Bancos `v1–v11` permanecem válidos sem migração implícita; downgrade é recusado; `CoreService.migrate(12)` recusa contexto administrativo legado (`AuthorizationError`).
  - `SQLiteStore._LEDGER_VERSIONS = (4, 5, 6, 7, 8, 9, 10, 11, 12)`; `initialize(schema_version=4)` e `deep_check()`/`doctor` validam integralmente `v12` mantendo `Run.schema_version = 4`.
  - `migrate_v12(store)` executa a cadeia completa de integridade (`check_integrity_v4`, `_check_managed_integrity(..., allow_started=True)`, `_check_contract_integrity`, `_check_acceptance_integrity`, `check_v10_integrity`, `check_v11_integrity` e `check_v12_integrity`).
  - `ProtectedAppStore._require_v11` valida via `version = self.store._validate_schema(connection)` exigindo `version >= 11` (recusando `v1–v10` com `PROTECTED_APP_SCHEMA_REQUIRED`).
  - `DeliveryModalityStore._require_v12` valida via `version = self.store._validate_schema(connection)` exigindo `version >= 12` (recusando `v1–v11` com `ExportDeliveryError(reason_code='DELIVERY_MODALITY_SCHEMA_REQUIRED')` sem migração implícita, e compatível com futuros schemas `v13+`).
  - **Preservação absoluta de `DONE` e Change 4:** nenhuma operação de T4 altera `runs`, `transitions`, `evidence_refs`, `CoreService.deliver_run` ou `CoreService.delivery_summary`.
- **Tabela `delivery_records` (registros separados de entrega por modalidade):**
  - `delivery_id TEXT PRIMARY KEY NOT NULL` (`typeof = 'text'`, `length = 36`, UUID canônico validado em Python e `check_v12_integrity`).
  - `run_id TEXT NOT NULL REFERENCES runs (id)` (`typeof = 'text'`; exige `run.state == 'DONE'` na gravação e em `check_v12_integrity`).
  - `modality TEXT NOT NULL CHECK (typeof(modality) = 'text' AND modality IN ('protected', 'exported'))`.
  - `target_environment TEXT NOT NULL` (`typeof = 'text'`, tamanho 1..128, começa em `[a-z0-9]`, apenas `[a-z0-9._-]`, `instr(target_environment, '..') = 0`).
  - `environment_fingerprint_sha256 TEXT NOT NULL` (`typeof = 'text'`, 64 hex minúsculos).
  - `artifact_digest TEXT NOT NULL` (`typeof = 'text'`, 64 hex minúsculos).
  - `stack_profile TEXT NOT NULL` (`typeof = 'text'`, tamanho 1..128, trimmed não vazio).
  - `stack_profile_sha256 TEXT NOT NULL` (`typeof = 'text'`, 64 hex minúsculos).
  - `status TEXT NOT NULL CHECK (typeof(status) = 'text' AND status IN ('DELIVERED', 'STALE'))`.
  - `harness_protection_applies INTEGER NOT NULL CHECK (typeof(harness_protection_applies) = 'integer' AND ((modality = 'protected' AND harness_protection_applies = 1) OR (modality = 'exported' AND harness_protection_applies = 0)))`.
  - `protected_app_id TEXT REFERENCES protected_apps (app_id)` (obrigatório e válido em `[a-z0-9][a-z0-9._-]{0,63}` sem `..` quando `modality = 'protected'`; `NULL` quando `modality = 'exported'`).
  - `bundle_sha256 TEXT` e `guide_sha256 TEXT` (64 hex minúsculos obrigatórios quando `modality = 'exported'`, ambos `NULL` quando `modality = 'protected'`).
  - `smoke_spec_sha256 TEXT NOT NULL` (`typeof = 'text'`, 64 hex minúsculos).
  - `smoke_evidence_sha256 TEXT NOT NULL` (`typeof = 'text'`, 64 hex minúsculos).
  - `smoke_summary_ref TEXT NOT NULL` (`typeof = 'text'`, tamanho 1..256, trimmed não vazio, `substr(smoke_summary_ref, 1, 9) = 'evidence/'`, `instr(smoke_summary_ref, '..') = 0`, `instr(smoke_summary_ref, char(92)) = 0`; formato estrito `evidence/<run_id>/<16hex>.json` validado na gravação e em `check_v12_integrity`).
  - `unverified_integrations_json TEXT NOT NULL CHECK (typeof(unverified_integrations_json) = 'text' AND json_valid(unverified_integrations_json) AND json_type(unverified_integrations_json) = 'array')`.
  - `stale_reason_code TEXT` (`NULL` quando `status = 'DELIVERED'`; `typeof = 'text'`, tamanho 1..64, começa em `[A-Z]`, apenas `[A-Z0-9_]` quando `status = 'STALE'`).
  - `stale_detail TEXT` (`NULL` quando `status = 'DELIVERED'`; `typeof = 'text'`, trimmed 1..512 quando `status = 'STALE'`).
  - `revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND ((status = 'DELIVERED' AND revision = 1) OR (status = 'STALE' AND revision = 2)))`.
  - `created_at TEXT NOT NULL` e `updated_at TEXT NOT NULL` (`typeof = 'text'` e `_UTC_FIELD`).
  - **Índices parciais de unicidade (enforced pelo SQLite e validados em `_EXPECTED_V12`):**
    - `CREATE UNIQUE INDEX "idx_delivery_records_active_exported_slot" ON "delivery_records" (run_id, target_environment) WHERE status = 'DELIVERED' AND modality = 'exported'`
    - `CREATE UNIQUE INDEX "idx_delivery_records_active_protected_app" ON "delivery_records" (protected_app_id, target_environment) WHERE status = 'DELIVERED' AND protected_app_id IS NOT NULL`
    - *Razão:* múltiplos aplicativos protegidos distintos (`app-a`, `app-b`) podem instalar o mesmo `run_id` entregue sem colisão entre si, enquanto cada `(protected_app_id, target_environment)` e cada `(run_id, 'exported', target_environment)` mantêm no máximo um registro `DELIVERED` ativo.
- **Tabela `delivery_record_events` (ledger append-only de auditoria e idempotência):**
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `delivery_id TEXT NOT NULL REFERENCES delivery_records (delivery_id)` (`typeof = 'text'`)
  - `revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision IN (1, 2))`
  - `operation TEXT NOT NULL CHECK (typeof(operation) = 'text' AND ((revision = 1 AND operation = 'RECORD_DELIVERED') OR (revision = 2 AND operation = 'MARK_STALE')))`
  - `request_id TEXT NOT NULL UNIQUE` (`typeof = 'text'` e `_V10_REQUEST_ID_CHECK`, trimmed não vazio)
  - `reason_code TEXT` (`NULL` em `RECORD_DELIVERED`; `typeof = 'text'`, 1..64, começa em `[A-Z]`, apenas `[A-Z0-9_]` em `MARK_STALE`)
  - `detail TEXT` (`NULL` em `RECORD_DELIVERED`; `typeof = 'text'`, trimmed 1..512 em `MARK_STALE`)
  - `created_at TEXT NOT NULL` (`typeof = 'text'` e `_UTC_FIELD`)
  - `UNIQUE (delivery_id, revision)`
- **Verificação profunda `check_v12_integrity(connection, store)`:**
  - Valida todas as linhas de `delivery_records` e `delivery_record_events`: `require_canonical_uuid(delivery_id)`, `run = store._load_v4(connection, run_id)` com `run.state == 'DONE'`, `require_sha256` em todos os digests, `require_timestamp` (RFC 3339 estrito), `smoke_summary_ref` casando exatamente `^evidence/<run_id>/[0-9a-f]{16}\.json$`, `unverified_integrations_json` como lista JSON de 0..32 textos trimmed não vazios (`<= 128` chars), `stale_reason_code`/`reason_code` casando `^[A-Z][A-Z0-9_]{0,63}$`, ausência de eventos órfãos e correspondência exata de revisões (`[1]` para `DELIVERED`, `[1, 2]` para `STALE`), `created_at == events[0]['created_at']`, `updated_at == events[-1]['created_at']` e `stale_reason_code`/`stale_detail` idênticos ao evento `MARK_STALE`.
  - Confirma que `STALE` é estritamente terminal (nunca reverte para `DELIVERED`; nova entrega exige novo `delivery_id` com nova evidência verificada).

### 2. Perfis de stack suportados, ambiente declarado e helpers canônicos (`B3.9`)

- **Catálogo determinístico (`SUPPORTED_EXPORT_STACK_PROFILES`):**
  - Inicialmente suporta exclusivamente `'python3-stdlib-web-v1'`, definindo:
    - `target_environment = 'linux-x86_64-python3-stdlib-offline'`
    - `os_name = 'linux'`, `arch = 'x86_64'`, `python_min_version = (3, 10)`
    - `requires_external_packages = False` (dependências externas / `provision` pertencem ao Change 7)
    - `default_unverified_integrations = ('wsl2', 'external_services_b3_5')`
- **Helpers públicos determinísticos (`udh/export_delivery.py`):**
  - `compute_stack_profile_sha256(stack_profile: str, *, modality: str) -> str`:
    - Para `modality == 'exported'`: exige `stack_profile in SUPPORTED_EXPORT_STACK_PROFILES` e calcula SHA-256 do JSON canônico da especificação do perfil no catálogo;
    - Para `modality == 'protected'`: calcula SHA-256 do JSON canônico `{"modality":"protected","stack_profile":<stack_profile>}`.
  - `compute_protected_environment_fingerprint_sha256(*, target_environment: str, image_digest: str, preview_bridge_sha256: str, policy_sha256: str) -> str`: SHA-256 do JSON canônico `{"image_digest":...,"policy_sha256":...,"preview_bridge_sha256":...,"target_environment":...}`.
  - `compute_exported_environment_fingerprint_sha256(*, target_environment: str, os_name: str, arch: str, python_minor: str) -> str`: SHA-256 do JSON canônico `{"arch":...,"os":...,"python_minor":...,"target_environment":...}`.
  - `normalize_unverified_integrations(extra: Sequence[str] | None = None, *, defaults: Sequence[str] = ('wsl2', 'external_services_b3_5')) -> tuple[str, ...]`: faz união obrigatória entre `defaults` e `extra` (ordenados e sem duplicatas, cada item texto trimmed não vazio `<= 128` chars, total `<= 32`), garantindo que o chamador pode declarar integrações adicionais não verificadas mas **nunca** suprimir `'wsl2'` ou `'external_services_b3_5'`.
- **Sonda de ambiente e falha fechada:**
  - Perfil ausente de `SUPPORTED_EXPORT_STACK_PROFILES` → `ExportDeliveryError(reason_code='UNSUPPORTED_EXPORT_STACK_PROFILE', category='POLICY_VIOLATION')` + cartão `ADR-025` (`allows_bypass=False`).
  - Sonda de ambiente injetável `env_probe()` retorna `{'os_name': ..., 'arch': ..., 'python_version': (major, minor), 'is_wsl2': bool}` (padrão lê `platform.system().lower()`, `platform.machine().lower()`, `sys.version_info[:2]` e detecção WSL2 de `/proc/version`, `/proc/sys/kernel/osrelease` e env `WSL_DISTRO_NAME`/`WSL_INTEROP`, igual a `udh/doctor.py`).
  - Normaliza `os_name`/`arch` para minúsculas (normalizando `'amd64' -> 'x86_64'` antes de calcular `environment_fingerprint_sha256`), rejeita `bool` em `python_version`, exige `os_name == 'linux'`, `arch == 'x86_64'`, `python_version >= (3, 10)` e `is_wsl2 is False`; qualquer divergência falha fechado com `ExportDeliveryError(reason_code='UNSUPPORTED_EXPORT_ENVIRONMENT', category='POLICY_VIOLATION')`.

### 3. Pacote exportável autocontido, guia prático (`ADR-028`/`B3.9`) e verificação física

- **Pré-condições obrigatórias antes de gerar pacote (fail-closed):**
  - `CoreService.delivery_summary(run_id, trust_store=trust_store)` deve retornar `delivery_stage == 'DELIVERED'`, `run_state == 'DONE'`, `artifact_intact is True`, `at_passed is True`, `smoke_passed is True`, `has_unknown_pendencies is False` e `current_artifact_digest == artifact_digest`.
  - `trust_store.verify_artifact(artifact_digest)` e `load_app_descriptor(artifact_dir)` (`app_type == 'web'`) devem passar.
  - **Proteção anti-injeção de shell/Markdown no descritor não confiável (`AGENTS.md` Regra 7):** todos os segmentos de caminho de `descriptor.entrypoint` e de cada item em `descriptor.docs_files` devem casar com `^[A-Za-z0-9._-]+$` (sem `.`, `..`, espaços, aspas ou metacaracteres shell/Markdown) e `descriptor.ready_path` deve casar com `^/[A-Za-z0-9._/~%-]*$` (sem `//`); desvios falham fechado com `ExportDeliveryError(reason_code='UNSAFE_EXPORT_DESCRIPTOR', category='POLICY_VIOLATION')`.
  - `smoke_checks` validados por `parse_trusted_smoke_checks(smoke_checks)` (`len >= 1`, sempre de fonte confiável — nunca de `udh_app.json`).
  - Destino `output_dir`: caminho não pode ser symlink, diretório pai (`output_dir.parent`) deve existir sem ser symlink, deve ser estritamente disjunto de `trust_store.root`, `store.path`, `protected_data_root` (quando informado) e caminhos proibidos do host (`/`, `/proc`, `/sys`, `/etc`, `/run/podman`, `/var/run/docker.sock`, ancestral de `$HOME`); `output_dir` **não pode pré-existir** (`EXPORT_TARGET_ALREADY_EXISTS`).
- **Lista unificada de arquivos/diretórios proibidos no pacote exportado (em qualquer profundidade, tanto na geração quanto em `verify_export_bundle`):**
  - `preview_bridge.py`, `at_runner.py`, `bridge.mjs`, `udh`, `udh.py`, `sitecustomize.py`, `sitecustomize`, `usercustomize.py`, `usercustomize`, `unittest.py`, `unittest`, `*.pth`, `__pycache__` (violação → `HARNESS_INFRA_LEAKED_INTO_EXPORT`).
- **Conteúdo determinístico do pacote (`<output_dir>`):**
  - `app/`: cópia física limpa (arquivos `0444`, diretórios `0755`) dos arquivos do artefato verificado, rejeitando qualquer item da lista proibida.
  - `GUIDE.md` (`0444`, distinto de `DOC-01`): gerado deterministicamente pelo Core contendo obrigatoriamente:
    1. Aviso explícito de segurança `B3.9` informando que **a proteção do Universal Dev Harness não se aplica fora do Harness** (sem contêiner `artifact-only`, sem `--network=none`, sem `--read-only`, sem proxy UDS);
    2. Ambiente testado (`target_environment`, OS, arquitetura, versão do Python), perfil de stack (`stack_profile`), `artifact_digest` e declaração explícita de alvos/integrações não verificados (`unverified_integrations`);
    3. Passo a passo prático de execução fora do Harness criando diretório de dados **fora** da árvore imutável do pacote (preservando a verificação posterior do bundle sem poluir `<output_dir>`):
       `mkdir -p ../app-data && HOST=127.0.0.1 PORT=8000 UDH_ARTIFACT_DIR="$(pwd)/app" UDH_DATA_DIR="$(pwd)/../app-data" python3 -I -B app/<entrypoint>`
    4. Como checar prontidão (`GET http://127.0.0.1:8000<ready_path>`), onde ficam os dados (`../app-data`), backup, reinício, atualização substituindo o pacote sem apagar `../app-data` e lista dos documentos originais do app (`descriptor.docs_files`).
  - `export_manifest.json` (`0444`): JSON canônico com `schema_version=1`, `modality='exported'`, `harness_protection_applies=False`, `security_notice`, `run_id`, `artifact_digest`, `stack_profile`, `stack_profile_sha256`, `target_environment`, `environment_tested`, `environment_fingerprint_sha256`, `unverified_integrations`, `app_entrypoint`, `ready_path`, `documented_command`, `guide_file='GUIDE.md'`, `guide_sha256`, `files` (mapa completo de `app/*` + `GUIDE.md` → SHA-256) e `bundle_sha256` (`sha256` do JSON canônico de `files`).
- **Verificação física anti-symlink e anti-TOCTOU (`verify_export_bundle(bundle_dir)`):**
  - Abre `bundle_dir` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (`root_fd`), valida `st_uid == os.getuid()`, lê `export_manifest.json` e todos os arquivos exclusivamente via `dir_fd` (`O_RDONLY | O_NOFOLLOW | O_NONBLOCK`) + `os.fstat(fd)` verificando `S_ISREG`, `st_nlink == 1`, `st_dev == root_stat.st_dev`, `st_uid == os.getuid()` e limite de leitura (`MAX_EXPORT_FILE_BYTES = 16 MiB`).
  - Travessia iterativa por `dir_fd` respeitando `MAX_EXPORT_SCAN_DEPTH = 64` e `MAX_EXPORT_SCAN_ENTRIES = 10_000`; rejeita symlinks, arquivos especiais (FIFO/socket/device), hardlinks (`st_nlink > 1`), diretórios vazios extras fora dos pais de `manifest['files']` e qualquer entrada da lista proibida acima.
  - Valida estritamente `type(manifest['schema_version']) is int and manifest['schema_version'] == 1`, `type(manifest['harness_protection_applies']) is bool and manifest['harness_protection_applies'] is False`, igualdade exata de arquivos + hashes + `bundle_sha256` + `guide_sha256`, e presença obrigatória do aviso de segurança e do comando documentado em `GUIDE.md`.

### 4. Smoke test standalone fora do Harness (`run_standalone_export_smoke`) e publicação atômica

- **Staging no mesmo filesystem e pré-checagem de `request_id` na `TrustStore`:**
  - Antes de criar staging ou lançar qualquer subprocesso, verifica: (1) replay idempotente / `ConflictError` por `request_id` em `delivery_record_events`; (2) que o arquivo de evidência `evidence/<run_id>/<sha256('export-smoke:' + request_id)[:16]>.json` **ainda não existe** na `TrustStore` (se já existir de uma tentativa de smoke falhada anterior, falha fechado com `ConflictError('EXPORT_SMOKE_REQUEST_ID_ALREADY_USED')`, evitando `TrustStoreError` cru).
  - Cria `<staged_dir>` dentro de `output_dir.parent` (`.udh-export-stage-<token>`, `0700`, mesmo filesystem de `<output_dir>` para garantir `os.rename` atômico sem `EXDEV`).
- **Execução real sem infraestrutura do Harness (`B3.9`):**
  - Executa diretamente sobre `<staged_dir>` após `verify_export_bundle(staged_dir)`.
  - Invoca exatamente `[python_bin, '-I', '-B', f'app/{descriptor.entrypoint}']` com `cwd=str(staged_dir)`, `start_new_session=True`, `stdin=subprocess.DEVNULL`, `stdout=subprocess.DEVNULL`, `stderr=subprocess.DEVNULL` (nunca `PIPE` sem dreno) e ambiente mínimo sanitizado contendo apenas `PATH='/usr/bin:/bin'`, `HOST='127.0.0.1'`, `PORT=str(ephemeral_port)`, `UDH_ARTIFACT_DIR=str(staged_dir / 'app')`, `UDH_DATA_DIR=str(temp_data_dir)`, `HOME=str(temp_data_dir)`, `TMPDIR=str(temp_data_dir)`, `PYTHONDONTWRITEBYTECODE='1'`, `PYTHONNOUSERSITE='1'` — **sem `PYTHONPATH` e sem `UDH_PREVIEW_MODE`**.
  - `temp_data_dir` é um diretório temporário `0700` criado **fora** de `<staged_dir>`.
  - Aloca porta TCP efêmera em `127.0.0.1` (com retry limitado se colidir na subida), aguarda abertura TCP verificando `proc.poll() is None`, e **verifica `proc.poll() is None` antes e depois de cada requisição HTTP** (`GET <ready_path>` e cada `SmokeCheck` via `http.client.HTTPConnection`, com timeout estrito e leitura limitada a `MAX_STANDALONE_RESPONSE_BYTES = 4 MiB`) e antes do encerramento final — impedindo falso `PASS` contra serviço alheio na porta.
  - Encerra o grupo de processos (`SIGTERM` → wait → `SIGKILL`). Se houver checks `after_restart=True`, inicia um **segundo subprocesso limpo** apontando para o **mesmo `temp_data_dir`**, valida prontidão + `post_restart` checks (com a mesma checagem de liveness) e encerra o grupo de processos.
  - Remove `temp_data_dir` em `finally` com remoção iterativa via `dir_fd`/`O_NOFOLLOW` resistente a subdiretórios `chmod 000` e sem jamais seguir symlinks.
- **Evidência na `TrustStore` e ordem atômica `SQLite → lstat → rename → commit`:**
  - Salva o relatório canônico `EXPORT_SMOKE_RESULT` (com `verdict`, `reason_code`, `run_id`, `artifact_digest`, `bundle_sha256`, `guide_sha256`, `stack_profile`, `stack_profile_sha256`, `target_environment`, `environment_fingerprint_sha256`, `smoke_spec_sha256`, `documented_command`, `preview_bridge_absent=True`, `restart_verified`, `steps`, `collected_at`) via `trust_store.save_evidence(run_id, f'export-smoke:{request_id}', report)` — **sem gravar em `evidence_refs` nem reabrir `run.state = 'DONE'`**.
  - **Se `verdict != 'PASS'`:** remove `<staged_dir>` integralmente e levanta `ExportDeliveryError(..., reason_code='EXPORT_SMOKE_FAILED', category='FUNCTIONAL_FAILURE')` + cartão `ADR-025` (`allows_bypass=False`), sem criar `<output_dir>` nem gravar `DELIVERED`.
  - **Se `verdict == 'PASS'`:** revalida `verify_export_bundle(staged_dir)`; em seguida, dentro de uma transação `BEGIN IMMEDIATE` no SQLite `v12`:
    1. Executa todas as validações de replay/`ConflictError`, supersessão de eventual registro `DELIVERED` anterior em `(run_id, 'exported', target_environment)` (se payload/digests diferirem → marca `STALE` com `SUPERSEDED_BY_NEW_DELIVERY` e `request_id = f'auto-stale:{old_id}:{new_id}'`; se idêntico com outro `request_id` → levanta `ConflictError('ACTIVE_DELIVERY_ALREADY_EXISTS')`) e `INSERT` de `delivery_records` (`DELIVERED`, `harness_protection_applies=0`) + `delivery_record_events` (`RECORD_DELIVERED`) **antes** de mover `<staged_dir>`;
    2. Abre `output_dir.parent` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (`parent_fd`), revalida via `os.lstat(dst_name, dir_fd=parent_fd)` que `<output_dir>` não existe (`EXPORT_TARGET_ALREADY_EXISTS`), e renomeia atomicamente `<staged_name>` → `<dst_name>` via `os.rename(staged_name, dst_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)`;
    3. Executa `connection.commit()`. Em caso de falha no `commit()`, desfaz `os.rename(dst_name, staged_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)` e limpa `<staged_dir>`.

### 5. Ciclo de vida das modalidades (`DeliveryModalityManager`) e marcação `STALE`

- **Construtor e hierarquia de exceções:**
  - `DeliveryModalityManager(*, core_service: CoreService, trust_store: TrustStore, protected_data_root: Path | str | None = None, env_probe: Callable[[], Mapping] | None = None, python_bin: str | None = None)`.
  - `class ExportDeliveryError(CoreError)`: carrega `.reason_code`, `.category` (`'POLICY_VIOLATION'` ou `'FUNCTIONAL_FAILURE'`) e `.explanation` (cartão estruturado `ADR-025` com 4 campos e `allows_bypass=False`).
  - `ConflictError` (`udh.transitions.ConflictError`): usado para replay divergente de `request_id`, revisão divergente em `mark_delivery_stale`, reuso de `request_id` de smoke falhado na `TrustStore` ou tentativa duplicada no mesmo slot ativo com novo `request_id`.
- **Matriz completa de replay idempotente por `request_id` (divergência → `ConflictError` sem mutar SQLite nem disco; replay de `RECORD_DELIVERED` após o registro ter virado `STALE` retorna o registro atual idempotentemente com `replayed=True` sem reverter `STALE`):**
  - `RECORD_DELIVERED` (`protected`): `(operation='RECORD_DELIVERED', modality='protected', protected_app_id, target_environment, unverified_integrations_json)`.
  - `RECORD_DELIVERED` (`exported`): `(operation='RECORD_DELIVERED', modality='exported', run_id, artifact_digest, stack_profile, stack_profile_sha256, target_environment, smoke_spec_sha256, unverified_integrations_json)`.
  - `MARK_STALE`: `(operation='MARK_STALE', delivery_id, expected_revision == 1, reason_code, detail)`.
- **Operações da fachada `DeliveryModalityManager`:**
  - `record_protected_delivery(app_id, *, request_id, target_environment='linux-x86_64-podman-rootless-offline', unverified_integrations=None) -> dict`:
    - Normaliza `unverified_integrations` via `normalize_unverified_integrations(unverified_integrations)`.
    - Verifica replay idempotente / `ConflictError` por `request_id` primeiro.
    - Valida que `protected_apps[app_id]` existe e está `('INSTALLED', 'PRESENT')`, que `delivery_summary(app.run_id)` está `DELIVERED` para `app.artifact_digest` e que `target_environment == summary['environment_verified']` (divergência → `UNSUPPORTED_PROTECTED_ENVIRONMENT`).
    - Revalida `trust_store.verify_artifact(app.artifact_digest)` conferindo `art_manifest['stack_profile'] == app.stack_profile`, e revalida fisicamente o relatório `SMOKE_RESULT` mais recente na `TrustStore` exigindo `smoke_spec_sha256` (64 hex), `image_digest` (`^sha256:[0-9a-f]{64}$`), `preview_bridge_sha256` (64 hex) e `policy_sha256` (64 hex) válidos (ausência/malformação → `SMOKE_EVIDENCE_INVALID`).
    - Calcula `stack_profile_sha256 = compute_stack_profile_sha256(app.stack_profile, modality='protected')` e `environment_fingerprint_sha256 = compute_protected_environment_fingerprint_sha256(...)`.
    - No slot ativo `(protected_app_id=app_id, target_environment)`: se já existir registro `DELIVERED` com o mesmo payload/digests (`run_id`, `artifact_digest`, `stack_profile`, `stack_profile_sha256`, `smoke_spec_sha256`, `smoke_evidence_sha256`, `environment_fingerprint_sha256`, `unverified_integrations_json`) sob outro `request_id` → levanta `ConflictError('ACTIVE_DELIVERY_ALREADY_EXISTS')`; se houver mudança relevante em qualquer um desses campos → marca o anterior `STALE` (`SUPERSEDED_BY_NEW_DELIVERY`, `request_id = f'auto-stale:{old_id}:{new_id}'`) e grava o novo `DELIVERED` (`harness_protection_applies=1`).
  - `export_and_verify_delivery(run_id, *, artifact_digest, output_dir, smoke_checks, request_id, unverified_integrations=None, ready_timeout=12.0, request_timeout=10.0) -> dict`:
    - Normaliza `unverified_integrations` via `normalize_unverified_integrations(unverified_integrations)`.
    - Verifica replay idempotente / `ConflictError` por `request_id` e ausência de colisão na `TrustStore` **antes** de criar arquivos ou rodar smoke.
    - Executa o pipeline completo das Seções 2–4 (validação `DELIVERED` + perfil suportado + ambiente não-WSL2 + descritor seguro anti-injeção + staging no parent + `GUIDE.md` + `export_manifest.json` + smoke standalone fora do Harness + evidência na `TrustStore` + transação `SQLite → lstat → rename → commit` + registro `DELIVERED` com `harness_protection_applies=0`).
  - `mark_delivery_stale(delivery_id, *, expected_revision=1, request_id, reason_code, detail) -> dict`:
    - Valida `delivery_id`, `expected_revision == 1`, `request_id`, `reason_code` (`^[A-Z][A-Z0-9_]{0,63}$`) e `detail` (trimmed 1..512).
    - Replay idempotente por `request_id`; exige registro `DELIVERED` (`revision == 1`); falha fechado se já `STALE` com outro `request_id` (`DELIVERY_ALREADY_STALE`) ou ausente (`DELIVERY_RECORD_NOT_FOUND`). Nunca reabre `run.state = 'DONE'`.
  - `reconcile_delivery_staleness(delivery_id, *, request_id, current_artifact_digest=None, current_stack_profile_sha256=None, current_smoke_spec_sha256=None, current_environment_fingerprint_sha256=None, export_bundle_dir=None) -> dict`:
    - Valida `delivery_id`, `request_id` e qualquer digest `current_*` fornecido (`INVALID_RECONCILE_DIGEST` se malformado).
    - Verifica replay por `request_id` primeiro: se já existir em `delivery_record_events`, exige `operation == 'MARK_STALE'` e mesmo `delivery_id` (caso contrário → `ConflictError`) e retorna `{**record, 'became_stale': False, 'already_stale': True, 'replayed': True}`.
    - Se `delivery_id` inexistente → `DELIVERY_RECORD_NOT_FOUND`.
    - Se já `STALE` (com novo `request_id`) → retorna `{**record, 'became_stale': False, 'already_stale': True, 'replayed': False}` sem mutar SQLite.
    - Se `DELIVERED`, avalia deterministicamente na ordem fixa:
      1. `ARTIFACT_INTEGRITY_FAILED`: `trust_store.verify_artifact(record.artifact_digest)` falha;
      2. `EVIDENCE_INTEGRITY_FAILED`: revalidação física de `smoke_summary_ref`/`smoke_evidence_sha256` na `TrustStore` falha ou metadados divergem;
      3. `PROTECTED_APP_STATE_CHANGED` (para `protected`): `protected_apps[protected_app_id]` ausente, fora de `('INSTALLED', 'PRESENT')` ou `app.run_id != record.run_id` quando `app.artifact_digest == record.artifact_digest` e `app.stack_profile == record.stack_profile`;
      4. `ARTIFACT_DIGEST_CHANGED`: `(modality == 'protected' and app.artifact_digest != record.artifact_digest)` ou `(current_artifact_digest is not None and current_artifact_digest != record.artifact_digest)`;
      5. `STACK_PROFILE_CHANGED`: `(modality == 'protected' and (app.stack_profile != record.stack_profile or compute_stack_profile_sha256(app.stack_profile, modality='protected') != record.stack_profile_sha256))` ou `(current_stack_profile_sha256 is not None and current_stack_profile_sha256 != record.stack_profile_sha256)`;
      6. `SMOKE_SPEC_CHANGED`: `current_smoke_spec_sha256 is not None and current_smoke_spec_sha256 != record.smoke_spec_sha256`;
      7. `TARGET_ENVIRONMENT_CHANGED`: `current_environment_fingerprint_sha256 is not None and current_environment_fingerprint_sha256 != record.environment_fingerprint_sha256`;
      8. `EXPORT_BUNDLE_INTEGRITY_FAILED` (para `exported` quando `export_bundle_dir` é informado): `verify_export_bundle(export_bundle_dir)` falha **ou** qualquer campo do manifesto (`bundle_sha256`, `guide_sha256`, `artifact_digest`, `run_id`, `stack_profile`, `stack_profile_sha256`, `target_environment`, `environment_fingerprint_sha256`) diverge da linha em `delivery_records`.
    - Se nenhum gatilho disparar → retorna `{**record, 'became_stale': False, 'already_stale': False, 'replayed': False}`; se algum disparar → transiciona atomicamente `DELIVERED → STALE` (`MARK_STALE`) e retorna `{**updated, 'became_stale': True, 'already_stale': False, 'replayed': False}` sem tocar em `runs`.
  - `get_delivery(delivery_id) -> dict | None`, `list_deliveries(*, run_id=None, modality=None, protected_app_id=None, status=None) -> list[dict]` (valida filtros fail-closed e ordena deterministicamente por `ORDER BY created_at, delivery_id`), `list_delivery_events(delivery_id) -> list[dict]`.

### Notas de implementação (R2/F-02)

- No `CHECK` SQL de `smoke_summary_ref` em `udh/migrations.py`, usar `instr(smoke_summary_ref, char(92)) = 0` em vez de literal `'\\'` para evitar ambiguidade de escape entre Python e SQLite.
- Em `env_probe`, normalizar `'amd64' -> 'x86_64'` antes de calcular `environment_fingerprint_sha256` para manter o digest canônico idêntico.
- Na detecção padrão de WSL2 em `udh/export_delivery.py`, inspecionar `/proc/version` (alinhado a `udh/doctor.py`) além de `/proc/sys/kernel/osrelease` e `WSL_DISTRO_NAME`/`WSL_INTEROP`.

## Critérios verificáveis (`C6-04`)

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-04a | Migração opt-in `v11 → v12` valida schema (`initialize(schema_version=4)`, `deep_check()`/`doctor` em `v12`), preserva `v1–v11`, recusa downgrade e contexto legado, mantém `ProtectedAppManager` totalmente funcional em `v12`, rejeita operações de modalidade em banco `v11` (`DELIVERY_MODALITY_SCHEMA_REQUIRED`), rejeita adulterações em `check_v12_integrity` (`run.state != 'DONE'`, `harness_protection_applies` invertido, `STALE` sem motivo, evento órfão, `smoke_summary_ref` inválido) e mantém `CoreService.deliver_run` / `delivery_summary` 100% preservados sem reabrir `DONE`. | `tests/test_export_delivery.py` |
| C6-04b | Exportação `B3.9` rejeita fail-closed perfil não suportado (`UNSUPPORTED_EXPORT_STACK_PROFILE`), ambiente divergente ou WSL2 (`UNSUPPORTED_EXPORT_ENVIRONMENT`), descritor com metacaracteres shell/Markdown (`UNSAFE_EXPORT_DESCRIPTOR`), run não-`DELIVERED`, destino pré-existente ou sobrepondo `TrustStore`/`store.path`/`protected_data_root`; gera pacote autocontido sem `preview_bridge.py`/`at_runner.py`/`udh`, com `GUIDE.md` contendo aviso de perda da proteção do Harness, ambiente testado, alvos não verificados (sem suprimir `wsl2`/`external_services_b3_5`) e comando criando `../app-data` fora do pacote; `verify_export_bundle` detecta adulteração de arquivo, symlink, hardlink, diretório extra e vazamento de `preview_bridge.py`. | `tests/test_export_delivery.py` |
| C6-04c | Smoke test standalone fora do Harness (`run_standalone_export_smoke`) executa realmente o comando documentado (`python3 -I -B`) sem `preview_bridge.py`, sem `PYTHONPATH`, sem `UDH_PREVIEW_MODE` e com `PATH` fixo, checa liveness do filho antes/após cada requisição, valida prontidão + `POST`/`GET` + reinício real preservando `temp_data_dir`, salva evidência `EXPORT_SMOKE_RESULT` verificável na `TrustStore`; quando o smoke falha, limpa staging, não cria `output_dir`, recusa `DELIVERED` com cartão `ADR-025` (`allows_bypass=False`) e rejeita reuso do `request_id` falho com `ConflictError`. | `tests/test_export_delivery.py` |
| C6-04d | Múltiplos apps protegidos sobre o mesmo `run_id` e entregas `protected` vs `exported` coexistem sem colisão no banco `v12` (`harness_protection_applies=True` vs `False`); duplicidade no mesmo slot ativo com novo `request_id` levanta `ConflictError`; replay idempotente (inclusive pós-`STALE`) vs `ConflictError` funciona para `RECORD_DELIVERED` e `MARK_STALE`; `reconcile_delivery_staleness` marca `STALE` diante de atualização de `ProtectedAppManager.update_app` para v2 (`ARTIFACT_DIGEST_CHANGED`), remoção do app protegido (`PROTECTED_APP_STATE_CHANGED`), mudança de `stack_profile_sha256`/`smoke_spec_sha256`/`environment_fingerprint_sha256` ou adulteração/substituição do pacote exportado (`EXPORT_BUNDLE_INTEGRITY_FAILED`), sem reabrir `run.state = 'DONE'` e mantendo `STALE` terminal. | `tests/test_export_delivery.py` |
