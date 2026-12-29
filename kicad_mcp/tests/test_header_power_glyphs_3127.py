"""SR-3127 — power pins side by side on a header are drawn facing their pins.

The sheet is three parts: J1 (a 1x4 header, pins facing left on a 2.54 mm pitch,
carrying ``+3V3``, ``GND``, ``+5V``, ``GND``) and one decoupler per rail. Measured
on it, on main 820e81f3:

1. ``_place_power_keepout`` places both rails' glyphs first, then J1.2's ``GND``:
   all 20 candidates are refused, every one ``fp:power`` — the placer's box for a
   glyph on a sideways pin is 3.4 mm tall and the rows are 2.54 mm apart. The
   glyph stays on its bare pin.
2. ``GND``'s PWR_FLAG is emitted on that glyph at rot 0, its diamond 2.54 mm up:
   on pin 1's ``+3V3`` wire. That flag is the shipped LETHAL
   (``wire_over_power_glyph``); the glyph itself is turned back into its pin.
3. The box is half the cause. Made 2.4 mm tall, it lets the ``GND`` onto a
   2.54 mm stub and the sheet ships 2 LETHAL: the rot-0 ``+5V`` arrow on pin 3
   rises 2.54 mm from its stub's end, into pin 2's row. No rot-0 glyph on a
   sideways pin leaves its neighbour's row free at this pitch.

So a sideways glyph the legacy search leaves without a spot has its run re-picked
on straight stubs, each glyph turned to face its pin and checked on drawn ink
(``layer1_geometry/glyph_face_pin_fallback.py``).
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_face_pin_fallback as fpf
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

from .test_power_glyph_into_own_pin_2015 import _into_pin as _into_pin_2015
from .test_power_glyph_into_own_pin_2015 import _spec as _spec_2015

_C = "Capacitor_SMD:C_0603_1608Metric"
_SPEC = {
    "board": {"layers": 2, "size_mm": [60, 42], "origin_mm": [0, 0]},
    "parts": [
        {"ref": "C1", "value": "100n", "symbol": "Device:C", "footprint": _C},
        {"ref": "C2", "value": "100n", "symbol": "Device:C", "footprint": _C},
        {"ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x04",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
         "role": "connector"},
    ],
    "nets": [
        {"name": "+3V3", "nodes": [["C1", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["J1", "2"], ["J1", "4"]]},
        {"name": "+5V", "nodes": [["C2", "1"], ["J1", "3"]]},
    ],
}
_LEFT = (-1.0, 0.0)


def _ink_overlap(a: PowerSym, b: PowerSym) -> float:
    ra, _ = pgr._glyph_ink_rects(a.net, a.sym_at, int(a.rotation))
    rb, _ = pgr._glyph_ink_rects(b.net, b.sym_at, int(b.rotation))
    return sum(fpf._area(x, y) for x in ra for y in rb)


def _header(nets=("+3V3", "+5V", "GND", "GND"), rows=(0, 2, 1, 3), ref="J1"):
    """The header's glyphs in the order the placer meets them on the SR-3127 sheet
    (rails first), pin tips at x=130.81 facing left, 2.54 mm apart."""
    syms = [PowerSym(at=(130.81, 102.87 + 2.54 * r), net=n, outward=_LEFT)
            for n, r in zip(nets, rows, strict=True)]
    owner = {id(p): (ref, str(r + 1)) for p, r in zip(syms, rows, strict=True)}
    return syms, owner


def _place(syms, owner, occ=None):
    pgr._place_power_keepout(syms, occ if occ is not None else Occupancy(), owner)
    return syms


def _reordered() -> dict:
    """GND, +5V, GND, +3V3 on pins 1-4 (main: 1 LETHAL ``inter_net_power_symbol_overlap``)."""
    spec = copy.deepcopy(_SPEC)
    spec["nets"] = [
        {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["J1", "1"], ["J1", "3"]]},
        {"name": "+5V", "nodes": [["C2", "1"], ["J1", "2"]]},
        {"name": "+3V3", "nodes": [["C1", "1"], ["J1", "4"]]},
    ]
    return spec


def _six_pin() -> dict:
    """The same four pins on a 1x6 with an I2C pair below them and two pull-ups
    (main: 1 LETHAL ``wire_over_power_glyph``)."""
    spec = copy.deepcopy(_SPEC)
    spec["parts"][2].update(
        symbol="Connector_Generic:Conn_01x06",
        footprint="Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical")
    spec["parts"] += [{"ref": r, "value": "4k7", "symbol": "Device:R",
                       "footprint": "Resistor_SMD:R_0603_1608Metric"} for r in ("R1", "R2")]
    spec["nets"][0]["nodes"] += [["R1", "1"], ["R2", "1"]]
    spec["nets"] += [{"name": "SDA", "nodes": [["J1", "5"], ["R1", "2"]]},
                     {"name": "SCL", "nodes": [["J1", "6"], ["R2", "2"]]}]
    return spec


@pytest.mark.parametrize("make", [lambda: copy.deepcopy(_SPEC), _reordered, _six_pin],
                         ids=["issue_fixture", "reordered", "six_pin"])
def test_the_header_ships_no_lethal_in_either_lens(tmp_path, make):
    spec = make()
    res = _run_once(copy.deepcopy(spec))
    path = tmp_path / "hdr.kicad_sch"
    path.write_text(gh._serialize(res))
    sc = score_schematic(path, spec=spec)
    assert [(v.kind.value, v.description) for v in sc.lethal] == []
    assert diagnose(path, spec)["lex"][0] == 0
    # no power pin of J1 is left with its glyph on the bare pin
    j1 = [ps for ps in res.geometry.power_symbols if ps.outward[0] != 0]   # sideways
    assert len(j1) == 4 and all(ps.stub for ps in j1)


def test_the_legacy_search_refuses_every_spot_between_two_placed_rails(monkeypatch):
    """The measured cause, held: without the fallback the third glyph of the run
    has no spot and sits on its bare pin."""
    monkeypatch.setattr(fpf, "face_run", lambda *a, **k: False)
    syms, owner = _header()
    _place(syms, owner)
    gnd2 = syms[2]
    assert gnd2.sym_at == gnd2.at and not gnd2.stub


def test_the_run_is_redrawn_facing_its_pins():
    syms, owner = _header()
    _place(syms, owner)
    v33, v5, gnd2, gnd4 = syms
    for ps in (v33, v5, gnd2):
        assert ps.stub and len(ps.stub) == 2                       # one straight stub
        assert ps.sym_at[1] == pytest.approx(ps.at[1])             # along its own row
        assert int(ps.rotation) == fpf.face_pin_rotation(ps.net, ps.outward)
    assert gnd4.stub                                               # the last pin too
    for i, a in enumerate(syms):
        for b in syms[i + 1:]:
            assert _ink_overlap(a, b) <= pgr._INK_TOL_MM2, (a.net, a.at, b.net, b.at)


def test_a_rot0_neighbour_stands_in_the_row_the_box_calls_clear():
    """Why the box alone is not the fix: the legacy spot of pin 3's ``+5V`` puts
    its arrow in pin 2's row, so a facing ``GND`` there is refused on ink until
    the neighbour is turned too."""
    syms, owner = _header()
    v33, v5, gnd2, _ = syms
    occ = Occupancy()
    pgr._place_power_keepout([v33, v5], occ, owner)
    assert int(v5.rotation) == 0
    assert fpf.pick_facing_pin(gnd2, occ, owner[id(gnd2)], [v33, v5],
                               fp_hard=pgr._PWR_FP_HARD_KINDS) is None


def test_a_glyph_with_a_legacy_spot_never_reaches_the_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(fpf, "face_run", lambda *a, **k: calls.append(a) or False)
    syms, owner = _header(nets=("+3V3", "GND"), rows=(0, 3))      # 7.62 mm apart
    _place(syms, owner)
    assert calls == []
    assert all(int(ps.rotation) == 0 and ps.stub for ps in syms)


def test_no_facing_spot_leaves_the_bare_pin_and_the_run_as_placed():
    """A body across the whole fan: nothing is clear facing the pin either, so
    the glyph stays on its pin and the two placed rails are not touched."""
    def run(wall: bool):
        syms, owner = _header()
        occ = Occupancy()
        if wall:                                   # across pin 2's row only
            occ.add((115.0, 105.0, 129.5, 105.8), kind="body", key="U9")
        _place(syms, owner, occ)
        return syms

    syms = run(True)
    gnd2 = syms[2]
    assert gnd2.sym_at == gnd2.at and not gnd2.stub
    assert all(int(ps.rotation) == 0 for ps in syms[:2])


def test_a_preplaced_glyph_is_not_moved():
    """A glyph another planner already stubbed (``sym_at`` set) is in the run's
    way or not, but never re-picked."""
    syms, owner = _header()
    v33 = syms[0]
    v33.sym_at, v33.stub = (128.27, 102.87), [v33.at, (128.27, 102.87)]
    _place(syms, owner)
    assert v33.sym_at == (128.27, 102.87) and int(v33.rotation) == 0


def test_run_of_chains_by_pitch_on_one_side_of_one_part():
    syms, owner = _header()
    far = PowerSym(at=(130.81, 102.87 + 2.54 * 6), net="GND", outward=_LEFT)
    other = PowerSym(at=(130.81, 102.87 + 2.54), net="GND", outward=_LEFT)
    owner[id(far)], owner[id(other)] = ("J1", "7"), ("J9", "2")
    placed = [syms[0], syms[1], far, other]
    run = fpf.run_of(syms[2], owner[id(syms[2])], placed, owner, 3.4)
    assert [id(q) for q in run] == [id(syms[0]), id(syms[1])]


def test_a_run_of_one_net_is_left_as_placed(monkeypatch):
    """Eight GND pins on a regulator are not a header: a bare pin there can hit no
    other net's wire, and redrawing such runs moved tps546c23 for the worse
    (eyeball HARD 2 -> 5). Only a run that mixes nets is redrawn."""
    def run():
        syms, owner = _header(nets=("GND",) * 4)
        _place(syms, owner)
        return [(p.sym_at, p.stub, p.rotation) for p in syms]

    with_fallback = run()
    monkeypatch.setattr(fpf, "face_run", lambda *a, **k: False)
    assert with_fallback == run()
    assert any(not stub for _at, stub, _rot in with_fallback)   # it did fall back


# --- SR-2015's sheets: the placer now does what the pierce pass had to repair ----

#: (mirror, rotation, label_outward_justify) and main's LETHAL count on that pose
#: with the fallback held off, production lens (measured at 820e81f3).
# Two poses read 2 here until #915 (two power glyphs on each other, twice). With
# #915's PWR_FLAG placement they read 0 without the fallback too; why was not traced.
_POSES_2015 = [(None, 0, False, 0), ("y", 0, False, 0), ("x", 0, False, 0),
               ("y", 180, False, 0), (None, 0, True, 1), ("y", 0, True, 1),
               ("x", 180, True, 1)]


@pytest.mark.parametrize("mirror, rotation, loj, lethal_without", _POSES_2015,
                         ids=[f"mirror_{m}_rot_{r}_loj_{int(j)}" for m, r, j, _ in _POSES_2015])
def test_the_2015_headers_ship_clean(tmp_path, monkeypatch, mirror, rotation, loj,
                                     lethal_without):
    """J3 (1x6, GND and +5V on its last two pins) and J4 (1x3: +5V, GND, +3V3)
    in the seven poses SR-2015 measured. With the fallback every pose ships 0
    LETHAL in both lenses and no glyph drawn back along its pin; without it, the
    counts above (the pierce pass's repairs leave 1 LETHAL on three poses)."""
    def ship(name):
        spec = _spec_2015(mirror, rotation)
        res = _run_once(copy.deepcopy(spec), label_outward_justify=loj)
        path = tmp_path / f"{name}.kicad_sch"
        path.write_text(gh._serialize(res))
        return res, len(score_schematic(path, spec=spec).lethal), diagnose(path, spec)["lex"][0]

    res, prod, eye = ship("on")
    assert (prod, eye) == (0, 0)
    assert _into_pin_2015(res) == []
    monkeypatch.setattr(fpf, "face_run", lambda *a, **k: False)
    assert ship("off")[1] == lethal_without


# --- SR-3076 / SR-2815: a re-picked glyph takes its PWR_FLAG with it -----------------

def test_a_repicked_glyphs_own_flag_is_not_left_on_its_old_lead():
    """In the pipeline the placer runs before the flag stage, so no glyph has a
    flag yet. Called on glyphs that do: the ``+5V`` glyph is re-picked onto a
    straight stub, and a flag hung from where its old lead ended would be on a
    wire to bare paper. It goes back onto the glyph."""
    syms, owner = _header()
    v5 = syms[1]
    v5.flag_at, v5.flag_stub = (128.27, 118.11), [(128.27, 110.49), (128.27, 118.11)]
    _place(syms, owner)
    assert v5.stub and int(v5.rotation) == fpf.face_pin_rotation("+5V", _LEFT)
    on_lead = v5.flag_at is not None and any(
        abs(v5.flag_stub[0][0] - x) < 0.05 and abs(v5.flag_stub[0][1] - y) < 0.05
        for x, y in v5.stub)
    assert v5.flag_at is None or on_lead


def test_a_flag_bonded_at_a_repicked_glyphs_anchor_rides_it(monkeypatch):
    syms, owner = _header()
    rider = PowerSym(at=(150.0, 100.0), net="+5V", outward=(0.0, -1.0),
                     sym_at=(150.0, 97.46), stub=[(150.0, 100.0), (150.0, 97.46)])
    owner[id(rider)] = ("C2", "1")
    v5, gnd2 = syms[1], syms[2]
    occ = Occupancy()
    pgr._place_power_keepout([syms[0], v5, rider], occ, owner)
    old = v5.sym_at
    rider.flag_at, rider.flag_stub = old, [old]            # bonded at v5's anchor
    done = [syms[0], v5, rider]
    assert fpf.face_run(gnd2, occ, owner[id(gnd2)], done, {id(syms[0]), id(v5)}, owner,
                        fp_hard=pgr._PWR_FP_HARD_KINDS)
    assert v5.sym_at != old or int(v5.rotation) != 0
    assert rider.flag_at == v5.sym_at and rider.flag_stub == [v5.sym_at]


@pytest.mark.parametrize("make", [lambda: copy.deepcopy(_SPEC), _reordered, _six_pin],
                         ids=["issue_fixture", "reordered", "six_pin"])
def test_no_flag_ships_on_a_dead_lead(make):
    from kicad_mcp.authoring.sch_gd.verification.flag_attach import detached_power_flags
    res = _run_once(make())
    assert detached_power_flags(gh._serialize(res)) == []
