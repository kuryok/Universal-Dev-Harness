# Delta T1 — Planos, execução e Git local gerenciado (leitura FE-15 + FE-16 + `/git*`)

**Estado:** MERGED_TO_MAIN — Portão 1 aprovado em 16/12/2026 e Portão 2 aprovado em 17/12/2026; implementação `T1.1`–`T1.5` verificada em `d858787fde823163724232de64ccbf2367680f64` com R2/F-02 `PASS`, integrada em `main` via fast-forward (`f31dfc3`) e publicada em `origin/main` (ver [proposta](proposal.md) e [resumo](verification-summary.json)). Requisitos ADR-014, F-05, B3.4, T1–T4 de Git local gerenciado, B1.7 e DEF-04 preservados. Sem mudança no Core ou contrato OpenAPI `1.1.0`.

## 1. Jornada e UX

Modo de operação: pessoa iniciante acompanhando a execução de um plano (Modo Operate). Preservar tipografia, cores, temas e componente de botão existentes. A tela `/` acrescenta o item `"Planos"` em `<nav aria-label="Áreas do UDH">` junto a `"Execuções"` e `"Minha ideia"`, mantendo as áreas anteriores acessíveis e funcionais.

1. **Lista paginada de planos (`GET /api/plans`):** página de até `10` planos com pilha local de cursores `after_change_id` para navegação `Anterior`/`Próxima`, estado vazio explicativo e seleção de plano. Suportar `change_id` contendo ponto (`.`) e o identificador legado `approve-input`.
2. **Resumo e tickets do plano:**
   - Exibir cabeçalho com `change_id`, `spec_version`, `revision`, `spec_sha256` e `active_plan_sha256`.
   - Quando `active_plan_sha256 === null`: mostrar metadados do `PlanHead` e informar que ainda não há plano ativo materializado (não consultar `/snapshot`, `/run-next` nem `/git*`).
   - Quando `GET /api/plans/{change_id}/snapshot` responder `409 STATE_CONFLICT` (por exemplo, tickets sem execução vinculada ou sem contrato `B4.2`): degradar graciosamente consultando `GET /api/plans/{change_id}` para exibir os tickets do `TicketPlan` (`id`, `objective`, `depends_on`, `coverage`, `checks`) junto ao `ExplanationCard` do Core explicando a pendência.
   - Quando `/snapshot` responder `200`: listar tickets ordenados por estágio/ordem do plano em blocos separados por divisores (sem cards aninhados nem biblioteca de grafo) com `id`, `objective`, `depends_on`, estado da execução (`PENDING`, `IN_PROGRESS`, `BLOCKED`, `DONE`), situação de aceite (`Aceito` / `Aguardando revisão ou aceite`), contagem de tentativas (`0..5`) e painel `<details>` expansível exibindo tentativas (`GET /api/runs/{run_id}/attempts` ou snapshot): `attempt_number`, `adapter`, `outcome`, `phase`, `duration_seconds`, `failed_checks` e `summary` escapado.
