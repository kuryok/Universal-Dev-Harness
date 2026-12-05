# Tarefas da verificação OCI ao vivo no WSL2

Branch `fix/wsl2-oci-live-verification`. [Contrato aprovado](proposal.md)

- [x] Revisar o delta em contexto independente. A primeira rodada solicitou separar a confirmação do workspace gravável. A segunda aprovou o mount somente leitura, a publicação exclusiva, as condições de sucesso e os prazos preservados.
- [x] Implementar os ajustes nos verificadores OCI e na sincronização da POC-01. Os cinco testes complementares focados passaram no WSL2. A POC-01 anterior ao ajuste reproduziu a perda da observação ao vivo.
- [x] Reexecutar a POC-01 isoladamente. Candidato `aaff4cdf25b41b30972fd85930ae8004162b18db`, `PASS` em `81,617 s`, com `live_inspect=true:none:true`, confirmação publicada e limpeza verificada.
- [x] Revisar o código do candidato em contexto independente. Parecer favorável, com zero bloqueantes ou achados maiores e um achado menor de cobertura. Os cinco testes focados passaram na segunda execução do revisor. O teste de timeout da inspeção confirma a ausência do marcador. A sonda inteira sem confirmação e o timeout com confirmação tardia ainda não têm testes integrados dedicados.
- [x] Verificar provisionamento, build e artefato real no Debian WSL2. No candidato `aaff4cd`, `doctor --conformance` retornou `READY` e a suíte complementar passou `346/346` em `1.169,339 s`, com zero falhas, erros ou skips. Inclui as quatro POCs reais e os testes de provisionamento, build e execução do artefato.
- [ ] Para integração em `main`, vincular os 50 AT selados e o parecer de código independente ao candidato exato, preservando os arquivos protegidos.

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

A implementação e a verificação complementar foram concluídas na branch dedicada. Os 50 AT selados do snapshot anterior são evidência do ajuste de máscaras. A regressão selada do candidato completo e a integração em `main` permanecem pendentes.

Comandos no checkout de verificação.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_poc_live_handshake tests.test_oci_mount_masks
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" python3 -m udh.poc --poc 01
PYTHONDONTWRITEBYTECODE=1 python3 -m udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" UDH_TEST_DISCOVERY_PI=1 \
  UDH_TEST_OPENSPEC="$HOME/.local/bin/openspec" python3 -m unittest discover -s tests -v
```
