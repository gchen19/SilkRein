"""#202 — an L-dogleg whose corner or leg lands on another net's pin tip.

KiCad bonds a wire to every pin tip it touches, at a corner or anywhere along a
leg. ``orthogonalize_wires`` rebuilds each diagonal as an L between the same two
ends, and its candidate key never looked at foreign pins, so it could pick the
corner that sits on one. Measured on tps546c25 under ``label_eclipse_slides``:
``legibility_refine`` nudged C9 and dragged its VOUT label stub into a diagonal,
and the L rebuilt through R8 pin 1 (PMB_ADDR). The whole VOUT net shipped as
PMB_ADDR, a ``net_merge`` LETHAL that ``terminal_gate`` could not repair.

:func:`foreign_pin_count` is the key term: how many pin tips of other nets a
candidate polyline touches, its two ends excluded (they are the wire's own
ends). ``orthogonalize_wires`` ranks it first, because a short is worse than any
other defect it weighs. When no candidate touches a foreign pin the term is 0
for every one of them and the choice is byte-identical. A consumer that is not
told the pins gets 0 everywhere.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import pairwise

from .pin_retrace import _key

_XY = tuple[float, float]

#: How close a pin tip must be to a leg to be on it, mm. Pins and wires sit on
#: the 1.27 mm grid, so anything near is exact.
_ON_EPS = 0.01


def live_pin_net_at(circuit, pin_xy) -> dict:
    """``{tip rounded to 3 dp: net name}`` for every netted pin, at its LIVE pose
    (``pin_xy`` closes over ``parts``), so a pin a nudge moved is keyed where it
    is now. A pin ``pin_xy`` cannot place is left out. Two nets on one tip (a
    short already) keep the first net seen."""
    out: dict = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            try:
                xy = pin_xy(r, pad)
            except Exception:  # an unplaceable pin is just left out
                continue
            if xy is not None:
                out.setdefault(_key(xy), net.name)
    return out


def _on_leg(p: _XY, a: _XY, b: _XY) -> bool:
    lo_x, hi_x = min(a[0], b[0]) - _ON_EPS, max(a[0], b[0]) + _ON_EPS
    lo_y, hi_y = min(a[1], b[1]) - _ON_EPS, max(a[1], b[1]) + _ON_EPS
    if not (lo_x <= p[0] <= hi_x and lo_y <= p[1] <= hi_y):
        return False
    # Legs are axis-aligned; the cross product covers any other shape too.
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    length = max(abs(b[0] - a[0]), abs(b[1] - a[1]), _ON_EPS)
    return abs(cross) / length <= _ON_EPS


def foreign_pin_count(points: Sequence[_XY], net: str | None,
                      pin_net_at: Mapping | None) -> int:
    """Pin tips of a net other than ``net`` that the polyline ``points`` touches,
    its first and last point excluded."""
    if not pin_net_at or len(points) < 2:
        return 0
    ends = {_key(points[0]), _key(points[-1])}
    legs = list(pairwise(points))
    return sum(1 for tip, tip_net in pin_net_at.items()
               if tip_net != net and tip not in ends
               and any(_on_leg(tip, a, b) for a, b in legs))
