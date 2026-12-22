"""SR-1821 — the emit-block net-merge pass for labels stacked off-wire.

Split from :mod:`boundary_score` (size ratchet, SR-1663). It is deliberately NOT
part of ``score_schematic``: that scorer feeds the emitter's internal gates, so
widening its merge detector would move emission. ``emit_scans._scan_net_merge``
is the only caller.
"""
from __future__ import annotations

from collections.abc import Iterator

from .boundary_score import (
    _LABEL_KINDS,
    Tier,
    Violation,
    ViolationKind,
    _build_wire_connectivity,
)
from .obstacle_pool import Kind, ObstaclePool


def _detect_offwire_label_merge(pool: ObstaclePool, conn=None) -> Iterator[Violation]:
    """LETHAL (SR-1821): two DIFFERENT net names whose label / power-symbol anchors
    coincide on a point NO wire ends at — typically two labels stacked on one bare
    pin tip because two foreign pin tips coincide. KiCad bonds them
    (``multiple_net_names``: "Both GPIO2 and GPIO25 are attached to the same
    items") exactly as it bonds labels on a shared wire vertex, but
    :func:`_detect_lethal_net_merge` colours wire components only, so it skips
    every anchor that is not a wire endpoint and reported ``total: 0`` on a
    shipped GPIO2/GPIO25 short.

    Kept SEPARATE from that detector on purpose: it feeds the emitter's internal
    score gates (refine, selection, legibility), so widening it would move
    emission. This one is called only by the emit-block ``_scan_net_merge``
    gate. Anchors that ARE wire endpoints are left to the wire-component
    detector, so the two never double-count. PWR_FLAG is net-agnostic and is
    skipped, as there."""
    parent, _find, _w = conn if conn is not None else _build_wire_connectivity(pool)
    names: dict[tuple[float, float], set[str]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS) or not ob.name:
            continue
        if getattr(ob, "lib_id", "") == "power:PWR_FLAG":
            continue
        key = (round(ob.anchor[0], 3), round(ob.anchor[1], 3))
        if key in parent:
            continue
        names.setdefault(key, set()).add(ob.name)
    for key in sorted(names):
        if len(names[key]) >= 2:
            yield Violation(
                tier=Tier.LETHAL,
                kind=ViolationKind.NET_MERGE,
                items=(),
                overlap_area_mm2=0.0,
                location=key,
                description=(
                    "nets {" + ", ".join(sorted(names[key])) + "} are bonded by "
                    "labels stacked on one point (multiple_net_names short)"
                ),
            )

