# Change 8 — Documentos de referência (`docs/`) e carregamento autorizado de skills (`DOC-01`/`02`, `SKILL-01`/`02`)

- **Estado:** T1, T2 e T3 verificados na branch dedicada. O candidato do [delta T3](t3-authorized-skill-catalog.md), `4fa7793`, passou na verificação focada em Debian/WSL2 e na revisão de código R2/F-02. O [delta T4](t4-security-skill-and-review-context.md) recebeu R2/F-02 documental `PASS` e aguarda aprovação humana. [Tarefas do Change 8](tasks.md)
- **Branch:** `feat/change8-docs-and-authorized-skills`, a partir de `main` em `a24efb8` (`v0.7-change7-provision-profile-and-external-dependencies`).
- **Base normativa:** [baseline rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, ADR-005, ADR-009, ADR-011, ADR-013, ADR-021, ADR-025, DELTA-01, DELTA-02, DELTA-03, Seção 6) e [governança do projeto](../../project.md).

## Motivação — por que este change prioriza o backend antes de `UX-04`

Com os Changes 1–7 integrados em `main`, o núcleo transacional do backend está completo: ledger SQLite `v1–v13`, 4 imagens OCI dedicadas fixadas por digest, adaptadores `Pi` 1.2.0 e `OpenCode` 1.18.35 com `4/4` POCs `PASS`, ciclo completo `DISCOVER → PLAN → LOOP → B3.8/B3.9`, perfil `provision`, mediador somente leitura `pacotes`, CAS e consumo offline de dependências.

Por decisão de priorização para finalizar os componentes de backend antes de expandir a interface guiada (`UX-04`), o Change 8 endereça as quatro verificações explicitamente registradas como `NOT_RUN` ligadas a leitura documental de referência e orientação controlada por skills: `DOC-01`/`DOC-02` (`DELTA-01`, `docs/` no projeto) e `SKILL-01`/`SKILL-02` (`DELTA-02`/`DELTA-03`, `security-best-practices` e `grill-me-with-docs`). O objetivo é fechar a fronteira determinística de ingestão não confiável e allowlist de skills sem abrir serviços externos, sem banco vetorial/RAG e sem adicionar dependências externas ao Core.

## Decisões de recorte propostas para aprovação

1. **`DOC-01` — `docs/` como dado estritamente não confiável (`DELTA-01`, `ADR-011`, `ADR-021`):** leitura exclusivamente sob demanda dentro da raiz `docs/` autorizada, sem banco vetorial, LLM de RAG ou Obsidian. Toda recuperação cita caminho relativo POSIX, `sha256` dos bytes integrais no disco e intervalo de linhas/seção (ou páginas em T2). O conteúdo de `docs/` jamais se torna fonte normativa de requisitos (mudanças de requisito passam obrigatoriamente por aprovação no OpenSpec), não dispara abertura automática de URLs e não executa comandos ou scripts.
2. **`DOC-02` — extração offline de PDF reservada ao delta T2 (`DELTA-01`):** em T1 o leitor opera 100% em Python 3 stdlib para Markdown (`.md`, `.markdown`) e texto puro (`.txt`), reconhecendo `.pdf` explicitamente com falha fechada (`PDF_EXTRACTION_NOT_ENABLED`) até que o delta T2 especifique e aprove o extrator offline seguro (stdlib com limites anti-Flate-bomb ou worker isolado em `--network=none`, mantendo zero dependências externas no processo do Core).
3. **`SKILL-01` — catálogo único e allowlist fechada de skills (`DELTA-02`, `DELTA-03`, `ADR-005`, `ADR-009`):** o carregamento de skills no Core passa por módulo dedicado com allowlist explícita, fixação por SHA-256, abertura anti-symlink (`O_NOFOLLOW`), seleção determinística por stack/fase e marcação `untrusted` (`grants_permissions=False`, `is_approval_evidence=False`). O delta T3 unifica sob esse contrato o carregamento hoje acoplado em [`udh/discovery_flow.py`](../../../udh/discovery_flow.py) da skill adaptada `grill-with-docs-udh` (SHA-256 `0013c3849856ad8f629b9b19a9260be26583a7b715b1ba713016739fa4de7f27`), preservando inalterado o comportamento de `DISC-01` e sem ampliar `allowed_tool_names`.
4. **`SKILL-02` — proveniência reconciliada de `security-best-practices` no delta T4 (`DELTA-02`, Seção 6 do baseline):** o arquivo `security-best-practices-corrigido.zip` (`12.685` bytes, SHA-256 `527447ff45ba8e7c1abf5fafb33f7110e8310272da0b1869a76d11f9e5005ff2`; `security-best-practices/SKILL.md` interno SHA-256 `ec77857d5531366580d5b4249c0fe9be68aead02efd00a1572266123fecd24e7`, conferindo integralmente com a Seção 6 do baseline) **já se encontra presente untracked na raiz do working tree**, devendo ser preservado intacto e **não versionado nem extraído durante T1–T3**. O delta T4 definirá o destino controlado da extração/versionamento, a remoção ou custódia do `.zip` após reconciliação, a validação automatizada dos exemplos corrigidos (`URL` origin check contra `//evil.com`, `Path.is_relative_to` contra diretório irmão com mesmo prefixo, ausência de `tools/dev.py loop`), os ajustes residuais de alinhamento `DELTA-02` já identificados (`SKILL.md:22` referenciando `openspec/config.yaml -> context` em vez de `openspec/project.md` e o exemplo Windows `ping -n 1` em `references/python-general-backend-security.md` frente à plataforma Linux-first, com registro dos novos hashes), a integração controlada de `docs/` e skills no contexto do Core e a persistência de achados de severidade média preservando compatibilidade de `v1–v13`.

