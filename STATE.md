# Estado do projeto

Atualizado: 03/12/2026. Fase: **Change 5 integrado em `main`; Change 6 em andamento** (`feat/change6-execution-loop-and-protected-delivery` — T1–T2 R2/F-02 `PASS`, T3 implementado/verificado `257/257` PASS aguardando R2/F-02 de código, delta T4 validado R2/F-02 `PASS`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v4 e extensões Change 5 (SQLite v5–v9):** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, entrega ADR-028, planos persistidos de tickets (`TICKET-01`), contratos de cobertura B4.2 e sessões de descoberta persistidas (`DISC-01`).
- **3 imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode e `artifact-only` sem agentes (`localhost/udh-runtime-artifact`).
- **Gateway + Handoff F-03 + Troca de Agentes F-03/F-04 (`TICKET-02`):** handoff gerenciado E2E offline verificado PASS (`Pi -> OpenCode + artifact-only`), e 4/4 POCs PASS.
- **Descoberta e Especificação (`DISC-01`):** fluxo completo validado ao vivo com Pi 1.2.0 em contêiner (`network=none`), skill `grill-with-docs-udh`, inferência local Ollama, bloqueio de respostas não confirmadas e validação de snapshots canônicos com CLI oficial OpenSpec 2.1.1 até `SPEC_READY`.
- **Verificação geral:** 225/225 complementares, 50/50 AT selados (v1–v6; 714 chamadas, 0 infra), POC-01–04 4/4, revisão independente R2/F-02 PASS e ensaio ao vivo DISC-01 PASS ([resumo](openspec/changes/discover-plan-tickets/verification-summary.json)).

## Pendente

- **Change 6 (em andamento na branch `feat/change6-execution-loop-and-protected-delivery`):** T1 (`udh/execution_loop.py`, `ADR-014`) e T2 (`udh/plan_orchestrator.py`, SQLite `v10`, `F-02`/`F-05`/smoke `B3.4`) concluídos e aprovados em R2/F-02 (`PASS`). **T3 (`B3.8` — `udh/protected_app.py`, `udh/runtime.py`, SQLite `v11`)** implementado e verificado (`10/10` focados com E2E Podman rootless, `257/257` complementares PASS), aguardando revisão independente R2/F-02 de código. **T4 (`B3.9`)** com [delta validado R2/F-02 `PASS`](openspec/changes/execution-loop-and-protected-delivery/t4-export-and-modality-delivery.md), pendente de código.
- **Restante do produto:** perfil `provision` (`B2.4`/`B2.5`), `DOC-01/02`, `SKILL-01/02`, `UX-04`, terceiro agente (Codex), WSL2 (`B1.1b`), Chromium/Chrome, Memorix, Judge consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Concluir a revisão independente R2/F-02 do código de T3 (`B3.8`) na branch `feat/change6-execution-loop-and-protected-delivery` e implementar T4 (`B3.9`) conforme [t4-export-and-modality-delivery.md](openspec/changes/execution-loop-and-protected-delivery/t4-export-and-modality-delivery.md).

## Verificação

- `UDH_TEST_DISCOVERY_PI=1 UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec python3 -m unittest discover -s tests` (257 PASS em 03/12/2026).
- Ensaio real de descoberta via Ollama local (`C5-T3b.2b-03`: `qwen2.5:7b-instruct-q4_K_M` PASS até `SPEC_READY`).
- `PYTHONDONTWRITEBYTECODE=1 python3 -m udh.poc` (4/4 PASS).
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
