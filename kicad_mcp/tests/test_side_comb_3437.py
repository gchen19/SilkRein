"""SR-3437 — comb one side of an IC: fan its companions out together, then draw the wires.

``pin_pose`` (SR-3382) hangs one companion on its pin; the part is wedged among
its IC's pins and the blind judge prefers the sheet without it. ``side_comb``
plans every companion of a hub side at once — a slot per part at a staircase
of depths, a caption slot each, the parts in the way moved out — and replays
the plan as ``pin_pose`` chain items plus an ``open_lanes`` seed.
"""
from __future__ import annotations

import copy
import itertools
import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd import open_lanes as ol
from silkrein.schematic.authoring.sch_gd import pin_pose as pp
from silkrein.schematic.authoring.sch_gd import side_comb as sc
from silkrein.schematic.authoring.sch_gd.verification import golden

from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._withheld_data import require_spec

_TIP_X = 100.0
_ROW0 = 100.0


@dataclass(frozen=True)
class _Part:
    ref: str
    at_mm: tuple
    rotation_deg: float = 0.0


def _row(pad: int) -> float:
    return _ROW0 + 2.54 * (pad - 1)


# --- the chain items of the pin_pose value -------------------------------------

def test_chain_value_round_trips_in_pin_order_and_drops_junk():
    chains = {"U1.19": [("up", "R3", 10.16)],
              "U1.6": [("up", "R1", 20.32), ("down", "R2", 7.62)],
              "U1.7": [("series", "R4", 12.7), ("down", "C6", 2.54)]}
    value = pp.encode_chains(chains)
    assert value == ("U1.6=up.R1:20.32,down.R2:7.62;U1.7=series.R4:12.7,down.C6:2.54;"
                     "U1.19=up.R3:10.16")
    assert pp.decode_chains(value) == chains
    assert pp.encode_chains({}) is None and pp.decode_chains(None) == {}
    for junk in ("junk", "U1.6=sideways.R1:5", "U1.6=up.R1:x", "U1.6=up.R1:-2", "U1.6=up.:5"):
        assert pp.decode_chains(junk) == {}, junk
    # the two kinds of item live in one value and neither reads the other's
    both = value + ";R9@U1.2=up5"
    assert pp.decode_chains(both) == chains and pp.decode(both) == {"R9": ("U1", "2", "up5")}
    assert pp.decode(value) == {}


def test_chain_entries_are_draw_chains_that_clear_each_others_parts():
    from silkrein.schematic.authoring.sch_gd.draw_keys import chain_entry_keys_error
    got = pp.entries("U1.6=up.R1:20.32,down.R2:7.62;U1.7=series.R4:12.7,down.C6:2.54;R9@U1.2=up5")
    posed = ["C6", "R1", "R2", "R4"]
    assert got == [
        {"anchor": "U1.6", "_clear": posed,
         "chain": [{"gap_mm": 20.32}, {"shunt_up": "R1"}, {"gap_mm": 7.62}, {"shunt_down": "R2"}]},
        {"anchor": "U1.7", "_clear": posed,
         "chain": [{"series": "R4", "gap_mm": 12.7}, {"gap_mm": 2.54}, {"shunt_down": "C6"}]},
        {"anchor": "U1.2", "chain": [{"gap_mm": 5.08}, {"shunt_up": "R9"}]}]
    assert all(chain_entry_keys_error(e) is None for e in got)
    assert pp.inject({"parts": []}, "U1.6=up.R1:20.32")["draw"] == pp.entries("U1.6=up.R1:20.32")


# --- the box model and the fit ---------------------------------------------------

def _item(ref, pad, kind, *, net=None, own_glyph=False, cap_w=5.4):
    return {"ref": ref, "hub": "U1", "pad": str(pad), "net": net or f"N{pad}", "y": _row(pad),
            "kind": kind, "other": {"gnd": "GND", "rail": "+3V3"}.get(kind, "X"),
            "span": 7.62, "hw": 1.02, "cap_w": cap_w, "name_w": 4.4, "own_glyph": own_glyph}


