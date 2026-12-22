"""Per-violation PNG overlay for :mod:`boundary_score`.

Given a rendered schematic PNG and a :class:`BoundaryScore`, draw each
violation's location + bbox on top of the render, color-coded by tier:

- LETHAL   → red, thick outline
- HARD     → orange, thick outline
- SOFT     → yellow, medium outline
- COSMETIC → grey, thin outline

The point: when ``boundary_score`` says "37 HARD violations", the
overlay PNG lets a reviewer see *where* in seconds rather than parsing
the JSON and projecting coords onto a render mentally.

PIL is the only runtime dep. The base PNG is whatever the schematic
emitter produces via :func:`render_schematic` (kicad-cli + pdftoppm).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

from .boundary_score import BoundaryScore, Tier, Violation
from .obstacle_pool import ObstaclePool

# RGBA per tier. Alpha kept low so the underlying schematic stays
# visible behind the overlay.
_TIER_COLOURS: dict[Tier, tuple[int, int, int, int]] = {
    Tier.LETHAL:   (220,   0,   0, 200),
    Tier.HARD:     (240, 140,   0, 180),
    Tier.SOFT:     (220, 200,   0, 160),
    Tier.COSMETIC: (120, 120, 120, 100),
}

# Outline width per tier (px). Higher tiers get thicker borders so the
# eye lands on them first.
_TIER_WIDTHS: dict[Tier, int] = {
    Tier.LETHAL:   3,
    Tier.HARD:     2,
    Tier.SOFT:     2,
    Tier.COSMETIC: 1,
}


def render_with_violation_overlay(
    score: BoundaryScore,
    pool: ObstaclePool,
    base_png_path: Path,
    out_png_path: Path,
    *,
    dpi: int = 200,
    tiers: Optional[set[Tier]] = None,
) -> Path:
    """Render the schematic PNG with per-violation overlays.

    For each :class:`Violation`, look up its items in the pool and
    draw both items' bboxes + a connecting line at the violation's
    centroid. The line makes it visually obvious which two obstacles
    are clashing, even when their bboxes are similar colours.

    ``tiers`` filters which tiers to render — pass
    ``{Tier.LETHAL, Tier.HARD}`` to suppress SOFT/COSMETIC noise on
    dense designs. ``None`` means all tiers.
    """
    ppmm = dpi / 25.4
    base = Image.open(base_png_path).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    selected_tiers = tiers if tiers is not None else set(Tier)

    for violation in score.all():
        if violation.tier not in selected_tiers:
            continue
        colour = _TIER_COLOURS[violation.tier]
        width = _TIER_WIDTHS[violation.tier]

        # Resolve obstacles by uuid (for bbox-based violations) or
        # fall back to the violation's reported location (for LETHAL
        # interior-point crossings, which don't have a meaningful
        # pair-overlap bbox).
        for uuid in violation.items:
            ob = pool.get(uuid)
            if ob is None:
                continue
            x0, y0, x1, y1 = ob.bbox
            px0 = int(x0 * ppmm)
            py0 = int(y0 * ppmm)
            px1 = int(x1 * ppmm)
            py1 = int(y1 * ppmm)
            if (px1 - px0) < 2 or (py1 - py0) < 2:
                cx, cy = (px0 + px1) // 2, (py0 + py1) // 2
                r = 4
                draw.ellipse(
                    [(cx - r, cy - r), (cx + r, cy + r)],
                    outline=colour, width=width,
                )
            else:
                draw.rectangle(
                    [(px0, py0), (px1, py1)],
                    outline=colour, width=width,
                )

        # Crosshair at the violation centroid — eye-grabber for
        # high-density renders where individual bboxes blur together.
        cx = int(violation.location[0] * ppmm)
        cy = int(violation.location[1] * ppmm)
        r = 6
        draw.line([(cx - r, cy), (cx + r, cy)], fill=colour, width=width)
        draw.line([(cx, cy - r), (cx, cy + r)], fill=colour, width=width)

    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(base, overlay).save(out_png_path, "PNG")
    return out_png_path
