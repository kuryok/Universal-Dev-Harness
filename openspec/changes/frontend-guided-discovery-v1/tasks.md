# Tarefas — Descoberta guiada no frontend

[Proposta](proposal.md) · [Delta T1 e allowlist](t1-guided-discovery.md)

## Preparação documental

- [x] Conferir estado/Git e mapear FE-13/FE-22 contra OpenAPI e fluxo atual.
- [x] Criar branch dedicada a partir de main `26af493`.
- [x] Escrever proposta, delta, allowlist, critérios e plano sem implementar.
- [x] Ajuste documental de AGENTS raiz/frontend autorizado pelo usuário: índice dos quatro mapas por demanda, sem aprovação de implementação.
- [x] Portão 1 aprovado explicitamente pelo usuário em 14/12/2026: “aprovado! faça”.

## Implementação após aprovação

Lotes estimados de 30–60 minutos; dividir novamente se necessário, sem ampliar arquivos ou escopo. Cada lote recebe testes complementares e todos os gates frontend + estrutura indicados no delta antes do commit. Nunca alterar aceites protegidos.

- [x] T1.1 — Transporte de mutação, validação de sessão e criação/listagem/detalhe. Arquivos: client.ts/client.test.ts e discovery.ts/discovery.test.ts. Verificar D01/D08/D09; gates do lote.
- [x] T1.2 — Cliente de jobs, correlação com sessão e polling/reconciliação. Arquivos: jobs.ts/jobs.test.ts e use-discovery-job.ts/use-discovery-job.test.tsx. Verificar D06/D07/D08; gates do lote.
- [x] T1.3 — Navegação, formulário, lista e seleção de sessão. Arquivos: App.tsx/App.test.tsx, discovery-workspace.tsx/discovery-workspace.test.tsx e index.css. Verificar D01/D10; gates do lote.
- [x] T1.4 — Rodadas, salvar/confirmar respostas e hash do texto salvo. Arquivos: discovery.ts/discovery.test.ts e discovery-workspace.tsx/discovery-workspace.test.tsx. Verificar D02/D03 e recusas; gates do lote.
- [x] T1.5 — Rascunho integral escapado e aprovação vinculada ao snapshot. Mesmos arquivos de T1.4. Verificar D04/D05; gates do lote.
- [x] T1.6 — Encaminhamento, conflitos, resultado desconhecido e retomada. Arquivos: discovery-workspace.tsx/discovery-workspace.test.tsx e hook/teste de job. Verificar D06–D09; gates do lote.

## Fechamento de implementação

- [x] Build + ensaio funcional/visual no Core real, offline, com cenários e tamanhos do delta; remover temporários.
- [x] Commit candidato isolado, estrutura, frontend completo, suíte complementar 0 skips, conformances, POCs e 50 selados com 0 infraestrutura; não reutilizar evidência histórica.
- [x] R2/F-02 independente em sessão limpa PASS, após verificação.
- [x] Resumo compacto de evidências e sincronização documental; atualizar somente FE-13/recorte FE-22 realmente entregue na matriz.
- [ ] Portão 2: aprovação humana explícita de integração/publicação.
- [ ] Integrar/publicar apenas após Portão 2 e comprovar estado do Git.

## Retomada

Branch `feat/frontend-guided-discovery-v1` (reconciliada com `main` `eac1ee7` em `a23d872`); próximo item: aprovação humana do Portão 2 antes de integrar em `main` e abrir o próximo change OpenSpec para planos/execução na UI consumindo `/api/plans/{change_id}/git*`.

## Verificação da preparação documental — 14/12/2026

Links locais e limites de STATE/MEMORY conferidos; `git diff --check` PASS. Gate oficial `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure`: 21/21 PASS em cópia tmpfs descartável dos arquivos rastreados de `26af493` mais estes documentos, com execução autorizada dos testes loopback. Cópia removida após a coleta.

Rodadas rejeitadas preservadas neste registro: na worktree original, 4 falhas (diretórios do ambiente `.agents`/`.aws`/`.codex` fora da allowlist e três servidores sem URL de entrada no sandbox); primeira rodada na cópia limpa, 20/21 com timeout de 5 segundos em `/api/overview`; repetição integral 21/21 em 5,045 s, sem mudar testes/limites. Causa do timeout não comprovada; PASS isolado não comprova estabilidade.

Frontend, suíte completa, conformances, POCs, selados, navegador e R2/F-02: não executados nesta preparação exclusivamente documental. São requisitos de fechamento da implementação, não resultados desta proposta. Não houve alteração de produto, testes, dependências ou AGENTS.

