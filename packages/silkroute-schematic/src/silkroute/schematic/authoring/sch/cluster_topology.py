"""Cluster-topology net classifier (Seam D).

The schematic emitter's per-net label strategy used to be a flat
heuristic (``sch_writer.py:1714-1729``): power → ``power`` symbol;
2-pad → ``wire``; everything else → ``label``. That heuristic has no
awareness of *which cluster* each pin lives in, so cross-cluster nets
end up drawn as wires through whatever bodies the trace solver
chooses — the bulk of the LETHAL violations the boundary score reports
on dense sheets.

This module is the topology-aware replacement. ``classify_nets``
takes the *circuit*, the *cluster assignment per part*, and the
optional *sheet assignment per cluster*, and returns a per-net
strategy dict using these rules (in priority order):

1. **power-symbol nets** keep their existing emission unchanged.
2. **cross-sheet nets** (cluster appears on more than one sheet) →
   ``global``.
3. **intra-sheet cross-cluster nets** (net spans >1 cluster on a
   single sheet) → ``label`` — labels-by-construction. The trace
   solver does not attempt a drawn wire across cluster boundaries.
4. **intra-cluster nets** keep whatever strategy the caller's
   heuristic chose (``wire`` for 2-pad point-to-point, ``label``
   otherwise).

The Seam C cluster-first placer + this classifier together close the
LETHAL gap the boundary-tier project predicted — measured at -60% on
``mcu_touch_display`` in the benchmark.

**What this module does NOT do (Seam D follow-up).** When a label is
chosen, where it actually lands on the schematic is still decided by
``label_placement.py``, which picks a direction per pin from a small
fan-out heuristic. Forcing the label onto the *cluster's perimeter*
(the "perimeter ports" half of Seam D) requires invasive changes to
that placer and is tracked separately. The PortSpec list returned
here is the contract for that work.
"""
from __future__ import annotations

from typing import Callable, Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec

from .cross_cluster import is_short_clean_crossing
from .power_symbols import power_symbol_for

# A callback mapping (ref, pad) → world (x, y) for a placed pin, or None if the
# part isn't placed. Lets the classifier apply the shared short-clean-crossing
# exemption (it needs geometry the topology alone doesn't carry).
PinWorld = Callable[[str, str], "Optional[tuple[float, float]]"]


def cross_cluster_nets(
    circuit: CircuitSpec,
    part_cluster: dict[str, Optional[str]],
) -> set[str]:
    """Nets whose nodes touch >1 distinct named cluster.

    Power-symbol nets are excluded — they emit power_symbol glyphs at
    every consumer regardless of clustering, so they never produce a
    drawn cross-cluster wire.

    Lifted from :func:`hierarchy._cross_cluster_nets` (where it
    originated as a private helper for the
    ``use_cluster_local_routing`` flag) and promoted to a public
    classifier primitive here.
    """
    result: set[str] = set()
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        clusters = {part_cluster.get(ref) for (ref, _pad) in net.nodes}
        named = {c for c in clusters if c is not None}
        if len(named) > 1:
            result.add(net.name)
    return result


def cross_sheet_clusters(
    cluster_sheets: dict[str, set[Optional[str]]],
) -> set[str]:
    """Clusters that appear on more than one sheet.

    ``cluster_sheets`` maps a cluster name to the set of sheets its
    parts occupy. A cluster on >1 sheet is rare today (the typical
    convention is one cluster per sheet) but the rule is here for
    when multi-sheet clusters become the design pattern under Seam C.
    """
    return {
        c for c, sheets in cluster_sheets.items()
        if len({s for s in sheets if s is not None}) > 1
    }


