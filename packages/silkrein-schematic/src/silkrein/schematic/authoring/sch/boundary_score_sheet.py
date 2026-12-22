"""Off-sheet detection: sheet dimensions, ``detect_outside_sheet`` and ``sheet_rect_from_sch``.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .boundary_score_model import (
    Tier,
    Violation,
    ViolationKind,
)
from .obstacle_pool import Kind, ObstaclePool

# ----------------------------------------------------------------
# Off-sheet content (SR-279)
# ----------------------------------------------------------------

# Canonical KiCad page sizes, landscape (W, H) in mm. sch_gd's emitter
# (``sch_gd/serialize.py::_PAGE_DIMS``) aliases THIS table so the scorer and
# the emitter can never disagree about what fits on a page.
SHEET_DIMS_MM: dict[str, tuple[float, float]] = {
    "A5": (210.0, 148.0), "A4": (297.0, 210.0), "A3": (420.0, 297.0),
    "A2": (594.0, 420.0), "A1": (841.0, 594.0), "A0": (1189.0, 841.0),
    "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
}

# Kinds priced by the off-sheet pass, and the (tier, kind) they map to.
# PIN_TEXT / PIN_TIP / PIN_STUB are derived from their BODY (counting them
# would multiply one off-sheet part into dozens of violations);
# SUBSYSTEM_REGION banners span content and carry no independent info;
# NO_CONNECT / DNP_CALLOUT / FREE_TEXT are decorations.
_OUTSIDE_SHEET_TIER: dict[Kind, tuple[Tier, "ViolationKind"]] = {
    Kind.BODY: (Tier.LETHAL, ViolationKind.PART_OUTSIDE_SHEET),
    Kind.LABEL: (Tier.HARD, ViolationKind.LABEL_OUTSIDE_SHEET),
    Kind.GLOBAL_LABEL: (Tier.HARD, ViolationKind.LABEL_OUTSIDE_SHEET),
    Kind.HIER_LABEL: (Tier.HARD, ViolationKind.LABEL_OUTSIDE_SHEET),
    Kind.POWER_SYMBOL: (Tier.HARD, ViolationKind.LABEL_OUTSIDE_SHEET),
    Kind.WIRE_SEGMENT: (Tier.HARD, ViolationKind.WIRE_OUTSIDE_SHEET),
}


def detect_outside_sheet(
    pool: ObstaclePool,
    sheet_rect: tuple[float, float, float, float],
) -> list[Violation]:
    """One violation per body/label/power-symbol/wire whose bbox is not fully
    inside ``sheet_rect`` (``(x0, y0, x1, y1)`` mm — normally the full page).

    ``overlap_area_mm2`` carries the bbox area OUTSIDE the rect (how much ink
    the printed page loses): it grows as an item slides off-page and saturates
    at the full bbox area once fully ejected, so partial straddles always read
    cheaper than full ejection. Pure function of the pool; callers opt in by
    passing a rect (see ``score_pool(sheet_rect=)``).
    """
    return _detect_outside_sheet_impl(pool, sheet_rect)


def sheet_rect_from_sch(sch_path: Path | str) -> Optional[tuple[float, float, float, float]]:
    """Read ``(paper "A4")`` from a ``.kicad_sch`` and return the full-page
    rect ``(0, 0, W, H)`` in mm — the honest cut-off-on-print boundary.

    Honors an optional ``portrait`` token by swapping W/H. Unknown or absent
    paper size → ``None`` (the off-sheet pass silently disables rather than
    guessing a boundary).
    """
    m = re.search(r'\(paper\s+"([^"]+)"(\s+portrait)?\s*\)', Path(sch_path).read_text()[:4096])
    if not m:
        return None
    dims = SHEET_DIMS_MM.get(m.group(1))
    if dims is None:
        return None
    w, h = dims
    if m.group(2):
        w, h = h, w
    return (0.0, 0.0, w, h)


def _detect_outside_sheet_impl(
    pool: ObstaclePool,
    sheet_rect: tuple[float, float, float, float],
) -> list[Violation]:
    rx0, ry0, rx1, ry1 = sheet_rect
    out: list[Violation] = []
    for ob in pool.iter_obstacles():
        mapped = _OUTSIDE_SHEET_TIER.get(ob.kind)
        if mapped is None:
            continue
        x0, y0, x1, y1 = ob.bbox
        if x0 >= rx0 and y0 >= ry0 and x1 <= rx1 and y1 <= ry1:
            continue
        area = max(0.0, (x1 - x0)) * max(0.0, (y1 - y0))
        ix = max(0.0, min(x1, rx1) - max(x0, rx0))
        iy = max(0.0, min(y1, ry1) - max(y0, ry0))
        outside = max(0.0, area - ix * iy)
        tier, kind = mapped
        noun = {Kind.BODY: "part", Kind.WIRE_SEGMENT: "wire"}.get(ob.kind, ob.kind.value)
        out.append(Violation(
            tier=tier, kind=kind, items=(ob.uuid,),
            overlap_area_mm2=outside,
            location=((x0 + x1) / 2.0, (y0 + y1) / 2.0),
            description=(
                f"{noun} '{ob.name}' extends beyond the sheet "
                f"({outside:.2f} mm² outside the {rx1 - rx0:.0f}x{ry1 - ry0:.0f} mm page "
                f"- cut off on print)"
            ),
        ))
    return out
