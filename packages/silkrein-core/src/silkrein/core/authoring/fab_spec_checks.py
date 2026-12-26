"""A board spec's geometry against its fab profile (#748).

An **error** is a size the fab does not make: it is held to the published figure.
A **warning** is a size the fab makes and KiCad's DRC refuses, because the project
is built with a stricter rule that the spec did not lower with it.
"""
from __future__ import annotations

from .board_spec_model import BoardSpec, DesignRules
from .board_spec_validate import _violation, hole_clearance_floor
from .fab_capabilities import fab_floor, published

_EPS = 1e-9


def _drc_warning(rule: str, value: float, key: str, minimum: float) -> dict:
    return {"rule": f"{rule} under DRC rule", "severity": "warning",
            "requested": round(value, 4), "minimum": minimum,
            "message": (f"{rule} {value:g} mm is within the fab's minimum but under this "
                        f"board's own rule {key} {minimum:g} mm, so KiCad's DRC will refuse "
                        f"it or the net class is raised; lower "
                        f"board.design_rules.{key} with it")}


def check_geometry(dr: DesignRules, profile) -> tuple[list[dict], list[dict]]:
    """``(violations, warnings)`` for the emitted geometry and the ``min_*`` rules of
    the resolved ``dr``."""
    drill = fab_floor(profile, "min_via_drill_mm")
    ring = fab_floor(profile, "min_annular_ring_mm")
    track, clearance = (fab_floor(profile, n) for n in
                        ("min_track_width_mm", "min_clearance_mm"))
    diameter = fab_floor(profile, "min_via_diameter_mm")
    annular = (None if dr.default_via_diameter_mm is None or dr.default_via_drill_mm is None
               else round((dr.default_via_diameter_mm - dr.default_via_drill_mm) / 2.0, 4))
    violations, warnings = [], []
    for rule, value, floor, key in (
            ("trace", dr.default_track_width_mm, track, "min_track_width_mm"),
            ("clearance", dr.default_clearance_mm, clearance, "min_clearance_mm"),
            ("via diameter", dr.default_via_diameter_mm, diameter, "min_via_diameter_mm"),
            ("via drill", dr.default_via_drill_mm, drill, "min_hole_mm"),
            ("annular ring", annular, ring, "min_annular_ring_mm")):
        if value is None:
            continue
        own = getattr(dr, key)
        if value < floor - _EPS:
            violations.append(_violation(rule, value, floor, "error"))
        elif own is not None and value < own - _EPS:
            warnings.append(_drc_warning(rule, value, key, own))
    # A rule that promises finer work than the fab does.
    for rule, value, floor in (
            ("min trace", dr.min_track_width_mm, track),
            ("min clearance", dr.min_clearance_mm, clearance),
            ("min via diameter", dr.min_via_diameter_mm, diameter),
            ("min via drill", dr.min_via_drill_mm, drill),
            ("min hole", dr.min_hole_mm, drill),
            ("min hole clearance", dr.min_hole_clearance_mm, hole_clearance_floor(profile))):
        if value is not None and value < floor - _EPS:
            violations.append(_violation(rule, value, floor, "error"))
    return violations, warnings


def check_mounting_holes(board: BoardSpec, profile) -> list[dict]:
    """Mounting holes the fab cannot drill. A non-plated one has a minimum of its own
    where the fab publishes it."""
    bare = published(profile, "min_npth_hole_mm")
    out = []
    for hole in board.mounting_holes:
        floor = profile.min_hole_mm if hole.plated or bare is None else bare
        if hole.diameter_mm < floor - _EPS:
            out.append(_violation("mounting hole", hole.diameter_mm, floor, "error"))
    return out
