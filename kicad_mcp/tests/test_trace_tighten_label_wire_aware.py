"""Phase 4d-trace-tighten-12 B3-reframed — wire-aware label_clear_endpoint.

The legacy label-fallback emission path (`sch_writer._label_clear_endpoint`)
previously only dodged body bboxes + text obstacles when picking a stub
endpoint for per-pin labels. The 13 visible wire-crossings observed on
solar_charger after tighten-11 all involve at least one label-fallback
stub from a FAILED drawn-trace net — those stubs were emitted blind to
the already-emitted trace-solver wires.

This slice extends `_label_clear_endpoint` to accept the trace-solver's
`solver_segments` and treat them as obstacles for the +X extension loop,
so a label-fallback stub will extend past a perpendicular wire on a
different net rather than crossing it.

See ``design/_archive/phase_4d_trace_tighten_12_B3_subkickoff.md``.

Geometric note: ``_perpendicular_crosses`` treats endpoint-touching
crossings as non-crossings (legitimate T-junctions). The +X extension
loop steps by ``PLACEMENT_GRID`` (2.54 mm), and stubs by construction
land on grid-aligned x values (since pins are placed on the placement
grid and ``PIN_STUB_LENGTH`` = 5.08 mm = 2*PLACEMENT_GRID). So when a
solver wire at a grid-aligned x sits one extension step BEYOND the
default stub end, the predicate clears AT that step — the wire's x
hits the new endpoint exactly, which is endpoint contact, not interior
crossing. This is the primary dodge mechanism on solar_charger.
"""
from __future__ import annotations



from kicad_mcp.authoring.sch_writer import (
    _label_clear_endpoint,
    _pick_detour_x,
    _segment_crosses_other_net,
)
from kicad_mcp.authoring.sch.constants import (
    PIN_STUB_LENGTH, PLACEMENT_GRID, WIRE_GRID,
)
from kicad_mcp.authoring.sch.geometry import snap as _snap
from kicad_mcp.authoring.trace_solver import WireSegment


# ----------------------------------------------------------------
# Direct _label_clear_endpoint unit tests
# ----------------------------------------------------------------


def test_label_clear_endpoint_no_existing_wires_matches_legacy():
    """When ``existing_wires`` is omitted (or None or empty), the
    function behaves identically to its pre-tighten-12 form on a
    fixture with body+text obstacles but no wires.
    """
    pin = (100.0, 50.0)
    body_bbox = (101.0, 49.0, 110.0, 51.0)  # body to the right of pin
    end_no_kwarg = _label_clear_endpoint(pin, "LABEL", [body_bbox])
    end_explicit_none = _label_clear_endpoint(
        pin, "LABEL", [body_bbox], existing_wires=None,
    )
    end_empty_list = _label_clear_endpoint(
        pin, "LABEL", [body_bbox], existing_wires=[],
    )
    assert end_no_kwarg == end_explicit_none == end_empty_list


def test_label_clear_endpoint_dodges_perpendicular_wire_via_shortened():
    """A vertical wire on a DIFFERENT net sits at x = 102.54 mm,
    which is INTERIOR to the default stub (100 → 105.08). +X
    extension can't help because every extended stub keeps the
    wire interior. The shortened-stub fallback (pin_x + 2.54 mm =
    102.54) lands AT the wire's x — endpoint contact, not interior
    crossing — so the predicate clears and the function returns
    the shortened endpoint.
    """
    pin = (100.0, 50.0)
    # Wire INTERIOR to the default stub at x = pin_x + PLACEMENT_GRID.
    obstacle = WireSegment(
        a=(102.54, 45.0), b=(102.54, 55.0), net_name="OTHER",
    )
    end = _label_clear_endpoint(
        pin, "LABEL", [], existing_wires=[obstacle],
    )
    # Shortened-stub fallback: pin_x + (5.08 - 2.54) = 102.54.
    # Wire at x=102.54 = endpoint contact, not interior crossing.
    # Predicate returns False; shortened endpoint accepted.
    assert end == (102.54, 50.0)


