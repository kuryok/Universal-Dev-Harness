# Delta T4 (`C9-04`) — Integração Final, Regressão Completa e Fechamento do Change 9

- **Estado:** **Concluído, verificado e integrado em `main` (candidato `14e21e5`)** — `18/18` estrutura, `458/458` complementares (`0` skips, `232,518 s`), `doctor --conformance` `READY` (`pi` 1.2.0 + `opencode` 1.18.35), `4/4` POCs `PASS` (`24,381 s`), `50/50` ATs selados (`0` infra, `407,48 s`), R2/F-02 final `PASS` (`0/0/0`) e [`verification-summary.json`](verification-summary.json) gravado; integrado em `main` por fast-forward após aprovação humana explícita.
- **Branch dedicada:** `feat/change9-core-api-hardening-jobs-and-providers` (base `main`: `95e4a24d18429e9ec80ab5d7ea294bc37d3d6276`)
- **Referências:** [proposal.md](proposal.md) · [tasks.md](tasks.md) · [delta T2](t2-async-jobs-and-events.md) · [delta T3](t3-providers-and-credentials.md)

---

## 1. Escopo e Arquivos Permitidos em T4 (`C9-04`)

- **Escopo estrito:** zero edições em `udh/**` e zero alterações em arquivos protegidos (`bootstrap/slice1/**`, `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/execution/gateway.py`, `runtime/*.json`, nem nos 4 arquivos históricos/baseline verificados por SHA-256). Não cria `frontend/`.
- **Arquivos permitidos em T4:**
  - `contracts/udh-api.openapi.json` (atualização final de release `info.version` para `"0.9.0"` e descrição `Change 9`, mantendo `21` rotas e `24` operações HTTP);
  - `tests/test_openapi_contract.py` (asserção explícita `doc.get('info', {}).get('version') == '0.9.0'`);
  - `openspec/changes/core-api-hardening-jobs-and-providers/t4-release-and-verification.md`;
  - `openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json` (`<= 32 KiB`);
  - `openspec/changes/core-api-hardening-jobs-and-providers/proposal.md` e `openspec/changes/core-api-hardening-jobs-and-providers/tasks.md`;
  - Documentos ativos sincronizados: `STATE.md`, `MEMORY.md`, `README.md`, `AGENTS.md` e `openspec/project.md`.

---

## 2. Gates Obrigatórios de Aceite (`C9-04`)

1. **Preservação estrutural:** `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py udh/execution/gateway.py runtime` completamente vazio e árvore de trabalho limpa.
2. **Guarda estrutural:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → **`18/18` PASS**, `0` skips.
3. **Suíte complementar completa:** `TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=... UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test` → **`458/458` PASS**, `0` skips.
4. **Conformance multi-agente:** `PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance` e `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py conformance` → **`READY`** (`pi` e `opencode`).
5. **POCs fundacionais:** `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs` → **`4/4` PASS** (`POC-01`..`POC-04`).
6. **Regressão selada congelada (`v1`, `v2`, `v5`, `v6`):** `50/50` ATs únicos (`10/10` + `11/11` + `13/13` + `16/16`), **`0` falhas de infraestrutura**, temporários removidos (`temporary_removed = true`) em Debian 13 nativo.
7. **Revisão independente final R2/F-02:** subagente limpo em `main..<candidate_ref>` → **`PASS`** (`BLOCKER: 0`, `MAJOR: 0`, `MINOR: 0`).
8. **Resumo e aprovação humana:** `verification-summary.json` (`<= 32 KiB`) gravado com `merge_readiness: "READY_FOR_HUMAN_APPROVAL"` e documentos ativos sincronizados antes da aprovação humana explícita para o merge fast-forward em `main`.
