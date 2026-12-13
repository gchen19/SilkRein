"""Attractive-edge construction for the FR loop.

Four sources of edges, in order of construction:

1. **Net-membership edges.** Parts sharing a net get an edge. Non-power
   nets attract at full strength; power nets (``GND`` / ``+3V3`` / …)
   attract weakly so decoupling caps and pull-ups settle near their
   consumer IC instead of drifting to the page edge. Weight is inversely
   scaled by net size — a 2-ref ``+1V8`` rail pulls nearly as hard as a
   signal net, while a 30-ref ``GND`` is a light background field. Only
   consecutive pairs in the sorted ref list become edges (so an N-node
   net produces N−1 edges, not N(N−1)/2).
2. **Soft placement_hint edges.** ``near X`` / ``within N mm of X``
   (without a pad) becomes an extra ref↔target attractive edge at the
   cue's weight (0.8 explicit, 0.4 from prose ``purpose``).
3. **K15 subsystem cohesion edges.** Parts sharing a ``subsystem`` get
   all-pairs edges at weight 0.6 (between power 0.3 and signal 1.0).
   Tightens the cluster even when constituent parts share no
   electrical net.
4. **Medium-criticality weight boost.** Phase 4c-text-2 R23. Any edge
   that touches a ``criticality="medium"`` ref is scaled by
   :data:`~kicad_mcp.authoring.pcb_writer.CRITICALITY_MEDIUM_WEIGHT_MULTIPLIER`
   (1.5×). Applied at the end so every prior source is covered uniformly.
"""
from __future__ import annotations

from silkroute.core.authoring.pcb.spec_model import CRITICALITY_MEDIUM_WEIGHT_MULTIPLIER, PartSpec

from ..placement_hint import PlacementConstraint
from ..power_symbols import power_symbol_for

# Weight of K15 all-pairs cohesion edges between parts in the same
# subsystem. Lighter than a signal net (1.0) and heavier than a power
# net (0.3) so subsystem cohesion is a *secondary* pull behind real net
# topology but stronger than the diffuse power-net field.
SUBSYSTEM_COHESION_EDGE_WEIGHT = 0.6


def _power_net_weight(n_refs_on_net: int) -> float:
    """Weight for a power-net edge. Capped at 0.3 so even a tiny
    2-ref rail doesn't out-pull a signal net. Scales as ``1.5/N`` so a
    30-ref GND contributes a per-pair weight of 0.05."""
    return min(0.3, 1.5 / n_refs_on_net)


def _net_edges(nets: list) -> list[tuple[str, str, float]]:
    out: list[tuple[str, str, float]] = []
    for net in nets:
        refs_on_net = sorted({ref for (ref, _pad) in net.nodes})
        if len(refs_on_net) < 2:
            continue
        weight = (
            _power_net_weight(len(refs_on_net))
            if power_symbol_for(net.name)
            else 1.0
        )
        for a, b in zip(refs_on_net[:-1], refs_on_net[1:]):
            out.append((a, b, weight))
    return out


def _soft_hint_edges(
    soft_constraints_by_ref: dict[str, list[PlacementConstraint]],
    parts_by_ref: dict[str, PartSpec],
) -> list[tuple[str, str, float]]:
    out: list[tuple[str, str, float]] = []
    for ref, constraints in soft_constraints_by_ref.items():
        for c in constraints:
            if c.target is None or c.target == ref or c.target not in parts_by_ref:
                continue
            out.append((ref, c.target, c.weight))
    return out


def _subsystem_cohesion_edges(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
) -> list[tuple[str, str, float]]:
    members_by_sub: dict[str, list[str]] = {}
    for ref in refs:
        sub = parts_by_ref[ref].subsystem
        if sub:
            members_by_sub.setdefault(sub, []).append(ref)
    out: list[tuple[str, str, float]] = []
    for members in members_by_sub.values():
        if len(members) < 2:
            continue
        members_sorted = sorted(members)
        for i, a in enumerate(members_sorted):
            for b in members_sorted[i + 1:]:
                out.append((a, b, SUBSYSTEM_COHESION_EDGE_WEIGHT))
    return out


def _apply_medium_criticality_boost(
    edges: list[tuple[str, str, float]],
    medium_refs: set[str],
) -> list[tuple[str, str, float]]:
    if not medium_refs:
        return edges
    return [
        (a, b, w * CRITICALITY_MEDIUM_WEIGHT_MULTIPLIER)
        if (a in medium_refs or b in medium_refs)
        else (a, b, w)
        for (a, b, w) in edges
    ]


def build_attractive_edges(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    soft_constraints_by_ref: dict[str, list[PlacementConstraint]],
    medium_critical_refs: set[str],
) -> list[tuple[str, str, float]]:
    """Return ``[(a, b, weight), …]`` consumed by the FR loop.

    Edge order is preserved from the original placer so any downstream
    code that depends on it (none today, but stability matters for
    byte-identical re-emission) keeps working.
    """
    edges = _net_edges(nets)
    edges.extend(_soft_hint_edges(soft_constraints_by_ref, parts_by_ref))
    edges.extend(_subsystem_cohesion_edges(refs, parts_by_ref))
    return _apply_medium_criticality_boost(edges, medium_critical_refs)
