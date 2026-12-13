"""For every FREE_TEXT x FREE_TEXT pair whose bboxes overlap, report the three
candidate rulers: raw bbox area, SR-1802's frame zone, and the GLYPH BAND on both
sides. Compared against design/data/sch_gd_1802/soft_annotation_over_annotation.csv."""
from __future__ import annotations
import csv, sys
from pathlib import Path
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.boundary_score import _overlap_area
from kicad_mcp.authoring.sch.pair_classify import _annotation_frame_zone, _annotation_ink_zone

SCH = Path(sys.argv[1]); CSV = Path(sys.argv[2])
oracle = {}
for r in csv.DictReader(CSV.open()):
    oracle[(r["fixture"], tuple(sorted((r["item_a"], r["item_b"]))))] = (
        float(r["svg_ink_mm2"]), r["verdict"], float(r["scorer_area_mm2"]))

rows = []
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    obs = [o for o in build_pool_from_sch(p, drop_hidden_pin_names=True).iter_obstacles()
           if o.kind is Kind.FREE_TEXT]
    for i, a in enumerate(obs):
        for b in obs[i+1:]:
            raw = _overlap_area(a.bbox, b.bbox)
            if raw <= 0:
                continue
            frame = _overlap_area(_annotation_frame_zone(a), _annotation_frame_zone(b))
            band = _overlap_area(_annotation_ink_zone(a), _annotation_ink_zone(b))
            k = (fx, tuple(sorted((a.name, b.name))))
            ink, verdict, sc = oracle.get(k, (None, "", None))
            rows.append((fx, a.name, b.name, raw, frame, band, ink, verdict))
rows.sort(key=lambda r: -(r[6] if r[6] is not None else -1))
print(f"{'fixture':22s} {'a':18s} {'b':18s} {'bbox':>7s} {'frame':>7s} {'BAND':>7s} {'svg_ink':>8s} verdict")
for fx,a,b,raw,frame,band,ink,v in rows:
    print(f"{fx:22s} {a:18s} {b:18s} {raw:7.3f} {frame:7.3f} {band:7.3f} "
          f"{'' if ink is None else f'{ink:8.5f}'} {v}")
print(f"\n{len(rows)} bbox-overlapping FREE_TEXT pairs; frame>=0.5: "
      f"{sum(1 for r in rows if r[4]>=0.5)}; band>=0.5: {sum(1 for r in rows if r[5]>=0.5)}; "
      f"band>0: {sum(1 for r in rows if r[5]>0)}")
