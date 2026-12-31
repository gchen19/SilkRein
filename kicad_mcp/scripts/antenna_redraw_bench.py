#!/usr/bin/env python3
"""Draw a committed antenna board again with ``construct_antenna`` and solve both (#1085).

The board is the 2.4 GHz inverted-F that ``openems_synthesize_ifa`` wrote, kept as a test
fixture. ``design/antenna_redraw_1085/ble_ifa.json`` is the same copper as a drawing. Both
boards go through the same engine with the same call, so what is left between them is what the
construction kit adds: its file, its port, its laminate. The rule and the results are in
``design/antenna_redraw_1085_2026-12-31.md``.

    antenna_redraw_bench.py copper                          # no solver
    antenna_redraw_bench.py solve --engine emerge           # antenna_estimate, minutes
    antenna_redraw_bench.py solve --engine openems          # the gate, 20 min a board
    antenna_redraw_bench.py scatter                         # what 0.001 mm does to EMerge
    antenna_redraw_bench.py tune                            # from wrong lengths; EMerge
    antenna_redraw_bench.py report

One solve at a time on a machine.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the silkrein packages on the path)
from silkrein.em.openems.antenna_estimate import (
    BENCH,
    _reading,
    _request,
    antenna_estimate,
    board_model,
    emerge_solve,
)
from silkrein.em.openems.antenna_kit_tool import construct_antenna

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "design" / "antenna_redraw_1085"
FIRST = ROOT / "kicad_mcp" / "tests" / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"
BAND_HZ, BAR_DB = [2.4e9, 2.4835e9], -10.0
F0_HZ = sum(BAND_HZ) / 2
#: The laminate left round the ground, mm. The committed board has none, which the kit does not
#: draw: ``flush`` is as near as it comes, and ``default`` is the kit's own margin, at which KiCad's
#: DRC passes the board as it was written.
RIMS = {"flush": 0.001, "rim": 0.35, "default": 0.5}
BOARDS = ("committed", *RIMS)
#: Where ``tune`` starts, mm; the committed board has 18.1355 and 4.2838.
WRONG = {"arm": 15.0, "tap": 2.8}
PORT = {"committed": {"at": [5.7838, 10.0], "width_mm": 2.9493, "axis": "x"}}


def drawing(rim: float) -> dict:
    spec = json.loads((HOME / "ble_ifa.json").read_text())
    spec["params"]["rim"] = spec["substrate"]["edge_mm"] = rim
    spec["board_mm"] = [35 + 2 * rim, 28.9802 + rim]
    return spec


def board(which: str, where: Path) -> tuple[Path, dict]:
    """The board in a directory of its own, since the gate writes beside it, and its port."""
    out = where / f"{which}.kicad_pcb"
    if which == "committed":
        shutil.copy(FIRST, out)
        return out, PORT[which]
    made = construct_antenna(str(out), [{"band_hz": BAND_HZ, "s11_max_db": BAR_DB}],
                             drawing=drawing(RIMS[which]), max_solves=0)
    if not made["ok"]:
        raise ValueError(made["error"])
    return out, made["board"]["port"]


def copper(pcb: Path, port: dict, rim: float = 0.0) -> dict[str, list[tuple]]:
    """Each layer's copper as rectangles, from the ground's corner. Every piece is one, but for a
    via's ring, which has to lie on another piece and so adds nothing."""
    out = {}
    for layer in board_model(pcb, port, f0_hz=F0_HZ)["layers"]:
        out[layer["name"]] = boxes = []
        rings = []
        if layer["carve"] or any(p["holes"] for p in (*layer["base"], *layer["top"])):
            msg = f"{pcb.name}: {layer['name']} has a hole, which this comparison does not read"
            raise ValueError(msg)
        for piece in (*layer["base"], *layer["top"]):
            x, y = ([round(p[i] - rim, 6) for p in piece["outer"]] for i in (0, 1))
            box = (min(x), min(y), max(x), max(y))
            square = len(piece["outer"]) == 4 and len(set(x)) == len(set(y)) == 2
            (boxes if square else rings).append(box)
        for r in rings:
            if not any(b[0] <= r[0] and b[1] <= r[1] and r[2] <= b[2] and r[3] <= b[3]
                       for b in boxes):
                msg = f"{pcb.name}: a piece on {layer['name']} is no rectangle: {r}"
                raise ValueError(msg)
    return out


def apart(a: list[tuple], b: list[tuple]) -> float:
    """The area that only one of two sets of rectangles covers, mm2."""
    xs, ys = (sorted({v for r in (*a, *b) for v in (r[i], r[i + 2])}) for i in (0, 1))

    def on(rects: list[tuple], x: float, y: float) -> bool:
        return any(r[0] < x < r[2] and r[1] < y < r[3] for r in rects)

    return sum((x1 - x0) * (y1 - y0) for x0, x1 in pairwise(xs) for y0, y1 in pairwise(ys)
               if on(a, (x0 + x1) / 2, (y0 + y1) / 2) != on(b, (x0 + x1) / 2, (y0 + y1) / 2))


