"""SR-1883 step 1 — route-free totals for every recorded SR-1792 arm board, read by
a parser that handles both net formats (SR-1885), against the recorded outcome.

usage: step1_route_free.py <authoring_ab_1792 dir> <out.jsonl>
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from placement_report import analyse, load  # noqa: E402

root, out = Path(sys.argv[1]), Path(sys.argv[2])
rows = []
for arm_dir in sorted(p for g in ("runs", "runs_r3") for p in (root / g).glob("*/*") if p.is_dir()):
    circuit, arm = arm_dir.parent.name, arm_dir.name
    cands = [arm_dir / f"{circuit}_placed.kicad_pcb", arm_dir / f"{circuit}.unrouted.kicad_pcb",
             arm_dir / f"{circuit}.kicad_pcb"]
    pcb = next((c for c in cands if c.exists()), None)
    summ = arm_dir / "eval_summary.json"
    if pcb is None or not summ.exists():
        continue
    pads, origin, _ = load(pcb)
    ln, x, *_ = analyse(pads)
    gaps = [min((math.dist((px, py), (qx, qy)) for r2, qx, qy, n2 in pads if n2 != n and r2 != r), default=0)
            for r, px, py, n in pads if n]
    s = json.loads(summ.read_text())
    rows.append({"round": arm_dir.parent.parent.name, "circuit": circuit, "arm": arm, "parts": len(origin),
                 "nets_read": len({p[3] for p in pads if p[3]}), "ratsnest_mm": round(ln, 1), "crossings": x,
                 "gap_mean_mm": round(sum(gaps) / max(1, len(gaps)), 2),
                 "area_mm2": s.get("board_area_mm2"), "unconnected": s.get("unconnected"),
                 "drc_errors": s.get("drc_errors"), "vias": s.get("vias"), "track_mm": s.get("track_mm")})
    print(rows[-1], flush=True)
out.write_text("".join(json.dumps(r) + "\n" for r in rows))
