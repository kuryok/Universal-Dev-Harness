# Provedores LLM externos oficiais, OAuth 2.0 PKCE OpenRouter e sintonia de adaptadores remotos

**Estado:** `MERGED_TO_MAIN` — candidato `758135d` com gates completos e R2/F-02 `PASS` (0 bloqueantes, 0 maiores, 2 menores conhecidos). Portão 2 aprovado em 29/12/2026; integração local por fast-forward em `6bea001`. O Portão 1 aprovou o escopo, a lista fechada de arquivos, a política de duplo opt-in e orçamentos, a alteração autorizada de `udh/web/server.py` e o OpenAPI `1.2.0`. [Resumo de verificação](verification-summary.json)
**Branch de implementação:** `feat/external-llm-providers-oauth-and-remote-tuning` (a partir de `main` `30d99c6`).
**Dependências novas:** nenhuma (`0` pacotes Python ou Node; Core permanece 100% Python 3 stdlib com `dependencies = []` em `pyproject.toml`).

## 1. Contexto e problema

O UDH executa os agentes de desenvolvimento (`pi` 1.2.0 e `opencode` 1.18.35) em contêineres OCI rootless com `--network=none` e zero credenciais internas, mediando toda inferência pelo `InferenceGateway` no processo confiável do Core sobre Unix Domain Socket (`SO_PEERCRED` + token de capacidade efêmero + `SecretWindowScanner` DEF-04).

Em máquinas locais sem GPU/RAM para inferência local (e quando cotas públicas gratuitas como `opencode_zen_free` retornam `HTTP 429 FreeUsageLimitError`), o usuário precisa conectar contas oficiais externas de LLM (por chave de API ou OAuth 2.0 PKCE oficial) para conduzir descoberta (`DISCOVER`/`DRAFT`) e execução de planos (`PLAN_RUN_NEXT`) sem comprometer o isolamento dos contêineres. Além disso, a revisão independente R2/F-02 do Change 1 (`1d4596d5`) registrou 3 dívidas `MINOR` que limitam a execução remota real em modo `developer_python_stdlib`:

1. `PiAdapter` impõe `maxTokens=512`, `httpIdleTimeoutMs=8000` e `UDH_GATEWAY_TIMEOUT_MS=15000` fora de `discovery_mode`, enquanto `OpenCodeAdapter` fixa `UDH_GATEWAY_TIMEOUT_MS=15000` mesmo com `GatewayConfig.call_timeout_seconds=60.0` (embora `runtime/bridge.mjs` já suporte até `120000` ms sem reconstruir imagens OCI).
2. `build_cli_discovery_config` resolve `default_model` apenas na inicialização do servidor (enquanto `routes_planning.py` resolve dinamicamente do cofre B1.5 a cada chamada).
3. `tests/test_web_planning_api.py` carece de subcaso explícito cobrindo adulteração pós-inicialização do `default_model` no cofre para modelo sem sufixo `:free`.

## 2. Decisões arquiteturais (explícitas)

1. **Isolamento preservado sem exceções:** os contêineres OCI de `pi` e `opencode` permanecem com `--network=none`, sem credenciais e sem alteração de manifestos/digests em `runtime/*.json`. `udh/core/policy.py` (`policy_v2_sha256()`) permanece inalterado.
2. **Provedores oficiais suportados (7 ao todo):**
   - Mantidos (100% retrocompatíveis): `local_discovery` (`mode='local'`), `openrouter_free` (`mode='cloud_free'`, `:free` + `provider.max_price=0` + `cost==0`), `opencode_zen_free` (`mode='cloud_free'`, `-free` + `cost==0`).
   - Adicionados (`mode='cloud_paid'`, usando endpoints oficiais compatíveis com OpenAI Chat Completions SSE + tool calling + `/models` via allowlist fechada de hosts HTTPS):
     - `openrouter` (`openrouter.ai`: `/api/v1/models`, `/api/v1/chat/completions`; aceita `api_key` **ou** `oauth_pkce`);
     - `openai` (`api.openai.com`: `/v1/models`, `/v1/chat/completions`; `api_key`);
     - `anthropic` (`api.anthropic.com`: `/v1/models` com `x-api-key` + `anthropic-version: 2023-06-01`, e `/v1/chat/completions` compatível OpenAI com `Authorization: Bearer`; `api_key`);
     - `gemini` (`generativelanguage.googleapis.com`: `/v1beta/openai/models`, `/v1beta/openai/chat/completions`, normalizando prefixo opcional `models/`; `api_key`).
