# UDH — Arquitetura Proposta de Frontend (`FRONTEND-ARCHITECTURE.md`)

> **Atualização de governança — 14/12/2026:** o [Change 11](../../openspec/changes/frontend-guided-shell-v1/proposal.md) implementou a T1: saúde do ambiente, lista paginada e detalhe de execuções, por três GETs aprovados. Stack e versões da T1 estão aprovadas no seu delta; bibliotecas e superfícies adicionais desta análise continuam propostas. Portão 2 aprovado e integração/publicação em main comprovadas em 14/12/2026 após gates atuais e revisão independente PASS. Estado operacional em [STATE](../../STATE.md); evidências atuais e ferramentas no [change de engenharia](../../openspec/changes/frontend-engineering-environment/proposal.md). As análises e contagens históricas abaixo não são inventário atual nem requisitos adicionais.


> **Status normativo:** Este documento apresenta uma **PROPOSTA ARQUITETURAL PRELIMINAR SUJEITA À APROVAÇÃO HUMANA E ESPECIFICAÇÃO EM CHANGES OPENSPEC**. A lista abaixo é uma proposta ampla; somente o subconjunto e as versões da T1 foram aprovados no Change 11. A emenda de provisionamento desse change é explícita e limitada.

---

## 1. Princípios Arquiteturais Invioláveis

O frontend guiado do Universal Dev Harness (UDH) deve ser projetado como **camada de apresentação e interação sobre o Core determinístico**, obedecendo estritamente às invariantes do baseline (`ADR-001..028`, `B1.7`, `B1.8`, `B3.6`, `B3.10`, `F-01..F-06`, `UX-01..04`):

1. **Autoridade exclusiva do Core (`ADR-001`, Regra 1):** O frontend **nunca** decide se um run pode iniciar, concluir, entregar, aprovar dependência ou pular revisão. Botões de ação são derivados dos campos autoritativos devolvidos pelo Core (ex.: `delivery.can_deliver`, `run.state`, `policy.decision`, `expose_package_list`) e qualquer recusa do backend prevalece.
2. **Zero duplicação de regras de negócio:** Validações no cliente limitam-se a higiene de formulário e aderência ao contrato de transporte (`Zod`). A validação real de transições, DAG, hashes, políticas e gates pertence exclusivamente ao Core.
3. **Sem acesso direto ao SQLite, Git ou `TrustStore`:** Toda leitura e mutação ocorre exclusivamente via API HTTP loopback em `127.0.0.1:<port>` autenticada com `X-UDH-Token`.
4. **Sem segundo orquestrador:** O frontend **não** coordena agentes, **não** encadeia automaticamente `verify → smoke → deliver` sem confirmação/orquestração do Core e **não** fala diretamente com provedores LLM ou registries de pacotes.
5. **Dualidade Guiada + Engenharia (`B1.8`, `UX-01..03`, `ADR-025`, `B2.5`):** A mesma aplicação suporta **Modo Guiado (Iniciante)** por padrão — linguagem simples, progresso em etapas, cards de 4 campos `ADR-025`, ocultação de listas técnicas de pacotes quando `expose_package_list=false` — e **Modo Engenharia (Avançado)** sob revelação progressiva, ativando layout com múltiplos painéis, explorador, editor, diffs, grafo DAG e auditoria detalhada.
6. **Segurança local-first (`B1.7`, `B3.6`):**
   - Token de sessão (`#token=...`) mantido **exclusivamente em memória JS** e imediatamente removido da barra de endereço (`history.replaceState`); nunca em `cookie`, `localStorage` ou `sessionStorage`.
   - Zero requisições para CDNs externas, fontes remotas ou telemetria; bundle 100% offline.
   - Conteúdo vindo de `docs/`, `skills/`, diffs ou saída de agentes é tratado como **dado não confiável** (`trust_boundary.trust_level === 'untrusted'`), renderizado com escape rigoroso (nunca `dangerouslySetInnerHTML` com HTML cru) e sem capacidade de acionar comandos.
   - Preview do app gerado sempre em origem isolada `http://p-<24hex>.localhost:<port>` com grant one-time e sem jamais enviar `X-UDH-Token`; suporte a `tab` (padrão seguro) e `iframe` (com fallback automático se o navegador bloquear cookies em iframe cross-site).
