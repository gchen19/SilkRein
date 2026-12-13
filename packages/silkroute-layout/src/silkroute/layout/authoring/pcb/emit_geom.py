"""Geometry + layer primitives shared across the emit sections.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import math

from silkroute.core.authoring.board_spec import copper_layer_names
from silkroute.core.authoring.pcb.spec_model import PartSpec


def _rotate2(x: float, y: float, rot_deg: float) -> tuple[float, float]:
    """World offset of a footprint-local point under a footprint rotation.

    KiCad's board frame is **y-down**, so a footprint rotated by ``rot_deg``
    lands a local offset ``(x, y)`` at ``R(-rot_deg)·(x, y)`` — matching
    :func:`analysis.pdn._parse_pads` (pcbnew-verified) and
    ``footprint_geom._rotate2``. Used by :func:`_compute_pad_bbox` so the
    Edge.Cuts outline + page centering bound where KiCad actually places the
    pads of a rotated part (F1; the old CCW form y-mirrored them). Symmetric
    footprints are unaffected; un-rotated parts are byte-identical.
    """
    if rot_deg == 0:
        return (x, y)
    r = math.radians(-rot_deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


def _effective_pose(part: PartSpec) -> tuple[float, float, float]:
    """The pose the PCB emitter uses: the board placement if present, else the
    schematic coords. ``pcb_at_mm is None`` ⇒ identical to pre-14b behavior."""
    x, y = part.pcb_at_mm if part.pcb_at_mm is not None else part.at_mm
    rot = part.pcb_rotation_deg if part.pcb_rotation_deg is not None else part.rotation_deg
    return float(x), float(y), float(rot)


def _copper_layer_names(layer_count: int) -> list[str]:
    """Copper layer names top→bottom for any even ``layer_count`` — F.Cu,
    In1..In(N−2).Cu in stack order, then B.Cu (KiCad-10 naming). Delegates to
    the authoritative :func:`board_spec.copper_layer_names` (kept as an alias
    for the existing import sites)."""
    return copper_layer_names(layer_count)


