"""#443 — the fb_divider's lane seats and the side comb's slots clear the pin-name strip.

A two-pin part, or its Reference / Value, standing in the strip beside an IC where
the IC writes its pins' net names reads as one of those names (``sch.pin_label_strip``).
The two posers that plan a slot for a part beside an IC's pin column now leave that
strip clear where they plan it, inside the pipeline, so a rebuild draws the same
sheet:

* ``fb_lane`` seats each companion past the strip its edge will have
  (``side_strip``), not 2.54 mm off its pin;
* ``side_comb`` stands the strip as one static box every slot must clear.

The names are drawn after both run, so the strip is predicted
(``pin_label_strip.predicted_strip``) from the pins and the net names the spec
gives them.
"""
from __future__ import annotations

import json

import pytest
from silkroute.schematic.authoring.sch import pin_label_strip as pls
from silkroute.schematic.authoring.sch_gd import side_comb as sc
from silkroute.schematic.authoring.sch_gd.layer2_templates import fb_lane
from silkroute.schematic.authoring.sch_gd.pin_label_strip import text_intrusions
from silkroute.schematic.authoring.sch_gd.verification import golden

from tests.test_side_comb_3437 import _item, _labels, _sheet

_PAD = pls._NAME_HALF_MM + pls.CLEARANCE_MM


# --- the prediction ------------------------------------------------------------------

def test_no_named_pin_predicts_no_strip():
    assert pls.predicted_strip([]) is None


def test_a_label_reaches_its_measured_width_and_the_strip_spans_the_named_pins():
    depth, lo, hi = pls.predicted_strip([(100.0, "PGOOD", False), (105.08, "VIN", False)])
    assert depth == pytest.approx(5 * pls.LABEL_MM_PER_CHAR + pls.CLEARANCE_MM)
    assert (lo, hi) == pytest.approx((100.0 - _PAD, 105.08 + _PAD))


def test_a_glyph_beside_another_glyph_is_predicted_on_its_stagger_stub():
    lone = pls.predicted_strip([(100.0, "GND", True), (110.16, "GND", True)])[0]
    pair = pls.predicted_strip([(100.0, "GND", True), (102.54, "GND", True)])[0]
    assert lone == pytest.approx(pls.GLYPH_REACH_MM + pls.CLEARANCE_MM)
    assert pair == pytest.approx(pls.GLYPH_STAGGER_REACH_MM + pls.CLEARANCE_MM)


# --- fb_lane: the seats ------------------------------------------------------------

def test_a_seat_in_the_span_starts_past_the_strip_on_the_row_pitch():
    strip = (7.81, 90.0, 140.0)
    assert fb_lane._strip_stub(strip, 100.0) == pytest.approx(10.16)
    assert fb_lane._strip_stub(strip, 90.0) == pytest.approx(10.16)
    assert fb_lane._strip_stub(strip, 85.0) == 0.0          # outside the span
    assert fb_lane._strip_stub(None, 100.0) == 0.0


def _clear_build_caches() -> None:
    """The switch is not part of any build cache's key."""
    from silkroute.schematic.authoring.sch_gd import build_memo
    from silkroute.schematic.authoring.sch_gd.verification import emit_cache
    emit_cache.clear()
    build_memo.clear()


def _shipped(fx: str) -> str:
    _clear_build_caches()
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    try:
        return golden.emit_fixed(fx, combo)
    finally:
        _clear_build_caches()


def test_tps7h4012_u1_column_is_clear_and_was_not_before(monkeypatch):
    """The issue's own example: R4's ``100k`` and C9's caption (and R3, C7) in U1's
    column. The seats now stand past the strip; with the switch off the column
    carries them again."""
    assert text_intrusions(_shipped("tps7h4012")) == []
    monkeypatch.setattr(fb_lane, "STRIP_AWARE", False)
    old = text_intrusions(_shipped("tps7h4012"))
    assert {h["of"] for h in old} >= {"R4", "C9", "R3", "C7"}
    assert any(h["item"] == "[Value] 100k" for h in old)


