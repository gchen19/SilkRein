"""SR-3166 — open a lane before a label.

The pipeline never made room for a wire: a crossing is LETHAL, nothing prices a
label standing in for a wire, so the conversion to labels always won and the
layout stayed as dense as the placer left it. Two room-making steps:

* ``sch_gd/open_lanes`` — the selector shifts a two-pin part by whole lanes
  (bounded) and rebuilds, keeping the shift when the sheet that SHIPS connects
  strictly fewer nets by name; the seed is recorded in the combo and replayed.
* ``layer2_templates/lane_open`` — ``fb_divider``'s lane pose steps the part
  its tap would run through off the FB row instead of drawing the tap through
  it (the original SR-3166 symptom, in the lever-alone frame).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import lever_wire_first as lw
from silkroute.schematic.authoring.sch_gd import open_lanes as ol
from silkroute.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph
from silkroute.schematic.authoring.sch_gd.layer1_geometry import crossing_wire_first as wf
from silkroute.schematic.authoring.sch_gd.layer2_templates import lane_open


@dataclass(frozen=True)
class _Part:
    ref: str
    at_mm: tuple
    rotation_deg: float = 0.0


# --- the seed ----------------------------------------------------------------

def test_seed_round_trips_sorted_and_marks_an_empty_search():
    seed = {"R5": (2.54, 0.0), "C3": (0.0, -5.08)}
    assert ol.encode(seed) == "C3:0,-5.08;R5:2.54,0"
    assert ol.decode(ol.encode(seed)) == seed
    assert ol.encode({}) == ol.NONE_KEPT == "0"
    assert ol.encode({"R1": (0.0, 0.0)}) == "0"
    assert ol.decode("0") == {} and ol.decode(None) == {} and ol.decode("junk") == {}


def test_apply_shifts_the_seeded_parts_and_no_other():
    parts = {"R1": _Part("R1", (100.0, 50.0)), "C1": _Part("C1", (120.0, 50.0))}
    ol.apply("R1:2.54,-5.08;R9:2.54,0", parts)
    assert parts["R1"].at_mm == (102.54, 44.92)
    assert parts["C1"].at_mm == (120.0, 50.0)
    before = dict(parts)
    ol.apply(None, parts)
    ol.apply("0", parts)
    assert parts == before


# --- candidates --------------------------------------------------------------

def _sheet():
    """U1 with a pull-up R1 on SIG, R2 on the net SIG crossed (OTH), a rail cap
    far away, and R3 owned by a template."""
    nets = [SimpleNamespace(name="SIG", nodes=[("U1", "1"), ("R1", "1")]),
            SimpleNamespace(name="OTH", nodes=[("U1", "2"), ("R2", "1")]),
            SimpleNamespace(name="GND", nodes=[("U1", "3"), ("C9", "2"), ("R3", "2")]),
            SimpleNamespace(name="X", nodes=[("U1", "4"), ("U1", "5"), ("U1", "6"),
                                             ("R3", "1"), ("C9", "1")])]
    parts = {"U1": _Part("U1", (100.0, 100.0)), "R1": _Part("R1", (80.0, 100.0)),
             "R2": _Part("R2", (80.0, 115.0)), "R3": _Part("R3", (80.0, 130.0)),
             "C9": _Part("C9", (200.0, 200.0))}
    boxes = {r: (p.at_mm[0] - 1.0, p.at_mm[1] - 3.81, p.at_mm[0] + 1.0, p.at_mm[1] + 3.81)
             for r, p in parts.items()}
    res = SimpleNamespace(parts=parts, ref_bboxes=boxes, lane_owned=frozenset(),
                          coupled_decaps=frozenset(), pinned_report={},
                          layer2={"engaged": [{"template": "fb_divider", "owns_refs": ["R3"]}]})
    return res, SimpleNamespace(nets=nets)


def test_candidates_are_own_companions_then_the_crossed_nets_parts():
    res, circuit = _sheet()
    got = ol.candidates(res, circuit, "SIG", {"crossed": ["OTH", "GND"]}, {}, 1)
    refs = [next(iter(c)) for c in got]
    assert refs[:4] == ["R1"] * 4 and set(refs[4:]) == {"R2"}
    assert all(max(abs(v) for v in next(iter(c.values()))) == ol.LANE_MM for c in got)
    # the IC, a template's part and a rail's far cap are never offered
    assert not {"U1", "R3", "C9"} & set(refs)


def test_a_shift_onto_another_body_is_not_offered():
    res, circuit = _sheet()
    res.parts["R2"] = _Part("R2", (80.0, 107.0))
    res.ref_bboxes["R2"] = (79.0, 103.19, 81.0, 110.81)
    got = ol.candidates(res, circuit, "SIG", {"crossed": []}, {}, 1)
    assert {"R1": (0.0, 2.54)} not in got and {"R1": (0.0, -2.54)} in got


def test_a_seat_puts_the_companions_pad_on_its_pins_row(monkeypatch):
    """R1 stands 10 mm out and its SIG pad 3.81 above the row of U1.1, whose tip
    is at (90, 100) facing -x. The first seat is that pad on the row, 5.08 out."""
    from silkroute.schematic.authoring.sch import geometry as g
    res, circuit = _sheet()
    res.catalog = None
    tips = {("U1", "1"): (90.0, 100.0), ("R1", "1"): (80.0, 96.19)}
    monkeypatch.setattr(g, "pin_world_position", lambda part, pad, cat: tips[(part.ref, pad)])
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: (-1.0, 0.0))
    got = ol.seat_candidates(res, circuit, "SIG", {})
    assert got[0] == {"R1": (4.92, 3.81)}
    assert len(got) <= len(ol.SEAT_OUT_MM) * len(ol.SEAT_ACROSS_MM)
    outs = {round(90.0 - (80.0 + c["R1"][0]), 2) for c in got}
    assert outs <= set(ol.SEAT_OUT_MM)                # never further out than the bound
    # on top of an earlier shift of the same part the seat is the total move
    again = ol.seat_candidates(res, circuit, "SIG", {"R1": (2.54, 0.0)})
    assert again[0] == {"R1": (7.46, 3.81)}


# --- the search --------------------------------------------------------------

def _res(labels_on: set):
    """A build whose ``labels_on`` nets are joined by name and recorded as
    conversions."""
    res, _circuit = _sheet()
    geo = Geometry()
    for net in sorted(labels_on):
        geo.labels += [LabelGlyph(at=(0.0, 0.0), net=net), LabelGlyph(at=(5.0, 0.0), net=net)]
        geo.label_last_resort[net] = wf.last_resort_entry(
            (), (), False, stage="L3", cause="crossing", crossed=["OTH"], before=1)
    res.geometry = geo
    res.net_render = {"SIG": "wire", "OTH": "wire"}
    return res


@pytest.fixture(autouse=True)
def _fresh_memo(monkeypatch):
    # SR-3437: the side comb follows the lane search and reads a whole sheet
    # (part values, pin geometry); these tests model the lane search alone.
    from silkroute.schematic.authoring.sch_gd import side_comb
    monkeypatch.setattr(side_comb, "ENABLED", False)
    # #303: the #93 first-round refusals are memoised per process too; one
    # test's refused seeds made a later test skip its shift as "(earlier search)".
    memos = (ol._AFTER_RESCUE, ol._TARGETS, ol._FIRST_ROUND_REFUSED)
    for memo in memos:
        memo.clear()
    yield
    for memo in memos:
        memo.clear()


def _search(monkeypatch, ships: dict, refusal=None):
    """Run ``rescue`` against a fake world: ``ships(seed string) -> nets on labels``."""
    _res0, circuit = _sheet()
    built: list = []

    def shipped(_spec, combo):
        return _res(ships(combo.get("open_lanes")))

    def build(combo):
        built.append(combo.get("open_lanes"))
        return (combo, shipped(None, combo), 0.0, (0, 0, 0, 0))

    monkeypatch.setattr(ol, "shipped", shipped)
    monkeypatch.setattr(ol, "step_refusal", refusal or (lambda *a, **k: None))
    chosen = ({"port_labels": True}, _res({"SIG"}), 0.0, (0, 0, 0, 0))
    ctx = SimpleNamespace(circuit=circuit, spec={})
    taken: list = []
    out = ol.rescue(ctx, chosen, build=build, stop=lambda: False, built=taken)
    return out, chosen, taken, built


def test_the_first_shift_that_ships_fewer_label_nets_is_kept_and_recorded(monkeypatch):
    wires_it = "R1:0,-2.54"
    out, chosen, taken, _built = _search(
        monkeypatch, lambda seed: set() if seed == wires_it else {"SIG"})
    assert out is not chosen and out[0] == {"port_labels": True, "open_lanes": wires_it}
    assert taken == [out]                    # the floors may fall back over it


def test_a_shift_the_guards_refuse_is_not_kept_and_the_search_is_marked(monkeypatch):
    ol.TRACE = []
    try:
        out, _chosen, taken, _built = _search(
            monkeypatch, lambda seed: {"SIG"} if seed in (None, "0") else set(),
            refusal=lambda *a, **k: "shipped sheet worse in a lens")
        trace = list(ol.TRACE)
    finally:
        ol.TRACE = None
    assert out is _chosen and taken == []      # the pick is not marked here ...
    marked = {"port_labels": True, "open_lanes": "0"}
    assert marked in ol._AFTER_RESCUE.values()         # ... but remembered
    assert trace and {t["outcome"] for t in trace} == {"shipped sheet worse in a lens"}
    assert len(trace) <= ol.MAX_TRIALS


def test_a_shift_that_puts_another_net_on_labels_is_refused(monkeypatch):
    out, chosen, taken, built = _search(
        monkeypatch, lambda seed: {"SIG"} if seed in (None, "0") else {"OTH"})
    assert out is chosen and taken == []
    assert built == []                       # no candidate tuple was built for a refusal


def test_the_search_is_bounded_and_skips_a_pick_that_converted_nothing(monkeypatch):
    out, chosen, _taken, _built = _search(monkeypatch, lambda seed: {"SIG"})
    assert out is chosen
    monkeypatch.setattr(ol, "shipped", lambda _s, _c: _res(set()))
    chosen = ({}, _res(set()), 0.0, (0, 0, 0, 0))
    _r, circuit = _sheet()
    assert ol.rescue(SimpleNamespace(circuit=circuit, spec={}), chosen,
                     build=lambda c: pytest.fail("no build"), stop=lambda: False) is chosen
    seeded = ({"open_lanes": "R1:2.54,0"}, _res({"SIG"}), 0.0, (0, 0, 0, 0))
    assert ol.rescue(SimpleNamespace(circuit=circuit, spec={}), seeded,
                     build=lambda c: pytest.fail("no build"), stop=lambda: False) is seeded


def test_after_the_ladder_the_mark_is_written_from_what_the_selector_searched(monkeypatch):
    """The selector's search kept nothing and left the pick unmarked; the pass
    after the ladder marks that same combo without building anything again."""
    _out, chosen, _taken, _built = _search(monkeypatch, lambda seed: {"SIG"})
    monkeypatch.setattr(ol, "search", lambda *a, **k: pytest.fail("searched twice"))
    monkeypatch.setattr("silkroute.schematic.authoring.sch_gd.glue._run_once",
                        lambda spec, **kw: ("built", kw))
    combo, res = ol.after_rescue({}, dict(chosen[0]), "res")
    assert combo == {"port_labels": True, "open_lanes": "0"}
    assert res == ("built", {"diag": None, "port_labels": True, "open_lanes": "0"})
    # a build context or a metered budget: untouched
    assert ol.after_rescue({}, {"x": True}, "r", context={"pinned_refs": {}}) == ({"x": True}, "r")
    assert ol.after_rescue({}, {"x": True}, "r", context={"hex_label_nets": 1})[1] == "r"
    assert ol.after_rescue({}, {"x": True}, "r", metered=True) == ({"x": True}, "r")


def test_a_rung_the_ladder_adds_is_searched_when_it_converts_an_untargeted_net(monkeypatch):
    """SR-3383 item 4: the selector's search targeted SIG; the ladder then composes
    a rung that also converts OTH. ``after_rescue`` searches again from that
    combo, so the ``lane_open`` record is true of OTH too. A rung converting
    only targeted nets, or a combo no search of this process returned, is left."""
    _search(monkeypatch, lambda seed: {"SIG"})
    rung = {"port_labels": True, "open_lanes": "0", "derake_body_ride": True}
    monkeypatch.setattr(ol, "shipped", lambda _s, c: _res(
        {"SIG", "OTH"} if c.get("derake_body_ride") else {"SIG"}))
    assert ol.untargeted({}, rung) == {"OTH"}
    assert ol.untargeted({}, {"port_labels": True, "open_lanes": "R9:2.54,0"}) is None
    searched: list = []
    monkeypatch.setattr(ol, "search",
                        lambda _s, _c, combo, stop=None: searched.append(combo) or combo)
    monkeypatch.setattr("silkroute.parts.authoring.pcb.spec_parse.parse_spec",
                        lambda spec, strict=False: None)
    assert ol.after_rescue({}, dict(rung), "res") == (rung, "res")
    assert searched == [rung]
    monkeypatch.setattr(ol, "shipped", lambda _s, c: _res({"SIG"}))
    assert ol.after_rescue({}, dict(rung), "res") == (rung, "res")
    assert searched == [rung]                       # only targets: not searched again
    monkeypatch.setattr(ol, "TARGET_LADDER_NETS", False)
    monkeypatch.setattr(ol, "shipped", lambda _s, c: _res({"SIG", "OTH"}))
    ol.after_rescue({}, dict(rung), "res")
    assert searched == [rung]                       # the switch off: the behaviour before


# --- the record --------------------------------------------------------------

def test_a_label_left_after_lanes_were_tried_says_so():
    plain = wf.last_resort_entry((), (), False, stage="L3", cause="crossing")
    assert plain["wire_repairs_tried"] == [] and "part_shift" in plain["not_tried"]
    tried = wf.last_resort_entry((), (), True, stage="L3", cause="crossing", crossed=["B"])
    assert tried["wire_repairs_tried"] == [wf.LANE_OPEN]
    assert "part_shift" not in tried["not_tried"] and tried["crossed"] == ["B"]


def test_the_comb_and_rescue_triggers_count_l3_conversions_only():
    geo = Geometry()
    geo.label_last_resort["A"] = wf.last_resort_entry((), (), False, stage="L3", cause="crossing")
    geo.label_last_resort["B"] = wf.last_resort_entry((), (), False, stage="derake",
                                                      cause="wire_on_body")
    build = (None, SimpleNamespace(geometry=geo))
    assert lw.last_resort_labels(build) == 1
    assert list(ol.converted_nets(build)) == ["A", "B"]


# --- the pose's lane ---------------------------------------------------------

class _Pool:
    def __init__(self, boxes=()):
        self.boxes = list(boxes)

    def collides(self, bb, kinds=None):
        return any(bb[0] < b[2] and bb[2] > b[0] and bb[1] < b[3] and bb[3] > b[1]
                   for b in self.boxes)


def _lane_world(cap_y: float = 50.0):
    """A vertical cap C4 (VOUT above, GND below) standing across the row y = 50
    at x = 30; the tap runs along the row from x = 10 to x = 40."""
    parts = {"C4": _Part("C4", (30.0, cap_y))}
    nets = [SimpleNamespace(name="VOUT", nodes=[("C4", "1"), ("U1", "6")]),
            SimpleNamespace(name="GND", nodes=[("C4", "2"), ("U1", "3")])]

    def pin_world(ref, pad):
        x, y = parts[ref].at_mm
        return (x, y - 3.81) if pad == "1" else (x, y + 3.81)

    ctx = SimpleNamespace(circuit=SimpleNamespace(nets=nets), part_at=parts,
                          pin_world=pin_world, wires_so_far=[])
    prim = SimpleNamespace(_body=lambda part, centre, rot, ctx: (
        centre[0] - 1.0, centre[1] - 1.0, centre[0] + 1.0, centre[1] + 1.0))
    plan = {"wires": [SimpleNamespace(a=(10.0, 50.0), b=(40.0, 50.0))]}
    return prim, ctx, plan


def test_the_part_the_tap_crosses_is_stepped_off_the_row():
    prim, ctx, plan = _lane_world()
    need = {"VOUT": 2.54, "GND": 7.62}.__getitem__
    got = lane_open.open_tap_lane(prim, ctx, plan, 50.0, set(), need, lambda ref: _Pool())
    (centre, _rot), = got.values()
    # down: the VOUT pad faces the row and needs one stub; up would need glyph room
    assert centre == (30.0, 57.62)
    assert centre[1] - 3.81 - 50.0 >= 2.54 - 1e-6
    assert abs(centre[1] - 50.0) <= lane_open.REACH_MM


def test_a_part_with_no_clear_step_or_a_wire_on_its_pad_stays():
    prim, ctx, plan = _lane_world()
    need = {"VOUT": 2.54, "GND": 7.62}.__getitem__
    wall = _Pool([(0.0, 0.0, 100.0, 100.0)])
    assert lane_open.open_tap_lane(prim, ctx, plan, 50.0, set(), need, lambda r: wall) == {}
    ctx.wires_so_far = [SimpleNamespace(a=(30.0, 46.19), b=(20.0, 46.19))]
    assert lane_open.open_tap_lane(prim, ctx, plan, 50.0, set(), need,
                                   lambda r: _Pool()) == {}
    ctx.wires_so_far = []
    assert lane_open.open_tap_lane(prim, ctx, plan, 50.0, {"C4"}, need,
                                   lambda r: _Pool()) == {}


def test_a_part_off_the_tap_is_not_a_straddler():
    prim, ctx, plan = _lane_world(cap_y=70.0)
    assert lane_open.straddlers(prim, ctx, lane_open.tap_spans(plan, 50.0), 50.0, set()) == []
    prim, ctx, plan = _lane_world()
    far = {"wires": [SimpleNamespace(a=(40.0, 50.0), b=(60.0, 50.0))]}
    assert lane_open.straddlers(prim, ctx, lane_open.tap_spans(far, 50.0), 50.0, set()) == []


# --- the corpus --------------------------------------------------------------

#: fixture -> nets the recorded pick now SHIPS as wires that main shipped as labels.
#: (SR-3564: i2c_bidir_ports' SDA seat is no longer the recorded pick. Since SR-3292
#: the unseated sheet ships with no label crossed, so the seat, whose SCL run
#: crosses INT's label, is refused; the side comb wires SDA, SCL and INT instead,
#: see ``test_side_comb_3437``.)
WIRED = {"tps25810": ("REF",)}


@pytest.mark.parametrize("fx", sorted(WIRED))
def test_the_recorded_pick_ships_the_net_as_a_wire(fx):
    from kicad_mcp.authoring.sch_gd.verification import golden
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    assert ol.decode(combo.get("open_lanes")), f"{fx}: the recorded pick carries no seed"
    spec = golden.load_spec(fx)
    res = golden.shipped_build(spec, cached_run_once(spec, combo), combo)
    by_name = lw.label_joined_nets((None, res))
    wired = {w.net for w in res.geometry.wires}
    for net in WIRED[fx]:
        assert net not in by_name and net in wired, (fx, net, sorted(by_name))
    for rec in res.geometry.label_last_resort.values():
        assert wf.LANE_OPEN in rec["wire_repairs_tried"], rec
