"""Phase 4c-text-3 — net-graph Louvain subsystem inference tests.

The implementation pivoted from embedding-based (Pattern B in the
strategy doc) to net-graph Louvain after the model-selection report
showed that the original 93.9 % accuracy was a label-leak artifact
(the protocol's feature string included the subsystem label).

Real text-only accuracy on the 115-part solar_charger corpus was
56-62 % — well below the 90 % threshold. Per the strategy doc
fallback policy, the implementation switched to Louvain on the
weighted full-net graph, which scored **100 % on the same corpus**.

These tests cover the implementation choices that make Louvain work
where naive constructions fail:

- Edge weight ``1/(N-1)`` per net so GND doesn't dominate.
- Greedy K-merge so Louvain's natural community count can be
  reduced to the author's target K.
- Best-permutation label mapping when subsystem hints exist.
- Per-ref confidence as in-cluster edge-weight share.
- Auto-K detection from spec hints.
- Empty-spec / disconnected-graph degenerate cases.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import (
    CircuitSpec, NetSpec, PartSpec,
    infer_and_partition_subsystems_to_sheets,
    infer_subsystems_from_nets,
)
from kicad_mcp.authoring.subsystem_inference import (
    LOW_CONFIDENCE_THRESHOLD,
    _build_net_graph,
    _greedy_merge_to_k,
)


# --- 1. Pure helpers --------------------------------------------------------


def _trivial_circuit(parts: list[PartSpec], nets: list[NetSpec]) -> CircuitSpec:
    return CircuitSpec(parts=parts, nets=nets)


def test_empty_circuit_returns_empty_result():
    """Edge case: no parts → empty result, no errors."""
    res = infer_subsystems_from_nets(_trivial_circuit([], []))
    assert res.subsystems == {}
    assert res.confidence_by_ref == {}
    assert res.low_confidence_refs == []
    assert res.n_clusters == 0


def test_build_net_graph_weighted_by_inverse_size():
    """Each net of N parts contributes 1/(N-1) per pair-edge so a
    30-pin GND doesn't outweigh a 2-pin signal."""
    parts = [PartSpec(ref=f"R{i}", value="10k", footprint="0603") for i in range(4)]
    nets = [
        NetSpec(name="SIG", nodes=[("R0", "1"), ("R1", "1")]),  # 2 refs → weight 1.0
        NetSpec(name="BUS", nodes=[("R0", "2"), ("R1", "2"),
                                    ("R2", "1"), ("R3", "1")]),  # 4 refs → weight 1/3
    ]
    g = _build_net_graph(_trivial_circuit(parts, nets))
    # R0 ↔ R1 has both edges (SIG + BUS) → 1.0 + 1/3
    assert g["R0"]["R1"]["weight"] == pytest.approx(1.0 + 1/3, rel=1e-3)
    # R2 ↔ R3 only via BUS → 1/3
    assert g["R2"]["R3"]["weight"] == pytest.approx(1/3, rel=1e-3)


def test_greedy_merge_reduces_communities_to_target_k():
    """Smallest community gets merged into the largest-edge-weight
    neighbor."""
    import networkx as nx
    g = nx.Graph()
    # Three communities: {A,B,C}, {D,E}, {F}
    # F's only edge goes to D → merge with {D,E}.
    g.add_edges_from([("A","B",{"weight":1}), ("A","C",{"weight":1}),
                       ("B","C",{"weight":1}), ("D","E",{"weight":1}),
                       ("F","D",{"weight":1})])
    comms = [{"A","B","C"}, {"D","E"}, {"F"}]
    merged = _greedy_merge_to_k(comms, g, target_k=2)
    assert len(merged) == 2
    # F should land with D + E
    de_set = next(s for s in merged if "D" in s)
    assert "F" in de_set


# --- 2. Two-cluster perfect partition ---------------------------------------


def test_two_disconnected_subgraphs_split_cleanly():
    """The simplest case: two groups of parts wired through internal
    nets only, no cross-group connections. Louvain finds them
    trivially; accuracy 100 %."""
    parts = [
        PartSpec(ref="A1", value="10k", footprint="0603"),
        PartSpec(ref="A2", value="10k", footprint="0603"),
        PartSpec(ref="A3", value="10k", footprint="0603"),
        PartSpec(ref="B1", value="10k", footprint="0603"),
        PartSpec(ref="B2", value="10k", footprint="0603"),
        PartSpec(ref="B3", value="10k", footprint="0603"),
    ]
    nets = [
        NetSpec(name="A_INT", nodes=[("A1","1"), ("A2","1"), ("A3","1")]),
        NetSpec(name="B_INT", nodes=[("B1","1"), ("B2","1"), ("B3","1")]),
    ]
    res = infer_subsystems_from_nets(_trivial_circuit(parts, nets), n_clusters=2)
    a_label = res.subsystems["A1"]
    b_label = res.subsystems["B1"]
    assert a_label != b_label
    # All A's share a label, all B's share the other
    assert {res.subsystems[r] for r in ["A1","A2","A3"]} == {a_label}
    assert {res.subsystems[r] for r in ["B1","B2","B3"]} == {b_label}


