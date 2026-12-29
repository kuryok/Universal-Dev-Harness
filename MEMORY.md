# UDH — retomada curta

29/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local integrada com provedores LLM externos, OAuth PKCE OpenRouter e orçamento por execução (candidato `758135d`, fast-forward `6bea001`, OpenAPI `1.2.0` `91/98`, Portão 2 humano em 29/12/2026).
- Gates de `758135d`: estrutura `24/24`, `615/615` complementares sem skips, conformance `READY`, POCs `4/4`, ATs selados `50/50` e R2/F-02 `PASS` (`0/0/2`, focados independentes `32/32`). [Evidências](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json)

## Próximo item
- [FE-28](openspec/changes/frontend-provider-settings-v1/proposal.md): Portão 1 aprovado e T0 concluído. Retomar T1 em sessão limpa na branch `feat/frontend-provider-settings-v1`, worktree `/tmp/opencode/udh-frontend-provider-settings`.
- Referência local `5abc6f2` (`prep/frontend-provider-settings-base`): frontend acoplado, `RuntimeView` e `api.core`, com Core/OpenAPI de `1557a1a`. Revisar o delta de produto da feature a partir dessa referência.
- [Verificação de T0](openspec/changes/frontend-provider-settings-v1/tasks.md#verificação-da-base-t0): Node 24.24.0, npm 11.20.0 offline; lint, formato, tipos, build e estrutura verdes. Testes 34/35: paridade herdada espera 95 operações; o contrato tem 98, com três rotas de T1 ainda ausentes.
- `main` local está à frente de `origin/main`; publicação aguarda autorização explícita.
