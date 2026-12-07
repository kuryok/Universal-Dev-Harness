"""Entrypoint de módulo para `python3 -m udh.web`."""
from .server import main

if __name__ == '__main__':
    raise SystemExit(main())
