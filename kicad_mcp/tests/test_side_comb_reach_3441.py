"""SR-3441 — the side comb's second plan: one-sided captions, a re-fit, the template-time frame.

``side_comb`` (SR-3437) kept two plans on the routine corpus. Three things stopped
it elsewhere, and each has a piece here, offered as a second (``rich``) plan
when the plain staircase is not kept:

* a part laid on its pin's axis reserved a caption on both neighbouring rows,
  so a part to ground one row above a part to a rail had no slot at all;
* first-fit gives a part the first pose with any slot, so a part standing
  across its neighbours' rows shut them out and nothing tried it another way;
* the plan read the shipped sheet, and the chains are drawn at template time,
  when the decoupler motif's parts stand somewhere else.

A second treatment of that last one (``HIDE_DECOUPLERS``: hide a decoupler in
the plan's way instead of planning round it, with two repairs) wires all of
tps546c25 under the keep rule and ships OFF: the blind judge preferred the
sheet without it. Its tests switch it on.
"""
from __future__ import annotations

import json
import random
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import open_lanes as ol
from silkroute.schematic.authoring.sch_gd import pin_pose as pp
from silkroute.schematic.authoring.sch_gd import side_comb as sc
from silkroute.schematic.authoring.sch_gd.verification import golden

from .test_side_comb_3437 import (
    _TIP_X,
    _assert_legible,
    _fake,
    _item,
    _labels,
    _posed,
    _row,
    _sheet,
)

# --- the one-sided caption slot ----------------------------------------------------

def test_the_rich_plan_offers_an_axis_part_its_captions_on_one_side():
    plain, rich = sc._poses(_item("R4", 1, "rail")), sc._poses(_item("R4", 1, "rail"), True)
    assert plain == ("up", "series")
    assert rich == ("up", "series", "series_below", "series_above")
    linked = {**_item("R4", 1, "sig"), "link": _item("C6", 1, "gnd")}
    assert sc._poses(linked) == ("series",) and sc._poses(linked, True) == sc._AXIS
    assert all(sc._on_axis(p) for p in sc._AXIS) and not sc._on_axis("up")


def test_a_one_sided_slot_leaves_the_other_neighbouring_row_clear():
    it = _item("R1", 3, "gnd")
    both, above, below = (sc.slot_boxes(it, p, sc.D0) for p in sc._AXIS[:1] + sc._AXIS[:0:-1])
    upper = (0.0, _row(2) - sc.ROW_MARGIN, 60.0, _row(2) + sc.ROW_MARGIN)
    lower = (0.0, _row(4) - sc.ROW_MARGIN, 60.0, _row(4) + sc.ROW_MARGIN)

    def on(boxes, wire):
        return any(sc._hit(b, wire) for b in boxes)

    assert on(both, upper) and on(both, lower)
    assert on(above, upper) and not on(above, lower)
    assert on(below, lower) and not on(below, upper)
    # two caption lines stacked on the one side
    assert min(b[1] for b in above) == pytest.approx(it["y"] - it["hw"] - sc.CAPTION_STACK)


def test_the_chain_of_a_one_sided_pose_is_the_series_verb():
    it = {**_item("R1", 3, "gnd"), "pose": "series_above", "depth": 12.7}
    got = sc.chains({"hub": "U1", "items": [it]})
    assert got == {"U1.3": [("series", "R1", 12.7)]}
    assert pp.decode_chains(pp.encode_chains(got)) == got


