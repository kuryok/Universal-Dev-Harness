# Estado do projeto

29/12/2026. **`external-llm-providers-oauth-and-remote-tuning` integrado em `main` local após Portão 2 humano** (candidato `758135d`, fast-forward em `6bea001`). Publicação pendente.

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e evidências em [proposta](openspec/changes/external-llm-providers-oauth-and-remote-tuning/proposal.md) e [resumo de verificação](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json).

## Confirmado

- **`main` local íntegra:** inclui Changes 1–11, `managed-local-git`, frontend guiado de descoberta e planos, a correção de acesso protegido `b0e997b` e o Core `758135d`. O OpenAPI `1.2.0` (`91` rotas / `98` operações) expõe sete provedores, OAuth PKCE do OpenRouter e orçamento por execução; zero dependências novas.
- **`758135d` verificado:** estrutura `24/24`, `615/615` complementares sem skips, conformance `READY`, POCs `4/4`, ATs selados `50/50` (`714` auditorias, zero infra, clone removido) e R2/F-02 `PASS` (`0` bloqueantes, `0` maiores, `2` menores OAuth). Focados independentes `32/32`.

## Pendente

- Frontend: [FE-28 — provedores, modelos e OAuth](openspec/changes/frontend-provider-settings-v1/proposal.md) com Portão 1 aprovado e T0 concluído na branch `feat/frontend-provider-settings-v1`. Referência local do painel `RuntimeView`/`api.core`: `5abc6f2`, separada do delta da feature. Próximo: T1, em sessão limpa.
- [Gates da base](openspec/changes/frontend-provider-settings-v1/tasks.md#verificação-da-base-t0): lint, formato, tipos, build e estrutura 24/24 passaram; testes 34/35. A asserção herdada de paridade espera 95 operações e o OpenAPI 1.2.0 tem 98; as três operações ausentes estão no recorte de T1.
- Publicação de `main` em `origin/main` aguarda comando explícito do usuário; `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte entregue.
