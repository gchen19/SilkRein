"""#438 — a rail glyph that takes a struck label's outward text slot is moved
further out along its own stub, so the label can read outward.

An IC pin's GND is stubbed 2.54 mm out from the tip and drops its triangle
into the row below, where that row's pin label reads once the SR-2209 flip turns
it outward; the flip then put the label back (LETHAL ``power_glyph_on_label`` /
SOFT ``inter_net_label_overlap``). ``glyph_clear_for_flip`` lengthens the
glyph's first stub leg to the next tier that clears the text, and flips the
label with it, under the flip's own keep rule.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_body_obstacle,
    make_pin_text_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from silkroute.schematic.authoring.sch_gd import glyph_clear_for_flip as gc
from silkroute.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym

_TIP = (100.0, 50.0)                    # a left-side IC pin; outward is -X
_SYM = (97.46, 50.0)                    # the placer's 2.54 mm stub
_GLYPH = (96.19, 50.0, 98.73, 54.0)     # a GND triangle hangs below its anchor
_ZONE = (94.5, 51.6, 100.0, 53.4)       # the row below's label, read outward
_UUID = "pwr/0/GND"


def _ps(stub=None, **kw):
    stub = stub if stub is not None else [_TIP, _SYM]
    return PowerSym(at=_TIP, net="GND", outward=(-1.0, 0.0), sym_at=stub[-1], stub=stub, **kw)


def _pool(*extra, glyph=_GLYPH, anchor=_SYM):
    pool = ObstaclePool()
    pool.add(make_power_symbol_obstacle(_UUID, "GND", anchor, 0, {0: glyph}, "power:GND"))
    # The GND pin's own name text starts at its tip, inside the body.
    pool.add(make_pin_text_obstacle("pintext/U1/5", "Pin_5", (99.4, 49.4, 107.0, 50.6), _TIP))
    for ob in extra:
        pool.add(ob)
    return pool


def _tiers(ps, pool, zone=_ZONE):
    sheet = SimpleNamespace(geometry=SimpleNamespace(power_symbols=[ps]))
    return gc._tiers(sheet, pool, 0, _UUID, zone)


# --- which glyphs, and where they go -----------------------------------------------

def test_the_glyph_goes_to_the_first_tier_that_clears_the_text():
    # 5.08 mm still puts the triangle under the text; 7.62 mm clears it.
    got = _tiers(_ps(), _pool())
    assert [round(sym[0], 2) for sym, _ in got] == [92.38, 89.84]
    sym, stub = got[0]
    assert stub == [_TIP, sym] and sym[1] == pytest.approx(50.0)


def test_a_lateral_leg_is_carried_out_with_the_glyph():
    corner, sym = (97.46, 50.0), (97.46, 52.54)
    glyph = (96.19, 52.54, 98.73, 56.54)
    zone = (94.5, 54.14, 100.0, 55.94)
    got = _tiers(_ps([_TIP, corner, sym]), _pool(glyph=glyph, anchor=sym), zone)
    new_sym, stub = got[0]
    assert stub[0] == _TIP and stub[1][1] == pytest.approx(50.0)
    assert stub[1][0] == pytest.approx(new_sym[0]) and new_sym[1] == pytest.approx(52.54)


@pytest.mark.parametrize("why, extra", [
    ("a foreign wire crosses the longer stub",
     make_wire_obstacle("wire/9", "", (93.98, 45.0), (93.98, 49.0 + 2.0))),
    ("another glyph is where the moved one would land",
     make_power_symbol_obstacle("pwr/7/GND", "GND", (90.0, 50.0), 0,
                                {0: (88.0, 50.5, 94.0, 54.0)}, "power:GND")),
    ("a body is there", make_body_obstacle("body/C1", "Device:C", (86.0, 49.0, 94.0, 55.0))),
])
def test_left_where_it_is_when(why, extra):
    assert _tiers(_ps(), _pool(extra)) == [], why


@pytest.mark.parametrize("why, ps, pool", [
    ("a stub that does not leave along the pin's axis",
     _ps([_TIP, (100.0, 52.54)]), _pool()),
    ("a PWR_FLAG rides it", _ps(flag_at=(97.46, 47.0)), _pool()),
    ("an explicit library glyph", _ps(lib="power:PWR_FLAG"), _pool()),
    ("the emitter drew the glyph somewhere else", _ps(), _pool(anchor=(90.0, 60.0))),
])
def test_never_moved_when(why, ps, pool):
    assert _tiers(ps, pool) == [], why


def test_only_a_horizontal_plain_label_has_a_flipped_zone():
    lab = LabelGlyph(at=(100.0, 52.54), net="VOUT2", rotation=180.0, justify="")
    zone = gc._flipped_zone(lab, frozenset())
    assert zone is not None and zone[2] <= 100.0 + 1e-6      # reads -X once flipped
    assert gc._flipped_zone(LabelGlyph(at=(1, 1), net="A", rotation=90.0), frozenset()) is None
    assert gc._flipped_zone(lab, frozenset({"VOUT2"})) is None


# --- the keep rule and the switch --------------------------------------------------

def _read(prod, n, struck=(), findings=None):
    return SimpleNamespace(prod=prod, n=n, struck=set(struck), findings=findings or {},
                           pool=_pool())


def test_a_move_is_kept_only_under_the_flips_rule():
    old = _read((0, 0, 2, 15), 5, struck=[3, 4], findings={("k", frozenset("a")): 2})
    assert gc._kept(_read((0, 0, 1, 16), 4, struck=[4]), old, 3)
    assert not gc._kept(_read((0, 0, 1, 16), 4, struck=[3]), old, 3)      # still struck
    assert not gc._kept(_read((0, 0, 2, 16), 4), old, 3)                  # production worse
    assert not gc._kept(_read((0, 0, 1, 16), 5), old, 3)                  # no struck cleared
    assert not gc._kept(_read((0, 0, 1, 16), 4, findings={              # a finding harder
        ("k", frozenset("a")): 1}), old, 3)
    assert not gc._kept(_read((0, 0, 1, 16), 4, findings={              # a new finding
        ("power_glyph_on_label", frozenset("ab")): 0}), old, 3)


def test_the_switch_restores_the_ship_step(monkeypatch):
    monkeypatch.setattr(gc, "CLEAR_GLYPHS_FOR_FLIP", False)
    monkeypatch.setattr(gc._Sheet, "read", lambda self: pytest.fail("serialized"))
    g = Geometry(wires=[], labels=[LabelGlyph(at=_TIP, net="A")], power_symbols=[_ps()])
    assert gc.clear_glyphs_for_flips(g, {}, None, None) == []


def test_a_candidate_frame_never_runs_the_pass(monkeypatch):
    """The selection reads candidates' shipped sheets inside ``candidate_frame``;
    the pass must be off there (it re-ranked lt3045 and tps61088 when it was not)
    and back on after."""
    monkeypatch.setattr(gc._Sheet, "read", lambda self: pytest.fail("serialized"))
    g = Geometry(wires=[], labels=[LabelGlyph(at=_TIP, net="A")], power_symbols=[_ps()])
    with gc.candidate_frame():
        assert gc.clear_glyphs_for_flips(g, {}, None, None) == []
    assert not gc._IN_CANDIDATE_FRAME.get()


def test_the_selection_reads_candidates_in_the_candidate_frame(monkeypatch):
    """Both of the selection's shipped-sheet readers enter the frame."""
    from silkroute.parts.authoring.pcb import spec_parse
    from silkroute.schematic.authoring.sch_gd import open_lanes, ship_guard
    from silkroute.schematic.authoring.sch_gd.verification import emit_cache, golden

    seen = []

    def spy(*_a, **_k):
        seen.append(gc._IN_CANDIDATE_FRAME.get())
        return ""
    monkeypatch.setattr(emit_cache, "cached_run_once", lambda spec, combo: object())
    monkeypatch.setattr(golden, "shipped_build", spy)
    monkeypatch.setattr(golden, "shipped_text", spy)
    monkeypatch.setattr(ship_guard, "_key", lambda spec, combo: (None,))
    monkeypatch.setattr(spec_parse, "parse_spec", lambda *_a, **_k: None)
    open_lanes.shipped({}, {})
    ship_guard.shipped_diag_lex({}, {})
    assert seen == [True, True]


