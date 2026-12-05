# Estado do projeto

Atualizado: 04/12/2026. Fase: **Change 7 concluído, verificado e integrado em `main`** (`v0.7-change7-provision-profile-and-external-dependencies`).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/package_store.py`](udh/package_store.py)).
- **Imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (manifestos separados fixados por digest).
- **Ciclo backend (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8` e exportação `B3.9` com `GUIDE.md` `ADR-028`.
- **Dependências externas e consumo offline (`Change 7` — T1–T4 integrados em `main`):** política determinística e elevação `FAST → STANDARD` ([`udh/dependency_policy.py`](udh/dependency_policy.py)), mediador somente leitura via UDS ([`udh/package_mediator.py`](udh/package_mediator.py)), perfil `provision` e CAS verificada ([`udh/provision.py`](udh/provision.py)), projeção offline imutável, lançador `python3 -I -B`, protocolo `UDHBUILD1`, exclusão por `flock`, recuperação F-03 e evidências em SQLite `v13` ([`udh/dependency_workflow.py`](udh/dependency_workflow.py)).

## Pendente

- **Em proposta (`Change 8`):** [docs-and-authorized-skills](openspec/changes/docs-and-authorized-skills/proposal.md) (`DOC-01`/`02` e `SKILL-01`/`02`) na branch `feat/change8-docs-and-authorized-skills`, priorizando o fechamento do backend antes de `UX-04` — aguarda aprovação humana antes de código.
- **Demais itens do produto:** `UX-04` (após backend), terceiro agente (`Codex`), validação completa do Change 7 e navegador/interop em `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Revisar e aprovar [proposal.md](openspec/changes/docs-and-authorized-skills/proposal.md) e o contrato fechado de T1 (`C8-01` / `DOC-01`) na branch `feat/change8-docs-and-authorized-skills` antes de implementar `udh/project_docs.py`.

## Verificação

- **Change 7 completo (`bef127e`, Linux nativo Debian + Podman rootless 5.4.2):** `15/15` focados T4 (`20,289 s`), `341/341` complementares PASS (`0` skipped, `164,432 s`, Pi local + OpenSpec 2.1.1), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16` com `0` infra na reexecução limpa de `v6_unblock`) e R2/F-02 `PASS` em T1–T4 ([resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- **Limites honestos:** Change 7 foi validado em Linux nativo contra origem HTTPS fixture local (não executado em WSL2 nem contra o PyPI público).
- [README](README.md) para entrada. Não abrir credenciais nem limpar o workspace sem autorização.
