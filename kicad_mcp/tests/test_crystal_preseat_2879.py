"""SR-2879 — the crystal is tried at its OSC pin pair BEFORE the legalize.

SR-2848 seats Y1 after the legalize, only where legal as the board stands, and on
the three stripped SR-2549 BGA fixtures the longer Y1 pad-to-OSC-ball leg stayed
at 8.4 / 6.4 / 7.4 mm: by then U1's decouplers ring the balls and nothing moves
for the crystal. ``legalize_with_preseat`` also runs a trial arm: Y1 seated
against U1 + the fixed parts alone, its SR-2829 companions seated next to it,
and Y1, U1 and those companions pinned for the legalize. The trial arm is kept
only when it keeps every companion seat and its HPWL and bounding box are no
worse; otherwise the plain arm stands, byte for byte.

Measured (longer leg, HPWL): bga100 8.40 -> 5.75 mm (U1-only floor 5.6) and
1118 -> 997, every decoupler but the NRST cap closer; bga216's trial is
rejected (HPWL +65 %, board 4 mm taller); ufbga81's trial reaches 4.35 mm but
costs HPWL +1.7 %, so it is rejected too.
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import pytest

import kicad_mcp.authoring.pcb.placer_cascade as pc
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

BGA = Path(__file__).parent / "datasets" / "bga_2549"
FIXTURES = sorted(p.name for p in BGA.glob("*.spec.json"))
# bga100's longer leg: 8.4 mm on SR-2848 alone, 5.75 with the trial kept.
BGA100_LEG_MM = 6.0


def _spec(name):
    d = json.loads((BGA / name).read_text())
    for p in d["parts"]:
        p.pop("decouples", None)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return parse_spec(d, strict=False)


def _place(c):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return place_board(c)


def _plain_legalize(*_a, run, fixed=frozenset(), **_k):
    return {}, run(frozenset(fixed))


@pytest.fixture(scope="module", params=FIXTURES)
def arms(request):
    """``(circuit, trial on, trial off)`` on one stripped fixture."""
    c = _spec(request.param)
    on = _place(c)
    real = pc.legalize_with_preseat
    pc.legalize_with_preseat = _plain_legalize
    try:
        off = _place(c)
    finally:
        pc.legalize_with_preseat = real
    return request.param, c, on, off


def _longer_leg(c, pl):
    by_ref = {p.ref: p for p in c.parts}

    def pads(r):
        return geom.pad_world_positions(by_ref[r], at=pl.positions[r],
                                        rot_deg=pl.rotations.get(r, by_ref[r].rotation_deg))
    legs = []
    for n in c.nets:
        ys = [pd for r, pd in n.nodes if r == "Y1"]
        us = [(r, pd) for r, pd in n.nodes if r.startswith("U")]
        if ys and us and not n.name.startswith("GND"):
            legs.append(math.dist(pads("Y1")[ys[0]], pads(us[0][0])[us[0][1]]))
    assert len(legs) == 2, legs
    return max(legs)


def test_bga100_crystal_is_seated_before_the_legalize():
    c = _spec("bga100_stm32f103.spec.json")
    pl = _place(c)
    assert set(pl.report.get("crystals_preseated", {})) == {"Y1"}, pl.report.keys()
    assert pl.report["crystals_preseated"]["Y1"]["ic"] == "U1"
    assert _longer_leg(c, pl) <= BGA100_LEG_MM


def test_the_trial_is_never_worse(arms):
    _name, c, on, off = arms
    assert on.score.courtyard_overlaps == []
    assert on.score.hpwl <= off.score.hpwl + 1e-6
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = (on.report["outline_bbox"],
                                                  off.report["outline_bbox"])
    assert ax1 - ax0 <= bx1 - bx0 + 1e-6 and ay1 - ay0 <= by1 - by0 + 1e-6
    assert set(on.report["companions_inferred"]) >= set(off.report["companions_inferred"])
    assert _longer_leg(c, on) <= _longer_leg(c, off) + 1e-6


def test_a_rejected_trial_leaves_the_plain_board_untouched(arms):
    name, _c, on, off = arms
    if "crystals_preseated" in on.report:
        assert name == "bga100_stm32f103.spec.json"
        return
    assert on.positions == off.positions
    assert on.rotations == off.rotations
    assert on.report["outline_bbox"] == off.report["outline_bbox"]


def test_a_board_without_a_crystal_legalizes_once(monkeypatch):
    parts = [{"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
             {"ref": "C1", "value": "100n", "footprint": "0402"}]
    nets = [{"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]}]
    c = parse_spec({"board": {"layers": 2}, "parts": parts, "nets": nets})
    real, calls = pc.legalize_with_preseat, []

    def spy(*a, run, **k):
        def counted(held):
            calls.append(held)
            return run(held)
        return real(*a, run=counted, **k)

    monkeypatch.setattr(pc, "legalize_with_preseat", spy)
    pl = _place(c)
    assert len(calls) == 1
    assert "crystals_preseated" not in pl.report
