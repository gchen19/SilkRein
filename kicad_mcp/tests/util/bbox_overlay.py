"""Suite C — render an ObstaclePool's bboxes as a coloured overlay
on top of the rendered schematic PNG.

The overlay PNG goes under
``renders/phase_4_toy_fixtures/bbox_correctness/<datetimed_label>/<fixture>_overlay.png``
so the user can eyeball each obstacle's computed bbox against the
actually-rendered glyph. This is the automated continuation of the
``/tmp/label_sandbox/`` workflow ([[project-phase-4d-bbox-correctness]]
caught 12 bbox bugs that way).

Coordinate system: KiCad schematic mm-coords map 1:1 to the rendered
PNG. At DPI 200 the conversion is 200/25.4 = 7.874 pixels per mm.
The A4 sheet's (0, 0) is the top-left of the paper; the PNG
includes the full page including the title block and frame.

Per-kind colours kept distinct so multiple overlapping bboxes in a
crowded area can still be distinguished:

  body          → red
  pin_text      → light red
  pin_tip       → red dot
  label         → blue
  global_label  → cyan
  power_symbol  → magenta
  wire_segment  → grey
  no_connect    → orange
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

from kicad_mcp.authoring.sch.obstacle_pool import Kind, ObstaclePool


# (R, G, B, A) — alpha low enough to see the underlying glyph.
_KIND_COLOURS: dict[Kind, tuple[int, int, int, int]] = {
    Kind.BODY:         (220,  40,  40, 140),
    Kind.PIN_TEXT:     (240, 120, 120, 100),
    Kind.PIN_TIP:      (220,   0,   0, 220),
    Kind.LABEL:        ( 40,  80, 220, 140),
    Kind.GLOBAL_LABEL: ( 20, 180, 200, 140),
    Kind.POWER_SYMBOL: (200,  40, 200, 140),
    Kind.WIRE_SEGMENT: (120, 120, 120,  80),
    Kind.NO_CONNECT:   (240, 140,   0, 160),
}


def render_with_bbox_overlay(
    pool: ObstaclePool,
    base_png_path: Path,
    out_png_path: Path,
    *,
    dpi: int = 200,
) -> Path:
    """Open ``base_png_path``, draw each obstacle's bbox on top in
    its Kind-specific colour, write to ``out_png_path``.

    Caller renders the schematic first (via ``fixture_pool.build_and_pool``
    with ``render_to=...``) and passes that PNG here. Pixel-per-mm
    derived from ``dpi``.
    """
    ppmm = dpi / 25.4
    base = Image.open(base_png_path).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for ob in pool.iter_obstacles():
        colour = _KIND_COLOURS.get(ob.kind)
        if colour is None:
            continue
        x0, y0, x1, y1 = ob.bbox
        px0 = int(x0 * ppmm)
        py0 = int(y0 * ppmm)
        px1 = int(x1 * ppmm)
        py1 = int(y1 * ppmm)
        # PIN_TIP / NO_CONNECT are point-like — render as a small
        # crosshair instead of a thin invisible rectangle.
        if (px1 - px0) < 2 or (py1 - py0) < 2:
            cx, cy = (px0 + px1) // 2, (py0 + py1) // 2
            draw.line([(cx - 3, cy), (cx + 3, cy)], fill=colour, width=1)
            draw.line([(cx, cy - 3), (cx, cy + 3)], fill=colour, width=1)
        else:
            draw.rectangle([(px0, py0), (px1, py1)], outline=colour, width=1)
        # Anchor dot — distinct from the bbox so a debugger can see
        # which obstacle the bbox belongs to.
        ax = int(ob.anchor[0] * ppmm)
        ay = int(ob.anchor[1] * ppmm)
        anchor_fill = colour[:3] + (255,)
        draw.ellipse([(ax - 2, ay - 2), (ax + 2, ay + 2)], fill=anchor_fill)

    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(base, overlay).save(out_png_path, "PNG")
    return out_png_path
