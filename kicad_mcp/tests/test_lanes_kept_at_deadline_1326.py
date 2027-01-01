"""#1326 — a build cut short ships the lanes its search had already found, or says it did not.

The second look at a refused pick (``ship_finish``) opens its lanes to compare it finished.
When the clock then had no time left to read that sheet, the pick shipped without the lanes
and nothing in the result said so. These tests run the real selection step on a real sheet,
with a fake clock; only the lever choice and the lane search are stand-ins.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    glue,
    open_lanes,
    registry,
    search_stops,
    selection,
    ship_finish,
)
from silkrein.schematic.authoring.sch_gd.diagnostics import Diagnostics
from silkrein.schematic.authoring.sch_gd.verification import emit_cache

from kicad_mcp.authoring.sch_gd import ship_guard

SPEC = json.loads((Path(__file__).parent / "data" / "build_latency_3260"
                   / "rc_filter_masked.json").read_text())["spec"]
PICK = {"port_labels": True}
LANES = {**PICK, "open_lanes": "C1:2.54,0"}
STEP = 5                                       # seconds between two checks of the search


@pytest.fixture
def world(monkeypatch):
    """``world["lanes"]``: what the lane search answers for the pick. ``world["took"]``: the
    seconds it takes, 300 of the 400 by default, so no room is left to read the sheet."""
    state = {"now": 0.0, "lanes": LANES, "took": 300, "searched": 0, "builds": []}
    monkeypatch.setattr(build_deadline, "_clock", lambda: state["now"])
    for module, memos in ((ship_finish, ("REFUSED", "FINISHED_LEX_CACHE", "LOOKS")),
                          (open_lanes, ("_AFTER_RESCUE", "_SEARCH_STOPS")),
                          (emit_cache, ("_RUN_CACHE",))):
        for memo in memos:
            monkeypatch.setattr(module, memo, {})

    @open_lanes._keeping_stops
    def search(spec, _circuit, combo, _stop):
        state["searched"] += 1
        state["now"] += state["took"]
        search_stops.at_limit("side_comb", 32, 32, "trials")
        return dict(state["lanes"]) if combo == PICK else dict(combo)

    def select(spec, **_kw):
        """Candidates until 60 s, then the guard's second look at the refused ``PICK``."""
        while state["now"] < 60 and not build_deadline.stop("lever_candidates"):
            state["now"] += STEP
        ship_finish.REFUSED[ship_guard._key(spec, PICK)] = (dict(PICK), False)
        return ship_finish.second_look(spec, PICK, [], lambda c: False)

    run_once = glue._run_once

    def counted(spec, **kw):
        state["builds"].append({k: v for k, v in kw.items() if k in LANES})
        return run_once(spec, **kw)

    monkeypatch.setattr(open_lanes, "search", search)
    monkeypatch.setattr(registry, "select_lever_combo_registry", select)
    monkeypatch.setattr(glue, "_run_once", counted)
    return state


def _build(seconds=400, **kw):
    """``(combo, stopped_early rows by (stage, reason), result)`` of one selection."""
    with build_deadline.deadline(seconds):
        res = selection._auto_select_levers(SPEC, **kw)
    sel = res.lever_selection
    return sel["combo"], {(r["stage"], r["reason"]): r for r in sel.get("stopped_early", ())}, res


def test_lanes_found_before_the_clock_ended_the_look_ship(world):
    combo, rows, res = _build()
    assert world["searched"] == 1
    assert "no time left to read it" in rows["ship_guard", "finished_sheet_not_measured"]["detail"]
    assert combo == LANES
    assert res.parts["C1"].at_mm == glue._run_once(SPEC, **LANES).parts["C1"].at_mm
    # the search of the sheet that ships hit a limit: that row is kept with it
    assert rows["side_comb", "trial_limit"]["candidate"] == "port_labels"
    assert ("open_lanes", "search_ended_early") not in rows


