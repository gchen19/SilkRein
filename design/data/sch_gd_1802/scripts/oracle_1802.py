"""SVG-ink oracle for an arbitrary (fixture, caption, wire_bbox) list, reusing
design/data/sch_gd_1802/scripts/svg_ink.py. Reads a JSON list of
{fixture, caption, wire_box} on argv[1]; prints ink / clearance / verdict."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

SCRIPTS = Path("/home/user/SilkRoute/"
               "design/data/sch_gd_1802/scripts")
sys.path.insert(0, str(SCRIPTS))
from svg_ink import export_svg, parse_svg, shared_ink  # noqa: E402

SCH = Path("/tmp/scratch/"
           "764204f5-cc1b-47f2-b97b-53ee4765d469/scratchpad/1781/sch")
SVG = Path("/tmp/scratch/"
           "764204f5-cc1b-47f2-b97b-53ee4765d469/scratchpad/1802/svg")
BORDERLINE_MM = 0.05


def centreline(bbox):
    x0, y0, x1, y1 = bbox
    if (x1 - x0) <= (y1 - y0):
        x = (x0 + x1) / 2
        return np.asarray([[[x, y0], [x, y1]]], float), "V"
    y = (y0 + y1) / 2
    return np.asarray([[[x0, y], [x1, y]]], float), "H"


rows = json.load(open(sys.argv[1]))
cache = {}
out = []
for r in sorted(rows, key=lambda r: (r["fixture"], r["caption"])):
    fx = r["fixture"]
    if fx not in cache:
        cache[fx] = parse_svg(export_svg(SCH / f"{fx}.kicad_sch", SVG))
    doc = cache[fx]
    want = r["caption"].split("] ", 1)[-1] if r["caption"].startswith("[") else r["caption"]
    seg, ax = centreline(r["wire_box"])
    # the DRAWN wire nearest the scorer centreline
    best = None
    a, b = seg[0, 0], seg[0, 1]
    for p in doc["paths"]:
        for s in p["segs"]:
            d = min(max(np.hypot(*(s[0]-a)), np.hypot(*(s[1]-b))),
                    max(np.hypot(*(s[0]-b)), np.hypot(*(s[1]-a))))
            if d <= 0.08 and (best is None or d < best[0]):
                best = (d, p, s)
    cands = [t for t in doc["texts"] if t["text"] == want]
    if not cands or best is None:
        out.append({**r, "verdict": "UNMEASURED",
                    "why": f"wire={best is not None} texts={len(cands)}"})
        continue
    cx, cy = (r["wire_box"][0]+r["wire_box"][2])/2, (r["wire_box"][1]+r["wire_box"][3])/2
    t = min(cands, key=lambda t: np.hypot((t["bbox"][0]+t["bbox"][2])/2-cx,
                                         (t["bbox"][1]+t["bbox"][3])/2-cy))
    res = shared_ink(seg, best[1]["w"], t["segs"], t["w"])
    v = ("REAL" if res["ink_mm2"] > 0 else
         "BORDERLINE" if res["pen_clearance_mm"] < BORDERLINE_MM else "PHANTOM")
    out.append({**r, "axis": ax, "wire_match_mm": round(best[0], 4),
                "wire_pen": best[1]["w"], "text_pen": t["w"],
                "ink_mm2": res["ink_mm2"],
                "pen_clearance_mm": res["pen_clearance_mm"],
                "ink_bbox": [round(float(c), 4) for c in t["bbox"]],
                "verdict": v})
for r in out:
    print(f"{r['fixture']:26s} {r['caption']:20s} {r.get('axis','?'):2s} "
          f"ink={r.get('ink_mm2', float('nan')):8.5f} "
          f"clr={r.get('pen_clearance_mm', float('nan')):+8.4f} {r['verdict']}"
          + (f"  {r.get('why','')}" if r['verdict'] == 'UNMEASURED' else ""))
json.dump(out, open(sys.argv[2], "w"), indent=1)
