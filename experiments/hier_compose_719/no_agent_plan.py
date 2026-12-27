"""Block plans with no agent, the baseline for the agent's plans (#719).

    python no_agent_plan.py SPEC OUT.json

Inside each sheet of the spec every chip takes the parts it reaches first (``around_chips`` of
#741); a group over 15 parts is cut in reference order, and small leftovers share a block.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "multisheet_backtest_741"))
import measure  # noqa: E402

MAX = 15
RAIL = re.compile(r"[+-]?\d*V|[+-]\d|.*GND|V(CC|DD|SS|IN|PP|BUS)|-?VAA", re.I)


def plan(spec: dict) -> dict:
    """The sheets of the spec, each with its blocks."""
    where = {p["ref"]: p.get("sheet") or "main" for p in spec["parts"]}
    pins = {p["ref"]: measure.symbol_pins(spec["_lib_symbols"].get(p["symbol"], ""))
            for p in spec["parts"]}
    power = {n["name"] for n in spec["nets"] if RAIL.match(n["name"].split("/")[-1])}
    return {"sheets": [{"name": s, "blocks": _blocks(s, {r for r in where if where[r] == s},
                                                     spec["nets"], pins, power)}
                       for s in dict.fromkeys(where.values())], "net_names": {}, "by": "rule"}


def _blocks(sheet, mine, nets, pins, power) -> list:
    if len(mine) <= MAX:
        return [{"name": sheet, "parts": sorted(mine)}]
    nets = [{"name": n["name"], "nodes": [x for x in n["nodes"] if x[0] in mine]} for n in nets]
    chip = measure.around_chips(dict.fromkeys(mine, sheet), pins, nets, power)
    groups, rest, out = {}, [], []
    for r in sorted(mine):
        groups.setdefault(chip.get(r, "rest"), []).append(r)
    for name, refs in groups.items():
        if len(refs) < 3 and pins.get(refs[0], 0) < measure.CHIP_PINS:
            rest += refs
        else:
            out += [(name, refs[i:i + MAX]) for i in range(0, len(refs), MAX)]
    out += [("rest", rest[i:i + MAX]) for i in range(0, len(rest), MAX)]
    seen: dict = {}
    named = []
    for name, refs in out:
        seen[name] = seen.get(name, 0) + 1
        named.append({"name": name if seen[name] == 1 else f"{name} {seen[name]}", "parts": refs})
    return named


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(json.dumps(plan(json.loads(Path(sys.argv[1]).read_text())),
                                            indent=1) + "\n")
