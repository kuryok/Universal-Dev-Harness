# UDH — Contrato de API do Frontend (`FRONTEND-API-CONTRACT.md`)

> **Atualização OpenAPI 1.2.0 e FE-28 (integrado em `main` local) — 29/12/2026:** `main` local expõe [OpenAPI 1.2.0](../../contracts/udh-api.openapi.json) (`91` rotas / `98` operações), adicionando `GET /api/models?provider=...` (7 provedores), `POST /api/settings/providers/{provider_id}/oauth/start`, `GET /api/settings/providers/{provider_id}/oauth/{session_id}`, orçamento pago em `PUT /api/settings/providers/{provider_id}` e o callback top-level fora de `/api/*` (`GET /auth/openrouter/callback/{state}`). Integrado em `main` local por fast-forward após Portão 2 (`1557a1a` → `e032d82`, sem push), o candidato `b2f4126` ([frontend-provider-settings-v1](../../openspec/changes/frontend-provider-settings-v1/proposal.md)) cobre as `98/98` operações no cliente `frontend/src/api` e no painel `ProviderSettings` com `X-UDH-Token` apenas na mesma origem, validação estrita de `https://openrouter.ai/auth`, abertura manual em nova aba (`noopener`/`noreferrer`) e polling seguro; verificado com gates completos, Firefox ESR offline no Core real e R2/F-02 `PASS` ([resumo](../../openspec/changes/frontend-provider-settings-v1/verification-summary.json)).

> **Atualização de governança — 14/12/2026:** o [Change 11](../../openspec/changes/frontend-guided-shell-v1/proposal.md) implementou a T1: saúde do ambiente, lista paginada e detalhe de execuções, por três GETs aprovados. Stack e versões da T1 estão aprovadas no seu delta; bibliotecas e superfícies adicionais desta análise continuam propostas. Portão 2 aprovado e integração/publicação em main comprovadas em 14/12/2026 após gates atuais e revisão independente PASS. Estado operacional em [STATE](../../STATE.md); evidências atuais e ferramentas no [change de engenharia](../../openspec/changes/frontend-engineering-environment/proposal.md). As análises e contagens históricas abaixo não são inventário atual nem requisitos adicionais.


> **Natureza deste documento:** Especificação auditada dos contratos HTTP existentes no servidor loopback do Universal Dev Harness (`udh/web/server.py`, auditoria original no commit `01e912393c306e4a5d368040b5792959acbcf1ef` e reconciliada em `08/12/2026` contra `main` `95e4a24`: `e2e-integration-fixes` `b5446b9`, Fases A/B `bfd6f0f`/`c8ef041`, Gateway/OpenCode `5b95425` e Change 9 [`core-api-hardening-jobs-and-providers`](../../openspec/changes/core-api-hardening-jobs-and-providers/proposal.md)), separada rigorosamente em **Contratos Existentes**, **Contratos Parcialmente Implementados** e **Contratos Propostos (sujeitos à aprovação humana e especificação OpenSpec)**. Nenhum endpoint novo foi implementado nesta tarefa.

---

> **Contrato vigente T6:** [OpenAPI 1.0.0](../../contracts/udh-api.openapi.json), 85 rotas / 92 operações, candidato `bbee896` no Change 10 integrado em main (`e654da2`), Portão 2 aprovado e integração comprovada em 12/12/2026. Seções 1–3 preservam detalhes e achados da auditoria original; números de linha e limitações ali descritas não substituem o contrato vigente. Change 9 corrigiu start com TrustStore, doctor com db_path e leitura de run ausente, além de acrescentar jobs 202, eventos e cofre de provedores. Change 10 acrescentou promoção, evidências, descoberta, planos, apps e entregas. T1 implementada no Change 11; consultar a atualização de governança acima.

## 1. Arquitetura HTTP, Transporte, Segurança e Concorrência (Verificados em `udh/web/server.py`)

### 1.1 Modelo de Servidor e Limites Operacionais
- **Implementação:** `_HardenedThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer)` (`udh/web/server.py:61-97`), `protocol_version = 'HTTP/1.1'` (`udh/web/server.py:113`), bind exclusivo em loopback `127.0.0.1:<port>` (`udh/web/server.py:725`).
- **Conexões simultâneas:** semáforo não bloqueante `MAX_CONCURRENT_REQUESTS = 32` (`udh/web/server.py:44,68,72`). Ao atingir o teto, responde imediatamente `503 Service Unavailable` (`text/plain`, `Limite de conexoes ativo.\n`) e encerra o socket.
- **Timeout de socket:** `SOCKET_TIMEOUT_SECONDS = 15.0` (`udh/web/server.py:43,93`) aplicado em cada thread de requisição.
- **Persistência de conexão:** `self.close_connection = True` (`udh/web/server.py:237`) e cabeçalho `Connection: close` em todas as respostas (sem `keep-alive`).
- **Limites de corpo:** `MAX_UI_BODY_BYTES = 256 * 1024` (`256 KiB`, `udh/web/server.py:41`) para `/api/*`; `MAX_PREVIEW_BODY_BYTES = 4 * 1024 * 1024` (`4 MiB`, `udh/web/server.py:42`) para proxy de preview. Acima do limite retorna `413 PAYLOAD_TOO_LARGE`.
- **Framing estrito:** `Transfer-Encoding` é **rejeitado globalmente** em `_dispatch` e `_read_body` com `400 TRANSFER_ENCODING_DENIED` (`udh/web/server.py:201-204,245-247`). `OPTIONS` retorna `405 METHOD_NOT_ALLOWED` (`udh/web/server.py:289-291`). Cabeçalhos críticos duplicados (`Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`, `Content-Length`, `Transfer-Encoding` — `DUPLICATE_CHECK_HEADERS`, `udh/web/server.py:45-52`) são rejeitados (`421 INVALID_HOST` para `Host` ausente/duplicado; `400 DUPLICATE_<HEADER>` para demais).

