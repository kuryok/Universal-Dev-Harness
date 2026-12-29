# Correções do ensaio E2E real no navegador e integração ponta a ponta de `openrouter_free`

**Estado:** `MERGED_TO_MAIN` — Portão 1 aprovado em 29/12/2026; implementação concluída por agente com contexto fresco (`cd59d55f`), candidato isolado `b0e997b` na branch `fix/e2e-protected-access-and-openrouter-wiring`, gates completos verdes (`23/23` estrutura, `READY` conformance, `4/4` POCs, `596/596` complementares `0` skips, `50/50` ATs selados `0` infra, Firefox real B3.8 `PASS`), revisão independente R2/F-02 `PASS` (`0/0/3`, `1d4596d5`) e Portão 2 aprovado em 29/12/2026 (fast-forward integrado em `main`). [Resumo de verificação](verification-summary.json)

## 1. Contexto e achados do ensaio real (29/12/2026)

Um ensaio end-to-end real no navegador Firefox ESR (WebDriver BiDi) contra o Core em `http://127.0.0.1:8787/` com o projeto mínimo **`Mini Notas`** (Python 3 stdlib, SQLite `v13`, OpenSpec 2.1.1, Podman rootless `pi` + `opencode` + `artifact`) validou o fluxo completo (`SPEC_VALIDATE` → criação/start/checkpoint → `promote` → `AT PASS` → `Smoke PASS` → Preview `p-<id>.localhost` → `DELIVERED` → App Protegido B3.8 → Exportação B3.9 `GUIDE.md` → Docs & Skills) e identificou **2 bloqueios reais no backend** (além do bug de ordenação no `useJobTracker` já corrigido na worktree do frontend):

