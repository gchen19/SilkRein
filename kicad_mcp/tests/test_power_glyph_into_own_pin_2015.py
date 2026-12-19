"""SR-2015 — a power glyph sitting on a pin with no stub must not be turned back
along that pin.

Reported on the round-5 arm-E sheet (``rs485_node``): J3, a 1x6 header placed
``mirror: "y"``, shipped pin 5's ``power:GND`` at the pin tip at rot 270 — the
triangle drawn over the pin line and the pin numbers 5/6, pointing into the
part. The report guessed the glyph direction was not mirror-aware.

What was measured:

* ``pin_outward_unit`` is mirror-aware and the glyph's ``outward`` was right,
  ``(1, 0)``. The mirror only decides which way the pin faces.
* The rotation was written by ``refine_glyph_pierce``'s pure-rotation fallback
  (rule ``pure_rotation_keep_stub``). It spins a pierced glyph "away from its
  incoming leg" by trying 180, 270, 90, 0 and keeping the first the score gate
  accepts. A glyph with no stub has one incoming leg, the pin; the rotation
  along −outward draws the body over it. No scored kind prices that (the body
  box ends where the pin starts), so the gate took it.
* 270 is tried before 90, so a pin facing right (a mirrored or 180° header)
  gets the inward rotation as soon as 180 is refused. A pin facing LEFT gets it
  too when 270 — the outward one — is refused: on this file's sheet the
  unmirrored J3 and the never-mirrored J4 both shipped one.
* The glyph is on a bare pin in the first place because the placer left it
  there (SR-2033), and the straight-outward re-face that runs before the fallback
  had been refused for one SOFT: ``wire_over_pin_text`` on a ``Connector_
  Generic`` pin name KiCad does not draw (SR-2002's phantom, in this pass's gate).

The fix put the inward rotation last (#319: taken only to clear a LETHAL), behind two
things: any other rotation the gate accepts, and the outward stubs offered again
with base and candidate both scored without hidden pin names.

SR-3127 note: the placer now gives these headers' bare-pin glyphs a stub itself
(a sideways run that mixes nets is drawn facing its pins), so on this file's
sheets ``refine_glyph_pierce`` has nothing left to repair — every pose records
no rule at all. The pass still guards every glyph the placer does leave on a
bare pin, so this file holds the SR-3127 fallback OFF and keeps measuring the
pass on the sheets it was written for. What these sheets ship WITH the fallback
is asserted in ``test_header_power_glyphs_3127.py``.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.glyph_reface import drawn_extent_table, faces_into_own_pin
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification import golden as gh


@pytest.fixture(scope="module", autouse=True)
def _placer_fallback_off():
    """SR-3127: hold the placer's facing-the-pin fallback off for this module (see
    the module note); module-scoped because the solved sheets are."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_face_pin_fallback as fpf
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(fpf, "face_run", lambda *a, **k: False)
        yield


_R = "Resistor_SMD:R_0603_1608Metric"
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x0{n}_P2.54mm_Vertical"
_CARDINALS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))


def _spec(mirror, rotation):
    """J3 (1x6: +3V3, SDA, SCL, SENS_INT, GND, +5V) with three posed pull-ups,
    and J4 (1x3: +5V, GND, +3V3) far to its right so the rails ship as glyphs."""
    place = {"place": "J3", "relative_to": "sheet", "side": "left",
             "rotation": rotation, "override": True}
    if mirror:
        place["mirror"] = mirror
    return {
        "board": {"layers": 2, "size_mm": [60, 42], "origin_mm": [0, 0]},
        "parts": [
            {"ref": "J3", "value": "SENSOR", "symbol": "Connector_Generic:Conn_01x06",
             "footprint": _HDR.format(n=6), "role": "connector"},
            {"ref": "J4", "value": "PWR", "symbol": "Connector_Generic:Conn_01x03",
             "footprint": _HDR.format(n=3), "role": "connector"},
            *({"ref": r, "value": "4k7", "symbol": "Device:R", "footprint": _R}
              for r in ("R2", "R3", "R4")),
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["J3", "1"], ["R2", "1"], ["R3", "1"],
                                       ["R4", "1"], ["J4", "3"]]},
            {"name": "SDA", "nodes": [["J3", "2"], ["R2", "2"]]},
            {"name": "SCL", "nodes": [["J3", "3"], ["R3", "2"]]},
            {"name": "SENS_INT", "nodes": [["J3", "4"], ["R4", "2"]]},
            {"name": "GND", "nodes": [["J3", "5"], ["J4", "2"]]},
            {"name": "+5V", "nodes": [["J3", "6"], ["J4", "1"]]},
        ],
        "draw": [
            place,
            {"place": "J4", "relative_to": "J3", "side": "right", "gap_mm": 101.6,
             "override": True},
            *({"anchor": f"J3.{pin}", "override": True,
               "chain": [{"gap_mm": gap}, {"shunt_up": ref}, {"label": True}]}
              for pin, gap, ref in ((2, 10.16, "R2"), (3, 22.86, "R3"), (4, 35.56, "R4"))),
        ],
    }


