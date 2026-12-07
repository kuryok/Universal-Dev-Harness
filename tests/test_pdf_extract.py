import unittest
import zlib
from unittest.mock import patch

from udh.knowledge.pdf_extract import PdfBudget, PdfExtractionError, _Lexer, _Pdf, _Ref, _cmap, extract_pdf_pages


def classic_pdf(objects, trailer=b''):
    raw = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(raw))
        raw.extend(f'{number} 0 obj\n'.encode() + body + b'\nendobj\n')
    xref = len(raw)
    raw.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        raw.extend(f'{offset:010} 00000 n \n'.encode())
    raw.extend(f'trailer\n<< /Root 1 0 R /Size {len(offsets)} '.encode() + trailer)
    raw.extend(f' >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(raw)


def stream(data, attributes=b''):
    return b'<< /Length ' + str(len(data)).encode() + b' ' + attributes + b' >>\nstream\n' + data + b'\nendstream'


def pages_pdf(*contents, font=b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', extra=(), trailer=b''):
    kids = b' '.join(f'{4 + 2 * i} 0 R'.encode() for i in range(len(contents)))
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [' + kids + b'] /Resources << /Font << /F 3 0 R >> >> >>',
        font,
    ]
    for content in contents:
        ref = f'{len(objects) + 2} 0 R'.encode()
        objects.extend((b'<< /Type /Page /Parent 2 0 R /Contents ' + ref + b' >>', content))
    return classic_pdf([*objects, *extra], trailer)


def compressed_pdf(*, index=b'/Index [0 8]', count=2):
    raw = bytearray(b'%PDF-1.5\n')
    offsets = {}

    def add(number, body):
        offsets[number] = len(raw)
        raw.extend(f'{number} 0 obj\n'.encode() + body + b'\nendobj\n')

    catalog = b'<< /Type /Catalog /Pages 2 0 R >>'
    tree = b'<< /Type /Pages /Kids [3 0 R] >>'
    header = f'1 0 2 {len(catalog) + 1} '.encode()
    packed = zlib.compress(header + catalog + b' ' + tree)
    add(3, b'<< /Type /Page /Contents 4 0 R /Resources << /Font << /F 5 0 R >> >> >>')
    add(4, stream(b'BT /F 12 Tf (Objeto) Tj ET'))
    add(5, b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    add(6, stream(packed, f'/Type /ObjStm /N {count} /First {len(header)} /Filter /FlateDecode'.encode()))
    offset = len(raw)
    rows = [(0, 0, 65535), (2, 6, 0), (2, 6, 1)]
    rows.extend((1, position, 0) for position in (*offsets.values(), offset))
    pred = bytearray()
    previous = bytes(7)
    for flag, position, generation in rows:
        row = bytes((flag,)) + position.to_bytes(4, 'big') + generation.to_bytes(2, 'big')
        pred += b'\x02' + bytes((byte - before) % 256 for byte, before in zip(row, previous))
        previous = row
    add(7, stream(zlib.compress(pred), b'/Type /XRef /Root 1 0 R /Size 8 /W [1 4 2] ' + index
                  + b' /Filter [/FlateDecode] /DecodeParms [<< /Predictor 12 /Columns 7 >>]'))
    raw.extend(f'startxref\n{offset}\n%%EOF\n'.encode())
    return bytes(raw)


def unicode_font(cmap_number=6):
    return f'<< /Type /Font /Subtype /Type0 /ToUnicode {cmap_number} 0 R >>'.encode()


def cmap_pdf():
    cmap = b'''
    1 begincodespacerange <00> <ff> endcodespacerange
    1 beginbfchar <01> <00e7> endbfchar
    1 beginbfrange <02> <03> <00e2> endbfrange
    1 beginbfrange <04> <05> [<00e9> <00f5>] endbfrange
    '''
    content = b'BT /F 9 Tf <0102030405> Tj 0 -12 Td <01> Tj <02> \' 0 0 <03> " ET'
    return pages_pdf(stream(zlib.compress(content), b'/Filter /FlateDecode'),
                     font=unicode_font(), extra=(stream(cmap),))


class PdfExtractionTests(unittest.TestCase):
    def assert_pdf_error(self, code, raw, **kwargs):
        with self.assertRaises(PdfExtractionError) as caught:
            extract_pdf_pages(raw, **kwargs)
        self.assertEqual(caught.exception.reason_code, code)
        self.assertFalse(caught.exception.explanation['allows_bypass'])

    def test_classic_xref_inherited_font_and_page_clamp(self):
        raw = pages_pdf(stream(b'BI'), stream(b'BT /F 12 Tf [(Bom) -180 (dia)] TJ T* (PDF) Tj ET'))
        result = extract_pdf_pages(raw, page_start=2, page_end=10)
        self.assertEqual((result.total_pages, result.page_start, result.page_end), (2, 2, 2))
        self.assertEqual(result.pages[0].text, 'Bom dia\nPDF')

    def test_encryption_precedes_hybrid(self):
        raw = pages_pdf(stream(b''), trailer=b'/XRefStm 99 /Encrypt 50 0 R')
        self.assert_pdf_error('PDF_ENCRYPTED_FORBIDDEN', raw)
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', pages_pdf(stream(b''), trailer=b'/XRefStm 99'))

    def test_xref_checks_all_main_trailers_before_decoding_streams(self):
        raw = pages_pdf(stream(b'BT /F 12 Tf (PDF) Tj ET'))
        previous = int(raw.rsplit(b'startxref\n', 1)[1].splitlines()[0])
        attrs = f'/Type /XRef /Size 7 /W [1 0 0] /Index [0 1] /Prev {previous}'.encode()
        revision = b'6 0 obj\n' + stream(b'\x00', attrs) + b'\nendobj\n'
        updated = raw + revision + f'startxref\n{len(raw)}\n%%EOF\n'.encode()
        pdf = _Pdf(updated, PdfBudget(), lambda: 0)
        check = pdf._check_encryption

        with patch.object(pdf, '_xref_stream', wraps=pdf._xref_stream) as decode:
            def check_trailer(trailer):
                decode.assert_not_called()
                check(trailer)

            with patch.object(pdf, '_check_encryption', side_effect=check_trailer) as inspect:
                self.assertEqual(pdf.xref(), _Ref(1, 0))
            self.assertEqual(inspect.call_count, 2)
            decode.assert_called_once()
        self.assertEqual(pdf.resolve(_Ref(1, 0))[b'Pages'], _Ref(2, 0))

    def test_bounded_flate_and_trailing_bytes(self):
        attrs = b'/Filter /FlateDecode'
        self.assert_pdf_error('PDF_EXTRACTION_LIMIT_EXCEEDED',
                              pages_pdf(stream(zlib.compress(b'0' * 20000), attrs)),
                              pdf_budget=PdfBudget(max_stream_bytes=1024))
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID',
                              pages_pdf(stream(zlib.compress(b'') + b'extra', attrs)))

    def test_inline_image_token_is_distinct_from_string_and_comment(self):
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', pages_pdf(stream(b'BI ID data EI')))
        raw = pages_pdf(stream(b'% BI\nBT /F 12 Tf (BI) Tj ET'))
        self.assertEqual(extract_pdf_pages(raw).pages[0].text, 'BI')

    def test_xref_stream_objstm_and_png_predictor(self):
        self.assertEqual(extract_pdf_pages(compressed_pdf()).pages[0].text, 'Objeto')
        for raw in (compressed_pdf(index=b'/Index [0 7]'), compressed_pdf(count=3)):
            self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', raw)

    def test_cached_references_still_count_towards_depth(self):
        pdf = _Pdf(classic_pdf([b'2 0 R', b'3 0 R', b'42']), PdfBudget(), lambda: 0)
        pdf.xref()
        with patch.object(pdf, '_direct_object', wraps=pdf._direct_object) as read:
            self.assertEqual(pdf.resolve(_Ref(1, 0)), 42)
            self.assertEqual(read.call_count, 3)
            with patch.object(pdf, 'depth', wraps=pdf.depth) as depth:
                self.assertEqual(pdf.resolve(_Ref(1, 0)), 42)
                self.assertEqual([call.args[0] for call in depth.call_args_list], [1, 2, 3])
            self.assertEqual(read.call_count, 3)

    def test_cached_object_streams_still_account_for_extends(self):
        raw = pages_pdf(stream(b''), extra=(
            stream(b'10 0 42', b'/Type /ObjStm /N 1 /First 5 /Extends 7 0 R'),
            stream(b'11 0 43', b'/Type /ObjStm /N 8 0 R /First 5'),
            b'9 0 R',
            b'1',
        ))
        pdf = _Pdf(raw, PdfBudget(), lambda: 0)
        pdf.xref()
        with patch.object(pdf, '_decode_object_stream', wraps=pdf._decode_object_stream) as read:
            for cached in (False, True):
                with self.subTest(cached=cached), patch.object(pdf, 'depth', wraps=pdf.depth) as depth:
                    self.assertEqual(pdf._object_stream(_Ref(6, 0)), (b'10 0 42', [(10, 0)], 5))
                    self.assertEqual(max(call.args[0] for call in depth.call_args_list), 4)
            self.assertEqual(read.call_count, 2)

    def test_unicode_cmap_differences_and_text_operators(self):
        self.assertEqual(extract_pdf_pages(cmap_pdf()).pages[0].text, 'çâãéõ\nç\nâ\nã')
        font = (b'<< /Subtype /Type1 /Encoding << /BaseEncoding /WinAnsiEncoding '
                b'/Differences [65 /ccedilla /uni00e3 /u1F600] >> >>')
        raw = pages_pdf(stream(b'BT /F 10 Tf (ABC\\351) Tj ET'), font=font)
        self.assertEqual(extract_pdf_pages(raw).pages[0].text, 'çã😀é')
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', pages_pdf(stream(b'BT /F 10 Tf <ff> Tj ET')))

    def test_forms_use_complete_resources_or_page_resources_and_restore_font(self):
        objects = [
            b'<< /Type /Catalog /Pages 2 0 R /OpenAction 999 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Resources << /Font << /F 99 0 R >> >> >>',
            b'<< /Type /Page /Contents 4 0 R /Resources << /Font << /F 5 0 R >> /XObject << /A 6 0 R >> >> >>',
            stream(b'BT /F 10 Tf (X) Tj /A Do (X) Tj ET'),
            b'<< /Subtype /Type1 /Encoding << /BaseEncoding /StandardEncoding /Differences [88 /A] >> >>',
            stream(b'BT /F 10 Tf (X) Tj ET /B Do',
                   b'/Subtype /Form /Resources << /Font << /F 7 0 R >> /XObject << /B 8 0 R >> >>'),
            b'<< /Subtype /Type1 /Encoding << /BaseEncoding /StandardEncoding /Differences [88 /B] >> >>',
            stream(b'BT /F 10 Tf (X) Tj ET', b'/Subtype /Form'),
        ]
        self.assertEqual(extract_pdf_pages(classic_pdf(objects)).pages[0].text, 'ABAA')
        objects[7] = stream(b'/A Do', b'/Subtype /Form')
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', classic_pdf(objects))
        objects[2] = b'<< /Type /Page /Contents 4 0 R /Resources << >> >>'
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', classic_pdf(objects))

    def test_malformed_stream_and_indirect_length(self):
        content = b'BT /F 10 Tf (ok) Tj ET'
        direct = stream(content)
        indirect = direct.replace(str(len(content)).encode(), b'6 0 R', 1)
        self.assertEqual(extract_pdf_pages(
            pages_pdf(indirect, extra=(str(len(content)).encode(),)),
        ).pages[0].text, 'ok')
        for body in (
            direct.replace(b'endstream', b'endbroken'),
            direct.replace(str(len(content)).encode(), b'0', 1),
        ):
            self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', pages_pdf(body))

    def test_structure_range_and_passive_image_errors(self):
        ok = pages_pdf(stream(b'BT /F 10 Tf (ok) Tj ET'))
        self.assert_pdf_error('DOC_PAGE_RANGE_INVALID', ok, page_start=2)
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', pages_pdf())
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', b'prefix' + ok)
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', ok.replace(b'startxref', b'not-xref!'))
        cycle = classic_pdf([b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [2 0 R] >>'])
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', cycle)
        image = classic_pdf([
            b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Resources << /XObject << /Img 5 0 R >> >> >>',
            b'<< /Type /Page /Contents 4 0 R >>',
            stream(b'/Img Do'),
            stream(b'opaque', b'/Subtype /Image /Filter /DCTDecode'),
        ])
        self.assert_pdf_error('PDF_NO_EXTRACTABLE_TEXT', image)
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', pages_pdf(stream(b'', b'/Filter /ASCII85Decode')))
        self.assert_pdf_error('PDF_UNSUPPORTED_FEATURE', pages_pdf(
            stream(zlib.compress(b''), b'/Filter /FlateDecode /DecodeParms << /Predictor 2 >>'),
        ))
        self.assert_pdf_error('UNREADABLE_DOC_CONTENT', pages_pdf(stream(b'BT /F 10 Tf (\\000) Tj ET'),
                              font=b'<< /Subtype /Type1 /Encoding /PDFDocEncoding >>'))
        cmap = b'1 begincodespacerange <00> <ff> endcodespacerange 1 beginbfchar <01> <202e> endbfchar'
        self.assert_pdf_error('UNREADABLE_DOC_CONTENT', pages_pdf(
            stream(b'BT /F 10 Tf <01> Tj ET'), font=unicode_font(), extra=(stream(cmap),),
        ))

    def test_incremental_xref_precedence_and_limits(self):
        raw = pages_pdf(stream(b'BT /F 10 Tf (old) Tj ET'))
        prev = int(raw.split(b'startxref\n')[-1].splitlines()[0])
        offset = len(raw)
        obj = b'5 0 obj\n' + stream(b'BT /F 10 Tf (new) Tj ET') + b'\nendobj\n'
        xref = offset + len(obj)
        update = f'xref\n5 1\n{offset:010} 00000 n \n'.encode()

        def latest(previous):
            return raw + obj + update + f'trailer\n<< /Size 6 /Prev {previous} >>\nstartxref\n{xref}\n%%EOF\n'.encode()

        self.assertEqual(extract_pdf_pages(latest(prev)).pages[0].text, 'new')
        self.assert_pdf_error('PDF_EXTRACTION_LIMIT_EXCEEDED', latest(prev),
                              pdf_budget=PdfBudget(max_xref_sections=1))
        self.assert_pdf_error('PDF_CORRUPT_OR_INVALID', latest(xref))

    def test_resource_limits(self):
        limit = 'PDF_EXTRACTION_LIMIT_EXCEEDED'
        empty = stream(b'')
        for raw, kwargs in (
            (pages_pdf(empty, empty), dict(max_pages=1)),
            (pages_pdf(*(empty for _ in range(16))), dict(max_objects=16)),
            (pages_pdf(stream(b'BT /F 10 Tf ((((((x)))))) Tj ET')), dict(max_nesting_depth=4)),
            (pages_pdf(stream(b'q Q ' * 51)), dict(max_operations_per_page=100)),
            (pages_pdf(*[stream(b'q Q ' * 30)] * 2), dict(max_operations_per_page=100, max_total_operations=110)),
            (pages_pdf(stream(b'%' * 1025)), dict(max_stream_bytes=1024)),
            (pages_pdf(*[stream(b'%' * 600)] * 2),
             dict(max_stream_bytes=1024, max_total_decompressed_bytes=1024)),
            (pages_pdf(stream(zlib.compress(b'0' * 100000), b'/Filter /FlateDecode')), dict()),
            (pages_pdf(stream(zlib.compress(b'%' * 900), b'/Filter /FlateDecode'),
                       stream(zlib.compress(b'%' * 900), b'/Filter /FlateDecode')),
             dict(max_stream_bytes=1024, max_total_decompressed_bytes=1024)),
            (pages_pdf(stream(b'BT /F 10 Tf (abcdef) Tj ' + b'(abcdef) Tj ' * 170 + b'ET')),
             dict(max_total_text_chars=1024)),
            (pages_pdf(stream(b'BT /F 10 Tf <0000> Tj ET'), font=unicode_font(),
                       extra=(stream(b'1 begincodespacerange <0000> <ffff> endcodespacerange '
                                     b'1 beginbfrange <0000> <0100> <0000> endbfrange'),)),
             dict(max_cmap_entries=256)),
        ):
            with self.subTest(budget=kwargs):
                self.assert_pdf_error(limit, raw, pdf_budget=PdfBudget(**kwargs))

    def test_deadline_uses_one_clock_across_extraction_phases(self):
        def clock_after(allowed_calls):
            calls = 0

            def clock():
                nonlocal calls
                calls += 1
                return 0 if calls <= allowed_calls else 3

            return clock

        raw = cmap_pdf()
        for phase, maximum in (('xref', 2), ('flate', 108), ('cmap', 179), ('operators', 240)):
            with self.subTest(phase=phase):
                self.assert_pdf_error('PDF_EXTRACTION_LIMIT_EXCEEDED', raw, _clock=clock_after(maximum))

    def test_cmap_deadline_expires_during_scalar_range_expansion(self):
        now = 0
        original_token = _Lexer.token

        def read_token(lexer):
            nonlocal now
            self.assertEqual(now, 0, 'The deadline should expire before the next token')
            token = original_token(lexer)
            if token == b'\x00a':
                now = 3
            return token

        pdf = _Pdf(b'', PdfBudget(), lambda: now)
        cmap = (b'1 begincodespacerange <00> <ff> endcodespacerange '
                b'1 beginbfrange <01> <03> <0061> endbfrange')
        with patch.object(_Lexer, 'token', read_token), self.assertRaises(PdfExtractionError) as caught:
            _cmap(pdf, cmap)
        self.assertEqual(caught.exception.reason_code, 'PDF_EXTRACTION_LIMIT_EXCEEDED')
