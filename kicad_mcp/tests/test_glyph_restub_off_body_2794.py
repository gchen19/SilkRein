"""SR-2794 — a supply arrow is not re-stubbed, or turned, onto a part's body.

solar_charger_full ``sheet_p1``: U5 (TPS25810) has ``+5V`` on four pins of its left
edge with seven decouplers beside them. Two ``+5V`` arrows shipped on cap plates
(``power_symbol_inside_body``, 4.94 and 3.21 mm² of glyph). Traced on main 299ba0f3,
neither was the placer's pick:

* the legibility refine moved C15 beside the IN pins after the glyphs were placed;
* wire hygiene's ``restub_dirty_power`` then found pin 2's arrow dirty and took the
  one clean spot of its fan — the end of a 10.16 mm stub, under C18's plates. The
  fan checked wires, pins and other glyphs, never bodies;
* ``refine_glyph_pierce`` turned pin 3's arrow to face its pin, across C15. Its gate
  counts kinds in the loose frame, where a glyph on a part of its own net is a pin
  label whatever its area.

Both passes now measure the glyph box the scorer prices (``_power_glyph_box``)
against part bodies. The full sheet takes minutes to build, so these are the two
decisions on small geometry; the sheet's numbers are in the PR.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd import glyph_reface
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_restub as pr
from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox

_PIN = ("U", "2")


def _dirty_pair():
    """A left-facing ``+5V`` pin whose straight glyph sits under a ``GND`` glyph of
    the next part — dirty by the re-stub's own rule (glyph on glyph)."""
    ps = PowerSym(at=(0.0, 0.0), net="+5V", rotation=0.0, outward=(-1.0, 0.0),
                  sym_at=(-2.54, 0.0), stub=[(0.0, 0.0), (-2.54, 0.0)])
    nb = PowerSym(at=(-2.54, -5.08), net="GND", rotation=0.0, outward=(0.0, 1.0),
                  sym_at=(-2.54, -5.08), stub=[])
    return ps, nb


def _restub(ps, nb, bodies=None) -> bool:
    """Run the pass; did ``ps`` move? (The neighbour is dirty too and may move —
    that is not what these tests are about.)"""
    geo = Geometry()
    geo.power_symbols = [ps, nb]
    was = (ps.sym_at, list(ps.stub))
    pr.restub_dirty_power(
        geo, pin_tips={_PIN: ps.at, ("C", "2"): nb.at},
        pwr_pin_owner={id(ps): _PIN, id(nb): ("C", "2")},
        glyph_bbox=power_symbol_bbox, bodies=bodies)
    return (ps.sym_at, ps.stub) != was


def _glyph_box(ps, at=None):
    return pgr._glyph_ink_rects(ps.net, at or ps.sym_at, int(ps.rotation))[1]


def _legacy_pick():
    ps, nb = _dirty_pair()
    assert _restub(ps, nb), "fixture drifted: the glyph is no longer dirty"
    return ps.sym_at


def test_the_fan_passes_over_a_spot_on_a_body():
    """A body under the fan's first clean spot: the next clean spot is taken."""
    first = _legacy_pick()
    ps, nb = _dirty_pair()
    body = _glyph_box(ps, first)
    assert _restub(ps, nb, bodies={"C9": body})
    assert ps.sym_at != first
    assert not pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C9": body})
    assert ps.stub[0] == ps.at and ps.stub[-1] == ps.sym_at      # still on its pin


#: Bodies that leave the glyph's own spot free and cover every other spot of the fan:
#: the rows above and below it, and everything past the first stub tier.
_WALL = {
    "above": (-12.0, -12.0, 1.0, -3.6),
    "below": (-12.0, 0.3, 1.0, 9.0),
    "beyond": (-14.0, -3.6, -4.3, 0.3),
}


def test_a_glyph_stays_put_when_every_clean_spot_is_on_a_body():
    """solar_charger_full's U5 pin 2: one clean spot, on C18 — the glyph keeps its
    place (a glyph beside another glyph) and is not moved onto the cap."""
    ps, nb = _dirty_pair()
    assert not pr._on_foreign_body(ps, ps.sym_at, _PIN, _WALL)
    assert not _restub(ps, nb, bodies=_WALL)
    assert ps.sym_at == (-2.54, 0.0)


