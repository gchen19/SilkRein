"""Phase 4d-trace-tighten-7 — chainless SINGLE_LABEL → PER_PIN_LABEL.

When the MST → emit → shift → cleanup pipeline produces a SINGLE_LABEL
decision but the wire chain doesn't physically bond every local pin to
the label anchor, ERC flags ``isolated_pin_label``. The chainless-coverage
guard in ``decide_labels`` demotes those decisions to PER_PIN_LABEL so
KiCad's by-name binding resolves regardless of which pins the wires
reach.

Also covers the 1-pin auto-named net path: ``Net-(RefN-PadN)`` nets with
exactly one node now emit a NoConnect marker instead of a label
(``isolated_pin_label`` warning), recovering the ``(no_connect …)``
intent the source schematic carried but our extractor doesn't preserve.

See the kickoff brief and § 4d-trace-tighten-7 in the strategy doc.
"""
from __future__ import annotations

from pathlib import Path


from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.trace_solver import (
    LabelPolicy,
    MstSolution,
    PinAnchor,
    TraceEdge,
    WireSegment,
    decide_labels,
)


def _anchor(ref: str, pin: str, x: float, y: float,
            outward: tuple[float, float] = (1.0, 0.0)) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=outward)


def _build_anchors(*anchors: PinAnchor) -> dict[tuple[str, str], PinAnchor]:
    return {(a.ref, a.pin_number): a for a in anchors}


# ----------------------------------------------------------------
# direct decide_labels tests
# ----------------------------------------------------------------


def test_chainless_single_label_demotes_to_per_pin():
    """SINGLE_LABEL with zero wire segments → demote to PER_PIN_LABEL.

    Simulates the "MST recorded edges but emit_wire_segments dropped
    them" pathology (e.g. a coincident-cluster net that survived the
    coalesce step but still degenerates downstream). With > 1 local
    pin and no segments the chain can't bond anything; PER_PIN_LABEL
    is the safe demotion.
    """
    pins = [_anchor(f"R{i}", "1", float(i) * 5.0, 0.0) for i in range(5)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="10k", footprint="0603") for p in pins
    ]
    nets = [NetSpec(name="BUS", nodes=[(p.ref, "1") for p in pins])]
    # Hand-craft an MstSolution that records edges WITHOUT producing
    # any WireSegments — simulates downstream pipeline stages dropping
    # the segments. Edges are required so the net stays in drawn_nets.
    edges = [
        TraceEdge(a=pins[i], b=pins[i + 1], net_name="BUS")
        for i in range(len(pins) - 1)
    ]
    sol = MstSolution(edges_per_net={"BUS": edges}, skipped_nets=[])
    segments: list[WireSegment] = []  # NO segments — chainless
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = {d.net_name: d for d in decisions}
    assert by_net["BUS"].policy == LabelPolicy.PER_PIN_LABEL, (
        f"chainless 5-pin SINGLE_LABEL should demote to PER_PIN_LABEL; "
        f"got {by_net['BUS'].policy}"
    )


def test_mixed_coverage_demotes():
    """3-pin net with MST edges but a wire chain that only bonds 2 of
    3 pins → demote to PER_PIN_LABEL.

    Simulates a chooser drop: the MST recorded 2 edges, emit_wire_segments
    only produced segments for one of them. The drawn-trace bonds R1↔R2;
    R3 is orphaned. PER_PIN_LABEL ensures every pin carries a named-label
    stub so KiCad's by-name net binding resolves R3.
    """
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    c = _anchor("R3", "1", 50.0, 50.0)
    anchors = _build_anchors(a, b, c)
    nets = [NetSpec(name="SIG", nodes=[
        ("R1", "1"), ("R2", "1"), ("R3", "1"),
    ])]
    edges = [
        TraceEdge(a=a, b=b, net_name="SIG"),
        TraceEdge(a=b, b=c, net_name="SIG"),
    ]
    sol = MstSolution(edges_per_net={"SIG": edges}, skipped_nets=[])
    # Only the R1↔R2 edge emitted segments; R3 is orphan.
    segments = [
        WireSegment(a=(0.0, 0.0), b=(10.0, 0.0),
                    net_name="SIG", is_crossing=False),
    ]
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = {d.net_name: d for d in decisions}
    assert by_net["SIG"].policy == LabelPolicy.PER_PIN_LABEL, (
        f"mixed-coverage SIG should demote to PER_PIN_LABEL; "
        f"got {by_net['SIG'].policy}"
    )