3. **OAuth 2.0 + PKCE (`S256`) oficial do OpenRouter:** suportado para `openrouter_free` e `openrouter` via callback loopback dedicado no Core (`http://127.0.0.1:<port>/auth/openrouter/callback/<state>`). O `code_verifier` permanece exclusivamente na memória do Core, nunca é retornado por HTTP/HTML/logs, o `state` (256 bits) é single-use com TTL de `300s`, e a chave emitida (`POST https://openrouter.ai/api/v1/auth/keys`) é gravada atomicamente (`0600`) no cofre B1.5 (`auth_mode='oauth_pkce'`).
4. **Duplo opt-in e orçamento explícito para provedores pagos (fail-closed):**
   - Nenhum provedor `cloud_paid` executa inferência sem **duplo opt-in explícito**: `allow_paid_usage=True` no cofre B1.5 **e** `--allow-paid-llm` na CLI (ou `allow_paid_inference=True` em `GatewayConfig`).
   - Cada provedor pago armazena e aplica orçamento explícito por execução: `max_calls_per_run` (`1..64`, padrão `16`), `max_output_tokens` (`64..16384`, padrão `4096`) e `max_total_tokens_per_run` (`1000..1000000`, padrão `200000`). O teto `max_cost_usd_per_run` (`0.01..25.0` ou `null`, padrão `1.0`) só pode ser ativado para `openrouter`, com custo reportado no SSE concluído. Um teto legado em provedor sem medição continua legível, mas bloqueia inferência até ser removido.
   - Em `PLAN_RUN_NEXT`, a cota pertence ao `run_id` e é compartilhada entre tentativas em SQLite privado na TrustStore. A reserva impede chamadas simultâneas e sobrevive a interrupções; consumo não confirmado bloqueia novas chamadas que dependam dessa métrica. O teto acumulado impede a **próxima** chamada: não é uma estimativa prévia de quanto o provedor cobrará pela chamada corrente.
5. **Proibição explícita de captura de tokens de terceiros:** o UDH **não** lê nem importa credenciais de `~/.codex`, `~/.pi`, `~/.gemini`, `~/.opencode` ou `~/.claude`, nem implementa clientes OAuth não oficiais de assinaturas fechadas (ChatGPT/Codex, Claude Pro, Antigravity), preservando ADR-007/B1.5 e conformidade de termos de serviço.
6. **Separação backend vs frontend:** este change entrega o Core completo + contrato OpenAPI `1.2.0` (`91` rotas / `98` operações). A atualização visual do `frontend/` (botão OAuth PKCE e formulários de orçamento/provedores pagos) será tratada em change próprio sobre o contrato já validado.

## 3. Detalhamento técnico por frente

### 3.1 Sintonia de adaptadores remotos (`udh/adapters/pi.py`, `udh/adapters/opencode.py`, `udh/planning/plan_orchestrator.py`)
- **`PiAdapter.run()`:** preservar exatamente o comportamento atual em `profile == 'conformance'` e backend `stub` (`max_output_tokens <= 512`, `httpIdleTimeoutMs=8000`, `UDH_GATEWAY_TIMEOUT_MS='15000'`, `contextWindow=16000`). Para `profile == 'developer_python_stdlib'` com backend remoto (`gateway.config.backend not in ('stub', 'local_discovery')`), aceitar `1 <= max_output_tokens <= min(gateway.config.max_output_tokens, 16384)`, configurar `contextWindow=128000`, e alinhar `httpIdleTimeoutMs`, `retry.provider.timeoutMs` e `UDH_GATEWAY_TIMEOUT_MS` a `min(120000, max(15000, int(round((gateway.config.call_timeout_seconds + 10) * 1000))))` (dentro do teto `120000` já aceito por `runtime/bridge.mjs`).
- **`OpenCodeAdapter.run()`:** parametrizar `_base_opencode_env(gateway_timeout_ms=15000)`. Manter `15000` em `conformance`, `inspect_effective_config` e backend `stub`; em `developer_python_stdlib` com backend remoto (`backend != 'stub'`), aplicar o mesmo `bridge_timeout_ms` em `[15000, 120000]`.
- **`PlanOrchestrator._run_adapter_once()`:** ao acionar `PiAdapter` com backend remoto, passar `max_output_tokens=min(gw_config.max_output_tokens, 16384)` (mantendo o padrão `512` em `stub`).