def _solve(mirror, rotation, **kw):
    # SR-1866 made ``label_outward_justify`` default ON for posed specs, and this
    # fixture is posed. Under that lever the outward re-stub is refused on two
    # of these poses (a stub there would add an inter_net_power_symbol_overlap
    # or wire_through_foreign_pin LETHAL), the residue already recorded on
    # SR-2015. Pin the lever OFF so these tests keep measuring the mechanism they
    # were written for; on the arm-E sheet the PR still takes main's default
    # build from 3 into-pin glyphs to 1.
    kw.setdefault("label_outward_justify", False)
    diag = Diagnostics()
    return _run_once(copy.deepcopy(_spec(mirror, rotation)), diag=diag, **kw), diag


def _into_pin(res):
    return [(ps.net, tuple(round(v, 2) for v in ps.at), int(ps.rotation))
            for ps in res.geometry.power_symbols
            if faces_into_own_pin(ps, ps.rotation)]


def _rules(diag):
    return [r.rule for r in diag.records if r.component == "glyph_pierce_refine"]


def _lethal(res, tmp_path, name):
    sch = tmp_path / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, **gh.SERIALIZE_KW,
                      driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    return score_schematic(sch).to_dict()["summary"]["lethal"]


# --- the predicate -----------------------------------------------------------

@pytest.mark.parametrize("net, lib", [("GND", None), ("+5V", None),
                                      ("VREF_X", None), ("GND", "power:PWR_FLAG")])
@pytest.mark.parametrize("outward", _CARDINALS)
def test_exactly_the_rotation_drawn_back_along_the_pin_is_refused(net, lib, outward):
    """Checked against the box KiCad is modelled to draw, not the table the
    predicate reads: the refused rotation is the one whose glyph body lies on
    the −outward side of the anchor."""
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    at = (100.0, 100.0)
    ps = SimpleNamespace(net=net, lib=lib, at=at, sym_at=None, stub=[], outward=outward)
    refused = [r for r in (0, 90, 180, 270) if faces_into_own_pin(ps, r)]
    assert len(refused) == 1
    drawn = lib or power_symbol_for(net) or "power:PWR_FLAG"
    box = bboxes_for_power_symbol_rotations(net, at, lib_id=drawn)[refused[0]]
    # the body's far edge along −outward is the glyph's depth; along +outward ~0
    far_in = max((at[0] - box[0]) * outward[0], (at[0] - box[2]) * outward[0],
                 (at[1] - box[1]) * outward[1], (at[1] - box[3]) * outward[1])
    far_out = max((box[0] - at[0]) * outward[0], (box[2] - at[0]) * outward[0],
                  (box[1] - at[1]) * outward[1], (box[3] - at[1]) * outward[1])
    assert far_in > 2.0 and far_out < 0.5, (refused, box)


def test_a_net_with_no_rail_glyph_follows_the_flag_it_is_emitted_as():
    """SR-468 emits such a net as a PWR_FLAG, which extends the way a rail does —
    opposite the GND triangle the in-memory model assumes (SR-1632)."""
    assert drawn_extent_table("VREF_X") is drawn_extent_table("+5V")
    assert drawn_extent_table("VREF_X") is not drawn_extent_table("GND")