def classify_nets(
    circuit: CircuitSpec,
    part_cluster: dict[str, Optional[str]],
    base_strategy: dict[str, str],
    *,
    cluster_sheets: Optional[dict[str, set[Optional[str]]]] = None,
    pin_world: Optional[PinWorld] = None,
    body_bboxes: Optional[list[tuple[float, float, float, float]]] = None,
) -> tuple[dict[str, str], set[str]]:
    """Topology-aware net-strategy classifier.

    Takes ``base_strategy`` (whatever the per-net heuristic produced —
    ``power`` / ``wire`` / ``label`` / ``hier`` / ``global``) and
    *upgrades* nets based on cluster topology. Returns
    ``(new_strategy, forced_to_label)`` where ``forced_to_label`` is
    the set of nets the topology pass changed to ``label`` (the
    caller needs to know this to exclude them from the trace-solver
    obstacle pool — drawn wires should not be attempted across
    cluster boundaries).

    Rules (in priority order):

    1. Power-symbol nets are returned unchanged.
    2. If a cluster spans >1 sheet, every net inside it that the base
       heuristic chose as ``label`` is promoted to ``global``. This
       is rare but principled — the cluster has cross-sheet
       reachability by definition.
    3. Otherwise, nets whose nodes touch >1 cluster on the same sheet
       are demoted to ``label`` (from ``wire`` or untouched). This is
       the labels-by-construction discipline: a wire never crosses a
       cluster boundary; the per-pin label glyph carries the net by
       name.

       EXCEPTION (Step 3 unification): a 2-pad cross-cluster net whose
       drawn wire would be a SHORT, CLEAN hop between adjacent clusters
       is kept as a ``wire`` — the same acceptability rule the boundary
       scorer uses to NOT flag such a wire (``cross_cluster.is_short_clean_crossing``).
       This requires geometry: pass ``pin_world`` (a ``(ref, pad) → xy``
       lookup) and ``body_bboxes``. Without them the classifier falls
       back to the strict "all cross-cluster → label" behavior.

    Caller contract: ``base_strategy`` must already include the
    ``global`` and ``hier`` keys for nets the caller has explicitly
    decided are cross-sheet through other means (the per-net
    ``net_style`` field, the ``global_nets`` and ``hierarchical_nets``
    parameters on ``build_sch``). This classifier only adds further
    upgrades; it never demotes a caller-chosen ``global`` to
    ``label``.
    """
    new_strategy = dict(base_strategy)
    forced_to_label: set[str] = set()

    named_clusters = {c for c in part_cluster.values() if c is not None}
    if len(named_clusters) <= 1:
        # No cluster topology to act on. Return the base strategy
        # unchanged.
        return new_strategy, forced_to_label

    multi_sheet_clusters = (
        cross_sheet_clusters(cluster_sheets) if cluster_sheets else set()
    )

    xnets = cross_cluster_nets(circuit, part_cluster)
    for net in circuit.nets:
        base = new_strategy.get(net.name)
        if base == "power":
            continue
        # Cluster on >1 sheet → promote intra-cluster nets to global.
        # (Detected by every part on this net being in the same
        # multi-sheet cluster.)
        net_clusters = {part_cluster.get(r) for (r, _) in net.nodes}
        net_clusters.discard(None)
        if len(net_clusters) == 1 and net_clusters & multi_sheet_clusters:
            if base in (None, "wire", "label"):
                new_strategy[net.name] = "global"
            continue
        # Standard cross-cluster case: demote to label — UNLESS it's a
        # 2-pad drawn-wire candidate whose crossing is short + clean, in
        # which case it may stay a wire (shared predicate with the scorer).
        if net.name in xnets and base in (None, "wire", "label"):
            if base == "wire" and _crossing_may_stay_wire(
                net, pin_world, body_bboxes
            ):
                continue
            new_strategy[net.name] = "label"
            forced_to_label.add(net.name)

    return new_strategy, forced_to_label


def _crossing_may_stay_wire(
    net,
    pin_world: Optional[PinWorld],
    body_bboxes: Optional[list[tuple[float, float, float, float]]],
) -> bool:
    """True if a 2-pad cross-cluster net may remain a drawn wire.

    Conservative: needs geometry (``pin_world``) and exactly two pins; if either
    pin position is unknown, returns False (demote to label — the safe default).
    """
    if pin_world is None or len(net.nodes) != 2:
        return False
    (ra, pa), (rb, pb) = net.nodes
    a = pin_world(ra, pa)
    b = pin_world(rb, pb)
    if a is None or b is None:
        return False
    return is_short_clean_crossing(a, b, body_bboxes or [])
