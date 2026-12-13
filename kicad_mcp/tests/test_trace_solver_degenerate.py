"""Phase 4d-trace-tighten-1 — degenerate-coordinate handling tests.

Closes the biggest ERC residual on solar_charger: 31 ``wire_dangling``
micro-segment errors emitted by the trace solver when pins on a net
coincide at the same world coordinate (USB-C SHIELD pads, multi-pad
lib_symbols exposing multiple pads at one geometric point).

The fix lives in three places:

- :data:`DEGENERATE_EPS_MM` (mst_pair_solver) — 10 micron threshold.
- :func:`solve_mst_pairs` — groups coincident pins into one
  representative; tracks all-coincident nets in
  ``MstSolution.coincident_only_nets``.
- :func:`emit_wire_segments` — refuses to emit a near-zero segment
  even when one is supplied directly (defense in depth).
- :func:`decide_labels` — coincident-only nets get
  ``LabelPolicy.NO_LABEL`` (no per-pin label, no SINGLE_LABEL
  fallback).

See ``design/phase_4d_trace_tighten_strategy.md`` § 4d-trace-tighten-1.
"""
from __future__ import annotations

from pathlib import Path


from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.trace_solver import (
    DEGENERATE_EPS_MM,
    LabelPolicy,
    MstSolution,
    PinAnchor,
    TraceEdge,
    decide_labels,
    emit_wire_segments,
    solve_mst_pairs,
)


# ----------------------------------------------------------------
# direct-test fixtures
# ----------------------------------------------------------------


def _anchor(
    ref: str, pin: str, x: float, y: float,
    outward: tuple[float, float] = (1.0, 0.0),
) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=outward)


def _build_anchors(*anchors: PinAnchor) -> dict[tuple[str, str], PinAnchor]:
    return {(a.ref, a.pin_number): a for a in anchors}


# ----------------------------------------------------------------
# Solver tests
# ----------------------------------------------------------------


