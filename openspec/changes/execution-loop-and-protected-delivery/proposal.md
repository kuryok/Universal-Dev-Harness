# Change 6 — Loop de execução limitada e entrega protegida/exportável (`ADR-014`, `B3.8`, `B3.9`)

- **Estado:** Proposta documental aguardando aprovação humana. Nenhum código de produção foi implementado.
- **Branch:** `feat/change6-execution-loop-and-protected-delivery`, a partir de `main` em `5413c37` (`v0.5-change5-discover-plan-tickets`).
- **Base normativa:** [baseline rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, ADR-005, ADR-013, ADR-014, ADR-025, ADR-026, ADR-028, B3.4, B3.8, B3.9, F-02, F-03, F-04) e [governança do projeto](../../project.md).

## Motivação — por que este change vem antes do frontend

Com os Changes 1–5 integrados em `main`, o UDH possui os blocos individuais (Core SQLite v1–v9, Runtime rootless, Pi + OpenCode, Gateway UDS, TrustStore + Executor F-04, preview isolado `B3.6`, smoke `B3.4`, descoberta `DISC-01` ao vivo e planos/handoff `TICKET-01/02`), mas **ainda não possui um MVP funcional de backend ponta a ponta**.

Ampliar a interface gráfica (`UX-04`) antes de fechar o ciclo real de execução e entrega no backend criaria uma casca visual sem motor completo por trás. Este change fecha o **MVP funcional do backend** para o perfil de stack inicial (Python 3 stdlib, offline/local-first): o Core passa a conduzir um plano aprovado através do loop limitado de implementação, verificação e correção (`ADR-014`), promover o artefato verificado e disponibilizá-lo tanto em **execução protegida persistente (`B3.8`)** quanto em **exportação verificada e rotulada (`B3.9`)**.

## Objetivo e recorte

Ao final do change, a partir de um plano de tickets aprovado (saída do Change 5), o backend do Core deve conseguir, de forma determinística e auditável:

1. **T1 — Loop determinístico limitado por ticket (`ADR-014`):** executar um ticket autorizado no agente compatível (`Pi` ou `OpenCode`), acionar o Executor Confiável F-04 sobre o contrato protegido B4.2 e, em caso de falha funcional/teste, permitir novas tentativas de correção somente até o orçamento configurado (`max_attempts`, timeout e limites de recursos). Falha persistente ou violação de integridade/política transiciona para `BLOCKED` com código estruturado (`ADR-013`/`ADR-025`), sem mascarar falhas nem enfraquecer testes.
2. **T2 — Orquestração do DAG até promoção e smoke (`ADR-026`/`ADR-028`):** avançar tickets elegíveis em ordem topológica determinística respeitando aceite oficial das predecessoras (`TICKET-01`), checkpoint F-03 e fallback/troca de agente (`ADR-026`/`TICKET-02`), promovendo o artefato final para o perfil `artifact-only` e executando o smoke test `B3.4` antes de habilitar a entrega.
3. **T3 — Execução protegida persistente (`B3.8`):** manter o aplicativo entregue no perfil `artifact-only` com volume dedicado de **dados do usuário** separado do código (somente leitura) e dos dados descartáveis do preview (`B3.6e`). Atualizar ou remover o app preserva o volume de dados do usuário, exigindo confirmação explícita para exclusão.
4. **T4 — Exportação verificada e entrega por modalidade (`B3.9` + `DOC-01` mínimo):** gerar pacote exportável autocontido com instruções práticas de execução (`DOC-01`), validar a forma documentada de execução fora do Harness em smoke test no ambiente declarado, registrar `DELIVERED` por forma de entrega (`protected` ou `exported` + ambiente declarado) vinculado ao digest do artefato e do perfil de stack, incluir aviso explícito de que a proteção do Harness não se aplica fora dele, e marcar entregas anteriores como `STALE` diante de mudança relevante.

### Fora de escopo

- **Perfil `provision` e dependências externas (`B2.4`/`B2.5`):** reservado para o Change 7.
- **Expansão da interface guiada (`UX-04`):** reservado para o Change 8, após o backend ponta a ponta estar verificado.
- **Terceiro agente (Codex), Memorix, Judge consultivo (`shadow/advisory`), `SKILL-01/02`, `DOC-02` completo, PR/release automatizado, WSL2 (`B1.1b`), Chromium/Chrome e instalador.**
- **Arquivos protegidos e congelados:** não alterar selos `v1–v6`, `bootstrap/slice1/`, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, `runtime/image-manifest.json` nem `runtime/opencode-image-manifest.json`. Zero dependências externas no Core (100% Python 3 stdlib, somente `.py` sob `udh/`).

## Critérios verificáveis propostos

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C6-01 | O loop de ticket (`ADR-014`) executa agente → Executor F-04 → correção controlada até `max_attempts`; esgotado o limite ou detectada violação de política/integridade, bloqueia com código estruturado (`ADR-025`) e registra todas as tentativas no SQLite sem mascarar erro. | Testes complementares determinísticos (sucesso na 1ª tentativa, sucesso após correção na 2ª, bloqueio ao esgotar limite e recusa imediata de adulteração). |
| C6-02 | O orquestrador de plano percorre um DAG multi-ticket dependente (com recuperação F-03 / troca `Pi → OpenCode`), recusa avançar sem aceite oficial da predecessora, promove o artefato e executa smoke `B3.4` antes da entrega. | Teste E2E offline com Podman rootless (`Pi` + `OpenCode` + `artifact-only`). |
| C6-03 | A entrega protegida (`B3.8`) inicia o artefato com volume de dados persistente separado do código (`ro`) e do preview; reinício e remoção do app preservam os dados do usuário até confirmação explícita de remoção. | Teste de integração com Podman rootless (`artifact-only`) validando isolamento de volumes, persistência entre reinícios e remoção protegida. |
| C6-04 | A exportação (`B3.9`) gera artefato + guia prático mínimo (`DOC-01`) + aviso de perda da proteção do Harness, passa no smoke test do ambiente declarado, registra `DELIVERED` vinculado ao digest/perfil por modalidade (`protected` vs `exported`) e marca `STALE` quando o artefato ou perfil muda. | Testes unitários e de integração offline verificando `DELIVERED` por modalidade, smoke da exportação e transição para `STALE`. |

## Condições para fechar o change

- Todos os incrementos T1–T4 aprovados (com deltas de arquivos/contrato antes de cada incremento) e verificados por testes complementares.
- Regressão verde: `doctor --conformance` `READY`, `4/4` POCs fundacionais (`POC-01`–`POC-04`) `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS`.
- Sincronização documental completa e resumo compacto (`<= 32 KiB`) em `openspec/changes/execution-loop-and-protected-delivery/verification-summary.json`.
