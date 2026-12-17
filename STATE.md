# Estado do projeto

17/12/2026. **`frontend-guided-discovery-v1` integrado em `main` (`b9be58d`) após aprovação humana do Portão 2.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [change integrado](openspec/changes/frontend-guided-discovery-v1/proposal.md).

## Confirmado

- **Base `main` (`b9be58d`):** Changes 1–11, alinhamento de engenharia, **T1–T4 de `managed-local-git`** (OpenAPI `1.1.0`, `88` rotas / `95` operações, `--managed-local-git`, `/api/plans/{change_id}/git*`) e **`frontend-guided-discovery-v1`** (FE-13 e jobs FE-22 até `SPEC_READY`, preservando T1 de consulta, sem novas dependências) integrados em `main` local (`origin/main` ainda em `eac1ee7` até push explícito).
- **Gates de integração (`a23d872`):** frontend `lint`, `format:check`, `typecheck`, `60/60` testes (`NODE_OPTIONS=--no-experimental-webstorage` sob Node `v26.13.0`), `build`; `22/22` estrutura (cópia limpa); `conformance` `READY` (`pi`, `opencode`); POCs `4/4` `PASS` (`70.103s`); `591/591` complementares `0` skips (ordem `README.md`); `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra) e R2/F-02 `PASS` (`0/0/0`, [resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json)).

## Pendente

- Abrir próximo change OpenSpec em nova branch dedicada a partir de `main` para planos/execução na UI consumindo `/api/plans/{change_id}/git`, `/git/promote` e `/git/abandon`.
- `UX-04`, `FE-23–FE-27`, terceiro agente no produto, Memorix, Judge e instalador seguem fora do recorte.
