# Estado do projeto

17/12/2026. **Candidato `d858787` de `frontend-guided-plans-v1` verificado e aprovado em R2/F-02 na branch `feat/frontend-guided-plans-v1`; aguarda Portão 2 humano antes de integrar em `main` (`c2be5c1`).**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e resumo em [proposta](openspec/changes/frontend-guided-plans-v1/proposal.md) e [resumo de verificação](openspec/changes/frontend-guided-plans-v1/verification-summary.json).

## Confirmado

- **Base `main` (`c2be5c1` / `b9be58d`):** Changes 1–11, alinhamento de engenharia, T1–T4 de `managed-local-git` (OpenAPI `1.1.0`, `88` rotas / `95` operações) e `frontend-guided-discovery-v1` integrados em `main` local (`origin/main` ainda em `eac1ee7`).
- **Candidato `feat/frontend-guided-plans-v1` (`d858787`, após `15b72f8`):** aba `"Planos"`, leitura FE-15, execução FE-16 `PLAN_RUN_NEXT`/`deliver` e `/api/plans/{change_id}/git*` em `13` arquivos de `frontend/src/`, sem dependências novas nem mudanças no backend/contrato.
- **Gates de `d858787`:** frontend `lint`, `format:check`, `typecheck`, `13` arquivos / `93/93` testes (`NODE_OPTIONS=--no-experimental-webstorage`), `build` (`305ms`); `22/22` estrutura (`11.648s`, `/tmp` limpo); `conformance` `READY` nas duas entradas (`pi`, `opencode`); `pocs` `4/4` `PASS` (`64.985s`); `591/591` complementares `0` skips (`721.491s`, ordem `README.md`); `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra, clone descartável `/tmp`); E2E Firefox real no Core (`1280/360 px`, alerta `401`); R2/F-02 `PASS` (`0/0/1`, Rodada 2 em `71ff9563-3e76-4bee-8c42-09128204c3cf`, dívida `minor` preservada).

## Pendente

- **Portão 2 (`feat/frontend-guided-plans-v1`):** aprovação humana explícita para integrar `d858787` + fechamento em `main` (sem push automático).
- `FE-14`, `FE-17`–`FE-21`, `FE-23`–`FE-27`, `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte.
