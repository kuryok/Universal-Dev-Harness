# Git local gerenciado para planos do UDH

**Estado** T1 integrada em `main` via fast-forward local (`8f5fb85`, candidato `4f38deb`) em 15/12/2026 após autorização humana. **T2 aprovada em 15/12/2026 (`5201ea0`)**, implementada no candidato isolado `f66d0f0` (`feat/managed-local-git-t2`), verificada com gates completos (`21/21` estrutura, `40/40` focados, conformances `READY`, POCs `4/4`, complementar `573/573` `0` skips, `50/50` ATs selados `0` infra), R2/F-02 `PASS` (`0/0/1`) e **integrada em `main` via fast-forward em 16/12/2026** (com publicação em `origin/main` autorizada). **T3 aprovada em 16/12/2026 (`c2e5560`)**, implementada no candidato isolado `b7f17b0` (`feat/managed-local-git-t3`), verificada com gates completos (`21/21` estrutura, `50/50` focados, conformances `READY`, POCs `4/4`, complementar `583/583` `0` skips, `50/50` ATs selados `0` infra), R2/F-02 `PASS` (`0/0/0`) e **integrada em `main` via fast-forward em 16/12/2026** (com publicação em `origin/main` autorizada). Próximo incremento a especificar no OpenSpec: **T4** (exposição HTTP/OpenAPI). Base original T1 `26af493`. Branch de origem `feat/managed-local-git`.

## Objetivo

Quando um plano aprovado começa a modificar um aplicativo, preservar o commit de partida e manter os commits das tentativas numa branch local do plano. O operador pode comparar os dois históricos mesmo se a verificação falhar. Preservar a referência de partida não garante que seu conteúdo já foi aceito.

O fluxo atual cria snapshots antes da verificação na função interna `_verify_step` de `PlanOrchestrator._run_ticket_step`. A restauração de determinados bloqueios move HEAD. O primeiro incremento isola essas movimentações sem trocar a forma de verificar o artefato.

## Escopo fechado

[T1](t1-plan-branch.md) cobre somente o orquestrador de planos em workspace dedicado já inicializado pelo Core, com Git externo. Uma branch por plano, um plano ativo por workspace. Manter o histórico linear dos tickets dependentes. Sem novo banco, pacote ou serviço.

[T2](t2-plan-promotion.md) acrescenta somente a promoção explícita pós-`DELIVERED` da branch do plano verificado para a referência de origem (fast-forward estrito, retorno de `HEAD` à origem, limpeza da branch/marcador ativos e registro imutável em `refs/udh/promoted/...`) e a abertura do próximo plano aprovado no mesmo workspace.

[T3](t3-plan-abandonment.md) acrescenta somente o abandono explícito do plano vigente não promovido (árvore limpa obrigatória, ponta preservada em `refs/udh/abandoned/...`, retorno de `HEAD` e da cópia de trabalho à origem, sem SQLite) e a leitura determinística somente leitura de estado/diff (`plan_git_status`).

Arquivos permitidos para os candidatos T1, T2 e T3 após aprovação explícita do respectivo delta:

- `udh/execution/handoff.py`
- `udh/planning/plan_orchestrator.py`
- `tests/test_managed_local_git.py`
- `tests/test_plan_orchestrator.py`

Documentação separada do candidato: `proposal.md`, `t1-plan-branch.md`, `t2-plan-promotion.md`, `t3-plan-abandonment.md`, `tasks.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json` neste diretório.

## Limites

Até a aprovação e verificação da T3, sem encerramento/descarte/abandono de plano falho ou não promovido. Sem troca automática entre planos ativos, merge commit, squash, rebase, force-push, restauração de dados, importação de pastas pessoais, política de `.gitignore`/snapshot de arquivos ignorados, HTTP, CLI, OpenAPI, migração SQLite (`v14+`), frontend ou GitHub/rede. O snapshot local atual inclui arquivos ignorados. Publicar esse histórico exigiria uma política própria. Até a verificação completa da T3 e a exposição da T4, `managed_local_git` permanece experimental e optativo.

A aprovação de T1 autorizou apenas o [delta T1](t1-plan-branch.md). A aprovação de T2 autorizou apenas o [delta T2](t2-plan-promotion.md). A aprovação de T3 autorizou o [delta T3](t3-plan-abandonment.md) em 16/12/2026 (`21a4f38`). [Tarefas e validação](tasks.md).