## Objetivo e recorte (T1–T4)

O change é dividido em quatro incrementos pequenos e verificáveis de forma independente. **Apenas T1 tem contrato e arquivos permitidos fechados nesta proposta**; T2, T3 e T4 exigem deltas explícitos de contrato e arquivos permitidos aprovados (e validados em revisão independente R2/F-02) antes da respectiva implementação:

1. **T1 — Leitor confiável de `docs/` em Python 3 stdlib (`MD`/`TXT`), proveniência SHA-256, orçamento e fronteira não confiável (`DOC-01` / `C8-01`):** módulos `udh/project_docs.py` e `tests/test_project_docs.py` (zero rede, zero Podman, zero migração SQLite), validando raiz autorizada, caminhos relativos, extensão, anti-symlink/anti-TOCTOU, decodificação segura, hash sobre bytes brutos, leitura por intervalo de linhas ou heading Markdown, orçamento individual/em lote, cartões `ADR-025` imutáveis e fronteira `trust_boundary` não confiável.
2. **T2 — Extração offline de PDF sob `docs/` com proveniência por página (`DOC-02` / `C8-02`):** delta T2 especificará e aprovará a leitura/extração offline segura de `.pdf` sob `docs/`, mantendo `sha256` integral do arquivo original, citação de intervalo `page_start`/`page_end`, limites rígidos de páginas/stream/tempo (anti-Flate-bomb) e falha fechada para PDFs criptografados, corrompidos ou puramente digitalizados sem camada de texto.
3. **T3 — Catálogo e carregador autorizado de skills sob allowlist e SHA-256 (`SKILL-01` / `C8-03`):** o [delta T3](t3-authorized-skill-catalog.md) propõe catálogo versionado, seleção por stack e fase (`DISCOVER`/`SPEC`/`PLAN`/`REVIEW`), abertura ancorada com `O_NOFOLLOW` e migração do carregamento de `grill-with-docs-udh` em [`udh/discovery_flow.py`](../../../udh/discovery_flow.py) com as permissões vigentes.
4. **T4 — Incorporação verificada de `security-best-practices` corrigida, integração no contexto e persistência de achados médios (`SKILL-02` / `C8-04`):** o [delta T4](t4-security-skill-and-review-context.md) especifica proveniência, allowlist, integração local ao contexto de revisão, verificações dos exemplos e demonstração da persistência de achados de severidade média no relatório protegido, preservando `v1–v13`.

### Fora de escopo e invariantes de preservação

