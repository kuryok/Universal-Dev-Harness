# Tarefas — `frontend-provider-settings-v1`

**Estado:** `APPROVED` — Portão 1 humano em 29/12/2026. [Proposta e lista fechada de arquivos](proposal.md)

- [x] **T0 — Aprovar escopo e fixar a base do painel.** Portão 1 registrado. Referência `5abc6f210e05f7777e0e27bec432eb807ba889d6` com `RuntimeView`, `api.core` e testes, sobre o Core `1.2.0` integrado. Base em commit separado do delta da feature; worktree de origem preservada.
- [x] **T1 — Cliente e projeções de provedores (30–60 min).** Tipar status, orçamento, modelos e sessão OAuth; expor catálogo geral, início/consulta de OAuth e payloads condicionais em `api.core`. Preservar `/api/models/free` e os fluxos atuais. Verificado no candidato `b2f4126` (`98/98` operações OpenAPI `1.2.0`).
- [x] **T2 — Painel de configuração (30–60 min).** Reaproveitar o painel em `RuntimeView`, separar `ProviderSettings`, completar status, catálogo, configuração, teste e remoção, com validação de orçamento, consentimento e estados de erro. Verificado no candidato `b2f4126`.
- [x] **T3 — OAuth e navegação (30–60 min).** Incluir `Conectar OpenRouter`, validar o link, acompanhar a sessão e atualizar o painel no estado terminal, sem modificar callback, CSP ou inicialização do Core. Verificado no candidato `b2f4126`.
- [ ] **T4 — Verificação e Portão 2.** Todos os gates técnicos, ensaio offline Firefox ESR contra o Core real e revisão independente R2/F-02 `PASS` (`0/0/1/3`) concluídos sobre `b2f4126` e registrados em [verification-summary.json](verification-summary.json). **Aguardando aprovação humana do Portão 2 para integração em `main`.**

## Verificação da base (T0)

- `e25117a` → `5abc6f2` (`--ff-only`): 23 adições, 9 modificações e 16 deleções explícitas, somente em `frontend/src/`, `frontend/tests/`, `tsconfig.node.json`, `vite.config.ts` e `vitest.config.ts` do frontend. Arquivos copiados conferidos byte a byte; Core, contrato e lockfile idênticos aos de `1557a1a`.
- Node `24.24.0` (faixa aprovada: 24.x), npm `11.20.0`. Instalação com cache local: `npm ci --offline --ignore-scripts --no-audit --no-fund --engine-strict`, em `frontend/`. Passaram `lint`, `format:check`, `typecheck`, `build` e `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` (24/24, na raiz). Rodar `build` antes de `test`; o teste com Core real usa `dist/` e deve rodar com `HOME` e XDG temporários para isolar o cofre de teste.
- `npm run test`: 34/35, incluindo os dois testes funcionais com o Core real e `dist/` servido diretamente em loopback. A asserção herdada em `tests/backend-live.test.ts` espera 95 operações do OpenAPI 1.1.0 da origem; o OpenAPI 1.2.0 tem 98. A comparação confirmou três operações ainda ausentes no cliente: `GET /api/models`, `POST /api/settings/providers/{provider_id}/oauth/start` e `GET /api/settings/providers/{provider_id}/oauth/{session_id}`. O teste foi mantido como recebido; essas rotas estão no escopo de T1.
- `e25117a` tinha 93 testes passando. A refatoração local substitui suítes anteriores pelos testes acoplados; a contagem de T0 não comprova equivalência de cobertura. Proxy de desenvolvimento do Vite, ensaio em navegador e gates completos do Core não executados em T0.