def test_an_axis_part_to_a_rail_can_end_its_run_on_a_glyph_the_chain_draws():
    """Left to the power pass, the glyph hangs off the far pad of a part lying
    on the axis and its box touches that part's own body by 0.03 mm, which the
    keep rule counts as a glyph on a part (tps546c25 ``R8``). ``ended`` chains
    draw a short run and end it on the glyph instead (the ``label`` step, SR-1967)."""
    it = {**_item("R1", 3, "gnd"), "pose": "series_below", "depth": 12.7}
    sig = {**_item("R2", 5, "sig"), "pose": "series", "depth": 10.16}
    plan = {"hub": "U1", "items": [it, sig], "rich": True}
    got = sc.chains(plan, ended=True)
    assert got == {"U1.3": [("series", "R1", 12.7), ("end", "rail", sc.LINK_GAP)],
                   "U1.5": [("series", "R2", 10.16)]}
    value = pp.encode_chains(got)
    assert value == "U1.3=series.R1:12.7,end.rail:2.54;U1.5=series.R2:10.16"
    assert pp.decode_chains(value) == got
    first, second = pp.entries(value)
    assert first["chain"] == [{"series": "R1", "gap_mm": 12.7}, {"gap_mm": 2.54}, {"label": True}]
    assert first["_clear"] == ["R1", "R2"] == second["_clear"]     # "rail" is no part
    from silkroute.schematic.authoring.sch_gd.draw_keys import chain_entry_keys_error
    assert chain_entry_keys_error(first) is None
    # not the first replay of a plan: its chains as planned have no such run
    assert sc.chains(plan)["U1.3"] == [("series", "R1", 12.7)]


def test_a_rich_plan_refused_for_a_glyph_on_a_part_is_replayed_with_its_runs_ended(monkeypatch):
    """After the sweep, and once. tps546c23 is why it is not the first replay:
    with the runs ended that sheet gains a HARD in the selector's lens."""
    monkeypatch.setattr(sc, "HIDE_DECOUPLERS", True)
    it = {**_item("R1", 3, "gnd", net="SIG"), "pose": "series_below", "depth": 12.7}
    plan = {"hub": "U1", "side": -1, "tip_x": _TIP_X, "items": [it], "skipped": [],
            "orders": 1, "rich": True, "hidden": []}
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: None if "end.rail" in trial[0]["pin_pose"]
                else sc._GLYPH_ON_PART)
    monkeypatch.setattr(sc, "_plans", lambda *a: [plan])
    out = sc.search(ctx, {"open_lanes": "0"}, 1.0)
    assert out["pin_pose"] == "U1.3=series.R1:12.7,end.rail:2.54"
    assert [t["outcome"] for t in sc.TRACE] == [sc._GLYPH_ON_PART, "kept"]
    # another refusal is not answered with it, nor is a plain plan's
    done: set = set()
    trial = {"pin_pose": "U1.3=series.R1:12.7;hide=C9", "open_lanes": "0"}
    assert sc._repair(ctx, plan, trial, None, "draws a wire crossing", done) is None
    again = sc._repair(ctx, plan, trial, None, sc._GLYPH_ON_PART, done)
    assert again["pin_pose"] == "U1.3=series.R1:12.7,end.rail:2.54;hide=C9"
    assert sc._repair(ctx, plan, trial, None, sc._GLYPH_ON_PART, done) is None      # once
    assert sc._repair(ctx, {**plan, "rich": False}, trial, None, sc._GLYPH_ON_PART, set()) is None


# --- the re-fit ----------------------------------------------------------------------

@pytest.mark.parametrize("pads", [(("R1", 2, "gnd"), ("R2", 3, "rail")),
                                  (("R1", 1, "gnd"), ("R2", 2, "rail"), ("R3", 3, "rail")),
                                  (("R1", 4, "rail"), ("R2", 5, "gnd"), ("R3", 6, "rail"))])
def test_a_part_shut_out_by_a_standing_neighbour_gets_a_slot_on_the_axis(pads):
    """A part to ground one row above a part to a rail: each spans the other's
    row. The plain fit leaves one out; the rich one lays one on its axis with
    its captions on the free side, and stands the other beyond it."""
    items = [_item(ref, pad, kind) for ref, pad, kind in pads]
    plain, _n = sc._solve(items, [])
    rich, tried = sc._solve(items, [], rich=True)
    assert len(plain) == len(items) - 1 and len(rich) == len(items)
    assert {p for p, _d in rich.values()} & {"series_above", "series_below"}
    _assert_legible(items, rich)
    # the re-fit is bounded: one part at a time, at each place in the order, with
    # its own poses and held to each axis pose
    assert tried <= 6 + sc.FORCE_ROUNDS * sc.FORCE_PARTS * (len(sc._AXIS) + 1) * len(items)


