"""The clearances cut out of a pour that is drawn from its outline (#659, #666).

Each is dielectric over the pour, one beside the other. Where pads are close and the
clearance is wide, one can lie wholly under its neighbours. All are of one material, so
the model is the same whichever of them gets the cells; but the engine reports the one
that got none as unused, and the antenna gate reads that as copper gone missing.

So what the others cover goes on a material of its own that the health check leaves out,
one priority lower so that it takes no cell from them. It is still drawn: the cover is
asked of a raster, and a hair of pour left uncut would run up to the pad.
"""
from __future__ import annotations

from typing import Any, NamedTuple

from .primitive_cover import Prim, drawn, needed


class Cut(NamedTuple):
    """One clearance: its solid, and ``(x, y, radius)`` where it is round."""

    prim: Prim
    disc: tuple[float, float, float] | None = None


def draw_cut(b: Any, cut: Cut, needed_: bool) -> None:
    """``cut`` on the builder's structure, under the others unless it is ``needed_``."""
    priority, lo, hi, ring = cut.prim
    prop = b.adjacent_gap_prop(lo, hi) if needed_ else b.sliver_prop(lo, hi)
    if prop is None:
        return
    priority -= not needed_
    if cut.disc is not None:
        x, y, r = cut.disc
        prop.AddCylinder([x, y, lo], [x, y, hi], r, priority=priority)
    else:
        prop.AddLinPoly(b.np.array(list(zip(*ring, strict=True))), "z", lo, hi - lo,
                        priority=priority)


def draw_cuts(b: Any) -> None:
    """The stage: what tracks, surface-mount pads and vias left in ``b.cuts``. It comes
    after all copper, which can cover a clearance too, and before the through-hole pads,
    whose cuts are asked against these."""
    if b.cuts:
        keeps = needed([c.prim for c in b.cuts], drawn(b.csx))
        for cut, keep in zip(b.cuts, keeps, strict=True):
            draw_cut(b, cut, keep)
        b.cuts.clear()
