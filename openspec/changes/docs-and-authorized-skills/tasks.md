# Tarefas — Change 8 (`docs-and-authorized-skills`)

**Branch:** `feat/change8-docs-and-authorized-skills`. **Estado:** Proposto (aguarda revisão R2/F-02 documental e aprovação humana da proposta e do contrato fechado de T1 antes de escrever código).

- [ ] **Aprovação da proposta e do contrato fechado de T1** — Revisão e aprovação humana de [proposal.md](proposal.md) (recorte T1–T4 cobrindo `DOC-01`/`02` e `SKILL-01`/`02`, priorização do backend antes de `UX-04`, e contrato fechado + arquivos permitidos de T1).
- [ ] **T1 — Leitor confiável de `docs/` (`MD`/`TXT`), proveniência SHA-256, orçamento e fronteira não confiável (`DOC-01` / `C8-01`).** Arquivos permitidos: `udh/project_docs.py` e `tests/test_project_docs.py` (100% Python 3 stdlib, zero rede, zero Podman, zero migração SQLite).
- [ ] **T2 — Extração offline de PDF em `docs/` com proveniência por página (`DOC-02` / `C8-02`).** Exige delta de contrato e arquivos permitidos aprovado antes de implementar.
- [ ] **T3 — Catálogo e carregador autorizado de skills sob allowlist e SHA-256 (`SKILL-01` / `C8-03`).** Exige delta de contrato e arquivos permitidos aprovado antes de implementar (incluindo unificação de `grill-with-docs-udh` em `udh/discovery_flow.py`).
- [ ] **T4 — Incorporação verificada de `security-best-practices` corrigida, integração no contexto e achados médios (`SKILL-02` / `C8-04`).** Exige delta de contrato, reconciliação formal de proveniência e arquivos permitidos aprovados antes de implementar.
- [ ] **Fechamento** — Regressão completa (`341+` complementares + novos testes do Change 8, `0` skipped), `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) `PASS`, revisão independente R2/F-02 `PASS`, resumo compacto (`<= 32 KiB`) em `verification-summary.json`, sincronização documental e integração em `main`.
