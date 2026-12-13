# UDH — retomada curta

Atualizado em 13/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- Branch `feat/frontend-guided-shell-v1`; código candidato `f2010c2`, frontend idêntico a `cf8ef4e`. Base main `d7832f9` intacta. Portão 2 aguarda aprovação humana explícita; sem merge/push. [Evidências](openspec/changes/frontend-guided-shell-v1/verification-summary.json).
- [Emenda T1](openspec/changes/frontend-guided-shell-v1/t1-provision-startup-fix.md) autorizada em 13/12, especificação `9897de6`: duas sondas consumidoras em paralelo limitado a dois, ambas aguardadas inclusive em erro, sem cache ou relaxamento. Código só provision.py/test_provision.py; 27 métodos prévios intactos e 3 testes acrescentados.
- Frontend lint/formato/tipos/22 testes/build PASS; ensaio real e fallback concluídos. Estrutura 21/21, OpenAPI 4/4, full 552/552 (0 skips), ambas conformances READY, POCs 4/4; cinco recibos isolados e módulo provision 22/22 PASS.
- Selados 50/50 únicos, 714 chamadas, 0 infra, temporários removidos, na rodada rootless VFS/tmpfs. R2/F-02 formal PASS 0/0/0, estrutura/contrato/regressões independentes 21/4/3.

## Próximo passo
- Obter aprovação humana do Portão 2 sobre a entrega revisada, registrar aprovação e integrar por fast-forward. [Tarefas](openspec/changes/frontend-guided-shell-v1/tasks.md). Autorização da correção não aprova merge.

## Cuidados
- Primeiras fulls 548/549: E2E PLAN_BLOCKED de causa desconhecida (isolado e posteriores passaram), depois espera de recibo. Primeira v5 overlay: 2 infra de cleanup. Não alegar estabilização do overlay padrão; rodada aprovada usa VFS/tmpfs, mesmo digest e controles congelados.
- Rede externa do navegador não foi fisicamente desligada; dados/token sintéticos. UX-04, mutações UI e Windows/interop fora de T1. Nenhum contrato, política, schema, manifest ou selo alterado.
- `/tmp/udh-c11-tools/`: Node 24.22.1, npm 11.19.1, OpenSpec 2.1.1. Logs em `/tmp/udh-c11-fixed-verification/` são transitórios. Resumos/hashes no Git; Kit v0.3.1 permanece referência.
