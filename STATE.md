# Estado do projeto

29/12/2026. **`frontend-provider-settings-v1` (FE-28) integrado em `main` local após Portão 2 humano** (candidato `b2f4126`, fast-forward `1557a1a` → `e032d82`, incluindo base acoplada `5abc6f2`). Publicação em `origin/main` pendente.

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e evidências em [proposta](openspec/changes/frontend-provider-settings-v1/proposal.md) e [resumo de verificação](openspec/changes/frontend-provider-settings-v1/verification-summary.json).

## Confirmado

- **`main` local íntegra:** inclui Changes 1–11, `managed-local-git`, `b0e997b`, Core `758135d` (OpenAPI `1.2.0`, `91` rotas / `98` operações), workspace acoplado `5abc6f2` e FE-28 `b2f4126` (paridade `98/98`, painel `ProviderSettings` para 7 provedores, orçamento pago e remoção de teto USD legado, catálogos `/api/models` e `/api/models/free`, confirmação de remoção e OpenRouter OAuth 2.0 PKCE; `0` deps novas).
- **Gates de `b2f4126`:** frontend (`Node 24.24.0` offline) `lint`/`format:check`/`typecheck`/`build` + `48/48` testes (`10/10` arquivos, `0` skips); Firefox ESR offline no Core real `PASS` (`13s`); estrutura `24/24`; conformance `READY` (`pi`, `opencode`, `policy_v2_sha256` preservado); POCs `4/4`; complementares `615/615` (`0` skips); `50/50` ATs selados (`714` auditorias, `0` infra na rodada verificada, clone `/tmp` removido); R2/F-02 `PASS` (`0/0/1/3`, `02fb500f`).

## Pendente

- Publicação de `main` em `origin/main` aguarda comando explícito do usuário; próximo incremento requer proposta OpenSpec própria e Portão 1 humano.
- Worktree local `feat/frontend-coupled-workspace-v1` (sem código único restante) preservada intacta até decisão de limpeza; `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte entregue.
