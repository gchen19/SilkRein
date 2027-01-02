"""#669 — a budgeted build repairs the sheet it writes, and ``best_so_far`` says whether
the pick has passed the check of the sheet as it ships.

* The last repair (``stopped_rescue``) runs for a search a deadline cut short, on time the
  search held back for it, and never past the deadline (fake clock).
* A budget that is already gone buys no repair, and the result says so.
* A lever judged on the sheets as they ship is judged only with time for that and for the
  repair (#960).
* ``build_status``: a pick is unchecked until the ship guard has read its sheet, reads
  refused with the reason while the guard looks for another, and is then named beside the
  pick that replaced it.
* (``slow``) the board of #498, whose default sheet has 5 HARD findings, ships without
  them inside its budget.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest
from silkrein.core import build_status
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    glue,
    lever_wire_first,
    registry_frames,
    registry_select,
    search_stops,
    ship_guard,
    ship_lethal_guard,
    stopped_rescue,
)
from silkrein.schematic.authoring.sch_gd.verification import emit_cache

from tests.util import cpu_yardstick

_G0 = Path(__file__).parent / "data" / "build_budget_498" / "g0_node.json"
_SPEC = {"parts": [{"ref": "R1", "value": "1k", "symbol": "Device:R", "footprint": "0603"}],
         "nets": []}
_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    return now


@pytest.fixture
def record(tmp_path, monkeypatch):
    monkeypatch.setattr(emit_cache, "_RUN_CACHE", {})
    monkeypatch.setattr(build_status, "_RECORDS", [])
    with build_status.recording(tmp_path, "p"):
        yield lambda: build_status.status(tmp_path)[0]["best_so_far"]


def _search(clock, step=5.0) -> None:
    """Candidate builds ``step`` seconds apart until the deadline ends the search."""
    while not build_deadline.stop("lever_candidates"):
        clock[0] += step


def _ladder(clock, stats, rungs, seconds):
    """A ``rescue()`` whose rungs each take ``seconds``, asking as ``rescue_levers`` does."""
    def rescue():
        stats.update(rescue_builds_used=0, rescue_truncated=False)
        for _ in range(rungs):
            if build_deadline.stop("legibility_rescue"):
                stats["rescue_truncated"] = True
                continue
            stats["rescue_builds_used"] += 1        # as ``max_builds`` counts them
            clock[0] += seconds
        return "combo", "res"
    return rescue


# -- the repair's time ------------------------------------------------------------------

def test_the_search_ends_early_enough_for_the_repair_and_the_written_builds(clock):
    with build_deadline.deadline(100) as d:
        _search(clock)
        left = 100 - clock[0]
        assert left >= (build_deadline.REPAIR_UNITS + build_deadline.FINAL_UNITS) * 5
        stats: dict = {}
        assert stopped_rescue.rescue_kwargs(stats)["max_builds"] > 0
        assert stopped_rescue.finish(_ladder(clock, stats, 2, 10.0), stats) == ("combo", "res")
        assert build_deadline.stop("open_lanes")             # only the repair is let through
        assert build_deadline.repair_report(d) == {
            "reserved_seconds": 30.0, "seconds": 20.0, "builds": 2, "complete": True}
        assert clock[0] + build_deadline.FINAL_UNITS * 5 <= 100


@pytest.mark.parametrize("seconds", range(95, 200, 7))
def test_what_the_issues_board_costs_after_its_search_fits(clock, seconds):
    """#960, in stretches as measured on that board: the pick's build 2, the two rungs that
    clear its findings 2.5 and 3, the shipped build 2.8 and its label pass 0.8. With less held
    back the second rung was refused (5 HARD shipped) or the label pass was cut (a LETHAL)."""
    with build_deadline.deadline(seconds):
        _search(clock)
        clock[0] += 2 * 5
        assert build_deadline.room_for_repair()
        with build_deadline.finishing():
            for rung in (2.5, 3.0):
                assert not build_deadline.stop("legibility_rescue"), rung
                clock[0] += rung * 5
        clock[0] += (2.8 + 0.8) * 5
        assert clock[0] <= seconds


def test_a_repair_slower_than_reserved_is_cut_not_the_deadline(clock):
    with build_deadline.deadline(100) as d, search_stops.collecting() as got:
        _search(clock)
        stats: dict = {}
        stopped_rescue.finish(_ladder(clock, stats, 9, 12.0), stats)
        assert 0 < stats["rescue_builds_used"] < 9
        # the first of the written builds is the one that was repaired
        assert clock[0] + (build_deadline.FINAL_UNITS - build_deadline.REPAIRED_UNITS) * 5 <= 100
        assert build_deadline.repair_report(d)["complete"] is False
    assert ("legibility_rescue", "deadline") in got


def test_a_search_that_ended_by_itself_leaves_the_ladder_the_same_time(clock):
    """The search's own check would refuse every rung here: the time left is the time it
    held back for them."""
    def after(rungs):
        clock[0], stats = 0.0, {}
        with build_deadline.deadline(100) as d, search_stops.collecting() as got:
            while clock[0] < 35:
                assert not build_deadline.stop("lever_candidates")
                clock[0] += 5
            stopped_rescue.finish(_ladder(clock, stats, rungs, 10.0), {})
            return stats["rescue_builds_used"], list(d.stopped), list(got)
    assert after(2) == (2, [], [])                        # complete: nothing was cut short
    built, stopped, notes = after(9)
    assert 2 <= built < 9 and stopped == ["legibility_rescue"]
    assert notes == [("legibility_rescue", "deadline")]


def test_a_hierarchys_later_sheets_keep_their_time(clock):
    def rungs_run(names):
        clock[0], stats = 0.0, {}
        with build_deadline.deadline(100):
            for _number, _name in build_deadline.sheets(names):
                _search(clock)
                stopped_rescue.finish(_ladder(clock, stats, 9, 5.0), stats)
                return stats["rescue_builds_used"]
    assert list(build_deadline.sheets(["a", "b"])) == [(1, "a"), (2, "b")]
    assert rungs_run(["a"]) > rungs_run(["a", "b"])


def test_no_time_left_buys_no_repair_and_no_build(clock, monkeypatch):
    monkeypatch.setattr(glue, "_run_once", lambda *_a, **_k: pytest.fail("a build was made"))
    with build_deadline.deadline(10) as d:
        clock[0] = 10.0
        assert build_deadline.stop("lever_candidates")
        assert stopped_rescue.rescue_kwargs({})["max_builds"] == 0
        assert list(stopped_rescue.incumbents({}, {"a": True}, {}, None)) == [{"a": True}, {}]
        assert build_deadline.repair_report(d) == {
            "reserved_seconds": 0.0, "seconds": 0.0, "builds": 0, "complete": False}


def test_a_lever_budget_still_bounds_the_repair(clock):
    with build_deadline.deadline(100):
        _search(clock)
        assert stopped_rescue.rescue_kwargs({}, 0)["max_builds"] == 0
        assert stopped_rescue.rescue_kwargs({}, 2)["max_builds"] == 2


def test_a_search_that_was_not_cut_has_no_repair_to_report(clock):
    with build_deadline.deadline(100) as d:
        build_deadline.stop("lever_candidates")
        assert build_deadline.repair_report(d) is None
        assert stopped_rescue.rescue_kwargs({})["max_builds"] == 0      # a spent work bound


def test_a_pick_with_levers_is_taken_only_with_time_to_check_it(clock):
    """Its checks on the sheet it ships cost about 45 s on the board of #498, which ran a
    300 s build to 314 s; the default sheet needs none."""
    with build_deadline.deadline(100) as d:
        while not d.stopped and not d.stop("lever_accept", taking=True):
            clock[0] += 5
        needs = (build_deadline.CHECK_UNITS + build_deadline.REPAIR_UNITS
                 + build_deadline.FINAL_UNITS) * 5
        assert 100 - clock[0] >= needs
    clock[0] = 0.0
    with build_deadline.deadline(100):
        _search(clock)
        assert 100 - clock[0] < needs                       # {} may search on for longer
    clock[0] = 0.0
    with build_deadline.deadline(100):
        build_deadline.holds({"a": True})
        _search(clock)
        assert 100 - clock[0] >= needs


def test_a_pick_with_no_time_left_for_its_checks_gives_way_to_the_default(clock, record):
    pick, base = (({"a": True}, None, 1.0, (0, 0, 1, 1)), ({}, None, 2.0, (0, 1, 1, 1)))
    with build_deadline.deadline(200):
        for clock[0] in (0.0, 5.0, 10.0, 15.0):
            build_deadline.stop("lever_candidates")
        assert registry_select._checkable(_SPEC, pick, [base]) is pick
        clock[0] = 180.0
        assert registry_select._checkable(_SPEC, base, [base]) is base
        assert not build_deadline.cut_short()
        assert registry_select._checkable(_SPEC, pick, [base]) is base
        registry_select._best(base, "a check")              # the selection's last word
        assert build_deadline.cut_short()                   # so the pick is kept nowhere
    assert "no time was left" in record()["replaced"]["refused"]
    assert registry_select._checkable(_SPEC, pick, [base]) is pick          # no deadline


def test_a_cut_search_reads_its_pick_once_and_repairs_the_default_if_it_is_refused(
        clock, record, monkeypatch):
    """A complete search probes other picks; on the board of #498 that took the 60 s the
    repair needed, and a 300 s build shipped the 5 HARD findings."""
    pick, base = (({"a": True}, None, 1.0, (0, 0, 1, 1)), ({}, None, 2.0, (0, 1, 1, 1)))
    kinds: list = [{}, {"wire_on_body": 3}]
    monkeypatch.setattr(glue, "_run_once", lambda *_a, **_k: "sheet")
    monkeypatch.setattr(ship_lethal_guard, "shipped_lethal_kinds", lambda *_a: kinds.pop(0))
    with build_deadline.deadline(200):
        build_deadline.holds({"a": True})
        _search(clock)
        assert registry_select._checkable(_SPEC, pick, [base]) is pick
        assert registry_select._checkable(_SPEC, pick, [base]) is base
    assert record()["replaced"] == {"levers": {"a": True}, "refused": "wire_on_body: 3"}


def test_under_a_deadline_the_one_repair_is_not_spent_on_a_pick_that_cannot_ship(
        clock, monkeypatch, record):
    kinds = {"good": {}, "shorted": {ship_lethal_guard.SPEC_NET_MERGE: 1}}
    monkeypatch.setattr(ship_lethal_guard, "shipped_lethal_kinds", lambda _s, res: kinds[res])
    monkeypatch.setattr(glue, "_run_once", lambda *_a, **_k: "default")
    pick = {"a": True}
    assert stopped_rescue.start(_SPEC, pick, "shorted", None, {}) == (pick, "shorted")
    with build_deadline.deadline(None, lambda: True):       # a request has time for both
        build_deadline.stop("lever_candidates")
        assert stopped_rescue.start(_SPEC, pick, "shorted", None, {}) == (pick, "shorted")
    build_status.best(pick, (0, 0, 1, 1))
    with build_deadline.deadline(100):
        _search(clock)
        assert stopped_rescue.start(_SPEC, pick, "good", None, {}) == (pick, "good")
        assert stopped_rescue.start(_SPEC, pick, "shorted", None, {}) == ({}, "default")
    assert record()["replaced"] == {"levers": pick, "refused": "nets shorted as drawn: 1"}
    # and the build it repairs is not made a second time to judge the first rung
    monkeypatch.setattr(glue, "_run_once", lambda *_a, **_k: pytest.fail("built again"))
    assert emit_cache.cached_run_once(_SPEC, {}) == "default"


# -- a lever judged on the sheets as they ship (#960) -------------------------------------

@pytest.fixture
def shipped(clock, monkeypatch):
    """Every sheet that is built and read as it ships takes 22 s (the pair 8.8 ordinary steps
    of 5 s) and reads clean; the combos read, in order."""
    read: list = []
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})

    def lens(spec, combo, res=None):
        key = ship_guard._key(spec, combo)
        if key not in ship_guard.SHIPPED_LEX_CACHE:
            clock[0] += 22
            read.append(dict(combo))
            ship_guard.SHIPPED_LEX_CACHE[key] = (0, 0, 0, 0)
        return ship_guard.SHIPPED_LEX_CACHE[key]
    for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(ship_guard, name, lens)
    monkeypatch.setattr(registry_frames, "_final_frame_shorts", lambda *_a: (0, 0, 0, 0))
    monkeypatch.setattr(registry_frames, "_splits_more", lambda *_a: False)
    return read


@pytest.mark.parametrize("compare", [
    lever_wire_first.shipped_not_worse, ship_guard.shipped_lethal_holds])
def test_a_shipped_comparison_never_takes_the_time_of_the_repair(clock, shipped, compare):
    """The nightly of 2026-12-26: asked at 45 s of 162, the comparison ran to 101 s, the repair
    had time for one rung of the two it needs, and the board shipped its 5 HARD findings."""
    held = (build_deadline.REPAIR_UNITS + build_deadline.FINAL_UNITS) * 5
    ran = []
    for asked_at in range(20, 200, 5):
        clock[0] = 0.0
        ship_guard.SHIPPED_LEX_CACHE.clear()
        shipped.clear()
        with build_deadline.deadline(200) as d:
            while clock[0] < asked_at and not build_deadline.stop("lever_candidates"):
                clock[0] += 5
            if d.stopped:
                break
            took = compare(_SPEC, {"a": True}, {})
            ran.append(took)
            assert took is (len(shipped) == 2)              # declined unread, or both read
            assert took or d.stopped == ["shipped_comparison"]
            assert clock[0] + held <= 200, asked_at
    assert ran[0] is True and ran[-1] is False              # both sides of the line were met


def test_a_sheet_whose_candidate_was_slow_to_build_is_expected_to_be_slow(clock, shipped):
    """The orientation gate builds several sheets for one candidate: 16.7 s against 2.4 s
    stretches on the issue's board, and 45 s for the sheet it ships."""
    def compared(slow, asked_at):
        clock[0] = 0.0
        ship_guard.SHIPPED_LEX_CACHE.clear()
        ship_guard.SHIPPED_LEX_CACHE[ship_guard._key(_SPEC, {})] = (0, 0, 0, 0)
        with build_deadline.deadline(200):
            while clock[0] < 40:
                assert not build_deadline.stop("lever_candidates")
                with build_deadline.building(clock[0]):
                    clock[0] += 5
            with build_deadline.building(ship_guard._key(_SPEC, {"a": True})):
                clock[0] += slow
            clock[0] = asked_at
            return lever_wire_first.shipped_not_worse(_SPEC, {"a": True}, {})
    assert compared(5, 80) and compared(30, 40)
    assert not compared(30, 80)