- **Fora de escopo:** expansão da interface guiada (`UX-04`), `Judge` consultivo (`ADR-022`), `Memorix` (`ADR-027`), terceiro agente (`Codex`), validação completa `WSL2 (B1.1b)` / `Chromium/Chrome`, instalador, banco vetorial/RAG/Obsidian, busca remota/abertura automática de URLs e ampliação de `allowed_tool_names` ou egress de agentes.
- **Preservação obrigatória:** não alterar `bootstrap/slice1/`, selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, nem os 4 manifests OCI (`runtime/image-manifest.json`, `runtime/opencode-image-manifest.json`, `runtime/artifact-image-manifest.json`, `runtime/provision-image-manifest.json`). Manter compatibilidade integral de SQLite `v1–v13`, `Run.schema_version = 4` e zero dependências externas no Core (100% Python 3 stdlib, somente arquivos `.py` sob `udh/`).

## Contrato fechado e critérios verificáveis de T1 (`C8-01` / `DOC-01`)

**Arquivos permitidos em T1:** apenas `udh/project_docs.py` e `tests/test_project_docs.py` (sem edição em `udh/domain.py`, `udh/policy.py`, `udh/store.py`, `udh/migrations.py`, `udh/service.py`, `udh/discovery_flow.py`, `udh/runtime.py`, `udh/trust_store.py` ou `runtime/*`).

### 1. Exceção estruturada (`ProjectDocsError`, `ADR-025`)

- Subclasse de `udh.domain.CoreError` (subclasse de `ValueError`), com assinatura explícita:
  `ProjectDocsError(message: str, *, reason_code: str, explanation: Mapping[str, object], category: str = 'POLICY_VIOLATION')`.
- Todos os erros de T1 em `ProjectDocsError` usam `category = 'POLICY_VIOLATION'` (alinhado a `DependencyPolicyError`), armazenam `self.reason_code`, `self.category` e `self.explanation` como `MappingProxyType` construído obrigatoriamente por `udh.explanations.make_explanation(category=..., reason_code=..., what_happened=..., why_it_matters=..., what_was_verified=..., safe_next_action=..., severity=...)` (exclusivamente os 7 parâmetros aceitos em [`udh/explanations.py`](../../../udh/explanations.py)), garantindo o invariante `explanation['allows_bypass'] is False`.

### 2. Orçamento determinístico (`DocBudget`, `@dataclass(frozen=True)`)

- Todos os 3 pontos de entrada públicos (`list_project_docs`, `read_project_doc`, `read_project_docs_batch`) exigem `isinstance(budget, DocBudget)` — caso contrário falham fechado com `ProjectDocsError(..., reason_code='INVALID_DOC_BUDGET')`.
- Campos e intervalos fechados (rejeitam `bool` ou qualquer valor com `type(v) is not int` ou fora da faixa em `__post_init__` com `INVALID_DOC_BUDGET`):
  - `max_file_bytes: int = 262144` (intervalo `1..1048576` — 256 KiB padrão, teto 1 MiB);
  - `max_excerpt_chars: int = 16384` (intervalo `1..65536`);
  - `max_total_chars: int = 32768` (intervalo `1..131072`, exigindo `max_total_chars >= max_excerpt_chars`);
  - `max_files_per_query: int = 8` (intervalo `1..32` — limita a quantidade máxima de consultas `len(queries)` aceita em `read_project_docs_batch`);
  - `max_depth: int = 4` (intervalo `1..8`, número máximo de níveis de subdiretório abaixo de `docs_root`, onde arquivo direto na raiz tem profundidade `0`);
  - `max_scan_entries: int = 256` (intervalo `1..1024`, teto de entradas retornadas na varredura de `list_project_docs`).

### 3. Validação da raiz e do caminho relativo (`validate_docs_root`, `normalize_doc_relpath`)

