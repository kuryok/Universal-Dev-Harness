# Delta T1 — Descoberta guiada (FE-13 + subconjunto FE-22)

**Estado:** APPROVED — Portão 1 autorizado em 14/12/2026; ver [proposta](proposal.md). Requisitos DISC-01, UX-01/03, ADR-001/025, B1.7 e DEF-04 preservados. Sem mudança no Core.

## 1. Jornada e UX

Modo de operação: pessoa iniciante realizando uma tarefa. Reutilizar tipografia, cores, temas e botão existentes. A tela `/` alterna explicitamente entre consulta de execuções e descoberta; a T1 anterior continua acessível e funcional.

1. “Minha ideia”: lista paginada de sessões (10 por página), estado vazio e botão “Descrever uma ideia”. Formulário com nome identificador (`change_id`), ideia e contexto opcional. Explicar o identificador com exemplo; validar o formato publicado, sem criar um projeto/workspace ou transformar silenciosamente texto inválido.
2. Após criar ou selecionar uma sessão, mostrar estado vindo do Core, perguntas abertas e número de rodadas. Uma rodada só parte de uma ação explícita; até três perguntas novas por rodada, sem esconder lacunas anteriores ainda abertas.
3. Cada lacuna apresenta pergunta, motivo, resposta e confirmação separada. “Salvar resposta” não a confirma. “Confirmar resposta” envia SHA-256 UTF-8 do texto exato salvo pelo Core, calculado com Web Crypto; nunca normalizar o texto antes do hash. Reconsultar a sessão após cada mutação.
4. Quando o Core informar prontidão, oferecer “Gerar rascunho”. Mostrar integralmente `proposal`, `tasks`, todos os itens de `specs` e `design` quando presente em seções de texto escapado, com espaços/quebras preservados e nomes dos documentos. Não inferir arquivos por HTTP nem renderizar HTML/links ativos.
5. Exibir revisão e hash do snapshot. “Aprovar este rascunho” exige confirmação humana e referência de aprovação (`approval_ref`, até 256 caracteres); enviar a revisão e o hash efetivamente exibidos. Não pré-marcar confirmação, aprovar após geração ou reaproveitar confirmação de snapshot antigo.
6. Após o Core registrar a aprovação, oferecer “Encaminhar para especificação” como ação distinta. Só anunciar sucesso após job bem-sucedido e nova consulta com `status=SPEC_READY` e `handoff` correspondente. Explicar que o próximo passo de planejamento ainda não está disponível neste incremento.

Labels e mensagens em pt-BR, sem depender de cor para status; formulários com rótulos associados, navegação por teclado e feedback em região de status/alerta. Conferir em larguras 360 e 1280 px sem rolagem horizontal da página. Documentos longos quebram linhas; a leitura completa não depende de tooltip. Navegação não representa progresso como percentual inventado.

## 2. Allowlist HTTP e transporte

Além dos três GETs da T1 anterior, permitir somente:

| Método e caminho | Corpo / resultado relevante |
|---|---|
| GET `/api/discovery/sessions` | `limit`, `offset`; página de resumos |
| POST `/api/discovery/sessions` | `change_id`, `idea`, `context` opcional; 201 + `session` |
| GET `/api/discovery/sessions/{session_id}` | `DiscoverySessionResponse` |
| POST `/api/discovery/sessions/{session_id}/discover` | `expected_revision`, `request_id`; 202 + `job` |
| POST `/api/discovery/sessions/{session_id}/answers` | `expected_revision`, `gap_id`, `answer` |
| POST `/api/discovery/sessions/{session_id}/confirm` | `expected_revision`, `gap_id`, `answer_sha256` |
| POST `/api/discovery/sessions/{session_id}/draft` | `expected_revision`, `request_id`; 202 + `job` |
| POST `/api/discovery/sessions/{session_id}/approve` | `expected_revision`, `snapshot_sha256`, `approval_ref` |
| POST `/api/discovery/sessions/{session_id}/handoff` | `expected_revision`, `request_id`; 202 + `job` |
| GET `/api/jobs` | Recuperar jobs de descoberta por `kind`, com paginação, e relacionar somente os da sessão selecionada |
| GET `/api/jobs/{job_id}` | Acompanhar job relacionado à sessão |