### 3.2 Cofre local B1.5 (`udh/execution/providers.py`)
- Preservar `PROVIDER_VAULT_SCHEMA_VERSION = 1` e leitura integral de cofres `providers.v1.json` já existentes.
- Adicionar os 4 provedores `cloud_paid` (`openrouter`, `openai`, `anthropic`, `gemini`) com chaves de configuração permitidas fechadas: `api_key`, `default_model`, `enabled`, `allow_paid_usage`, `max_calls_per_run`, `max_output_tokens`, `max_total_tokens_per_run`, `max_cost_usd_per_run`.
- Expandir `VALID_AUTH_MODES` para `('none', 'public', 'api_key', 'oauth_pkce')` (aceitando `oauth_pkce` exclusivamente para `openrouter_free` e `openrouter`).
- Expor `store_oauth_pkce_credential(provider_id, api_key, *, confirm_paid_usage=False)` para gravar a chave trocada via PKCE atomicamente (`0600`, `O_NOFOLLOW`, `fsync`).
- Estender `_public_status` mantendo os 15 campos atuais e acrescentando `oauth_supported` (bool), `allow_paid_usage` (bool) e `budget` (`dict | null`), nunca expondo segredos.
- Adicionar `list_models(provider_id, ...)` (somente leitura para qualquer um dos 7 provedores, com `SecretWindowScanner` DEF-04) e manter `list_free_models(provider_id, ...)` restrita aos 3 provedores gratuitos/locais (`local_discovery`, `openrouter_free`, `opencode_zen_free`).
- Estender `secret_resolver(provider_id)` aos 4 provedores pagos (retornando `None` se desabilitado ou se `allow_paid_usage is not True`) e adicionar `runtime_budget(provider_id)` para fornecer limites validados ao Core.

### 3.3 `InferenceGateway`, Discovery e Orquestração (`udh/execution/gateway.py`, `udh/discovery/discovery_flow.py`, `udh/web/routes_discovery.py`, `udh/web/routes_planning.py`, `udh/app.py`)
- **`GatewayConfig` / `InferenceGateway`:**
  - Adicionar `allow_paid_inference: bool = False`, `max_total_tokens: int | None = None`, `max_cost_usd: float | None = None` e `upstream_connection_factory` (preservando `openrouter_connection_factory` e `opencode_zen_connection_factory`).
  - Rejeitar (`GatewayError`) qualquer backend pago sem `allow_paid_inference=True` ou sem `secret_resolver` retornando credencial válida.
  - Consolidar `build_openai_compatible_payload(...)` (preservando `build_openrouter_payload` com `provider.max_price=0` para `openrouter_free`; usando `max_completion_tokens` + `stream_options.include_usage=True` para `openai`; `max_tokens` + `stream_options.include_usage=True` para `openrouter`/`gemini`; `max_tokens` para `anthropic`).
  - Consolidar `_serve_openai_compatible_stream(...)` com: `SecretWindowScanner` em bytes crus, JSON e deltas (`content`, `reasoning`, `reasoning_content`, `tool_calls`), `strict_json_loads`, `_validate_tools_payload` fail-closed, `nonzero_cost_blocked` quando `enforce_zero_cost=True` (`openrouter_free`), e contadores cumulativos sob `_budget_lock` (`_cumulative_total_tokens`, `_cumulative_cost_usd`) bloqueando chamadas subsequentes com `429 run_budget_exceeded` quando o orçamento da execução for atingido.
