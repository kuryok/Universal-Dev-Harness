# Nova revisão de rascunho OpenSpec (FE-25 T2)

- **Status:** proposta — Portão 1 pendente.
- **Branch:** `feat/frontend-guided-openspec-revision-v1`, criada de `main` em `d6bf0e0`.
- **Delta:** [T2 — Gerar nova revisão a partir do pedido aberto](t2-draft-revision.md) · [Tarefas](tasks.md).

## Problema e resultado

A [T1 de FE-25](../frontend-guided-openspec-review-v1/proposal.md), já integrada em `main` (`d6bf0e0`), registra o pedido de alteração e bloqueia a aprovação enquanto ele está aberto, mas ainda exige que a pessoa retire o pedido ou abra outra sessão para seguir. Esta **T2** fecha o laço de revisão antes da aprovação na aba **Descoberta**: permite acionar explicitamente a geração assíncrona (`202`) de uma nova revisão do rascunho a partir do pedido `OPEN`, com orçamento limitado (`3` revisões por sessão), rastreabilidade (`RESOLVED` com `resolved_snapshot_sha256`) e falha fechada (se a geração falhar ou devolver snapshot idêntico, o rascunho anterior e o pedido `OPEN` permanecem intactos).

Aproveita o mesmo recorte para sanear achados `minor` pontuais da revisão R2/F-02 da T1 nos arquivos já incluídos na lista fechada, sem ampliar fronteiras. A [matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md) orienta a prioridade `P1` de `FE-25`; o [baseline normativo](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) preserva os invariantes de `UX-02`.

## Fora de escopo

Leitura ou edição genérica de arquivos em `openspec/`, `UX-02` pós-aprovação sobre planos/tickets já aceitos, alteração da skill `grill-with-docs-udh` (`SKILL.md` com hash preservado), alteração de `udh/web/server.py` ou demais arquivos protegidos, **`FE-23`** (que seguirá em change OpenSpec separado após o Portão 2 desta T2), `FE-24`, `FE-26`, `FE-27`, `UX-04`, novas dependências, migração SQLite, mudança de política ou alteração de aceites selados.

## Portões

Portão 1: aprovação humana desta proposta, do delta e da lista fechada de arquivos. Portão 2: gates oficiais do Core e do frontend, Firefox ESR contra o Core real, R2/F-02 independente `PASS`, resumo compacto (`<= 32 KiB`) e aprovação humana antes de integrar em `main` ou publicar.
