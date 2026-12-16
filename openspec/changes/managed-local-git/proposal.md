# Git local gerenciado para planos do UDH

**Estado** T1 integrada em `main` via fast-forward local (`8f5fb85`, candidato `4f38deb`) em 15/12/2026 após autorização humana. **T2 aprovada em 15/12/2026 (`5201ea0`)**, implementada no candidato isolado `f66d0f0` (`feat/managed-local-git-t2`), verificada com gates completos (`21/21` estrutura, `40/40` focados, conformances `READY`, POCs `4/4`, complementar `573/573` `0` skips, `50/50` ATs selados `0` infra), R2/F-02 `PASS` (`0/0/1`) e **integrada em `main` via fast-forward em 16/12/2026** (com publicação em `origin/main` autorizada). Próximo incremento a especificar no OpenSpec: **T3** (abandono/descarte explícito de plano não promovido e leitura estruturada de estado/diff local) antes da exposição HTTP/OpenAPI (**T4**). Base original T1 `26af493`. Branch de origem `feat/managed-local-git`.

## Objetivo

Quando um plano aprovado começa a modificar um aplicativo, preservar o commit de partida e manter os commits das tentativas numa branch local do plano. O operador pode comparar os dois históricos mesmo se a verificação falhar. Preservar a referência de partida não garante que seu conteúdo já foi aceito.

O fluxo atual cria snapshots antes da verificação na função interna `_verify_step` de `PlanOrchestrator._run_ticket_step`. A restauração de determinados bloqueios move HEAD. O primeiro incremento isola essas movimentações sem trocar a forma de verificar o artefato.

## Escopo fechado

[T1](t1-plan-branch.md) cobre somente o orquestrador de planos em workspace dedicado já inicializado pelo Core, com Git externo. Uma branch por plano, um plano ativo por workspace. Manter o histórico linear dos tickets dependentes. Sem novo banco, pacote ou serviço.

[T2](t2-plan-promotion.md) acrescenta somente a promoção explícita pós-`DELIVERED` da branch do plano verificado para a referência de origem (fast-forward estrito, retorno de `HEAD` à origem, limpeza da branch/marcador ativos e registro imutável em `refs/udh/promoted/...`) e a abertura do próximo plano aprovado no mesmo workspace.

Arquivos permitidos para os candidatos T1 e T2 após aprovação explícita do respectivo delta:

- `udh/execution/handoff.py`
- `udh/planning/plan_orchestrator.py`
- `tests/test_managed_local_git.py`
- `tests/test_plan_orchestrator.py`

Documentação separada do candidato: `proposal.md`, `t1-plan-branch.md`, `t2-plan-promotion.md`, `tasks.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json` neste diretório.

## Limites

Sem encerramento/descarte/abandono de plano falho ou não promovido, troca automática entre planos ativos, merge commit, squash, rebase, force-push, restauração de dados, importação de pastas pessoais, política de `.gitignore`/snapshot de arquivos ignorados, HTTP, CLI, OpenAPI, migração SQLite (`v14+`), frontend ou GitHub/rede. O snapshot local atual inclui arquivos ignorados. Publicar esse histórico exigiria uma política própria. Até a verificação completa e aprovação da T2, `managed_local_git` permanece experimental e optativo.

A aprovação de T1 autorizou apenas o [delta T1](t1-plan-branch.md). A implementação de T2 exige aprovação humana explícita do [delta T2](t2-plan-promotion.md). [Tarefas e validação](tasks.md).
