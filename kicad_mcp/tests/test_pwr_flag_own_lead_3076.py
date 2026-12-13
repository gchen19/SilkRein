"""SR-3076 — a glyph's own de-stacked PWR_FLAG stays on its lead when the glyph moves.

``_place_flags`` draws a net's flag on a stub that starts on the glyph's lead.
``power_glyph_avoid_pierce``'s last-actor descent turned lmr33630's GND glyph from the
top of its lead to the bottom and left the flag's stub on the old top: 5 mm of wire
from a flag to bare paper, kicad-cli ``pin_not_connected`` + ``power_pin_not_driven``.
No scorer kind priced it, and ``detached_power_flags`` counted the flag's own dead
lead as a connection.
"""
from __future__ import annotations

import json
import shutil

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_label_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import flag_riders as fr
from kicad_mcp.authoring.sch_gd.verification.flag_attach import (
    detached_power_flags,
    detached_power_flags_in_pool,
)

_COMBO = {"connection_aware_orient": True, "pin_anchor": True,
          "fb_divider": True, "power_glyph_avoid_pierce": True}

# the issue's glyph, in the layout frame: pin, elbow, glyph up; flag straight on up
_PIN, _ELBOW = (147.32, 107.95), (144.78, 107.95)
_UP, _DOWN, _FLAG = (144.78, 105.41), (144.78, 110.49), (144.78, 100.33)


def _glyph():
    return PowerSym(at=_PIN, net="GND", outward=(-1.0, 0.0), sym_at=_UP,
                    stub=[_PIN, _ELBOW, _UP], flag_at=_FLAG, flag_stub=[_UP, _FLAG])


def _geo(ps, **kw):
    return Geometry(power_symbols=[ps], **kw)


def _own(ps, path, pin_tips=(), **kw):
    return fr.own_flag(ps, path, _geo(ps, **kw), pin_tips)


# --- where the flag goes -----------------------------------------------------

def test_the_lead_is_lengthened_to_where_it_meets_the_turned_glyphs_lead():
    assert _own(_glyph(), [_PIN, _ELBOW, _DOWN]) == (_FLAG, [_ELBOW, _FLAG])


def test_a_flag_whose_lead_still_starts_on_the_new_one_is_left_alone():
    ps = _glyph()
    for path in ([_PIN, _ELBOW, _UP],                        # the same lead
                 [_PIN, _ELBOW, (144.78, 102.87)],           # on through its start
                 [_PIN, (147.32, 105.41), _UP]):             # another way round
        assert _own(ps, path) == (_FLAG, [_UP, _FLAG])


def test_a_lead_that_crosses_the_flags_is_met_at_the_crossing():
    path = [_PIN, (147.32, 102.87), (142.24, 102.87)]
    assert _own(_glyph(), path) == (_FLAG, [(144.78, 102.87), _FLAG])


def test_a_lead_passing_under_the_flag_is_met_in_mid_run():
    path = [_PIN, (142.24, 107.95), (142.24, 110.49)]        # the elbow is further out
    assert _own(_glyph(), path) == (_FLAG, [_ELBOW, _FLAG])


def test_a_lead_the_flag_cannot_reach_takes_it_back_to_the_glyph():
    assert _own(_glyph(), [_PIN, (147.32, 113.03)]) == (None, [])


def test_a_lead_drawn_through_the_flag_takes_it_back_to_the_glyph():
    ps = _glyph()
    ps.flag_stub = [(142.24, 100.33), _FLAG]
    assert _own(ps, [(140.0, 100.33), (150.0, 100.33)]) == (_FLAG, ps.flag_stub)   # on it
    ps.flag_stub = [(149.86, 100.33), _FLAG]
    assert _own(ps, [(140.0, 100.33), (147.32, 100.33)]) == (None, [])