- **`validate_docs_root(docs_root: Path | str) -> Path` (ordem determinística fechada):**
  1. Rejeita qualquer valor que não seja `Path` nem `str` (incluindo `bytes` e `None`) → `INVALID_DOCS_ROOT`.
  2. Converte com `raw_str = os.fspath(docs_root)`; rejeita string vazia, `\x00` ou qualquer caractere Unicode nas categorias `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` → `INVALID_DOCS_ROOT`.
  3. Constrói `path = Path(raw_str)`; exige `path.is_absolute()` e rejeita qualquer segmento `'.'` ou `'..'` (inspecionando segmentos brutos separados por `'/'` e `'\\'`, bem como `path.parts`, impedindo que `Path` remova `'.'` silenciosamente) → `INVALID_DOCS_ROOT`.
  4. Percorre iterativamente cada prefixo da raiz do sistema até `path` com `os.lstat(prefix)`: `FileNotFoundError`, `NotADirectoryError` ou `OSError` → `INVALID_DOCS_ROOT`; `stat.S_ISLNK(st.st_mode)` → `DOC_SYMLINK_FORBIDDEN` (avaliado **antes** de `S_ISDIR`, garantindo que symlink quebrado ou apontando para arquivo reporte `DOC_SYMLINK_FORBIDDEN`).
  5. No `st` final de `path`, exige `stat.S_ISDIR(st.st_mode)` → `INVALID_DOCS_ROOT`.
  6. Em sistemas POSIX (`os.O_DIRECTORY` e `os.O_NOFOLLOW` disponíveis): valida abertura do diretório final com `os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)` (mapeando `ELOOP` → `DOC_SYMLINK_FORBIDDEN` e `ENOTDIR`/`ENOENT`/`OSError` → `INVALID_DOCS_ROOT`), fecha o `fd` e confirma `os.path.realpath(path) == str(path)` → `DOC_SYMLINK_FORBIDDEN`.
- **`normalize_doc_relpath(rel_path: str, *, max_depth: int = 4) -> tuple[str, ...]` (ordem determinística fechada):**
  1. Valida `type(max_depth) is int and 1 <= max_depth <= 8` → `INVALID_DOC_BUDGET`.
  2. Valida `type(rel_path) is str`, `1 <= len(rel_path) <= 256`, sem `\x00` e sem caracteres nas categorias Unicode `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` → `INVALID_DOC_PATH`.
  3. Valida traversal e caminho inseguro **antes** da regra de segmento oculto: se `'\\' in rel_path` ou `rel_path.startswith('/')` ou `':' in rel_path` → `DOC_PATH_TRAVERSAL_FORBIDDEN`; divide por `'/'` em `segments`; se qualquer segmento for `'.'` ou `'..'` → `DOC_PATH_TRAVERSAL_FORBIDDEN`.
  4. Valida segmentos vazios (ex.: `'a//b.md'` ou barra final `'sub/'`): se qualquer segmento for `''` → `INVALID_DOC_PATH`.
  5. Valida segmentos ocultos: se qualquer segmento restante começar com `'.'` → `DOC_HIDDEN_PATH_FORBIDDEN`.
  6. Valida profundidade: se `len(segments) - 1 > max_depth` → `DOC_DEPTH_EXCEEDED`.
- **Classificação por extensão final (comparação em lowercase):**
  - `.md`, `.markdown` → `media_type = 'text/markdown'`, `supported = True`, `format_reason = None`;
  - `.txt` → `media_type = 'text/plain'`, `supported = True`, `format_reason = None`;
  - `.pdf` → `media_type = 'application/pdf'`, `supported = False`, `format_reason = 'PDF_EXTRACTION_NOT_ENABLED'`;
  - qualquer outra extensão ou arquivo sem extensão → `media_type = None`, `supported = False`, `format_reason = 'UNSUPPORTED_DOC_FORMAT'`.

### 4. Abertura segura anti-symlink / anti-TOCTOU, erros de SO e decodificação