def test_the_rich_fit_keeps_a_plan_the_plain_fit_already_completes():
    items = [_item(f"R{p}", p, "rail") for p in (1, 2, 3)]
    plain, n_plain = sc._solve(items, [])
    rich, n_rich = sc._solve(items, [], rich=True)
    assert rich == plain and n_rich == n_plain       # nothing left out: no re-fit


def _stepwise_fit(order, static, d0, rich):
    """``_first_fit`` as SR-3437 wrote it: one depth step at a time."""
    placed, rows, names, out = list(static), {}, {}, {}
    for it in order:
        y = it["y"]
        mine = rows.get(y, [])
        series_at = next((dd for dd, pp_ in mine if sc._on_axis(pp_)), None)
        best = None
        for pose in sc._poses(it, rich):
            if best is not None:
                break
            d = d0
            while d <= sc.MAX_DEPTH and (series_at is None or d < series_at):
                ok = not sc._on_axis(pose) or (series_at is None and all(dd < d for dd, _p in mine))
                if ok:
                    bx = sc.slot_boxes(it, pose, d)
                    reach = max([d, *(dd for dd, _p in mine)])
                    own = () if it["own_glyph"] else sc._row_boxes(y, reach, len(it["net"]))
                    if sc._on_axis(pose) or series_at is not None:
                        own = own[:1]
                    ok = not any((b[4] != y and any(sc._hit(r, b) for r in own))
                                 or any(sc._hit(c, b) for c in bx) for b in placed)
                if ok:
                    ok = not any(
                        y2 != y and any(sc._hit(c, r) for c in bx for r in sc._row_boxes(
                            y2, max(dd for dd, _p in lst), names[y2])[:1 if any(
                                sc._on_axis(pp_) for _d, pp_ in lst) else 2])
                        for y2, lst in rows.items())
                if ok:
                    best = (pose, d, bx)
                    break
                d = round(d + sc.STEP, 2)
        if best is None:
            continue
        pose, d, bx = best
        out[it["ref"]] = (pose, d)
        placed += [(*b, y) for b in bx]
        if not it["own_glyph"]:
            rows.setdefault(y, []).append((d, pose))
            names[y] = len(it["net"])
    return out


@pytest.mark.parametrize("rich", [False, True])
def test_skipping_depths_a_box_cannot_fit_at_gives_the_step_by_step_fit(rich):
    """The fit jumps past the box it hit instead of trying every lane (38 s a
    side on tps65263 before, 4.6 s after). Same answer, on random sides."""
    rng = random.Random(3441)
    for _case in range(60):
        pads = rng.sample(range(1, 15), rng.randint(2, 9))
        items = [_item(f"{'C' if rng.random() < 0.3 else 'R'}{i}", pad,
                       rng.choice(("rail", "gnd", "sig")), own_glyph=rng.random() < 0.15,
                       cap_w=rng.choice((4.3, 5.4, 7.6)))
                 for i, pad in enumerate(pads)]
        static = [(u, y, u + rng.uniform(2, 12), y + rng.uniform(2, 12), None)
                  for u, y in ((rng.uniform(8, 50), rng.uniform(95, 140))
                               for _ in range(rng.randint(0, 3)))]
        order = rng.sample(items, len(items))
        assert sc._first_fit(order, static, sc.D0, None, rich) == _stepwise_fit(
            order, static, sc.D0, rich)


# --- the template-time frame -----------------------------------------------------------

def _framed(res, placed: dict, hub_was=(110.0, 105.0)):
    res.diag = SimpleNamespace(records=[SimpleNamespace(
        component="templates", subject="frame", decision="recorded", rule="template_frame",
        features={"placed": placed, "seed": {"U1": [*hub_was, 0.0]}})])
    return res