def test_side_strip_names_every_pin_of_the_edge_but_the_ones_the_emission_wires(monkeypatch):
    """The FB pin (the tap) and a pin whose net a seat completes write no name;
    every other pin of the FB edge on a net is counted, a glyph on a glyph net."""
    from types import SimpleNamespace as NS

    from silkroute.schematic.authoring.sch import geometry as g
    rows = {"1": 100.0, "2": 102.54, "3": 105.08, "4": 107.62, "5": 120.0}
    nets = [NS(name="FB", nodes=[("U1", "1"), ("R1", "1")]),
            NS(name="COMP", nodes=[("U1", "2"), ("R3", "1")]),
            NS(name="GND", nodes=[("U1", "3"), ("U1", "4"), ("R3", "2")]),
            NS(name="PGOOD", nodes=[("U1", "5"), ("R9", "1")])]
    ctx = NS(circuit=NS(nets=nets), catalog=None, part_at={"U1": object()},
             pin_world=lambda ref, pad: (100.0, rows[pad]))
    m = {"ic_ref": "U1", "ic_pad": "1"}
    comps = [("R3", "1", "2", "GND", "2", (100.0, 102.54), "COMP", True, None)]
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: (-1.0, 0.0))
    depth, lo, hi = fb_lane.side_strip(m, ctx, -1.0, comps)
    # the other edge contributes nothing
    assert fb_lane.side_strip(m, ctx, 1.0, comps) is None
    # GND on 3 and 4 (neighbours: the stagger stub), PGOOD on 5; FB and COMP wired
    assert depth == pytest.approx(max(pls.GLYPH_STAGGER_REACH_MM, 5 * pls.LABEL_MM_PER_CHAR)
                                  + pls.CLEARANCE_MM)
    assert (lo, hi) == pytest.approx((105.08 - _PAD, 120.0 + _PAD))


# --- side_comb: the slots ----------------------------------------------------------

def test_a_slot_clears_the_strip_box_but_its_own_row_wire_runs_through_it():
    item = _item("C1", 2, "gnd")
    free, _n = sc._solve([item], [])
    strip = (0.0, 95.0, free["C1"][1] + 3.0, 110.0, sc._STRIP)
    got, _n = sc._solve([item], [strip])
    pose, depth = got["C1"]
    assert depth > free["C1"][1]
    assert not any(sc._hit(b, strip) for b in sc.slot_boxes(item, pose, depth))


def test_a_side_plan_stands_every_slot_past_the_strip_it_predicts(monkeypatch):
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    plan = sc.plan_side(sheet, hub, side, rows, set())
    items = sc._side_items(sheet, hub, rows, set())[0]
    strip = sc._strip_box(sheet, rows, items)
    # VIN's decoupler keeps its glyph at pin 1; GND (4) and SW (5, 6) keep their
    # names; SIG, FB and COMP are combed and named past their parts
    assert strip is not None and strip[1] < 100.0 and 112.7 < strip[3] < 115.24
    for it in plan["items"]:
        assert not any(sc._hit(b, strip) for b in sc.slot_boxes(it, it["pose"], it["depth"]))


