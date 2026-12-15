# Tarefas — Git local gerenciado

- [x] Levantar a base atual e documentar [escopo](proposal.md) e [critérios T1](t1-plan-branch.md).
- [ ] Registrar aprovação humana explícita de T1 antes de alterar o código.
- [ ] Adicionar testes complementares com Git real em diretórios temporários, incluindo corrida entre processos e interrupção.
- [ ] Implementar o isolamento optativo e conferir as referências antes das mutações do orquestrador.
- [ ] Criar candidato isolado e rodar testes focados e verificações oficiais do AGENTS.md com ambiente compatível, zero skips e 50 aceites selados sem falha de infraestrutura.
- [ ] Obter revisão independente R2/F-02, registrar resumo de verificação e sincronizar documentação.
- [ ] Solicitar autorização de integração. Não publicar ou integrar por aprovação implícita.

## Linha de base anterior à implementação

Em `26af493`, no clone de trabalho Linux, passaram 6 testes de ManagedTicketHandoffUnitTests e 9 de PlanOrchestratorUnitTests. Reproduzir com:

```sh
PYTHONPATH=tests python3 -B -m unittest test_managed_ticket_handoff.ManagedTicketHandoffUnitTests test_plan_orchestrator.PlanOrchestratorUnitTests
```

Esse resultado não verifica T1. Podman e OpenSpec CLI indisponíveis neste ambiente. Os testes de ponta a ponta e gates de entrega de T1 permanecem pendentes.
