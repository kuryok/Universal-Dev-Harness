# Planos, execução e Git local gerenciado no frontend

- **Status:** MERGED_TO_MAIN — Portão 1 aprovado em 16/12/2026; candidato `d858787fde823163724232de64ccbf2367680f64` (após `15b72f8`) verificado nos gates completos e R2/F-02 `PASS`, Portão 2 aprovado em 17/12/2026 (“integre a main e faça github para web”), integrado em `main` via fast-forward (`f31dfc3`) e publicado em `origin/main`.
- **Branch:** `feat/frontend-guided-plans-v1`
- **Base:** `main` em `c2be5c1ad47477b8d2f0476341ae5a352205088e` (Changes 1–11, T1–T4 de `managed-local-git` e `frontend-guided-discovery-v1`).
- **Contrato:** OpenAPI `1.1.0`, `88` rotas / `95` operações, sem alteração de backend ou contrato proposta.
- **Delta único:** [T1 — Planos, execução e Git local gerenciado](t1-guided-plans-and-git.md).
- **Execução e verificação:** [tarefas](tasks.md) · [resumo de verificação](verification-summary.json).

## Problema e resultado

Após [frontend-guided-discovery-v1](../frontend-guided-discovery-v1/proposal.md) levar uma ideia até `SPEC_READY`, a interface React ainda não exibe planos aprovados, tickets e tentativas de execução, orquestração passo a passo (`PLAN_RUN_NEXT`), registro de entrega da integração (`deliver`) nem os controles de Git local gerenciado (`/api/plans/{change_id}/git*`).

Este change acrescenta a nova aba `"Planos"` no mesmo caminho `/`, preservando integralmente `"Execuções"` (T1) e `"Minha ideia"` (`frontend-guided-discovery-v1`). O usuário consegue listar e inspecionar planos existentes, disparar o próximo passo (`PLAN_RUN_NEXT`), acompanhar o job e as tentativas dos tickets, registrar a entrega da execução de integração quando elegível e consultar, promover ou abandonar a branch gerenciada do plano.

Em planos multi-ticket, avançar entre tickets dependentes continua exigindo revisão independente F-02 e aceite (`FE-17`), que permanecem fora deste incremento (realizados via CLI/API até mudança própria).

## Base do recorte

- [Matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md): leitura FE-15, execução FE-16 e acompanhamento de job `PLAN_RUN_NEXT` em FE-22.
- [Arquitetura do frontend](../../../docs/frontend/FRONTEND-ARCHITECTURE.md): Modo Guiado; preservar tema, layout e composição existentes, sem roteador SPA nem workbench completo.
- [Contrato comentado](../../../docs/frontend/FRONTEND-API-CONTRACT.md), [mapa do backend](../../../docs/frontend/BACKEND-CAPABILITY-MAP.md) e [OpenAPI vigente](../../../contracts/udh-api.openapi.json) (`1.1.0`).
- [Exposição HTTP de planos e execução](../http-api-full-backend-exposure/t3-plans-orchestration-and-review.md), [T4 do Git local gerenciado](../managed-local-git/t4-http-openapi-exposure.md) e [descoberta guiada v1](../frontend-guided-discovery-v1/proposal.md).

Os documentos em `docs/frontend/` incluem análises históricas; o contrato `1.1.0` publicado e este change aprovado prevalecem sobre interfaces ou bibliotecas sugeridas na documentação de apoio.

## Decisões fechadas para esta proposta (16/12/2026)

1. **Recorte funcional (`FE-15 leitura + FE-16 + /git*`):** incluir listagem e detalhe de planos (`GET /api/plans`, `/head`, `/{change_id}`, `/snapshot`, `/integration-run`), tentativas (`GET /api/runs/{id}/attempts`), execução (`POST .../run-next` com acompanhamento de `PLAN_RUN_NEXT` via `GET /api/jobs` e `GET /api/jobs/{job_id}`), leitura de entrega (`GET /api/runs/{id}`) + registro explícito (`POST /api/runs/{id}/deliver`) e Git local gerenciado (`GET .../git`, `POST .../git/promote`, `POST .../git/abandon`). Deixar `FE-14` e `FE-17` fora deste change.
2. **Zero novas dependências:** manter `frontend/package.json` e `frontend/package-lock.json` intocados; reutilizar componentes locais, HTML semântico, `radix-ui` e `lucide-react` já travados no lockfile. Adicionar a aba `"Planos"` em `/` sem roteador SPA e apresentar tickets/dependências em lista estruturada sem biblioteca de grafo (React Flow fora do recorte).
3. **Decisões no Core e confirmações humanas distintas:** estados, elegibilidade de entrega (`can_deliver`) e regras de promoção/abandono pertencem 100% ao Core determinístico. Promover e abandonar a branch exigem confirmações humanas explícitas e nunca pré-marcadas. Textos, caminhos e resumos retornados pelo servidor são tratados como dados não confiáveis.
4. **Respeito ao opt-in `--managed-local-git`:** respostas `409 MANAGED_LOCAL_GIT_DISABLED` (ou `WORKSPACE_UNCONFIGURED` / `GIT_DIR_UNCONFIGURED`) são exibidas de forma informativa na seção Git sem bloquear a leitura/execução de planos e sem tentar configurar ou alterar o servidor.

## Fora de escopo

FE-14 (`POST /api/specs/validate`, `POST /api/plans/approve-input`), escrita FE-15 (`materialize`, `reconcile`, `tickets/{id}/runs`, `contract`), FE-17 (`review-context`, `reviews`, `accept`), FE-18/FE-19 (aplicativos protegidos e exportação `B3.8`/`B3.9`), FE-20 (dependências/Provision), FE-21 (docs/skills), FE-23–FE-27 (multi-projeto, editor, leitor OpenSpec, `/api/git/*` genérico, chat), cancelamento genérico de jobs, novas dependências/lockfile, qualquer alteração em `udh/`, `contracts/`, `runtime/`, `AGENTS.md`, `frontend/AGENTS.md` ou testes de aceite, `UX-04` e validação Windows/interop.

## Portões

Portão 1: aprovação humana explícita desta proposta, do [delta](t1-guided-plans-and-git.md) e da lista fechada de arquivos antes de implementar. A autorização para criar a branch e redigir os documentos não aprova implementação de código de produto.

Portão 2: candidato isolado, gates completos atuais (`frontend`, `structure`, `conformance`, `pocs`, suíte complementar `0` skips, `50` ATs selados `0` infra), ensaio no Core real, resumo compacto (`<= 32 KiB`), revisão independente R2/F-02 `PASS` em sessão limpa e aprovação humana explícita antes de integrar em `main` ou publicar.
