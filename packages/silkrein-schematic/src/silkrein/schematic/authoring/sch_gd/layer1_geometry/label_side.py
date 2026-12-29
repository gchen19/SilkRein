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
"""
from __future__ import annotations

#: The least overlap (mm²) the other side must save. Below it the two sides tie.
MIN_GAIN_MM2 = 0.01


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


def cheaper(costs: list[float]) -> int:
    """Index of the pose to take: the other side only when it saves something."""
    return 1 if len(costs) > 1 and costs[1] < costs[0] - MIN_GAIN_MM2 else 0
