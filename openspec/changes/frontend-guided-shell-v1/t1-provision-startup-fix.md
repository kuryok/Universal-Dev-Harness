# Emenda T1 — Inicialização do provisionamento

**Status:** AUTORIZADA em 13/12/2026. Após o diagnóstico e a solicitação de escolha, o usuário determinou: “analise vc mesmo [...] corriga vc mesmo! Eu autorizo”. A autorização permite escolher e implementar a correção mínima do bloqueio fora do frontend. Não representa aprovação do Portão 2 ou integração em main.

Implementação `f2010c2` verificada: três regressões, cinco execuções oficiais do recibo, módulo 22/22, full consolidada 552/552 (0 skips), demais gates e R2/F-02 PASS. Limitações ambientais e incidentes preservados no [resumo](verification-summary.json).

## Problema e evidências

Duas fulls do candidato `cf8ef4e` executaram os mesmos 549 casos, com 548 PASS e uma falha distinta em cada. O E2E inicialmente bloqueado passou isoladamente e na segunda full; sua causa específica continua desconhecida. Na segunda full, `test_ingestion_waits_for_last_receipt` falhou na espera original de 10 segundos pelo início da entrega.

Um diagnóstico externo reproduziu a falha: o future estava pendente aos 10,002 s, a entrega começou aos 10,199 s e finish aos 10,553 s. Outra medição mostrou as duas sondas consumidoras independentes custando 2,958 s e 2,964 s em sequência, antes da validação do worker (2,882 s). Esses dados não demonstram a causa da primeira falha E2E nem atribuem causalidade ao PSI de I/O.

## Decisão e escopo

- Medir as imagens consumidora de desenvolvimento e de artefato por meio das mesmas sondas confiáveis existentes, em duas threads no máximo, usando exclusivamente a biblioteca padrão.
- Aguardar ambas as tarefas e suas limpezas antes de devolver resultado ou erro. Consumir resultados na ordem lógica desenvolvedor/artefato, preservando a precedência de erro e a associação das imagens.
- Só prosseguir para sessão do mediador, worker ou publicação CAS depois das duas medições válidas e da comparação estrita das versões. Conservar as duas listas de módulos protegidos.
- Não compartilhar sessão, credencial, pedido ou saída entre sondas. `RuntimeManager` fornece caminhos de configuração somente para leitura; cada sonda mantém arquivos temporários, nome de contêiner e vínculo de processo próprios.
- Cada contêiner conserva os mesmos limites, isolamento, imagem por digest, inspeções e limpeza. A concorrência adicional fica limitada às duas sondas independentes; não paralelizar os gates nem os ATs selados.

Esta emenda amplia excepcionalmente a lista de implementação de T1 apenas com:

~~~text
udh/dependencies/provision.py
tests/test_provision.py
~~~

Adicionar testes complementares ao segundo arquivo, sem alterar os casos existentes, especialmente suas esperas de 10 segundos. A sincronização de documentação e evidências fica em commits separados do candidato, conforme AGENTS.md.

## Critérios verificáveis

| ID | Critério | Verificação |
| --- | --- | --- |
| C11-P1 | As duas sondas são iniciadas independentemente e ambas são concluídas antes de usar os resultados, sem cache de confiança. | Novo teste complementar por barreira em sondas substitutas na fronteira de processo; falha com a execução serial anterior. |
| C11-P2 | Falha de qualquer sonda impede sessão/worker/CAS e aguarda a conclusão da outra, com erro propagado sem relaxamento. | Novo teste complementar cobrindo falha em cada imagem e conclusão de ambas. |
| C11-P3 | Versões consumidoras divergentes continuam recusadas antes de abrir sessão; a identidade e a ordem das imagens permanecem estáveis. | Novo teste complementar de incompatibilidade e asserções do resultado de C11-P1. |
| C11-P4 | O teste real de espera de recibo passa com suas esperas e assertivas originais. | Cinco execuções oficiais isoladas de `test_ingestion_waits_for_last_receipt` sem falhas; não equivalem à full. |
| C11-P5 | O candidato consolidado satisfaz todos os gates de T1. | Estrutura, contrato, mesma descoberta complementar acrescida apenas das regressões, zero skips, ambas as entradas conformance READY, 4 POCs, 50 ATs selados com zero infra e revisão independente R2/F-02. |

## Tarefas e verificação

1. Acrescentar as três regressões em `tests/test_provision.py` e observar a falha de concorrência no código serial. Usar `PYTHONPATH=tests`, sem bytecode, com `scripts/dev.py test -- tests.test_provision.ProvisionProbeSchedulingTests`.
2. Alterar somente a coordenação das duas medições em `udh/dependencies/provision.py`; executar as regressões e estrutura. Manter todos os testes existentes intactos.
3. Executar cinco vezes o teste real do recibo via runner oficial, depois o módulo de provisionamento e a full do candidato isolado. Registrar qualquer nova falha e mudar de abordagem se o mesmo bloqueio repetir.
4. Gerar candidato restrito aos dois arquivos; executar os demais gates em cópia limpa no SHA exato e submeter à revisão independente. Registrar evidências compactas e sincronizar os documentos antes do Portão 2.

## Fora do escopo e riscos

Sem novas dependências, cache de sondas, alteração de versões, imagem, contrato, schema, política, permissões, testes protegidos, selos, harness ou limites de tempo. Não alegar que esta correção resolve a primeira falha E2E sem evidência. Duas sondas podem aumentar a pressão instantânea no host; por isso a concorrência é fixa em dois, os gates seguem seriais e a melhoria real deve ser medida. A autorização da correção não substitui os gates nem a aprovação humana de integração.