def compare_copper(_args: argparse.Namespace | None = None) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        first = copper(*board("committed", Path(tmp)))
        for which, rim in RIMS.items():
            again = copper(*board(which, Path(tmp)), rim)
            print(which, {k: f"{apart(first[k], again[k]):.4f} mm2" for k in first})
    return 0


def by_emerge(pcb: Path, port: dict) -> dict:
    r = antenna_estimate(str(pcb), F0_HZ, "AE1", BAND_HZ, BAR_DB, engine="emerge", port=port)
    if not r["ok"]:
        return r
    return {"ok": True, "dip_hz": r["f_dip_hz"], "worst_db": r["worst_in_band_db"],
            "efficiency": r["efficiency"]["radiation_efficiency"], "class": r["structure_class"],
            "z_at_f0_ohm": r["z_at_f0_ohm"]}


def by_openems(pcb: Path, port: dict) -> dict:
    """The gate at its own settings."""
    from silkrein.em.openems.antenna_gate import void_reasons
    from silkrein.em.openems.server import openems_antenna_gate
    r = openems_antenna_gate(str(pcb), "AE1", F0_HZ, port=port, band_hz=BAND_HZ,
                             s11_max_db=BAR_DB, sim_dir=str(pcb.parent / "sim"))
    if not r.get("ok") or not r.get("s11"):
        return {"ok": False, "error": str(r.get("error") or r.get("reasons"))}
    if void := void_reasons(r["reasons"]):          # its figures are filled in all the same
        return {"ok": False, "error": "; ".join(void)}
    health = r["engine_health"]
    return {"ok": True, "dip_hz": (r["resonance"] or {}).get("f_hz"),
            "worst_db": r["s11"]["in_band_max_db"], "passed": r["passed"],
            "reasons": r["reasons"], "s11": r["s11"], "port": r["port"],
            "cells": r["mesh"]["estimated_cells"],
            "edges_off_line": (r["mesh"].get("edges_off_line") or {}).get("count"),
            "health": {k: health[k] for k in ("last_timestep", "final_energy_db", "verdict")}}


def judgeable(row: dict) -> dict:
    """The row, refused when its sweep has no resonance to compare. It keeps the figures it has,
    which took a solve to get."""
    if row["ok"] and row["dip_hz"] is None:
        why = "; ".join(row.get("reasons") or ["no resonance in the sweep"])
        return {**row, "ok": False, "error": why}
    return row


ENGINES = {"emerge": by_emerge, "openems": by_openems}


def solve(args: argparse.Namespace) -> int:
    failed, boards = 0, args.boards.split(",")
    if unknown := [b for b in boards if b not in BOARDS]:
        print(f"no board {unknown}, but {list(BOARDS)}", file=sys.stderr)
        return 2
    for which in boards:
        with tempfile.TemporaryDirectory(prefix="redraw_") as tmp:
            started = time.monotonic()
            got = ENGINES[args.engine](*board(which, Path(tmp)))
            row = judgeable({"board": which, "engine": args.engine,
                             "seconds": round(time.monotonic() - started), **got})
        failed += not row["ok"]
        with args.rows.open("a") as out:
            out.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
    return int(bool(failed))


def scatter(args: argparse.Namespace) -> int:
    """How far EMerge's own mesh moves the committed board: its laminate grown by a thousandth of
    a millimetre or two, and the via's ring left out, which lies inside other copper."""
    def grown(model: dict, by: float) -> None:
        slab = model["dielectrics"][0]
        slab["x_mm"], slab["y_mm"] = ([v[0], v[1] + by] for v in (slab["x_mm"], slab["y_mm"]))
        box = model["bbox_mm"]
        model["bbox_mm"] = [*box[:2], box[2] + by, box[3] + by]

    def ringless(model: dict) -> None:
        for layer in model["layers"]:
            layer["top"] = [p for p in layer["top"] if len(p["outer"]) == 4]

    changes = {"laminate + 0.001 mm": lambda m: grown(m, 0.001),
               "laminate + 0.002 mm": lambda m: grown(m, 0.002), "no via ring": ringless}
    with tempfile.TemporaryDirectory(prefix="redraw_") as tmp:
        pcb, port = board("committed", Path(tmp))
        failed, req = 0, _request(pcb, "AE1", F0_HZ, BAND_HZ, BAR_DB, port, 900.0)
        for what, change in changes.items():
            model = board_model(pcb, port, f0_hz=F0_HZ)
            change(model)
            sweep = emerge_solve(model, f0_hz=F0_HZ, mesh="fast", timeout_s=900)
            if not sweep.get("ok"):
                print(f"{what}: {sweep.get('error')}", file=sys.stderr)
                return 1
            r = _reading(sweep, req["elements"], req, None)
            row = judgeable({"board": f"committed, {what}", "engine": "emerge", "ok": True,
                             "dip_hz": r["f_dip_hz"], "worst_db": r["worst_in_band_db"],
                             "efficiency": r["efficiency"]["radiation_efficiency"]})
            failed += not row["ok"]
            with args.rows.open("a") as out:
                out.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
    return int(bool(failed))


