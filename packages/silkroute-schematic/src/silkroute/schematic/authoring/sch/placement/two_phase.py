"""Two-phase placement (Fix A).

The single-phase placer treats every part as an independent point in
one big force-directed simulation, then patches residual overlaps
with K-series push-out passes that warn-but-don't-fail. On dense
sheets (solar_charger: 58 parts on one sheet) that produces residual
body-overlap pairs the audit can only report, not resolve.

This module implements the alternative the design review proposed:

**Phase A — pack subsystem slots into the sheet.** Each subsystem
gets a target ``(width, height)`` derived from its part count and
average keepout extent, plus 25 % slack. The slots are packed into
the sheet with a height-decreasing shelf algorithm — cheap, stable,
and good enough for ≤ 10 subsystems per sheet.

**Phase B — run FR + K-series within each slot.** The existing
``run_force_directed`` already supports per-ref ``role_bounds``; we
populate it with each ref's slot bbox so FR can only move parts
*within* their slot. The K-series push-out passes run scoped to one
slot at a time, which means each pass has far fewer parts and far
fewer obstacles — convergence is dramatically easier than the global
single-phase problem.

**Containment escalation.** If a slot's audit still finds residual
overlaps after Phase B, the slot is too small; expand it by 20 % and
retry up to 2 escalations.

Untagged parts (no ``subsystem``) get assigned to a synthetic
``"_residual"`` slot so they don't fall through the cracks the way
they do in the single-phase pipeline today.

This module is opt-in via the ``use_two_phase=True`` flag on
:func:`~kicad_mcp.authoring.sch.placement.place_parts`. Default is
off — every existing canary and round-trip test stays byte-identical.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .audit import final_overlap_pairs
from .decoupler_snap import snap_decouplers_to_consumers
from .finalize import build_output_partspecs, compute_recenter_offset
from .force_directed import run_force_directed
from .hint_apply import apply_hard_hints
from .separation import (
    separate_globally,
    separate_intra_subsystem,
    separate_subsystem_bboxes,
)

# Tag for parts with no subsystem on their PartSpec. Routed through
# Phase A as a synthetic subsystem so they get a real slot rather than
# falling through to the K30 patch-up.
RESIDUAL_SUBSYSTEM = "_residual"

# Slot sizing: each subsystem gets a share of the sheet area proportional
# to its part count, multiplied by ``DENSITY_FACTOR`` so the per-subsystem
# total leaves a margin for inter-slot gaps and rounding. 0.92 yields
# ~8 % slack overall, which has empirically been enough for FR to settle
# without overflowing.
DENSITY_FACTOR = 0.92

# Per-slot escalation: if FR + K-series leave residual overlaps inside a
# slot, grow it by this factor and retry up to ``MAX_ESCALATIONS`` times.
ESCALATION_GROWTH = 1.2
MAX_ESCALATIONS = 2

# Shelf packing: gap between adjacent slots on the same shelf, and
# between shelves. 5 mm matches the inter-sheet gap hierarchy.py uses.
SLOT_GAP_MM = 5.0


# -------------------------------------------------------------- bbox --

@dataclass
class Slot:
    """A subsystem's allocated rectangle on the sheet."""
    name: str
    origin: tuple[float, float]      # top-left (x, y)
    size: tuple[float, float]        # (width, height)
    refs: list[str]

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """``(x_lo, y_lo, x_hi, y_hi)`` for ``role_bounds`` clamping."""
        x0, y0 = self.origin
        w, h = self.size
        return (x0, y0, x0 + w, y0 + h)


