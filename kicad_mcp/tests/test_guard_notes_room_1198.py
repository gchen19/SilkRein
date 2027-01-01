"""#1198 — what the last guard says and spends.

* A note of a lane search says which candidate it belongs to, and the searches
  ``ship_finish`` makes of sheets that do not ship leave none on the build's record.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    open_lanes,
    search_stops,
    ship_finish,
)

from kicad_mcp.authoring.sch_gd import ship_guard

SPEC: dict = {"parts": [], "nets": [], "_1198": True}
PICK, ALT = {"decap_anchor": True, "port_labels": True}, {"port_labels": True}
CLEAN, HARD = ((0, 0, 0, 0),) * 2, ((0, 4, 0, 0), (0, 0, 0, 0))


@pytest.fixture(autouse=True)
def memos(monkeypatch):
    for memo in ("SHIPPED_LEX_CACHE", "SHIPPED_TEXT_CACHE"):
        monkeypatch.setattr(ship_guard, memo, {})
    for memo in ("REFUSED", "FINISHED_LEX_CACHE", "LOOKS"):
        monkeypatch.setattr(ship_finish, memo, {})
    for memo in ("_AFTER_RESCUE", "_SEARCH_STOPS"):
        monkeypatch.setattr(open_lanes, memo, {})
    ship_finish.REFUSED[ship_guard._key(SPEC, PICK)] = (dict(PICK), False)


def _look():
    """The second look at the refused ``PICK``, whose one replacement is ``ALT``."""
    return ship_finish.second_look(SPEC, PICK, [(ALT, ALT)], lambda c: False)


# -- point 1: whose note is it ----------------------------------------------------------

@pytest.fixture
def lanes(monkeypatch):
    """A lane search that hits the limits ``limits[combo name]`` (stages); the refused pick
    finishes with 4 HARD and its replacement clean."""
    limits: dict = {}

    @open_lanes._keeping_stops
    def search(_spec, _circuit, combo, _stop):
        for stage in limits.get("+".join(sorted(combo)), ()):
            search_stops.at_limit(stage, 32, 32, "trials")
        return {**combo, "open_lanes": "0"}

    monkeypatch.setattr(open_lanes, "search", search)
    monkeypatch.setattr("silkrein.schematic.authoring.sch_gd.slide_salvage.last_word",
                        lambda sp, c: c)
    monkeypatch.setattr("silkrein.schematic.authoring.sch_gd.glue._run_once",
                        lambda sp, diag=None, **kw: "build")
    monkeypatch.setattr(ship_finish, "_read",
                        lambda sp, c: HARD if "decap_anchor" in c else CLEAN)
    return limits


@search_stops.reported
def _build():
    """The selection's second look, then the step that ships its pick."""
    combo, _res = open_lanes.after_rescue(SPEC, _look(), None)
    return SimpleNamespace(lever_selection={"combo": combo})


def _rows(res):
    return [(r["stage"], r.get("candidate")) for r in
            res.lever_selection.get("stopped_early", [])]


def test_a_limit_hit_only_by_the_sheet_that_lost_is_not_on_the_record(lanes):
    lanes["decap_anchor+port_labels"] = ("side_comb", "pin_pose")
    res = _build()
    assert res.lever_selection["combo"] == {**ALT, "open_lanes": "0"}
    assert _rows(res) == []


def test_a_limit_hit_by_the_sheet_that_ships_is_on_the_record_and_names_it(lanes):
    lanes["decap_anchor+port_labels"] = ("side_comb", "open_lanes")
    lanes["port_labels"] = ("open_lanes",)
    assert _rows(_build()) == [("open_lanes", "port_labels")]


def test_the_lane_search_of_the_selections_own_pick_names_it(lanes):
    """The guard may refuse the pick after this search: its row then says whose it was."""
    lanes["decap_anchor+port_labels"] = ("open_lanes",)
    ctx = SimpleNamespace(spec=SPEC, circuit=None)
    with search_stops.collecting() as got:
        open_lanes.rescue(ctx, (dict(PICK), None, 0.0, (0,) * 4), build=None, stop=lambda: False)
    assert [r["candidate"] for r in got.values()] == ["decap_anchor+port_labels"]


def test_a_stop_the_caller_asked_for_in_a_compared_search_stays_on_the_record(monkeypatch):
    """It is the build that was stopped, not the candidate."""
    told = [False]

    @open_lanes._keeping_stops
    def search(_spec, _circuit, combo, stop):
        told[0] = True
        assert stop()
        return dict(combo)

    monkeypatch.setattr(open_lanes, "search", search)
    monkeypatch.setattr("silkrein.schematic.authoring.sch_gd.slide_salvage.last_word",
                        lambda sp, c: c)
    with build_deadline.deadline(None, lambda: told[0]), search_stops.collecting() as got:
        assert _look() == PICK
    assert got["open_lanes", "stop_requested"] == {
        "stage": "open_lanes", "reason": "stop_requested"}
