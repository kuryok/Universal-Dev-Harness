# Tarefas — Git local gerenciado

- [x] Levantar a base atual e documentar [escopo](proposal.md) e [critérios T1](t1-plan-branch.md).
- [x] Registrar aprovação humana explícita de T1 antes de alterar o código.
- [x] Adicionar testes complementares com Git real em diretórios temporários, incluindo corrida entre processos e interrupção.
- [x] Implementar o isolamento optativo e conferir as referências antes das mutações do orquestrador.
- [x] Criar candidato isolado e rodar testes focados. Candidato corrigido `4f38deb` com 31/31, incluindo 12 novos testes.
- [x] Revisão técnica independente do diff. Dois bloqueios de `e02e54f` reproduzidos e corrigidos. Reavaliação estática sem bloqueios restantes.
- [x] Repetir os gates completos em ambiente compatível, zero skips e 50 aceites selados sem falha de infraestrutura.
- [x] Obter revisão independente R2/F-02, registrar resumo de verificação e sincronizar documentação.
- [x] Solicitar autorização de integração. Autorizada pelo usuário em 15/12/2026 e integrada em `main` via fast-forward local (sem `git push` automático).

## Linha de base anterior à implementação

Em `26af493`, no clone de trabalho Linux, passaram 6 testes de ManagedTicketHandoffUnitTests e 9 de PlanOrchestratorUnitTests. Reproduzir com:

```sh
PYTHONPATH=tests python3 -B -m unittest test_managed_ticket_handoff.ManagedTicketHandoffUnitTests test_plan_orchestrator.PlanOrchestratorUnitTests
```

Esse resultado não verifica T1. Podman e OpenSpec CLI indisponíveis neste ambiente. Os testes de ponta a ponta e gates de entrega de T1 permanecem pendentes.

## Candidato local

A [verificação completa](verification-summary.json) em Debian 13 nativo registrou estrutura `21/21`, focados `31/31`, ambas conformances `READY`, POCs `4/4` PASS, complementar `564/564` (`0` skips, ordem `README.md`), `50/50` ATs selados `v1/v2/v5/v6` (`714` chamadas, `0` infra) e parecer R2/F-02 `PASS` (`0` Blocker, `0` Major, `2` Minor). T1 integrada em `main` via fast-forward local em 15/12/2026 após autorização humana (sem `push` remoto). A T2 será especificada em uma nova sessão com contexto limpo. Para repetir a seleção focada:

```sh
TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_managed_local_git tests.test_plan_orchestrator.PlanOrchestratorUnitTests tests.test_managed_ticket_handoff.ManagedTicketHandoffUnitTests tests.test_opencode_and_handoff.TestAdapterSelectorAndHandoffUnit
```

## T2 — Promoção explícita e próximo plano

- [x] Especificar [delta T2](t2-plan-promotion.md), atualizar [proposta](proposal.md) e lista fechada de arquivos na branch `feat/managed-local-git-t2`.
- [x] Registrar aprovação humana explícita da T2 antes de alterar código (aprovada em 15/12/2026 sobre `9175f80`).
- [x] Adicionar testes complementares em `tests/test_managed_local_git.py` e `tests/test_plan_orchestrator.py` (promoção pós-`DELIVERED`, idempotência, próximo plano com novo `change_id` e nova revisão, recusas fail-closed, interrupções entre etapas, concorrência entre processos e no-op `tip == base`).
- [x] Implementar `PlanBranch.promote` / `refs/udh/promoted/` em `udh/execution/handoff.py` e `PlanOrchestrator.promote_plan` / `PlanPromotionResult` em `udh/planning/plan_orchestrator.py`.
- [x] Gerar candidato isolado aos 4 arquivos permitidos (`f66d0f0`) e rodar testes focados (`40/40`) e gates completos (`21/21` estrutura, conformances `READY`, POCs `4/4`, complementar `573/573` `0` skips na ordem do `README.md`, `50/50` ATs selados `v1/v2/v5/v6` / `714` chamadas / `0` falhas de infraestrutura).
- [x] Obter revisão independente R2/F-02 em subagente/sessão limpa (`PASS` `0/0/1`), atualizar `verification-summary.json` (`<= 32 KiB`) e sincronizar documentação ativa.
- [x] Solicitar autorização humana explícita antes de integrar em `main` ou executar `git push` (autorizada em 16/12/2026 e integrada em `main` via fast-forward local `c8f10b9`, com publicação autorizada).

Para repetir a seleção focada (T1 + T2):

```sh
TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_managed_local_git tests.test_plan_orchestrator.PlanOrchestratorUnitTests tests.test_managed_ticket_handoff.ManagedTicketHandoffUnitTests tests.test_opencode_and_handoff.TestAdapterSelectorAndHandoffUnit
```

## T3 — Abandono explícito e leitura de estado/diff

