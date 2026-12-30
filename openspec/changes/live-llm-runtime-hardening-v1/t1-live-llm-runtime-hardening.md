# Delta T1 — Endurecimento de runtime LLM ao vivo (P0/P1)

## Lista fechada de arquivos permitidos (`13` arquivos)

**Implementação (`7`):**
1. `udh/app.py`
2. `udh/execution/gateway.py`
3. `udh/adapters/pi.py`
4. `udh/discovery/discovery_flow.py`
5. `udh/web/jobs.py`
6. `udh/planning/plan_orchestrator.py`
7. `udh/web/routes_planning.py`

**Testes complementares (`6`):**
8. `tests/test_app_cli.py`
9. `tests/test_runtime_and_gateway.py`
10. `tests/test_discovery_flow.py`
11. `tests/test_web_discovery_and_specs_api.py`
12. `tests/test_plan_orchestrator.py`
13. `tests/test_web_planning_api.py`

Nenhum arquivo protegido (`udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/web/server.py`, `runtime/*.json`), nenhum arquivo congelado (`bootstrap/slice1/**`) e nenhuma dependência nova entram no escopo.

## Especificação técnica por frente

### 1. CLI multi-projeto + Descoberta (`udh/app.py`)
- Em `_cmd_web`, ao instanciar `ProjectRegistry` para resolver o `active_trust` quando `args.projects_root is not None` e `args.discovery_backend is not None`, passar `allowed_shared_credentials_dir=provider_store.root.resolve()` (alinhado com `GuidedWebServer`).
- Preservar integralmente a proteção contra sobreposição com quaisquer outros caminhos.

### 2. Limite de tokens na Descoberta remota (`udh/discovery/discovery_flow.py`, `udh/adapters/pi.py`)
- Em `DiscoveryFlow._invoke`:
  - `local_discovery`: manter `512` em `discovery` e `2048` em `draft`.
  - `opencode_zen_free`: manter `2048` (respeita `local_discovery_max_tokens <= 2048` do Gateway).
  - Demais backends remotos (`openrouter_free` e `PAID_BACKENDS`): elevar `base_max_tokens` para `4096` (em `discovery` e `draft`), mantendo `min(base_max_tokens, eff_max_output)` quando `is_paid` e `eff_max_output` for inteiro.
- Em `PiAdapter.run`, no modo `discovery_mode`:
  - Permitir `max_allowed_tokens = 4096` quando `is_remote and not local_or_zen_discovery`, mantendo `2048` para `local_discovery` e `opencode_zen_free` e `512` para `conformance`.

### 3. Auditoria e propagação segura de erros do Gateway (`udh/execution/gateway.py`, `udh/discovery/discovery_flow.py`, `udh/web/jobs.py`, `udh/planning/plan_orchestrator.py`)
- **Auditoria no Gateway (`udh/execution/gateway.py`):**
  - Registrar opcionalmente `retry_after_seconds` (inteiro em `0..86400`, derivado apenas de cabeçalho HTTP `Retry-After` numérico inteiro; ignorar valores não numéricos, negativos ou fora do intervalo) em respostas HTTP `429`.
  - Registrar opcionalmente `finish_reason` em stream SSE apenas quando pertencer à allowlist segura (`stop`, `length`, `content_filter`, `tool_calls`, `function_call`, `error`, `other`), mantendo `verdict='real_stream_complete'` inalterado.
  - Nunca persistir corpo bruto de erro upstream nem cabeçalhos arbitrários (`DEF-04`).
- **Mapeamento público na Descoberta (`udh/discovery/discovery_flow.py`, `udh/web/jobs.py`):**
  - Preservar o texto legado de `DiscoveryFlowError` (`AGENT_STREAM_INTERRUPTED; gateway=<verdict>`) para chamadores diretos de `DiscoveryFlow`.
  - Anexar atributos fechados opcionais/metadados ou subclasse/mapeamento inspecionado por `discovery_error_details(exc)` (usado tanto nas rotas síncronas em `server.py` quanto em jobs `202` em `jobs.py`, sem editar `udh/web/server.py`):

| Condição na auditoria | HTTP | `reason_code` público | Mensagem pública (PT-BR, sem segredos/caminhos) |
|---|---|---|---|
| `verdict == 'provider_http_429'` | `429` | `PROVIDER_RATE_LIMITED` | Limite de uso/taxa do provedor atingido (com `Tente novamente em aproximadamente N s.` apenas se `retry_after_seconds` válido) |
| `verdict` `provider_http_5xx` ou `upstream_incomplete` / `upstream_or_client_error` | `502` | `PROVIDER_UPSTREAM_ERROR` | Falha temporária no provedor de inferência |
| `verdict` `provider_http_4xx` (`!= 429`) ou `provider_stream_error` / `provider_invalid_event` | `502` | `PROVIDER_REQUEST_REJECTED` | O provedor recusou ou retornou resposta inválida |
| `finish_reason == 'length'` ou falha de parse JSON após truncamento | `502` | `DISCOVERY_OUTPUT_TRUNCATED` | A resposta do modelo foi truncada antes de completar o JSON |
| Demais erros de fluxo | `400` | `DISCOVERY_FLOW_ERROR` | Comportamento atual preservado |

  - Nota: erros de cofre (`ProviderVaultError`), `DiscoverySessionError`, `DiscoveryProposalError` e `DiscoverySchemaRequiredError` mantêm exatamente o comportamento atual.
