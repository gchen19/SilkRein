"""Text / label / net-label bbox faithfulness audit (2026-06-19).

Follow-on to the body bbox audit (bbox_audit_2026-06-18.py). The body+pin bbox is
proven faithful; the open gap was TEXT — pin-name text, Reference/Value fields,
net labels, and global-label net-class glyphs are what the bq's remaining ~20
soft/cosmetic defects (wire_over_pin_text x9, label_over_pin_text x3, ...) collide
with, and what motif_footprint's CHAR_WIDTH_RATIO allowance models UNVERIFIED.

Method: reuse the PRODUCTION obstacle model — `build_pool_from_sch` parses the
emitted schematic into the exact bboxes the scorer uses (pin_text RIGID/red,
label+global_label+power_symbol ANCHOR_LOCKED/orange, body RIGID/red, wires green)
and `obstacle_pool_debug.draw_overlay` paints them on the render. So this audits
the real model, not a re-derivation.

Coverage: the bq (assemble_spread) supplies pin-name text + local net labels
(VBUS/PMID/SYS/REGN) + power symbols. The bq has no global labels, so we INJECT
global labels of every net-class shape (input/output/bidirectional/tri_state/
passive) at all four rotations into the open top band — one overlay covers all
text classes through the production parser.

Run from kicad_mcp/ with its venv:
  .venv/bin/python ../experiments/greenfield_sch/text_bbox_audit_2026-06-19.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.rendering import render_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.obstacle_pool_debug import draw_overlay

from build_bq import build, assemble_spread, SER_KW

OUT = Path(__file__).parent / "renders" / "text-bbox-audit-2026-06-19"
OUT.mkdir(parents=True, exist_ok=True)
DPI = 200

# --- inject global labels: shapes x rotations, in the empty top band ----------
SHAPES = ["input", "output", "bidirectional", "tri_state", "passive"]
ROTS = [0, 90, 180, 270]
COL_X = {0: 35.0, 90: 90.0, 180: 145.0, 270: 195.0}


def _global_labels() -> str:
    out = []
    for ri, shape in enumerate(SHAPES):
        y = 18.0 + ri * 14.0
        for rot in ROTS:
            x = COL_X[rot]
            txt = f"{shape[:4].upper()}{rot}"
            out.append(
                f'\t(global_label "{txt}" (shape {shape}) (at {x} {y} {rot})\n'
                f'\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
                f'\t\t(uuid "gl-{ri}-{rot}")\n\t)\n'
            )
    return "".join(out)


def main():
    geom, parts, cat, spec = build(assemble_spread)
    sch_text = serialize(geom, parts, cat, **SER_KW)
    cut = sch_text.rstrip().rfind(")")
    sch_text = sch_text[:cut] + _global_labels() + sch_text[cut:]

    sch = OUT / "bq_text.kicad_sch"
    sch.write_text(sch_text)

    png = OUT / "bq_text.png"
    r = render_schematic(sch, png, dpi=DPI)
    print("render:", r.get("ok"), r.get("width_px"), "x", r.get("height_px"))

    pool = build_pool_from_sch(sch)
    ov = OUT / "bq_text_overlay.png"
    res = draw_overlay(png, pool, ov, dpi=DPI, label_kinds=True)
    print("overlay(all):", res.get("ok"), "obstacles:", res.get("obstacle_count"))
    for k, n in sorted(res.get("kind_counts", {}).items()):
        print(f"    {k:16} x{n}")

    # TEXT-ONLY overlay (the classes this audit is about) — readable coverage.
    from kicad_mcp.authoring.sch.obstacle_pool import ObstaclePool
    TEXT_KINDS = {"pin_text", "label", "global_label", "power_symbol"}
    tpool = ObstaclePool()
    for ob in pool.iter_obstacles():
        if ob.kind.value in TEXT_KINDS:
            try:
                tpool.add(ob)
            except ValueError:
                pass
    ovt = OUT / "bq_text_overlay_textonly.png"
    draw_overlay(png, tpool, ovt, dpi=DPI, label_kinds=True)
    print("overlay(text-only):", ovt.name)

    # crops for review (px = mm * DPI / 25.4)
    from PIL import Image
    im = Image.open(ovt); W, H = im.size
    s = DPI / 25.4
    def crop(x0, y0, x1, y1, name):
        im.crop((int(x0*s), int(y0*s), int(x1*s), int(y1*s))).save(OUT / name)
    crop(60, 95, 160, 185, "crop_ic_pintext.png")      # IC body + pin-name text
    crop(150, 95, 210, 185, "crop_labels_power.png")    # net labels + power syms
    crop(10, 10, 210, 90, "crop_global_labels.png")     # injected global labels
    print("crops:", [p.name for p in sorted(OUT.glob('crop_*.png'))])


if __name__ == "__main__":
    main()