def test_a_build_records_where_the_motifs_stood_their_parts():
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec("lt3045")
    res = _run_once(spec)
    rec, = [r for r in res.diag.records if r.rule == "template_frame"]
    owned = {r for e in res.layer2["engaged"] for r in e["owns_refs"]}
    assert owned and owned <= set(rec.features["placed"])
    assert "U1" in rec.features["seed"] and not set(rec.features["seed"]) & set(
        rec.features["placed"])
    x, y, rot = rec.features["placed"][min(owned)]
    assert all(isinstance(v, float) for v in (x, y, rot))


def test_the_template_frame_is_read_in_the_shipped_sheets_coordinates(monkeypatch):
    res, circuit = _sheet(monkeypatch)
    # the motif stood C9 30 mm left of the hub's pins, on row 2; the hub has moved since
    res = _framed(_labels(res, {"SIG"}), {"C9": [70.0, _row(2), 0.0]}, hub_was=(100.0, 95.0))
    res.diag.records.append(SimpleNamespace(component="user_pose", decision="posed",
                                            rule="spec_draw", subject="draw[0]", features={}))
    sheet = sc._Sheet(res, circuit)
    box = sheet.template_boxes("U1")["C9"]
    # hub seed (100, 95) -> (110, 105): the frame moves with it
    assert box == pytest.approx((79.0, _row(2) + 7.0, 81.0, _row(2) + 13.0))
    assert sc._Sheet(_labels(_sheet(monkeypatch)[0], {"SIG"}), circuit).template_boxes("U1") == {}


def test_the_rich_plan_clears_a_motifs_part_where_it_stood_at_template_time(monkeypatch):
    """A part some other motif stood on a slot (and a later mover shifted) is
    where a chain would decline. The plain plan does not read the frame (it is
    main's plan); the rich one plans round it."""
    res, circuit = _sheet(monkeypatch)
    plain = sc.plan_side(sc._Sheet(_labels(res, {"SIG"}), circuit), "U1", -1,
                         sc._Sheet(res, circuit).sides()[0][2], set())
    r1 = next(i for i in plain["items"] if i["ref"] == "R1")
    # stand C9 on R1's slot in the template frame only (its shipped box is far away)
    where = {"C9": [_TIP_X - r1["depth"], r1["y"] - 4.0, 0.0]}
    res2, circuit2 = _sheet(monkeypatch)
    sheet = sc._Sheet(_framed(_labels(res2, {"SIG"}), where), circuit2)
    rows = sheet.sides()[0][2]
    again = sc.plan_side(sheet, "U1", -1, rows, set())
    assert sc.chains(again) == sc.chains(plain)
    rich = sc.plan_side(sheet, "U1", -1, rows, set(), rich=True)
    moved = next((i for i in rich["items"] if i["ref"] == "R1"), None)
    assert moved is None or (moved["pose"], moved["depth"]) != (r1["pose"], r1["depth"])
    box = sheet.template_boxes("U1")["C9"]
    for it in rich["items"]:
        for b in sc.slot_boxes(it, it["pose"], it["depth"]):
            x0, x1 = sorted((_TIP_X - b[0], _TIP_X - b[2]))
            assert not sc._hit((x0, b[1], x1, b[3]), box), it["ref"]
    assert rich["hidden"] == []