def _boxes(items, sol):
    return {it["ref"]: sc.slot_boxes(it, *sol[it["ref"]]) for it in items if it["ref"] in sol}


def _assert_legible(items, sol):
    """No two parts' boxes overlap and no part stands on another row's wire."""
    boxes = _boxes(items, sol)
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            assert not any(sc._hit(x, y) for x in boxes[a] for y in boxes[b]), (a, b)
    reach: dict = {}
    for it in items:
        if it["ref"] in sol and not it["own_glyph"]:
            reach[it["y"]] = max(reach.get(it["y"], 0.0), sol[it["ref"]][1])
    for it in items:
        for y, d in reach.items():
            if it["ref"] in sol and y != it["y"]:
                wire = (0.0, y - sc.ROW_MARGIN, d, y + sc.ROW_MARGIN)
                assert not any(sc._hit(b, wire) for b in boxes[it["ref"]]), (it["ref"], y)


def test_standing_parts_make_a_staircase_the_upper_pin_nearer():
    items = [_item(f"R{p}", p, "rail") for p in (1, 2, 3)]
    sol, tried = sc._solve(items, [])
    assert tried == 6 and {r: p for r, (p, _d) in sol.items()} == dict.fromkeys(
        ("R1", "R2", "R3"), "up")
    depths = [sol[f"R{p}"][1] for p in (1, 2, 3)]
    assert depths[0] == sc.D0 and depths == sorted(depths) and len(set(depths)) == 3
    # the pitch holds a body and its caption slot: no part spans a neighbour's row
    assert min(b - a for a, b in itertools.pairwise(depths)) >= 1.02 + 5.4
    _assert_legible(items, sol)


def test_hanging_parts_make_the_mirrored_staircase_the_lower_pin_nearer():
    items = [_item(f"R{p}", p, "gnd") for p in (1, 2, 3)]
    sol, _tried = sc._solve(items, [])
    depths = [sol[f"R{p}"][1] for p in (1, 2, 3)]
    assert all(p == "down" for p, _d in sol.values())
    assert depths[2] == sc.D0 and depths == sorted(depths, reverse=True)
    _assert_legible(items, sol)


def test_a_divider_on_one_row_stands_and_hangs_off_one_wire():
    items = [_item("R1", 3, "rail", net="FB"), _item("R2", 3, "gnd", net="FB")]
    sol, _tried = sc._solve(items, [])
    # the classic tap: both off one node, nearest the pin
    assert sol == {"R1": ("up", sc.D0), "R2": ("down", sc.D0)}
    _assert_legible(items, sol)
    plan = {"hub": "U1", "items": [{**it, "pose": sol[it["ref"]][0], "depth": sol[it["ref"]][1]}
                                   for it in items]}
    assert sc.chains(plan) == {"U1.3": [("up", "R1", sc.D0), ("down", "R2", 0.0)]}
    value = pp.encode_chains(sc.chains(plan))
    assert value == "U1.3=up.R1:10.16,down.R2:0" and pp.decode_chains(value) == sc.chains(plan)
    assert pp.entries(value)[0]["chain"] == [
        {"gap_mm": 10.16}, {"shunt_up": "R1"}, {"shunt_down": "R2"}]


def test_a_part_that_would_span_a_longer_row_gets_no_slot_rather_than_a_crossing():
    """A part to ground one row ABOVE a standing part: each spans the other's
    row, so one of them has to leave the staircase (on the axis, or not at all)."""
    items = [_item("R1", 2, "gnd"), _item("R2", 3, "rail")]
    sol, _tried = sc._solve(items, [])
    _assert_legible(items, sol)
    assert len(sol) < 2 or "series" in {p for p, _d in sol.values()}


def test_what_stays_is_planned_round():
    wall = (sc.D0 - 2.0, _row(1) - 20.0, sc.D0 + 6.0, _row(1) - 1.5, None)   # above row 1
    free, _n = sc._solve([_item("R1", 1, "rail")], [])
    sol, _n = sc._solve([_item("R1", 1, "rail")], [wall])
    assert free["R1"] == ("up", sc.D0) and sol["R1"][0] == "up" and sol["R1"][1] > sc.D0 + 6.0
    # a pin that is not combed keeps its band: nothing nearer than D0 is ever offered
    assert sc.D0 > sc.BAND


