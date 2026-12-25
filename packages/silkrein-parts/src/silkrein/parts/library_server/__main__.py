"""CLI entry for the KiCad HTTP library server.

  python -m silkrein.parts.library_server serve [--library-dir DIR] [--host H]
                                           [--port P] [--token T]
    Start the HTTP server.  Blocks until SIGINT.

  python -m silkrein.parts.library_server install [--library-dir DIR]
                                             [--server-url URL] [--token T]
    Write the .kicad_httplib config and print the lib-table rows the user
    needs to paste into KiCad's Manage Symbol/Footprint Libraries dialogs.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from silkrein.core.module_command import python_m
from silkrein.parts.library_server import PartsHttpServer
from silkrein.parts.library_server.installer import build_install_plan, emit_install_help

DEFAULT_LIBRARY_DIR = Path.home() / ".kicad_mcp_library"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8088


def _cmd_serve(args: argparse.Namespace) -> int:
    library_dir = Path(args.library_dir).expanduser()
    library_dir.mkdir(parents=True, exist_ok=True)
    server = PartsHttpServer(
        library_dir=library_dir,
        host=args.host, port=args.port, token=args.token,
    )
    server.start()
    print(f"kicad-mcp HTTP library server: {server.url}", flush=True)
    print(f"  library_dir: {library_dir}", flush=True)
    if args.token:
        print("  auth: Token <REDACTED>", flush=True)
    else:
        print("  auth: none", flush=True)
    print("  catalog reload: per-request", flush=True)
    print("  ^C to stop", flush=True)
    try:
        server._thread.join()  # noqa: SLF001 — internal access OK for CLI
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    library_dir = Path(args.library_dir).expanduser()
    plan = build_install_plan(
        library_dir,
        server_url=args.server_url, token=args.token,
    )
    print(f"Wrote {plan.httplib_path}\n")
    print(emit_install_help(plan))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.parts.library_server"),
        description="KiCad HTTP-library server for kicad-mcp generated parts.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    srv = sub.add_parser("serve", help="run the HTTP library server")
    srv.add_argument(
        "--library-dir", default=str(DEFAULT_LIBRARY_DIR),
        help=f"directory containing catalog.json + shared library files "
             f"(default: {DEFAULT_LIBRARY_DIR})",
    )
    srv.add_argument("--host", default=DEFAULT_HOST,
                     help=f"bind host (default: {DEFAULT_HOST})")
    srv.add_argument("--port", type=int, default=DEFAULT_PORT,
                     help=f"bind port (default: {DEFAULT_PORT}; 0 = auto)")
    srv.add_argument("--token", default=None,
                     help="require Authorization: Token <TOKEN> on every request")
    srv.set_defaults(func=_cmd_serve)

    inst = sub.add_parser(
        "install",
        help="emit .kicad_httplib + lib-table rows for the user to paste into KiCad",
    )
    inst.add_argument("--library-dir", default=str(DEFAULT_LIBRARY_DIR))
    inst.add_argument("--server-url", default=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}",
                      help=f"URL where the server runs (default: http://{DEFAULT_HOST}:{DEFAULT_PORT})")
    inst.add_argument("--token", default=None,
                      help="if the server requires a token, bake it into the .kicad_httplib")
    inst.set_defaults(func=_cmd_install)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
