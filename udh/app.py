"""Entrypoint unificado da aplicação local-first UDH (100% stdlib)."""
import argparse
import json
import os
from pathlib import Path
import platform
import signal
import sys
import threading

from .core.domain import CoreError
from .core.project_registry import ProjectRegistry, default_shared_credentials_dir
from .core.service import CoreService
from .core.store import SQLiteStore
from .core.trust_store import TrustStore
from .execution.providers import ProviderCredentialStore
from .web.routes_discovery import add_discovery_flags, build_cli_discovery_config
from .web.routes_delivery import add_delivery_flags, delivery_cli_options
from .web.routes_dependencies import add_dependency_flags
from .web.routes_planning import add_planning_flags, planning_cli_options
from .web.routes_projects import add_project_flags
from .web.routes_providers import add_provider_flags
from .web.server import GuidedWebServer, _normalize_cli_dir_path, load_smoke_checks_file

APP_NAME = 'universal-dev-harness'
APP_VERSION = '0.8.0-dev'
_STATE_ORDER = ('PENDING', 'IN_PROGRESS', 'BLOCKED', 'DONE')


def default_data_dir() -> Path:
    """Retorna o diretório padrão de dados do UDH respeitando XDG_DATA_HOME."""
    xdg = os.environ.get('XDG_DATA_HOME', '').strip()
    if xdg:
        return Path(xdg) / 'udh'
    return Path.home() / '.local' / 'share' / 'udh'


def resolve_paths(
    *,
    data_dir: str | Path | None = None,
    db: str | Path | None = None,
    store: str | Path | None = None,
) -> tuple[Path, Path]:
    """Resolve caminhos de banco SQLite e TrustStore com precedência explícita."""
    base = Path(data_dir).expanduser() if data_dir is not None else default_data_dir()
    db_path = Path(db).expanduser() if db is not None else base / 'udh.sqlite'
    store_path = Path(store).expanduser() if store is not None else base / 'trust_store'
    return db_path, store_path


def _int_range(minimum: int, maximum: int, label: str):
    def _parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError as error:
            raise argparse.ArgumentTypeError(f'{label} deve ser um inteiro entre {minimum} e {maximum}.') from error
        if value < minimum or value > maximum:
            raise argparse.ArgumentTypeError(f'{label} deve estar entre {minimum} e {maximum}.')
        return value

    return _parse


def _add_path_arguments(group: argparse._ArgumentGroup) -> None:
    group.add_argument('--data-dir', default=None, help='diretório base de dados do UDH')
    group.add_argument('--db', default=None, help='caminho explícito do banco SQLite')
    group.add_argument('--store', default=None, help='caminho explícito da TrustStore')


