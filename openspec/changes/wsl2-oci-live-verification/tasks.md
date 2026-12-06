# Tarefas da verificação OCI ao vivo no WSL2

Branch `fix/wsl2-oci-live-verification`. [Contrato aprovado](proposal.md)

- [x] Revisar o delta em contexto independente. A primeira rodada solicitou separar a confirmação do workspace gravável. A segunda aprovou o mount somente leitura, a publicação exclusiva, as condições de sucesso e os prazos preservados.
- [x] Implementar os ajustes nos verificadores OCI e na sincronização da POC-01. Os cinco testes complementares focados passaram no WSL2. A POC-01 anterior ao ajuste reproduziu a perda da observação ao vivo.
- [x] Reexecutar a POC-01 isoladamente. Candidato `aaff4cdf25b41b30972fd85930ae8004162b18db`, `PASS` em `81,617 s`, com `live_inspect=true:none:true`, confirmação publicada e limpeza verificada.
- [x] Revisar o código do candidato em contexto independente. Parecer favorável, com zero bloqueantes ou achados maiores e um achado menor de cobertura. Os cinco testes focados passaram na segunda execução do revisor. O teste de timeout da inspeção confirma a ausência do marcador. A sonda inteira sem confirmação e o timeout com confirmação tardia ainda não têm testes integrados dedicados.
- [x] Verificar provisionamento, build e artefato real no Debian WSL2. No candidato `aaff4cd`, `doctor --conformance` retornou `READY` e a suíte complementar passou `346/346` em `1.169,339 s`, com zero falhas, erros ou skips. Inclui as quatro POCs reais e os testes de provisionamento, build e execução do artefato.
- [x] Vincular os 50 AT selados e o parecer de código independente ao candidato exato. Registros consolidados das execuções de `5168093` abaixo. Os arquivos protegidos foram preservados.
- [x] Integrar em `main` por fast-forward a `069729b`, com o código e os testes do candidato verificado preservados.

## Evidências locais

Checkout LF em Debian WSL2 com Python 3.13.5 e Podman rootless. Os manifestos rastreados continuam iguais a `main`. Os manifestos do checkout temporário apontam para as imagens locais.

| Imagem | SHA-256 OCI usado no WSL2 |
|---|---|
| Pi | `2c4fdf2207986490841ed9f5fd32d9e4cf8207dd289125f32bf93d7f25369885` |
| OpenCode | `83990c7b05be5c008ec66e85e541e55584fb3209e3f6274cf5dd894c322c0baf` |
| artifact-only | `1beab677e928835f585ef38952cb32808c4a24073cc8a5b3feb3507aa7d1640c` |
| provision | `8caabaadbe6ea3188d8ae8ada4fd43ccf1ca510f1a9b54c5ede31465803d63e6` |

O resultado da POC-01 está em `/tmp/udh-wsl2-fix.mmL0ja.poc01.json`, SHA-256 `b520acdc565bb674675a56ac35e066e53a532579fb7e00a186f3c42d108ee5a1`. O arquivo `udh/poc.py` verificado tem SHA-256 `3f762bef49f6d38b3fa142770fc56e12c84a4c02f6df3b9f0caa6993547cc516`. `udh/runtime.py` tem SHA-256 `d2a4f420b0c0591a68e7b6952891d79d86363f2f29f81fd81ba135fd0dc7aeda`, igual ao snapshot `759f858` da regressão de 50 AT do ajuste de máscaras.

`git diff --check` e o lint dos testes novos e de `udh/runtime.py` passaram. O lint integral de `udh/poc.py` encontrou os mesmos dois imports sem uso de `main`. O controle foi compilado e exercitado pela CLI e pelo unittest no Debian WSL2.

| Evidência local temporária | SHA-256 |
|---|---|
| `/tmp/udh-wsl2-fix.mmL0ja.doctor.json` | `f753c7a7ed76567c42309449b0e657c03ab0034423e74112baf171918070e83f` |
| `/tmp/udh-wsl2-fix.mmL0ja.suite.log` | `73192c298b63e868687f6e12ba766541163bf224cd9e8bb66e5a1a3d1da45c40` |

A implementação e a verificação complementar foram concluídas na branch dedicada. Os 50 AT selados do snapshot anterior são evidência histórica do ajuste de máscaras.

## Regressão selada do candidato completo