7. **Separação física do Core:** Nenhum arquivo `.js`, `.ts`, `.css` ou `.html` entra sob `udh/` (preservando a regra "somente `.py` sob `udh/`"). Todo código frontend viverá em diretório próprio (ex.: `frontend/`).

---

## 2. Avaliação Crítica da Stack Proposta (Propostas Sujeitas à Aprovação Humana)

Somente o subconjunto e as versões da T1 foram aprovados no Change 11. As demais escolhas da lista permanecem propostas. Cada opção foi avaliada quanto a necessidade real, compatibilidade com as restrições do UDH (offline, CSP `script-src 'self'`, `style-src 'self'`, `B1.7`) e custo de manutenção/bundle.

| Tecnologia | Necessidade | Compatibilidade com Restrições UDH (Offline / CSP / `B1.7`) | Custo (Bundle / Manutenção) | Recomendação (Proposta) |
|---|---|---|---|---|
| **React 19 / 18** | Alta — UI rica orientada a estado, painéis e fluxos guiados | Total (sem `eval`, sem CDN, build estático puro) | Baixo-médio (~45 KiB gzip) | **Adotar (Fase 1)** |
| **TypeScript (strict)** | Alta — tipagem dos contratos complexos do Core (`Run`, `Delivery`, `DAG`, `ADR-025`) | Total (somente build-time) | Baixo (alto retorno contra drift) | **Adotar (Fase 1)** |
| **Vite** | Alta — empacotamento local 100% offline, code-splitting por rota/painel, workers locais | Requer configuração explícita de assets/workers locais; no dev server proxy loopback deve preservar `Host`/`Origin`/`X-UDH-Token` | Baixo | **Adotar (Fase 1)** |
| **shadcn/ui (Radix + Tailwind)** | Alta — componentes acessíveis, código próprio versionado no repo (sem caixa-preta) | **Atenção CSP:** Tailwind gera CSS estático (`style-src 'self'` OK); verificar que componentes Radix/Popper não injetem `<style>` inline bloqueados por `style-src 'self'` | Baixo-médio (código sob posse do projeto) | **Adotar (Fase 1)** |
| **TanStack Query** | Alta — cache de estado do servidor, invalidação pós-mutação, polling adaptativo e retry seguro (somente em `GET`, nunca retry cego sem `request_id` em `POST`) | Total | Baixo (~14 KiB gzip) | **Adotar (Fase 1)** |
| **Zustand** | Média-alta — estado estritamente visual/efêmero (modo Guiado vs Engenharia, painel ativo, seleção, layout, rascunhos) | Total | Muito baixo (~1 KiB gzip) | **Adotar (Fase 1)** |
| **Zod** | Alta — validação defensiva na borda do API Client contra respostas divergentes e geração/validação de formulários | Total (sem `eval`/`new Function` na v3/v4 padrão) | Baixo (~13 KiB gzip) | **Adotar (Fase 1)** |
| **Vitest** | Alta — testes unitários/integração rápidos alinhados ao Vite | Total (dev-only) | Baixo | **Adotar (Fase 1)** |
| **MSW (Mock Service Worker)** | Alta — desenvolvimento/testes de contrato em paralelo enquanto endpoints C.1/C.2 são especificados | **Atenção:** usar em Vitest (Node) e modo dev explícito; **nunca** empacotar `mockServiceWorker.js` no build de produção servido pelo Core | Baixo-médio (requer disciplina para não divergir do backend) | **Adotar (Fase 1, dev/test only)** |
| **Playwright** | Alta — E2E real no navegador contra `GuidedWebServer` verificando `B1.7`, CSP, isolamento `p-<id>.localhost` e fluxos completos | Requer binário local do navegador em ambiente de teste (já há precedente de checagem offline em Firefox) | Médio (infra de CI/WSL2) | **Adotar (Fase 1 para smoke/segurança E2E)** |
| **React Flow (`@xyflow/react`)** | Média-alta — excelente para visualizar DAG de tickets (`ticket_plans`), dependências e status `F-05` | **Atenção CSP:** usa estilos CSS estáticos + transforms via CSSOM; validar em navegador real sob `style-src 'self'` (sem `'unsafe-inline'`) | Médio (~60–90 KiB gzip, lazy-loaded) | **Adotar na Fase 2 (lazy-load ao expor `/api/plans/*`)** |
| **Dockview** | Média — útil **apenas** no Modo Engenharia para painéis acopláveis/redimensionáveis (editor, terminal de logs, preview, DAG) | **Atenção CSP:** validar estilos dinâmicos sob `style-src 'self'`; **desnecessário** no Modo Guiado (onde layout linear simples reduz carga cognitiva `UX-04`) | Médio (~45 KiB gzip + complexidade de persistência de layout) | **Adiar para Fase 3 (Modo Engenharia) ou substituir por split-panes simples (`react-resizable-panels`) na Fase 2** |
| **Monaco Editor** | Média — útil para inspeção/diff/edição de código e documentos OpenSpec no Modo Engenharia | **Restrição severa de CSP e peso:** bundle ~2–5 MiB; workers exigem `worker-src 'self'` (sem `blob:`) e estilos dinâmicos frequentemente conflitam com `style-src 'self'` restritiva de `udh/web/server.py:127`! | **Alto** (peso + empacotamento offline de workers + CSP) | **Adiar para Fase 3 (lazy-load dedicado) — avaliar CodeMirror 6 como alternativa mais leve e mais amigável a CSP estrita** |
| **AI Elements** | Baixa no curto prazo — componentes prontos de chat agêntico (mensagens, blocos de raciocínio/ferramentas) | **Risco de acoplamento:** ecossistema voltado a Vercel AI SDK/Next.js; não usar runtime do Vercel AI SDK nem dependências externas; só aproveitar templates visuais copiados e adaptados ao contrato UDH se/quando existir chat no backend | Médio (risco de acoplamento e manutenção de fork) | **Opcional / Adiar para Fase 4** (quando chat contextual existir no backend); na Fase 2 usar componentes simples próprios em `shadcn/ui` para rodadas `DISC-01` |

