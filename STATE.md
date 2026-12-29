# Estado do projeto

29/12/2026. **FE-25 T1 (`frontend-guided-openspec-review-v1`) verificado na branch `feat/frontend-guided-openspec-review-v1` — aguardando Portão 2.** Delta `8c70a4d`; candidato isolado `5b40360`. [Proposta](openspec/changes/frontend-guided-openspec-review-v1/proposal.md) · [Delta](openspec/changes/frontend-guided-openspec-review-v1/t1-draft-change-request.md) · [Tarefas](openspec/changes/frontend-guided-openspec-review-v1/tasks.md) · [Evidências](openspec/changes/frontend-guided-openspec-review-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` permanece em `579e7f0` (OpenAPI `1.2.0`, `91/98`) com `frontend-coupled-hardening-v1` integrado e publicado.

## Confirmado

- **`main` (`579e7f0`):** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126` e hardening `6bf10c4`. [Evidências do hardening](openspec/changes/frontend-coupled-hardening-v1/verification-summary.json).
- **FE-25 T1 (`5b40360`, OpenAPI `1.3.0`, `93` rotas / `100` operações):** pedidos de alteração em `payload_json` da sessão de Descoberta (sem migração SQLite, 0 deps novas), bloqueio `409` enquanto `OPEN` em `approve`/`answers`/`confirm`/`handoff`, retirada explícita com confirmação e UI em Modo Guiado/Engenharia.
- **Gates de `5b40360`:** estrutura `24/24`, conformance `READY` (`pi`, `opencode`, `policy_sha256` preservado), POCs `4/4`, suíte complementar `621/621` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` infra), frontend `93/93` (`13` arquivos, `100/100` OpenAPI), Firefox `153.8.0esr` `PASS` (`1280/360` px, `0` CSP/404/overflow/XSS; limitação headless de `document.hasFocus()` documentada) e revisão independente R2/F-02 `PASS` (`0/0/6/3`).

## Próxima tarefa

- **Portão 2 de FE-25 T1:** aguardar aprovação humana explícita para integrar `feat/frontend-guided-openspec-review-v1` em `main` e publicar.
