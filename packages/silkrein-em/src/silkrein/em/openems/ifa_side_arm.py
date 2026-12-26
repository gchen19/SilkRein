"""The grounded side-arm that gives an inverted-F a second band (#924).

An L-shaped strip beside the feed, open at its end and joined to ground at its foot:

    =========================================  the long arm (lower band)
    |      |    ==========                     the side-arm (upper band)
    |      |    |
    short  feed foot
    ----------------------------------------   ground edge

Nothing feeds it but the field of the tap next to it. Its length sets the upper
resonance and the space between it and the tap how strongly it is driven; the
long arm hardly notices it.

:func:`side_arm_rects` is the geometry and its refusals; :func:`side_arm_copper` is what
:func:`~.ifa_geometry.emit_ifa_board` writes for it, in the same three pieces as the
short: netless copper in the footprint, a GND pad at its root, and a via landing over the
ground.
"""
from __future__ import annotations

import math
from typing import Any

__all__ = [
    "MIN_COPPER_GAP_MM",
    "MIN_WIDTH_MM",
    "NO_SIDE_ARM",
    "SideArm",
    "side_arm_copper",
    "side_arm_rects",
]

#: Copper to copper, between strips that must not touch: every fab's floor with room.
MIN_COPPER_GAP_MM = 0.2
_VIA_MM, _DRILL_MM = 0.6, 0.3
#: The narrowest foot for its two vias: 0.5 mm of board left between the holes, the most a
#: fab profile here asks for.
MIN_WIDTH_MM = 1.4
_KEYS = ("gap_mm", "width_mm", "height_mm", "length_mm")
#: What a board without one is written with.
NO_SIDE_ARM: dict[str, Any] = {"pads": "1,2", "footprint": [], "board": []}

#: ``gap_mm`` is from the tap's edge to the foot's, ``height_mm`` from the ground edge to
#: the strip's centre, ``length_mm`` from the foot's centre to the open end.
SideArm = dict[str, float]


def _r(v: float) -> float:
    return round(float(v), 6)


def _refuse(msg: str) -> None:
    raise ValueError(msg)


def side_arm_rects(lay: dict, side: SideArm) -> dict:
    """The strips of ``side`` on an :func:`~.ifa_geometry._ifa_layout`, or ``ValueError``
    where it would touch the feed, the long arm or the board's edge."""
    if set(side) != set(_KEYS):
        _refuse(f"side arm: needs exactly {list(_KEYS)}, got {sorted(side)}")
    bad = [k for k in _KEYS if isinstance(side[k], bool) or not isinstance(side[k], (int, float))
           or not (math.isfinite(side[k]) and side[k] > 0)]
    if bad:
        _refuse(f"side arm: {bad} must be positive numbers of mm")
    gap, w, height, length = (float(side[k]) for k in _KEYS)
    if w < MIN_WIDTH_MM - 1e-9:
        _refuse(f"side arm: width_mm {w:g} has no room for the two ground vias in its foot "
                f"(need {MIN_WIDTH_MM:g})")
    y0, tap, ms = lay["y_gnd_mm"], lay["feed_tap"], lay["feed_ms"]
    x0 = _r(tap[2] + gap)                                    # the foot's near edge
    pad = _r(lay["short_via"][3] - lay["short_via"][1])      # the root pads' height, w of the arm
    foot = (x0, y0, _r(x0 + w), _r(y0 + height + w / 2))
    strip = (x0, _r(y0 + height - w / 2), _r(x0 + w / 2 + length), _r(y0 + height + w / 2))
    under = min(q[1] for q in lay["arm_rects"])
    edge = _r(lay["board_l_mm"] - lay["ground_inset_mm"])
    # the feed line over the ground is wider than the tap it narrows to
    if (near := x0 - max(tap[2], ms[2])) < MIN_COPPER_GAP_MM - 1e-9:
        _refuse(f"side arm: its foot is {near:.2f} mm from the {ms[2] - ms[0]:.2f} mm feed line "
                f"(need {MIN_COPPER_GAP_MM:g}): raise gap_mm to "
                f"{gap + MIN_COPPER_GAP_MM - near:.2f}")
    if (room := under - foot[3]) < MIN_COPPER_GAP_MM - 1e-9:
        _refuse(f"side arm: its top is {room:.2f} mm under the long arm "
                f"(need {MIN_COPPER_GAP_MM:g}): lower height_mm or width_mm")
    if height - w / 2 < pad:
        _refuse(f"side arm: the strip starts {height - w / 2:.2f} mm above the ground edge, "
                f"inside its {pad:g} mm root pad: raise height_mm or lower width_mm")
    if length <= w / 2:
        _refuse(f"side arm: length_mm {length:g} does not leave the {w:g} mm foot")
    if strip[2] > edge + 1e-9:
        _refuse(f"side arm: it ends at x = {strip[2]:.2f} mm, past the copper limit at "
                f"{edge:.2f} mm")
    return {**{k: _r(side[k]) for k in _KEYS}, "foot": foot, "strip": strip, "pad_mm": pad,
            "landing": (x0, _r(y0 - pad), _r(x0 + w), y0)}


def _vias(landing: tuple) -> list[tuple[float, float]]:
    """Two ground vias, at the landing's two ends. Always two: a third where the foot got
    wide enough moved the upper resonance 2 % in one step of 0.04 mm, and a tuner cannot
    follow that."""
    x0, y0, x1, y1 = landing
    y = _r((y0 + y1) / 2)
    return [(_r(x0 + _VIA_MM / 2), y), (_r(x1 - _VIA_MM / 2), y)]


def side_arm_copper(lay: dict, draw: Any, net_draw: Any, uid: Any) -> dict:
    """The s-expressions of ``lay["side_arm"]``: ``footprint`` lines, ``board`` lines and
    the pads of the net tie. ``draw`` / ``net_draw`` are the emitter's polygon writers."""
    side = lay.get("side_arm")
    if not side:
        return NO_SIDE_ARM
    x0, y0, x1, top = side["foot"]
    pad, w = side["pad_mm"], _r(x1 - x0)
    return {
        "pads": "1,2,3",
        "footprint": [
            draw((x0, _r(y0 + pad), x1, top), "F.Cu", "side-foot"),
            draw(side["strip"], "F.Cu", "side-strip"),
            (f'\t\t(pad "3" smd rect (at {_r((x0 + x1) / 2)} {_r(y0 + pad / 2)}) '
             f'(size {w} {pad}) (layers "F.Cu") (net 2 "GND") (uuid "{uid("pad-side")}"))')],
        "board": [
            net_draw(side["landing"], "F.Cu", 2, "side-via-pad"),
            *[(f'\t(via (at {x} {y}) (size {_VIA_MM}) (drill {_DRILL_MM}) '
               f'(layers "F.Cu" "B.Cu") (net 2) (uuid "{uid(f"side-via{i}")}"))')
              for i, (x, y) in enumerate(_vias(side["landing"]))]]}
