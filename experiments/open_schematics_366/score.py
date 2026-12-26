"""Draw the fetched DEV circuits with the rule layout and say what came out (#366).

    python corpus.py fetch DIR
    python score.py DIR OUT --jobs 4 > scores.jsonl

One line per circuit: drawn or declined and why, whether KiCad's netlist of the sheet is the
spec's, its ERC errors, the rules missed, the faults counted, the nets that names alone join, how
many nets are on buses, how many nets are written with the name that KiCad made up (none of those
may be on a bus, O7), what the owner's checks O16 to O20 find on the sheet file (``owner_faults``),
and how many groups of like channels there are and how many of them are drawn alike.
``OUT/<id>/rule.kicad_sch`` is the sheet, on its page as ``build_project`` writes it.
``--only dev007 dev082`` draws those alone.
Run it on an idle machine: a drawing has a time limit, and a busy machine meets it early
(``cut_short`` is then ``deadline``, and the sheet is the best found by that time). ``errors``: what
a try ran into before the one that is drawn, which hides that the sheet could be better.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

_CHECKS = Path(__file__).resolve().parents[1] / "rule_layout"


def owner_faults(sheet: Path, spec: dict) -> dict:
    """``{rule: what it finds}`` for the rules O16 to O20 that the sheet misses; one that could not
    be checked says so."""
    sys.path[:0] = [p for p in [str(_CHECKS)] if p not in sys.path]
    from owner_rules import SUPPORT
    from owner_rules_support import check
    found = check(sheet, spec)
    return {rule: [f["what"] for f in said["findings"]] if said["checked"]
            else [f"not checked: {said['why']}"] for rule, key in SUPPORT.items()
            if not (said := found[key])["checked"] or said["findings"]}


def score(out: Path, seconds: float, folder: Path) -> dict:
    """Draw one circuit, in its own directory of ``out``."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    from silkrein.core.cli import find_kicad_cli
    from silkrein.schematic.authoring.rule_layout import MAX_PARTS
    from silkrein.schematic.authoring.rule_layout.net_use import is_auto_name
    from silkrein.schematic.authoring.sch.rule_bridge import draw_sheet, layout_spec
    from silkrein.schematic.authoring.sch.uuids import sheet_uuid_for
    spec = json.loads((folder / "spec.json").read_text())
    said = {"id": folder.name, "parts": len({p["ref"] for p in spec["parts"]})}
    start = time.monotonic()
    try:
        home = out / folder.name
        home.mkdir(parents=True, exist_ok=True)
        sheet, erc = home / "rule.kicad_sch", home / "erc.json"
        for old in (sheet, erc):                 # of an earlier run
            old.unlink(missing_ok=True)
        drawn = draw_sheet(layout_spec(spec), sheet, sheet_uuid=sheet_uuid_for("rule"),
                           project="rule", max_parts=MAX_PARTS, max_seconds=seconds)
        said["seconds"] = round(time.monotonic() - start, 1)
        report = drawn.report
        if drawn.drawing is None:
            return {**said, "result": "declined", "why": report.declined}
        nets = [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]]
        same = check_netlist_partition(sheet, nets)
        subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                        "-o", str(erc), str(sheet)], capture_output=True, timeout=120, check=False)
        errors = collections.Counter(v["type"] for s in json.loads(erc.read_text())["sheets"]
                                     for v in s["violations"])
        on_bus = {n for members, *_ in drawn.drawing.buses for n in members}
        written = {n for n, *_ in drawn.drawing.labels} | on_bus
        return {**said, "result": "drawn", "netlist_ok": same.get("ok"), "erc": dict(errors),
                "cut_short": report.cut_short,
                "errors": list(report.retries),
                "missed": [m.id for m in report.missed],
                "owner_faults": owner_faults(sheet, spec),
                "undecided": [text for r in report.rules for text in r.undecided],
                "unknown_parts": len(report.unknown),
                "boxes": {b.ref: b.why for b in report.substitutions if b.how == "box"},
                "joined_by_name": list(report.joined_by_name),
                "like_groups": len(report.like), "drawn_alike": sum(ok for _r, ok in report.like),
                "unlike": [list(refs) for refs, ok in report.like if not ok],
                "buses": len(drawn.drawing.buses), "bus_names": len(on_bus),
                "made_up_names": sum(map(is_auto_name, written)),
                "faults": {k: v for k, v in report.faults.items() if v},
                "sheet_sha256": hashlib.sha256(sheet.read_bytes()).hexdigest()[:16]}
    except Exception as e:                       # one circuit that crashes is a result too
        return {**said, "result": "crashed", "why": f"{type(e).__name__}: {e}"[:300]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("circuits", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--seconds", type=float, default=120)
    parser.add_argument("--only", nargs="+", metavar="ID")
    a = parser.parse_args()
    folders = sorted(p.parent for p in a.circuits.glob("dev*/spec.json")
                     if not a.only or p.parent.name in a.only)
    with ProcessPoolExecutor(a.jobs) as pool:
        for said in pool.map(partial(score, a.out, a.seconds), folders):
            print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