### 1.2 Multiplexação por `Host` e Proteção contra DNS Rebinding (`B1.7`, `B3.6`)
- **`Host: 127.0.0.1:<port>`:** roteado para `_handle_ui()` (`udh/web/server.py:250-253`).
- **`Host: p-<24hex>.localhost:<port>`** (`PREVIEW_HOST_RE`, `udh/delivery/preview.py:24`): roteado para `_handle_preview()` se houver sessão ativa; caso contrário retorna `421 Misdirected Request` (`udh/web/server.py:255-275`).
- **Qualquer outro `Host`:** `421 INVALID_HOST` (`udh/web/server.py:277`).

### 1.3 Autenticação, Origem e Cabeçalhos de Segurança
1. **UI (`127.0.0.1:<port>`):**
   - **Bootstrap do token:** `GuidedWebServer.entry_url` gera `http://127.0.0.1:<port>/#token=<64hex>` (`udh/web/server.py:723,763`). O cliente lê `#token=` do fragmento, guarda **apenas em memória JS** e limpa a URL via `window.history.replaceState` (`udh/web/ui.py:293-303`). **Proibido** usar `cookie`, `localStorage`, `sessionStorage` ou query string.
   - **Autorização em `/api/*`:** cabeçalho obrigatório `X-UDH-Token` comparado em tempo constante (`hmac.compare_digest`, `udh/web/server.py:325-331`). Ausente → `401 TOKEN_REQUIRED`; inválido → `403 TOKEN_INVALID`.
   - **Validação de origem (`B1.7(a)`):** se `Origin` estiver presente, deve coincidir exatamente com `http://127.0.0.1:<port>`, senão `403 ORIGIN_DENIED` (`udh/web/server.py:280-284`). Se `Sec-Fetch-Site` estiver presente: mutações (`POST/PUT/PATCH/DELETE`) exigem `same-origin`; `GET/HEAD` aceitam `same-origin` ou `none`; caso contrário `403 CROSS_SITE_DENIED` (`udh/web/server.py:314-322`).
   - **Cabeçalhos de resposta da UI (`_ui_security_headers`, `udh/web/server.py:123-143`):**
     - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src http://*.localhost:<port>`
     - `Cross-Origin-Resource-Policy: same-origin`
     - `X-Content-Type-Options: nosniff`
     - `Referrer-Policy: no-referrer`
     - `Cache-Control: no-store`
     - `Connection: close`
2. **Preview (`p-<24hex>.localhost:<port>`):**
   - **Bloqueio de vazamento do token da UI (`B1.7(d)`):** qualquer requisição contendo cabeçalho `X-UDH-Token` ou o valor de `session_token` em qualquer cabeçalho recebe `403 UI_TOKEN_FORBIDDEN_IN_PREVIEW` (`udh/web/server.py:581-588`).
   - **Grant one-time → Cookie host-only:** `GET /_udh_preview_auth?grant=<grant>` consome o grant (`DEFAULT_GRANT_TTL_SECONDS = 60`, `udh/delivery/preview.py:35`), grava `Set-Cookie: _udh_preview_session=<token>; Path=/; HttpOnly; SameSite=Lax` (**sem** atributo `Domain=`) e redireciona `303 See Other` → `/` (`udh/web/server.py:591-624`).
   - **Requisições autenticadas no preview:** validam `_udh_preview_session`, exigem `Origin == http://p-<id>.localhost:<port>` e `Sec-Fetch-Site == same-origin` em métodos mutantes, removem cabeçalhos proibidos e endurecem a resposta via `harden_preview_response` (`udh/delivery/preview.py:567-631`).

### 1.4 Concorrência, Idempotência e Envelope Padrão de Erro
- **Controle otimista de concorrência:** ações de transição (`start`, `block`, `unblock`, `deliver`) exigem `expected_revision` (inteiro exato). Divergência retorna `409 STATE_CONFLICT`.
- **Idempotência:** mutações de ledger exigem `request_id` (string não vazia). Reenvio com o mesmo `request_id` e payload equivalente retorna replay idempotente; mesmo `request_id` com payload divergente retorna `409 STATE_CONFLICT`.
- **JSON estrito:** `strict_json_loads` (`udh/core/domain.py:66-74`) rejeita `NaN`, `Infinity` e `-Infinity` (a rejeição estrita de chaves duplicadas em corpos JSON HTTP entra na borda de `udh/web/server.py` no Change 9 T1, preservando `udh/core/domain.py`).
- **Envelope de erro da API UI (`_send_ui_error`, `udh/web/server.py:177-192`):**
```json
{
  "error": "Mensagem legível do erro",
  "reason_code": "CODIGO_MAIUSCULO",
  "explanation": {
    "category": "POLICY_VIOLATION | FUNCTIONAL_FAILURE | ...",
    "category_label": "Rótulo em pt-BR",
    "reason_code": "CODIGO_MAIUSCULO",
    "severity": "error | warning | info",
    "what_happened": "...",
    "why_it_matters": "...",
    "what_was_verified": "...",
    "safe_next_action": "..."
  }
}
```
- **Mapeamento de exceções em `_handle_ui` (`udh/web/server.py:333-342`):**
  - `PreviewError` → `exc.status_code` (`400/403/404/405/413/421/502/504`), `exc.reason_code`, `category='POLICY_VIOLATION'`
  - `ConflictError` → `409`, `STATE_CONFLICT`, `category='FUNCTIONAL_FAILURE'`
  - `AuthorizationError` → `403`, `AUTHORIZATION_DENIED`, `category='POLICY_VIOLATION'`
  - `CoreError | TrustStoreError | RuntimeIsolationError` → `400`, `CORE_CONTRACT_ERROR`, `category='FUNCTIONAL_FAILURE'`

