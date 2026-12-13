"""Schematic part placement — orchestrator.

This package decomposes the placer into one module per algorithmic
stage. The ``place_parts`` function below is a thin orchestrator that
threads ``positions`` (the mutable ``ref -> [x, y]`` state) through
every stage in order:

1. :mod:`.sheet` — paper-size choice → usable origin + size.
2. :mod:`.seeding` — criticality promotion + role-zone seeds + grid
   fallback. Trivial ``n <= 1`` case short-circuits here.
3. :mod:`.constraints` — placement_hint + purpose parsing into soft
   and hard constraint lists.
4. :mod:`.edges` — attractive-edge construction (nets + K15 cohesion +
   soft hints + medium-criticality boost).
5. *Half-extent pre-computation* — see :func:`_compute_half_extents`
   below. Shared by every K-series pass and the final audit.
6. :mod:`.force_directed` — FR loop with K22 in-loop body-escape,
   role-zone pull, and zone-bounds clamp.
7. :mod:`.orientation` — VIN-top / GND-bottom flip heuristic.
8. :mod:`.decoupler_snap` — K11 (cap → consumer IC snap).
9. :mod:`.separation` — K13 subsystem bboxes, K23 intra-subsystem,
   K30 global all-pairs.
10. :mod:`.hint_apply` — R22 hard placement_hint clamps + adjacency
    snaps.
11. :mod:`.audit` — K22 final overlap audit (observation only).
12. :mod:`.finalize` — recenter offset + grid snap + ``PartSpec``
    emission.

Public surface:

- :func:`place_parts` — main entry point.
- :func:`role_zone_center`, :func:`role_zone_bounds` — re-exported
  from :mod:`.zones` for ``sch_writer`` consumers.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..keepout import (
    MIN_PART_CLEARANCE_MM,
    keepout_half_extents,
    label_aware_half_extents,
)
from .audit import audit_final_overlaps
from .constraints import parse_constraints
from .decoupler_snap import snap_decouplers_to_consumers
from .edges import build_attractive_edges
from .finalize import build_output_partspecs, compute_recenter_offset
from .force_directed import run_force_directed
from .hint_apply import apply_hard_hints
from .orientation import maybe_flip_for_orientation
from .seeding import seed_positions
from .separation import (
    separate_globally,
    separate_intra_subsystem,
    separate_subsystem_bboxes,
)
from .sheet import sheet_geometry_for
from .two_phase import place_parts_two_phase
from .zones import ROLE_ZONES as _ROLE_ZONES
from .zones import role_zone_bounds, role_zone_center

__all__ = ["place_parts", "role_zone_center", "role_zone_bounds"]


def _compute_half_extents(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    catalog: SymbolCatalog,
    *,
    label_aware: bool = False,
) -> dict[str, tuple[float, float]]:
    """Pre-compute per-ref keepout half-extents.

    Default: body bbox + pin extent + :data:`MIN_PART_CLEARANCE_MM`
    clearance around the anchor. Rotation is fixed during the FR loop,
    so extents don't change between iterations — compute once and
    share across every K-series pass (K22 in-loop, K23 intra-subsystem,
    K30 global, K22 final audit). Library lookup failures fall back to
    a small symmetric extent so the placer keeps moving.

    With ``label_aware=True`` (used by two-phase placement), each side
    bearing a pin gets an additional
    :data:`LABEL_AND_STUB_ALLOWANCE_MM` budget so the BSP packer
    reserves space for the label stub + net label text the emitter
    will draw outward from each pin. Prevents the "wires cross
    bodies" failure mode where neighbouring slots got packed tight
    enough that pin labels had nowhere to live except over another
    part.
    """
    fn = label_aware_half_extents if label_aware else keepout_half_extents
    out: dict[str, tuple[float, float]] = {}
    for ref in refs:
        part = parts_by_ref[ref]
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            out[ref] = fn(part, lib, catalog)
        except Exception:
            fallback = 5.0 + MIN_PART_CLEARANCE_MM
            out[ref] = (fallback, fallback)
    return out


def _emit_trivial(
    parts: list[PartSpec],
    positions: dict[str, list[float]],
    pinned_positions: dict[str, tuple[tuple[float, float], float]],
) -> dict[str, PartSpec]:
    """Single-ref fast path. Emits at the seed coord without snapping.

    Unpinned single refs get rotation 0.0 (no rotation heuristic kicks
    in with one part). Pinned single refs keep their pinned rotation.
    """
    out: dict[str, PartSpec] = {}
    for p in parts:
        rot = (
            pinned_positions[p.ref][1]
            if p.ref in pinned_positions else 0.0
        )
        out[p.ref] = PartSpec(
            ref=p.ref, value=p.value, footprint=p.footprint,
            at_mm=(positions[p.ref][0], positions[p.ref][1]),
            rotation_deg=rot, layer=p.layer, symbol=p.symbol,
            unit=p.unit,
            sheet=p.sheet, subsystem=p.subsystem,
            properties=dict(p.properties),
            role=p.role, dnp=p.dnp, purpose=p.purpose,
            placement_hint=p.placement_hint,
            criticality=p.criticality,
            decouples=p.decouples,
            spice=p.spice,
        )
    return out


def place_parts(
    parts: list[PartSpec],
    nets: list,
    catalog: SymbolCatalog,
    *,
    pinned_positions: Optional[dict[str, tuple[tuple[float, float], float]]] = None,
    use_two_phase: bool = False,
    two_phase_stop_after_a: bool = False,
    use_cluster_first: bool = False,
    label_aware_placement: bool = False,
    pin_aware_decouplers: bool = False,
) -> dict[str, PartSpec]:
    """Return ``{ref: PartSpec}`` with ``at_mm`` filled in.

    Uses a small spring simulation: each shared net becomes an
    attractive edge between parts, and all pairs repel at short range.
    Power nets attract weakly so decouplers/pull-ups settle near their
    consumer IC instead of drifting to the page edge. Seed positions
    are deterministic (sorted by ref).

    ``pinned_positions`` maps ``ref -> ((x_mm, y_mm), rotation_deg)``
    for refs whose layout is fixed (human-edited or locked from a
    prior run). Pinned refs seed at their pinned coords and skip the
    displacement loop, but still contribute forces on unpinned refs —
    new parts settle around the existing layout instead of landing on
    top of it.

    Final positions are snapped to :data:`PLACEMENT_GRID`. Pinned
    positions are emitted verbatim (no snap — honouring what the
    human typed).
    """
    parts_by_ref = {p.ref: p for p in parts}
    refs = sorted(parts_by_ref)

    # Cluster-dim-aware sheet sizing: when use_cluster_first is on
    # the placer needs paper that fits the TALLEST cluster, not just
    # the part-count threshold. sheet_geometry_for falls back to the
    # legacy part-count behavior when half_extents is missing.
    if use_cluster_first:
        _pbr_for_geom = {p.ref: p for p in parts}
        _he_for_geom = _compute_half_extents(
            sorted(_pbr_for_geom), _pbr_for_geom, catalog,
            label_aware=label_aware_placement,
        )
        sheet_origin, sheet_size = sheet_geometry_for(
            len(parts), parts=parts, half_extents=_he_for_geom,
        )
    else:
        sheet_origin, sheet_size = sheet_geometry_for(len(parts))
    seeded = seed_positions(parts, pinned_positions, sheet_origin, sheet_size)

    if len(refs) <= 1:
        return _emit_trivial(parts, seeded.positions, seeded.pinned_positions)

    soft_by_ref, hard_by_ref, pads_per_ref = parse_constraints(
        refs, parts_by_ref, catalog,
    )
    edges = build_attractive_edges(
        refs, parts_by_ref, nets, soft_by_ref, seeded.medium_critical_refs,
    )
    half_extents = _compute_half_extents(
        refs, parts_by_ref, catalog,
        label_aware=label_aware_placement,
    )

    if use_cluster_first:
        # Seam C: probe each cluster, shelf-pack by actual dims, then
        # translate. Falls back to the two-phase path when the sheet
        # doesn't meet the eligibility criteria (only one named
        # cluster, pinned positions present, etc.); the reason is
        # surfaced via UserWarning so the operator sees why.
        from ..cluster_placer import (
            can_use_cluster_first as _can_use_cf,
        )
        from ..cluster_placer import (
            place_parts_cluster_first,
        )
        ok, reason = _can_use_cf(refs, parts_by_ref, seeded.pinned_positions)
        if ok:
            placed = place_parts_cluster_first(
                parts=parts, refs=refs, parts_by_ref=parts_by_ref, nets=nets,
                catalog=catalog,
                sheet_origin=sheet_origin, sheet_size=sheet_size,
                seeded=seeded, edges=edges, half_extents=half_extents,
                hard_constraints_by_ref=hard_by_ref,
                pads_per_ref=pads_per_ref,
                pin_aware_decouplers=pin_aware_decouplers,
            )
            audit_final_overlaps(
                seeded.positions, refs, half_extents,
                seeded.pinned_positions, set(), 0.0, 0.0,
            )
            return placed
        import warnings as _warnings
        _warnings.warn(
            f"use_cluster_first=True but ineligible ({reason}); "
            f"falling back to two-phase placement.",
            stacklevel=2,
        )
        use_two_phase = True

    if use_two_phase:
        placed = place_parts_two_phase(
            parts=parts, refs=refs, parts_by_ref=parts_by_ref, nets=nets,
            catalog=catalog,
            sheet_origin=sheet_origin, sheet_size=sheet_size,
            seeded=seeded, edges=edges, half_extents=half_extents,
            hard_constraints_by_ref=hard_by_ref,
            pads_per_ref=pads_per_ref,
            stop_after_phase_a=two_phase_stop_after_a,
            pin_aware_decouplers=pin_aware_decouplers,
        )
        # Two-phase emits absolute slot coords — no recenter offset.
        # Audit reports residuals at the actual emit coordinates.
        audit_final_overlaps(
            seeded.positions, refs, half_extents,
            seeded.pinned_positions, set(), 0.0, 0.0,
        )
        return placed

    run_force_directed(
        positions=seeded.positions, refs=refs, edges=edges,
        half_extents=half_extents,
        pinned_positions=seeded.pinned_positions,
        role_seeds=seeded.role_seeds, role_bounds=seeded.role_bounds,
        grid_cols=seeded.grid_cols,
    )
    maybe_flip_for_orientation(
        seeded.positions, refs, nets,
        seeded.pinned_positions, seeded.role_seeds,
    )
    snap_decouplers_to_consumers(
        seeded.positions, refs, parts_by_ref, nets, seeded.pinned_positions,
        half_extents=half_extents,
        catalog=catalog if pin_aware_decouplers else None,
    )
    separate_subsystem_bboxes(
        seeded.positions, refs, parts_by_ref, catalog, seeded.pinned_positions,
    )
    high_crit_refs = {
        r for r in refs if parts_by_ref[r].criticality == "high"
    }
    separate_intra_subsystem(
        seeded.positions, refs, parts_by_ref, half_extents,
        seeded.pinned_positions, high_crit_refs,
    )
    separate_globally(
        seeded.positions, refs, half_extents,
        seeded.pinned_positions, high_crit_refs,
    )
    hard_constrained = apply_hard_hints(
        seeded.positions, hard_by_ref, parts_by_ref, pads_per_ref,
        catalog, seeded.pinned_positions, sheet_origin, sheet_size,
    )

    offset_x, offset_y = compute_recenter_offset(
        seeded.positions, refs, seeded.pinned_positions,
        hard_constrained, seeded.role_seeds,
    )
    audit_final_overlaps(
        seeded.positions, refs, half_extents,
        seeded.pinned_positions, hard_constrained, offset_x, offset_y,
    )
    return build_output_partspecs(
        parts, seeded.positions, seeded.pinned_positions, hard_constrained,
        offset_x, offset_y,
    )