def test_checks_with_nothing_built_between_them_do_not_shrink_the_reserve(clock):
    """A candidate served from the memo, or declined on sight, is followed by a check 0.1 s
    later. Once most stretches were such ones, 0.6 s were held back for a 9 s repair."""
    with build_deadline.deadline(1000) as d:
        for n in range(4):
            assert not build_deadline.stop("lever_candidates")
            with build_deadline.building(n):
                clock[0] += 5
        before = d.repair_reserve(), d.lookahead()
        for _ in range(20):
            clock[0] += 0.1
            assert not build_deadline.stop("lever_accept")
        assert before == (30.0, 35.0)
        assert d.repair_reserve() == 30.0 and d.lookahead() == pytest.approx(35.0, abs=0.2)


def test_the_lane_search_of_the_selection_asks_the_clock(clock):
    """It read only whether another stage had been stopped, and ran from 127 s to 194 s past
    a deadline of 160 s."""
    with build_deadline.deadline(100) as d:
        for clock[0] in (0.0, 5.0, 10.0):
            assert not registry_select._swept_out("open_lanes")
        clock[0] = 90.0
        assert not registry_select._swept_out()             # reads no clock
        assert registry_select._swept_out("open_lanes") and d.stopped == ["open_lanes"]
        assert registry_select._swept_out()
    assert not registry_select._swept_out("open_lanes")     # no deadline