@pytest.mark.parametrize("blocker", ["wire", "corner", "label", "pin", "glyph"])
def test_a_run_that_touches_anything_is_not_drawn(blocker):
    ps, mid = _glyph(), (144.78, 106.68)
    kw, tips = {}, []
    if blocker == "wire":
        kw["wires"] = [WireSeg(a=(140.0, 106.68), b=(146.0, 106.68), net="EN")]
    elif blocker == "corner":
        kw["wires"] = [WireSeg(a=mid, b=(140.0, 106.68), net="EN")]
    elif blocker == "label":
        kw["labels"] = [LabelGlyph(at=mid, net="EN", rotation=0.0)]
    elif blocker == "pin":
        tips = [mid]
    geo = _geo(ps, **kw)
    if blocker == "glyph":
        geo.power_symbols.append(PowerSym(at=mid, net="+5V"))
    assert fr.own_flag(ps, [_PIN, _ELBOW, _DOWN], geo, tips) == (None, [])


def test_a_stubless_flag_is_not_this_glyphs_to_move():
    """Handed to another glyph's anchor (SR-2815): the CARRIER takes it along."""
    ps = _glyph()
    ps.flag_stub = [_FLAG]
    assert _own(ps, [_PIN, _ELBOW, _DOWN]) == (_FLAG, [_FLAG])


def test_move_glyph_moves_the_glyph_and_rehangs_its_flag():
    ps = _glyph()
    fr.move_glyph(ps, _DOWN, [_PIN, _ELBOW, _DOWN], _geo(ps), [])
    assert (ps.sym_at, ps.stub) == (_DOWN, [_PIN, _ELBOW, _DOWN])
    assert (ps.flag_at, ps.flag_stub) == (_FLAG, [_ELBOW, _FLAG])


# --- the in-process check: a flag on its own dead lead is detached -----------

_BOX = dict.fromkeys((0, 90, 180, 270), (0.0, 0.0, 1.0, 1.0))


def _flag(at, n="f"):
    return [make_power_symbol_obstacle(uuid=n, net_name="GND", anchor=at, rotation_deg=0,
                                       bbox_at_rotation=_BOX, lib_id="power:PWR_FLAG"),
            make_pin_tip_obstacle(uuid=f"{n}/pwrpin", ref="#PWR_GND", pin_number="1",
                                  tip=at)]


def _wire(n, a, b):
    return make_wire_obstacle(uuid=f"w{n}", net_name="", start=a, end=b)


def _detached(*obs, junctions=()):
    pool = ObstaclePool()
    for ob in obs:
        pool.add(ob)
    pool.junctions.update(junctions)
    return detached_power_flags_in_pool(pool)


def test_a_flag_on_a_lead_to_bare_paper_is_detached():
    lead = _wire(1, (10.0, 10.0), (10.0, 15.0))
    assert _detached(*_flag((10.0, 10.0)), lead, junctions=[(10.0, 15.0)]) == [
        ("GND", (10.0, 10.0))]
    pin = make_pin_tip_obstacle(uuid="t", ref="U1", pin_number="1", tip=(10.0, 15.0))
    assert _detached(*_flag((10.0, 10.0)), lead, pin) == []


def test_two_flags_on_one_dead_lead_are_both_detached():
    assert len(_detached(*_flag((10.0, 10.0), "f"), *_flag((10.0, 15.0), "g"),
                         _wire(1, (10.0, 10.0), (10.0, 15.0)))) == 2


def test_the_lead_is_followed_through_corners_and_junctions_to_a_pin():
    at = (10.0, 10.0)
    obs = [*_flag(at), _wire(1, at, (10.0, 15.0)), _wire(2, (10.0, 15.0), (20.0, 15.0)),
           _wire(3, (15.0, 12.0), (15.0, 15.0)),
           make_pin_tip_obstacle(uuid="t", ref="U1", pin_number="1", tip=(15.0, 12.0))]
    assert _detached(*obs) == [("GND", at)]             # a T with no dot joins nothing
    assert _detached(*obs, junctions=[(15.0, 15.0)]) == []