def test_a_capacitor_to_a_signal_is_not_laid_on_the_axis():
    assert sc._poses(_item("C4", 1, "sig"))[0] == "down"
    assert sc._poses(_item("R4", 1, "sig"))[0] == "series"
    assert sc._poses(_item("R4", 1, "rail")) == ("up", "series")
    assert sc._poses({**_item("R4", 1, "sig"), "link": _item("C6", 1, "gnd")}) == ("series",)


def test_many_parts_are_fitted_over_a_fixed_sample_of_orders():
    items = [_item(f"R{p}", p, "rail" if p % 2 else "gnd") for p in range(1, 9)]
    a, tried = sc._solve(items, [])
    assert tried == sc.SAMPLES + 1 and len(a) >= 4
    _assert_legible(items, a)
    assert sc._solve(items, [])[0] == a          # the sample is seeded by the refs


# --- reading a sheet ---------------------------------------------------------------

def _sheet(monkeypatch, *, r9_at=(20.0, 200.0), owned=("C1",)):
    """U1 with seven pins leaving leftward: VIN (decoupler C1), SIG (R1 to a
    rail), FB (R2 up, R3 down), GND, SW on two pins (L1), COMP (R4 then C6 to
    ground). R9 is a part of another net, out of the way unless a test moves it."""
    from silkrein.schematic.authoring.sch import geometry as g
    nets = [("VIN", [("U1", "1"), ("C1", "1"), ("C9", "1")]),
            ("SIG", [("U1", "2"), ("R1", "1")]),
            ("FB", [("U1", "3"), ("R2", "1"), ("R3", "1")]),
            ("GND", [("U1", "4"), ("C1", "2"), ("C9", "2"), ("R3", "2"), ("C6", "2")]),
            ("SW", [("U1", "5"), ("U1", "6"), ("L1", "1")]),
            ("COMP", [("U1", "7"), ("R4", "1")]),
            ("COMP_RC", [("R4", "2"), ("C6", "1")]),
            ("+3V3", [("R1", "2"), ("R2", "2"), ("L1", "2")]),
            ("OTHER", [("R9", "1"), ("Q1", "1")]), ("X", [("R9", "2"), ("Q1", "2")])]
    at = {"U1": (110.0, 105.0), "C1": (92.0, 98.0), "C9": (20.0, 20.0), "R9": r9_at}
    refs = sorted({r for _n, nodes in nets for r, _p in nodes})
    parts = {r: _Part(r, at.get(r, (40.0, 160.0))) for r in refs}
    boxes = {r: (p.at_mm[0] - 1.0, p.at_mm[1] - 3.0, p.at_mm[0] + 1.0, p.at_mm[1] + 3.0)
             for r, p in parts.items()}
    res = SimpleNamespace(
        parts=parts, ref_bboxes=boxes, catalog=None, net_render={"VIN": "power"},
        lane_owned=frozenset(), coupled_decaps=frozenset(), pinned_report={},
        layer2={"engaged": [{"template": "decoupler", "owns_refs": list(owned)}]})
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: (-1.0, 0.0))
    monkeypatch.setattr(g, "pin_world_position",
                        lambda part, pad, cat: (_TIP_X, _row(int(pad))))
    monkeypatch.setattr(sc, "_span", lambda part, catalog: 7.62)
    circuit = SimpleNamespace(
        nets=[SimpleNamespace(name=n, nodes=nodes) for n, nodes in nets],
        parts=[SimpleNamespace(ref=r, value="10k") for r in refs])
    return res, circuit


def _labels(res, on: set):
    from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph
    geo = Geometry()
    geo.labels = [LabelGlyph(net=n, at=(0.0, float(i)), rotation=0)
                  for n in sorted(on) for i in range(2)]
    geo.label_last_resort = {n: {"crossings_before": 1, "crossed": []} for n in on}
    res.geometry = geo
    res.net_render = {**res.net_render, **dict.fromkeys(on, "wire")}
    res.diag = SimpleNamespace(records=[])
    return res