def tune(args: argparse.Namespace) -> int:
    """The ``rim`` drawing with its arm and its tap set wrong, given to the kit's own tuner."""
    spec = drawing(RIMS["rim"])
    for name, wrong in WRONG.items():
        spec["params"][name]["value"] = wrong
    with tempfile.TemporaryDirectory(prefix="redraw_") as tmp:
        started = time.monotonic()
        pcb = Path(tmp) / "tuned.kicad_pcb"
        r = construct_antenna(str(pcb), [{"band_hz": BAND_HZ, "s11_max_db": BAR_DB}],
                              drawing=spec, max_solves=10)
        row = {"board": "tuned", "engine": "emerge, the kit's tuner", "from": WRONG,
               "seconds": round(time.monotonic() - started), "ok": r["ok"]}
        if r["ok"]:
            row |= {"met": r["met"], "to": {k: r["drawing"]["params"][k]["value"] for k in WRONG},
                    "solves": len(r["history"]), "stop_reason": r.get("stop_reason"),
                    "bands": r["bands"]}
        else:
            row["error"] = r["error"]
    with args.rows.open("a") as out:
        out.write(json.dumps(row) + "\n")
    print(json.dumps(row))
    return int(not r["ok"])


def misses(first: dict, again: dict) -> dict[str, tuple[float, float]]:
    """What the redrawn board is off by, and what the rule allows: the estimate's own error."""
    bar = BENCH["emerge"]["trace"]
    out = {"dip, %": (100 * (again["dip_hz"] / first["dip_hz"] - 1), bar["f_pct"]),
           "worst |S11| in the band, dB": (again["worst_db"] - first["worst_db"], bar["s11_db"])}
    if first.get("efficiency") and again.get("efficiency"):
        out["efficiency, points"] = (100 * (again["efficiency"] - first["efficiency"]),
                                     bar["eff_pp"])
    return out


def report(args: argparse.Namespace) -> int:
    rows = [json.loads(line) for line in args.rows.read_text().splitlines()]
    for engine in ENGINES:
        mine = {r["board"]: r for r in rows if r["engine"] == engine}
        for which, r in mine.items():
            if not r["ok"]:
                print(f"{engine} {which}: REFUSED: {r['error']}")
                continue
            print(f"{engine} {which}: dip {r['dip_hz'] / 1e6:.1f} MHz, worst {r['worst_db']} dB")
            if which == "committed":
                continue
            if not mine.get("committed", {}).get("ok"):
                print("    NOT COMPARED: the committed board has no result to compare with")
                continue
            off_by = misses(mine["committed"], r)
            for what, (off, bar) in off_by.items():
                print(f"    {what}: {off:+.2f}, allowed {bar}: "
                      f"{'holds' if abs(off) <= bar else 'FAILS'}")
            if "efficiency, points" not in off_by:
                print("    efficiency: not compared, not both rows have one")
    for r in rows:
        if r["board"] == "tuned" and not r["ok"]:
            print(f"tuned: REFUSED: {r['error']}")
        elif r["board"] == "tuned":
            band = r["bands"][0]
            dip = f"dip {band['dip_hz'] / 1e6:.1f} MHz" if band["dip_hz"] else "no resonance"
            print(f"tuned from {r['from']} to {r['to']} in {r['solves']} solves: {dip}, "
                  f"worst {band['worst_db']} dB, "
                  f"the bar is {'held' if r['met'] else 'MISSED'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--rows", type=Path, default=HOME / "rows.jsonl")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("copper", help="compare the copper of the boards; no solver")
    s = sub.add_parser("solve")
    s.add_argument("--engine", required=True, choices=sorted(ENGINES))
    s.add_argument("--boards", default=",".join(BOARDS), help="comma separated; default all")
    sub.add_parser("scatter")
    sub.add_parser("tune")
    sub.add_parser("report")
    args = ap.parse_args(argv)
    if args.command in ("solve", "scatter", "tune"):
        args.rows.open("a").close()                 # it is written only after a solve
    return {"copper": compare_copper, "solve": solve, "scatter": scatter,
            "tune": tune, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
