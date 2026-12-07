"""Leitor confiável sob demanda para documentação de referência do projeto (DOC-01, DELTA-01)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
from types import MappingProxyType
import unicodedata

from ..core.domain import CoreError, require_sha256
from ..core.explanations import make_explanation
from .pdf_extract import PdfBudget, PdfExtractionError, extract_pdf_pages

FORBIDDEN_UNICODE_CATEGORIES = frozenset({'Cc', 'Cf', 'Cs', 'Zl', 'Zp'})
_CONTENT_ALLOWED_CONTROLS = frozenset({'\n', '\r', '\t'})
_PDF_ALLOWED_CONTROLS = frozenset({'\n', '\t'})
_PDF_FORBIDDEN_CATEGORIES = FORBIDDEN_UNICODE_CATEGORIES | {'Cs'}

DOC_TRUST_BOUNDARY = MappingProxyType({
    'trust_level': 'untrusted',
    'source_kind': 'project_doc',
    'is_normative': False,
    'grants_permissions': False,
    'auto_open_urls': False,
    'execute_commands': False,
})

SUPPORTED_DOC_MEDIA_TYPES = MappingProxyType({
    '.md': 'text/markdown',
    '.markdown': 'text/markdown',
    '.txt': 'text/plain',
    '.pdf': 'application/pdf',
})

DEFAULT_MAX_FILE_BYTES = 262144
MAX_FILE_BYTES_LIMIT = 1048576
DEFAULT_MAX_EXCERPT_CHARS = 16384
MAX_EXCERPT_CHARS_LIMIT = 65536
DEFAULT_MAX_TOTAL_CHARS = 32768
MAX_TOTAL_CHARS_LIMIT = 131072
DEFAULT_MAX_FILES_PER_QUERY = 8
MAX_FILES_PER_QUERY_LIMIT = 32
DEFAULT_MAX_DEPTH = 4
MAX_DEPTH_LIMIT = 8
DEFAULT_MAX_SCAN_ENTRIES = 256
MAX_SCAN_ENTRIES_LIMIT = 1024
MAX_REL_PATH_CHARS = 256
MAX_SECTION_CHARS = 256

_ATX_HEADING_RE = re.compile(r'\A {0,3}(#{1,6})[ \t]+(\S.*)\Z')
_FENCE_OPEN_RE = re.compile(r'\A {0,3}(`{3,}|~{3,})(.*)\Z')
_FENCE_CLOSE_RE = re.compile(r'\A {0,3}(`+|~+)[ \t]*\Z')
_COLLAPSE_WS_RE = re.compile(r'[ \t]+')

_POSIX_DIR_FD = (
    hasattr(os, 'O_DIRECTORY')
    and hasattr(os, 'O_NOFOLLOW')
    and (os.open in os.supports_dir_fd)
    and (os.stat in os.supports_dir_fd)
    and (os.listdir in os.supports_fd)
)

_SAFE_NEXT_ACTIONS = {
    'INVALID_DOC_BUDGET': 'Informe um orçamento DocBudget válido dentro dos limites documentados pelo Core.',
    'INVALID_DOCS_ROOT': 'Informe o caminho absoluto de um diretório regular existente para docs/.',
    'DOC_SYMLINK_FORBIDDEN': 'Remova links simbólicos do diretório docs/ e mantenha apenas arquivos e pastas regulares.',
    'INVALID_DOC_PATH': 'Use um caminho relativo POSIX simples (sem caracteres de controle, barras vazias ou formato inválido).',
    'DOC_PATH_TRAVERSAL_FORBIDDEN': 'Informe apenas caminhos relativos dentro da raiz docs/ sem traversal, unidade ou barra invertida.',
    'DOC_HIDDEN_PATH_FORBIDDEN': 'Arquivos ou pastas ocultos iniciados por "." não são acessíveis pelo leitor de documentação.',
    'DOC_DEPTH_EXCEEDED': 'Reduza a profundidade de subdiretórios do caminho consultado para dentro do orçamento configurado.',
    'UNSUPPORTED_DOC_FORMAT': 'Converta ou referencie um documento compatível (.md, .markdown, .txt ou .pdf).',
    'DOC_PAGE_RANGE_INVALID': 'Informe um intervalo de páginas compatível com o documento.',
    'DOC_NOT_FOUND': 'Confira a lista de documentos disponíveis em docs/ antes de solicitar a leitura.',
    'DOC_NOT_REGULAR_FILE': 'Garanta que o alvo solicitado em docs/ seja um arquivo regular e não pasta ou arquivo especial.',
    'DOC_SIZE_LIMIT_EXCEEDED': 'Reduza o tamanho do arquivo ou divida o documento para respeitar o limite configurado.',
    'DOC_CONCURRENT_MODIFICATION': 'Evite alterações concorrentes durante a leitura e repita a operação sobre o arquivo estável.',
    'UNREADABLE_DOC_CONTENT': 'Garanta que o arquivo esteja em UTF-8 válido, legível e sem bytes nulos ou controles ocultos.',
    'INVALID_DOC_QUERY': 'Selecione um intervalo de linhas, um título de seção ou um intervalo de páginas compatível com o formato.',
    'DOC_SECTION_NOT_FOUND': 'Verifique os títulos de seção existentes no documento Markdown antes de consultar por seção.',
    'DOC_LINE_RANGE_INVALID': 'Informe um intervalo de linhas inicial compatível com a quantidade de linhas do arquivo.',
    'DOC_SCAN_LIMIT_EXCEEDED': 'Reduza a quantidade de arquivos em docs/ ou ajuste o orçamento de varredura dentro do teto.',
    'DOC_QUERY_LIMIT_EXCEEDED': 'Reduza o número de consultas enviadas em um mesmo lote.',
    'DUPLICATE_DOC_QUERY': 'Remova consultas duplicadas que apontam para o mesmo arquivo e recorte no lote.',
    'DOC_BUDGET_EXCEEDED': 'Solicite trechos menores ou menos documentos por lote para caber no orçamento total de caracteres.',
}


class ProjectDocsError(CoreError):
    """Erro fail-closed do leitor confiável de documentação de referência."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str,
        explanation: Mapping[str, object],
        category: str = 'POLICY_VIOLATION',
    ):
        if category != 'POLICY_VIOLATION':
            raise CoreError('ProjectDocsError exige category="POLICY_VIOLATION".')
        if not isinstance(explanation, Mapping) or explanation.get('allows_bypass') is not False:
            raise CoreError('Invariante violado: cartão ADR-025 nunca pode permitir bypass.')
        super().__init__(message)
        self.reason_code = reason_code
        self.category = category
        self.explanation = MappingProxyType(dict(explanation))


