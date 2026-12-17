# Estado do projeto

16/12/2026. **Descoberta guiada (`feat/frontend-guided-discovery-v1`) reconciliada com `main` (`eac1ee7`); revalidação em curso.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Requisitos no [change aprovado](openspec/changes/frontend-guided-discovery-v1/proposal.md).

## Confirmado

- **Base `main` (`eac1ee7`):** Changes 1–11, alinhamento de engenharia e **T1–T4 de `managed-local-git`** (`d8f3e66`, `PlanBranch`, `promote_plan`, `abandon_plan`, `plan_git_status`, `--managed-local-git`, rotas `/api/plans/{change_id}/git*`, OpenAPI `1.1.0` com `88` rotas / `95` operações) integrados em `main` após Portão 2 e R2/F-02 `PASS` ([resumo T4](openspec/changes/managed-local-git/verification-summary.json)).
- **Branch `feat/frontend-guided-discovery-v1`:** Portão 1 aprovado em 14/12/2026; candidato `c9a9c04` entrega ideia, descoberta, respostas/confirmações separadas, rascunho, aprovação de snapshot e encaminhamento `SPEC_READY`, preservando T1 de consulta, sem novas dependências ou alterações em Core/OpenAPI/runtime/aceites.
- **Rodada anterior (`c9a9c04`, pré-merge):** frontend `60/60` + lint/formato/tipos/build PASS, estrutura `21/21` em cópia tmpfs limpa, Firefox contra Core real PASS; full (`551/552`) e `POC-01` (`conformance_ok:false`) reprovaram e R2 deu `RELEASE_BLOCKED` sem achados de código abertos ([resumo](openspec/changes/frontend-guided-discovery-v1/verification-summary.json)).

## Pendente

- Revalidar frontend (`lint`, `format:check`, `typecheck`, `test`, `build`), gates completos do Core (`structure`, `test`, `conformance`, `pocs`, `50` ATs selados) e revisão independente R2/F-02 após o merge com `main` (`eac1ee7`), preparando o Portão 2.
- Botões das rotas `/api/plans/{change_id}/git*`, planejamento/execução/entrega na nova UI, `UX-04` e `FE-23–FE-27` ficam para o próximo change OpenSpec após integração.
