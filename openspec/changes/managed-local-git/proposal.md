# Git local gerenciado para planos do UDH

**Estado** T1 integrada em `main` via fast-forward local (`8f5fb85`, candidato `4f38deb`) em 15/12/2026 após autorização humana. **T2 aprovada em 15/12/2026 (`5201ea0`)**, implementada no candidato isolado `f66d0f0` (`feat/managed-local-git-t2`), verificada com gates completos (`21/21` estrutura, `40/40` focados, conformances `READY`, POCs `4/4`, complementar `573/573` `0` skips, `50/50` ATs selados `0` infra), R2/F-02 `PASS` (`0/0/1`) e **integrada em `main` via fast-forward em 16/12/2026** (com publicação em `origin/main` autorizada). **T3 aprovada em 16/12/2026 (`c2e5560`)**, implementada no candidato isolado `b7f17b0` (`feat/managed-local-git-t3`), verificada com gates completos (`21/21` estrutura, `50/50` focados, conformances `READY`, POCs `4/4`, complementar `583/583` `0` skips, `50/50` ATs selados `0` infra), R2/F-02 `PASS` (`0/0/0`) e **integrada em `main` via fast-forward em 16/12/2026** (com publicação em `origin/main` autorizada). **Delta [T4](t4-http-openapi-exposure.md) aprovado em 16/12/2026 (`57b127b` sobre `c24b14b`, incluindo alteração mínima no arquivo protegido `udh/web/server.py`), implementado no candidato isolado `d8f3e66` (`feat/managed-local-git-t4`) e verificado com gates completos (`22/22` estrutura, `64/64` focados, conformances `READY`, POCs `4/4`, complementar `591/591` `0` skips, `50/50` ATs selados `0` infra) e R2/F-02 `PASS` (`0/0/0`)**, aguardando autorização humana explícita para integração em `main`. Base original T1 `26af493`. Branch de origem `feat/managed-local-git`.

## Objetivo

Quando um plano aprovado começa a modificar um aplicativo, preservar o commit de partida e manter os commits das tentativas numa branch local do plano. O operador pode comparar os dois históricos mesmo se a verificação falhar. Preservar a referência de partida não garante que seu conteúdo já foi aceito.

O fluxo atual cria snapshots antes da verificação na função interna `_verify_step` de `PlanOrchestrator._run_ticket_step`. A restauração de determinados bloqueios move HEAD. O primeiro incremento isola essas movimentações sem trocar a forma de verificar o artefato.

## Escopo fechado

[T1](t1-plan-branch.md) cobre somente o orquestrador de planos em workspace dedicado já inicializado pelo Core, com Git externo. Uma branch por plano, um plano ativo por workspace. Manter o histórico linear dos tickets dependentes. Sem novo banco, pacote ou serviço.

[T2](t2-plan-promotion.md) acrescenta somente a promoção explícita pós-`DELIVERED` da branch do plano verificado para a referência de origem (fast-forward estrito, retorno de `HEAD` à origem, limpeza da branch/marcador ativos e registro imutável em `refs/udh/promoted/...`) e a abertura do próximo plano aprovado no mesmo workspace.

[T3](t3-plan-abandonment.md) acrescenta somente o abandono explícito do plano vigente não promovido (árvore limpa obrigatória, ponta preservada em `refs/udh/abandoned/...`, retorno de `HEAD` e da cópia de trabalho à origem, sem SQLite) e a leitura determinística somente leitura de estado/diff (`plan_git_status`).

[T4](t4-http-openapi-exposure.md) acrescenta somente a ligação e exposição HTTP/OpenAPI `1.1.0` (`88` rotas / `95` operações) com opt-in `--managed-local-git` (`False` por padrão) no servidor e CLI, propagação no job `PLAN_RUN_NEXT` e rotas síncronas `GET /api/plans/{change_id}/git`, `POST /api/plans/{change_id}/git/promote` e `POST /api/plans/{change_id}/git/abandon` com lock não-bloqueante (`409 WORKSPACE_BUSY`), mantendo `GET /api/overview` intacto.

Arquivos permitidos para os candidatos T1, T2 e T3 após aprovação explícita do respectivo delta:

- `udh/execution/handoff.py`
- `udh/planning/plan_orchestrator.py`
- `tests/test_managed_local_git.py`
- `tests/test_plan_orchestrator.py`

Arquivos permitidos para o candidato T4 após aprovação explícita do [delta T4](t4-http-openapi-exposure.md):

- `udh/web/server.py` *(arquivo protegido — alteração mínima explicitamente autorizada restrita a `managed_local_git: bool = False` e pré-condição de startup em `GuidedWebServer.__init__`)*
- `udh/web/routes_planning.py`
- `udh/web/jobs.py`
- `contracts/udh-api.openapi.json`
- `tests/test_web_planning_api.py`
- `tests/test_openapi_contract.py`
- `tests/test_app_cli.py`
- `tests/test_web_jobs.py`

Documentação separada do candidato: `proposal.md`, `t1-plan-branch.md`, `t2-plan-promotion.md`, `t3-plan-abandonment.md`, `t4-http-openapi-exposure.md`, `tasks.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json` neste diretório.

## Limites

T1, T2 e T3 estão integradas em `main`. A T4 cobre exclusivamente a ligação e exposição controlada HTTP/OpenAPI `1.1.0` com opt-in `--managed-local-git` (`False` por padrão) e está verificada na branch `feat/managed-local-git-t4` (`d8f3e66`), aguardando autorização humana explícita para integrar em `main`. Continuam fora de escopo: `frontend/`, migração SQLite (`v14+`), comandos CLI de promoção/abandono, rotas genéricas `/api/git/*`, recuperação de estado parcial ou revisão substituída, troca automática entre planos ativos, merge commit, squash, rebase, force-push, restauração de dados, importação de pastas pessoais, política de `.gitignore`/snapshot de arquivos ignorados e GitHub/rede. O snapshot local atual inclui arquivos ignorados. Publicar esse histórico exigiria uma política própria. Até a integração da T4 em `main`, a exposição HTTP de `managed_local_git` permanece apenas na branch `feat/managed-local-git-t4`.

A aprovação de T1 autorizou apenas o [delta T1](t1-plan-branch.md). A aprovação de T2 autorizou apenas o [delta T2](t2-plan-promotion.md). A aprovação de T3 autorizou apenas o [delta T3](t3-plan-abandonment.md) em 16/12/2026 (`21a4f38`). A aprovação de T4 autorizou o [delta T4](t4-http-openapi-exposure.md) em 16/12/2026 (`c24b14b`, incluindo a alteração mínima no arquivo protegido `udh/web/server.py`). [Tarefas e validação](tasks.md).
