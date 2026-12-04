# Tarefas — Change 7 (`provision-profile-and-external-dependencies`)

**Branch:** `feat/change7-provision-profile-and-external-dependencies`. **Estado:** T1 concluído em 04/12/2026; T2–T4 aguardam deltas aprovados.

- [x] **Aprovação da proposta e do contrato fechado de T1** — Validada em 4 rodadas R2/F-02 (`0` bloqueantes técnicos) e aprovada pelo usuário em 04/12/2026 ([proposta](proposal.md): recorte T1–T4, subcontrato de política de dependências de `B2.7`, perfil pure-wheel `python3-wheels-web-v1`, transporte UDS `/provision-ipc:ro` zero-egress-IP, worker stdlib wheel-only na imagem `provision`, contrato fechado e arquivos permitidos de T1).
- [x] **T1 — Política determinística de dependências, lockfile, scripts e elevação `FAST → STANDARD` (`B2.4`/`B2.5`/subcontrato `B2.7`/`ADR-023`/`ADR-025`, `C7-01`).** `udh/dependency_policy.py` e `tests/test_dependency_policy.py` implementados em Python 3 stdlib (zero rede, zero Podman, zero migração SQLite). Candidato `d062666`, verificado com `24/24` focados e `287/287` complementares (`0` skipped, `132,856 s`, com Pi local e OpenSpec 2.1.1), revisão independente R2/F-02 `PASS`.

  **R2/F-02 de código — rodada 2, 04/12/2026: `CHANGES_REQUESTED`.** Base/spec `4db2cf4`; snapshot não commitado (`dependency_policy.py` SHA-256 `f0c0ea020015e3d54fcdf6b74a6a272763e33aaf9b2184161a14ef5db9fba363`; `test_dependency_policy.py` SHA-256 `eac9ef37651fae6f92066811ea4dd8663c577b1525d89345aed1db4d3d86d765`), verificado em contexto separado. Focados: `18/18` PASS. Suíte complementar: `281/281` PASS (`0` skipped, `137,266 s`, com Pi local e CLI OpenSpec habilitados). Achados daquela rodada:

  - **MAJOR — Validação do lockfile:** a checagem de registry podia ocultar a proibição de pacotes externos no perfil stdlib; a pertinência ao perfil de uma entrada também podia antecipar erros de estrutura em entradas posteriores.
  - **MAJOR — Revalidação de `ValidatedLockfile`:** `to_payload_dict()` falhava com `AttributeError` para item malformado antes de produzir `DependencyPolicyError` e o cartão da política.
  - **MINOR — Ordem da avaliação:** exceções avançadas inválidas eram reportadas antes de falhas no candidato ou baseline.
  - **MINOR — Cartão iniciante:** as ações para formato ou plataforma incompatíveis usavam jargão onde o contrato pede linguagem comum.

  **Rodada 3:** o revisor independente confirmou a resolução dos quatro achados (`23/23` focados, `286/286` complementares, `0` skipped) e apontou dois MINOR restantes: o código para registry não textual e a falta de um teste de decisão `ALLOW` para a tag composta `py2.py3`.

  **Rodada 4:** revisão independente `PASS`, sem achados remanescentes (0 BLOCKER, 0 MAJOR, 0 MINOR). O revisor confirmou `24/24` focados e `12/12` verificações adicionais. A suíte complementar passou no mesmo snapshot.

  | Arquivo do snapshot revisado (base `4db2cf4`) | SHA-256 |
  |---|---|
  | `udh/dependency_policy.py` | `a6f2410e062ba9ac8a3f914036b507ca702c4da27949fc36567a7b0d7952f265` |
  | `tests/test_dependency_policy.py` | `35266a46c10835ad5d9610d077976f7691b46b39d6e008a81b61eb4d97ed933c` |
  | `proposal.md` (contrato em `4db2cf4`) | `1025265141bd2fd06b748168553ed25ca9a5e95f31f86ab5e7b6ca9e3a17f77b` |

- [ ] **T2 — Mediador de egress para a finalidade `pacotes` (`B2.1`–`B2.3`, `ADR-018 A`, `DEF-04`, `C7-02`).** Abrir e aprovar delta de contrato/arquivos (`t2-package-egress-mediator.md`) antes de codificar; implementar mediador UDS somente leitura separado do Gateway de inferência com allowlist, anti-DNS-rebinding, política de cache `B2.3`, limites por `run_id`, redação `DEF-04`, auditoria JSONL (`policy_sha256` + `response_sha256`) e matriz negativa `A4`/`POC-01` contra fixture PEP 503 local; validar em R2/F-02.
- [ ] **T3 — Perfil `provision`, imagem OCI dedicada e cache CAS na `TrustStore` (`B2.4(b)(c)(d)`, `B2.5(a)`, `C7-03`).** Abrir e aprovar delta de contrato/arquivos (`t3-provision-runtime-and-cas.md`) antes de codificar; criar imagem `localhost/udh-runtime-provision` offline por digest (worker wheel-only), perfil `'provision'` fail-closed em `udh/runtime.py` (`/provision-input:ro`, `/provision-ipc:ro`, `/provision-out:rw`; sem workspace gravável/credenciais/rede direta) e ingestão confiável com cache CAS imutável anti-symlink/zip-slip/zip-bomb/sem `.pth`/sem shadowing; validar em Podman rootless e R2/F-02.
- [ ] **T4 — Consumo offline da cache CAS, persistência SQLite `v12 → v13` e evidência de pacotes no run (`B2.4(e)(f)(g)(h)`, `B2.5(b)(d)(e)`, `C7-04`).** Abrir e aprovar delta de contrato/arquivos (`t4-offline-install-and-persistence.md`) antes de codificar; implementar migração opt-in `v12 → v13`, instalação/consumo offline em `developer`/`artifact` (`--network=none`) a partir da cache `:ro` sem scripts, evidência oficial de pacotes/hashes e E2E completo em Podman rootless; validar em R2/F-02.
- [ ] **Fechamento** — Suíte complementar completa (`0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS`, revisão independente R2/F-02 `PASS`, `verification-summary.json` (`<= 32 KiB`), sincronização documental e integração em `main`.
