# Universal Dev Harness — UDH

Projeto local-first para conduzir uma pessoa que não sabe programar de uma ideia a software funcional, testado e utilizável. O Core (100% Python 3 stdlib, somente arquivos `.py` sob `udh/`) implementa o ledger SQLite v1–v13, Runtime Manager rootless com 4 imagens OCI dedicadas fixadas por digest (Pi 1.2.0, OpenCode 1.18.35, `artifact-only` sem agentes e `provision` para resolução isolada de wheels), Gateway de inferência stdlib endurecido, mediador somente leitura de pacotes, consumo offline de dependências (`B2.4`/`B2.5`), handoff F-03 com `git_dir` externo, seleção ADR-026, Executor Confiável F-04, loop limitado `ADR-014`, orquestração DAG até `F-05` com smoke `B3.4`, entrega protegida persistente `B3.8`, exportação verificada `B3.9` (`ADR-028`), preview web local isolado (`B3.6`) e interface guiada mínima local (`B1.7`), com **4/4 POCs fundacionais (`POC-01`–`POC-04`)** verificadas (`PASS`).

- [Baseline normativo](Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md): propósito (Seção 0), ADRs e invariantes. A [nota v2.5.1](UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada para consulta.
- [Estado atual](STATE.md), [memória curta](MEMORY.md) e [instruções de trabalho](AGENTS.md).
- [Processo documental adaptado de OpenSpec e decisões ratificadas](openspec/project.md): requisitos em changes aprovados. A CLI 2.1.1 foi exercitada com snapshots sintéticos; isso não valida automaticamente os changes existentes.

## Onde fica cada coisa

| Se você quer mexer em… | Comece por… |
|---|---|
| Painel local e preview | [`udh/web.py`](udh/web.py), [`udh/web_ui.py`](udh/web_ui.py) e [`udh/preview.py`](udh/preview.py) |
| Estado, política e persistência | [`udh/service.py`](udh/service.py), [`udh/domain.py`](udh/domain.py), [`udh/policy.py`](udh/policy.py), [`udh/store.py`](udh/store.py) e [`udh/migrations.py`](udh/migrations.py) |
| Descoberta, especificações e tickets | [`udh/discovery.py`](udh/discovery.py), [`udh/discovery_session.py`](udh/discovery_session.py), [`udh/spec_handoff.py`](udh/spec_handoff.py), [`udh/ticket_plan.py`](udh/ticket_plan.py), [`udh/ticket_store.py`](udh/ticket_store.py) e [`udh/ticket_handoff.py`](udh/ticket_handoff.py) |
| Execução limitada, DAG e entrega (`B3.8`/`B3.9`) | [`udh/execution_loop.py`](udh/execution_loop.py), [`udh/plan_orchestrator.py`](udh/plan_orchestrator.py), [`udh/protected_app.py`](udh/protected_app.py) e [`udh/export_delivery.py`](udh/export_delivery.py) |
| Dependências externas e consumo offline (`B2.4`/`B2.5`) | [`udh/dependency_policy.py`](udh/dependency_policy.py), [`udh/package_mediator.py`](udh/package_mediator.py), [`udh/provision.py`](udh/provision.py), [`udh/dependency_workflow.py`](udh/dependency_workflow.py) e [`udh/package_store.py`](udh/package_store.py) |
| Agentes, contêineres e verificação | [`udh/adapters/`](udh/adapters/), [`udh/gateway.py`](udh/gateway.py), [`udh/runtime.py`](udh/runtime.py) e [`udh/executor.py`](udh/executor.py). As imagens e seus scripts ficam em [`runtime/`](runtime/). |
| Testes e requisitos | [`tests/`](tests/) para testes complementares, [`openspec/changes/`](openspec/changes/) para requisitos e [`bootstrap/slice1/`](bootstrap/slice1/) para o recorte de aceite congelado. |
| Histórico da Slice 0 | [`spike/`](spike/) e [`relatorio.md`](relatorio.md) |

## Verificar neste ambiente de desenvolvimento

```bash
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" python3 -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 python3 -m udh doctor --conformance
PYTHONDONTWRITEBYTECODE=1 python3 -m udh.poc
PYTHONDONTWRITEBYTECODE=1 python3 -m udh.web --db /tmp/udh-demo.db --store /tmp/udh-demo-store
```

Os testes usam Python 3 (stdlib-only), Podman rootless e quatro imagens OCI. `python3 runtime/build_image.py --target all` constrói Pi, OpenCode e `artifact-only`. `python3 runtime/build_image.py --target provision` constrói a imagem de provisionamento. Os dois comandos são offline e escrevem os manifestos com os digests gerados. Use um checkout de verificação quando os digests locais diferirem dos rastreados. O fluxo padrão usa o backend `stub` do Gateway e uma fixture HTTPS local de pacotes, sem credenciais reais de LLM.

A correção OCI para WSL2 está em `main`, com quatro POCs aprovadas, `346/346` testes complementares e `50/50` testes selados no candidato da correção. [Verificação OCI em WSL2](openspec/changes/wsl2-oci-live-verification/tasks.md)

O **Change 8** tem T1 verificado na branch dedicada (`36dd48b`), com leitor MD/TXT, 16 testes focados aprovados no WSL2 e revisão independente R2/F-02 `PASS`. T2 (`40b1073`) adiciona extração offline de PDF com proveniência por página. Os 35 testes focados passaram no Windows e no WSL2. A revisão independente de código R2/F-02 deu `PASS` sem achados. T3 (`4fa7793`) implementa o carregamento autorizado de skills com 18 testes focados aprovados em Debian/WSL2, 2 skips condicionais e R2/F-02 de código `PASS`. T4 (`b97446d`) incorpora a skill de segurança e o contexto de revisão, com 54 testes focados aprovados, um skip condicional e revisão independente de código `PASS`. O fechamento amplo segue pendente. [Delta T4](openspec/changes/docs-and-authorized-skills/t4-security-skill-and-review-context.md) · [Tarefas do Change 8](openspec/changes/docs-and-authorized-skills/tasks.md)

O candidato `efe6472` confirma a consulta de documentos sem skills no Windows nativo. Em Debian/WSL2, passou `406/406` complementares sem skips, `doctor --conformance` `READY` e `4/4` POCs. O aceite selado está em `49/50`, com o M3 do v5 pendente por infraestrutura. [Resumo](openspec/changes/docs-and-authorized-skills/verification-summary.json)

`UX-04` (após o backend), terceiro agente (Codex), Memorix, Judge consultivo, Chromium/Chrome, interop de navegador em WSL2 (`B1.1b`) continuam pendentes. O MVP liberável ainda está em desenvolvimento.

Os Changes [5](openspec/changes/discover-plan-tickets/tasks.md), [6](openspec/changes/execution-loop-and-protected-delivery/tasks.md) e [7](openspec/changes/provision-profile-and-external-dependencies/tasks.md) foram **integrados em `main`**: Change 5 validou `DISC-01` ao vivo via Ollama local (`225/225` complementares); Change 6 fechou o backend ponta a ponta (`263/263` complementares, [resumo](openspec/changes/execution-loop-and-protected-delivery/verification-summary.json)); e **Change 7** concluiu T1–T4 (`bef127e`) com `341/341` complementares (`0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS` ([resumo do Change 7](openspec/changes/provision-profile-and-external-dependencies/verification-summary.json)).
