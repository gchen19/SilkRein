"""Wire-routing helpers.

Stage 1 landed ``l_wire_points``; Stage 2 added the catalog-dependent
``route_2node_wire`` (detours an L-wire around intermediate bodies).
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .constants import PIN_STUB_LENGTH, PLACEMENT_GRID, WIRE_GRID
from .geometry import body_world_bbox, pin_world_position, segment_crosses_bbox, snap
from .multi_unit_instances import _instance_pin_numbers

_PIN_OBSTACLE_HALF_MM = 1.5


def l_wire_points(
    a: tuple[float, float], b: tuple[float, float],
) -> list[tuple[float, float]]:
    """Return a 2 or 3-point polyline from ``a`` to ``b`` (Manhattan L-wire).

    Returns [a, b] if the points share a row or column. Otherwise [a, corner, b]
    with a horizontal-then-vertical bend (consistent so routes are predictable).
    """
    if abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6:
        return [a, b]
    corner = (b[0], a[1])  # horizontal first, then vertical
    return [a, corner, b]


def route_2node_wire(
    a: tuple[float, float],
    b: tuple[float, float],
    endpoint_refs: tuple[str, str],
    placed: dict[str, PartSpec],
    catalog: SymbolCatalog,
    placed_wires: Optional[
        list[tuple[tuple[float, float], tuple[float, float]]]
    ] = None,
    endpoint_pads: Optional[tuple[tuple[str, str], tuple[str, str]]] = None,
    avoid_pin_raking: bool = False,
) -> list[tuple[float, float]]:
    """Route a 2-node wire from ``a`` to ``b``, detouring around intermediate bodies.

    Strategy:
    - If the straight L (or single line) from a to b doesn't cross any OTHER
      component's body, use it.
    - Otherwise, route via a detour column offset by 2 × PLACEMENT_GRID to the
      right of max(a.x, b.x). Three segments: a → (detour_x, a.y) →
      (detour_x, b.y) → b.

    Endpoint parts are excluded from the crossing check (their pins are where
    the wire attaches). All coords snap to WIRE_GRID so detour endpoints don't
    trip ``endpoint_off_grid`` ERC.

    ``placed_wires`` is an autorouter-discipline keepout list: each segment
    of every previously-emitted wire becomes an obstacle for THIS net's
    route. The caller accumulates a list of ``[(p1, p2), ...]`` as nets emit
    and threads it forward so net N+1 routes around net N's wire. When a
    clean route can't avoid the placed-wire obstacles, the caller's
    give-up-to-label check fires and the offending net emits per-pin labels
    instead — exactly the policy a PCB autorouter uses for an unroutable
    target (route fails → label or push to the next layer).
    """
    # Collect body bboxes of every part that isn't one of the endpoints.
    # Foreign pin-tips are added as tiny bbox obstacles so the detour
    # search avoids routing through them — a wire that touches a foreign
    # pin tip silently merges the two nets (boundary_score's
    # WIRE_THROUGH_FOREIGN_PIN LETHAL).
    obstacle_bboxes: list[tuple[float, float, float, float]] = []
    pin_obstacles: list[tuple[float, float, float, float]] = []
    wire_obstacles: list[tuple[float, float, float, float]] = []
    # ``endpoint_pads`` lets us exclude only the SPECIFIC pin tip
    # this wire attaches to from the pin_obstacles set. Without it
    # we were excluding every pin on the endpoint refs, so a wire
    # from U1.pin13 to R1 saw NONE of U1's pins as obstacles and
    # happily ran its detour column straight through U1.pin14/15/
    # 16/17 — visible as ``wire_over_pin_text`` × 15 SOFTs on the
    # opt-20 render. Now we exclude only ``{(endpoint_ref,
    # endpoint_pad)}``; every other pin on the same body remains
    # an obstacle.
    endpoint_pad_set: set[tuple[str, str]] = set()
    if endpoint_pads is not None:
        for ref, pad in endpoint_pads:
            endpoint_pad_set.add((ref, pad))
    # Inflate placed-wire segments into thin bboxes. KiCad's schematic
    # grid is 2.54 mm; an inflation of half-grid is small enough not to
    # block legitimate adjacent routes but wide enough that a wire
    # heading toward an existing-wire's column gets detected as a
    # crossing rather than touching at a 0-thickness segment that the
    # bbox crossing math would otherwise miss.
    _WIRE_OBSTACLE_HALF_MM = 0.5
    if placed_wires:
        for (px1, py1), (px2, py2) in placed_wires:
            x_lo = min(px1, px2) - _WIRE_OBSTACLE_HALF_MM
            y_lo = min(py1, py2) - _WIRE_OBSTACLE_HALF_MM
            x_hi = max(px1, px2) + _WIRE_OBSTACLE_HALF_MM
            y_hi = max(py1, py2) + _WIRE_OBSTACLE_HALF_MM
            wire_obstacles.append((x_lo, y_lo, x_hi, y_hi))
    for ref, part in placed.items():
        is_endpoint = ref in endpoint_refs
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        if is_endpoint and not endpoint_pad_set:
            # Legacy callers that didn't pass ``endpoint_pads`` get
            # the original "skip the entire endpoint body" behaviour,
            # matching pre-pad-aware route_2node_wire.
            continue
        if not is_endpoint:
            obstacle_bboxes.append(body_world_bbox(part, lib_id, catalog))
        try:
            # SR-1032: enumerate only THIS instance's pins. Whole-symbol
            # enumeration on a multi-unit part (SR-229 alias instances)
            # evaluates sibling units' pins at phantom world positions
            # around this instance's body — spurious obstacles that
            # starve the detour search. Single-unit symbols resolve to
            # the identical whole-symbol list (byte-identical output).
            pad_nums = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            pad_nums = []
        for pad_num in pad_nums:
            if is_endpoint and (ref, pad_num) in endpoint_pad_set:
                # The wire's actual entry pin — exclude only this
                # one tip so the wire can legally land there. All
                # OTHER pins on the same body remain obstacles.
                continue
            try:
                px, py = pin_world_position(part, pad_num, catalog)
            except Exception:
                continue
            pin_obstacles.append((
                px - _PIN_OBSTACLE_HALF_MM, py - _PIN_OBSTACLE_HALF_MM,
                px + _PIN_OBSTACLE_HALF_MM, py + _PIN_OBSTACLE_HALF_MM,
            ))

    # Straight path first. l_wire_points returns [a, b] when colinear,
    # or [a, corner, b] otherwise.
    straight_pts = l_wire_points(a, b)
    straight_segs = list(zip(straight_pts[:-1], straight_pts[1:]))
    # Also consider endpoint bodies — the wire crossing its OWN
    # part's body is the voltage_divider failure mode (pin at top
    # of body, pad at bottom, straight vertical passes through
    # body). So we DO want to detour around the endpoints' bodies
    # too.
    endpoint_bboxes: list[tuple[float, float, float, float]] = []
    for ref in endpoint_refs:
        part = placed[ref]
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        endpoint_bboxes.append(body_world_bbox(part, lib_id, catalog))
    all_bboxes = obstacle_bboxes + endpoint_bboxes
    # Pin obstacles + wire obstacles participate in the straight
    # check only when the caller passed ``placed_wires`` or
    # ``endpoint_pads`` (i.e. opted into autorouter discipline).
    # The legacy build path keeps the original behaviour — only
    # body bboxes vetoed the straight L — because tightening this
    # check changes the wire/label balance on existing fixtures
    # (trades electrical-bug LETHALs for visual HARDs by labelling
    # nets that previously routed across pin tips).
    #
    # ``avoid_pin_raking`` opts the legacy build path into the same
    # straight-check tightening WITHOUT the rest of autorouter mode:
    # a straight L whose leg threads a foreign pin column/row is
    # rejected so the detour search (which already vetoes pin
    # obstacles) runs. If no clean detour exists the caller's
    # give-up-to-label check fires — labels are electrically safe.
    autorouter_mode = (placed_wires is not None) or (endpoint_pads is not None)
    if autorouter_mode or avoid_pin_raking:
        straight_blockers = all_bboxes + pin_obstacles + wire_obstacles
    else:
        straight_blockers = all_bboxes
    if not any(
        segment_crosses_bbox(p1, p2, bb)
        for p1, p2 in straight_segs for bb in straight_blockers
    ):
        return straight_pts

    # Detour. Earlier revisions picked ``detour_x = max(every bbox.x_max) +
    # stub + grid`` — fine on toy sheets, pathological at density: a single
    # blocking body forced the detour to the sheet's rightmost edge even
    # when a clear column existed 5 mm past the blocker. On solar_charger's
    # mcu_touch_display (A3, 92 parts) that produced 7 full-sheet 315 mm
    # horizontals on cross-cluster 2-node nets.
    #
    # Try candidate detour columns at each body's left/right edge (offset
    # by one stub-length) and at each endpoint's ±placement-grid; pick the
    # first whose 3-segment route ``[a, (x_d, a.y), (x_d, b.y), b]`` clears
    # every body, ordered by detour cost (``|a.x - x_d| + |b.x - x_d|``).
    # Vertical-detour candidates (``[a, (a.x, y_d), (b.x, y_d), b]``) are
    # NOT considered — those put long vertical segments through the
    # endpoint pins' x-columns, which routinely cross OTHER pins' tips and
    # produce silent net-merge LETHALs.
    candidates: set[float] = set()
    for bb in all_bboxes:
        candidates.add(snap(bb[2] + PIN_STUB_LENGTH, WIRE_GRID))
        candidates.add(snap(bb[0] - PIN_STUB_LENGTH, WIRE_GRID))
    candidates.add(snap(max(a[0], b[0]) + PLACEMENT_GRID, WIRE_GRID))
    candidates.add(snap(min(a[0], b[0]) - PLACEMENT_GRID, WIRE_GRID))

    def _detour_cost(x_d: float) -> float:
        return abs(a[0] - x_d) + abs(b[0] - x_d)

    blocking_obstacles = all_bboxes + pin_obstacles + wire_obstacles
    for x_d in sorted(candidates, key=_detour_cost):
        route = [a, (x_d, a[1]), (x_d, b[1]), b]
        segs = list(zip(route[:-1], route[1:]))
        if not any(
            segment_crosses_bbox(p1, p2, bb)
            for p1, p2 in segs for bb in blocking_obstacles
        ):
            return route

    rightmost = max(a[0], b[0])
    for bb in all_bboxes:
        rightmost = max(rightmost, bb[2])
    detour_x = snap(rightmost + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    return [a, (detour_x, a[1]), (detour_x, b[1]), b]
