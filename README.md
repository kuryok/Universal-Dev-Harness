# Universal Dev Harness — UDH

Projeto local-first para conduzir uma pessoa que não sabe programar de uma ideia a software funcional, testado e utilizável. O Core (100% Python 3 stdlib, somente arquivos `.py` sob `udh/`, organizado em 4 entrypoints + 9 subpacotes de domínio) implementa o ledger SQLite v1–v13, Runtime Manager rootless com 4 imagens OCI dedicadas fixadas por digest (Pi 1.2.0, OpenCode 1.18.35, `artifact-only` sem agentes e `provision` para resolução isolada de wheels), Gateway de inferência stdlib endurecido, mediador somente leitura de pacotes, consumo offline de dependências (`B2.4`/`B2.5`), handoff F-03 com `git_dir` externo, seleção ADR-026, Executor Confiável F-04, loop limitado `ADR-014`, orquestração DAG até `F-05` com smoke `B3.4`, entrega protegida persistente `B3.8`, exportação verificada `B3.9` (`ADR-028`), preview web local isolado (`B3.6`) e interface guiada mínima local (`B1.7`), com **4/4 POCs fundacionais (`POC-01`–`POC-04`)** verificadas (`PASS`).

- [Baseline normativo](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md): propósito (Seção 0), ADRs e invariantes. A [nota v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada para consulta.
- [Contrato estrutural do repositório](docs/architecture/REPO-STRUCTURE.md), [estado atual](STATE.md), [memória curta](MEMORY.md) e [instruções de trabalho](AGENTS.md).
- [Processo documental adaptado de OpenSpec e decisões ratificadas](openspec/project.md): requisitos em changes aprovados. A CLI 2.1.1 foi exercitada com snapshots sintéticos; isso não valida automaticamente os changes existentes.

## Como usar

O Core é 100% Python 3 stdlib (`>= 3.11`, veja [pyproject.toml](pyproject.toml)) e roda diretamente sem `pip`, `setuptools` ou `make`:

```bash
./bin/udh version
./bin/udh status
./bin/udh doctor --conformance
./bin/udh web
```

Para desenvolvimento e verificação contínua:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```

## Onde fica cada coisa

| Se você quer mexer em… | Comece por… |
|---|---|
| Entrypoint e launcher CLI | [`bin/udh`](bin/udh), [`udh/app.py`](udh/app.py), [`udh/__main__.py`](udh/__main__.py), [`udh/operator.py`](udh/operator.py) e [`pyproject.toml`](pyproject.toml) |
| Painel local, preview e contrato HTTP | [`udh/web/server.py`](udh/web/server.py), [`udh/web/jobs.py`](udh/web/jobs.py), [`udh/web/ui.py`](udh/web/ui.py), [`udh/delivery/preview.py`](udh/delivery/preview.py) e [`contracts/udh-api.openapi.json`](contracts/udh-api.openapi.json) |
| Estado, política e persistência | [`udh/core/service.py`](udh/core/service.py), [`udh/core/domain.py`](udh/core/domain.py), [`udh/core/policy.py`](udh/core/policy.py), [`udh/core/store.py`](udh/core/store.py) e [`udh/core/migrations.py`](udh/core/migrations.py) |
| Descoberta, especificações e tickets | [`udh/discovery/discovery.py`](udh/discovery/discovery.py), [`udh/discovery/discovery_session.py`](udh/discovery/discovery_session.py), [`udh/discovery/spec_handoff.py`](udh/discovery/spec_handoff.py), [`udh/planning/ticket_plan.py`](udh/planning/ticket_plan.py), [`udh/planning/ticket_store.py`](udh/planning/ticket_store.py) e [`udh/planning/ticket_handoff.py`](udh/planning/ticket_handoff.py) |
| Execução limitada, DAG e entrega (`B3.8`/`B3.9`) | [`udh/execution/execution_loop.py`](udh/execution/execution_loop.py), [`udh/planning/plan_orchestrator.py`](udh/planning/plan_orchestrator.py), [`udh/delivery/protected_app.py`](udh/delivery/protected_app.py) e [`udh/delivery/export_delivery.py`](udh/delivery/export_delivery.py) |
| Dependências externas e consumo offline (`B2.4`/`B2.5`) | [`udh/dependencies/dependency_policy.py`](udh/dependencies/dependency_policy.py), [`udh/dependencies/package_mediator.py`](udh/dependencies/package_mediator.py), [`udh/dependencies/provision.py`](udh/dependencies/provision.py), [`udh/dependencies/dependency_workflow.py`](udh/dependencies/dependency_workflow.py) e [`udh/dependencies/package_store.py`](udh/dependencies/package_store.py) |
| Documentos locais e skills autorizadas | [`udh/knowledge/project_docs.py`](udh/knowledge/project_docs.py), [`udh/knowledge/pdf_extract.py`](udh/knowledge/pdf_extract.py), [`udh/knowledge/skill_catalog.py`](udh/knowledge/skill_catalog.py) e [`udh/knowledge/reference_context.py`](udh/knowledge/reference_context.py) |
| Agentes, contêineres e verificação | [`udh/adapters/`](udh/adapters/), [`udh/execution/gateway.py`](udh/execution/gateway.py), [`udh/execution/providers.py`](udh/execution/providers.py), [`udh/execution/runtime.py`](udh/execution/runtime.py) e [`udh/execution/executor.py`](udh/execution/executor.py). As imagens e seus scripts ficam em [`runtime/`](runtime/). |
| Scripts de desenvolvimento | [`scripts/dev.py`](scripts/dev.py) |
| Testes, estrutura e requisitos | [`tests/`](tests/), [`docs/architecture/REPO-STRUCTURE.md`](docs/architecture/REPO-STRUCTURE.md), [`openspec/changes/`](openspec/changes/) e [`bootstrap/slice1/`](bootstrap/slice1/) |
| Documentação de frontend e legado da Slice 0 | [`docs/frontend/`](docs/frontend/) e [`docs/legacy/README.md`](docs/legacy/README.md) |

## Verificar neste ambiente de desenvolvimento

Os testes usam Python 3 (stdlib-only), Podman rootless e quatro imagens OCI. `python3 scripts/dev.py images --target all` constrói Pi, OpenCode e `artifact-only`. `python3 scripts/dev.py images --target provision` constrói a imagem de provisionamento. Os dois comandos são offline e escrevem os manifestos com os digests gerados. Use um checkout de verificação quando os digests locais diferirem dos rastreados. O fluxo padrão usa o backend `stub` do Gateway e uma fixture HTTPS local de pacotes, sem credenciais reais de LLM. Para zero skips, exponha o Node existente no `PATH` e configure `UDH_TEST_OPENSPEC` e `UDH_TEST_DISCOVERY_PI=1`, com `TMPDIR=/tmp`. Execute a guarda estrutural antes da POC que gera `oom`; a full registrada usa os mesmos casos únicos do discovery, com módulos de estrutura/CLI primeiro (ordem no resumo compacto).

A correção OCI para WSL2 está em `main`, com quatro POCs aprovadas, `346/346` testes complementares e `50/50` testes selados no candidato da correção. [Verificação OCI em WSL2](openspec/changes/wsl2-oci-live-verification/tasks.md)

O **Change 8** está integrado em `main`. Inclui leitura local de MD/TXT/PDF com proveniência, catálogo de skills verificado e contexto local de revisão com persistência dos achados. A consulta sem skills funciona no Windows nativo. Em Debian/WSL2, `efe6472` passou `406/406` complementares sem skips, `doctor --conformance` `READY`, `4/4` POCs, `50/50` testes de aceite selados e R2/F-02 final. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)

As **correções de integração ponta a ponta (`e2e-integration-fixes`, `b5446b9`)** também estão integradas em `main`: `DiscoveryFlow` compatível com SQLite `v9–v13`, `environment_verified` fail-closed no `SmokeRunner` e `stack_profile` padrão `python3-stdlib-web-v1` com rejeição de conflito na `TrustStore`, verificadas em Debian 13 nativo com `410/410` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)

As **Fases estruturais A ([app-structure-and-cli-entrypoint](openspec/changes/app-structure-and-cli-entrypoint/proposal.md), `bfd6f0f`) e B ([udh-domain-modularization](openspec/changes/udh-domain-modularization/proposal.md), `c8ef041`)** e as **correções de execução em nuvem (`5b95425`)** estão integradas em `main`: raiz organizada, contrato [REPO-STRUCTURE.md](docs/architecture/REPO-STRUCTURE.md), `pyproject.toml`, launcher `./bin/udh`, `udh/app.py`, runner `scripts/dev.py`, `udh/` modularizado em 4 entrypoints + 9 subpacotes (`0` shims), clamp real de `max_tokens`/`max_output_tokens=4096` no `InferenceGateway` e separação de `tool_error_count` recuperável no `OpenCodeAdapter`, verificadas em Debian 13 nativo com `17/17` estrutura, `427/427` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS` (`0/0/0`). [Resumo Fase B](openspec/changes/udh-domain-modularization/verification-summary.json)

O **Change 9** ([core-api-hardening-jobs-and-providers](openspec/changes/core-api-hardening-jobs-and-providers/proposal.md), candidato `14e21e5`) está **integrado em `main`** com OpenAPI `0.9.0`, `18/18` estrutura, `458/458` complementares `0` skips, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` ATs selados `0` infra, R2/F-02 final `PASS` `0/0/0` e [resumo Change 9](openspec/changes/core-api-hardening-jobs-and-providers/verification-summary.json). `frontend/` (futuro Change 11+ em worktree dedicada), `UX-04`, terceiro agente (Codex), Memorix, Judge consultivo, Chromium/Chrome e interop de navegador em WSL2 (`B1.1b`) continuam pendentes. O MVP liberável ainda está em desenvolvimento.

No [Change 10] integrado em main(openspec/changes/http-api-full-backend-exposure/tasks.md), a T2 (`21d3a92`) expõe descoberta guiada e diagnóstico assíncrono de snapshots com OpenAPI `0.10.0-t2` e está verificada em Debian 13 nativo: `19/19` estrutura, `67/67` focados, `483/483` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` ATs selados (`0` infra) e R2/F-02 `PASS` (`0/0/2` MINOR não bloqueantes).

A T3 (`8cfd4b5`) expõe planos, DAG, o job `PLAN_RUN_NEXT`, revisão independente e aceite no OpenAPI `0.10.0-t3`. A orquestração exige workspace e Git externo configurados pelo operador. O candidato passou na suíte complementar (`495/495`, zero skips), nos `50/50` aceites selados e na revisão independente R2/F-02. [Delta T3](openspec/changes/http-api-full-backend-exposure/t3-plans-orchestration-and-review.md) · [Evidências](openspec/changes/http-api-full-backend-exposure/verification-summary.json)

A T4 está concluída e verificada no Change 10 integrado em main (`e654da2`) (`db7d761`, código `07920f7` + re-pin OCI aprovado), com OpenAPI `0.10.0-t4` (78 rotas / 85 operações): ciclo protegido, proxy `a-<24hex>.localhost`, grants/cookies efêmeros, exportação assíncrona e leitura íntegra do guia. Configure diretórios existentes disjuntos com `--protected-data-root` e `--exports-root`; sem essas raízes as operações correspondentes falham fechado. A emissão de confirmação de purge não exclui dados. Verificação: 525/525 complementares (0 skips), conformance READY, POCs 4/4, aceites selados 50/50 (0 infra) e R2/F-02 PASS (0/0/0); integrado em `main` pela T6 (`e654da2`). [Delta T4](openspec/changes/http-api-full-backend-exposure/t4-protected-apps-and-deliveries.md)

A T5, aprovada em 11/12/2026, está no candidato `5480f65`: dependências/Provision HTTP, sete rotas, três jobs e OpenAPI `0.10.0-t5` (85/92). Configure workspace/Git externo e habilite `--enable-dependency-packages` para preparar pacotes; sem habilitação, prepare falha fechado. Os contêineres usam `network=none`; o mediador controla a leitura HTTPS de pacotes. Verificação 100% offline com fixture local: 21/21 estrutura, 52/52 focados, 549/549 complementares (0 skips), conformance READY, POCs 4/4, selados 50/50 (0 infra, limpeza) e R2/F-02 PASS (0/0/0; full independente final 549/549). T6 consolidada em 1.0.0 e integrada em main (`e654da2`). [Delta T5](openspec/changes/http-api-full-backend-exposure/t5-dependencies-and-provision-api.md)

O [checklist T6](openspec/changes/http-api-full-backend-exposure/t6-release-and-verification.md), aprovado pelo Portão 1 em 11/12/2026, foi executado no candidato `bbee896`: contrato OpenAPI `1.0.0`, 85 rotas/92 operações preservadas. Estrutura 21/21, OpenAPI 4/4, full 549/549 (0 skips), conformance READY, POCs 4/4, selados 50/50 (714 chamadas, 0 infra na rodada aprovada, limpeza integral) e R2/F-02 PASS. [Resumo com hashes e incidentes](openspec/changes/http-api-full-backend-exposure/verification-summary.json). Portão 2 aprovado em 12/12/2026; integração em main comprovada (`e654da2`); frontend não criado.

Os Changes [5](openspec/changes/discover-plan-tickets/tasks.md), [6](openspec/changes/execution-loop-and-protected-delivery/tasks.md) e [7](openspec/changes/provision-profile-and-external-dependencies/tasks.md) foram **integrados em `main`**: Change 5 validou `DISC-01` ao vivo via Ollama local (`225/225` complementares); Change 6 fechou o backend ponta a ponta (`263/263` complementares, [resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)); e **Change 7** concluiu T1–T4 (`bef127e`) com `341/341` complementares (`0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS` ([resumo do Change 7](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).

O **Change 11**, candidato `f2010c2` na branch `feat/frontend-guided-shell-v1`, está verificado e aguarda aprovação humana do Portão 2 antes da integração. A emenda de provisionamento foi autorizada em 13/12/2026: duas sondas independentes com concorrência limitada a dois, sem relaxar testes ou controles. Frontend 22/22/build, estrutura 21/21, OpenAPI 4/4, full 552/552 (0 skips), ambas conformances READY, POCs 4/4, selados 50/50 únicos (714 chamadas, 0 infra na rodada rootless VFS/tmpfs) e R2/F-02 PASS. Isso não demonstra estabilização do overlay padrão; incidentes e limitações foram preservados. Main intacta. [Proposta](openspec/changes/frontend-guided-shell-v1/proposal.md) · [Evidências](openspec/changes/frontend-guided-shell-v1/verification-summary.json).

O [UDH Engineering Kit v0.3.1](docs/frontend/UDH-Engineering-Kit-v0.3.1.zip) é uma referência de engenharia para o frontend. As instruções vigentes ficam em [AGENTS.md](AGENTS.md) e [frontend/AGENTS.md](frontend/AGENTS.md).

Ambiente de engenharia: a preparação do [frontend em worktree separada](openspec/changes/frontend-engineering-environment/proposal.md) está na branch `feat/frontend-engineering-environment`, fora da entrega preservada `83b1c9d`. Skills e MCPs são pessoais dos agentes, não dependências do produto. Instalações e testes locais foram registrados; Context7 aguarda OAuth e os clientes precisam recarregar os MCPs. [Evidências e pendências](openspec/changes/frontend-engineering-environment/verification-summary.json). Isso não aprova o Portão 2 nem integra a Change 11.