### Alerta Específico sobre CSP (`udh/web/server.py:124-135`)
A CSP atual da UI em `udh/web/server.py:124-135` define:
`default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src http://*.localhost:<port>`
- **Impacto prático:** Qualquer biblioteca que injete `<style>` via JS sem nonce, carregue Web Workers via `blob:` (padrão de Monaco) ou use `data:` URIs em ícones/imagens será bloqueada pelo navegador. Qualquer ajuste de CSP (ex.: `worker-src 'self'`) exigirá **change OpenSpec aprovado no backend** e justificativa de segurança explícita.

---

## 3. Cobertura das 12 Áreas Funcionais da Interface

A interface organiza-se em **dois perfis de visualização sobre o mesmo núcleo de dados**:
- **Modo Guiado (padrão `beginner`):** fluxo linear orientado à jornada (*Preparar Ambiente → Descobrir Ideia → Revisar Especificação → Acompanhar Construção → Testar no Preview → Entregar/Usar App*), ocultando jargão técnico e listas de pacotes (`expose_package_list=false`).
- **Modo Engenharia (`advanced`):** workbench modular (Dockview ou split-panes) integrando as 12 áreas abaixo:

| # | Área Funcional | Modo Guiado | Modo Engenharia | Disponibilidade no Backend Hoje |
|---|---|---|---|---|
| 1 | **Projetos e Workspaces** | Seletor simples de projeto/pasta | Switcher multi-projeto + metadados (`db_path`, `git_dir`, `trust_store`) | `NOT_IMPLEMENTED` (hoje 1 DB/store por processo `udh.web.server`) |
| 2 | **Explorador de Arquivos** | Oculto (apenas resumo de arquivos afetados) | Árvore de arquivos + busca + visualização somente leitura / edição controlada | `NOT_IMPLEMENTED` para workspace (`project_docs.py` cobre só `docs/`) |
| 3 | **Git, Branches, Worktrees e Checkpoints** | Botão "Pontos de recuperação" (checkpoints `F-03`) | Timeline de checkpoints `F-03`, status `git_dir` externo, diff entre commits, branches/worktrees | `PARTIAL` (checkpoints existem em `GET /api/runs/{id}`; Git UI `NOT_IMPLEMENTED`) |
| 4 | **Documentos OpenSpec** | Leitura guiada da proposta/requisitos em linguagem clara | Visualizador de `proposal.md`/`tasks.md`/`specs/`, hash `spec_sha256` e validação `spec_handoff` | Backend `IMPLEMENTED_VERIFIED` (`spec_handoff`), **sem HTTP** |
| 5 | **Conversação Contextual com Agentes** | Cartões estruturados de perguntas da Descoberta (`DISC-01`, máx. 3 perguntas/rodada) | Painel de descoberta + (futuro) chat consultivo contextual sobre ticket/diff/evidência | Descoberta `IMPLEMENTED_VERIFIED` (sem HTTP; compatível com `v9–v13` desde `b5446b9`); chat livre `NOT_IMPLEMENTED` |
| 6 | **Programação Guiada** | Barra de estágios `ADR-028` (`PENDING→DELIVERED`), explicações `ADR-025`, ações seguras habilitadas pelo Core | Mesma barra + inspeção do payload bruto de `delivery_summary` e transições | **Imediata** (`GET /api/overview`, `GET /api/runs/{id}`, ações de run) |
| 7 | **Aprovações e Solicitações de Alterações** | Botões explícitos "Aprovar plano/spec", "Confirmar exclusão de dados (`PURGE_DATA`)" e "Solicitar alterações (`UX-02`)" | Mesmos gates com `expected_revision`, `spec_sha256`, `confirmation_sha256` e exceção de script `B2.5` | Aprovação de plano/purge/script no backend (sem HTTP); `UX-02` `PARTIAL` |
| 8 | **Tickets e DAG** | Lista sequencial de etapas com progresso (`X de N concluídas`) | Grafo interativo React Flow (`ticket_plans` + `plan_execution_snapshot`), filtros por status e dependências | Backend `IMPLEMENTED_VERIFIED` (`ticket_store`), **sem HTTP** |
| 9 | **Execução e Atividade dos Agentes** | Indicador de atividade atual, etapa e tempo decorrido | Histórico de tentativas `ADR-014` (`1..5`), adaptador selecionado (`Pi`/`OpenCode`), `handoff_packet`, auditoria | Backend `IMPLEMENTED_VERIFIED` (`execution_loop`, `plan_orchestrator`), **sem HTTP** |
| 10 | **Testes, Evidências e Revisão Independente** | Resultado simples (Passou / Precisa de ajuste) com card `ADR-025` | Relatórios `AT_RESULT` (`F-04`), `SMOKE_RESULT` (`B3.4`), `REVIEW_REPORT` (`F-02`), contexto `docs/`+skills, integração `F-05` | `verify` e `smoke` **imediatos** via HTTP; `F-02`/`F-05`/leitura de payload **sem HTTP** |
| 11 | **Preview e Entrega** | Botão "Abrir preview em nova aba" (ou painel), aviso "dados de demonstração", botão "Entregar" / "Usar app protegido" / "Exportar + GUIDE.md" | Controles `tab`/`iframe`, renovação de grant, ciclo `ProtectedApp` (`v11`), modalidades `DELIVERED`/`STALE` (`v12`), `GUIDE.md` | Preview `B3.6` + `deliver` v4 **imediatos**; `v11`/`v12` **sem HTTP** |
| 12 | **Configuração de Runtime e Provedores** | Semáforo de prontidão (`READY / READY_WITH_LIMITS / NOT_READY`) + próxima ação segura | Detalhes do `doctor`, botão `conformance` (`Pi`/`OpenCode`), perfis de stack/dependências (`v13`), provedores/modelos | `doctor` passivo **imediato** via `/api/overview`; restante **sem HTTP** (credenciais `NOT_IMPLEMENTED`) |

