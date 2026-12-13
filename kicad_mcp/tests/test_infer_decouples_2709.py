"""SR-2709 — ``_infer_decouples`` on a rail shared with the regulator, and on the
nets that are not supplies.

Before: a cap on a rail touching two ICs (the MCU's VDD balls + the LDO's
output) was dropped, and the NRST cap and the crystal load caps were inferred as
supply decouplers of the MCU. On the three SR-2549 BGA fixtures with every
``decouples`` stripped, the VDD caps must land on the MCU's (or the SDRAM's)
supply pins — never on the regulator's output — spread over those pins, and no
crystal / NRST cap may be inferred. With ``board.backside_decouplers`` the
inferred caps are placed under their balls like declared ones.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.board_placer import _infer_decouples, place_board
from kicad_mcp.authoring.pcb.decap_infer import _pin_info, is_control_name
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

BGA = Path(__file__).parent / "datasets" / "bga_2549"
FIXTURES = sorted(p.name for p in BGA.glob("*.spec.json"))
NON_SUPPLY = {"NRST", "OSC_IN", "OSC_OUT"}


def _stripped(name: str, backside: bool = False) -> dict:
    d = json.loads((BGA / name).read_text())
    for p in d["parts"]:
        p.pop("decouples", None)
    if backside:
        d.setdefault("board", {})["backside_decouplers"] = True
    return d


def _parse(d):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return parse_spec(d, strict=False)


def _cap_net(c, ref):
    return next(n.name for n in c.nets
                if any(r == ref for r, _ in n.nodes) and "GND" not in n.name)


@pytest.fixture(scope="module", params=FIXTURES)
def inferred(request):
    c = _parse(_stripped(request.param))
    return c, _infer_decouples(list(c.parts), c.nets, None)


def test_no_crystal_or_reset_cap_is_inferred(inferred):
    c, got = inferred
    assert not {r for r in got if _cap_net(c, r) in NON_SUPPLY}, got


def test_every_vdd_cap_is_inferred_onto_a_load_pin_not_the_regulator(inferred):
    c, got = inferred
    by_ref = {p.ref: p for p in c.parts}
    rail = [r for r in by_ref if r.startswith("C") and _cap_net(c, r) == "+3V3"]
    assert rail and set(rail) <= set(got), sorted(set(rail) - set(got))
    for r in rail:
        ic, pin = got[r].split(".")
        etype, name = _pin_info(by_ref[ic].symbol, pin)
        assert ic != "U2", (r, got[r])                    # the LDO is the source
        assert name.startswith("V") and etype in ("power_in", "passive"), (r, got[r], etype)


def test_rail_caps_are_spread_over_the_balls(inferred):
    c, got = inferred
    on_u1 = [v for r, v in got.items() if _cap_net(c, r) == "+3V3" and v.startswith("U1.")]
    assert len(set(on_u1)) >= min(len(on_u1), 5)


def test_ldo_input_cap_goes_to_the_regulator_input(inferred):
    c, got = inferred
    vbus = [r for r in got if _cap_net(c, r) == "VBUS"]
    assert vbus and all(got[r].startswith("U2.") for r in vbus)
    by_ref = {p.ref: p for p in c.parts}
    assert all(_pin_info(by_ref["U2"].symbol, got[r].split(".")[1])[0] == "power_in"
               for r in vbus)


@pytest.mark.parametrize("name", FIXTURES)
def test_inferred_caps_go_under_the_array_with_backside_decouplers(name):
    c = _parse(_stripped(name, backside=True))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pl = place_board(c)
    rep = pl.report
    under = rep["decouplers_under"]["placed_refs"]
    # SR-2710: a cap no longer takes another ball's escape via site, which costs
    # the 0.5 mm-pitch UFBGA-81 a cap (6 of 9 fit; every ball there is a
    # via-in-pad site)
    assert len(under) >= (6 if name.startswith("ufbga81") else 7), rep["decouplers_under"]
    assert set(under) <= set(rep["decouples_inferred"])
    bound = rep["decoupler_far_bound_mm"]
    rows = rep["decoupler_distances"]
    assert all(rows[r]["layer"] == "B.Cu" for r in under)
    # SR-2924: steering the ground pads frees room for bga100's C11, which now
    # goes under the array 3.52 mm from its ball (4.68 mm on the top side
    # before) — past the bound, so reported far; the others stay within it
    past = sorted(r for r in under if rows[r]["distance_mm"] > bound)
    assert set(past) <= set(rep["decouplers_far"]), (past, rep["decouplers_far"])
    assert len(past) <= 1, [(r, rows[r]) for r in past]


def _toy(nets, parts=None):
    parts = parts or [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "Y1", "value": "8MHz", "footprint": "0805"},
        {"ref": "C1", "value": "100n", "footprint": "0603"},
        {"ref": "C2", "value": "20p", "footprint": "0603"},
    ]
    return parse_spec({"board": {"layers": 2}, "parts": parts, "nets": nets})


def test_crystal_and_reset_nets_are_never_supplies():
    c = _toy([
        {"name": "N1", "nodes": [["U1", "1"], ["C1", "1"]]},             # pin 1 = ?
        {"name": "XI", "nodes": [["U1", "2"], ["Y1", "1"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["C2", "2"], ["Y1", "2"]]},
    ])
    assert _infer_decouples(c.parts, c.nets, None) == {"C1": "U1.1"}
    c = _toy([
        {"name": "/MCU/~{RESET}", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
    ])
    assert _infer_decouples(c.parts, c.nets, None) == {}


@pytest.mark.parametrize("name,want", [
    ("NRST", True), ("/MCU/~{RESET}", True), ("VREG_EN", True), ("Net-(U6-EN)", True),
    ("SHDN", True), ("EN1", True), ("+3V3", False), ("VDDA", False), ("VCAP_1", False),
    ("VBUS", False), ("XTAL1", False), ("VEN", False),
])
def test_control_names(name, want):
    assert is_control_name(name) is want
