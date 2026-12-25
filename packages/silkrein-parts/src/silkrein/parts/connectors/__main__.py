"""CLI entry for connector generation.

  python -m silkrein.parts.connectors list
    Print the connector families this tool supports.

  python -m silkrein.parts.connectors generate FAMILY PINCOUNT \\
                                          [--out DIR] [--pitch P] [--rows R]
                                          [--no-mount-tabs]
    Emit .kicad_mod + .kicad_sym for the requested connector. Mirrors the
    MCP ``generate_connector`` tool.
"""
from __future__ import annotations

import argparse
import json
import sys

from silkrein.core.module_command import python_m
from silkrein.parts.connectors import generate_connector, supported_families


def _cmd_list(args: argparse.Namespace) -> int:
    for f in supported_families():
        print(f)
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    kwargs: dict = {}
    if args.pitch is not None:
        kwargs["pitch_mm"] = args.pitch
    if args.rows is not None:
        kwargs["rows"] = args.rows
    if args.no_mount_tabs:
        kwargs["include_mount_tabs"] = False
    result = generate_connector(
        args.family, args.pincount, out_dir=args.out, **kwargs,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.parts.connectors"),
        description="Parametric SMT + THT connector generators.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    lst = sub.add_parser("list", help="print supported connector families")
    lst.set_defaults(func=_cmd_list)

    gen = sub.add_parser(
        "generate", help="emit .kicad_mod + .kicad_sym for a connector",
    )
    gen.add_argument("family", help="connector family (e.g. JST_PH / PIN_HEADER)")
    gen.add_argument("pincount", type=int, help="signal pin count (excludes mount tabs)")
    gen.add_argument("--out", help="output directory (default: ./kicad_mcp_connectors/<name>/)")
    gen.add_argument("--pitch", type=float, help="override canonical pitch in mm")
    gen.add_argument("--rows", type=int, help="rows for pin headers (1 or 2)")
    gen.add_argument("--no-mount-tabs", action="store_true",
                     help="JST only: suppress the mechanical mount tabs")
    gen.set_defaults(func=_cmd_generate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