def test_label_clear_endpoint_endpoint_contact_does_not_block():
    """A vertical wire on a DIFFERENT net AT x = default_end_x is
    endpoint contact, not interior crossing. The predicate must
    return False at the default step — no extension fires.
    """
    pin = (100.0, 50.0)
    default_end_x = pin[0] + PIN_STUB_LENGTH  # 105.08
    obstacle = WireSegment(
        a=(default_end_x, 45.0), b=(default_end_x, 55.0),
        net_name="OTHER",
    )
    end = _label_clear_endpoint(
        pin, "LABEL", [], existing_wires=[obstacle],
    )
    # Endpoint contact at the stub tip — not a crossing.
    assert end == (default_end_x, pin[1])


def test_label_clear_endpoint_wire_past_default_no_op():
    """A vertical wire on a different net at x = 110.16 mm sits
    PAST the default stub end (105.08). The default stub doesn't
    cross it (wire is outside the stub's interior), so the function
    returns the default endpoint — extension never fires.
    """
    pin = (100.0, 50.0)
    default_end_x = pin[0] + PIN_STUB_LENGTH  # 105.08
    extended_end_x = default_end_x + 2 * PLACEMENT_GRID  # 110.16
    obstacle = WireSegment(
        a=(extended_end_x, 45.0), b=(extended_end_x, 55.0),
        net_name="OTHER",
    )
    end = _label_clear_endpoint(
        pin, "LABEL", [], existing_wires=[obstacle],
    )
    assert end == (default_end_x, pin[1])


def test_label_clear_endpoint_body_and_wire_combined():
    """Body + wire both present: function picks an endpoint that
    clears BOTH predicate families. Sanity check that the wire
    predicate doesn't mask body-shift logic — body forces
    extension; the chosen endpoint must still avoid the body
    midpoint AND not introduce a wire crossing.
    """
    pin = (100.0, 50.0)
    body_bbox = (103.0, 49.0, 109.0, 51.0)
    obstacle = WireSegment(
        a=(112.7, 45.0), b=(112.7, 55.0), net_name="OTHER",
    )
    end_with_wire = _label_clear_endpoint(
        pin, "LABEL", [body_bbox], existing_wires=[obstacle],
    )
    end_without_wire = _label_clear_endpoint(
        pin, "LABEL", [body_bbox], existing_wires=[],
    )
    # Body straddles default; extension steps walk past body
    # midpoint. Wire at 112.7 sits past the chosen endpoint in
    # both cases (it's endpoint-contact at the k=3 step). Both
    # calls converge to the same endpoint.
    assert end_with_wire == end_without_wire


def test_label_clear_endpoint_same_net_wire_does_not_block():
    """Vertical wire on net "FOO" interior to the +X stub of a
    label ALSO for net "FOO". The same-net wire must NOT count as
    an obstacle — same-net T-junctions are legitimate (a label
    stub bonding to a drawn trace of the same net IS the contract
    the trace solver relies on for cross-sheet bonding).
    """
    pin = (100.0, 50.0)
    # Wire interior to the default stub on the SAME net.
    same_net_wire = WireSegment(
        a=(102.54, 45.0), b=(102.54, 55.0), net_name="FOO",
    )
    end = _label_clear_endpoint(
        pin, "FOO", [], existing_wires=[same_net_wire],
    )
    # Same-net wire skipped — default endpoint returned.
    assert end == (pin[0] + PIN_STUB_LENGTH, pin[1])


