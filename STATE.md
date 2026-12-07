# Estado do projeto

Atualizado: 07/12/2026. **Change 8 + correções E2E (`e2e-integration-fixes`) integrados em `main`**.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Normativo: [baseline](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [openspec/project.md](openspec/project.md); [v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é nota derivada.

## Funciona

- **Core SQLite v1–v13:** ledger `transitions`, checkpoints F-03, leitura O(1), Política v2, descoberta/planos (`v5–v9`), DAG (`v10`), execução protegida `B3.8` (`v11`), entregas por modalidade `B3.9` (`v12`) e ledger opt-in de dependências (`v13`, [`udh/package_store.py`](udh/package_store.py)).
- **Imagens OCI dedicadas (`udh/runtime.py`, `runtime/`):** Pi 1.2.0, OpenCode 1.18.35, `artifact-only` e `provision` (manifestos separados fixados por digest).
- **Ciclo backend (`Change 5` + `Change 6`):** descoberta ao vivo (`DISC-01`), handoff `Pi → OpenCode`, loop limitado `ADR-014`, DAG até `F-05` + smoke `B3.4`, execução protegida `B3.8` e exportação `B3.9` com `GUIDE.md` `ADR-028`.
- **Dependências externas e consumo offline (`Change 7` — T1–T4 integrados em `main`):** política determinística e elevação `FAST → STANDARD` ([`udh/dependency_policy.py`](udh/dependency_policy.py)), mediador somente leitura via UDS ([`udh/package_mediator.py`](udh/package_mediator.py)), perfil `provision` e CAS verificada ([`udh/provision.py`](udh/provision.py)), projeção offline imutável, lançador `python3 -I -B`, protocolo `UDHBUILD1`, exclusão por `flock`, recuperação F-03 e evidências em SQLite `v13` ([`udh/dependency_workflow.py`](udh/dependency_workflow.py)).

## Pendente


- **Demais itens do produto:** `UX-04` (após backend), terceiro agente (`Codex`), interop de navegador em `WSL2` (`B1.1b`), `Chromium/Chrome`, `Memorix`, `Judge` consultivo e instalador. Ainda não é MVP liberável completo.

## Próxima tarefa

Retomar `UX-04` pelo recorte aprovado no OpenSpec.

## Verificação

- **Change 7 completo (`bef127e`, Linux nativo Debian + Podman rootless 5.4.2):** `15/15` focados T4 (`20,289 s`), `341/341` complementares PASS (`0` skipped, `164,432 s`, Pi local + OpenSpec 2.1.1), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16` com `0` infra na reexecução limpa de `v6_unblock`) e R2/F-02 `PASS` em T1–T4 ([resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- **Escopo do Change 7:** Linux nativo, origem HTTPS local de teste.
- **Change 8 (`efe6472`):** leitor MD/TXT/PDF com proveniência, catálogo autorizado de skills e contexto local de revisão, incluindo consulta sem skills no Windows. Em Debian/WSL2, `406/406` complementares sem skips, `doctor --conformance` `READY`, quatro POCs `PASS`, `50/50` AT selados e R2/F-02 final `PASS`. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)
- **Correção OCI em WSL2:** integrada em `main` (`9371eea`), com `346/346` complementares, quatro POCs e `50/50` AT selados no candidato da correção.
- **Correções de integração E2E (`b5446b9`, Debian 13 nativo):** `DiscoveryFlow` em SQLite `v9–v13`, `environment_verified` fail-closed no `SmokeRunner` e `stack_profile` padrão `python3-stdlib-web-v1` com rejeição de conflito na `TrustStore`. Passou `410/410` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)
