# Universal Dev Harness (UDH)

Sistema local-first que conduz da ideia a software funcional, testado e utilizável. Um Core determinístico Python/SQLite coordena o fluxo e agentes existentes; estados, autorizações e evidências pertencem ao Core.

## Estado e fontes

Changes 1–11 integrados em main. O [Change 11](openspec/changes/frontend-guided-shell-v1/proposal.md) implementou a T1 de consulta guiada e recebeu aprovação humana do Portão 2 em 14/12/2026. Integração/publicação e alinhamento de governança comprovados em 14/12/2026 após gates atuais e revisão independente PASS. Confira o resultado efetivo em [STATE](STATE.md), [MEMORY](MEMORY.md) e no [resumo atual de engenharia](openspec/changes/frontend-engineering-environment/verification-summary.json). Resultados históricos não substituem verificações desta sessão.

O [baseline normativo](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) preserva invariantes; [OpenSpec](openspec/project.md) define os incrementos; [AGENTS](AGENTS.md) orienta o trabalho; [REPO-STRUCTURE](docs/architecture/REPO-STRUCTURE.md) define a organização. A [nota v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada.

### Git local gerenciado (T1–T4)

A [T1 de Git local gerenciado](openspec/changes/managed-local-git/proposal.md) (`4f38deb`, verificada em Debian 13 com gates completos e R2/F-02 `PASS`, integrada em `main` via fast-forward local em 15/12/2026) acrescenta `managed_local_git=True` ao construtor Python de `PlanOrchestrator`. A opção padrão é `False`. Para experimentar, use um workspace dedicado descartável com Git externo inicializado pelo Core e um plano novo já aprovado. Nunca aponte a execução para uma pasta de uso pessoal. O mecanismo de recuperação pode remover arquivos não rastreados, inclusive ignorados, dentro do workspace. A cópia de trabalho acompanha as tentativas mesmo com a referência original preservada.

Na branch `main`, a [T2 (`promote_plan`)](openspec/changes/managed-local-git/t2-plan-promotion.md) (`f66d0f0`, verificada com `573/573` complementares `0` skips, `50/50` ATs selados e R2/F-02 `PASS`, integrada em `main` em 16/12/2026) acrescenta a promoção explícita pós-`DELIVERED` da branch do plano verificado para a referência de origem (`refs/udh/promoted/...`) e libera a abertura do próximo plano no mesmo workspace. Também na branch `main`, a [T3 (`abandon_plan` e `plan_git_status`)](openspec/changes/managed-local-git/t3-plan-abandonment.md) (`b7f17b0`, verificada com `583/583` complementares `0` skips, `50/50` ATs selados e R2/F-02 `PASS` `0/0/0`, integrada em `main` em 16/12/2026) acrescenta o abandono explícito de plano vigente não promovido com registro privado em `refs/udh/abandoned/...` e a leitura determinística somente leitura de estado/diff local. Igualmente integrada em `main` em 16/12/2026 após aprovação do Portão 2, a [T4](openspec/changes/managed-local-git/t4-http-openapi-exposure.md) (`d8f3e66`, verificada com `22/22` estrutura, `64/64` focados, conformances `READY`, POCs `4/4`, `591/591` complementares `0` skips, `50/50` ATs selados `0` infra e R2/F-02 `PASS` `0/0/0`) adiciona opt-in `--managed-local-git` (`False` padrão), propagação em `PLAN_RUN_NEXT`, rotas `/api/plans/{change_id}/git{,/promote,/abandon}` e OpenAPI `1.1.0` (`88` rotas / `95` operações). Para repetir a verificação focada, veja as [tarefas](openspec/changes/managed-local-git/tasks.md).

O [change de recuperação do rascunho](openspec/changes/discovery-draft-recovery-v1/proposal.md) em `3a0eba2` identifica rejeições de conteúdo e permite uma segunda tentativa manual autorizada pelo Core. O OpenAPI 1.6.0 expõe a autorização na sessão. Integrado em `main` por fast-forward até `2f2a2d0` após aprovação humana em 30/12/2026.

## Executar

Core Python 3 stdlib, sem instalação de pacotes Python:

```bash
./bin/udh version
./bin/udh status
./bin/udh doctor --conformance
./bin/udh web
```

A T1 React/TypeScript fica em [frontend/](frontend/), separada de `udh/`, com versões fixadas no lockfile aprovado. O build pode ser servido pelo Core com `--frontend-dist frontend/dist`, junto das demais opções exigidas pelo ambiente; sem a flag, permanece a UI mínima. Consulte `./bin/udh web --help` e [frontend/AGENTS.md](frontend/AGENTS.md).

O workspace acoplado de `main` reúne seis abas: Execuções, Descoberta, Planos, Entregas, Docs e Ambiente. O painel de provedores (FE-28) fica em Ambiente. O [hardening do workspace](openspec/changes/frontend-coupled-hardening-v1/proposal.md) foi integrado à `main` e publicado no GitHub após aprovação do Portão 2.

## Engenharia do frontend

O [change de preparação](openspec/changes/frontend-engineering-environment/proposal.md) e seu [delta aprovado](openspec/changes/frontend-engineering-environment/governance-alignment.md) registram ferramentas, governança e evidências. Use skills e MCPs somente sob demanda, conforme os gatilhos de AGENTS: Impeccable para UX, Context7 para documentação, shadcn para componentes autorizados, Playwright CLI para navegador e skills de segurança/revisão quando pertinentes. Disponibilidade não autoriza instalação ou expansão de escopo.

Context7 com API key pessoal foi autorizado pelo usuário; busca e consulta documental responderam nesta sessão Codex em 14/12/2026. Shadcn respondeu à consulta de registros locais. Nenhuma chave foi lida. Isso não revalida outros clientes nem integra MCPs ao produto.

O [Engineering Kit v0.3.1](docs/frontend/UDH-Engineering-Kit-v0.3.1.zip), extraído em `UDH/engineering-kit/`, e o starter externo são referências históricas; seus AGENTS não governam automaticamente o repositório. As orientações ativas são AGENTS e OpenSpec. AI Elements é referência de composição, sem autorização adicional de SDK ou dependências.

[Arquitetura de frontend](docs/frontend/FRONTEND-ARCHITECTURE.md), [matriz de integração](docs/frontend/FRONTEND-INTEGRATION-MATRIX.md), [contrato comentado](docs/frontend/FRONTEND-API-CONTRACT.md) e [mapa do backend](docs/frontend/BACKEND-CAPABILITY-MAP.md) preservam análises e propostas com enquadramento atual. O contrato vigente em `main` é [OpenAPI 1.5.0](contracts/udh-api.openapi.json) (`97` rotas / `105` operações), incluindo pedidos de alteração em rascunhos OpenSpec (`FE-25 T1`, candidato `5b40360`, integrado em `main` em 29/12/2026; [resumo](openspec/changes/frontend-guided-openspec-review-v1/verification-summary.json)), geração assíncrona de nova revisão (`FE-25 T2`, candidato `b8ffaf4`, job dedicado `DISCOVERY_DRAFT_REVISION`, integrado em `main` e publicado no GitHub em 30/12/2026; [resumo](openspec/changes/frontend-guided-openspec-revision-v1/verification-summary.json)) registro multi-projeto isolado com troca segura de workspace (`FE-23 T1`, candidato `383e9b6`, `--projects-root`, integrado em `main` e publicado no GitHub após aprovação do Portão 2 em 30/12/2026; [resumo](openspec/changes/frontend-multi-project-v1/verification-summary.json)) e endurecimento do runtime LLM ao vivo (`live-llm-runtime-hardening-v1`, candidato `8bb83cf`, `7` arquivos `udh/` + `6` testes, integrado localmente em `main` via fast-forward após Portão 2 em 30/12/2026; [resumo](openspec/changes/live-llm-runtime-hardening-v1/verification-summary.json)).

## Verificar

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py conformance
PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs
```

O fluxo é offline com Podman rootless, quatro imagens OCI fixadas, Gateway stub e fixture HTTPS local. Para zero skips no Linux, configure `TMPDIR=/tmp`, `UDH_TEST_OPENSPEC` apontando para a CLI existente e `UDH_TEST_DISCOVERY_PI=1`. Na coleta consolidada, executar os módulos de estrutura/CLI antes das POCs que geram o marcador temporário `oom`, mantendo exatamente o conjunto completo de casos; registrar ordem e identidade no resumo. `UDH_TEST_OPENSPEC` deve usar o layout confiável suportado: CLI com alvo regular (atalho final direto permitido, sem cadeia de links) e Node disponível no diretório usado como `PATH` restrito. Nos testes que derivam esse diretório de `cli.parent`, mantenha `openspec` e `node` lado a lado. Quando o armazenamento local apresentar latência, verificar em clone descartável do mesmo commit em `/tmp` e declarar o ambiente; isso não prova estabilidade do armazenamento original. A regressão dos 50 ATs únicos usa os selos congelados v1/v2/v5/v6 e exige zero falhas de infraestrutura. Nunca alterar testes ou limites para passar.

No frontend, executar em `frontend/`: `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test` e `npm run build`. Testes complementares não substituem aceites protegidos nem R2/F-02. Resumos históricos permanecem nos changes correspondentes; logs pesados e credenciais não entram no Git.

## Organização

- [udh/](udh/): Core, API, execução, entrega, conhecimento e adaptadores, somente Python stdlib.
- [runtime/](runtime/): imagens e manifestos OCI; [contracts/](contracts/): contratos versionados.
- [frontend/](frontend/): interface e build aprovados; [tests/](tests/): testes complementares.
- [scripts/dev.py](scripts/dev.py): comandos oficiais; [bin/udh](bin/udh): launcher.
- [openspec/changes/](openspec/changes/): requisitos, aprovações e evidências dos incrementos.
- [docs/architecture/](docs/architecture/), [docs/frontend/](docs/frontend/) e [docs/legacy/](docs/legacy/README.md): arquitetura, referências e legado.

Integrado em `main` (`f31dfc3`) e publicado em `origin/main` após Portão 2 em 17/12/2026: Changes 1–11, T1–T4 de Git local gerenciado (`1.1.0`, `88/95`), [frontend-guided-discovery-v1](openspec/changes/frontend-guided-discovery-v1/proposal.md) e [frontend-guided-plans-v1](openspec/changes/frontend-guided-plans-v1/proposal.md) (candidato `d858787`: aba `"Planos"`, leitura FE-15, execução FE-16 `PLAN_RUN_NEXT`/`deliver` e `/api/plans/{change_id}/git*`). Verificado com frontend `93/93`, estrutura `22/22`, conformance `READY`, `4/4` POCs, `591/591` `0` skips, `50/50` ATs selados (`0` infra em clone `/tmp`), Firefox real no Core e R2/F-02 `PASS` (`0/0/1`, [resumo](openspec/changes/frontend-guided-plans-v1/verification-summary.json)). Sem dependências novas.

[Provedores LLM externos, OAuth PKCE e sintonia remota](openspec/changes/external-llm-providers-oauth-and-remote-tuning/proposal.md) (`758135d`) foram integrados em `main` local após Portão 2 em 29/12/2026. O [resumo de verificação](openspec/changes/external-llm-providers-oauth-and-remote-tuning/verification-summary.json) registra a suíte `615/615`, os `50/50` aceites selados e R2/F-02 `PASS`. O Core expõe [OpenAPI 1.2.0](contracts/udh-api.openapi.json) (`91` rotas / `98` operações).

A atualização da interface de provedores ([frontend-provider-settings-v1](openspec/changes/frontend-provider-settings-v1/proposal.md), FE-28, candidato `b2f4126` sobre a base acoplada `5abc6f2`) foi integrada em `main` local por fast-forward após Portão 2 em 29/12/2026 (`1557a1a` → `e032d82`, sem push), cobrindo os 7 provedores, catálogos `/api/models` e `/api/models/free`, orçamento pago, remoção de teto USD legado e OpenRouter OAuth PKCE (`98/98` operações). Verificada com frontend `48/48`, Firefox ESR offline no Core real `PASS`, estrutura `24/24`, conformance `READY`, POCs `4/4`, `615/615` (`0` skips), `50/50` ATs selados e R2/F-02 `PASS` (`0/0/1/3`, [resumo](openspec/changes/frontend-provider-settings-v1/verification-summary.json)).
