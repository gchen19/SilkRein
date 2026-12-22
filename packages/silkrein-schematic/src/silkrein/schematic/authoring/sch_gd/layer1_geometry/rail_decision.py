"""When does a 2-pin power group get a rail, and when per-pin glyphs? (SR-2999)

``routing._rail_power_net`` used to read this off the route it had just drawn: a run
more than 10.16 mm longer than the pins' Manhattan gap (``_rail_detours``, SR-2352) went
to per-pin glyphs. That made the decision a property of the router's shape set, so any
change that shortened the detour also kept the shared wire. Ablated over 120 sheets
(SR-2999): drawing a shorter run under the OLD decision changed no sheet, while letting the
decision follow the shorter run changed 12 and lost a blind judge 1-4-8.

The rule is now stated on the pins and the obstacles, never on the drawn wire: a rail is
drawn when one of the router's fan shapes is clear AND stays within ``_RAIL_REACH_MM`` of
the pins' rectangle. That is the old tolerance restated (a Z's overshoot is twice its
excursion, 10.16 = 2 x 5.08), so for ``BendMinRouter`` and ``LRouter`` the decision is
unchanged; what changes is that a router drawing a different shape no longer moves it.
"""
from __future__ import annotations

from .routing import _XY, _candidates, _is_clear

_RAIL_REACH_MM = 5.08   # how far a rail may leave the pins' rectangle (SR-2352's 10.16 / 2)
_EPS = 1e-6


def _excursion(pts: list[_XY], a: _XY, b: _XY) -> float:
    """How far ``pts`` leaves the bounding rectangle of ``a`` and ``b`` (0 inside)."""
    x0, x1 = min(a[0], b[0]), max(a[0], b[0])
    y0, y1 = min(a[1], b[1]), max(a[1], b[1])
    return max(max(x0 - x, x - x1, y0 - y, y - y1, 0.0) for x, y in pts)


def direct_run_is_clear(a: _XY, b: _XY, obstacles) -> bool:
    """True when a fan shape from ``a`` to ``b`` is clear of ``obstacles`` and stays
    within ``_RAIL_REACH_MM`` of the pins' rectangle. With none, a body stands between
    the pins and any wire would go round it, so the pair draws per-pin glyphs."""
    return any(_excursion(pts, a, b) <= _RAIL_REACH_MM + _EPS and _is_clear(pts, obstacles)
               for pts in _candidates(a, b))
