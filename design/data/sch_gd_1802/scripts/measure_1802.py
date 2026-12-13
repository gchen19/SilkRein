"""SR-1802 step 2 -- measure the REAL drawn ink for every caption-ruler finding.

For each violation recorded by rescore_1802.py: derive the wire centreline from
the scorer's wire obstacle bbox (the same collapse the detector does), locate the
DRAWN wire in the SVG by geometry (so its pen width and colour are KiCad's, not
assumed), locate the DRAWN caption glyphs by <desc> + position, and integrate the
intersection of the two stroked regions.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from svg_ink import export_svg, parse_svg, shared_ink, _dist_to_segs  # noqa: E402

SCRATCH = Path(__file__).parent
SCH_DIR = Path(sys.argv[1]).resolve()
RESCORE = Path(sys.argv[2]).resolve()
OUT = Path(sys.argv[3]).resolve()
ONLY = set(sys.argv[4].split(",")) if len(sys.argv) > 4 else None
SVG_DIR = SCRATCH / "svg"
PITCH = 0.004


def centreline(bbox):
    x0, y0, x1, y1 = bbox
    if (x1 - x0) <= (y1 - y0):
        x = (x0 + x1) / 2
        return np.asarray([[[x, y0], [x, y1]]], float), True
    y = (y0 + y1) / 2
    return np.asarray([[[x0, y], [x1, y]]], float), False


def find_wire(paths, seg, tol=0.06):
    a, b = seg[0, 0], seg[0, 1]
    best = None
    for p in paths:
        for s in p["segs"]:
            d = min(max(np.hypot(*(s[0] - a)), np.hypot(*(s[1] - b))),
                    max(np.hypot(*(s[0] - b)), np.hypot(*(s[1] - a))))
            if d <= tol and (best is None or d < best[0]):
                best = (d, p, s)
    return best


def find_text(texts, want, bbox, used):
    """The drawn glyph group for this caption: desc == the caption string,
    nearest to the scorer's box centre."""
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    cands = []
    for i, t in enumerate(texts):
        if t["text"] != want:
            continue
        tx0, ty0, tx1, ty1 = t["bbox"]
        d = np.hypot((tx0 + tx1) / 2 - cx, (ty0 + ty1) / 2 - cy)
        cands.append((d, i, t))
    if not cands:
        return None
    cands.sort(key=lambda c: (c[1] in used, c[0]))
    return cands[0]


rescore = json.loads(RESCORE.read_text())
rows = []
for fx, rec in sorted(rescore.items()):
    hits = [h for h in rec.get("hits", []) if h["kind"] in
            ("label_over_annotation", "sub_threshold_graze", "annotation_over_annotation")]
    hits = [h for h in hits if any(i["kind"] == "wire_segment" for i in h["items"])
            or h["kind"] == "sub_threshold_graze"]
    if ONLY and fx not in ONLY:
        continue
    want_any = [h for h in rec.get("hits", []) if h["kind"] == "label_over_annotation"]
    if not want_any and not ONLY:
        continue
    sch = SCH_DIR / f"{fx}.kicad_sch"
    try:
        svg = export_svg(sch, SVG_DIR)
        doc = parse_svg(svg)
    except Exception as e:  # noqa: BLE001
        rows.append({"fixture": fx, "error": f"svg: {type(e).__name__}: {e}"})
        print(f"{fx}: SVG ERROR {e}", flush=True)
        continue
    used = set()
    for h in rec.get("hits", []):
        if h["kind"] != "label_over_annotation":
            continue
        free = next(i for i in h["items"] if i["kind"] == "free_text")
        wire = next((i for i in h["items"] if i["kind"] == "wire_segment"), None)
        row = {"fixture": fx, "tier": h["tier"], "kind": h["kind"],
               "caption": free["name"], "caption_box": free["bbox"],
               "scorer_area": h["area"], "desc": h["desc"], "loc": h["loc"]}
        if wire is None:
            row["error"] = "no wire_segment item"
            rows.append(row)
            continue
        seg, vertical = centreline(wire["bbox"])
        row["wire_box"] = wire["bbox"]
        row["wire_axis"] = "V" if vertical else "H"
        fw = find_wire(doc["paths"], seg)
        if fw is None:
            row["error"] = "drawn wire not found in SVG"
            rows.append(row)
            print(f"  {fx} {free['name']}: WIRE NOT FOUND", flush=True)
            continue
        dmatch, p, s = fw
        row["wire_match_mm"] = round(float(dmatch), 4)
        row["wire_pen_mm"] = p["w"]
        row["wire_color"] = p["color"]
        txt = free["name"].split("] ", 1)[1] if "] " in free["name"] else free["name"]
        ft = find_text(doc["texts"], txt, free["bbox"], used)
        if ft is None:
            row["error"] = f"drawn glyphs for {txt!r} not found in SVG"
            rows.append(row)
            print(f"  {fx} {txt!r}: TEXT NOT FOUND", flush=True)
            continue
        dtext, idx, t = ft
        used.add(idx)
        row["text_match_mm"] = round(float(dtext), 4)
        row["text_pen_mm"] = t["w"]
        row["text_color"] = t["color"]
        row["ink_bbox"] = [round(float(v), 4) for v in t["bbox"]]
        row["n_glyph_segs"] = int(len(t["segs"]))
        wseg = np.asarray([[s[0], s[1]]], float)
        m = shared_ink(wseg, p["w"], t["segs"], t["w"], PITCH)
        row.update(m)
        # how far the wire centreline sits ACROSS the caption box (0 = edge)
        bx0, by0, bx1, by1 = free["bbox"]
        if vertical:
            row["across_frac"] = round((seg[0, 0, 0] - bx0) / max(1e-9, bx1 - bx0), 3)
        else:
            row["across_frac"] = round((seg[0, 0, 1] - by0) / max(1e-9, by1 - by0), 3)
        # same, in the drawn INK frame
        ix0, iy0, ix1, iy1 = t["bbox"]
        if vertical:
            row["across_frac_ink"] = round((seg[0, 0, 0] - ix0) / max(1e-9, ix1 - ix0), 3)
        else:
            row["across_frac_ink"] = round((seg[0, 0, 1] - iy0) / max(1e-9, iy1 - iy0), 3)
        rows.append(row)
        print(f"  {fx:26s} {free['name']:22s} scorer={h['area']:.4f} "
              f"ink={row['ink_mm2']:.5f} gap={row['pen_clearance_mm']:+.4f} "
              f"across={row['across_frac']:.2f}/{row['across_frac_ink']:.2f} "
              f"{row['wire_axis']}", flush=True)

OUT.write_text(json.dumps(rows, indent=1))
ok = [r for r in rows if "ink_mm2" in r]
print(f"\nmeasured {len(ok)}/{len(rows)}; "
      f"zero-ink {sum(1 for r in ok if r['ink_mm2'] == 0)}; "
      f"nonzero {sum(1 for r in ok if r['ink_mm2'] > 0)}")
