# Tarefas — Change 7 (`provision-profile-and-external-dependencies`)

**Branch:** `feat/change7-provision-profile-and-external-dependencies`. **Estado:** Concluído (T1–T4 verificados, R2/F-02 `PASS`, gates finais `PASS`, pronto para integração em `main`).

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

- [x] **T3 — Perfil `provision`, imagem OCI dedicada e cache CAS (`C7-03`).** [Delta de contrato e verificação](t3-provision-runtime-and-cas.md). Candidato `8573f3e`.

  **R2/F-02 de código T3 — `PASS`, candidato `8573f3e` sobre `cb7f0ab`:** corrigido o MAJOR de propagação do diagnóstico do mediador, sem achados remanescentes no recorte revisado. Verificação independente: `19/19` focados e `326/326` complementares PASS (`0` skipped, `148,304 s`, Pi local e OpenSpec 2.1.1). A imagem `sha256:dd3e93390c3363ed31f416f16bcbfb9561874edaf78ab48906b37da1e4addb68` foi construída offline e verificada em Linux com Podman rootless 5.4.2 e cgroups v2. T3 não foi executado em WSL2 nem contra o PyPI público.

  | Arquivo do candidato T3 revisado | SHA-256 |
  |---|---|
  | `udh/runtime.py` | `cd7611392822ee526bc03f06711a74f25675356e6de82a47b69f00ebf527cbb3` |
  | `udh/provision.py` | `fd95cb8dd5006cbee26e68b870191979f5ac739298d8d5e5aaf077ae37141632` |
  | `udh/trust_store.py` | `6c9207a79799d20ae3f455cb247613d36696e3aca28e0fcfa8dcd5ff3bababf3` |
  | `runtime/build_image.py` | `755b87969d9892d87f8d791153e1963f01825dbbe7436194089bcaa294bf9bf6` |
  | `runtime/Containerfile.provision` | `cec2c5e9fd9674ab4b9bd9b795198ae4dd167bccf8c3e6784769cd4383a3294f` |
  | `runtime/provision_worker.py` | `e0bb6dfd018ca489747eee4e72dd6f1515d2cc8ef2f9e1941c8b4b70ee7cc188` |
  | `runtime/provision-image-manifest.json` | `b9b785ab807c79b33df046cc0cc4481dd5b19b4081d9a2fa0799fc2ce379db74` |
  | `tests/test_provision.py` | `0ece262e5ff7437fbf1511e40483d9fc4c490221bbd38594ce13b74bd62b01fd` |

- [x] **T4 — Consumo offline, SQLite `v13` e evidências (`C7-04`).** [Delta de contrato e verificação](t4-offline-install-and-persistence.md). Candidato `bef127e`.

  **R2/F-02 documental T2–T4 — `PASS` na rodada 4**, em contexto independente sobre a base `f9e0387`. Encerrados os achados de vínculo de sessão e recibo final, recuperação concorrente, identidade de build/artefato, limites e gates de promoção/handoff legados. A revisão confirmou os hashes abaixo. Checagem de links e whitespace concluída; sondagens locais de viabilidade feitas em Podman rootless. O usuário aprovou os três contratos em 04/12/2026.

  | Delta revisado | SHA-256 |
  |---|---|
  | T2 | `d9c9b06c80b4134e7150ee58121dd43af046bf915c5da5e145799861f20f74af` |
  | T3 | `cf5ba0ead483659e63e90e3bdfe93c423a7f899f2a1d5bea0390e8c4e085f869` |
  | T4 | `7a1f3fc9c86e8ae8fd6bdab57334107b33c64ecdc1f954eb7bc7305c4f765b70` |

  **R2/F-02 de código T4:** rodada 1 (`CHANGES_REQUESTED`: 2 BLOCKER, 6 MAJOR, 6 MINOR) corrigiu manutenção de `UNKNOWN` quando cleanup não é verificado, enquadramento/colisões e erros em `read_dependency_build`, publicação de projeção/artefato somente após `binding_ok` em `BEGIN IMMEDIATE`, revalidação de `route_policy_sha256`/`target_python_version`, ordem hash-antes-de-decode em `read_dependency_evidence`, elegibilidade de retry em revisão anterior, checagens de integridade `deep_check` e cobertura de testes. Rodada 2 (`CHANGES_REQUESTED`: 0 BLOCKER, 1 MAJOR, 4 MINOR) moveu a checagem de `mediator.trust_store` para antes de `run_lock`/`STARTED`, protegeu `RecursionError` e truncamento em `read_dependency_build`, endureceu colisões casefold em `_materialize_commit_snapshot`, checou `projection_sha256 IS NULL` em `PREPARE/ERROR` e removeu imports sem uso. Rodada 3 (`PASS`: `0 BLOCKER / 0 MAJOR / 0 MINOR`, contexto independente `e75d5032-cca1-4d61-a8ba-a1dc12980be0`) confirmou os 9 arquivos do candidato `bef127e`.

  | Arquivo do candidato T4 revisado (`bef127e`) | SHA-256 |
  |---|---|
  | `udh/dependency_workflow.py` | `ea8a0ea88060295d0801477076247a92a5f8f927b9a5a816b999b6b4f7f1b304` |
  | `udh/package_store.py` | `c7fa5f4b36bd164c669c9b2845db830041bc650450d0ddc1422273216a2d0b9c` |
  | `udh/migrations.py` | `3a693465fa430b00c91993c6fa1877cae8298090a84a2a95dd06d054e435c92c` |
  | `udh/store.py` | `d1735f33dea6b0888b326dc659c222e03e62761850f53ebd4074725d01a98cc3` |
  | `udh/service.py` | `20547cf6f3b567633388a0165ff69ee1adb65e018236a19cc38767d5d701d068` |
  | `udh/ticket_store.py` | `303fd0e928f967b49ca9371874c39f7f0b61e870283a7335935bed6c7db7f668` |
  | `udh/trust_store.py` | `542f2d8b18e2f9f4b06a0603680d3c8eaaa1cd2b18d79d0c13518e9df19def58` |
  | `udh/runtime.py` | `5bd89cd770c55f105eaaec91a30be7978420e9ed16fa2a0c4c2a6425511ce6b5` |
  | `tests/test_offline_dependencies.py` | `1e6c08cbcfc1321690fec97532e205d7904e453e7348df3aaf693fe6cdbd8913` |

- [x] **Fechamento** — Verificado sobre `bef127e` em Linux nativo Debian com Podman rootless 5.4.2: `15/15` focados de T4 (`20,289 s`), `341/341` complementares (`0` skipped, `164,432 s`, Pi local + OpenSpec 2.1.1), `doctor --conformance` `READY` (`pi` 1.2.0 + `opencode` 1.18.35), `4/4` POCs `PASS` (`23,607 s`), `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16` com `0` infra na reexecução limpa de `v6_unblock`), R2/F-02 `PASS`, [resumo compacto](verification-summary.json) (`<= 32 KiB`), sincronização documental e integração em `main`. Change 7 não foi exercitado em WSL2 nem contra o PyPI público.