---

## 2. Seção A — Contratos HTTP Existentes (Verificados no Código)

### A.1 Rotas Estáticas da UI (`Host: 127.0.0.1:<port>`, sem `X-UDH-Token`)

| Rota | Métodos | Resposta | Fonte |
|---|---|---|---|
| `/` | `GET`, `HEAD` | `200 OK`, `text/html; charset=utf-8` (`INDEX_HTML`) + cabeçalhos UI | `udh/web/server.py:294-300` |
| `/assets/app.css` | `GET`, `HEAD` | `200 OK`, `text/css; charset=utf-8` (`APP_CSS`) + cabeçalhos UI | `udh/web/server.py:301-303` |
| `/assets/app.js` | `GET`, `HEAD` | `200 OK`, `application/javascript; charset=utf-8` (`APP_JS`) + cabeçalhos UI | `udh/web/server.py:304-306` |

### A.2 Endpoints Existentes da API (`/api/*`, requerem `X-UDH-Token`)

#### 1. `GET /api/overview` (`udh/web/server.py:374-404`)
- **Natureza:** Síncrona, somente leitura.
- **Query/Body:** nenhum.
- **Resposta `200 OK`:**
```json
{
  "health": {
    "overall_status": "READY | READY_WITH_LIMITS | NOT_READY",
    "overall_label": "string",
    "summary_card": { "...": "4 campos ADR-025" },
    "checks": [ { "id": "string", "status": "string", "summary": "string", "details": {} } ]
  },
  "counts": { "PENDING": 0, "IN_PROGRESS": 0, "BLOCKED": 0, "DONE": 0 },
  "runs": [
    {
      "run_id": "uuid-v4",
      "spec_id": "string",
      "spec_version": "string",
      "ticket_id": "string | null",
      "mode": "FAST | STANDARD | DEEP | null",
      "state": "PENDING | IN_PROGRESS | BLOCKED | DONE",
      "revision": 0,
      "created_at": "RFC3339-UTC"
    }
  ],
  "has_default_at": true,
  "has_trusted_smoke_checks": true
}
```
- **Erros:** `401`, `403`, `405`. *(Observação: no Windows nativo falha por `import pwd` em `udh/execution/doctor.py:7` salvo `doctor_env_probes` com mock.)*

#### 2. `POST /api/runs` (`udh/web/server.py:406-421`)
- **Natureza:** Síncrona, transacional (idempotente por `request_id`).
- **Payload JSON:** `{ "spec_id": "str (obrig.)", "spec_version": "str (obrig.)", "request_id": "str (obrig.)", "ticket_id": "str | null (opc.)", "mode": "FAST|STANDARD|DEEP | null (opc.)" }`.
- **Resposta `201 Created`:** `{ "run": <Run.to_dict()> }` (`udh/core/domain.py:505-523`).
- **Erros:** `400` (`INVALID_JSON`, `CORE_CONTRACT_ERROR`), `401`, `403`, `405`, `409` (`STATE_CONFLICT`), `413`.

#### 3. `GET /api/runs/{run_id}` (`RUN_DETAIL_RE = ^/api/runs/([0-9a-f-]{36})$`, `udh/web/server.py:54,423-438`)
- **Natureza:** Síncrona, somente leitura (`O(1)` no SQLite + verificação de arquivos de evidência na `TrustStore`).
- **Resposta `200 OK`:**
```json
{
  "run": { "...": "Run.to_dict(): inclui events[], evidence_refs[], checkpoints[], has_passing_evidence, has_unknown_pendencies" },
  "delivery": {
    "run_id": "uuid-v4",
    "run_state": "PENDING | IN_PROGRESS | BLOCKED | DONE",
    "run_revision": 1,
    "delivery_stage": "PENDING | IMPLEMENTED | TESTED | ACCEPTED | DELIVERED",
    "current_artifact_digest": "64-hex | null",
    "artifact_intact": true,
    "latest_promotion_evidence_id": "uuid | null",
    "latest_at": "object | null",
    "latest_smoke": "object | null",
    "at_passed": true,
    "smoke_passed": false,
    "has_stale_evidences": false,
    "has_unknown_pendencies": false,
    "can_deliver": false,
    "environment_verified": "linux-x86_64-podman-rootless-offline",
    "delivery_mode": "preview-protected-demo",
    "unverified_targets": ["wsl2", "external_services_b3_5"]
  },
  "block_explanation": "ADR-025 card | null",
  "delivery_explanation": "ADR-025 card | null",
  "previews": [ { "preview_id": "24-hex", "run_id": "uuid", "artifact_digest": "64-hex", "hostname": "p-<24hex>.localhost", "embed_mode": "tab|iframe", "expires_at": "RFC3339", "running": true } ]
}
```
- **Erros:** `400` (UUID inválido ou run não encontrado → `CoreError`), `401`, `403`, `405`. *(Nota: run inexistente retorna `400 CORE_CONTRACT_ERROR`, não `404`!)*

#### 4. `POST /api/runs/{run_id}/start` (`RUN_ACTION_RE`, `udh/web/server.py:451-458`)
- **Payload JSON:** `{ "expected_revision": 0, "request_id": "str" }`.
- **Resposta `200 OK`:** resultado da transição `START_RUN` (`Transition.to_dict()` + `schema_version: 4`: `sequence`, `run_id`, `revision`, `operation`, `kind`, `from_state`, `to_state`, `request_id`, `created_at`, `actor_route`).
- **Erros:** `400`, `401`, `403`, `405`, `409` (`STATE_CONFLICT` — **sempre falha com `409` para runs gerenciados `v6+`**, ver Seção B).

