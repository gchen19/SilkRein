#!/usr/bin/env python3
"""Census of the report-only composition detectors (issue #158).

Counts ``composition_report`` findings per detector over groups of sheets, so
a change to a detector or a tolerance is judged against the hand-drawn
references (which should score low) and the generated sheets:

    python scripts/composition_census.py                 # the four stock groups
    python scripts/composition_census.py --json out.json # ... and every finding
    python scripts/composition_census.py a.kicad_sch b.kicad_sch

Stock groups, relative to ``kicad_mcp/tests``, and the population each belongs
to (``POPULATION``; printed as a column and written to ``--json``):

* ``hand_wired``     — human reference. ``datasets/hand_authored_references/*/
  hand_wired.kicad_sch``: the emitter's first pass redrawn by hand in KiCad.
  The only human control in the repository.
* ``good_placement`` — generated output. ``.../good_placement.kicad_sch`` is the
  scaffold project's generated sheet beside a hand-placed BOARD; the "good
  placement" in its name is the board's. It is classified as generated output
  (owner decision on #158), never as a hand-drawn schematic reference, and is
  kept as its own row only so its counts are not folded into another group's.
* ``seed``           — generated output. ``.../{initial,autoplaced}.kicad_sch``
  (the emitter's first pass).
* ``golden``         — generated output. ``goldens/sch_gd_emit/*.canon.sch``.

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


#: Which population a stock group is. ``good_placement`` is generated output by
#: owner decision (#158): a detector that reads low on ``hand_wired`` and high
#: here is separating a human from the emitter, not two kinds of human drawing.
HUMAN, GENERATED = "human reference", "generated output"
POPULATION = {
    "hand_wired": HUMAN,
    "good_placement": GENERATED,
    "seed": GENERATED,
    "golden": GENERATED,
}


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
    head = "| group | population | sheets | " + " | ".join(kinds) + " |"
    lines = [head, "|---|---|---|" + "---|" * len(kinds)]
    for name, res in results.items():
        cells = [f"{res['counts'][k]} / {res['examined'][k]} ({res['sheets_hit'][k]})"
                 for k in kinds]
        lines.append(f"| {name} | {res.get('population', 'not classified')} | "
                     f"{res['sheets']} | " + " | ".join(cells) + " |")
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
    for n, res in results.items():
        if n in POPULATION:
            res["population"] = POPULATION[n]
    print(table(results))
    for name, res in results.items():
        for e in res["errors"]:
            print(f"unread [{name}] {e['sheet']}: {e['error']}", file=sys.stderr)
    if args.json:
        args.json.write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
