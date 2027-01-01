"""#1198 — what the last guard says and spends.

* A note of a lane search says which candidate it belongs to, and the searches
  ``ship_finish`` makes of sheets that do not ship leave none on the build's record.
* Under a clock the second look reads a finished sheet only with room for it, and the last
  repair keeps the time held back for it.
* The guard's readers of a shipped sheet raise a programming error and report a sheet they
  could not measure, and ``None`` still means "unmeasured: the verdict stands".
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    open_lanes,
    search_stops,
    ship_finish,
    stopped_rescue,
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


# -- point 2: room for the second look --------------------------------------------------

STEP = 5                                       # seconds between two checks of the search
SHEET = 22                                     # seconds a finished sheet takes to build and read


@pytest.fixture
def timed(monkeypatch):
    """A fake clock; every finished sheet costs ``SHEET`` seconds and its lane search
    ``timed.lanes``. The pick finishes with 4 HARD, its replacement clean."""
    state = SimpleNamespace(now=0.0, lanes=0, read=[], asked=[])
    monkeypatch.setattr(build_deadline, "_clock", lambda: state.now)

    def finished(_spec, c, stop=None):
        state.now += state.lanes
        return dict(c)

    def read(_spec, c):
        state.now += SHEET
        state.read.append(dict(c))
        return HARD if "decap_anchor" in c else CLEAN

    monkeypatch.setattr(open_lanes, "finished_combo", finished)
    monkeypatch.setattr(ship_finish, "_read", read)
    return state


def _search_until(state, seconds) -> None:
    """Candidate builds ``STEP`` seconds apart, until ``seconds``."""
    while state.now < seconds and not build_deadline.stop("lever_candidates"):
        state.now += STEP


HELD = (build_deadline.REPAIR_UNITS + build_deadline.FINAL_UNITS) * STEP


@pytest.mark.parametrize("lanes_take", [0, 30])
def test_the_second_look_never_takes_the_time_of_the_repair(timed, lanes_take):
    timed.lanes = lanes_take
    picks = []
    for asked_at in range(20, 240, 5):
        ship_finish.FINISHED_LEX_CACHE.clear()
        timed.now, timed.read = 0.0, []
        with build_deadline.deadline(240) as d, search_stops.collecting() as got:
            _search_until(timed, asked_at)
            if d.stopped:
                break
            picks.append(_look())
            assert picks[-1] == (ALT if len(timed.read) == 2 else PICK)
            note = got.get(("ship_guard", "finished_sheet_not_measured"))
            assert (note is None) is (len(timed.read) == 2)
            assert note is None or "no time" in note["detail"]
            # a lane search asks the clock itself; the fixture's does not
            assert timed.now + HELD <= 240 + lanes_take, asked_at
    assert picks[0] == ALT and picks[-1] == PICK       # both sides of the line were met


def test_the_last_repair_still_runs_after_a_second_look_that_was_declined(timed):
    with build_deadline.deadline(140) as d, search_stops.collecting() as got:
        _search_until(timed, 60)
        assert not d.stopped
        assert _look() == PICK
        assert timed.read == []
        assert "no time" in got["ship_guard", "finished_sheet_not_measured"]["detail"]
        stats: dict = {}
        assert stopped_rescue.rescue_kwargs(stats)["max_builds"] > 0

        def rescue():                          # two rungs of 2.5 and 3 steps, as measured
            stats["rescue_truncated"] = False
            for rung in (2.5, 3):
                assert not build_deadline.stop("legibility_rescue")
                timed.now += rung * STEP
            return "combo", "res"
        assert stopped_rescue.finish(rescue, stats) == ("combo", "res")
        assert build_deadline.repair_report(d)["complete"]


def test_a_sheet_whose_candidate_was_slow_to_build_needs_more_room(timed):
    """The orientation gate makes several builds for one candidate, and for its sheet."""
    def reads(slow):
        ship_finish.FINISHED_LEX_CACHE.clear()
        timed.now, timed.read = 0.0, []
        with build_deadline.deadline(200):
            _search_until(timed, 40)
            with build_deadline.building(ship_guard._key(SPEC, PICK)):
                timed.now += slow
            timed.now = 80
            _look()
        return len(timed.read)
    assert reads(STEP) >= 1
    assert reads(30) == 0


def test_once_the_clock_ended_the_look_nothing_more_is_asked_of_the_guard(timed):
    """``fires`` walks a ladder, and a cut one answers about a sheet nobody has built."""
    asked = []
    with build_deadline.deadline(240) as d, search_stops.collecting() as got:
        _search_until(timed, 40)

        def fires(combo):
            asked.append(combo)
            d.cut("legibility_rescue")
            return True
        ship_finish.second_look(SPEC, PICK, [(ALT, ALT), ({}, {"derake_body_ride": True})],
                                fires)
    assert asked == [ALT]
    assert got["ship_guard", "finished_sheet_not_measured"]["count"] == 1


def test_without_a_clock_the_second_look_is_always_taken(timed):
    timed.now = 1e9
    with build_deadline.deadline(None, lambda: False):
        assert _look() == ALT
    ship_finish.FINISHED_LEX_CACHE.clear()
    assert _look() == ALT


def test_a_finished_sheet_already_read_needs_no_room(timed):
    assert _look() == ALT                      # no clock: both are remembered
    with build_deadline.deadline(140) as d:
        _search_until(timed, timed.now + 60)
        assert _look() == ALT
        assert not d.stopped and len(timed.read) == 2


# -- point 3: the readers of the shipped sheet --------------------------------------------

READERS = ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex")


@pytest.fixture
def reader(monkeypatch):
    """The three readers on a sheet that builds and reads clean; ``broken(where, exc)``
    makes one step of them raise: the build, the diagnosis or the production score."""
    from silkrein.schematic.authoring.sch import boundary_score
    from silkrein.schematic.authoring.sch_gd.verification import (
        corpus_render,
        emit_cache,
        golden,
    )
    lex = SimpleNamespace(lethal=(), hard=(), soft=(), cosmetic=())
    steps = {"build": (emit_cache, "cached_run_once", lambda *a, **k: "build"),
             "text": (golden, "shipped_text", lambda *a, **k: "(kicad_sch)"),
             "diagnose": (corpus_render, "diagnose", lambda *a, **k: {"lex": (0, 0, 0, 0)}),
             "score": (boundary_score, "score_schematic", lambda *a, **k: lex)}
    for module, name, good in steps.values():
        monkeypatch.setattr(module, name, good)

    def broken(where, exc):
        def fail(*a, **k):
            raise exc
        monkeypatch.setattr(*steps[where][:2], fail)
    return broken


#: where a bug in each reader's own steps would be raised from
STEPS = [("shipped_diag_lex", "build"), ("shipped_diag_lex", "text"),
         ("shipped_diag_lex", "diagnose"), ("shipped_ink_lex", "diagnose"),
         ("shipped_prod_lex", "score")]


@pytest.mark.parametrize(("name", "where"), STEPS)
@pytest.mark.parametrize("bug", [TypeError, NameError])
def test_a_bug_in_a_reader_is_raised(reader, name, where, bug):
    assert ship_guard.shipped_diag_lex(SPEC, {} if name != "shipped_diag_lex" else ALT)
    ship_guard.SHIPPED_LEX_CACHE.pop(ship_guard._key(SPEC, ALT), None)
    reader(where, bug("drifted"))
    with pytest.raises(bug, match="drifted"):
        getattr(ship_guard, name)(SPEC, ALT if name == "shipped_diag_lex" else {})


@pytest.mark.parametrize(("name", "where"), STEPS)
def test_a_sheet_a_reader_could_not_measure_is_on_the_record(reader, name, where):
    combo = ALT if name == "shipped_diag_lex" else {}
    if name != "shipped_diag_lex":
        ship_guard.shipped_diag_lex(SPEC, combo)
    reader(where, ValueError("no such pin"))
    for _ in range(2):                     # the memo answers the second time, and says it too
        with search_stops.collecting() as got:
            assert getattr(ship_guard, name)(SPEC, combo) is None
        assert list(got.values()) == [{
            "stage": "ship_guard", "reason": "shipped_sheet_not_measured",
            "detail": f"{name.split('_')[1]} lens: ValueError: no such pin",
            "candidate": "+".join(sorted(combo)) or "{}"}]


def test_the_other_lenses_of_an_unmeasured_sheet_say_so_too(reader):
    reader("build", ValueError("no such pin"))
    for name in READERS:
        with search_stops.collecting() as got:
            assert getattr(ship_guard, name)(SPEC, ALT) is None
        assert [r["detail"] for r in got.values()] == ["diag lens: ValueError: no such pin"]


def test_a_measured_sheet_leaves_no_note(reader):
    with search_stops.collecting() as got:
        assert [getattr(ship_guard, n)(SPEC, ALT) for n in READERS] == [(0, 0, 0, 0)] * 3
    assert got == {}


def test_unmeasured_still_leaves_every_verdict_as_it_was(reader):
    """``None`` flips no pick: the guard does not fire, a lethal veto holds, a replacement
    is not called worse, and a comparison that widens the pick set declines."""
    from silkrein.schematic.authoring.sch_gd import lever_wire_first
    reader("build", ValueError("no such pin"))
    assert ship_guard.shipped_lethal_holds(SPEC, ALT, {})
    ship_guard.PICK_INK_LEX[ship_guard._key(SPEC, PICK)] = (0, 0, 0, 0)
    try:
        assert not ship_guard._worse_on_ink(SPEC, (PICK,), ALT)
    finally:
        del ship_guard.PICK_INK_LEX[ship_guard._key(SPEC, PICK)]
    assert not lever_wire_first.shipped_not_worse(SPEC, ALT, {})
    assert not open_lanes.shipped_tiers_held(SPEC, ALT, {})


def test_an_unmeasured_baseline_is_said_by_every_guard_that_meets_it(reader, monkeypatch):
    """Without a baseline the guard cannot fire; its memo must not make that silent."""
    monkeypatch.setattr(ship_guard, "post_rescue", lambda *a, **k: ({}, None))
    reader("build", ValueError("no such pin"))
    for _ in range(2):
        with search_stops.collecting() as got:
            assert ship_guard.rescued_base_lex(SPEC) is None
        assert [(r["stage"], r["reason"], r["candidate"]) for r in got.values()] == [
            ("ship_guard", "shipped_sheet_not_measured", "{}")]


def test_every_unmeasured_sheet_stays_on_the_record(reader):
    """The baseline's row says why the guard was off; a later trial must not replace it."""
    @search_stops.reported
    def select():
        with search_stops.collecting() as inner:       # as the selection keeps its rows
            for combo in ({}, ALT, {}):
                assert ship_guard.shipped_diag_lex(SPEC, combo) is None
        search_stops.replay(list(inner.values()))      # and a memo's are said again
        return SimpleNamespace(lever_selection={})

    reader("build", ValueError("no such pin"))
    assert [r["candidate"] for r in select().lever_selection["stopped_early"]] == [
        "{}", "port_labels"]


def test_each_lens_that_failed_on_a_sheet_is_named(reader):
    ship_guard.shipped_diag_lex(SPEC, ALT)
    reader("diagnose", ValueError("ink"))
    reader("score", ValueError("score"))
    with search_stops.collecting() as got:
        assert ship_guard.shipped_ink_lex(SPEC, ALT) is None
        assert ship_guard.shipped_prod_lex(SPEC, ALT) is None
    assert [r["detail"] for r in got.values()] == [
        "ink lens: ValueError: ink", "prod lens: ValueError: score"]
