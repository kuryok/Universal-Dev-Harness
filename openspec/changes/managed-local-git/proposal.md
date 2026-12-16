# Git local gerenciado para planos do UDH

**Estado** T1 aprovada para implementação local (proposta 360f63e, registro b688c31), verificada com gates completos (`21/21` estrutura, `31/31` focados, `564/564` `0` skips, conformances `READY`, POCs `4/4`, `50/50` ATs selados `0` infra), R2/F-02 `PASS` e **integrada em `main` via fast-forward local em 15/12/2026** após autorização humana (sem `push` automático). A T2 será especificada em uma nova sessão com contexto limpo. Base `26af493`. Branch de origem `feat/managed-local-git`.

## Objetivo

Quando um plano aprovado começa a modificar um aplicativo, preservar o commit de partida e manter os commits das tentativas numa branch local do plano. O operador pode comparar os dois históricos mesmo se a verificação falhar. Preservar a referência de partida não garante que seu conteúdo já foi aceito.

O fluxo atual cria snapshots antes da verificação na função interna `_verify_step` de `PlanOrchestrator._run_ticket_step`. A restauração de determinados bloqueios move HEAD. O primeiro incremento isola essas movimentações sem trocar a forma de verificar o artefato.

## Escopo fechado

[T1](t1-plan-branch.md) cobre somente o orquestrador de planos em workspace dedicado já inicializado pelo Core, com Git externo. Uma branch por plano, um plano ativo por workspace. Manter o histórico linear dos tickets dependentes. Sem novo banco, pacote ou serviço.

Arquivos permitidos para o candidato T1 após aprovação explícita:

- `udh/execution/handoff.py`
- `udh/planning/plan_orchestrator.py`
- `tests/test_managed_local_git.py`
- `tests/test_plan_orchestrator.py`

Documentação separada do candidato: os três arquivos deste change, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json` neste diretório.

## Limites

Sem troca automática entre planos, promoção, merge, exclusão de branch, restauração de dados, importação de pastas pessoais, HTTP, frontend ou GitHub. O snapshot local atual inclui arquivos ignorados. Publicar esse histórico exigiria uma política própria. Um futuro incremento deverá tratar a promoção explícita de uma versão verificada e a abertura do próximo plano no mesmo workspace. Até lá, T1 é experimental e optativo.

A aprovação de T1 autoriza apenas o escopo do [delta](t1-plan-branch.md). [Tarefas e validação](tasks.md).
