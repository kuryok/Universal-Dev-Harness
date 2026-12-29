# Estado do projeto

29/12/2026. **`frontend-provider-settings-v1` (FE-28) verificado verde e com R2/F-02 `PASS` no candidato `b2f4126` (`feat/frontend-provider-settings-v1`); aguardando aprovação humana do Portão 2 para integração em `main`.** `main` local permanece intacta em `1557a1a`.

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e evidências em [proposta](openspec/changes/frontend-provider-settings-v1/proposal.md) e [resumo de verificação](openspec/changes/frontend-provider-settings-v1/verification-summary.json).

## Confirmado

- **`main` local íntegra (`1557a1a`):** inclui Changes 1–11, `managed-local-git`, frontend guiado de descoberta/planos, `b0e997b` e o Core `758135d` (OpenAPI `1.2.0`, `91` rotas / `98` operações, sete provedores, OAuth PKCE OpenRouter e orçamento por execução).
- **Candidato FE-28 `b2f4126` (8 arquivos permitidos, 0 deps novas, Core/OpenAPI/ATs intactos):** paridade `98/98` OpenAPI `1.2.0`, painel `ProviderSettings` para os 7 provedores, orçamento pago e remoção de teto USD legado, catálogos `/api/models` e `/api/models/free`, confirmação de remoção e OAuth 2.0 PKCE com validação estrita de `authorize_url` e polling seguro.
- **Gates de `b2f4126`:** frontend (`Node 24.24.0` offline) `lint`/`format:check`/`typecheck`/`build` + `48/48` testes (`10/10` arquivos, `0` skips); Firefox ESR offline no Core real `PASS` (`13s`, namespace isolado `lo`, fixture HTTPS); estrutura `24/24`; conformance `READY` (`pi`, `opencode`, `policy_v2_sha256` preservado); POCs `4/4`; complementares `615/615` (`0` skips); `50/50` ATs selados (`714` auditorias, `0` infra na rodada verificada, clone `/tmp` removido); R2/F-02 `PASS` (`0/0/1/3`, `02fb500f`).

## Pendente

- Aprovação humana do **Portão 2** de `frontend-provider-settings-v1` para integrar em `main` (e comando explícito para eventual publicação em `origin/main`).
- Worktree local `feat/frontend-coupled-workspace-v1` preservada intacta; `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte entregue.
