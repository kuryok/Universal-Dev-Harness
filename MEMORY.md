# UDH — retomada curta

Atualizado: 04/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 6 (`execution-loop-and-protected-delivery`) concluído e integrado em `main` (`v0.6-change6-execution-loop-and-protected-delivery`):** loop `ADR-014` (`udh/execution_loop.py`), DAG até `F-05` + smoke `B3.4` (`udh/plan_orchestrator.py`, SQLite `v10`), execução protegida `B3.8` (`udh/protected_app.py`, SQLite `v11`), exportação `B3.9` + `GUIDE.md` `ADR-028` (`udh/export_delivery.py`, SQLite `v12`) e estabilização WSL2 (`udh/gateway.py`, `udh/poc.py`, `tests/test_guided_ui.py` em `b52f719`).
- **Gates no WSL2 Debian LF (`Podman 5.4.2` rootless):** `263/263` complementares PASS (`0` skipped), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`161.396s`), `50/50` AT selados (`v1–v6` em `bd64764`) PASS e R2/F-02 `PASS` ([resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Branch `feat/change7-provision-profile-and-external-dependencies`: [proposta](openspec/changes/provision-profile-and-external-dependencies/proposal.md) e [tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md) do **Change 7** (`B2.1`–`B2.5`/subcontrato `B2.7`/`ADR-018 A`) aprovados pelo usuário em 04/12/2026; implementando **T1** (`udh/dependency_policy.py` + `tests/test_dependency_policy.py`). T2–T4 exigem deltas aprovados antes de código. Rascunho antigo de `openrouter_free` em `backup/openrouter-free-wip`.

## Cuidados
- `B2.4`/`B2.5`, `UX-04`, `DOC-01/02`, `SKILL-01/02`, Codex, Chromium/Chrome, Memorix, Judge e validação completa de navegador/interop `WSL2 (B1.1b)` seguem `NOT_RUN`; ainda não declarar MVP liberável completo.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS. Manifests do Git permanecem intactos; manifests locais WSL2 diferem apenas em `image_digest`/`image_ref`.
- Não alterar selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem os 3 manifests OCI existentes (`image-manifest.json`, `opencode-image-manifest.json`, `artifact-image-manifest.json`); zero arquivos não-`.py` em `udh/`.
