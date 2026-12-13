"""SR-1901 — the IC-relative companion passes size a part by its REAL courtyard.

SR-1804 (PR SR-1891) taught the placer core — pack, legalize, clamp, edge anchor —
that a pin-1-origin footprint's courtyard is offset from its origin. The
companion passes kept the box centred on the ORIGIN (``_part_half_extents`` /
``courtyard_half_extents``): a DIP-8 was 17.9 x 18.8 mm to them (real 10.3 x
12.9), a disc cap 12.7 x 7.4 (real 7.7 x 5.5), and "the IC centre" was pin 1.

Two rules, both tested here:

* an offset footprint is sized and centred by its real box in every pass;
* an origin-centred footprint goes through the SAME arithmetic, bit for bit.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import placer_companions as companions
from kicad_mcp.authoring.pcb import route_feedback
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.placer_anchor_geom import (
    _between_pins_pose,
    _pin_local_target,
    _separate_along_axis,
)
from kicad_mcp.authoring.pcb.placer_cluster import _snap_decouplers
from kicad_mcp.authoring.pcb.placer_constraints import (
    _part_center_half,
    _part_half_extents,
    _placement_boxes,
)
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec

ROTS = (0.0, 90.0, 180.0, 270.0)
DIRS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
CENTRED = ("0603", "0805", "SOIC-8", "SOT-23-5", "SOT-223", "QFN-32")
OFFSET = ("DIP-8", "C_Disc_THT", "PinHeader_1x20", "PinHeader_1x03")
_KICAD_MCP = Path(__file__).resolve().parent.parent


def _part(footprint: str, ref: str = "X1", **extra):
    spec = {"parts": [{"ref": ref, "value": "x", "footprint": footprint, **extra}],
            "nets": []}
    try:
        return parse_spec(spec).parts[0]
    except Exception as e:  # KiCad footprint libraries not installed
        pytest.skip(f"{footprint} not resolvable here: {e}")


def _old_reach(part, rot, ux, uy):
    """The pre-SR-1901 arithmetic: the origin-centred half projected on u."""
    hw, hh = _part_half_extents(part, rot)
    return abs(ux) * hw + abs(uy) * hh


# --- the helpers --------------------------------------------------------------

@pytest.mark.parametrize("footprint", CENTRED)
@pytest.mark.parametrize("rot", ROTS)
def test_reach_and_rect_are_bit_identical_for_an_origin_centred_part(footprint, rot):
    from kicad_mcp.authoring.pcb.placer_constraints import _part_reach, _part_rect
    part = _part(footprint)
    hw, hh = _part_half_extents(part, rot)
    assert _part_center_half(part, rot) == ((0.0, 0.0), (hw, hh))
    assert geom.courtyard_size_half_extents(part, rot_deg=rot) == (hw, hh)
    for ux, uy in (*DIRS, (0.6, -0.8)):
        assert _part_reach(part, rot, ux, uy) == _old_reach(part, rot, ux, uy)
    pos = (37.3, 12.9)
    assert _part_rect(part, pos, rot) == (pos[0] - hw, pos[1] - hh, pos[0] + hw, pos[1] + hh)


@pytest.mark.parametrize("footprint", OFFSET)
@pytest.mark.parametrize("rot", ROTS)
def test_reach_is_the_real_box_of_an_offset_part(footprint, rot):
    from kicad_mcp.authoring.pcb.placer_constraints import _part_reach, _part_rect
    part = _part(footprint)
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
    assert _part_rect(part, (0.0, 0.0), rot) == (x0, y0, x1, y1)
    want = {(1.0, 0.0): x1, (-1.0, 0.0): -x0, (0.0, 1.0): y1, (0.0, -1.0): -y0}
    for (ux, uy), reach in want.items():
        assert _part_reach(part, rot, ux, uy) == pytest.approx(reach, abs=1e-9)
    # ...and it is NOT symmetric about the origin, which is the whole point
    assert any(abs(_part_reach(part, rot, ux, uy) - _part_reach(part, rot, -ux, -uy)) > 1.0
               for ux, uy in DIRS[::2])


def test_header_reach_from_pin_1_is_not_the_phantom():
    from kicad_mcp.authoring.pcb.placer_constraints import _part_reach
    hdr = _part("PinHeader_1x20")
    assert _old_reach(hdr, 0.0, 0.0, -1.0) > 48.0            # the phantom half
    assert _part_reach(hdr, 0.0, 0.0, -1.0) < 4.0            # ref text past pin 1
    assert _part_reach(hdr, 0.0, 0.0, 1.0) > 48.0            # the real row


def test_true_size_is_what_the_graders_see():
    hdr = _part("PinHeader_1x20")
    hw, hh = geom.courtyard_size_half_extents(hdr)
    assert 25.0 < hh < 28.0 and hw < 2.5
    assert geom.courtyard_half_extents(hdr)[1] > 48.0        # the old number
    from kicad_mcp.authoring.recipes.considerations_grader import _crt_half_fn
    assert _crt_half_fn()(hdr) == (hw, hh)


# --- _pin_local_target: reaches are measured from each origin -----------------

def test_pin_local_target_seats_a_tht_cap_body_off_the_ic_not_a_phantom():
    """A disc cap (pin-1 origin, body toward +x at 0°) on a SOIC pin, escaping
    east: the cap's REAL near edge must sit ``gap`` off the IC courtyard. The
    origin-centred box put it a phantom half (6.3 mm) out instead of 1.3."""
    ic, cap = _part("SOIC-8", "U1"), _part("C_Disc_THT", "C1")
    pin = geom.pad_world_positions(ic, at=(0.0, 0.0), rot_deg=0.0)["6"]
    gap = 0.5
    cx, cy = _pin_local_target(ic, (0.0, 0.0), 0.0, cap, 0.0, pin, None, gap, (1.0, 0.0))
    ic_x1 = geom.courtyard_rect_world(ic, at=(0.0, 0.0), rot_deg=0.0)[2]
    cap_x0 = geom.courtyard_rect_world(cap, at=(cx, cy), rot_deg=0.0)[0]
    assert cap_x0 - ic_x1 == pytest.approx(gap, abs=1e-9)    # 5.5 mm on origin/main


def test_pin_local_target_clears_an_offset_ic_courtyard():
    """A DIP-8 (pin-1 origin): a 0603 escaping east off pin 8 and west off
    pin 1 lands ``gap`` off the DIP's REAL edge on both sides. West — the side
    the origin is on — was 8.11 mm out: the phantom reached as far west of pin
    1 as the package runs east of it."""
    ic, cap = _part("DIP-8", "U1"), _part("0603", "C1")
    pin = geom.pad_world_positions(ic, at=(0.0, 0.0), rot_deg=0.0)["8"]
    gap = 0.5
    for u, side, idx, sign in (((1.0, 0.0), 2, 0, 1), ((-1.0, 0.0), 0, 2, -1)):
        pp = pin if sign > 0 else geom.pad_world_positions(
            ic, at=(0.0, 0.0), rot_deg=0.0)["1"]
        c = _pin_local_target(ic, (0.0, 0.0), 0.0, cap, 0.0, pp, None, gap, u)
        ic_edge = geom.courtyard_rect_world(ic, at=(0.0, 0.0), rot_deg=0.0)[side]
        cap_edge = geom.courtyard_rect_world(cap, at=c, rot_deg=0.0)[idx]
        assert sign * (cap_edge - ic_edge) == pytest.approx(gap, abs=1e-9), (u, c)


@pytest.mark.parametrize("ic_fp,cap_fp", [("SOIC-8", "0603"), ("QFN-32", "0805"),
                                           ("SOT-223", "0603")])
def test_pin_local_target_is_unchanged_for_centred_parts(ic_fp, cap_fp):
    ic, cap = _part(ic_fp, "U1"), _part(cap_fp, "C1")
    ic_pos = (20.0, 30.0)
    pads = geom.pad_world_positions(ic, at=ic_pos, rot_deg=90.0)
    for _pin, pad in sorted(pads.items())[:6]:
        for u in DIRS:
            for crot in (0.0, 90.0):
                got = _pin_local_target(ic, ic_pos, 90.0, cap, crot, pad, "1", 0.4, u)
                # the pre-SR-1901 formula, written out
                ux, uy = u
                ic_reach = _old_reach(ic, 90.0, ux, uy)
                comp_reach = _old_reach(cap, crot, ux, uy)
                pin_u = pad[0] * ux + pad[1] * uy
                a_clear = (ic_pos[0] * ux + ic_pos[1] * uy) + ic_reach + 0.4 + comp_reach - pin_u
                fo = geom.pad_world_positions(cap, at=(0.0, 0.0), rot_deg=crot)["1"]
                perp = (-uy, ux)
                a = max(0.4 - (fo[0] * ux + fo[1] * uy), a_clear)
                p = -(fo[0] * perp[0] + fo[1] * perp[1])
                assert got == (pad[0] + ux * a + perp[0] * p, pad[1] + uy * a + perp[1] * p)


def test_between_pins_pose_pushes_off_the_real_dip_courtyard():
    """A cap bridging DIP-8 pins 1 and 2 (the x = 0 column — the footprint
    ORIGIN's column) must be pushed WEST, away from the package, and clear its
    real courtyard. Measured from pin 1 the midpoint is 'at the centre', so the
    origin-centred code could not even pick the side."""
    ic, cap = _part("DIP-8", "U1"), _part("0603", "C1")
    pads = geom.pad_world_positions(ic, at=(50.0, 50.0), rot_deg=0.0)
    pos, rot = _between_pins_pose(cap, ic, (50.0, 50.0), 0.0, pads["1"], pads["2"],
                                  "1", "2", 0.3)
    ic_rect = geom.courtyard_rect_world(ic, at=(50.0, 50.0), rot_deg=0.0)
    cap_rect = geom.courtyard_rect_world(cap, at=pos, rot_deg=rot)
    assert cap_rect[2] <= ic_rect[0] + 1e-9, (cap_rect, ic_rect)       # west of the DIP
    assert ic_rect[0] - cap_rect[2] == pytest.approx(0.3, abs=1e-9)    # 7.9 mm on origin/main


def test_separate_along_axis_uses_real_boxes():
    """A 0603 sitting 10 mm 'above' pin 1 of a 1x20 header is nowhere near it —
    the header's real courtyard starts ~1.8 mm above pin 1. The phantom reached
    50 mm above it, so the cap was slid away for nothing."""
    hdr, cap = _part("PinHeader_1x20", "J1"), _part("0603", "C1")
    by_ref = {"J1": hdr, "C1": cap}
    positions = {"J1": (20.0, 20.0)}
    pos = (20.0, 10.0)
    got = _separate_along_axis("C1", pos, cap, 0.0, (1.0, 0.0), positions, by_ref,
                               {"J1": 0.0}, {"J1"})
    assert got == pos
    # a real collision is still resolved
    hit = (20.0, 30.0)
    moved = _separate_along_axis("C1", hit, cap, 0.0, (1.0, 0.0), positions, by_ref,
                                 {"J1": 0.0}, {"J1"})
    assert moved != hit
    assert geom.aabb_overlap_area(
        geom.courtyard_rect_world(cap, at=moved, rot_deg=0.0),
        geom.courtyard_rect_world(hdr, at=positions["J1"], rot_deg=0.0)) <= 1e-6


# --- obstacles / decoupler snap ------------------------------------------------

def test_placed_obstacle_aabbs_are_the_scorers_rects():
    hdr, r1 = _part("PinHeader_1x20", "J1"), _part("0603", "R1")
    by_ref = {"J1": hdr, "R1": r1}
    positions = {"J1": (10.0, 10.0), "R1": (30.0, 30.0)}
    rots = {"J1": 90.0, "R1": 0.0}
    got = companions._placed_obstacle_aabbs(by_ref, positions, rots, exclude=set())
    want = [geom.courtyard_rect_world(by_ref[r], at=positions[r], rot_deg=rots[r])
            for r in positions]
    assert got == want
    hw, hh = _part_half_extents(r1, 0.0)
    assert got[1] == (30.0 - hw, 30.0 - hh, 30.0 + hw, 30.0 + hh)      # centred: as before


def _dip_with_decoupler():
    spec = {
        "parts": [
            {"ref": "U1", "value": "NE555", "footprint": "DIP-8"},
            {"ref": "C1", "value": "100n", "footprint": "C_Disc_THT", "decouples": "U1.8"},
        ],
        "nets": [{"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"]]}],
    }
    try:
        return parse_spec(spec)
    except Exception as e:
        pytest.skip(f"THT footprints not resolvable here: {e}")


def test_snap_decouplers_seats_the_cap_body_and_aims_from_the_ic_centre():
    c = _dip_with_decoupler()
    by_ref = {p.ref: p for p in c.parts}
    rotations = {"U1": 0.0, "C1": 0.0}
    cfg = BoardPlacerConfig()
    clearance = geom.COURTYARD_CLEARANCE_MM + 0.6
    half = {p.ref: geom._envelope_half_extents(p, 0.0, clearance) for p in c.parts}
    box_half, offsets = _placement_boxes(c.parts, rotations, half, clearance)
    assert set(offsets) == {"U1", "C1"}
    positions = {"U1": (30.0, 30.0), "C1": (0.0, 0.0)}
    _snap_decouplers(c.parts, by_ref, positions, rotations, half, cfg,
                     box_half=box_half, offsets=offsets)
    pad = geom.pad_world_positions(by_ref["U1"], at=(30.0, 30.0), rot_deg=0.0)["8"]
    icx, icy = 30.0 + offsets["U1"][0], 30.0 + offsets["U1"][1]
    n = ((pad[0] - icx) ** 2 + (pad[1] - icy) ** 2) ** 0.5
    ux, uy = (pad[0] - icx) / n, (pad[1] - icy) / n
    assert ux > 0.5 and uy < -0.5            # pin 8 is the DIP's top-right corner
    # the cap's (channel-inflated) body centre is proximity + its reach beyond the pad
    ccx, ccy = positions["C1"][0] + offsets["C1"][0], positions["C1"][1] + offsets["C1"][1]
    reach = abs(ux) * box_half["C1"][0] + abs(uy) * box_half["C1"][1]
    d = cfg.decoupler_proximity_mm + reach
    assert (ccx, ccy) == pytest.approx((pad[0] + ux * d, pad[1] + uy * d), abs=1e-9)


def test_snap_decouplers_without_boxes_is_the_historical_arithmetic():
    """A centred cap on a centred IC: with or without the boxes, same bits."""
    spec = {
        "parts": [{"ref": "U1", "value": "x", "footprint": "SOIC-8"},
                  {"ref": "C1", "value": "100n", "footprint": "0603", "decouples": "U1.8"}],
        "nets": [{"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]}],
    }
    c = parse_spec(spec)
    by_ref = {p.ref: p for p in c.parts}
    rotations = {"U1": 0.0, "C1": 0.0}
    cfg = BoardPlacerConfig()
    clearance = geom.COURTYARD_CLEARANCE_MM + 0.6
    half = {p.ref: geom._envelope_half_extents(p, 0.0, clearance) for p in c.parts}
    box_half, offsets = _placement_boxes(c.parts, rotations, half, clearance)
    assert offsets == {}
    a = {"U1": (30.1, 29.7), "C1": (0.0, 0.0)}
    b = dict(a)
    _snap_decouplers(c.parts, by_ref, a, rotations, half, cfg)
    _snap_decouplers(c.parts, by_ref, b, rotations, half, cfg,
                     box_half=box_half, offsets=offsets)
    assert a == b


def test_dip_decoupler_end_to_end_is_legal_and_close():
    c = _dip_with_decoupler()
    placed = place_board(c)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    by_ref = {p.ref: p for p in c.parts}
    pad = geom.pad_world_positions(by_ref["U1"], at=placed.positions["U1"],
                                   rot_deg=placed.rotations["U1"])["8"]
    cap = geom.courtyard_rect_world(by_ref["C1"], at=placed.positions["C1"],
                                    rot_deg=placed.rotations["C1"])
    gap = geom.rect_gap(cap, (pad[0], pad[1], pad[0], pad[1]))
    assert gap < 2.5, gap                     # 2.32 mm; 7.06 mm on origin/main


# --- the bare (tight) courtyard reaches an offset part -------------------------

def test_a_bare_half_entry_gives_an_offset_part_its_real_box_bare():
    from kicad_mcp.authoring.pcb.placer_constraints import _BareHalf
    dip, r1 = _part("DIP-8", "U1"), _part("0603", "R1")
    parts, rotations = [dip, r1], {"U1": 0.0, "R1": 0.0}
    channel = geom.COURTYARD_CLEARANCE_MM + 0.8
    half = {p.ref: geom._envelope_half_extents(p, 0.0, channel) for p in parts}
    inflated, offs = _placement_boxes(parts, rotations, half, channel)
    _off, bare_true = _part_center_half(dip, 0.0)
    assert inflated["U1"] == pytest.approx((bare_true[0] + 0.8, bare_true[1] + 0.8))
    half["U1"] = _BareHalf(geom._half_extents_at(dip, 0.0))
    half["R1"] = _BareHalf(geom._half_extents_at(r1, 0.0))
    box, offs2 = _placement_boxes(parts, rotations, half, channel)
    assert box["U1"] == bare_true                            # real box, no channel ring
    assert set(offs2) == {"U1"} and offs2["U1"] == pytest.approx(offs["U1"], abs=1e-9)
    assert box["R1"] == half["R1"] and "R1" not in offs2     # centred: the entry itself


def test_bare_ic_courtyards_marks_the_ic_bare():
    from kicad_mcp.authoring.pcb.placer_constraints import _BareHalf
    from kicad_mcp.authoring.pcb.placer_rel_anchor import _half_entry, _RelAnchorPass
    dip = _part("DIP-8", "U1")
    half = {"U1": geom._envelope_half_extents(dip, 0.0, 1.05)}
    p = _RelAnchorPass([], {"U1": dip}, {"U1": (0.0, 0.0)}, {"U1": 0.0}, half,
                       BoardPlacerConfig(), 0.8, [], False)
    p.tight_ics.add("U1")
    p.bare_ic_courtyards()
    assert isinstance(half["U1"], _BareHalf)
    assert tuple(half["U1"]) == geom._half_extents_at(dip, 0.0)
    assert isinstance(_half_entry(1.0, 2.0, 0.0), _BareHalf)
    grown = _half_entry(1.0, 2.0, 0.8)
    assert grown == (1.8, 2.8) and not isinstance(grown, _BareHalf)


# --- setup(): half at the rotation the part is placed at -----------------------

def test_setup_sizes_a_part_at_its_pinned_rotation():
    """An ``edge=`` connector is turned to lie along its edge; ``half`` used to
    stay at the SPEC rotation, so a centred, non-square part was packed and
    legalized with its box turned 90°."""
    from kicad_mcp.authoring.pcb.placer_cascade import _CascadePass
    spec = {
        "board": {"layers": 2, "size_mm": [40, 30]},
        "parts": [
            {"ref": "U1", "value": "x", "footprint": "SOIC-8", "edge": "left"},
            {"ref": "R1", "value": "1k", "footprint": "0603"},
        ],
        "nets": [{"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]}],
    }
    c = parse_spec(spec)
    p = _CascadePass(c, BoardPlacerConfig(), None, None, None, None, 1.6)
    p.setup()
    u1 = p.by_ref["U1"]
    rot = p.rotations["U1"]
    clearance = geom.COURTYARD_CLEARANCE_MM + p.channel
    assert p.half["U1"] == geom._envelope_half_extents(u1, rot, clearance)
    assert rot % 180.0 == 90.0 and u1.rotation_deg == 0.0    # the pin turned it
    assert p.half["U1"][1] > p.half["U1"][0]                 # tall along the left edge
    assert p.half["R1"] == geom.courtyard_half_extents(p.by_ref["R1"],
                                                       clearance_mm=clearance)


# --- route_feedback -------------------------------------------------------------

def test_route_feedback_overlap_test_uses_the_real_box():
    hdr, cap = _part("PinHeader_1x20", "J1"), _part("0603", "C1")
    by_ref = {"J1": hdr, "C1": cap}
    positions = {"J1": (20.0, 20.0), "C1": (60.0, 60.0)}
    rots = {"J1": 0.0, "C1": 0.0}
    # 10 mm above pin 1: clear of the real header, inside the phantom
    assert route_feedback._introduces_overlap("C1", (20.0, 10.0), positions, rots, by_ref) is False
    # on the row: a real overlap
    assert route_feedback._introduces_overlap("C1", (20.0, 30.0), positions, rots, by_ref) is True


def test_route_feedback_clamp_keeps_the_real_courtyard_inside():
    hdr = _part("PinHeader_1x20", "J1")
    box = route_feedback._box(hdr, 0.0)
    outline = (0.0, 0.0, 30.0, 60.0)
    # pin 1 near the top edge is legal: the row runs DOWN from it
    pos = route_feedback._clamp((10.0, 5.0), box, outline)
    x0, y0, x1, y1 = geom.courtyard_rect_world(hdr, at=pos, rot_deg=0.0)
    assert pos == (10.0, 5.0) and y0 >= 0.0 and y1 <= 60.0       # the phantom needed y >= 50
    # and one that runs off the bottom is pulled back by exactly its overhang
    pos = route_feedback._clamp((10.0, 40.0), box, outline)
    y1 = geom.courtyard_rect_world(hdr, at=pos, rot_deg=0.0)[3]
    assert y1 == pytest.approx(60.0, abs=1e-9)


def test_route_feedback_box_is_unchanged_for_a_centred_part():
    r1 = _part("0805", "R1")
    for rot in ROTS:
        hw, hh = _part_half_extents(r1, rot)
        assert route_feedback._box(r1, rot) == ((0.0, 0.0), (hw, hh))
        assert route_feedback._aabb((3.3, 7.7), route_feedback._box(r1, rot)) == (
            3.3 - hw, 7.7 - hh, 3.3 + hw, 7.7 + hh)


# --- isolation_layout's area estimate -------------------------------------------

def test_isolation_area_estimate_is_the_real_area():
    import kicad_mcp.authoring.isolation_layout as iso
    assert iso.courtyard_size_half_extents is geom.courtyard_size_half_extents
    hdr = _part("PinHeader_1x20", "J1")
    hw, hh = geom.courtyard_size_half_extents(hdr)
    ohw, ohh = geom.courtyard_half_extents(hdr)
    assert 4 * hw * hh < 0.6 * (4 * ohw * ohh)               # was ~1.9x the part


# --- the SR-1804 gate, for every stock footprint the corpus uses -------------------

MAX_PAST_COURTYARD_MM = 3.5


def _corpus_stock_footprints() -> list[str]:
    """Every library pass-through footprint (one that ships a drawn courtyard)
    named by a spec under the repo's datasets / fixtures / examples."""
    names: set[str] = set()
    for sub in ("tests/datasets", "tests/fixtures", "examples"):
        for path in sorted((_KICAD_MCP / sub).rglob("*.json")):
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if not (isinstance(data, dict) and isinstance(data.get("parts"), list)):
                continue
            names.update(p["footprint"] for p in data["parts"]
                         if isinstance(p, dict) and isinstance(p.get("footprint"), str))
    out = []
    for name in sorted(names):
        try:
            part = parse_spec({"parts": [{"ref": "X1", "value": "x", "footprint": name}],
                               "nets": []}).parts[0]
        except Exception:
            continue                              # a fixture's own / uninstalled footprint
        if _library_courtyard_bbox(part.footprint) is not None:
            out.append(name)
    return out


def _library_courtyard_bbox(footprint_key: str):
    src = FOOTPRINT_CATALOG[footprint_key].get("library_source_text")
    if not src:
        return None
    xs, ys = [], []
    for child in sexpr.loads(src)[1:]:
        if not isinstance(child, list):
            continue
        if not str(sexpr.tag_of(child) or "").startswith("fp_"):
            continue
        if not str(sexpr.value_of(child, "layer")).endswith(".CrtYd"):
            continue
        pts, _w = geom._graphic_local_points(child)
        xs += [p[0] for p in pts]
        ys += [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


_STOCK = _corpus_stock_footprints()


def test_the_corpus_gate_is_not_vacuous():
    if not _STOCK:
        pytest.skip("KiCad footprint libraries not installed")
    assert len(_STOCK) >= 40, len(_STOCK)        # 74 on the reference box, 42 of them offset
    offset = [n for n in _STOCK
              if _part_center_half(_part(n), 0.0)[0] != (0.0, 0.0)]
    assert len(offset) >= 20, len(offset)


@pytest.mark.parametrize("footprint", _STOCK)
def test_placer_rect_matches_the_library_courtyard_for_every_corpus_footprint(footprint):
    """SR-1804's gate covered five pin-1-origin footprints. At every rotation the
    placer rect CONTAINS the library courtyard and is within a ref-text
    allowance of it on every side — so no footprint the corpus uses is a
    phantom — and every pad the emitter writes is inside it."""
    part = _part(footprint)
    bbox = _library_courtyard_bbox(part.footprint)
    for rot in ROTS:
        pts = [geom._rotate2(x, y, rot) for x, y in
               ((bbox[0], bbox[1]), (bbox[2], bbox[1]), (bbox[0], bbox[3]), (bbox[2], bbox[3]))]
        cx0, cy0 = min(p[0] for p in pts), min(p[1] for p in pts)
        cx1, cy1 = max(p[0] for p in pts), max(p[1] for p in pts)
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
        assert x0 <= cx0 + 1e-6 and y0 <= cy0 + 1e-6, (footprint, rot)
        assert x1 >= cx1 - 1e-6 and y1 >= cy1 - 1e-6, (footprint, rot)
        past = max(cx0 - x0, cy0 - y0, x1 - cx1, y1 - cy1)
        assert past <= MAX_PAST_COURTYARD_MM, (footprint, rot, past)
        for px, py in geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot).values():
            assert x0 <= px <= x1 and y0 <= py <= y1, (footprint, rot)
        # and the box the companion passes use is that same rect
        (ox, oy), (hw, hh) = _part_center_half(part, rot)
        assert (ox - hw, oy - hh, ox + hw, oy + hh) == pytest.approx((x0, y0, x1, y1), abs=1e-9)