Schemas e envelopes são os publicados em OpenAPI, não interfaces inventadas pela matriz histórica. Validar defensivamente campos consumidos, UUIDs, enums, limites e inteiros seguros; se revisão exceder representação segura do JavaScript, bloquear mutação e explicar incompatibilidade, nunca arredondar. A API não publica ideia/contexto originais ou lacunas já resolvidas: não simular histórico completo nem permitir edição inexistente desses campos.

Preservar transporte same-origin, `credentials: omit`, `redirect: error`, `cache: no-store`, token só em memória, sem cookies/storage/query/logs e redação em erros. POST usa JSON, timeout e `referrerPolicy: same-origin` para preservar Origin no Firefox (GET mantém no-referrer); desmontagem aborta leituras, mas não prova que mutação foi cancelada. Após resposta inválida/timeout de escrita, resultado é desconhecido: reconsultar antes de oferecer nova ação; jamais repetir POST automaticamente. POST de criação/resposta/confirmação/aprovação não possui `request_id`: não inventar garantia de idempotência.

Jobs `DISCOVERY_ROUND`, `DISCOVERY_DRAFT` e `DISCOVERY_HANDOFF` usam um `request_id` por intenção. Polling GET a cada 2 segundos enquanto ativo e página visível, sem sobreposição; pausar na aba oculta e ao sair, atualizar ao retornar. Impedir submissão duplicada local enquanto houver intenção/job pendente; conclusão do job exige nova leitura da sessão. O contrato de Job não publica payload nem session_id. Para jobs criados por esta UI, usar `request_id` no formato `discovery:<session_id>:<action>:<uuid>`, com action em discover/draft/handoff e UUID novo por intenção. Recuperar jobs após recarregar pela listagem em memória do Core, correlacionando kind e esse identificador exato com a sessão selecionada; não associar jobs de outros clientes sem correlação comprovável nem exibir seus resultados. O identificador permite correlação, não concede autorização nem substitui validação do Core. Jobs desaparecidos após reinício não são sucesso: reconsultar sessão e mostrar resultado desconhecido, sem replay automático.

Estados de job: `QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`; todos previstos. Em 409, buscar revisão atual, manter texto local não enviado e exigir nova ação humana. Em 401/403, suspender mutações/polling e orientar reabertura da sessão; em 404, mostrar ausência de sessão/job; em 400/413, preservar formulário e explicar limite; em 503, informar indisponibilidade sem retry POST. Configuração ausente (`DISCOVERY_UNCONFIGURED`, OpenSpec indisponível) não dispara instalação, configuração ou chamada externa.

## 3. Lista fechada de arquivos permitidos

Implementação, somente após Portão 1:

- Modificados: `frontend/src/App.tsx`, `frontend/src/App.test.tsx`, `frontend/src/api/client.ts`, `frontend/src/api/client.test.ts`, `frontend/src/index.css`.
- Novos: `frontend/src/api/discovery.ts`, `frontend/src/api/discovery.test.ts`, `frontend/src/api/jobs.ts`, `frontend/src/api/jobs.test.ts`, `frontend/src/hooks/use-discovery-job.ts`, `frontend/src/hooks/use-discovery-job.test.tsx`, `frontend/src/components/discovery-workspace.tsx`, `frontend/src/components/discovery-workspace.test.tsx`.
- Documentação desta entrega: `proposal.md`, `tasks.md`, `t1-guided-discovery.md` e futuro `verification-summary.json` neste diretório; `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md`.

Exceção documental autorizada explicitamente pelo usuário: `AGENTS.md` e `frontend/AGENTS.md`, somente para índice e consulta sob demanda dos mapas existentes, sem autorização de produto. Nenhum outro arquivo permitido. Na implementação, não alterar AGENTS, dependências/lockfile/configurações, Core, OpenAPI, runtime, CI, harness ou testes de aceite. Novos arquivos frontend são módulos próprios, não cópia de componentes adicionais de biblioteca. Expansão exige emenda aprovada.

## 4. Critérios verificáveis