def _raise_error(
    reason_code: str,
    what_happened: str,
    *,
    safe_next_action: str | None = None,
    severity: str = 'error',
) -> None:
    card = make_explanation(
        category='POLICY_VIOLATION',
        reason_code=reason_code,
        what_happened=what_happened,
        why_it_matters=(
            'Arquivos em docs/ são tratados como conteúdo não confiável e precisam obedecer '
            'limites de raiz, integridade, tamanho e codificação para evitar travessia, adulteração ou injeção oculta.'
        ),
        what_was_verified=f'Validação determinística do leitor de docs/ retornou código {reason_code}.',
        safe_next_action=safe_next_action or _SAFE_NEXT_ACTIONS.get(
            reason_code,
            'Ajuste o documento ou a consulta de leitura conforme as regras de docs/.',
        ),
        severity=severity,
    )
    raise ProjectDocsError(
        what_happened,
        reason_code=reason_code,
        explanation=card,
        category='POLICY_VIOLATION',
    )


def _has_forbidden_unicode(
    text: str,
    *,
    allowed_controls: frozenset[str] = frozenset(),
    forbidden_categories: frozenset[str] = FORBIDDEN_UNICODE_CATEGORIES,
) -> bool:
    for ch in text:
        if ch == '\x00':
            return True
        if ch in allowed_controls:
            continue
        if unicodedata.category(ch) in forbidden_categories:
            return True
    return False


def _normalize_heading_text(raw_title: str) -> str:
    return _COLLAPSE_WS_RE.sub(' ', raw_title.strip())


def _require_budget_int(value: object, name: str, minimum: int, maximum: int) -> None:
    if type(value) is not int or not (minimum <= value <= maximum):
        _raise_error(
            'INVALID_DOC_BUDGET',
            f'Parâmetro de orçamento "{name}" deve ser inteiro entre {minimum} e {maximum}.',
        )


@dataclass(frozen=True)
class DocBudget:
    """Orçamento determinístico para varredura e leitura sob demanda de docs/."""

    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_excerpt_chars: int = DEFAULT_MAX_EXCERPT_CHARS
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS
    max_files_per_query: int = DEFAULT_MAX_FILES_PER_QUERY
    max_depth: int = DEFAULT_MAX_DEPTH
    max_scan_entries: int = DEFAULT_MAX_SCAN_ENTRIES
    pdf_budget: PdfBudget = field(default_factory=PdfBudget)

    def __post_init__(self) -> None:
        _require_budget_int(self.max_file_bytes, 'max_file_bytes', 1, MAX_FILE_BYTES_LIMIT)
        _require_budget_int(self.max_excerpt_chars, 'max_excerpt_chars', 1, MAX_EXCERPT_CHARS_LIMIT)
        _require_budget_int(self.max_total_chars, 'max_total_chars', 1, MAX_TOTAL_CHARS_LIMIT)
        _require_budget_int(self.max_files_per_query, 'max_files_per_query', 1, MAX_FILES_PER_QUERY_LIMIT)
        _require_budget_int(self.max_depth, 'max_depth', 1, MAX_DEPTH_LIMIT)
        _require_budget_int(self.max_scan_entries, 'max_scan_entries', 1, MAX_SCAN_ENTRIES_LIMIT)
        if not isinstance(self.pdf_budget, PdfBudget):
            _raise_error('INVALID_DOC_BUDGET', 'pdf_budget deve ser uma instância de PdfBudget.')
        if self.max_total_chars < self.max_excerpt_chars:
            _raise_error(
                'INVALID_DOC_BUDGET',
                'max_total_chars não pode ser menor que max_excerpt_chars.',
            )


def _require_budget(budget: object) -> DocBudget:
    if not isinstance(budget, DocBudget):
        _raise_error('INVALID_DOC_BUDGET', 'Orçamento deve ser uma instância válida de DocBudget.')
    return budget


@dataclass(frozen=True)
class DocCatalogEntry:
    """Entrada determinística retornada por list_project_docs."""

    relative_path: str
    media_type: str | None
    size_bytes: int
    sha256: str | None
    supported: bool
    reason_code: str | None

    def __post_init__(self) -> None:
        if type(self.relative_path) is not str or not self.relative_path:
            _raise_error('INVALID_DOC_PATH', 'relative_path da entrada de catálogo é inválido.')
        if self.media_type is not None and type(self.media_type) is not str:
            _raise_error('UNSUPPORTED_DOC_FORMAT', 'media_type da entrada de catálogo é inválido.')
        if type(self.size_bytes) is not int or self.size_bytes < 0:
            _raise_error('INVALID_DOC_BUDGET', 'size_bytes da entrada de catálogo deve ser inteiro >= 0.')
        if type(self.supported) is not bool:
            _raise_error('UNSUPPORTED_DOC_FORMAT', 'supported da entrada de catálogo deve ser booleano.')
        if self.reason_code is not None and type(self.reason_code) is not str:
            _raise_error('UNSUPPORTED_DOC_FORMAT', 'reason_code da entrada de catálogo é inválido.')
        if (self.reason_code is None) != self.supported:
            _raise_error(
                'UNSUPPORTED_DOC_FORMAT',
                'Invariante violado: reason_code deve ser None se e somente se supported for True.',
            )
        if self.reason_code == 'DOC_SIZE_LIMIT_EXCEEDED':
            if self.sha256 is not None:
                _raise_error(
                    'DOC_SIZE_LIMIT_EXCEEDED',
                    'Entrada acima do limite de tamanho não deve preencher sha256.',
                )
        else:
            if type(self.sha256) is not str:
                _raise_error('UNREADABLE_DOC_CONTENT', 'sha256 obrigatório para entrada lida do catálogo.')
            try:
                require_sha256(self.sha256, 'SHA-256 do documento')
            except CoreError as exc:
                _raise_error('UNREADABLE_DOC_CONTENT', str(exc))

    def to_dict(self) -> dict[str, object]:
        return {
            'relative_path': self.relative_path,
            'media_type': self.media_type,
            'size_bytes': self.size_bytes,
            'sha256': self.sha256,
            'supported': self.supported,
            'reason_code': self.reason_code,
        }


