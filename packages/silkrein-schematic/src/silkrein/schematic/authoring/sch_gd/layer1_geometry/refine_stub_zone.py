"""SR-2845 — the first stub tier of a placed power glyph is not room for a decoupler.

The legibility refine runs after the power placer. Each nudge moves a cap and the
glyphs on the cap's own pins; every other part's glyphs stay where the placer put
them, and the refine's gate prices nothing about the room those glyphs stand in.
On solar_charger_full ``sheet_p1`` it moved C15 down 3.81 mm and left 1.27 mm, to
between the rows of U5's IN pins 2 and 3, 3 mm left of the pin tips: inside the fan
the ``+5V`` glyphs of those pins had already been placed in. The gate accepted both
nudges on cost. The passes that run next (the dirty-glyph re-stub, the pierce
re-face) then moved the chip's arrows on a sheet the refine never scored.

The zone here is the one the issue's verification signal names: the first stub
tier (2.54 mm) outward of a pin that carries a power glyph, with the half grid
either side that the glyph's own stem needs. A nudge may not put the moved cap's
body into more such zones of OTHER parts' glyphs than it stood in before the
nudge. A cap that placement already left in a zone may still move within it or
out of it.
"""
from __future__ import annotations

_BBox = tuple[float, float, float, float]

#: The power placer's shortest stub (``power_glyph_refine._PWR_STUBS_MM[0]``).
FIRST_TIER_MM = 2.54
#: Room either side of the stub, and past its end: half the glyph's width.
_MARGIN_MM = 1.27
_EPS = 1e-6
#: Off switch for an A/B (and for the tests that measure the pass without it).
ENABLED = True


def stub_zone(ps) -> _BBox | None:
    """The first-tier zone of ``ps``: from its pin (``ps.at``) ``FIRST_TIER_MM``
    along the pin's outward axis, widened by ``_MARGIN_MM`` either side and past
    the far end. Nothing behind the pin tip (that is the owner's body). ``None``
    for a symbol with no axis-aligned outward direction."""
    ox, oy = ps.outward
    x, y = ps.at
    reach = FIRST_TIER_MM + _MARGIN_MM
    if abs(ox) > 0.5 and abs(oy) < 0.5:
        x1 = x + (reach if ox > 0 else -reach)
        return (min(x, x1), y - _MARGIN_MM, max(x, x1), y + _MARGIN_MM)
    if abs(oy) > 0.5 and abs(ox) < 0.5:
        y1 = y + (reach if oy > 0 else -reach)
        return (x - _MARGIN_MM, min(y, y1), x + _MARGIN_MM, max(y, y1))
    return None


def _overlaps(a: _BBox, b: _BBox) -> bool:
    """Positive-area overlap; boxes that only share an edge do not overlap."""
    return (min(a[2], b[2]) - max(a[0], b[0]) > _EPS
            and min(a[3], b[3]) - max(a[1], b[1]) > _EPS)


def zones_under(body: _BBox, syms, skip=frozenset()) -> int:
    """How many first-tier zones of ``syms`` the box ``body`` stands in.
    ``skip`` holds ``id()`` of the symbols that ride the part itself."""
    n = 0
    for ps in syms:
        if id(ps) in skip:
            continue
        zone = stub_zone(ps)
        if zone is not None and _overlaps(body, zone):
            n += 1
    return n