- **Discovery e `PLAN_RUN_NEXT`:**
  - `DiscoveryConfig` aceita `backend` em `('local_discovery', 'opencode_zen_free', 'openrouter_free', 'openrouter', 'openai', 'anthropic', 'gemini')`, exigindo `allow_paid_inference=True` para pagos e suportando `model_resolver` dinâmico opcional (fechando `MINOR 2` do Change 1).
  - CLI (`add_provider_flags` em `udh/web/routes_providers.py`, usado em `udh/app.py` e `udh/web/server.py`): adicionar `--allow-paid-llm` (`action='store_true'`). Recusar `--discovery-backend` ou `--plan-gateway-backend` pago se `--allow-paid-llm` estiver ausente.
  - Em `routes_planning.py` e `routes_discovery.py`, quando o modelo CLI for omitido para provedores do cofre, resolver `default_model` + orçamento dinamicamente do cofre B1.5 a cada chamada com validação estrita fail-closed.

### 3.4 OpenRouter OAuth 2.0 PKCE e rotas HTTP (`udh/web/routes_providers.py`, `udh/web/server.py`, `udh/web/routes_core.py`, `contracts/udh-api.openapi.json`)
- Criar `udh/web/routes_providers.py` concentrando `OpenRouterOAuthManager`, `add_provider_flags`, `PROVIDER_ROUTE_SPECS`, `route_providers_api` e `handle_openrouter_oauth_callback`.
- **Novas rotas autenticadas B1.7 (`API_ROUTE_SPECS` + OpenAPI `1.2.0`: `91` rotas / `98` operações):**
  1. `GET /api/models?provider=<provider_id>` — consulta somente leitura de modelos para qualquer um dos 7 provedores suportados (`list_models`). `GET /api/models/free` permanece intacta para `local_discovery`, `openrouter_free` e `opencode_zen_free`.
  2. `POST /api/settings/providers/{provider_id}/oauth/start` — inicia sessão PKCE (`S256`) para `openrouter_free` ou `openrouter` (`400 OAUTH_NOT_SUPPORTED` para outros provedores válidos; `404 PROVIDER_NOT_FOUND` para desconhecidos; `503 OAUTH_SESSION_LIMIT` se `>= 8` sessões pendentes ativas). Corpo fechado `{}` para `openrouter_free` e opcional `{"confirm_paid_usage": bool}` para `openrouter`. Nunca expõe `code_verifier`.
  3. `GET /api/settings/providers/{provider_id}/oauth/{session_id}` — consulta estado da sessão OAuth (`PENDING`, `COMPLETED`, `FAILED`, `EXPIRED`), `reason_code` e projeção pública `provider` (sem segredos).
