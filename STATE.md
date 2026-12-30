# Estado do projeto

30/12/2026. **FE-25 T2 (`frontend-guided-openspec-revision-v1`) verificada na branch `feat/frontend-guided-openspec-revision-v1` — aguardando Portão 2.** [Proposta](openspec/changes/frontend-guided-openspec-revision-v1/proposal.md) · [Delta](openspec/changes/frontend-guided-openspec-revision-v1/t2-draft-revision.md) · [Tarefas](openspec/changes/frontend-guided-openspec-revision-v1/tasks.md) · [Resumo](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). `main` permanece sincronizada com `origin/main` em `d6bf0e0` (OpenAPI `1.3.0`, `93/100`) até aprovação humana do Portão 2.

## Confirmado

- **`main` (`d6bf0e0`):** Changes 1–11, Core `758135d`, workspace acoplado `5abc6f2`, FE-28 `b2f4126`, hardening `6bf10c4` e **FE-25 T1** (`5b40360`, OpenAPI `1.3.0`, `93/100`).
- **Candidato FE-25 T2 (`b8ffaf43762a902c77d263dd37d594c4458a8e0c`):** 13 arquivos da allowlist fechada (`+964/-35`), zero deps novas, zero migração SQLite, `policy_v2_sha256` preservado, OpenAPI **`1.4.0`** (`94` rotas / `101` operações) e job dedicado `DISCOVERY_DRAFT_REVISION` (`POST .../change-requests/revise`, recusado em `POST /api/jobs` com `400`).
- **Gates T2.4 em `b8ffaf4`:** estrutura `24/24`, frontend `lint`/`format:check`/`typecheck`/`build` `PASS` e Vitest `13/13` arquivos / `94/94` testes (`0` skips), conformance `READY` (`pi` `1.2.0`, `opencode` `1.18.35`), POCs `4/4`, suíte complementar `56` módulos / `623/623` (`0` skips, `300.532s`), `50/50` ATs selados (`714` auditorias, `0` infra, temporários removidos), Firefox `153.8.0esr` `PASS` no Core real + `PiAdapter` OCI (`0` console errors, `0` CSP, `0` 404, `favicon` `200`, `0` overflows `1280`/`360` px, `0` XSS, persistência pós-reload; headless `document.hasFocus()=false`).
- **Revisão independente R2/F-02:** `PASS` (`0 blocker / 0 major / 3 minor / 4 nit`, subagente `5deb0fa9-1be2-4665-8c8c-72d5fa539d19`).

## Próxima tarefa

- **Portão 2 de FE-25 T2:** aprovação humana para integrar `feat/frontend-guided-openspec-revision-v1` em `main` por fast-forward e publicar no GitHub.
- **Na sequência (change separado após Portão 2 de T2):** `FE-23` (múltiplos projetos/workspaces no Core).
