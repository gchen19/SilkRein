"""Same as nearmiss_ink_1802 but with the body's PER-STROKE pen width (the
rectangle outline is 0.254 mm, a pin line 0.1524 mm), because at 0.254 the two
smallest cases overlap by only 3.5 um -- a pen assumption must not decide them."""
from __future__ import annotations
import json, sys, collections
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from svg_ink import export_svg, parse_svg, shared_ink

SCH = Path(sys.argv[1]).resolve()
HERE = Path(__file__).parent
rescore = json.loads((HERE / "rescore_1802.json").read_text())
TARGETS = ("crystal_damping_r", "crystal_lse_32k", "diff_pair_mirror",
           "tps61235", "max38641")
out = []
for fx in TARGETS:
    doc = parse_svg(export_svg(SCH / f"{fx}.kicad_sch", HERE / "svg"))
    for h in rescore[fx]["hits"]:
        if h["kind"] != "sub_threshold_graze":
            continue
        if {i["kind"] for i in h["items"]} != {"free_text", "body"}:
            continue
        free = next(i for i in h["items"] if i["kind"] == "free_text")
        body = next(i for i in h["items"] if i["kind"] == "body")
        s = free["name"].split("] ", 1)[1] if "] " in free["name"] else free["name"]
        cx = (free["bbox"][0] + free["bbox"][2]) / 2
        cy = (free["bbox"][1] + free["bbox"][3]) / 2
        t = min((c for c in doc["texts"] if c["text"] == s),
                key=lambda c: np.hypot((c["bbox"][0] + c["bbox"][2]) / 2 - cx,
                                       (c["bbox"][1] + c["bbox"][3]) / 2 - cy))
        bx0, by0, bx1, by1 = body["bbox"]; pad = 0.25
        groups = collections.defaultdict(list)   # pen -> strokes
        for p in doc["paths"]:
            if p["color"] != "#840000":
                continue
            for seg in p["segs"]:
                if all(bx0 - pad <= q[0] <= bx1 + pad and by0 - pad <= q[1] <= by1 + pad
                       for q in seg):
                    groups[p["w"]].append(seg)
        tot, best = 0.0, None
        for pen, segs in groups.items():
            B = np.asarray(segs, float)
            for g in t["segs"]:
                m = shared_ink(np.asarray([[g[0], g[1]]], float), t["w"], B, pen, 0.002)
                tot += m["ink_mm2"]
                if best is None or m["pen_clearance_mm"] < best[0]:
                    best = (m["pen_clearance_mm"], pen)
        rec = {"fixture": fx, "caption": free["name"], "body": body["name"],
               "scorer_area": h["area"], "svg_ink_mm2": round(tot, 5),
               "min_pen_clearance_mm": round(best[0], 4),
               "contact_pen_mm": best[1],
               "body_pens": {str(k): len(v) for k, v in sorted(groups.items())}}
        out.append(rec)
        print(f"{fx:20s} {free['name']:18s} x {body['name']:10s} "
              f"scorer={h['area']:.4f} ink={tot:.5f} clear={best[0]:+.4f} "
              f"(pen {best[1]}) pens={rec['body_pens']}", flush=True)
(HERE / "nearmiss_ink2_1802.json").write_text(json.dumps(out, indent=1))
