"""Bounded, offline text extraction for the PDF subset used by project docs."""

from bisect import bisect_right
import codecs
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
import time
from types import MappingProxyType
import unicodedata
import zlib

from ..core.domain import CoreError
from ..core.explanations import make_explanation


class PdfExtractionError(CoreError):
    def __init__(
        self, message: str, *, reason_code: str, explanation: Mapping[str, object],
        category: str = 'POLICY_VIOLATION',
    ):
        if category != 'POLICY_VIOLATION' or not isinstance(explanation, Mapping) or (
            explanation.get('allows_bypass') is not False
        ):
            raise CoreError('Cartão ADR-025 de PDF exige POLICY_VIOLATION sem bypass.')
        super().__init__(message)
        self.reason_code = reason_code
        self.category = category
        self.explanation = MappingProxyType(dict(explanation))


def _fail(reason: str, message: str):
    raise PdfExtractionError(message, reason_code=reason, explanation=make_explanation(
        category='POLICY_VIOLATION', reason_code=reason, what_happened=message,
        why_it_matters='PDFs em docs/ são fontes não confiáveis.',
        what_was_verified='Validação determinística da extração offline.',
        safe_next_action='Consulte outro intervalo ou forneça um PDF compatível com o leitor.',
        severity='error',
    ))


def _invalid(message='Estrutura do PDF inválida.'):
    _fail('PDF_CORRUPT_OR_INVALID', message)


def _unsupported(message):
    _fail('PDF_UNSUPPORTED_FEATURE', message)


def _limit(name):
    _fail('PDF_EXTRACTION_LIMIT_EXCEEDED', f'O PDF excedeu o limite de {name}.')


@dataclass(frozen=True)
class PdfBudget:
    max_pages: int = 200
    max_stream_bytes: int = 1048576
    max_total_decompressed_bytes: int = 4194304
    max_compression_ratio: int = 100
    max_xref_sections: int = 16
    max_objects: int = 4096
    max_nesting_depth: int = 32
    max_operations_per_page: int = 50000
    max_total_operations: int = 200000
    max_cmap_entries: int = 65536
    max_total_text_chars: int = 1048576
    timeout_seconds: float = 2.0

    def __post_init__(self):
        for name, minimum, maximum in (
            ('max_pages', 1, 1000),
            ('max_stream_bytes', 1024, 4194304),
            ('max_total_decompressed_bytes', self.max_stream_bytes, 16777216),
            ('max_compression_ratio', 10, 500),
            ('max_xref_sections', 1, 64),
            ('max_objects', 16, 65536),
            ('max_nesting_depth', 4, 64),
            ('max_operations_per_page', 100, 200000),
            ('max_total_operations', self.max_operations_per_page, 1000000),
            ('max_cmap_entries', 256, 65536),
            ('max_total_text_chars', 1024, 4194304),
        ):
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                _fail('INVALID_DOC_BUDGET', f'Limite de PDF inválido: {name}.')
        value = self.timeout_seconds
        if type(value) not in (int, float) or not 0.05 <= value <= 10.0:
            _fail('INVALID_DOC_BUDGET', 'Prazo de PDF inválido.')
        object.__setattr__(self, 'timeout_seconds', float(value))


@dataclass(frozen=True)
class PdfPageText:
    page_number: int
    text: str


@dataclass(frozen=True)
class PdfExtractionResult:
    total_pages: int
    page_start: int
    page_end: int
    pages: tuple[PdfPageText, ...]


@dataclass(frozen=True)
class _Ref:
    number: int
    generation: int


@dataclass(frozen=True)
class _Name:
    value: bytes


class _String(bytes):
    pass


@dataclass
class _Stream:
    attributes: dict
    offset: int


_WHITE = b'\x00\t\n\f\r '
_DELIMITERS = _WHITE + b'()<>[]{}/%'
_HEX = b'0123456789abcdefABCDEF'
_INTEGER = re.compile(rb'[+-]?[0-9]{1,20}\Z')
_REAL = re.compile(rb'[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)\Z')
_HEADER = re.compile(rb'\A%PDF-(?:1\.[0-7]|2\.0)(?:\r\n|\r|\n)')
_FOOTER = re.compile(rb'(?:\A|[\r\n])startxref[\x00\t\n\f\r ]+([0-9]{1,20})[\x00\t\n\f\r ]+%%EOF[\x00\t\n\f\r ]*\Z')
_XREF_ROW = re.compile(rb'([0-9]{10}) ([0-9]{5}) ([nf])(?: \n| \r|\r\n)')
_EOL = re.compile(rb'\r\n|\r|\n')
_EOF = object()


def _int(value, minimum=0):
    if type(value) is not int or value < minimum:
        _invalid()
    return value


