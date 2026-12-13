"""SR-1943 — "which side of the IC" is measured between BODY centres, by one function.

A footprint's ``(at x y)`` is its origin, and for a DIP, a pin header and most
through-hole parts the origin is pin 1 — a corner of the part. SR-1901 taught the
placement passes that; the side-octant metric (recipe grader, datasheet-intent
scorer, the placer's intent objective, the unreliable-hint guard) still took
the origin for "the IC centre", and was the same formula written out four
times. Also here: the refine's decoupler ``teleport`` sized the cap at its SPEC
rotation instead of the one it has.

Two rules, as in SR-1901:

* an offset footprint is measured from its real body centre, everywhere;
* an origin-centred footprint goes through the SAME arithmetic, bit for bit.
"""
from __future__ import annotations

import math
import random
import warnings
from types import SimpleNamespace as NS

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import intent_objective, placer_anchor_geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import _RelAnchor, _strip_systematic_side_hints
from kicad_mcp.authoring.pcb.intent_objective import (
    IntentPlan,
    intent_cost,
    intent_placement_score,
)
from kicad_mcp.authoring.pcb.placement_board import body_centres
from kicad_mcp.authoring.pcb.placer_constraints import _part_center_half
from kicad_mcp.authoring.pcb.placer_refine import _gen_board_move
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec
from kicad_mcp.authoring.recipes import datasheet_intent, grade_side_fidelity, grader, schema
from kicad_mcp.authoring.recipes.schema import SIDE_OCTANTS, octant_distance, side_octant

ROTS = (0.0, 90.0, 180.0, 270.0)
CENTRED = ("0603", "0805", "SOIC-8", "SOT-23-5", "SOT-223", "QFN-32")
OFFSET = ("DIP-8", "C_Disc_THT", "PinHeader_1x08", "PinHeader_1x20")
# unit offsets, one per octant, in SIDE_OCTANTS order (board frame, y-down)
_DIRS = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))


def _circuit(parts, nets=()):
    try:
        return parse_spec({"parts": list(parts), "nets": list(nets)})
    except Exception as e:  # KiCad footprint libraries not installed
        pytest.skip(f"footprint not resolvable here: {e}")


def _part(footprint: str, ref: str = "X1", **extra):
    return _circuit([{"ref": ref, "value": "x", "footprint": footprint, **extra}]).parts[0]


def _placed(ref, footprint, at, rot=0.0, **extra):
    return {"ref": ref, "value": "x", "footprint": footprint,
            "pcb_at_mm": list(at), "pcb_rotation_deg": rot, **extra}


def _emit(tmp_path, parts, name="b"):
    circuit = _circuit(parts)
    pcb = tmp_path / f"{name}.kicad_pcb"
    build_pcb(circuit, pcb, center_on_page=False)
    return circuit, pcb


# --- one function -------------------------------------------------------------

def test_the_octant_is_one_function():
    assert grader._side_octant is schema.side_octant
    assert intent_objective.side_octant is schema.side_octant
    assert not hasattr(intent_objective, "_side_octant")          # was a copy
    import inspect
    for mod in (intent_objective, placer_anchor_geom, grader, datasheet_intent):
        assert "// 45" not in inspect.getsource(mod), mod.__name__


def test_side_octant_and_distance():
    for name, (dx, dy) in zip(SIDE_OCTANTS, _DIRS, strict=True):
        assert side_octant(dx, dy) == name
    assert octant_distance("N", "N") == 0
    assert octant_distance("N", "NW") == octant_distance("NW", "N") == 1
    assert octant_distance("E", "W") == 4


# --- the body centre ----------------------------------------------------------

@pytest.mark.parametrize("footprint", CENTRED)
@pytest.mark.parametrize("rot", (*ROTS, 30.0))
def test_an_origin_centred_part_has_no_offset_at_all(footprint, rot):
    part = _part(footprint)
    assert geom.body_centre_offset(part, rot_deg=rot) == (0.0, 0.0)
    at = (37.3, 12.9)
    assert geom.body_centre_world(part, at=at, rot_deg=rot) == at


def test_every_part_1901_calls_centred_is_centred_here_too():
    """The SR-1901 acceptance: whatever the placer treats as origin-centred keeps
    its side grades bit for bit — over the whole built-in catalog."""
    checked = 0
    for key in sorted(FOOTPRINT_CATALOG):
        part = NS(footprint=key, rotation_deg=0.0, ref="X1")
        for rot in ROTS:
            if _part_center_half(part, rot)[0] == (0.0, 0.0):
                assert geom.body_centre_offset(part, rot_deg=rot) == (0.0, 0.0), (key, rot)
                checked += 1
    assert checked >= 40