def test_the_lanes_cost_no_build_after_the_stop(world):
    """What the comparison built is what ships; the clock has no room for another build."""
    diag = Diagnostics()
    combo, _rows, res = _build(diag=diag)
    assert combo == LANES and world["builds"].count(LANES) == 1
    assert res.diag is diag                    # and the caller's record describes that build
    fresh = Diagnostics()
    glue._run_once(SPEC, diag=fresh, **LANES)
    assert [r.rule for r in fresh.records] == [
        r.rule for r in diag.records if r.rule != "serial_gated_honest_area"
    ][-len(fresh.records):]


def test_lanes_whose_sheet_is_not_at_hand_are_reported(world, monkeypatch):
    monkeypatch.setattr(emit_cache, "held", lambda *a: None)
    combo, rows, _res = _build()
    assert combo == PICK and world["searched"] == 1
    assert rows["open_lanes", "search_ended_early"]["detail"] == (
        "found for the shipped combo and left out: open_lanes=C1:2.54,0")


def test_a_search_that_kept_nothing_is_not_reported_as_left_out(world):
    world["lanes"] = {**PICK, "open_lanes": "0"}
    combo, rows, _res = _build()
    assert combo == PICK
    assert ("open_lanes", "search_ended_early") not in rows
    assert ("side_comb", "trial_limit") in rows


def test_a_build_under_a_clock_ships_no_lanes_an_earlier_build_found(world):
    """#941: what a budgeted build ships does not depend on the builds before it."""
    combo, _rows, _res = _build(None)
    assert combo == LANES
    ship_finish.FINISHED_LEX_CACHE.clear()
    world["now"], world["took"] = 0.0, 0
    combo, rows, _res = _build(60)             # no room to open the pick's lanes at all
    assert combo == PICK and world["searched"] == 1
    assert ("side_comb", "trial_limit") not in rows


@pytest.mark.parametrize("seconds", [None, 1e6])
def test_a_build_that_is_not_cut_short_ships_what_it_did(world, seconds):
    combo, rows, _res = _build(seconds)
    assert combo == LANES and rows.keys() == {("side_comb", "trial_limit")}


def test_lanes_found_beyond_a_picks_own_are_not_lost_either(world, monkeypatch):
    """A rung the ladder added converts more nets, and the search goes on from the seed the
    pick already carries (``untargeted``)."""
    seeded = {**PICK, "open_lanes": "R1:0,2.54"}
    more = {**PICK, "open_lanes": "C1:2.54,0;R1:0,2.54"}
    monkeypatch.setattr(open_lanes, "untargeted", lambda *_a: frozenset({"OUT"}))
    monkeypatch.setattr(open_lanes, "search", lambda *_a, **_k: dict(more))
    with build_deadline.deadline(400) as d:
        assert open_lanes.finished_combo(SPEC, seeded) == more
        d.cut("shipped_comparison")
        combo, res = open_lanes.after_rescue(SPEC, seeded, "res", metered=True)
    assert combo == more and res.parts["C1"].at_mm == glue._run_once(SPEC, **more).parts["C1"].at_mm


def test_the_last_word_on_the_slides_is_kept_with_the_lanes(world, monkeypatch):
    from silkrein.schematic.authoring.sch_gd import slide_salvage
    last = {**LANES, slide_salvage.KEY: True}

    def last_word(spec, combo):
        open_lanes.shipped(spec, last)
        return last
    monkeypatch.setattr(slide_salvage, "last_word", last_word)
    combo, _rows, _res = _build()
    assert combo == last


def test_a_lever_budget_alone_still_opens_no_lanes(world):
    """Metered, not cut short: untouched, whatever an earlier build found."""
    assert open_lanes.finished_combo(SPEC, PICK) == LANES
    with search_stops.collecting() as got:
        assert open_lanes.after_rescue(SPEC, PICK, "res", metered=True) == (PICK, "res")
    assert "left out" in got["open_lanes", "search_ended_early"]["detail"]
