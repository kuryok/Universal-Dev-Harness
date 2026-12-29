# Tarefas — `e2e-protected-access-and-openrouter-wiring`

**Estado:** `APPROVED_GATE_1` (Portão 1 aprovado pelo usuário em 29/12/2026).
**Branch prevista de implementação:** `fix/e2e-protected-access-and-openrouter-wiring` (execução em agente/subagente com contexto fresco após aprovação). [Proposta](proposal.md)

## Tarefas

- [x] **T0 — Portão 1 humano:** aprovar escopo, lista fechada de arquivos permitidos (incluindo a linha única em `udh/web/server.py`) e critérios de aceite de [proposal.md](proposal.md) (aprovado em 29/12/2026).
- [x] **T1 — Correção de acesso protegido B3.8 (`udh/web/protected_access.py`):**
  - Ajustar validação em `handle_protected_request()` para distinguir navegação top-level legítima em `GET /_udh/auth?grant=...` (`Sec-Fetch-Dest: document`, `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Site` em `same-origin`/`none`/`cross-site`) de sub-recursos/iframes (`403`) e de requisições mutantes (`Origin` + `Sec-Fetch-Site: same-origin` estritos).
  - Adicionar testes de regressão em `tests/test_protected_access.py` cobrindo `Sec-Fetch-Site: none`/`cross-site` com `document`/`navigate` (`303`), bloqueio de `Sec-Fetch-Dest: image`/`empty`/`iframe` (`403`), bloqueio de `Origin` malicioso (`403`) e preservação de bloqueio em `POST` cross-site (`403`).
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_protected_access tests.test_web_delivery_api`.
- [x] **T2 — `openrouter_free` em `DiscoveryFlow` e `PiAdapter` (`udh/discovery/discovery_flow.py`, `udh/adapters/pi.py`, `udh/web/routes_discovery.py`):**
  - Suportar `backend='openrouter_free'` e `DiscoveryConfig.for_openrouter_free(...)` em `DiscoveryFlow`, mantendo exigência de modelo `:free`, `allow_tools=False`, redação e `secret_resolver`.
  - Incluir `openrouter_free` (com `allowed_tools == ()`) no `discovery_mode` de `PiAdapter.run()`.
  - Expor `--discovery-backend openrouter_free` em `add_discovery_flags` / `build_cli_discovery_config` resolvendo segredo exclusivamente via `provider_store.secret_resolver('openrouter_free')`.
  - Adicionar testes em `tests/test_discovery_flow.py` e `tests/test_web_discovery_and_specs_api.py`.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec python3 -m unittest tests.test_discovery_flow tests.test_web_discovery_and_specs_api`.
- [x] **T3 — `openrouter_free` em `PLAN_RUN_NEXT` (`udh/web/routes_planning.py`, `udh/app.py`, `udh/web/server.py`):**
  - Estender `--plan-gateway-backend` para `('stub', 'openrouter_free')` e adicionar `--plan-gateway-model` (validando `:free`, com fallback opcional ao `default_model` do cofre B1.5).
  - Encaminhar `provider_store=provider_store` para `planning_cli_options(...)` em `udh/app.py` e `udh/web/server.py`.
  - Adicionar testes em `tests/test_web_planning_api.py` e `tests/test_app_cli.py` cobrindo configuração válida, rejeição de modelo pago/sem `:free` e falha fechada sem credencial no cofre.
  - *Verificação:* `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_web_planning_api tests.test_app_cli tests.test_openapi_contract`.
- [ ] **T4 — Gates completos + ensaio Firefox real:**
  - Rodar `scripts/dev.py structure`, `scripts/dev.py conformance`, `scripts/dev.py pocs`, suíte complementar completa (`0` skips em Linux com Podman + OpenSpec), `50/50` ATs selados (`0` infra) e validação real no Firefox de abertura de `a-<id>.localhost` em nova aba.
- [ ] **T5 — Revisão independente R2/F-02 e fechamento:**
  - Submeter o commit candidato à revisão independente R2/F-02 em subagente limpo (`PASS`), registrar `verification-summary.json` (`<= 32 KiB`), sincronizar `STATE.md`/`MEMORY.md` e aguardar aprovação do **Portão 2** para integração em `main`.
