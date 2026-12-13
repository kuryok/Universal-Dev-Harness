# Estado do projeto

13/12/2026. **Change 11 T1 verificada; Portão 2 aguarda aprovação humana para integrar.** Candidato `f2010c2`, branch `feat/frontend-guided-shell-v1`; frontend original `cf8ef4e`. Main permanece `d7832f9`. [Evidências](openspec/changes/frontend-guided-shell-v1/verification-summary.json).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Requisitos: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [OpenSpec](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada. [Estrutura](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- Changes 1–10 integrados em main; Core SQLite v1–v13, stdlib, 4 entrypoints, 9 subpacotes, 4 imagens OCI rootless e OpenAPI 1.0.0 (85 rotas / 92 operações).
- T1 consulta saúde, execuções paginadas e detalhe pelas três leituras aprovadas. Frontend lint, formato, tipos, 22/22 testes e build PASS nesta sessão, Node 24.22.1 / npm 11.19.1; fontes de frontend idênticas a cf8ef4e.
- Ensaio no Core real Debian 13.7 nativo: 12 execuções sintéticas, teclado/foco/paginação, temas, sessão em memória, fragmento limpo, fallback, 11 estáticos locais/CSP e console conferidos. Rede externa não foi fisicamente desligada; token sintético.
- [Emenda T1](openspec/changes/frontend-guided-shell-v1/t1-provision-startup-fix.md) autorizada pelo usuário em 13/12: duas sondas consumidoras independentes com concorrência limitada a dois, ambas aguardadas inclusive em erro. Somente provision.py e três regressões novas; 27 métodos de testes anteriores intactos, sem relaxar esperas ou controles.

## Verificação

- Candidato f2010c2: estrutura 21/21, OpenAPI 4/4, complementares 552/552 (549 casos anteriores + 3 regressões, 0 falhas/erros/skips), ambas as entradas conformance READY (Pi/OpenCode), POCs 4/4.
- Recibo: cinco repetições oficiais e módulo 22/22 PASS com esperas originais. R2/F-02 PASS (0/0/0), com estrutura 21/21, contrato 4/4 e regressões 3/3 independentes.
- Selados v1/v2/v5/v6: 50/50 únicos, 714 chamadas, 0 falhas/erros/skips/infra e temporários removidos na rodada aprovada rootless VFS/tmpfs, com digest original e executores/limites intactos.
- Incidentes preservados: duas fulls anteriores 548/549 (E2E PLAN_BLOCKED, causa desconhecida; depois espera de recibo), e primeira v5 no overlay padrão com 2 erros de cleanup. VFS/tmpfs não demonstra estabilização do armazenamento padrão. [Histórico T6](openspec/changes/http-api-full-backend-exposure/verification-summary.json).

## Próximo passo

Obter aprovação humana explícita do Portão 2 sobre a entrega revisada, registrar a aprovação e só então integrar por fast-forward. Sem merge ou push nesta sessão. UX-04, mutações pela UI e Windows/interop continuam fora de T1. [Tarefas](openspec/changes/frontend-guided-shell-v1/tasks.md).

O [Kit v0.3.1](docs/frontend/UDH-Engineering-Kit-v0.3.1.zip) permanece referência; ferramentas opcionais não foram instaladas. Ferramentas aprovadas e logs em `/tmp` são transitórios; hashes e resumos duráveis ficam no Git.
