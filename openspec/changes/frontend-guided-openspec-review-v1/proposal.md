# Revisão guiada de rascunhos OpenSpec

- **Status:** proposta — Portão 1 pendente.
- **Branch:** `feat/frontend-guided-openspec-review-v1`, criada de `main` em `db68785`.
- **Delta:** [T1 — Solicitar alterações antes da aprovação](t1-draft-change-request.md) · [Tarefas](tasks.md).

## Problema e resultado

A aba Descoberta já mostra os documentos do rascunho e permite aprovar o snapshot vigente. Hoje a pessoa pode deixar de aprová-lo, mas não tem uma ação estruturada para registrar o que precisa mudar. Este primeiro recorte de `FE-25` adiciona **Solicitar alterações** ao lado do rascunho existente: o Core registra o pedido, mantém o texto disponível após recarregar e impede aprovar aquele snapshot enquanto o pedido estiver aberto. A pessoa pode retirar o pedido explicitamente se decidir prosseguir com o rascunho original.

O recorte atende à etapa anterior à aprovação, aproveitando os documentos e o snapshot que a Descoberta já entrega. A [matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md) orienta a prioridade de `FE-25`; o [baseline normativo](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) define o fluxo `UX-02` mais amplo.

## Fora de escopo

Leitura genérica da árvore `openspec/`, edição de arquivos, geração de nova revisão, envio de texto ao agente, mudanças em tickets ou evidências, reabertura de trabalho aceito, avaliação de impacto/reclassificação de risco e fechamento de `UX-02`. `UX-04` e `FE-23`, `FE-24`, `FE-26`, `FE-27` seguem em backlog. Não há dependências novas, migração SQLite, mudança de política ou alteração de aceites selados.

## Portões

Portão 1: aprovação humana deste recorte, do delta e da lista fechada de arquivos. Portão 2: gates oficiais do Core e do frontend, Firefox ESR contra o Core real, R2/F-02 independente `PASS`, resumo compacto de verificação e aprovação humana antes de integrar/publicar.
