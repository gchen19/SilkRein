"""Which boards have the rules that the pilot's own boards did not need (#1054, causes)?

    facts.py <out.jsonl> [--jobs 6]

One row for each board of the development half and of ``outside.json``. The held-out half is not
read: it stays unseen for a later test with new agents.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

import backtest as bt
from silkrein.layout.authoring.pcb.router_brief import sets
from silkrein.layout.authoring.pcb.router_brief.problem import problem
from silkrein.route.explain_errors import class_values, classes_of


def facts(p: dict, v) -> dict:
    """How many things of each kind on the board need each rule."""
    m, nets = p["minima"], p["nets"]
    hole = m["min_hole_clearance"]
    raw = [class_values(classes_of(n["name"], v.rules), v.rules) for n in nets]
    def asked(pad: dict) -> float:
        return pad.get("clearance") or nets[pad["net"]]["clearance"]
    copper = [q for q in p["pads"] if q["layers"] and q["net"] >= 0]
    plated = [q for q in copper if q.get("plated")]
    return {
        "connections": len(p["connections"]), "nets": len(nets), "pads": len(p["pads"]),
        "layers": len(p["layers"]),
        "signal_layers": sum(x["signals_allowed"] for x in p["layers"]),
        "mask_wider": sum(q.get("mask_margin", 0) > asked(q) + 1e-6 for q in copper),
        "mask_widest": max((q.get("mask_margin", 0) for q in copper), default=0),
        "ring_raised": sum(c["via_diameter"] + 1e-6 < n["via_diameter"]
                           for c, n in zip(raw, nets, strict=True)),
        "via_hole_rules": sum((n["via_diameter"] - n["via_drill"]) / 2 + n["clearance"]
                              < hole - 1e-6 for n in nets),
        "pad_hole_rules": sum((min(q["copper"]["size"]) - min(q["drill"])) / 2 + asked(q)
                              < hole - 1e-6 for q in plated),
        "bare_holes": sum(not q["layers"] for q in p["pads"]),
        "keepouts": sum(bool({"tracks", "vias"} & set(k["bars"])) for k in p["keepouts"]),
        "cutouts": len(p["cutouts"]), "closed": p["outline_is_closed"],
        "own_clearance": sum("clearance" in q for q in copper),
        "graphics": len(p["existing"]["graphics"]), "custom": p["custom_rules_not_in_this_file"],
        "signal_pours": len({z["net"] for z in p["zones"] if set(z["layers"]) & {
            x["name"] for x in p["layers"] if x["signals_allowed"]}}),
        "forecast_open": sets.nets_set(v, 0)["connections"]}


def one(job: tuple[str, str]) -> dict:
    pcb = Path(job[0])
    row = {"board": pcb.parent.name, "list": pcb.parent.parent.name}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            v = bt.stripped_view(pcb, Path(tmp))
            return row | facts(problem(v), v)
    except Exception as exc:                        # a board that cannot be read is not chosen
        return row | {"error": f"{type(exc).__name__}: {exc}"[:200]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    jobs = [j for name in ("corpus.json", "outside.json")
            for j in bt.board_files(HERE.parent / name)
            if name == "outside.json" or bt.half(j[1]) == "dev"]
    with ProcessPoolExecutor(a.jobs) as pool, a.out.open("w") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
