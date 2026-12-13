# Estado do projeto

13/12/2026. **Change 11 T1 implementada; Portão 2 bloqueado por falhas na suíte complementar.** Candidato `cf8ef4e`, branch `feat/frontend-guided-shell-v1`. Nenhuma integração em main. [Evidências](openspec/changes/frontend-guided-shell-v1/verification-summary.json).

Retomada: [AGENTS.md](AGENTS.md), este estado e [MEMORY.md](MEMORY.md). Requisitos: [baseline](docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) + [OpenSpec](openspec/project.md); [v2.5.1](docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md) é derivada. [Estrutura](docs/architecture/REPO-STRUCTURE.md).

## Funciona

- Changes 1–10 integrados em main; base `d7832f9`. Core SQLite v1–v13, stdlib, 4 entrypoints, 9 subpacotes, 4 imagens OCI rootless e OpenAPI 1.0.0 (85 rotas / 92 operações).
- T1 consulta saúde, execuções paginadas e detalhe pelas três leituras aprovadas, com sessão em memória e temas locais. Frontend lint, formato, tipos, 22/22 testes e build PASS em 13/12, Node 24.22.1 / npm 11.19.1.
- Ensaio no Core real deste Debian 13.7 nativo: 12 execuções sintéticas, paginação e seleção por teclado, foco, temas, sessão ausente após reload, fragmento limpo, fallback e 11 estáticos locais/CSP conferidos; console sem avisos/erros. Rede externa não foi fisicamente desligada; token sintético. Banco e abas removidos.

## Pendente e próxima tarefa

- As quatro imagens nos digests fixados estão presentes neste host; a falta registrada no WSL anterior não é o bloqueio atual.
- Duas fulls executaram os mesmos 549 casos, ambas 548/549, 1 falha, 0 erros, 0 skips. Primeira: E2E retornou PLAN_BLOCKED; isolado posterior e E2E na segunda full passaram, causa inicial desconhecida. Segunda: espera de recibo em `test_ingestion_waits_for_last_receipt:337` excedida.
- Diagnóstico externo reproduziu a espera excedida: future ainda em andamento aos 10,002s; entrega iniciou aos 10,199s e finish aos 10,553s. Não prova a causa do atraso. Sem mudanças em fontes, testes ou limites. Não repetir full sem nova abordagem.
- Usuário autorizou corrigir o bloqueio em 13/12. [Emenda T1](openspec/changes/frontend-guided-shell-v1/t1-provision-startup-fix.md): sobrepor as duas sondas consumidoras independentes (cerca de 3s cada), aguardando ambas e preservando validações/limites. Próximo: regressões primeiro e implementação restrita a provision.py/test_provision.py; depois todos os gates e R2 formal antes do Portão 2.

## Verificação

- Sessão 13/12: estrutura 21/21 após timeout inicial de overview; OpenAPI 4/4; scripts/dev conformance READY após timeout inicial de Podman; POCs 4/4. Entrada bin/udh falhou OpenCode BRIDGE_START_FAILED durante a primeira full; repetição isolada pendente. Selados não iniciados porque full não passou.
- R2 independente: código sem achados (0/0/0), estrutura 21/21 e OpenAPI 4/4 em cópia limpa; 31 versões diretas confirmadas no registry e npm audit com 0 vulnerabilidades. Parecer formal pendente.
- Histórico Change 10 e incidentes anteriores preservados no [resumo T6](openspec/changes/http-api-full-backend-exposure/verification-summary.json). Não alegar estabilização.

O [Kit v0.3.1](docs/frontend/UDH-Engineering-Kit-v0.3.1.zip) permanece como referência. Ferramentas opcionais de engenharia não foram instaladas nesta T1. Usuário autorizou busca local e rede para preparar Node/OpenSpec e dependências já aprovadas; ferramentas e evidências em `/tmp` são temporárias.
