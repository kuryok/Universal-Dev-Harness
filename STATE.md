# Estado do projeto

30/12/2026. **Hardening de runtime LLM ao vivo (`live-llm-runtime-hardening-v1`) verificado e integrado em `main` após Portão 2.** [Proposta](openspec/changes/live-llm-runtime-hardening-v1/proposal.md) · [Delta](openspec/changes/live-llm-runtime-hardening-v1/t1-live-llm-runtime-hardening.md) · [Tarefas](openspec/changes/live-llm-runtime-hardening-v1/tasks.md) · [Resumo](openspec/changes/live-llm-runtime-hardening-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` avança de `c4898c8` (FE-23 T1, OpenAPI **`1.5.0`**, `97` rotas / `105` operações) com o candidato `8bb83cf`; integração local via fast-forward, sem push.

## Confirmado

- **`main`:** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4`, FE-25 T1 `5b40360`, FE-25 T2 `b8ffaf4`, **FE-23 T1** `383e9b6` (OpenAPI `1.5.0` `97/105`) e **hardening LLM** `8bb83cf` (13 arquivos permitidos: `7` em `udh/` + `6` testes; `0` deps novas; `0` arquivos protegidos alterados; sem migração SQLite).
- **Gates em `8bb83cf`:** estrutura `27/27`, conformance `READY` (`pi` `1.2.0`, `opencode` `1.18.35`), POCs `4/4`, complementar `641/641` (`58` módulos, `0` skips, `338.783s`), `50/50` ATs selados (`714` auditorias, `0` infra) e R2/F-02 `PASS` (`0/0/2/4`).
- **Ao vivo em `/tmp/udh-live` (pós-fix):** Descoberta Round 1 `SUCCEEDED` em `7,02s` (`827` completion tokens, `finish_reason=stop`, `$0.00`); draft não concluiu — tentativa 1 `DISCOVERY_FLOW_ERROR` (provável resposta fora do contrato, `finish_reason=stop`) e tentativa 2 `502 PROVIDER_UPSTREAM_ERROR` com `verdict=response_budget_exceeded` (`262373` bytes SSE > teto `262144` do Gateway). FE-25/handoff não alcançados.

## Próxima tarefa

- Propor T0 para o teto de resposta do Gateway que bloqueou o draft ao vivo e/ou retomar o E2E FE-25/handoff; depois escolher `FE-23 T2`, `FE-24` ou `FE-26`.
