#!/usr/bin/env python3
"""Runner de desenvolvimento e verificação 100% Python 3 stdlib para o UDH."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]


def _strip_separator(tokens: list[str]) -> list[str]:
    if tokens and tokens[0] == '--':
        return tokens[1:]
    return list(tokens)


def _run(cmd: list[str], *, default_tmpdir: bool = False) -> int:
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if default_tmpdir and not env.get('TMPDIR'):
        env['TMPDIR'] = str(REPO_ROOT / 'bootstrap' / 'slice1')
    completed = subprocess.run(cmd, cwd=REPO_ROOT, env=env, check=False)
    return int(completed.returncode)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='scripts/dev.py',
        description='Runner stdlib-only de desenvolvimento e verificação do UDH.',
    )
    commands = parser.add_subparsers(dest='command', required=True, title='comandos')

    test_cmd = commands.add_parser('test', help='executar suíte complementar unittest (ou alvo explícito)')
    test_cmd.add_argument('args', nargs=argparse.REMAINDER, help='argumentos opcionais para unittest')

    commands.add_parser('structure', help='executar testes de guarda estrutural e CLI unificada')

    conf_cmd = commands.add_parser('conformance', help='executar preflight doctor --conformance')
    conf_cmd.add_argument(
        '--adapter',
        choices=('pi', 'opencode', 'all'),
        default='all',
        help='adaptador alvo (padrão: all)',
    )

    commands.add_parser('pocs', help='executar POCs fundacionais (python3 -m udh.execution.poc)')

    images_cmd = commands.add_parser('images', help='construir imagens OCI locais offline')
    images_cmd.add_argument(
        '--target',
        choices=('all', 'provision', 'pi', 'opencode', 'artifact'),
        default='all',
        help='alvo de construção OCI (padrão: all)',
    )

    web_cmd = commands.add_parser('web', help='iniciar interface web guiada local (udh.app web)')
    web_cmd.add_argument('args', nargs=argparse.REMAINDER, help='argumentos encaminhados para udh.app web')

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == 'test':
        rest = _strip_separator(args.args)
        has_explicit_target = any(not token.startswith('-') for token in rest)
        if has_explicit_target:
            cmd = [sys.executable, '-m', 'unittest', *rest]
        else:
            cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', *rest]
        return _run(cmd, default_tmpdir=True)
    if args.command == 'structure':
        return _run([sys.executable, '-m', 'unittest', 'tests.test_repo_structure', 'tests.test_app_cli'])
    if args.command == 'conformance':
        return _run([sys.executable, '-m', 'udh', 'doctor', '--conformance', '--adapter', args.adapter])
    if args.command == 'pocs':
        return _run([sys.executable, '-m', 'udh.execution.poc'])
    if args.command == 'images':
        return _run([sys.executable, str(REPO_ROOT / 'runtime' / 'build_image.py'), '--target', args.target])
    if args.command == 'web':
        rest = _strip_separator(args.args)
        return _run([sys.executable, '-m', 'udh.app', 'web', *rest])
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
