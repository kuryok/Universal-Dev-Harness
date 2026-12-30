# Gerenciamento multi-projeto e troca segura de workspace (FE-23 T1)

- **Status:** proposta — Portão 1 pendente.
- **Branch:** `feat/frontend-multi-project-v1`, criada de `main` em `8ed976c`.
- **Delta:** [T1 — Registro multi-projeto e troca segura de workspace](t1-multi-project-registry-and-switch.md) · [Tarefas](tasks.md).

## Problema e resultado

Hoje `GuidedWebServer` e `udh web` fixam um único par `--db`/`--store` por processo, impedindo gerenciar múltiplos projetos isolados e bloqueando `FE-24` (explorador/editor de arquivos) e `FE-26` (painel Git). Esta **T1** introduz o `ProjectRegistry` (100% Python stdlib, catálogo em `<projects_root>/registry.sqlite` sob raiz autorizada `--projects-root`), isolamento estrito por projeto (`core/udh.sqlite` `v13`, `core/trust_store/` e `workspace/` disjuntos, mantendo o cofre `B1.5` de provedores global à instância), endpoints `GET/POST /api/projects`, `GET /api/projects/{project_id}` e `POST /api/projects/{project_id}/select` (com bloqueio fail-closed `409 PROJECT_SWITCH_BUSY` em operação ativa), contrato OpenAPI **`1.5.0`** (`97` rotas / `105` operações), compatibilidade total com o modo legado single-project sem `--projects-root`, e `ProjectSwitcher` + `NewProjectDialog` no frontend sem novas dependências.

A [matriz de integração](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md) define `FE-23` como pré-requisito direto de `FE-24` e `FE-26`; o [baseline normativo](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) e [REPO-STRUCTURE.md](../../../docs/architecture/REPO-STRUCTURE.md) preservam as fronteiras do Core e a política de arquivos protegidos.

## Alteração de arquivo protegido (aprovação explícita no Portão 1)

Esta proposta solicita autorização explícita para alterar de forma cirúrgica **`udh/web/server.py`** (arquivo protegido em `AGENTS.md`) exclusivamente para introduzir o contexto trocável por projeto, o gate de concorrência/troca atômica `409` e o registro de `PROJECT_ROUTE_SPECS`. Permanecem integralmente preservados `B1.7`, `B3.6`, `DEF-04`, CSP e todos os demais arquivos protegidos (`udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `runtime/*.json`).

## Fora de escopo (FE-23 T2 e backlog)

Arquivamento, renomeação ou exclusão de projetos; provisionamento/anexação de `git_dir` externo, `managed_local_git`, `docs_root`, `protected_data_root` ou `exports_root` por projeto via UI/API; importação de diretórios arbitrários fora de `--projects-root`; execução simultânea de jobs em múltiplos projetos; `FE-24`, `FE-26`, `FE-27`, `UX-04`; novas dependências Python ou npm; migração do schema SQLite `v1–v13` dos projetos; mudança de `policy_v2_sha256` ou alteração dos aceites selados em `bootstrap/slice1/**`.

## Portões

Portão 1: aprovação humana desta proposta, do delta, da alteração cirúrgica de `udh/web/server.py` e da lista fechada de arquivos. Portão 2: gates oficiais do Core e do frontend, ensaio no Firefox ESR contra o Core real, revisão independente R2/F-02 `PASS`, `verification-summary.json` compacto (`<= 32 KiB`) e aprovação humana antes de integrar em `main` ou publicar.
