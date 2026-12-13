"""Recenter offset, grid snap, output PartSpec emission.

Three responsibilities, in order:

1. **Compute recenter offset.** Translate the unpinned + unconstrained
   layout so its top-left lands near a friendly default
   (``x ≈ 101.6``, ``y ≈ 60``). Skipped entirely when every ref is
   pinned or when role-driven placement is active — both encode
   absolute Y intent that a recenter would distort.
2. **Apply the offset + snap to** :data:`PLACEMENT_GRID`. Pinned coords
   are emitted *verbatim* (no offset, no snap — a human's 107.13 mm
   stays 107.13 mm). Hard-constrained coords skip the offset (the
   constraint coord IS the final coord) but still snap to grid (KiCad
   expects symbols on 2.54 mm centres).
3. **Build the output** ``dict[ref, PartSpec]`` carrying every spec
   field through (subsystem, role, dnp, purpose, placement_hint,
   criticality, properties).
"""
from __future__ import annotations

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_rotation_for_footprint

from ..constants import PLACEMENT_GRID
from ..geometry import snap

# Default "home position" the recenter pass shifts the layout to.
# Roughly the upper-left workspace of a KiCad A4 sheet with margins.
DEFAULT_LEFT_EDGE_MM = 101.6
DEFAULT_TOP_EDGE_MM = 60.0


def compute_recenter_offset(
    positions: dict[str, list[float]],
    refs: list[str],
    pinned_positions: dict,
    hard_constrained: set[str],
    role_seeds: dict,
) -> tuple[float, float]:
    """Return ``(offset_x, offset_y)`` to apply to unpinned refs.

    Zero offset when:
    - every ref is pinned or hard-constrained (nothing to recenter), or
    - role-driven placement is active (``role_seeds`` non-empty —
      zones encode absolute Y conventions).
    """
    unpinned = [
        r for r in refs
        if r not in pinned_positions and r not in hard_constrained
    ]
    if not unpinned or role_seeds:
        return 0.0, 0.0
    xs = [positions[r][0] for r in unpinned]
    ys = [positions[r][1] for r in unpinned]
    return DEFAULT_LEFT_EDGE_MM - min(xs), DEFAULT_TOP_EDGE_MM - min(ys)


def _emit_pinned(part: PartSpec, pinned_xy: tuple[float, float], rot: float) -> PartSpec:
    px, py = pinned_xy
    return PartSpec(
        ref=part.ref, value=part.value, footprint=part.footprint,
        at_mm=(float(px), float(py)),
        rotation_deg=float(rot), layer=part.layer, symbol=part.symbol,
        unit=part.unit,
        sheet=part.sheet, subsystem=part.subsystem,
        properties=dict(part.properties),
        role=part.role, dnp=part.dnp, purpose=part.purpose,
        placement_hint=part.placement_hint,
        criticality=part.criticality,
        decouples=part.decouples,
        spice=part.spice,
        # SR-548: author-declared schematic angle must survive the placer's
        # PartSpec rebuild, or honouring it in _emit_placed is a no-op.
        sch_rotation_deg=part.sch_rotation_deg,
    )


def _emit_placed(
    part: PartSpec,
    raw_x: float,
    raw_y: float,
) -> PartSpec:
    # SR-548: an explicitly declared ``rotation_deg`` is author intent and wins
    # over the per-footprint default. Before this the placer's default
    # overwrote it unconditionally and nothing warned, so the field was
    # accepted, validated, and silently discarded — the worst of the three
    # options. ``sch_rotation_deg`` is None for every spec that didn't
    # declare one, so un-rotated designs emit exactly as before.
    rot = (part.sch_rotation_deg if part.sch_rotation_deg is not None
           else default_rotation_for_footprint(part.ref, part.footprint))
    return PartSpec(
        ref=part.ref, value=part.value, footprint=part.footprint,
        at_mm=(snap(raw_x, PLACEMENT_GRID), snap(raw_y, PLACEMENT_GRID)),
        rotation_deg=rot,
        layer=part.layer, symbol=part.symbol,
        unit=part.unit,
        sheet=part.sheet, subsystem=part.subsystem,
        properties=dict(part.properties),
        role=part.role, dnp=part.dnp, purpose=part.purpose,
        placement_hint=part.placement_hint,
        criticality=part.criticality,
        decouples=part.decouples,
        spice=part.spice,
        # SR-548: author-declared schematic angle must survive the placer's
        # PartSpec rebuild, or honouring it in _emit_placed is a no-op.
        sch_rotation_deg=part.sch_rotation_deg,
    )


def build_output_partspecs(
    parts: list[PartSpec],
    positions: dict[str, list[float]],
    pinned_positions: dict,
    hard_constrained: set[str],
    offset_x: float,
    offset_y: float,
) -> dict[str, PartSpec]:
    """Apply the recenter offset + grid snap and emit final PartSpecs."""
    out: dict[str, PartSpec] = {}
    for p in parts:
        if p.ref in pinned_positions:
            pinned_xy, rot = pinned_positions[p.ref]
            out[p.ref] = _emit_pinned(p, pinned_xy, rot)
            continue
        if p.ref in hard_constrained:
            raw_x, raw_y = positions[p.ref]
        else:
            raw_x = positions[p.ref][0] + offset_x
            raw_y = positions[p.ref][1] + offset_y
        out[p.ref] = _emit_placed(p, raw_x, raw_y)
    return out