def test_a_side_plan_takes_every_companion_the_decoupler_and_the_chained_part(monkeypatch):
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    assert (hub, side) == ("U1", -1) and [r[2] for r in rows] == list("1234567")
    plan = sc.plan_side(sheet, hub, side, rows, set())
    posed = {i["ref"]: i for i in plan["items"]}
    # every signal pin's companions, and the decoupler standing at the supply pin
    assert set(posed) == {"C1", "R1", "R2", "R3", "R4"} and plan["skipped"] == []
    assert sc.plan_refs(plan) == {"C1", "C6", "R1", "R2", "R3", "R4"}
    assert posed["R1"]["pose"] == "up" and posed["R3"]["pose"] == "down"
    # the R whose far pad feeds one more part to ground takes it along, as one chain
    assert posed["R4"]["pose"] == "series" and posed["R4"]["link"]["ref"] == "C6"
    assert sc.chains(plan)["U1.7"] == [("series", "R4", posed["R4"]["depth"]),
                                       ("down", "C6", sc.LINK_GAP)]
    # a supply pin's decoupler keeps its own glyph: it claims no row wire
    assert posed["C1"]["own_glyph"] and posed["C1"]["pose"] == "down"
    # not planned: a rail's far-off capacitor, a net on two pins of the hub
    assert "C9" not in posed and "L1" not in posed
    _assert_legible(plan["items"], {r: (i["pose"], i["depth"]) for r, i in posed.items()})
    assert "U1 side -1" in sc.describe(plan) and "R4+C6@7(COMP)=series" in sc.describe(plan)


def test_a_part_already_planned_on_another_side_is_not_planned_again(monkeypatch):
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    plan = sc.plan_side(sheet, hub, side, rows, {"R1", "R2", "C6"})
    assert sc.plan_refs(plan) == {"C1", "R3", "R4"}
    r4 = next(i for i in plan["items"] if i["ref"] == "R4")
    assert "link" not in r4


def test_the_placers_own_part_in_the_column_is_evicted_a_motifs_is_planned_round(monkeypatch):
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    plan = sc.plan_side(sheet, hub, side, rows, set())
    r1 = next(i for i in plan["items"] if i["ref"] == "R1")
    # stand R9 on R1's slot: the placer's own part moves, by whole lanes, clear of the plan
    x = _TIP_X - r1["depth"]
    res2, circuit2 = _sheet(monkeypatch, r9_at=(x, r1["y"] - 4.0))
    sheet2 = sc._Sheet(_labels(res2, {"SIG"}), circuit2)
    plan2 = sc.plan_side(sheet2, hub, side, sheet2.sides()[0][2], set())
    assert [(i["ref"], i["pose"], i["depth"]) for i in plan2["items"]] == [
        (i["ref"], i["pose"], i["depth"]) for i in plan["items"]]
    seed = sc.evictions(sheet2, plan2)
    assert set(seed) == {"R9"}
    dx, dy = seed["R9"]
    assert (dx or dy) and dx % sc.STEP == 0 and dy % sc.STEP == 0
    # the same part placed by a motif stays, and R1's slot moves instead
    res3, circuit3 = _sheet(monkeypatch, r9_at=(x, r1["y"] - 4.0), owned=("C1", "R9"))
    sheet3 = sc._Sheet(_labels(res3, {"SIG"}), circuit3)
    plan3 = sc.plan_side(sheet3, hub, side, sheet3.sides()[0][2], set())
    assert sc.evictions(sheet3, plan3) == {}
    r1b = next((i for i in plan3["items"] if i["ref"] == "R1"), None)
    assert r1b is None or (r1b["pose"], r1b["depth"]) != (r1["pose"], r1["depth"])


# --- the search ----------------------------------------------------------------------

