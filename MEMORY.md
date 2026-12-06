# UDH — retomada curta

Atualizado: 06/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 7 integrado em `main` (`v0.7-change7-provision-profile-and-external-dependencies`):** T1 (`d062666`, política/elevação), T2 (`a7b53a0`, mediador UDS), T3 (`8573f3e`, perfil `provision` + CAS) e T4 (`bef127e`, consumo offline, projeção imutável, `UDHBUILD1`, SQLite `v13` e recuperação F-03).
- **Gates finais do Change 7 (`bef127e`, Linux nativo Debian + Podman 5.4.2 rootless):** `341/341` complementares PASS (`0` skipped, `164,432 s`), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`) PASS e R2/F-02 `PASS` em T1–T4 ([tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md), [resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- `feat/change8-docs-and-authorized-skills` em `aa53811`, com T1–T4 verificados no recorte focado. Validar a integração com `main` `9371eea`, que já contém as máscaras OCI e a sincronização da POC-01. [Gates amplos](openspec/changes/docs-and-authorized-skills/tasks.md)
- Acesso Debian/WSL2 restabelecido. A correção de portabilidade do T4 foi autorizada e passou no recorte Windows (47 aprovados, nove skips POSIX). Executar os gates amplos no candidato corrigido e obter nova R2/F-02.

## Cuidados
- O diff local em `udh/runtime.py` e `tests/test_oci_mount_masks.py` coincide com a correção em `main`. O checkout de trabalho conserva esses arquivos e o ZIP. `UX-04` segue após o backend.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem manifests OCI sem change aprovado; zero arquivos não-`.py` em `udh/`.