- **Callback loopback dedicado (fora de `/api/*`, em `127.0.0.1:<port>`):**
  - `GET /auth/openrouter/callback/{state}?code=<auth_code>` (ou `?error=<err>` em cancelamento pelo usuário).
  - Exige `Host == 127.0.0.1:<port>`, método `GET`, navegação top-level (`Sec-Fetch-Dest == 'document'` e `Sec-Fetch-Mode == 'navigate'` quando presentes; `Sec-Fetch-Site` em `('cross-site', 'none', 'same-origin')`; `Origin` diferente de `http://127.0.0.1:<port>` rejeitado se presente).
  - Valida e consome `state` em tempo constante (**single-use**, TTL `300s`), troca `code` + `code_verifier` via `POST https://openrouter.ai/api/v1/auth/keys` (timeout `10s`, limite `64 KiB`, `openrouter_oauth_connection_factory` injetável para testes offline), grava no cofre B1.5 (`auth_mode='oauth_pkce'`) e responde HTML estático com CSP restritiva (`default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'`), `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, sem ecoar `code`, `code_verifier`, `key` ou `X-UDH-Token`.

## 4. Lista fechada de arquivos permitidos

### Código do Core (`12` arquivos — `1` protegido com escopo cirúrgico)
- `udh/execution/providers.py`
- `udh/execution/gateway.py`
- `udh/adapters/pi.py`
- `udh/adapters/opencode.py`
- `udh/planning/plan_orchestrator.py`
- `udh/discovery/discovery_flow.py`
- `udh/web/routes_providers.py` *(novo módulo no subpacote oficial `udh/web/`)*
- `udh/web/routes_core.py`
- `udh/web/routes_discovery.py`
- `udh/web/routes_planning.py`
- `udh/app.py`
- `udh/web/server.py` *(arquivo protegido — alteração estritamente limitada a: incluir `PROVIDER_ROUTE_SPECS` em `API_ROUTE_SPECS`, instanciar `OpenRouterOAuthManager` aceitando `openrouter_oauth_connection_factory`, delegar `/api/settings/providers*`, `/api/models` e `GET /auth/openrouter/callback/{state}` para `routes_providers.py`, e registrar `add_provider_flags` em `main()`; sem relaxar `B1.7`, `B3.6`, `B3.8` ou CSP)*

### Contrato HTTP (`1` arquivo)
- `contracts/udh-api.openapi.json` *(versão `1.2.0`, `91` rotas / `98` operações)*

### Testes complementares (`9` arquivos)
- `tests/test_providers_and_credentials.py`
- `tests/test_runtime_and_gateway.py`
- `tests/test_opencode_and_handoff.py`
- `tests/test_discovery_flow.py`
- `tests/test_web_discovery_and_specs_api.py`
- `tests/test_web_planning_api.py`
- `tests/test_web_core_and_knowledge_api.py`
- `tests/test_app_cli.py`
- `tests/test_openapi_contract.py`

### Documentação e evidências do change
- `openspec/changes/external-llm-providers-oauth-and-remote-tuning/proposal.md`
- `openspec/changes/external-llm-providers-oauth-and-remote-tuning/tasks.md`
- `openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json` *(no fechamento)*

## 5. Fora de escopo (explicitamente excluído)

- Leitura/importação de tokens de CLIs externas (`~/.codex`, `~/.pi`, `~/.gemini`, `~/.opencode`, `~/.claude`) ou OAuth não oficial de assinaturas fechadas (ChatGPT/Codex, Claude Pro, Antigravity).
- Alteração de `udh/core/policy.py` (`policy_v2_sha256()` intacto), `udh/core/domain.py`, `udh/__main__.py`, `udh/operator.py`, `runtime/*.json` (sem rebuild OCI), `bootstrap/slice1/**` ou dos 4 documentos com SHA-256 travado.
- Novas dependências Python ou Node (`pyproject.toml` permanece `dependencies = []`).
- Alterações em `frontend/**` (a UI de OAuth PKCE e provedores pagos terá change próprio após a integração do contrato `1.2.0`).
- Terceiro agente (`Codex`), Memorix, Judge consultivo ou instalador.

## 6. Critérios de aceite verificáveis

1. **Sintonia remota de adaptadores sem alterar OCI:** `PiAdapter.run()` em `developer_python_stdlib` com backend remoto aceita `max_output_tokens` até `min(gateway.config.max_output_tokens, 16384)`, escreve `contextWindow=128000` e alinha `httpIdleTimeoutMs`, `retry.provider.timeoutMs` e `UDH_GATEWAY_TIMEOUT_MS` em `[15000, 120000]`; `OpenCodeAdapter.run()` alinha `UDH_GATEWAY_TIMEOUT_MS` em `[15000, 120000]` para backend remoto; `conformance` e `stub` permanecem inalterados (`512` / `8000` / `15000`). → *teste:* `tests/test_runtime_and_gateway.py`, `tests/test_opencode_and_handoff.py` e `scripts/dev.py conformance` (`READY` para `pi` e `opencode`).
2. **Cofre B1.5 com 7 provedores e retrocompatibilidade:** `ProviderCredentialStore` lê cofres `providers.v1.json` existentes sem migração destrutiva, aceita configuração/teste/exclusão de `openrouter`, `openai`, `anthropic` e `gemini`, normaliza prefixo `models/` do Gemini, exige `allow_paid_usage=True` para resolver segredo de provedores pagos, valida faixas de orçamento (`max_calls_per_run`, `max_output_tokens`, `max_total_tokens_per_run`, `max_cost_usd_per_run`), redige segredos (DEF-04 / `SECRET_ECHO_BLOCKED`) e rejeita provedor desconhecido com `404 PROVIDER_NOT_FOUND`. → *teste:* `tests/test_providers_and_credentials.py`.
3. **Gateway endurecido para provedores externos pagos com orçamento cumulativo:** `InferenceGateway` recusa `openrouter`/`openai`/`anthropic`/`gemini` se `allow_paid_inference=False` (`GatewayError`), constrói payloads por allowlist estrita (`max_completion_tokens` em `openai`, `max_tokens` nos demais; `provider.max_price=0` preservado em `openrouter_free`), bloqueia vazamento de segredo fatiado em SSE (`secret_in_response_blocked`), enforça `allow_tools`/`allowed_tool_names` fail-closed e bloqueia com `429 run_budget_exceeded` quando o acumulado da execução exceder `max_total_tokens` ou `max_cost_usd`, auditando uso sem segredos em JSONL. → *teste:* `tests/test_runtime_and_gateway.py`.
4. **OpenRouter OAuth 2.0 + PKCE (`S256`) completo e seguro:** `POST /api/settings/providers/{provider_id}/oauth/start` (B1.7) gera `authorize_url` com `code_challenge_method=S256` sem expor `code_verifier`; `GET /auth/openrouter/callback/{state}?code=...` aceita navegação top-level (`document`/`navigate`), rejeita sub-recursos/iframes (`403`), rejeita `state` inválido, expirado ou reutilizado (single-use), troca `code` + `code_verifier` via `POST /api/v1/auth/keys` (fixture offline), grava `auth_mode='oauth_pkce'` no cofre B1.5 (`0600`) sem vazar chave no HTML/resposta e atualiza `GET /api/settings/providers/{provider_id}/oauth/{session_id}` para `COMPLETED`. → *teste:* `tests/test_providers_and_credentials.py` e `tests/test_openapi_contract.py`.
5. **CLI, Discovery e `PLAN_RUN_NEXT` com opt-in pago e resolução dinâmica:** `--discovery-backend` e `--plan-gateway-backend` rejeitam provedores pagos sem `--allow-paid-llm` ou com `allow_paid_usage=False` no cofre; com ambos habilitados, executam `DiscoveryFlow` (`allow_tools=False`) e montam `GatewayConfig` de `PLAN_RUN_NEXT` com orçamento do cofre e resolução dinâmica de `default_model`; adulteração pós-inicialização de `default_model` em `openrouter_free` para modelo sem `:free` falha fechado (`MINOR 2`/`MINOR 3`). → *teste:* `tests/test_discovery_flow.py`, `tests/test_web_discovery_and_specs_api.py`, `tests/test_web_planning_api.py`, `tests/test_app_cli.py`.
6. **Paridade OpenAPI `1.2.0` e regressão completa:** `contracts/udh-api.openapi.json` (`1.2.0`, `91` rotas / `98` operações) passa em `tests/test_openapi_contract.py` com validação ao vivo dos novos endpoints (`GET /api/models`, OAuth start/status, provedores pagos); `scripts/dev.py structure` (`23/23`), `conformance` (`READY`), `pocs` (`4/4`), suíte complementar integral (`0` skips em Linux com Podman + OpenSpec), `50/50` ATs selados (`0` infra) e revisão independente **R2/F-02 `PASS`** em subagente limpo.

## 7. Riscos, mitigação e dependências novas

- **Dependências novas:** nenhuma (`0`).
- **Risco 1 (gasto acidental em APIs pagas):** mitigado por separação explícita entre `cloud_free` e `cloud_paid`, duplo opt-in (`allow_paid_usage=True` no cofre + `--allow-paid-llm` na CLI) e tetos cumulativos determinísticos no `InferenceGateway` (`max_calls`, `max_total_tokens`, `max_cost_usd`).
- **Risco 2 (CSRF / replay / vazamento no callback OAuth PKCE):** mitigado por `Host` estrito `127.0.0.1:<port>`, verificação `Sec-Fetch-Dest: document` + `Sec-Fetch-Mode: navigate`, `state` aleatório 256-bit single-use em path (`/auth/openrouter/callback/<state>`) com TTL `300s`, limite de `8` sessões pendentes, `code_verifier` restrito à memória do Core e resposta HTML sem segredos com CSP `default-src 'none'`.
- **Risco 3 (diferenças de cabeçalhos/modelos entre provedores):** mitigado por tabela explícita de especificações por provedor (Anthropic `x-api-key` + `anthropic-version: 2023-06-01` em `/v1/models`, Gemini normalizando prefixo `models/`, OpenAI usando `max_completion_tokens`), testada offline contra fixtures HTTP determinísticas por provedor.
