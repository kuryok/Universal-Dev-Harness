# Provedores, modelos e OpenRouter OAuth no frontend

**Estado:** `MERGED_TO_MAIN` — Portão 1 humano em 29/12/2026; Portão 2 aprovado em 29/12/2026 e integrado em `main` local por fast-forward (`1557a1a` → `e032d82`, candidato `b2f4126`). **Branch:** `feat/frontend-provider-settings-v1`.

**Base do Core:** `main` local `1557a1a`, candidato `758135d`, [OpenAPI 1.2.0](../../../contracts/udh-api.openapi.json), 91 rotas e 98 operações.

**Base do frontend (T0):** `5abc6f210e05f7777e0e27bec432eb807ba889d6`, referência local em `prep/frontend-provider-settings-base`, incorporada à branch da feature por fast-forward. O commit preserva os deltas selecionados da worktree `feat/frontend-coupled-workspace-v1` sobre `3b6c958`: `RuntimeView`, `api.core`, a estrutura acoplada da aplicação, testes e configurações TS/Vite/Vitest. O Core e o contrato permanecem idênticos a `1557a1a`. A branch de preparação serve apenas como referência.

**Delta da feature:** as mudanças de produto de T1–T3 serão revisadas em relação a `5abc6f2` e obedecem à lista fechada abaixo. A [evidência de T0](tasks.md#verificação-da-base-t0) registra a diferença herdada de paridade com o OpenAPI 1.2.0.

## Objetivo

Completar o painel “Cofre de Provedores” de FE-28 para os sete provedores do Core. A pessoa pode configurar, testar, remover, consultar e escolher modelos; pode ainda conectar o OpenRouter via OAuth PKCE, e configurar o orçamento e o consentimento dos provedores pagos. Não criar uma segunda tela nem mudar as abas de Descoberta, Planos ou Jobs.

## Fluxos e contrato

| Fluxo | Rotas da mesma origem | Comportamento |
|---|---|---|
| Ver configuração e diagnóstico | `GET /api/settings/providers`, `POST /api/settings/providers/{provider_id}/test` | Exibir modo, disponibilidade, autenticação, modelo, presença da chave e diagnóstico retornados pelo Core. “Testar” é uma ação explícita. |
| Salvar ou remover configuração | `PUT` e `DELETE /api/settings/providers/{provider_id}` | Usar os campos aceitos por cada provedor. Omitir a chave em branco ao atualizar; só enviar uma nova chave quando fornecida. Confirmar a remoção antes de enviá-la e atualizar o painel a partir da resposta do Core. |
| Consultar e escolher modelos | `GET /api/models?provider=...` e `GET /api/models/free?provider=...` | A consulta existente de gratuitos continua restrita aos três IDs antigos. A consulta geral usa os sete IDs e só ocorre por ação explícita. Selecionar um item preenche `default_model`; salvar é uma ação separada. Exibir estado vazio ou diagnóstico sem manter a lista de outro provedor. |
| Orçamento e consentimento pago | `PUT /api/settings/providers/{provider_id}` | Mostrar `allow_paid_usage`, `max_calls_per_run` (1–64), `max_output_tokens` (64–16384) e `max_total_tokens_per_run` (1000–1000000) somente para os quatro pagos. USD (0,01–25 ou `null`) só é editável no `openrouter` pago. Se um legado de outro provedor ainda tiver teto em USD, oferecer remoção com `null`. Informar que o consentimento local não substitui a opção de inicialização `--allow-paid-llm`; não inferir se ela está habilitada. O teto acumulado impede chamadas posteriores e não é uma estimativa prévia da cobrança. |
| Conectar no OpenRouter | `POST /api/settings/providers/{provider_id}/oauth/start`, `GET /api/settings/providers/{provider_id}/oauth/{session_id}` | Apenas `openrouter_free` e `openrouter`, quando `oauth_supported` é verdadeiro. Enviar `{}` no gratuito e `confirm_paid_usage` somente no pago, com consentimento explícito. A UI recebe a URL pronta do Core, oferece abertura explícita em nova aba e acompanha `PENDING`, `COMPLETED`, `FAILED` e `EXPIRED`. Ao terminar, atualizar o cofre; mostrar diagnóstico e nova tentativa quando aplicável. Fechar o painel interrompe a consulta local, sem prometer cancelamento no Core. |

Os IDs são `local_discovery`, `openrouter_free`, `opencode_zen_free`, `openrouter`, `openai`, `anthropic` e `gemini`. A UI não troca o provedor ativo de um plano ou da descoberta: essas opções pertencem à inicialização do Core.

## Segurança e acessibilidade

- Reutilizar o cliente da aplicação com `X-UDH-Token` somente na API local. Não chamar LLMs ou o callback OAuth pelo cliente HTTP do navegador. O link de autorização só abre `https://openrouter.ai/auth`, após validação exata de origem e caminho, sem credenciais na URL e com `noopener`/`noreferrer`. Não montar a URL de callback nem anexar o token da UI. O Core trata o retorno em navegação top-level.
- Usar campo de senha para a chave e estado apenas em memória. Limpar o campo após salvar e ao trocar de provedor ou sair do painel. Sessão OAuth e URL ficam em memória, sem logging, cache de navegação próprio ou armazenamento persistente. Não mostrar o corpo bruto de respostas ou segredos nos diagnósticos.
- Manter polling limitado à sessão selecionada e encerrá-lo no estado terminal, na saída do painel ou quando o Core recusar a sessão. Tratar `401`/`403` pelo fluxo existente de autorização; apresentar `409`/`503` e resultados expirados como ações recuperáveis. Atualizações atrasadas de uma sessão não podem sobrescrever a seleção atual.
- Reusar controles e estilos do painel existente. Campos têm rótulo e erro associados; ações funcionam por teclado; estados de carregamento, erro e sucesso têm texto e não dependem só de cor.

## Escopo fechado

Arquivos de produto e testes permitidos após Portão 1:

- `frontend/src/api/types.ts`
- `frontend/src/api/endpoints/core.ts`
- `frontend/src/api/endpoints.test.ts`
- `frontend/src/features/runtime/RuntimeView.tsx`
- `frontend/src/features/runtime/ProviderSettings.tsx` (separação do painel existente)
- `frontend/src/features/runtime/ProviderSettings.test.tsx`
- `frontend/src/features/views.test.tsx`
- `frontend/tests/backend-live.test.ts`

Documentação permitida: este `proposal.md`, `tasks.md` e, após verificação, `verification-summary.json`, além de `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`, `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md` e `docs/frontend/FRONTEND-API-CONTRACT.md` para registrar o recorte entregue. Sem dependências novas, mudanças de Core/OpenAPI, alteração de aceites selados, integrações paralelas nem correção das duas dívidas menores do backend neste change.

## Critérios verificáveis

1. A tela trata os sete IDs com tipos compatíveis com o Core; listagem, teste e remoção exibem o estado retornado, e os três fluxos antigos continuam passando. → Testes do cliente, `ProviderSettings.test.tsx` e `views.test.tsx`.
2. O formulário pago valida limites, não envia campos de um modo para outro e distingue chave ausente, consentimento e teto em USD; teto legado incompatível pode ser removido. → Testes de payload e interface por provedor.
3. Os catálogos geral e gratuitos usam as rotas corretas, tratam falha/vazio e só aplicam o modelo quando o usuário salva. → Testes de cliente e UI, incluindo troca rápida de provedor.
4. OAuth só aparece para os dois OpenRouter; recusa URL fora da origem/caminho, acompanha os quatro estados e não envia token ou chave à navegação externa. → Testes de payload, link e polling, incluindo respostas antigas, `401`/`403` e expiração.
5. Frontend passa lint, formato, tipos, testes e build. Uma execução de navegador contra o Core real confirma cofre, catálogo, consentimento e retorno OAuth com troca HTTPS simulada e credenciais de teste; front isolado ou serviços externos reais não substituem essa verificação. → Gate final em [tasks.md](tasks.md).
