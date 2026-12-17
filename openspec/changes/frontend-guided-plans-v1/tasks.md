# Tarefas — Planos, execução e Git local gerenciado no frontend

[Proposta](proposal.md) · [Delta T1 e allowlist](t1-guided-plans-and-git.md)

## Preparação documental

- [x] Conferir estado, `main` (`c2be5c1`) e OpenAPI `1.1.0` (`88` rotas / `95` operações) e mapear leitura FE-15, FE-16, FE-22 (`PLAN_RUN_NEXT`) e `/api/plans/{change_id}/git*`.
- [x] Criar branch dedicada `feat/frontend-guided-plans-v1` a partir de `main` (`c2be5c1`).
- [x] Escrever proposta, delta, allowlist fechada de arquivos e critérios verificáveis `P01`–`P10` sem alterar código de produto.
- [x] Portão 1: aprovação humana explícita da [proposta](proposal.md), do [delta](t1-guided-plans-and-git.md) e da lista fechada de arquivos antes de implementar (aprovado em 16/12/2026: “aprovado a proxim a task.”).

## Implementação após aprovação

Lotes estimados de 30–60 minutos, sem ampliar arquivos ou escopo. Cada lote recebe testes complementares e passa em `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test`, `npm run build` (em `frontend/`) e checagem estrutural antes de avançar. Nunca alterar aceites protegidos.

- [x] T1.1 — Endurecer guarda de caminho em `client.ts` (`.` por segmento seguro, bloqueando `..`/`/.`/`//`/`%`/controle), expor `reasonCode` em `ApiError` com redação do token e implementar leitura de planos/tentativas/integração/Git (`plans.ts`). Arquivos: `frontend/src/api/client.ts`, `frontend/src/api/client.test.ts`, `frontend/src/api/plans.ts`, `frontend/src/api/plans.test.ts`. Verificar `P01`, `P02`, `P06`, `P08`, `P09`; gates do lote.
- [x] T1.2 — Implementar mutações (`run-next`, `deliver`, `git/promote`, `git/abandon`) e cliente/hook de acompanhamento de `PLAN_RUN_NEXT` (correlação por `request_id`, validação direta de `PlanRunNextResult`, polling por visibilidade e recuperação pós-reload). Arquivos: `frontend/src/api/plans.ts`, `frontend/src/api/plans.test.ts`, `frontend/src/api/plan-jobs.ts`, `frontend/src/api/plan-jobs.test.ts`, `frontend/src/hooks/use-plan-job.ts`, `frontend/src/hooks/use-plan-job.test.tsx`. Verificar `P03`, `P04`, `P05`, `P07`, `P08`, `P09`; gates do lote.
- [x] T1.3 — Adicionar aba `"Planos"` em `App.tsx`, lista paginada por cursor `after_change_id` (incluindo `.` e `approve-input`) e detalhe do plano (`active_plan_sha256 === null`, fallback `409` do snapshot para `GET /api/plans/{change_id}` e tickets com `<details>` de tentativas). Arquivos: `frontend/src/App.tsx`, `frontend/src/App.test.tsx`, `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`, `frontend/src/index.css`. Verificar `P01`, `P02`, `P10`; gates do lote.
- [x] T1.4 — Integrar controle `"Executar próximo passo"` (`PLAN_RUN_NEXT`, 5 estados de job, aviso F-02 quando `requires_independent_review === true`) e seção `"Integração e entrega"` (`GET /api/runs/{integration_run_id}` + `"Registrar entrega"`). Arquivos: `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`. Verificar `P03`, `P04`, `P05`, `P08`, `P10`; gates do lote.
- [x] T1.5 — Integrar painel `"Git local do plano"` (5 estados de `PlanGitStatus`, truncamentos, modo desligado `MANAGED_LOCAL_GIT_DISABLED`, `WORKSPACE_BUSY`) e ações humanas com confirmação distinta e não pré-marcada para `"Promover branch do plano"` e `"Abandonar branch do plano"`. Arquivos: `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`. Verificar `P06`, `P07`, `P08`, `P09`, `P10`; gates do lote.

## Fechamento de implementação

- [x] Build + ensaio visual e funcional offline no Core real (ciclo completo sem/com `--managed-local-git` no candidato inicial `15b72f8` e smoke real no Firefox com rotação de token `401` sobre `d858787`, `360/1280 px`, limpeza de temporários).
- [x] Commit candidato isolado aos arquivos permitidos (`d858787` após `15b72f8`) + `frontend` completo (`13` arquivos / `93/93`, build `305ms`), `structure` `22/22` (`11.648s`), `conformance` `READY` nas duas entradas (`pi`, `opencode`), `pocs` `4/4` `PASS` (`64.985s`), suíte complementar `591/591` `0` skips (`721.491s`, ordem `README.md`) e `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra, `temporary_removed: true`, executados em clone descartável em `/tmp` por `README.md`). Ver [resumo](verification-summary.json).
- [x] Revisão independente R2/F-02 em sessão/subagente limpo `PASS` após os gates (Rodada 1 `FAIL` `0/1/0` em `b0e246af-a932-4c0c-80e4-954d28cdd18b` corrigida em `d858787`; Rodada 2 `PASS` `0/0/1` em `71ff9563-3e76-4bee-8c42-09128204c3cf`, dívida `minor` preservada no resumo).
- [x] Registrar `verification-summary.json` (`<= 32 KiB`) e sincronizar `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md`.
- [x] Portão 2: aprovação humana explícita de integração/publicação (aprovado em 17/12/2026: “integre a main e faça github para web”).
- [x] Integrar em `main` após Portão 2 e comprovar estado do Git (`f31dfc3` via fast-forward e `git push origin main`).

## Retomada

`frontend-guided-plans-v1` (candidato `d858787`, fechamento `f31dfc3`) integrado em `main` e publicado em `origin/main`; encerrar ou iniciar próximo change com proposta OpenSpec e Portão 1 humano.

## Verificação da preparação documental e fechamento

- Preparação documental (`928cc84`): `22/22` estrutura em `/tmp/udh-plans-doc-check`.
- Fechamento (`d858787`): todos os gates atuais do candidato registrados em [verification-summary.json](verification-summary.json) (incluindo incidentes transitórios e nota de verificação dos `50` ATs em clone `/tmp`).