| ID | Comportamento observável | Verificação complementar proposta |
|---|---|---|
| D01 | Alternar áreas preserva acesso à saúde, lista e detalhe existentes; lista de sessões vazia/paginada e criação 201 usam contratos reais. | `App.test.tsx`, `discovery-workspace.test.tsx`, `discovery.test.ts`; ensaio Core real |
| D02 | Salvar e confirmar são ações distintas; confirmação usa texto salvo exato, SHA-256 e revisão atual; acentos/quebras de linha têm hash igual ao Python. | `discovery.test.ts`, `discovery-workspace.test.tsx`; comparação determinística com hashlib |
| D03 | Perguntas vêm do Core; prontidão e limites são respeitados; recusa do servidor prevalece sobre botão habilitado. | `discovery-workspace.test.tsx`; cenário de lacuna sem confirmação no Core |
| D04 | Rascunho completo é legível e escapado; payload com `<script>` ou link malicioso não executa nem navega. | `discovery-workspace.test.tsx`; navegador com CSP vigente |
| D05 | Aprovação envia hash/revisão exibidos e referência humana; conflito/invalidação exige nova leitura e confirmação. Nenhuma aprovação automática. | `discovery.test.ts`, `discovery-workspace.test.tsx`; Core real com revisão obsoleta |
| D06 | Três ações assíncronas exibem os cinco estados de job; polling respeita visibilidade/desmontagem e não sobrepõe consultas; nunca repete POST automaticamente. | `jobs.test.ts`, `use-discovery-job.test.tsx` com relógio controlado |
| D07 | Timeout/crash/reload não inventa sucesso; jobs recuperados pertencem à sessão; `SPEC_READY` só após confirmação do Core. | `use-discovery-job.test.tsx`, `discovery-workspace.test.tsx`; reload/reabertura no Core real |
| D08 | 400/401/403/404/409/413/503, JSON inválido, revisão insegura e configuração ausente têm feedback e não causam novas mutações. | `discovery.test.ts`, `jobs.test.ts`, `discovery-workspace.test.tsx` |
| D09 | Token não aparece em DOM/erros/storage, mutações usam mesma origem; conteúdo não confiável não aciona operações. | `client.test.ts`, `discovery.test.ts`; inspeção de rede/storage/CSP em navegador |
| D10 | Formulários funcionam por teclado, têm labels/feedback e não causam overflow em 360/1280 px. | `discovery-workspace.test.tsx` + ensaio visual documentado |

Os testes listados são complementares futuros, não testes de aceite oficiais nem evidência de implementação atual. Fixtures HTTP isoladas não comprovam integração.

## 5. Verificação, riscos e limitações

Por lote: gates frontend `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run test`, `npm run build` em `frontend/`; estrutura com `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure`. Antes de concluir implementação: suíte completa sem skips, conformance, POCs e 50 ATs congelados sem falhas de infraestrutura pelos comandos oficiais de AGENTS; registrar ambiente e limpeza. R2/F-02 em sessão limpa após candidato verificado.

Ensaio definitivo: build servido pelo Core real, banco/store descartáveis, gateway stub offline e CLI OpenSpec real em layout suportado. Cenários: ideia sem lacunas materiais, ideia com resposta/confirmação pendente, conflito, job com falha e encaminhamento validado. Registrar versões, comandos de inicialização sem credenciais, requests/status relevantes e screenshots 360/1280; logs pesados fora do Git e resumo <=32 KiB. Se a configuração existente não permitir um cenário, registrar bloqueio em vez de alterar backend ou declarar integração.

Não há novo comportamento LLM no backend. Verificar UI com saídas sintéticas determinísticas; não alegar qualidade semântica do modelo ou executar provedor externo. Ensaios ao vivo e UX-04 exigem escopo próprio. Jobs são voláteis e não há recuperação total de requisição perdida após reinício; a UI deve expor esse limite. Handoff valida snapshot e depende da CLI confiável do operador; não confundir sucesso de geração com SPEC_READY. Sem novas dependências e sem avaliação de pacote necessária.

## Composição de implementação — Impeccable

Preservar o tema existente (modo Operate). Navegação superior Execuções/Minha ideia; coluna compacta de sessões e área principal linear no desktop, empilhadas em 360 px. Cabeçalho da sessão com identificador, estado e revisão; perguntas separadas por divisores, não cards aninhados. Formulário explícito para nova ideia, rascunho em documentos expansíveis nativos, aprovação junto ao snapshot e encaminhamento separado. Status descritivo em vez de percentual; erros com próxima ação e texto não enviado preservado. Sem assets, novos componentes de biblioteca, identidade visual nova ou documentos paralelos de design.