1. **Achado B1 — App Protegido B3.8 bloqueado em navegadores reais (`GET /_udh/auth?grant=...`)** ([udh/web/protected_access.py](../../../udh/web/protected_access.py#L131-L136))
   - `handle_protected_request()` aplica a mesma restrição de requisições mutantes (`Sec-Fetch-Site == 'same-origin'`) ao endpoint `GET /_udh/auth?grant=...`.
   - Ao abrir a `access_url` (`http://a-<24hex>.localhost:<port>/_udh/auth?grant=...`) em um navegador real (nova aba direta, `window.open(..., "_blank", "noopener,noreferrer")` ou link vindo da UI em `http://127.0.0.1:<port>`), o navegador envia `Sec-Fetch-Site: none` ou `Sec-Fetch-Site: cross-site` com `Sec-Fetch-Mode: navigate` e `Sec-Fetch-Dest: document`.
   - Resultado observado no Firefox real: HTTP `403` (`Acesso protegido indisponivel.`), mesmo com o container do App Protegido ativo e funcional (comprovado via HTTP loopback sem `Sec-Fetch-Site`). O preview isolado B3.6 (`p-<id>.localhost` em `udh/web/server.py`) já permite navegação top-level no grant e funcionou integralmente no Firefox.

2. **Achado B2 — `openrouter_free` já implementado no Gateway e Cofre B1.5, mas desconectado do Discovery e da Orquestração de Planos (`PLAN_RUN_NEXT`)**
   - `InferenceGateway._serve_openrouter_free()` ([udh/execution/gateway.py](../../../udh/execution/gateway.py)) já implementa mediação HTTPS segura para `openrouter.ai/api/v1/chat/completions` com streaming SSE, tool calling por allowlist (`allow_tools`, `allowed_tool_names`), verificação estrita de preço zero (`:free` + `provider.max_price = 0`), redação `DEF-04` (`SecretWindowScanner`) e resolução de segredo fora do container via `ProviderCredentialStore` (cofre B1.5 `0700/0600`).
   - Entretanto, o encanamento CLI/Core não conecta `openrouter_free` aos dois fluxos principais:
     - Em [udh/discovery/discovery_flow.py](../../../udh/discovery/discovery_flow.py) e [udh/web/routes_discovery.py](../../../udh/web/routes_discovery.py), `--discovery-backend` aceita somente `local_discovery` e `opencode_zen_free` (cujo token público `'public'` sofreu `HTTP 429 FreeUsageLimitError` no servidor remoto durante o ensaio).
     - Em [udh/web/routes_planning.py](../../../udh/web/routes_planning.py), `--plan-gateway-backend` aceita somente `stub`, impedindo que `PLAN_RUN_NEXT` execute `PiAdapter`/`OpenCodeAdapter` codificando com LLM externo real (mantendo `--network=none` e zero credenciais nos containers).

## 2. Proposta de mudança (escopo enxuto)

### 2.1 Correção de navegação top-level no `GET /_udh/auth` ([udh/web/protected_access.py](../../../udh/web/protected_access.py))
- Manter integralmente a validação estrita (`Origin == origin` se presente e `Sec-Fetch-Site == 'same-origin'` se presente) para todas as requisições mutantes (`POST`, `PUT`, `PATCH`, `DELETE`).
- Para `GET /_udh/auth?grant=...` (`reserved_auth`):
  - Rejeitar (`403`) qualquer `Origin` diferente de `origin` (quando enviado).
  - Quando `Sec-Fetch-Dest` estiver presente, aceitar exclusivamente `'document'` (impedindo consumo de grant via `<img>`, `<script>`, `<iframe>` ou `fetch`).
  - Quando `Sec-Fetch-Mode` estiver presente, aceitar exclusivamente `'navigate'`.
  - Aceitar `Sec-Fetch-Site` em `('same-origin', 'none', 'cross-site')` **somente** quando `Sec-Fetch-Dest == 'document'` e `Sec-Fetch-Mode == 'navigate'` (ou quando `Sec-Fetch-Site` estiver ausente em clientes HTTP diretos); manter `403` para sub-recursos, iframes (`frame-ancestors 'none'`) ou valores inválidos.
  - Preservar todos os demais controles: grant single-use 256-bit (TTL 60s), binding `host`/`app_id`/`revision`/`artifact_digest`/`generation`, cookie `HttpOnly; SameSite=Lax; Max-Age=600` sem `Domain=`, bloqueio de `X-UDH-Token` e paths codificados (`/_udh/%61uth`).

### 2.2 Encanamento de `openrouter_free` no Discovery e no `PlanOrchestrator`
1. **Discovery (`DISC-01` → `DRAFT` → `HANDOFF`)** ([udh/discovery/discovery_flow.py](../../../udh/discovery/discovery_flow.py), [udh/web/routes_discovery.py](../../../udh/web/routes_discovery.py), [udh/adapters/pi.py](../../../udh/adapters/pi.py)):
   - Estender `DiscoveryConfig` para aceitar `backend='openrouter_free'` com `port=None`, `model.endswith(':free')`, `callable(secret_resolver)` e `1 <= timeout_seconds <= 90`, com construtor explícito `DiscoveryConfig.for_openrouter_free(...)`.
   - Em `DiscoveryFlow._invoke()`, ao usar `openrouter_free`, construir `GatewayConfig` com `backend='openrouter_free'`, `allowed_models=(config.model,)`, `allow_tools=False`, `max_calls=1`, `max_output_tokens=max_tokens` (`512` em discovery / `2048` em draft), `secret_resolver=config.secret_resolver` e `openrouter_connection_factory=config.connection_factory`.
   - Em `PiAdapter.run()`, incluir `backend == 'openrouter_free'` com `allowed_tools == ()` no `discovery_mode` (permitindo `max_output_tokens <= 2048` e timeout de descoberta, sem relaxar o limite em chamadas com ferramentas).
   - Em `add_discovery_flags` / `build_cli_discovery_config`, aceitar `--discovery-backend openrouter_free` (rejeitando `--discovery-port`), resolvendo a credencial em tempo de execução exclusivamente pelo `provider_store.secret_resolver('openrouter_free')` (cofre B1.5; falha fechada se a chave ainda não tiver sido salva pelo usuário na UI/cofre).
2. **Orquestração de Planos (`PLAN_RUN_NEXT`)** ([udh/web/routes_planning.py](../../../udh/web/routes_planning.py), [udh/app.py](../../../udh/app.py), [udh/web/server.py](../../../udh/web/server.py)):
   - Adicionar `--plan-gateway-backend openrouter_free` (mantendo `'stub'` como opção offline) e `--plan-gateway-model <model:free>` (obrigatório quando `--plan-gateway-backend openrouter_free` e ausente `default_model` no cofre, ou resolvido dinamicamente do `default_model` salvo no cofre B1.5 se `--plan-gateway-model` for omitido; validado com sufixo `:free`).
   - Atualizar `planning_cli_options(args, normalize_dir, *, provider_store=None)` para montar a `plan_gateway_config_factory` de `openrouter_free`, usando `provider_store.secret_resolver('openrouter_free')`, `allow_tools=bool(allowed_tools)`, `allowed_tool_names=allowed_tools`, `max_output_tokens=4096` e `call_timeout_seconds=60.0`.
   - Passar `provider_store=provider_store` em `udh/app.py` (`_cmd_web`) e `udh/web/server.py` (`main`), mantendo `udh/web/server.py` limitado estritamente a essa linha de passagem de argumento.

## 3. Lista fechada de arquivos permitidos

### Arquivos de código do Core (autorização explícita necessária para arquivo protegido)
- `udh/web/protected_access.py`
- `udh/discovery/discovery_flow.py`
- `udh/adapters/pi.py`
- `udh/web/routes_discovery.py`
- `udh/web/routes_planning.py`
- `udh/app.py`
- `udh/web/server.py` *(arquivo protegido — alteração estritamente restrita à passagem de `provider_store=provider_store` para `planning_cli_options(...)` em `main()`, sem alterar rotas HTTP, cabeçalhos B1.7, preview B3.6 ou contrato OpenAPI)*

### Arquivos de testes complementares
- `tests/test_protected_access.py`
- `tests/test_discovery_flow.py`
- `tests/test_web_discovery_and_specs_api.py`
- `tests/test_web_planning_api.py`
- `tests/test_app_cli.py`

### Documentação e evidências do change
- `openspec/changes/e2e-protected-access-and-openrouter-wiring/proposal.md`
- `openspec/changes/e2e-protected-access-and-openrouter-wiring/tasks.md`
- `openspec/changes/e2e-protected-access-and-openrouter-wiring/verification-summary.json` *(no fechamento)*

## 4. Fora de escopo (explicitamente excluído deste change)

- Novos provedores pagos (`openai`, `anthropic`, `gemini`, `openrouter` pago) ou fluxos OAuth/PKCE (serão especificados em change dedicado após decisão arquitetural humana sobre modelo de contas e limites de custo).
- Qualquer alteração em `udh/core/policy.py` (preserva `policy_v2_sha256()` e conformances), `udh/core/domain.py`, `udh/__main__.py`, `udh/operator.py`, `runtime/*.json`, `contracts/udh-api.openapi.json` (sem mudança de rotas/operações) ou `bootstrap/slice1/**`.
- Novas dependências Python ou Node (`dependencies = []` em `pyproject.toml`).
- Alterações no `frontend/` (já coberto na branch `feat/frontend-coupled-workspace-v1`).

## 5. Critérios de aceite verificáveis

1. **App Protegido B3.8 em navegador real:** `GET /_udh/auth?grant=<valido>` com `Sec-Fetch-Site: none` ou `cross-site` + `Sec-Fetch-Mode: navigate` + `Sec-Fetch-Dest: document` retorna `303` e grava `_udh_protected_session` (`HttpOnly; SameSite=Lax`, sem `Domain=`), enquanto `Sec-Fetch-Dest: image`/`empty`/`iframe` ou `POST` com `Sec-Fetch-Site: cross-site` continua retornando `403` antes de chegar ao UDS. → *Teste:* `tests/test_protected_access.py` + ensaio real no Firefox contra `a-<id>.localhost`.
2. **Discovery via `openrouter_free`:** `DiscoveryConfig.for_openrouter_free(...)` e `--discovery-backend openrouter_free --discovery-model <id>:free` executam rodadas e rascunhos pelo `InferenceGateway` (`openrouter_free`, `allow_tools=False`, sem chave no container) com fixture HTTP local mockada, rejeitando modelos sem sufixo `:free`, `--discovery-port` e ausência de credencial no cofre B1.5. → *Teste:* `tests/test_discovery_flow.py` e `tests/test_web_discovery_and_specs_api.py`.
3. **Orquestração de planos via `openrouter_free`:** `--plan-gateway-backend openrouter_free --plan-gateway-model <id>:free` produz `GatewayConfig(backend='openrouter_free', allowed_models=('<id>:free',), allow_tools=bool(allowed_tools), allowed_tool_names=allowed_tools, secret_resolver=...)`, rejeita modelos não `:free` e falha fechado se o cofre não possuir credencial. → *Teste:* `tests/test_web_planning_api.py` e `tests/test_app_cli.py`.
4. **Integridade, contrato e regressão:** `22/22` estrutura, `test_openapi_contract.py` intacto (`88/95`), `conformance` `READY` (`pi`, `opencode`), `4/4` POCs `PASS`, suíte complementar integral (`0` skips em Linux com Podman + OpenSpec), `50/50` ATs selados (`0` infra) e revisão independente **R2/F-02 `PASS`** em sessão limpa.

## 6. Riscos e dependências novas

- **Dependências novas:** nenhuma (`0` pacotes novos).
- **Risco 1 (segurança de grant B3.8):** aceitar `Sec-Fetch-Site: none`/`cross-site` em `GET /_udh/auth` exige exigir `Sec-Fetch-Dest == 'document'` e `Sec-Fetch-Mode == 'navigate'` (quando enviados) e manter `Origin` rejeitado se divergente, prevenindo consumo por sub-recursos ou iframes.
- **Risco 2 (exposição de chave OpenRouter):** o segredo nunca entra em `argv`, ambiente do container, SQLite, logs ou resposta HTTP; permanece exclusivamente em `provider_store.secret_resolver('openrouter_free')` no processo do Core com `SecretWindowScanner` ativo no `InferenceGateway`.