def test_a_glyph_on_a_stub_is_not_this_predicates_business():
    ps = SimpleNamespace(net="GND", lib=None, at=(10.0, 10.0), sym_at=(12.54, 10.0),
                         stub=[(10.0, 10.0), (12.54, 10.0)], outward=(1.0, 0.0))
    assert not any(faces_into_own_pin(ps, r) for r in (0, 90, 180, 270))
    # ... but a candidate that pulls it back onto the pin is
    assert faces_into_own_pin(ps, 270, sym=ps.at, path=[ps.at])


# --- the sheet ---------------------------------------------------------------

_POSES = [(None, 0), ("y", 0), ("x", 0), ("y", 180)]


@pytest.fixture(scope="module", params=_POSES, ids=lambda p: f"mirror_{p[0]}_rot_{p[1]}")
def solved(request):
    mirror, rotation = request.param
    res, diag = _solve(mirror, rotation)
    return mirror, rotation, res, diag


def test_no_glyph_is_drawn_back_along_its_own_pin(solved):
    """Every pose shipped at least one before the fix — the unmirrored header
    included, which is what rules the mirror out as the cause."""
    _mirror, _rotation, res, _diag = solved
    assert _into_pin(res) == []


def test_the_bare_ground_pin_gets_an_outward_stub_instead(solved):
    """J4 pin 2 (GND, between +5V and +3V3) in every pose: the placer leaves it
    bare, and it used to be spun into the pin."""
    _mirror, _rotation, res, diag = solved
    assert "outward_stub_not_into_own_pin" in _rules(diag)
    assert "pure_rotation_into_own_pin" not in _rules(diag)
    (jx, jy), _rot = res.geometry.part_poses["J4"]
    gnd = [ps for ps in res.geometry.power_symbols
           if ps.net == "GND" and abs(ps.at[0] - (jx - 5.08)) < 0.01
           and abs(ps.at[1] - jy) < 0.01]
    assert len(gnd) == 1, gnd
    ps = gnd[0]
    assert ps.outward == (-1.0, 0.0)
    assert len(ps.stub) == 2 and ps.sym_at[0] < ps.at[0] - 2.5
    assert abs(ps.sym_at[1] - ps.at[1]) < 0.01
    assert int(ps.rotation) == 270          # GND body extends −X: away from J4


