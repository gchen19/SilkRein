"""SR-2848 — a crystal is seated at the IC pin pair it oscillates.

SR-2829 anchored a crystal's load caps to the crystal; the crystal itself still
landed wherever the cascade packed it. On the three SR-2549 BGA fixtures with
every ``decouples`` stripped, the longer of Y1's two pad-to-OSC-ball legs was
18.4 mm (bga100_stm32f103, Y1 below U1), 9.7 mm and 9.3 mm. It is now seated
between the OSC pin pair, where legal as the board stands, before its load caps
(which anchor to it). No other part moves.

Why the bound is not ~4 mm: Y1 is a 3225 4-pad crystal whose signal pads are
DIAGONAL, so its far pad is 1.6-2.2 mm further from the BGA than its near one,
and the BGA keeps a routing-channel ring. With U1 as the ONLY obstacle the best
longer leg on the grid is 5.6 / 4.9 / 4.6 mm; with the board as it stands
(U1's decouplers ring the balls, and the seat may not grow the board
outline) it is 8.4 / 6.4 / 7.4 mm.
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.crystal_seat import infer_crystal_anchors
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.constraints import Constraint, Constraints

BGA = Path(__file__).parent / "datasets" / "bga_2549"
FIXTURES = sorted(p.name for p in BGA.glob("*.spec.json"))
# Longer Y1 pad-to-ball leg: before 18.4 / 9.7 / 9.3 mm, after 8.4 / 6.4 / 7.4.
LEG_MM = 8.5
LOAD_CAP_MM = 4.0


def _toy(nets):
    parts = [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "U2", "value": "BUF", "footprint": "SOIC-8"},
        {"ref": "Y1", "value": "8MHz", "footprint": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"},
    ]
    return parse_spec({"board": {"layers": 2}, "parts": parts, "nets": nets})


_NETS = [
    {"name": "XI", "nodes": [["U1", "2"], ["Y1", "1"]]},
    {"name": "XO", "nodes": [["U1", "3"], ["Y1", "3"], ["U2", "1"]]},
    {"name": "GND", "nodes": [["U1", "4"], ["Y1", "2"], ["Y1", "4"], ["U2", "4"]]},
]


def test_a_crystal_on_two_pins_of_one_ic_is_anchored_between_them():
    c = _toy(_NETS)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {
        "Y1": ("U1", (("1", "2"), ("3", "3")))}


def test_a_crystal_split_across_two_ics_is_not_anchored():
    nets = [dict(n) for n in _NETS]
    nets[0] = {"name": "XI", "nodes": [["U2", "2"], ["Y1", "1"]]}
    nets[1] = {"name": "XO", "nodes": [["U1", "3"], ["Y1", "3"]]}
    c = _toy(nets)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {}


def test_a_recipe_board_and_a_pinned_crystal_are_left_alone():
    c = _toy(_NETS)
    recipe = Constraints(version=1, path=Path("."), fixed={
        "U2": Constraint(ref="U2", relative_to="U1", relative_pin="8")})
    pinned = Constraints(version=1, path=Path("."), fixed={
        "Y1": Constraint(ref="Y1", x_mm=10.0, y_mm=10.0)})
    assert infer_crystal_anchors(c.parts, c.nets, recipe) == {}
    assert infer_crystal_anchors(c.parts, c.nets, pinned) == {}


def _spec(name):
    d = json.loads((BGA / name).read_text())
    for p in d["parts"]:
        p.pop("decouples", None)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return parse_spec(d, strict=False)


def _place(c, **cfg):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return place_board(c, config=BoardPlacerConfig(**cfg) if cfg else None)


def _plain_legalize(*_a, run, fixed=frozenset(), **_k):
    """SR-2879's pre-legalize trial, switched off: the plain legalize only."""
    return {}, run(frozenset(fixed))


@pytest.fixture(scope="module", params=FIXTURES)
def pair(request):
    """``(circuit, with the crystal seats, without them)`` on one stripped
    fixture. "Without" turns off both SR-2848's seat and SR-2879's pre-legalize
    trial, so it is the board as the cascade packed it."""
    import kicad_mcp.authoring.pcb.crystal_seat as cs
    import kicad_mcp.authoring.pcb.placer_cascade as pc
    c = _spec(request.param)
    on = _place(c)
    real, real_pre = cs.seat_crystals, pc.legalize_with_preseat
    cs.seat_crystals = lambda *a, **k: {}
    pc.legalize_with_preseat = _plain_legalize
    try:
        off = _place(c)
    finally:
        cs.seat_crystals, pc.legalize_with_preseat = real, real_pre
    return c, on, off


def _seated(pl) -> set[str]:
    return set(pl.report.get("crystals_seated", {})) | set(
        pl.report.get("crystals_preseated", {}))


