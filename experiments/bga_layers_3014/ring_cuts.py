#!/usr/bin/env python3
"""SR-3014 — per ring cut, the signal nets a routed board takes across it, per
layer, next to the capacity ``report_bga_escape`` gives that cut.

Cut ``k`` is the outer edge of ring ``k`` (the lattice indices ``k .. n-1-k``,
grown by half a pitch); ring 0's cut is SR-2955's field boundary. A net crosses
the cut on a layer when one of its track segments has a part inside and a part
outside (the Liang-Barsky clip of ``tests/test_bga_layers_routed_2995.py``).
Only signal ball nets count (not poured). The estimate's capacity is per layer,
so ``crossing <= capacity_per_layer`` on every layer means the cut was not what
held a net back.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_3014/ring_cuts.py \
        <routed.kicad_pcb> <spec.json>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "kicad_mcp"))

from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape  # noqa: E402
from tests.test_bga_layers_routed_2995 import _crosses, _FIELD, _NET, _SEG  # noqa: E402


def ring_cuts(pcb: Path, spec: dict) -> dict:
    (u1,) = report_bga_escape(pcb, spec=spec)["parts"]
    rows, pitch = u1["rows"], u1["pitch_mm"]
    xs = sorted({r["at"][0] for r in rows})
    ys = sorted({r["at"][1] for r in rows})
    signal = {r["net"] for r in rows if not r["plane_net"]}
    text = pcb.read_text()
    names = dict(_NET.findall(text))
    segs = []
    for body in _SEG.findall(text):
        f = {k: rx.search(body) for k, rx in _FIELD.items()}
        name = f["net"] and (f["net"].group(2) or names.get(f["net"].group(1)))
        if name in signal:
            (x1, y1), (x2, y2) = (tuple(map(float, f[k].groups())) for k in ("start", "end"))
            segs.append((name, f["layer"].group(1), x1, y1, x2, y2))
    caps = {c["ring"]: c for c in u1["layers"].get("cuts") or []}
    out = []
    h = pitch / 2
    for k in range(min(len(xs), len(ys)) // 2):
        box = (xs[k] - h, ys[k] - h, xs[-1 - k] + h, ys[-1 - k] + h)
        by_layer: dict[str, set[str]] = {}
        for name, layer, x1, y1, x2, y2 in segs:
            if _crosses(x1, y1, x2, y2, box):
                by_layer.setdefault(layer, set()).add(name)
        behind = sorted({r["net"] for r in rows if not r["plane_net"] and r["ring"] > k})
        cap = caps.get(k, {})
        out.append({"ring": k, "capacity_per_layer": cap.get("capacity_per_layer"),
                    "signals_behind": len(behind),
                    "crossing": {ly: len(v) for ly, v in sorted(by_layer.items())},
                    "behind_not_crossing": sorted(set(behind) - set().union(*by_layer.values()))
                    if by_layer else behind})
    return {"estimate": {k: u1["layers"][k] for k in ("estimate", "signal_layers_needed",
                                                      "signal_layers_available")},
            "cuts": out}


if __name__ == "__main__":
    print(json.dumps(ring_cuts(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())),
                     indent=1))
