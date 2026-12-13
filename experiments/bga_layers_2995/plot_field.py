#!/usr/bin/env python3
"""SR-2995 — plot a bench board's BGA field, F.Cu and B.Cu side by side, with the
named nets highlighted (pads orange, copper green). ``$PAD`` widens the window
toward the lower left (6 = out to the header J3 on bga100).

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_2995/plot_field.py \
        <board.kicad_pcb> <out.png> PA0,PA4,PA5
"""
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bga_baseline_2549"))
import bench
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Circle
pcb, out = Path(sys.argv[1]), sys.argv[2]
hl = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else set()
b = bench.read_board(pcb)
u = [p for p in b["pads"] if p["ref"] == "U1"]
PAD = float(os.environ.get("PAD", "6")); x0, x1 = min(p["x"] for p in u) - PAD * 3, max(p["x"] for p in u) + 6
y0, y1 = min(p["y"] for p in u) - 6, max(p["y"] for p in u) + PAD * 7
fig, axes = plt.subplots(1, 2, figsize=(16, 9))
for ax, lay, col in ((axes[0], "F.Cu", "red"), (axes[1], "B.Cu", "blue")):
    for p in b["pads"]:
        if not (x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1):
            continue
        if lay in (p["layers"] or []) or "*.Cu" in (p["layers"] or []):
            ax.add_patch(Rectangle((p["x"] - p["w"] / 2, p["y"] - p["h"] / 2), p["w"], p["h"],
                                   color="0.6" if p["net"] not in hl else "orange"))
            if p["ref"] == "U1" and p["net"] not in ("GND", "+3V3"):
                ax.text(p["x"], p["y"], (p["net"] or "")[:5], fontsize=4, ha="center", va="center")
    for s in b["segs"]:
        if s["layer"] != lay:
            continue
        c = "green" if s["net"] in hl else col
        ax.plot([s["x1"], s["x2"]], [s["y1"], s["y2"]], color=c, lw=1.2, alpha=.8)
    for v in b["vias"]:
        ax.add_patch(Circle((v["x"], v["y"]), 0.28, fill=False,
                            color="green" if v["net"] in hl else "k", lw=.6))
    ax.set_xlim(x0, x1); ax.set_ylim(y1, y0); ax.set_aspect("equal"); ax.set_title(f"{pcb.parent.name} {lay}")
fig.savefig(out, dpi=130, bbox_inches="tight")
print(out)
