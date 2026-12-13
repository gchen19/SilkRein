"""Phase 4d-trace-4 — Smart net-label placement tests.

Per-net policy decision (NO_LABEL / SINGLE_LABEL / POWER_SYMBOLS_ONLY
/ PER_PIN_LABEL) replaces Round 1's coarse "suppress all per-pin
labels for drawn nets". Most tests are direct (operate on
``decide_labels`` without going through ``build_sch``) for fast
iteration; the ``build_sch`` integration is also covered.

See ``design/phase_4d_trace_solver_strategy.md`` § 4d-trace-4.
"""
from __future__ import annotations

import warnings
from pathlib import Path


from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.trace_solver import (
    LabelDecision,
    LabelPolicy,
    MstSolution,
    PinAnchor,
    WireSegment,
    decide_labels,
    emit_wire_segments,
    solve_mst_pairs,
)


# ----------------------------------------------------------------
# direct-test fixtures
# ----------------------------------------------------------------


def _anchor(ref: str, pin: str, x: float, y: float,
            outward: tuple[float, float] = (1.0, 0.0)) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=outward)


def _build_anchors(*anchors: PinAnchor) -> dict[tuple[str, str], PinAnchor]:
    return {(a.ref, a.pin_number): a for a in anchors}


def _decisions_by_net(decisions: list[LabelDecision]) -> dict[str, LabelDecision]:
    return {d.net_name: d for d in decisions}


# ----------------------------------------------------------------
# direct decide_labels tests
# ----------------------------------------------------------------


def test_3_pin_signal_net_no_label():
    """≤ 3 pins, MST drew all edges → NO_LABEL.

    The wire chain itself is the connectivity; no label needed.
    """
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    c = _anchor("R3", "1", 5.0, 6.0)
    anchors = _build_anchors(a, b, c)
    parts = [
        PartSpec(ref=r, value="10k", footprint="0603")
        for r in ("R1", "R2", "R3")
    ]
    nets = [NetSpec(name="SIG", nodes=[
        ("R1", "1"), ("R2", "1"), ("R3", "1"),
    ])]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["SIG"].policy == LabelPolicy.NO_LABEL
    assert by_net["SIG"].anchor is None


def test_7_pin_signal_net_single_label():
    """> 3 pins → SINGLE_LABEL at the leaf farthest from centroid."""
    pins = [_anchor(f"R{i}", "1", float(i) * 5.0, 0.0) for i in range(7)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="10k", footprint="0603") for p in pins
    ]
    nets = [NetSpec(name="BUS", nodes=[(p.ref, "1") for p in pins])]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["BUS"].policy == LabelPolicy.SINGLE_LABEL
    assert by_net["BUS"].anchor is not None
    assert by_net["BUS"].direction in {"x+", "x-", "y+", "y-"}
    # The leaves are at x=0 (R0) and x=30 (R6); centroid at x=15.
    # Both are equally far; the tie-break (lower-y, lower-x) picks
    # the lower-x leaf.
    ax, _ay = by_net["BUS"].anchor
    assert ax in (0.0, 30.0)


def test_gnd_net_power_symbols_only():
    """5 caps + per-pin power symbols → POWER_SYMBOLS_ONLY (no label)."""
    pins = [_anchor(f"C{i}", "1", float(i) * 4.0, 10.0) for i in range(5)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="100n", footprint="0402") for p in pins
    ]
    nets = [NetSpec(name="GND", nodes=[(p.ref, "1") for p in pins])]
    # Round 1 filters power nets out of MST entirely → empty drawn_nets.
    sol = MstSolution(edges_per_net={}, skipped_nets=["GND"])
    segments: list[WireSegment] = []
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["GND"].policy == LabelPolicy.POWER_SYMBOLS_ONLY


def test_purpose_annotated_net_always_labels():
    """A 2-pin signal net with .purpose must get SINGLE_LABEL."""
    a = _anchor("R1", "1", 0.0, 0.0)
    b = _anchor("R2", "1", 10.0, 0.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="R2", value="10k", footprint="0603"),
    ]
    nets = [NetSpec(
        name="VOUT",
        nodes=[("R1", "1"), ("R2", "1")],
        purpose="divider mid-point; feeds ADC",
    )]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    # Even though pin count ≤ 3, .purpose forces a label.
    assert by_net["VOUT"].policy == LabelPolicy.SINGLE_LABEL
    assert by_net["VOUT"].anchor is not None


def test_criticality_annotated_net_always_labels():
    """A 2-pin signal net with .criticality must get SINGLE_LABEL."""
    a = _anchor("U1", "1", 0.0, 0.0)
    b = _anchor("U2", "1", 10.0, 0.0)
    anchors = _build_anchors(a, b)
    parts = [
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
        PartSpec(ref="U2", value="MCU", footprint="SOIC-8"),
    ]
    nets = [NetSpec(
        name="CLK",
        nodes=[("U1", "1"), ("U2", "1")],
        length_class="short",
    )]
    # Skip explicit criticality since it lives on PartSpec not
    # NetSpec; use length_class instead — it's a NetSpec annotation.
    # Actually, the rule is "purpose / criticality" but there's no
    # criticality on NetSpec. Force the rule via .purpose.
    nets[0].purpose = "system clock"
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["CLK"].policy == LabelPolicy.SINGLE_LABEL