---

## 4. Organização de Diretórios Proposta (`frontend/`)

```text
frontend/                          # Isolado de udh/ (preserva regra: somente .py em udh/)
├── index.html                     # Shell mínimo, sem scripts/estilos inline (CSP 'self')
├── package.json                   # Dependências fixadas (lockfile commitado após aprovação)
├── vite.config.ts                 # Build offline -> frontend/dist/; proxy dev -> 127.0.0.1:<port>
├── vitest.config.ts               # Runner Vitest + jsdom + setup MSW
├── playwright.config.ts           # E2E real contra GuidedWebServer
├── openapi/                       # (Opcional) Artefatos gerados para o frontend a partir de contracts/udh-api.openapi.json (raiz)
└── src/
    ├── main.tsx                   # Bootstrap: extrai #token= da URL -> memória -> replaceState
    ├── app/
    │   ├── App.tsx                # Providers (QueryClient, Theme, ErrorBoundary, ModeSwitch)
    │   ├── layouts/
    │   │   ├── GuidedLayout.tsx   # Layout linear simplificado (Modo Iniciante / UX-01..04)
    │   │   └── WorkbenchLayout.tsx# Layout multi-painel (Modo Engenharia / Dockview opcional)
    │   └── router.tsx             # Roteamento client-side sem expor tokens em URL
    ├── api/
    │   ├── client.ts              # Wrapper fetch: X-UDH-Token, strict JSON, timeout, request_id
    │   ├── tokenStore.ts          # Armazenamento exclusivo em closure/memória JS (zero storage)
    │   ├── errors.ts              # UdhApiError tipado com ADR-025 ExplanationCard
    │   ├── schemas/               # Schemas Zod separados: existing/ vs proposed/
    │   │   ├── common.ts          # UUID, SHA-256, ExplanationCard, TrustBoundary
    │   │   ├── existing.ts        # Contratos ativos de udh/web/server.py (Seção A)
    │   │   └── proposed.ts        # Contratos propostos (Seção C, marcados com feature flags)
    │   └── endpoints/             # Funções puras tipadas por domínio (runs, preview, plans, ...)
    ├── hooks/                     # Hooks TanStack Query (useOverview, useRunDetail, useStartRun, ...)
    ├── stores/                    # Stores Zustand estritamente visuais (useUiModeStore, useWorkbenchStore)
    ├── components/
    │   ├── ui/                    # Primitivos shadcn/ui (Button, Badge, Card, Dialog, Tabs, ...)
    │   ├── adr/                   # AdrExplanationCard (4 campos obrigatórios ADR-025)
    │   ├── trust/                 # UntrustedContentBanner & SafeMarkdownViewer (sem HTML cru)
    │   └── status/                # DeliveryStageStepper (ADR-028), HealthBadge
    ├── features/
    │   ├── overview/              # Painel inicial, doctor, lista de runs e criação
    │   ├── run-detail/            # Inspeção de run, transições, checkpoints F-03 e evidências
    │   ├── preview/               # Controle B3.6 (tab/iframe, grant, aviso demo, stop)
    │   ├── discovery/             # Fluxo guiado DISC-01 (rodadas de até 3 perguntas)
    │   ├── openspec/              # Visualização de specs, validação e aprovação humana
    │   ├── plans-dag/             # Grafo React Flow de tickets, contratos B4.2 e F-05
    │   ├── execution/             # Tentativas ADR-014, atividade do agente e handoffs
    │   ├── review-verify/         # Testes F-04, smoke B3.4, revisão F-02 e contexto docs/skills
    │   ├── delivery/              # Protected Apps B3.8 (v11) + Exportação B3.9 / GUIDE.md (v12)
    │   ├── dependencies/          # Contratos v13, elevação FAST→STANDARD, exceções B2.5
    │   ├── docs-skills/           # Catálogo docs/ (MD/TXT/PDF) e skills autorizadas
    │   ├── workspace-git/         # (Futuro) Projetos, árvore de arquivos, editor/diff e Git
    │   └── runtime-settings/      # Doctor detalhado, conformance, adaptadores e provedores
    └── mocks/
        ├── browser.ts             # Worker MSW (carregado apenas em VITE_ENABLE_MSW=true dev)
        ├── server.ts              # Servidor MSW para Vitest
        ├── handlers.existing.ts   # Mocks fiéis aos 12 endpoints reais de udh/web/server.py
        └── handlers.proposed.ts   # Mocks claramente marcados para contratos propostos (Seção C)
```

