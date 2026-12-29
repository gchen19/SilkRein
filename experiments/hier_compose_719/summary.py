"""Reduce the JSON of ``compose.py`` runs to ``results.json`` and print the table (#719).

    python summary.py OUT.json RUN.json...        a run is named PROJECT.PLAN.EVALS.json,
    and its project is in the folder of that name beside it
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

WORST = 3          # a block with more crossings than this counts as a bad one


def row(path: Path) -> dict:
    """The counts of one run; no circuit data."""
    run = json.loads(path.read_text())
    project, plan, evals = path.stem.split(".")
    blocks = run["sheets"]
    crossings = [(b.get("faults") or {}).get("crossing", 0) for b in blocks]
    others: dict = {}
    for b in blocks:
        for kind, n in (b.get("faults") or {}).items():
            if kind != "crossing":
                others[kind] = others.get(kind, 0) + n
    return {
        "project": project, "plan": plan, "evals": int(evals), "parts": run["parts"],
        "blocks": len(blocks), "drawn_once": sum(1 for b in blocks if not b.get("like")),
        "seconds": run["total_seconds"], "cpu_seconds": run["cpu_seconds"],
        "netlist_ok": run["netlist"].get("ok"), "erc_errors": run["erc_errors"],
        "erc_warnings": run["erc_warnings"], "parts_not_drawn": run["parts_not_drawn"],
        "crossings": sum(crossings), "blocks_over_3": sum(1 for c in crossings if c > WORST),
        "other_faults": others, "root_crossings": len(run["root"]["wire_crossings"]),
        "names_between_blocks": sum(b["near"] for b in blocks),
        "unnamed_labels": sum(len(re.findall(r'_?label "[^"]*Net-\(', f.read_text()))
                              for f in path.with_suffix("").glob("*.kicad_sch")),
        "blocks_cut_short": sum(1 for b in blocks if b.get("cut_short")),
    }


def main(out: str, runs: list[str]) -> None:
    rows = sorted((row(Path(r)) for r in runs), key=lambda r: (r["evals"], r["project"], r["plan"]))
    Path(out).write_text(json.dumps(rows, indent=1) + "\n")
    print("| project | plan | effort | blocks (drawn) | time | netlist | ERC errors "
          "| crossings | blocks over 3 | names between blocks | unnamed labels | root crossings |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        ok = "equal" if r["netlist_ok"] and not r["parts_not_drawn"] else "**NOT equal**"
        print(f"| {r['project']} ({r['parts']}) | {r['plan']} | {r['evals']} "
              f"| {r['blocks']} ({r['drawn_once']}) | {r['seconds']:.0f} s | {ok} "
              f"| {sum(r['erc_errors'].values())} | {r['crossings']} | {r['blocks_over_3']} "
              f"| {r['names_between_blocks']} | {r['unnamed_labels']} | {r['root_crossings']} |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
