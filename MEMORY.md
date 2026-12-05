# UDH — retomada curta

Atualizado: 04/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 6 integrado em `main` (`v0.6-change6-execution-loop-and-protected-delivery`):** loop `ADR-014`, DAG até `F-05`, smoke `B3.4`, execução protegida `B3.8`, exportação `B3.9` e SQLite até `v12`.
- **Change 7 integrado em `main` (`v0.7-change7-provision-profile-and-external-dependencies`):** T1 (`d062666`, política/elevação), T2 (`a7b53a0`, mediador UDS), T3 (`8573f3e`, perfil `provision` + CAS) e T4 (`bef127e`, consumo offline, projeção imutável, `UDHBUILD1`, SQLite `v13` e recuperação F-03).
- **Gates finais do Change 7 (`bef127e`, Linux nativo Debian + Podman 5.4.2 rootless):** `341/341` complementares PASS (`0` skipped, `164,432 s`), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`) PASS e R2/F-02 `PASS` em T1–T4 ([tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md), [resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- Na branch `feat/change8-docs-and-authorized-skills`, revisar e aprovar [proposal.md](openspec/changes/docs-and-authorized-skills/proposal.md) e [tasks.md](openspec/changes/docs-and-authorized-skills/tasks.md) (**Change 8:** `DOC-01`/`02` e `SKILL-01`/`02`) antes de implementar T1 (`udh/project_docs.py`). `UX-04` foi reposicionado para após o fechamento do backend.

## Cuidados
- Change 7 não foi exercitado em WSL2 nem contra o PyPI público (validado em Linux nativo com fixture HTTPS local). `UX-04`, `DOC-01/02`, `SKILL-01/02`, Codex, Chromium/Chrome, Memorix, Judge, instalador e interop WSL2 continuam pendentes.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem manifests OCI sem change aprovado; zero arquivos não-`.py` em `udh/`.