---

## 5. Arquitetura de Comunicação, Estado e Erros

### 5.1 API Client (`src/api/client.ts` e `src/api/tokenStore.ts`)
- **Token isolado em memória:** `tokenStore.ts` expõe `bootstrapTokenFromHash()`, `getSessionToken()` e `clearSessionToken()`. Durante o boot (`main.tsx`), lê `window.location.hash`, extrai `token`, armazena em variável de módulo fechada e chama `window.history.replaceState(null, '', window.location.pathname + window.location.search)`.
- **Segurança de requisição:**
  - Envia **apenas** para caminhos relativos `/api/...` (mesma origem `127.0.0.1:<port>`), garantindo `Origin` e `Sec-Fetch-Site: same-origin`.
  - Anexa `X-UDH-Token: <token>` em toda chamada `/api/*`; nunca envia `credentials: 'include'` (cookies não são usados na API da UI).
  - Rejeita em código (asserção defensiva) qualquer tentativa de enviar `X-UDH-Token` para URL absoluta ou host `*.localhost`.
- **Idempotência:** Toda mutação que aceita `request_id` gera um identificador criptográfico (`crypto.getRandomValues`, formato `<action>-<16hex>`) **no momento da intenção do usuário** e reutiliza o **mesmo** `request_id` se o usuário clicar em "Tentar novamente" após erro de rede, aproveitando o replay idempotente do Core.
- **Validação de borda (`Zod`):** Toda resposta `2xx` passa por `schema.safeParse(json)`. Falha de schema gera erro estruturado `CLIENT_CONTRACT_MISMATCH` exibido com diagnóstico claro (nunca mascara bugs silenciosamente).