def _validate_query_params(
    line_start: object,
    line_end: object,
    section: object,
    page_start: object,
    page_end: object,
) -> str | None:
    if type(line_start) is not int or line_start < 1:
        _raise_error('INVALID_DOC_QUERY', 'line_start deve ser um inteiro >= 1.')
    if line_end is not None and (type(line_end) is not int or line_end < line_start):
        _raise_error('INVALID_DOC_QUERY', 'line_end deve ser None ou inteiro >= line_start.')
    if page_start is not None and (type(page_start) is not int or page_start < 1):
        _raise_error('INVALID_DOC_QUERY', 'page_start deve ser None ou inteiro >= 1.')
    first_page = 1 if page_start is None else page_start
    if page_end is not None and (type(page_end) is not int or page_end < first_page):
        _raise_error('INVALID_DOC_QUERY', 'page_end deve ser None ou inteiro >= primeira página.')
    if (page_start is not None or page_end is not None) and (
        line_start != 1 or line_end is not None or section is not None
    ):
        _raise_error('INVALID_DOC_QUERY', 'Consulta por páginas é exclusiva.')
    if section is None:
        return None
    if type(section) is not str or _has_forbidden_unicode(section):
        _raise_error('INVALID_DOC_QUERY', 'section deve ser texto válido sem caracteres de controle.')
    normalized = _normalize_heading_text(section)
    if not (1 <= len(normalized) <= MAX_SECTION_CHARS):
        _raise_error(
            'INVALID_DOC_QUERY',
            f'section normalizada deve ter entre 1 e {MAX_SECTION_CHARS} caracteres.',
        )
    if line_start != 1 or line_end is not None:
        _raise_error(
            'INVALID_DOC_QUERY',
            'Consulta por section não pode ser combinada com line_start ou line_end.',
        )
    return normalized


@dataclass(frozen=True)
class DocReadQuery:
    """Consulta validada e hashável para leitura em lote de docs/."""

    rel_path: str
    line_start: int = 1
    line_end: int | None = None
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None

    def __post_init__(self) -> None:
        if type(self.rel_path) is not str or not self.rel_path:
            _raise_error('INVALID_DOC_PATH', 'rel_path da consulta deve ser string não vazia.')
        _validate_query_params(self.line_start, self.line_end, self.section, self.page_start, self.page_end)


@dataclass(frozen=True)
class DocPageSpan:
    page_number: int
    start_char: int
    end_char: int

    def __post_init__(self) -> None:
        if (
            any(type(value) is not int for value in (self.page_number, self.start_char, self.end_char))
            or self.page_number < 1
            or not 0 <= self.start_char < self.end_char
        ):
            _raise_error('DOC_PAGE_RANGE_INVALID', 'Span de página inválido.')


@dataclass(frozen=True)
class DocExcerpt:
    """Trecho lido de docs/ com proveniência SHA-256 e fronteira não confiável."""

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
    page_spans: tuple[DocPageSpan, ...] = ()

    def __post_init__(self) -> None:
        if type(self.relative_path) is not str or not self.relative_path:
            _raise_error('INVALID_DOC_PATH', 'relative_path do trecho é inválido.')
        if self.media_type not in ('text/markdown', 'text/plain', 'application/pdf'):
            _raise_error('UNSUPPORTED_DOC_FORMAT', 'media_type do trecho não é suportado.')
        try:
            require_sha256(self.sha256, 'SHA-256 do documento')
        except CoreError as exc:
            _raise_error('UNREADABLE_DOC_CONTENT', str(exc))
        if type(self.size_bytes) is not int or self.size_bytes < 0:
            _raise_error('UNREADABLE_DOC_CONTENT', 'size_bytes do trecho deve ser inteiro >= 0.')
        if self.media_type == 'application/pdf':
            self._validate_pdf()
        else:
            self._validate_lines()
            if (
                any(value is not None for value in (self.total_pages, self.page_start, self.page_end))
                or type(self.page_spans) is not tuple or self.page_spans
            ):
                _raise_error('DOC_PAGE_RANGE_INVALID', 'Metadados de página são exclusivos de PDF.')
        if type(self.content) is not str or type(self.content_chars) is not int or self.content_chars != len(self.content):
            _raise_error('UNREADABLE_DOC_CONTENT', 'content_chars deve corresponder ao tamanho de content.')
        if self.section is not None and type(self.section) is not str:
            _raise_error('INVALID_DOC_QUERY', 'section deve ser texto ou None.')
        if type(self.truncated) is not bool:
            _raise_error('INVALID_DOC_QUERY', 'truncated deve ser booleano.')
        if not isinstance(self.trust_boundary, Mapping) or dict(self.trust_boundary) != dict(DOC_TRUST_BOUNDARY):
            _raise_error('UNREADABLE_DOC_CONTENT', 'Fronteira de confiança DOC_TRUST_BOUNDARY violada.')
        object.__setattr__(self, 'trust_boundary', MappingProxyType(dict(DOC_TRUST_BOUNDARY)))

    def _validate_lines(self) -> None:
        if type(self.total_lines) is not int or self.total_lines < 0:
            _raise_error('DOC_LINE_RANGE_INVALID', 'total_lines deve ser inteiro >= 0.')
        if type(self.line_start) is not int or self.line_start < 1:
            _raise_error('DOC_LINE_RANGE_INVALID', 'line_start do trecho deve ser inteiro >= 1.')
        if type(self.line_end) is not int or self.line_end < 0:
            _raise_error('DOC_LINE_RANGE_INVALID', 'line_end do trecho deve ser inteiro >= 0.')
        if self.total_lines == 0:
            if (
                self.line_start != 1
                or self.line_end != 0
                or self.content != ''
                or self.content_chars != 0
                or self.truncated is not False
                or self.section is not None
            ):
                _raise_error('DOC_LINE_RANGE_INVALID', 'Invariante inválido para trecho de arquivo vazio.')
        else:
            if not (1 <= self.line_start <= self.line_end <= self.total_lines):
                _raise_error('DOC_LINE_RANGE_INVALID', 'Intervalo de linhas inconsistente com total_lines.')

    def _validate_pdf(self) -> None:
        if any(value is not None for value in (self.total_lines, self.line_start, self.line_end)):
            _raise_error('DOC_LINE_RANGE_INVALID', 'PDF não possui intervalo de linhas.')
        if self.section is not None:
            _raise_error('INVALID_DOC_QUERY', 'PDF não possui seletor de seção.')
        if (
            any(type(value) is not int for value in (self.page_start, self.page_end, self.total_pages))
            or not 1 <= self.page_start <= self.page_end <= self.total_pages
        ):
            _raise_error('DOC_PAGE_RANGE_INVALID', 'Intervalo de páginas do trecho inválido.')
        if type(self.content) is not str or type(self.content_chars) is not int or not (
            self.content_chars == len(self.content) >= 1
        ):
            _raise_error('UNREADABLE_DOC_CONTENT', 'O trecho de PDF deve conter texto.')
        if type(self.page_spans) is not tuple or not self.page_spans:
            _raise_error('DOC_PAGE_RANGE_INVALID', 'Trecho de PDF exige spans de página.')
        previous_end = 0
        previous_page = self.page_start - 1
        for index, span in enumerate(self.page_spans):
            if (
                type(span) is not DocPageSpan
                or not previous_page < span.page_number <= self.page_end
                or span.start_char != previous_end + (2 if index else 0)
                or span.end_char > self.content_chars
                or (index and self.content[previous_end:span.start_char] != '\n\n')
                or not self.content[span.start_char:span.end_char].strip()
            ):
                _raise_error('DOC_PAGE_RANGE_INVALID', 'Span incompatível com o trecho de PDF.')
            previous_page = span.page_number
            previous_end = span.end_char
        if (
            self.page_spans[0].page_number != self.page_start
            or previous_page != self.page_end or previous_end != self.content_chars
        ):
            _raise_error('DOC_PAGE_RANGE_INVALID', 'Spans não cobrem o intervalo de texto do trecho.')

    def to_dict(self) -> dict[str, object]:
        result = {
            'relative_path': self.relative_path,
            'media_type': self.media_type,
            'sha256': self.sha256,
            'size_bytes': self.size_bytes,
            'total_lines': self.total_lines,
            'line_start': self.line_start,
            'line_end': self.line_end,
            'section': self.section,
            'content': self.content,
            'content_chars': self.content_chars,
            'truncated': self.truncated,
            'trust_boundary': dict(self.trust_boundary),
        }
        if self.media_type == 'application/pdf':
            result.update(
                total_pages=self.total_pages, page_start=self.page_start, page_end=self.page_end,
                page_spans=[
                    {'page_number': span.page_number, 'start_char': span.start_char, 'end_char': span.end_char}
                    for span in self.page_spans
                ],
            )
        return result


