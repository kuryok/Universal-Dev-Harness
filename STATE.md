# Estado do projeto

30/12/2026. `main` com recuperação do rascunho integrada por fast-forward de `7878e13` a `2f2a2d0` após aprovação humana. OpenAPI 1.6.0 (97 rotas, 105 operações).

## Incremento integrado

- [Recuperação de rascunho](openspec/changes/discovery-draft-recovery-v1/proposal.md) em `3a0eba2`, branch `feat/discovery-draft-recovery-v1-verified`. OpenAPI 1.6.0, sem novas rotas. Rejeição de conteúdo libera uma segunda chamada manual limitada pelo Core.
- [Evidências](openspec/changes/discovery-draft-recovery-v1/verification-summary.json) com 653 testes complementares, zero skips, 27 de estrutura/CLI, 113 de frontend, conformance READY, quatro POCs e 50 ATs selados (714 auditorias, zero falhas de infraestrutura). R2/F-02 PASS.
- E2E em `/tmp/udh-live` com React e Core na porta 8765. O rascunho `todo-restore-view-e2e` passou na tentativa excepcional autorizada. Aprovação humana de r12 registrada pelo React. Handoff SUCCEEDED, SPEC_READY na revisão 14 com o mesmo SHA-256 e OpenSpec 2.1.1. Três chamadas de quatro, custo zero.

## Próximo passo

Entrada de todo-restore-view-e2e aprovada pelo React para r12, revisão 1, com 9 tarefas e 14 critérios. Plano materializado pelo React. Planos exibe os 9 tickets com cobertura dos 14 critérios. SHA-256 735e8092be52f50f5337e7d735ae7e9e3be54dd7ad73d5f6c0fe66d73d4ba8a8. Sem reconciliação ou execução. Aguardar autorização para avançar.

Main publicada no GitHub em `725bcbf`. Esta worktree conserva a edição local de 512 KiB e a proposta inicial. Consultar a documentação integrada na worktree de main.
