# UDH — retomada curta

Atualizado em 13/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Branch `feat/frontend-guided-shell-v1`; candidato T1 `cf8ef4e`, base main `d7832f9`. Portão 2 bloqueado, sem integração. [Evidências](openspec/changes/frontend-guided-shell-v1/verification-summary.json).
- Debian 13.7 nativo tem as quatro imagens OCI nos digests exatos. Frontend lint/formato/tipos/22 testes/build PASS; ensaio real com 12 execuções sintéticas e fallback concluído, sem rede externa fisicamente desligada.
- Estrutura 21/21 após timeout inicial, OpenAPI 4/4, scripts/dev conformance READY após timeout inicial, POCs 4/4. bin/udh conformance falhou OpenCode BRIDGE_START_FAILED em rodada concorrente; repetir isoladamente.
- Duas fulls: 549 casos idênticos, 548 PASS, 1 falha, 0 erros/skips em cada. Primeira E2E PLAN_BLOCKED (causa desconhecida; isolado e segunda full E2E passaram). Segunda espera de recibo em test_provision:337.
- Diagnóstico reproduziu atraso: future pendente aos 10,002s; entrega aos 10,199s, finish aos 10,553s. Diagnóstico não é gate. Não atribuir causalidade ao PSI de I/O observado.
- R2 código sem achados; independente estrutura 21/21 e OpenAPI 4/4; registry 31 versões e audit 0 vulnerabilidades. Formal pendente de full/conformance/50 selados; selados não iniciados.

## Próximo passo
- Correção autorizada em 13/12. [Emenda T1](openspec/changes/frontend-guided-shell-v1/t1-provision-startup-fix.md): duas sondas consumidoras independentes (~3s cada) com concorrência limitada a dois, sem cache/relaxamento. Próximo: regressões primeiro, alteração restrita a provision.py/test_provision.py, gates completos e R2 formal.

## Cuidados
- Nenhuma fonte, teste, contrato, runtime ou selo alterado nesta sessão. Alteração local prévia de AGENTS.md preservada. Main intacta.
- Ferramentas aprovadas preparadas com autorização de acesso local/rede: `/tmp/udh-c11-tools/`, Node 24.22.1, npm 11.19.1, OpenSpec 2.1.1. Evidências temporárias em `/tmp/udh-c11-verification/`; não são referências duráveis.
- Histórico T6 e falhas anteriores nos resumos respectivos. Preservar arquivos congelados/protegidos; zero bytecode nas execuções. Kit v0.3.1 permanece referência; instalação de ferramentas opcionais fora de T1.