- [x] Especificar [delta T3](t3-plan-abandonment.md), atualizar [proposta](proposal.md) e lista fechada de arquivos na branch `feat/managed-local-git-t3` (decisões do usuário em 16/12/2026: ref Git privada sem SQLite, árvore limpa obrigatória, somente plano vigente).
- [x] Registrar aprovação humana explícita da T3 antes de alterar código (aprovada em 16/12/2026 sobre `21a4f38`).
- [x] Adicionar testes complementares em `tests/test_managed_local_git.py` e `tests/test_plan_orchestrator.py` (abandono de plano `BLOCKED`/`DELIVERED`/no-op, idempotência, bloqueio de reabertura, próximo plano, recusas sem mutação, interrupção após etapas 1/2/3, concorrência e leitura `plan_git_status` em todos os estados com limites e sem mutação).
- [x] Implementar `PlanBranch.abandon`/`refs/udh/abandoned/` e leitura de estado/diff em `udh/execution/handoff.py`, e `PlanOrchestrator.abandon_plan`/`PlanAbandonResult` e `plan_git_status`/`PlanGitStatus` em `udh/planning/plan_orchestrator.py`.
- [x] Gerar candidato isolado aos 4 arquivos permitidos (`b7f17b0`) e rodar testes focados (`50/50`) e gates completos (`21/21` estrutura, conformances `READY`, POCs `4/4`, complementar `583/583` `0` skips na ordem do `README.md`, `50/50` ATs selados `v1/v2/v5/v6` / `714` chamadas / `0` falhas de infraestrutura).
- [x] Obter revisão independente R2/F-02 em subagente/sessão limpa (`PASS` `0/0/0`), atualizar `verification-summary.json` (`<= 32 KiB`) e sincronizar documentação ativa (`STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`).
- [x] Solicitar autorização humana explícita antes de integrar em `main` ou executar `git push` (autorizada em 16/12/2026 e integrada em `main` via fast-forward local `0f45477`, com publicação autorizada).

Para repetir a seleção focada (T1 + T2 + T3):

```sh
TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_managed_local_git tests.test_plan_orchestrator.PlanOrchestratorUnitTests tests.test_managed_ticket_handoff.ManagedTicketHandoffUnitTests tests.test_opencode_and_handoff.TestAdapterSelectorAndHandoffUnit
```

## T4 — Exposição HTTP e contrato OpenAPI

- [x] Especificar [delta T4](t4-http-openapi-exposure.md), atualizar [proposta](proposal.md) e lista fechada de arquivos na branch `feat/managed-local-git-t4` (decisões do usuário em 16/12/2026: opt-in no servidor/CLI `--managed-local-git` com `False` padrão, rotas síncronas `200` com `409 WORKSPACE_BUSY`, sub-recurso `/api/plans/{change_id}/git{,/promote,/abandon}` e OpenAPI `1.1.0` `88/95` preservando `GET /api/overview`).
- [x] Registrar aprovação humana explícita da T4 (incluindo alteração mínima no arquivo protegido `udh/web/server.py`) antes de alterar código (aprovada em 16/12/2026 sobre `c24b14b`).
- [x] Adicionar testes complementares em `tests/test_web_planning_api.py`, `tests/test_openapi_contract.py`, `tests/test_app_cli.py` e `tests/test_web_jobs.py` (opt-in/startup, modo desligado, ciclo completo até promoção/idempotência, abandono/bloqueio/próximo plano, `409 WORKSPACE_BUSY` in-process e `flock` externo, B1.7/`405`/validação fechada/DEF-04 e paridade OpenAPI `1.1.0` `88/95`).
- [x] Implementar `managed_local_git: bool = False` em `udh/web/server.py`, flag `--managed-local-git`, propagação em `PLAN_RUN_NEXT` e rotas `/api/plans/{change_id}/git{,/promote,/abandon}` em `udh/web/routes_planning.py`, classificação de `HandoffError` em `udh/web/jobs.py` e contrato OpenAPI `1.1.0` em `contracts/udh-api.openapi.json`.
- [x] Gerar candidato isolado aos arquivos permitidos (`d8f3e66`) e rodar testes focados (`64/64`) e gates completos (`22/22` estrutura, conformances `READY`, POCs `4/4`, suíte complementar completa `591/591` `0` skips na ordem do `README.md`, `50/50` ATs selados `v1/v2/v5/v6` / `714` chamadas / `0` falhas de infraestrutura).
- [x] Obter revisão independente R2/F-02 em subagente/sessão limpa (`PASS` `0/0/0`), atualizar `verification-summary.json` (`<= 32 KiB`) e sincronizar documentação ativa (`STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`).
- [x] Solicitar autorização humana explícita antes de integrar em `main` ou publicar `origin/main` (autorizada em 16/12/2026 e integrada em `main` via fast-forward com publicação em `origin/main` autorizada).

Para repetir a seleção focada (T4):

```sh
TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_web_planning_api tests.test_openapi_contract tests.test_app_cli tests.test_web_jobs tests.test_managed_local_git
```