@dataclass(frozen=True)
class DocBatchResult:
    """Resultado consolidado de leitura em lote dentro do orçamento total."""

    excerpts: tuple[DocExcerpt, ...]
    total_chars: int
    trust_boundary: MappingProxyType = field(default_factory=lambda: DOC_TRUST_BOUNDARY)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.excerpts, Sequence)
            or isinstance(self.excerpts, (str, bytes, bytearray, memoryview, Mapping))
        ):
            _raise_error('INVALID_DOC_QUERY', 'excerpts deve ser sequência de DocExcerpt.')
        excerpts_tuple = tuple(self.excerpts)
        if not excerpts_tuple or any(not isinstance(item, DocExcerpt) for item in excerpts_tuple):
            _raise_error('INVALID_DOC_QUERY', 'excerpts deve conter ao menos um DocExcerpt válido.')
        if type(self.total_chars) is not int or self.total_chars != sum(item.content_chars for item in excerpts_tuple):
            _raise_error('DOC_BUDGET_EXCEEDED', 'total_chars diverge da soma dos trechos.')
        if not isinstance(self.trust_boundary, Mapping) or dict(self.trust_boundary) != dict(DOC_TRUST_BOUNDARY):
            _raise_error('UNREADABLE_DOC_CONTENT', 'Fronteira de confiança DOC_TRUST_BOUNDARY violada.')
        object.__setattr__(self, 'excerpts', excerpts_tuple)
        object.__setattr__(self, 'trust_boundary', MappingProxyType(dict(DOC_TRUST_BOUNDARY)))

    def to_dict(self) -> dict[str, object]:
        return {
            'excerpts': [item.to_dict() for item in self.excerpts],
            'total_chars': self.total_chars,
            'trust_boundary': dict(self.trust_boundary),
        }


def _is_doc_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def validate_docs_root(docs_root: Path | str) -> Path:
    """Valida a raiz autorizada de docs/ em ordem determinística sem seguir symlinks."""
    if not isinstance(docs_root, (Path, str)):
        _raise_error('INVALID_DOCS_ROOT', 'Raiz docs/ deve ser um objeto Path ou string.')
    raw_str = os.fspath(docs_root)
    if not raw_str or _has_forbidden_unicode(raw_str):
        _raise_error('INVALID_DOCS_ROOT', 'Caminho da raiz docs/ é vazio ou contém caracteres proibidos.')

    raw_segments = [seg for chunk in raw_str.split('/') for seg in chunk.split('\\')]
    path = Path(raw_str)
    if not path.is_absolute():
        _raise_error('INVALID_DOCS_ROOT', 'A raiz docs/ deve ser um caminho absoluto.')
    if any(seg in ('.', '..') for seg in raw_segments) or any(part in ('.', '..') for part in path.parts):
        _raise_error('INVALID_DOCS_ROOT', 'A raiz docs/ não pode conter segmentos "." ou "..".')

    parts = path.parts
    if not parts:
        _raise_error('INVALID_DOCS_ROOT', 'Caminho da raiz docs/ inválido.')

    prefix = Path(parts[0])
    last_stat = None
    prefixes = [prefix]
    for part in parts[1:]:
        prefix = prefix / part
        prefixes.append(prefix)

    for candidate in prefixes:
        try:
            st = os.lstat(candidate)
        except OSError:
            _raise_error('INVALID_DOCS_ROOT', 'A raiz docs/ ou um de seus diretórios pais não existe ou é inacessível.')
        if _is_doc_link(st):
            _raise_error('DOC_SYMLINK_FORBIDDEN', 'Links simbólicos não são permitidos na raiz docs/ nem nos diretórios pais.')
        last_stat = st

    if last_stat is None or not stat.S_ISDIR(last_stat.st_mode):
        _raise_error('INVALID_DOCS_ROOT', 'O caminho informado para docs/ não é um diretório regular.')

    if _POSIX_DIR_FD:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico detectado na abertura da raiz docs/.')
            _raise_error('INVALID_DOCS_ROOT', 'Não foi possível abrir a raiz docs/ como diretório regular.')
        else:
            os.close(fd)
        if os.path.realpath(path) != str(path):
            _raise_error('DOC_SYMLINK_FORBIDDEN', 'A resolução real da raiz docs/ diverge do caminho esperado.')

    return path


