# Change 8 — Documentos de referência (`docs/`) e carregamento autorizado de skills (`DOC-01`/`02`, `SKILL-01`/`02`)

- **Estado:** Proposto para aprovação humana (especificação e contrato fechado de T1; zero código implementado).
- **Branch:** `feat/change8-docs-and-authorized-skills`, a partir de `main` em `a24efb8` (`v0.7-change7-provision-profile-and-external-dependencies`).
- **Base normativa:** [baseline rastreado](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (Seção 0, ADR-005, ADR-009, ADR-011, ADR-013, ADR-021, ADR-025, DELTA-01, DELTA-02, DELTA-03, Seção 6) e [governança do projeto](../../project.md).

## Motivação — por que este change prioriza o backend antes de `UX-04`

Com os Changes 1–7 integrados em `main`, o núcleo transacional do backend está completo: ledger SQLite `v1–v13`, 4 imagens OCI dedicadas fixadas por digest, adaptadores `Pi` 1.2.0 e `OpenCode` 1.18.35 com `4/4` POCs `PASS`, ciclo completo `DISCOVER → PLAN → LOOP → B3.8/B3.9`, perfil `provision`, mediador somente leitura `pacotes`, CAS e consumo offline de dependências.

Por decisão de priorização para finalizar os componentes de backend antes de expandir a interface guiada (`UX-04`), o Change 8 endereça as quatro verificações explicitamente registradas como `NOT_RUN` ligadas a leitura documental de referência e orientação controlada por skills: `DOC-01`/`DOC-02` (`DELTA-01`, `docs/` no projeto) e `SKILL-01`/`SKILL-02` (`DELTA-02`/`DELTA-03`, `security-best-practices` e `grill-me-with-docs`). O objetivo é fechar a fronteira determinística de ingestão não confiável e allowlist de skills sem abrir serviços externos, sem banco vetorial/RAG e sem adicionar dependências externas ao Core.

## Decisões de recorte propostas para aprovação

1. **`DOC-01` — `docs/` como dado estritamente não confiável (`DELTA-01`, `ADR-011`, `ADR-021`):** leitura exclusivamente sob demanda dentro da raiz `docs/` autorizada, sem banco vetorial, LLM de RAG ou Obsidian. Toda recuperação cita caminho relativo POSIX, `sha256` dos bytes integrais no disco e intervalo de linhas/seção (ou páginas em T2). O conteúdo de `docs/` jamais se torna fonte normativa de requisitos (mudanças de requisito passam obrigatoriamente por aprovação no OpenSpec), não dispara abertura automática de URLs e não executa comandos ou scripts.
2. **`DOC-02` — extração offline de PDF reservada ao delta T2 (`DELTA-01`):** em T1 o leitor opera 100% em Python 3 stdlib para Markdown (`.md`, `.markdown`) e texto puro (`.txt`), reconhecendo `.pdf` explicitamente com falha fechada (`PDF_EXTRACTION_NOT_ENABLED`) até que o delta T2 especifique e aprove o extrator offline seguro (stdlib com limites anti-Flate-bomb ou worker isolado em `--network=none`, mantendo zero dependências externas no processo do Core).
3. **`SKILL-01` — catálogo único e allowlist fechada de skills (`DELTA-02`, `DELTA-03`, `ADR-005`, `ADR-009`):** o carregamento de skills no Core passa por módulo dedicado com allowlist explícita, fixação por SHA-256, abertura anti-symlink (`O_NOFOLLOW`), seleção determinística por stack/fase e marcação `untrusted` (`grants_permissions=False`, `is_approval_evidence=False`). O delta T3 unifica sob esse contrato o carregamento hoje acoplado em [`udh/discovery_flow.py`](../../../udh/discovery_flow.py) da skill adaptada `grill-with-docs-udh` (SHA-256 `0013c3849856ad8f629b9b19a9260be26583a7b715b1ba713016739fa4de7f27`), preservando inalterado o comportamento de `DISC-01` e sem ampliar `allowed_tool_names`.
4. **`SKILL-02` — proveniência reconciliada de `security-best-practices` no delta T4 (`DELTA-02`, Seção 6 do baseline):** o pacote `security-best-practices-corrigido.zip` (SHA-256 de referência `527447ff45ba8e7c1abf5fafb33f7110e8310272da0b1869a76d11f9e5005ff2` na Seção 6 do baseline) ainda não está versionado no repositório. O delta T4 reconciliará formalmente os hashes e o local de armazenamento dos arquivos incorporados, executará a bateria `SKILL-02` sobre os exemplos corrigidos (comparação de origem via `URL` contra `//evil.com`, verificação de caminhos por `Path.is_relative_to` contra diretório irmão com mesmo prefixo, ausência de `tools/dev.py loop`), especificará a integração controlada de `docs/` e skills no contexto do Core e definirá a persistência de achados de severidade média sem quebrar compatibilidade de `v1–v13`.

## Objetivo e recorte (T1–T4)

O change é dividido em quatro incrementos pequenos e verificáveis de forma independente. **Apenas T1 tem contrato e arquivos permitidos fechados nesta proposta**; T2, T3 e T4 exigem deltas explícitos de contrato e arquivos permitidos aprovados (e validados em revisão independente R2/F-02) antes da respectiva implementação:

1. **T1 — Leitor confiável de `docs/` em Python 3 stdlib (`MD`/`TXT`), proveniência SHA-256, orçamento e fronteira não confiável (`DOC-01` / `C8-01`):** módulos `udh/project_docs.py` e `tests/test_project_docs.py` (zero rede, zero Podman, zero migração SQLite), validando raiz autorizada, caminhos relativos, extensão, anti-symlink/anti-TOCTOU, decodificação segura, hash sobre bytes brutos, leitura por intervalo de linhas ou heading Markdown, orçamento individual/em lote, cartões `ADR-025` imutáveis e fronteira `trust_boundary` não confiável.
2. **T2 — Extração offline de PDF sob `docs/` com proveniência por página (`DOC-02` / `C8-02`):** delta T2 especificará e aprovará a leitura/extração offline segura de `.pdf` sob `docs/`, mantendo `sha256` integral do arquivo original, citação de intervalo `page_start`/`page_end`, limites rígidos de páginas/stream/tempo (anti-Flate-bomb) e falha fechada para PDFs criptografados, corrompidos ou puramente digitalizados sem camada de texto.
3. **T3 — Catálogo e carregador autorizado de skills sob allowlist e SHA-256 (`SKILL-01` / `C8-03`):** delta T3 especificará o catálogo versionado de skills, política de seleção por stack e fase (`DISCOVER`/`SPEC`/`PLAN`/`REVIEW`), verificação por SHA-256 + `O_NOFOLLOW` e migração do carregamento de `grill-with-docs-udh` em [`udh/discovery_flow.py`](../../../udh/discovery_flow.py) sem conceder privilégios nem alterar `allowed_tool_names`.
4. **T4 — Incorporação verificada de `security-best-practices` corrigida, integração no contexto e persistência de achados médios (`SKILL-02` / `C8-04`):** delta T4 fechará a proveniência do pacote corrigido no repositório, os testes `SKILL-02` dos exemplos corrigidos, a entrega controlada de trechos `docs/` e skills ao contexto do Core como entradas `untrusted` e a persistência de achados de severidade média preservando `v1–v13`.

### Fora de escopo e invariantes de preservação

- **Fora de escopo:** expansão da interface guiada (`UX-04`), `Judge` consultivo (`ADR-022`), `Memorix` (`ADR-027`), terceiro agente (`Codex`), validação completa `WSL2 (B1.1b)` / `Chromium/Chrome`, instalador, banco vetorial/RAG/Obsidian, busca remota/abertura automática de URLs e ampliação de `allowed_tool_names` ou egress de agentes.
- **Preservação obrigatória:** não alterar `bootstrap/slice1/`, selos `v1–v6`, AT protegidos, `udh/operator.py`, `udh/policy.py`, `udh/__main__.py`, nem os 4 manifests OCI (`runtime/image-manifest.json`, `runtime/opencode-image-manifest.json`, `runtime/artifact-image-manifest.json`, `runtime/provision-image-manifest.json`). Manter compatibilidade integral de SQLite `v1–v13`, `Run.schema_version = 4` e zero dependências externas no Core (100% Python 3 stdlib, somente arquivos `.py` sob `udh/`).

## Contrato fechado e critérios verificáveis de T1 (`C8-01` / `DOC-01`)

**Arquivos permitidos em T1:** apenas `udh/project_docs.py` e `tests/test_project_docs.py` (sem edição em `udh/domain.py`, `udh/policy.py`, `udh/store.py`, `udh/migrations.py`, `udh/service.py`, `udh/discovery_flow.py`, `udh/runtime.py`, `udh/trust_store.py` ou `runtime/*`).

### 1. Exceção estruturada (`ProjectDocsError`, `ADR-025`)

- Subclasse de `udh.domain.CoreError` (subclasse de `ValueError`), carregando:
  - `reason_code: str`
  - `category: str = 'POLICY_VIOLATION'`
  - `explanation: MappingProxyType` construído obrigatoriamente por `MappingProxyType(udh.explanations.make_explanation(category=..., reason_code=..., what_happened=..., why_it_matters=..., what_was_verified=..., safe_next_action=..., severity=...))` (usando exclusivamente os 7 parâmetros aceitos em [`udh/explanations.py`](../../../udh/explanations.py), garantindo o invariante `explanation['allows_bypass'] is False`).

### 2. Orçamento determinístico (`DocBudget`, `@dataclass(frozen=True)`)

- Campos e intervalos fechados (rejeita `bool` ou qualquer valor com `type(v) is not int` ou fora da faixa com `ProjectDocsError(..., reason_code='INVALID_DOC_BUDGET')`):
  - `max_file_bytes: int = 262144` (intervalo `1..1048576` — 256 KiB padrão, teto 1 MiB);
  - `max_excerpt_chars: int = 16384` (intervalo `1..65536`);
  - `max_total_chars: int = 32768` (intervalo `1..131072`, exigindo `max_total_chars >= max_excerpt_chars`);
  - `max_files_per_query: int = 8` (intervalo `1..32`);
  - `max_depth: int = 4` (intervalo `1..8`, número máximo de níveis de subdiretório abaixo de `docs_root`, onde arquivo direto na raiz tem profundidade `0`);
  - `max_scan_entries: int = 256` (intervalo `1..1024`, teto de entradas inspecionadas em `list_project_docs`).

### 3. Validação da raiz e do caminho relativo (`validate_docs_root`, `normalize_doc_relpath`)

- **`validate_docs_root(docs_root: Path | str) -> Path`:**
  - Exige `isinstance(docs_root, (Path, str))` (sem bytes), caminho absoluto (`Path(docs_root).is_absolute()`), existente e diretório regular; caso contrário falha fechado com `INVALID_DOCS_ROOT`.
  - Nenhum componente do caminho de `docs_root` pode ser symlink (checagem iterativa de cada prefixo via `os.lstat` + verificação em POSIX via `os.open(..., O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` e confirmação de `os.path.realpath` igual ao caminho esperado) → `DOC_SYMLINK_FORBIDDEN`.
- **`normalize_doc_relpath(rel_path: str, *, max_depth: int = 4) -> tuple[str, ...]`:**
  - Exige `type(rel_path) is str`, `1 <= len(rel_path) <= 256`, sem NUL `\x00` nem caracteres nas categorias Unicode `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` → `INVALID_DOC_PATH`.
  - Rejeita `\` (barra invertida), prefixo `/`, `:`, segmentos vazios (`//`), segmentos `.` ou `..` → `DOC_PATH_TRAVERSAL_FORBIDDEN` (quando envolver traversal/absoluto/barra invertida/unidade) ou `INVALID_DOC_PATH`.
  - Rejeita qualquer segmento iniciado por `.` (arquivos ou diretórios ocultos, ex.: `.git`, `.env`, `.hidden.md`) → `DOC_HIDDEN_PATH_FORBIDDEN`.
  - Exige número de subdiretórios `len(segments) - 1 <= max_depth` → `DOC_DEPTH_EXCEEDED`.
- **Classificação por extensão final (comparação em lowercase):**
  - `.md`, `.markdown` → `media_type = 'text/markdown'`, `supported = True`;
  - `.txt` → `media_type = 'text/plain'`, `supported = True`;
  - `.pdf` → falha fechado na leitura com `PDF_EXTRACTION_NOT_ENABLED` (reservado ao delta T2);
  - qualquer outra extensão ou arquivo sem extensão → falha fechado na leitura com `UNSUPPORTED_DOC_FORMAT`.

### 4. Abertura segura anti-symlink / anti-TOCTOU e decodificação

- **Abertura ancorada em `dir_fd` (alvo normativo POSIX Linux/WSL2):**
  - Abre `docs_root` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (quando `O_DIRECTORY` e `O_NOFOLLOW` estiverem disponíveis na plataforma) e percorre cada segmento de diretório intermediário com `os.open(seg, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=parent_fd)`.
  - Abre o arquivo alvo via `os.open(filename, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, dir_fd=parent_fd)`.
  - Quando a plataforma não dispuser de `O_NOFOLLOW`/`dir_fd`, verifica `lstat`/`S_ISLNK` sem seguir symlinks em cada segmento sem alegar equivalência anti-TOCTOU POSIX (as provas de segurança TOCTOU exigem ambiente POSIX).
  - Verifica `os.fstat(fd)`: exige `stat.S_ISREG(st.st_mode)` (`DOC_NOT_REGULAR_FILE` para FIFO/socket/dispositivo/diretório) e `st.st_size <= budget.max_file_bytes` (`DOC_SIZE_LIMIT_EXCEEDED`).
  - Lê no máximo `budget.max_file_bytes + 1` bytes; se exceder `budget.max_file_bytes` → `DOC_SIZE_LIMIT_EXCEEDED`.
  - Revalida pós-leitura em POSIX com `os.stat(filename, dir_fd=parent_fd, follow_symlinks=False)` comparando `os.path.samestat(before, after)`, `st_size` e `st_mtime_ns`; divergência → `DOC_CONCURRENT_MODIFICATION`.
- **Proveniência e sanitização textual:**
  - Calcula `sha256` sobre os **bytes brutos integrais** lidos do arquivo (antes de qualquer normalização ou recorte).
  - Rejeita bytes contendo `\x00` ou UTF-8 inválido → `UNREADABLE_DOC_CONTENT`.
  - Rejeita caracteres Unicode nas categorias `('Cc', 'Cf', 'Cs', 'Zl', 'Zp')` exceto `\n`, `\r`, `\t` → `UNREADABLE_DOC_CONTENT`.
  - Normaliza `\r\n` e `\r` isolado para `\n` apenas na visão textual recortada, preservando `sha256` dos bytes brutos no disco.

### 5. Tipos congelados, fronteira de confiança e API pública de `udh/project_docs.py`

- **Fronteira de confiança obrigatória (`DOC_TRUST_BOUNDARY`):**
  - `MappingProxyType` imutável em todo `DocExcerpt` e `DocBatchResult`:
    `{'trust_level': 'untrusted', 'source_kind': 'project_doc', 'is_normative': False, 'grants_permissions': False, 'auto_open_urls': False, 'execute_commands': False}`.
- **Dataclasses congelados (`@dataclass(frozen=True)`):**
  - `DocCatalogEntry(relative_path: str, media_type: str | None, size_bytes: int, sha256: str, supported: bool, reason_code: str | None)` + `to_dict()`.
  - `DocReadQuery(rel_path: str, line_start: int = 1, line_end: int | None = None, section: str | None = None)`.
  - `DocExcerpt(relative_path: str, media_type: str, sha256: str, size_bytes: int, total_lines: int, line_start: int, line_end: int, section: str | None, content: str, content_chars: int, truncated: bool, trust_boundary: MappingProxyType)` + `to_dict()`.
  - `DocBatchResult(excerpts: tuple[DocExcerpt, ...], total_chars: int, trust_boundary: MappingProxyType)` + `to_dict()`.
- **Funções públicas:**
  - `list_project_docs(docs_root: Path | str, *, budget: DocBudget = DocBudget()) -> tuple[DocCatalogEntry, ...]`:
    - Varre recursivamente `docs_root` em ordem lexicográfica determinística por caminho relativo POSIX, ignorando entradas ocultas? **Não — falha fechado** se encontrar symlink ou arquivo não regular dentro da árvore visível (`DOC_SYMLINK_FORBIDDEN` / `DOC_NOT_REGULAR_FILE`), falha fechado se entradas ocultas existirem? Entradas ocultas (segmento começando com `.`) são ignoradas na varredura automática (ou rejeitadas na leitura direta por `DOC_HIDDEN_PATH_FORBIDDEN`) — definir explicitamente: entradas cujo segmento comece por `.` são **ignoradas** em `list_project_docs` (desde que não sejam symlinks; se forem symlinks, ainda falham ou são ignoradas? Melhor: verificar `lstat` antes; symlink em qualquer entrada visível falha fechado com `DOC_SYMLINK_FORBIDDEN`; entradas ocultas não-symlink são ignoradas), profundidade `> budget.max_depth` é ignorada na listagem (ou recusada em leitura direta com `DOC_DEPTH_EXCEEDED`), e contagem total de entradas inspecionadas acima de `budget.max_scan_entries` falha fechado com `DOC_SCAN_LIMIT_EXCEEDED`.
    - Para cada arquivo regular legível dentro de `max_file_bytes`, calcula `sha256` sobre os bytes brutos e retorna `DocCatalogEntry` com `supported=True, reason_code=None` para `.md`/`.markdown`/`.txt`, `supported=False, reason_code='PDF_EXTRACTION_NOT_ENABLED'` para `.pdf` e `supported=False, reason_code='UNSUPPORTED_DOC_FORMAT'` para demais extensões (se arquivo regular exceder `max_file_bytes`, registra `supported=False, reason_code='DOC_SIZE_LIMIT_EXCEEDED'` e `sha256` vazio? Não — `DocCatalogEntry.sha256: str | None` quando não lido por exceder `max_file_bytes`, mantendo `size_bytes` real de `stat`, sem estourar memória!).
  - `read_project_doc(docs_root: Path | str, rel_path: str, *, line_start: int = 1, line_end: int | None = None, section: str | None = None, budget: DocBudget = DocBudget()) -> DocExcerpt`:
    - Valida consulta: se `section is not None`, `line_start` deve permanecer no padrão `1` e `line_end is None`, e o arquivo deve ser Markdown (`.md`/`.markdown`) — caso contrário `INVALID_DOC_QUERY`.
    - Para consulta por linhas: `type(line_start) is int`, `line_start >= 1`, `line_end is None or (type(line_end) is int and line_end >= line_start)` (`INVALID_DOC_QUERY`); se `line_start > total_lines` (para arquivo não vazio) → `DOC_LINE_RANGE_INVALID`.
    - Para consulta por `section`: normaliza o título de headings Markdown ATX (`^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$`), captura da linha do primeiro heading correspondente até a linha anterior ao próximo heading de nível `<=` ao encontrado (ou fim do arquivo); se não encontrar → `DOC_SECTION_NOT_FOUND`.
    - Em leitura por linhas de arquivo Markdown, preenche `section` com o heading ATX mais próximo igual ou anterior a `line_start` (`None` se não houver ou se for `.txt`).
    - Aplica `budget.max_excerpt_chars` ao texto recortado: se ultrapassar, trunca em `budget.max_excerpt_chars` caracteres e marca `truncated=True`.
  - `read_project_docs_batch(docs_root: Path | str, queries: Sequence[DocReadQuery], *, budget: DocBudget = DocBudget()) -> DocBatchResult`:
    - Exige `Sequence` (não `str`/`bytes`/`Mapping`), `1 <= len(queries) <= budget.max_files_per_query` (`DOC_QUERY_LIMIT_EXCEEDED`), sem consultas duplicadas idênticas (`DUPLICATE_DOC_QUERY`).
    - Executa `read_project_doc` para cada consulta, acumula `total_chars = sum(e.content_chars for e in excerpts)` e falha fechado se `total_chars > budget.max_total_chars` (`DOC_BUDGET_EXCEEDED`).

| ID | Comportamento observável | Evidência esperada |
|---|---|---|
| C8-01 | `DOC-01`: leitor `docs/` em stdlib lê `.md`/`.markdown`/`.txt` sob demanda por linhas ou seção, cita caminho relativo POSIX + `sha256` dos bytes integrais + seção, impõe `DocBudget` (bytes por arquivo, chars por trecho, chars totais no lote, profundidade, entradas), rejeita traversal (`..`, `\`, `/`, `:`), arquivos ocultos, `.pdf` (`PDF_EXTRACTION_NOT_ENABLED`), symlinks/TOCTOU, NUL/UTF-8 inválido e caracteres `Cc`/`Cf`/`Cs`/`Zl`/`Zp`, emite cartão `ADR-025` (`allows_bypass is False`) e retorna `trust_boundary` imutável (`untrusted`, `is_normative=False`, `grants_permissions=False`). | `tests/test_project_docs.py` |
| C8-02 | `DOC-02` (delta T2): extração offline de PDFs sob `docs/` cita `sha256` do arquivo original e `page_start`/`page_end`, impõe limites anti-Flate-bomb e falha fechado em PDF criptografado, corrompido ou sem texto. | Delta T2 + testes offline com fixtures PDF gerados localmente |
| C8-03 | `SKILL-01` (delta T3): carregador autorizado de skills impõe allowlist fechada, SHA-256 exato, `O_NOFOLLOW`, seleção por stack/fase e marcação não confiável, unificando `grill-with-docs-udh` (`udh/discovery_flow.py`) sem ampliar privilégios nem `allowed_tool_names`. | Delta T3 + testes unitários e integração com `DiscoveryFlow` |
| C8-04 | `SKILL-02` (delta T4): incorporação com proveniência reconciliada de `security-best-practices` corrigida, validação automatizada dos exemplos (`URL` origin check contra `//evil.com`, `Path.is_relative_to` contra diretório irmão, ausência de `tools/dev.py loop`), integração controlada de `docs/`+skills no contexto do Core e persistência de achados médios sem quebrar `v1–v13`. | Delta T4 + testes de segurança e regressão completa |

## Condições para fechar o change

- Todos os incrementos T1–T4 aprovados (com deltas explícitos de contrato e arquivos permitidos aprovados antes de T2, T3 e T4) e verificados por testes complementares.
- Regressão verde: toda a suíte complementar (`341+` testes existentes + novos testes do Change 8, `0` skipped), `doctor --conformance` `READY`, `4/4` POCs fundacionais (`POC-01`–`POC-04`) `PASS`, `50/50` AT selados (`v1–v6`) `PASS` e revisão independente R2/F-02 `PASS` em cada marco e no fechamento.
- Sincronização documental completa e resumo compacto (`<= 32 KiB`) em `openspec/changes/docs-and-authorized-skills/verification-summary.json`.