def parser() -> argparse.ArgumentParser:
    """Constrói o parser CLI da aplicação UDH."""
    root = argparse.ArgumentParser(
        prog='udh',
        description='Aplicação local-first determinística do Universal Dev Harness (UDH).',
    )
    commands = root.add_subparsers(dest='command', required=True, title='comandos')

    commands.add_parser('version', help='exibir versão e informações da aplicação')

    init_cmd = commands.add_parser('init', help='inicializar banco SQLite local e TrustStore')
    _add_path_arguments(init_cmd)
    init_cmd.add_argument(
        '--schema-version',
        choices=('1', '4', '13'),
        default='4',
        help='versão do esquema inicial (padrão: 4)',
    )

    status_cmd = commands.add_parser('status', help='consultar estado agregado das execuções (somente leitura)')
    _add_path_arguments(status_cmd)
    status_cmd.add_argument(
        '--limit',
        type=_int_range(1, 1000, '--limit'),
        default=100,
        help='limite de execuções consultadas (1..1000, padrão: 100)',
    )

    doctor_cmd = commands.add_parser('doctor', help='executar preflight do host e conformance do runtime')
    _add_path_arguments(doctor_cmd)
    doctor_cmd.add_argument(
        '--conformance',
        action='store_true',
        help='executar prova real de conformance dos adaptadores suportados',
    )
    doctor_cmd.add_argument(
        '--adapter',
        choices=('pi', 'opencode', 'all'),
        default='all',
        help='adaptador alvo da verificação (padrão: all)',
    )

    web_cmd = commands.add_parser('web', help='iniciar interface web guiada local em 127.0.0.1')
    _add_path_arguments(web_cmd)
    web_cmd.add_argument(
        '--port',
        type=_int_range(0, 65535, '--port'),
        default=0,
        help='porta local em 127.0.0.1 (0..65535, padrão: 0 efêmera)',
    )
    web_cmd.add_argument(
        '--schema-version',
        choices=('4', '13'),
        default='4',
        help='versão do esquema ao criar banco novo (padrão: 4)',
    )
    web_cmd.add_argument(
        '--at-version',
        default=None,
        help='versão padrão de AT (sha256:<64-hex>)',
    )
    web_cmd.add_argument(
        '--smoke-checks-file',
        default=None,
        help='arquivo JSON confiável de smoke checks',
    )
    web_cmd.add_argument(
        '--frontend-dist',
        default=None,
        help='diretório estático compilado do frontend',
    )
    web_cmd.add_argument(
        '--workspace',
        default=None,
        help='diretório do workspace do projeto',
    )
    web_cmd.add_argument(
        '--docs-root',
        default=None,
        help='diretório docs/ do projeto',
    )

    add_project_flags(web_cmd)
    add_provider_flags(web_cmd)
    add_discovery_flags(web_cmd)
    add_planning_flags(web_cmd)
    add_delivery_flags(web_cmd)
    add_dependency_flags(web_cmd)
    return root