class _Lexer:
    def __init__(self, pdf, data, start=0, end=None, *, content=False):
        self.pdf = pdf
        self.data = data
        self.pos = start
        self.end = len(data) if end is None else end
        self.check_at = start + 4096
        self.content = content

    def _byte(self):
        if self.pos >= self.check_at:
            self.pdf.check()
            self.check_at = self.pos + 4096
        byte = self.data[self.pos]
        self.pos += 1
        return byte

    def skip(self):
        while self.pos < self.end:
            byte = self.data[self.pos]
            if byte in _WHITE:
                self._byte()
            elif byte == 37:
                while self.pos < self.end and self.data[self.pos] not in b'\r\n':
                    self._byte()
            else:
                break

    def token(self):
        self.pdf.check()
        self.skip()
        if self.pos == self.end:
            return _EOF
        if self.content:
            self.pdf.operation()
        first = self._byte()
        if first == 40:
            return self._literal()
        if first == 60 and not self.data.startswith(b'<', self.pos, self.end):
            return self._hex_string()
        if first in b'[]{}<>':
            delimiter = bytes((first,))
            if first in b'<>' and self.data.startswith(delimiter, self.pos, self.end):
                self._byte()
                return delimiter * 2
            return delimiter
        if first == 41:
            _invalid()
        start = self.pos if first == 47 else self.pos - 1
        while self.pos < self.end and self.data[self.pos] not in _DELIMITERS:
            self._byte()
        word = self.data[start:self.pos]
        if first == 47:
            return _Name(self._decode_name(word))
        if _INTEGER.fullmatch(word):
            return int(word)
        if len(word) <= 40 and _REAL.fullmatch(word):
            return float(word)
        if word in (b'true', b'false', b'null'):
            return {b'true': True, b'false': False, b'null': None}[word]
        return word

    def _decode_name(self, word):
        if b'#' not in word:
            return word
        result = bytearray()
        pos = 0
        checked = 0
        while pos < len(word):
            if pos >= checked:
                self.pdf.check()
                checked = pos + 4096
            byte = word[pos]
            pos += 1
            if byte == 35:
                pair = word[pos:pos + 2]
                if len(pair) != 2 or any(digit not in _HEX for digit in pair):
                    _invalid()
                byte = int(pair, 16)
                pos += 2
            result.append(byte)
        return bytes(result)

    def _hex_string(self):
        digits = bytearray()
        while self.pos < self.end:
            byte = self._byte()
            if byte == 62:
                if len(digits) % 2:
                    digits.append(48)
                self.pdf.check()
                decoded = bytes.fromhex(digits.decode('ascii'))
                self.pdf.check()
                return _String(decoded)
            if byte not in _WHITE:
                if byte not in _HEX:
                    _invalid()
                digits.append(byte)
        _invalid()

    def _literal(self):
        depth = 1
        decoded = bytearray()
        escapes = {110: 10, 114: 13, 116: 9, 98: 8, 102: 12}
        while self.pos < self.end:
            byte = self._byte()
            if byte == 92 and self.pos < self.end:
                byte = self._byte()
                if byte in b'\r\n':
                    if byte == 13 and self.pos < self.end and self.data[self.pos] == 10:
                        self._byte()
                    continue
                if byte in b'01234567':
                    value = byte - 48
                    for _ in range(2):
                        if self.pos == self.end or self.data[self.pos] not in b'01234567':
                            break
                        value = value * 8 + self._byte() - 48
                    byte = value & 255
                else:
                    byte = escapes.get(byte, byte)
            elif byte == 40:
                depth += 1
                self.pdf.depth(depth)
            elif byte == 41:
                depth -= 1
                if depth == 0:
                    return _String(decoded)
            decoded.append(byte)
        _invalid()

    def value(self, token, depth=0, *, references=True):
        self.pdf.depth(depth)
        if token == b'[' and type(token) is bytes:
            values = []
            while (item := self.token()) != b']' or type(item) is not bytes:
                values.append(self.value(item, depth + 1, references=references))
            return values
        if token == b'<<' and type(token) is bytes:
            values = {}
            while type(key := self.token()) is not bytes or key != b'>>':
                if not isinstance(key, _Name) or key.value in values:
                    _invalid()
                values[key.value] = self.value(self.token(), depth + 1, references=references)
            return values
        if references and type(token) is int and token >= 0:
            position = self.pos
            generation = self.token()
            if type(generation) is int and 0 <= generation <= 65535:
                marker = self.token()
                if type(marker) is bytes and marker == b'R':
                    return _Ref(token, generation)
            self.pos = position
            self.check_at = min(self.check_at, position + 4096)
        if token is None or type(token) in (int, float, bool, _Name, _String):
            return token
        _invalid()


