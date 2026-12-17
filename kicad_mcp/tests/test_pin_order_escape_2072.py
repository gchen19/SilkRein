"""SR-2072 — the SR-1917 pin-order seating leaves the hub an escape ring.

SR-1917 seats every interior part at the free slot nearest the pads it attaches
to. Round a fine-pitch hub that is a ring of bypass caps hard against the pad
rows: on rp2040_min the nearest copper sat 1.65 mm from U1's pads on all four
sides. Routed on its own outline that board left 6 nets open where the shelf
pack left 2; with the ring opened by hand to 3.15 mm — hub, connectors and
outline unmoved — it left 0.

The seating can now keep other parts' COPPER out of a band outside the hub's
pad rows. On a board's own outline the band is derived (the depth the hub's
longest pin row needs to fan out to one via per pin) and the routed board
leaves 2. Against a requested outline it is off unless asked for: at 64 x 36
it bought nothing over seven gaps, so nothing moves there.

The gaps asserted here are measured by the test itself, pad rectangle to pad
rectangle, so they do not lean on the module under test. The routed numbers
are in the PR; no test here routes.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import pin_order as po
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_RP2040 = Path(__file__).resolve().parent / "fixtures" / "placement_1899" / "rp2040_min.json"
_QFN56 = "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical"

# jlcpcb_2layer: clearance 0.15, via 0.60. U1's rows are 14 pins at 0.4 mm:
# 14 x (0.75 - 0.4) / 2 to fan out, + 0.6 + 2 x 0.15 for the via line.
_RP2040_GAP = 3.35
# What SR-1917 left: every ring part 1.65 mm from the pad rows — 1.15 mm since
# SR-2828, which stopped sizing the stock QFN-56 and 0603s by their drawn courtyard
# PLUS another 0.275 mm a side.
_UNRINGED_GAP = 1.15


def _rp2040(size=None, prefs=None):
    spec = json.loads(_RP2040.read_text())
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    if prefs is not None:
        spec["placement_prefs"] = prefs
    return parse_spec(spec)


def _copper(part, placement):
    """World box round every pad of ``part``."""
    x, y = placement.positions[part.ref]
    rot = placement.rotations[part.ref]
    rects = []
    for _num, (px, py), (pw, ph) in geom.catalog_entry(part)["pads"]:
        dx, dy = geom._rotate2(px, py, rot)
        rects.append(geom._rect_aabb(x + dx, y + dy, pw, ph, rot))
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def _gaps(circuit, placement, hub="U1"):
    """``{ref: gap}`` — how far each other part's copper box is from the hub's,
    along the axis that separates them (negative: inside it)."""
    by = {p.ref: p for p in circuit.parts}
    h = _copper(by[hub], placement)
    out = {}
    for p in circuit.parts:
        if p.ref == hub:
            continue
        b = _copper(p, placement)
        out[p.ref] = max(b[0] - h[2], h[0] - b[2], b[1] - h[3], h[1] - b[3])
    return out


def _legal(placement):
    s = placement.score
    assert not s.courtyard_overlaps and not s.off_board_parts and not s.constraint_violations


# --- the ring's size ----------------------------------------------------------

def test_the_gap_is_the_depth_the_longest_pin_row_needs_to_fan_out():
    circuit = _rp2040()
    hub = {p.ref: p for p in circuit.parts}["U1"]
    assert po.fanout_rules(circuit) == (0.15, 0.6)
    n, pitch = po._pin_row(hub)
    assert n == 14 and pitch == pytest.approx(0.4)
    assert po.escape_gap_mm(hub, 0.15, 0.6) == pytest.approx(_RP2040_GAP)
    # a via the row can take one per pin as it stands: only the via line
    assert po.escape_gap_mm(hub, 0.1, 0.3) == pytest.approx(0.3 + 0.2)
    # a larger via fans wider, so deeper
    assert po.escape_gap_mm(hub, 0.2, 0.8) == pytest.approx(14 * 0.6 / 2 + 0.8 + 0.4)


def test_a_coarse_pitch_hub_needs_only_the_via_line():
    circuit = parse_spec({"board": {"layers": 2}, "nets": [], "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm"}]})
    hub = circuit.parts[0]
    assert po._pin_row(hub) == (8, pytest.approx(1.27))
    assert po.escape_gap_mm(hub, 0.15, 0.6) == pytest.approx(0.6 + 0.3)


def test_a_spec_with_no_board_uses_the_generic_rule():
    class _Bare:
        board = None
    assert po.fanout_rules(_Bare()) == (0.15, 0.6)


# --- the ring is kept on the board's own outline -----------------------------------

def test_no_copper_sits_inside_the_hubs_escape_ring_on_a_free_outline():
    circuit = _rp2040()
    placement = place_board(circuit, config=BoardPlacerConfig(pin_order="always"))
    rep = placement.report["pin_order"]
    assert rep["escape_mm"] == pytest.approx(_RP2040_GAP)
    assert rep["escape_wanted_mm"] == rep["escape_mm"] and rep["escape_yielded"] == []
    gaps = _gaps(circuit, placement)
    near = {r: round(g, 3) for r, g in gaps.items() if g < _RP2040_GAP - 1e-6}
    assert not near, near
    # ... and the ring is not thrown wide: the bypass caps are still AT the hub,
    # on the first grid slots outside it
    assert sum(1 for g in gaps.values() if g <= _RP2040_GAP + 0.5) >= 6
    _legal(placement)


@pytest.mark.parametrize("size", [None, (64, 36)])
def test_a_zero_gap_is_the_1917_seating(size):
    """``pin_order_escape_mm=0`` is the seating as SR-1917 shipped it — the ring
    of parts 1.65 mm off the pad rows that this issue is about (1.15 mm since
    SR-2828)."""
    circuit = _rp2040(size)
    placement = place_board(circuit, config=BoardPlacerConfig(
        pin_order="always", pin_order_escape_mm=0))
    assert placement.report["pin_order"]["escape_mm"] == 0.0
    gaps = _gaps(circuit, placement)
    assert min(gaps.values()) == pytest.approx(_UNRINGED_GAP, abs=1e-6)
    assert sum(1 for g in gaps.values() if g < 2.0) >= 7
    _legal(placement)


def test_the_ring_does_not_grow_a_free_outline():
    circuit = _rp2040()
    cfg = {"pin_order": "always"}
    ringed = place_board(circuit, config=BoardPlacerConfig(**cfg))
    bare = place_board(circuit, config=BoardPlacerConfig(**cfg, pin_order_escape_mm=0))
    assert ringed.outline_bbox == bare.outline_bbox


# --- a requested outline: off unless asked for ---------------------------------------

def test_a_requested_outline_gets_no_ring_by_default():
    """Measured at 64 x 36: gaps of 0 to 4.5 mm routed 4, 4, 4, 7, 3, 4, 3 open.
    The default there is the SR-1917 seating, part for part."""
    circuit = _rp2040((64, 36))
    default = place_board(circuit)
    rep = default.report["pin_order"]
    assert rep["escape_mm"] == 0.0 and rep["escape_wanted_mm"] == 0.0
    bare = place_board(circuit, config=BoardPlacerConfig(pin_order_escape_mm=0))
    assert default.positions == bare.positions and default.rotations == bare.rotations
    assert min(_gaps(circuit, default).values()) == pytest.approx(_UNRINGED_GAP, abs=1e-6)


def test_an_asked_for_reseat_stays_out_of_the_ring():
    """#221: a ringed hub's caps are far by construction (3.35 mm ring, 3 mm
    bound), so ``reseat_decouplers`` used to move them back in, 0.65 mm from the
    pad rows. It now leaves them outside the ring and says the ring is why; a
    cap of another IC still moves."""
    circuit = _rp2040(prefs={"reseat_decouplers": True})
    placement = place_board(circuit, config=BoardPlacerConfig(pin_order="always"))
    assert placement.report["pin_order"]["escape_mm"] == pytest.approx(_RP2040_GAP)
    done = placement.report["decoupler_reseat"]
    gaps = _gaps(circuit, placement)
    near = {r: round(g, 3) for r, g in gaps.items() if g < _RP2040_GAP - 1e-6}
    assert not near, near
    ringed = {r: row for r, row in done["blocked"].items() if row["to"].startswith("U1.")}
    assert ringed and all("U1's escape ring" in row["reason"] for row in ringed.values())
    assert not any(row["to"].startswith("U1.") for row in done["reseated"].values())
    assert done["reseated"]                       # a cap that decouples another IC
    _legal(placement)


@pytest.mark.parametrize("size", [None, (64, 36)])
def test_an_explicit_gap_is_honoured_on_either_outline(size):
    circuit = _rp2040(size)
    placement = place_board(circuit, config=BoardPlacerConfig(
        pin_order="always", pin_order_escape_mm=3.0))
    rep = placement.report["pin_order"]
    assert rep["escape_mm"] == 3.0 and rep["escape_yielded"] == []
    assert min(_gaps(circuit, placement).values()) >= 3.0 - 1e-6
    _legal(placement)


# --- a requested outline outranks a ring that was asked for ---------------------------

def test_a_part_with_no_room_outside_the_ring_is_seated_inside_it():
    """A ring too wide for 64 x 36: the parts that cannot clear it inside the
    outline sit inside the ring, on the board, and are named. (8 mm until
    SR-2828; with envelopes no longer 0.275 mm a side too wide, 8 mm is the
    give-up case below and 11 mm is the first that yields a part.)"""
    circuit = _rp2040((64, 36))
    placement = place_board(circuit, config=BoardPlacerConfig(pin_order_escape_mm=11.0))
    rep = placement.report["pin_order"]
    assert rep["escape_mm"] == 11.0 and rep["escape_yielded"], rep
    gaps = _gaps(circuit, placement)
    assert all(gaps[r] < 11.0 for r in rep["escape_yielded"])
    _legal(placement)


def test_a_ring_that_costs_a_part_its_place_on_the_board_is_given_up():
    """At 8 mm on 64 x 36 (5 mm until SR-2828) one part finds no slot inside the
    outline at all (the ring pushed the earlier ones into its room). The
    seating is redone without the ring and is the SR-1917 one exactly."""
    circuit = _rp2040((64, 36))
    placement = place_board(circuit, config=BoardPlacerConfig(pin_order_escape_mm=8.0))
    rep = placement.report["pin_order"]
    assert rep["escape_wanted_mm"] == 8.0 and rep["escape_mm"] == 0.0
    bare = place_board(circuit, config=BoardPlacerConfig(pin_order_escape_mm=0))
    assert placement.positions == bare.positions and placement.rotations == bare.rotations
    _legal(placement)


# --- nothing else moves ---------------------------------------------------------

def test_the_lever_is_still_off_on_a_free_outline_by_default():
    circuit = _rp2040()
    default = place_board(circuit)
    assert "pin_order" not in default.report
    off = place_board(circuit, config=BoardPlacerConfig(pin_order="off"))
    assert default.positions == off.positions and default.rotations == off.rotations


@pytest.mark.parametrize("size", [None, (64, 36)])
def test_the_hub_and_the_connectors_do_not_move_for_the_ring(size):
    """The ring changes where the satellites sit, not the arrangement SR-1917
    chose: same hub pose, same connector edges, order and flips."""
    circuit = _rp2040(size)
    ringed = place_board(circuit, config=BoardPlacerConfig(
        pin_order="always", pin_order_escape_mm=3.35))
    bare = place_board(circuit, config=BoardPlacerConfig(
        pin_order="always", pin_order_escape_mm=0))
    for ref in ("U1", "J1", "J2", "J3", "J4"):
        assert ringed.positions[ref] == bare.positions[ref], ref
        assert ringed.rotations[ref] == bare.rotations[ref], ref
    for key in ("hub_rotation_deg", "strip_order", "flipped", "skeleton_crossings"):
        assert ringed.report["pin_order"][key] == bare.report["pin_order"][key], key


def test_a_slot_keeps_a_parts_copper_out_of_the_ring():
    """``_slot`` directly: the nearest free slot to the aim is skipped while
    the part's copper box would reach into the ring."""
    pads = [(0.0, 0.0, 1.0, [(0.0, 0.0)], "N")]
    box = ((0.0, 0.0), (0.5, 0.5))
    free = po._slot(pads, box, (0.0, 0.0), 0.5, None, 20.0, [])
    assert (free[3], free[2]) == (0, 0)
    ring = (-2.0, -2.0, 2.0, 2.0)
    copper = (-0.4, -0.2, 0.4, 0.2)
    kept = po._slot(pads, box, (0.0, 0.0), 0.5, None, 20.0, [], (ring, copper))
    x, y = kept[3] * 0.5, kept[2] * 0.5
    assert max(abs(x) - 0.4, abs(y) - 0.2) >= 2.0 - 1e-9
    # the cheapest such slot: straight out along the copper's short side
    assert (x, abs(y)) == (0.0, 2.5)