- **Abertura ancorada em `dir_fd` (alvo normativo POSIX Linux/WSL2):**
  - Abre `docs_root` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (quando `O_DIRECTORY` e `O_NOFOLLOW` estiverem disponíveis na plataforma) e percorre cada segmento de diretório intermediário com `os.open(seg, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=parent_fd)`.
  - Em POSIX, executa `os.lstat(filename, dir_fd=parent_fd)` antes da abertura (classificando symlink → `DOC_SYMLINK_FORBIDDEN` e não-regular/socket/FIFO/diretório → `DOC_NOT_REGULAR_FILE`) e abre o arquivo alvo via `os.open(filename, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, dir_fd=parent_fd)`.
  - Quando a plataforma não dispuser de `O_NOFOLLOW`/`dir_fd`, verifica `os.lstat`/`stat.S_ISLNK` sem seguir symlinks em cada segmento sem alegar equivalência anti-TOCTOU POSIX (provas de segurança TOCTOU exigem ambiente POSIX).
  - Mapeamento fechado de erros de SO em `ProjectDocsError` (nunca vazando `OSError` cru):
    - `ELOOP` (de `O_NOFOLLOW`) → `DOC_SYMLINK_FORBIDDEN`;
    - `FileNotFoundError` (`ENOENT`) em segmento intermediário ou arquivo alvo → `DOC_NOT_FOUND`;
    - `NotADirectoryError` (`ENOTDIR`) em segmento intermediário → `INVALID_DOC_PATH`;
    - alvo final não regular (diretório, FIFO, socket, dispositivo — inclusive `EISDIR`/`ENXIO`) → `DOC_NOT_REGULAR_FILE`;
    - `PermissionError` (`EACCES`/`EPERM`) ou demais `OSError` de abertura/leitura → `UNREADABLE_DOC_CONTENT`.
  - Verifica `before = os.fstat(fd)`: exige `stat.S_ISREG(before.st_mode)` (`DOC_NOT_REGULAR_FILE`) e `before.st_size <= budget.max_file_bytes` (`DOC_SIZE_LIMIT_EXCEEDED`).
  - Lê no máximo `budget.max_file_bytes + 1` bytes; se `len(raw) > budget.max_file_bytes` → `DOC_SIZE_LIMIT_EXCEEDED`.
  - Revalida pós-leitura em POSIX (padrão `udh/trust_store.py:93-96`): captura `FileNotFoundError`/`OSError` em `after = os.stat(filename, dir_fd=parent_fd, follow_symlinks=False)` como `DOC_CONCURRENT_MODIFICATION`, e exige `os.path.samestat(before, after)`, `before.st_size == len(raw)`, `after.st_size == len(raw)`, `before.st_mtime_ns == after.st_mtime_ns` e `before.st_ctime_ns == after.st_ctime_ns` — qualquer divergência falha fechado com `DOC_CONCURRENT_MODIFICATION`.
- **Proveniência, sanitização textual e normalização em memória:**
  - Calcula `sha256` sobre os **bytes brutos integrais** (`raw`) lidos do arquivo antes de qualquer normalização ou recorte.
  - Rejeita `b'\x00' in raw` ou falha de decodificação UTF-8 estrita → `UNREADABLE_DOC_CONTENT`.
  - Rejeita qualquer caractere Unicode no texto decodificado pertencente às categorias `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` exceto `\n`, `\r`, `\t` → `UNREADABLE_DOC_CONTENT`.
  - Normaliza `\r\n` e `\r` isolado para `\n` **em memória antes da contagem de linhas e busca de headings**, preservando inalterado `sha256` dos bytes brutos no disco.
  - Contagem canônica de linhas após normalização para `\n`:
    - se `text == ''` (arquivo de 0 bytes): `lines = ()`, `total_lines = 0`;
    - caso contrário: `body = text[:-1] if text.endswith('\n') else text`, `lines = tuple(body.split('\n'))`, `total_lines = len(lines)` (por exemplo, `'a\nb\n'` resulta em 2 linhas, `'\n'` resulta em 1 linha vazia e `'a'` resulta em 1 linha).

### 5. Tipos congelados, fronteira de confiança e API pública de `udh/project_docs.py`

- **Fronteira de confiança obrigatória (`DOC_TRUST_BOUNDARY`):**
  - `MappingProxyType` imutável em todo `DocExcerpt` e `DocBatchResult`:
    `{'trust_level': 'untrusted', 'source_kind': 'project_doc', 'is_normative': False, 'grants_permissions': False, 'auto_open_urls': False, 'execute_commands': False}`.