#### 5. `POST /api/runs/{run_id}/block` (`udh/web/server.py:459-470`)
- **Payload JSON:** `{ "expected_revision": 1, "request_id": "str", "reason": "str (obrig.)", "category": "VALID_BLOCK_CATEGORIES (default: ADMIN_PAUSE)", "reason_code": "str (default: USER_PAUSED)", "next_action": "str (default: 'Revise o motivo e retome quando pronto.')" }`.
- **Resposta `200 OK`:** resultado da transição `BLOCK_RUN` (`to_state: 'BLOCKED'`).
- **Erros:** `400`, `401`, `403`, `405`, `409`.

#### 6. `POST /api/runs/{run_id}/unblock` (`udh/web/server.py:471-479`)
- **Payload JSON:** `{ "expected_revision": 2, "request_id": "str", "reason": "str (obrig.)" }`.
- **Resposta `200 OK`:** resultado da transição `UNBLOCK_RUN` (`Transition.to_dict()` + `schema_version: 4`, sempre `to_state: 'PENDING'`, mesmo quando bloqueado a partir de `IN_PROGRESS` — `udh/core/store.py:793-798`).
- **Erros:** `400`, `401`, `403`, `405`, `409`.

#### 7. `POST /api/runs/{run_id}/verify` (`udh/web/server.py:480-494`)
- **Natureza:** **Síncrona e bloqueante** (executa contêiner Podman `artifact` completo na thread HTTP antes de responder!).
- **Payload JSON:** `{ "request_id": "str (obrig.)", "artifact_digest": "64-hex (opc., resolve do delivery_summary se omitido)", "at_version": "sha256:<64-hex> (opc., usa default_at_version do servidor)" }`.
- **Resposta `200 OK`:** retorno de `TrustedExecutor.verify_run` (`run_id`, `artifact_digest`, `at_version`, `report`, `evidence`, `container_outcome`, `cleanup_verified`).
- **Erros:** `400` (`at_version` ausente/inválido, `RuntimeIsolationError`, `TrustStoreError`), `401`, `403`, `405`, `409` (sem artefato promovido).

#### 8. `POST /api/runs/{run_id}/smoke` (`udh/web/server.py:495-507`)
- **Natureza:** **Síncrona e bloqueante** (sobe contêiner `artifact`, executa checks, reinicia contêiner e repete checks na thread HTTP!).
- **Payload JSON:** `{ "request_id": "str (obrig.)", "artifact_digest": "64-hex (opc.)" }`.
- **Pré-condição adicional:** `GuidedWebServer` deve ter sido instanciado com `trusted_smoke_checks` não vazio; caso contrário `400 SMOKE_SPEC_UNCONFIGURED`.
- **Resposta `200 OK`:** retorno de `SmokeRunner.run_smoke` (`run_id`, `artifact_digest`, `smoke_spec_sha256`, `report`, `evidence`).
- **Erros:** `400`, `401`, `403`, `405`, `409`.

#### 9. `POST /api/runs/{run_id}/deliver` (`udh/web/server.py:508-516`)
- **Natureza:** Síncrona, transacional (`CoreService.deliver_run`).
- **Payload JSON:** `{ "expected_revision": 1, "request_id": "str" }`.
- **Pré-condições:** `run.state == 'IN_PROGRESS'`, zero pendências `UNKNOWN`, `AT_RESULT=PASS` e `SMOKE_RESULT=PASS` íntegros no mesmo `artifact_digest`.
- **Resposta `200 OK`:** `{ "completion": <dict COMPLETE_RUN>, "delivery": <delivery_summary atualizado com delivery_stage='DELIVERED'> }`.
- **Erros:** `400`, `401`, `403`, `405`, `409` (`DELIVERY_PRECONDITION_FAILED` / `STATE_CONFLICT`).

#### 10. `POST /api/runs/{run_id}/preview/start` (`udh/web/server.py:517-529`)
- **Natureza:** **Síncrona e bloqueante** até `preview.sock` ficar pronto (`ready_timeout=12.0s`).
- **Payload JSON:** `{ "embed_mode": "tab | iframe (default: tab)", "artifact_digest": "64-hex (opc.)" }`.
- **Resposta `200 OK`:** `{ "preview_id": "24-hex", "run_id": "uuid", "artifact_digest": "64-hex", "hostname": "p-<24hex>.localhost", "embed_mode": "tab|iframe", "grant": "<token-one-time>", "grant_ttl_seconds": 60, "expires_at": "RFC3339", "data_label": "dados de demonstração efêmeros (/tmp)", "launch_url": "http://p-<24hex>.localhost:<port>/_udh_preview_auth?grant=<grant>" }`.
- **Erros:** `400`, `401`, `403`, `405`, `409`, `502/504` (`PreviewError`).

#### 11. `POST /api/previews/{preview_id}/grant` (`PREVIEW_ACTION_RE = ^/api/previews/([0-9a-f]{24})/(grant|stop)$`, `udh/web/server.py:58,531-545`)
- **Payload JSON:** `{}` (objeto vazio aceito).
- **Resposta `200 OK`:** novo `grant` one-time (`TTL 60s`), `hostname`, `embed_mode`, `launch_url`.
- **Erros:** `401`, `403`, `404` (`PREVIEW_NOT_FOUND`), `405`.

#### 12. `POST /api/previews/{preview_id}/stop` (`udh/web/server.py:546-549`)
- **Payload JSON:** `{}` (objeto vazio aceito).
- **Resposta `200 OK`:** `{ "preview_id": "24-hex", "stopped": true, "cleanup_verified": true }`.
- **Erros:** `401`, `403`, `404` (`PREVIEW_NOT_FOUND`), `405`.

### A.3 Rotas Existentes no Host de Preview (`Host: p-<24hex>.localhost:<port>`)