def _pads(c, pl, ref):
    p = next(q for q in c.parts if q.ref == ref)
    return geom.pad_world_positions(p, at=pl.positions[ref],
                                    rot_deg=pl.rotations.get(ref, p.rotation_deg))


def _osc_legs(c, pl):
    """``{net: (Y1 pad to OSC ball, [load cap pad to Y1 pad])}``."""
    out = {}
    for n in c.nets:
        ys = [(r, pd) for r, pd in n.nodes if r == "Y1"]
        us = [(r, pd) for r, pd in n.nodes if r.startswith("U")]
        if not ys or not us or n.name.startswith("GND"):
            continue
        y = _pads(c, pl, "Y1")[ys[0][1]]
        caps = [math.dist(_pads(c, pl, r)[pd], y) for r, pd in n.nodes if r.startswith("C")]
        out[n.name] = (math.dist(y, _pads(c, pl, us[0][0])[us[0][1]]), caps)
    return out


def test_the_crystal_sits_at_its_osc_balls_and_its_caps_follow(pair):
    c, on, off = pair
    now, was = _osc_legs(c, on), _osc_legs(c, off)
    assert len(now) == 2, now
    assert max(v[0] for v in now.values()) <= LEG_MM, now
    assert max(v[0] for v in now.values()) < max(v[0] for v in was.values()), (now, was)
    assert all(d <= LOAD_CAP_MM for v in now.values() for d in v[1]), now
    assert _seated(on) == {"Y1"}


def test_only_the_crystal_and_its_load_caps_move_and_nothing_overlaps(pair):
    """SR-2848's post-legalize seat moves nothing else. (SR-2879's pre-legalize
    trial, where it is kept, re-packs the board around the crystal — it is held
    to an outline no worse and at most 2 % of HPWL (#42) instead, in
    test_crystal_preseat_2879.)"""
    _c, on, off = pair
    loads = {r for r, v in on.report["companions_inferred"].items()
             if v["to"].startswith("Y1.")}
    moved = {r for r in on.positions
             if (on.positions[r], on.rotations.get(r)) != (off.positions[r], off.rotations.get(r))}
    if "crystals_preseated" not in on.report:
        assert moved <= {"Y1"} | loads, sorted(moved - {"Y1"} - loads)
        assert on.score.hpwl <= off.score.hpwl + 1e-6
    assert on.score.courtyard_overlaps == []
    assert on.score.hpwl <= off.score.hpwl * 1.02 + 1e-6


def test_infer_decouples_off_leaves_the_crystal_where_the_cascade_put_it():
    c = _spec(FIXTURES[0])
    pl = _place(c, infer_decouples=False)
    assert "crystals_seated" not in pl.report
    assert "crystals_preseated" not in pl.report


def test_the_seat_does_not_grow_the_board(pair):
    _c, on, off = pair
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = (on.report["outline_bbox"],
                                                  off.report["outline_bbox"])
    assert ax1 - ax0 <= bx1 - bx0 + 1e-6 and ay1 - ay0 <= by1 - by0 + 1e-6
    if "crystals_preseated" not in on.report:
        assert on.report["outline_bbox"] == off.report["outline_bbox"]


def test_a_load_cap_that_finds_no_seat_is_never_left_under_the_crystal(monkeypatch):
    """The crystal's own load caps do not block its seat because they are
    re-seated next to it; when one is declined anyway, the pass is undone and
    re-run with the caps as obstacles. Forced here: a load cap is parked on the
    crystal's best seat before the crystal is placed, then declined. (SR-2879's
    pre-legalize trial is held off: this is SR-2848's post-legalize undo path.)"""
    import kicad_mcp.authoring.pcb.placer_cascade as pc
    from kicad_mcp.authoring.pcb import companion_infer as ci
    monkeypatch.setattr(pc, "legalize_with_preseat", _plain_legalize)
    c = _spec("bga100_stm32f103.spec.json")
    seat = _place(c).positions["Y1"]
    real = ci.place_inferred_companions
    loads = {r for r, v in ci.infer_companion_anchors(c.parts, c.nets, None).items()
             if v[0] == "crystal"}
    parked = min(loads)

    def declines_load_caps(*a, skip=frozenset(), **k):
        if parked in skip:               # the reset-cap call, before the crystal
            a[4][parked] = seat
        return real(*a, skip=frozenset(skip) | loads, **k)

    monkeypatch.setattr(ci, "place_inferred_companions", declines_load_caps)
    pl = _place(c)
    # with the cap parked on its best spot no other legal seat beats Y1's
    # legalized pose here, so the re-run declines the seat outright
    assert "crystals_seated" not in pl.report
    assert pl.positions["Y1"] != seat
    assert pl.score.courtyard_overlaps == []
