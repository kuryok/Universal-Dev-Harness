# Delta T2 — Fila Limitada de Jobs Assíncronos (`202 Accepted`) e Feed de Eventos (`C9-02`)

- **Estado:** Aprovado, implementado e verificado (`52bc9d1` + `aec4936`, `18/18` estrutura, `451/451` complementares `0` skips, R2/F-02 `PASS` `0/0/0`).
- **Branch dedicada:** `feat/change9-core-api-hardening-jobs-and-providers`
- **Base:** [proposta do Change 9](proposal.md), [lista de tarefas](tasks.md), T1 verificado em `fb20919`, [baseline normativo rastreado](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (`ADR-004`, `ADR-014`, `ADR-025`, `ADR-028`, `B1.3`, `B1.5`, `B1.7`, `B3.4`, `B3.6`, `DEF-04`), [governança do projeto](../../project.md) e [contrato estrutural](../../../docs/architecture/REPO-STRUCTURE.md).
- **Referências de código/contrato atuais:** [`udh/web/server.py`](../../../udh/web/server.py) e [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json).

---

## 1. Decisão arquitetural, recorte e arquivos permitidos

### 1.1 Decisão arquitetural

Adota-se um gerenciador de fila limitada em memória com pool reduzido de workers e ring-buffer monotônico de eventos no módulo `udh/web/jobs.py` (**100% Python 3 stdlib**: `threading`, `collections.deque`, `hashlib`, `json`, `copy`, `uuid`, `datetime`, `time`), integrado ao ciclo de vida de `GuidedWebServer` em [`udh/web/server.py`](../../../udh/web/server.py).

Justificativa técnica e aderência ao baseline:
1. **Zero dependências externas e zero alteração de schema SQLite (`v1–v13`):** jobs HTTP em voo e eventos de progresso do painel local são estado operacional efêmero de processo e **nunca substituem** a autoridade persistida no SQLite (`runs`, `transitions`, `evidence_refs`) ou na `TrustStore`.
2. **Compatibilidade estrita com `B1.7` e o servidor HTTP endurecido:** evita SSE (`EventSource`) e WebSocket, que quebrariam `X-UDH-Token` no browser ou prenderiam permanentemente os 32 slots do semáforo `MAX_CONCURRENT_REQUESTS` sob `SOCKET_TIMEOUT_SECONDS = 15.0` e `Connection: close`. O painel opera por envio `202 Accepted` + polling autenticado em `GET /api/jobs/{job_id}` e `GET /api/events?since_seq=<n>` via `fetch` com `X-UDH-Token`.
3. **Retrocompatibilidade garantida na API existente:** `POST /api/runs/{run_id}/verify`, `smoke` e `preview/start` preservam o comportamento síncrono `200 OK` quando `"async"` é omitido ou `false`, habilitando `202 Accepted` somente com `"async": true` ou via `POST /api/jobs` (enquanto `POST /api/doctor/conformance` já nasce `202 Accepted` por padrão).

### 1.2 Arquivos permitidos para implementação de T2

- **Novos:**
  - `udh/web/jobs.py` *(módulo `JobManager`, estados/tipos fechados, fila limitada, idempotência por `(kind, request_id)`, cancelamento cooperativo e ring-buffer monotônico de eventos)*
  - `tests/test_web_jobs.py` *(suíte focada unitária, concorrência determinística via `threading.Event`/barreiras sem `sleep`, cancelamento/limpeza, `GET /api/events`, rotas HTTP, segurança `B1.7` e higiene `DEF-04`)*
- **Modificados:**
  - [`udh/web/server.py`](../../../udh/web/server.py) *(integração do `JobManager` em `GuidedWebServer` e `stop()`, rotas `/api/jobs*`, `/api/events`, `/api/doctor/conformance`, opt-in `"async": true` em `verify`/`smoke`/`preview/start` e atualização de `API_ROUTE_SPECS`)*
  - [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) *(adição dos novos endpoints/schemas `202`/`503` e ajuste de `SmokeResponse.additionalProperties` para `false`, encerrando o único `MINOR` da revisão R2/F-02 de T1)*
  - [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py) *(extensão para validar paridade das 18 rotas / 20 operações e respostas ao vivo `202`/`200`/`404`/`409`/`503` contra o contrato OpenAPI)*
  - [`tests/test_guided_ui.py`](../../../tests/test_guided_ui.py) *(apenas adições de cobertura de retrocompatibilidade se necessário; proibido remover ou enfraquecer asserções existentes)*

### 1.3 Arquivos e fronteiras protegidas (PROIBIDO ALTERAR em T2)

- `bootstrap/slice1/**` e selos `v1–v6`;
- `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/core/store.py`, `udh/core/service.py`, `udh/core/transitions.py`, `udh/execution/doctor.py`, `udh/execution/executor.py`, `udh/delivery/smoke.py`, `udh/delivery/preview.py`, `udh/app.py`, `udh/web/ui.py`, `udh/web/__init__.py`, `udh/web/__main__.py`;
- `runtime/*.json` e os 4 arquivos baseline/históricos protegidos por SHA-256;
- `frontend/` (proibido criar nesta etapa; reservado ao futuro Change 10+ em worktree dedicada);
- Proibido usar cookie, query string `?token=`, `EventSource` ou WebSocket em `/api/*`.

---

## 2. Exceções, classificação de erros e higiene `ADR-025` / `DEF-04`

### 2.1 Exceções em `udh/web/jobs.py` (todas subclasses de `CoreError`)

| Exceção | Mapeamento HTTP em `_handle_ui` | `reason_code` | `category` (`ADR-025`) | Quando ocorre |
|---|---|---|---|---|
| `JobQueueFullError(CoreError)` | `503` | `JOB_QUEUE_FULL` | `FUNCTIONAL_FAILURE` | `active_count >= max_workers + max_queued` em nova submissão não-replay |
| `JobManagerClosedError(CoreError)` | `503` | `JOB_MANAGER_STOPPING` | `FUNCTIONAL_FAILURE` | Submissão após `JobManager.shutdown()` / `GuidedWebServer.stop()` |
| `JobNotFoundError(CoreError)` | `404` | `JOB_NOT_FOUND` | `FUNCTIONAL_FAILURE` | `job_id` canônico inexistente (ou já removido pela retenção FIFO de terminais) |
| `JobCancelledError(CoreError)` | *(uso interno de worker)* | — | — | Sinalização cooperativa capturada pelo worker para transição `RUNNING -> CANCELLED` |

> **Precedência em [`udh/web/server.py`](../../../udh/web/server.py)`._handle_ui`:** capturar `JobNotFoundError` (`404 JOB_NOT_FOUND`), `NotFoundError` (`404 RUN_NOT_FOUND`), `JobQueueFullError` (`503 JOB_QUEUE_FULL`) e `JobManagerClosedError` (`503 JOB_MANAGER_STOPPING`) **antes** de `CoreError` (`400 CORE_CONTRACT_ERROR`). `UUID` malformado/não canônico em `/api/jobs/{job_id}` continua levantando `CoreError` (`400 CORE_CONTRACT_ERROR`).

### 2.2 Classificação determinística de falhas dentro do worker

Quando `task_fn` falha durante a execução em background, `job['error']` recebe estritamente o envelope `ADR-025`:
`{'error': str, 'reason_code': str, 'explanation': explain_action_error(reason_code, message, category=category)}`:

1. `PreviewError` → `reason_code=exc.reason_code`, `category='POLICY_VIOLATION'`, mensagem sanitizada.
2. `NotFoundError` → `reason_code='RUN_NOT_FOUND'`, `category='FUNCTIONAL_FAILURE'`, mensagem sanitizada.
3. `ConflictError` → `reason_code='STATE_CONFLICT'`, `category='FUNCTIONAL_FAILURE'`, mensagem sanitizada.
4. `AuthorizationError` → `reason_code='AUTHORIZATION_DENIED'`, `category='POLICY_VIOLATION'`, mensagem sanitizada.
5. `(CoreError, TrustStoreError, RuntimeIsolationError)` → `reason_code='CORE_CONTRACT_ERROR'`, `category='FUNCTIONAL_FAILURE'`, mensagem sanitizada.
6. Qualquer outra `Exception` inesperada (`RuntimeError`, `OSError`, `ValueError`, `TypeError`, etc.) → **nunca** expor `str(exc)`, caminhos internos ou traceback; gravar mensagem fixa `'Falha interna ao executar o job no Core.'`, `reason_code='JOB_EXECUTION_ERROR'`, `category='FUNCTIONAL_FAILURE'`.

### 2.3 Higienização e sigilo (`DEF-04`)

- `_sanitize_error_text(text, *, redact_tokens=())`: remove caracteres de controle ASCII (`ord < 0x20`, exceto espaço `0x20`, e `0x7f`), substitui qualquer string não vazia configurada em `redact_tokens` (incluindo obrigatoriamente `GuidedWebServer.session_token`) por `'[REDACTED]'` e trunca para `<= 500` caracteres.
- Entradas `JobEvent` emitidas para `GET /api/events` **jamais** incluem `result` completo, `grant` ou `launch_url` de preview, traceback, mensagem bruta de exceção ou `session_token` — apenas campos de metadados e `summary` determinístico com template fixo.

---

## 3. Contrato técnico de `udh/web/jobs.py` (`JobManager`)

### 3.1 Constantes fechadas

- `VALID_JOB_STATES = ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')`
- `ACTIVE_JOB_STATES = frozenset({'QUEUED', 'RUNNING'})`
- `TERMINAL_JOB_STATES = frozenset({'SUCCEEDED', 'FAILED', 'CANCELLED'})`
- `VALID_JOB_KINDS = ('VERIFY_RUN', 'SMOKE_RUN', 'PREVIEW_START', 'DOCTOR_CONFORMANCE')`
- `VALID_EVENT_TYPES = ('JOB_QUEUED', 'JOB_STARTED', 'JOB_CANCEL_REQUESTED', 'JOB_SUCCEEDED', 'JOB_FAILED', 'JOB_CANCELLED')`

Transições permitidas exclusivamente:
- `QUEUED -> RUNNING`
- `QUEUED -> CANCELLED`
- `RUNNING -> SUCCEEDED`
- `RUNNING -> FAILED`
- `RUNNING -> CANCELLED`
Qualquer estado em `TERMINAL_JOB_STATES` é estritamente imutável.

### 3.2 Parâmetros do construtor e validação fail-closed

```python
JobManager(
    *,
    max_workers: int = 2,
    max_queued: int = 16,
    max_retained_jobs: int = 128,
    max_events: int = 1000,
    redact_tokens: Sequence[str] = (),
)
```

Todos os inteiros rejeitam `bool` (`type(v) is not int`) e limites inválidos com `CoreError`:
- `max_workers`: `1..8`
- `max_queued`: `1..128`
- `max_retained_jobs`: `1..500`
- `max_events`: `16..5000`
- `redact_tokens`: sequência válida de strings (`isinstance(t, str)`), ignorando vazias.

Assinaturas e concorrência de `JobManager`:
- `submit(*, kind: str, request_id: str, run_id: str | None = None, fingerprint_payload: dict, task_fn: Callable[[threading.Event], dict], on_cancel_cleanup: Callable[[dict], None] | None = None) -> dict`
- `get_job(job_id: str) -> dict` *(valida `require_canonical_uuid` → `CoreError` `400`; ausente → `JobNotFoundError` `404`)*
- `list_jobs(*, status: str | None = None, kind: str | None = None, run_id: str | None = None, limit: int = 50, offset: int = 0) -> dict` *(valida estritamente `type(limit) is int` em `1..200`, `type(offset) is int` em `>= 0`, filtros válidos → `CoreError`)*
- `cancel_job(job_id: str) -> dict`
- `list_events(*, since_seq: int = 0, limit: int = 100) -> dict` *(valida estritamente `type(since_seq) is int` `>= 0`, `type(limit) is int` em `1..500`)*
- `shutdown(timeout: float = 5.0) -> dict` *(suporta `__enter__`/`__exit__`)*

Invariante de capacidade ativa: `max_active = max_workers + max_queued`, onde `active_count = running_count + len(queue)`.
- Limitar `active_count < max_active` garante no máximo `max_workers` execuções simultâneas e no máximo `max_queued` itens aguardando vaga enquanto os workers estão ocupados, eliminando corrida de agendamento logo após submissão com `max_workers=1, max_queued=1`.
- Threads daemon `udh-job-worker-<n>` são iniciadas sob demanda (*lazy*) em `submit()`, nunca no `__init__`.
- **Execução fora do lock (`RLock`):** `task_fn(cancel_event)`, `on_cancel_cleanup(result)` e `thread.join(...)` no `shutdown()` executam obrigatoriamente **sem** segurar `self._lock`, impedindo deadlocks com leituras `GET /api/jobs*` / `GET /api/events` ou cancelamentos concorrentes.

### 3.3 Estrutura serializável de `Job` (`additionalProperties: false`)

Cada representação retornada é uma cópia profunda desacoplada (*deep copy* sob `threading.RLock`) contendo exatamente as 11 chaves (ordem determinística em `list_jobs` usa o contador interno não serializado `created_seq DESC`, que não integra o JSON público de `Job`):

| Campo | Tipo JSON | Regra |
|---|---|---|
| `job_id` | `string` | UUID v4 canônico |
| `kind` | `string` | Um de `VALID_JOB_KINDS` |
| `status` | `string` | Um de `VALID_JOB_STATES` |
| `request_id` | `string` | Texto não vazio (`<= 256` chars, sem `\r`, `\n`, `\x00`) |
| `run_id` | `string \| null` | UUID v4 canônico para `VERIFY_RUN`, `SMOKE_RUN`, `PREVIEW_START`; `null` para `DOCTOR_CONFORMANCE` |
| `cancel_requested` | `boolean` | `false` inicialmente; `true` após solicitação de cancelamento ou shutdown |
| `created_at` | `string` | Timestamp UTC RFC 3339 com microssegundos e sufixo `Z` |
| `started_at` | `string \| null` | Preenchido em `QUEUED -> RUNNING`; `null` se cancelado na fila |
| `finished_at` | `string \| null` | Preenchido ao atingir estado terminal |
| `result` | `object \| null` | Preenchido apenas em `SUCCEEDED` após validação estrita `json.dumps(result, allow_nan=False)` (se não for `dict` válido ou contiver `NaN`/`Infinity`, o job falha com `JOB_EXECUTION_ERROR`) |
| `error` | `object \| null` | Envelope `ADR-025` `{error, reason_code, explanation}` apenas em `FAILED` |

### 3.4 Idempotência em memória por `(kind, request_id)` e retenção FIFO

1. **Validação:** `request_id` exige texto não vazio (`require_text`), `len(request_id) <= 256` e ausência de `\r`, `\n`, `\x00` (`CoreError` → `400`).
2. **Fingerprint canônico SHA-256:** calculado sobre `json.dumps(..., sort_keys=True, separators=(',', ':'), ensure_ascii=False)` dos argumentos semânticos normalizados:
   - `VERIFY_RUN`: `{'kind': 'VERIFY_RUN', 'run_id': run_id, 'artifact_digest': artifact_digest, 'at_version': at_version}`
   - `SMOKE_RUN`: `{'kind': 'SMOKE_RUN', 'run_id': run_id, 'artifact_digest': artifact_digest}`
   - `PREVIEW_START`: `{'kind': 'PREVIEW_START', 'run_id': run_id, 'artifact_digest': artifact_digest, 'embed_mode': embed_mode}`
   - `DOCTOR_CONFORMANCE`: `{'kind': 'DOCTOR_CONFORMANCE', 'adapters': list(adapters), 'include_db': include_db}`
3. **Ordem de verificação em `submit()`:**
   - Se `self._closed` → `JobManagerClosedError` (`503 JOB_MANAGER_STOPPING`).
   - Busca `(kind, request_id)` no índice retido **antes** da checagem de capacidade da fila:
     - Mesmo fingerprint → replay idempotente devolvendo cópia profunda do job existente (`202 Accepted`), sem consumir slot adicional da fila.
     - Fingerprint divergente → `ConflictError` (`409 STATE_CONFLICT`).
   - Se `active_count >= max_workers + max_queued` → `JobQueueFullError` (`503 JOB_QUEUE_FULL`).
4. **Janela de retenção:** cobre todos os jobs ativos (`QUEUED`/`RUNNING`) mais até `max_retained_jobs` jobs terminais, com despejo FIFO apenas do job **terminal** mais antigo ao completar um novo job (jobs ativos **nunca** são despejados). A idempotência definitiva de evidências (`AT_RESULT`, `SMOKE_RESULT`) permanece garantida de forma permanente no SQLite v4.

### 3.5 Cancelamento cooperativo e garantia de zero contêineres órfãos

- `cancel_job(job_id)`:
  - `job_id` inválido/não canônico → `CoreError` (`400 CORE_CONTRACT_ERROR`); ausente → `JobNotFoundError` (`404 JOB_NOT_FOUND`).
  - Se `status in TERMINAL_JOB_STATES` → `ConflictError` (`409 STATE_CONFLICT`).
  - Se `status == 'QUEUED'` → remove da fila imediatamente, transiciona para `CANCELLED` (`cancel_requested=True`, `finished_at=now`), aplica retenção FIFO, emite `JOB_CANCELLED` e retorna cópia profunda (`200 OK`); a função da tarefa **nunca** é invocada.
  - Se `status == 'RUNNING'` → define `cancel_requested=True`, sinaliza `cancel_event.set()`, emite `JOB_CANCEL_REQUESTED` somente na primeira solicitação (chamadas repetidas enquanto `RUNNING` continuam idempotentes com `200 OK` sem duplicar eventos).
- **Regras no worker ao retornar ou falhar enquanto `cancel_event.is_set()`:**
  1. Antes de invocar `task_fn(cancel_event)`: se `cancel_event.is_set()` sob lock, transiciona imediatamente para `CANCELLED` (`JOB_CANCELLED`) sem executar `task_fn`.
  2. Se `task_fn` levantar `JobCancelledError`: transiciona para `CANCELLED` (`result=None`, `error=None`, emite `JOB_CANCELLED`).
  3. Se `task_fn` retornar normalmente enquanto `cancel_event.is_set()`:
     - Se houver callback explícito `on_cancel_cleanup(result)` (`PREVIEW_START` executa `preview_manager.stop_preview(result['preview_id'])`, ignorando `PreviewError` com `reason_code == 'PREVIEW_NOT_FOUND'`): executa o rollback fora do lock; se concluir sem erro, transiciona para `CANCELLED` (`result=None`, `error=None`, emite `JOB_CANCELLED`); se o rollback falhar inesperadamente, transiciona para `FAILED` (`JOB_CANCEL_CLEANUP_FAILED`, envelope `ADR-025` sanitizado, emite `JOB_FAILED`).
     - Se **não** houver rollback possível (`VERIFY_RUN`, `SMOKE_RUN`, `DOCTOR_CONFORMANCE`, cujos efeitos append-only em SQLite ou cache `conformance-*.json` da `TrustStore` já foram persistidos pelo Core): transiciona honestamente para `SUCCEEDED` preservando `cancel_requested=True` e o `result` real, emitindo `JOB_SUCCEEDED` (jamais ocultando estado já commitado no Core).
  4. Se `task_fn` levantar qualquer exceção **distinta** de `JobCancelledError` enquanto `cancel_event.is_set()`: aplica exatamente a classificação determinística da Seção 2.2 e transiciona para `FAILED` preservando `cancel_requested=True` e `error` sanitizado, emitindo `JOB_FAILED` (jamais mascarando falha real como `CANCELLED`).

### 3.6 Feed monotônico de eventos (`list_events`)

- Armazenado em `collections.deque(maxlen=max_events)`; `seq` inicia em `1` e incrementa `+1` a cada evento emitido sob o lock.
- Schema fechado de `JobEvent` (`additionalProperties: false`):
  `{'seq': int, 'event_type': str, 'created_at': str, 'job_id': str, 'job_kind': str, 'job_status': str, 'run_id': str | None, 'reason_code': str | None, 'summary': str}`.
- Paginação `list_events(*, since_seq: int = 0, limit: int = 100)`:
  - Filtra eventos com `event['seq'] > since_seq`, ordenados por `seq ASC`, retornando até `limit` itens.
  - `has_more = (número de eventos com seq > since_seq) > limit`.
  - `oldest_seq = buffer[0]['seq'] if buffer else None`.
  - Cálculo exato de `truncated`:
    - Buffer vazio: `truncated = (since_seq < latest_seq)` (sempre `False` quando `latest_seq == 0`).
    - Buffer não vazio: `truncated = (oldest_seq > 1 and since_seq < oldest_seq - 1)` *(garante que `since_seq == oldest_seq - 1` não marca perda, pois `oldest_seq` é o próximo item após `since_seq`)*.
  - Retorno: `{'events': [...], 'latest_seq': latest_seq, 'oldest_seq': oldest_seq, 'has_more': has_more, 'truncated': bool}`.

### 3.7 Encerramento limpo (`shutdown` e `GuidedWebServer.stop()`)

- `GuidedWebServer.__init__` recebe parâmetros opcionais retrocompatíveis `job_max_workers: int = 2`, `job_max_queued: int = 16`, `job_max_retained: int = 128`, `job_max_events: int = 1000` e expõe `self.job_manager = JobManager(..., redact_tokens=(self.session_token,))`.
- Ordem obrigatória em `GuidedWebServer.stop()`:
  1. Encerrar o servidor HTTP (`httpd.shutdown()`, `httpd.server_close()`, `thread.join(timeout=3.0)`) para cessar novas requisições.
  2. Dentro de `try ... finally: self.preview_manager.stop_all()`: chamar `self.job_manager.shutdown(timeout=5.0)`.
- `JobManager.shutdown(timeout: float = 5.0)` é idempotente: define `_closed = True`, cancela todos os jobs `QUEUED` (`JOB_CANCELLED`), sinaliza cancelamento para todos os jobs `RUNNING` (`JOB_CANCEL_REQUESTED` quando ainda não solicitado), notifica a condição de fila e aguarda as threads de worker iniciadas compartilhando um único `deadline = time.monotonic() + timeout` (retornando o resumo de limpeza sem lançar exceção em caso de thread ainda lenta).

---

## 4. Contrato HTTP (`B1.7`) e atualização OpenAPI 3.1

Todas as rotas `/api/*` novas e atualizadas aplicam integralmente: `Host == 127.0.0.1:<port>`, validação de `Origin` e `Sec-Fetch-Site`, cabeçalho obrigatório `X-UDH-Token` (401/403), `DUPLICATE_CHECK_HEADERS`, rejeição de `Transfer-Encoding`, `MAX_UI_BODY_BYTES = 256 KiB`, parser JSON estrito sem chaves duplicadas ou constantes não finitas (`400 INVALID_JSON`), validação estrita de query string (`400 INVALID_QUERY`) e `_ui_security_headers()`.

### 4.1 Opt-in `"async": true` nas rotas existentes (`verify`, `smoke`, `preview/start`)

- Campo opcional `"async": boolean` aceito no JSON dessas 3 rotas:
  - Ausente ou `false`: executa o fluxo síncrono exato de T1 (`200 OK`), mantendo 100% de retrocompatibilidade.
  - Valor diferente de `bool` estrito (incluindo `null`, `1`, `"true"`): lança `CoreError` (`400 CORE_CONTRACT_ERROR`).
  - `true`:
    1. Executa todas as pré-validações síncronas antes de enfileirar (`require_canonical_uuid`, `_resolve_artifact_digest`, `at_version` / `trusted_smoke_checks` / `embed_mode` em `('tab', 'iframe')`, e `request_id` obrigatório em texto não vazio — inclusive em `preview/start` quando `async=true`, preservando opcionalidade no modo síncrono).
    2. Encaminha para o mesmo helper interno usado por `POST /api/jobs` (compartilhando fingerprint e tabela de idempotência `(kind, request_id)`).
    3. Responde **`202 Accepted`** com `{'job': <Job>}`.

### 4.2 Novos endpoints de API (`/api/jobs*`, `/api/events`, `/api/doctor/conformance`)

| Rota | Método | Query / Corpo permitido | Resposta de sucesso | Principais erros |
|---|---|---|---|---|
| `/api/doctor/conformance` | `POST` | Query vazia. Corpo JSON com chaves fechadas `{'request_id', 'adapter', 'include_db'}`: `request_id` obrigatório (`<=256` chars); `adapter` em `('pi', 'opencode', 'all')` padrão `'all'`; `include_db` booleano estrito padrão `true`. | `202 Accepted` `{job}` (resultado ao concluir: `{raw, health}`, idêntico a `GET /api/doctor`) | `400` (`INVALID_JSON`, `INVALID_QUERY`, `CORE_CONTRACT_ERROR`), `405`, `409`, `503` (`JOB_QUEUE_FULL` / `JOB_MANAGER_STOPPING`) |
| `/api/jobs` | `POST` | Query vazia. Corpo JSON com chaves fechadas `{'kind', 'request_id', 'run_id', 'payload'}`: `kind` em `VALID_JOB_KINDS`; `run_id` obrigatório para `VERIFY_RUN`/`SMOKE_RUN`/`PREVIEW_START` e proibido (omitido ou `null`) para `DOCTOR_CONFORMANCE`; `payload` objeto JSON (`dict`) opcional (padrão `{}`; `"payload": null` ou não-objeto → `400 CORE_CONTRACT_ERROR`) com chaves fechadas por `kind` abaixo. | `202 Accepted` `{job}` | `400`, `404` (`RUN_NOT_FOUND`), `405`, `409`, `503` |
| `/api/jobs` | `GET` | Query fechada `{'status', 'kind', 'run_id', 'limit', 'offset'}`: `status` em `VALID_JOB_STATES`, `kind` em `VALID_JOB_KINDS`, `run_id` UUID canônico (se inválido, converte `CoreError` de `require_canonical_uuid` para `400 INVALID_QUERY`), `limit` inteiro `1..200` (padrão `50`, máx. 3 dígitos), `offset` inteiro `0..2^63-1` (padrão `0`, máx. 19 dígitos). Ordenação `created_seq DESC`. | `200 OK` `{jobs, total, limit, offset, has_more}` | `400` (`INVALID_QUERY`), `405` |
| `/api/jobs/{job_id}` | `GET` | Path `^/api/jobs/([0-9a-f-]{36})$`, query vazia. | `200 OK` `{job}` | `400` (`CORE_CONTRACT_ERROR` se UUID não canônico), `404` (`JOB_NOT_FOUND` ou `NOT_FOUND` se path não casar), `405` |
| `/api/jobs/{job_id}/cancel` | `POST` | Path `^/api/jobs/([0-9a-f-]{36})/cancel$`, query vazia, corpo vazio ou `{}` (chaves extras rejeitadas). | `200 OK` `{job}` | `400`, `404` (`JOB_NOT_FOUND`), `405`, `409` (`STATE_CONFLICT` se terminal) |
| `/api/events` | `GET` | Query fechada `{'since_seq', 'limit'}`: `since_seq` inteiro `0..2^63-1` (padrão `0`, máx. 19 dígitos), `limit` inteiro `1..500` (padrão `100`, máx. 3 dígitos). | `200 OK` `{events, latest_seq, oldest_seq, has_more, truncated}` | `400` (`INVALID_QUERY`), `405` |

**Contrato fechado de `payload` por `kind` em `POST /api/jobs` (chaves extras, `request_id`/`run_id`/`async` dentro de `payload` ou `"payload": null` retornam `400 CORE_CONTRACT_ERROR`):**
- `VERIFY_RUN`: chaves permitidas `{'artifact_digest', 'at_version'}` (`string | null` opcionais; seguem exatamente a resolução e validação de `POST /api/runs/{run_id}/verify`, usando `default_at_version` do servidor quando `at_version` for omitido ou `null`).
- `SMOKE_RUN`: chave permitida `{'artifact_digest'}` (`string | null` opcional; exige `self.app.trusted_smoke_checks` configurado).
- `PREVIEW_START`: chaves permitidas `{'artifact_digest', 'embed_mode'}` (`artifact_digest` `string | null` opcional; `embed_mode` em `('tab', 'iframe')`, padrão `'tab'` quando omitido).
- `DOCTOR_CONFORMANCE`: chaves permitidas `{'adapter', 'include_db'}` (`adapter` em `('pi', 'opencode', 'all')`, padrão `'all'`; `include_db` booleano estrito, padrão `true`), normalizando `'adapter'` para `adapters` (`('pi',)`, `('opencode',)` ou `('pi', 'opencode')`) exatamente pelo mesmo normalizador e fingerprint de `POST /api/doctor/conformance`.

> **Nota para `PREVIEW_START`:** no resultado de um job `PREVIEW_START` concluído (`job['status'] == 'SUCCEEDED'`), o campo `result` contém todas as chaves do preview iniciado acrescidas de `launch_url` (`http://p-<24hex>.localhost:<port>/_udh_preview_auth?grant=<grant>`), idêntico ao retorno síncrono `200 OK`. Em caso de falha de pré-validação de `payload` em `POST /api/jobs` ou chaves desconhecidas no corpo de `/api/doctor/conformance`, `/api/jobs` ou `/api/jobs/{id}/cancel`, rejeitar fail-closed com `400 CORE_CONTRACT_ERROR`.

### 4.3 Atualização de `API_ROUTE_SPECS` e `contracts/udh-api.openapi.json`

- `API_ROUTE_SPECS` passa de 13 paths / 14 operações para **18 paths / 20 operações**, mantendo paridade exata 1:1 com [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) verificada por [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py).
- Atualizar os schemas de requisição `VerifyRunRequest`, `SmokeRunRequest` e `PreviewStartRequest` no OpenAPI para declarar `"async": {"type": "boolean", "default": false}` (e `"request_id"` opcional em `PreviewStartRequest`).
- As rotas `/api/runs/{run_id}/verify`, `/api/runs/{run_id}/smoke` e `/api/runs/{run_id}/preview/start` passam a declarar resposta `202` (`JobResponse`) além de `200` (`VerifyResponse`/`SmokeResponse`/`PreviewStartResponse`).
- Nas 5 rotas de submissão assíncrona (`/api/jobs` `POST`, `/api/doctor/conformance` `POST` e `/api/runs/{run_id}/verify|smoke|preview/start` `POST`), declarar componente dedicado `JobServiceUnavailable` em `503` (contendo `application/json` com `ErrorEnvelope` e `text/plain` com `string`), preservando `ServiceUnavailable` (`text/plain`) inalterado nas demais rotas síncronas (inclusive para compatibilidade com [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py)).
- `SmokeResponse` é ajustado para `"additionalProperties": false`, sanando o único achado `MINOR` da revisão R2/F-02 de T1.

---

## 5. Critérios verificáveis e plano de testes (`C9-02`)

| Item | Comportamento observável | Evidência esperada |
|---|---|---|
| `T2.1` | `JobManager` limitado: rejeita parâmetros inválidos/booleans no construtor, limita concorrência em `<= max_workers`, retorna `503 JOB_QUEUE_FULL` ao exceder `max_workers + max_queued`, despeja apenas terminais mais antigos em FIFO mantendo ativos intactos, valida `result` JSON estrito (sem `NaN`/`Infinity`) e sanitiza erros inesperados/tokens (`DEF-04`). | `tests/test_web_jobs.py` |
| `T2.2` | Idempotência `(kind, request_id)`: reenvio idêntico devolve job existente mesmo com fila cheia sem consumir vaga; reenvio com payload divergente retorna `409 STATE_CONFLICT`; mesma chave compartilhada entre `/api/runs/{id}/verify` (`"async": true`) e `POST /api/jobs`. | `tests/test_web_jobs.py` |
| `T2.3` | Cancelamento cooperativo e shutdown limpo: job `QUEUED` cancelado transiciona a `CANCELLED` sem executar tarefa; job `RUNNING` de `PREVIEW_START` cancelado aciona rollback `stop_preview` com zero sessões vazadas e termina `CANCELLED`; `VERIFY_RUN` já concluindo após cancelamento preserva `SUCCEEDED` com `cancel_requested=true`; cancelar job terminal retorna `409 STATE_CONFLICT`; `GuidedWebServer.stop()` encerra workers/previews e futuras submissões recebem `503 JOB_MANAGER_STOPPING`. | `tests/test_web_jobs.py` |
| `T2.4` | Feed monotônico `GET /api/events?since_seq=N&limit=M`: sequência crescente contínua sem saltos, paginação `has_more`, cálculo exato de `truncated` (`since_seq < oldest_seq - 1` vs `since_seq == oldest_seq - 1`), validação estrita de dígitos/bounds `400 INVALID_QUERY` e zero vazamento de segredos/`grant`/tracebacks nos eventos. | `tests/test_web_jobs.py` |
| `T2.5` | Endpoints HTTP & retrocompatibilidade: `POST /api/doctor/conformance` (`202`, `pi`/`opencode`/`all`, rejeição de `adapter` inválido), `"async": true` opt-in vs síncrono padrão `200`, `"async"` não-booleano `400`, `request_id` obrigatório em `preview/start` somente quando `async=true`, `GET /api/jobs` com filtros/paginação/bounds, `GET /api/jobs/{id}` (`404 JOB_NOT_FOUND` vs `400 CORE_CONTRACT_ERROR`), além de checagens `B1.7` (`Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`, JSON sem chaves duplicadas) nas novas rotas. | `tests/test_web_jobs.py`, `tests/test_guided_ui.py` |
| `T2.6` | Contrato OpenAPI 3.1: paridade exata das 18 rotas / 20 operações, validação ao vivo de respostas `202`/`200`/`404`/`409`/`503` (incluindo `Job`, `JobListResponse`, `EventFeedResponse`) e `SmokeResponse.additionalProperties == false`. | `tests/test_openapi_contract.py` |

---

## 6. Sequência de verificação ao implementar T2 (após aprovação)

1. Confirmar ausência de alteração nos arquivos protegidos (`git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py runtime` vazio).
2. Executar guarda estrutural (`PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure`) e testes focados (`tests.test_web_jobs`, `tests.test_openapi_contract`, `tests.test_web_api_hardening`, `tests.test_guided_ui`).
3. Executar a suíte complementar completa com `0` skips (`TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=... UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test`).
4. Submeter o candidato isolado de código/contrato/teste a revisão independente R2/F-02 (`PASS`).
5. Sincronizar documentos ativos (`STATE.md`, `MEMORY.md`, `README.md`, `AGENTS.md`, `openspec/project.md`, `proposal.md`, `tasks.md` e tabela de `udh/web/` em `docs/architecture/REPO-STRUCTURE.md`), mantendo os tetos estritos de linhas/palavras.