def test_the_rich_plan_hides_a_decoupler_that_stood_in_a_slot_at_template_time(monkeypatch):
    """tps546c25: on the shipped sheet ``C2`` is 40 mm up the page and ``R7``'s
    slot is clear; when the chain is drawn ``C2`` is at its pin and the chain
    declines. The decoupler motif stands a row of them in front of the pins:
    planned round, 8 of that side's 12 parts get no slot. Under
    ``HIDE_DECOUPLERS`` a decoupler is hidden for the draw instead."""
    monkeypatch.setattr(sc, "HIDE_DECOUPLERS", True)
    res, circuit = _sheet(monkeypatch)
    plain = sc.plan_side(sc._Sheet(_labels(res, {"SIG"}), circuit), "U1", -1,
                         sc._Sheet(res, circuit).sides()[0][2], set())
    r1 = next(i for i in plain["items"] if i["ref"] == "R1")
    where = {"C9": [_TIP_X - r1["depth"], r1["y"] - 4.0, 0.0],      # on R1's slot
             "C8": [_TIP_X - 70.0, _row(1) - 40.0, 0.0]}            # out of the plan's way
    res2, circuit2 = _sheet(monkeypatch, owned=("C1", "C9", "C8"))
    res2.parts["C8"] = res2.parts["C9"]
    res2.ref_bboxes["C8"] = res2.ref_bboxes["C9"]
    sheet = sc._Sheet(_framed(_labels(res2, {"SIG"}), where), circuit2)
    rich = sc.plan_side(sheet, "U1", -1, sheet.sides()[0][2], set(), rich=True)
    # the slots are the plain plan's: the decoupler is not an obstacle ...
    assert sc.chains(rich) == sc.chains(plain)
    # ... it is named, with the plan, and only the one that is in the way
    assert rich["hidden"] == ["C9"] and "hides ['C9']" in sc.describe(rich)
    assert plain["hidden"] == []
    combo = sc._trial_combo(sheet, {"open_lanes": "0"}, rich)
    assert combo["pin_pose"].endswith(";hide=C9")
    assert pp.decode_hidden(combo["pin_pose"]) == ["C9"]
    assert pp.decode_chains(combo["pin_pose"]) == sc.chains(rich)
    # every chain of the value hides it for its own draw
    assert all("C9" in e["_clear"] for e in pp.entries(combo["pin_pose"]))


def test_the_hide_item_of_a_value_round_trips_and_is_no_chain():
    value = "U1.6=up.R1:20.32;U1.7=series.R4:12.7"
    both = pp.with_hidden(value, ["C4", "C2", "C2"])
    assert both == value + ";hide=C2|C4"
    assert pp.decode_hidden(both) == ["C2", "C4"] and pp.decode_hidden(value) == []
    assert pp.decode_chains(both) == pp.decode_chains(value) and pp.decode(both) == {}
    assert pp.with_hidden(both, []) == value and pp.with_hidden(both, ["C9"]) == value + ";hide=C9"
    assert pp.with_hidden(None, []) is None and pp.decode_hidden(None) == []
    posed = ["C2", "C4", "R1", "R4"]
    assert [e["_clear"] for e in pp.entries(both)] == [posed, posed]
    # hidden parts are not posed: no chain step names them
    assert not any("C2" in json.dumps(e["chain"]) for e in pp.entries(both))


# --- a hidden decoupler that comes to rest in the plan's way ----------------------------

def _hiding_plan(monkeypatch):
    """A rich plan that hides C9, and the sheet it was planned on."""
    monkeypatch.setattr(sc, "HIDE_DECOUPLERS", True)
    res, circuit = _sheet(monkeypatch)
    plain = sc.plan_side(sc._Sheet(_labels(res, {"SIG"}), circuit), "U1", -1,
                         sc._Sheet(res, circuit).sides()[0][2], set())
    r1 = next(i for i in plain["items"] if i["ref"] == "R1")
    res2, circuit2 = _sheet(monkeypatch, owned=("C1", "C9"))
    sheet = sc._Sheet(_framed(_labels(res2, {"SIG"}),
                              {"C9": [_TIP_X - r1["depth"], r1["y"] - 4.0, 0.0]}), circuit2)
    plan = sc.plan_side(sheet, "U1", -1, sheet.sides()[0][2], set(), rich=True)
    assert plan["hidden"] == ["C9"]
    return plan, r1, circuit2


def _built(monkeypatch, c9_at):
    res, _c = _sheet(monkeypatch, owned=("C1", "C9"))
    res.parts["C9"] = type(res.parts["C9"])("C9", c9_at)
    res.ref_bboxes["C9"] = (c9_at[0] - 1.0, c9_at[1] - 3.0, c9_at[0] + 1.0, c9_at[1] + 3.0)
    return _labels(res, set())


