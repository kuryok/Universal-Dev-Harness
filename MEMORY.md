# UDH — retomada curta

Atualizado: 06/12/2026. Ler [AGENTS.md](AGENTS.md), [STATE.md](STATE.md) e conferir Git. Memória não aprova requisitos nem substitui evidências.

## Estado confirmado
- **Change 7 integrado em `main` (`v0.7-change7-provision-profile-and-external-dependencies`):** T1 (`d062666`, política/elevação), T2 (`a7b53a0`, mediador UDS), T3 (`8573f3e`, perfil `provision` + CAS) e T4 (`bef127e`, consumo offline, projeção imutável, `UDHBUILD1`, SQLite `v13` e recuperação F-03).
- **Gates finais do Change 7 (`bef127e`, Linux nativo Debian + Podman 5.4.2 rootless):** `341/341` complementares PASS (`0` skipped, `164,432 s`), `doctor --conformance` `READY` (`pi` + `opencode`), `4/4` POCs PASS (`23,607 s`), `50/50` AT selados (`v1–v6`) PASS e R2/F-02 `PASS` em T1–T4 ([tarefas](openspec/changes/provision-profile-and-external-dependencies/tasks.md), [resumo](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
- Governança em [openspec/project.md](openspec/project.md) (`bootstrap/slice1/` congelado, resumos `<= 32 KiB`, 1 branch por change).

## Próximo passo
- `feat/change8-docs-and-authorized-skills`: T1 e T2 verificados, T2 em `40b1073`. T3 fechado em `4fa7793` com 18 aprovados, 2 skips condicionais em Debian/WSL2 e R2/F-02 de código `PASS`. Retomar pelo [delta T4](openspec/changes/docs-and-authorized-skills/t4-security-skill-and-review-context.md), revisado em R2/F-02 (PASS), com aprovação humana pendente. Gates amplos no fechamento. Correção OCI `aaff4cd` em `main` (`9371eea`).

## Cuidados
- WSL2, com diff local: `provision`, build offline e artefato passaram. Selos `50/50`. Suíte ampla `358/359`, com falha reproduzida na observação ativa de `POC-01`. Preserve `security-best-practices-corrigido.zip` até o delta T4 aprovado. `UX-04` segue após o backend.
- No Windows com WSL2, rodar testes em clone LF dentro do ext4 (`/tmp`) — `core.autocrlf` CRLF no NTFS quebra digests/selos `v1` e sockets UDS.
- Não alterar selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem manifests OCI sem change aprovado; zero arquivos não-`.py` em `udh/`.
