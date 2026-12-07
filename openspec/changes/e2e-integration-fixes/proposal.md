# Correções de integração ponta a ponta (Changes 4–8)

**Estado** — integrado em `main` após verificação integral do candidato `b5446b9` (`410/410` complementares, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados `v1–v6` `PASS` com `0` infra e revisão independente R2/F-02 rodada 2 `PASS`). [Tarefas e evidências](tasks.md) · [Resumo de verificação](verification-summary.json)

## Contexto e casos encontrados no ensaio end-to-end

Um ensaio end-to-end contínuo sobre `main` (`52fa179`), encadeando sem helpers sintéticos as etapas reais de Change 8 (`docs/` MD/TXT/PDF + skill autorizada), Change 5 (`DiscoveryFlow` com Pi 1.2.0 OCI + validação real na CLI OpenSpec 2.1.1), Change 6 (`PlanOrchestrator` DAG `T1 → T2 → F-05` + `SmokeRunner` B3.4 + `deliver_run` + `PreviewManager` B3.6 + `ProtectedAppManager` B3.8 + `DeliveryModalityManager` B3.9) e auditoria SQLite `v13`, reproduziu **3 falhas reais de integração entre módulos**:

1. **Caso E2E-01 — `DiscoveryFlow` rejeita bancos SQLite `v10–v13`** ([udh/discovery_flow.py](../../../udh/discovery_flow.py#L176))
   - `DiscoveryFlow._transaction()` valida `if self._store._validate_schema(db) != 9:` em vez de `< 9`.
   - Como a tabela `discovery_sessions` criada na `v9` é preservada intacta nas versões `v10–v13` (necessárias para orquestração DAG, execução protegida, modalidades de entrega e dependências), qualquer chamada (`create`, `discover`, `answer`, `draft`, `handoff`, `show`) em banco migrado para `v10–v13` falha com `DiscoveryFlowError: Sessões de descoberta requerem migração explícita para SQLite v9.`.

2. **Caso E2E-02 — `record_protected_delivery` falha com evidência real produzida pelo `SmokeRunner`** ([udh/smoke.py](../../../udh/smoke.py#L300-L318) vs [udh/export_delivery.py](../../../udh/export_delivery.py#L1371-L1376))
   - `SmokeRunner.run_smoke()` grava o relatório oficial `SMOKE_RESULT` na `TrustStore` sem a chave `environment_verified`.
   - `DeliveryModalityManager.record_protected_delivery()` valida fail-closed `smoke_payload.get('environment_verified') == target_env` (`'linux-x86_64-podman-rootless-offline'`).
   - Como resultado, registrar a entrega protegida após uma execução real de `SmokeRunner` / `PlanOrchestrator` falha sempre com `ExportDeliveryError: Ambiente 'linux-x86_64-podman-rootless-offline' diverge do verificado (None).`. Os testes unitários anteriores não capturaram o defeito porque um helper sintético injetava `environment_verified` manualmente.

3. **Caso E2E-03 — Divergência de `stack_profile` padrão e reutilização silenciosa de manifesto em cache na `TrustStore`** ([udh/plan_orchestrator.py](../../../udh/plan_orchestrator.py#L1714), [udh/trust_store.py](../../../udh/trust_store.py#L639-L658) vs [udh/export_delivery.py](../../../udh/export_delivery.py#L72))
   - `PlanOrchestrator.run_next()` e `TrustStore.promote_artifact()` adotavam padrão `stack_profile='python3-stdlib-v1'`, enquanto `CoreService.promote_run_artifact()`, `runtime/artifact-image-manifest.json`, `udh/export_delivery.py`, `udh/dependency_policy.py`, `udh/package_store.py` e `udh/skill_catalog.py` utilizam `'python3-stdlib-web-v1'`.
   - Adicionalmente, `TrustStore.promote_artifact()` retornava silenciosamente o `manifest.json` existente por digest de arquivos mesmo quando o chamador solicitava um `stack_profile` divergente — impedindo que `F-05` reclassificasse o artefato após a promoção de `T2`.
   - Como resultado, `DeliveryModalityManager.export_and_verify_delivery()` rejeitava todo artefato produzido pelo `PlanOrchestrator` com `ExportDeliveryError: Perfil de stack não suportado para exportação B3.9: python3-stdlib-v1.`.

## Proposta de correção e escopo permitido

Fazer a menor correção determinística e fail-closed para os 3 casos, preservando invariantes de segurança, contratos existentes e todos os arquivos protegidos:

1. **[udh/discovery_flow.py](../../../udh/discovery_flow.py):**
   - Alterar a guarda em `DiscoveryFlow._transaction()` de `!= 9` para `< 9` (mantendo a validação de esquema `_validate_schema(db)`, rejeitando `v1–v8` e aceitando `v9–v13`).
2. **[udh/smoke.py](../../../udh/smoke.py):**
   - Definir constante explícita `PROTECTED_SMOKE_ENVIRONMENT = 'linux-x86_64-podman-rootless-offline'` (alinhada a `udh/service.py` e `udh/export_delivery.py`) e sonda de ambiente injetável `env_probe` (alinhada a `udh/export_delivery.py`).
   - Emitir `'environment_verified': PROTECTED_SMOKE_ENVIRONMENT` nos relatórios `SMOKE_RESULT` **somente** quando `verdict == 'PASS'`, `require_isolated_netns is True`, `os_name == 'linux'`, `arch == 'x86_64'` (ou `amd64`) e `is_wsl2 is False`; em qualquer outra condição (`FAIL`, `ERROR`, WSL2, arquitetura/SO não suportado, sonda falhando ou `require_isolated_netns=False`), emitir `None` (mantendo a verificação fail-closed em `udh/export_delivery.py`).
3. **[udh/plan_orchestrator.py](../../../udh/plan_orchestrator.py) e [udh/trust_store.py](../../../udh/trust_store.py):**
   - Alinhar o valor padrão de `stack_profile` em `PlanOrchestrator.run_next()` e `TrustStore.promote_artifact()` para `'python3-stdlib-web-v1'` (coerente com `CoreService.promote_run_artifact`, `artifact-image-manifest.json` e `export_delivery.py`).
   - Em `TrustStore.promote_artifact()`, quando `manifest.json` já existir para o `artifact_digest` e `existing.get('stack_profile') != stack_profile`, falhar fechado com `TrustStoreError` explícito em vez de retornar silenciosamente um manifesto com perfil divergente; validar também `promo_manifest.get('stack_profile') == stack_profile` na retomada pós-crash (`existing_promo`) em `udh/plan_orchestrator.py`.
4. **Testes complementares ([tests/test_e2e_integration_fixes.py](../../../tests/test_e2e_integration_fixes.py) e [tests/test_plan_orchestrator.py](../../../tests/test_plan_orchestrator.py)):**
   - Adicionar testes focados de regressão para E2E-01 (`DiscoveryFlow` em `v8` rejeitado e `v9..v13` aceito), E2E-02 (`SmokeRunner` gravando `environment_verified` somente em `PASS` e integrando com `record_protected_delivery`) e E2E-03 (padrão `python3-stdlib-web-v1` + rejeição fail-closed de conflito de `stack_profile` na `TrustStore`).
   - Adicionar teste de integração E2E completo (Change 8 → Change 5 → Change 6 `T1/T2/F-05/B3.4` → Preview `B3.6` → App Protegido `B3.8` + `record_protected_delivery` → Exportação `B3.9` + `GUIDE.md` + `verify_export_bundle` → `doctor --db` em SQLite `v13`).
   - Ajustar somente as duas chamadas auxiliares de setup em `tests/test_plan_orchestrator.py` que fixavam o antigo padrão `'python3-stdlib-v1'` sobre o mesmo worktree já promovido pelo orquestrador.

### Fora de escopo / arquivos protegidos intocados
- Não alterar `bootstrap/slice1/`, selos `v1–v6`, testes de aceite protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py` nem manifestos OCI (`runtime/*.json`).
- Não adicionar arquivos não-`.py` sob `udh/`, novas dependências externas ou alterações em `main`.

## Critérios de verificação

1. Testes focados de regressão (`tests/test_e2e_integration_fixes.py`) passam integralmente (`0` falhas, `0` erros, `0` skips no ambiente Linux nativo com Podman + OpenSpec 2.1.1).
2. Fluxo E2E completo de ponta a ponta (SQLite `v13` do início ao fim, sem workarounds) passa integralmente: Etapa 0 (`doctor --conformance READY`) → Etapa 1 (`docs/` MD/TXT/PDF + skill autorizada) → Etapa 2 (`DiscoveryFlow` + Pi OCI + OpenSpec 2.1.1 → `SPEC_READY`) → Etapa 3 (`PlanOrchestrator` Pi retry → OpenCode handoff → `F-05` + Smoke B3.4 → `DELIVERED`) → Etapa 4 (Preview B3.6 + App Protegido B3.8 + `record_protected_delivery` + `export_and_verify_delivery` + `GUIDE.md` + `verify_export_bundle`) → Etapa 5 (`doctor --db` `READY`).
3. Regressão local verde na worktree: `doctor --conformance` `READY`, `4/4` POCs `PASS` e suíte complementar completa (`tests/`) `PASS` sem falhas, erros ou skips.
4. Para futura integração em `main`: registrar `50/50` AT selados (`v1–v6`), revisão independente R2/F-02 `PASS` e sincronização dos documentos ativos de governança.
