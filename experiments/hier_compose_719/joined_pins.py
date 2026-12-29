"""Crossings of a block against its joined pins and its parts (#719).

    python joined_pins.py RUNS_DIR CORPUS_DIR

A joined pin is a pin on a signal net that has two or more pins inside the block. Repeated blocks
count once. Reads the ``PROJECT.PLAN.2000.json`` runs and ``plans/``.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NAMES = {"cx": "complex_hierarchy", "mu": "multichannel", "pi": "pic_programmer",
         "co": "kit_dev_coldfire_xilinx_5213"}
RAIL = re.compile(r"[+-]?\d*V\d*$|[+-]\d|.*GND|V(CC|DD|SS|IN|PP|BUS)|-?VAA|\+", re.I)
BAD = 3


def joined(nets: list, refs: set) -> int:
    """The pins of ``refs`` that the block's own signal wires have to join."""
    held = [sum(r in refs for r, _p in n["nodes"]) for n in nets
            if not RAIL.match(n["name"].split("/")[-1])]
    return sum(k for k in held if k > 1)


def points(runs: Path, corpus: Path) -> list[tuple[int, int, int]]:
    """``(joined pins, parts, crossings)`` of every distinct block."""
    out = []
    for run in sorted(runs.glob("*.2000.json")):
        short, plan, _ = run.stem.split(".")
        nets = json.loads((corpus / NAMES[short] / "spec.json").read_text())["nets"]
        said = json.loads((Path(__file__).parent / "plans" / f"{NAMES[short]}.{plan}.json").read_text())
        refs = {(s["name"], b["name"]): set(b["parts"]) for s in said["sheets"] for b in s["blocks"]}
        out += [(joined(nets, refs[b["sheet"], b["block"]]), b["parts"],
                 (b.get("faults") or {}).get("crossing", 0))
                for b in json.loads(run.read_text())["sheets"] if not b.get("like")]
    return out


def table(title: str, bins: list, pts: list, at: int) -> None:
    """One row for each bin of column ``at``."""
    print(f"| {title} | blocks | with more than {BAD} crossings |\n|---|---|---|")
    for lo, hi in bins:
        got = [p[2] for p in pts if lo <= p[at] <= hi]
        print(f"| {lo}–{hi} | {len(got)} | {sum(c > BAD for c in got)} |")


if __name__ == "__main__":
    data = points(Path(sys.argv[1]), Path(sys.argv[2]))
    table("joined pins", [(0, 10), (11, 20), (21, 30), (31, 40)], data, 0)
    table("parts", [(1, 5), (6, 9), (10, 12), (13, 15)], data, 1)