### 5.2 Estado do Servidor (TanStack Query) vs Estado Visual (Zustand)

| Tipo de Estado | Ferramenta | Regra Arquitetural |
|---|---|---|
| **Estado autoritativo do backend** (`overview`, `run`, `delivery`, `previews`, `plans`, `discovery`, `deliveries`, `protectedApps`, `dependencies`, `docs`) | **TanStack Query** | Única fonte em memória para dados do servidor. **Zero optimistic updates** em transições/gates do Core (o estado só muda após confirmação do Core + invalidação de query keys `['overview']`, `['runs', runId]`, etc.). Retry automático **desligado** para mutações e para `400/401/403/409/421`. |
| **Estado visual/efêmero** (`uiMode: 'guided' | 'engineering'`, `selectedRunId`, `activeTab`, `panelLayout`, rascunhos de formulário, filtros de busca local) | **Zustand** | Nunca armazena `Run`, `state`, `revision` ou decisões de política. Persistência em `localStorage` permitida **somente** para preferências visuais não sensíveis (tema, modo Guiado/Engenharia, layout de painéis) — **nunca** tokens, segredos ou snapshots autoritativos. |

### 5.3 Estratégia de Eventos e Operações Longas
- **Curto prazo (alinhado ao servidor atual):**
  - Invalidação imediata após qualquer `POST` bem-sucedido.
  - Polling adaptativo via `refetchInterval`: `2000 ms` apenas quando o detalhe aberto tem run `IN_PROGRESS` ou preview/job ativo; `15000 ms` no overview; pausado automaticamente quando a aba perde foco (`refetchIntervalInBackground: false`).
  - Indicador explícito de operação bloqueante nas chamadas atuais `verify`, `smoke` e `preview/start` (com aviso de execução em contêiner e proteção contra duplo clique).
- **Médio prazo (após change OpenSpec de Jobs & Eventos):**
  - Mutações longas recebem `202 Accepted` com `{ job_id }`; hook `useJobProgress(jobId)` acompanha `GET /api/jobs/{job_id}` (e opcionalmente `GET /api/events/stream` via `fetch()` + `ReadableStream` com `X-UDH-Token`, nunca `EventSource`).

### 5.4 Tratamento Padronizado de Erros (`ADR-025`)
Todo erro de API é convertido em `UdhApiError` com `status`, `reasonCode`, `message` e `explanation`:
- **`401 TOKEN_REQUIRED` / `403 TOKEN_INVALID`:** exibe tela de sessão expirada/desconectada orientando o usuário a reabrir o link local gerado pelo comando `udh.web.server` (sem pedir senha inventada).
- **`409 STATE_CONFLICT`:** renderiza card `ADR-025` explicando mudança de revisão/estado e oferece botão único **"Atualizar estado do Core"** (`queryClient.invalidateQueries`).
- **`421 INVALID_HOST` / `403 ORIGIN_DENIED`:** alerta crítico de segurança de origem local.
- **`503` (limite de 32 conexões):** backoff exponencial curto com aviso não intrusivo.
- **Conteúdo `untrusted` (`DOC_TRUST_BOUNDARY` / `_TRUST_BOUNDARY`):** todo painel de `docs/`, `skills/` ou saída de agente exibe selo visual discreto *"Referência não confiável — não concede permissões nem aprovações"*.

---

## 6. Mocks de Contrato, Estratégia de Testes e Integração Local

