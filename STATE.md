# Estado do projeto

Atualizado: 06/12/2026. **Change 7 integrado em `main`** (`v0.7-change7-provision-profile-and-external-dependencies`). **Change 8 em andamento na branch dedicada.**

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/package_store.py`](udh/package_store.py)).
- **Imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (manifestos separados fixados por digest).
- **Ciclo backend (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8` e exportação `B3.9` com `GUIDE.md` `ADR-028`.
- **Dependências externas e consumo offline (`Change 7` — T1–T4 integrados em `main`):** política determinística e elevação `FAST → STANDARD` ([`udh/dependency_policy.py`](udh/dependency_policy.py)), mediador somente leitura via UDS ([`udh/package_mediator.py`](udh/package_mediator.py)), perfil `provision` e CAS verificada ([`udh/provision.py`](udh/provision.py)), projeção offline imutável, lançador `python3 -I -B`, protocolo `UDHBUILD1`, exclusão por `flock`, recuperação F-03 e evidências em SQLite `v13` ([`udh/dependency_workflow.py`](udh/dependency_workflow.py)).

## Pendente

- **Change 8:** T1–T4 implementados e verificados. O candidato `efe6472` está bloqueado no aceite selado `49/50`. [Tarefas](openspec/changes/docs-and-authorized-skills/tasks.md) · [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)
- **Demais itens do produto:** `UX-04` (após backend), terceiro agente (`Codex`), interop de navegador em `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Reexecutar o método completo `MigrationAcceptance.test_m3_instrumented_interruption_and_replay` do selo v5 no mesmo candidato, em um ambiente com Podman rootless estável. A revisão final e a integração em `main` aguardam essa evidência.

## Verificação

- **Change 7 completo (`bef127e`, Linux nativo Debian + Podman rootless 5.4.2):** `15/15` focados T4 (`20,289 s`), `341/341` complementares PASS (`0` skipped, `164,432 s`, Pi local + OpenSpec 2.1.1), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16` com `0` infra na reexecução limpa de `v6_unblock`) e R2/F-02 `PASS` em T1–T4 ([resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- **Escopo do Change 7:** Linux nativo, origem HTTPS local de teste.
- **Change 8 (`efe6472`):** Windows nativo consulta MD, TXT e PDF pela API pública sem skills. Debian/WSL2 `406/406` complementares sem skips, `doctor --conformance` `READY`, quatro POCs `PASS`. Selos v1 `10/10`, v2 `11/11`, v5 `12/13` e v6 `16/16`. As reexecuções do v5 não recuperaram o M3 por erros de infraestrutura do Podman.
- **Correção OCI em WSL2:** integrada em `main` (`9371eea`), com `346/346` complementares, quatro POCs e `50/50` AT selados no candidato da correção.