def test_a_shipped_comparison_already_read_costs_no_time(clock, shipped):
    with build_deadline.deadline(100) as d:
        for clock[0] in (0.0, 5.0, 10.0):
            build_deadline.stop("lever_candidates")
        for combo in ({"a": True}, {}):
            ship_guard.SHIPPED_LEX_CACHE[ship_guard._key(_SPEC, combo)] = (0, 0, 0, 0)
        clock[0] = 60.0
        assert lever_wire_first.shipped_not_worse(_SPEC, {"a": True}, {})
        assert not d.stopped and shipped == []


@pytest.mark.parametrize("asked", [None, lambda: False])
def test_without_a_clock_a_shipped_comparison_is_always_made(clock, shipped, asked):
    clock[0] = 1e9
    with build_deadline.deadline(None, asked):
        assert lever_wire_first.shipped_not_worse(_SPEC, {"a": True}, {})
        assert ship_guard.shipped_lethal_holds(_SPEC, {"b": True}, {})
    assert shipped == [{"a": True}, {}, {"b": True}]


# -- best_so_far and the ship check ------------------------------------------------------

def _guard(monkeypatch, lethal, incumbents, record):
    """``guard_ship`` on scripted sheets; returns what the status said while it built an
    incumbent, and what it shipped."""
    during = []
    monkeypatch.setattr(ship_lethal_guard, "shipped_lethal_kinds",
                        lambda _spec, res, _circuit=None: lethal[res])

    def ship(combo):
        during.append(record())
        return "+".join(sorted(combo)) or "{}"
    out = ship_lethal_guard.guard_ship(_SPEC, {"x": True}, "x", incumbents=incumbents,
                                       ship=ship)
    return during, out


