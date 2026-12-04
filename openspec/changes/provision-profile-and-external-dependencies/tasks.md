# Tarefas — Change 7 (`provision-profile-and-external-dependencies`)

**Branch:** `feat/change7-provision-profile-and-external-dependencies`. **Estado:** T1 e T2 concluídos; deltas de T2–T4 aprovados pelo usuário em 04/12/2026. Próximo incremento: T3.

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

- [x] **T2 — Mediador somente leitura `pacotes` (`C7-02`).** [Delta de contrato e verificação](t2-package-egress-mediator.md). Candidato `a7b53a0`.

  **R2/F-02 de código T2:** rodada 1 solicitou correções (2 BLOCKER, 4 MAJOR, 2 MINOR) em finalização/revogação, filtragem, framing, auditoria, limites e diagnóstico. Rodada 2 pediu ajustes residuais em revogação durante a limpeza, invalidação por timeout, encerramento TLS e diagnóstico (1 BLOCKER, 2 MAJOR, 1 MINOR). Candidato da rodada 2: `304/304` complementares PASS (`0` skipped); resultados não substituem a verificação do candidato revisado.

  **Candidato `a7b53a0` sobre `a396aa0`:** `20/20` focados PASS (50 execuções consecutivas) e `307/307` complementares PASS (`0` skipped, `135,753 s`, Pi local e OpenSpec 2.1.1). Revisão R2/F-02 de código `PASS` na rodada 3, sem achados remanescentes. Conferidos os hashes de código e testes entre suíte, revisão e commit.

  | Arquivo do candidato revisado | SHA-256 |
  |---|---|
  | `udh/package_mediator.py` | `67bbbc336b608a4fafdcce3c6b9f4ad0ee498596f40c16003fcb79fd9078b562` |
  | `udh/trust_store.py` | `2411373fda38d11d12eb6a806d920fcd72fbb9e4a8a2d035a43c3b8f4cf551b6` |
  | `tests/test_package_mediator.py` | `40891ff521607048c8c5f088e2a3ea09aeffa146e34b1410fece62ebdfd0e7f8` |

- [ ] **T3 — Perfil `provision`, imagem OCI dedicada e cache CAS (`C7-03`).** [Delta de contrato e verificação](t3-provision-runtime-and-cas.md); depende de T2 verificado.
- [ ] **T4 — Consumo offline, SQLite `v13` e evidências (`C7-04`).** [Delta de contrato e verificação](t4-offline-install-and-persistence.md); depende de T3 verificado.

  **R2/F-02 documental T2–T4 — `PASS` na rodada 4**, em contexto independente sobre a base `f9e0387`. Encerrados os achados de vínculo de sessão e recibo final, recuperação concorrente, identidade de build/artefato, limites e gates de promoção/handoff legados. A revisão confirmou os hashes abaixo. Checagem de links e whitespace concluída; sondagens locais de viabilidade feitas em Podman rootless. O usuário aprovou os três contratos em 04/12/2026.

  | Delta revisado | SHA-256 |
  |---|---|
  | T2 | `d9c9b06c80b4134e7150ee58121dd43af046bf915c5da5e145799861f20f74af` |
  | T3 | `cf5ba0ead483659e63e90e3bdfe93c423a7f899f2a1d5bea0390e8c4e085f869` |
  | T4 | `7a1f3fc9c86e8ae8fd6bdab57334107b33c64ecdc1f954eb7bc7305c4f765b70` |

- [ ] **Fechamento** — Suíte complementar completa (`0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS`, revisão independente R2/F-02 `PASS`, `verification-summary.json` (`<= 32 KiB`), sincronização documental e integração em `main`.
