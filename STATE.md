# Estado do projeto

17/12/2026. **Descoberta guiada (`feat/frontend-guided-discovery-v1`) verificada pós-merge (`a23d872`); pronta para Portão 2.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [change aprovado](openspec/changes/frontend-guided-discovery-v1/proposal.md).

## Confirmado

- **Base `main` (`eac1ee7`):** Changes 1–11, alinhamento de engenharia e **T1–T4 de `managed-local-git`** (`d8f3e66`, `PlanBranch`, `promote_plan`, `abandon_plan`, `plan_git_status`, `--managed-local-git`, rotas `/api/plans/{change_id}/git*`, OpenAPI `1.1.0` com `88` rotas / `95` operações) integrados em `main` após Portão 2 e R2/F-02 `PASS` ([resumo T4](openspec/changes/managed-local-git/verification-summary.json)).
- **Branch `feat/frontend-guided-discovery-v1` (`a23d872`):** candidato `c9a9c04` reconciliado com `main` (`eac1ee7`); entrega ideia, descoberta, respostas/confirmações separadas, rascunho, aprovação de snapshot e encaminhamento `SPEC_READY`, preservando T1 de consulta, sem novas dependências ou alterações em Core/OpenAPI/runtime/aceites.
- **Gates pós-merge (`a23d872`):** frontend `lint`, `format:check`, `typecheck`, `60/60` testes (`NODE_OPTIONS=--no-experimental-webstorage` sob Node `v26.13.0`), `build`; `22/22` estrutura (cópia limpa); `conformance` `READY` (`pi`, `opencode`); POCs `4/4` `PASS` (`70.103s`); `591/591` complementares `0` skips (ordem `README.md`); `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra) e R2/F-02 independente `PASS` (`0/0/0`, [resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json)).

## Pendente

- Aprovação humana do Portão 2 para integrar `feat/frontend-guided-discovery-v1` em `main`.
- Após integração, abrir change OpenSpec dedicado para planos/execução na UI consumindo `/api/plans/{change_id}/git`, `/git/promote` e `/git/abandon`. `UX-04` e `FE-23–FE-27` seguem fora deste recorte.