def test_the_blamed_pass_is_the_one_that_did_it(monkeypatch):
    """With the predicate switched off in ``refine_glyph_pierce`` alone the old
    sheet comes back: J3 pin 5's GND at the pin tip, rot 270 on a pin that faces
    +X, written by the pure-rotation fallback."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    monkeypatch.setattr(pgr, "faces_into_own_pin", lambda *a, **k: False)
    res, diag = _solve("y", 0)
    assert res.parts["J3"].mirror == "y"
    assert "pure_rotation_keep_stub" in _rules(diag)
    (jx, jy), _rot = res.geometry.part_poses["J3"]
    assert ("GND", (round(jx + 5.08, 2), round(jy + 5.08, 2)), 270) in _into_pin(res)


def test_the_ship_frame_does_not_pay_for_it(solved, tmp_path):
    """Refusing the rotation outright was measured first: the glyph then stays
    as the placer left it, hanging on the next pin's wire — LETHAL on the
    unmirrored and the ``mirror: "y"`` pose. The outward stub is what clears it."""
    mirror, rotation, res, _diag = solved
    if (mirror, rotation) in ((None, 0), ("y", 0)):
        assert _lethal(res, tmp_path, f"m{mirror}_r{rotation}") == 0


# --- the residue: a neighbour's jogged stub holds the row --------------------

_LOJ_POSES = [(None, 0), ("y", 0), ("x", 180)]


@pytest.fixture(scope="module", params=_LOJ_POSES,
                ids=lambda p: f"loj_mirror_{p[0]}_rot_{p[1]}")
def solved_loj(request):
    mirror, rotation = request.param
    res, diag = _solve(mirror, rotation, label_outward_justify=True)
    return mirror, rotation, res, diag


def test_a_neighbours_jog_no_longer_spins_the_glyph_into_its_pin(solved_loj):
    """Under ``label_outward_justify`` (SR-1866's default for posed specs) these
    three poses shipped J3 pin 5's GND drawn back along pin 5: J3.6's ``+5V``
    was placed on a stub jogged one pitch onto pin 5's row, so every outward
    stub for the GND ran into it, and the inward rotation was the last resort
    (``pure_rotation_into_own_pin``). The neighbour is now straightened onto
    its own row first and the GND gets an outward stub."""
    _mirror, _rotation, res, diag = solved_loj
    assert _into_pin(res) == []
    rules = _rules(diag)
    assert "outward_stub_past_neighbour" in rules
    assert "pure_rotation_into_own_pin" not in rules
    (jx, jy), _rot = res.geometry.part_poses["J3"]
    pin5 = [ps for ps in res.geometry.power_symbols
            if ps.net == "GND" and abs(ps.at[1] - (jy + 5.08)) < 0.01
            and abs(abs(ps.at[0] - jx) - 5.08) < 0.01]
    assert len(pin5) == 1, pin5
    gnd = pin5[0]
    assert len(gnd.stub) == 2 and abs(gnd.sym_at[1] - gnd.at[1]) < 0.01
    assert (gnd.sym_at[0] - gnd.at[0]) * gnd.outward[0] > 2.5
    # the +5V it was blocked by now leaves pin 6 straight, on its own row
    p5v = [ps for ps in res.geometry.power_symbols
           if ps.net == "+5V" and abs(ps.at[1] - (jy + 7.62)) < 0.01
           and abs(abs(ps.at[0] - jx) - 5.08) < 0.01]
    assert len(p5v) == 1 and len(p5v[0].stub) == 2
    assert abs(p5v[0].sym_at[1] - p5v[0].at[1]) < 0.01


def test_straightening_the_neighbour_costs_no_lethal(solved_loj, tmp_path, monkeypatch):
    """Against the same pose without the step. (Each pose carries one LETHAL
    either way — a GND glyph elsewhere on the sheet, the same two items before
    and after.)"""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    mirror, rotation, res, _diag = solved_loj
    on = _lethal(res, tmp_path, f"loj_m{mirror}_r{rotation}")
    monkeypatch.setattr(pgr, "_restub_past_neighbour", lambda *a, **k: None)
    off_res, _ = _solve(mirror, rotation, label_outward_justify=True)
    assert on <= _lethal(off_res, tmp_path, f"loj_off_m{mirror}_r{rotation}")


def test_without_the_neighbour_step_the_inward_glyph_comes_back(monkeypatch, tmp_path):
    """The blamed step is the one that fixes it — and the SR-2059 reporter sees the
    sheet it fixes: one ``power_glyph_into_own_pin`` on the serialized file
    without the step, none with it. #319 refuses that spin unless the pose it
    leaves carries a LETHAL the spin clears; here it does (the bare glyph hangs on
    the next pin's wire, see ``test_the_ship_frame_does_not_pay_for_it``), so the
    spin is still taken without the step."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    res_on, _ = _solve("y", 0, label_outward_justify=True)
    monkeypatch.setattr(pgr, "_restub_past_neighbour", lambda *a, **k: None)
    res_off, diag_off = _solve("y", 0, label_outward_justify=True)
    left = _into_pin(res_off)
    assert len(left) == 1 and left[0][0] == "GND"
    assert _rules(diag_off).count("pure_rotation_into_own_pin") == 1
    counts = {}
    for name, res in (("on", res_on), ("off", res_off)):
        sch = tmp_path / f"{name}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, **gh.SERIALIZE_KW,
                          driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
        sc = score_schematic(sch, detect_glyph_into_own_pin=True)
        counts[name] = sum(v.kind.value == "power_glyph_into_own_pin" for v in sc.hard)
        # report-only: the default call never sees the kind
        assert not any(v.kind.value == "power_glyph_into_own_pin"
                       for v in score_schematic(sch).hard)
    assert counts == {"on": 0, "off": 1}
