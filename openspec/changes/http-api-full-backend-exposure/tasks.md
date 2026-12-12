# Tarefas — Change 10: Exposição HTTP Completa dos Fluxos dos Changes 5–8 e OpenAPI 1.0.0

- **Branch dedicada:** `feat/change10-http-api-full-backend-exposure`
- **Base `main` verificada:** `07f08e9` · **Commit inicial T0 na linhagem da branch:** `5ebf960` · [Proposta completa](proposal.md)

> **Nota para o implementador/revisor:** este change é **100% backend + contrato OpenAPI 3.1** (proibido criar `frontend/` agora). Nunca altere `bootstrap/slice1/**`, selos `v1–v6`, `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, os demais `runtime/*.json` (exceto o re-pin dos dois manifestos aprovado na emenda T4 de 11/12/2026), o schema SQLite (`v1–v13`) nem os 4 arquivos históricos/baseline verificados por SHA-256. Apenas **T1 (`C10-01`)** tem contrato e lista fechada de arquivos permitidos em [proposal.md](proposal.md); **T2–T6** exigem deltas/checklists explícitos com revisão documental R2/F-02 `PASS` e aprovação humana antes de codificar.

- [x] **T0 — Revisão documental, decisão sobre pendências em `main` e abertura da branch dedicada (`5ebf960` + `7cd8004`):**
  - [x] Commitar em `main` os 3 arquivos pendentes (`AGENTS.md`, `MEMORY.md`, `openspec/project.md` — commit `5ebf960`).
  - [x] Submeter esta especificação ([proposal.md](proposal.md) e este `tasks.md`) à revisão documental independente **R2/F-02**, corrigir os achados em [proposal.md](proposal.md) e obter **revalidação documental R2/F-02 `PASS` (`0 BLOCKER, 0 MAJOR`)** sobre `7cd8004`.
  - [x] Registrar **aprovação humana explícita** das 6 decisões arquiteturais e do contrato fechado **T1 (`C10-01`)** (`09/12/2026`).
  - [x] Criar a branch dedicada `feat/change10-http-api-full-backend-exposure` a partir de `main` limpa (`5ebf960`).

> **Reconciliação factual na preparação T6 (11/12/2026):** os itens T0 acima preservam o registro histórico. O Git atual aponta `main` em `07f08e9`; `5ebf960` é o primeiro commit acima dessa base na linhagem da branch. O diff `07f08e9..5ebf960` contém `AGENTS.md`, `MEMORY.md` e `openspec/project.md`; não inferir integração atual desse commit em `main` pelo texto histórico de T0.

- [x] **T1 — Ciclo complementar (`FE-11`), saldo diagnóstico (`FE-12`), Docs/Skills (`FE-21`) e OpenAPI `0.10.0-t1` (`C10-01`, candidato `f6cb1b7`):**
  - [x] Adicionar `workspace_dir` e `docs_root` em `GuidedWebServer.__init__` (`udh/web/server.py`) com validação anti-symlink e disjunção obrigatória contra `trust_store.root`, `provider_store.root` e `db_path`, além das flags `--workspace` e `--docs-root` em `udh/app.py` (`web`) e `udh/web/server.py` (`main`).
  - [x] Implementar `ProviderCredentialStore.list_free_models` somente leitura em `udh/execution/providers.py` (sem mutar `providers.v1.json`, respeitando `enabled=False`, `OPENCODE_ZEN_PUBLIC_TOKEN`, `DEF-04` e `SecretWindowScanner`).
  - [x] Criar `udh/web/routes_core.py` com `POST /api/runs/{run_id}/promote`, `GET /api/runs/{run_id}/policy`, `GET /api/runs/{run_id}/evidence/{evidence_id}`, `POST /api/runs/{run_id}/checkpoints`, `POST /api/runs/{run_id}/complete`, `GET /api/adapters` e `GET /api/models/free`, além de `ServerContextUnconfiguredError`, `EvidenceNotFoundError` e `EvidenceIntegrityError`.
  - [x] Criar `udh/web/routes_knowledge.py` com `GET /api/docs`, `POST /api/docs/read`, `POST /api/docs/read-batch`, `GET /api/skills` e `GET /api/skills/{skill_id}`, mapeando `ProjectDocsError`, `PdfExtractionError` e `SkillCatalogError` em `udh/web/server.py:_handle_ui` com preservação de `reason_code` e `explanation` `ADR-025`.
  - [x] Atualizar `API_ROUTE_SPECS` em `udh/web/server.py`, evoluir `contracts/udh-api.openapi.json` para `"0.10.0-t1"` (`33` rotas / `36` operações), estender `tests/test_openapi_contract.py` e `tests/test_app_cli.py`, e criar `tests/test_web_core_and_knowledge_api.py` (100% offline).
  - [x] Executar `scripts/dev.py structure` (`19/19 OK`), suíte focada (`56/56 OK`, `0` skips), suíte complementar completa (`466/466 OK`, `0` skips, `232,318s` com `UDH_TEST_OPENSPEC` + `UDH_TEST_DISCOVERY_PI=1`) e revisão independente de código **R2/F-02 `PASS` (`0 BLOCKER, 0 MAJOR`, `1 MINOR` não bloqueante)** sobre `f6cb1b7`.

- [x] **T2 — Descoberta `DISC-01` (`FE-13`), validação de snapshot OpenSpec (`FE-14`) e OpenAPI `0.10.0-t2` (`C10-02`):**
  - [x] Redigir e ajustar o [delta T2](t2-discovery-and-spec-validation.md) e registrar a revalidação documental R2/F-02 `PASS` em 10/12/2026 (`0 BLOCKER`, `0 MAJOR`).
  - [x] Registrar aprovação humana explícita do delta revisado (10/12/2026).
  - [x] Implementar a listagem de sessões, as guardas portáteis, as rotas de descoberta e diagnóstico, os quatro jobs `202` e o OpenAPI `0.10.0-t2` no candidato `e3c2a15`.
  - [x] Verificar estrutura (`19/19` em cópia limpa), paridade OpenAPI (`42` rotas / `46` operações) e suíte focada (`64` aprovados, `1` skip do Pi real). Diagnóstico e handoff exercitados com OpenSpec real. Revisão de código preliminar sem achados bloqueantes ou maiores após as correções.
  - [x] Revalidar em Debian 13 com os digests rastreados. A imagem Pi `bed9a71…` estava sem tag e voltou a ser encontrada por digest após receber a tag local `localhost/udh-runtime:udh-t2-original-bed9a71`. `conformance` `READY`, `13/13` focados com Pi e OpenSpec reais, `4/4` POCs `PASS` e `481/481` complementares em `209,504 s` (`0` skips).
  - [x] Reexecutar os gates finais no candidato `21d3a92` (`8c43d4b..HEAD`): `19/19` estrutura, `67/67` focados (`0` skips), `483/483` complementares (`0` skips), `doctor --conformance` `READY` e `4/4` POCs `PASS`.
  - [x] Executar os aceites selados contra `21d3a92ee0aba50ce4a806708ccb05fa2099f18c`: `50/50` métodos únicos (`v1` 10/10, `v2` 11/11, `v5` 13/13 e `v6` 16/16), `714` chamadas auditadas, zero falhas, erros, skips ou ocorrências de infraestrutura, limpeza confirmada nos quatro selos.
  - [x] Concluir o R2/F-02 formal de código: `PASS` (`0 BLOCKER`, `0 MAJOR`, `2 MINOR` não bloqueantes) em sessão/subagente limpo sobre `8c43d4b..21d3a92`.

  > **Dívida técnica registrada da T2 (MINOR, não bloqueante):** (1) capturar `RecursionError` de payloads persistidos profundos em `DiscoveryFlow._load`/`list_sessions` e converter em erro determinístico; (2) documentar ou mitigar a leitura HTTP de sessões legadas criadas pela CLI que contenham texto privado (comportamento fail-closed), sem relaxar a validação. Tratar em incremento posterior.

- [x] **T3 — Planos, DAG, orquestração `F-05`, revisão `F-02` (`FE-14`–`FE-17`) e OpenAPI `0.10.0-t3` (`C10-03`):**
  - [x] Redigir o [delta T3](t3-plans-orchestration-and-review.md).
  - [x] Revalidar o delta em sessão independente R2/F-02 em 10/12/2026 (`PASS`, `0 BLOCKER`, `0 MAJOR`, `1 MINOR`). Incorporar o caso de teste de isolamento de contexto entre gerações indicado na revalidação.
  - [x] Registrar aprovação humana explícita do delta revisado (10/12/2026).
  - [x] Implementar as rotas de planos, contratos e revisão, o job `PLAN_RUN_NEXT`, a configuração de Git externo e o OpenAPI `0.10.0-t3` (`58` rotas, `64` operações) no candidato `8cfd4b5`.
  - [x] Executar revisão independente R2/F-02 de código (`PASS`, `0 BLOCKER`, `0 MAJOR`, `2 MINOR` de cobertura). Os MINOR registram a prova de serialização com dois jobs do mesmo plano e a projeção `200` de handoff HTTP conferida por leitura.
  - [x] Confirmar `20/20` estrutura, conformance `READY`, `4/4` POCs `PASS` e `50/50` aceites selados em `8cfd4b5` (`714` chamadas, `0` infra, temporários removidos).
  - [x] Confirmar `495/495` na suíte complementar com OpenSpec 2.1.1 e Node 22.23.3, `0` skips e `227,992 s`. [Resumo de verificação](verification-summary.json)

- [x] **T4 — Protected Apps (`FE-18`), Exportação/Modalidades (`FE-19`) e OpenAPI `0.10.0-t4` (`C10-04`):**
  - [x] Redigir o [delta T4](t4-protected-apps-and-deliveries.md) de aplicativos protegidos, proxy isolado e entregas por modalidade.
  - [x] Obter R2/F-02 documental `PASS` em 10/12/2026 (`0 BLOCKER`, `0 MAJOR`, `0 MINOR` remanescentes), após correções de contagem, concorrência do proxy e limites de acesso.
  - [x] Revalidar as correções da revisão adicional: replay vinculado ao run persistido (`MAJOR`) e teste de encerramento de start/restart síncronos (`MINOR`); R2/F-02 documental `PASS` (`0/0/0`) em 10/12/2026.
  - [x] Registrar aprovação humana explícita do delta T4 em 10/12/2026: “vamos implementar o delta T4”.
  - [x] Implementar candidato `5c31981`: configuração, consultas, ciclo protegido, proxy isolado, entregas, leitura por descritores, jobs e OpenAPI `0.10.0-t4` (78 rotas / 85 operações).
  - [x] Corrigir os 3 MAJOR e 1 MINOR da revisão em `d80e07b`; revalidar código sem achados, ajustar URL do teste (`744efb6`), autenticação codificada (`3046ef1`) e headers do proxy (`07920f7`). `66/66` focados e `21/21` estrutura em cópia limpa.
  - [x] Executar a regressão selada em `3046ef1`: 50/50, 714 chamadas, zero infra/skips, temporários removidos.
  - [x] Emendar o escopo em 11/12/2026 com aprovação humana explícita para re-pinar `runtime/opencode-image-manifest.json` (`4e0b42d9…`) e `runtime/provision-image-manifest.json` (`4a15f828…`), após constatar a corrupção/ausência das imagens fixadas e reconstruí-las offline com o OpenCode oficial 1.18.35.
  - [x] Concluir gates em `db7d761` (código `07920f7` + manifestos re-pinados): estrutura 21/21, focados 66/66, full 525/525 (0 skips), conformance READY, POCs 4/4 e selados 50/50 (714 chamadas, 0 infra, limpeza).
  - [x] Concluir R2/F-02 formal de código em sessão limpa: PASS (0 BLOCKER, 0 MAJOR, 0 MINOR) sobre `db7d761`; sincronizar resumo e documentos ativos. Integração posterior comprovada pela T6 em `e654da2`, após aprovação humana explícita.

- [x] **T5 — Dependências e Provision `v13` (`FE-20`) e OpenAPI `0.10.0-t5` (`C10-05`):**
  - [x] Redigir o [delta T5](t5-dependencies-and-provision-api.md) com contrato, arquivos permitidos e critérios verificáveis (11/12/2026).
  - [x] Obter R2/F-02 documental `PASS` para a versão revisada do delta T5 (11/12/2026, `0/0/0` remanescentes; corrigidos `1 MAJOR` e `2 MINOR` iniciais).
  - [x] Registrar aprovação humana explícita do delta T5 revisado em 11/12/2026: “Implemente agora aprovado.”
  - [x] Implementar candidato `5480f65`: `routes_dependencies.py`, sete rotas, jobs `DEPENDENCY_PREPARE` / `DEPENDENCY_BUILD` / `DEPENDENCY_RUN_ARTIFACT`, mediador opt-in, projeções por modo, bloqueio B2.5 e OpenAPI `0.10.0-t5` (85/92), com 22 testes HTTP offline e extensão dos testes de jobs/contrato/CLI.
  - [x] Verificar estrutura 21/21 e foco final 52/52 no candidato isolado. Rodada ampliada anterior: 113/113, incluindo suítes v13/mediador/Provision existentes.
  - [x] Concluir suíte completa 549/549 (0 skips), conformance READY, POCs 4/4 e selados 50/50 (714 chamadas, 0 infra, limpeza) em `5480f65`; registrar evidências compactas no resumo.
  - [x] Concluir R2/F-02 de código PASS (0/0/0) sobre `5480f65`, com full independente final 549/549 (0 skips, 649,380 s), e fechamento documental. Primeira full independente: 548/549, Pi AGENT_STREAM_INTERRUPTED; causa não determinada, isolado e full limpa passaram sem alterar testes/limites. [Resumo](verification-summary.json).

- [x] **T6 — Fechamento OpenAPI `1.0.0`, regressão completa e integração em `main` (`C10-06`):**
  - [x] Redigir o [checklist T6](t6-release-and-verification.md), incorporando os achados documentais relatados e separando aprovação, fast-forward comprovado e documentação pós-merge.
  - [x] Concluir revalidação documental independente R2/F-02 PASS (11/12/2026, 0/0/0), após corrigir registro prematuro de MERGED_TO_MAIN. Na revisão documental os dois portões estavam pendentes; Portão 1 aprovado abaixo.
  - [x] Validar Fase 1 documental: estrutura/CLI 21/21, contrato vigente 4/4, links locais íntegros e zero bytecode; contrato preservado em 0.10.0-t5.
  - [x] Registrar Portão Humano 1 (11/12/2026, “sim, aprovado”): aprovação da implementação/gates T6 e fechamento na branch, sem integrar em main.
  - [x] Candidato `bbee896`: congelar `contracts/udh-api.openapi.json` em `"version": "1.0.0"` e confirmar `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py` vazio; em `runtime/`, somente os dois manifestos da emenda aprovada T4 podem divergir (e `frontend/` não criado).
  - [x] Executar em Debian 13 nativo: `scripts/dev.py structure`, `scripts/dev.py test` (`0` skips), `scripts/dev.py conformance` (`READY`), `scripts/dev.py pocs` (`4/4` `PASS`) e os `50/50` ATs selados (`v1/v2/v5/v6`, `0` infra).
  - [x] Concluir revisão independente final **R2/F-02 PASS**, gravar resumo `<= 32 KiB`, sincronizar os documentos permitidos e revalidar o fechamento com `READY_FOR_HUMAN_APPROVAL`; aprovação de integração então falsa; concedida no Portão 2 abaixo.
  - [x] Portão Humano 2 aprovado em 12/12/2026 (“Sim, aprovo!”) sobre `e110cda`; registro `e654da2`, fast-forward comprovado e documentação posterior em main; seguir Gate 10 do checklist: aprovação documental, fast-forward com prova de SHA e, somente após sucesso, commit documental posterior em main com `MERGED_TO_MAIN`. Tag/push exigem autorização explícita.

## Comandos rápidos de verificação

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```