- **Dataclasses congelados (`@dataclass(frozen=True)`):**
  - `DocCatalogEntry(relative_path: str, media_type: str | None, size_bytes: int, sha256: str | None, supported: bool, reason_code: str | None)`:
    - `__post_init__` exige `type(relative_path) is str`, `type(size_bytes) is int and size_bytes >= 0`, `type(supported) is bool`, `reason_code is None` se e somente se `supported is True`, `sha256 is None` exclusivamente quando `reason_code == 'DOC_SIZE_LIMIT_EXCEEDED'` e `udh.domain.require_sha256(sha256, ...)` quando não-`None`.
    - `to_dict()` retorna `dict` JSON-serializável com as 6 chaves exatas.
  - `DocReadQuery(rel_path: str, line_start: int = 1, line_end: int | None = None, section: str | None = None)`:
    - `__post_init__` valida tipos e invariantes de consulta (fail-closed com `INVALID_DOC_PATH` quando `type(rel_path) is not str` ou vazio e `INVALID_DOC_QUERY` para `line_start`, `line_end`, `section` e exclusividade mútua), garantindo hashabilidade segura sem `TypeError` cru.
  - `DocExcerpt(relative_path: str, media_type: str, sha256: str, size_bytes: int, total_lines: int, line_start: int, line_end: int, section: str | None, content: str, content_chars: int, truncated: bool, trust_boundary: MappingProxyType)`:
    - `__post_init__` impõe `MappingProxyType(dict(DOC_TRUST_BOUNDARY))` em `trust_boundary`, verifica invariantes de tipos/limites (`content_chars == len(content)`, `line_start >= 1`, `line_end >= 0`) e expõe `to_dict()` convertendo `trust_boundary` para `dict` novo (round-trip JSON determinístico via `json.dumps(..., sort_keys=True, allow_nan=False)`, sem `dataclasses.asdict()`).
  - `DocBatchResult(excerpts: tuple[DocExcerpt, ...], total_chars: int, trust_boundary: MappingProxyType)`:
    - `__post_init__` converte/exige `tuple` imutável em `excerpts`, impõe `MappingProxyType(dict(DOC_TRUST_BOUNDARY))` em `trust_boundary`, valida `total_chars == sum(e.content_chars for e in excerpts)` e expõe `to_dict()` convertendo `excerpts` em `list[dict]` e `trust_boundary` em `dict` (round-trip JSON determinístico).
