# Delta T2 — Extração offline de PDF sob `docs/` com proveniência por página (`DOC-02` / `C8-02`)

**Estado:** proposta revisada após os achados documentais. A implementação exige revisão independente R2/F-02 (`PASS`) e aprovação humana do contrato final.

**Base:** [proposta do Change 8](proposal.md), T1 verificado em `36dd48b` (`udh/project_docs.py`), [baseline normativo rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (`DELTA-01`, `ADR-011`, `ADR-021`, `ADR-025`, `DOC-02`) e [governança do projeto](../../project.md).

## 1. Decisão arquitetural e recorte

Adota-se um **extrator determinístico offline 100% em Python 3 stdlib** (`udh/pdf_extract.py`), integrado ao leitor confiável `udh/project_docs.py`, em vez de um worker em contêiner OCI, pelas seguintes razões:

1. Mantém **zero dependências externas** no processo do Core e preserva integralmente os 4 manifests OCI congelados pela proposta do Change 8 (`runtime/*-manifest.json`).
2. Executa offline em Linux/WSL2 e Windows, sem rede, subprocessos ou Podman. Reutiliza a abertura segura de T1: ancoragem via `dir_fd` no POSIX e validação por `lstat` e revalidação de identidade no fallback do Windows, com as garantias de cada plataforma.
3. Aplica defesas em profundidade em streaming contra Flate-bomb, ciclos de objetos/páginas, aninhamento excessivo, explosão de operações e exaustão de tempo monotônico sob um orçamento explícito (`PdfBudget`).

### Arquivos permitidos em T2

- **Código (somente `.py` sob `udh/`):**
  - `udh/pdf_extract.py` *(novo módulo dedicado ao parser/extrator offline de PDF em Python 3 stdlib)*;
  - `udh/project_docs.py` *(integração de `.pdf`, `PdfBudget`, parâmetros/campos de página em `DocBudget`/`DocReadQuery`/`DocExcerpt`/`read_project_doc`/`read_project_docs_batch`, mantendo retrocompatibilidade integral com T1 para `.md`/`.markdown`/`.txt`)*.
- **Testes complementares:**
  - `tests/test_pdf_extract.py` *(nova suíte unitária e adversarial com geradores determinísticos em Python stdlib de fixtures PDF em memória/diretório temporário — zero binários opacos commitados)*;
  - `tests/test_project_docs.py` *(atualização cirúrgica dos 2 casos T1 que antes esperavam `PDF_EXTRACTION_NOT_ENABLED` e adição de cobertura integrada de `.pdf` em listagem, leitura e lote)*.
- **Fora de escopo e preservação obrigatória:** nenhuma alteração em `udh/domain.py`, `udh/policy.py`, `udh/store.py`, `udh/migrations.py`, `udh/service.py`, `udh/discovery_flow.py`, `udh/runtime.py`, `udh/trust_store.py`, `udh/operator.py`, `udh/__main__.py`, `bootstrap/slice1/`, selos `v1–v6`, AT protegidos ou manifests OCI. Preservar intacto `security-best-practices-corrigido.zip` untracked na raiz até T4. Zero migração SQLite (`v1–v13` e `Run.schema_version = 4` inalterados). Não incluir OCR, renderização de imagens, execução de ações/JavaScript ou desbloqueio de PDFs criptografados.

## 2. Exceções e fronteira de erro (`ADR-025`)

- **`PdfExtractionError(CoreError)` em `udh/pdf_extract.py`:**
  - Assinatura: `PdfExtractionError(message: str, *, reason_code: str, explanation: Mapping[str, object], category: str = 'POLICY_VIOLATION')`.
  - Impõe os mesmos invariantes de `ProjectDocsError`: `category == 'POLICY_VIOLATION'`, `explanation` armazenada como `MappingProxyType` construída via `udh.explanations.make_explanation(...)` e `explanation['allows_bypass'] is False`.
- **Fronteira única em `udh/project_docs.py`:**
  - Todas as funções públicas de `udh/project_docs.py` (`list_project_docs`, `read_project_doc`, `read_project_docs_batch`) convertem qualquer `PdfExtractionError` levantada internamente em `ProjectDocsError` (preservando `reason_code`, `category='POLICY_VIOLATION'` e `explanation`), garantindo que chamadores de `udh.project_docs` nunca recebam `zlib.error`, `ValueError`, `RecursionError`, `OSError` cru ou classe de erro inesperada.
- **Novos códigos `reason_code` fechados (todos `category='POLICY_VIOLATION'`, `allows_bypass=False`):**
  - `DOC_PAGE_RANGE_INVALID`: `page_start > total_pages` ou violação dos invariantes de paginação em `DocExcerpt`;
  - `PDF_ENCRYPTED_FORBIDDEN`: PDF declara `/Encrypt` (não nulo) em qualquer trailer ou stream `XRef` da cadeia;
  - `PDF_CORRUPT_OR_INVALID`: cabeçalho `%PDF-` ausente/inválido, `startxref`/`xref`/trailer ausentes ou malformados, entrada/referência essencial quebrada, ciclo de objetos/páginas/`/Prev`/Form XObject, árvore `/Pages` ausente ou com `0` páginas, ou stream `zlib`/sintaxe corrompida;
  - `PDF_UNSUPPORTED_FEATURE`: referências híbridas (`/XRefStm`), imagens inline, texto sem mapeamento Unicode suportado, filtro não suportado ou cadeia de múltiplos filtros em stream necessário à extração (`XRef`, `ObjStm`, `/Contents`, `/ToUnicode`, Form XObject), ou `/DecodeParms` fora do conjunto suportado;
  - `PDF_EXTRACTION_LIMIT_EXCEEDED`: violação de qualquer limite de `PdfBudget` (`max_pages`, `max_stream_bytes`, `max_total_decompressed_bytes`, `max_compression_ratio`, `max_xref_sections`, `max_objects`, `max_nesting_depth`, `max_operations_per_page`, `max_total_operations`, `max_cmap_entries`, `max_total_text_chars` ou `timeout_seconds`);
  - `PDF_NO_EXTRACTABLE_TEXT`: intervalo de um PDF estruturalmente válido e dentro do subconjunto suportado que só produz espaços, quebras de linha ou texto vazio (ex.: páginas vazias ou digitalização que usa apenas XObjects de imagem).

## 3. Orçamento determinístico (`PdfBudget` e integração em `DocBudget`)

### 3.1 `PdfBudget` (`@dataclass(frozen=True)` em `udh/pdf_extract.py`, re-exportado em `udh/project_docs.py`)

Todos os campos inteiros rejeitam `bool` (`type(v) is not int`) e valores fora da faixa em `__post_init__` com `PdfExtractionError(..., reason_code='INVALID_DOC_BUDGET')`. Para `timeout_seconds`, aceita apenas `int` e `float` nativos, valida `0.05 <= v <= 10.0` antes de converter para `float` e devolve o mesmo erro se a validação falhar. A comparação também exclui `NaN` e infinitos, sem converter inteiros grandes antecipadamente:

| Campo | Padrão | Faixa fechada | Finalidade |
|---|---:|---|---|
| `max_pages` | `200` | `1..1000` | Máximo de páginas no documento PDF |
| `max_stream_bytes` | `1048576` (1 MiB) | `1024..4194304` (4 MiB) | Teto de bytes descomprimidos por stream individual |
| `max_total_decompressed_bytes` | `4194304` (4 MiB) | `1024..16777216` (16 MiB), `>= max_stream_bytes` | Teto cumulativo de bytes descomprimidos na chamada |
| `max_compression_ratio` | `100` | `10..500` | Razão máxima `decompressed / compressed` aplicada quando `decompressed > 65536` bytes |
| `max_xref_sections` | `16` | `1..64` | Teto de seções `xref`/revisões incrementais `/Prev` |
| `max_objects` | `4096` | `16..65536` | Teto de objetos indiretos resolvidos na chamada |
| `max_nesting_depth` | `32` | `4..64` | Profundidade máxima de estruturas aninhadas, cadeia de referências e árvore `/Pages` |
| `max_operations_per_page` | `50000` | `100..200000` | Teto de tokens/operações de content stream por página extraída |
| `max_total_operations` | `200000` | `100..1000000`, `>= max_operations_per_page` | Teto cumulativo de operações na chamada |
| `max_cmap_entries` | `65536` | `256..65536` | Teto de entradas expandidas por `/ToUnicode` CMap (anti-DoS em `bfrange`) |
| `max_total_text_chars` | `1048576` | `1024..4194304` | Teto cumulativo de caracteres emitidos antes da normalização, incluindo espaços e quebras inseridos pelo extrator |
| `timeout_seconds` | `2.0` | `0.05..10.0` | Prazo monotônico máximo da extração (`time.monotonic()`) |

### 3.2 Integração em `DocBudget` (`udh/project_docs.py`)

- `DocBudget` mantém inalterados todos os 6 campos, padrões e faixas de T1 (`max_file_bytes` padrão `262144`, faixa `1..1048576`, etc.) e adiciona ao final:
  `pdf_budget: PdfBudget = field(default_factory=PdfBudget)`.
- `DocBudget.__post_init__` exige `isinstance(self.pdf_budget, PdfBudget)` → `ProjectDocsError(..., reason_code='INVALID_DOC_BUDGET')`.
- `DocBudget.max_file_bytes` limita os bytes brutos do PDF. Na listagem, o limite determina `supported` e `reason_code` antes de qualquer leitura. Na leitura direta, aplica-se a ordem da seção 4.4.

## 4. Evolução retrocompatível da API de `udh/project_docs.py`

### 4.1 Classificação de formatos e `list_project_docs`

- `SUPPORTED_DOC_MEDIA_TYPES` passa a incluir `'.pdf': 'application/pdf'`.
- `PDF_EXTRACTION_NOT_ENABLED` deixa de ser emitido para `.pdf`.
- `list_project_docs`:
  - Mantém inalteradas todas as regras de varredura, profundidade, `max_scan_entries`, anti-symlink e anti-TOCTOU de T1.
  - Para `.pdf` com `size_bytes > budget.max_file_bytes`: registra `media_type='application/pdf', size_bytes=st.st_size, sha256=None, supported=False, reason_code='DOC_SIZE_LIMIT_EXCEEDED'` sem ler o arquivo.
  - Para `.pdf` com `size_bytes <= budget.max_file_bytes`: lê os bytes brutos via `dir_fd`/anti-TOCTOU, calcula `sha256` sobre os bytes integrais e registra `media_type='application/pdf', supported=True, reason_code=None` **sem executar parsing ou extração do PDF durante a listagem** (extração estritamente sob demanda conforme `DELTA-01`).

### 4.2 `DocReadQuery` (hashável e congelada)

```python
@dataclass(frozen=True)
class DocReadQuery:
    rel_path: str
    line_start: int = 1
    line_end: int | None = None
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None
```

- Validação determinística em `_validate_query_params(line_start, line_end, section, page_start, page_end)`:
  1. `type(line_start) is int and line_start >= 1` → senão `INVALID_DOC_QUERY`.
  2. `line_end is None or (type(line_end) is int and line_end >= line_start)` → senão `INVALID_DOC_QUERY`.
  3. `page_start is None or (type(page_start) is int and page_start >= 1)` → senão `INVALID_DOC_QUERY`.
  4. `page_end is None or (type(page_end) is int and page_end >= (page_start if page_start is not None else 1))` → senão `INVALID_DOC_QUERY`.
  5. Exclusividade mútua:
     - Se `section is not None`: exige `type(section) is str`, sem Unicode proibido, título normalizado de `1..256` chars e `line_start == 1 and line_end is None and page_start is None and page_end is None` → senão `INVALID_DOC_QUERY`.
     - Se `page_start is not None or page_end is not None`: exige `line_start == 1 and line_end is None and section is None` → senão `INVALID_DOC_QUERY`.

### 4.3 `DocExcerpt` (invariantes disjuntos por `media_type`)

```python
@dataclass(frozen=True)
class DocExcerpt:
    relative_path: str
    media_type: str
    sha256: str
    size_bytes: int
    total_lines: int | None
    line_start: int | None
    line_end: int | None
    section: str | None
    content: str
    content_chars: int
    truncated: bool
    trust_boundary: MappingProxyType = field(default_factory=lambda: DOC_TRUST_BOUNDARY)
    total_pages: int | None = None
    page_start: int | None = None
    page_end: int | None = None
```

- Invariantes em `__post_init__`:
  - `media_type` deve pertencer a `('text/markdown', 'text/plain', 'application/pdf')` → senão `UNSUPPORTED_DOC_FORMAT`.
  - Para `'text/markdown'` e `'text/plain'`: todos os invariantes de T1 para `total_lines`, `line_start`, `line_end`, `section`, `content`, `content_chars` e `truncated` permanecem idênticos, **e** exige `total_pages is None and page_start is None and page_end is None` (senão `DOC_PAGE_RANGE_INVALID`).
  - Para `'application/pdf'`:
    - Exige `total_lines is None and line_start is None and line_end is None` (senão `DOC_LINE_RANGE_INVALID`);
    - Exige `section is None` (senão `INVALID_DOC_QUERY`);
    - Exige `type(total_pages) is int and total_pages >= 1`, `type(page_start) is int`, `type(page_end) is int` e `1 <= page_start <= page_end <= total_pages` (senão `DOC_PAGE_RANGE_INVALID`);
    - Exige `type(content) is str`, `type(content_chars) is int`, `content_chars == len(content) >= 1` (senão `UNREADABLE_DOC_CONTENT`).
  - Em todos os casos: `require_sha256`, `size_bytes >= 0`, `type(truncated) is bool` e imposição de `MappingProxyType(dict(DOC_TRUST_BOUNDARY))`.
- `to_dict()` preserva as 12 chaves exatas de T1 para Markdown e TXT. Para `application/pdf`, retorna as 12 chaves de T1 mais `'total_pages'`, `'page_start'` e `'page_end'`, com os campos de linha e seção em `None`.

### 4.4 `read_project_doc` e `read_project_docs_batch`

- Assinatura estendida (retrocompatível):
  `read_project_doc(docs_root, rel_path, *, line_start=1, line_end=None, section=None, page_start=None, page_end=None, budget=DocBudget()) -> DocExcerpt`.
- **Ordem determinística fechada de validações em `read_project_doc`:**
  1. `isinstance(budget, DocBudget)` → `INVALID_DOC_BUDGET`;
  2. `validate_docs_root(docs_root)`;
  3. `segments = normalize_doc_relpath(rel_path, max_depth=budget.max_depth)`;
  4. `_validate_query_params(line_start, line_end, section, page_start, page_end)` → `INVALID_DOC_QUERY`;
  5. Classificação por extensão (`_classify_filename`):
     - formato fora de `.md`/`.markdown`/`.txt`/`.pdf` → `UNSUPPORTED_DOC_FORMAT`;
     - `section is not None` com `media_type != 'text/markdown'` → `INVALID_DOC_QUERY`;
     - `(page_start is not None or page_end is not None)` com `media_type != 'application/pdf'` → `INVALID_DOC_QUERY`;
     - `(line_start != 1 or line_end is not None)` com `media_type == 'application/pdf'` → `INVALID_DOC_QUERY`;
  6. Abertura segura anti-symlink / anti-TOCTOU + `fstat` + leitura limitada a `budget.max_file_bytes` + revalidação pós-leitura (`_open_and_read_raw`);
  7. Cálculo de `sha256` sobre os **bytes brutos integrais** (`raw`) lidos do disco;
  8. Para `.md`/`.markdown`/`.txt`: fluxo idêntico ao de T1;
  9. Para `.pdf`:
     - Executa `extract_pdf_pages(raw, page_start=page_start if page_start is not None else 1, page_end=page_end, pdf_budget=budget.pdf_budget)` convertendo `PdfExtractionError` em `ProjectDocsError`;
     - Verifica ausência de `\x00` e de caracteres nas categorias Unicode `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` exceto `\n`, `\t` no texto normalizado de cada página extraída → `UNREADABLE_DOC_CONTENT`;
     - Verifica que ao menos uma página do intervalo extraído possui texto não-whitespace (`any(p.text.strip() for p in result.pages)`) → senão `PDF_NO_EXTRACTABLE_TEXT`;
     - Formata o texto consolidado com cabeçalho de página determinístico ASCII (sem caracteres de controle proibidos como `\f`):
       - Cada página `p` produz o bloco `f'[page {p.page_number}]\n{p.text}'` quando `p.text != ''`, ou `f'[page {p.page_number}]'` quando uma página vazia ocorre dentro de um intervalo que tem texto em outra página;
       - Blocos são unidos por `'\n\n'`, registrando o índice inicial (`start_offset`) de cada página no `raw_excerpt`;
     - Aplica `budget.max_excerpt_chars`:
       - Se `len(raw_excerpt) <= budget.max_excerpt_chars`: `content = raw_excerpt`, `truncated = False`, `final_page_end = result.page_end`;
       - Se `len(raw_excerpt) > budget.max_excerpt_chars`: `content = raw_excerpt[:budget.max_excerpt_chars]`, `truncated = True`, e `final_page_end` é a maior `page_number` cujo `start_offset < len(content)` (garantindo sempre `result.page_start <= final_page_end <= result.page_end`, inclusive para `max_excerpt_chars == 1`);
     - Retorna `DocExcerpt` com `media_type='application/pdf'`, `sha256` dos bytes brutos do PDF, `total_lines=None`, `line_start=None`, `line_end=None`, `section=None`, `total_pages=result.total_pages`, `page_start=result.page_start`, `page_end=final_page_end`, `trust_boundary=DOC_TRUST_BOUNDARY`.
- **`read_project_docs_batch`:**
  - Aceita consultas heterogêneas (`.md`, `.txt`, `.pdf`) no mesmo lote sob o mesmo `budget.max_total_chars` e `budget.max_files_per_query`.
  - Após validar o lote, a raiz e os caminhos, valida os seletores de todas as consultas PDF conforme 4.2 e 4.4 antes de deduplicar ou abrir arquivos. Um seletor PDF inválido retorna `INVALID_DOC_QUERY` mesmo quando sua chave normalizada coincidiria com a de outra consulta. A validação de Markdown e TXT preserva o fluxo de T1.
  - Chave de deduplicação normalizada antes de abrir arquivos:
    - Para `.pdf` (identificado por `_classify_filename(segments[-1])[0] == 'application/pdf'`): `(rel_posix, 1, None, None, q.page_start if q.page_start is not None else 1, q.page_end)` — detectando duplicata entre `DocReadQuery('a.pdf')` e `DocReadQuery('a.pdf', page_start=1)`;
    - Para demais formatos: `(rel_posix, q.line_start, q.line_end, section_key, q.page_start, q.page_end)`.
  - Encaminha `page_start=q.page_start, page_end=q.page_end` para `read_project_doc`.

## 5. Contrato técnico do extrator offline `udh/pdf_extract.py`

Assinatura principal:
`extract_pdf_pages(raw: bytes, *, page_start: int = 1, page_end: int | None = None, pdf_budget: PdfBudget = PdfBudget(), _clock: Callable[[], float] | None = None) -> PdfExtractionResult`

Onde:
- `PdfPageText(page_number: int, text: str)` (`@dataclass(frozen=True)`);
- `PdfExtractionResult(total_pages: int, page_start: int, page_end: int, pages: tuple[PdfPageText, ...])` (`@dataclass(frozen=True)`).

### 5.1 Regras estruturais e fail-closed

1. **Validação de entrada e cabeçalho anti-polyglot:**
   - Exige `isinstance(raw, bytes)` (rejeita `str`/`bytearray`/`memoryview`), `isinstance(pdf_budget, PdfBudget)`, `type(page_start) is int and page_start >= 1` e `page_end is None or (type(page_end) is int and page_end >= page_start)`.
   - Exige cabeçalho estrito no byte `0`: regex `\A%PDF-(?:1\.[0-7]|2\.0)(?:\r\n|\r|\n)` → caso contrário `PDF_CORRUPT_OR_INVALID` (impede arquivos polyglot prefixados).
2. **`startxref`, cadeia `xref` e detecção de criptografia:**
   - Localiza `%%EOF` e o último `startxref` nos últimos `2048` bytes do arquivo; exige offset inteiro válido dentro de `0 <= offset < len(raw)` → senão `PDF_CORRUPT_OR_INVALID`.
   - Percorre cadeia `/Prev` com detecção de ciclos por conjunto de offsets visitados (`PDF_CORRUPT_OR_INVALID`) e limite `pdf_budget.max_xref_sections` (`PDF_EXTRACTION_LIMIT_EXCEEDED`).
   - Suporta tabela `xref` tradicional (PDF 1.0–1.7, múltiplas subseções `first count`, entradas `n`/`f` de 20 bytes e `trailer << ... >>`) e Cross-Reference Stream (PDF 1.5+, `/Type /XRef`, `/Size`, `/W [w1 w2 w3]` com `w_i >= 0` e `1 <= sum(W) <= 16`, `/Index`, tipos `0` free / `1` offset direto / `2` comprimido em `ObjStm`).
   - Entradas de revisão mais recente prevalecem sobre `/Prev`. Antes de resolver `/Root` ou extrair páginas, percorre a cadeia principal. Qualquer `/Encrypt` não nulo nessa cadeia retorna `PDF_ENCRYPTED_FORBIDDEN`. Se encontrar `/XRefStm` e a cadeia principal não indicar criptografia, retorna `PDF_UNSUPPORTED_FEATURE`, sem tentar ler a seção suplementar ou extrair texto.
   - Rejeita ausência de `/Root` ou referência inválida → `PDF_CORRUPT_OR_INVALID`.
3. **Resolução de objetos indiretos e `ObjStm`:**
   - Suporta objetos indiretos diretos (`<num> <gen> obj ... endobj`) e objetos comprimidos em `/Type /ObjStm` (`/N`, `/First`, `/Extends` com detecção de ciclos).
   - Mantém cache de objetos resolvidos, conjunto de objetos em resolução ativa (ciclo → `PDF_CORRUPT_OR_INVALID`), controle de profundidade `<= pdf_budget.max_nesting_depth` (`PDF_EXTRACTION_LIMIT_EXCEEDED`) e contador global `<= pdf_budget.max_objects` (`PDF_EXTRACTION_LIMIT_EXCEEDED`).
   - Parser sintático iterativo/limitado (depth <= `max_nesting_depth`, nunca dependendo do limite de recursão do interpretador Python para segurança).
4. **Descompressão em streaming anti-Flate-bomb:**
   - Em streams necessários à extração (`XRef`, `ObjStm`, `/Contents`, `/ToUnicode`, Form XObject):
     - Exige `/Length` inteiro não negativo, direto ou resolvido com os mesmos limites de objetos e profundidade, com início e fim dentro do arquivo. Para stream `XRef`, exige `/Length` direto para ler a seção antes da resolução de objetos. A leitura começa depois da quebra de linha que segue `stream` e termina no offset indicado por `/Length`. Nesse offset, exige uma quebra de linha (`LF`, `CRLF` ou `CR`) seguida do token `endstream`. Comprimento inválido, referência circular ou enquadramento inconsistente retorna `PDF_CORRUPT_OR_INVALID`. É vedado buscar um `endstream` alternativo para recuperar um comprimento incorreto.
     - Aceita exclusivamente ausência de `/Filter` ou `/Filter /FlateDecode` (inclusive array unitário `[/FlateDecode]`).
     - Qualquer outro filtro (`/LZWDecode`, `/ASCII85Decode`, `/ASCIIHexDecode`, `/RunLengthDecode`, `/Crypt`, etc.) ou pipeline com `> 1` filtro → `PDF_UNSUPPORTED_FEATURE`.
   - Quando não há filtro, contabiliza os bytes indicados por `/Length` nos tetos por stream e cumulativo antes de materializar o conteúdo. Aplica a mesma checagem de prazo. O limite de razão de compressão vale apenas para Flate.
   - Quando `/Filter` é `/FlateDecode`:
     - Usa `zlib.decompressobj()` e apenas chamadas a `decompress(chunk, max_length)` com `max_length` estritamente positivo. Limita cada chamada ao menor saldo dos orçamentos de saída mais um byte para detectar excedente, limitado também pelo tamanho máximo de bloco. Processa `unconsumed_tail` antes de avançar a entrada e faz eventual drenagem por `decompress(b'', max_length)` com o mesmo teto. Falha em caso de entrada esgotada sem progresso e sem `eof`.
     - A cada bloco descomprimido, verifica:
       - `stream_out <= pdf_budget.max_stream_bytes`;
       - `total_out <= pdf_budget.max_total_decompressed_bytes`;
       - se `stream_out > 65536`: `compressed_len > 0` e `stream_out <= compressed_len * pdf_budget.max_compression_ratio`;
       - prazo monotônico (`clock() <= deadline`).
       Qualquer violação aborta imediatamente com `PDF_EXTRACTION_LIMIT_EXCEEDED`.
     - Exige que o `eof` coincida com o fim dos bytes delimitados por `/Length`. `zlib.error`, ausência de `eof`, `unused_data` ou bytes restantes após `eof` retornam `PDF_CORRUPT_OR_INVALID`.
   - `/DecodeParms` (aceitando dicionário ou array unitário correspondente a `[/FlateDecode]`):
     - Sem `/DecodeParms` ou `/Predictor == 1`: retorna dados brutos descomprimidos.
     - `/Predictor` em `10..15` (PNG Predictors `None=0`, `Sub=1`, `Up=2`, `Average=3`, `Paeth=4`): exige `/BitsPerComponent == 8` (padrão `8`), `/Colors` inteiro em `1..4` (padrão `1`), `/Columns` inteiro `>= 1` (padrão `1`); valida comprimento exato múltiplo de `1 + row_bytes` (`PDF_CORRUPT_OR_INVALID`) e respeita `max_stream_bytes`/`max_total_decompressed_bytes` e `deadline`.
     - Qualquer outro `/Predictor` (ex.: `2` TIFF) ou parâmetro inválido/incompatível → `PDF_UNSUPPORTED_FEATURE`.
5. **Árvore de páginas (`/Root -> /Pages -> /Kids`) e leitura sob demanda:**
   - Travessia **iterativa** com pilha explícita a partir de `/Root /Pages`, rastreando nós visitados (ciclo → `PDF_CORRUPT_OR_INVALID`), profundidade `<= pdf_budget.max_nesting_depth` e contagem real de folhas `/Page <= pdf_budget.max_pages` (`PDF_EXTRACTION_LIMIT_EXCEEDED`).
   - Usa o dicionário `/Resources` completo da folha `/Page`, quando presente. Se o campo for omitido, usa o dicionário completo do ancestral mais próximo que o declara. Na ausência em toda a cadeia, o conjunto de recursos é vazio. Um dicionário vazio explícito interrompe a herança assim como qualquer outro dicionário da folha ou do ancestral.
   - Exige `total_pages >= 1` (`PDF_CORRUPT_OR_INVALID`).
   - Se `page_start > total_pages` → `DOC_PAGE_RANGE_INVALID`.
   - `resolved_page_end = total_pages if page_end is None else min(page_end, total_pages)` (clamp determinístico).
   - Extrai conteúdo **exclusivamente** das páginas no intervalo `page_start..resolved_page_end`.
6. **Extração de texto, fontes e CMap:**
   - Resolve `/Contents` de cada página selecionada (ausente → página vazia; stream único ou array de streams concatenados com `\n`).
   - Tokeniza operadores de content stream contabilizando `max_operations_per_page`, `max_total_operations` e checando prazo monotônico a cada bloco de operações → `PDF_EXTRACTION_LIMIT_EXCEEDED`.
   - Debita `max_total_text_chars` antes de acumular cada fragmento de texto decodificado ou separador inserido, inclusive em execução repetida de Form XObject. A decodificação de texto deve emitir fragmentos limitados, sem montar antes uma string expandida maior que o saldo. Ultrapassar o teto falha com `PDF_EXTRACTION_LIMIT_EXCEEDED`, mesmo quando `max_excerpt_chars` truncaria o retorno.
   - Operadores interpretados:
     - `BT` / `ET` (estado de bloco de texto), `Tf` (seleção de fonte em `/Resources /Font`);
     - `Td`, `TD`, `Tm`, `T*`, `TL` (quebra de linha `\n` em deslocamento vertical `abs(dy) > 0.01` ou `T*`; espaço em deslocamento horizontal positivo na mesma linha quando necessário);
     - `Tj`, `'`, `"` (emissão de texto; `'` e `"` quebram linha antes);
     - `TJ` (array de strings e deslocamentos numéricos, inserindo `' '` para ajuste numérico `<= -180` quando o buffer não terminar em espaço/quebra de linha);
     - `Do`: resolve o nome no dicionário `/XObject` do contexto atual. Para `/Subtype /Form`, entra no escopo do dicionário `/Resources` completo do formulário, ou usa os recursos efetivos da página se o formulário omitir o campo. Essa regra vale também para formulários aninhados. Ao retornar, restaura o contexto do chamador. A profundidade máxima é `min(8, pdf_budget.max_nesting_depth)` e cada chamada registra os formulários ativos na pilha (ciclo → `PDF_CORRUPT_OR_INVALID`; profundidade excedida → `PDF_EXTRACTION_LIMIT_EXCEEDED`). `/Subtype /Image` é ignorado de forma passiva.
     - Imagem inline: ao encontrar o operador `BI` na posição sintática de operador, retorna `PDF_UNSUPPORTED_FEATURE` antes de interpretar os dados da imagem. A mesma sequência de bytes em string, nome ou comentário segue as regras léxicas normais.
   - Decodificação de strings PDF (`(...)` com parênteses balanceados e escapes octais/barra; `<...>` hexadecimal com padding de nibble ímpar) conforme precedência PDF 1.7:
     1. `/ToUnicode` CMap da fonte (`begincodespacerange`, `beginbfchar`, `beginbfrange` com destino escalar ou array, decodificado em UTF-16BE, limitado a `pdf_budget.max_cmap_entries` entradas por CMap → `PDF_EXTRACTION_LIMIT_EXCEEDED`). Quando presente, exige que todos os códigos emitidos tenham mapeamento suportado.
     2. Sem `/ToUnicode`, para fontes simples, usa o `/Encoding` declarado: nome (`/WinAnsiEncoding`, `/MacRomanEncoding`, `/PDFDocEncoding`, `/StandardEncoding`) ou dicionário com `/BaseEncoding` suportado e `/Differences` com tabela Adobe básica e nomes `uniXXXX`/`uXXXX`. Sem `/Encoding` declarado, admite `StandardEncoding` implícito apenas para fontes Type 1 latinas não embutidas das famílias Helvetica, Times e Courier da Base 14.
     3. Operador de texto com código sem mapeamento suportado, encoding desconhecido ou fonte composta sem um `/ToUnicode` suportado retorna `PDF_UNSUPPORTED_FEATURE`. A detecção de BOM e a tentativa genérica de `cp1252` ficam fora do contrato de conteúdo de página.
   - Normalização e sanitização de texto por página:
     - Converte `\r\n` e `\r` para `\n`;
     - Rejeita qualquer `\x00` ou caractere Unicode em `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` exceto `\n`, `\t` → `UNREADABLE_DOC_CONTENT`;
     - Aplica `.strip('\n')` nas extremidades da página.
   - **Sem execução de conteúdo ativo:** `/OpenAction`, `/AA`, `/JS`, `/JavaScript`, `/Launch`, `/URI` e `/GoToR` jamais são executados, abertos ou resolvidos como ações.

## 6. Critérios verificáveis e plano de testes de T2 (`C8-02` / `DOC-02`)

| Item | Comportamento observável | Evidência complementar |
|---|---|---|
| T2.1 | Extração offline de PDF 1.4 (`xref` clássico) e PDF 1.5 (`XRef` stream + `ObjStm` + PNG predictor) com `FlateDecode`, múltiplas páginas, `Tj`/`TJ`/`Td`/`T*`/`'`/`"`, herança de `/Resources`, Form XObject (`/Do`), `ToUnicode` CMap (`bfchar`/`bfrange` com caracteres pt-BR) e `/Encoding` + `/Differences`; cita `sha256` dos bytes brutos originais, `total_pages`, `page_start`/`page_end`, clamp de `page_end`, truncamento com `page_end` exato, `DOC_TRUST_BOUNDARY` imutável e `to_dict()` JSON-serializável. | `tests/test_pdf_extract.py` |
| T2.2 | Integração com `list_project_docs`, `read_project_doc` e `read_project_docs_batch`: `.pdf` listado como suportado sem parsing na listagem (mantendo precedência `DOC_SIZE_LIMIT_EXCEEDED` antes da extensão), lote misto `.md` + `.txt` + `.pdf` dentro de `max_total_chars`, deduplicação `DocReadQuery('a.pdf')` vs `page_start=1`, rejeição de mistura de parâmetros (`page_*` em `.md`/`.txt`, `line_*`/`section` em `.pdf`), `page_start > total_pages` → `DOC_PAGE_RANGE_INVALID` e preservação integral dos testes T1 de `.md`/`.txt`. | `tests/test_project_docs.py`, `tests/test_pdf_extract.py` |
| T2.3 | Limites anti-Flate-bomb e anti-DoS (`PDF_EXTRACTION_LIMIT_EXCEEDED`): stream `FlateDecode` bomba de zeros (estourando `max_stream_bytes`, `max_total_decompressed_bytes` e `max_compression_ratio` em streaming), excesso de `max_pages`, `max_xref_sections`, `max_objects`, `max_nesting_depth`, `max_operations_per_page`, `max_total_operations`, `bfrange` gigante (`max_cmap_entries`) e prazo monotônico `timeout_seconds` via relógio controlado `_clock`. | `tests/test_pdf_extract.py` |
| T2.4 | Falhas fechadas e fronteira não confiável: `/Encrypt` → `PDF_ENCRYPTED_FORBIDDEN`; sem `%PDF-`, polyglot prefixado, `startxref`/`xref`/zlib corrompido, ciclo em `/Pages`, `/Prev` ou Form XObject `/Do`, 0 páginas → `PDF_CORRUPT_OR_INVALID`; filtro/predictor não suportado → `PDF_UNSUPPORTED_FEATURE`; PDF digitalizado/somente imagem ou páginas sem texto → `PDF_NO_EXTRACTABLE_TEXT`; `\x00` ou bidi override `\u202e` no texto extraído → `UNREADABLE_DOC_CONTENT`; payload `/OpenAction`/`/JS`/`/URI` nunca executado e sempre `untrusted`; todos os erros via `ProjectDocsError` (`category='POLICY_VIOLATION'`, cartão `ADR-025` com `allows_bypass is False`). | `tests/test_pdf_extract.py`, `tests/test_project_docs.py` |

## 7. Sequência de verificação ao implementar T2 (após aprovação)

A regressão de T1 deve conferir o conjunto exato de chaves serializadas para Markdown e TXT. Os testes focados de T2 devem conferir o teto de saída do zlib até o fim do stream e o teto de caracteres intermediários com `max_excerpt_chars` menor, incluindo reuso de Form XObject.

Os testes de `test_pdf_extract.py` devem cobrir a recusa de `/XRefStm`, imagens inline e códigos sem mapeamento, a precedência de `/Encrypt` em um trailer principal, a seleção integral de `/Resources` com escopos diferentes na página, no ancestral e em Forms aninhados, e a abertura delimitada de streams com `/Length` direto e indireto. Devem conferir o teto individual e cumulativo em streams sem filtro e a falha em `/Length` inconsistente, `endstream` ausente ou bytes após `eof` do zlib. `test_project_docs.py` deve verificar que o seletor PDF inválido precede uma chave duplicada e que um `timeout_seconds` inteiro grande produz `INVALID_DOC_BUDGET` na construção de `PdfBudget`.

1. Testes focados de T2 e regressão de T1, em WSL2 Linux POSIX e Windows: `python -B -m unittest -v tests/test_project_docs.py tests/test_pdf_extract.py`.
2. Revisão independente de código R2/F-02 (`PASS`) sobre o commit candidato restrito aos 4 arquivos permitidos.
3. Gates completos do change ficam reservados ao fechamento após T4 (ou revalidação na branch sincronizada com `main`).
