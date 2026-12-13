#!/usr/bin/env python3
"""SR-3014 — zoomed F.Cu / B.Cu plot of a window of a bench board, every pad,
via and segment labelled by net (named nets highlighted).

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_3014/zoom.py \
        <board.kicad_pcb> <out.png> x0 y0 x1 y1 [NET,NET]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bga_baseline_2549"))
import bench  # noqa: E402
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Circle, Rectangle  # noqa: E402

pcb, out = Path(sys.argv[1]), sys.argv[2]
x0, y0, x1, y1 = map(float, sys.argv[3:7])
hl = set(sys.argv[7].split(",")) if len(sys.argv) > 7 else set()
b = bench.read_board(pcb)
inside = lambda x, y: x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1  # noqa: E731
fig, axes = plt.subplots(1, 2, figsize=(20, 10))
for ax, lay, col in ((axes[0], "F.Cu", "red"), (axes[1], "B.Cu", "blue")):
    for p in b["pads"]:
        if inside(p["x"], p["y"]) and (lay in (p["layers"] or []) or "*.Cu" in (p["layers"] or [])):
            ax.add_patch(Rectangle((p["x"] - p["w"] / 2, p["y"] - p["h"] / 2), p["w"], p["h"],
                                   color="orange" if p["net"] in hl else "0.75"))
            ax.text(p["x"], p["y"] + 0.12, f'{p.get("num", "")}\n{(p["net"] or "")[:7]}',
                    fontsize=5, ha="center")
    for s in b["segs"]:
        if s["layer"] == lay and (inside(s["x1"], s["y1"]) or inside(s["x2"], s["y2"])):
            c = "green" if s["net"] in hl else col
            ax.plot([s["x1"], s["x2"]], [s["y1"], s["y2"]], color=c, lw=1.6)
            ax.text((s["x1"] + s["x2"]) / 2, (s["y1"] + s["y2"]) / 2, s["net"][:7],
                    fontsize=4, color=c)
    for v in b["vias"]:
        if inside(v["x"], v["y"]):
            ax.add_patch(Circle((v["x"], v["y"]), v.get("size", 0.6) / 2, fill=False,
                                color="green" if v["net"] in hl else "black"))
            ax.text(v["x"], v["y"] - 0.3, v["net"][:7], fontsize=4)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y1, y0)
    ax.set_aspect("equal")
    ax.set_title(f"{pcb.parent.name} {lay}")
fig.tight_layout()
fig.savefig(out, dpi=110)
print(out)