| Rota | Métodos | Auth | Comportamento | Fonte |
|---|---|---|---|---|
| `/_udh_preview_auth?grant=<token>` | `GET` | Grant one-time (`60s`) | Consome grant, define cookie host-only `_udh_preview_session` (`HttpOnly; SameSite=Lax`), responde `303 See Other` → `/` | `udh/web/server.py:591-624` |
| `/*` | `GET`, `HEAD`, `POST`, `PUT`, `PATCH`, `DELETE` | Cookie `_udh_preview_session` + `Origin`/`Sec-Fetch-Site` em mutações | Encaminha ao app isolado sobre `/preview-ipc/preview.sock` (anti-TOCTOU + `SO_PEERCRED` + `ns/net`) e endurece cabeçalhos/CSP/redirects | `udh/web/server.py:626-676`, `udh/delivery/preview.py:567-631,862-897` |

---

## 3. Seção B — Contratos Parcialmente Implementados ou com Quebras Detectadas

| Contrato / Endpoint | Estado Real | Defeito ou Incompletude Verificada no Código |
|---|---|---|
| `POST /api/runs/{id}/start` | **Quebrado para runs gerenciados (`v6+`)** | `udh/web/server.py:452-456` não passa `trust_store=self.app.trust_store` para `core_service.start(...)`; `SQLiteStore.start_v4` (`udh/core/store.py:695-701`) rejeita runs gerenciados com `ConflictError` (`409`). |
| `GET /api/overview` | **Parcial / Não portátil em Windows** | (1) Chama `core_service.doctor(store_dir=...)` sem `db_path` (omite `deep_check`) e sem `--conformance`; (2) `list_runs(limit=100)` sem paginação, ordenação customizada ou filtro; (3) `udh/execution/doctor.py:7` faz `import pwd`, quebrando em Windows nativo. |
| `GET /api/runs/{id}` | **Parcial** | (1) Run inexistente retorna `400 CORE_CONTRACT_ERROR` em vez de `404`; (2) `delivery` usa campos literais fixos (`udh/core/service.py:291-293`), desconectados de `delivery_records` (`v12`); (3) `evidence_refs` traz metadados mas não há rota para baixar/ler o conteúdo JSON da evidência. |
| `POST /api/runs/{id}/verify` e `/smoke` | **Parcial (bloqueante + pré-condição externa)** | (1) Executam Podman sincronamente dentro da thread HTTP, competindo com `SOCKET_TIMEOUT_SECONDS=15.0` e sem progresso; (2) Não existe endpoint HTTP para `promote_run_artifact`, obrigando promoção fora da UI; *(Item 3 anterior **RESOLVIDO em `b5446b9`**: `SmokeRunner.run_smoke` agora grava `environment_verified` de forma fail-closed em `udh/delivery/smoke.py:371-377`).* |
| `POST /api/runs/{id}/deliver` | **Parcial (apenas fluxo v4)** | Aciona `CoreService.deliver_run` (Change 4); **não** integra `ProtectedAppManager` (`v11`) nem `DeliveryModalityManager` (`v12` `protected`/`exported`/`STALE`). Além disso, `Policy v2` (`udh/core/policy.py:161-162`) retorna `DENY` para `DELIVER_ARTIFACT` — **decisão aprovada do Change 9: preservar `udh/core/policy.py` intocada** para não alterar `policy_v2_sha256()` (evitando `STALE` na conformance `B1.5`); o gate de entrega segue em `CoreService.delivery_summary()['can_deliver']` + `deliver_run()`. |
| `python3 -m udh.web` (`main`) | **Parcial (schema v4 fixo)** | `udh/web/server.py:807` inicializa banco novo apenas com `schema_version=4` e não expõe CLI flags para configurar `default_at_version` ou `trusted_smoke_checks` (somente via construtor Python `GuidedWebServer(...)`!). |
| `DiscoveryFlow` (serviço interno `v9`) | **RESOLVIDO em `b5446b9` (`v9–v13`)** | Anteriormente exigia `schema == 9` estrito; desde `b5446b9` (`udh/discovery/discovery_flow.py:176`), valida `schema < 9`, compatível com bancos `v9–v13` *(permanece sem exposição HTTP)*. |

---

## 4. Seção C — Exposição HTTP das capacidades do backend

No Change 10 integrado em main (`e654da2`), as rotas de planos, contratos, DAG, orquestração e revisão da T3 estão no candidato `8cfd4b5`. O contrato aplicável é o [OpenAPI 1.0.0](../../contracts/udh-api.openapi.json), com as decisões operacionais do [delta T3](../../openspec/changes/http-api-full-backend-exposure/t3-plans-orchestration-and-review.md). Para `PLAN_RUN_NEXT`, use um novo `request_id` em cada passo desejado. A deduplicação só vale enquanto o job estiver retido na instância atual.

> **Status:** T1–T6 estão verificadas e fechadas no Change 10 integrado em main (`e654da2`); T4 em `db7d761` (código `07920f7` + re-pin OCI aprovado). FE-11–FE-21 estão expostas conforme os deltas aprovados; FE-23–FE-27 continuam fora de escopo. O contrato OpenAPI e os deltas definem o recorte vigente; este catálogo não aprova requisitos. Todas as rotas mantêm obrigatoriamente `Host` loopback, `Origin`/`Sec-Fetch-Site`, `X-UDH-Token`, JSON estrito, idempotência via `request_id` e autoridade exclusiva do Core.

### C.1 Exposição HTTP de capacidades existentes no backend

