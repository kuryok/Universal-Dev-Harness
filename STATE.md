# Estado do projeto

30/12/2026. **FE-25 T2 (`frontend-guided-openspec-revision-v1`) integrada em `main` e publicada no GitHub após Portão 2.** [Proposta](openspec/changes/frontend-guided-openspec-revision-v1/proposal.md) · [Delta](openspec/changes/frontend-guided-openspec-revision-v1/t2-draft-revision.md) · [Tarefas](openspec/changes/frontend-guided-openspec-revision-v1/tasks.md) · [Resumo](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` sincronizada com `origin/main` via fast-forward a partir de `d6bf0e0` (OpenAPI **`1.4.0`**, `94` rotas / `101` operações).

## Confirmado

- **`main`:** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4`, **FE-25 T1** (`5b40360`, OpenAPI `1.3.0`, `93/100`) e **FE-25 T2** (`b8ffaf4`, OpenAPI **`1.4.0`**, `94/101`, job dedicado `DISCOVERY_DRAFT_REVISION`, `0` deps novas, `0` migração SQLite, `policy_v2_sha256` preservado).
- **Gates FE-25 T2 em `b8ffaf4`:** estrutura `24/24`, frontend `lint`/`format:check`/`typecheck`/`build` `PASS` e Vitest `13/13` arquivos / `94/94` testes (`0` skips), conformance `READY` (`pi` `1.2.0`, `opencode` `1.18.35`), POCs `4/4`, complementar `56` módulos / `623/623` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` infra, temporários removidos), Firefox `153.8.0esr` `PASS` (Core real + `PiAdapter` OCI; headless `document.hasFocus()=false`) e R2/F-02 `PASS` (`0/0/3/4`).

## Próxima tarefa

- **FE-23 (P2):** alinhar fronteiras arquiteturais (`ProjectRegistry`, isolamento por projeto, troca com `409` em operação ativa e recorte T1/T2) e abrir proposta T0 em branch dedicada (alterará `udh/web/server.py` protegido).
