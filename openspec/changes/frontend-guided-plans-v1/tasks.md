# Tarefas — Planos, execução e Git local gerenciado no frontend

[Proposta](proposal.md) · [Delta T1 e allowlist](t1-guided-plans-and-git.md)

## Preparação documental

- [x] Conferir estado, `main` (`c2be5c1`) e OpenAPI `1.1.0` (`88` rotas / `95` operações) e mapear leitura FE-15, FE-16, FE-22 (`PLAN_RUN_NEXT`) e `/api/plans/{change_id}/git*`.
- [x] Criar branch dedicada `feat/frontend-guided-plans-v1` a partir de `main` (`c2be5c1`).
- [x] Escrever proposta, delta, allowlist fechada de arquivos e critérios verificáveis `P01`–`P10` sem alterar código de produto.
- [x] Portão 1: aprovação humana explícita da [proposta](proposal.md), do [delta](t1-guided-plans-and-git.md) e da lista fechada de arquivos antes de implementar (aprovado em 16/12/2026: “aprovado a proxim a task.”).

## Implementação após aprovação

Lotes estimados de 30–60 minutos, sem ampliar arquivos ou escopo. Cada lote recebe testes complementares e passa em `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test`, `npm run build` (em `frontend/`) e checagem estrutural antes de avançar. Nunca alterar aceites protegidos.

- [ ] T1.1 — Endurecer guarda de caminho em `client.ts` (`.` por segmento seguro, bloqueando `..`/`/.`/`//`/`%`/controle), expor `reasonCode` em `ApiError` com redação do token e implementar leitura de planos/tentativas/integração/Git (`plans.ts`). Arquivos: `frontend/src/api/client.ts`, `frontend/src/api/client.test.ts`, `frontend/src/api/plans.ts`, `frontend/src/api/plans.test.ts`. Verificar `P01`, `P02`, `P06`, `P08`, `P09`; gates do lote.
- [ ] T1.2 — Implementar mutações (`run-next`, `deliver`, `git/promote`, `git/abandon`) e cliente/hook de acompanhamento de `PLAN_RUN_NEXT` (correlação por `request_id`, validação direta de `PlanRunNextResult`, polling por visibilidade e recuperação pós-reload). Arquivos: `frontend/src/api/plans.ts`, `frontend/src/api/plans.test.ts`, `frontend/src/api/plan-jobs.ts`, `frontend/src/api/plan-jobs.test.ts`, `frontend/src/hooks/use-plan-job.ts`, `frontend/src/hooks/use-plan-job.test.tsx`. Verificar `P03`, `P04`, `P05`, `P07`, `P08`, `P09`; gates do lote.
- [ ] T1.3 — Adicionar aba `"Planos"` em `App.tsx`, lista paginada por cursor `after_change_id` (incluindo `.` e `approve-input`) e detalhe do plano (`active_plan_sha256 === null`, fallback `409` do snapshot para `GET /api/plans/{change_id}` e tickets com `<details>` de tentativas). Arquivos: `frontend/src/App.tsx`, `frontend/src/App.test.tsx`, `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`, `frontend/src/index.css`. Verificar `P01`, `P02`, `P10`; gates do lote.
- [ ] T1.4 — Integrar controle `"Executar próximo passo"` (`PLAN_RUN_NEXT`, 5 estados de job, aviso F-02 quando `requires_independent_review === true`) e seção `"Integração e entrega"` (`GET /api/runs/{integration_run_id}` + `"Registrar entrega"`). Arquivos: `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`. Verificar `P03`, `P04`, `P05`, `P08`, `P10`; gates do lote.
- [ ] T1.5 — Integrar painel `"Git local do plano"` (5 estados de `PlanGitStatus`, truncamentos, modo desligado `MANAGED_LOCAL_GIT_DISABLED`, `WORKSPACE_BUSY`) e ações humanas com confirmação distinta e não pré-marcada para `"Promover branch do plano"` e `"Abandonar branch do plano"`. Arquivos: `frontend/src/components/plans-workspace.tsx`, `frontend/src/components/plans-workspace.test.tsx`. Verificar `P06`, `P07`, `P08`, `P09`, `P10`; gates do lote.

## Fechamento de implementação

- [ ] Build + ensaio visual e funcional offline no Core real (com e sem `--managed-local-git`, `360/1280 px`, limpeza de temporários).
- [ ] Commit candidato isolado aos arquivos permitidos + `frontend` completo, `structure` em cópia limpa, `conformance`, `pocs`, suíte complementar `0` skips (ordem `README.md`) e `50` ATs selados `0` infra; não reutilizar evidência histórica.
- [ ] Revisão independente R2/F-02 em sessão/subagente limpo `PASS` após os gates.
- [ ] Registrar `verification-summary.json` (`<= 32 KiB`) e sincronizar `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md`.
- [ ] Portão 2: aprovação humana explícita de integração/publicação.
- [ ] Integrar em `main` após Portão 2 e comprovar estado do Git.

## Retomada

Branch `feat/frontend-guided-plans-v1`; próximo item: `T1.1` (Portão 1 aprovado em 16/12/2026).

## Verificação da preparação documental

- `wc -l -w STATE.md MEMORY.md`: `STATE.md` com `15` linhas e `179` palavras (limite `<= 60` / `<= 450`); `MEMORY.md` com `11` linhas e `125` palavras (limite `<= 35` / `<= 300`).
- Verificação de links Markdown locais relativos em `STATE.md`, `MEMORY.md` e nos 3 arquivos de `openspec/changes/frontend-guided-plans-v1/`: `28` links verificados, `0` quebrados.
- `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` executado em cópia limpa descartável em `/tmp/udh-plans-doc-check` (sem `.git`, `.agents`, `.aws`, `.codex`, `node_modules` ou bytecode): `Ran 22 tests in 8.939s` — `OK` (`22/22` PASS). Cópia descartável removida ao final.
- `frontend` (`lint`, `format:check`, `typecheck`, `test`, `build`), `conformance`, `pocs`, suíte complementar, `50` ATs selados, navegador e R2/F-02: **não executados** nesta preparação exclusivamente documental (ficam exigidos após aprovação do Portão 1, nos lotes `T1.1`–`T1.5` e no fechamento do candidato). Nenhum código de produto, teste, contrato, dependência ou arquivo de governança foi alterado.
