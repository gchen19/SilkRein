"""Phase 4d-trace-1 — MST connection-pair grouping.

For each net, decide which pin pairs to draw as direct wires. The
naive choice is to label every pin (today's emitter); the better
choice is a minimum spanning tree over the pins, which connects all N
pins with N-1 edges and minimizes total wire length.

# Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
# Original: lib/solvers/MspConnectionPairSolver/getMspConnectionPairsFromPins.ts
# (We port the algorithm idea — MST over pin set, weighted by Manhattan
# distance — not the TypeScript code itself, which uses a different
# graph library.)

Locked decisions:
- #1: Manhattan distance (we route orthogonally; Euclidean would lie).
- #2: power symbols are Steiner points — the per-pin power-symbol
  positions enter the candidate set so the tree can route through
  them at zero extra cost. Matches the visual convention that GND
  symbols are drop-points, not endpoints of wire chains.
- #3: cross-sheet nets do not use MST. They're handled by R8
  hierarchical_label / R9 global_label per sheet.
- #6: pure function. No I/O, no globals, no mutation of inputs.

Tie-breaker (Open Question in the strategy doc): edges with equal
weight are sorted by ``(min_y, min_x, lex(net_name, refs))`` so output
is stable across runs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import networkx as nx

from .types import MstSolution, PinAnchor, TraceEdge

# Phase 4d-trace-tighten-1: degenerate-coordinate threshold.
# Manhattan distance below this is treated as "pins coincide" — the
# MST drops the candidate pair and ``emit_wire_segments`` refuses to
# emit any segment. 10 microns is well below KiCad's 0.0254 mm
# (1 mil) minimum grid; anything that resolves below this is an
# accidental coincidence (USB-C SHIELD pads, multi-pad symbols
# exposing multiple pads at one geometric point) and cannot be
# meaningfully wired in schematic space.
DEGENERATE_EPS_MM = 0.01


# Power-net detection. A net is a power net if its name matches one of
# these patterns. Matches the spirit of sch_writer.POWER_SYMBOLS but
# without coupling to the exact lib_id table — the trace solver only
# cares whether the net is power-class (Steiner-point eligible), not
# which symbol to render. ``+VSYS``, ``+VBAT``, etc. on solar_charger
# are caught by the leading ``+`` rule.
_POWER_NET_PATTERN = re.compile(
    r"^(?:\+|VCC|VDD|VSS|VEE|VBUS|VBAT|VSYS|GND|AGND|DGND|PGND|EARTH)",
    re.IGNORECASE,
)


def _is_power_net(net_name: str) -> bool:
    return bool(_POWER_NET_PATTERN.match(net_name))


def _manhattan(a: tuple[float, float], b: tuple[float, float]) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _node_id(anchor: PinAnchor) -> tuple[str, str]:
    """Stable identifier for a pin anchor in the graph."""
    return (anchor.ref, anchor.pin_number)


def _sort_anchor_pair(
    a: PinAnchor, b: PinAnchor,
) -> tuple[PinAnchor, PinAnchor]:
    """Order an edge endpoints so output is deterministic.

    Sort by (ref, pin_number) lexicographically — same key NetworkX
    uses for hashable nodes. Matches the strategy-doc tie-break note.
    """
    if _node_id(a) <= _node_id(b):
        return (a, b)
    return (b, a)


def solve_mst_pairs(
    parts,
    nets,
    pin_anchors: dict[tuple[str, str], PinAnchor],
    cross_sheet_nets: frozenset[str] | set[str] = frozenset(),
    power_symbol_anchors: dict[str, list[PinAnchor]] | None = None,
) -> MstSolution:
    """Run MST per net. Pure; deterministic.

    Args:
        parts: list of PartSpec — currently unused but reserved for
            per-part metadata (e.g. role / criticality could affect
            future tie-breaks). Accepts any sequence; never mutated.
        nets: list of NetSpec — each carries ``name`` + ``nodes``
            ``[(ref, pad), ...]``. Cross-sheet nets are excluded by
            ``cross_sheet_nets``, not by inspecting NetSpec internally
            so callers can override the heuristic if they want.
        pin_anchors: ``(ref, pad) → PinAnchor`` lookup. Built by the
            caller from the placer output. Pins missing from this dict
            are silently dropped from the net's candidate set (e.g.
            cross-sheet nodes living on another sheet).
        cross_sheet_nets: net names to skip outright. R8/R9 handle
            them with hierarchical_label / global_label.
        power_symbol_anchors: ``net_name → [PinAnchor, ...]`` of
            synthetic power-symbol Steiner points. Pass ``None`` (or
            an empty mapping) to disable Steiner; the test suite uses
            this knob to compare with-vs-without total weight.

    Returns:
        MstSolution with ``edges_per_net`` keyed by net name,
        ``skipped_nets`` collecting nets that hit a stop-condition,
        and ``coincident_only_nets`` listing nets where every pin
        lies at one world coordinate (Phase 4d-trace-tighten-1 —
        USB-C SHIELD pads, multi-pad lib_symbols exposing several
        pads at one geometric point). The label solver consumes
        ``coincident_only_nets`` to suppress its SINGLE_LABEL
        fallback for those nets.
    """
    pwr_anchors = power_symbol_anchors or {}
    edges_per_net: dict[str, list[TraceEdge]] = {}
    skipped: list[str] = []
    coincident_only: list[str] = []

    # Iterate nets in spec order — preserves the round-trip-by-spec
    # output contract elsewhere in the codebase.
    for net in nets:
        name = net.name

        # Decision #3: cross-sheet nets bypass MST entirely.
        if name in cross_sheet_nets:
            skipped.append(name)
            continue

        # Resolve every node (ref, pad) to a PinAnchor. Drop any node
        # whose anchor isn't on this sheet — a different cross-sheet
        # placement may have stripped them upstream.
        candidate_anchors: list[PinAnchor] = []
        seen_ids: set[tuple[str, str]] = set()
        for (ref, pad) in net.nodes:
            anchor = pin_anchors.get((ref, pad))
            if anchor is None:
                continue
            nid = _node_id(anchor)
            if nid in seen_ids:
                # Same pin reused by a buggy spec — dedupe so MST
                # doesn't collapse on a zero-weight self-edge.
                continue
            seen_ids.add(nid)
            candidate_anchors.append(anchor)

        # Decision #2: power nets pull in their per-pin power-symbol
        # anchors as additional candidate nodes. The MST is then free
        # to route through a power symbol at zero extra cost (the
        # symbol is co-located with the pin, so the pin→symbol edge
        # has weight ≈ PLACEMENT_GRID, but the symbol itself can act
        # as a junction point for other pins on the same rail).
        if _is_power_net(name) and pwr_anchors.get(name):
            for sym_anchor in pwr_anchors[name]:
                nid = _node_id(sym_anchor)
                if nid in seen_ids:
                    continue
                seen_ids.add(nid)
                candidate_anchors.append(sym_anchor)

        # Stop-condition: < 2 nodes means there's nothing to draw.
        if len(candidate_anchors) < 2:
            skipped.append(name)
            continue

        # Phase 4d-trace-tighten-1: degenerate-coordinate detection.
        #
        # Group anchors into "coincident clusters" — any two anchors
        # within DEGENERATE_EPS_MM Manhattan distance belong to the
        # same cluster (transitive closure via union-find). One
        # representative per cluster enters the MST candidate set,
        # which guarantees:
        #   - All-coincident net (every pair < EPS) → 1 cluster →
        #     1 MST candidate → MST refuses (< 2 nodes); the net is
        #     tracked in coincident_only_nets and the label solver
        #     suppresses its SINGLE_LABEL fallback.
        #   - Mixed (coincident-cluster + separated pads) → cluster
        #     contributes one representative; surviving MST connects
        #     each separated pad to the rep via a non-degenerate
        #     edge (and any separated-pad pair via the usual rule).
        # The representative is the first anchor of the cluster in
        # candidate order — deterministic since candidate_anchors
        # preserves spec/insertion order.
        parent: dict[tuple[str, str], tuple[str, str]] = {}

        def _find(x: tuple[str, str]) -> tuple[str, str]:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(x: tuple[str, str], y: tuple[str, str]) -> None:
            rx, ry = _find(x), _find(y)
            if rx == ry:
                return
            # Deterministic: keep the lexicographically-smaller root
            # so cluster reps remain stable across runs.
            if rx <= ry:
                parent[ry] = rx
            else:
                parent[rx] = ry

        for a in candidate_anchors:
            parent[_node_id(a)] = _node_id(a)
        for i in range(len(candidate_anchors)):
            for j in range(i + 1, len(candidate_anchors)):
                ai = candidate_anchors[i]
                aj = candidate_anchors[j]
                # Synthetic Steiner anchors (#PWR_*) are intentionally
                # co-located with a pin (Decision #2). Don't coalesce
                # them — the MST needs the extra node so it can route
                # through the power symbol as a junction. Only coalesce
                # REAL pin-pin coincidences (USB-C SHIELD pads,
                # multi-pad lib_symbols exposing several pads at one
                # geometric point).
                if ai.ref.startswith("#") or aj.ref.startswith("#"):
                    continue
                if _manhattan(ai.pos, aj.pos) < DEGENERATE_EPS_MM:
                    _union(_node_id(ai), _node_id(aj))

        # Reps in candidate (spec) order — first anchor seen for each
        # cluster root wins.
        rep_anchors: list[PinAnchor] = []
        seen_roots: set[tuple[str, str]] = set()
        for a in candidate_anchors:
            root = _find(_node_id(a))
            if root in seen_roots:
                continue
            seen_roots.add(root)
            rep_anchors.append(a)

        if len(rep_anchors) < 2:
            # Every pin in this net coincides with every other (single
            # cluster). The lib_symbol-internal connection IS the
            # electrical net; no schematic-level wire/label needed.
            coincident_only.append(name)
            continue

        # Swap the candidate set for the deduplicated reps. Downstream
        # MST + emitter only need reps; the unrepresented members of
        # each cluster are at the same world coord and would emit
        # zero-length fragments anyway.
        candidate_anchors = rep_anchors

        # Build a complete weighted graph. networkx.minimum_spanning_tree
        # uses Kruskal's by default; we use Prim's for deterministic
        # tiebreaking when weights tie. Actually — we sort the input
        # edge list by (weight, min_y, min_x, sorted_ids) and feed it
        # to nx.Graph; MST traversal then visits edges in that order.
        ids: dict[tuple[str, str], PinAnchor] = {
            _node_id(a): a for a in candidate_anchors
        }
        graph = nx.Graph()
        for a in candidate_anchors:
            graph.add_node(_node_id(a))

        # Pre-sort edges so the MST's tie-break is stable. This is
        # the "lower-y-first, then lower-x-first" rule from the
        # strategy doc Open Questions.
        #
        # Phase 4d-trace-tighten-1: drop candidate pairs whose Manhattan
        # distance is below DEGENERATE_EPS_MM. Without this filter the
        # MST emits a near-zero edge that ``emit_wire_segments`` later
        # turns into a 0.0254-1.55 mm fragment wire — KiCad ERC flags
        # those as wire_dangling because they don't electrically reach
        # anything. The downstream stages still see the surviving
        # (non-degenerate) edges, so mixed nets (coincident-cluster +
        # separated pad) connect the separated pad correctly.
        edge_list: list[tuple[tuple[str, str], tuple[str, str], float, tuple]] = []
        for i in range(len(candidate_anchors)):
            for j in range(i + 1, len(candidate_anchors)):
                ai = candidate_anchors[i]
                aj = candidate_anchors[j]
                w = _manhattan(ai.pos, aj.pos)
                # Synthetic Steiner anchors share coords with their pin
                # by design (Decision #2). The zero-weight edge from a
                # pin to its Steiner is what lets the MST junction
                # there. Don't filter those — only filter real pin-pin
                # degenerate pairs (already coalesced above into a
                # single rep, so this guard is belt-and-braces).
                if (w < DEGENERATE_EPS_MM
                        and not (ai.ref.startswith("#")
                                 or aj.ref.startswith("#"))):
                    continue
                lo_y = min(ai.pos[1], aj.pos[1])
                lo_x = min(ai.pos[0], aj.pos[0])
                u, v = _sort_anchor_pair(ai, aj)
                tiebreak = (w, lo_y, lo_x, _node_id(u), _node_id(v))
                edge_list.append((_node_id(u), _node_id(v), w, tiebreak))

        edge_list.sort(key=lambda e: e[3])
        for u, v, w, _tb in edge_list:
            graph.add_edge(u, v, weight=w)

        # nx.minimum_spanning_tree with algorithm="kruskal" is the
        # default; result is a graph view containing N-1 edges. We
        # walk *our* sorted edge list to reconstruct the MST in
        # insertion order, which is what gives us deterministic
        # output.
        try:
            mst = nx.minimum_spanning_tree(graph, algorithm="kruskal")
        except nx.NetworkXError:
            # Disconnected graph (shouldn't happen on a complete
            # graph, but defensive). Skip.
            skipped.append(name)
            continue

        # Re-emit MST edges in our pre-sorted order so two equal-
        # weight edges in the MST stay in the lower-y-first ordering
        # the test suite expects.
        mst_set = {tuple(sorted(e)) for e in mst.edges()}
        net_edges: list[TraceEdge] = []
        for u, v, _w, _tb in edge_list:
            key = tuple(sorted((u, v)))
            if key not in mst_set:
                continue
            mst_set.discard(key)
            au = ids[u]
            av = ids[v]
            ordered_a, ordered_b = _sort_anchor_pair(au, av)
            net_edges.append(TraceEdge(
                a=ordered_a, b=ordered_b, net_name=name,
            ))

        if net_edges:
            edges_per_net[name] = net_edges
        else:
            # Shouldn't happen with ≥2 nodes on a connected graph,
            # but keep the contract: skipped_nets covers anything
            # that didn't produce edges.
            skipped.append(name)

    # Sort coincident_only_nets deterministically (mirrors the
    # ordering guarantee that the rest of the dataclass maintains).
    return MstSolution(
        edges_per_net=edges_per_net,
        skipped_nets=skipped,
        coincident_only_nets=sorted(coincident_only),
    )


__all__ = ["solve_mst_pairs", "DEGENERATE_EPS_MM"]