def normalize_doc_relpath(rel_path: str, *, max_depth: int = DEFAULT_MAX_DEPTH) -> tuple[str, ...]:
    """Normaliza e valida caminho relativo sob docs/ na precedência fechada do contrato."""
    _require_budget_int(max_depth, 'max_depth', 1, MAX_DEPTH_LIMIT)
    if type(rel_path) is not str or not (1 <= len(rel_path) <= MAX_REL_PATH_CHARS) or _has_forbidden_unicode(rel_path):
        _raise_error('INVALID_DOC_PATH', 'Caminho relativo do documento é inválido ou excede o limite.')
    if '\\' in rel_path or rel_path.startswith('/') or ':' in rel_path:
        _raise_error('DOC_PATH_TRAVERSAL_FORBIDDEN', 'Caminho relativo não pode usar barra invertida, raiz absoluta ou ":".')
    segments = rel_path.split('/')
    if any(seg in ('.', '..') for seg in segments):
        _raise_error('DOC_PATH_TRAVERSAL_FORBIDDEN', 'Segmentos "." e ".." são proibidos em caminhos de docs/.')
    if any(seg == '' for seg in segments):
        _raise_error('INVALID_DOC_PATH', 'Caminho relativo não pode conter segmentos vazios ou barra final.')
    if any(seg.startswith('.') for seg in segments):
        _raise_error('DOC_HIDDEN_PATH_FORBIDDEN', 'Arquivos ou pastas ocultos iniciados por "." são proibidos em docs/.')
    if len(segments) - 1 > max_depth:
        _raise_error('DOC_DEPTH_EXCEEDED', f'Profundidade do caminho excede o limite de {max_depth} subdiretórios.')
    return tuple(segments)


def _classify_filename(filename: str) -> tuple[str | None, str | None]:
    dot_idx = filename.rfind('.')
    if dot_idx <= 0:
        return None, 'UNSUPPORTED_DOC_FORMAT'
    suffix = filename[dot_idx:].lower()
    if suffix in SUPPORTED_DOC_MEDIA_TYPES:
        return SUPPORTED_DOC_MEDIA_TYPES[suffix], None
    return None, 'UNSUPPORTED_DOC_FORMAT'


def _map_open_os_error(exc: OSError, *, is_dir_step: bool) -> None:
    if exc.errno == errno.ELOOP:
        _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico proibido encontrado durante a travessia em docs/.')
    if exc.errno == errno.ENOENT:
        _raise_error('DOC_NOT_FOUND', 'Documento ou diretório intermediário não encontrado em docs/.')
    if exc.errno == errno.ENOTDIR:
        if is_dir_step:
            _raise_error('INVALID_DOC_PATH', 'Componente intermediário do caminho em docs/ não é um diretório.')
        _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo em docs/ não é um arquivo regular.')
    if exc.errno in (errno.EISDIR, getattr(errno, 'ENXIO', -1)):
        _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo em docs/ não é um arquivo regular.')
    _raise_error('UNREADABLE_DOC_CONTENT', 'Falha de permissão ou leitura ao acessar arquivo em docs/.')


def _read_regular_from_dir_fd(parent_fd: int, filename: str, max_file_bytes: int) -> tuple[bytes, int]:
    try:
        pre_st = os.lstat(filename, dir_fd=parent_fd)
    except OSError as exc:
        _map_open_os_error(exc, is_dir_step=False)
    if stat.S_ISLNK(pre_st.st_mode):
        _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico proibido no arquivo alvo em docs/.')
    if not stat.S_ISREG(pre_st.st_mode):
        _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo em docs/ não é um arquivo regular.')
    if pre_st.st_size > max_file_bytes:
        _raise_error(
            'DOC_SIZE_LIMIT_EXCEEDED',
            f'Arquivo excede o limite de {max_file_bytes} bytes.',
        )

    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
    try:
        file_fd = os.open(filename, flags, dir_fd=parent_fd)
    except OSError as exc:
        _map_open_os_error(exc, is_dir_step=False)

    try:
        try:
            before = os.fstat(file_fd)
        except OSError as exc:
            _map_open_os_error(exc, is_dir_step=False)
        if not stat.S_ISREG(before.st_mode):
            _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo aberto em docs/ não é um arquivo regular.')
        if before.st_size > max_file_bytes:
            _raise_error(
                'DOC_SIZE_LIMIT_EXCEEDED',
                f'Arquivo excede o limite de {max_file_bytes} bytes.',
            )
        chunks: list[bytes] = []
        remaining = max_file_bytes + 1
        while remaining > 0:
            try:
                chunk = os.read(file_fd, min(65536, remaining))
            except OSError as exc:
                _map_open_os_error(exc, is_dir_step=False)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b''.join(chunks)
        if len(raw) > max_file_bytes:
            _raise_error(
                'DOC_SIZE_LIMIT_EXCEEDED',
                f'Arquivo cresceu além do limite de {max_file_bytes} bytes.',
            )
        try:
            after = os.stat(filename, dir_fd=parent_fd, follow_symlinks=False)
        except OSError:
            _raise_error('DOC_CONCURRENT_MODIFICATION', 'Documento alterado ou removido concorrentemente durante a leitura.')
        if (
            not os.path.samestat(before, after)
            or before.st_size != len(raw)
            or after.st_size != len(raw)
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ):
            _raise_error('DOC_CONCURRENT_MODIFICATION', 'Modificação concorrente detectada na validação pós-leitura.')
        return raw, before.st_size
    finally:
        os.close(file_fd)


def _read_raw_posix(root_path: Path, segments: tuple[str, ...], max_file_bytes: int) -> tuple[bytes, int]:
    with ExitStack() as stack:
        current_fd = _open_docs_root_fd(root_path, stack)

        for seg in segments[:-1]:
            try:
                next_fd = os.open(seg, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current_fd)
            except OSError as exc:
                _map_open_os_error(exc, is_dir_step=True)
            stack.callback(os.close, next_fd)
            current_fd = next_fd

        return _read_regular_from_dir_fd(current_fd, segments[-1], max_file_bytes)