def test_a_pick_is_unchecked_until_its_sheet_has_been_read(monkeypatch, record):
    build_status.best({"x": True}, (0, 0, 3, 1), cost=5)
    assert record()["ship_checked"] is False
    _during, (combo, _) = _guard(monkeypatch, {"x": {}}, [], record)
    assert combo == {"x": True}
    assert record() == {"levers": {"x": True}, "lethal": 0, "hard": 0, "soft": 3,
                        "cosmetic": 1, "legibility_cost": 5.0, "ship_checked": True}


def test_a_pick_the_guard_refuses_says_so_and_why(monkeypatch, record):
    """The picks held at 4 and 8 minutes on the board of #498: 0 lethal / 0 hard in the
    search's frame, two nets shorted on the sheet as drawn."""
    build_status.best({"x": True}, (0, 0, 3, 1))
    during, (combo, _) = _guard(
        monkeypatch, {"x": {ship_lethal_guard.SPEC_NET_MERGE: 1}, "{}": {}}, [{}], record)
    assert during[0]["ship_checked"] is False and during[0]["hard"] == 0
    assert during[0]["refused"] == "nets shorted as drawn: 1"
    assert combo == {}
    assert record() == {"levers": {}, "ship_checked": True, "replaced": {
        "levers": {"x": True}, "refused": "nets shorted as drawn: 1"}}


