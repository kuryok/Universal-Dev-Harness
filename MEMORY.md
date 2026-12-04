# UDH — retomada curta

Atualizado: 03/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 5 (`discover-plan-tickets`) integrado em `main`:** SQLite v5–v9 (planos persistidos `TICKET-01`, contratos B4.2 e descoberta `DISC-01`), handoff gerenciado E2E offline `TICKET-02` (`Pi -> OpenCode + artifact-only`), gates offline completos (`225/225` complementares PASS, `4/4` POCs PASS, `50/50` AT selados `v1–v6` PASS, revisão R2/F-02 PASS em `089530d`).
- **Ensaio ao vivo `DISC-01` (`C5-T3b.2b-03`) PASS:** executado com sucesso em contêiner Podman (`network=none`), skill `grill-with-docs-udh`, Gateway local para Ollama (`qwen2.5:7b-instruct-q4_K_M`) e validação canônica estrita com OpenSpec CLI 2.1.1 até `SPEC_READY` em ambos os casos ([resumo](openspec/changes/discover-plan-tickets/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Branch `feat/change6-execution-loop-and-protected-delivery`: T1 (`udh/execution_loop.py`), T2 (`udh/plan_orchestrator.py`, SQLite `v10`), T3 (`udh/protected_app.py`, SQLite `v11`) e T4 (`udh/export_delivery.py`, SQLite `v12`) implementados e aprovados em R2/F-02 (`PASS`). Em WSL2 Debian sobre clone Windows CRLF, `test_execution_loop` (`9/9`), `test_protected_app` (`9/9`, `1` skipped) e `test_export_delivery` (`6/6`) passaram. Falta **Fechamento** em Linux x86_64 rootless completo (LF + Podman + imagens OCI): suíte completa, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados, `verification-summary.json` e merge em `main`. Rascunho antigo de `openrouter_free` em `backup/openrouter-free-wip`.

## Cuidados
- `DOC`/`SKILL`, `B2.4`, `B3.8`/`B3.9`, `UX-04`, Codex, Chromium/Chrome e WSL2 seguem `NOT_RUN`; ainda não declarar MVP liberável completo.
- `openrouter_free` foi validado apenas com dublês determinísticos (zero credenciais reais); rede externa exige consentimento explícito.
- Não alterar selos `v1`–`v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/image-manifest.json` nem `runtime/opencode-image-manifest.json`; zero arquivos não-`.py` em `udh/`; 1 branch por change + atualizar docs ativos a cada commit.
