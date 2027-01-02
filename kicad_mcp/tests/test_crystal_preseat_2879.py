"""SR-2879 — the crystal is tried at its OSC pin pair BEFORE the legalize.

SR-2848 seats Y1 after the legalize, only where legal as the board stands, and on
the three stripped SR-2549 BGA fixtures the longer Y1 pad-to-OSC-ball leg stayed
at 8.4 / 6.4 / 7.4 mm: by then U1's decouplers ring the balls and nothing moves
for the crystal. ``legalize_with_preseat`` also runs a trial arm: Y1 seated
against U1 + the fixed parts alone, its SR-2829 companions seated next to it,
and Y1, U1 and those companions pinned for the legalize. The trial arm is kept
only when it keeps every companion seat, its bounding box is no worse, and its
HPWL is no worse or, where the crystal gets closer, up to 2 % worse (#42, the
owner's bound); otherwise the plain arm stands, byte for byte.

Measured (longer leg, HPWL): bga100 8.40 -> 5.75 mm (U1-only floor 5.6) and
1118 -> 997, every decoupler but the NRST cap closer; ufbga81 7.35 -> 4.35 mm
for HPWL 619 -> 628 (rejected until #42); bga216's trial is rejected (HPWL
+65 %, board 4 mm taller).
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

import kicad_mcp.authoring.pcb.crystal_seat as cs
import kicad_mcp.authoring.pcb.placer_cascade as pc
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

BGA = Path(__file__).parent / "datasets" / "bga_2549"
FIXTURES = sorted(p.name for p in BGA.glob("*.spec.json"))
# bga100's longer leg: 8.4 mm on SR-2848 alone, 5.75 with the trial kept.
BGA100_LEG_MM = 6.0
# ufbga81's: 7.35 mm on the plain legalize, 4.35 since #42.
UFBGA81_LEG_MM = 4.4
KEPT = ("bga100_stm32f103.spec.json", "ufbga81_stm32u073_hdi.spec.json")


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


def test_ufbga81_pays_a_little_wire_for_a_closer_crystal():
    c = _spec("ufbga81_stm32u073_hdi.spec.json")
    pl = _place(c)
    row = pl.report["crystals_preseated"]["Y1"]
    assert 0 < row["hpwl_change_pct"] <= 2.0
    assert _longer_leg(c, pl) <= UFBGA81_LEG_MM


def _trial(monkeypatch, *, pct=0.0, leg=-1.0, wider=0.0, others=()):
    """``{"Y1"}`` when ``legalize_with_preseat`` keeps a trial arm that differs from the plain
    one by ``pct`` % of HPWL, ``leg`` mm of Y1's longer leg, ``wider`` mm of outline, and the
    legs of the ``others``; an empty set when it goes back to the plain arm."""
    plain_legs = {"Y1": 7.0, **{f"Y{n}": 5.0 for n, _d in enumerate(others, 2)}}
    trial_legs = {"Y1": 7.0 + leg, **{f"Y{n}": 5.0 + d for n, d in enumerate(others, 2)}}
    keys = iter([(600.0, 40.0, 30.0), (600.0 * (1 + pct / 100), 40.0 + wider, 30.0)])
    legs = iter([plain_legs, trial_legs])
    monkeypatch.setattr(cs, "infer_crystal_anchors", lambda *_a: {"Y1": ("U1", ())})
    monkeypatch.setattr(cs, "_preseat", lambda *_a, **_k: {"Y1": {"ic": "U1"}})
    monkeypatch.setattr(cs, "_preseat_companions", lambda *_a, **_k: frozenset({"Y1", "U1"}))
    monkeypatch.setattr(cs, "_arm_key", lambda *_a: next(keys))
    hpwls = iter([600.0, 600.0 * (1 + pct / 100)])
    monkeypatch.setattr(cs, "_hpwl", lambda *_a: next(hpwls), raising=False)
    monkeypatch.setattr(cs, "_longer_legs", lambda *_a: next(legs), raising=False)
    positions = {"Y1": (0.0, 0.0)}

    def run(held):
        positions["Y1"] = (1.0, 0.0) if "Y1" in held else (9.0, 0.0)
        return {}, {}
    cfg = SimpleNamespace(infer_decouples=True, grid_mm=0.5)
    seats, _out = cs.legalize_with_preseat([], [], None, {}, positions, {}, cfg, run=run,
                                           boxes=({}, {}, {}, {}))
    assert positions["Y1"] == ((1.0, 0.0) if seats else (9.0, 0.0))
    return set(seats)


@pytest.mark.parametrize(("arm", "kept"), [
    ({"pct": 1.7}, True),
    ({"pct": 2.0}, True),                                  # exactly at the bound
    ({"pct": 2.001}, False),                               # just over it
    ({"pct": 1.7, "leg": 0.0}, False),                     # the crystal no closer
    ({"pct": 1.7, "leg": 0.5}, False),                     # … or farther
    ({"pct": 0.0, "leg": 0.0}, True),                      # no cost: as before #42
    ({"pct": -5.0, "leg": 0.5}, True),
    ({"pct": 1.7, "wider": 0.01}, False),                  # the outline may not pay
    ({"pct": -5.0, "wider": 0.01}, False),
    ({"pct": 1.7, "others": (0.0,)}, True),                # one closer, the other where it was
    ({"pct": 1.7, "others": (0.1,)}, False),               # … or farther from its pins
], ids=str)
def test_the_edges_of_what_a_closer_crystal_may_cost(monkeypatch, arm, kept):
    assert _trial(monkeypatch, **arm) == ({"Y1"} if kept else set())


OSC4 = Path(__file__).parents[2] / "experiments/authoring_ab_1792/judging/osc4_3000"


@pytest.mark.parametrize(("name", "without"), [
    ("cc2500", ("C4", "C10")),                             # 3.41 -> 3.44 mm for 0.2 % of wire
    ("cy7c68013a", ("C3", "C6")),                          # 4.25 -> 3.93 mm, but 2.2 % of wire
])
def test_the_rule_holds_on_the_finished_board(monkeypatch, name, without):
    """The snap to the 0.5 mm grid comes after the trial, and can undo a gain of a few
    hundredths or add to the wire."""
    [path] = OSC4.rglob(f"{name}.spec.json")
    d = json.loads(path.read_text())
    d["parts"] = [p for p in d["parts"] if p["ref"] not in without]
    for net in d["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n[0] not in without]
    c = parse_spec(d, strict=False)
    on = _place(c)
    monkeypatch.setattr(pc, "legalize_with_preseat", _plain_legalize)
    off = _place(parse_spec(d, strict=False))
    if on.score.hpwl > off.score.hpwl + 1e-6:
        assert on.score.hpwl <= 1.02 * off.score.hpwl + 1e-6
        assert _longer_leg(c, on) < _longer_leg(c, off)


def test_the_trial_is_never_worse(arms):
    _name, c, on, off = arms
    assert on.score.courtyard_overlaps == []
    leg, plain_leg = _longer_leg(c, on), _longer_leg(c, off)
    assert on.score.hpwl <= off.score.hpwl * (1.02 if leg < plain_leg else 1.0) + 1e-6
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = (on.report["outline_bbox"],
                                                  off.report["outline_bbox"])
    assert ax1 - ax0 <= bx1 - bx0 + 1e-6 and ay1 - ay0 <= by1 - by0 + 1e-6
    assert set(on.report["companions_inferred"]) >= set(off.report["companions_inferred"])
    assert leg <= plain_leg + 1e-6


def test_a_rejected_trial_leaves_the_plain_board_untouched(arms):
    name, _c, on, off = arms
    assert ("crystals_preseated" in on.report) == (name in KEPT)
    if name in KEPT:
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
