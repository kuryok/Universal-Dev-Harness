# Estado do projeto

Atualizado: 04/12/2026. Fase: **Change 6 integrado em `main`; T1–T3 do Change 7 concluídos em `feat/change7-provision-profile-and-external-dependencies`**.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v12:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, planos/descoberta Change 5 (`v5–v9`), orquestração DAG (`v10`), execução protegida `B3.8` (`v11`) e entregas por modalidade `B3.9` (`v12`).
- **Imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35 e `artifact-only` em `main`; `provision` na branch do Change 7, com manifesto separado.
- **Ciclo backend completo (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi -> OpenCode`, loop limitado `ADR-014` (`udh/execution_loop.py`), DAG até `F-05` + smoke `B3.4` (`udh/plan_orchestrator.py`), execução protegida persistente `B3.8` com `/data` separado (`udh/protected_app.py`) e exportação autocontida `B3.9` com `GUIDE.md` `ADR-028` e smoke standalone (`udh/export_delivery.py`).
- **Verificação do Change 6 (`b52f719` em WSL2 Debian LF + Podman 5.4.2):** `263/263` complementares PASS (`0` skipped), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`161.396s`), `50/50` AT selados (`v1–v6` em `bd64764`; `714` chamadas, `0` infra) e R2/F-02 `PASS` ([resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)).
- **Change 7/T1 (`d062666`, na branch do change):** [`udh/dependency_policy.py`](udh/dependency_policy.py) valida manifestos, lockfiles e exceções de script e eleva `FAST → STANDARD` quando há pacotes novos.
- **Change 7/T2 (`a7b53a0`):** [`udh/package_mediator.py`](udh/package_mediator.py) serve catálogos e wheels somente leitura por UDS autenticado, com limites, cache transitória, auditoria e recibos.
- **Change 7/T3 (`8573f3e`):** imagem OCI `provision` dedicada e isolada; [`udh/provision.py`](udh/provision.py) revalida recibos, lockfile e grafo de dependências antes de publicar wheels na CAS.

## Pendente

- **Change 7:** T4 e [fechamento do change](openspec/changes/provision-profile-and-external-dependencies/tasks.md#L62) pendentes. A branch ainda não foi integrada a `main`: faltam os gates finais do Change 7.
- **Demais itens do produto:** `UX-04` (Change 8), `DOC-01/02`, `SKILL-01/02`, terceiro agente (`Codex`), validação completa de navegador/interop `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Implementar o [T4 aprovado](openspec/changes/provision-profile-and-external-dependencies/t4-offline-install-and-persistence.md): consumo offline, SQLite `v13` e evidências de dependências.

## Verificação

- **Change 7/T1 (`d062666`):** `24/24` focados e `287/287` complementares PASS (`0` skipped), R2/F-02 `PASS` na rodada 4; parecer e digests em [tarefas do Change 7](openspec/changes/provision-profile-and-external-dependencies/tasks.md).
- **Change 7/T2 (`a7b53a0`):** `20/20` focados e `307/307` complementares PASS (`0` skipped), R2/F-02 `PASS` na rodada 3.
- **Change 7/T3 (`8573f3e`):** `19/19` focados e `326/326` complementares PASS (`0` skipped), R2/F-02 `PASS` em Linux/Podman rootless. WSL2 não executado para T3.
- **WSL2 Debian (`6.6.87.2-microsoft-standard-WSL2 x86_64`, clone LF efêmero com manifests locais equivalentes em scripts/versões):** `263/263` complementares PASS (`796.463s`), `doctor --conformance` `READY`, `4/4` POCs PASS e `50/50` AT selados (`v1–v6`) PASS.
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
