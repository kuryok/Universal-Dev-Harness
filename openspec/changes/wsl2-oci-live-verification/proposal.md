# Verificação OCI ao vivo no WSL2

**Estado** — integrado em `main` após verificação do candidato `5168093`. O usuário autorizou a implementação após parecer documental independente R2/F-02 favorável. Referências de contrato em Change 2 `C2-02` e `C2-06`, Change 7 `C7-03` e `C7-04`. Evidência inicial em `7881f7b`, `cc579a7` e `1825b90` na branch do Change 8. [Tarefas e evidências](tasks.md)

O WSL2 apresenta `/sys/fs/selinux` como máscara protetiva `tmpfs`. O ajuste local já ensaiado aceita esse destino em `provision`, build e execução do artefato. A POC-01 ainda exige um segundo `podman inspect` enquanto seu processo de sonda fica ativo por três segundos. Duas execuções retornaram `false:none:true` nessa observação, apesar de as outras checagens de isolamento terem passado.

Uma terceira execução com rastreamento dos comandos originais, no mesmo checkout WSL2, reproduziu o problema. O monitor recebeu `true` na primeira consulta bem-sucedida. A consulta completa partiu imediatamente depois e, em 1,557 s, retornou `false:none:true`. A POC-01 terminou `FAIL` em 82,003 s. A evidência temporária está em `/tmp/udh-oci-poc01-trace.json`, com SHA-256 `82cce8656b5677ae4487eb713fa17b6dadee22cbae1c7daca934e061a5e81651`.

## Escopo e arquivos

- Incorporar as duas inclusões locais de `/sys/fs/selinux` em [udh/runtime.py](../../../udh/runtime.py). Aceitar exclusivamente a máscara no destino exato, com tipo `tmpfs`, raiz `/`, flag `ro` por montagem e opção `size=0k`. Preservar a rejeição de duplicatas e mounts desconhecidos. Incluir os testes locais complementares em `tests/test_oci_mount_masks.py`.
- Em [udh/poc.py](../../../udh/poc.py), substituir a espera fixa da sonda POC-01 por uma confirmação publicada em um diretório temporário irmão de `workspace`. Montar apenas esse diretório em `/run/udh-scratch` como somente leitura. A sonda controlada confirma que não pode gravar nesse mount e aguarda o marcador antes de emitir `ISO_OK`. O callback publica o marcador por criação exclusiva após `podman inspect` retornar zero e observar exatamente `true:none:true`. Rejeição, timeout, erro de subprocesso ou falha de publicação deixam a sonda sem confirmação válida. O `PASS` ainda exige o resultado de inspeção registrado pelo host, saída normal da sonda com `ISO_OK`, os demais sinais de isolamento e limpeza confirmada. Os prazos atuais do watcher, da inspeção e do runtime de 15 s continuam em vigor. Uma observação tardia não pode aprovar uma execução expirada. Cobrir a sincronização em `tests/test_poc_live_handshake.py`.
- Branch dedicada `fix/wsl2-oci-live-verification`. Sem alterações em testes de aceite, selos, imagens ou manifestos rastreados. Usar digests locais no checkout de verificação WSL2. Nenhuma alteração no escopo de T2–T4 do Change 8.

## Critérios de verificação

1. Os testes complementares aceitam somente a máscara com a forma observada e rejeitam variações de tipo, raiz, modo, tamanho ou destino e entradas duplicadas.
2. A POC-01 observa `true:none:true` em Podman rootless. Os testes complementares cobrem a confirmação válida, estado rejeitado, retorno não zero, timeout, erro de subprocesso e falha de publicação. A ausência de confirmação impede `ISO_OK`. A sonda ao vivo comprova o mount somente leitura e a aprovação exige encerramento normal e limpeza.
3. O perfil `provision`, o build offline e a execução real do artefato passam. `doctor --conformance` retorna `READY`, as quatro POCs passam e a suíte complementar termina sem falhas, erros ou skips.
4. Para integração, registrar `50/50` AT selados e revisão independente R2/F-02, com os arquivos protegidos preservados e evidência vinculada ao candidato.