def test_a_glyph_already_on_a_body_is_restubbed_as_before():
    """No spot is off a body, the present one included: the old rule, first pick.

    #320: the pick is the first spot whose STUB cuts no body. The old first pick,
    ``(-2.54, 5.08)``, reaches its spot down through the ``below`` wall, and a stub
    through a body is never taken, here or anywhere in the fan."""
    first = _legacy_pick()
    ps, nb = _dirty_pair()
    bodies = dict(_WALL, here=_glyph_box(ps))
    assert pr._path_cuts_body([ps.at, (-2.54, 0.0), first], bodies)
    assert _restub(ps, nb, bodies=bodies)
    assert ps.sym_at == (-7.62, 0.0)
    assert not pr._path_cuts_body(ps.stub, bodies)


def test_without_bodies_nothing_changes():
    ps, nb = _dirty_pair()
    assert _restub(ps, nb, bodies={})
    assert ps.sym_at == _legacy_pick()


def test_the_glyph_own_part_and_a_graze_do_not_count():
    ps, _nb = _dirty_pair()
    box = _glyph_box(ps)
    assert pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C9": box})
    assert not pr._on_foreign_body(ps, ps.sym_at, _PIN, {"U": box})        # its own part
    sliver = (box[0], box[1], box[0] + 0.1, box[3])                         # 0.34 mm²
    assert not pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C9": sliver})
    flag = PowerSym(at=ps.at, net="+5V", outward=ps.outward, sym_at=ps.sym_at,
                    lib="power:PWR_FLAG")
    assert not pr._on_foreign_body(flag, flag.sym_at, _PIN, {"C9": box})   # not this box


def test_a_part_of_the_glyphs_own_net_is_held_to_the_scorers_own_axis_line():
    """tps61088: a ``GND`` mark 2.29 mm² onto C7, a ``GND`` cap, ships unreported
    (under the scorer's 3.0 mm² own-axis line). Passing that spot over moved the
    fixture's selection to a sheet that ships a ``power_symbol_inside_body``. A part
    on the glyph's net counts from 3.0 mm² (solar_charger_full's C18: 4.94); any
    other part from the graze threshold."""
    ps, _nb = _dirty_pair()
    box = _glyph_box(ps)
    w, h = box[2] - box[0], box[3] - box[1]
    part = (box[0], box[1], box[0] + 2.29 / h, box[3])                     # 2.29 mm²
    assert 0.5 < (part[2] - part[0]) * h < 3.0 < w * h
    assert pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C7": part})          # foreign
    assert not pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C7": part}, {"C7"})
    assert pr._on_foreign_body(ps, ps.sym_at, _PIN, {"C18": box}, {"C18"})


def test_a_stub_ending_inside_a_part_of_its_own_net_is_on_that_part():
    """solar_charger_full, U5 pin 2 again: one step up the fan from the 4.94 mm² spot
    the arrow is 2.47 mm² onto C18 — under the area line — with its connection point
    between the plates. tps61088's 2.29 mm² is a corner, the connection point clear."""
    ps = PowerSym(at=(193.04, -147.32), net="+5V", rotation=0.0, outward=(-1.0, 0.0))
    c18 = {"C18": (180.85, -150.62, 184.91, -149.1)}
    assert pr._on_foreign_body(ps, (182.88, -147.32), ("U5", "2"), c18, {"C18"})   # 4.94
    assert pr._on_foreign_body(ps, (182.88, -149.86), ("U5", "2"), c18, {"C18"})   # 2.47
    gnd = PowerSym(at=(168.91, 106.68), net="GND", rotation=0.0, outward=(-1.0, 0.0))
    c7 = {"C7": (164.34, 99.57, 165.86, 103.63)}
    assert not pr._on_foreign_body(gnd, (166.37, 99.06), ("U1", "12"), c7, {"C7"})
    assert pr._on_foreign_body(gnd, (166.37, 99.06), ("U1", "12"), c7)             # foreign


