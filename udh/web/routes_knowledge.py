"""Rotas HTTP somente leitura para docs/ do projeto e skills autorizadas (FE-21, Change 10 T1)."""
import re

from ..core.domain import CoreError
from ..knowledge.project_docs import (
    DOC_TRUST_BOUNDARY,
    DocReadQuery,
    list_project_docs,
    read_project_doc,
    read_project_docs_batch,
)
from ..knowledge.skill_catalog import (
    _PHASES,
    _TRUST_BOUNDARY,
    load_skill,
    select_skills,
)
from .routes_core import ServerContextUnconfiguredError

KNOWLEDGE_ROUTE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('/api/docs', ('GET',)),
    ('/api/docs/read', ('POST',)),
    ('/api/docs/read-batch', ('POST',)),
    ('/api/skills', ('GET',)),
    ('/api/skills/{skill_id}', ('GET',)),
)

SKILL_DETAIL_RE = re.compile(r'^/api/skills/([a-z0-9][a-z0-9-]{0,63})$')
_DOC_QUERY_KEYS = frozenset({'rel_path', 'line_start', 'line_end', 'section', 'page_start', 'page_end'})

_DOCS_404 = frozenset({'DOC_NOT_FOUND', 'DOC_SECTION_NOT_FOUND'})
_DOCS_403 = frozenset({
    'DOC_SYMLINK_FORBIDDEN',
    'DOC_PATH_TRAVERSAL_FORBIDDEN',
    'DOC_HIDDEN_PATH_FORBIDDEN',
    'PDF_ENCRYPTED_FORBIDDEN',
})
_DOCS_409 = frozenset({'DOC_CONCURRENT_MODIFICATION'})
_DOCS_413 = frozenset({'DOC_SIZE_LIMIT_EXCEEDED', 'DOC_BUDGET_EXCEEDED', 'PDF_EXTRACTION_LIMIT_EXCEEDED'})

_SKILL_404 = frozenset({'SKILL_NOT_ALLOWLISTED', 'SKILL_NOT_FOUND'})
_SKILL_403 = frozenset({'SKILL_SYMLINK_FORBIDDEN', 'SKILL_HASH_MISMATCH'})
_SKILL_409 = frozenset({'SKILL_NOT_ELIGIBLE', 'SKILL_CONCURRENT_MODIFICATION'})
_SKILL_501 = frozenset({'SKILL_PLATFORM_UNSUPPORTED'})


def status_for_docs_error(reason_code: str) -> int:
    """Mapeia reason_code de ProjectDocsError/PdfExtractionError para o status HTTP fechado."""
    if reason_code in _DOCS_404:
        return 404
    if reason_code in _DOCS_403:
        return 403
    if reason_code in _DOCS_409:
        return 409
    if reason_code in _DOCS_413:
        return 413
    return 400


def status_for_skill_error(reason_code: str) -> int:
    """Mapeia reason_code de SkillCatalogError para o status HTTP fechado."""
    if reason_code in _SKILL_404:
        return 404
    if reason_code in _SKILL_403:
        return 403
    if reason_code in _SKILL_409:
        return 409
    if reason_code in _SKILL_501:
        return 501
    return 400


def _require_docs_root(app):
    if app.docs_root is None:
        raise ServerContextUnconfiguredError(
            'Diretório docs/ do projeto não configurado no servidor (--docs-root).',
            reason_code='DOCS_ROOT_UNCONFIGURED',
        )
    return app.docs_root


def _parse_doc_query(handler, payload: object) -> DocReadQuery:
    if not isinstance(payload, dict):
        raise CoreError('Consulta de documento deve ser um objeto JSON.')
    handler._check_closed_keys(payload, _DOC_QUERY_KEYS, 'Consulta de documento')
    if 'rel_path' not in payload or type(payload['rel_path']) is not str:
        raise CoreError('rel_path é obrigatório e deve ser texto.')
    rel_path = payload['rel_path']
    line_start = payload.get('line_start', 1)
    if type(line_start) is not int:
        raise CoreError('line_start deve ser um inteiro.')
    line_end = payload.get('line_end')
    if line_end is not None and type(line_end) is not int:
        raise CoreError('line_end deve ser um inteiro ou null.')
    section = payload.get('section')
    if section is not None and type(section) is not str:
        raise CoreError('section deve ser texto ou null.')
    page_start = payload.get('page_start')
    if page_start is not None and type(page_start) is not int:
        raise CoreError('page_start deve ser um inteiro ou null.')
    page_end = payload.get('page_end')
    if page_end is not None and type(page_end) is not int:
        raise CoreError('page_end deve ser um inteiro ou null.')
    return DocReadQuery(
        rel_path=rel_path,
        line_start=line_start,
        line_end=line_end,
        section=section,
        page_start=page_start,
        page_end=page_end,
    )