def test_label_stub_dodges_earlier_emitted_stub():
    """Phase 4d-trace-tighten-13: confirm the function treats a
    prior-emitted label-stub segment passed via ``existing_wires``
    identically to a solver-segment obstacle.

    The mechanic of tighten-13 is that build_sch maintains a parallel
    ``emitted_label_stub_segments`` list and feeds it (concatenated
    with ``solver_segments``) into every ``_label_clear_endpoint``
    call. The function itself doesn't know the difference — that's
    the design contract.

    Fixture: net A's pin emits a stub at y=50 (horizontal, default
    direction). Then net B's call simulates having seen A's stub:
    we pass a SYNTHETIC vertical "stub" on a different net (B != A)
    that sits interior to B's default endpoint. The function must
    treat it as an obstacle and dodge.

    This proves the call-site mechanic: anything appended to
    ``emitted_label_stub_segments`` becomes visible to subsequent
    ``_label_clear_endpoint`` calls. The shape of the obstacle
    (whether it came from solver_segments or from a prior call) is
    immaterial — same predicate runs on both.
    """
    # First call: net A emits at pin (95.0, 50.0). The resulting
    # stub is horizontal from (95.0, 50.0) → (100.08, 50.0).
    pin_a = (95.0, 50.0)
    end_a = _label_clear_endpoint(
        pin_a, "NET_A", [], existing_wires=[],
    )
    assert end_a == (95.0 + PIN_STUB_LENGTH, 50.0)
    earlier_stub_seg = WireSegment(a=pin_a, b=end_a, net_name="NET_A")

    # Second call: net B emits at pin (100.0, 50.0). Without seeing
    # NET_A's stub, this would default to (105.08, 50.0). NET_A's
    # stub is HORIZONTAL at y=50, parallel to NET_B's stub — so
    # _perpendicular_crosses returns False and the default is
    # accepted. Sanity-check: the function correctly NO-OPs on
    # parallel segments (validates the same-axis label-stub
    # invariant — horizontal stubs alone can't perpendicular-cross
    # each other; the value of tighten-13 is for cases where the
    # prior-emitted stub had a different orientation, e.g. an
    # L-detour or future Z-shape path).
    pin_b = (100.0, 50.0)
    end_b_with_earlier = _label_clear_endpoint(
        pin_b, "NET_B", [], existing_wires=[earlier_stub_seg],
    )
    end_b_without = _label_clear_endpoint(
        pin_b, "NET_B", [], existing_wires=[],
    )
    assert end_b_with_earlier == end_b_without == (
        100.0 + PIN_STUB_LENGTH, 50.0,
    )

    # Third call: simulate a prior call where the upstream pipeline
    # produced a vertical obstacle (e.g. a future Z-shape label
    # stub or a power-symbol L-detour). A vertical wire at
    # x=102.54 on a different net is interior to B's default stub.
    # The shortened-stub fallback (tighten-12) lands at x=102.54
    # which is endpoint-contact, not a crossing — predicate clears.
    vertical_obstacle = WireSegment(
        a=(102.54, 45.0), b=(102.54, 55.0), net_name="NET_C",
    )
    end_b_vertical = _label_clear_endpoint(
        pin_b, "NET_B", [],
        existing_wires=[earlier_stub_seg, vertical_obstacle],
    )
    # NET_A (parallel, ignored) + NET_C (vertical, interior). The
    # combined list resolves via shortened-stub fallback.
    assert end_b_vertical == (102.54, 50.0)


def test_label_clear_endpoint_unsolvable_falls_back_to_default():
    """A dense wall of perpendicular wires on different nets at
    every 0.5 mm from x=101 to x=130 puts at least one wire in
    every candidate stub's interior. The extension loop walks
    the cap and returns the default endpoint silently.
    """
    pin = (100.0, 50.0)
    # Wall of perpendicular wires interior to every +X extension.
    wall: list[WireSegment] = []
    x = 101.0
    while x < 130.0:
        wall.append(WireSegment(
            a=(x, 45.0), b=(x, 55.0), net_name=f"WALL_{x:.1f}",
        ))
        x += 0.5
    end = _label_clear_endpoint(
        pin, "LABEL", [], existing_wires=wall,
    )
    # Silent give-up: default endpoint.
    assert end == (pin[0] + PIN_STUB_LENGTH, pin[1])


# ----------------------------------------------------------------
# Solver-off byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solar_charger end-to-end crossing drop
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Phase 4d-trace-tighten-14 F4 — wire-aware power-symbol L-detour
# ----------------------------------------------------------------


def test_pick_detour_x_legacy_when_no_wires():
    """Empty obstacle list ⇒ legacy value returned. Pins the
    default-off / solver-off byte-identical contract at the helper
    level (``solver_segments == []``).
    """
    pin = (100.0, 50.0)
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    assert _pick_detour_x(
        pin, 70.0, existing_wires=[], own_net_name="GND",
    ) == legacy


def test_pick_detour_x_extends_past_perpendicular_obstacle():
    """A horizontal other-net wire perpendicular-crosses the V-leg
    at ``x=legacy``. Helper extends +X to clear.
    """
    pin = (100.0, 50.0)
    target_y = 70.0
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    obstacle = WireSegment(
        a=(legacy - 2.0, 60.0), b=(legacy + 1.0, 60.0),
        net_name="OTHER",
    )
    got = _pick_detour_x(
        pin, target_y, existing_wires=[obstacle], own_net_name="GND",
    )
    assert got > legacy
    assert got >= legacy  # Safety invariant.