def test_a_hidden_decoupler_resting_in_the_plan_is_swept_out_on_the_built_sheet(monkeypatch):
    """tps546c25: the spread that moves the decouplers off each other left
    ``C9`` under ``R1``'s rail glyph. Where it went is only on the built sheet."""
    plan, r1, circuit = _hiding_plan(monkeypatch)
    ctx = SimpleNamespace(spec={}, circuit=circuit)
    trial = {"open_lanes": "R9:0,5.08", "pin_pose": "x"}
    # at rest on R1's slot
    built = _built(monkeypatch, (_TIP_X - r1["depth"], r1["y"] - 4.0))
    again = sc._sweep(ctx, plan, trial, built)
    seed = ol.decode(again["open_lanes"])
    assert set(seed) == {"C9", "R9"} and seed["R9"] == (0.0, 5.08)
    dx, dy = seed["C9"]
    assert (dx or dy) and dx % sc.STEP == 0 and dy % sc.STEP == 0
    assert {k: v for k, v in again.items() if k != "open_lanes"} == {"pin_pose": "x"}
    # at rest clear of the plan: nothing to sweep, no second build
    assert sc._sweep(ctx, plan, trial, _built(monkeypatch, (20.0, 20.0))) is None
    # a plan that hides nothing is never swept (the plain plan is main's)
    assert sc._sweep(ctx, {**plan, "hidden": []}, trial, built) is None
    assert sc._sweep(ctx, plan, trial, None) is None


def test_a_motifs_part_is_shifted_only_when_the_plan_hid_it(monkeypatch):
    plan, r1, circuit = _hiding_plan(monkeypatch)
    sheet = sc._Sheet(_built(monkeypatch, (_TIP_X - r1["depth"], r1["y"] - 4.0)), circuit)
    assert sc.evictions(sheet, plan) == {}
    assert set(sc.evictions(sheet, plan, loose=frozenset({"C9"}))) == {"C9"}


def test_the_search_sweeps_a_refused_hiding_plan_once(monkeypatch):
    plan, _r1, _circuit = _hiding_plan(monkeypatch)
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: None if "C9" in ol.decode(trial[0].get("open_lanes"))
                else "puts a power glyph on a part")
    monkeypatch.setattr(sc, "_plans", lambda *a: [plan])
    monkeypatch.setattr(sc, "_sweep", lambda ctx, plan, trial, res: (
        None if "C9" in ol.decode(trial.get("open_lanes"))
        else {**trial, "open_lanes": ol.encode({"C9": (0.0, -5.08)})}))
    out = sc.search(ctx, {"open_lanes": "0"}, 1.0)
    assert [t["outcome"] for t in sc.TRACE] == ["puts a power glyph on a part", "kept"]
    assert ol.decode(out["open_lanes"]) == {"C9": (0.0, -5.08)}
    assert pp.decode_hidden(out["pin_pose"]) == ["C9"]
    # refused again after the sweep: that is the end of it
    monkeypatch.setattr(sc, "TRACE", [])
    monkeypatch.setattr(ol, "step_refusal", lambda *a: "puts a power glyph on a part")
    monkeypatch.setattr(sc, "_sweep", lambda ctx, plan, trial, res: {
        **trial, "open_lanes": ol.encode({"C9": (0.0, -5.08)})})
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo and len(sc.TRACE) == 2


# --- the search offers the plain plan, then the rich one --------------------------------

def _two_plans(monkeypatch):
    """A side whose rich plan differs from its plain one."""
    plain = {"hub": "U1", "side": -1, "tip_x": _TIP_X, "skipped": ["R2"], "orders": 1,
             "items": [{**_item("R1", 2, "rail", net="SIG"), "pose": "up", "depth": sc.D0}]}
    rich = {**plain, "skipped": [], "items": [
        *plain["items"], {**_item("R2", 3, "gnd", net="FB"), "pose": "series_below",
                          "depth": 20.32}]}
    monkeypatch.setattr(sc, "plan_side",
                        lambda sheet, hub, side, rows, taken, rich_=False, **kw:
                        rich if (rich_ or kw.get("rich")) else plain)
    return plain, rich


