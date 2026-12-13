"""Emit the 5 near-miss fixtures at recorded combos and report, for every
FREE_TEXT x BODY overlapping pair, the bbox area vs the glyph-band ink proxy."""
from __future__ import annotations
import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, emit_fixed
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.boundary_score import _overlap_area
from kicad_mcp.authoring.sch.pair_classify import (
    _annotation_frame_zone, _annotation_ink_zone)

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
FX = sys.argv[2:]
rows = []
for fx in FX:
    p = OUT / f"{fx}.kicad_sch"
    if not p.exists():
        combo = json.loads((GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
        p.write_text(emit_fixed(fx, combo))
        print(f"emitted {fx}", flush=True)
    pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
    obs = list(pool.iter_obstacles())
    texts = [o for o in obs if o.kind is Kind.FREE_TEXT]
    bodies = [o for o in obs if o.kind is Kind.BODY]
    for t in texts:
        for b in bodies:
            if t.uuid.rsplit("/prop/", 1)[0] == b.uuid:
                continue
            a_bbox = _overlap_area(t.bbox, b.bbox)
            if a_bbox <= 0:
                continue
            a_frame = _overlap_area(_annotation_frame_zone(t), b.bbox)
            a_ink = _overlap_area(_annotation_ink_zone(t), b.bbox)
            rows.append(dict(fixture=fx, caption=t.name, body=b.name,
                             bbox_area=round(a_bbox, 5),
                             frame_area=round(a_frame, 5),
                             ink_area=round(a_ink, 5),
                             cap_bbox=[round(c,4) for c in t.bbox],
                             cap_glyph=[round(c,4) for c in t.glyph_ink_bbox] if t.glyph_ink_bbox else None,
                             body_bbox=[round(c,4) for c in b.bbox]))
for r in sorted(rows, key=lambda r: -r["bbox_area"]):
    print(f"{r['fixture']:22s} {r['caption']:22s} x {r['body']:14s} bbox={r['bbox_area']:8.5f} frame={r['frame_area']:8.5f} INK={r['ink_area']:8.5f}")
    print(f"    cap_bbox={r['cap_bbox']} glyph={r['cap_glyph']} body={r['body_bbox']}")
(OUT / "probe5.json").write_text(json.dumps(rows, indent=1))