| Domínio | Endpoints Implementados (T1–T6) | Serviço / Função Existente no Backend | Pré-condições / Notas |
|---|---|---|---|
| **Ciclo de vida & Checkpoints** | `GET /api/runs` (filtros `state`, `spec_id`, `ticket_id`, `offset`, `limit`), `POST /api/runs/{id}/complete`, `POST /api/runs/{id}/checkpoints`, `POST /api/runs/{id}/promote`, `GET /api/runs/{id}/policy?action=...`, `GET /api/runs/{id}/evidence/{evidence_id}` | `CoreService.list_runs`, `complete`, `record_checkpoint`, `promote_run_artifact`, `policy`, `TrustStore.read_evidence` | Start com TrustStore e 404 RUN_NOT_FOUND corrigidos no Change 9; paths/queries exatos no OpenAPI. |
| **Diagnóstico & Runtime** | `GET /api/doctor` (`?include_db=true`), `POST /api/doctor/conformance` (`{adapter: "pi"\|"opencode"\|"all"}`), `GET /api/adapters`, `GET /api/models/free` | `CoreService.doctor`, `select_conformant_adapter`, `TrustStore.load_conformance`, `list_opencode_zen_free_models` | Conformance já opera em modo assíncrono (202 + job). |
| **Descoberta (`DISC-01`)** | `GET /api/discovery/sessions` *(listagem implementada)*, `POST /api/discovery/sessions`, `GET /api/discovery/sessions/{id}`, `POST /api/discovery/sessions/{id}/discover`, `POST .../answers`, `POST .../confirm`, `POST .../draft`, `POST .../approve`, `POST .../handoff` | `CoreService.discovery_flow` → `DiscoveryFlow.*` (`udh/discovery/discovery_flow.py`) | Compatibilidade `v9–v13` já resolvida em `b5446b9` (`schema < 9`); discover/draft já usam jobs assíncronos mediados pelo Gateway. |
| **OpenSpec & Aprovação** | `POST /api/specs/validate`, `POST /api/plans/approve-input` | `validate_spec_snapshot` (`udh/discovery/spec_handoff.py`), `CoreService.approve_ticket_input` | Retorna `spec_sha256`, lista de arquivos e revisão aprovada; sem escrita direta no `specs/` pelo frontend. |
| **Planos, Tickets, DAG & F-05** | `GET /api/plans` *(listagem implementada)*, `GET /api/plans/{change_id}`, `GET /api/plans/{change_id}/head`, `GET /api/plans/{change_id}/snapshot`, `POST /api/plans/{change_id}/materialize`, `POST /api/plans/{change_id}/reconcile`, `POST /api/plans/{change_id}/run-next` (`202`), `POST /api/plans/{change_id}/tickets/{ticket_id}/runs`, `POST /api/runs/{id}/contract`, `GET /api/runs/{id}/contract`, `GET /api/runs/{id}/attempts`, `GET /api/runs/{id}/handoff-context` | `CoreService.*ticket*`, `plan_execution_snapshot`, `PlanOrchestrator.run_next` | `run-next` dispara job assíncrono no Core; DAG retornado pronto para visualização (nós, arestas, status de cada ticket e integração `F-05`). |
| **Revisão Independente `F-02` & Aceite** | `POST /api/runs/{id}/reviews`, `POST /api/runs/{id}/accept`, `POST /api/runs/{id}/review-context` | `CoreService.record_managed_ticket_review`, `accept_managed_ticket`, `review_reference_context` | Mantém regra `F-02`: ator revisor estritamente distinto do implementador; contexto `docs/`+skills marcado `untrusted`. |
| **Protected Apps (`B3.8`, `v11`)** | `GET /api/protected-apps`, `GET /api/protected-apps/{app_id}`, `GET /api/protected-apps/{app_id}/events`, `POST /api/protected-apps` (`install`), `POST .../update`, `POST .../start`, `POST .../stop`, `POST .../restart`, `POST .../remove`, `POST .../reinstall`, `POST .../purge-confirmation`, `POST .../purge-data` | `ProtectedAppManager.*` (`udh/delivery/protected_app.py`) | `purge-data` exige fluxo em 2 etapas com `confirmation_sha256`; T4 acrescenta `POST .../access-grant` e proxy `a-<24hex>.localhost`; abrir `access_url` em janela própria. Sem iframe. Grants de uso único (60 s), cookies host-only (600 s), revogados por transições e shutdown. |
| **Exportação & Modalidades (`B3.9`, `v12`)** | `GET /api/deliveries`, `GET /api/deliveries/{delivery_id}`, `GET /api/deliveries/{delivery_id}/events`, `POST /api/runs/{id}/deliveries/protected`, `POST /api/runs/{id}/deliveries/export` (`202`), `POST /api/deliveries/{delivery_id}/mark-stale`, `POST /api/deliveries/{delivery_id}/reconcile-staleness` | `DeliveryModalityManager.*` (`udh/delivery/export_delivery.py`) | `environment_verified` no `SmokeRunner` já resolvido em `b5446b9`; T4 acrescenta `GET /api/deliveries/{delivery_id}/guide`: UTF-8 íntegro até 1 MiB, `trust_level: untrusted`, sem caminhos absolutos. Exportação usa job `EXPORT_DELIVERY` e smoke checks do operador. |
| **Dependências & Provision (`v13`)** | `GET /api/runs/{id}/dependencies`, `POST /api/runs/{id}/dependencies/contract`, `POST /api/runs/{id}/dependencies/script-approvals`, `POST /api/runs/{id}/dependencies/prepare` (`202`), `POST .../build` (`202`), `POST .../run-artifact` (`202`), `POST .../reconcile` | `CoreService.*dependency*` (`udh/dependencies/dependency_workflow.py`) | Respeitar `expose_package_list` (`False` em `beginner`, `True` em `advanced`); bloquear aprovação de script em modo iniciante (`B2.5`). |
| **Docs (`DOC-01/02`) & Skills (`SKILL-01/02`)** | `GET /api/docs`, `POST /api/docs/read`, `POST /api/docs/read-batch`, `GET /api/skills?phase=...&stack_profile=...`, `GET /api/skills/{skill_id}` | `list_project_docs`, `read_project_doc`, `read_project_docs_batch`, `select_skills`, `load_skill` | Respostas preservam obrigatoriamente `trust_boundary: {trust_level: "untrusted", ...}` e `sha256`. |

