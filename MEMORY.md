# UDH — retomada curta

29/12/2026. Ler AGENTS/STATE e conferir Git; memória não aprova requisitos.

## Confirmado
- `main` local integrada com provedores LLM externos, OAuth PKCE OpenRouter e orçamento por execução (candidato `758135d`, fast-forward `6bea001`, OpenAPI `1.2.0` `91/98`, Portão 2 humano em 29/12/2026).
- Gates de `758135d`: estrutura `24/24`, `615/615` complementares sem skips, conformance `READY`, POCs `4/4`, ATs selados `50/50` e R2/F-02 `PASS` (`0/0/2`, focados independentes `32/32`). [Evidências](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json)

## Próximo item
- Aguardar Portão 1 do [FE-28](openspec/changes/frontend-provider-settings-v1/proposal.md), branch `feat/frontend-provider-settings-v1`. Retomar T0 para fixar o commit revisável do `RuntimeView` local em `feat/frontend-coupled-workspace-v1` sobre a base Core `1.2.0`.
- `main` local está à frente de `origin/main`; publicação aguarda autorização explícita.
