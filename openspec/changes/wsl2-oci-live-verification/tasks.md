# Tarefas da verificação OCI ao vivo no WSL2

Branch `fix/wsl2-oci-live-verification`. [Contrato aprovado](proposal.md)

- [x] Revisar o delta em contexto independente. A primeira rodada solicitou separar a confirmação do workspace gravável. A segunda aprovou o mount somente leitura, a publicação exclusiva, as condições de sucesso e os prazos preservados.
- [x] Implementar os ajustes nos verificadores OCI e na sincronização da POC-01. Os cinco testes complementares focados passaram no WSL2. A POC-01 anterior ao ajuste reproduziu a perda da observação ao vivo.
- [ ] Verificar POC-01, provisionamento, build e artefato real no Debian WSL2. Rodar todas as POCs, `doctor --conformance` e a suíte complementar.
- [ ] Para integração em `main`, vincular os 50 AT selados e o parecer de código independente ao candidato exato, preservando os arquivos protegidos.
