"""Power-symbol L-detour ``detour_x`` selection.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 910-1032 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from typing import Optional

from ..trace_solver import (
    perpendicular_crosses as _perpendicular_crosses,
)
from .constants import (
    PIN_STUB_LENGTH,
    PLACEMENT_GRID,
    WIRE_GRID,
)
from .geometry import (
    snap as _snap,
)

# Phase 4d-trace-tighten-14 F4: cap on power-sym L-detour ``detour_x``
# extension. +X-only, PLACEMENT_GRID step, ~4-step reach.
_DETOUR_EXTEND_MAX_MM = 12.0


def _segment_crosses_other_net(seg, wires, own_net_name: str) -> bool:
    """True iff ``seg`` perpendicular-crosses any segment in
    ``wires`` whose ``net_name`` differs from ``own_net_name``.
    Reuses ``_perpendicular_crosses`` (same predicate used by
    tighten-10's elbow scorer + tighten-12's stub-vs-wire check).
    Each element of ``wires`` must expose ``.a``, ``.b``, ``.net_name``.
    """
    if not wires:
        return False
    for w in wires:
        if getattr(w, "net_name", None) == own_net_name:
            continue
        if _perpendicular_crosses(seg, (w.a, w.b)):
            return True
    return False


def _pick_detour_x(
    pin_world: tuple[float, float],
    target_y: float,
    *,
    existing_wires: list,
    own_net_name: str,
    forbidden_endpoint_cells: Optional[set] = None,
    own_body_bbox: Optional[tuple[float, float, float, float]] = None,
) -> float:
    """Phase 4d-trace-tighten-14 F4: pick ``detour_x`` for the
    power-symbol L-detour so all three legs (H-out at y=pin_y,
    V-leg at x=detour_x, H-back at y=target_y) minimize
    perpendicular crossings against other-net segments. Greedy
    +X iteration from the legacy value (``pin_x + PIN_STUB_LENGTH
    + PLACEMENT_GRID``); first cand_x with strict crossing-count
    improvement returned. Cap ``_DETOUR_EXTEND_MAX_MM``; legacy
    returned on no-fit. All three legs counted to avoid trading
    1 V-leg cross for ≥1 H-leg cross.

    ``forbidden_endpoint_cells`` (×100-quantized): cells where a
    candidate's V-leg endpoint or H-leg interior would coincide
    with / swallow another net's label-stub endpoint or pin tip.
    KiCad bonds those into junctions regardless of net name,
    firing ``multiple_net_names`` / ``pin_to_pin`` ERC. ``None``
    ⇒ no extra cells (default).

    ``own_body_bbox`` (Phase 4g follow-up): the rotated body bbox
    of the part whose pin is detouring. The legacy ``base`` choice
    (``pin.x + 7.62``) assumed a thin-pin-column chip where the
    body is <2.54 mm wide at the pin row; on a wide rotated body
    (e.g. SOIC-14 at rot=90 with 35.56 mm wide body) that ``base``
    falls inside the body's x range and the V-leg cuts through the
    body. When ``base`` is inside the bbox's x range, this snaps it
    to ``body_right + PLACEMENT_GRID`` so the V-leg clears the
    rotated body. ``None`` ⇒ legacy behavior (no body check).

    Safety invariant: never returns less than ``pin_x +
    PIN_STUB_LENGTH + PLACEMENT_GRID`` (K-series net-merge rule);
    same-axis extension preserves it by construction.
    """
    base = pin_world[0] + PIN_STUB_LENGTH + PLACEMENT_GRID
    if own_body_bbox is not None:
        bx0, _by0, bx1, _by1 = own_body_bbox
        if bx0 - PLACEMENT_GRID / 2 < base < bx1 + PLACEMENT_GRID:
            base = bx1 + PLACEMENT_GRID
    base_snapped = _snap(base, WIRE_GRID)
    if not existing_wires:
        return base_snapped
    px, py = pin_world

    def _endpoint_forbidden(cand_x: float) -> bool:
        if not forbidden_endpoint_cells:
            return False
        qx = int(round(cand_x * 100))
        qpx = int(round(px * 100))
        qpy = int(round(py * 100))
        qty = int(round(target_y * 100))
        if (qx, qpy) in forbidden_endpoint_cells:
            return True
        if (qx, qty) in forbidden_endpoint_cells:
            return True
        # H-leg interior overlaps (other-net endpoint between
        # px and cand_x on either of the two H-row y values).
        x_lo, x_hi = min(qpx, qx), max(qpx, qx)
        for fx, fy in forbidden_endpoint_cells:
            if fy == qpy or fy == qty:
                if x_lo < fx < x_hi:
                    return True
        return False

    def _crossings_for(cand_x: float) -> int:
        if cand_x <= px:
            return 10**6
        legs = (
            ((px, py), (cand_x, py)),
            ((cand_x, py), (cand_x, target_y)),
            ((cand_x, target_y), (px, target_y)),
        )
        n = 0
        for w in existing_wires:
            if getattr(w, "net_name", None) == own_net_name:
                continue
            other = (w.a, w.b)
            for leg in legs:
                if _perpendicular_crosses(leg, other):
                    n += 1
        return n

    legacy_crossings = _crossings_for(base_snapped)
    if legacy_crossings == 0:
        return base_snapped
    n_steps = int(_DETOUR_EXTEND_MAX_MM / PLACEMENT_GRID) + 1
    for step in range(1, n_steps):
        cand_x = _snap(base + step * PLACEMENT_GRID, WIRE_GRID)
        if _endpoint_forbidden(cand_x):
            continue
        if _crossings_for(cand_x) < legacy_crossings:
            return cand_x
    return base_snapped