def test_4_coincident_pins_no_mst_edges():
    """4 pads at one world coord on one net.

    Expected:
      - 0 MST edges produced.
      - ``MstSolution.coincident_only_nets`` contains the net.
      - ``LabelPolicy.NO_LABEL`` decision.
    """
    pins = [
        _anchor("J1", "1", 50.0, 50.0),
        _anchor("J1", "2", 50.0, 50.0),
        _anchor("J1", "3", 50.0, 50.0),
        _anchor("J1", "4", 50.0, 50.0),
    ]
    anchors = _build_anchors(*pins)
    parts = [PartSpec(ref="J1", value="USB-C", footprint="USB_C")]
    nets = [NetSpec(name="SHIELD", nodes=[(p.ref, p.pin_number) for p in pins])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert sol.edges_per_net == {}
    assert "SHIELD" in sol.coincident_only_nets
    segments = emit_wire_segments(sol, body_bboxes=[])
    assert segments == []
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    assert len(decisions) == 1
    assert decisions[0].net_name == "SHIELD"
    # Inline follow-up to Phase 4d-trace-tighten-1: coincident-only
    # nets emit ONE label at the shared coord (was NO_LABEL), so
    # ERC sees the powered/real pins as bound to a named net rather
    # than orphan. Visually a single label at a single coord — far
    # less noisy than the legacy N-stacked-labels-per-cluster path.
    assert decisions[0].policy == LabelPolicy.SINGLE_LABEL
    assert decisions[0].anchor == (50.0, 50.0)  # shared coord of all 4 coincident pins


def test_mixed_coincident_plus_separated():
    """4 coincident + 1 separated pad on one net.

    Expected:
      - MST connects the cluster representative to the separated pad
        (1 edge — not 4 — because coincident pins collapse to one rep).
      - Net NOT in ``coincident_only_nets``.
      - LabelPolicy per existing rules (SINGLE_LABEL since > 3 pins).
    """
    cluster = [
        _anchor("J1", "1", 50.0, 50.0),
        _anchor("J1", "2", 50.0, 50.0),
        _anchor("J1", "3", 50.0, 50.0),
        _anchor("J1", "4", 50.0, 50.0),
    ]
    sep = _anchor("R1", "1", 80.0, 50.0)
    anchors = _build_anchors(*cluster, sep)
    parts = [
        PartSpec(ref="J1", value="USB-C", footprint="USB_C"),
        PartSpec(ref="R1", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="SIG", nodes=[
        ("J1", "1"), ("J1", "2"), ("J1", "3"), ("J1", "4"), ("R1", "1"),
    ])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert "SIG" in sol.edges_per_net
    edges = sol.edges_per_net["SIG"]
    # Exactly one edge — cluster rep connected to separated pad.
    assert len(edges) == 1
    refs_in_edge = {edges[0].a.ref, edges[0].b.ref}
    assert refs_in_edge == {"J1", "R1"}
    assert "SIG" not in sol.coincident_only_nets


def test_threshold_just_below_eps():
    """Two pins at distance ``0.5 * DEGENERATE_EPS_MM`` apart.

    Expected: filtered as degenerate; treated as coincident-only.
    """
    half = DEGENERATE_EPS_MM / 2.0
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", half, 0.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="X", nodes=[("R1", "1"), ("R2", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert sol.edges_per_net == {}
    assert "X" in sol.coincident_only_nets


def test_threshold_just_above_eps():
    """Two pins at distance ``2 * DEGENERATE_EPS_MM`` apart.

    Expected: MST edge present; WireSegment emitted.
    """
    dist = 2.0 * DEGENERATE_EPS_MM
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", dist, 0.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="X", nodes=[("R1", "1"), ("R2", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors)
    assert "X" in sol.edges_per_net
    assert len(sol.edges_per_net["X"]) == 1
    assert "X" not in sol.coincident_only_nets
    segments = emit_wire_segments(sol, body_bboxes=[])
    assert len(segments) >= 1


def test_emit_wire_segments_skips_degenerate():
    """Feed an MST containing a degenerate-distance edge directly.

    Expected: 0 WireSegments returned for that edge. Defends against
    callers that hand-build MstSolution (tests, future template-stitched
    corpus blocks).
    """
    half = DEGENERATE_EPS_MM / 2.0
    a = _anchor("A", "1", 0.0, 0.0)
    b = _anchor("B", "1", half, 0.0)
    edge = TraceEdge(a=a, b=b, net_name="N")
    mst = MstSolution(edges_per_net={"N": [edge]}, skipped_nets=[])
    segs = emit_wire_segments(mst, body_bboxes=[])
    assert segs == []


def test_deterministic_output():
    """Same input → same output across multiple runs."""
    cluster = [
        _anchor("J1", "1", 50.0, 50.0),
        _anchor("J1", "2", 50.0, 50.0),
        _anchor("J1", "3", 50.0, 50.0),
        _anchor("J1", "4", 50.0, 50.0),
    ]
    sep = _anchor("R1", "1", 80.0, 50.0)
    anchors = _build_anchors(*cluster, sep)
    parts = [
        PartSpec(ref="J1", value="USB-C", footprint="USB_C"),
        PartSpec(ref="R1", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(name="SIG", nodes=[
        ("J1", "1"), ("J1", "2"), ("J1", "3"), ("J1", "4"), ("R1", "1"),
    ])]
    runs = []
    for _ in range(3):
        sol = solve_mst_pairs(parts, nets, anchors)
        segments = emit_wire_segments(sol, body_bboxes=[])
        decisions = decide_labels(
            nets, sol, segments,
            cross_sheet_nets=set(),
            pin_anchors=anchors,
            obstacle_bboxes=[],
        )
        edge_tuples = tuple(
            (e.a.ref, e.a.pin_number, e.b.ref, e.b.pin_number, e.net_name)
            for nm in sorted(sol.edges_per_net)
            for e in sol.edges_per_net[nm]
        )
        decision_tuples = tuple(
            (d.net_name, d.policy, d.anchor, d.direction) for d in decisions
        )
        runs.append((
            edge_tuples,
            tuple(sol.coincident_only_nets),
            decision_tuples,
        ))
    assert runs[0] == runs[1] == runs[2]


# ----------------------------------------------------------------
# Solver-off byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solar_charger benchmark — wire_dangling drops
# ----------------------------------------------------------------


SOLAR_CHARGER_DIR = (
    Path(__file__).parent.parent.parent / "solar_charger"
)
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display":
        SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd":
        SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}

_KICAD_CLI_FALLBACK = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"