def test_a_label_on_the_lead_attaches_it():
    lab = make_label_obstacle(uuid="l", text="GND", anchor=(10.0, 12.0), rotation_deg=0,
                              bbox_at_rotation=_BOX)
    assert _detached(*_flag((10.0, 10.0)), _wire(1, (10.0, 10.0), (10.0, 15.0)), lab) == []


# --- the sheet the issue was found on ---------------------------------------

@pytest.fixture(scope="module")
def sheet():
    """lmr33630 at ``_COMBO`` with the divider posed as it was when SR-3076 was
    found (``tests/_fb_pose_pre_3138.py``): on SR-3138's pose the glyph never
    moves off its lead, and these checks would hold with or without the fix."""
    from kicad_mcp.authoring.sch_gd.verification import emit_cache
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed
    from tests._fb_pose_pre_3138 import pre_3138_pose
    with pytest.MonkeyPatch.context() as mp:
        pre_3138_pose(mp)
        emit_cache.clear()
        try:
            return emit_fixed("lmr33630", _COMBO)
        finally:
            emit_cache.clear()


def test_lmr33630_keeps_its_gnd_flag_attached(sheet):
    assert detached_power_flags(sheet) == []


def test_lmr33630_is_erc_clean(sheet, tmp_path):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    from kicad_mcp.cli import KiCadCli
    sch = tmp_path / "lmr33630.kicad_sch"
    sch.write_text(sheet)
    KiCadCli().erc(sch, tmp_path / "erc.json")
    report = json.loads((tmp_path / "erc.json").read_text())
    assert [(v["type"], [i["description"] for i in v["items"]])
            for s in report.get("sheets", []) for v in s.get("violations", [])
            if v.get("severity") == "error"] == []


def test_a_glyph_the_serializers_pierce_pass_moves_keeps_its_flag(monkeypatch):
    """``_GlyphPass.relocate_one``, which needs no glyph lever."""
    fixture, combo = "led_single_source", {}
    from kicad_mcp.authoring.sch_gd.verification import emit_cache
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed
    assert detached_power_flags(emit_fixed(fixture, combo)) == []
    monkeypatch.setattr(fr, "own_flag",
                        lambda ps, path, geometry, pin_tips: (ps.flag_at, ps.flag_stub))
    emit_cache.clear()
    try:
        assert len(detached_power_flags(emit_fixed(fixture, combo))) == 1      # it bites
    finally:
        emit_cache.clear()


def test_a_restored_glyph_gets_its_flag_back():
    ps = _glyph()
    geo = _geo(ps)
    snap = fr.snap_glyphs(geo)
    fr.move_glyph(ps, _DOWN, [_PIN, _ELBOW, _DOWN], geo, [])
    fr.restore_glyphs(snap)
    assert ps == _glyph()


def test_without_it_the_same_build_detaches_the_flag(monkeypatch):
    """The two checks above bite: with the flag left where it was (the pre-SR-3076
    descent) this build strands it, and the in-process check says so."""
    from kicad_mcp.authoring.sch_gd.verification import emit_cache
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed
    from tests._fb_pose_pre_3138 import pre_3138_pose
    pre_3138_pose(monkeypatch)       # the sheet SR-3076 was reported on (see the helper)
    monkeypatch.setattr(fr, "own_flag",
                        lambda ps, path, geometry, pin_tips: (ps.flag_at, ps.flag_stub))
    emit_cache.clear()
    try:
        left = detached_power_flags(emit_fixed("lmr33630", _COMBO))
    finally:
        emit_cache.clear()
    assert [net for net, _at in left] == ["GND"]


def test_no_recorded_sheet_draws_a_detached_flag():
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    sheets = [gh._canon_path(fx) for fx in gh.list_fixtures()]
    sheets += sorted(gh.HIER_GOLDEN_DIR.glob("**/*.sch"))
    texts = {p.name: p.read_text() for p in sheets}
    assert sum(t.count('"power:PWR_FLAG"') for t in texts.values()) > 300    # not vacuous
    assert {n: d for n, t in texts.items() if (d := detached_power_flags(t))} == {}
