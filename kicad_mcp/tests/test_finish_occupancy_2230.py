"""SR-2230 — one builder for the finish passes' obstacle map, and the model it fills.

``Occupancy`` had no unit test of its own, and eight passes each built one from a
hand-picked subset of the sheet. These pin (1) the model's three rules — a kinds
filter at query time, same-net exemption, own-key exemption — (2) that the shared
builder loads EVERY kind unless a pass drops one by name, with each knob reproducing
the model a migrated pass was tuned to, and (3) a tripwire: no finish pass in
``sch_gd`` constructs its own ``Occupancy()`` any more.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd import finish_occupancy as fo
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy, power_symbol_bbox
from tests.util.product_tree import product_files

# --- the model ----------------------------------------------------------------------

def test_kinds_filter_same_net_and_own_key_exemptions():
    occ = Occupancy()
    occ.add((0, 0, 10, 10), kind="body", key="U1")
    occ.add((20, 0, 30, 10), net="GND", kind="wire")
    occ.add((40, 0, 50, 10), kind="title")
    box_u1, box_gnd, box_title = (1, 1, 2, 2), (21, 1, 22, 2), (41, 1, 42, 2)
    assert occ.collides(box_u1) and occ.collides(box_gnd) and occ.collides(box_title)
    # kinds: only the named kinds count
    assert not occ.collides(box_u1, kinds=frozenset({"wire"}))
    assert occ.collides(box_u1, kinds=frozenset({"body"}))
    # same-net: a GND placer may overlap the GND wire, a +5V placer may not
    assert not occ.collides(box_gnd, net="GND")
    assert occ.collides(box_gnd, net="+5V")
    # own key: U1's own text may sit on U1's body; U2's may not
    assert not occ.collides(box_u1, exempt_key="U1")
    assert occ.collides(box_u1, exempt_key="U2")
    # an unkeyed entry is never exempt, whatever key is passed
    assert occ.collides(box_title, exempt_key=None) and occ.collides(box_title, exempt_key="t")
    assert occ.count((0, 0, 50, 10)) == 3
    assert occ.count((0, 0, 50, 10), net="GND", exempt_key="U1") == 1


def test_segments_are_thin_boxes_on_the_same_rules():
    occ = Occupancy()
    occ.add_segment((0, 5), (10, 5), net="SDA", kind="wire")
    assert occ.segment_collides((5, 0), (5, 10))
    assert not occ.segment_collides((5, 0), (5, 10), net="SDA")
    assert not occ.segment_collides((5, 0), (5, 10), kinds=frozenset({"body"}))
    assert occ.overlap_area((0, 4, 10, 6)) > 0.0


def test_without_key_drops_only_that_key_and_keeps_order():
    occ = Occupancy()
    occ.add((0, 0, 1, 1), kind="body", key="U1")
    occ.add((5, 0, 6, 1), kind="power", key=("glyph", 1))
    occ.add_segment((5, 1), (5, 3), net="GND", kind="pwrstub", key=("glyph", 1))
    occ.add((8, 0, 9, 1), kind="power", key=("glyph", 2))
    out = occ.without_key(("glyph", 1))
    assert [k for _bb, _n, k, _kind in out.items] == ["U1", ("glyph", 2)]
    assert not out.collides((5.2, 0.2, 5.4, 0.4)) and out.collides((8.2, 0.2, 8.4, 0.4))
    assert len(occ.items) == 4                 # the original is untouched


# --- the builder --------------------------------------------------------------------

def _geometry():
    ps_a = PowerSym(at=(10.0, 10.0), net="+5V", rotation=0, outward=(0.0, -1.0),
                    sym_at=(10.0, 5.0), stub=[(10.0, 10.0), (10.0, 5.0)])
    ps_b = PowerSym(at=(40.0, 10.0), net="GND", rotation=0, outward=(0.0, 1.0),
                    sym_at=(40.0, 15.0), stub=[(40.0, 10.0), (40.0, 15.0)],
                    flag_at=(45.0, 15.0), flag_stub=[(40.0, 15.0), (45.0, 15.0)])
    g = Geometry()
    g.power_symbols = [ps_a, ps_b]
    g.wires = [WireSeg(a=(0.0, 30.0), b=(50.0, 30.0), net="SDA")]
    g.labels = [LabelGlyph(at=(20.0, 30.0), net="SDA", rotation=0)]
    return g, ps_a, ps_b


_BODIES = {"U1": (0.0, 40.0, 20.0, 60.0), "C1": (30.0, 40.0, 35.0, 48.0)}
_PINS = {("U1", "1"): (10.0, 10.0), ("C1", "2"): (40.0, 10.0)}
_TITLES = [(0.0, 70.0, 30.0, 73.0)]


def _kinds(occ):
    return sorted({kind for _bb, _n, _k, kind in occ.items})


def test_default_build_loads_every_kind():
    g, _a, _b = _geometry()
    occ = fo.build_finish_occupancy(
        g, bodies=_BODIES, pin_tips=_PINS, titles=_TITLES,
        ann=[("U1", (0.0, 38.0, 4.0, 39.5))])
    assert _kinds(occ) == sorted(fo.ALL_KINDS)
    # bodies and pins are keyed so a pass can exempt its own
    assert occ.collides((1, 41, 2, 42), kinds=frozenset({"body"}))
    assert not occ.collides((1, 41, 2, 42), exempt_key="U1", kinds=frozenset({"body"}))
    assert not occ.collides((9.8, 9.8, 10.2, 10.2), exempt_key=("U1", "1"),
                            kinds=frozenset({"pin"}))
    assert occ.collides((9.8, 9.8, 10.2, 10.2), exempt_key=("C1", "2"),
                        kinds=frozenset({"pin"}))
    # the label's box is net-tagged: its own net is exempt, a foreign net is not
    assert not occ.collides((20.5, 29.5, 21.0, 30.5), net="SDA", kinds=frozenset({"label"}))
    assert occ.collides((20.5, 29.5, 21.0, 30.5), net="SCL", kinds=frozenset({"label"}))


def test_include_drops_whole_kinds_and_exclude_drops_one_glyph():
    g, ps_a, _b = _geometry()
    occ = fo.build_finish_occupancy(
        g, bodies=_BODIES, pin_tips=_PINS, titles=_TITLES,
        include=frozenset({"body", "power", "pwrstub"}))
    assert _kinds(occ) == ["body", "power", "pwrstub"]
    assert occ.collides(power_symbol_bbox("+5V", (10.0, 5.0)), kinds=frozenset({"power"}))
    occ2 = fo.build_finish_occupancy(
        g, bodies=_BODIES, pin_tips=_PINS, titles=_TITLES, exclude=ps_a)
    assert not occ2.collides(power_symbol_bbox("+5V", (10.0, 5.0)), kinds=frozenset({"power"}))
    assert not occ2.segment_collides((10.0, 10.0), (10.0, 5.0), kinds=frozenset({"pwrstub"}))
    assert occ2.segment_collides((40.0, 10.0), (40.0, 15.0), kinds=frozenset({"pwrstub"}))


def test_glyph_model_knobs():
    g, ps_a, _b = _geometry()
    ps_a.rotation = 90
    faithful = fo.build_finish_occupancy(g, bodies={}, pin_tips={})
    rot0 = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, glyph_box=fo.rot0_glyph_box)
    legacy = fo.build_finish_occupancy(
        g, bodies={}, pin_tips={}, glyph_box=lambda ps: (0.0, 0.0, 1.0, 1.0))
    box90 = power_symbol_bbox("+5V", (10.0, 5.0), rotation=90)
    box0 = power_symbol_bbox("+5V", (10.0, 5.0), rotation=0)
    assert box90 != box0
    assert faithful.collides(box90, kinds=frozenset({"power"}))
    assert rot0.collides(box0, kinds=frozenset({"power"}))
    assert legacy.collides((0.2, 0.2, 0.4, 0.4), kinds=frozenset({"power"}))
    # net tag: a same-net query is exempt only when asked for
    tagged = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, glyph_net=True)
    assert not tagged.collides(box90, net="+5V", kinds=frozenset({"power"}))
    assert faithful.collides(box90, net="+5V", kinds=frozenset({"power"}))


def test_flags_and_wire_pad_and_stubs():
    g, _a, ps_b = _geometry()
    off = fo.build_finish_occupancy(g, bodies={}, pin_tips={})
    on = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, flags=True)
    fb = fo.flag_box(ps_b)
    assert fb is not None and fb[3] == 15.0 and fb[1] == pytest.approx(15.0 - 3.04)
    assert not off.collides(fb, kinds=frozenset({"power"}))
    assert on.collides(fb, kinds=frozenset({"power"}))
    assert fo.flag_box(_a) is None
    seg = fo.build_finish_occupancy(g, bodies={}, pin_tips={})
    padded = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, wire_pad=0.3)
    probe = (25.0, 30.2, 26.0, 30.25)          # 0.2 mm off the wire's centreline
    assert not seg.collides(probe, kinds=frozenset({"wire"}))
    assert padded.collides(probe, kinds=frozenset({"wire"}))
    nostub = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, stubs=False)
    assert "pwrstub" not in _kinds(nostub)


def test_unit_bodies_replace_the_union_under_their_own_keys():
    g, _a, _b = _geometry()
    occ = fo.build_finish_occupancy(
        g, bodies=_BODIES, pin_tips={},
        unit_bodies={"U1": {1: (0.0, 40.0, 10.0, 60.0), 2: (10.0, 40.0, 20.0, 60.0)}},
        unit_primary={"U1": 1})
    body = frozenset({"body"})
    assert not occ.collides((1, 41, 2, 42), exempt_key="U1", kinds=body)     # unit 1: own
    assert occ.collides((11, 41, 12, 42), exempt_key="U1", kinds=body)       # unit 2: foreign
    assert not occ.collides((11, 41, 12, 42), exempt_key="U1#u2", kinds=body)


def test_default_annotation_boxes_are_per_part_and_keyed():
    part = SimpleNamespace(ref="R1", value="10k", rotation_deg=0, at_mm=(50.0, 50.0),
                           symbol="Device:R", footprint="")
    catalog = SimpleNamespace(body_bbox=lambda lib: (-1.0, -2.5, 1.0, 2.5))
    boxes = fo.default_annotation_boxes({"R1": part}, catalog)
    assert [k for k, _bb in boxes] == ["R1", "R1"]
    g = Geometry()
    occ = fo.build_finish_occupancy(g, bodies={}, pin_tips={}, ann=boxes)
    ann = frozenset({"ann"})
    for _k, bb in boxes:
        assert occ.collides(bb, kinds=ann)
        assert not occ.collides(bb, exempt_key="R1", kinds=ann)


# --- the tripwire -------------------------------------------------------------------

#: Placement-time users of the model that are not finish passes.
_NOT_FINISH = {"layer2_templates/pose_corridor.py"}


def test_no_finish_pass_builds_its_own_occupancy():
    """Every ``Occupancy()`` constructed in ``sch_gd`` outside the builder is a
    placement-time user named above — the eight private finish builders are gone."""
    pat = re.compile(r"\b_?Occupancy\(\)")
    found = set()
    for rel, py in product_files("authoring/sch_gd").items():   # moved code too (SR-3087)
        if rel in ("finish_occupancy.py", "occupancy.py"):
            continue
        if pat.search(py.read_text()):
            found.add(rel)
    assert found == _NOT_FINISH, sorted(found)