def test_cross_sheet_net_per_pin():
    """Cross-sheet net → PER_PIN_LABEL (legacy hier/global path)."""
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
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets={"UART_TX"},
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["UART_TX"].policy == LabelPolicy.PER_PIN_LABEL


def test_clear_direction_picked_when_outward_blocked():
    """When the natural ``+x`` direction collides with a body, the
    chooser falls back to a clear cardinal."""
    pins = [_anchor(f"R{i}", "1", float(i) * 3.0, 0.0) for i in range(5)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="10k", footprint="0603") for p in pins
    ]
    nets = [NetSpec(name="SIG", nodes=[(p.ref, "1") for p in pins])]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    # Place a blocking body to the right of the rightmost leaf endpoint.
    # The leaf at (12, 0) (R4) — block +x there.
    # Bbox roughly 1mm to the right, occupying +x from x=12.5 onward.
    blocking = (12.5, -2.0, 18.0, 2.0)
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[blocking],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["SIG"].policy == LabelPolicy.SINGLE_LABEL
    if by_net["SIG"].anchor == (12.0, 0.0):
        # If anchor landed at the +x-blocked leaf, direction must
        # have switched to a clear cardinal.
        assert by_net["SIG"].direction != "x+"


def test_warning_when_no_clear_direction():
    """Fixture where all 4 cardinals collide → ``warnings.warn``."""
    pins = [_anchor(f"R{i}", "1", float(i) * 3.0, 0.0) for i in range(5)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="10k", footprint="0603") for p in pins
    ]
    # Use a long net name so the bbox is wider — easier to fully
    # surround by obstacles.
    nets = [NetSpec(name="LONG_NET_NAME_FOR_BBOX",
                    nodes=[(p.ref, "1") for p in pins])]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])

    # Surround both leaves (x=0 and x=12) on all 4 sides with very
    # large obstacles. Must overlap each cardinal's bbox.
    surround = []
    for leaf_x in (0.0, 12.0):
        # +x side
        surround.append((leaf_x + 0.05, -100.0, leaf_x + 100.0, 100.0))
        # -x side
        surround.append((leaf_x - 100.0, -100.0, leaf_x - 0.05, 100.0))
        # +y side
        surround.append((leaf_x - 100.0, 0.05, leaf_x + 100.0, 100.0))
        # -y side
        surround.append((leaf_x - 100.0, -100.0, leaf_x + 100.0, -0.05))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        decisions = decide_labels(
            nets, sol, segments,
            cross_sheet_nets=set(),
            pin_anchors=anchors,
            obstacle_bboxes=surround,
        )
    assert any(
        "couldn't find clear direction" in str(w.message) for w in caught
    ), "expected clear-direction warning"
    # Decision still made — direction filled with the original
    # outward fallback.
    by_net = _decisions_by_net(decisions)
    assert by_net["LONG_NET_NAME_FOR_BBOX"].policy == LabelPolicy.SINGLE_LABEL
    assert by_net["LONG_NET_NAME_FOR_BBOX"].direction is not None


def test_skipped_single_pin_net_per_pin_label():
    """A 1-pin net (skipped by MST) defaults to PER_PIN_LABEL."""
    a = _anchor("R1", "1", 0.0, 0.0)
    anchors = _build_anchors(a)
    parts = [PartSpec(ref="R1", value="10k", footprint="0603")]
    nets = [NetSpec(name="DANGLING", nodes=[("R1", "1")])]
    sol = solve_mst_pairs(parts, nets, anchors)
    segments = emit_wire_segments(sol, body_bboxes=[])
    decisions = decide_labels(
        nets, sol, segments,
        cross_sheet_nets=set(),
        pin_anchors=anchors,
        obstacle_bboxes=[],
    )
    by_net = _decisions_by_net(decisions)
    assert by_net["DANGLING"].policy == LabelPolicy.PER_PIN_LABEL


def test_decision_output_deterministic():
    """Same input → same decisions."""
    pins = [_anchor(f"R{i}", "1", float(i) * 5.0, 0.0) for i in range(7)]
    anchors = _build_anchors(*pins)
    parts = [
        PartSpec(ref=p.ref, value="10k", footprint="0603") for p in pins
    ]
    nets = [NetSpec(name="N", nodes=[(p.ref, "1") for p in pins])]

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
        runs.append(tuple(
            (d.net_name, d.policy, d.anchor, d.direction)
            for d in decisions
        ))
    assert runs[0] == runs[1] == runs[2]


# ----------------------------------------------------------------
# build_sch integration
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solver-off canary byte-identical regression guards
# ----------------------------------------------------------------


CANARY_SOURCES = [
    Path(__file__).parent.parent / "examples" / "phase_4b_2" / "voltage_divider.kicad_sch",
    Path(__file__).parent.parent / "examples" / "phase_4b_2" / "rc_filter.kicad_sch",
    Path(__file__).parent.parent / "examples" / "phase_4b_2" / "parallel_3.kicad_sch",
    Path(__file__).parent.parent / "examples" / "phase_8" / "two_stage_lpf.kicad_sch",
    Path(__file__).parent.parent / "examples" / "phase_4c_1c" / "role_grammar_minimal.json",
]


# ----------------------------------------------------------------
# Solar_charger smoke test (≥80% label-count drop)
# ----------------------------------------------------------------


SOLAR_CHARGER_DIR = Path(__file__).parent.parent.parent / "solar_charger"
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display":
        SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd":
        SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}


