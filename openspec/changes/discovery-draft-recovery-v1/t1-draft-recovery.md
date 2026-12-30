# T1 — Contrato e critérios verificáveis

## ADDED Requirements

### Requirement: Diagnóstico seguro

O Core deve classificar a falha por etapa com código e mensagem pública fixa. O job e a API devem expor o mesmo código que a UI apresenta. Manter precedência dos erros de transporte, orçamento e truncamento. Nunca derivar códigos de mensagens livres.

#### Scenario: Saída rejeitada

Dado um retorno do Pi, testar individualmente os seguintes casos com fixtures determinísticas. Cada linha deve produzir o código correspondente no job, na API e na UI.

| Caso | Código |
|---|---|
| Pi incompleto sem erro upstream identificado | DISCOVERY_PI_INCOMPLETE |
| Texto ausente ou vazio | DISCOVERY_JSON_MISSING |
| JSON inválido, duplicatas ou constantes inválidas | DISCOVERY_JSON_INVALID |
| Cercas Markdown | DISCOVERY_JSON_FENCED |
| Raiz diferente de objeto | DISCOVERY_JSON_SHAPE |
| Campos ausentes ou extras | DISCOVERY_ARTIFACT_FIELDS |
| Tipo incorreto ou UTF-8 inválido | DISCOVERY_ARTIFACT_TYPE |
| specs vazio ou acima de 16 | DISCOVERY_SPEC_COUNT |
| Slug inválido | DISCOVERY_SPEC_SLUG |
| Arquivo vazio ou acima de 64 KiB | DISCOVERY_ARTIFACT_SIZE |
| Conjunto acima de 256 KiB | DISCOVERY_SNAPSHOT_SIZE |
| Delta proibido | DISCOVERY_DELTA_FORBIDDEN |

Testar limites diretamente no validador quando o teto de entrada impedir alcançá-los pela inferência. Preservar a ordem dos controles existentes. Confirmar que sentinelas de conteúdo, segredos e exceções brutas ficam ausentes de erros, logs e auditoria.

### Requirement: Recuperação limitada

O Core deve reservar cada chamada atomicamente antes da inferência. Expor `draft_retry_allowed` no detalhe e na lista, com `draft_attempts` de 0 a 2 no OpenAPI 1.6.0. Autorizar a segunda chamada somente após rejeição de JSON, artefatos ou snapshot da primeira, registrada na mesma sessão e revisão. Consumir a autorização na reserva. Ausência do marcador em registros antigos equivale a falso.

#### Scenario: Segunda tentativa

Após rejeição, recarregar a sessão e verificar respostas, confirmações e lacunas intactas. Mostrar “Tentar gerar rascunho novamente” com aviso de nova chamada. Validar que dois pedidos concorrentes produzem uma única reserva, que revisão obsoleta falha e que a terceira chamada é recusada. Verificar bloqueio durante execução, após sucesso, erro de transporte, Pi incompleto ou falha de orçamento. Preservar bloqueio de novas rodadas e regras de revisão documental. Testar persistência após reinício e ausência de retries automáticos.

### Requirement: Instruções de geração

A skill verificada pelo catálogo deve incluir exemplo JSON completo e exigir objeto único sem cercas, proposal e tasks em Markdown, design opcional e specs com 1 a 16 capacidades. Slugs ASCII de até 64 caracteres conforme `[a-z0-9]+(?:-[a-z0-9]+)*`. Exigir UTF-8, 1 a 65536 bytes por arquivo, total até 262144 bytes, `## ADDED Requirements` e cenários observáveis. Proibir MODIFIED, REMOVED e RENAMED.

#### Scenario: Exemplo verificável

Extrair o exemplo da skill, validar pelo parser, artefatos, snapshot e CLI OpenSpec. Conferir o digest do catálogo e rejeitar adulteração. Manter validação estrita.

### Requirement: Transporte e auditoria

Para draft em openrouter_free, manter inspeção integral do SSE, teto bruto finito de 512 KiB, limites de evento e tempo, e teto independente de 256 KiB de conteúdo UTF-8. Projetar apenas conteúdo e campos de protocolo indispensáveis ao Pi. Preservar verificação de custo, uso, término e detecção de segredos antes da filtragem. Demais fluxos mantêm seus limites.

#### Scenario: Metadados volumosos

Simular 600 eventos com raciocínio e metadados, inclusive volume bruto de 262373 bytes. Verificar entrega integral do texto útil sem raciocínio, rejeição acima dos dois tetos e bloqueio de segredo em campo descartado. Exercitar eventos fragmentados, término, custo não zero e truncamento.

Correlacionar auditoria de validação e Gateway por invocação, preservando o registro de transporte. Conferir etapa, código, resultado, bytes brutos e úteis, tamanho do assistant_text, limite efetivo enviado, uso, custo, finish_reason e tokens de raciocínio quando informados. Testar 2082 tokens com limite 2048 e ausência de detalhamento, sem atribuir causa por inferência. Registrar divergência sem alterar a contabilidade.
