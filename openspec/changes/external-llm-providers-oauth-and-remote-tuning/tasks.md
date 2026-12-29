# Tarefas — `external-llm-providers-oauth-and-remote-tuning`

**Estado:** `CHANGES_REQUESTED` no candidato `d9a8e1a` (R2/F-02: 1 bloqueante, 6 maiores e 2 menores; Portão 1 aprovado em 29/12/2026). [Resumo de verificação](verification-summary.json)
**Branch de implementação:** `feat/external-llm-providers-oauth-and-remote-tuning` (a partir de `main` `30d99c6`). [Proposta](proposal.md)

## Plano de tarefas (incrementos verificáveis de 30–60 min)

- [x] **T0 — Portão 1 humano:** aprovar escopo, lista fechada de arquivos permitidos (incluindo a alteração cirúrgica em `udh/web/server.py` e OpenAPI `1.2.0`), política de duplo opt-in/orçamentos de provedores pagos e critérios de aceite de [proposal.md](proposal.md) (aprovado em 29/12/2026).
- [ ] **T1 — Sintonia remota de adaptadores Pi e OpenCode (fecha `MINOR 1` do Change 1):**
  - *Arquivos:* `udh/adapters/pi.py`, `udh/adapters/opencode.py`, `udh/planning/plan_orchestrator.py`, `tests/test_runtime_and_gateway.py`, `tests/test_opencode_and_handoff.py`.
  - Alinhar `max_output_tokens`, `contextWindow`, `httpIdleTimeoutMs`, `retry.provider.timeoutMs` e `UDH_GATEWAY_TIMEOUT_MS` (`<= 120000` ms) exclusivamente em `developer_python_stdlib` com backends remotos, mantendo `conformance` e `stub` inalterados (`512` / `8000` / `15000`) e zero alterações em `runtime/*.json`.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_runtime_and_gateway tests.test_opencode_and_handoff`.
- [ ] **T2 — Cofre B1.5 para 7 provedores (`openrouter`, `openai`, `anthropic`, `gemini`) e orçamento:**
  - *Arquivos:* `udh/execution/providers.py`, `tests/test_providers_and_credentials.py`.
  - Expandir `VALID_PROVIDER_IDS` e `VALID_AUTH_MODES` (`oauth_pkce`), manter retrocompatibilidade de `providers.v1.json`, implementar `allow_paid_usage`, limites de orçamento (`runtime_budget`), `store_oauth_pkce_credential`, `list_models` (mantendo `list_free_models` estrita para os 3 provedores gratuitos/locais), normalização `models/` do Gemini e cabeçalhos de catálogo do Anthropic, preservando redação DEF-04.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_providers_and_credentials`.
- [ ] **T3 — `InferenceGateway` endurecido para provedores externos pagos + orçamento cumulativo:**
  - *Arquivos:* `udh/execution/gateway.py`, `tests/test_runtime_and_gateway.py`.
  - Adicionar `allow_paid_inference`, `max_total_tokens`, `max_cost_usd` e `upstream_connection_factory` a `GatewayConfig`; consolidar `build_openai_compatible_payload` e `_serve_openai_compatible_stream` com `SecretWindowScanner`, `_validate_tools_payload` fail-closed, verificação de preço zero para `openrouter_free` e bloqueio cumulativo `429 run_budget_exceeded` por tokens/custo.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_runtime_and_gateway tests.test_providers_and_credentials`.
  - [ ] **Correção DEF-04 aprovada pelo usuário:** enquadrar SSE por evento completo, decodificar e inspecionar antes de encaminhar. Emitir apenas dados JSON inspecionados e o terminador de um evento íntegro. Manter janelas de inspeção por escolha, campo e índice lógico de ferramenta ou detalhe de raciocínio. Interromper a resposta incompleta diante de evento inválido, segredo ou excesso de limites; preservar os vereditos de custo zero e as métricas de uso. → Testes complementares de enquadramento SSE, fluxos independentes e excesso de capacidade, além dos casos existentes de redação e custo zero. Orçamento, revogação, OAuth e critérios dos demais achados ficam para o próximo incremento.
- [ ] **T4 — OpenRouter OAuth 2.0 + PKCE (`S256`) e rotas HTTP de provedores/modelos:**
  - *Arquivos:* `udh/web/routes_providers.py` (novo), `udh/web/routes_core.py`, `udh/web/server.py`, `tests/test_providers_and_credentials.py`, `tests/test_web_core_and_knowledge_api.py`.
  - Implementar `OpenRouterOAuthManager` (`POST /api/settings/providers/{provider_id}/oauth/start`, `GET /api/settings/providers/{provider_id}/oauth/{session_id}`, `GET /auth/openrouter/callback/{state}`), `GET /api/models` e `add_provider_flags` (`--allow-paid-llm`), com testes offline cobrindo PKCE `S256`, single-use, TTL, anti-CSRF/sub-recurso, cancelamento, erro upstream e ausência de vazamento de segredos.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_providers_and_credentials tests.test_web_core_and_knowledge_api`.