Candidato `5168093c9fcf96260b3fc78078b4ebc54843a7e7`, em checkout temporário LF no Debian WSL2. O código e os testes complementares são idênticos aos de `aaff4cd`. Os controladores dos selos rodaram em série, sem alterações nos ATs, imagens ou manifestos rastreados.

| Selo | Métodos aprovados | Chamadas auditadas | Erros de infraestrutura |
|---|---:|---:|---:|
| v1 | 10/10 | 49 | 0 |
| v2 | 11/11 | 55 | 0 |
| v5 | 13/13 | 171 | 0 |
| v6, primeira rodada | 13/16 | 432 | 3 |
| v6, reexecução de três métodos | 2/3 | 267 | 1 |
| v6, reexecução do último método | 1/1 | 120 | 0 |

A primeira rodada encerrou com `47/50`. No v6, três chamadas do controlador terminaram sem resultado funcional verificável em `test_u5_migration_preserves_all_legacy_values`, `test_u6_migration_each_write_and_commit` e `test_u7_semantically_invalid_journals_refused`. O relatório registrou zero falhas de asserção e zero skips. A remoção dos contêineres e a limpeza dos temporários foram confirmadas.

A pedido do usuário, foi iniciada uma reexecução dos três métodos completos no mesmo candidato. A tentativa de reexecução integral foi interrompida após o término da chamada ativa do controlador. O lançador `/tmp/udh-seals-v6-retry.N41VKT.targeted.py` seleciona os três nomes por `unittest.TestLoader.testNamePatterns`, preserva os subcasos e chama `integrate_block.run_suite` do próprio selo. O selo é verificado antes e depois da execução.

Na reexecução dos três métodos, `test_u5_migration_preserves_all_legacy_values` e `test_u6_migration_each_write_and_commit` passaram. `test_u7_semantically_invalid_journals_refused` registrou uma ocorrência de infraestrutura durante a mutação da sequência de `RUN_CREATED`, diferente do subcaso com erro na rodada completa. O método inteiro passou na última reexecução, com 120 chamadas, zero erros de infraestrutura e remoção confirmada. O lançador dessa última reexecução foi `/tmp/udh-seals-v6-retry.N41VKT.u7.py`.

O resultado consolidado é **`50/50` métodos distintos aprovados no mesmo candidato**, com `47` da rodada completa, `2` da primeira reexecução seletiva e `1` da última. Os relatórios preservam as ocorrências de infraestrutura dos ensaios anteriores. Todos os ensaios registraram zero falhas de asserção e zero skips. Os controladores confirmaram a limpeza dos temporários e os selos conservaram a identidade.

| Resumo local temporário | SHA-256 |
|---|---|
| `/tmp/udh-seals-5168093.MImKBM.sealed-v1.summary.json` | `107d4392908c2deaab5a2850602f0b9adf8177fedea93606c702d047ea2dcabb` |
| `/tmp/udh-seals-5168093.MImKBM.sealed-v2.summary.json` | `65e85c9bb60096118e90e29900a91ad2858fbbc40e03f1412ceb300d7b4ed918` |
| `/tmp/udh-seals-5168093.MImKBM.sealed-v5.summary.json` | `91fe98aa120ff610e8dff1319bdc224e250fe62d1793bb47ded087726bbdf103` |
| `/tmp/udh-seals-5168093.MImKBM.sealed-v6.summary.json` | `43c1807e063ad92e44750059068094b7f4fa9e2068523b1accb1df33fb3232f8` |
| `/tmp/udh-seals-v6-retry.N41VKT.sealed-v6-targeted.summary.json` | `7905d10bf217429cf7a71602f879d784ae62789434a654c7e2d1eca1193dbe3c` |
| `/tmp/udh-seals-v6-retry.N41VKT.sealed-v6-u7.summary.json` | `3b92b575d47c7655d2797be4c0e0363118cd7c7b25fc70dd8632e658557b25e8` |

Comandos no checkout de verificação.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_poc_live_handshake tests.test_oci_mount_masks
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" python3 -m udh.poc --poc 01
PYTHONDONTWRITEBYTECODE=1 python3 -m udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" UDH_TEST_DISCOVERY_PI=1 \
  UDH_TEST_OPENSPEC="$HOME/.local/bin/openspec" python3 -m unittest discover -s tests -v
```