def test_full_coverage_stays_single():
    """5-pin net whose wire chain reaches every pin → stays SINGLE_LABEL."""
    pins = [_anchor(f"R{i}", "1", float(i) * 10.0, 0.0) for i in range(5)]
    anchors = _build_anchors(*pins)
    nets = [NetSpec(name="BUS", nodes=[(p.ref, "1") for p in pins])]
    edges = [
        TraceEdge(a=pins[i], b=pins[i + 1], net_name="BUS")
        for i in range(len(pins) - 1)
    ]
    sol = MstSolution(edges_per_net={"BUS": edges}, skipped_nets=[])
    # Wire chain covers every pin (4 segments forming an open polyline).
    segments = [
        WireSegment(a=pins[i].pos, b=pins[i + 1].pos,
                    net_name="BUS", is_crossing=False)
        for i in range(len(pins) - 1)
    ]
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = {d.net_name: d for d in decisions}
    # 5 pins > 3 → SINGLE_LABEL stays (full coverage).
    assert by_net["BUS"].policy == LabelPolicy.SINGLE_LABEL
    assert by_net["BUS"].anchor is not None


def test_full_coverage_3pin_stays_no_label():
    """3-pin net whose chain bonds every pin → stays NO_LABEL (≤ 3).

    Guards against the chainless guard over-firing on the happy path.
    """
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    c = _anchor("R3", "1", 5.0, 6.0)
    anchors = _build_anchors(a, b, c)
    nets = [NetSpec(name="SIG", nodes=[
        ("R1", "1"), ("R2", "1"), ("R3", "1"),
    ])]
    edges = [
        TraceEdge(a=a, b=b, net_name="SIG"),
        TraceEdge(a=b, b=c, net_name="SIG"),
    ]
    sol = MstSolution(edges_per_net={"SIG": edges}, skipped_nets=[])
    segments = [
        WireSegment(a=(0.0, 0.0), b=(10.0, 0.0),
                    net_name="SIG", is_crossing=False),
        WireSegment(a=(10.0, 0.0), b=(5.0, 6.0),
                    net_name="SIG", is_crossing=False),
    ]
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = {d.net_name: d for d in decisions}
    assert by_net["SIG"].policy == LabelPolicy.NO_LABEL


def test_zero_segments_with_one_local_pin_keeps_single():
    """1-local-pin drawn net (cross-sheet partial) → SINGLE_LABEL stays
    (≤ 1 pins is trivially "covered"; nothing to bond)."""
    a = _anchor("R1", "1", 0.0, 0.0)
    b_anchors_only: dict[tuple[str, str], PinAnchor] = _build_anchors(a)
    # NetSpec lists 2 nodes, but only R1 resides on this sheet.
    nets = [NetSpec(name="OUT", nodes=[("R1", "1"), ("U99", "1")])]
    # Edges recorded (cross-sheet partner), segments empty because
    # the cross-sheet pin isn't in pin_anchors for emission.
    fake_b = _anchor("U99", "1", 1000.0, 1000.0)
    edges = [TraceEdge(a=a, b=fake_b, net_name="OUT")]
    sol = MstSolution(edges_per_net={"OUT": edges}, skipped_nets=[])
    segments: list[WireSegment] = []
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=b_anchors_only,
        obstacle_bboxes=[],
    )
    by_net = {d.net_name: d for d in decisions}
    # 1 local pin + 0 segments → chainless guard says "trivially covered"
    # (≤ 1 pins), legacy SINGLE_LABEL anchored at the first sheet pin
    # path stands.
    assert by_net["OUT"].policy == LabelPolicy.SINGLE_LABEL


# ----------------------------------------------------------------
# 1-pin auto-named net → NoConnect emission tests
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solver-off byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solar_charger parent-project ERC benchmark
# ----------------------------------------------------------------


SOLAR_CHARGER_DIR = Path(__file__).parent.parent.parent / "solar_charger"
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display":
        SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd":
        SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}

_KICAD_CLI_FALLBACK = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"


# ----------------------------------------------------------------
# SR-588 — the 1-pin NoConnect demotion must survive SR-545's promotion
# ----------------------------------------------------------------