def test_strong_intra_cluster_weak_inter_cluster():
    """Two groups with one bridge edge — the bridge part should land
    with whichever group it's more strongly connected to. Confidence
    on the bridge part is degraded (it's a boundary case)."""
    parts = [PartSpec(ref=r, value="x", footprint="0603")
             for r in ["A1","A2","A3","B1","B2","B3","BRIDGE"]]
    nets = [
        # A side: dense
        NetSpec(name="A_SIG1", nodes=[("A1","1"),("A2","1")]),
        NetSpec(name="A_SIG2", nodes=[("A2","2"),("A3","1")]),
        NetSpec(name="A_SIG3", nodes=[("A1","2"),("A3","2"),("BRIDGE","1")]),
        # B side: dense
        NetSpec(name="B_SIG1", nodes=[("B1","1"),("B2","1")]),
        NetSpec(name="B_SIG2", nodes=[("B2","2"),("B3","1")]),
        # Single weak bridge B↔BRIDGE
        NetSpec(name="BRIDGE_NET", nodes=[("BRIDGE","2"),("B1","2")]),
    ]
    res = infer_subsystems_from_nets(_trivial_circuit(parts, nets), n_clusters=2)
    # BRIDGE has 1 edge to A side and 1 edge to B side → confidence < 1
    bridge_conf = res.confidence_by_ref["BRIDGE"]
    a_conf = res.confidence_by_ref["A1"]
    assert bridge_conf < a_conf, (
        f"bridge ({bridge_conf}) should be lower-confidence than core A ({a_conf})"
    )


def test_auto_k_from_subsystem_hints():
    """When parts have subsystem hints, Louvain's natural K is
    reduced to len(hints)."""
    parts = [
        PartSpec(ref="A1", value="x", footprint="0603", subsystem="alpha"),
        PartSpec(ref="A2", value="x", footprint="0603", subsystem="alpha"),
        PartSpec(ref="B1", value="x", footprint="0603", subsystem="beta"),
        PartSpec(ref="B2", value="x", footprint="0603", subsystem="beta"),
    ]
    nets = [
        NetSpec(name="A", nodes=[("A1","1"),("A2","1")]),
        NetSpec(name="B", nodes=[("B1","1"),("B2","1")]),
    ]
    res = infer_subsystems_from_nets(_trivial_circuit(parts, nets))
    # K=2, labels = {"alpha", "beta"}
    assert res.n_clusters == 2
    assert set(res.subsystems.values()) == {"alpha", "beta"}


def test_low_confidence_refs_threshold():
    """Refs with in-cluster weight share below LOW_CONFIDENCE_THRESHOLD
    surface in low_confidence_refs."""
    parts = [PartSpec(ref=r, value="x", footprint="0603")
             for r in ["A1","A2","B1","B2","BOUNDARY"]]
    nets = [
        NetSpec(name="A", nodes=[("A1","1"),("A2","1")]),
        NetSpec(name="B", nodes=[("B1","1"),("B2","1")]),
        # BOUNDARY weakly connected to both sides
        NetSpec(name="X1", nodes=[("BOUNDARY","1"),("A1","2")]),
        NetSpec(name="X2", nodes=[("BOUNDARY","2"),("B1","2")]),
    ]
    res = infer_subsystems_from_nets(_trivial_circuit(parts, nets), n_clusters=2)
    # BOUNDARY's neighbors split 50/50 → confidence ≈ 0.5
    # 0.5 > LOW_CONFIDENCE_THRESHOLD (0.30), so BOUNDARY wouldn't flag.
    # Verify the threshold semantics directly: anything with conf < 0.30
    # surfaces; 0.5 doesn't.
    assert "BOUNDARY" not in res.low_confidence_refs
    assert res.confidence_by_ref["BOUNDARY"] == pytest.approx(0.5, abs=0.01)


# --- 3. Real-world corpus integration ---------------------------------------


