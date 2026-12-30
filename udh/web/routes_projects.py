"""Rotas HTTP para gerenciamento multi-projeto e troca segura de workspace (FE-23 T1)."""
import re

from ..core.project_registry import ProjectRegistryError, validate_project_id

PROJECT_ROUTE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('/api/projects', ('GET', 'POST')),
    ('/api/projects/{project_id}', ('GET',)),
    ('/api/projects/{project_id}/select', ('POST',)),
)

_PROJECT_DETAIL_RE = re.compile(r'^/api/projects/([^/]+)$')
_PROJECT_SELECT_RE = re.compile(r'^/api/projects/([^/]+)/select$')
_CREATE_ALLOWED_KEYS = frozenset({'name', 'description', 'request_id'})


def add_project_flags(parser) -> None:
    """Registra flag CLI para ativar o modo multi-projeto isolado."""
    parser.add_argument(
        '--projects-root',
        default=None,
        help='diretório raiz autorizado para múltiplos projetos isolados',
    )


def is_projects_path(route: str) -> bool:
    return route == '/api/projects' or route.startswith('/api/projects/')


def is_project_select_path(route: str) -> bool:
    return _PROJECT_SELECT_RE.fullmatch(route) is not None


def route_projects_api(handler, route: str, query: str) -> bool:
    """Roteia endpoints /api/projects*; retorna False se não casar."""
    app = handler.app

    if route == '/api/projects':
        if handler.command == 'GET':
            handler._parse_query(query, frozenset())
            handler._send_json(200, app.list_projects_payload())
            return True
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET ou POST em /api/projects.')
            return True
        handler._parse_query(query, frozenset())
        body = handler._read_json_body()
        if body is None:
            return True
        handler._check_closed_keys(body, _CREATE_ALLOWED_KEYS, 'Corpo de criação de projeto')
        payload = app.create_project_payload(
            name=body.get('name'),
            description=body.get('description', ''),
            request_id=body.get('request_id'),
        )
        handler._send_json(201, payload, reason='Created')
        return True

    m_select = _PROJECT_SELECT_RE.fullmatch(route)
    if m_select:
        if handler.command != 'POST':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Seleção de projeto exige POST.')
            return True
        handler._parse_query(query, frozenset())
        project_id = validate_project_id(m_select.group(1), allow_default=True)
        body = handler._read_json_body()
        if body is None:
            return True
        handler._check_closed_keys(body, frozenset(), 'Corpo de seleção de projeto')
        payload = app.select_project_payload(project_id)
        handler._send_json(200, payload)
        return True

    m_detail = _PROJECT_DETAIL_RE.fullmatch(route)
    if m_detail:
        if handler.command != 'GET':
            handler._send_ui_error(405, 'METHOD_NOT_ALLOWED', 'Use GET para consultar um projeto.')
            return True
        handler._parse_query(query, frozenset())
        project_id = validate_project_id(m_detail.group(1), allow_default=True)
        handler._send_json(200, app.get_project_payload(project_id))
        return True

    if route.startswith('/api/projects/'):
        raise ProjectRegistryError(
            'Endpoint de projeto não encontrado.',
            reason_code='PROJECT_NOT_FOUND',
            status_code=404,
        )

    return False
