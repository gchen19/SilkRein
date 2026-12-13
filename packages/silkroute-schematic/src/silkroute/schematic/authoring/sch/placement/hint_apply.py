"""R22 — apply *hard* placement_hint constraints after K11/K13/K23/K30.

Two stages, executed in this order:

1. **Edge / forbidden-region clamps.** Pure geometry against the sheet:
   ``top_edge`` / ``bottom_edge`` pin Y to a 5 % band from the top or
   bottom; ``avoid_left`` / ``avoid_right`` push X out of the leftmost
   or rightmost 30 % of the sheet.
2. **Adjacency / pad-anchored snaps.** Depend on the *target* ref's
   current position, so they run after stage 1 and iterate up to 3
   passes to let chains like ``C1 adjacent to U7 pad 5; C2 adjacent to
   C1`` converge. Circular adjacency would oscillate, so 3 passes is
   the hard cap.

Pinned refs win over hint constraints — the caller-pinned coord beats
the hint. Refs that land via a hard hint join the ``hard_constrained``
set so the recenter offset later excludes them: the constrained coord
IS the final coord.

Mutates ``positions`` in place and returns the ``hard_constrained``
set.
"""
from __future__ import annotations

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..geometry import pin_outward_unit, pin_world_position
from ..placement_hint import PlacementConstraint

EDGE_MARGIN_FRACTION = 0.05         # 5 % band from sheet top / bottom
AVOID_BAND_FRACTION = 0.30          # 30 % left / right forbidden band
ADJACENT_OFFSET_MM = 2.0            # along pad outward direction
ADJACENT_FALLBACK_OFFSET_MM = 4.0   # when pad omitted, snap centroid + this mm
MAX_ADJACENCY_PASSES = 3

EDGE_CLAMP_KINDS = frozenset({
    "top_edge", "bottom_edge", "avoid_left", "avoid_right",
})


def _clamp_edge(
    constraint: PlacementConstraint,
    x: float,
    y: float,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> tuple[float, float]:
    if constraint.kind == "top_edge":
        y = sheet_origin[1] + sheet_size[1] * EDGE_MARGIN_FRACTION
    elif constraint.kind == "bottom_edge":
        y = sheet_origin[1] + sheet_size[1] * (1.0 - EDGE_MARGIN_FRACTION)
    elif constraint.kind == "avoid_left":
        forbidden_x_max = sheet_origin[0] + sheet_size[0] * AVOID_BAND_FRACTION
        if x < forbidden_x_max:
            x = forbidden_x_max
    elif constraint.kind == "avoid_right":
        forbidden_x_min = sheet_origin[0] + sheet_size[0] * (1.0 - AVOID_BAND_FRACTION)
        if x > forbidden_x_min:
            x = forbidden_x_min
    return x, y


def _apply_edge_clamps(
    positions: dict[str, list[float]],
    hard_constraints_by_ref: dict[str, list[PlacementConstraint]],
    pinned_positions: dict,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> set[str]:
    """Stage 1 — edge + forbidden-region clamps."""
    hard_constrained: set[str] = set()
    for ref, constraints in hard_constraints_by_ref.items():
        if ref in pinned_positions:
            continue
        for c in constraints:
            if c.kind not in EDGE_CLAMP_KINDS:
                continue
            x, y = positions[ref][0], positions[ref][1]
            x, y = _clamp_edge(c, x, y, sheet_origin, sheet_size)
            positions[ref] = [x, y]
            hard_constrained.add(ref)
    return hard_constrained


def _is_anchor_constraint(c: PlacementConstraint) -> bool:
    return c.kind == "adjacent_to" or (
        c.kind == "within" and c.pad_num is not None
    )


def _anchor_target_position(
    c: PlacementConstraint,
    target_part: PartSpec,
    tx: float, ty: float,
    catalog: SymbolCatalog,
    pads_per_ref: dict[str, set[str]],
) -> tuple[float, float]:
    """World coord the constrained ref should snap to.

    Pad-anchored: target pad's world tip + ``offset`` along the pad's
    outward direction. ``within N mm of X pad P`` uses N; bare
    ``adjacent_to`` uses :data:`ADJACENT_OFFSET_MM`.

    Pad-less: target centroid + :data:`ADJACENT_FALLBACK_OFFSET_MM` to
    the right.
    """
    offset = (
        c.distance_mm
        if c.kind == "within" and c.distance_mm is not None
        else ADJACENT_OFFSET_MM
    )
    if c.pad_num and c.pad_num in pads_per_ref.get(c.target, set()):
        tmp = PartSpec(
            ref=target_part.ref, value=target_part.value,
            footprint=target_part.footprint,
            at_mm=(tx, ty), rotation_deg=target_part.rotation_deg,
            layer=target_part.layer, symbol=target_part.symbol,
        )
        pad_x, pad_y = pin_world_position(tmp, c.pad_num, catalog)
        ux, uy = pin_outward_unit(tmp, c.pad_num, catalog)
        return pad_x + ux * offset, pad_y + uy * offset
    return tx + ADJACENT_FALLBACK_OFFSET_MM, ty


def _apply_adjacency_snaps(
    positions: dict[str, list[float]],
    hard_constraints_by_ref: dict[str, list[PlacementConstraint]],
    parts_by_ref: dict[str, PartSpec],
    pads_per_ref: dict[str, set[str]],
    catalog: SymbolCatalog,
    pinned_positions: dict,
    hard_constrained: set[str],
) -> None:
    """Stage 2 — adjacency / pad-anchored snaps, iterated to convergence."""
    for _pass in range(MAX_ADJACENCY_PASSES):
        any_change = False
        for ref, constraints in hard_constraints_by_ref.items():
            if ref in pinned_positions:
                continue
            for c in constraints:
                if not _is_anchor_constraint(c):
                    continue
                if c.target is None or c.target not in parts_by_ref:
                    continue
                target_part = parts_by_ref[c.target]
                tx, ty = positions[c.target]
                new_x, new_y = _anchor_target_position(
                    c, target_part, tx, ty, catalog, pads_per_ref,
                )
                cur_x, cur_y = positions[ref][0], positions[ref][1]
                if abs(new_x - cur_x) > 0.01 or abs(new_y - cur_y) > 0.01:
                    positions[ref] = [new_x, new_y]
                    any_change = True
                hard_constrained.add(ref)
        if not any_change:
            break


def apply_hard_hints(
    positions: dict[str, list[float]],
    hard_constraints_by_ref: dict[str, list[PlacementConstraint]],
    parts_by_ref: dict[str, PartSpec],
    pads_per_ref: dict[str, set[str]],
    catalog: SymbolCatalog,
    pinned_positions: dict,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> set[str]:
    """Run both R22 hard-hint stages. Returns the ``hard_constrained`` set."""
    hard_constrained = _apply_edge_clamps(
        positions, hard_constraints_by_ref, pinned_positions,
        sheet_origin, sheet_size,
    )
    _apply_adjacency_snaps(
        positions, hard_constraints_by_ref, parts_by_ref, pads_per_ref,
        catalog, pinned_positions, hard_constrained,
    )
    return hard_constrained
