# Endurecimento de runtime LLM ao vivo (P0/P1)

- **Status:** concluído — verificado e integrado em `main` em 30/12/2026 após Portão 2 (sem push).
- **Branch:** `feat/live-llm-runtime-hardening-v1`, criada de `main` em `c4898c8`.
- **Delta:** [T1 — Correções P0/P1 de Descoberta, Gateway, CLI multi-projeto e Execução de Plano](t1-live-llm-runtime-hardening.md) · [Tarefas](tasks.md).

## Problema e resultado

A validação E2E ao vivo contra provedores reais (`opencode_zen_free` e `openrouter_free` via OAuth PKCE em `c4898c8`) comprovou quatro defeitos P0/P1 que inviabilizam ou degradam o uso real com LLMs:

1. **Crash CLI multi-projeto com Descoberta ([udh/app.py](../../../udh/app.py)):** `./bin/udh web --projects-root ... --discovery-backend ...` falha sempre na subida (`rc=1`) porque `ProjectRegistry` é instanciado sem `allowed_shared_credentials_dir=provider_store.root.resolve()`.
2. **P0 — Truncamento de Descoberta em `512` tokens ([udh/discovery/discovery_flow.py](../../../udh/discovery/discovery_flow.py), [udh/adapters/pi.py](../../../udh/adapters/pi.py)):** na rodada `discovery`, `base_max_tokens = 512` cortou **6/6** modelos OpenRouter `:free` que retornaram HTTP `200` (incluindo `liquid/lfm-3-1.7b:free`). O ajuste eleva provedores remotos não-Zen (`openrouter_free` e pagos) para `4096` (respeitando o teto `max_output_tokens` do cofre nos pagos; mantendo `local_discovery` em `512`/`2048` e `opencode_zen_free` em `2048`) e permite até `4096` no modo descoberta remota do `PiAdapter`.
3. **Propagação segura de erros reais do Gateway ([udh/execution/gateway.py](../../../udh/execution/gateway.py), [udh/discovery/discovery_flow.py](../../../udh/discovery/discovery_flow.py), [udh/web/jobs.py](../../../udh/web/jobs.py), [udh/planning/plan_orchestrator.py](../../../udh/planning/plan_orchestrator.py)):** `provider_http_429`/`502`/`400`, truncamento (`finish_reason=length`) e `run_budget_exceeded` hoje colapsam em `400 DISCOVERY_FLOW_ERROR` ou `AGENT_STREAM_INTERRUPTED`. Esta change registra `retry_after_seconds` inteiro limitado (`0..86400`) e `finish_reason` em allowlist na auditoria JSONL (mantendo `DEF-04` e `verdict='real_stream_complete'`), mapeia falhas de Descoberta para códigos públicos fechados (`PROVIDER_RATE_LIMITED`, `PROVIDER_UPSTREAM_ERROR`, `PROVIDER_REQUEST_REJECTED`, `DISCOVERY_OUTPUT_TRUNCATED`) em `discovery_error_details(exc)` sem alterar `udh/web/server.py`, e evidencia `run_budget_exceeded` / `provider_http_429` / `provider_http_5xx` no `summary` do `PlanOrchestrator` somente após a checagem de negação de política.
4. **Inventário de workspace e `max_calls` no `PLAN_RUN_NEXT` ([udh/planning/plan_orchestrator.py](../../../udh/planning/plan_orchestrator.py), [udh/web/routes_planning.py](../../../udh/web/routes_planning.py)):** no ticket raiz, o `Pi` (`read`, `write`, `edit`, sem `list`/`glob`) queimou 10/16 chamadas sondando um workspace vazio e morreu no call #17 (`429 run_budget_exceeded`). Esta change injeta um inventário determinístico e limitado do workspace (`workspace_empty`, `workspace_file_count`, `workspace_files` até `100` caminhos relativos ordenados, `workspace_files_truncated`) sem conteúdo de arquivo nem caminho do host, eleva o `max_calls` padrão de `_openrouter_gateway_factory` de `16` para `32`, e adiciona a flag opcional `--plan-gateway-max-calls` (`1..64`, aceita apenas com `openrouter_free` ou `stub`; recusada em backends pagos para preservar o orçamento do cofre).

## Fronteiras e integridade

- **Zero arquivos protegidos alterados:** `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/web/server.py` e `runtime/*.json` permanecem intactos (`policy_v2_sha256` preservado).
- **Zero novas dependências**, **zero migrações SQLite**, **zero alterações em `bootstrap/slice1/**`** e **OpenAPI `1.5.0` (`97` rotas / `105` operações) preservado**.

## Fora de escopo

Suporte a tool-calling / planos no `opencode_zen_free`; troca do padrão `--schema-version` (`4` → `13`); exposição CLI/HTTP de `plan_context_refs`; anexação de `git_dir`/`docs_root` por projeto (`FE-23 T2`); mudanças no frontend; alteração de limites de `objective` em `udh/planning/ticket_plan.py`; alteração do contrato OpenAPI ou de testes de aceite selados em `bootstrap/slice1/**`.

## Portões

- **Portão 1:** aprovado em 30/12/2026 pela instrução humana "Corrija diretamente no código, valide, se passar verde integre a main." (proposta, [delta](t1-live-llm-runtime-hardening.md) e lista fechada de `13` arquivos: `7` em `udh/` + `6` em `tests/`).
- **Portão 2:** cumprido em 30/12/2026: candidato `8bb83cf`, gates oficiais verdes (`structure` `27/27`, `test` `641/641` com `0` skips, `conformance` `READY`, `pocs` `4/4`, `50/50` ATs selados com `0` falhas de infraestrutura), re-checagem ao vivo da Descoberta OK (draft bloqueado por `response_budget_exceeded` do Gateway, registrado no [resumo](verification-summary.json)), revisão independente R2/F-02 `PASS` (`0/0/2/4`) e `verification-summary.json` (`<= 32 KiB`). Integrado em `main` via fast-forward local (sem push) conforme autorização humana condicional.
