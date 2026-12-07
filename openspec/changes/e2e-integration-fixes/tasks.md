# Tarefas — Correções de integração ponta a ponta (Changes 4–8)

Branch dedicada: `fix/e2e-integration-fixes`. [Proposta](proposal.md) · [Resumo de verificação](verification-summary.json)

- [x] Abrir worktree dedicada (`fix/e2e-integration-fixes`) a partir de `main` (`52fa179`) e documentar a especificação do change (`proposal.md` e `tasks.md`).
- [x] **E2E-01:** Atualizar guarda de versão em `udh/discovery_flow.py` (`< 9` em vez de `!= 9`) para suportar bancos SQLite `v9–v13`.
- [x] **E2E-02:** Emitir `environment_verified` (`linux-x86_64-podman-rootless-offline`) nos relatórios `SMOKE_RESULT` do `udh/smoke.py` somente quando `verdict == 'PASS'`, `require_isolated_netns is True`, `os_name == 'linux'`, `arch == 'x86_64'`/`amd64` e `is_wsl2 is False` (via `env_probe` injetável); emitir `None` em qualquer outro caso (`FAIL`, `ERROR`, WSL2, arquitetura/SO não suportado, erro na sonda ou `require_isolated_netns=False`).
- [x] **E2E-03:** Alinhar `stack_profile` padrão para `'python3-stdlib-web-v1'` em `udh/plan_orchestrator.py` e `udh/trust_store.py`, rejeitar conflito silencioso de `stack_profile` em artefato já promovido na `TrustStore` e validar simetricamente `promo_manifest.get('stack_profile') == stack_profile` na retomada pós-crash (`existing_promo`) em `udh/plan_orchestrator.py`.
- [x] Adicionar testes focados de regressão (incluindo caminhos `ERROR`, descritor inválido, HTTP 500, WSL2, `aarch64`, `require_isolated_netns=False`, erro na sonda e guarda WSL2 no E2E ao vivo) e teste E2E completo em `tests/test_e2e_integration_fixes.py`, alinhando as duas chamadas auxiliares de setup em `tests/test_plan_orchestrator.py` (linhas 1708 e 1745).
- [x] Revisão independente R2/F-02 rodada 1 (`a5d45cc` → `FAIL`, 1 `MAJOR` em `udh/smoke.py` + 3 `MINOR`), correções aplicadas em `b5446b9` e rodada 2 (`b5446b9` → **`PASS`**, `0 BLOCKER`, `0 MAJOR`, `2 MINOR`).
- [x] Executar verificação completa sobre `b5446b9`: `4/4` focados + E2E `v13` (`19,958 s`), `410/410` complementares (`199,404 s`, `0` skips), `doctor --conformance` (`READY`), `4/4` POCs (`21,325 s`) e `50/50` AT selados (`v1–v6`: `10/10`, `11/11`, `13/13`, `16/16` em `345,09 s`, `0` infra).
- [x] Sincronizar documentação ativa, integrar em `main` por fast-forward e remover a worktree temporária.

## Evidências do candidato `b5446b9` (Debian 13 Linux nativo, Python 3.13.5, Podman 5.4.2 rootless, OpenSpec 2.1.1)

- **Testes focados + E2E completo em SQLite `v13`:** `4/4` PASS em `19,958 s` (`0` falhas, `0` erros, `0` skips).
- **Suíte complementar integral (`tests/`):** `410/410` PASS em `199,404 s` (`0` falhas, `0` erros, `0` skips), com Pi OCI e OpenSpec 2.1.1 ativos.
- **Preflight multi-agente (`python3 -m udh doctor --conformance`):** `READY` (`pi` 1.2.0 + `opencode` 1.18.35 por digest).
- **POCs fundacionais (`python3 -m udh.poc`):** `4/4` PASS em `21,325 s`.
- **Regressão selada (`v1–v6`):** `50/50` PASS em rodada única limpa (`345,09 s`, `0` infra, `temporary_removed=true` em todos os selos; detalhes e hashes em [verification-summary.json](verification-summary.json)).
- **Revisão independente R2/F-02 (rodada 2):** `PASS` (`0 BLOCKER`, `0 MAJOR`, `2 MINOR`), confirmando preservação de todos os arquivos protegidos (`bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/*.json`).
