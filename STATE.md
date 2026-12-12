# Estado do projeto

12/12/2026. **Change 10 T1–T6 integrado em main** por fast-forward comprovado em `e654da2`, após aprovação do Portão 2 sobre `e110cda`. Candidato T6 `bbee896`, OpenAPI `1.0.0` (85 rotas / 92 operações). Estado MERGED_TO_MAIN; fechamento documental `475a404`, sem alterações de código.

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Requisitos: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [OpenSpec](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada. [Estrutura](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- Core SQLite v1–v13, stdlib, 4 entrypoints e 9 subpacotes, CLI unificada e 4 imagens OCI rootless fixadas.
- Changes 1–10 integrados em main: descoberta ao vivo, handoff Pi → OpenCode, DAG, execução/verificação/revisão/aceite, preview, aplicativos protegidos, exportação, dependências offline, docs/skills, HTTP endurecido, jobs 202 e cofre local de provedores.
- Change 10 integrado: exposição HTTP de descoberta, snapshots, planos/contratos/DAG, revisão/aceite, aplicativos/entregas e dependências. T6 altera somente metadados do contrato e uma asserção; sem mudança no Core/runtime ou novas rotas.

## Pendente e próxima tarefa

Change 10 concluído: Portão 2 aprovado em 12/12/2026 (“Sim, aprovo!”), fechamento `e110cda` integrado via registro `e654da2`. Definir o próximo change no OpenSpec antes de implementar. Publicação em `origin/main` autorizada pelo usuário em 12/12/2026; confirmar o SHA remoto após o push. Tag não solicitada. [Tarefas](openspec/changes/http-api-full-backend-exposure/tasks.md).

Frontend em worktree dedicada depende de novo change aprovado. UX-04, Codex, Memorix, Judge, instalador, Windows/interop e FE-23–FE-27 continuam fora de escopo. Ainda não é MVP completo.

## Verificação

- T6: estrutura 21/21, OpenAPI 4/4, complementares 549/549 (0 skips; mesmos casos do discovery), ambas as entradas de conformance READY, POCs 4/4, selados 50/50 únicos (714 chamadas, zero infra na rodada aprovada, temporários e clone removidos), R2/F-02 PASS (0/0/0 T6; sem BLOCKER/MAJOR consolidado). [Resumo e hashes](openspec/changes/http-api-full-backend-exposure/verification-summary.json).
- Incidentes T6 preservados: primeira full 548/549 (espera de recibo); primeiras tentativas v1/v5 rejeitadas por infraestrutura/auditoria, sem registros específicos disponíveis. Isolado/full nova e selos posteriores passaram sem alterar fontes/testes/limites; causas desconhecidas, sem alegar estabilização.
- Incidentes T5 e dívidas MINOR T2/T3 preservados no resumo. Debian 13 nativo offline, Podman rootless; Node 22.23.3/OpenSpec 2.1.1 locais. Usar cópia limpa, estrutura antes do marcador oom, zero bytecode. Diretórios injetados preservados; emenda OCI T4 intacta.