def _open_docs_root_fd(root_path: Path, stack: ExitStack) -> int:
    """Abre cada componente a partir do descritor do diretório anterior."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        current_fd = os.open(root_path.anchor, flags)
        stack.callback(os.close, current_fd)
        for name in root_path.parts[1:]:
            entry = os.lstat(name, dir_fd=current_fd)
            if _is_doc_link(entry):
                _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico detectado na abertura da raiz docs/.')
            current_fd = os.open(name, flags, dir_fd=current_fd)
            stack.callback(os.close, current_fd)
            if not os.path.samestat(entry, os.fstat(current_fd)):
                _raise_error('DOC_CONCURRENT_MODIFICATION', 'Diretório alterado durante a abertura da raiz docs/.')
    except OSError as exc:
        _map_open_os_error(exc, is_dir_step=True)
    return current_fd


def _read_raw_fallback(root_path: Path, segments: tuple[str, ...], max_file_bytes: int) -> tuple[bytes, int]:
    # Em plataformas sem dir_fd/O_NOFOLLOW, valida cada segmento por lstat sem alegar atomicidade POSIX.
    current = root_path
    for seg in segments[:-1]:
        current = current / seg
        try:
            st = os.lstat(current)
        except OSError as exc:
            _map_open_os_error(exc, is_dir_step=True)
        if _is_doc_link(st):
            _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico proibido encontrado durante a travessia em docs/.')
        if not stat.S_ISDIR(st.st_mode):
            _raise_error('INVALID_DOC_PATH', 'Componente intermediário do caminho em docs/ não é um diretório.')

    target = current / segments[-1]
    try:
        pre_st = os.lstat(target)
    except OSError as exc:
        _map_open_os_error(exc, is_dir_step=False)
    if _is_doc_link(pre_st):
        _raise_error('DOC_SYMLINK_FORBIDDEN', 'Link simbólico proibido no arquivo alvo em docs/.')
    if not stat.S_ISREG(pre_st.st_mode):
        _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo em docs/ não é um arquivo regular.')
    if pre_st.st_size > max_file_bytes:
        _raise_error('DOC_SIZE_LIMIT_EXCEEDED', f'Arquivo excede o limite de {max_file_bytes} bytes.')

    try:
        with open(target, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                _raise_error('DOC_NOT_REGULAR_FILE', 'O alvo aberto em docs/ não é um arquivo regular.')
            if before.st_size > max_file_bytes:
                _raise_error('DOC_SIZE_LIMIT_EXCEEDED', f'Arquivo excede o limite de {max_file_bytes} bytes.')
            raw = stream.read(max_file_bytes + 1)
            if len(raw) > max_file_bytes:
                _raise_error('DOC_SIZE_LIMIT_EXCEEDED', f'Arquivo cresceu além do limite de {max_file_bytes} bytes.')
            try:
                after = os.lstat(target)
            except OSError:
                _raise_error('DOC_CONCURRENT_MODIFICATION', 'Documento alterado ou removido concorrentemente durante a leitura.')
            # No Windows, os.fstat e os.lstat divergem em st_ctime_ns (ChangeTime vs CreationTime);
            # por isso comparamos ctime entre pre_st e after (mesma syscall os.lstat).
            if (
                _is_doc_link(after)
                or not os.path.samestat(before, after)
                or not os.path.samestat(pre_st, after)
                or before.st_size != len(raw)
                or after.st_size != len(raw)
                or before.st_mtime_ns != after.st_mtime_ns
                or pre_st.st_mtime_ns != after.st_mtime_ns
                or pre_st.st_ctime_ns != after.st_ctime_ns
            ):
                _raise_error('DOC_CONCURRENT_MODIFICATION', 'Modificação concorrente detectada na validação pós-leitura.')
            return raw, before.st_size
    except ProjectDocsError:
        raise
    except OSError as exc:
        _map_open_os_error(exc, is_dir_step=False)
    raise AssertionError('unreachable')


def _open_and_read_raw(root_path: Path, segments: tuple[str, ...], max_file_bytes: int) -> tuple[bytes, int]:
    if _POSIX_DIR_FD:
        return _read_raw_posix(root_path, segments, max_file_bytes)
    return _read_raw_fallback(root_path, segments, max_file_bytes)


def list_project_docs(
    docs_root: Path | str,
    *,
    budget: DocBudget = DocBudget(),
) -> tuple[DocCatalogEntry, ...]:
    """Lista arquivos sob docs/ dentro do orçamento sem seguir symlinks."""
    budget = _require_budget(budget)
    root_path = validate_docs_root(docs_root)
    entries: list[DocCatalogEntry] = []
    scanned = 0

    def _scan_dir(dir_path: Path, dir_fd: int | None, rel_prefix: str, depth: int) -> None:
        nonlocal scanned
        try:
            names = sorted(os.listdir(dir_fd if dir_fd is not None else dir_path))
        except OSError:
            _raise_error('UNREADABLE_DOC_CONTENT', 'Não foi possível listar diretório sob docs/.')

        for name in names:
            scanned += 1
            if scanned > budget.max_scan_entries:
                _raise_error(
                    'DOC_SCAN_LIMIT_EXCEEDED',
                    f'Varredura em docs/ ultrapassou o teto de {budget.max_scan_entries} entradas.',
                )
            try:
                st = (
                    os.lstat(name, dir_fd=dir_fd)
                    if dir_fd is not None
                    else os.lstat(dir_path / name)
                )
            except FileNotFoundError:
                _raise_error('DOC_CONCURRENT_MODIFICATION', 'Entrada removida concorrentemente durante varredura em docs/.')
            except OSError:
                _raise_error('UNREADABLE_DOC_CONTENT', 'Falha de permissão ou leitura ao inspecionar entrada em docs/.')

            if _is_doc_link(st):
                _raise_error('DOC_SYMLINK_FORBIDDEN', f'Link simbólico proibido detectado em docs/: {name}.')
            if name.startswith('.'):
                continue

            rel_posix = f'{rel_prefix}/{name}' if rel_prefix else name
            if stat.S_ISDIR(st.st_mode):
                if depth < budget.max_depth:
                    if dir_fd is not None:
                        try:
                            sub_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                        except OSError as exc:
                            _map_open_os_error(exc, is_dir_step=True)
                        try:
                            _scan_dir(dir_path / name, sub_fd, rel_posix, depth + 1)
                        finally:
                            os.close(sub_fd)
                    else:
                        _scan_dir(dir_path / name, None, rel_posix, depth + 1)
                continue

            if not stat.S_ISREG(st.st_mode):
                _raise_error('DOC_NOT_REGULAR_FILE', f'Entrada não regular detectada em docs/: {rel_posix}.')

            media_type, format_reason = _classify_filename(name)
            if st.st_size > budget.max_file_bytes:
                entries.append(DocCatalogEntry(
                    relative_path=rel_posix,
                    media_type=media_type,
                    size_bytes=st.st_size,
                    sha256=None,
                    supported=False,
                    reason_code='DOC_SIZE_LIMIT_EXCEEDED',
                ))
                continue

            if dir_fd is not None:
                raw, size_bytes = _read_regular_from_dir_fd(dir_fd, name, budget.max_file_bytes)
            else:
                raw, size_bytes = _read_raw_fallback(root_path, tuple(rel_posix.split('/')), budget.max_file_bytes)

            digest = hashlib.sha256(raw).hexdigest()
            entries.append(DocCatalogEntry(
                relative_path=rel_posix,
                media_type=media_type,
                size_bytes=size_bytes,
                sha256=digest,
                supported=(format_reason is None),
                reason_code=format_reason,
            ))

    if _POSIX_DIR_FD:
        with ExitStack() as stack:
            root_fd = _open_docs_root_fd(root_path, stack)
            _scan_dir(root_path, root_fd, '', 0)
    else:
        _scan_dir(root_path, None, '', 0)

    entries.sort(key=lambda item: item.relative_path)
    return tuple(entries)


def _extract_markdown_headings(lines: tuple[str, ...]) -> list[tuple[int, int, str]]:
    headings: list[tuple[int, int, str]] = []
    fence_char: str | None = None
    fence_len = 0

    for idx, line in enumerate(lines, start=1):
        if fence_char is not None:
            close_match = _FENCE_CLOSE_RE.fullmatch(line)
            if close_match is not None:
                marker = close_match.group(1)
                if marker[0] == fence_char and len(marker) >= fence_len:
                    fence_char = None
                    fence_len = 0
            continue

        open_match = _FENCE_OPEN_RE.fullmatch(line)
        if open_match is not None:
            marker = open_match.group(1)
            info = open_match.group(2)
            if marker[0] == '~' or '`' not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                continue

        heading_match = _ATX_HEADING_RE.fullmatch(line)
        if heading_match is not None:
            level = len(heading_match.group(1))
            raw_title = heading_match.group(2).rstrip(' \t')
            before_closing = raw_title.rstrip('#')
            if before_closing.endswith((' ', '\t')):
                raw_title = before_closing
            title = _normalize_heading_text(raw_title)
            if title:
                headings.append((idx, level, title))

    return headings


def _validate_format_selectors(
    media_type: str, line_start: int, line_end: int | None, section: str | None,
    page_start: int | None, page_end: int | None,
) -> None:
    if section is not None and media_type != 'text/markdown':
        _raise_error('INVALID_DOC_QUERY', 'Consulta por seção é permitida apenas em arquivos Markdown.')
    if media_type == 'application/pdf':
        if line_start != 1 or line_end is not None:
            _raise_error('INVALID_DOC_QUERY', 'Consulta por linhas é permitida apenas em arquivos de texto.')
    elif page_start is not None or page_end is not None:
        _raise_error('INVALID_DOC_QUERY', 'Consulta por páginas é permitida apenas em PDF.')


def _read_pdf_excerpt(
    raw: bytes, relative_path: str, digest: str, size_bytes: int,
    page_start: int | None, page_end: int | None, budget: DocBudget,
) -> DocExcerpt:
    try:
        result = extract_pdf_pages(
            raw, page_start=1 if page_start is None else page_start,
            page_end=page_end, pdf_budget=budget.pdf_budget,
        )
    except PdfExtractionError as exc:
        raise ProjectDocsError(
            str(exc), reason_code=exc.reason_code, category=exc.category, explanation=exc.explanation,
        ) from exc

    pages = []
    for page in result.pages:
        if _has_forbidden_unicode(
            page.text, allowed_controls=_PDF_ALLOWED_CONTROLS, forbidden_categories=_PDF_FORBIDDEN_CATEGORIES,
        ):
            _raise_error('UNREADABLE_DOC_CONTENT', 'PDF contém caracteres Unicode proibidos.')
        text = page.text.strip()
        if text:
            pages.append((page.page_number, text))
    if not pages:
        _raise_error('PDF_NO_EXTRACTABLE_TEXT', 'O intervalo do PDF não contém texto extraível.')
    parts = []
    spans = []
    length = 0
    truncated = False
    for number, text in pages:
        separator_length = 2 if spans else 0
        room = budget.max_excerpt_chars - length - separator_length
        if room <= 0:
            truncated = True
            break
        if separator_length:
            parts.append('\n\n')
            length += separator_length
        fragment = text[:room]
        spans.append(DocPageSpan(number, length, length + len(fragment)))
        parts.append(fragment)
        length += len(fragment)
        if len(fragment) < len(text):
            truncated = True
            break

    return DocExcerpt(
        relative_path=relative_path, media_type='application/pdf', sha256=digest,
        size_bytes=size_bytes, total_lines=None, line_start=None, line_end=None,
        section=None, content=''.join(parts), content_chars=length, truncated=truncated,
        total_pages=result.total_pages, page_start=spans[0].page_number,
        page_end=spans[-1].page_number, page_spans=tuple(spans),
    )


def read_project_doc(
    docs_root: Path | str,
    rel_path: str,
    *,
    line_start: int = 1,
    line_end: int | None = None,
    section: str | None = None,
    page_start: int | None = None,
    page_end: int | None = None,
    budget: DocBudget = DocBudget(),
) -> DocExcerpt:
    """Lê trecho de texto ou PDF sob docs/ com hash integral e fronteira untrusted."""
    budget = _require_budget(budget)
    root_path = validate_docs_root(docs_root)
    segments = normalize_doc_relpath(rel_path, max_depth=budget.max_depth)
    rel_posix = '/'.join(segments)

    normalized_query_section = _validate_query_params(line_start, line_end, section, page_start, page_end)

    media_type, format_reason = _classify_filename(segments[-1])
    if format_reason is not None:
        _raise_error(format_reason, f'Formato do documento "{rel_posix}" não é suportado nesta etapa.')
    assert media_type is not None
    _validate_format_selectors(media_type, line_start, line_end, section, page_start, page_end)

    raw, size_bytes = _open_and_read_raw(root_path, segments, budget.max_file_bytes)
    digest = hashlib.sha256(raw).hexdigest()
    if media_type == 'application/pdf':
        return _read_pdf_excerpt(raw, rel_posix, digest, size_bytes, page_start, page_end, budget)

    if b'\x00' in raw:
        _raise_error('UNREADABLE_DOC_CONTENT', 'Documento contém byte NUL e foi recusado.')
    try:
        decoded = raw.decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        _raise_error('UNREADABLE_DOC_CONTENT', 'Documento não está em UTF-8 válido.')
    if _has_forbidden_unicode(decoded, allowed_controls=_CONTENT_ALLOWED_CONTROLS):
        _raise_error('UNREADABLE_DOC_CONTENT', 'Documento contém caractere de controle ou direção Unicode proibido.')

    text = decoded.replace('\r\n', '\n').replace('\r', '\n')
    if text == '':
        lines: tuple[str, ...] = ()
    else:
        body = text[:-1] if text.endswith('\n') else text
        lines = tuple(body.split('\n'))
    total_lines = len(lines)

    if total_lines == 0:
        if normalized_query_section is not None:
            _raise_error('DOC_SECTION_NOT_FOUND', f'Seção "{normalized_query_section}" não encontrada em documento vazio.')
        if line_start != 1 or line_end is not None:
            _raise_error('DOC_LINE_RANGE_INVALID', 'Documento vazio aceita apenas leitura padrão sem intervalo específico.')
        return DocExcerpt(
            relative_path=rel_posix,
            media_type=media_type,
            sha256=digest,
            size_bytes=size_bytes,
            total_lines=0,
            line_start=1,
            line_end=0,
            section=None,
            content='',
            content_chars=0,
            truncated=False,
            trust_boundary=DOC_TRUST_BOUNDARY,
        )

    headings = _extract_markdown_headings(lines) if media_type == 'text/markdown' else []
    if normalized_query_section is not None:
        target_fold = normalized_query_section.casefold()
        matched_idx: int | None = None
        for h_pos, h in enumerate(headings):
            if h[2].casefold() == target_fold:
                matched_idx = h_pos
                break
        if matched_idx is None:
            _raise_error('DOC_SECTION_NOT_FOUND', f'Seção "{normalized_query_section}" não encontrada em "{rel_posix}".')
        slice_start, matched_level, resolved_section = headings[matched_idx]
        end_line = total_lines
        for next_line, next_level, _ in headings[matched_idx + 1 :]:
            if next_level <= matched_level:
                end_line = next_line - 1
                break
    else:
        if line_start > total_lines:
            _raise_error(
                'DOC_LINE_RANGE_INVALID',
                f'Linha inicial excede o total de {total_lines} linha(s) do documento.',
            )
        slice_start = line_start
        end_line = total_lines if line_end is None else min(line_end, total_lines)
        resolved_section = None
        for h_line, _, h_title in headings:
            if h_line <= slice_start:
                resolved_section = h_title
            else:
                break

    raw_excerpt = '\n'.join(lines[slice_start - 1 : end_line])
    if len(raw_excerpt) <= budget.max_excerpt_chars:
        content = raw_excerpt
        truncated = False
        final_line_end = end_line
    else:
        content = raw_excerpt[: budget.max_excerpt_chars]
        truncated = True
        content_body = content[:-1] if content.endswith('\n') else content
        final_line_end = slice_start + len(content_body.split('\n')) - 1

    return DocExcerpt(
        relative_path=rel_posix,
        media_type=media_type,
        sha256=digest,
        size_bytes=size_bytes,
        total_lines=total_lines,
        line_start=slice_start,
        line_end=final_line_end,
        section=resolved_section,
        content=content,
        content_chars=len(content),
        truncated=truncated,
        trust_boundary=DOC_TRUST_BOUNDARY,
    )


def read_project_docs_batch(
    docs_root: Path | str,
    queries: Sequence[DocReadQuery],
    *,
    budget: DocBudget = DocBudget(),
) -> DocBatchResult:
    """Lê múltiplas consultas em docs/ respeitando deduplicação e teto total de caracteres."""
    budget = _require_budget(budget)
    if (
        not isinstance(queries, Sequence)
        or isinstance(queries, (str, bytes, bytearray, memoryview, Mapping))
        or len(queries) < 1
        or any(not isinstance(q, DocReadQuery) for q in queries)
    ):
        _raise_error('INVALID_DOC_QUERY', 'queries deve ser uma sequência não vazia de DocReadQuery.')
    if len(queries) > budget.max_files_per_query:
        _raise_error(
            'DOC_QUERY_LIMIT_EXCEEDED',
            f'Número de consultas ({len(queries)}) excede o limite de {budget.max_files_per_query}.',
        )

    root_path = validate_docs_root(docs_root)

    seen_keys: set[tuple[str, int, int | None, str | None, int | None, int | None]] = set()
    for q in queries:
        segments = normalize_doc_relpath(q.rel_path, max_depth=budget.max_depth)
        rel_posix = '/'.join(segments)
        media_type, _ = _classify_filename(segments[-1])
        if media_type == 'application/pdf':
            _validate_query_params(q.line_start, q.line_end, q.section, q.page_start, q.page_end)
            _validate_format_selectors(media_type, q.line_start, q.line_end, q.section, q.page_start, q.page_end)
            key = (rel_posix, 1, None, None, 1 if q.page_start is None else q.page_start, q.page_end)
        else:
            section_key = _normalize_heading_text(q.section).casefold() if q.section is not None else None
            key = (rel_posix, q.line_start, q.line_end, section_key, q.page_start, q.page_end)
        if key in seen_keys:
            _raise_error('DUPLICATE_DOC_QUERY', f'Consulta duplicada no lote para "{rel_posix}".')
        seen_keys.add(key)

    excerpts: list[DocExcerpt] = []
    total_chars = 0
    for q in queries:
        excerpt = read_project_doc(
            root_path,
            q.rel_path,
            line_start=q.line_start,
            line_end=q.line_end,
            section=q.section,
            page_start=q.page_start,
            page_end=q.page_end,
            budget=budget,
        )
        total_chars += excerpt.content_chars
        if total_chars > budget.max_total_chars:
            _raise_error(
                'DOC_BUDGET_EXCEEDED',
                f'Soma de caracteres lidos ({total_chars}) excede o orçamento total de {budget.max_total_chars}.',
            )
        excerpts.append(excerpt)

    return DocBatchResult(
        excerpts=tuple(excerpts),
        total_chars=total_chars,
        trust_boundary=DOC_TRUST_BOUNDARY,
    )