def test_a_pin_1_origin_part_is_centred_on_its_body():
    dip = _part("DIP-8")                       # pins at x = 0 / 7.62, y = 0 … 7.62
    assert geom.body_centre_offset(dip, rot_deg=0.0) == pytest.approx((3.81, 3.81), abs=0.02)
    hdr = _part("PinHeader_1x08")              # pins at y = 0 … 17.78
    assert geom.body_centre_offset(hdr, rot_deg=0.0) == pytest.approx((0.0, 8.89), abs=0.02)
    # it turns with the part (board frame is y-down: +90 deg sends local +y to +x)
    assert geom.body_centre_offset(hdr, rot_deg=90.0) == pytest.approx((8.89, 0.0), abs=0.02)
    assert geom.body_centre_offset(hdr, rot_deg=180.0) == pytest.approx((0.0, -8.89), abs=0.02)


def test_it_is_the_body_not_the_spacing_envelope():
    """The placer's spacing envelope of a through-hole part spans its silk and
    Reference text too, so its centre is ~0.9 mm north of a DIP-8's package.
    The side of a part is not measured from its designator."""
    dip = _part("DIP-8")
    env = _part_center_half(dip, 0.0)[0]
    body = geom.body_centre_offset(dip, rot_deg=0.0)
    assert body[1] - env[1] > 0.5
    pads = geom.pad_world_positions(dip, at=(0.0, 0.0), rot_deg=0.0).values()
    mid = (sum(p[0] for p in pads) / 8, sum(p[1] for p in pads) / 8)
    assert body == pytest.approx(mid, abs=0.02)


