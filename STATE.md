# Estado do projeto

29/12/2026. **`frontend-coupled-hardening-v1` integrado em `main` local** após aprovação do Portão 2. Candidato `6bf10c4`, fast-forward de `6066224` para `5bfd3b1`. [Proposta](openspec/changes/frontend-coupled-hardening-v1/proposal.md) · [Tarefas](openspec/changes/frontend-coupled-hardening-v1/tasks.md) · [Evidências](openspec/changes/frontend-coupled-hardening-v1/verification-summary.json).

Retomada: [AGENTS](AGENTS.md), este estado e [MEMORY](MEMORY.md). O hardening contém correções de segurança, contratos, concorrência e layout.

## Confirmado

- **Base `6066224` (referência local de `origin/main`):** Changes 1–11, Core `758135d` (OpenAPI `1.2.0`, `91` rotas / `98` operações), workspace acoplado `5abc6f2` e FE-28 `b2f4126`. [Evidências do FE-28](openspec/changes/frontend-provider-settings-v1/verification-summary.json).
- **Hardening `6bf10c4`:** frontend `91/91` (13 arquivos, `0` skips), Firefox ESR offline no Core real e revisão independente R2/F-02 `PASS` (`0/0/1/0`). Emenda aprovada: conclusão exige AT vigente na transação e a raiz React não registra erros brutos.
- **Gates do Core em `d917cf3`, idêntico a `6bf10c4` fora do frontend:** estrutura `24/24`, conformance `READY`, POCs `4/4`, suíte complementar `616/616` (`0` skips), `50/50` ATs selados (`714` auditorias, `0` falhas de infraestrutura nas rodadas válidas).

## Pendente

- Publicação de `main` no GitHub pendente. A branch `fix/frontend-coupled-hardening-v1` já está publicada em `5bfd3b1`.
