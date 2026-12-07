# Tarefas — Change 8 (`docs-and-authorized-skills`)

**Branch:** `feat/change8-docs-and-authorized-skills`. **Estado:** concluído, verificado no candidato `efe6472` e integrado em `main`.

- [x] **Aprovação da proposta e do contrato fechado de T1** — Revisão R2/F-02 documental rodada 2 `PASS` (`0 BLOCKER`, `0 MAJOR`, `3 MINOR` incorporados; subagente `62cbd654-569f-4fd1-aa0d-d1b94484e5d7` sobre `54a1f19`, SHA-256 `proposal.md` `791611b36edceeaf07576af6a214a3c66359545696d6b7034d73db60da174acc` e `tasks.md` `f201a1d0884f7b6e4489109b3e41e78b38c336ac9d18ceaab76781f9925592f5`) e aprovação humana registrada em 05/12/2026 ([proposta](proposal.md): recorte T1–T4 cobrindo `DOC-01`/`02` e `SKILL-01`/`02`, priorização do backend antes de `UX-04`, custódia de `security-best-practices-corrigido.zip` até T4, e contrato fechado + arquivos permitidos de T1).

  **R2/F-02 documental — rodada 1, 04/12/2026 (sobre `b256656`): `CHANGES_REQUESTED`** (`2 BLOCKER`, `6 MAJOR`, `2 MINOR`, revisor independente `23e409e3-ba5f-4829-98b0-c55e012f155f`). Achados endereçados na revisão seguinte da proposta:
  - `BLOCKER`: assinatura de `DocCatalogEntry.sha256` (`str | None`) e remoção de texto deliberativo em `list_project_docs`.
  - `BLOCKER`: contrato explícito de arquivo vazio (`0` bytes), contagem canônica de linhas após normalização `\n` em memória, clamp em `line_end > total_lines`, atualização de `line_end` em truncamento e `type(line_start) is int` antes da checagem de `section`.
  - `MAJOR`: precedência `DOC_PATH_TRAVERSAL_FORBIDDEN > INVALID_DOC_PATH > DOC_HIDDEN_PATH_FORBIDDEN` e validação de `max_depth` em `normalize_doc_relpath`; mapeamento de `ENOENT`/`ENOTDIR`/`EACCES` e pós-leitura `st_ctime_ns`/`len(raw)` sem vazar `OSError` cru; validação prévia de `.`/`..`/`\x00`/controles e precedência symlink em `validate_docs_root`; regras completas de `max_scan_entries`, symlinks ocultos, precedência tamanho vs extensão e ordenação por `relative_path` em `list_project_docs`; normalização exata de `section`, regex ATX CommonMark (`^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\Z`) e ignorar blocos cercados (` ``` `/`~~~`); exclusão de `(bytearray, memoryview)` em `queries`, hashabilidade de `DocReadQuery`, imutabilidade em `__post_init__` e `to_dict()` JSON-serializável sem `dataclasses.asdict()`.
  - `MINOR`: custódia explícita de `security-best-practices-corrigido.zip` untracked na raiz e alinhamentos residuais `DELTA-02` para o delta T4; assinatura/categoria explícitas de `ProjectDocsError` e validação `isinstance(budget, DocBudget)` nos 3 pontos de entrada.

- [x] **T1 — Leitor confiável de `docs/` (`MD`/`TXT`), proveniência SHA-256, orçamento e fronteira não confiável (`DOC-01` / `C8-01`).** `udh/project_docs.py` e `tests/test_project_docs.py` (100% Python 3 stdlib, zero rede, zero Podman, zero migração SQLite). Candidato `36dd48bf2c81a719b0786df3d68941774ac5b58a`, com `16/16` testes focados no Debian WSL2/Python 3.13.5 e `53/53` selecionados no Windows, sem skips nessas execuções.

  **R2/F-02 de código:** rodada 1 sobre `f6fb564` solicitou correções na ancoragem POSIX, complexidade da análise ATX, reparse points do Windows, defaults em CPython 3.11 e validação de consultas/resultados. Rodada 2 em contexto independente deu `PASS` sobre `36dd48b`, sem bloqueantes ou maiores. A revisão verificou os 16 testes focados no Windows com Python 3.10, 3.12 e 3.13. A cobertura de reparse points é simulada. A simulação POSIX confere ancoragem e fechamento de descritores, sem reproduzir troca concorrente de ancestral.

  SHA-256 dos blobs em `36dd48b`: `udh/project_docs.py` `fa42d2b0b45aa87eba8275f21bdb96c0113516713d9fd6922550f8e269db3702` e `tests/test_project_docs.py` `c6b0cfa2de17662cd6644cf3ebdf105a6358561ca5c14e7a4f7424542b6d5dfc`.

  **Gates do change em WSL2:** a suíte ampla executou 357 testes com 7 falhas, 17 erros e 13 skips. Uma execução de controle em `main` (`a24efb8`, 341 testes) reproduziu os mesmos casos de falha e erro e o mesmo total de skips. `doctor --conformance` retornou `NOT_READY` (`AGENT_IMAGE_NOT_BUILT`). A execução das POCs parou em `POC-01` por `IMAGE_DIGEST_UNAVAILABLE`. O Podman local não contém as quatro imagens OCI com os digests fixados nos manifestos rastreados.

  **Regressão selada preliminar em `36dd48b`:** v1 `10/10` e v2 `11/11` com 49 e 55 chamadas auditadas e zero ocorrências de infraestrutura. V5 executou 13 métodos, com 11 registros de erro e 10 ocorrências de infraestrutura em 137 chamadas. V6 executou 16 métodos, com 17 registros de erro e 17 ocorrências de infraestrutura em 195 chamadas. V5 e v6 rodaram no mesmo Podman rootless. Ambos preservaram o selo e limparam os temporários. O gate de `50/50` continua pendente para o fechamento do change.

  **Revalidação do ambiente local:** um checkout temporário reutilizou os digests WSL2 de Pi, OpenCode e `artifact-only` registrados no Change 6. `doctor --conformance` retornou `READY` para Pi e OpenCode. A imagem `provision` foi construída offline como `localhost/udh-runtime-provision:change7` (`sha256:8caabaadbe6ea3188d8ae8ada4fd43ccf1ca510f1a9b54c5ede31465803d63e6`). A sonda rejeitou o `tmpfs` somente leitura de `/sys/fs/selinux` (`PROVISION_MOUNT_UNVERIFIED`), impedindo a emissão do manifesto local. A execução conjunta das POCs excedeu 240 s. `POC-01` passou em execução isolada (101,791 s). Os manifestos rastreados continuam com os digests originais.

  **Teste com ajuste local do usuário:** após incluir `/sys/fs/selinux` entre as máscaras vazias de `provision`, o builder emitiu o manifesto local e `test_live_provision_profile` passou. `test_live_provision_build_and_artifact_offline` avançou até o build offline e falhou com `DEPENDENCY_MOUNT_UNVERIFIED`. O diagnóstico confirmou que o verificador dos consumidores rejeitou o mesmo `tmpfs` de tamanho zero e somente leitura. Resultado restrito ao checkout temporário com o ajuste local.
- [x] **T2 — Extração offline de PDF em `docs/` com proveniência por página (`DOC-02` / `C8-02`).** Exige delta de contrato e arquivos permitidos aprovado antes de implementar.

  [Delta T2](t2-pdf-offline-extraction.md). Na preparação para revisão, o contrato passou a limitar a saída do zlib até o fim do stream, preservar as chaves JSON de T1, limitar o texto intermediário e documentar a abertura por plataforma.

  **Reanálise documental (05/12/2026, `c76276c`, blob `be4fad09347ed8e9591d0a06f6ea1199a8e30eb7`): ajustes necessários.** Esta leitura ocorreu no contexto que preparou o delta. A revisão independente permanece pendente conforme F-02.

  - **Maior, §5.1.2:** definir o tratamento de referências híbridas (`/XRefStm`). A cadeia descrita segue somente `/Prev`. O contrato deve cobrir as seções suplementares sob as mesmas regras de criptografia, precedência e orçamento, ou recusar explicitamente o formato híbrido.
  - **Maior, §5.1.5–6:** definir a seleção do dicionário `/Resources` inteiro no ancestral mais próximo quando a página omite o campo. Mesclar as chaves com ancestrais pode aplicar uma fonte ou XObject indevido. Especificar também o escopo de recursos nas chamadas aninhadas de Form XObject e testar a resolução com recursos diferentes entre página, ancestral e formulário.
  - **Maior, §5.1.6:** definir tratamento de imagens inline (`BI`/`ID`/`EI`) e de fontes ou códigos de glifo sem mapeamento Unicode suportado. Ignorar `/Subtype /Image` cobre XObjects, deixando o tratamento de bytes de imagens inline em aberto. O fallback genérico para `cp1252` também pode devolver texto plausível quando falta o mapeamento real. Declarar e testar quando extrair, ignorar de forma delimitada ou devolver `PDF_UNSUPPORTED_FEATURE`.
  - **Maior, §5.1.3–4:** fechar o orçamento para streams sem `/Filter` e o enquadramento por `/Length`, incluindo referências indiretas, conferência de `endstream` e dados excedentes após `eof` no zlib. Os limites são declarados de forma geral, mas a aplicação detalhada só cobre a descompressão. Testar um stream sem filtro acima do teto configurado.
  - **Menor, §§3.1 e 4.4:** definir a precedência de consulta inválida versus duplicata no lote PDF. A chave normaliza `line_*` e `section` antes da leitura e pode encobrir um seletor inválido. No orçamento, validar o intervalo de inteiros antes da conversão para `float`. A checagem local em CPython confirmou que `math.isfinite(10**400)` levanta `OverflowError`.

  **Aprovação humana (05/12/2026):** o usuário autorizou o contrato e os arquivos permitidos no delta de `cfa7642` (blob `5124b8669ac50a97129c9daf4b94de62b8b5fce8`).

  **R2/F-02 documental, rodada 1 (05/12/2026): `CHANGES_REQUESTED`** no snapshot `cfa76423ad3f62c96a24e344d915e5544d951d8f`, blob `5124b8669ac50a97129c9daf4b94de62b8b5fce8`, subagente independente `revisao_t2`, contexto sem histórico de elaboração. Três achados maiores: cobertura incompleta do prazo e contagens estruturais, truncamento que podia citar apenas rótulos, e precedência de erros de lote divergente de T1. Dois menores: invariantes de `DocExcerpt` incompletos e evidências de integração atribuídas à suíte do extrator. Revisão cruzou Git, proposta, tarefas, baseline e T1. Testes não executados nesta revisão documental.

  **R2/F-02 documental, rodada 2 (05/12/2026): `PASS`** no snapshot `382c48460fe0e9334d0ec9236b95e2db26a28cee`, blob `9be30b2785df69f5c2ca526c272c1d4f58328a32`, subagente independente `revisao_t2`. Cinco achados resolvidos. Sem bloqueantes ou maiores residuais. Observação editorial de T2.5: a imutabilidade se aplica ao objeto em memória; o JSON preserva os valores em cópia serializável. O revisor confirmou `git show --check` limpo e ausência de mudanças em código, testes, bootstrap, runtime e baseline. Testes não executados na revisão documental.

  **Aprovação humana (05/12/2026):** após a confirmação de que o delta em `382c484` aguardava aprovação, o usuário pediu “implemente a t2”. A instrução autoriza esse snapshot revisado e seus quatro arquivos de código/teste.

  **Candidato de implementação `a3d40cb`:** `udh/pdf_extract.py`, `udh/project_docs.py`, `tests/test_pdf_extract.py` e `tests/test_project_docs.py`. A regressão focada passou com 31 testes e zero skips no Windows/Python 3.13.14 e no Debian WSL2/Python 3.13.5. Os gates amplos ficam para o fechamento do change.

  **R2/F-02 de código, rodada 1 (06/12/2026): `CHANGES_REQUESTED`** sobre `a3d40cb` com o contrato de `382c484`. Revisor independente `r2_t2` em contexto separado. Parecer com 0 BLOCKER, 2 MAJOR e 1 MINOR.

  - **MAJOR, T2.3 (§5.1.3):** a verificação do limite de profundidade em `udh/pdf_extract.py:481` e `:519` depende do cache na resolução de referências e de `/Extends`.
  - **MAJOR, T2.4 (§5.1.2):** em `udh/pdf_extract.py:361`, a leitura dos dados de um stream `XRef` pode terminar antes da checagem de `/Encrypt` num trailer anterior. A precedência do erro de criptografia deve valer para a cadeia principal.
  - **MINOR, T2.3 (§7):** o cenário CMap de `tests/test_pdf_extract.py:242` expira durante a leitura do intervalo, antes do laço de expansão de `bfrange`. A cobertura deve verificar o prazo durante a expansão.

  O revisor confirmou os quatro arquivos autorizados, `git diff --check a3d40cb^ a3d40cb` limpo e 31/31 focados no Windows/Python 3.13.14, sem skips. A reexecução independente em WSL2 ficou indisponível por `E_ACCESSDENIED`. Os ajustes foram revisados nas rodadas seguintes.

  **R2/F-02 de código, rodada 2 (06/12/2026): `CHANGES_REQUESTED`** sobre `db5436d`, revisor independente `r2_t2_rodada2`. Confirmou a precedência de criptografia e o prazo durante a expansão do CMap. Um achado MAJOR em T2.3: somar o prefixo de `/Extends` à profundidade das referências consultadas no membro atual. Testes focados 35/35 no Windows (Python 3.12.9 e 3.13.14) e no Debian WSL2 (Python 3.13.5).

  **R2/F-02 de código, rodada 3 (06/12/2026): `CHANGES_REQUESTED`** sobre `083109b`, revisor independente `r2_t2_rodada3`. Um achado MAJOR em T2.3: manter o `ObjStm` corrente na contagem durante a leitura dos seus metadados. Testes focados 35/35 nos mesmos ambientes.

  **R2/F-02 de código, rodada 4 (06/12/2026): `PASS`** sobre `40b10730726956e635b6fddcf1c454fde1577ce9`, revisor independente `r2_t2_rodada3`. Sem achados. O parser mantém o `ObjStm` ativo durante a leitura dos metadados e registra o pico de profundidade para a reutilização do cache. O teste verifica a cadeia completa com dois streams e `/N` indireto. O revisor confirmou 35/35 focados sem skips no Windows/Python 3.13.14 e no Debian WSL2/Python 3.13.5, `git diff --check` limpo e escopo restrito aos arquivos permitidos. A execução WSL2 dos testes focados usou o checkout em `/mnt/f`. Gates amplos reservados ao fechamento do Change 8.
- [x] **T3 — Catálogo e carregador autorizado de skills sob allowlist e SHA-256 (`SKILL-01` / `C8-03`).** [Delta T3](t3-authorized-skill-catalog.md) implementado e verificado no candidato `4fa7793`.
  - [x] R2/F-02 documental `PASS` em contexto independente (`r2_t3_delta`) sobre a árvore de trabalho em `a3249b4`, delta SHA-256 `8bb743ce997ec083b500fcb2cfd530943e2997a6b00c42626fa750328c6ea420`. Aprovação humana registrada para esse snapshot com a instrução “implemente!”. Dois esclarecimentos menores aplicados: preservar override relativo do ensaio por conversão lexical e classificar `ELOOP` como `SKILL_SYMLINK_FORBIDDEN`.
  - [x] Implementar catálogo, seleção e leitura verificada com os testes de T3.1–T3.3.
  - [x] Migrar `DiscoveryFlow` e adicionar regressões T3.4. Um checkout temporário com `core.autocrlf=true` produziu os 3.042 bytes LF pinados. A cópia de trabalho foi rematerializada com esses bytes e `git diff HEAD -- <skill>` está vazio.
  - [x] Registrar testes focados e revisão independente R2/F-02 de código `PASS`. Os gates amplos ficam no fechamento.
  - [x] Registrar o candidato isolado `4fa7793` e sincronizar a documentação no fechamento de T3.

  **Verificação focada em Debian/WSL2:** o usuário executou `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_skill_catalog tests.test_discovery_flow` a partir do checkout em `/mnt/f`. O transcript registra 18 aprovações em 20 testes (2,558 s), incluindo os 10 de catálogo e os 8 de descoberta habilitados. Os dois skips foram condicionais à CLI OpenSpec real e ao Pi real. O caso negativo de timeout imprimiu `ERRO` e passou. A versão do Python no WSL2 não consta no transcript. O digest do candidato na árvore compartilhada confere com o da revisão.

  **R2/F-02 de código: `PASS`** em contexto independente (`r2_t3_code`) sobre o manifesto abaixo e o transcript WSL2 fornecido pelo usuário. A revisão confirmou a resolução dos achados sobre a fixture do catálogo Zen e a checagem dos IDs persistidos após falha no preflight, sem achados residuais.

  **Snapshot de implementação:** candidato `4fa7793`, sobre `a3249b4`. SHA-256 `454d639d4c349b15dcbe3871b092e42c709301b393a7c241ae29e88f6daad1cc` calculado antes do commit para a lista dos cinco arquivos da árvore de trabalho ordenada por caminho, com linhas `<sha256 dos bytes brutos><dois espaços><caminho POSIX><LF>`.
- [x] **T4 — Incorporação verificada de `security-best-practices` corrigida, integração no contexto e achados médios (`SKILL-02` / `C8-04`).** [Delta T4](t4-security-skill-and-review-context.md), candidato `b97446d`.
  - [x] Avanço do escopo autorizado pelo usuário. Preparar contrato, arquivos permitidos e manifesto de proveniência a partir de leitura em memória do ZIP.
  - [x] R2/F-02 documental independente (`r2_t4_delta`) — rodada 1 `CHANGES_REQUESTED` em `402dfece502f62f1e44c62c725e92939d8d4526c30100381b83706b6ae8ad543`. O delta revisado fecha o destino absoluto do redirecionamento, cobre os dois exemplos Python, verifica persistência também em v13 e explicita o envelope e os bloqueios do catálogo.
  - [x] R2/F-02 documental independente (`r2_t4_delta`) — rodada 2 `PASS` em `329c7a4ee8f480c936b24c2c60d5606962c73abf82308df7862aa091c9be3b89`, sem bloqueantes ou maiores. A revisão verificou em memória os 13 membros e os hashes após três derivações. Testes de implementação não executados.
  - [x] Aprovação humana do contrato revisado de `8435b74` após apresentação do delta: “lets go, aprovado”.
  - [x] Incorporar o conjunto pinado em T4.1 e verificar os 13 arquivos em checkout limpo LF, mantendo o ZIP em custódia.
  - [x] Implementar e testar allowlist, carregamento verificado de referências e contexto de revisão T4.2.
  - [x] Demonstrar a correção dos exemplos, persistência de achados, testes focados e revisão independente de código T4.3.

  **R2/F-02 de código T4:** `PASS` sem achados (`r2_t4_code`) sobre os 21 arquivos do candidato. Debian/WSL2, Python 3.13.5, Node 20.19.2 e OpenSpec 2.1.1: 54/55 focados aprovados, com um skip do ensaio com Pi não selecionado. Reexecução em clone limpo do candidato: mesmo resultado em 3,733 s. A regressão comprovou persistência do achado médio no relatório protegido após reabertura e migração de v8 a v13 e gravação em v13.
- [x] **Fechamento** — `406/406` complementares sem skips, `doctor --conformance` `READY`, `4/4` POCs `PASS`, `50/50` AT selados (`v1–v6`) e R2/F-02 final `PASS`. [Resumo compacto](verification-summary.json), documentação sincronizada e integração em `main`.

  **Diagnóstico no candidato `b97446d` em clone limpo Debian/WSL2:** `doctor --conformance` retornou `NOT_READY` (`AGENT_IMAGE_NOT_BUILT`). Os quatro digests OCI fixados estão ausentes no Podman rootless local, verificados com `podman image exists`. A execução conjunta das POCs parou em `POC-01` com `IMAGE_DIGEST_UNAVAILABLE`. A suíte ampla rodou 401 testes em 94,930 s e reportou 7 falhas, 17 erros (incluindo subtestes) e 13 skips. A regressão selada no mesmo commit começou com v1 em `10/10` aprovados, 49 chamadas funcionais auditadas e limpeza confirmada (286,767 s). Os demais selos estão em execução sequencial. Os artefatos temporários estão em `/tmp/udh-change8-close.C5WxN7` no Debian.

  **Controle pré-T4 `8435b74`:** 389 testes em 93,703 s. Reproduziu as mesmas 7 falhas, 17 ocorrências de erro e 13 skips, com igualdade de nomes dos casos. As 12 verificações acrescentadas por T4 ficaram verdes na rodada do candidato. A primeira tentativa do controle usou um caminho temporário mais longo e gerou erros adicionais de tamanho de socket UNIX. A comparação usa a reexecução com caminhos de mesmo comprimento.

  **Retomada em Windows:** `main` `9371eea` já inclui a [correção OCI do WSL2](../wsl2-oci-live-verification/tasks.md), com a sincronização da POC-01 e os mesmos ajustes de máscara do checkout de trabalho. A combinação com `aa53811` foi preparada em checkout isolado. O recorte Windows executou 53 testes, com 45 aprovados e oito skips POSIX. As tentativas de importar as suítes de descoberta, revisão gerenciada e POC-01 encontraram dependências POSIX indisponíveis no Windows. O acesso a Debian/WSL2 retornou `E_ACCESSDENIED`. Os gates finais continuam pendentes no candidato combinado.

  **Correção autorizada do achado de portabilidade:** o usuário autorizou incluir `udh/trust_store.py` e `udh/package_store.py` no escopo de T4.2 para cumprir o contrato original. A reprodução em Windows/Python 3.12.9 falhou na importação de `pwd`. Após adiar os imports POSIX até suas operações, a suíte focada executou 56 testes, com 47 aprovados e nove skips POSIX. O teste da API pública consultou MD, TXT e PDF e confirmou a propagação da recusa de skill onde POSIX está indisponível. A revalidação ampla e a nova R2/F-02 seguem pendentes.

  **Verificação e parecer de fechamento em `efe6472`:** `406/406` complementares em `977,657 s`, sem skips, `doctor --conformance` `READY` e `4/4` POCs em `175,557 s` sob os quatro digests OCI locais, configurados somente no checkout de verificação. Os selos confirmaram `49/50`: v1 `10/10`, v2 `11/11`, v5 `12/13` e v6 `16/16`. A saída 1 da agregação auxiliar do v6 decorreu da rejeição indevida das classificações `OBSERVATION` e `ADVERSARY_CHECK`. O controlador admite ambas e o relatório bruto confirma zero falhas, erros ou skips, 439 chamadas auditadas e limpeza.

  **Pendência v5:** a primeira rodada registrou três erros de infraestrutura em subcasos de `MigrationAcceptance.test_m3_instrumented_interruption_and_replay`. A repetição integral e as repetições do método completo, inclusive sob armazenamento rootless isolado com o mesmo digest, também tiveram erros de infraestrutura. O rastreamento da tentativa isolada observou cerca de três segundos entre `podman create` e o início de `start`/`inspect`. O controlador encerrou a chamada sem resultado funcional verificável, antes de uma asserção. Reexecutar o método completo quando houver Podman rootless estável. O revisor independente `r2_change8` confirmou os resultados, os hashes do código e selos e a pendência do aceite final. [Resumo compacto](verification-summary.json)

  **Resultado final do M3 e R2/F-02 (07/12/2026):** a reexecução de 06/12 no checkout limpo de `efe6472` passou o método completo em `459,187 s`. Foram 71 chamadas auditadas, com 11 interrupções comprovadas (`BEFORE_WRITE:1–10` e `AFTER_COMMIT:1`), zero erros de infraestrutura, falhas ou skips e limpeza confirmada. A revisão independente `r2_change8` verificou os hashes do candidato, dos arquivos do selo e do relatório e deu `PASS` sem achados residuais. A combinação dos 49 métodos aprovados na rodada original com o M3 aprovado na reexecução fecha **`50/50` no mesmo candidato**. As ocorrências de infraestrutura anteriores ficaram registradas no [resumo](verification-summary.json).

## Revalidação local de máscaras OCI no WSL2

A verificação parte de `7881f7b` e usa um snapshot LF separado com as duas adições do usuário em `udh/runtime.py`. O ambiente de teste foi Debian WSL2 (`6.6.87.2-microsoft-standard-WSL2`), com Podman rootless 5.4.2 e Python 3.13.5. O SHA-256 do arquivo verificado é `d2a4f420b0c0591a68e7b6952891d79d86363f2f29f81fd81ba135fd0dc7aeda`. Os quatro digests OCI são os do Podman local. Os manifestos rastreados mantêm os originais.

- **Revisão de isolamento.** As duas allowlists duplicadas de pseudo-filesystems, máscaras nulas e máscaras vazias estão em `_check_provision_process` e `_check_dependency_process`. A busca por `mountinfo` e `*_masks` encontrou apenas esses dois validadores com esse padrão. Os verificadores de `podman inspect` também têm checagens comuns de rede, privilégios, raiz somente leitura e igualdade exata dos mounts declarados, com destinos, limites e ambientes próprios de cada perfil. Ambas as adições exigem destino exato, `tmpfs`, raiz `/`, flag `ro` da montagem e opção `size=0k`. Destinos desconhecidos ou duplicados continuam sendo rejeitados antes de liberar o processo. A revisão independente confirmou o diff e não encontrou achados bloqueantes.
- **Regressão complementar focada.** `tests/test_oci_mount_masks.py` passou `2/2` em Windows e WSL2. Verificou presença e ausência da máscara e sete condições de rejeição em `provision`, build e artefato com respostas sintéticas de `/proc`. A revisão independente executou a positiva com o código de `7881f7b` e observou as três rejeições esperadas. A fixture verifica os metadados exigidos, sem medir o conteúdo de um tmpfs real.
- **Execução real.** `test_live_provision_profile` e `test_live_provision_build_and_artifact_offline` passaram em `10,401 s` no Podman rootless. O segundo testou a decisão `ALLOW`, build offline `PASS`, conteúdo binário do artefato e execução do artefato `PASS` com dependências diretas e transitivas. O ensaio usa pacotes de fixture local.
- **Suíte complementar completa.** `358/359` passaram em `1.159,642 s`, sem erros ou skips. `test_poc_01_live` falhou na suíte e na repetição isolada (`82,318 s`): o `inspect` observou `false:none:true` e o teste exigia `true:none:true` durante uma janela de três segundos. Rede desabilitada, raiz somente leitura, capacidades, seccomp, namespaces, limites de cgroup e limpeza tiveram os resultados esperados. A execução não demonstrou o estado ativo na observação exigida pela POC. `POC-02`, `POC-03`, `POC-04` e os casos reais de provisionamento e consumo passaram nessa rodada. Log local temporário em `/tmp/udh-oci-verify.4j7hMf.suite.log`, SHA-256 `d50c5a71484ea3c225952a73cc0dc3e5fadb1d0a2b851dd52624dff0c05daa76`.
- **Diagnóstico do hook.** `git hook run pre-commit` reproduziu `exit 1` em Windows e WSL2 com `cannot find a hook named pre-commit`. Os diretórios de hooks têm só amostras e `core.hooksPath` está ausente. O commit normal do snapshot local `759f858` teve `exit 0` e o Trace2 não registrou processo de hook. O trecho enviado pelo usuário mostra um erro separado: `sl` no Bash retorna `127` (`command not found`) e o `exit` seguinte encerra a sessão. O comando não iniciou a suíte.

**Regressão selada** no snapshot local imutável `759f858e463351a3207f4b0efcff05fd83b93e48`, com o mesmo SHA-256 de `udh/runtime.py`. Os controladores foram executados em série e verificaram os selos antes e depois dos testes.

| Selo | Métodos aprovados | Chamadas auditadas | Falhas de infraestrutura | Duração |
|---|---:|---:|---:|---:|
| v1 | 10/10 | 49 | 0 | 325,515 s |
| v2 | 11/11 | 55 | 0 | 381,095 s |
| v5 | 13/13 | 171 | 0 | 1.197,813 s |
| v6 | 16/16 | 439 | 0 | 3.098,208 s |

A rodada terminou com `50/50`, 714 chamadas auditadas e zero erros, falhas, skips ou ocorrências de infraestrutura. A limpeza dos temporários foi confirmada para todos os selos. Os controladores v1/v2 usam `integrate_policy.run_candidate`, em modo legado para v1. V5/v6 usam `integrate_block.run_suite`. O lançador temporário em `/tmp/udh-sealed-verify.nWw7qA.runner.py` contém apenas a chamada a esses controladores e a coleta de resultados.

Resumos locais temporários em `/tmp/udh-sealed-verify.nWw7qA.sealed-<versão>.summary.json`. SHA-256: v1 `d3fbd6e21a441591782754b41577fc023627c06654e650f829e1cc24c930c9d7`, v2 `0342140943f26b1eadab49ba9f57abbe8a282500c3b706f8e130f4089a99899b`, v5 `1767b22efa2cd62ba1973d0938e2cb8f2a70534f3edfa737a37a582aef552a59`, v6 `8f466f969d439fdb050a6a77ab644611e413371d0c863e19a6b2e508a5b7154c`.

A aprovação global segue pendente da evidência de contêiner ativo na `POC-01`. Os resultados valem para o snapshot local e os digests WSL2 usados no ensaio. O código e os testes novos permanecem no working tree da branch de trabalho.

Comandos de reprodução no checkout temporário Debian, com os quatro manifestos locais.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_oci_mount_masks
PYTHONPATH=tests PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v \
  tests.test_provision.ProvisionRuntimeTests.test_live_provision_profile \
  tests.test_offline_dependencies.OfflineDependenciesTests.test_live_provision_build_and_artifact_offline
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" UDH_TEST_DISCOVERY_PI=1 \
  UDH_TEST_OPENSPEC="$HOME/.local/bin/openspec" python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/bootstrap/slice1" python3 -m unittest -v \
  tests.test_pocs_change2.Change2LivePodmanTests.test_poc_01_live
git hook run pre-commit
bash --noprofile --norc -c 'sl'
```

Comando da sequência selada no checkout temporário do snapshot local.

```bash
cd /tmp/udh-sealed-verify.nWw7qA
for version in v1 v2 v5 v6; do
  PYTHONDONTWRITEBYTECODE=1 python3 /tmp/udh-sealed-verify.nWw7qA.runner.py "$version"
done
```