def test_pick_detour_x_same_net_does_not_block():
    """Same-net obstacle on the V-leg corridor: no extension —
    same-net wires are junctions, not crossings.
    """
    pin = (100.0, 50.0)
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    obstacle = WireSegment(
        a=(legacy - 2.0, 60.0), b=(legacy + 1.0, 60.0),
        net_name="GND",
    )
    assert _pick_detour_x(
        pin, 70.0, existing_wires=[obstacle], own_net_name="GND",
    ) == legacy


def test_pick_detour_x_unsolvable_falls_back_to_legacy():
    """Wall obstacle covers every candidate; no improvement ⇒
    legacy returned.
    """
    pin = (100.0, 50.0)
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    obstacle = WireSegment(
        a=(pin[0] - 1.0, 60.0), b=(pin[0] + 50.0, 60.0),
        net_name="WALL",
    )
    assert _pick_detour_x(
        pin, 70.0, existing_wires=[obstacle], own_net_name="GND",
    ) == legacy


def test_pick_detour_x_counts_horizontal_leg_crossings():
    """All three L-detour legs counted: a vertical obstacle far
    enough out would perpendicular-cross only the H-legs; the
    helper must still consider it. Fixture: horizontal obstacle
    crosses legacy V-leg (forces extension); a vertical obstacle
    further out is just past legacy + 2*PLACEMENT_GRID — at step 1
    (legacy + 2.54), V-leg clears the horizontal and H-legs stay
    short of the vertical. First strict improvement wins.
    """
    pin = (100.0, 50.0)
    target_y = 70.0
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    h_obs = WireSegment(
        a=(legacy - 2.0, 60.0), b=(legacy + 1.0, 60.0), net_name="A",
    )
    far_x = legacy + 2 * PLACEMENT_GRID
    v_obs = WireSegment(
        a=(far_x, pin[1] - 5.0), b=(far_x, target_y + 5.0), net_name="B",
    )
    expected = _snap(
        pin[0] + PIN_STUB_LENGTH + 2 * PLACEMENT_GRID, WIRE_GRID,
    )
    assert _pick_detour_x(
        pin, target_y, existing_wires=[h_obs, v_obs], own_net_name="GND",
    ) == expected


def test_segment_crosses_other_net_skips_self_net():
    """``_segment_crosses_other_net`` skips same-net + empty list."""
    h = WireSegment(a=(0.0, 5.0), b=(10.0, 5.0), net_name="X")
    v = ((5.0, 0.0), (5.0, 10.0))
    assert _segment_crosses_other_net(v, [h], own_net_name="Y")
    assert not _segment_crosses_other_net(v, [h], own_net_name="X")
    assert not _segment_crosses_other_net(v, [], own_net_name="Y")


def test_pick_detour_x_forbidden_endpoint_blocks_extension():
    """If EVERY candidate cand_x extension would either land its
    V-leg endpoint on a forbidden cell OR have an H-leg swallow a
    forbidden cell on the pin_y / target_y row, the helper falls
    back to legacy — even though crossing-count alone would prefer
    an extension. This is the safety guard that prevents F4 from
    breaking ERC by extending the H-legs past another net's
    label-stub endpoint.

    Fixture: a horizontal obstacle gives legacy 1 crossing. A
    forbidden cell at (step1_x, pin_y) — i.e., one PLACEMENT_GRID
    past the legacy detour_x on the H-out row — blocks step 1's
    V-leg endpoint AND is interior to every step ≥ 2's H-out.
    Legacy returned despite crossing-count preference for an
    extension.
    """
    pin = (100.0, 50.0)
    target_y = 70.0
    legacy = _snap(pin[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID)
    obstacle = WireSegment(
        a=(legacy - 2.0, 60.0), b=(legacy + 1.0, 60.0),
        net_name="OTHER",
    )
    step1 = _snap(legacy + PLACEMENT_GRID, WIRE_GRID)
    forbidden = {
        (int(round(step1 * 100)), int(round(pin[1] * 100))),
    }
    got = _pick_detour_x(
        pin, target_y, existing_wires=[obstacle], own_net_name="GND",
        forbidden_endpoint_cells=forbidden,
    )
    assert got == legacy


