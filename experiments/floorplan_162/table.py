"""Print the table of RESULTS.md from ``data/rows.jsonl``: ``python table.py``."""

from __future__ import annotations

import json
from pathlib import Path

ROWS = Path(__file__).parent / "data" / "rows.jsonl"


def cell(r: dict) -> str:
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
    for r in map(json.loads, ROWS.read_text().splitlines()):
        routed = not r.get("illegal")
        ground, vias = (r["routed"]["ground_open"], r["vias"]) if routed else ("-", "-")
        print(
            f"| {r['set']} | {r['board']} | {r['arm']} | {cell(r)} | {ground} | {vias} | "
            f"{num(r['decap_pin_mm'])} | {num(r['decap_loop_mm'])} | {r['crossings']} |"
        )
