"""CLI entry for datasheet acquisition.

Two subcommands:

  python -m silkrein.parts.datasheets fetch <part> <manufacturer> [--out PATH]
    Fetch one datasheet PDF by (part_number, manufacturer).

  python -m silkrein.parts.datasheets corpus [--tier ...] [--dry-run] [--overwrite]
    Walk tests/datasets/phase_10b/ and download missing datasheets per
    committed meta.json. Writes resolver-chosen URLs back to the meta.json
    under datasheet_url_hint on success so future runs hit the cache.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from silkrein.core.module_command import python_m
from silkrein.parts.datasheets import fetch_datasheet, populate_corpus


def _cmd_fetch(args: argparse.Namespace) -> int:
    out = Path(args.out) if args.out else Path(f"{args.part}.pdf")
    result = fetch_datasheet(
        args.part, args.manufacturer, out,
        url_hint=args.url, overwrite=args.overwrite,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


def _cmd_corpus(args: argparse.Namespace) -> int:
    tiers = args.tier or None
    skip = args.skip_tier or ["pathological"]
    results = populate_corpus(
        corpus_root=args.corpus_root,
        tiers=tiers, skip_tiers=skip,
        write_url_hints=not args.no_hint_write,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
    )
    ok = sum(1 for r in results if r.ok)
    for r in results:
        status = "OK" if r.ok else "FAIL"
        size = f"{r.bytes_written//1024}KB" if r.bytes_written else "-"
        detail = (
            r.url or r.error or ""
        )[:90]
        print(f"{status:4} {r.tier:14} {r.slug:30} {size:>6}  {detail}")
    print()
    print(f"{ok}/{len(results)} downloaded")
    return 0 if ok == len(results) else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.parts.datasheets"),
        description="Fetch datasheet PDFs by manufacturer URL pattern.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    fetch = sub.add_parser("fetch", help="fetch one datasheet")
    fetch.add_argument("part", help="part number, e.g. LM358")
    fetch.add_argument("manufacturer", help="e.g. 'Texas Instruments'")
    fetch.add_argument("--out", help="output PDF path (defaults to <part>.pdf)")
    fetch.add_argument("--url", help="explicit URL (bypasses resolver)")
    fetch.add_argument("--overwrite", action="store_true",
                       help="re-download even if out path exists")
    fetch.set_defaults(func=_cmd_fetch)

    corpus = sub.add_parser(
        "corpus", help="populate tests/datasets/phase_10b corpus",
    )
    corpus.add_argument("--corpus-root",
                        help="corpus root (default: committed phase_10b path)")
    corpus.add_argument("--tier", action="append",
                        help="only this tier (may repeat)")
    corpus.add_argument("--skip-tier", action="append",
                        help="skip this tier (may repeat; default: pathological)")
    corpus.add_argument("--dry-run", action="store_true",
                        help="resolve + report without downloading")
    corpus.add_argument("--overwrite", action="store_true",
                        help="re-download parts with existing datasheet.pdf")
    corpus.add_argument("--no-hint-write", action="store_true",
                        help="do not patch meta.json's datasheet_url_hint")
    corpus.set_defaults(func=_cmd_corpus)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
