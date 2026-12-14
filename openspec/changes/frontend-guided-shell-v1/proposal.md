# Change 11 — Primeira interface guiada sobre a API do UDH

- **Status:** MERGED_TO_MAIN · T1 verificada, Portão 2 aprovado e integração/publicação comprovadas em 14/12/2026 após gates e R2/F-02 PASS; Portão 1 aprovado em 12/12/2026
- **Branch:** `feat/frontend-guided-shell-v1`
- **Base:** `main` em `d7832f9687e81362c3c9797ab45089b85a441f60`, após os Changes 9 e 10
- **Contrato:** [OpenAPI 1.0.0](../../../contracts/udh-api.openapi.json), 85 rotas e 92 operações
- **Incremento único:** [T1 — Interface guiada de consulta](t1-guided-read-only-shell.md)
- **Emenda autorizada em 13/12/2026:** [inicialização do provisionamento](t1-provision-startup-fix.md), limitada à coordenação das duas sondas consumidoras e a novas regressões complementares. Exceção explícita ao recorte original sem mudanças no backend; não aprova o Portão 2.

## Por quê

A UI guiada atual é a interface mínima do Core. A próxima entrega deve provar que um build do frontend pode ser servido pelo próprio UDH e consultar a API real, com tema e navegação utilizáveis, sob as mesmas proteções. O Change 9 já fornece `udh web --frontend-dist`. O Change 10 integrou a superfície HTTP documentada no contrato acima.

## Recorte para aprovação

- Adotar como ponto de partida o template local `vite-shadcn-minimal` 1.0.0, com React, TypeScript, Vite, Tailwind CSS e shadcn/ui (Radix). Selecionar somente os arquivos da lista fechada em T1 e adaptar o tema à CSP. Dependências e versões propostas constam no delta.
- Entregar uma tela em `/` com saúde do ambiente, lista paginada de execuções e detalhe da execução selecionada. Cobrir o recorte de leitura de `FE-01` e `FE-03`. O contrato de transporte vem do OpenAPI vigente e o estado exibido vem do Core.
- Consumir apenas `GET /api/overview`, `GET /api/runs` e `GET /api/runs/{run_id}`. Preservar `B1.7`, a CSP atual, a autoridade exclusiva do Core e a UI guiada mínima que já existe quando a flag está ausente.
- Usar `frontend/` na worktree dedicada. A orientação local em `frontend/AGENTS.md` complementa o [AGENTS.md raiz](../../../AGENTS.md). Skills e MCPs de engenharia são ferramentas opcionais e não integram o produto nem esta entrega.

## Fora do recorte

Criação, início ou qualquer mutação de execução. Jobs, preview, provedores, descoberta, planos, entregas, edição de arquivos, Modo Engenharia, chat e validação empírica `UX-04`. Novas rotas, alterações em OpenAPI, Core, runtime, testes protegidos ou selos. Instalação de skills ou MCPs. Integração em Windows nativo e interop WSL2.

## Decisões e condições de abertura

- Usar a mesma origem do Core para o ensaio definitivo, com os estáticos de `frontend/dist/` e a UI em caminho único. O servidor atual responde 404 para caminhos estáticos ausentes.
- Validar no Debian 13 com navegador local, banco descartável e entradas sintéticas. O UDH segue local-first. Usar o conjunto de dependências e o lockfile aprovados e verificar o build com dependências já disponíveis localmente. Registrar a versão exata de Node 24 e npm no ensaio.
- Confirmar antes da importação a autorização de uso e versionamento do template, cujo manifesto o identifica como starter privado. A aprovação desta proposta pode incluir essa autorização se o usuário for o titular ou tiver os direitos de uso correspondentes.
- O Portão 1 exige aprovação humana explícita do recorte, dos arquivos e das versões de T1. O Portão 2 exige as evidências do candidato, revisão independente R2/F-02 e aprovação humana explícita antes de integração.

Referências de rastreabilidade: [arquitetura](../../../docs/frontend/FRONTEND-ARCHITECTURE.md), [matriz](../../../docs/frontend/FRONTEND-INTEGRATION-MATRIX.md), [Change 9](../core-api-hardening-jobs-and-providers/tasks.md), [Change 10](../http-api-full-backend-exposure/t6-release-and-verification.md).

## Fechamento comprovado em 14/12/2026

O usuário aprovou explicitamente o Portão 2 e autorizou integração/publicação quando verificações e revisão independente permitirem. A reconciliação do commit remoto documental `9c7b67b` preserva ambos os históricos, sem código exclusivo remoto. O [delta de engenharia aprovado](../frontend-engineering-environment/governance-alignment.md) coordena o alinhamento e registra nova verificação separada das evidências originais. Integração por fast-forward e publicação das três branches comprovadas no checkpoint a7904ad; o fechamento documental pode estender esse commit, sem novo código.