def test_the_fan_takes_a_pin_label_sized_spot_on_its_own_nets_part():
    """Through the pass: the fan's first clean spot, 2.29 mm² onto a part, is taken
    when that part is on the glyph's net and passed over when it is not."""
    first = _legacy_pick()
    ps, _nb = _dirty_pair()
    box = _glyph_box(ps, first)
    part = (box[0], box[1], box[0] + 2.29 / (box[3] - box[1]), box[3])

    def run(net_refs):
        ps, nb = _dirty_pair()
        geo = Geometry()
        geo.power_symbols = [ps, nb]
        pr.restub_dirty_power(
            geo, pin_tips={_PIN: ps.at, ("C", "2"): nb.at},
            pwr_pin_owner={id(ps): _PIN, id(nb): ("C", "2")},
            glyph_bbox=power_symbol_bbox, bodies={"C7": part}, net_refs=net_refs)
        return ps.sym_at

    assert run({"+5V": {"U", "C7"}}) == first
    assert run({"GND": {"C7"}}) != first
    assert run(None) != first


# --- refine_glyph_pierce's gate ---------------------------------------------------


@pytest.fixture
def body_ink(monkeypatch):
    """``_GlyphBodyInk`` over one cap body left of a left-facing ``+5V`` pin; the
    "part" is its own bbox."""
    monkeypatch.setattr(glyph_reface, "_safe_body_bbox", lambda part, catalog: part.bbox)
    ps = PowerSym(at=(0.0, 0.0), net="+5V", rotation=0.0, outward=(-1.0, 0.0),
                  sym_at=(-2.54, 2.54), stub=[(0.0, 0.0), (-2.54, 0.0), (-2.54, 2.54)])
    # C15 as the refine left it: plates 4.06 x 1.52 mm, beside the pin's row.
    cap = SimpleNamespace(bbox=(-7.11, -2.03, -3.05, -0.51))
    unmodelled = SimpleNamespace(bbox=None)
    return ps, pgr._GlyphBodyInk([ps], {"C15": cap, "X1": unmodelled}, None)


def test_turning_the_arrow_across_the_cap_is_a_rise(body_ink):
    ps, ink = body_ink
    assert not ink.rose()
    # the re-face the gate took on main: a straight 2.54 mm stub, turned to the pin
    ps.rotation, ps.sym_at, ps.stub = 90.0, (-2.54, 0.0), [(0.0, 0.0), (-2.54, 0.0)]
    assert ink._area(ps) >= 3.0
    assert ink.rose()


def test_a_pin_label_sized_overlap_is_not_a_rise(body_ink):
    """Under the scorer's own-axis line (3.0 mm²) a glyph on its net's part is the
    pin label the gate takes it for — tps7h4012's GND at R2 (1.58 mm²) stays."""
    ps, ink = body_ink
    ps.rotation, ps.sym_at, ps.stub = 90.0, (-1.27, 0.0), [(0.0, 0.0), (-1.27, 0.0)]
    assert 0.5 < ink._area(ps) < 3.0
    assert not ink.rose()


def test_a_glyph_found_on_a_body_may_stay_there(monkeypatch):
    monkeypatch.setattr(glyph_reface, "_safe_body_bbox", lambda part, catalog: part.bbox)
    ps = PowerSym(at=(0.0, 0.0), net="+5V", rotation=90.0, outward=(-1.0, 0.0),
                  sym_at=(-2.54, 0.0), stub=[(0.0, 0.0), (-2.54, 0.0)])
    cap = SimpleNamespace(bbox=(-7.11, -2.03, -3.05, -0.51))
    ink = pgr._GlyphBodyInk([ps], {"C15": cap}, None)
    assert not ink.rose()                       # no worse than it was found
    ps.sym_at = (-3.81, 0.0)                    # further onto the plates
    assert ink.rose()


def test_a_lib_overridden_glyph_is_not_measured(monkeypatch):
    monkeypatch.setattr(glyph_reface, "_safe_body_bbox", lambda part, catalog: part.bbox)
    flag = PowerSym(at=(0.0, 0.0), net="+5V", rotation=90.0, outward=(-1.0, 0.0),
                    sym_at=(-5.08, 0.0), lib="power:PWR_FLAG")
    cap = SimpleNamespace(bbox=(-7.11, -2.03, -3.05, -0.51))
    ink = pgr._GlyphBodyInk([flag], {"C15": cap}, None)
    assert not ink.rose()