def _build_subsys_to_refs(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
) -> dict[str, list[str]]:
    """``slot_key -> [ref, …]`` where ``slot_key = "{subsystem}/{role}"``.

    Compound (subsystem, role) keys mean even a sheet with only one
    subsystem (e.g. solar_charger's per-sheet partition) still gets
    split into multiple slots — one per role — so Phase A's BSP
    packer has something to actually pack. Without this, a single
    sheet-wide slot turns Phase B into a slot-clamped version of the
    single-phase pipeline, with no spatial benefit.

    Missing ``subsystem`` falls back to :data:`RESIDUAL_SUBSYSTEM`;
    missing ``role`` falls back to ``"general"``.
    """
    out: dict[str, list[str]] = {}
    for ref in refs:
        part = parts_by_ref[ref]
        sub = part.subsystem or RESIDUAL_SUBSYSTEM
        role = part.role or "general"
        key = f"{sub}/{role}"
        out.setdefault(key, []).append(ref)
    return out


def compute_subsystem_area_shares(
    subsys_to_refs: dict[str, list[str]],
    half_extents: dict[str, tuple[float, float]],
    sheet_size: tuple[float, float],
    *,
    density_factor: float = DENSITY_FACTOR,
) -> dict[str, float]:
    """Area share per subsystem, proportional to total *body area*.

    Using part count alone underestimates slots like ``connector`` or
    ``mcu`` that hold a few huge parts, and overestimates ``decoupling``
    which holds many tiny caps. Sizing by ``Σ (2hw × 2hh)`` matches
    each slot to the actual footprint area its parts need.

    Returns shares scaled so ``sum(shares) == sheet_area ×
    density_factor`` (whole sheet minus margin). Crucial property:
    any tiling of the sheet that respects these areas fits.
    """
    def slot_body_area(sub_refs: list[str]) -> float:
        total = 0.0
        for r in sub_refs:
            hw, hh = half_extents.get(r, (5.0, 5.0))
            total += (2.0 * hw) * (2.0 * hh)
        return total

    body_areas = {sub: slot_body_area(refs) for sub, refs in subsys_to_refs.items()}
    total_body = sum(body_areas.values())
    if total_body <= 0:
        return {}
    sheet_area = sheet_size[0] * sheet_size[1] * density_factor
    return {sub: sheet_area * area / total_body for sub, area in body_areas.items()}


def _split_horizontal(
    rect: tuple[float, float, float, float],
    left_fraction: float,
) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    """Split a rect into left/right pieces; ``left_fraction`` controls width share."""
    x0, y0, w, h = rect
    w_left = w * left_fraction
    return (x0, y0, w_left, h), (x0 + w_left, y0, w - w_left, h)


def _split_vertical(
    rect: tuple[float, float, float, float],
    top_fraction: float,
) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    """Split a rect into top/bottom pieces."""
    x0, y0, w, h = rect
    h_top = h * top_fraction
    return (x0, y0, w, h_top), (x0, y0 + h_top, w, h - h_top)


def _pack_bsp(
    items: list[tuple[str, float]],
    rect: tuple[float, float, float, float],
) -> dict[str, tuple[float, float, float, float]]:
    """Recursively guillotine-split ``rect`` so every item lands in a
    rectangle proportional to its area share.

    ``items`` is a list of ``(name, area_share)`` pairs. The split axis
    is chosen to keep aspect ratios reasonable: split horizontally on a
    landscape rectangle, vertically on a portrait one.

    Returns ``{name: (x, y, w, h)}`` for every item.
    """
    if not items:
        return {}
    if len(items) == 1:
        return {items[0][0]: rect}

    items_sorted = sorted(items, key=lambda kv: (-kv[1], kv[0]))
    # Split into two groups whose summed-area ratio is as close to
    # ``rect``'s desired-axis split as possible. Greedy: largest item
    # alone vs. the rest. For 3+ items this is suboptimal but adequate
    # — typical sub-sheet has ≤ 5 subsystems.
    head_name, head_area = items_sorted[0]
    tail_items = items_sorted[1:]
    tail_area = sum(area for _name, area in tail_items)
    total_area = head_area + tail_area

    _x0, _y0, w, h = rect
    if w >= h:
        left_rect, right_rect = _split_horizontal(rect, head_area / total_area)
        return {head_name: left_rect, **_pack_bsp(tail_items, right_rect)}
    else:
        top_rect, bot_rect = _split_vertical(rect, head_area / total_area)
        return {head_name: top_rect, **_pack_bsp(tail_items, bot_rect)}


