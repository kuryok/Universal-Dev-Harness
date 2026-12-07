# Universal Dev Harness — UDH

Projeto local-first para conduzir uma pessoa que não sabe programar de uma ideia a software funcional, testado e utilizável. O Core (100% Python 3 stdlib, somente arquivos `.py` sob `udh/`) implementa o ledger SQLite v1–v13, Runtime Manager rootless com 4 imagens OCI dedicadas fixadas por digest (Pi 1.2.0, OpenCode 1.18.35, `artifact-only` sem agentes e `provision` para resolução isolada de wheels), Gateway de inferência stdlib endurecido, mediador somente leitura de pacotes, consumo offline de dependências (`B2.4`/`B2.5`), handoff F-03 com `git_dir` externo, seleção ADR-026, Executor Confiável F-04, loop limitado `ADR-014`, orquestração DAG até `F-05` com smoke `B3.4`, entrega protegida persistente `B3.8`, exportação verificada `B3.9` (`ADR-028`), preview web local isolado (`B3.6`) e interface guiada mínima local (`B1.7`), com **4/4 POCs fundacionais (`POC-01`–`POC-04`)** verificadas (`PASS`).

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
| Entrypoint e launcher CLI | [`bin/udh`](bin/udh), [`udh/app.py`](udh/app.py) e [`pyproject.toml`](pyproject.toml) |
| Painel local e preview | [`udh/web.py`](udh/web.py), [`udh/web_ui.py`](udh/web_ui.py) e [`udh/preview.py`](udh/preview.py) |
| Estado, política e persistência | [`udh/service.py`](udh/service.py), [`udh/domain.py`](udh/domain.py), [`udh/policy.py`](udh/policy.py), [`udh/store.py`](udh/store.py) e [`udh/migrations.py`](udh/migrations.py) |
| Descoberta, especificações e tickets | [`udh/discovery.py`](udh/discovery.py), [`udh/discovery_session.py`](udh/discovery_session.py), [`udh/spec_handoff.py`](udh/spec_handoff.py), [`udh/ticket_plan.py`](udh/ticket_plan.py), [`udh/ticket_store.py`](udh/ticket_store.py) e [`udh/ticket_handoff.py`](udh/ticket_handoff.py) |
| Execução limitada, DAG e entrega (`B3.8`/`B3.9`) | [`udh/execution_loop.py`](udh/execution_loop.py), [`udh/plan_orchestrator.py`](udh/plan_orchestrator.py), [`udh/protected_app.py`](udh/protected_app.py) e [`udh/export_delivery.py`](udh/export_delivery.py) |
| Dependências externas e consumo offline (`B2.4`/`B2.5`) | [`udh/dependency_policy.py`](udh/dependency_policy.py), [`udh/package_mediator.py`](udh/package_mediator.py), [`udh/provision.py`](udh/provision.py), [`udh/dependency_workflow.py`](udh/dependency_workflow.py) e [`udh/package_store.py`](udh/package_store.py) |
| Agentes, contêineres e verificação | [`udh/adapters/`](udh/adapters/), [`udh/gateway.py`](udh/gateway.py), [`udh/runtime.py`](udh/runtime.py) e [`udh/executor.py`](udh/executor.py). As imagens e seus scripts ficam em [`runtime/`](runtime/). |
| Scripts de desenvolvimento | [`scripts/dev.py`](scripts/dev.py) |
| Testes, estrutura e requisitos | [`tests/`](tests/), [`docs/architecture/REPO-STRUCTURE.md`](docs/architecture/REPO-STRUCTURE.md), [`openspec/changes/`](openspec/changes/) e [`bootstrap/slice1/`](bootstrap/slice1/) |
| Documentação de frontend e legado da Slice 0 | [`docs/frontend/`](docs/frontend/) e [`docs/legacy/README.md`](docs/legacy/README.md) |

## Verificar neste ambiente de desenvolvimento

Os testes usam Python 3 (stdlib-only), Podman rootless e quatro imagens OCI. `python3 scripts/dev.py images --target all` constrói Pi, OpenCode e `artifact-only`. `python3 scripts/dev.py images --target provision` constrói a imagem de provisionamento. Os dois comandos são offline e escrevem os manifestos com os digests gerados. Use um checkout de verificação quando os digests locais diferirem dos rastreados. O fluxo padrão usa o backend `stub` do Gateway e uma fixture HTTPS local de pacotes, sem credenciais reais de LLM.

A correção OCI para WSL2 está em `main`, com quatro POCs aprovadas, `346/346` testes complementares e `50/50` testes selados no candidato da correção. [Verificação OCI em WSL2](openspec/changes/wsl2-oci-live-verification/tasks.md)

O **Change 8** está integrado em `main`. Inclui leitura local de MD/TXT/PDF com proveniência, catálogo de skills verificado e contexto local de revisão com persistência dos achados. A consulta sem skills funciona no Windows nativo. Em Debian/WSL2, `efe6472` passou `406/406` complementares sem skips, `doctor --conformance` `READY`, `4/4` POCs, `50/50` testes de aceite selados e R2/F-02 final. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)

As **correções de integração ponta a ponta (`e2e-integration-fixes`, `b5446b9`)** também estão integradas em `main`: `DiscoveryFlow` compatível com SQLite `v9–v13`, `environment_verified` fail-closed no `SmokeRunner` e `stack_profile` padrão `python3-stdlib-web-v1` com rejeição de conflito na `TrustStore`, verificadas em Debian 13 nativo com `410/410` complementares (`0` skips), `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`0` infra) e R2/F-02 `PASS`. [Resumo](openspec/changes/e2e-integration-fixes/verification-summary.json)

`UX-04` (após o backend), terceiro agente (Codex), Memorix, Judge consultivo, Chromium/Chrome, interop de navegador em WSL2 (`B1.1b`) continuam pendentes. O MVP liberável ainda está em desenvolvimento.

Os Changes [5](openspec/changes/discover-plan-tickets/tasks.md), [6](openspec/changes/execution-loop-and-protected-delivery/tasks.md) e [7](openspec/changes/provision-profile-and-external-dependencies/tasks.md) foram **integrados em `main`**: Change 5 validou `DISC-01` ao vivo via Ollama local (`225/225` complementares); Change 6 fechou o backend ponta a ponta (`263/263` complementares, [resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)); e **Change 7** concluiu T1–T4 (`bef127e`) com `341/341` complementares (`0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS` ([resumo do Change 7](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