3. **Orquestração passo a passo (`PLAN_RUN_NEXT`):**
   - Botão explícito `"Executar próximo passo"`, desabilitado enquanto houver job ativo/verificando, inteiro de revisão acima de `Number.MAX_SAFE_INTEGER` ou estado Git `OTHER_PLAN_ACTIVE`, `PROMOTED` ou `ABANDONED`.
   - Exibir todos os cinco estados de job (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`). Ao concluir com `SUCCEEDED`, apresentar o resultado de `PlanRunNextResult` (`status` em `PLAN_BLOCKED`, `AWAITING_INDEPENDENT_REVIEW`, `READY_FOR_DELIVERY`, `DELIVERED`; `reason_code`; `ticket_id`; orientação explícita quando `requires_independent_review === true` de que revisão independente F-02 e aceite seguem fora da UI neste incremento; e `explanation`) e reconsultar o plano (`/head`, `/snapshot`, integração) e `/git`.
4. **Integração e entrega (`deliver`):**
   - Quando `snapshot.integration` (ou `GET /api/plans/{change_id}/integration-run`) estiver disponível, consultar `GET /api/runs/{integration_run_id}` para obter o `DeliverySummary` autoritativo (`delivery_stage`, `can_deliver`, `run_revision`, `at_passed`, `smoke_passed`, `artifact_intact`, `has_stale_evidences`, `has_unknown_pendencies`) e `delivery_explanation`/`block_explanation`.
   - Exibir `"Registrar entrega"` somente quando `delivery.can_deliver === true` e `delivery.delivery_stage !== "DELIVERED"`, enviando `POST /api/runs/{integration_run_id}/deliver` com `expected_revision: delivery.run_revision` e `request_id` único (`plan-deliver:<integration_run_id>:<uuid>`). Após `200`, reconsultar integração, snapshot do plano e `/git`.
5. **Painel Git local do plano (`/git`, `/git/promote`, `/git/abandon`):**
   - Carregar automaticamente ao abrir um plano ativo e oferecer `"Atualizar estado Git"`.
   - Representar todos os 5 estados de `PlanGitStatus.state`: `NOT_STARTED`, `ACTIVE`, `PROMOTED`, `ABANDONED`, `OTHER_PLAN_ACTIVE`.
   - Em `ACTIVE`: exibir `origin_ref`, `plan_ref`, `base_commit_sha`, `tip_commit_sha`, `head_commit_sha`, `worktree_clean`, contagem de commits (indicando `commits_truncated`), totais (`files_changed`, `+total_additions`, `-total_deletions`) e lista expansível de `changed_files` (`A`/`M`/`D`/`T`, `path` escapado, `additions`/`deletions`, indicando `files_truncated`).
   - Em `PROMOTED` / `ABANDONED`: exibir `record_ref` (`refs/udh/promoted/...` ou `refs/udh/abandoned/...`) e SHAs; ocultar/desabilitar mutações de branch ativa.
   - Em `OTHER_PLAN_ACTIVE`: exibir `head_ref`/`origin_ref` e explicar que outro plano está ativo no workspace.
   - Confirmações humanas distintas e nunca pré-marcadas (controle explícito na seção Git, sem novas dependências):
     - `"Promover branch do plano"`: somente com `git_status.state === "ACTIVE"` e entrega `DELIVERED` confirmada pelo Core (caso contrário informar pré-condição sem contornar o Core). Tratar `PROMOTED` e `ALREADY_PROMOTED` idempotentemente e reconsultar `/git` e o plano.
     - `"Abandonar branch do plano"`: somente com `git_status.state === "ACTIVE"`, alertando explicitamente se `worktree_clean === false` (recusado pelo Core com `409 HANDOFF_INTEGRITY_VIOLATION`) e informando que o plano abandonado não poderá ser reaberto nem promovido. Tratar `ABANDONED` e `ALREADY_ABANDONED` idempotentemente e reconsultar `/git` e o plano.
   - Tratar `409 MANAGED_LOCAL_GIT_DISABLED` (`WORKSPACE_UNCONFIGURED`, `GIT_DIR_UNCONFIGURED`) como aviso informativo não bloqueante na seção Git, e `409 WORKSPACE_BUSY` como aviso temporário com atualização manual, sem polling agressivo nem retry automático de `POST`.

Labels e mensagens em pt-BR, sem depender exclusivamente de cor; rótulos associados, navegação completa por teclado e feedback em `role="status"` / `role="alert"`. Verificar em `360 px` e `1280 px` sem overflow horizontal; caminhos, hashes e resumos longos quebram linha sem depender de tooltip; não inventar barras de progresso percentuais.

## 2. Allowlist HTTP e transporte

Além das rotas da T1 e de `frontend-guided-discovery-v1`, permitir somente:

| Método e caminho | Corpo / parâmetros relevantes | Resposta esperada |
| --- | --- | --- |
| `GET /api/plans` | `limit`, `after_change_id` opcional | `200 PlanListResponse` |
| `GET /api/plans/{change_id}/head` | — | `200 PlanHeadResponse` |
| `GET /api/plans/{change_id}` | `spec_version`, `spec_sha256` opcionais | `200 TicketPlanResponse` |
| `GET /api/plans/{change_id}/snapshot` | `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256` | `200 PlanSnapshotResponse` |
| `GET /api/plans/{change_id}/integration-run` | `spec_version`, `spec_sha256`, `approval_revision` | `200 PlanIntegrationRunResponse` |
| `GET /api/runs/{run_id}/attempts` | `run_revision` opcional | `200 ManagedTicketAttemptsResponse` |
| `POST /api/plans/{change_id}/run-next` | `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256`, `request_id` | `202 JobResponse` (`PLAN_RUN_NEXT`) |
| `POST /api/runs/{run_id}/deliver` | `expected_revision`, `request_id` | `200 DeliverResponse` |
| `GET /api/plans/{change_id}/git` | `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256` | `200 PlanGitStatusResponse` |
| `POST /api/plans/{change_id}/git/promote` | `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256` | `200 PlanGitPromotionResponse` |
| `POST /api/plans/{change_id}/git/abandon` | `spec_version`, `spec_sha256`, `approval_revision`, `plan_sha256` | `200 PlanGitAbandonmentResponse` |
| `GET /api/jobs` / `GET /api/jobs/{job_id}` | `kind=PLAN_RUN_NEXT`, `limit`, `offset` | `JobListResponse` / `JobResponse` |

Reutilizar `GET /api/runs/{run_id}` (já permitido na T1) para obter `DeliverySummary` da execução de integração.

**Endurecimento de transporte (`frontend/src/api/client.ts`):**

- Separar `path` em segmento de caminho e query (`?`). Exigir prefixo `/api/`, ausência de `//`, e validar cada segmento após `/api/` contra `/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/` (permitindo `.` em `change_id`/`spec_version` como `1.0.0` ou `plan.v1`, e rejeitando `.`, `..`, segmentos vazios, `\`, `%`, caracteres de controle e URLs externas); validar query contra `/^[a-zA-Z0-9._=&-]+$/`.
- Estender `ApiError` com `reasonCode: string | null` validado contra `/^[A-Z][A-Z0-9_]{0,95}$/` (nunca vazar token em `reasonCode` ou `explanation`).
- Preservar `mode: "same-origin"`, `credentials: "omit"`, `redirect: "error"`, `cache: "no-store"`, `referrerPolicy: "no-referrer"` (`GET`) / `"same-origin"` (`POST`), timeout de `15 s`, token exclusivamente em memória, zero retry automático em `POST`, resultado desconhecido em timeout/erro de rede de mutação (reconsultar antes de oferecer nova ação) e validação de inteiros seguros (`Number.isSafeInteger`).

**Correlação e polling de `PLAN_RUN_NEXT`:**

- Formato de `request_id`: `plan:<change_id>:<approval_revision>:<plan_sha256>:<uuid>` (injetivo porque nenhum campo anterior contém `:`; comprimento máximo `188 <= 256`, sem caracteres de controle).
- Quando `status === "SUCCEEDED"`, `job.result` é validado diretamente como `PlanRunNextResult` (sem envelope wrapper) conferindo `change_id`, `spec_version`, `spec_sha256`, `approval_revision` e `plan_sha256` contra o plano selecionado; `job.run_id === null`.
- Polling `GET` a cada `2 s` apenas enquanto ativo e `document.visibilityState !== "hidden"`, sem sobreposição; pausar ao ocultar aba ou desmontar e atualizar ao retornar; parar imediatamente em `401`/`403`. Desaparecimento de job após reinício do servidor não é sucesso: reconsultar plano e estado Git e exibir resultado desconhecido, sem replay automático.

## 3. Lista fechada de arquivos permitidos

Implementação somente após Portão 1:

- **Modificados (`5`):** `frontend/src/App.tsx`, `frontend/src/App.test.tsx`, `frontend/src/api/client.ts`, `frontend/src/api/client.test.ts`, `frontend/src/index.css`.
- **Novos (`8`):** `frontend/src/api/plans.ts`, `frontend/src/api/plans.test.ts`, `frontend/src/api/plan-jobs.ts`, `frontend/src/api/plan-jobs.test.ts`, `frontend/src/hooks/use-plan-job.ts`, `frontend/src/hooks/use-plan-job.test.tsx`, `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`.
- **Documentação desta entrega:** `proposal.md`, `t1-guided-plans-and-git.md`, `tasks.md` e futuro `verification-summary.json` neste diretório; `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md`.

Proibido alterar `AGENTS.md`, `frontend/AGENTS.md`, `frontend/package.json`, `frontend/package-lock.json`, `udh/`, `contracts/`, `runtime/`, `bootstrap/`, `scripts/`, CI, harness ou testes de aceite. Novos arquivos frontend são módulos próprios, sem copiar dependências adicionais.

## 4. Critérios verificáveis

| ID | Comportamento observável | Verificação complementar proposta |
| --- | --- | --- |
| `P01` | Navegação em 3 abas preserva Execuções e Minha ideia; lista paginada por cursor `after_change_id`, estado vazio e seleção funcionam inclusive com `.` e `approve-input`. | `App.test.tsx`, `plans.test.ts`, `plans-workspace.test.tsx`; ensaio Core real |
| `P02` | Detalhe trata `active_plan_sha256 === null`, degrada `409` do snapshot para `GET /api/plans/{change_id}` com explicação, e exibe tickets, aceite e tentativas (`1..5`) escapadas. | `plans.test.ts`, `plans-workspace.test.tsx`; Core real |
| `P03` | `POST .../run-next` gera `request_id` correlacionável, exibe os 5 estados de job, valida `PlanRunNextResult` diretamente e faz polling respeitando visibilidade/desmontagem sem sobreposição nem retry POST. | `plan-jobs.test.ts`, `use-plan-job.test.tsx`, `plans-workspace.test.tsx` |
| `P04` | Recuperação pós-reload filtra jobs `PLAN_RUN_NEXT` pela geração do plano; timeout/sumiço após reinício sinaliza resultado desconhecido sem inventar sucesso. | `plan-jobs.test.ts`, `use-plan-job.test.tsx`; reload/reinício no Core real |
| `P05` | Seção de integração lê `GET /api/runs/{integration_run_id}` e libera `POST .../deliver` apenas com `can_deliver === true` e `delivery_stage !== "DELIVERED"`, reconsultando após `200`. | `plans.test.ts`, `plans-workspace.test.tsx`; Core real |
| `P06` | Painel Git exibe os 5 estados de `PlanGitStatus`, `worktree_clean`, truncamentos (`commits_truncated`/`files_truncated`), `changed_files` escapados e `record_ref`. | `plans.test.ts`, `plans-workspace.test.tsx`; Core real com `--managed-local-git` |
| `P07` | Promoção e abandono exigem confirmações distintas e nunca pré-marcadas; respeitam pré-condições (`DELIVERED` / `ACTIVE` / worktree limpo), tratam idempotência e exibem recusas `409`. | `plans.test.ts`, `plans-workspace.test.tsx`; Core real (`PROMOTED` e `ABANDONED`) |
| `P08` | `409 MANAGED_LOCAL_GIT_DISABLED` (`WORKSPACE_UNCONFIGURED`, `GIT_DIR_UNCONFIGURED`), `409 WORKSPACE_BUSY`, `400/401/403/404/409/413/503`, JSON inválido e inteiro inseguro têm feedback adequado sem novas mutações. | `client.test.ts`, `plans.test.ts`, `plan-jobs.test.ts`, `plans-workspace.test.tsx` |
| `P09` | Guarda de caminho permite `.` em segmento válido e bloqueia `..`, `/.`, `//`, `%` e controle; zero vazamento de token em DOM/erros/`reasonCode`/storage; mutações usam `same-origin`. | `client.test.ts`, `plans.test.ts`; inspeção de rede/storage/CSP em navegador |
| `P10` | Operação completa por teclado, labels associados, regiões `status`/`alert`, sem dependência exclusiva de cor e sem overflow horizontal em `360 px` e `1280 px`. | `plans-workspace.test.tsx` + ensaio visual documentado |

## 5. Verificação, riscos, limitações e Composição Impeccable

**Verificação por lote e fechamento:** em `frontend/` executar `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test` (com `NODE_OPTIONS=--no-experimental-webstorage` quando sob Node `v26` frente a `.node-version` 24) e `npm run build`; validar estrutura com `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` em cópia limpa. Antes de encerrar o change: ensaio visual/funcional offline no Core real com e sem `--managed-local-git` (cenários: plano sem snapshot/pendente, `run-next` até `READY_FOR_DELIVERY`/`DELIVERED`, promoção idempotente, abandono/worktree sujo e `409 WORKSPACE_BUSY` quando aplicável, screenshots `360/1280 px`, limpeza de temporários), gates completos (`conformance`, `pocs`, suíte complementar `0` skips na ordem do `README.md`, `50` ATs selados `0` infra) e revisão independente R2/F-02 `PASS` em sessão limpa, com resumo `<= 32 KiB`.

**Riscos e limitações:** planos multi-ticket exigem revisão independente F-02 e aceite via CLI/API entre tickets até a futura entrega de `FE-17`; o painel Git depende de `--managed-local-git` habilitado no servidor; jobs em memória não sobrevivem a reinício do servidor (`POST` nunca é repetido automaticamente); sem novas dependências externas, nenhuma avaliação de pacote adicional é necessária.

**Composição de implementação — Impeccable (Modo Operate):** preservar tema, tokens e tipografia atuais. Navegação superior com `Execuções`, `Minha ideia` e `Planos`; coluna compacta de planos e área principal linear com divisores no desktop, empilhadas em `360 px`. Organizar o detalhe em quatro seções claras e sem aninhamento excessivo: Resumo do plano, Tickets e tentativas (`<details>`), Integração e entrega, e Git local do plano (status + ações explícitas com confirmação). Status descritivos sem percentuais artificiais; erros com explicação do Core e próxima ação segura.
