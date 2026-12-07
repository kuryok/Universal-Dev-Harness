"""Entrada administrativa do mesmo Core; autoridade depende do isolamento do banco."""
import json
import sys

from .__main__ import Parser
from .core.domain import CoreError
from .core.service import CoreService
from .core.store import SQLiteStore
from .core.transitions import AuthorizationError, ConflictError, operator_context_valid


def main(argv=None, *, context=None):
    # Estes dados são contexto de configuração, nunca uma credencial portátil.
    # Só o runtime administrativo recebe o volume do banco operacional.
    if not operator_context_valid(context):
        print(json.dumps(dict(decision='DENY', reason_code='AUTHORIZATION_REQUIRED',
            message='Operação exige a entrada administrativa protegida.',
            next_action='Use o controlador local autorizado.'), ensure_ascii=False))
        return 3
    parser = Parser(prog='python3 -m udh.operator', add_help=False)
    parser.add_argument('-h', '--help', action='help', help='mostrar esta ajuda e sair')
    commands = parser.add_subparsers(dest='command', required=True, title='comandos')
    migrate = commands.add_parser('migrate', add_help=False, help='migrar banco explicitamente para v2 ou v3')
    migrate.add_argument('--to', choices=('2', '3'), required=True, help='versão de destino')
    block = commands.add_parser('block', add_help=False, help='registrar pausa de uma execução pendente')
    block.add_argument('--run-id', required=True, help='UUID da execução')
    block.add_argument('--expected-revision', required=True, type=int, help='revisão observada')
    block.add_argument('--request-id', required=True, help='chave idempotente do bloqueio')
    block.add_argument('--reason', required=True, help='motivo da pausa')
    unblock = commands.add_parser('unblock', add_help=False, help='retirar pausa administrativa de uma execução bloqueada')
    unblock.add_argument('--run-id', required=True, help='UUID da execução')
    unblock.add_argument('--expected-revision', required=True, type=int, help='revisão observada')
    unblock.add_argument('--request-id', required=True, help='chave idempotente do desbloqueio')
    unblock.add_argument('--reason', required=True, help='motivo da retirada da pausa')
    args = parser.parse_args(argv)
    try:
        required_operation = (f'MIGRATE_V{args.to}' if args.command == 'migrate'
                              else 'BLOCK_PENDING' if args.command == 'block'
                              else 'UNBLOCK_RUN')
        if required_operation not in context['allowed_operations']:
            raise AuthorizationError('Operação exige a entrada administrativa protegida.')
        core = CoreService(SQLiteStore(context['db_path']))
        if args.command == 'migrate':
            result = core.migrate(int(args.to), context=context)
        elif args.command == 'block':
            result = core.block(args.run_id, args.expected_revision, args.request_id, args.reason, context=context)
        else:
            result = core.unblock(args.run_id, args.expected_revision, args.request_id, args.reason, context=context)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except AuthorizationError:
        print(json.dumps(dict(decision='DENY', reason_code='AUTHORIZATION_REQUIRED',
            message='Operação exige a entrada administrativa protegida.',
            next_action='Use o controlador local autorizado.'), ensure_ascii=False))
        return 3
    except ConflictError as error:
        print('Conflito na operação administrativa: ' + str(error), file=sys.stderr)
        return 4
    except (CoreError, OSError) as error:
        print('Não foi possível concluir a operação administrativa: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