def _fake(monkeypatch, wires, refuses=lambda trial: None, declines=lambda combo: 0):
    """A pipeline where ``wires(combo)`` says which nets a combo takes off labels."""
    _res0, circuit = _sheet(monkeypatch)

    def shipped(spec, combo):
        res, _c = _sheet(monkeypatch)
        res = _labels(res, {"SIG", "FB"} - set(wires(combo)))
        res.diag = SimpleNamespace(records=[
            SimpleNamespace(component="user_pose", decision="declined")] * declines(combo))
        return res

    monkeypatch.setattr(ol, "shipped", shipped)
    monkeypatch.setattr(ol, "step_refusal",
                        lambda ctx, trial, current, base_area: refuses(trial))
    monkeypatch.setattr(sc, "TRACE", [])
    monkeypatch.setattr(sc, "ENABLED", True)
    return SimpleNamespace(spec={}, circuit=circuit)


def _posed(combo) -> set:
    return {ref for steps in pp.decode_chains(combo.get("pin_pose")).values()
            for _v, ref, _g in steps}


def test_search_keeps_a_plan_that_wires_its_nets_and_records_it_in_the_combo(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"} if combo.get("pin_pose") else set())
    out = sc.search(ctx, {"open_lanes": "R1:2.54,0;R9:0,5.08"}, 1.0)
    assert _posed(out) == {"C1", "C6", "R1", "R2", "R3", "R4"}
    # an earlier shift of a part the plan poses is dropped: the chain says where it stands
    assert ol.decode(out["open_lanes"]) == {"R9": (0.0, 5.08)}
    # a generated chain is a ``draw`` entry: the labels read outward as on an authored one
    assert out["label_outward_justify"] is True
    assert [t["outcome"] for t in sc.TRACE] == ["kept"]


def test_search_keeps_nothing_it_is_refused(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: "draws a wire crossing")
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo
    assert [t["outcome"] for t in sc.TRACE] == ["draws a wire crossing"]
    assert len(sc.TRACE) <= sc.MAX_TRIALS


def test_a_plan_that_puts_another_net_on_labels_or_wires_none_is_not_kept(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: set())
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo
    assert [t["outcome"] for t in sc.TRACE] == ["no net comes off labels"]
    monkeypatch.setattr(sc, "TRACE", [])
    base = ol.shipped
    monkeypatch.setattr(ol, "shipped", lambda spec, c: _labels(
        base(spec, c), {"FB", "COMP"} if c.get("pin_pose") else {"SIG", "FB"}))
    assert sc.search(ctx, combo, 1.0) is combo
    assert [t["outcome"] for t in sc.TRACE] == ["puts another net on labels"]


def test_a_plan_one_of_whose_chains_declined_is_not_kept(monkeypatch):
    """The part of a declined chain is where the placer left it, in or beside
    a column that was planned without it."""
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"} if combo.get("pin_pose") else set(),
                declines=lambda combo: 1 if combo.get("pin_pose") else 0)
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo
    assert [t["outcome"] for t in sc.TRACE] == ["a planned chain declined"]


def test_a_plan_refused_for_a_port_name_is_offered_once_with_port_labels(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: None if trial[0].get("port_labels")
                else "drops a port name or the legibility floor")
    out = sc.search(ctx, {"open_lanes": "0"}, 1.0)
    assert out["port_labels"] is True and _posed(out)
    assert [(t["port_labels"], t["outcome"]) for t in sc.TRACE] == [
        (False, "drops a port name or the legibility floor"), (True, "kept")]


def test_the_sheet_may_grow_further_than_a_lane_shift_lets_it(monkeypatch):
    seen = []
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"} if combo.get("pin_pose") else set())
    monkeypatch.setattr(ol, "step_refusal",
                        lambda ctx, trial, current, base_area: seen.append(base_area))
    sc.search(ctx, {"open_lanes": "0"}, 100.0)
    # the lane search's test refuses above base * (1 + its bound): the comb's bound through it
    assert seen and seen[0] * (1.0 + ol.MAX_AREA_GROWTH) == pytest.approx(
        100.0 * (1.0 + sc.MAX_AREA_GROWTH))
    assert sc.MAX_AREA_GROWTH > ol.MAX_AREA_GROWTH


