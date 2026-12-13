"""Phase 4d-trace-1 — MST connection-pair solver tests.

Direct (don't go through ``build_sch``) so the solver iterates fast
and the failures point at the MST math, not at unrelated emission
plumbing.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.trace_solver import (
    PinAnchor, solve_mst_pairs,
)


def _anchor(ref: str, pin: str, x: float, y: float,
            outward: tuple[float, float] = (1.0, 0.0)) -> PinAnchor:
    return PinAnchor(
        ref=ref, pin_number=pin, pos=(x, y), outward=outward,
    )


def _build_anchors(*anchors: PinAnchor) -> dict[tuple[str, str], PinAnchor]:
    return {(a.ref, a.pin_number): a for a in anchors}


def test_3_pin_signal_net_mst():
    """3 pins at corners of a triangle → 2 MST edges (the path)."""
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    c = _anchor("R3", "1", 5.0, 6.0)
    anchors = _build_anchors(a, b, c)
    # Pairwise Manhattan: a-b = 10, a-c = 11, b-c = 11. MST keeps a-b
    # plus one of (a-c, b-c). Tie-break by lower-y-first then lower-
    # lower-x-first picks a-c (min_y=0, min_x=0) over b-c (min_y=0,
    # min_x=5).
    nets = [NetSpec(name="SIG", nodes=[("R1", "1"), ("R2", "1"), ("R3", "1")])]
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
        PartSpec(ref="R3", value="10k", footprint="0603"),
    ]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert sol.skipped_nets == []
    assert "SIG" in sol.edges_per_net
    edges = sol.edges_per_net["SIG"]
    assert len(edges) == 2

    # Convert to a comparable set.
    edge_pairs = {
        (tuple(sorted([(e.a.ref, e.a.pin_number),
                       (e.b.ref, e.b.pin_number)])))
        for e in edges
    }
    expected = {
        (("R1", "1"), ("R2", "1")),
        (("R1", "1"), ("R3", "1")),
    }
    assert edge_pairs == expected


def test_5_pin_power_net_with_steiner():
    """5 caps on +3V3 + 1 power-symbol anchor.

    Without Steiner: MST length = sum of MST over pins only.
    With Steiner: MST can route through the power symbol, total
    length should be ≤ the without-Steiner length.
    """
    # Caps spread vertically; power symbol clustered near the middle.
    pins = [
        _anchor("C1", "1", 0.0, 0.0),
        _anchor("C2", "1", 0.0, 10.0),
        _anchor("C3", "1", 0.0, 20.0),
        _anchor("C4", "1", 0.0, 30.0),
        _anchor("C5", "1", 0.0, 40.0),
    ]
    sym = _anchor("#PWR_+3V3", "1", 0.0, 20.0)  # co-located with C3
    anchors = _build_anchors(*pins)
    parts = [PartSpec(ref=p.ref, value="100n", footprint="0402") for p in pins]

    nets = [NetSpec(name="+3V3", nodes=[(p.ref, "1") for p in pins])]
    pwr_anchors = {"+3V3": [sym]}

    sol = solve_mst_pairs(parts, nets, anchors,
                          power_symbol_anchors=pwr_anchors)
    assert "+3V3" in sol.edges_per_net
    edges = sol.edges_per_net["+3V3"]
    # 5 pins + 1 power symbol = 6 nodes → MST has 5 edges.
    assert len(edges) == 5

    # Power symbol must show up as at least one endpoint.
    refs_used = {e.a.ref for e in edges} | {e.b.ref for e in edges}
    assert "#PWR_+3V3" in refs_used

    # Total weight with Steiner ≤ without Steiner. Pin-only MST on
    # this spec gives 4 vertical segments of length 10 = 40. With
    # the Steiner co-located at C3, we still get 40 (it's a shared
    # node but doesn't shorten edges). Verify it doesn't exceed.
    total_with = sum(
        abs(e.a.pos[0] - e.b.pos[0]) + abs(e.a.pos[1] - e.b.pos[1])
        for e in edges
    )

    sol_no_steiner = solve_mst_pairs(parts, nets, anchors,
                                     power_symbol_anchors={})
    edges_no_steiner = sol_no_steiner.edges_per_net["+3V3"]
    total_without = sum(
        abs(e.a.pos[0] - e.b.pos[0]) + abs(e.a.pos[1] - e.b.pos[1])
        for e in edges_no_steiner
    )
    assert total_with <= total_without


def test_cross_sheet_net_skipped():
    """A net listed in cross_sheet_nets emits zero edges, lands in skipped_nets."""
    a = _anchor("U1", "1", 0.0, 0.0)
    b = _anchor("U2", "1", 100.0, 100.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
        PartSpec(ref="U2", value="MCU", footprint="SOIC-8"),
    ]
    nets = [NetSpec(name="UART_TX", nodes=[("U1", "1"), ("U2", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors,
                          cross_sheet_nets={"UART_TX"})
    assert sol.edges_per_net == {}
    assert sol.skipped_nets == ["UART_TX"]


def test_single_pin_net_skipped():
    """A 1-pin net has nothing to draw — must be in skipped_nets."""
    a = _anchor("R1", "1", 0.0, 0.0)
    anchors = _build_anchors(a)
    parts = [PartSpec(ref="R1", value="10k", footprint="0603")]
    nets = [NetSpec(name="DANGLING", nodes=[("R1", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert sol.edges_per_net == {}
    assert sol.skipped_nets == ["DANGLING"]


def test_zero_pin_net_skipped():
    """An empty net (extractor edge case) goes to skipped_nets."""
    nets = [NetSpec(name="ORPHAN", nodes=[])]
    sol = solve_mst_pairs([], nets, {})
    assert sol.skipped_nets == ["ORPHAN"]


def test_deterministic_output():
    """Same input → same output across runs.

    Sort-tied edges must come out in stable order. Build a graph with
    several equal-weight candidates so the tiebreaker actually matters.
    """
    # 4 pins on a square: 6 candidate edges, 4 of them weight 10
    # (the side edges) and 2 of weight 20 (the diagonals — Manhattan
    # diag = 20 not 14). MST picks 3 sides; tiebreaker chooses which
    # 3.
    a = _anchor("A", "1", 0.0, 0.0)
    b = _anchor("B", "1", 10.0, 0.0)
    c = _anchor("C", "1", 10.0, 10.0)
    d = _anchor("D", "1", 0.0, 10.0)
    anchors = _build_anchors(a, b, c, d)
    parts = [
        PartSpec(ref=x, value="V", footprint="0603") for x in ["A", "B", "C", "D"]
    ]
    nets = [NetSpec(name="N", nodes=[(r, "1") for r in ["A", "B", "C", "D"]])]

    runs = []
    for _ in range(3):
        sol = solve_mst_pairs(parts, nets, anchors)
        edges = sol.edges_per_net["N"]
        runs.append(tuple(
            ((e.a.ref, e.a.pin_number), (e.b.ref, e.b.pin_number))
            for e in edges
        ))

    assert runs[0] == runs[1] == runs[2]


def test_dropped_anchor_for_missing_pin():
    """A node referencing a pin not in pin_anchors is silently dropped.

    Use case: cross-sheet net that has a member on another sheet — the
    anchor for that pin isn't in this sheet's lookup, so the MST
    operates only on locally-resolvable pins.
    """
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="N", nodes=[
        ("R1", "1"), ("R2", "1"), ("R_offsheet", "1"),
    ])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert "N" in sol.edges_per_net
    assert len(sol.edges_per_net["N"]) == 1


def test_power_anchor_only_for_power_nets():
    """Steiner power anchors must NOT apply to non-power nets.

    A non-power net should ignore the power_symbol_anchors map even
    if a key happens to match the net's name.
    """
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    sym = _anchor("#PWR_FAKE", "1", 5.0, 5.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="SIG", nodes=[("R1", "1"), ("R2", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors,
                          power_symbol_anchors={"SIG": [sym]})
    edges = sol.edges_per_net["SIG"]
    refs_used = {e.a.ref for e in edges} | {e.b.ref for e in edges}
    assert "#PWR_FAKE" not in refs_used  # SIG isn't power; symbol ignored


def test_power_net_pattern_recognition():
    """Names matching the power-net pattern get Steiner treatment."""
    from kicad_mcp.authoring.trace_solver.mst_pair_solver import _is_power_net
    assert _is_power_net("GND")
    assert _is_power_net("+3V3")
    assert _is_power_net("+5V")
    assert _is_power_net("VCC")
    assert _is_power_net("VBUS")
    assert _is_power_net("VBAT")
    assert _is_power_net("VSYS")
    assert _is_power_net("AGND")
    assert _is_power_net("vdd")  # case-insensitive
    assert not _is_power_net("UART_TX")
    assert not _is_power_net("SIG_A")
    assert not _is_power_net("CLK_3V3")  # only the leading rule fires
