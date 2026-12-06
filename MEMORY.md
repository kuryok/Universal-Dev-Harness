# UDH — retomada curta

Atualizado: 06/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 7 integrado em `main` (`v0.7-change7-provision-profile-and-external-dependencies`):** T1 (`d062666`, política/elevação), T2 (`a7b53a0`, mediador UDS), T3 (`8573f3e`, perfil `provision` + CAS) e T4 (`bef127e`, consumo offline, projeção imutável, `UDHBUILD1`, SQLite `v13` e recuperação F-03).
- **Gates finais do Change 7 (`bef127e`, Linux nativo Debian + Podman 5.4.2 rootless):** `341/341` complementares PASS (`0` skipped, `164,432 s`), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`) PASS e R2/F-02 `PASS` em T1–T4 ([tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md), [resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- `feat/change8-docs-and-authorized-skills`, candidato `efe6472`. Windows nativo validado na API sem skills. Debian/WSL2 com `406/406` complementares, `doctor` `READY`, quatro POCs e `49/50` AT selados. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)
- Falta M3 v5. As reexecuções no WSL2 tiveram erros de infraestrutura, inclusive em armazenamento isolado. Reexecutar o método completo no mesmo código com Podman rootless estável. R2/F-02 de fechamento e integração pendentes. Evidências locais em `/tmp/c8.v6m3HS`.

## Cuidados
- O diff local em `udh/runtime.py` e `tests/test_oci_mount_masks.py` coincide com a correção em `main`. O checkout de trabalho conserva esses arquivos e o ZIP. `UX-04` segue após o backend.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem manifests OCI sem change aprovado; zero arquivos não-`.py` em `udh/`.
