#!/usr/bin/env python3
"""Census of the report-only composition detectors (issue #158).

Counts ``composition_report`` findings per detector over groups of sheets, so
a change to a detector or a tolerance is judged against the hand-drawn
references (which should score low) and the emit goldens:

    python scripts/composition_census.py                 # the four stock groups
    python scripts/composition_census.py --json out.json # ... and every finding
    python scripts/composition_census.py a.kicad_sch b.kicad_sch

Stock groups, relative to ``kicad_mcp/tests``:

* ``hand_wired``     — ``datasets/hand_authored_references/*/hand_wired.kicad_sch``:
  the emitter's first pass redrawn by hand in KiCad. The human control.
* ``good_placement`` — ``.../good_placement.kicad_sch``: the project sheet beside a
  hand-placed BOARD. Most fixture READMEs call it a generated scaffold, so do
  not read it as a hand-drawn schematic.
* ``seed``           — ``.../{initial,autoplaced}.kicad_sch`` (the emitter's first pass)
* ``golden``         — ``goldens/sch_gd_emit/*.canon.sch``

A hand reference is read with its ``spec.json`` (``--no-spec`` infers
instead); goldens have no spec beside them and are always inferred.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import kicad_mcp  # first: it puts the silkroute packages on sys.path

TESTS = Path(kicad_mcp.__file__).resolve().parents[1] / "tests"
HAND = TESTS / "datasets" / "hand_authored_references"


def _group(names: tuple[str, ...]) -> list[Path]:
    return sorted(p for n in names for p in HAND.glob(f"*/{n}.kicad_sch"))


def stock_groups() -> dict[str, list[Path]]:
    return {
        "hand_wired": _group(("hand_wired",)),
        "good_placement": _group(("good_placement",)),
        "seed": _group(("initial", "autoplaced")),
        "golden": sorted((TESTS / "goldens" / "sch_gd_emit").glob("*.canon.sch")),
    }


def _reporter():
    from silkroute.schematic.authoring.sch import composition_report
    return composition_report


def census(paths: list[Path], *, use_spec: bool) -> dict:
    kinds, composition_report = _reporter().KINDS, _reporter().composition_report
    rows, errors = [], []
    for p in paths:
        spec = None
        sp = p.parent / "spec.json"
        if use_spec and sp.is_file():
            spec = json.loads(sp.read_text())
        try:
            rep = composition_report(p, spec)
        except Exception as e:  # a census reports what it could not read
            errors.append({"sheet": f"{p.parent.name}/{p.name}", "error": f"{type(e).__name__}: {e}"})
            continue
        rows.append({"sheet": f"{p.parent.name}/{p.name}", **rep})
    return {
        "sheets": len(rows),
        "errors": errors,
        "counts": {k: sum(r["counts"][k] for r in rows) for k in kinds},
        "examined": {k: sum(r["examined"][k] for r in rows) for k in kinds},
        "sheets_hit": {k: sum(1 for r in rows if r["counts"][k]) for k in kinds},
        "rows": rows,
    }


def table(results: dict[str, dict]) -> str:
    kinds = _reporter().KINDS
    head = "| group | sheets | " + " | ".join(kinds) + " |"
    lines = [head, "|---|---|" + "---|" * len(kinds)]
    for name, res in results.items():
        cells = [f"{res['counts'][k]} / {res['examined'][k]} ({res['sheets_hit'][k]})"
                 for k in kinds]
        lines.append(f"| {name} | {res['sheets']} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Cells: findings / items examined (sheets with at least one finding).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sheets", nargs="*", type=Path)
    ap.add_argument("--no-spec", action="store_true",
                    help="ignore spec.json beside a sheet; infer decouplers and connectors")
    ap.add_argument("--json", type=Path, help="write every finding here")
    args = ap.parse_args(argv)
    groups = {"given": args.sheets} if args.sheets else stock_groups()
    results = {n: census(ps, use_spec=not args.no_spec) for n, ps in groups.items()}
    print(table(results))
    for name, res in results.items():
        for e in res["errors"]:
            print(f"unread [{name}] {e['sheet']}: {e['error']}", file=sys.stderr)
    if args.json:
        args.json.write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
