"""Debug overlay rendering for the obstacle pool.

After a schematic is rendered to PNG, draw every registered obstacle's
bounding box on top, colour-coded by :class:`Mutability`. The user can
open the overlay alongside the schematic PNG to verify exactly what
boxes the pool considers — the work-checking step that's been missing.

Coordinate mapping: KiCad places ``(at x y)`` in millimetres with
(0, 0) at the top-left of the paper. ``pdftoppm`` renders at a given
DPI; we mirror that math (``px = mm * dpi / 25.4``) to map obstacle
bboxes onto the PNG.

Colour scheme (matches the user's mental categories):

- **RIGID** (red)            — bodies + pin-name text (can't move)
- **ANCHOR_LOCKED** (orange) — labels + global_labels + power symbols
- **HIER_PINNED** (yellow)   — hierarchical labels (anchor + rot both fixed)
- **FULLY_MUTABLE** (blue)   — free text + DNP callouts
- **WIRE_ROUTED** (green)    — wire segments
- **SUBSYSTEM_REGION** (grey, thin)
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .annotation_collisions import LABEL_CONNECTION_PAD_MM
from .obstacle_pool import Kind, Mutability, Obstacle, ObstaclePool
from .text_layout import CHAR_WIDTH_RATIO

# Visual-only correction. ``annotation_text_bbox`` uses
# ``CHAR_WIDTH_RATIO = 0.85`` to estimate plain-text width — locked in
# because every downstream collision-tuned subsystem (trace solver,
# label/wire balance, body keepout) was calibrated against that
# value. Sandbox-measured true ratios for realistic net-label strings
# run 0.85-0.97 (TPS25810_CHG_EN 0.944, TPS25810_CHG_HI_EN 0.914,
# 000000000000000 0.963). The visible glyph overhangs the stored
# bbox by up to ~0.10 × font × char-count on the text-end edge. To
# match the rendered text exactly without re-baselining downstream
# behavior, inflate the overlay-drawn bbox by this delta on the
# text-end edge — visualization only, pool data unchanged.
_OVERLAY_RATIO_DELTA = 0.97 - CHAR_WIDTH_RATIO


def _glyph_bbox_for_overlay(
    ob: Obstacle,
) -> tuple[float, float, float, float]:
    """Return the bbox to DRAW for ``ob``.

    For most kinds this is ``ob.bbox`` unchanged. For plain
    ``Kind.LABEL`` items the stored bbox has
    ``LABEL_CONNECTION_PAD_MM`` baked in on the wire side as a
    keepout pad (so the resolver pushes pin_text away); the visible
    glyph occupies only the part of the bbox away from the wire.
    Shrink the wire-side edge toward the anchor so the rendered
    rectangle wraps the actual rendered text instead of including
    the keepout pad.

    For ``Kind.FREE_TEXT`` (Reference/Value property text + free text)
    the stored bbox uses the *perceptual* 0.85 char-width ratio the
    scorer is calibrated on (deliberately under the physical glyph). The
    registrar attaches a faithful ``render_bbox`` (true glyph width +
    cap/descender, upright at 180/270) which we draw verbatim when
    present. Older/geometry-built obstacles without it fall back to the
    text-end-overhang + point-reflection approximation below.
    VISUALISATION ONLY; the pool/scorer ``bbox`` is never mutated.
    """
    if ob.kind == Kind.FREE_TEXT and ob.render_bbox is not None:
        return ob.render_bbox
    x0, y0, x1, y1 = ob.bbox
    if ob.kind == Kind.FREE_TEXT:
        ax, ay = ob.anchor
        # KiCad renders schematic text UPRIGHT: an (at … 180) reads like 0 and
        # (at … 270) like 90. ``oriented_text_bbox`` honours the literal angle,
        # so the stored bbox lands on the WRONG side at 180/270. Reflect it
        # across the anchor on the reading axis to where the glyph actually
        # renders. (These angles aren't emitted by the pipeline today — property
        # text is only 0/90 — but this keeps a synthetic audit at any rotation
        # faithful. Display-only; the pool/scorer bbox is never mutated.)
        rot = int(round(ob.rotation_deg)) % 360
        if rot in (180, 270):
            # the stored box is the upright box ROTATED 180° about the anchor
            # (180 vs 0, 270 vs 90 differ by a half-turn), so a POINT reflection
            # through the anchor — both axes — recovers the rendered upright box.
            x0, x1 = 2 * ax - x1, 2 * ax - x0
            y0, y1 = 2 * ay - y1, 2 * ay - y0
        w = x1 - x0
        h = y1 - y0
        # char count is implicit in the reading-axis length (the name may
        # carry a "[Value] " prefix, so don't use len(ob.name)).
        overhang = max(w, h) * (_OVERLAY_RATIO_DELTA / CHAR_WIDTH_RATIO)
        if w >= h:  # extend the reading-axis edge farther from the anchor
            if abs(ax - x0) <= abs(ax - x1):
                x1 = x1 + overhang
            else:
                x0 = x0 - overhang
        else:
            if abs(ay - y0) <= abs(ay - y1):
                y1 = y1 + overhang
            else:
                y0 = y0 - overhang
        return (x0, y0, x1, y1)
    if ob.kind != Kind.LABEL:
        return (x0, y0, x1, y1)
    ax, ay = ob.anchor
    pad = LABEL_CONNECTION_PAD_MM
    # The anchor sits ``pad`` mm inside the wire-side edge. The wire
    # side runs along the TEXT axis — whichever bbox dimension is
    # larger (text extends along that axis; perpendicular axis is
    # just cap-height + descender, ≈ 1.5 mm at 1.27 mm font). Pick
    # the larger axis, then pick whichever edge along it is closer
    # to the anchor — that's the wire-side edge.
    w = x1 - x0
    h = y1 - y0
    # Cap-height + descender; matches the asymmetric extent applied by
    # ``annotation_text_bbox``. Inverts to recover the font size used
    # at registration so we can re-derive the text-glyph overhang.
    text_axis_size = max(min(w, h) / 1.2, 0.1)
    n_chars = len(ob.name)
    overhang = n_chars * text_axis_size * _OVERLAY_RATIO_DELTA
    if w >= h:
        if abs(ax - x0) <= abs(ax - x1):
            x0 = min(x0 + pad, x1 - 0.1)
            x1 = x1 + overhang
        else:
            x1 = max(x1 - pad, x0 + 0.1)
            x0 = x0 - overhang
    else:
        if abs(ay - y0) <= abs(ay - y1):
            y0 = min(y0 + pad, y1 - 0.1)
            y1 = y1 + overhang
        else:
            y1 = max(y1 - pad, y0 + 0.1)
            y0 = y0 - overhang
    return (x0, y0, x1, y1)


# Colour per mutability class (RGBA). Alpha 90 (~35%) keeps the
# underlying schematic visible underneath.
_COLOUR_BY_MUTABILITY: dict[Mutability, tuple[int, int, int, int]] = {
    Mutability.RIGID:           (220, 30, 30, 90),     # red
    Mutability.ANCHOR_LOCKED:   (240, 140, 30, 90),    # orange
    Mutability.HIER_PINNED:     (220, 200, 40, 90),    # yellow
    Mutability.FULLY_MUTABLE:   (40, 100, 220, 90),    # blue
    Mutability.WIRE_ROUTED:     (50, 170, 70, 90),     # green
}

# Outline width per category, in pixels. RIGID gets the heaviest
# outline so it reads as "this is the thing nothing else can cross."
_OUTLINE_WIDTH: dict[Mutability, int] = {
    Mutability.RIGID: 2,
    Mutability.ANCHOR_LOCKED: 2,
    Mutability.HIER_PINNED: 2,
    Mutability.FULLY_MUTABLE: 1,
    Mutability.WIRE_ROUTED: 1,
}


def mm_to_px(value_mm: float, dpi: int) -> int:
    return int(round(value_mm * dpi / 25.4))


def draw_overlay(
    base_png: Path | str,
    pool: ObstaclePool,
    out_png: Path | str,
    *,
    dpi: int = 150,
    sheet_origin_mm: tuple[float, float] = (0.0, 0.0),
    label_kinds: bool = True,
) -> dict:
    """Render the pool's obstacles on top of ``base_png``.

    ``sheet_origin_mm`` shifts every bbox by this offset before
    converting to pixels — useful if the renderer's coordinate
    origin differs from KiCad's (e.g. crop region). Defaults to
    ``(0, 0)`` which matches the standard kicad-cli PDF export.

    ``label_kinds=True`` writes the obstacle's :class:`Kind` name
    next to the top-left corner of each bbox, so when many overlap
    you can still tell what each one is.

    Returns ``{ok, out_png, obstacle_count, kind_counts}`` for caller
    diagnostics.
    """
    base = Path(base_png)
    if not base.is_file():
        return {"ok": False, "reason": f"base PNG not found: {base}"}

    img = Image.open(base).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    ox_mm, oy_mm = sheet_origin_mm
    kind_counts: dict[str, int] = {}

    for ob in pool.iter_obstacles():
        x0_mm, y0_mm, x1_mm, y1_mm = _glyph_bbox_for_overlay(ob)
        x0 = mm_to_px(x0_mm - ox_mm, dpi)
        y0 = mm_to_px(y0_mm - oy_mm, dpi)
        x1 = mm_to_px(x1_mm - ox_mm, dpi)
        y1 = mm_to_px(y1_mm - oy_mm, dpi)
        if x1 <= x0:
            x1 = x0 + 1
        if y1 <= y0:
            y1 = y0 + 1

        colour = _COLOUR_BY_MUTABILITY.get(
            ob.mutability, (180, 180, 180, 90),
        )
        outline = (*colour[:3], 255)  # opaque outline, transparent fill
        width = _OUTLINE_WIDTH.get(ob.mutability, 1)
        # Filled translucent rectangle + opaque outline.
        draw.rectangle([x0, y0, x1, y1], fill=colour, outline=outline, width=width)
        if label_kinds and font is not None:
            tag = ob.kind.value
            draw.text((x0 + 2, max(0, y0 - 10)), tag, fill=outline, font=font)

        kind_counts[ob.kind.value] = kind_counts.get(ob.kind.value, 0) + 1

    composed = Image.alpha_composite(img, overlay).convert("RGB")
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out)

    return {
        "ok": True,
        "out_png": str(out),
        "obstacle_count": len(pool),
        "kind_counts": kind_counts,
    }


def draw_legend(
    out_png: Path | str, *, scale: int = 1,
) -> dict:
    """Render a small legend PNG mapping colours to mutability classes.

    Useful as a side-by-side reference when reviewing overlays.
    """
    cell = 30 * scale
    pad = 8 * scale
    items = list(_COLOUR_BY_MUTABILITY.items())
    img = Image.new("RGB", (260 * scale, len(items) * (cell + pad) + pad), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    for i, (mut, colour) in enumerate(items):
        y = pad + i * (cell + pad)
        draw.rectangle(
            [pad, y, pad + cell, y + cell],
            fill=(*colour[:3], 255),
            outline=(0, 0, 0, 255),
        )
        if font is not None:
            draw.text(
                (pad + cell + pad, y + cell // 4),
                mut.value,
                fill=(0, 0, 0),
                font=font,
            )
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return {"ok": True, "out_png": str(out)}