class _Pdf:
    def __init__(self, raw, budget, clock):
        self.raw = raw
        self.budget = budget
        self.clock = clock
        self.deadline = clock() + budget.timeout_seconds
        self.entries = {}
        self.objects = {}
        self.object_streams = {}
        self.active = set()
        self.resolved_count = 0
        self.reference_prefix = 0
        self.reference_peak = 0
        self.total_bytes = 0
        self.total_ops = 0
        self.page_ops = 0
        self.total_chars = 0
        self.fonts = {}

    def check(self):
        if self.clock() > self.deadline:
            _limit('tempo de extração')

    def depth(self, depth):
        if depth > self.budget.max_nesting_depth:
            _limit('profundidade')

    def reference_depth(self, depth):
        depth += self.reference_prefix
        self.depth(depth)
        self.reference_peak = max(self.reference_peak, depth)

    def operation(self):
        self.page_ops += 1
        self.total_ops += 1
        if self.page_ops > self.budget.max_operations_per_page or self.total_ops > self.budget.max_total_operations:
            _limit('operações')

    def xref(self):
        self.check()
        footer_start = max(0, len(self.raw) - 2048)
        match = _FOOTER.search(self.raw[footer_start:])
        self.check()
        if not _HEADER.match(self.raw) or match is None:
            _invalid('Cabeçalho ou rodapé PDF inválido.')
        offset = int(match[1])
        visited = set()
        sections = []
        root = _EOF
        hybrid = False
        while offset is not None:
            self.check()
            if offset in visited or not 0 <= offset < len(self.raw):
                _invalid('Cadeia xref inválida.')
            if len(visited) >= self.budget.max_xref_sections:
                _limit('seções xref')
            visited.add(offset)
            if self.raw.startswith(b'xref', offset):
                trailer, section = self._xref_table(offset)
            else:
                _, section = self._direct_object(offset)
                if not isinstance(section, _Stream) or section.attributes.get(b'Type') != _Name(b'XRef'):
                    _invalid()
                trailer = section.attributes
            self._check_encryption(trailer)
            sections.append(section)
            hybrid |= b'XRefStm' in trailer
            if root is _EOF and b'Root' in trailer:
                root = trailer[b'Root']
            offset = _int(trailer[b'Prev']) if b'Prev' in trailer else None
        self.check()
        if hybrid:
            _unsupported('Referências cruzadas híbridas não são suportadas.')
        if not isinstance(root, _Ref):
            _invalid()
        # Check every main trailer before decoding any cross-reference stream.
        for section in sections:
            if isinstance(section, _Stream):
                self._xref_stream(section)
            elif not self.entries:
                self.entries = section
            else:
                for index, (number, entry) in enumerate(section.items()):
                    if index % 256 == 0:
                        self.check()
                    self.entries.setdefault(number, entry)
        return root

    @staticmethod
    def _check_encryption(trailer):
        if trailer.get(b'Encrypt') is not None:
            _fail('PDF_ENCRYPTED_FORBIDDEN', 'PDF criptografado recusado.')

    def _xref_table(self, offset):
        lex = _Lexer(self, self.raw, offset)
        if lex.token() != b'xref':
            _invalid()
        entries = {}
        while (first := lex.token()) != b'trailer' or type(first) is not bytes:
            first = _int(first)
            count = _int(lex.token())
            while lex.pos < lex.end and lex.data[lex.pos] in b' \t':
                lex._byte()
            newline = _EOL.match(lex.data, lex.pos)
            if newline is None:
                _invalid()
            lex.pos = newline.end()
            if count > (lex.end - lex.pos) // 20:
                _invalid()
            for index in range(count):
                if index % 256 == 0:
                    self.check()
                row = _XREF_ROW.match(self.raw, lex.pos)
                if row is None:
                    _invalid()
                number = first + index
                if number in entries:
                    _invalid()
                entries[number] = (1 if row[3] == b'n' else 0, int(row[1]), int(row[2]))
                lex.pos = row.end()
        trailer = lex.value(lex.token())
        if not isinstance(trailer, dict):
            _invalid()
        return trailer, entries

    def _xref_stream(self, stream):
        d = stream.attributes
        size = _int(d.get(b'Size'), 1)
        widths = d.get(b'W')
        if not isinstance(widths, list) or len(widths) != 3:
            _invalid()
        width = sum(_int(item) for item in widths)
        if not 1 <= width <= 16:
            _invalid()
        intervals = d.get(b'Index', [0, size])
        if not isinstance(intervals, list) or not intervals or len(intervals) % 2:
            _invalid()
        data = self.stream_data(stream, direct_length=True)
        count_total = 0
        last = 0
        for index in range(0, len(intervals), 2):
            if index % 256 == 0:
                self.check()
            first, count = _int(intervals[index]), _int(intervals[index + 1])
            if first < last or first + count > size:
                _invalid()
            last = first + count
            count_total += count
        if count_total * width != len(data):
            _invalid()
        cursor = 0
        for index in range(0, len(intervals), 2):
            if index % 256 == 0:
                self.check()
            first, count = intervals[index:index + 2]
            for number in range(first, first + count):
                if (number - first) % 256 == 0:
                    self.check()
                fields = [1, 0, 0]
                for field, size_bytes in enumerate(widths):
                    if size_bytes:
                        fields[field] = int.from_bytes(data[cursor:cursor + size_bytes], 'big')
                        cursor += size_bytes
                if fields[0] not in (0, 1, 2):
                    _invalid()
                self.entries.setdefault(number, tuple(fields))

    def _direct_object(self, offset):
        self.check()
        if not 0 <= offset < len(self.raw) or self.raw[offset] not in b'0123456789':
            _invalid()
        lex = _Lexer(self, self.raw, offset)
        ref = _Ref(_int(lex.token(), 1), _int(lex.token()))
        marker = lex.token()
        if ref.generation > 65535 or type(marker) is not bytes or marker != b'obj':
            _invalid()
        value = lex.value(lex.token())
        marker = lex.token()
        if type(marker) is bytes and marker == b'stream' and isinstance(value, dict):
            match = _EOL.match(self.raw, lex.pos)
            if match is None:
                _invalid()
            return ref, _Stream(value, match.end())
        if type(marker) is not bytes or marker != b'endobj':
            _invalid()
        return ref, value

    def resolve(self, value):
        chain = []
        try:
            while isinstance(value, _Ref):
                self.check()
                if value in self.active:
                    _invalid('Ciclo de referências no PDF.')
                self.reference_depth(len(self.active) + 1)
                cached = value in self.objects
                if not cached:
                    self.resolved_count += 1
                    if self.resolved_count > self.budget.max_objects:
                        _limit('objetos indiretos')
                self.active.add(value)
                chain.append(value)
                kind, first, second = self.entries.get(value.number, (0, 0, 0))
                packed = None
                if kind == 2 and value.generation == 0:
                    packed = self._object_stream(_Ref(first, 0))
                if not cached:
                    self.objects[value] = self._read_object(value, kind, first, second, packed)
                value = self.objects[value]
            self.check()
            return value
        finally:
            for ref in chain:
                self.active.remove(ref)

    def _read_object(self, value, kind, first, second, packed):
        if kind == 1 and second == value.generation:
            ref, obj = self._direct_object(first)
            if ref != value:
                _invalid()
            return obj
        if packed is None:
            _invalid('Referência indireta ausente ou inválida.')
        data, pairs, first_object = packed
        if second >= len(pairs) or pairs[second][0] != value.number:
            _invalid()
        start = first_object + pairs[second][1]
        end = first_object + pairs[second + 1][1] if second + 1 < len(pairs) else len(data)
        lex = _Lexer(self, data, start, end)
        obj = lex.value(lex.token())
        if lex.token() is not _EOF:
            _invalid()
        return obj

    def _object_stream(self, ref):
        chain = set()
        current = ref
        while current is not None:
            self.check()
            if current in chain:
                _invalid('Ciclo em /Extends.')
            chain.add(current)
            self.reference_depth(len(self.active) + len(chain))
            if current in self.active:
                _invalid('Ciclo de referências no PDF.')
            extends_prefix = len(chain) - 1
            if current not in self.object_streams:
                self.object_streams[current] = self._read_object_stream(current, extends_prefix)
            _, current, reference_depth = self.object_streams[current]
            self.reference_depth(len(self.active) + extends_prefix + reference_depth)
        return self.object_streams[ref][0]

    def _read_object_stream(self, ref, extends_prefix):
        # Reapply the depth used by stream metadata when reusing decoded bytes.
        outer_prefix = self.reference_prefix
        outer_peak = self.reference_peak
        self.reference_prefix += extends_prefix
        base_depth = len(self.active) + self.reference_prefix
        self.reference_peak = base_depth
        try:
            data, parent = self._decode_object_stream(ref)
            return data, parent, self.reference_peak - base_depth
        finally:
            self.reference_prefix = outer_prefix
            self.reference_peak = max(outer_peak, self.reference_peak)

    def _decode_object_stream(self, ref):
        kind, _, generation = self.entries.get(ref.number, (0, 0, 0))
        if kind != 1 or ref.generation != generation:
            _invalid()
        stream = self.resolve(ref)
        if not isinstance(stream, _Stream) or stream.attributes.get(b'Type') != _Name(b'ObjStm'):
            _invalid()
        # The stream remains part of the chain while resolving its attributes.
        self.active.add(ref)
        try:
            return self._parse_object_stream(stream)
        finally:
            self.active.remove(ref)

    def _parse_object_stream(self, stream):
        first = _int(self.resolve(stream.attributes.get(b'First')))
        count = _int(self.resolve(stream.attributes.get(b'N')), 1)
        data = self.stream_data(stream)
        if first >= len(data) or count > (first + 1) // 4:
            _invalid()
        lex = _Lexer(self, data, end=first)
        pairs = []
        numbers = set()
        for _ in range(count):
            number = _int(lex.token(), 1)
            offset = _int(lex.token())
            if number in numbers or offset + first >= len(data) or (pairs and offset <= pairs[-1][1]):
                _invalid()
            numbers.add(number)
            pairs.append((number, offset))
        if lex.token() is not _EOF:
            _invalid()
        parent = stream.attributes.get(b'Extends')
        if parent is not None and not isinstance(parent, _Ref):
            _invalid('Referência inválida em /Extends.')
        return (data, pairs, first), parent

    def stream_data(self, stream, *, direct_length=False):
        self.check()
        attrs = stream.attributes
        length = attrs.get(b'Length')
        length = _int(length if direct_length else self.resolve(length))
        start = stream.offset
        end = start + length
        newline = _EOL.match(self.raw, end) if end < len(self.raw) else None
        if newline is None or not self.raw.startswith(b'endstream', newline.end()):
            _invalid('O comprimento do stream não coincide com endstream.')
        lex = _Lexer(self, self.raw, newline.end())
        stream_end, object_end = lex.token(), lex.token()
        if type(stream_end) is not bytes or stream_end != b'endstream' or (
            type(object_end) is not bytes or object_end != b'endobj'
        ):
            _invalid()
        resolve = (lambda value: value) if direct_length else self.resolve
        filter_value = resolve(attrs.get(b'Filter'))
        params = resolve(attrs.get(b'DecodeParms'))
        if b'Filter' not in attrs:
            if params is not None:
                _unsupported('Parâmetros de filtro sem filtro.')
            self._debit_bytes(length, 0)
            result = self.raw[start:end]
        else:
            if isinstance(filter_value, list) and len(filter_value) == 1:
                filter_value = resolve(filter_value[0])
                if isinstance(params, list) and len(params) == 1:
                    params = resolve(params[0])
            if filter_value != _Name(b'FlateDecode'):
                _unsupported('Filtro PDF não suportado.')
            result = self._inflate(start, end)
            result = self._predict(result, params, resolve)
        self.check()
        return result

    def _debit_bytes(self, amount, stream_total, compressed=None):
        size = stream_total + amount
        self.total_bytes += amount
        if size > self.budget.max_stream_bytes or self.total_bytes > self.budget.max_total_decompressed_bytes:
            _limit('bytes descomprimidos')
        if compressed is not None and size > 65536 and size > compressed * self.budget.max_compression_ratio:
            _limit('razão de compressão')

    def _inflate(self, start, end):
        decoder = zlib.decompressobj()
        cursor = start
        data = bytearray()
        pending = b''
        while not decoder.eof:
            self.check()
            if not pending and cursor < end:
                pending = self.raw[cursor:min(cursor + 4096, end)]
                cursor += len(pending)
            maximum = min(
                4096, self.budget.max_stream_bytes - len(data) + 1,
                self.budget.max_total_decompressed_bytes - self.total_bytes + 1,
            )
            try:
                block = decoder.decompress(pending, maximum)
            except zlib.error:
                _invalid('Stream Flate inválido.')
            self.check()
            self._debit_bytes(len(block), len(data), end - start)
            data.extend(block)
            pending = decoder.unconsumed_tail
            if not decoder.eof and cursor == end and not pending and not block:
                _invalid('Stream Flate incompleto.')
        if decoder.unused_data or pending or cursor != end:
            _invalid('Dados adicionais após o fim do stream Flate.')
        return bytes(data)

    def _predict(self, data, params, resolve):
        if params is None:
            return data
        if not isinstance(params, dict):
            _unsupported('DecodeParms inválido.')
        predictor = resolve(params.get(b'Predictor', 1))
        if type(predictor) is int and predictor == 1:
            return data
        bits = resolve(params.get(b'BitsPerComponent', 8))
        colors = resolve(params.get(b'Colors', 1))
        columns = resolve(params.get(b'Columns', 1))
        if (type(predictor) is not int or not 10 <= predictor <= 15
                or type(bits) is not int or bits != 8 or type(colors) is not int or not 1 <= colors <= 4
                or type(columns) is not int or columns < 1):
            _unsupported('Preditor de stream PDF não suportado.')
        width = colors * columns
        if len(data) % (width + 1):
            _invalid('Linhas incompletas no preditor PNG.')
        result = bytearray()
        for row_start in range(0, len(data), width + 1):
            self.check()
            mode = data[row_start]
            if mode > 4:
                _invalid('Filtro de linha PNG inválido.')
            for column in range(width):
                if column % 4096 == 0:
                    self.check()
                position = len(result)
                left = result[position - colors] if column >= colors else 0
                up = result[position - width] if position >= width else 0
                diagonal = result[position - width - colors] if position >= width and column >= colors else 0
                if mode == 4:
                    prediction = _paeth(left, up, diagonal)
                else:
                    prediction = (0, left, up, (left + up) // 2)[mode]
                result.append((data[row_start + 1 + column] + prediction) & 255)
        self.check()
        return bytes(result)

    def pages(self, root):
        catalog = self.resolve(root)
        if not isinstance(catalog, dict) or catalog.get(b'Type') != _Name(b'Catalog'):
            _invalid()
        stack = [(catalog.get(b'Pages'), None, 1)]
        seen = set()
        pages = []
        while stack:
            self.check()
            ref, resources, depth = stack.pop()
            self.depth(depth)
            if not isinstance(ref, _Ref) or ref in seen:
                _invalid('Referência inválida ou ciclo na árvore de páginas.')
            seen.add(ref)
            node = self.resolve(ref)
            if not isinstance(node, dict):
                _invalid()
            resources = node.get(b'Resources', resources)
            if node.get(b'Type') == _Name(b'Page') and depth > 1:
                pages.append((node, resources))
                if len(pages) > self.budget.max_pages:
                    _limit('páginas')
            elif node.get(b'Type') == _Name(b'Pages'):
                kids = self.resolve(node.get(b'Kids'))
                if not isinstance(kids, list):
                    _invalid()
                for index, child in enumerate(reversed(kids)):
                    if index % 256 == 0:
                        self.check()
                    stack.append((child, resources, depth + 1))
            else:
                _invalid()
        self.check()
        if not pages:
            _invalid('PDF sem páginas.')
        return pages

    def dictionary(self, value):
        value = self.resolve(value)
        if not isinstance(value, dict):
            _invalid()
        return value


def _paeth(left, up, diagonal):
    estimate = left + up - diagonal
    return min((left, up, diagonal), key=lambda value: abs(estimate - value))

# PDF 1.7, Annex D. These encodings have unassigned positions.
_STANDARD_HIGH = {
    161: '¡', 162: '¢', 163: '£', 164: '⁄', 165: '¥', 166: 'ƒ', 167: '§', 168: '¤',
    169: "'", 170: '“', 171: '«', 172: '‹', 173: '›', 174: 'ﬁ', 175: 'ﬂ',
    177: '–', 178: '†', 179: '‡', 180: '·', 182: '¶', 183: '•', 184: '‚',
    185: '„', 186: '”', 187: '»', 188: '…', 189: '‰', 191: '¿', 193: '\u0060',
    194: '´', 195: 'ˆ', 196: '˜', 197: '¯', 198: '˘', 199: '˙', 200: '¨',
    202: '˚', 203: '¸', 205: '˝', 206: '˛', 207: 'ˇ', 208: '—', 225: 'Æ',
    227: 'ª', 232: 'Ł', 233: 'Ø', 234: 'Œ', 235: 'º', 241: 'æ', 245: 'ı',
    248: 'ł', 249: 'ø', 250: 'œ', 251: 'ß',
}
_PDFDOC_LOW = '˘ˇˆ˙˝˛˚˜'
_PDFDOC_HIGH = '•†‡…—–ƒ⁄‹›−‰„“”‘’‚™ﬁﬂŁŒŠŸŽıłœšž'
_ENCODINGS = {b'StandardEncoding', b'PDFDocEncoding', b'MacRomanEncoding', b'WinAnsiEncoding'}
_BASE_FONTS = {
    family + suffix
    for family, suffixes in (
        (b'Helvetica', (b'', b'-Bold', b'-Oblique', b'-BoldOblique')),
        (b'Times', (b'-Roman', b'-Bold', b'-Italic', b'-BoldItalic')),
        (b'Courier', (b'', b'-Bold', b'-Oblique', b'-BoldOblique')),
    )
    for suffix in suffixes
}
_GLYPHS = {
    b'space': ' ', b'nbspace': '\xa0', b'exclam': '!', b'quotedbl': '"', b'numbersign': '#',
    b'dollar': '$', b'percent': '%', b'ampersand': '&', b'quotesingle': "'", b'parenleft': '(',
    b'parenright': ')', b'asterisk': '*', b'plus': '+', b'comma': ',', b'hyphen': '-',
    b'period': '.', b'slash': '/', b'colon': ':', b'semicolon': ';', b'less': '<',
    b'equal': '=', b'greater': '>', b'question': '?', b'at': '@', b'bracketleft': '[',
    b'backslash': '\\', b'bracketright': ']', b'asciicircum': '^', b'underscore': '_',
    b'grave': '\u0060', b'braceleft': '{', b'bar': '|', b'braceright': '}', b'asciitilde': '~',
    b'quoteleft': '‘', b'quoteright': '’', b'quotedblleft': '“', b'quotedblright': '”',
    b'quotesinglbase': '‚', b'quotedblbase': '„', b'endash': '–', b'emdash': '—',
    b'ellipsis': '…', b'bullet': '•', b'Euro': '€', b'fi': 'ﬁ', b'fl': 'ﬂ',
    b'AE': 'Æ', b'ae': 'æ', b'OE': 'Œ', b'oe': 'œ', b'germandbls': 'ß',
    b'Oslash': 'Ø', b'oslash': 'ø', b'Lslash': 'Ł', b'lslash': 'ł', b'dotlessi': 'ı',
    b'copyright': '©', b'registered': '®', b'trademark': '™', b'ordfeminine': 'ª',
    b'ordmasculine': 'º', b'exclamdown': '¡', b'questiondown': '¿', b'degree': '°',
    b'section': '§', b'paragraph': '¶', b'currency': '¤', b'cent': '¢', b'sterling': '£',
    b'yen': '¥', b'florin': 'ƒ', b'mu': 'µ', b'multiply': '×', b'divide': '÷',
    b'minus': '−', b'plusminus': '±', b'middot': '·', b'periodcentered': '·',
    b'guillemotleft': '«', b'guillemotright': '»', b'guilsinglleft': '‹', b'guilsinglright': '›',
    b'dagger': '†', b'daggerdbl': '‡', b'perthousand': '‰', b'fraction': '⁄',
}
_GLYPHS.update(zip(b'zero one two three four five six seven eight nine'.split(), '0123456789'))
_ACCENTS = {
    b'grave': '\u0300', b'acute': '\u0301', b'circumflex': '\u0302', b'tilde': '\u0303',
    b'macron': '\u0304', b'breve': '\u0306', b'dotaccent': '\u0307', b'dieresis': '\u0308',
    b'ring': '\u030a', b'hungarumlaut': '\u030b', b'caron': '\u030c', b'cedilla': '\u0327',
    b'ogonek': '\u0328',
}
_UNICODE_GLYPH = re.compile(rb'(?:uni([0-9A-Fa-f]{4})|u([0-9A-Fa-f]{4,6}))\Z')


def _glyph(name):
    if name in _GLYPHS:
        return _GLYPHS[name]
    if name[:1].isalpha():
        if len(name) == 1:
            return name.decode('ascii')
        accent = _ACCENTS.get(name[1:])
        if accent is not None:
            char = unicodedata.normalize('NFC', name[:1].decode('ascii') + accent)
            if len(char) == 1:
                return char
    match = _UNICODE_GLYPH.fullmatch(name)
    if match:
        point = int(match[1] or match[2], 16)
        if point <= 0x10ffff:
            return chr(point)
    return None


def _encoding_char(encoding, code):
    if encoding == b'StandardEncoding':
        if code == 39:
            return '’'
        if code == 96:
            return '‘'
        return chr(code) if 32 <= code <= 126 else _STANDARD_HIGH.get(code)
    if encoding == b'PDFDocEncoding':
        if 24 <= code <= 31:
            return _PDFDOC_LOW[code - 24]
        if 128 <= code <= 158:
            return _PDFDOC_HIGH[code - 128]
        if code == 160:
            return '€'
        return None if code in (127, 159, 173) else chr(code)
    if encoding == b'MacRomanEncoding':
        # The PDF encoding table does not assign all of the platform codec's slots.
        if code in (127, 173, 176, 178, 179, 182, 183, 184, 185, 186, 189, 195, 197, 198, 215, 240):
            return None
        if code == 219:
            return '¤'
        return bytes((code,)).decode('mac_roman')
    if code in (127, 129, 141, 143, 144, 157):
        return '•'
    if code == 160:
        return ' '
    if code == 173:
        return '-'
    return bytes((code,)).decode('cp1252')


def _cmap(pdf, data):
    lex = _Lexer(pdf, data)
    mapping = {}
    spaces = {}
    space_count = 0
    previous = None
    while (token := lex.token()) is not _EOF:
        if type(token) is not bytes:
            previous = token
            continue
        if token in (b'usecmap', b'begincidchar', b'begincidrange', b'beginnotdefchar', b'beginnotdefrange'):
            _unsupported('Operador CMap não suportado.')
        if token not in (b'begincodespacerange', b'beginbfchar', b'beginbfrange'):
            previous = token
            continue
        count = _int(previous)
        if count > pdf.budget.max_cmap_entries:
            _limit('entradas do CMap')
        for _ in range(count):
            start = _cmap_code(lex.token())
            if token == b'beginbfchar':
                end = start
            else:
                end = _cmap_code(lex.token())
                if len(start) != len(end) or start > end:
                    _invalid('Intervalo CMap inválido.')
            left, right = int.from_bytes(start, 'big'), int.from_bytes(end, 'big')
            if token == b'begincodespacerange':
                space_count += 1
                if space_count > pdf.budget.max_cmap_entries:
                    _limit('espaços de códigos do CMap')
                spaces.setdefault(len(start), []).append((left, right))
                continue
            if right - left + 1 > pdf.budget.max_cmap_entries - len(mapping):
                _limit('entradas do CMap')
            target = lex.token()
            array = type(target) is bytes and target == b'[' and token == b'beginbfrange'
            if not array and (not isinstance(target, _String) or not target or len(target) % 2):
                _invalid('Destino CMap inválido.')
            if not array:
                # Only the low-order bytes can change over a bounded source range.
                prefix, suffix = target[:-4], target[-4:]
                base = int.from_bytes(suffix, 'big')
                if base + right - left >= 256 ** len(suffix):
                    _invalid('Destino CMap excede a largura declarada.')
            for offset in range(right - left + 1):
                pdf.check()
                code = (left + offset).to_bytes(len(start), 'big')
                if code in mapping:
                    _invalid('Código duplicado no CMap.')
                if array:
                    entry = lex.token()
                    if not isinstance(entry, _String) or not entry or len(entry) % 2:
                        _invalid('Destino CMap inválido.')
                    mapping[code] = entry
                else:
                    # A scalar range shares its prefix without expanding strings in memory.
                    mapping[code] = (prefix, base + offset, len(suffix))
            if array:
                marker = lex.token()
                if type(marker) is not bytes or marker != b']':
                    _invalid('Comprimento do array CMap inválido.')
        closing = lex.token()
        if type(closing) is not bytes or closing != b'end' + token[5:]:
            _invalid('Seção CMap incompleta.')
        previous = None
    pdf.check()
    if not mapping or not spaces:
        _unsupported('CMap sem espaços de código ou mapeamento Unicode.')
    for intervals in spaces.values():
        pdf.check()
        intervals.sort()
        previous_end = -1
        for index, (left, right) in enumerate(intervals):
            if index % 256 == 0:
                pdf.check()
            if left <= previous_end:
                _invalid('Espaços de códigos CMap sobrepostos.')
            previous_end = right
    return mapping, tuple(sorted(spaces.items()))


def _cmap_code(token):
    if not isinstance(token, _String) or not 1 <= len(token) <= 4:
        _invalid('Código CMap inválido.')
    return token


class _Font:
    def __init__(self, pdf, value):
        self.cmap = None
        self.differences = {}
        font = pdf.dictionary(value)
        if b'ToUnicode' in font:
            stream = pdf.resolve(font[b'ToUnicode'])
            if not isinstance(stream, _Stream):
                _invalid()
            self.cmap = _cmap(pdf, pdf.stream_data(stream))
            return
        if font.get(b'Subtype') not in (_Name(b'Type1'), _Name(b'MMType1'), _Name(b'TrueType'), _Name(b'Type3')):
            _unsupported('A fonte precisa de um CMap Unicode suportado.')
        encoding = pdf.resolve(font.get(b'Encoding'))
        if isinstance(encoding, dict):
            differences = pdf.resolve(encoding.get(b'Differences', []))
            if not isinstance(differences, list):
                _unsupported('Differences da fonte inválido.')
            code = None
            for item in differences:
                pdf.check()
                if type(item) is int and 0 <= item <= 255:
                    code = item
                elif isinstance(item, _Name) and code is not None and code <= 255:
                    self.differences[code] = _glyph(item.value)
                    code += 1
                else:
                    _unsupported('Differences da fonte inválido.')
            encoding = pdf.resolve(encoding.get(b'BaseEncoding'))
        elif b'Encoding' not in font and (
            font.get(b'Subtype') == _Name(b'Type1')
            and isinstance(font.get(b'BaseFont'), _Name) and font[b'BaseFont'].value in _BASE_FONTS
        ):
            descriptor = pdf.dictionary(font[b'FontDescriptor']) if b'FontDescriptor' in font else {}
            if not any(key in descriptor for key in (b'FontFile', b'FontFile2', b'FontFile3')):
                encoding = _Name(b'StandardEncoding')
        if not isinstance(encoding, _Name) or encoding.value not in _ENCODINGS:
            _unsupported('Encoding de fonte não suportado.')
        self.encoding = encoding.value

    def emit(self, raw, writer):
        if self.cmap is None:
            for code in raw:
                char = self.differences[code] if code in self.differences else _encoding_char(self.encoding, code)
                if char is None:
                    _unsupported('Glifo sem mapeamento Unicode.')
                writer.emit(char)
            return
        mapping, spaces = self.cmap
        position = 0
        while position < len(raw):
            writer.pdf.check()
            matches = []
            for width, intervals in spaces:
                code = raw[position:position + width]
                if len(code) == width:
                    point = int.from_bytes(code, 'big')
                    index = bisect_right(intervals, (point, 0xffffffff)) - 1
                    if index >= 0 and point <= intervals[index][1]:
                        matches.append(code)
            if len(matches) != 1 or matches[0] not in mapping:
                _unsupported('Código sem mapeamento no CMap.')
            code = matches[0]
            encoded = mapping[code]
            if isinstance(encoded, tuple):
                prefix, value, size = encoded
                segments = (prefix, value.to_bytes(size, 'big'))
            else:
                segments = (encoded,)
            # Incremental decoding also handles surrogate pairs split across chunks.
            decoder = codecs.getincrementaldecoder('utf-16-be')()
            try:
                for segment in segments:
                    start = 0
                    while start < len(segment):
                        writer.pdf.check()
                        remaining = writer.pdf.budget.max_total_text_chars - writer.pdf.total_chars
                        end = min(len(segment), start + min(1024, 2 * (remaining + 1)))
                        writer.emit(decoder.decode(segment[start:end]))
                        start = end
                writer.emit(decoder.decode(b'', final=True))
            except UnicodeDecodeError:
                _unsupported('Destino Unicode inválido no CMap.')
            position += len(code)


class _Text:
    def __init__(self, pdf):
        self.pdf = pdf
        self.fragments = []
        self.last = ''

    def emit(self, text):
        self.pdf.check()
        if not text:
            return
        self.pdf.total_chars += len(text)
        if self.pdf.total_chars > self.pdf.budget.max_total_text_chars:
            _limit('caracteres de texto')
        self.fragments.append(text)
        self.last = text[-1]

    def space(self):
        if self.last and not self.last.isspace():
            self.emit(' ')

    def finish(self):
        self.pdf.check()
        text = ''.join(self.fragments).replace('\r\n', '\n').replace('\r', '\n')
        self.pdf.check()
        for index, char in enumerate(text):
            if index % 4096 == 0:
                self.pdf.check()
            if char not in '\n\t' and unicodedata.category(char) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp'):
                _fail('UNREADABLE_DOC_CONTENT', 'PDF contém caracteres Unicode proibidos.')
        result = text.strip('\n')
        self.pdf.check()
        return result


def _require_operands(args, types):
    if len(args) != len(types):
        _invalid('Operandos de texto inválidos.')
    for value, permitted in zip(args, types):
        if type(value) not in permitted:
            _invalid('Operandos de texto inválidos.')


_NUMBER = (int, float)
_NAME = (_Name,)
_STRING = (_String,)


class _PageReader:
    def __init__(self, pdf, resources):
        self.pdf = pdf
        self.resources = resources
        self.writer = _Text(pdf)
        self.active_forms = set()

    def read(self, contents):
        self.pdf.check()
        self.pdf.page_ops = 0
        if contents is None:
            return ''
        contents = self.pdf.resolve(contents)
        streams = contents if isinstance(contents, list) else [contents]
        data = []
        for item in streams:
            self.pdf.check()
            stream = self.pdf.resolve(item)
            if not isinstance(stream, _Stream):
                _invalid()
            data.append(self.pdf.stream_data(stream))
        self.pdf.check()
        self.interpret(b'\n'.join(data), self.resources)
        return self.writer.finish()

    def _resource(self, resources, kind, name):
        dictionary = self.pdf.dictionary(resources) if resources is not None else {}
        entries = self.pdf.dictionary(dictionary.get(kind, {}))
        if name.value not in entries:
            _unsupported('Fonte ou XObject sem recurso correspondente.')
        return entries[name.value]

    def _font(self, resources, name):
        dictionary = self.pdf.dictionary(resources) if resources is not None else {}
        key = (id(dictionary) if resources is not None else None, name)
        if key not in self.pdf.fonts:
            value = self._resource(resources, b'Font', name)
            self.pdf.fonts[key] = _Font(self.pdf, value)
        return self.pdf.fonts[key]

    def _form(self, resources, name, font, leading):
        ref = self._resource(resources, b'XObject', name)
        stream = self.pdf.resolve(ref)
        if not isinstance(stream, _Stream):
            _invalid()
        subtype = stream.attributes.get(b'Subtype')
        if subtype == _Name(b'Image'):
            return
        if subtype != _Name(b'Form'):
            _unsupported('Tipo de XObject não suportado.')
        identity = id(stream)
        if identity in self.active_forms:
            _invalid('Ciclo de Form XObjects.')
        if len(self.active_forms) >= min(8, self.pdf.budget.max_nesting_depth):
            _limit('profundidade de Form XObjects')
        self.active_forms.add(identity)
        try:
            form_resources = stream.attributes.get(b'Resources', self.resources)
            self.interpret(self.pdf.stream_data(stream), form_resources, font=font, leading=leading)
        finally:
            self.active_forms.remove(identity)

    def _show(self, operand, font):
        if not operand:
            return
        if font is None:
            _unsupported('Operador de texto sem fonte suportada.')
        font.emit(operand, self.writer)

    def interpret(self, data, resources, *, font=None, leading=0):
        lex = _Lexer(self.pdf, data, content=True)
        args = []
        inside = False
        matrix_x, matrix_y = 0, 0
        saved_text_state = []
        while (operator := lex.token()) is not _EOF:
            if type(operator) is not bytes or operator in (b'[', b'<<'):
                args.append(lex.value(operator, references=False))
                continue
            if operator == b'BI':
                _unsupported('Imagens inline não são suportadas.')
            if operator in (b']', b'>>', b'>', b'{', b'}'):
                _invalid('Delimitador solto no fluxo de conteúdo.')
            if operator == b'BT':
                _require_operands(args, ())
                if inside:
                    _invalid()
                inside = True
                matrix_x, matrix_y = 0, 0
            elif operator == b'ET':
                _require_operands(args, ())
                if not inside:
                    _invalid()
                inside = False
            elif operator == b'q':
                _require_operands(args, ())
                saved_text_state.append((font, leading))
                self.pdf.depth(len(saved_text_state))
            elif operator == b'Q':
                _require_operands(args, ())
                if not saved_text_state:
                    _invalid()
                font, leading = saved_text_state.pop()
            elif operator == b'Do':
                _require_operands(args, (_NAME,))
                self._form(resources, args[0], font, leading)
            elif inside:
                if operator == b'Tf':
                    _require_operands(args, (_NAME, _NUMBER))
                    font = self._font(resources, args[0])
                elif operator in (b'Td', b'TD', b'Tm'):
                    _require_operands(args, (_NUMBER,) * (6 if operator == b'Tm' else 2))
                    dx, dy = args[-2:]
                    if operator == b'Tm':
                        dx, dy = dx - matrix_x, dy - matrix_y
                        matrix_x, matrix_y = args[-2:]
                    else:
                        matrix_x += dx
                        matrix_y += dy
                        if operator == b'TD':
                            leading = -dy
                    if abs(dy) > 0.01:
                        self.writer.emit('\n')
                    elif dx > 0:
                        self.writer.space()
                elif operator == b'TL':
                    _require_operands(args, (_NUMBER,))
                    leading = args[0]
                elif operator == b'T*':
                    _require_operands(args, ())
                    matrix_y -= leading
                    self.writer.emit('\n')
                elif operator in (b'Tj', b"'", b'"'):
                    _require_operands(args, (_NUMBER, _NUMBER, _STRING) if operator == b'"' else (_STRING,))
                    if operator != b'Tj':
                        matrix_y -= leading
                        self.writer.emit('\n')
                    self._show(args[-1], font)
                elif operator == b'TJ':
                    _require_operands(args, ((list,),))
                    for value in args[0]:
                        self.pdf.check()
                        if isinstance(value, _String):
                            self._show(value, font)
                        elif type(value) in _NUMBER:
                            if value <= -180:
                                self.writer.space()
                        else:
                            _invalid()
            args.clear()
        if inside or args:
            _invalid('Fluxo de conteúdo PDF incompleto.')
        self.pdf.check()


def extract_pdf_pages(
    raw: bytes, *, page_start: int = 1, page_end: int | None = None,
    pdf_budget: PdfBudget = PdfBudget(), _clock: Callable[[], float] | None = None,
) -> PdfExtractionResult:
    """Extract text for the requested one-based page range, within a single deadline."""
    if not isinstance(raw, bytes):
        _invalid('Entrada do PDF deve ser bytes.')
    if not isinstance(pdf_budget, PdfBudget):
        _fail('INVALID_DOC_BUDGET', 'Orçamento de PDF inválido.')
    if type(page_start) is not int or page_start < 1 or (
        page_end is not None and (type(page_end) is not int or page_end < page_start)
    ):
        _fail('INVALID_DOC_QUERY', 'Intervalo solicitado do PDF é inválido.')
    pdf = _Pdf(raw, pdf_budget, time.monotonic if _clock is None else _clock)
    pages = pdf.pages(pdf.xref())
    total = len(pages)
    if page_start > total:
        _fail('DOC_PAGE_RANGE_INVALID', 'Página inicial excede a quantidade de páginas do PDF.')
    end = total if page_end is None else min(page_end, total)
    extracted = []
    has_text = False
    for number in range(page_start, end + 1):
        node, resources = pages[number - 1]
        text = _PageReader(pdf, resources).read(node.get(b'Contents'))
        has_text |= bool(text.strip())
        pdf.check()
        extracted.append(PdfPageText(number, text))
    if not has_text:
        _fail('PDF_NO_EXTRACTABLE_TEXT', 'O intervalo do PDF não contém texto extraível.')
    return PdfExtractionResult(total, page_start, end, tuple(extracted))
