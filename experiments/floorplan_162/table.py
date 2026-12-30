"""Print the table of RESULTS.md from ``data/rows.jsonl``: ``python table.py [ROWS]``."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROWS = Path(__file__).parent / "data" / "rows.jsonl"


def cell(r: dict) -> str:
    if r.get("crash"):
        return "refused"
    if r.get("illegal"):
        return "ILL"
    if not r["vias"] and r["routed"]["signal_open"] > 20:
        return "router stopped"
    extra = sum(r["errors_over_human"].values())
    return f"{r['routed']['signal_open']}" + (f" + {extra} err" if extra else "")


def num(v) -> str:
    return "-" if v is None else f"{v:.1f}"


if __name__ == "__main__":
    print(
        "| set | board | arm | signal open | ground open | vias | decap mm | loop mm | crossings |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    rows = Path(sys.argv[1]) if len(sys.argv) > 1 else ROWS
    for r in map(json.loads, rows.read_text().splitlines()):
        routed = not (r.get("illegal") or r.get("crash"))
        ground, vias = (r["routed"]["ground_open"], r["vias"]) if routed else ("-", "-")
        print(
            f"| {r['set']} | {r['board']} | {r['arm']} | {cell(r)} | {ground} | {vias} | "
            f"{num(r.get('decap_pin_mm'))} | {num(r.get('decap_loop_mm'))} | {r.get('crossings', '-')} |"
        )