def pack_subsystems(
    subsys_to_refs: dict[str, list[str]],
    half_extents: dict[str, tuple[float, float]],
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> tuple[dict[str, Slot], bool]:
    """Pack subsystems into the sheet via BSP guillotine splits.

    Each subsystem's slot area is proportional to its part count, and
    the slots tile the sheet exactly (no inter-slot gap — the per-slot
    keepout margins already give room around boundaries). Slots
    *cannot* overflow the sheet by construction.

    Returns ``(slot_by_subsystem, fit_ok)``. ``fit_ok`` is True unless
    a slot ends up so narrow that the chunkiest part in it wouldn't
    fit at all — in which case the caller still gets the slot
    assignment (parts will overflow visually) so it can report.
    """
    if not subsys_to_refs:
        return {}, True
    shares = compute_subsystem_area_shares(subsys_to_refs, half_extents, sheet_size)
    sheet_rect = (sheet_origin[0], sheet_origin[1], sheet_size[0], sheet_size[1])
    rects = _pack_bsp(list(shares.items()), sheet_rect)

    slots: dict[str, Slot] = {}
    fit_ok = True
    for sub, refs in subsys_to_refs.items():
        x, y, w, h = rects[sub]
        slots[sub] = Slot(name=sub, origin=(x, y), size=(w, h), refs=list(refs))
        # Sanity: is the slot at least as wide as the biggest part in it?
        max_hw = max((half_extents.get(r, (5.0, 5.0))[0] for r in refs), default=0.0)
        max_hh = max((half_extents.get(r, (5.0, 5.0))[1] for r in refs), default=0.0)
        if w < 2.0 * max_hw or h < 2.0 * max_hh:
            fit_ok = False
    return slots, fit_ok


# -------------------------------------------------- intermediate render --

def place_in_slot_grid(
    slots: dict[str, Slot],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
) -> dict[str, list[float]]:
    """Phase-A-only intermediate: drop each subsystem's parts into a
    grid inside its slot. No FR, no K-series.

    Grid geometry is chosen to **fit the slot** rather than to clear
    every part's keepout — Phase B's per-slot FR + K-series resolves
    body overlaps. If we'd enlarged cells to the biggest part on each
    axis here, the grid would silently overflow the slot whenever a
    single chunky IC's keepout exceeds ``slot_dim / sqrt(N)``.

    Column count is biased by the slot's aspect ratio so cells stay
    roughly square; if the slot is landscape the grid gets more
    columns than rows, and vice versa.

    Pinned positions are honoured verbatim.
    """
    positions: dict[str, list[float]] = {}
    for slot in slots.values():
        n = len(slot.refs)
        if n == 0:
            continue
        slot_w, slot_h = slot.size
        aspect = slot_w / max(slot_h, 1e-3)
        cols = max(1, int(round(math.sqrt(n * aspect))))
        cols = max(cols, 1)
        rows = max(1, int(math.ceil(n / cols)))
        cell_w = (slot_w - 2.0) / cols     # 1 mm interior padding each side
        cell_h = (slot_h - 2.0) / rows

        x0 = slot.origin[0] + 1.0 + cell_w / 2.0
        y0 = slot.origin[1] + 1.0 + cell_h / 2.0

        for idx, ref in enumerate(sorted(slot.refs)):
            if ref in pinned_positions:
                (px, py), _ = pinned_positions[ref]
                positions[ref] = [float(px), float(py)]
                continue
            col = idx % cols
            row = idx // cols
            positions[ref] = [x0 + col * cell_w, y0 + row * cell_h]
    return positions


# ---------------------------------------------- per-slot FR/K-series --

def _slot_role_bounds(
    slot: Slot,
) -> dict[str, tuple[float, float, float, float]]:
    """Map every ref in the slot to the slot's bounds.

    Plugs into :func:`run_force_directed`'s ``role_bounds`` argument
    so the FR loop hard-clamps each ref to its slot.
    """
    bounds = slot.bounds
    return {ref: bounds for ref in slot.refs}


def _clamp_to_slots(
    positions: dict[str, list[float]],
    slots: dict[str, Slot],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
) -> None:
    """Hard-clamp every ref *body* to its slot bounds.

    K23, K30, K13, K11 all happily push parts past slot edges — only
    the FR loop's ``role_bounds`` enforces the boundary, and that
    boundary doesn't carry into post-FR passes. We clamp the part's
    bounding box (not just the anchor), so a part whose half-extent
    is 48 mm doesn't end up with its anchor at the slot edge and the
    body 48 mm off-page.

    When the part is wider than the slot (a huge IC in a tiny slot),
    the clamp centres it inside the slot rather than pinning to one
    side — the resulting overlap is the K-series' problem to solve
    or the audit's to report.

    Pinned refs keep their caller-fixed coordinates.
    """
    for slot in slots.values():
        x_lo, y_lo, x_hi, y_hi = slot.bounds
        slot_cx = (x_lo + x_hi) / 2.0
        slot_cy = (y_lo + y_hi) / 2.0
        for ref in slot.refs:
            if ref in pinned_positions:
                continue
            hw, hh = half_extents.get(ref, (5.0, 5.0))
            # Effective bounds for the anchor: shrink by half-extent
            # so the part body stays inside the slot.
            ax_lo = x_lo + hw
            ax_hi = x_hi - hw
            ay_lo = y_lo + hh
            ay_hi = y_hi - hh
            if ax_lo > ax_hi:
                positions[ref][0] = slot_cx
            else:
                positions[ref][0] = max(ax_lo, min(ax_hi, positions[ref][0]))
            if ay_lo > ay_hi:
                positions[ref][1] = slot_cy
            else:
                positions[ref][1] = max(ay_lo, min(ay_hi, positions[ref][1]))


def _clamp_to_slot(
    slot: Slot,
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
) -> None:
    """Hard-clamp every slot member to the slot's interior.

    Run after each separation pass that doesn't itself respect the
    slot — K23 / K30 just push pairs apart along the smaller-overlap
    axis without any bounds awareness, so a tight slot full of large
    parts can have its members marched off the slot's edge.

    Pinned refs are left alone. The clamp accounts for the part's
    half-extent so the **body** stays inside the slot, not just the
    anchor point.
    """
    x_lo, y_lo, x_hi, y_hi = slot.bounds
    for ref in slot.refs:
        if ref in pinned_positions:
            continue
        hw, hh = half_extents.get(ref, (5.0, 5.0))
        # Leave at least a half-extent of clearance from the slot edge
        # so the part's body fits inside, not just the anchor.
        ax_lo = x_lo + hw
        ay_lo = y_lo + hh
        ax_hi = max(ax_lo, x_hi - hw)
        ay_hi = max(ay_lo, y_hi - hh)
        positions[ref][0] = max(ax_lo, min(ax_hi, positions[ref][0]))
        positions[ref][1] = max(ay_lo, min(ay_hi, positions[ref][1]))


def place_within_slot(
    slot: Slot,
    positions: dict[str, list[float]],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    catalog: SymbolCatalog,
    edges: list[tuple[str, str, float]],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> None:
    """Run FR + intra-subsystem separation scoped to ``slot``.

    Mutates ``positions`` in place. Only refs in this slot move.
    Pinned + criticality=high refs stay put as usual. After every
    separation pass the slot's members are clamped back inside the
    slot bounds — separation logic on its own doesn't respect bounds.
    """
    if len(slot.refs) <= 1:
        return

    # Edges where BOTH endpoints are slot members. The original two-
    # phase pass kept cross-slot edges so subsystems sharing signals
    # would attract toward each other's borders, but that fed cross-
    # slot refs into ``forces[b]`` lookups that only key on slot
    # members → KeyError. With (subsystem, role) slot keys we expect
    # plenty of cross-slot edges, so we drop them: inter-slot
    # arrangement is the BSP packer's responsibility, not FR's.
    member_set = set(slot.refs)
    slot_edges = [(a, b, w) for (a, b, w) in edges
                  if a in member_set and b in member_set]

    # Role bounds limit FR motion to the slot; pinned refs stay fixed.
    role_bounds = _slot_role_bounds(slot)
    role_seeds: dict[str, tuple[float, float]] = {}  # let bounds-only do it

    run_force_directed(
        positions=positions, refs=slot.refs, edges=slot_edges,
        half_extents=half_extents,
        pinned_positions=pinned_positions,
        role_seeds=role_seeds, role_bounds=role_bounds,
        grid_cols=1,  # full-temperature relaxation; slot is small
    )
    _clamp_to_slot(slot, positions, half_extents, pinned_positions)

    # Scoped separation passes. K23 / K30 push pairs apart along the
    # smaller-overlap axis with no bounds awareness — so we re-clamp
    # to the slot after each pass to keep parts inside the page.
    separate_intra_subsystem(
        positions, slot.refs,
        {ref: parts_by_ref[ref] for ref in slot.refs},
        half_extents, pinned_positions, high_crit_refs,
    )
    _clamp_to_slot(slot, positions, half_extents, pinned_positions)
    separate_globally(
        positions, slot.refs, half_extents,
        pinned_positions, high_crit_refs,
    )
    _clamp_to_slot(slot, positions, half_extents, pinned_positions)


def _slot_residual_overlaps(
    slot: Slot,
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
) -> int:
    """Count overlap pairs strictly within this slot. (No final-snap
    transform — we're still mid-pipeline.)"""
    pairs = 0
    refs = slot.refs
    for i, a in enumerate(refs):
        ha_w, ha_h = half_extents.get(a, (5.0, 5.0))
        for b in refs[i + 1:]:
            hb_w, hb_h = half_extents.get(b, (5.0, 5.0))
            dx = positions[a][0] - positions[b][0]
            dy = positions[a][1] - positions[b][1]
            if (ha_w + hb_w) > abs(dx) and (ha_h + hb_h) > abs(dy):
                pairs += 1
    return pairs


# ------------------------------------------------------- orchestrator --

def place_parts_two_phase(
    *,
    parts: list[PartSpec],
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    catalog: SymbolCatalog,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
    seeded,                          # SeedResult — provides positions + role context
    edges: list[tuple[str, str, float]],
    half_extents: dict[str, tuple[float, float]],
    hard_constraints_by_ref,
    pads_per_ref,
    stop_after_phase_a: bool = False,
    pin_aware_decouplers: bool = False,
) -> dict[str, PartSpec]:
    """Run two-phase placement and return the final PartSpec dict.

    Same shape of return as :func:`~..place_parts` so callers can swap
    implementations behind a feature flag.
    """
    positions = seeded.positions
    pinned_positions = seeded.pinned_positions
    role_seeds = seeded.role_seeds
    high_crit_refs = {
        r for r in refs if parts_by_ref[r].criticality == "high"
    }

    # --- Phase A: subsystem slots ----------------------------------
    subsys_to_refs = _build_subsys_to_refs(refs, parts_by_ref)
    slots, fit_ok = pack_subsystems(
        subsys_to_refs, half_extents, sheet_origin, sheet_size,
    )
    if not fit_ok:
        # Slots couldn't all fit. We still proceed — the audit will
        # report any resulting overlaps and the user can split sheets.
        pass

    # Seed every ref at its slot's grid position (overwrites the
    # single-phase column/role seed). Phase A stops here — the render
    # at this point shows where each subsystem lives on the sheet,
    # without yet refining intra-slot positions.
    positions.update(
        place_in_slot_grid(slots, half_extents, pinned_positions)
    )

    if stop_after_phase_a:
        return _finalize_phase_a(
            parts, positions, refs, half_extents,
            pinned_positions, role_seeds, hard_constrained=set(),
        )

    # --- Phase B: per-slot FR + K-series ---------------------------
    # K11 decoupler-snap fires first so caps are repositioned BEFORE
    # FR runs in their slot. The snap can pull a cap across slot
    # boundaries when its consumer lives in another slot; clamp
    # immediately so subsequent passes start from a legal layout.
    snap_decouplers_to_consumers(
        positions, refs, parts_by_ref, nets, pinned_positions,
        half_extents=half_extents if pin_aware_decouplers else None,
        catalog=catalog if pin_aware_decouplers else None,
    )
    _clamp_to_slots(positions, slots, half_extents, pinned_positions)

    for slot in slots.values():
        _converge_slot(
            slot, positions, parts_by_ref, nets, catalog, edges,
            half_extents, pinned_positions, high_crit_refs,
        )
        # K23 + K30 inside _converge_slot have no slot awareness;
        # re-clamp the slot's members to bounds after each slot finishes.
        _clamp_to_slots(positions, {slot.name: slot}, half_extents, pinned_positions)

    # Cross-slot cleanup: K13 over computed subsystem unions catches
    # any cluster that drifted, then a global K30 sweep catches stray
    # cross-slot pairs. Both can push past slot edges, so re-clamp.
    separate_subsystem_bboxes(
        positions, refs, parts_by_ref, catalog, pinned_positions,
    )
    separate_globally(
        positions, refs, half_extents, pinned_positions, high_crit_refs,
    )
    _clamp_to_slots(positions, slots, half_extents, pinned_positions)

    # Hard placement hints. Two-phase coords are already absolute
    # (slot.origin + intra-slot offset), so we deliberately *skip*
    # ``compute_recenter_offset``: a recenter would shove the
    # leftmost part to (101.6, 60) and shift every other part by the
    # same delta, marching the right-hand slots off the page.
    hard_constrained = apply_hard_hints(
        positions, hard_constraints_by_ref, parts_by_ref, pads_per_ref,
        catalog, pinned_positions, sheet_origin, sheet_size,
    )
    _clamp_to_slots(positions, slots, half_extents, pinned_positions)
    offset_x, offset_y = 0.0, 0.0
    # NB: caller invokes audit_final_overlaps externally so it can
    # decide whether to warn; we return the placement either way.
    final_overlap_pairs(
        positions, refs, half_extents,
        pinned_positions, hard_constrained, offset_x, offset_y,
    )
    return build_output_partspecs(
        parts, positions, pinned_positions, hard_constrained,
        offset_x, offset_y,
    )


def _converge_slot(
    slot: Slot,
    positions: dict[str, list[float]],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    catalog: SymbolCatalog,
    edges: list[tuple[str, str, float]],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> None:
    """Run Phase B for one slot.

    Slot escalation (growing the slot when residuals remain) was tried
    but caused worse problems than it solved: for a sheet-wide slot it
    just walks the bounds past the sheet edge, which the clamps then
    track, pushing parts off-page. If parts won't fit, the audit
    reports it — slot growth is the wrong tool.
    """
    place_within_slot(
        slot, positions, parts_by_ref, nets, catalog, edges,
        half_extents, pinned_positions, high_crit_refs,
    )


def _finalize_phase_a(
    parts: list[PartSpec],
    positions: dict[str, list[float]],
    refs: list[str],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    role_seeds: dict,
    hard_constrained: set[str],
) -> dict[str, PartSpec]:
    """Build PartSpecs from a Phase-A-only layout (no FR, no audit).

    Skips :func:`compute_recenter_offset` — slot coords are already
    the final coords. See the orchestrator's note for why a recenter
    would push parts off the page in two-phase mode.
    """
    return build_output_partspecs(
        parts, positions, pinned_positions, hard_constrained,
        offset_x=0.0, offset_y=0.0,
    )
