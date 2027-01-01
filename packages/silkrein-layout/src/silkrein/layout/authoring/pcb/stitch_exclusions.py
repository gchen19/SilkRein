"""The board features with no courtyard that a stitch via keeps clear of (#803).

Parts are kept off by their courtyards. Mounting holes, their screw heads and the
fiducials are written straight onto the board, so :func:`stitching._generate_stitch_vias`
has to be told where they are, as ``(x, y, radius)`` discs no via CENTRE may be in.
"""
from __future__ import annotations

from collections.abc import Iterable

from silkrein.core.authoring.board_spec import get_fab_profile, resolve_design_rules
from silkrein.parts.authoring.pcb.hole_keepout import hole_of_part

from .emit_geom import _effective_pose

Disc = tuple[float, float, float]


def hole_room_mm(board, clearance_mm: float) -> float:
    """How far a via's copper stays from the edge of a drill: the copper clearance, or
    the board's hole clearance where that is the larger."""
    if board is None:
        return clearance_mm
    return max(clearance_mm, resolve_design_rules(board).min_hole_clearance_mm or 0.0)


def _mounting_hole_discs(holes: Iterable | None, board, *, via_r: float,
                         clearance_mm: float) -> list[Disc]:
    """One disc per mounting hole: clear of its drill by the hole clearance, and of its
    annular pad and its screw-head keep-out by the copper clearance."""
    room = hole_room_mm(board, clearance_mm)
    return [(float(h.at_mm[0]), float(h.at_mm[1]),
             via_r + max(float(h.diameter_mm) / 2.0 + room,
                         float(h.blocked_diameter_mm) / 2.0 + clearance_mm))
            for h in holes or ()]


def _fiducial_discs(fiducials: Iterable | None, board, *, via_r: float,
                    clearance_mm: float) -> list[Disc]:
    """One disc per fiducial: its mask opening plus the clear ring the fab profile wants
    round the opening, which is the room the fiducial placer itself keeps."""
    sites = list(fiducials or ())
    if not sites:
        return []
    profile = get_fab_profile(board.fab_profile if board is not None else None)
    ring = max(profile.fiducial_copper_clearance_mm, clearance_mm)
    return [(float(f.at_mm[0]), float(f.at_mm[1]),
             via_r + max(f.mask_dia_mm, f.copper_dia_mm) / 2.0 + ring) for f in sites]


def part_hole_discs(parts: Iterable, board, *, via_r: float, clearance_mm: float) -> list[Disc]:
    """The same of the holes that are parts and ask for room for a screw head (#1302)."""
    holes = []
    for part in parts:
        x, y, rot = _effective_pose(part)
        holes.append(hole_of_part(part, (x, y), rot))
    return _mounting_hole_discs(filter(None, holes), board, via_r=via_r, clearance_mm=clearance_mm)


def board_feature_discs(holes: Iterable | None, fiducials: Iterable | None, board, *,
                        via_r: float, clearance_mm: float) -> list[Disc]:
    """The discs of every mounting hole and fiducial, for a via of radius ``via_r``."""
    return (_mounting_hole_discs(holes, board, via_r=via_r, clearance_mm=clearance_mm)
            + _fiducial_discs(fiducials, board, via_r=via_r, clearance_mm=clearance_mm))