Jobs/eventos (FE-22) e provedores (FE-28) já estão implementados no Change 9: GET/POST `/api/jobs`, detalhe/cancelamento, GET `/api/events`, GET `/api/settings/providers`, PUT/DELETE de provedor e POST de teste. Polling disponível; SSE não implementado. Cofre fora do workspace/Git/SQLite. Veja o OpenAPI para schemas e as rotas exatas.

### C.2 Propostas que Exigem NOVAS Capacidades no Backend

| Domínio | Endpoints Implementados (T1–T6) | Nova Capacidade Necessária no Core |
|---|---|---|
| **Projetos & Workspaces** | `GET /api/projects`, `POST /api/projects`, `GET /api/projects/{id}`, `POST /api/projects/{id}/select` | Nova tabela/serviço de registro de projetos associando `project_id`, diretório de workspace, `git_dir` externo, `db_path` e `trust_store`. |
| **Explorador & Editor de Arquivos** | `GET /api/workspace/tree`, `GET /api/workspace/file?path=...`, `PUT /api/workspace/file` *(opcional, sob política de edição humana)*, `GET /api/workspace/search` | Leitura segura sob `workspace` (mesmo padrão anti-symlink/traversal de `project_docs.py`), ETag/SHA-256 contra conflito de edição, bloqueio de `.git`/segredos/arquivos binários grandes. |
| **Git, Branches & Worktrees** | `GET /api/git/status`, `GET /api/git/log`, `GET /api/git/diff?base=...&head=...`, `GET /api/git/branches`, `GET /api/git/worktrees` | Serviços somente leitura sobre `git_dir` externo (`--git-dir`, sem hooks, sem rede) e, futuramente, operações controladas de branch/worktree se aprovadas. |
| **Documentos OpenSpec (Leitura/Revisão)** | `GET /api/openspec/changes`, `GET /api/openspec/changes/{id}/files`, `GET /api/openspec/changes/{id}/file?path=...`, `POST /api/openspec/changes/{id}/change-requests` (`UX-02`) | Listagem/leitura segura de `openspec/` + registro estruturado de pedidos de alteração (`UX-02`) vinculados a revisão de escopo. |
| **Conversação Contextual com Agentes** | `POST /api/chat/sessions`, `GET /api/chat/sessions/{id}`, `POST /api/chat/sessions/{id}/messages` (`202` + stream/polling de resposta) | Novo protocolo de chat contextual no Core mediado pelo `InferenceGateway`, explicitamente consultivo (nunca executa transições ou comandos sem autorização do Core). |

---

## 5. Avaliação Técnica: OpenAPI 3.1 sem Dependências no Core

A regra inviolável do UDH determina que `udh/` contém **exclusivamente arquivos `.py` 100% biblioteca padrão Python**. Portanto, não se pode adicionar `pydantic`, `fastapi`, `openapi-core` ou `pyyaml` ao Core.

| Aspecto | Avaliação |
|---|---|
| **Viabilidade de OpenAPI 3.1** | **Implementado como artefato de contrato fora de `udh/`** (`contracts/udh-api.openapi.json` em JSON puro — pasta `contracts/` reservada em `REPO-STRUCTURE.md`, legível nativamente por Python `json` sem precisar de parser YAML!). |
| **Fonte de verdade & Drift** | Como o Core usa `BaseHTTPRequestHandler`, o risco principal é drift entre `udh/web/server.py` e o documento OpenAPI. Mitigação sem dependências no Core: (1) manter o teste unitário stdlib já implementado em `tests/test_openapi_contract.py` que compara rotas/regexes/exemplos reais de `GuidedWebServer` contra `contracts/udh-api.openapi.json`; (2) no futuro pipeline do frontend (Node/TypeScript), gerar tipos TypeScript (`openapi-typescript`), validadores `Zod` e handlers `MSW` a partir desse mesmo `contracts/udh-api.openapi.json`. |
| **Estado (Change 9 T1)** | **OpenAPI 3.1 em formato JSON** implementado no Change 9, congelado em 1.0.0 pela T6, versionado em `contracts/udh-api.openapi.json` no Change 9 T1 (`core-api-hardening-jobs-and-providers`), mantendo zero dependências de terceiros no backend Python. |

---

## 6. Avaliação Técnica: Atualização de Estado e Eventos (Polling vs SSE vs WebSocket)

**Fato verificado no código:** hoje **não existe SSE nem WebSocket** em `udh/web/server.py`. Existe SSE **apenas** internamente entre o `InferenceGateway` e os adaptadores de agente sobre Unix Domain Socket (`udh/execution/gateway.py:925,1007,1045,1205`), **não** para o browser.

### Restrições Reais do Servidor HTTP Atual (`udh/web/server.py`)
1. `MAX_CONCURRENT_REQUESTS = 32` com semáforo global por conexão (`udh/web/server.py:44,68`). Conexões longas (SSE/WebSocket) prenderiam permanentemente slots das 32 conexões e travariam a UI com `503` ao abrir múltiplas abas!
2. `Connection: close` fixo (`udh/web/server.py:142,237`) e `SOCKET_TIMEOUT_SECONDS = 15.0` (`udh/web/server.py:43,93`).
3. `Transfer-Encoding` recusado na entrada e respostas enviadas com `Content-Length` conhecido (`udh/web/server.py:157`).
4. **Incompatibilidade crítica de `EventSource` e `WebSocket` nativos do navegador com `B1.7(b)-(c)`:**
   - A API nativa `new EventSource(url)` e `new WebSocket(url)` do browser **NÃO permite enviar o cabeçalho customizado `X-UDH-Token`**.
   - Contornar isso colocando o token em `?token=` (vaza em histórico/logs/proxies) ou em `Cookie` **viola diretamente `B1.7(b)-(c)`** ("nunca cookie em `/api/*`", "nunca token em URL de API").

