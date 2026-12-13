"""SR-1802 -- the 14 SOFT annotation_over_annotation (text x text) pairs, measured
as real glyph-on-glyph ink. Not part of the 47, but the same re-score surfaces
them and they are the population the issue's renders actually show."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from svg_ink import export_svg, parse_svg, shared_ink

SCH = Path(sys.argv[1]).resolve()
HERE = Path(__file__).parent
rescore = json.loads((HERE / "rescore_1802.json").read_text())
out = []
for fx, rec in sorted(rescore.items()):
    hits = [h for h in rec.get("hits", []) if h["kind"] == "annotation_over_annotation"]
    if not hits:
        continue
    doc = parse_svg(export_svg(SCH / f"{fx}.kicad_sch", HERE / "svg"))
    for h in hits:
        a, b = h["items"]
        gs = []
        for it in (a, b):
            s = it["name"].split("] ", 1)[1] if "] " in it["name"] else it["name"]
            cands = [t for t in doc["texts"] if t["text"] == s]
            if not cands:
                gs.append(None); continue
            cx = (it["bbox"][0] + it["bbox"][2]) / 2
            cy = (it["bbox"][1] + it["bbox"][3]) / 2
            gs.append(min(cands, key=lambda c: np.hypot(
                (c["bbox"][0] + c["bbox"][2]) / 2 - cx,
                (c["bbox"][1] + c["bbox"][3]) / 2 - cy)))
        if None in gs:
            out.append({"fixture": fx, "pair": [a["name"], b["name"]],
                        "scorer_area": h["area"], "error": "glyphs not found in SVG"})
            print(f"{fx}: glyphs missing for {a['name']}/{b['name']}", flush=True)
            continue
        tot, clears = 0.0, []
        for s in gs[0]["segs"]:
            m = shared_ink(np.asarray([[s[0], s[1]]], float), gs[0]["w"],
                           gs[1]["segs"], gs[1]["w"], 0.003)
            tot += m["ink_mm2"]; clears.append(m["pen_clearance_mm"])
        out.append({"fixture": fx, "pair": [a["name"], b["name"]],
                    "scorer_area": h["area"], "svg_ink_mm2": round(tot, 5),
                    "min_pen_clearance_mm": round(min(clears), 4),
                    "ink_bboxes": [[round(float(v), 3) for v in g["bbox"]] for g in gs]})
        print(f"{fx:22s} {a['name']:20s} x {b['name']:20s} scorer={h['area']:7.3f} "
              f"ink={tot:.5f} clear={min(clears):+.4f}", flush=True)
(HERE / "soft_ink_1802.json").write_text(json.dumps(out, indent=1))
ok = [r for r in out if "svg_ink_mm2" in r]
print(f"\n{len(ok)}/{len(out)} measured; nonzero ink {sum(1 for r in ok if r['svg_ink_mm2']>0)}")