def test_a_plan_is_made_again_past_the_strip_its_own_trial_draws(monkeypatch):
    """tps546c23: the comb planned past a 7.8 mm strip, and once drawn the power
    pass hung a ground glyph of a row it left alone on an L-stub 11.5 mm out. The
    search builds the trial, reads each pin's name reach off it and plans again."""
    from types import SimpleNamespace

    from silkroute.schematic.authoring.sch_gd import open_lanes as ol
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    plan = sc.plan_side(sheet, hub, side, rows, set())
    monkeypatch.setattr(ol, "shipped", lambda spec, combo: res)

    def reach(self):                     # the trial's sheet draws GND (pin 4) far out
        return {} if self is sheet else {"U1.4": 14.0}

    monkeypatch.setattr(sc._Sheet, "name_reach", reach)
    # the trial draws none of the plan's parts in the strip: the plan stands
    monkeypatch.setattr(sc._Sheet, "strip_hits", lambda self, hub, refs: False)
    assert sc._past_drawn_strip(SimpleNamespace(spec={}, circuit=circuit), sheet, plan,
                                rows, set(), {}) is plan
    monkeypatch.setattr(sc._Sheet, "strip_hits", lambda self, hub, refs: self is not sheet)
    again = sc._past_drawn_strip(SimpleNamespace(spec={}, circuit=circuit), sheet, plan,
                                 rows, set(), {})
    assert again is not plan and sheet.floors is None        # the floors are the re-plan's only
    deep = (0.0, 100.0, 14.0 + pls.CLEARANCE_MM, 112.7, sc._STRIP)
    assert any(sc._hit(b, deep) for it in plan["items"]
               for b in sc.slot_boxes(it, it["pose"], it["depth"]))
    for it in again["items"]:
        assert not any(sc._hit(b, deep) for b in sc.slot_boxes(it, it["pose"], it["depth"]))
    # nothing drawn deeper than the plan assumed: the plan stands
    monkeypatch.setattr(sc._Sheet, "name_reach", lambda self: {})
    assert sc._past_drawn_strip(SimpleNamespace(spec={}, circuit=circuit), sheet, plan,
                                rows, set(), {}) is plan


def test_pin_name_reach_reads_a_glyph_on_an_l_stub():
    """lt3045's U1.8 ground glyph hangs on an L-stub 8.92 mm out of its tip."""
    import itertools
    import re
    import uuid

    from silkroute.core import sexpr
    from silkroute.schematic.authoring.sch.obstacle_pool_parser_build import (
        build_pool_from_sch,
    )
    n = itertools.count(1)
    text = re.sub(r"<UUID>", lambda _m: str(uuid.UUID(int=next(n))),
                  golden._canon_path("lt3045").read_text())
    reach = pls.pin_name_reach(build_pool_from_sch(tree=sexpr.loads(text)))
    assert reach["U1.8"] == pytest.approx(8.92, abs=0.01)
    assert reach["U1.1"] == pytest.approx(3 * pls.LABEL_MM_PER_CHAR, abs=0.01)   # VIN


def test_a_seat_lifted_past_the_strip_gets_its_captions_side_by_side_off_the_tap_row():
    """A lifted seat's Reference and Value are hinted on one line, ``R4 100k``, on
    the side away from the FB row (tps7h4012's R4, so its ``100k`` does not fall on
    C7 two rows down). The FB row's neighbour keeps its stacked hint."""
    from types import SimpleNamespace

    class _Pool:
        def collides(self, bb):
            return False

        def add(self, *a, **k):
            pass

    prim = SimpleNamespace(_body=lambda part, centre, rot, ctx: (
        centre[0] - 2.54, centre[1] - 1.0, centre[0] + 2.54, centre[1] + 1.0))
    ctx = SimpleNamespace(part_at={"R4": SimpleNamespace(value="100k")})
    comps = [("R4", "1", "2", "GND", "4", (100.0, 80.0), "PG", True, None)]
    seated = {"R4": ((88.57, 80.0), 90.0)}
    node = (100.0, 120.0)                    # the FB row, far below R4's row
    assert fb_lane._lifted_captions(prim, seated, comps, ctx, node, _Pool(),
                                    frozenset()) == {}
    (rdx, rdy, rj), (vdx, vdy, vj) = fb_lane._lifted_captions(
        prim, seated, comps, ctx, node, _Pool(), frozenset({"R4"}))["R4"]
    assert rdy == vdy < 0                    # one line, above R4, away from the tap
    assert rdx < 0 < vdx and (rj, vj) == ("right", "left")
    # a seat on the row next to FB is _seat_captions' (stacked), not this one's
    comps2 = [("C9", "1", "2", "GND", "40", (100.0, 117.46), "SS", True, None)]
    ctx.part_at["C9"] = SimpleNamespace(value="2.2nF")
    assert fb_lane._lifted_captions(prim, {"C9": ((88.57, 117.46), 90.0)}, comps2, ctx,
                                    node, _Pool(), frozenset({"C9"})) == {}