def route_knowledge_api(handler, route: str, query: str) -> bool:
    """Roteia endpoints /api/docs* e /api/skills*; retorna False se não casar."""
    app = handler.app

    if route == '/api/docs':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/docs.')
            return True
        handler._parse_query(query, frozenset())
        docs_root = _require_docs_root(app)
        entries = list_project_docs(docs_root)
        handler._send_json(200, {
            'docs': [entry.to_dict() for entry in entries],
            'trust_boundary': dict(DOC_TRUST_BOUNDARY),
        })
        return True

    if route == '/api/docs/read':
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Leitura de documento exige POST.')
            return True
        handler._parse_query(query, frozenset())
        body = handler._read_json_body()
        if body is None:
            return True
        dq = _parse_doc_query(handler, body)
        docs_root = _require_docs_root(app)
        excerpt = read_project_doc(
            docs_root,
            dq.rel_path,
            line_start=dq.line_start,
            line_end=dq.line_end,
            section=dq.section,
            page_start=dq.page_start,
            page_end=dq.page_end,
        )
        handler._send_json(200, {'excerpt': excerpt.to_dict()})
        return True

    if route == '/api/docs/read-batch':
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Leitura em lote de documentos exige POST.')
            return True
        handler._parse_query(query, frozenset())
        body = handler._read_json_body()
        if body is None:
            return True
        handler._check_closed_keys(body, frozenset({'queries'}), 'Corpo de /api/docs/read-batch')
        raw_queries = body.get('queries')
        if not isinstance(raw_queries, list) or not raw_queries:
            raise CoreError('queries deve ser uma lista não vazia de consultas de documento.')
        queries = tuple(_parse_doc_query(handler, item) for item in raw_queries)
        docs_root = _require_docs_root(app)
        batch = read_project_docs_batch(docs_root, queries)
        handler._send_json(200, batch.to_dict())
        return True

    if route == '/api/skills':
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET em /api/skills.')
            return True
        params = handler._parse_query(query, frozenset({'phase', 'stack_profile'}))
        phase = params.get('phase')
        if phase not in _PHASES:
            handler._invalid_query('Parâmetro phase obrigatório; use DISCOVER, SPEC, PLAN ou REVIEW.')
        stack_profile = params.get('stack_profile')
        entries = select_skills(phase=phase, stack_profile=stack_profile)
        handler._send_json(200, {
            'phase': phase,
            'stack_profile': stack_profile,
            'skills': [
                {
                    'skill_id': entry.skill_id,
                    'relative_path': entry.relative_path,
                    'sha256': entry.sha256,
                    'phases': list(entry.phases),
                    'stack_profiles': list(entry.stack_profiles) if entry.stack_profiles is not None else None,
                    'reference_pins': [
                        {'relative_path': rel, 'sha256': digest}
                        for rel, digest in entry.reference_pins
                    ],
                }
                for entry in entries
            ],
            'trust_boundary': dict(_TRUST_BOUNDARY),
        })
        return True

    m_skill = SKILL_DETAIL_RE.fullmatch(route)
    if m_skill:
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET para consultar uma skill.')
            return True
        params = handler._parse_query(query, frozenset({'phase', 'stack_profile'}))
        phase = params.get('phase')
        if phase not in _PHASES:
            handler._invalid_query('Parâmetro phase obrigatório; use DISCOVER, SPEC, PLAN ou REVIEW.')
        stack_profile = params.get('stack_profile')
        loaded = load_skill(m_skill.group(1), phase=phase, stack_profile=stack_profile)
        handler._send_json(200, {
            'skill': {
                'skill_id': loaded.entry.skill_id,
                'relative_path': loaded.entry.relative_path,
                'sha256': loaded.entry.sha256,
                'size_bytes': loaded.size_bytes,
                'text': loaded.text,
                'trust_boundary': dict(loaded.trust_boundary),
                'references': [
                    {
                        'relative_path': ref.relative_path,
                        'sha256': ref.sha256,
                        'size_bytes': ref.size_bytes,
                        'text': ref.text,
                        'trust_boundary': dict(ref.trust_boundary),
                    }
                    for ref in loaded.references
                ],
            },
        })
        return True

    return False