- [ ] **T5 — Encanamento em Discovery, `PLAN_RUN_NEXT` e CLI (fecha `MINOR 2` e `MINOR 3` do Change 1):**
  - *Arquivos:* `udh/discovery/discovery_flow.py`, `udh/web/routes_discovery.py`, `udh/web/routes_planning.py`, `udh/app.py`, `tests/test_discovery_flow.py`, `tests/test_web_discovery_and_specs_api.py`, `tests/test_web_planning_api.py`, `tests/test_app_cli.py`.
  - Conectar os 4 provedores pagos sob duplo opt-in (`--allow-paid-llm` + `allow_paid_usage=True`), propagar orçamento do cofre para `GatewayConfig`, suportar resolução dinâmica de `default_model` em Discovery e adicionar subcaso explícito de adulteração pós-inicialização de `default_model` em `tests/test_web_planning_api.py`.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec python3 -m unittest tests.test_discovery_flow tests.test_web_discovery_and_specs_api tests.test_web_planning_api tests.test_app_cli`.
- [ ] **T6 — Contrato OpenAPI `1.2.0` (`91` rotas / `98` operações) e paridade anti-drift:**
  - *Arquivos:* `contracts/udh-api.openapi.json`, `tests/test_openapi_contract.py`.
  - Atualizar schemas (`ProviderId`, `ProviderAuthMode`, `ProviderStatus`, `ConfigureProviderRequest`, `ModelsResponse`, `ProviderOAuthStartRequest`, `ProviderOAuthSessionResponse`), rotas (`91`/`98`) e testes ao vivo de contrato.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_openapi_contract tests.test_repo_structure`.
  - *Candidato `d9a8e1a`:* testes focados `5/5`; alinhar o schema das entradas OAuth aos validadores HTTP conforme R2/F-02.
- [ ] **T7 — Gates completos, revisão independente R2/F-02 e fechamento:**
  - [x] Gerar commit candidato isolado aos arquivos permitidos: `d9a8e1a`, com os 22 arquivos de produto previstos.
  - [x] Executar `structure` (`24/24`), ambas as entradas de conformance (`READY`), `pocs` (`4/4`) e suíte complementar (`606/606`, `0` skips).
  - [x] Confirmar os `50` ATs selados (`v1/v2/v5/v6`): `50/50` em rodada contínua, `714` auditorias, `0` falhas de infraestrutura e clone descartável removido. A reconferência sobre `d9a8e1a` reproduziu o resultado reportado pelo operador.
  - [ ] Obter revisão independente **R2/F-02** `PASS`. Parecer Antigravity `74a7a6e0` indisponível; a revisão limpa do OpenCode retornou `CHANGES_REQUESTED` (1 bloqueante, 6 maiores, 2 menores).
  - [ ] Resolver os achados do [resumo](verification-summary.json), definir no OpenSpec a cobertura verificável de custo por provedor e reapresentar o candidato aos gates e à revisão. O critério aprovado de orçamento continua sendo por execução, inclusive entre tentativas.
  - [x] Registrar os gates e o parecer de `d9a8e1a` em `verification-summary.json` (`<= 32 KiB`).
  - [ ] Após validação do novo candidato, obter aprovação humana do **Portão 2**, sincronizar a documentação ativa e integrar em `main` por fast-forward.

## Reteste R2/F-02 — seis achados maiores autorizados pelo usuário

1. **Uso confirmado:** aplicar teto em USD apenas ao OpenRouter, com custo reportado ao final. Configuração nova de teto para outros provedores é recusada; cofre existente continua legível e a execução com configuração incompatível falha fechada até a correção. Com teto ativo, uso incompleto ou não confirmado interrompe a execução e bloqueia chamadas posteriores. → Testes complementares de Gateway, cofre e configuração CLI.
2. **Admissão concorrente:** Gateway pago reserva uma chamada antes de encaminhar e libera a reserva apenas ao finalizar a contabilização. Uma chamada simultânea recebe `429` sem uso upstream. → Teste complementar de concorrência com sincronização explícita.
3. **Orçamento por execução:** `PLAN_RUN_NEXT` usa o mesmo registro SQLite privado, sem credenciais, por `run_id` em todas as tentativas. Uma reserva sem consumo confirmado após interrupção impede retomada paga no mesmo run. Limites são cumulativos; o Gateway não estima preço ou tokens do provedor antes da inferência. → Teste de duas tentativas e de reabertura com o mesmo `run_id`.
4. **Revogação de uso pago:** resolver novamente a credencial/opt-in antes de cada nova admissão; recusa não acessa o provedor. → Teste complementar de alteração no cofre durante a vida do Gateway.
5. **Revogação OAuth:** vincular a sessão à revisão da configuração do provedor; a gravação no cofre recusa revisão obsoleta mesmo se o provedor tiver sido removido e configurado de novo. → Teste complementar de mudança no cofre com troca em curso.
6. **Pi e Zen:** aplicar a sintonia remota de T1 ao Zen em `developer_python_stdlib`, preservando a proibição de ferramentas desse backend. → Teste complementar de janela, teto de saída, timeout e recusa de ferramentas.

O escopo usa apenas os arquivos já aprovados de Gateway, adaptador Pi, cofre, OAuth, orquestração, contrato HTTP e testes complementares correspondentes. Os dois achados menores não fazem parte desta autorização. O Portão 2 continua sujeito a gates e revisão independente sobre o candidato resultante.

- `95a715a`: focados `114/114`, repetição independente `31/31`, estrutura `24/24`, suíte completa `614/614` sem skips, conformance `READY`, POCs `4/4` e ATs selados `50/50` (`714` auditorias, `0` infra, clone descartável removido). R2/F-02 `CHANGES_REQUESTED` (`0` bloqueantes, `2` maiores, `2` menores).
- [ ] **Reteste de medição e Zen:** exigir medição no último evento JSON antes de `[DONE]`; um evento anterior não comprova o consumo final. Preservar `local_discovery_max_tokens` como teto efetivo de todos os pedidos Zen no Gateway; a sintonia T1 configura o Pi e não amplia esse teto. → Testes complementares de uso intermediário, uso final e payload capturado no upstream Zen.
- [ ] **Reteste de revogação antes do envio:** se o opt-in mudar depois da reserva e antes do envio upstream, devolver a reserva e gravar a auditoria antes do `403`. → Teste complementar com sincronização entre a abertura da conexão e a segunda checagem, seguido de outra tentativa com a mesma cota.
