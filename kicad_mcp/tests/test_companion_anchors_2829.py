"""SR-2829 — a crystal's load caps and a reset / enable cap get an anchor.

SR-2709 stopped inferring these caps as supply decouplers, which left them with
no anchor: on the three SR-2549 BGA fixtures with every ``decouples`` stripped
the cascade packed them 16-32 mm (pad to pad) from the pin they serve. They are
now seated next to the crystal pad / IC pin on their net through the
relative-anchor pass, and stay out of the decoupler report.
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.companion_infer import infer_companion_anchors
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.constraints import Constraint, Constraints

BGA = Path(__file__).parent / "datasets" / "bga_2549"
FIXTURES = sorted(p.name for p in BGA.glob("*.spec.json"))
# Load cap to its crystal pad, measured after the fix: 2.17-2.67 mm; before
# it, 15.7-24.4 mm.
NEAR_MM = 4.0
# A reset cap is seated only where it is legal as the board stands (nothing
# else moves for it); beside a BGA ringed by its decouplers the nearest legal
# spot is up to the 5 mm search radius away. Before: 20.0-32.4 mm.
NEAR_CONTROL_MM = 5.0


def _toy(nets, parts=None):
    parts = parts or [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "Y1", "value": "8MHz", "footprint": "0805"},
        {"ref": "C1", "value": "100n", "footprint": "0603"},
        {"ref": "C2", "value": "20p", "footprint": "0603"},
        {"ref": "C3", "value": "100n", "footprint": "0603"},
    ]
    return parse_spec({"board": {"layers": 2}, "parts": parts, "nets": nets})


_NETS = [
    {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
    {"name": "XI", "nodes": [["U1", "2"], ["Y1", "1"], ["C2", "1"]]},
    {"name": "NRST", "nodes": [["U1", "3"], ["C3", "1"]]},
    {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                              ["Y1", "2"]]},
]


def test_crystal_and_reset_caps_are_inferred_as_companions_not_supplies():
    c = _toy(_NETS)
    assert infer_companion_anchors(c.parts, c.nets, None) == {
        "C2": ("crystal", "Y1", "1"), "C3": ("control", "U1", "3")}


def test_a_recipe_owns_its_companions():
    c = _toy(_NETS)
    cons = Constraints(version=1, path=Path("."), fixed={
        "C1": Constraint(ref="C1", relative_to="U1", relative_pin="8")})
    assert infer_companion_anchors(c.parts, c.nets, cons) == {}


def test_declared_decouples_and_pinned_caps_are_left_alone():
    parts = [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "Y1", "value": "8MHz", "footprint": "0805"},
        {"ref": "C2", "value": "20p", "footprint": "0603", "decouples": "U1.2"},
        {"ref": "C3", "value": "100n", "footprint": "0603"},
    ]
    nets = [{"name": n["name"], "nodes": [nd for nd in n["nodes"] if nd[0] != "C1"]}
            for n in _NETS if n["name"] != "+3V3"]
    c = _toy(nets, parts)
    cons = Constraints(version=1, path=Path("."), fixed={
        "C3": Constraint(ref="C3", x_mm=10.0, y_mm=10.0)})
    assert infer_companion_anchors(c.parts, c.nets, cons) == {}


def _stripped(name: str):
    d = json.loads((BGA / name).read_text())
    for p in d["parts"]:
        p.pop("decouples", None)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = parse_spec(d, strict=False)
        return c, place_board(c)


def test_a_seat_never_moves_another_part():
    """Seating the companions must not move any other part (SR-2865 CI: a second
    legalize after seating moved SR-1917's hub ring and SR-2072's held parts).
    Since SR-2848 the pass also seats the crystal, which counts as seated.
    SR-2879's pre-legalize trial (which re-packs the board, and is held to no
    worse instead) is held off in both runs: this is the post-legalize seat."""
    import kicad_mcp.authoring.pcb.placer_cascade as pc
    name = "bga100_stm32f103.spec.json"
    real, real_pre = pc.seat_oscillators, pc.legalize_with_preseat
    pc.legalize_with_preseat = lambda *a, run, fixed=frozenset(), **k: (
        {}, run(frozenset(fixed)))
    try:
        _c0, on = _stripped(name)
        pc.seat_oscillators = lambda *a, **k: ({}, {})
        _c, off = _stripped(name)
    finally:
        pc.seat_oscillators, pc.legalize_with_preseat = real, real_pre
    comp = set(on.report["companions_inferred"]) | set(on.report["crystals_seated"])
    moved = {r for r in on.positions
             if r not in comp and on.positions[r] != off.positions[r]}
    assert comp and not moved, sorted(moved)


@pytest.fixture(scope="module", params=FIXTURES)
def placed(request):
    return _stripped(request.param)


def _pad_dist(c, pl, cap, anchor, anchor_pad, net):
    by_ref = {p.ref: p for p in c.parts}

    def pads(r):
        return geom.pad_world_positions(by_ref[r], at=pl.positions[r],
                                        rot_deg=pl.rotations.get(r, by_ref[r].rotation_deg))
    cap_pad = next(str(pd) for r, pd in net.nodes if r == cap)
    return math.dist(pads(cap)[cap_pad], pads(anchor)[anchor_pad])


def test_load_caps_sit_at_their_crystal_pad_and_the_nrst_cap_at_its_ball(placed):
    c, pl = placed
    seen = {}
    for n in c.nets:
        if n.name not in ("NRST", "OSC_IN", "OSC_OUT"):
            continue
        anchor = "Y" if n.name != "NRST" else "U"
        (cap,) = [r for r, _ in n.nodes if r.startswith("C")]
        (tgt,) = [(r, pd) for r, pd in n.nodes if r.startswith(anchor)]
        bound = NEAR_MM if anchor == "Y" else NEAR_CONTROL_MM
        seen[cap] = (round(_pad_dist(c, pl, cap, *tgt, n), 2), bound)
    assert len(seen) == 3, seen
    assert all(d <= bound + 1e-6 for d, bound in seen.values()), seen
    rep = pl.report["companions_inferred"]
    assert set(rep) == set(seen), rep
    assert {v["kind"] for v in rep.values()} == {"crystal", "control"}


def test_companions_are_not_decouplers_and_nothing_overlaps(placed):
    _c, pl = placed
    comp = set(pl.report["companions_inferred"])
    rep = pl.report
    assert not comp & set(rep["decouples_inferred"])
    assert not comp & set(rep.get("decoupler_distances") or {})
    assert not comp & set(rep.get("decouplers_far") or {})
    assert pl.score.courtyard_overlaps == []
