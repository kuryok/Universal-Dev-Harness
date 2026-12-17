# T1 — Isolar tentativas num histórico local por plano

## Comportamento adicionado

A opção interna `managed_local_git` do orquestrador vem desligada. Nenhum parâmetro HTTP ou comando público é introduzido. Desligada, preserva o comportamento anterior em repositórios comuns. Recusar escrita se a opção estiver desligada e HEAD já estiver numa branch gerenciada. Reservar o prefixo `refs/heads/udh/plan/`.

1. Antes da primeira escrita do agente, validar a identidade aprovada pelo SQLite, a elegibilidade do ticket, os contratos e a árvore limpa. Exigir HEAD simbólico em branch local de partida, sem presumir o nome main. Recusar adoção de planos em andamento sem vínculo confiável. Não criar branch numa consulta ou num plano inelegível.
2. Derivar o identificador da branch pelo SHA-256 da representação JSON canônica da referência da especificação, revisão de aprovação e digest do plano, usando campos fixos. Usar Git externo do Core sem metadados graváveis pelo agente. Guardar a referência de partida e o SHA original em referências Git privadas do Core vinculadas à identidade do plano. Não inferir autorização de nomes, mensagens ou conteúdo de Git.
3. Criar a referência de trabalho no SHA de partida sem sobrescrever referências existentes. Vincular HEAD à branch de trabalho antes de qualquer alteração. Não modificar arquivos nessa transição. Serializar o trecho que verifica, prepara, executa e restaura por diretório Git, inclusive entre processos. Revalidar identidade e HEAD antes de cada commit e restauração. Uma disputa deve falhar sem escrita do concorrente.
4. Na retomada, exigir vínculo íntegro com o plano, referência original inalterada e ponta de trabalho coerente com os checkpoints e tentativas persistidos. Preservar as verificações de ancestralidade, conteúdo e evidência existentes. Em caso de divergência, estado parcial ou plano diferente, bloquear e explicar. Não tentar consertar a pasta mediante limpeza ou reset. A recuperação de falhas já reconhecidas pelo orquestrador permanece válida somente na branch de trabalho confirmada.
5. Os tickets seguintes continuam na mesma branch. Teste ou revisão positiva não move a referência original. Os commits não substituem aceite, revisão, smoke ou entrega. O Core mantém as decisões no SQLite.

## Critérios observáveis

- Dado um repositório limpo na referência S em A, executar dois tickets dependentes com alterações. S continua em A. HEAD aponta para a mesma branch de trabalho nos dois tickets. Os SHAs das evidências correspondem aos commits verificados.
- Repetir a chamada após reinício não duplica branch ou commit sem mudança. Interromper entre criação da referência e troca de HEAD deve preservar A e bloquear retomada ambígua.
- Simular alteração de HEAD, branch de trabalho preexistente sem vínculo, referência de partida movida, repositório sujo, HEAD destacado, segunda execução concorrente e plano diferente. Em cada caso comparar arquivos, índice e referências antes e depois da recusa.
- Forçar falha após commit com restauração permitida. Só a ponta da branch de trabalho pode voltar à base da tentativa. Preservar A e as evidências do erro.
- Com a opção desligada e fora do prefixo reservado, passar integralmente nas regressões anteriores. Nenhum teste depende de rede ou credenciais GitHub.