- **Resumo no `PlanOrchestrator` (`udh/planning/plan_orchestrator.py`):**
  - Em `_translate_agent_result`, **somente após** `_read_gateway_audit_denial(audit_path)` (preservando precedência estrita de `POLICY_VIOLATION`): se o último registro da auditoria indicar `run_budget_exceeded`, `provider_http_429` ou `provider_http_5xx`, incluir esse verdict sanitizado no `summary` (ex.: `Falha na execução do adaptador (AGENT_STREAM_INTERRUPTED; gateway=run_budget_exceeded).`), sem alterar o estado de bloqueio nem vazar caminhos/tokens.

### 4. Inventário do workspace e `max_calls` no `PLAN_RUN_NEXT` (`udh/planning/plan_orchestrator.py`, `udh/web/routes_planning.py`)
- **Inventário determinístico no prompt do ticket raiz (`udh/planning/plan_orchestrator.py`):**
  - Reaproveitar `scan_worktree_physical(self.workspace)` para derivar os campos no JSON do `_render_root_ticket_prompt`:
    - `workspace_empty`: `bool`
    - `workspace_file_count`: `int`
    - `workspace_files`: até `100` caminhos relativos POSIX ordenados
    - `workspace_files_truncated`: `bool`
  - Zero conteúdo de arquivos, zero caminhos absolutos do host.
- **Orçamento de chamadas (`udh/web/routes_planning.py`):**
  - Elevar `max_calls` padrão de `_openrouter_gateway_factory` de `DEFAULT_MAX_CALLS` (`16`) para `32`.
  - Adicionar flag CLI opcional `--plan-gateway-max-calls` (inteiro estrito `1..64`):
    - Aceita apenas quando `--plan-gateway-backend` for `openrouter_free` ou `stub`.
    - Recusada com `CoreError` sem backend ou com provedores pagos (`openrouter`, `openai`, `anthropic`, `gemini`), onde `max_calls_per_run` do cofre permanece autoritativo.
  - Repassar `max_calls` explicitamente para `GatewayConfig` em `_openrouter_gateway_factory` e `_stub_gateway`.

## Critérios de aceite verificáveis

- **AC-1 (CLI multi-projeto):** `./bin/udh web --projects-root <dir> --discovery-backend opencode_zen_free --discovery-model demo-free` (e `openrouter_free`) não falha na checagem de disjunção de `provider_store.root`, mantendo falha fechada para qualquer outro overlap → teste: `tests/test_app_cli.py`.
- **AC-2 (Tokens de Descoberta):** `openrouter_free` usa `4096` em `discovery` e `draft`; `local_discovery` mantém `512`/`2048`; `opencode_zen_free` mantém `2048`; `PAID_BACKENDS` usa `min(4096, max_output_tokens)` → teste: `tests/test_discovery_flow.py`.
- **AC-3 (Auditoria Gateway):** HTTP `429` registra `retry_after_seconds` inteiro válido (`0..86400`) e descarta valores inválidos/negativos; SSE registra `finish_reason` em allowlist mantendo `verdict='real_stream_complete'`; zero vazamento de corpo bruto ou segredo → teste: `tests/test_runtime_and_gateway.py`.
- **AC-4 (Propagação pública na Descoberta):** `provider_http_429` vira `429 PROVIDER_RATE_LIMITED`, `provider_http_502` vira `502 PROVIDER_UPSTREAM_ERROR`, `provider_http_400` vira `502 PROVIDER_REQUEST_REJECTED` e `finish_reason='length'` vira `502 DISCOVERY_OUTPUT_TRUNCATED` sem vazar caminhos nem segredos; texto legado de `DiscoveryFlowError` preservado → teste: `tests/test_discovery_flow.py`, `tests/test_web_discovery_and_specs_api.py`.
- **AC-5 (Resumo de `PLAN_RUN_NEXT`):** `run_budget_exceeded` e `provider_http_429`/`5xx` aparecem no `summary` do attempt sem enfraquecer precedência de `_read_gateway_audit_denial` → teste: `tests/test_plan_orchestrator.py`.
- **AC-6 (Inventário do workspace):** `_render_root_ticket_prompt` inclui `workspace_empty=True` em workspace vazio e trunca em `100` caminhos relativos ordenados com `workspace_files_truncated=True`, sem conteúdo nem caminhos absolutos → teste: `tests/test_plan_orchestrator.py`.
- **AC-7 (`max_calls` do plano):** `_openrouter_gateway_factory` usa `max_calls=32` por padrão; `--plan-gateway-max-calls` aceita `1..64` em `openrouter_free`/`stub` e recusa fora da faixa, sem backend ou em backends pagos → teste: `tests/test_web_planning_api.py`, `tests/test_app_cli.py`.
- **AC-8 (Integridade global):** `structure`, `test` (`0` skips), `conformance`, `pocs`, `50` ATs selados (`0` infra), OpenAPI `1.5.0` (`97/105`) e `policy_v2_sha256` preservados.