### Matriz Comparativa

| Mecanismo | Compatível com `udh/web/server.py` Hoje? | Compatível com `X-UDH-Token` (`B1.7`)? | Impacto no Core (`stdlib`) | Adequação ao UDH |
|---|---|---|---|---|
| **1. Polling estruturado + invalidação pós-mutação** (`GET /api/overview`, `GET /api/runs/{id}`, `GET /api/events?since_seq=N` implementado) | **Sim (imediato)** | **Sim (nativo via `fetch`)** | Jobs e ring-buffer de eventos já implementados em `udh/web/jobs.py` | **Recomendado para Fase 1 (imediata e MVP).** Suficiente para runs, DAG, checks, status de jobs `202` e preview. |
| **2. SSE via `fetch()` + `ReadableStream`** (ex.: `@microsoft/fetch-event-source` ou leitor `fetch` próprio em ~40 linhas) | **Não existe hoje** | **Sim** (envia `X-UDH-Token`, `Origin`, `Sec-Fetch-Site` normalmente!) | **Médio:** exige pool/semáforo separado de streams em `udh/web/server.py`, desabilitar `SOCKET_TIMEOUT_SECONDS` no stream, heartbeat periódico e encerramento limpo no `stop()` | **Recomendado como Proposta para Fase 2** quando houver streaming real de logs de agente, terminal de execução ou chat contextual. |
| **3. WebSocket (RFC 6455)** | **Não existe hoje** | **Problemático** (browser não envia `X-UDH-Token` no handshake; exigir subprotocolo/ticket one-time adiciona complexidade e superfície CSWSH) | **Alto:** Python `stdlib` não possui servidor WebSocket; implementar framing/masking/ping-pong manual no Core viola a diretriz de minimalismo e segurança | **Não recomendado.** O fluxo do UDH é essencialmente *comando HTTP idempotente → eventos server→client*; não requer canal binário full-duplex. |

### Estratégia Proposta em Fases (Sujeita à Aprovação Humana)
1. **Fase 1 (Imediata / Sem alteração de protocolo):** TanStack Query com invalidação determinística pós-mutação + polling adaptativo (`2s` quando há run `IN_PROGRESS` ou job ativo; pausado em abas inativas via `refetchIntervalInBackground: false`).
2. **Jobs e eventos implementados (Changes 9–10):** padrão `202 Accepted` disponível para operações Podman/LLM longas (`verify`, `smoke`, `plan run-next`, `discovery`, `provision`, `export`) + `GET /api/events?since_seq=<n>` e, se aprovado, `GET /api/events/stream` (`text/event-stream` consumido exclusivamente via `fetch()` com `X-UDH-Token`, nunca `EventSource`, com cota isolada de streams simultâneos e reconexão via `Last-Event-ID`).

## Incremento T4 no Change 10 integrado em main (`e654da2`)

T4 concluída em `db7d761` (código `07920f7`, inicial `5c31981`), contrato histórico T4 `0.10.0-t4` (78/85), consolidado no OpenAPI `1.0.0` (85 rotas / 92 operações): 525/525 complementares sem skips, conformance READY, POCs 4/4, selados 50/50 e R2/F-02 PASS. Integrado em main pela T6 (`e654da2`). [Delta aprovado](../../openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md).

- `--protected-data-root` e `--exports-root` exigem diretórios absolutos existentes, sem symlinks e disjuntos entre si, workspace, Git, docs, TrustStore, cofre e banco. Ausência retorna `409 *_ROOT_UNCONFIGURED`.
- Start/restart aceitam `{}` para execução síncrona ou `{async: true, request_id}` para jobs `PROTECTED_APP_START` / `PROTECTED_APP_RESTART`. Esses tipos e `EXPORT_DELIVERY` só podem ser submetidos nas rotas dedicadas. Revisão capturada é revalidada após a fila. Use request_id novo para uma nova operação; replay retido retorna o job original.
- Grants são emitidos por `POST /api/protected-apps/{app_id}/access-grant`. Navegar para `access_url` consome grant uma vez e redireciona para `/`, com cookie `_udh_protected_session` host-only, HttpOnly e SameSite=Lax. Reemitir grant preserva cookies válidos da mesma geração. Host errado: 421; credencial inválida: 403; limites 128 hosts / 16 grants / 16 cookies: 429.
- Stop/restart/update/remove/reinstall/purge invalidam credenciais anteriores. Cookie do Harness, token administrativo, headers hop-by-hop e autorização administrativa não chegam ao app. O host protegido não expõe a API administrativa; CSP proíbe iframe e redirects externos.
- Exportação é sempre `202`; `bundle_ref` é relativo e derivado de associação persistida, recuperável após reinício. Guia só é retornado após conferir manifesto, registro e bytes lidos. Exibir como texto não confiável, preservando o aviso de que a proteção não acompanha a exportação.
- Purge exige app REMOVED, revisão e confirmação vinculada ao volume. A confirmação não representa autorização automática de exclusão pelo agente.


No Change 10 integrado em main (`e654da2`), a T5 está implementada no candidato `5480f65`, consolidada no OpenAPI `1.0.0` (85 rotas / 92 operações). As sete operações de dependências e os três jobs dedicados seguem o [delta T5](../../openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md). Prepare exige habilitação do mediador pelo operador; modos e exceções permanecem sob o contrato persistido. `SUCCEEDED` do job indica conclusão da chamada, e o cliente deve consultar o veredito do domínio. Gates completos e R2/F-02 de código PASS (0/0/0), com full independente final 549/549 e 0 skips.
