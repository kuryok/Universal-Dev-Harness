# Tarefas — Correções de integração ponta a ponta (Changes 4–8)

Branch dedicada: `fix/e2e-integration-fixes` (worktree local em `/home/debian/udh-worktrees/fix-e2e-integration-fixes`). [Proposta](proposal.md)

- [x] Abrir worktree dedicada (`fix/e2e-integration-fixes`) a partir de `main` (`52fa179`) e documentar a especificação do change (`proposal.md` e `tasks.md`).
- [x] **E2E-01:** Atualizar guarda de versão em `udh/discovery_flow.py` (`< 9` em vez de `!= 9`) para suportar bancos SQLite `v9–v13`.
- [x] **E2E-02:** Emitir `environment_verified` (`linux-x86_64-podman-rootless-offline` quando `verdict == 'PASS'`, `None` caso contrário) nos relatórios `SMOKE_RESULT` do `udh/smoke.py`.
- [x] **E2E-03:** Alinhar `stack_profile` padrão para `'python3-stdlib-web-v1'` em `udh/plan_orchestrator.py` e `udh/trust_store.py` e rejeitar conflito silencioso de `stack_profile` em artefato já promovido na `TrustStore`.
- [x] Adicionar testes focados de regressão e teste E2E completo em `tests/test_e2e_integration_fixes.py`, alinhando as duas chamadas auxiliares de setup em `tests/test_plan_orchestrator.py` (linhas 1708 e 1745).
- [x] Executar verificação local na worktree: testes focados (`4/4` PASS), fluxo E2E completo em `v13` sem workarounds (`PASS`), `doctor --conformance` (`READY`), `4/4` POCs (`PASS`) e suíte complementar integral (`410/410` PASS, `0` skipped).
- [x] Registrar evidências locais neste arquivo e commitar localmente na branch `fix/e2e-integration-fixes` (sem alterar `main` nem fazer push).
- [ ] *(Gate futuro antes de integrar em `main`)* Executar regressão dos `50/50` AT selados (`v1–v6`), revisão independente R2/F-02 (`PASS`) e sincronização documental em `main`.

## Evidências locais (Debian 13 Linux nativo, Python 3.13.5, Podman 5.4.2 rootless, OpenSpec 2.1.1)

- **Testes focados + E2E completo em SQLite `v13`:** `4/4` PASS em `20,200 s` (`0` falhas, `0` erros, `0` skips).
  ```bash
  PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec \
    python3 -m unittest -v tests/test_e2e_integration_fixes.py
  ```
- **Suíte complementar integral (`tests/`):** `410/410` PASS em `175,654 s` (`0` falhas, `0` erros, `0` skips), com Pi OCI e OpenSpec 2.1.1 ativos.
  ```bash
  PYTHONDONTWRITEBYTECODE=1 UDH_TEST_DISCOVERY_PI=1 \
    UDH_TEST_OPENSPEC=/home/debian/.config/nvm/versions/node/v26.13.0/bin/openspec \
    python3 -m unittest discover -s tests
  ```
- **Preflight multi-agente:** `PYTHONDONTWRITEBYTECODE=1 python3 -m udh doctor --conformance` → `overall_status: READY` (`pi` 1.2.0 + `opencode` 1.18.35 por digest).
- **POCs fundacionais:** `PYTHONDONTWRITEBYTECODE=1 python3 -m udh.poc` → `overall_verdict: PASS` (`POC-01`, `POC-02`, `POC-03`, `POC-04` PASS em `20,386 s`).
- **Limites honestos:** Os `50/50` AT selados (`v1–v6`) e a revisão independente R2/F-02 ainda não foram executados neste commit local; nenhum arquivo protegido (`bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/*.json`) foi alterado.