def test_the_board_reads_back_the_same_centre_the_placer_computes(tmp_path):
    """The graders read a ``.kicad_pcb``; the placer has the spec. Same point,
    to the last bit — including at an angle that is not a multiple of 90."""
    parts, i = [], 0
    for fp in (*OFFSET, *CENTRED):
        for rot in (*ROTS, 30.0):
            i += 1
            parts.append(_placed(f"X{i}", fp, (20.0 * (i % 8) + 10.3, 25.0 * (i // 8) + 10.7), rot))
    circuit, pcb = _emit(tmp_path, parts)
    on_board = body_centres(pcb)
    assert body_centres(pcb.read_text()) == on_board == body_centres(sexpr.load(pcb))
    for p in circuit.parts:
        want = geom.body_centre_world(p, at=p.pcb_at_mm, rot_deg=p.pcb_rotation_deg)
        assert on_board[p.ref] == want, (p.footprint, p.pcb_rotation_deg)
        if p.footprint in CENTRED:
            assert on_board[p.ref] == p.pcb_at_mm


# --- site 1a: the recipe grader -----------------------------------------------

def _header_board(tmp_path, rot=0.0):
    """A 1x20 header as the IC, a 0603 4 mm off the middle of its row."""
    hdr_at = (40.0, 40.0)
    hdr = _part("PinHeader_1x20")
    cx, cy = geom.body_centre_world(hdr, at=hdr_at, rot_deg=rot)
    ux, uy = geom._rotate2(1.0, 0.0, rot)      # the header's own "east"
    cap_at = (cx + 4.0 * ux, cy + 4.0 * uy)
    return _emit(tmp_path, [_placed("J1", "PinHeader_1x20", hdr_at, rot),
                            _placed("C1", "0603", cap_at)], f"hdr{int(rot)}")


@pytest.mark.parametrize("rot, want", ((0.0, "E"), (90.0, "N"), (180.0, "W"), (270.0, "S")))
def test_grader_sides_a_part_about_the_headers_middle_not_pin_1(tmp_path, rot, want):
    """origin/main at 0 deg: got "S", credit 0.0 — from pin 1 the cap is 24 mm
    down the row and 4 mm across."""
    _c, pcb = _header_board(tmp_path, rot)
    sf = grade_side_fidelity(pcb, NS(ic_ref="J1", companions=[]), side_map={"C1": want})
    assert [(g.got, g.credit) for g in sf.sides] == [(want, 1.0)]


def test_grader_measures_the_companions_body_too(tmp_path):
    """A THT disc cap (pin-1 origin, body toward +x) whose BODY is due north of
    a SOIC: its origin is 2.5 mm west of that, which read "NW"."""
    cap = _part("C_Disc_THT", "C1")
    off = geom.body_centre_offset(cap, rot_deg=0.0)
    assert off[0] > 2.0
    ic_at = (40.0, 40.0)
    _c, pcb = _emit(tmp_path, [_placed("U1", "SOIC-8", ic_at),
                               _placed("C1", "C_Disc_THT", (ic_at[0] - off[0], ic_at[1] - 6.0))])
    sf = grade_side_fidelity(pcb, NS(ic_ref="U1", companions=[]), side_map={"C1": "N"})
    assert [(g.got, g.credit) for g in sf.sides] == [("N", 1.0)]


@pytest.mark.parametrize("ic_rot", ROTS)
def test_grader_is_unchanged_for_an_origin_centred_ic(tmp_path, ic_rot):
    """SOIC-8 + 0603 in all eight octants: the grade is the octant between the
    two ``(at …)`` — what origin/main computed."""
    ic_at = (40.0, 40.0)
    parts = [_placed("U1", "SOIC-8", ic_at, ic_rot)]
    for i, (dx, dy) in enumerate(_DIRS):
        parts.append(_placed(f"C{i}", "0603", (ic_at[0] + 7.0 * dx, ic_at[1] + 7.0 * dy),
                             90.0 * (i % 2)))
    _c, pcb = _emit(tmp_path, parts, f"soic{int(ic_rot)}")
    sf = grade_side_fidelity(pcb, NS(ic_ref="U1", companions=[]),
                             side_map={f"C{i}": SIDE_OCTANTS[i] for i in range(8)})
    assert [g.got for g in sf.sides] == list(SIDE_OCTANTS)
    assert sf.score == sf.max_score == 8.0
    assert body_centres(pcb)["U1"] == ic_at


# --- site 1b: the placer's intent objective -----------------------------------

def test_intent_objective_sides_about_the_body_centre():
    """The refine's side term for the header board: 0 cost when the cap is on
    the wanted side. origin/main: 1.0 (the worst there is) for this placement,
    and 0.0 for the cap parked beside pin 1's far end — it optimised toward
    the wrong place."""
    circuit = _circuit([{"ref": "J1", "value": "h", "footprint": "PinHeader_1x20"},
                        {"ref": "C1", "value": "c", "footprint": "0603"}])
    plan = IntentPlan(ic_ref="J1", sides=(("C1", "E"),))
    hdr_at = (40.0, 40.0)
    mid = geom.body_centre_world(circuit.parts[0], at=hdr_at, rot_deg=0.0)
    east_of_middle = {"J1": hdr_at, "C1": (mid[0] + 4.0, mid[1])}
    east_of_pin_1 = {"J1": hdr_at, "C1": (hdr_at[0] + 4.0, hdr_at[1])}
    assert intent_cost(circuit.parts, east_of_middle, {}, plan) == 0.0
    assert intent_cost(circuit.parts, east_of_pin_1, {}, plan) == 1.0    # NE..N of the row
    # and it follows the candidate rotation, not the spec's
    turned = {"J1": hdr_at, "C1": (hdr_at[0] + mid[1] - hdr_at[1], hdr_at[1] + 4.0)}
    south = IntentPlan(ic_ref="J1", sides=(("C1", "S"),))
    assert intent_cost(circuit.parts, turned, {"J1": 90.0}, south) == 0.0


def test_intent_objective_is_bit_identical_for_origin_centred_parts():
    circuit = _circuit([{"ref": "U1", "value": "u", "footprint": "SOIC-8"},
                        *({"ref": f"C{i}", "value": "c", "footprint": "0603"} for i in range(8))])
    rng = random.Random(1943)
    for _ in range(50):
        positions = {p.ref: (rng.uniform(0, 40), rng.uniform(0, 40)) for p in circuit.parts}
        rotations = {p.ref: rng.choice(ROTS) for p in circuit.parts}
        plan = IntentPlan(ic_ref="U1", sides=tuple((f"C{i}", rng.choice(SIDE_OCTANTS))
                                                   for i in range(8)))
        world = intent_objective._world_pads(circuit.parts, positions, rotations)
        old = 1.0 - intent_placement_score(world, positions, plan)       # origins: the old call
        assert intent_cost(circuit.parts, positions, rotations, plan) == old


# --- site 1c / 1d: the "hints do not reproduce the pinout" guards ---------------

def _dip_hints():
    """Pins 1-4 are the DIP's west row, 5-8 its east row: hints that are RIGHT."""
    return {str(i): ("W" if i <= 4 else "E") for i in range(1, 7)}


@pytest.mark.parametrize("rot_k", range(4))
def test_placer_keeps_correct_side_hints_on_a_dip(rot_k):
    """origin/main: 4 of 6 "≥2 octants off their pin" — about pin 1 every pin of
    the package is south or east — so every hint was dropped with a warning."""
    dip = _part("DIP-8", "U1")
    rot = 90.0 * rot_k
    # the hints turn with the package: local W at +90 deg (y-down) is board S
    turned = {pin: SIDE_OCTANTS[(SIDE_OCTANTS.index(h) - 2 * rot_k) % 8]
              for pin, h in _dip_hints().items()}
    rel = [_RelAnchor(ref=f"C{pin}", ic_ref="U1", pin=pin, offset=None, max_dist_mm=3.0,
                      side="near", lock=False, side_hint=h, role="decouple")
           for pin, h in turned.items()]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = _strip_systematic_side_hints(rel, {"U1": dip}, {"U1": (50.0, 50.0)}, {"U1": rot}, ())
    assert [a.side_hint for a in out] == list(turned.values())


def test_placer_still_drops_hints_that_are_wrong_on_a_dip():
    dip = _part("DIP-8", "U1")
    rel = [_RelAnchor(ref=f"C{pin}", ic_ref="U1", pin=pin, offset=None, max_dist_mm=3.0,
                      side="near", lock=False, side_hint=("E" if h == "W" else "W"),
                      role="decouple")
           for pin, h in _dip_hints().items()]
    with pytest.warns(UserWarning, match="do not reproduce the footprint pinout"):
        out = _strip_systematic_side_hints(rel, {"U1": dip}, {"U1": (50.0, 50.0)}, {}, ())
    assert all(a.side_hint is None for a in out)


def test_scorer_grades_the_side_of_a_dip_instead_of_calling_it_unreliable(tmp_path):
    """Six caps at their pins, on the side the hints name. origin/main: "side
    term N/A — footprint does not reproduce the datasheet pinout (4/6 …)"."""
    ic_at = (50.0, 50.0)
    dip = _part("DIP-8", "U1")
    pads = geom.pad_world_positions(dip, at=ic_at, rot_deg=0.0)
    hints = _dip_hints()
    parts = [_placed("U1", "DIP-8", ic_at)]
    for pin, h in hints.items():
        px, py = pads[pin]
        parts.append(_placed(f"C{pin}", "0603", (px + (-4.0 if h == "W" else 4.0), py)))
    _c, pcb = _emit(tmp_path, parts)
    bound = NS(ic_ref="U1", companions=[NS(ref=f"C{pin}", ic_pin=pin, side_hint=h, role="decouple")
                                        for pin, h in hints.items()])
    score = NS(checks=[])
    datasheet_intent._intent_side_check(
        side_map=None, _ind_sw_anchors={}, bound=bound, pcb_path=pcb,
        placements=datasheet_intent._parse_footprint_placements(pcb.read_text()),
        pads=_parse_pads(sexpr.load(pcb)), score=score,
        th=datasheet_intent.IntentThresholds(), q={})
    (check,) = score.checks
    assert check.applicable and "N/A" not in check.detail
    assert check.measured >= 0.75        # corner pins read NW/SW/SE: adjacent, half credit


# --- site 2: the refine's decoupler teleport ----------------------------------

class _TeleportRng(random.Random):
    def choice(self, seq):
        return "teleport" if "teleport" in seq else seq[0]


def _teleport(cap_fp: str, live_rot: float, pin: str = "8"):
    circuit = _circuit(
        [{"ref": "U1", "value": "u", "footprint": "SOIC-8"},
         {"ref": "C1", "value": "c", "footprint": cap_fp, "decouples": f"U1.{pin}"}],
        [{"name": "V", "nodes": [["U1", pin], ["C1", "1"]]},
         {"name": "G", "nodes": [["U1", "4"], ["C1", "2"]]}])
    by_ref = {p.ref: p for p in circuit.parts}
    cfg = BoardPlacerConfig(grid_mm=0.001)
    ic_at = (50.0, 50.0)
    positions, rotations = {"U1": ic_at, "C1": (70.0, 70.0)}, {"U1": 0.0, "C1": live_rot}
    kind, moved, _rots = _gen_board_move(_TeleportRng(0), ["C1", "U1"], by_ref, circuit.nets,
                                         positions, rotations, cfg)
    assert kind == "teleport"
    pad = geom.pad_world_positions(by_ref["U1"], at=ic_at, rot_deg=0.0)[pin]
    ix0, iy0, ix1, iy1 = geom.courtyard_rect_world(by_ref["U1"], at=ic_at, rot_deg=0.0)
    ux, uy = pad[0] - (ix0 + ix1) / 2.0, pad[1] - (iy0 + iy1) / 2.0
    n = math.hypot(ux, uy)
    ux, uy = ux / n, uy / n
    x0, y0, x1, y1 = geom.courtyard_rect_world(by_ref["C1"], at=moved["C1"], rot_deg=live_rot)
    # distance from the pad to the cap courtyard's near face along the radial
    near = (((x0 + x1) / 2 - pad[0]) * ux + ((y0 + y1) / 2 - pad[1]) * uy
            - (abs(ux) * (x1 - x0) / 2 + abs(uy) * (y1 - y0) / 2))
    return near, cfg.decoupler_proximity_mm


@pytest.mark.parametrize("cap_fp", ("0603", "0805", "C_Disc_THT"))
@pytest.mark.parametrize("live_rot", ROTS)
def test_teleport_seats_the_cap_at_the_rotation_it_has(cap_fp, live_rot):
    """The proposal puts the cap's near face ``decoupler_proximity_mm`` off the
    pad along the outward radial. origin/main sized the cap at its SPEC
    rotation (0): right at 0, 0.19 mm out for an 0603 turned 90, and for a disc
    cap turned 180 — body on the other side of its pin 1 — millimetres."""
    near, want = _teleport(cap_fp, live_rot)
    assert near == pytest.approx(want, abs=0.005)


# --- site 3: an edge-seated connector's legalizer box --------------------------

def test_an_edge_connector_keeps_its_routing_channel_whatever_its_origin():
    """Two 1x08 headers (pin-1 origin) and two SOIC-bodied connectors (origin =
    centre) put on the edges of a 40 x 30 board. After the plan is applied, the
    legalizer's box for each is its REAL box at the plan's clearance — the box
    the plan itself seated. origin/main: the headers' is, the centred pair's is
    the bare courtyard, 0.25 mm a side smaller (the channel, dropped)."""
    from kicad_mcp.authoring.pcb import connector_edges as ce
    from kicad_mcp.authoring.pcb.placer_constraints import _placement_boxes
    circuit = _circuit([
        {"ref": "J1", "value": "h", "footprint": "PinHeader_1x08", "role": "connector"},
        {"ref": "J2", "value": "h", "footprint": "PinHeader_1x08", "role": "connector"},
        {"ref": "J3", "value": "c", "footprint": "SOIC-8", "role": "connector"},
        {"ref": "J4", "value": "c", "footprint": "SOIC-8", "role": "connector"}])
    connectors = list(circuit.parts)
    clr = geom.COURTYARD_CLEARANCE_MM + 0.25
    rotations = {c.ref: c.rotation_deg for c in connectors}
    half = {c.ref: geom._envelope_half_extents(c, rotations[c.ref], clr) for c in connectors}
    box_half, offsets = _placement_boxes(connectors, rotations, half, clr)
    plan = ce.plan_connector_edges(
        connectors, cfg=BoardPlacerConfig(), clearance_mm=clr, interior_dims=(10.0, 10.0),
        interior_boxes=[(2.0, 2.0)], expl=(0.0, 0.0, 40.0, 30.0))
    assert plan is not None, "the one-column arrangement should not fit 30 mm"
    ce.apply_edge_plan(plan, connectors, rotations, box_half, offsets, half)
    legal_half, legal_off = _placement_boxes(connectors, rotations, half, clr)
    for c in connectors:
        off, true_half = _part_center_half(c, rotations[c.ref], clr)
        assert legal_half[c.ref] == pytest.approx(true_half, abs=1e-9), c.ref
        assert legal_half[c.ref] == pytest.approx(plan.boxes[c.ref][1], abs=1e-9), c.ref
        assert legal_off.get(c.ref, (0.0, 0.0)) == off
    for c in connectors:     # and ``half`` is what setup() would have written at that rotation
        assert half[c.ref] == pytest.approx(
            geom._envelope_half_extents(c, rotations[c.ref], clr), abs=1e-9), c.ref
    assert {c.ref for c in connectors if c.ref not in legal_off} == {"J3", "J4"}