def test_search_is_off_by_switch_and_for_a_combo_that_already_carries_poses(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"})
    carried = {"open_lanes": "0", "pin_pose": "R1@U1.1=series"}
    assert sc.search(ctx, carried, 1.0) is carried
    monkeypatch.setattr(sc, "ENABLED", False)
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo and sc.TRACE == []


def test_a_side_with_no_net_on_labels_is_left_alone(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"})      # nothing on labels at all
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo and sc.TRACE == []


# --- on the corpus ---------------------------------------------------------------------

def _recorded(fixture: str) -> dict:
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


def _combed_fixtures() -> list:
    return [fx for fx in golden.list_fixtures() if pp.decode_chains(_recorded(fx).get("pin_pose"))]


def test_the_selector_combs_by_default_and_five_routine_sheets_carry_a_plan():
    """The blind judge preferred the combed sheet on four and tied on
    lmr33630 (see ``side_comb.ENABLED``); lmr33630 and tps546c23 are the rich
    plan's (SR-3441). i2c_bidir_ports joined with SR-3564: SR-3292's ship pass left
    the lane search's SDA seat refused (its SCL run crosses INT's label, the
    unseated sheet now crosses none), and the plain plan then wires SDA, SCL
    and INT (judge: head, both orders). tps56a37 is not a comb: its two chains
    are ``cap_bridge``'s seat of the bootstrap capacitor (#78)."""
    assert sc.ENABLED is True
    assert _combed_fixtures() == ["i2c_bidir_ports", "lmr33630", "lt3045",
                                  "mcu_decoupling_congestion", "tps546c23", "tps56a37"]
    # and the single-part pose search behind it stays off
    assert pp.ENABLED is False


def test_two_decouplers_of_one_plan_do_not_decline_each_others_chains():
    """tps546c25: C10 and C11 stand at adjacent supply pins. Each one's row runs
    through where the decoupler motif left the other, so each chain declined
    against a part its sibling chain was about to move. ``_clear`` hides them."""
    from silkrein.schematic.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec("tps546c25")
    value = "U1.5=down.C10:20.32;U1.6=down.C11:12.7"

    def through_a_sibling(spec):
        res = _run_once(spec)
        return [r.rationale for r in res.diag.records
                if r.component == "user_pose" and r.decision == "declined"
                and "runs through the body of C1" in r.rationale]

    bare = [{k: v for k, v in e.items() if k != "_clear"} for e in pp.entries(value)]
    assert len(through_a_sibling({**copy.deepcopy(spec), "draw": bare})) == 2
    assert through_a_sibling({**copy.deepcopy(spec), "draw": pp.entries(value)}) == []


def test_no_chain_is_the_same_build():
    from silkrein.schematic.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec("lt3045")
    a = _run_once(copy.deepcopy(spec))
    b = _run_once(copy.deepcopy(spec), pin_pose=None)
    assert golden._serialize(a) == golden._serialize(b)


#: Two shipped builds of 80 s each: the nightly tier's.
_SLOW_BUILDS = ("tps546c23",)


@pytest.mark.parametrize("fixture", [
    pytest.param(fx, marks=pytest.mark.slow) if fx in _SLOW_BUILDS else fx
    for fx in _combed_fixtures()])
def test_a_recorded_comb_wires_nets_and_puts_none_on_labels(fixture):
    """The sheet the recorded combo ships connects strictly fewer nets by name
    than the same combo without its comb (and without the ``port_labels`` the
    search may have added with it), and every chain of it was drawn."""
    spec, combo = golden.load_spec(fixture), _recorded(fixture)
    shipped = ol.shipped(spec, combo)
    if shipped is None:  # what ``ol.shipped`` makes of a missing vendor symbol
        require_spec(spec)
    combed = ol._labels(shipped)
    bare = {k: v for k, v in combo.items() if k not in ("pin_pose", "label_outward_justify")}
    plain = ol._labels(ol.shipped(spec, bare))
    if not combed < plain:
        plain = ol._labels(ol.shipped(spec, {k: v for k, v in bare.items() if k != "port_labels"}))
    assert combed < plain, (sorted(combed), sorted(plain))
    assert sc._declines(shipped) == 0
