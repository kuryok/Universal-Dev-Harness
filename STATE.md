# Estado do projeto

Atualizado: 04/12/2026. Fase: **Change 6 concluído, verificado e integrado em `main`** (`v0.6-change6-execution-loop-and-protected-delivery`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v12:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, planos/descoberta Change 5 (`v5–v9`), orquestração DAG (`v10`), execução protegida `B3.8` (`v11`) e entregas por modalidade `B3.9` (`v12`).
- **3 imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35 e `artifact-only` sem agentes (`localhost/udh-runtime-artifact`).
- **Ciclo backend completo (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi -> OpenCode`, loop limitado `ADR-014` (`udh/execution_loop.py`), DAG até `F-05` + smoke `B3.4` (`udh/plan_orchestrator.py`), execução protegida persistente `B3.8` com `/data` separado (`udh/protected_app.py`) e exportação autocontida `B3.9` com `GUIDE.md` `ADR-028` e smoke standalone (`udh/export_delivery.py`).
- **Verificação do Change 6 (`b52f719` em WSL2 Debian LF + Podman 5.4.2):** `263/263` complementares PASS (`0` skipped), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`161.396s`), `50/50` AT selados (`v1–v6` em `bd64764`; `714` chamadas, `0` infra) e R2/F-02 `PASS` ([resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)).

## Pendente

- **Próxima fase (`Change 7`):** perfil `provision` e dependências externas (`B2.4`/`B2.5`) — aguarda proposta/delta e aprovação no OpenSpec antes de código.
- **Demais itens do produto:** `UX-04` (Change 8), `DOC-01/02`, `SKILL-01/02`, terceiro agente (`Codex`), validação completa de navegador/interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Abrir proposta/especificação do **Change 7** (perfil `provision` / `B2.4`–`B2.5`) em nova branch dedicada a partir de `main` e submeter à aprovação humana antes de implementar.

## Verificação

- **WSL2 Debian (`6.6.87.2-microsoft-standard-WSL2 x86_64`, clone LF efêmero com manifests locais equivalentes em scripts/versões):** `263/263` complementares PASS (`796.463s`), `doctor --conformance` `READY`, `4/4` POCs PASS e `50/50` AT selados (`v1–v6`) PASS.
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
