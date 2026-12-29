# Estado do projeto

29/12/2026. **`e2e-protected-access-and-openrouter-wiring` integrado em `main` (candidato `b0e997b`) após aprovação humana do Portão 2 (`main` local à frente de `origin/main` aguardando push se autorizado).**

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). Critérios e evidências em [proposta](openspec/changes/e2e-protected-access-and-openrouter-wiring/proposal.md) e [resumo de verificação](openspec/changes/e2e-protected-access-and-openrouter-wiring/verification-summary.json).

## Confirmado

- **`main` local íntegra:** inclui Changes 1–11, alinhamento de engenharia, T1–T4 de `managed-local-git` (OpenAPI `1.1.0`, `88` rotas / `95` operações), `frontend-guided-discovery-v1`, `frontend-guided-plans-v1` (`d858787`) e `e2e-protected-access-and-openrouter-wiring` (`b0e997b`: acesso protegido B3.8 em navegação top-level real `GET /_udh/auth` e encanamento ponta a ponta de `openrouter_free` em Discovery e `PLAN_RUN_NEXT`, `0` deps novas, OpenAPI/policy inalterados).
- **Gates verificados (`b0e997b`):** `23/23` estrutura (`11.856s`); `conformance` `READY` nas duas entradas (`pi`, `opencode`); `pocs` `4/4` `PASS`; `596/596` complementares `0` skips (`258.306s`, ordem `README.md`, `TMPDIR=/tmp`); `50/50` ATs selados `v1/v2/v5/v6` (`714` auditorias, `0` infra, clone descartável `/tmp`); ensaio real Firefox ESR em `a-<id>.localhost` (`0` erros de console); R2/F-02 `PASS` (`0/0/3`, `1d4596d5`, dívidas `minor` registradas para o Change 2).

## Pendente

- **Change 2** — [provedores LLM externos, OAuth PKCE e sintonia remota](openspec/changes/external-llm-providers-oauth-and-remote-tuning/proposal.md): Portão 1 aprovado e candidato `d9a8e1a` em `feat/external-llm-providers-oauth-and-remote-tuning`, com OpenAPI `1.2.0` (`91/98`), 22 arquivos de produto e zero novas dependências.
- `d9a8e1a`: estrutura `24/24`, OpenAPI `5/5`, conformance `READY` (`pi`, `opencode`), POCs `4/4`, complementares `606/606` sem skips e ATs selados `50/50` (`714` auditorias, `0` infra, clone temporário removido).
- **Portão 2 bloqueado:** R2/F-02 `CHANGES_REQUESTED` (1 bloqueante, 6 maiores, 2 menores). Resolver a redação SSE, o orçamento por execução, a revogação e as divergências de especificação/contrato antes de apresentar novo candidato. [Resumo de verificação](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json)
- Publicação de `main` em `origin/main` aguarda comando explícito do usuário; `UX-04`, terceiro agente, Memorix, Judge e instalador seguem fora do recorte entregue.
