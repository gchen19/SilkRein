"""SR-1802 step 4 -- the opposite direction: the 5 body x caption grazes the shipped
ruler DEMOTED to cosmetic (max 0.446 mm^2, under DEFAULT_COSMETIC_AREA_THRESHOLD_MM2
= 0.5). Measure their REAL shared ink: caption glyph strokes vs the drawn symbol
body strokes inside the body's bbox."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from svg_ink import export_svg, parse_svg, shared_ink, _dist_to_segs

SCH_DIR = Path(sys.argv[1]).resolve()
HERE = Path(__file__).parent
rescore = json.loads((HERE / "rescore_1802.json").read_text())
TARGETS = ("crystal_damping_r", "crystal_lse_32k", "diff_pair_mirror",
           "tps61235", "max38641")
BODY_COL = "#840000"
out = []
for fx in TARGETS:
    svg = export_svg(SCH_DIR / f"{fx}.kicad_sch", HERE / "svg")
    doc = parse_svg(svg)
    rows = [h for h in rescore[fx]["hits"] if h["kind"] == "sub_threshold_graze"
            and {i["kind"] for i in h["items"]} == {"free_text", "body"}]
    for h in rows:
        free = next(i for i in h["items"] if i["kind"] == "free_text")
        body = next(i for i in h["items"] if i["kind"] == "body")
        txt = free["name"].split("] ", 1)[1] if "] " in free["name"] else free["name"]
        cands = [t for t in doc["texts"] if t["text"] == txt]
        if not cands:
            out.append({"fixture": fx, "error": f"glyphs {txt!r} not in SVG"})
            continue
        cx = (free["bbox"][0] + free["bbox"][2]) / 2
        cy = (free["bbox"][1] + free["bbox"][3]) / 2
        t = min(cands, key=lambda c: np.hypot((c["bbox"][0] + c["bbox"][2]) / 2 - cx,
                                              (c["bbox"][1] + c["bbox"][3]) / 2 - cy))
        bx0, by0, bx1, by1 = body["bbox"]
        pad = 0.25
        segs = []
        for p in doc["paths"]:
            if p["color"] != BODY_COL:
                continue
            for s in p["segs"]:
                if all(bx0 - pad <= q[0] <= bx1 + pad and by0 - pad <= q[1] <= by1 + pad
                       for q in s):
                    segs.append(s)
        if not segs:
            out.append({"fixture": fx, "caption": free["name"], "body": body["name"],
                        "scorer_area": h["area"],
                        "error": "no #840000 body strokes inside the body bbox"})
            print(f"{fx}: NO BODY STROKES", flush=True)
            continue
        B = np.asarray(segs, float)
        # symmetric: sample the caption ink capsules against the body capsules
        m = shared_ink(np.asarray([[t["segs"][0][0], t["segs"][0][1]]]), t["w"], B, 0.254)
        # full glyph-set vs body-set: integrate over the union of caption strokes
        tot, gaps = 0.0, []
        for s in t["segs"]:
            mm = shared_ink(np.asarray([[s[0], s[1]]], float), t["w"], B,
                            max(p["w"] for p in doc["paths"] if p["color"] == BODY_COL
                                and any(np.allclose(q, B[0][0], atol=5) for q in p["pts"][:1]))
                            if False else 0.254, 0.003)
            tot += mm["ink_mm2"]
            gaps.append(mm["pen_clearance_mm"])
        rec = {"fixture": fx, "caption": free["name"], "caption_box": free["bbox"],
               "body": body["name"], "body_box": body["bbox"],
               "scorer_area": h["area"], "tier": h["tier"],
               "caption_ink_bbox": [round(float(v), 4) for v in t["bbox"]],
               "n_body_strokes": len(segs), "body_pen_assumed_mm": 0.254,
               "caption_body_ink_mm2": round(tot, 5),
               "min_pen_clearance_mm": round(min(gaps), 4)}
        out.append(rec)
        print(f"{fx:20s} {free['name']:18s} x {body['name']:10s} scorer={h['area']:.4f} "
              f"ink={tot:.5f} clear={min(gaps):+.4f}", flush=True)
(HERE / "nearmiss_ink_1802.json").write_text(json.dumps(out, indent=1))
