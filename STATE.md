# Estado do projeto

Atualizado: 03/12/2026. Fase: **Change 5 integrado em `main`; Change 6 (`T1`–`T4` concluídos e R2/F-02 `PASS`, aguardando Fechamento)** (`feat/change6-execution-loop-and-protected-delivery`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v4 e extensões Change 5 (SQLite v5–v9):** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, entrega ADR-028, planos persistidos de tickets (`TICKET-01`), contratos de cobertura B4.2 e sessões de descoberta persistidas (`DISC-01`).
- **3 imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode e `artifact-only` sem agentes (`localhost/udh-runtime-artifact`).
- **Gateway + Handoff F-03 + Troca de Agentes F-03/F-04 (`TICKET-02`):** handoff gerenciado E2E offline verificado PASS (`Pi -> OpenCode + artifact-only`), e 4/4 POCs PASS.
- **Descoberta e Especificação (`DISC-01`):** fluxo completo validado ao vivo com Pi 1.2.0 em contêiner (`network=none`), skill `grill-with-docs-udh`, inferência local Ollama, bloqueio de respostas não confirmadas e validação de snapshots canônicos com CLI oficial OpenSpec 2.1.1 até `SPEC_READY`.
- **Verificação geral:** 225/225 complementares, 50/50 AT selados (v1–v6; 714 chamadas, 0 infra), POC-01–04 4/4, revisão independente R2/F-02 PASS e ensaio ao vivo DISC-01 PASS ([resumo](openspec/changes/discover-plan-tickets/verification-summary.json)).

## Pendente

- **Change 6 (T1–T4 concluídos, aguardando Fechamento em Linux x86_64 rootless):** T1 (`udh/execution_loop.py`, `ADR-014`), T2 (`udh/plan_orchestrator.py`, SQLite `v10`, `F-02`/`F-05`/smoke `B3.4`), **T3 (`B3.8` — `udh/protected_app.py`, `udh/runtime.py`, SQLite `v11`)** e **T4 (`B3.9` — `udh/export_delivery.py`, SQLite `v12`, `GUIDE.md` `ADR-028`, smoke standalone e `DELIVERED`/`STALE`)** implementados e aprovados em revisão independente R2/F-02 (`PASS`). Falta rodar o fechamento completo em ambiente Linux x86_64 com Podman/imagens OCI e line endings LF (`doctor --conformance`, `4/4` POCs, `50/50` AT selados `v1–v6`, `verification-summary.json` e merge em `main`).
- **Restante do produto:** perfil `provision` (`B2.4`/`B2.5`), `DOC-01/02`, `SKILL-01/02`, `UX-04`, terceiro agente (Codex), WSL2 (`B1.1b`), Chromium/Chrome, Memorix, Judge consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Executar o **Fechamento** do Change 6 em Linux x86_64 rootless (com line endings LF e imagens OCI carregadas): suíte complementar completa, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`v1–v6`), `verification-summary.json` (`<= 32 KiB`) e merge em `main`.

## Verificação

- `tests/test_execution_loop.py` (`9/9` PASS), `tests/test_protected_app.py` (`9/9` PASS, `1` skipped sem Podman) e `tests/test_export_delivery.py` (`6/6` PASS) em WSL2 Debian após limpeza final de T4 (03/12/2026).
- Suíte completa no WSL2 sobre clone Windows CRLF apresentou 25 erros (`IMAGE_DIGEST_STALE`/selos `v1` por CRLF) e 1 falha (`doctor --conformance` `NOT_READY` sem imagens Podman locais).
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
