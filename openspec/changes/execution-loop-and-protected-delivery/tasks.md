# Tarefas — Change 6 (`execution-loop-and-protected-delivery`)

**Branch:** `feat/change6-execution-loop-and-protected-delivery`. **Estado:** Proposta aguardando aprovação humana antes de iniciar código.

- [ ] **Aprovação da proposta** — Confirmar recorte (`ADR-014` + `B3.8` + `B3.9` antes de `B2.4` e `UX-04`), arquivos permitidos e critérios `C6-01`–`C6-04`.
- [ ] **T1 — Loop determinístico limitado de execução, verificação e correção (`ADR-014`, `C6-01`).** Definir módulo dedicado no Core, limites explícitos de tentativas/tempo/recursos, persistência de tentativas e bloqueio estruturado `ADR-025`.
- [ ] **T2 — Orquestração multi-ticket do DAG até promoção e smoke `B3.4` (`C6-02`).** Conectar plano persistido (`TICKET-01`), handoff (`TICKET-02`), seleção `ADR-026`, Executor F-04 e promoção/smoke `ADR-028`.
- [ ] **T3 — Execução protegida persistente (`B3.8`, `C6-03`).** Gerenciar instância persistente no perfil `artifact-only` com volume de dados do usuário segregado do código e do preview, preservando dados na remoção sem confirmação explícita.
- [ ] **T4 — Exportação verificada, guia prático mínimo e `DELIVERED`/`STALE` por modalidade (`B3.9` + `DOC-01`, `C6-04`).** Exportar pacote rotulado com aviso de segurança, validar smoke fora do Harness no ambiente declarado e registrar `DELIVERED`/`STALE` por forma de entrega e digest.
- [ ] **Fechamento** — Testes complementares, `doctor --conformance` `READY`, `4/4` POCs, `50/50` AT selados (`v1–v6`), revisão independente R2/F-02 `PASS`, `verification-summary.json` (`<= 32 KiB`) e merge em `main`.