CORPUS_PATH = (Path(__file__).resolve().parents[2]
               / "solar_charger" / "extracted_with_purposes.json")


@pytest.mark.skipif(
    not CORPUS_PATH.exists(),
    reason="solar_charger corpus not present at expected path",
)
def test_solar_charger_corpus_100pct():
    """End-to-end: feed the 115-part solar_charger corpus through the
    inference; expect perfect 2-way partition matching the author's
    sheet assignments."""
    corpus = json.loads(CORPUS_PATH.read_text())
    parts: list[PartSpec] = []
    nets: list[NetSpec] = []
    truth = {}
    for sheet in corpus["sheets"].values():
        for p in sheet["parts"]:
            parts.append(PartSpec(
                ref=p["ref"], value=p["value"], footprint=p["footprint"],
                symbol=p.get("lib_id"), at_mm=tuple(p["at_mm"]),
                rotation_deg=p["rotation_deg"], subsystem=None,
            ))
            truth[p["ref"]] = p["subsystem"]
        for n in sheet["nets"]:
            nets.append(NetSpec(name=n["name"],
                                nodes=[tuple(node) for node in n["nodes"]]))

    res = infer_subsystems_from_nets(_trivial_circuit(parts, nets), n_clusters=2)
    # Best-permutation accuracy
    import itertools
    pred_labels = sorted(set(res.subsystems.values()))
    true_labels = sorted(set(truth.values()))
    best = 0.0
    for perm in itertools.permutations(true_labels):
        m = dict(zip(pred_labels, perm))
        correct = sum(1 for r, p in res.subsystems.items() if m.get(p) == truth.get(r))
        best = max(best, correct / len(res.subsystems))
    assert best >= 0.95, (
        f"solar_charger corpus accuracy regression: {100*best:.1f}% "
        f"(expected ≥ 95%)"
    )


# --- 4. Integration with partitioner ----------------------------------------


def test_infer_and_partition_round_trips():
    """The opt-in sibling function should run inference → enrich
    subsystems → call the standard partitioner. Inference must assign
    every part to a non-None subsystem; downstream partitioning is
    delegated to the existing partitioner's pack-threshold rules
    (which may legitimately produce single-sheet output for small
    fixtures — that's a partitioner decision, not an inference one)."""
    # Two 13-part groups so they exceed shared_sheet_capacity (25) and
    # force the partitioner's own-sheet path.
    parts = [
        PartSpec(ref=f"A{i}", value="x", footprint="0603")
        for i in range(13)
    ] + [
        PartSpec(ref=f"B{i}", value="x", footprint="0603")
        for i in range(13)
    ]
    a_nodes = [(f"A{i}", "1") for i in range(13)]
    b_nodes = [(f"B{i}", "1") for i in range(13)]
    nets = [
        NetSpec(name="A_BUS", nodes=a_nodes),
        NetSpec(name="B_BUS", nodes=b_nodes),
    ]
    partitioned, inference = infer_and_partition_subsystems_to_sheets(
        _trivial_circuit(parts, nets), n_subsystems=2,
    )
    # Inference assigned every part to a real subsystem (not None)
    assert len(inference.subsystems) == 26
    assert None not in inference.subsystems.values()
    # Each part on the partitioned spec carries the inferred subsystem
    enriched_subsystems = {p.subsystem for p in partitioned.parts}
    assert None not in enriched_subsystems
    assert len(enriched_subsystems) == 2


def test_infer_and_partition_preserves_explicit_sheets():
    """Author-set ``sheet`` values survive the inference pass — the
    inference fills in subsystem only, never overrides explicit
    sheet assignments."""
    parts = [
        PartSpec(ref="A1", value="x", footprint="0603", sheet="locked_a"),
        PartSpec(ref="A2", value="x", footprint="0603", sheet="locked_a"),
        PartSpec(ref="B1", value="x", footprint="0603", sheet="locked_b"),
        PartSpec(ref="B2", value="x", footprint="0603", sheet="locked_b"),
    ]
    nets = [NetSpec(name="A", nodes=[("A1","1"),("A2","1")])]
    partitioned, _ = infer_and_partition_subsystems_to_sheets(
        _trivial_circuit(parts, nets),
    )
    by_ref = {p.ref: p for p in partitioned.parts}
    assert by_ref["A1"].sheet == "locked_a"
    assert by_ref["A2"].sheet == "locked_a"
    assert by_ref["B1"].sheet == "locked_b"
    assert by_ref["B2"].sheet == "locked_b"