def test_a_refused_pick_that_ships_for_want_of_a_cleaner_one_stays_refused(monkeypatch, record):
    build_status.best({"x": True}, (0, 0, 3, 1))
    bad = {"wire_on_body": 2}
    _during, (combo, _) = _guard(monkeypatch, {"x": bad, "{}": bad}, [{}], record)
    assert combo == {"x": True}
    assert record()["ship_checked"] is False and record()["refused"] == "wire_on_body: 2"


def test_a_sheet_that_cannot_be_read_is_not_called_checked(monkeypatch, record):
    build_status.best({"x": True}, (0, 0, 3, 1))
    _guard(monkeypatch, {"x": None}, [], record)
    assert record()["ship_checked"] is False and "refused" not in record()


def test_a_pick_the_selectors_own_ship_checks_displaced_is_named(record):
    build_status.best({"x": True}, (0, 0, 3, 1))
    build_status.best({"x": True}, (0, 0, 3, 1), displaced_by="a check")
    assert "replaced" not in record()                                # nothing changed
    build_status.best({}, (0, 1, 3, 1), displaced_by="a check")
    assert record()["replaced"] == {"levers": {"x": True}, "refused": "a check"}
    build_status.ship_check({})
    assert record()["ship_checked"] is True and record()["replaced"]["refused"] == "a check"


# -- the issue's board -------------------------------------------------------------------

#: Budget of the board below per CPU second of ``cpu_yardstick`` (#1356). 180 s was fixed, and
#: a slow hosted runner spent it before the first candidate. On a box whose yardstick reads
#: 0.5 the sheet was repaired at 180 s and with the clock run twice as fast, and not at 2.2x.
_SECONDS_PER_YARDSTICK = 360


@_kicad
@pytest.mark.slow
def test_the_g0_board_ships_repaired_inside_its_budget(tmp_path):
    """Before: 5 HARD in the eyeball lens, at 100 s and at 300 s. 100 s is enough on an idle
    4-core box, so a box gets 180 s, and a slower one as much more as it is slower. The search
    stops between candidate builds, so allow a fifth over for a loaded box (as
    test_build_budget_498 does)."""
    from kicad_mcp.tools import authoring
    budget = max(180, round(_SECONDS_PER_YARDSTICK * cpu_yardstick.cpu_seconds()))
    t0 = time.monotonic()
    got = authoring.build_project(json.loads(_G0.read_text()), str(tmp_path),
                                  project_name="g0", build_budget_seconds=budget,
                                  sheet_layout="search")
    wall = time.monotonic() - t0
    block = got["build_budget"]
    said = json.dumps(block)                # whole in the log; pytest shortens a dict
    assert got["ok"] is True and block["search_cut_short"] is True, said
    assert wall <= 1.2 * budget, (wall, said)
    assert block["repair"]["builds"] > 0 and block["repair"]["seconds"] > 0, said
    lex = authoring.score_schematic(str(tmp_path / "g0.kicad_sch"), lens="eyeball")["lex"]
    assert lex[:2] == [0, 0], (lex, said)
    (view,) = build_status.status(tmp_path)
    assert view["best_so_far"]["ship_checked"] is True, view
