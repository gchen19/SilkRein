"""#914 — which side of its anchor a net label laid level reads to.

KiCad takes a level label's reading direction from ``justify``: at rotation 0
and at 180 alike, ``left`` reads to +X and ``right`` to -X. So the two poses to
compare are the two ``justify`` values; rotation 0 against 180 is one outline
twice (``sch.label_geometry.bboxes_for_label_rotations``).

Wires are not in this price, by measurement. With them, benchmark project H drops
from 29 overlaps to 26 (without: 30), but on the recorded sheets tps546c25 gains two
HARD: ``VPULL`` leaves the wire across it, a value text takes the room it had, and
the ship step can no longer move the glyph off ``PMB_CLK``. A label a foreign
wire crosses is offered its other side at the ship step instead, where the
whole sheet is scored before and after (``label_side_swap``).

Two lines are counted, because text over them is struck through and no outline shows
them: a two-pin part's lead (its body box ends where the pin starts) and the label's own
wire. A pose is priced ``(lines through the text, covered mm²)``. Without the first
number ``VDD_3V3`` left a clean upright pose for C2's lead, which read as 0.00 mm², and a
``D-`` was turned back over the wire it ends. The pins of larger parts are left out, by
measurement: with them one sheet of 19 gains four COSMETIC and none gets better.
"""
from __future__ import annotations

from ...sch.lead_through_label import MIN_RUN_MM, _run_inside

#: The least overlap (mm²) the other side must save. Below it the two sides tie.
MIN_GAIN_MM2 = 0.01
#: A label's first glyph starts this far past its anchor (``label_struck_by_own_wire``).
_BEARING_MM = 0.22


def level_pose(justify: str) -> tuple[int, str]:
    """``(rotation, justify)`` as written for a level label reading to that side:
    the pair the other label passes write (``label_uncross._outward_pose``)."""
    return (180, "right") if justify == "right" else (0, "")


def level_poses(lab) -> list[tuple[int, str]]:
    """The level poses open to ``lab``, the side it has first. A boundary port
    was given its side on purpose: it has only that one."""
    now = "right" if (getattr(lab, "justify", "") or "left") == "right" else "left"
    if getattr(lab, "is_port", False):
        return [level_pose(now)]
    return [level_pose(now), level_pose("left" if now == "right" else "right")]


def cheaper(costs: list[tuple[int, float]]) -> int:
    """Index of the pose to take: the other side only when it saves something."""
    if len(costs) < 2:
        return 0
    (struck, area), (other_struck, other_area) = costs
    if struck != other_struck:
        return int(other_struck < struck)
    return int(other_area < area - MIN_GAIN_MM2)


def part_leads(parts, catalog) -> list[tuple]:
    """``(tip, body end)`` of every pin line the sheet's two-pin parts draw."""
    from ...sch.geometry import pin_outward_unit, pin_world_position
    from .._util import _lib_id
    out = []
    for ref in sorted(parts):
        part, lib = parts[ref], _lib_id(parts[ref])
        try:
            pads = catalog.pin_numbers(lib)
        except (LookupError, ValueError):       # a part without a symbol draws no pin
            continue
        if len(pads) > 2:
            continue
        for pad in pads:
            try:
                x, y = pin_world_position(part, pad, catalog)
                ox, oy = pin_outward_unit(part, pad, catalog)
                long = catalog._pins[lib][pad].get("length", 0.0)
            except (LookupError, ValueError):
                continue
            if long > 0.0:
                out.append(((x, y), (x - ox * long, y - oy * long)))
    return out


def _ink(box, at, pose: tuple[int, str], flag: bool) -> tuple[float, float, float, float]:
    """What KiCad inks of a label whose outline is ``box``: from the side bearing past the
    anchor to the far end, and 1.04 mm above its line to 0.23 mm below (a flag's whole box).
    The end is told from ``pose``: behind the anchor the outline has a pad that is longer
    than a short name."""
    rotation, justify = pose
    i = 0 if rotation % 180 == 0 else 1          # the axis the text reads along
    forward = (justify == "right") == bool(i)    # left reads to +X when level, up when upright
    lo, hi = ((at[i] + _BEARING_MM, box[i + 2]) if forward else (box[i], at[i] - _BEARING_MM))
    across = (box[1 - i], box[3 - i]) if flag else (at[1 - i] - 1.04, at[1 - i] + 0.23)
    return (lo, across[0], hi, across[1]) if i == 0 else (across[0], lo, across[1], hi)


def lines_through(box, at, pose: tuple[int, str], flag: bool, lines) -> int:
    """How many of ``lines`` run through the text for :data:`MIN_RUN_MM` or more."""
    ink = _ink(box, at, pose, flag)
    runs = (_run_inside(a, b, ink) for a, b in lines)
    return sum(run is not None and run[0] >= MIN_RUN_MM for run in runs)