Ajuste documental de roteamento solicitado pelo usuário: links locais, limites de STATE/MEMORY e diff PASS; estrutura/CLI 21/21 em 4,730 s na cópia tmpfs limpa deste ajuste, removida após a coleta. Demais gates não executados por ausência de mudança de produto.

T1.1: testes novos falharam antes da implementação; frontend 34/34, lint/formato/tipos/build PASS; estrutura/CLI 21/21 em cópia limpa. Formatação do índice frontend/AGENTS do ajuste anterior corrigida sem mudança de conteúdo após format:check detectá-la.

T1.2: testes novos falharam antes da implementação; frontend 43/43 e lint/formato/tipos/build PASS. Correlação por request_id, paginação, suspensão por visibilidade, ausência de sobreposição e parada por 401/403 cobertas.

T1.3–T1.6: frontend 55/55 e lint/formato/tipos/build PASS; estrutura/CLI 21/21 em cópia limpa. Testes novos precederam implementação e regressões de Origin/autenticação/lista obsoleta. Ensaios reais no Firefox: ciclo até SPEC_READY com Pi/Gateway loopback e OpenSpec 2.1.1, lacuna bloqueada até confirmação, reabertura/retomada, 360/1280 px sem overflow e sem token em storage/fragmento. Inspeção visual identificou lista obsoleta; corrigida com reconsulta e teste.

Rodada de navegador rejeitada: no-referrer produziu Origin:null no Firefox e POST 403 ORIGIN_DENIED. Transporte de mutação corrigido para referrerPolicy same-origin, com regressão; B1.7/CSP/backend intactos. Outra tentativa reutilizou o documento da aba sem recarregar o bundle e manteve a recusa anterior; navegação nova corrigiu o ensaio. Suíte Core completa ainda em execução; nenhuma conclusão global ou revisão independente atribuída ao candidato.

Revisão independente preliminar identificou descarte da explicação de erro em jobs FAILED. Correção com duas regressões inicialmente vermelhas: validar envelope consumido, redigir token em POST/get/recover e mostrar orientação do Core. Frontend 57/57 e lint/formato/tipos/build PASS; revisor confirmou resolução do achado, sem verdict global enquanto gates pendentes.

Diagnóstico da primeira full: três casos de integração com BRIDGE_START_FAILED passaram isoladamente; provisionamento também PASS isolado. A primeira invocação isolada deste último falhou no import de test_package_mediator e não executou o caso; PYTHONPATH alinhado à descoberta oficial corrigiu a invocação, sem mudar testes. Segunda full completa iniciada sem browser/fixture concorrentes, Podman padrão; rodada rejeitada preservada.

Critérios D01/D05 reforçados com testes de paginação da lista e reset da confirmação/referência quando409 devolve outro snapshot; nenhuma lógica de produto alterada. Frontend consolidado59/59 + lint/formato/tipos/build PASS.

D03 alinhado ao guard atual do Core: após consumir a tentativa única de rascunho, não oferecer novas rodadas; exibir motivo do bloqueio. Regressão inicialmente vermelha, frontend60/60 + lint/formato/tipos/build PASS; revisor independente confirmou condição e60/60. Estrutura/CLI21/21 PASS na cópia limpa correspondente.

## Fechamento da sessão — RELEASE_BLOCKED

Candidato `c9a9c04`, frontend60/60/lint/formato/tipos/build e estrutura21/21 PASS. Ensaio final real em Firefox162 confirmou explicação de erro e bloqueio após tentativa de rascunho consumida; render360/1280 inspecionado, sem overflow.

Full repetida sem browser/fixture:551/552,0erros/skips, mesma falha inspecting.wait(10); primeira rodada552 com4problemas preservada. Conformance separada READY Pi/OpenCode. POCs3/4:POC-01 pi_adapter_and_e4.conformance_ok:false; não compensada pela conformance separada. Nenhum teste/limite/Core alterado.

Selados50/50,714auditorias,0falhas/erros/skips/infra. Coletor inicial rejeitou indevidamente18observações legítimas no v5; registros iniciais preservados. Correção externa revisada contra controladores congelados, com prova/hash/limpeza exigidos: v1/v2/v5 reanalisados a partir dos raws originais, v6 executado integralmente; nenhum AT/controlador modificado.

Revisão independente em sessão limpa:zeroachados de código abertos; major job.error corrigido e D03 conferido. Veredito RELEASE_BLOCKED, sem R2/F-02 PASS global. [Resumo](verification-summary.json) <=32KiB; evidências fora do Git em /tmp/udh-discovery-evidence.12clones/storages/tools/fixture descartáveis removidos, navegadores/servidor encerrados e inventário de contêineres vazio. Main/push não alterados; Portão2 não solicitado com gates reprovados. Diagnóstico/correção fora do frontend exige recorte próprio autorizado.
