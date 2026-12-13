#!/usr/bin/env python3
"""SR-2955 — which layers a routed BGA board actually used to leave the ball field.

For each routed + graded board (``bench.py route`` of SR-2549 writes
``<work>/<fixture>/<arm>/graded.kicad_pcb`` and ``graded.drc.json``):

* the field is the ball lattice's bounding box grown by half a pitch;
* a track segment CROSSES the field when it meets the box's boundary (Liang-Barsky
  clip: it has a part inside and a part outside);
* per copper layer: the signal nets (ball nets that are not poured) with at least
  one crossing segment, and the plane nets the same way;
* ``signal_layers_used`` = layers with >= 1 signal crossing;
* the ball nets left open (KiCad DRC ``unconnected_items`` on a U1 pad) and the DRC
  errors with an item inside the field, by type and by net;

next to ``report_bga_escape`` on the pre-route board (the estimate).

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_2955/field_layers.py \
        <work> bga100_stm32f103:krt ufbga81_stm32u073_hdi:krt ...
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bga_baseline_2549"))

import bench  # noqa: E402  (asserts the tree, reads boards)

from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape  # noqa: E402


def _crosses(s: dict, box) -> bool:
    x0, y0, x1, y1 = box
    ins = [x0 <= s[f"x{k}"] <= x1 and y0 <= s[f"y{k}"] <= y1 for k in (1, 2)]
    if ins[0] != ins[1]:
        return True
    if ins[0]:
        return False
    # both ends outside: does the segment pass through the box? (Liang-Barsky)
    dx, dy = s["x2"] - s["x1"], s["y2"] - s["y1"]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, s["x1"] - x0), (dx, x1 - s["x1"]), (-dy, s["y1"] - y0),
                 (dy, y1 - s["y1"])):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


_XY = re.compile(r"\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)")


def census(work: Path, fx: str, arm: str) -> dict:
    cfg = bench.FIXTURES[fx]
    adir = work / fx / arm
    graded, drc_json = adir / "graded.kicad_pcb", adir / "graded.drc.json"
    pre = bench._pre(work, fx)
    spec = json.loads((bench.SPECS / f"{fx}.spec.json").read_text())
    est = report_bga_escape(pre, spec=spec)
    (u,) = [p for p in est["parts"] if p["ref"] == cfg["bga"]]
    lay = u["layers"]
    plane_nets = {r["net"] for r in u["rows"] if r["plane_net"]}
    sig_nets = {r["net"] for r in u["rows"] if not r["plane_net"]}
    out = {"fixture": fx, "arm": arm,
           "estimate": {k: lay.get(k) for k in (
               "estimate", "signal_layers_needed", "signal_layers_needed_for_the_rest",
               "signal_layers_available", "plane_layers", "fits", "reason")}}
    if lay.get("walled"):
        out["estimate"]["trapped"] = lay["walled"]["trapped"]
    if not graded.exists():
        out["routed"] = None
        return out
    b = bench.read_board(graded)
    balls = [p for p in b["pads"] if p["ref"] == cfg["bga"]]
    h = cfg["pitch"] / 2
    box = (min(p["x"] for p in balls) - h, min(p["y"] for p in balls) - h,
           max(p["x"] for p in balls) + h, max(p["y"] for p in balls) + h)
    sig, pln = defaultdict(set), defaultdict(set)
    for s in b["segs"]:
        if _crosses(s, box):
            (sig if s["net"] in sig_nets else pln if s["net"] in plane_nets else
             defaultdict(set))[s["layer"]].add(s["net"])
    rep = json.loads(drc_json.read_text())
    census_ = bench.ball_census(graded, cfg["bga"], cfg["pitch"], rep)
    open_nets = sorted({re.sub(r"^\w+\[(.*)\]r\d+$", r"\1", p) for p in census_["open_pads"]})
    in_field = Counter()
    field_nets = Counter()
    for v in rep.get("violations", []):
        if v.get("severity") != "error":
            continue
        hit = False
        for it in v.get("items", []):
            pos = it.get("pos") or {}
            x, y = pos.get("x"), pos.get("y")
            if x is not None and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                hit = True
                m = re.search(r"\[([^\]]+)\]", it.get("description", ""))
                if m:
                    field_nets[m.group(1)] += 1
        if hit:
            in_field[v["type"]] += 1
    used = sorted(sig, key=lambda ly: (ly != "F.Cu", ly == "B.Cu", ly))
    out["routed"] = {
        "unconnected": len(rep.get("unconnected_items", []) or []),
        "drc_errors": sum(v.get("severity") == "error" for v in rep.get("violations", [])),
        "signal_nets_crossing_by_layer": {ly: len(sig[ly]) for ly in used},
        "plane_nets_crossing_by_layer": {ly: sorted(pln[ly]) for ly in sorted(pln)},
        "signal_layers_used": len(used),
        "signal_layers_used_off_plane": len([ly for ly in used
                                             if ly not in lay["plane_layers"]]),
        "signal_on_plane_layers": {ly: sorted(sig[ly]) for ly in used
                                   if ly in lay["plane_layers"]},
        "ball_nets": len(sig_nets | plane_nets), "signal_ball_nets": len(sig_nets),
        "open_ball_nets": open_nets,
        "open_signal_ball_nets": [n for n in open_nets if n in sig_nets],
        "drc_errors_in_field_by_type": dict(in_field),
        "drc_error_items_in_field_by_net": dict(field_nets.most_common(12)),
        "vias": len(b["vias"]),
        "via_layers": dict(Counter("-".join(v["layers"]) for v in b["vias"]))}
    if lay.get("walled"):
        trapped = set(lay["walled"]["trapped_nets"])
        out["routed"]["trapped_nets"] = {
            n: {"open": n in open_nets, "drc_error_items_in_field": field_nets.get(n, 0),
                "crossing_layers": [ly for ly in used if n in sig[ly]]} for n in trapped}
    return out


def main(argv: list[str]) -> int:
    work = Path(argv[0])
    rows = []
    for job in argv[1:]:
        fx, arm = job.split(":")
        rows.append(census(work, fx, arm))
        print(json.dumps(rows[-1], indent=1))
    (work / "field_layers.json").write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