# --- the shipped sheet -------------------------------------------------------------

_LABEL = (r'\(label "{}"\n\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)\n'
          r'\t\t\(effects \(font \(size 1.27 1.27\)\)( \(justify \w+\))?')


def _emit(fixture, monkeypatch, flag):
    import json

    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    monkeypatch.setattr(gc, "CLEAR_GLYPHS_FOR_FLIP", flag)
    combo = json.loads(gh._combo_path(fixture).read_text())["combo"]
    return gh.emit_fixed(fixture, combo)


def test_lt8640_sw_and_vin_read_outward_past_a_longer_gnd_stub(monkeypatch):
    """Off: the SW and VIN labels under U1's GND drops read back along their pins
    (the flip was refused: the triangle was on the outward text). On: both read
    outward, and the two GND stubs run 7.62 mm out instead of 2.54."""
    import re

    def poses(text):
        return {(m.group(1), m.group(2), (m.group(4) or "").strip(" ()"))
                for name in ("SW", "VIN") for m in re.finditer(_LABEL.format(name), text)}
    off = poses(_emit("lt8640", monkeypatch, False))
    on = poses(_emit("lt8640", monkeypatch, True))
    moved = off - on
    assert moved, "nothing changed"
    assert all(j == "justify left" for _x, _y, j in moved)
    assert {(x, y) for x, y, _j in moved} <= {(x, y) for x, y, j in on if j == "justify right"}