def test_a_side_is_offered_its_plain_plan_first_and_the_rich_one_when_that_is_refused(
        monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG", "FB"} if "R2" in _posed(combo)
                else {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: None if "R2" in _posed(trial[0])
                else "puts a power glyph on a part")
    _two_plans(monkeypatch)
    out = sc.search(ctx, {"open_lanes": "0"}, 1.0)
    assert _posed(out) == {"R1", "R2"}
    assert [t["outcome"] for t in sc.TRACE] == ["puts a power glyph on a part", "kept"]
    assert "series_below" in sc.TRACE[1]["plan"] and "series.R2:20.32" in out["pin_pose"]


def test_a_kept_plain_plan_is_not_replaced_by_the_rich_one(monkeypatch):
    """lt3045: with ``R2`` laid on the ILIM axis the rich plan is kept too, and
    ships ILIM and PG on labels again. The plain plan is the one the judge saw."""
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set())
    _two_plans(monkeypatch)
    out = sc.search(ctx, {"open_lanes": "0"}, 1.0)
    assert _posed(out) == {"R1"} and [t["outcome"] for t in sc.TRACE] == ["kept"]


def test_a_rich_plan_that_only_hides_a_decoupler_is_a_second_plan(monkeypatch):
    monkeypatch.setattr(sc, "HIDE_DECOUPLERS", True)
    res, circuit = _sheet(monkeypatch)
    sheet = sc._Sheet(_labels(res, {"SIG"}), circuit)
    (hub, side, rows), = sheet.sides()
    assert len(sc._plans(sheet, hub, side, rows, set())) == 1
    plain = sc.plan_side(sheet, hub, side, rows, set())
    r1 = next(i for i in plain["items"] if i["ref"] == "R1")
    res2, circuit2 = _sheet(monkeypatch, owned=("C1", "C9"))
    sheet2 = sc._Sheet(_framed(_labels(res2, {"SIG"}),
                               {"C9": [_TIP_X - r1["depth"], r1["y"] - 4.0, 0.0]}), circuit2)
    got = sc._plans(sheet2, hub, side, sheet2.sides()[0][2], set())
    assert [p["hidden"] for p in got] == [[], ["C9"]]
    assert sc.chains(got[0]) == sc.chains(got[1])


def test_a_rich_plan_equal_to_the_plain_one_is_not_built_twice(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: set())
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo
    # one side, one plan: the fixture's side is complete without a re-fit
    assert [t["outcome"] for t in sc.TRACE] == ["no net comes off labels"]


def test_both_plans_of_a_side_share_the_searchs_build_budget(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: "drops a port name or the legibility floor")
    _two_plans(monkeypatch)
    assert sc.MAX_TRIALS == 8
    monkeypatch.setattr(sc, "MAX_TRIALS", 3)
    combo = {"open_lanes": "0"}
    assert sc.search(ctx, combo, 1.0) is combo
    # plain, plain with port_labels, rich: then the budget is spent
    assert [(t["port_labels"], "series_below" in t["plan"]) for t in sc.TRACE] == [
        (False, False), (True, False), (False, True)]


# --- on the corpus ----------------------------------------------------------------------

def _recorded(fixture: str) -> dict:
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


