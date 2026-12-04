# Estado do projeto

Atualizado: 04/12/2026. Fase: **Change 6 integrado em `main` (`v0.6-change6-execution-loop-and-protected-delivery`); Change 7 aprovado para T1 em `feat/change7-provision-profile-and-external-dependencies`**.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v12:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, planos/descoberta Change 5 (`v5–v9`), orquestração DAG (`v10`), execução protegida `B3.8` (`v11`) e entregas por modalidade `B3.9` (`v12`).
- **3 imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35 e `artifact-only` sem agentes (`localhost/udh-runtime-artifact`).
- **Ciclo backend completo (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi -> OpenCode`, loop limitado `ADR-014` (`udh/execution_loop.py`), DAG até `F-05` + smoke `B3.4` (`udh/plan_orchestrator.py`), execução protegida persistente `B3.8` com `/data` separado (`udh/protected_app.py`) e exportação autocontida `B3.9` com `GUIDE.md` `ADR-028` e smoke standalone (`udh/export_delivery.py`).
- **Verificação do Change 6 (`b52f719` em WSL2 Debian LF + Podman 5.4.2):** `263/263` complementares PASS (`0` skipped), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`161.396s`), `50/50` AT selados (`v1–v6` em `bd64764`; `714` chamadas, `0` infra) e R2/F-02 `PASS` ([resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)).

## Pendente

- **Change 7 (`provision-profile-and-external-dependencies`, em `feat/change7-provision-profile-and-external-dependencies`):** [proposta](openspec/changes/provision-profile-and-external-dependencies/proposal.md) e [tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md) aprovados pelo usuário em 04/12/2026 (`B2.1`–`B2.5`/subcontrato `B2.7`/`ADR-018 A`, recorte T1–T4 + contrato fechado de T1); T1 em implementação; T2–T4 aguardam deltas aprovados.
- **Demais itens do produto:** `UX-04` (Change 8), `DOC-01/02`, `SKILL-01/02`, terceiro agente (`Codex`), validação completa de navegador/interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Implementar, verificar e submeter à revisão independente R2/F-02 o incremento **T1** (`udh/dependency_policy.py` e `tests/test_dependency_policy.py`) conforme [proposta aprovada do Change 7](openspec/changes/provision-profile-and-external-dependencies/proposal.md).

## Verificação

- **WSL2 Debian (`6.6.87.2-microsoft-standard-WSL2 x86_64`, clone LF efêmero com manifests locais equivalentes em scripts/versões):** `263/263` complementares PASS (`796.463s`), `doctor --conformance` `READY`, `4/4` POCs PASS e `50/50` AT selados (`v1–v6`) PASS.
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