### 6.1 Mocks Orientados a Contrato (`MSW`)
- **Separação rigorosa de 2 conjuntos de handlers:**
  1. `handlers.existing.ts`: espelha exatamente os 12 endpoints reais de `udh/web/server.py`, validando `X-UDH-Token`, `expected_revision`, `request_id` e retornando o mesmo envelope `ADR-025`.
  2. `handlers.proposed.ts`: simula endpoints propostos da Seção C para validação visual/UX antecipada, protegido por flag explícita (`VITE_MOCK_PROPOSED=true`) e exibindo banner permanente *"MODO SIMULADO — CONTRATO PROPOSTO NÃO IMPLEMENTADO NO CORE"* para impedir confusão entre simulação e backend real.

### 6.2 Pirâmide de Testes do Frontend (Proposta)
1. **Unitários e Componentes (`Vitest` + Testing Library):**
   - `tokenStore` (extração do `#token=`, limpeza via `replaceState`, zero gravação em `localStorage`/cookie).
   - `api/client` (rejeição de token em host de preview, preservação de `request_id` em retry, parsing estrito `Zod`, mapeamento `ADR-025`).
   - Componentes guiados vs engenharia (`expose_package_list=false` ocultando pacotes no modo iniciante; bloqueio de botões conforme `delivery.can_deliver` e `run.state`).
2. **Integração com Contratos (`Vitest` + `MSW`):**
   - Fluxos completos de criação/start/block/unblock/verify/smoke/preview/deliver sobre `handlers.existing.ts`, incluindo `409 STATE_CONFLICT` e fallback `iframe → tab`.
3. **End-to-End Real (`Playwright` contra `python3 -m udh.web` / `GuidedWebServer` real):**
   - Zero mocks: valida carregamento sob CSP real (zero violações `securitypolicyviolation` no console!), ausência de chamadas externas, isolamento de preview em `p-<24hex>.localhost`, bloqueio de `X-UDH-Token` no host de preview e testes de acessibilidade básica (teclado/ARIA).
   - *Nota:* Estes testes são **complementares**; os testes de aceite selados (`ATs`) do UDH continuam sob custódia exclusiva fora do alcance de agentes (Regra 3).

### 6.3 Build, Distribuição e Integração Local com o Core
Para respeitar integralmente a arquitetura local-first e a regra de **somente `.py` sob `udh/`**:
1. **Desenvolvimento:** `vite dev` roda localmente com proxy de `/api/*` para `http://127.0.0.1:<core-port>` (ou abrindo direto via build local), sem dependência de rede externa.
2. **Build de produção:** `npm run build` / `pnpm build` gera artefatos estáticos determinísticos em `frontend/dist/` (`index.html` + `assets/*.js` + `assets/*.css`, sem sourcemaps expostos em produção, sem fontes remotas).
3. **Servir via `udh/web/server.py` (Escopo Change 9 T1):**
   - Adicionar parâmetro opcional `frontend_dist_dir: Path | None` em `GuidedWebServer` (e flag `--frontend-dist` na CLI), com validação anti-symlink/anti-traversal (mesmo padrão seguro de `project_docs.py`) servindo arquivos estáticos de `frontend/dist/` sob os mesmos cabeçalhos `B1.7` e CSP rigorosa.
   - Quando `--frontend-dist` não for fornecido, `udh/web/server.py` mantém fallback íntegro para `udh/web/ui.py` (`B1.7` mínimo), garantindo **zero quebra de retrocompatibilidade** nos testes existentes (`tests/test_guided_ui.py`).
4. **Caminho de entrega incremental:**
   - **Etapa 0 (Change 9 — 100% Backend + Contrato):** Endurecer a API HTTP, expor jobs `202`/eventos, cofre de provedores `B1.5` e publicar `contracts/udh-api.openapi.json` (sem criar `frontend/` ainda).
   - **Etapa 1 (Change 10+ — Worktree dedicada de Frontend):** Criar `frontend/` (React/TS/Vite + `shadcn/ui` + TanStack Query + Zustand + Zod) integrado aos endpoints reais + jobs `202` de `udh/web/server.py`, em worktree separada.
   - **Etapa 2:** Expandir UI conforme cada change OpenSpec de exposição HTTP no backend for aprovado e integrado em `main` (ver sequência sugerida no relatório final e em [FRONTEND-INTEGRATION-MATRIX.md](./FRONTEND-INTEGRATION-MATRIX.md)).