- **Funções públicas:**
  - `list_project_docs(docs_root: Path | str, *, budget: DocBudget = DocBudget()) -> tuple[DocCatalogEntry, ...]`:
    - Valida `isinstance(budget, DocBudget)` (`INVALID_DOC_BUDGET`) e `validate_docs_root(docs_root)`.
    - Percorre a árvore via `dir_fd` + `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (em POSIX) processando `sorted(os.listdir(dir_fd))`.
    - Contabiliza em `scanned_entries` **toda** entrada retornada por `listdir` em cada diretório visitado (diretórios, arquivos e entradas ocultas dentro do limite de profundidade) antes de qualquer filtro; ao ultrapassar `budget.max_scan_entries`, falha fechado com `DOC_SCAN_LIMIT_EXCEEDED`.
    - Para cada entrada, executa `os.lstat`:
      - symlink (inclusive oculto) → falha fechado com `DOC_SYMLINK_FORBIDDEN`;
      - entrada oculta não-symlink (`name.startswith('.')`) → ignorada (não listada nem percorrida);
      - entrada não regular e não diretório (FIFO, socket, dispositivo) → falha fechado com `DOC_NOT_REGULAR_FILE`;
      - diretório visível → é percorrido recursivamente quando `current_depth < budget.max_depth` (quando `current_depth == budget.max_depth`, seus filhos não são visitados, sem erro);
      - arquivo regular → classifica formato (`media_type` e `format_reason`) e aplica precedência tamanho antes de extensão: se `st.st_size > budget.max_file_bytes`, não lê bytes do disco e registra `DocCatalogEntry(..., size_bytes=st.st_size, sha256=None, supported=False, reason_code='DOC_SIZE_LIMIT_EXCEEDED')`; caso contrário abre com `dir_fd` + `O_NOFOLLOW | O_NONBLOCK`, lê até `budget.max_file_bytes + 1` bytes, executa revalidação pós-leitura anti-TOCTOU (`DOC_CONCURRENT_MODIFICATION`), calcula `sha256` sobre os bytes brutos (sem decodificação UTF-8 na listagem) e registra `supported=(format_reason is None)` e `reason_code=format_reason`.
    - Erros de permissão (`EACCES`/`EPERM`) ou leitura do SO falham fechado com `UNREADABLE_DOC_CONTENT`.
    - Ordena a lista resultante por `entry.relative_path` e retorna `tuple[DocCatalogEntry, ...]`.
  - `read_project_doc(docs_root: Path | str, rel_path: str, *, line_start: int = 1, line_end: int | None = None, section: str | None = None, budget: DocBudget = DocBudget()) -> DocExcerpt`:
    - **Ordem determinística fechada de validações:**
      1. `isinstance(budget, DocBudget)` → `INVALID_DOC_BUDGET`;
      2. `validate_docs_root(docs_root)`;
      3. `segments = normalize_doc_relpath(rel_path, max_depth=budget.max_depth)`;
      4. Validação de consulta (`INVALID_DOC_QUERY`): exige `type(line_start) is int and line_start >= 1` e `line_end is None or (type(line_end) is int and line_end >= line_start)`. Quando `section is not None`, exige `type(section) is str`, ausência de `\x00` ou categorias Unicode `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')`, título normalizado não vazio de `1..256` caracteres e `line_start == 1 and line_end is None` (exclusividade mútua);
      5. Classificação por extensão: `.pdf` → `PDF_EXTRACTION_NOT_ENABLED`; fora de `.md`/`.markdown`/`.txt` → `UNSUPPORTED_DOC_FORMAT`; `section is not None` em arquivo `.txt` → `INVALID_DOC_QUERY`;
      6. Abertura segura + `fstat` + leitura + anti-TOCTOU pós-leitura;
      7. `sha256` dos bytes brutos + validação `\x00`/UTF-8/categorias proibidas + normalização para `\n` em memória;
      8. Fatiamento, truncamento e retorno de `DocExcerpt`.
    - **Regras de heading Markdown ATX e blocos cercados:**
      - Normalização de título (`_normalize_heading_text`): aplica `.strip()` nos extremos e colapsa `[ \t]+` interno para um único espaço `' '`; comparação de `section` é case-insensitive via `.casefold()`. O campo `DocExcerpt.section` grava o texto normalizado preservando a capitalização original do documento (sem `#` de abertura/fechamento).
      - Regex CommonMark ATX (via `re.fullmatch`): `\A {0,3}(#{1,6})[ \t]+(\S.*?)(?:[ \t]+#+)?[ \t]*\Z` (preserva `#` legítimos no título, como `# C#`, rejeita títulos vazios ou apenas com espaços como `#  `, e rejeita indentação com `\t`).
      - Linhas dentro de blocos de código cercados CommonMark (abertura por `^ {0,3}(`{3,}|~{3,})` — no caso de `` ` ``, sem outro `` ` `` na info string — encerrada apenas por cerca do mesmo caractere com comprimento `>=` à abertura) são ignoradas na detecção de headings tanto para localizar/encerrar `section` quanto para calcular `nearest_section`.
    - **Regras de arquivo vazio (`total_lines == 0`):**
      - Se `section is not None`: falha fechado com `DOC_SECTION_NOT_FOUND`.
      - Se `section is None`: aceita **exclusivamente** `line_start == 1 and line_end is None`, retornando `DocExcerpt(..., size_bytes=0, total_lines=0, line_start=1, line_end=0, section=None, content='', content_chars=0, truncated=False, trust_boundary=DOC_TRUST_BOUNDARY)`. Qualquer outro intervalo (`line_start > 1` ou `line_end is not None`) falha fechado com `DOC_LINE_RANGE_INVALID`.
    - **Regras de arquivo não vazio (`total_lines >= 1`):**
      - Se `section is not None`: localiza o primeiro heading ATX normalizado correspondente (por `.casefold()`), captura da linha do heading até a linha anterior ao próximo heading de nível `<=` ao encontrado (ou `total_lines`), definindo `slice_start` e `end_line`; se não encontrar, falha fechado com `DOC_SECTION_NOT_FOUND`.
      - Se `section is None`: se `line_start > total_lines` → `DOC_LINE_RANGE_INVALID`; `slice_start = line_start`; `end_line = total_lines if line_end is None else min(line_end, total_lines)` (clamp determinístico em `total_lines`). Calcula `resolved_section` como o texto normalizado do heading ATX mais próximo igual ou anterior a `slice_start` em arquivos Markdown (`None` se não houver ou se for `.txt`).
      - Monta `raw_excerpt = '\n'.join(lines[slice_start - 1 : end_line])`.
      - Se `len(raw_excerpt) <= budget.max_excerpt_chars`: `content = raw_excerpt`, `truncated = False`, `final_line_end = end_line`.
      - Se `len(raw_excerpt) > budget.max_excerpt_chars`: `content = raw_excerpt[:budget.max_excerpt_chars]`, `truncated = True`, e `final_line_end = slice_start + len((content[:-1] if content.endswith('\n') else content).split('\n')) - 1` (refletindo exatamente a última linha 1-indexed presente em `content`). `content_chars = len(content)`.
  - `read_project_docs_batch(docs_root: Path | str, queries: Sequence[DocReadQuery], *, budget: DocBudget = DocBudget()) -> DocBatchResult`:
    - Valida `isinstance(budget, DocBudget)` (`INVALID_DOC_BUDGET`).
    - Valida `isinstance(queries, Sequence) and not isinstance(queries, (str, bytes, bytearray, memoryview, Mapping))`, `len(queries) >= 1` e cada item `isinstance(q, DocReadQuery)` → `INVALID_DOC_QUERY`.
    - Valida `len(queries) <= budget.max_files_per_query` → `DOC_QUERY_LIMIT_EXCEEDED`.
    - Valida `docs_root` via `validate_docs_root(docs_root)`.
    - Verifica duplicatas pela chave normalizada `('/'.join(normalize_doc_relpath(q.rel_path, max_depth=budget.max_depth)), q.line_start, q.line_end, _normalize_heading_text(q.section).casefold() if q.section is not None else None)` → `DUPLICATE_DOC_QUERY`.
    - Executa `read_project_doc` para cada consulta, acumula `total_chars = sum(e.content_chars for e in excerpts)` e falha fechado se `total_chars > budget.max_total_chars` (`DOC_BUDGET_EXCEEDED`).

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C8-01 | `DOC-01`: leitor `docs/` em stdlib lê `.md`/`.markdown`/`.txt` sob demanda por linhas ou seção CommonMark (ignorando blocos cercados), trata arquivos vazios determinísticamente, cita caminho relativo POSIX + `sha256` dos bytes integrais + seção, impõe `DocBudget`, rejeita traversal (`..`, `\`, `/`, `:`), arquivos ocultos, `.pdf` (`PDF_EXTRACTION_NOT_ENABLED`), symlinks/TOCTOU (incluindo ocultos e pós-leitura), `ENOENT`/`ENOTDIR`/`EACCES` sem vazar `OSError` cru, NUL/UTF-8 inválido e caracteres `Cc`/`Cf`/`Cs`/`Zl`/`Zp`, emite cartão `ADR-025` (`allows_bypass is False`) e retorna `trust_boundary` imutável (`untrusted`, `is_normative=False`, `grants_permissions=False`) com `to_dict()` JSON-serializável. | `tests/test_project_docs.py` |
| C8-02 | `DOC-02` (delta T2): extração offline de PDFs sob `docs/` cita `sha256` do arquivo original e `page_start`/`page_end`, impõe limites anti-Flate-bomb e falha fechado em PDF criptografado, corrompido ou sem texto. | Delta T2 + testes offline com fixtures PDF gerados localmente |
| C8-03 | `SKILL-01` (delta T3): carregador autorizado de skills impõe allowlist fechada, SHA-256 exato, `O_NOFOLLOW`, seleção por stack/fase e marcação não confiável, unificando `grill-with-docs-udh` (`udh/discovery_flow.py`) sem ampliar privilégios nem `allowed_tool_names`. | Delta T3 + testes unitários e integração com `DiscoveryFlow` |
| C8-04 | `SKILL-02` (delta T4): incorporação com proveniência reconciliada de `security-best-practices` corrigida, validação automatizada dos exemplos (`URL` origin check contra `//evil.com`, `Path.is_relative_to` contra diretório irmão, ausência de `tools/dev.py loop`), ajustes residuais `DELTA-02`, integração controlada de `docs/`+skills no contexto do Core e persistência de achados médios sem quebrar `v1–v13`. | Delta T4 + testes de segurança e regressão completa |

## Condições para fechar o change

- Todos os incrementos T1–T4 aprovados (com deltas explícitos de contrato e arquivos permitidos aprovados antes de T2, T3 e T4) e verificados por testes complementares.
- Regressão verde: toda a suíte complementar (`341+` testes existentes + novos testes do Change 8, `0` skipped), `doctor --conformance` `READY`, `4/4` POCs fundacionais (`POC-01`–`POC-04`) `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS` em cada marco e no fechamento.
- Sincronização documental completa e resumo compacto (`<= 32 KiB`) em `openspec/changes/docs-and-authorized-skills/verification-summary.json`.