def _cmd_version() -> int:
    payload = {
        'name': APP_NAME,
        'version': APP_VERSION,
        'python_version': platform.python_version(),
        'core_stdlib_only': True,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    db_path, store_path = resolve_paths(data_dir=args.data_dir, db=args.db, store=args.store)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    version = CoreService(SQLiteStore(str(db_path))).initialize(schema_version=int(args.schema_version))
    TrustStore(store_path)
    payload = {
        'db_path': str(db_path),
        'store_dir': str(store_path),
        'schema_version': version,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    db_path, store_path = resolve_paths(data_dir=args.data_dir, db=args.db, store=args.store)
    db_exists = db_path.is_file()
    store_exists = store_path.is_dir()
    counts = {state: 0 for state in _STATE_ORDER}
    runs_count = 0
    if db_exists:
        runs = CoreService(SQLiteStore(str(db_path))).list_runs(limit=args.limit)
        runs_count = len(runs)
        for run in runs:
            counts[run.state] = counts.get(run.state, 0) + 1
    payload = {
        'db_path': str(db_path),
        'db_exists': db_exists,
        'store_dir': str(store_path),
        'store_exists': store_exists,
        'runs_count': runs_count,
        'counts': counts,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    db_path, store_path = resolve_paths(data_dir=args.data_dir, db=args.db, store=args.store)
    selected_adapters = ('pi', 'opencode') if args.adapter == 'all' else (args.adapter,)
    effective_db = str(db_path) if args.db is not None else (str(db_path) if db_path.is_file() else None)
    payload = CoreService.doctor(
        db_path=effective_db,
        store_dir=str(store_path),
        run_conformance=args.conformance,
        adapters=selected_adapters,
    )
    print(json.dumps(payload, ensure_ascii=False))
    return 3 if payload.get('overall_status') == 'NOT_READY' else 0


def _cmd_web(args: argparse.Namespace) -> int:
    trusted_smoke_checks = (
        load_smoke_checks_file(args.smoke_checks_file)
        if args.smoke_checks_file is not None
        else None
    )
    if args.projects_root is not None:
        if any(
            val is not None
            for val in (
                args.data_dir,
                args.db,
                args.store,
                args.workspace,
                args.git_dir,
                args.docs_root,
                args.protected_data_root,
                args.exports_root,
            )
        ) or args.managed_local_git:
            raise CoreError('--projects-root não pode ser combinado com flags single-project.')
        projects_root = _normalize_cli_dir_path(args.projects_root)
        provider_store = ProviderCredentialStore(default_shared_credentials_dir(projects_root))
        active_trust = None
        if args.discovery_backend is not None:
            registry = ProjectRegistry(
                projects_root,
                forbidden_overlap_paths=(provider_store.root,),
                allowed_shared_credentials_dir=provider_store.root.resolve(),
            )
            _, active_entry = registry.get_project(registry.active_project_id())
            assert active_entry.paths is not None
            active_trust = TrustStore(active_entry.paths.trust_store_dir)
        discovery_options = build_cli_discovery_config(args, active_trust, provider_store)
        server = GuidedWebServer(
            projects_root=projects_root,
            host='127.0.0.1',
            port=args.port,
            default_at_version=args.at_version,
            trusted_smoke_checks=trusted_smoke_checks,
            frontend_dist_dir=args.frontend_dist,
            provider_store=provider_store,
            **discovery_options,
            **planning_cli_options(args, _normalize_cli_dir_path, provider_store=provider_store),
            **delivery_cli_options(args, _normalize_cli_dir_path),
            enable_dependency_packages=args.enable_dependency_packages,
        )
    else:
        db_path, store_path = resolve_paths(data_dir=args.data_dir, db=args.db, store=args.store)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        core = CoreService(SQLiteStore(str(db_path)))
        if not db_path.exists():
            core.initialize(schema_version=int(args.schema_version))
        trust = TrustStore(store_path)
        provider_store = ProviderCredentialStore(trust.root / 'credentials')
        discovery_options = build_cli_discovery_config(args, trust, provider_store)
        server = GuidedWebServer(
            core_service=core,
            trust_store=trust,
            host='127.0.0.1',
            port=args.port,
            default_at_version=args.at_version,
            trusted_smoke_checks=trusted_smoke_checks,
            frontend_dist_dir=args.frontend_dist,
            workspace_dir=_normalize_cli_dir_path(args.workspace) if args.workspace is not None else None,
            docs_root=_normalize_cli_dir_path(args.docs_root) if args.docs_root is not None else None,
            provider_store=provider_store,
            **discovery_options,
            **planning_cli_options(args, _normalize_cli_dir_path, provider_store=provider_store),
            **delivery_cli_options(args, _normalize_cli_dir_path),
            enable_dependency_packages=args.enable_dependency_packages,
        )
    stop_event = threading.Event()
    previous_handlers: dict[int, object] = {}

    def _handle_signal(_signum, _frame):
        stop_event.set()

    is_main_thread = threading.current_thread() is threading.main_thread()
    if is_main_thread:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _handle_signal)

    try:
        url = server.start()
        print(f'Painel guiado UDH pronto em: {url}', flush=True)
        while not stop_event.is_set():
            stop_event.wait(0.2)
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        server.stop()
        if is_main_thread:
            for sig, prev in previous_handlers.items():
                signal.signal(sig, prev)
    return 0


def main(argv=None) -> int:
    """Executa a CLI unificada da aplicação UDH e retorna código de saída inteiro."""
    cli_parser = parser()
    try:
        args = cli_parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (1 if code else 0)

    try:
        if args.command == 'version':
            return _cmd_version()
        if args.command == 'init':
            return _cmd_init(args)
        if args.command == 'status':
            return _cmd_status(args)
        if args.command == 'doctor':
            return _cmd_doctor(args)
        if args.command == 'web':
            return _cmd_web(args)
        return 2
    except (CoreError, OSError, ValueError) as error:
        print('Não foi possível concluir a operação: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