def test_the_recorded_plans_of_main_are_the_plain_planners():
    """The two sheets SR-3437 combed keep their plan: the plain planner is
    untouched, and a side it wires is never offered the rich one. #443: lt3045's
    plain plan stands each slot a pitch deeper (2.54 mm), past U1's pin-name
    strip; the staircase and its order are unchanged."""
    assert pp.decode_chains(_recorded("lt3045")["pin_pose"]) == {
        "U1.1": [("down", "C1", 43.18)], "U1.4": [("up", "R5", 15.24)],
        "U1.6": [("up", "R3", 25.4), ("down", "R4", 7.62)],
        "U1.7": [("down", "R1", 15.24), ("down", "C3", 7.62)]}
    assert set(pp.decode_chains(_recorded("mcu_decoupling_congestion")["pin_pose"])) == {
        "U1.3", "U1.4", "U1.19", "U1.20"}


def test_tps546c23_is_combed_by_the_rich_plan():
    """The plain plan leaves ``R3 R5 R4`` without a slot and puts ADDR0 on
    labels; the rich one lays ``R3`` and ``R4`` on their axes. That the sheet
    wires BOOT and puts nothing on labels is
    ``test_a_recorded_comb_wires_nets_and_puts_none_on_labels[tps546c23]``."""
    value = _recorded("tps546c23").get("pin_pose")
    steps = pp.decode_chains(value)
    assert steps["U1.1"][0][:2] == ("series", "R3") and steps["U1.3"][0][:2] == ("series", "R4")
    # the BOOT capacitor; #443: 10.16 -> 15.24, planned again past U1's pin-name strip
    assert steps["U1.7"] == [("down", "C5", 15.24)]
    # its decouplers are all posed, and its runs are not ended (that costs it a HARD)
    assert pp.decode_hidden(value) == [] and "end.rail" not in value


def test_lmr33630_is_combed_by_the_rich_plan_on_the_selectors_own_pick():
    """On the recorded combo the fb_divider motif and a lane-owned decoupler
    cage BOOT and SW, and no plan is kept. The selector's pick before its
    legibility ladder has neither, and there the rich plan lays ``L1`` on the
    SW axis under the BOOT capacitor: both nets ship as wires. Only a real
    selection run sees this one (the gate train's registry row did)."""
    combo = _recorded("lmr33630")
    steps = pp.decode_chains(combo.get("pin_pose"))
    assert steps["U1.8"] == [("series", "L1", 10.16)] and steps["U1.7"][0][:2] == ("down", "C3")
    assert pp.decode_hidden(combo["pin_pose"]) == [] and not combo.get("fb_divider")


def test_decouplers_are_not_hidden_by_default_and_tps546c25_is_why(monkeypatch):
    """Switched on, the hiding plan wires all six of tps546c25's converted
    nets under the keep rule and the blind judge prefers the sheet without it,
    in both orders. So it ships off: a decoupler in a slot is planned round,
    a refused rich plan gets no repair, and tps546c25's recorded combo carries
    no comb."""
    assert sc.HIDE_DECOUPLERS is False
    assert not _recorded("tps546c25").get("pin_pose")
    res, circuit = _sheet(monkeypatch)
    plain = sc.plan_side(sc._Sheet(_labels(res, {"SIG"}), circuit), "U1", -1,
                         sc._Sheet(res, circuit).sides()[0][2], set())
    r1 = next(i for i in plain["items"] if i["ref"] == "R1")
    res2, circuit2 = _sheet(monkeypatch, owned=("C1", "C9"))
    sheet = sc._Sheet(_framed(_labels(res2, {"SIG"}),
                              {"C9": [_TIP_X - r1["depth"], r1["y"] - 4.0, 0.0]}), circuit2)
    rich = sc.plan_side(sheet, "U1", -1, sheet.sides()[0][2], set(), rich=True)
    assert rich["hidden"] == []
    moved = next((i for i in rich["items"] if i["ref"] == "R1"), None)
    assert moved is None or (moved["pose"], moved["depth"]) != (r1["pose"], r1["depth"])
    trial = {"pin_pose": "U1.3=series.R1:12.7", "open_lanes": "0"}
    hiding = {**rich, "hidden": ["C9"]}
    assert sc._repair(SimpleNamespace(spec={}, circuit=circuit2), hiding, trial, None,
                      sc._GLYPH_ON_PART, set()) is None
