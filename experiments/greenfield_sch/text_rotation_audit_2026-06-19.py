"""Text bbox ROTATION audit + width fix (2026-06-19).

Follow-on to text_bbox_audit_2026-06-19.py, which surfaced two things on review:
  (1) the free_text (Value) bbox under-covers wide strings — "BQ25622"'s last
      glyph pokes out — because `_register_free_text` uses text_w = n*font*0.85
      (the stroke-font ratio) and the debug overlay's overhang correction is
      LABEL-only.
  (2) "test text in ALL rotations" — rotation handling has bitten us before
      (the EXP-E free-text defect: justify+rot mishandled).

This authors free_text (normal + long) and a net label at rot 0/90/180/270 on a
blank sheet, then draws:
  BLUE  = production free_text bbox as stored (ratio 0.85)  — via build_pool_from_sch
  GREEN = WIDENED bbox (ratio 1.0)                          — the proposed keepout
  ORANGE/etc = production label/other boxes (draw_overlay)
so coverage and rotation can be eyeballed against the rendered glyphs.

Run from kicad_mcp/ with its venv:
  .venv/bin/python ../experiments/greenfield_sch/text_rotation_audit_2026-06-19.py
"""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

from kicad_mcp.rendering import render_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.obstacle_pool_debug import draw_overlay
from kicad_mcp.authoring.sch.label_geometry import oriented_text_bbox

OUT = Path(__file__).parent / "renders" / "text-rotation-audit-2026-06-19"
OUT.mkdir(parents=True, exist_ok=True)
DPI = 200
FONT = 1.27
WIDE_RATIO = 1.0          # proposed conservative ratio (vs production 0.85)

ROTS = [0, 90, 180, 270]
COL_X = {0: 55.0, 90: 150.0, 180: 250.0, 270: 350.0}
# (label, string, y, kind) — free_text rows then a label row
ROWS = [
    ("bq",   "BQ25622",         45.0, "text"),
    ("long", "TPS25810_CHG_EN", 130.0, "text"),
    ("lbl",  "VBUS_RAIL",       215.0, "label"),
]


def _sch() -> str:
    forms = []
    for _, s, y, kind in ROWS:
        for rot in ROTS:
            x = COL_X[rot]
            forms.append(
                f'\t({kind} "{s}" (at {x} {y} {rot})\n'
                f'\t\t(effects (font (size {FONT} {FONT})) (justify left bottom))\n'
                f'\t\t(uuid "tr-{kind}-{int(y)}-{rot}")\n\t)\n'
            )
    return ('(kicad_sch (version 20250114) (generator "audit") '
            '(generator_version "10.0")\n\t(uuid "00000000-0000-0000-0000-000000000abc")\n'
            '\t(paper "A3")\n\t(lib_symbols)\n' + "".join(forms) + ")\n")


def main():
    sch = OUT / "text_rot.kicad_sch"
    sch.write_text(_sch())
    png = OUT / "text_rot.png"
    r = render_schematic(sch, png, dpi=DPI)
    print("render:", r.get("ok"), r.get("width_px"), "x", r.get("height_px"))

    pool = build_pool_from_sch(sch)
    ov = OUT / "text_rot_overlay.png"
    draw_overlay(png, pool, ov, dpi=DPI, label_kinds=True)

    # draw the WIDENED (ratio 1.0) free_text boxes in green on top
    im = Image.open(ov).convert("RGB"); dr = ImageDraw.Draw(im)
    s = DPI / 25.4
    for _, string, y, kind in ROWS:
        if kind != "text":
            continue
        for rot in ROTS:
            x = COL_X[rot]
            # KiCad renders schematic text upright: 180 collapses to 0, 270 to 90
            # (text never upside-down/downward). The production free_text path
            # honours the literal angle -> box on the wrong side at 180/270. The
            # TARGET keepout normalises first, so green covers at all 4 rotations.
            rot_norm = 0 if rot % 180 == 0 else 90
            bb = oriented_text_bbox((x, y), text_w=len(string) * FONT * WIDE_RATIO,
                                    perp_up=FONT * 1.5, perp_down=0.0,
                                    rotation_deg=rot_norm, justify_h="left",
                                    justify_v="bottom")
            dr.rectangle([bb[0]*s, bb[1]*s, bb[2]*s, bb[3]*s],
                         outline=(0, 170, 0), width=3)
    out = OUT / "text_rot_overlay_fix.png"
    im.save(out)
    print("overlay:", out.name, "(BLUE=prod 0.85, GREEN=widened 1.0)")

    # per-rotation crops (each column), full height
    for rot in ROTS:
        x = COL_X[rot]
        im.crop((int((x-30)*s), int(20*s), int((x+50)*s), int(245*s))).save(
            OUT / f"crop_rot{rot}.png")
    print("crops:", [p.name for p in sorted(OUT.glob('crop_rot*.png'))])


if __name__ == "__main__":
    main()
