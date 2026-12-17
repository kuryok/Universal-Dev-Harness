# Estado do projeto

17/12/2026. **`frontend-guided-plans-v1` integrado em `main` (`f31dfc3`, candidato `d858787`) e publicado no GitHub (`origin/main`) após Portão 2 humano.**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e resumo em [proposta](openspec/changes/frontend-guided-plans-v1/proposal.md) e [resumo de verificação](openspec/changes/frontend-guided-plans-v1/verification-summary.json).

## Confirmado

- **`main` e `origin/main` sincronizados:** incluem Changes 1–11, alinhamento de engenharia, T1–T4 de `managed-local-git` (OpenAPI `1.1.0`, `88` rotas / `95` operações), `frontend-guided-discovery-v1` e `frontend-guided-plans-v1` (`d858787`: aba `"Planos"`, leitura FE-15, execução FE-16 `PLAN_RUN_NEXT`/`deliver` e `/api/plans/{change_id}/git*` em `13` arquivos de `frontend/src/`, `0` deps novas).
- **Gates verificados (`d858787`):** frontend `lint`, `format:check`, `typecheck`, `13` arquivos / `93/93` testes (`NODE_OPTIONS=--no-experimental-webstorage`), `build` (`305ms`); `22/22` estrutura (`11.648s`, `/tmp` limpo); `conformance` `READY` nas duas entradas (`pi`, `opencode`); `pocs` `4/4` `PASS` (`64.985s`); `591/591` complementares `0` skips (`721.491s`, ordem `README.md`); `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra, clone descartável `/tmp`); E2E Firefox real no Core (`1280/360 px`, alerta `401`); R2/F-02 `PASS` (`0/0/1`, `71ff9563-3e76-4bee-8c42-09128204c3cf`, dívida `minor` preservada).

## Pendente

- Próximo incremento (ex.: `FE-14`, `FE-17` ou próximo item aprovado) requer proposta OpenSpec própria e aprovação do Portão 1 antes de implementar.
- `FE-14`, `FE-17`–`FE-21`, `FE-23`–`FE-27`, `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte entregue.
