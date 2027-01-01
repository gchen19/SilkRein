"""#1125 — the last guard ships a refused pick only after comparing finished sheets.

``ship_guard.guarded_fallback`` may not replace a refused pick with a sheet carrying more
HARDs. It read both before the lane search and with the #438 glyph pass off. On
``tps546c25`` with #914's label fix the refused pick read 5 HARD and the replacement
``{port_labels}`` 6, so the refused pick shipped, although the replacement finishes cleaner.
"""
from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    glyph_clear_for_flip,
    open_lanes,
    search_stops,
    ship_finish,
)

from kicad_mcp.authoring.sch_gd import ship_guard

SPEC: dict = {"parts": [], "nets": [], "_1125": True}
PICK, ALT = {"decap_anchor": True, "port_labels": True}, {"port_labels": True}
BASE_SHIPS = {"derake_body_ride": True}


def _t(combo):
    return (dict(combo), None, 0.0, (0, 0, 0, 0))


def key(c):
    return "+".join(sorted(c)) or "{}"


@pytest.fixture
def sheets(monkeypatch):
    """Tables for the guard's reads (``unfinished``) and the finished sheets (``finished``),
    keyed on the combo after the ladder; ``asked`` lists the sheets that were finished."""
    unfinished, finished, asked = {}, {}, []
    for memo in ("SHIPPED_LEX_CACHE", "PICK_INK_LEX", "PICK_PROD_LEX"):
        monkeypatch.setattr(ship_guard, memo, {})
    for memo in ("REFUSED", "FINISHED_LEX_CACHE", "LOOKS"):
        monkeypatch.setattr(ship_finish, memo, {})

    def ladder(spec, c, metered=False):
        return (dict(c) or dict(BASE_SHIPS)), None

    monkeypatch.setattr(ship_guard, "_post_rescue", lambda *a, **k: (*ladder(*a, **k), None))
    monkeypatch.setattr(ship_guard, "post_rescue", ladder)
    monkeypatch.setattr(ship_guard, "probe_rescue", ladder)
    # the guard's own ink-off lens: the pick has a HARD, nothing else does
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, c, res=None: (0, int(c == PICK), 0, 0))
    for lens in ("shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(ship_guard, lens,
                            lambda spec, c, res=None: (0, unfinished[key(c)], 0, 0))
    monkeypatch.setattr(open_lanes, "finished_combo",
                        lambda spec, c, stop=None: {**c, "open_lanes": "0"})

    def read(spec, c):
        asked.append(key(c))
        n = finished.get(key({k: v for k, v in c.items() if k != "open_lanes"}))
        if n is None:
            raise ValueError(key(c))
        return (0, n, 0, 0), (0, 0, 0, 0)

    monkeypatch.setattr(ship_finish, "_read", read)
    return unfinished, finished, asked


def _select(metered=False):
    pick, alt, base = _t(PICK), _t(ALT), _t({})
    assert ship_guard.guard_fires(SPEC, PICK, metered=metered)
    return ship_guard.guarded_fallback(SPEC, pick, [base, pick, alt], base,
                                       family=lambda t: 0, metered=metered)[0]


def test_a_replacement_that_finishes_cleaner_is_taken(sheets):
    """The tps546c25 shape: 6 HARD against 5 unfinished, 0 against 4 finished."""
    unfinished, finished, asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 4, key(ALT): 0, key(BASE_SHIPS): 0})
    assert _select() == ALT
    # the refused pick, then the replacement; nothing after the one that is taken
    assert asked == [key({**c, "open_lanes": "0"}) for c in (PICK, ALT)]


def test_a_refused_pick_that_finishes_clean_ships_and_nothing_else_is_finished(sheets):
    """A tie at zero: the pick's HARD was read unfinished, and finishing cleared it."""
    unfinished, finished, asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 0, key(ALT): 0, key(BASE_SHIPS): 0})
    assert _select() == PICK
    assert asked == [key({**PICK, "open_lanes": "0"})]


def test_with_no_other_closure_the_default_sheet_is_compared_finished(sheets):
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 1, key(ALT): 2, key(BASE_SHIPS): 0})
    assert _select() == {}


def test_a_replacement_the_guard_already_passes_costs_no_lane_search(sheets):
    """The tps61088 shape: the first closure reads worse, ``{}`` does not. ``{}`` is taken as
    before, and the vetoed closure gets no second chance though it would finish level."""
    unfinished, finished, asked = sheets
    unfinished.update({key(PICK): 3, key(ALT): 4, key(BASE_SHIPS): 1})
    finished.update({key(PICK): 3, key(ALT): 3, key(BASE_SHIPS): 1})
    assert _select() == {}
    assert asked == []


def test_a_vetoed_closure_the_guard_refuses_stays_out(sheets, monkeypatch):
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 4, key(ALT): 0, key(BASE_SHIPS): 0})
    fires = ship_guard.guard_fires
    monkeypatch.setattr(ship_guard, "guard_fires",
                        lambda sp, c, **k: fires(sp, c, **k) or c == ALT)
    assert _select() == {}


def test_a_replacement_that_finishes_worse_is_refused(sheets):
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 1, key(ALT): 2, key(BASE_SHIPS): 2})
    assert _select() == PICK


def test_a_cleaner_refused_pick_does_not_change_the_verdict_on_the_replacement(sheets):
    """The defect as reported: the bar (the unfinished refused pick) moves from 7 to 5 and
    nothing else does. The replacement ships either way."""
    unfinished, finished, _asked = sheets
    finished.update({key(PICK): 4, key(ALT): 0, key(BASE_SHIPS): 0})
    picks = []
    for bar in (7, 5):
        unfinished.update({key(PICK): bar, key(ALT): 6, key(BASE_SHIPS): 6})
        ship_guard.SHIPPED_LEX_CACHE.clear()
        picks.append(_select())
    assert picks == [ALT, ALT]


def test_a_replacement_that_finishes_cleaner_but_not_clean_is_taken(sheets):
    unfinished, finished, asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 2, key(ALT): 1, key(BASE_SHIPS): 1})
    assert _select() == ALT
    assert len(asked) == 2


def test_a_tie_on_finished_sheets_keeps_the_pick(sheets):
    """tps61088's first vetoed closure finishes level with the refused pick, 3 HARD each."""
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 2, key(ALT): 2, key(BASE_SHIPS): 2})
    assert _select() == PICK


def test_a_sheet_that_cannot_be_finished_leaves_the_old_comparison(sheets):
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished[key(PICK)] = 0
    assert _select() == PICK
    finished[key(ALT)] = 1
    del finished[key(PICK)]
    ship_finish.FINISHED_LEX_CACHE.clear()
    assert _select() == PICK


def test_a_budgeted_selection_opens_no_lanes_for_the_comparison(sheets, monkeypatch):
    """The build that ships under a budget opens none either (``after_rescue`` metered)."""
    unfinished, finished, asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    finished.update({key(PICK): 4, key(ALT): 0, key(BASE_SHIPS): 0})
    monkeypatch.setattr(open_lanes, "finished_combo", None)
    assert _select(metered=True) == ALT
    assert asked == [key(PICK), key(ALT)]


def test_a_search_a_clock_cut_is_neither_compared_nor_kept(sheets, monkeypatch):
    _unfinished, finished, _asked = sheets
    finished[key(ALT)] = 0
    monkeypatch.setattr(build_deadline, "cut_short", lambda: True)
    assert ship_finish.finished_lexes(SPEC, ALT) is None
    monkeypatch.setattr(build_deadline, "cut_short", lambda: False)
    assert ship_finish.finished_lexes(SPEC, ALT) == ((0, 0, 0, 0), (0, 0, 0, 0))


def test_the_taken_sheets_lane_search_is_run_once(monkeypatch):
    """What the comparison searched, the shipping step is served."""
    spec = {**SPEC, "_once": True}
    ran = []

    def search(sp, circuit, combo, stop=None):
        ran.append(dict(combo))
        return {**combo, "open_lanes": "0"}

    monkeypatch.setattr(open_lanes, "search", search)
    monkeypatch.setattr(ship_finish, "_read", lambda sp, c: ((0,) * 4, (0,) * 4))
    monkeypatch.setattr("silkrein.schematic.authoring.sch_gd.slide_salvage.last_word",
                        lambda sp, c: c)
    monkeypatch.setattr("silkrein.schematic.authoring.sch_gd.glue._run_once",
                        lambda sp, diag=None, **kw: "build")
    ship_finish.finished_lexes(spec, ALT)
    combo, res = open_lanes.after_rescue(spec, dict(ALT), None)
    assert (combo, res, len(ran)) == ({**ALT, "open_lanes": "0"}, "build", 1)


def test_the_finished_sheet_is_read_with_the_glyph_pass_on(monkeypatch):
    """The guard's own read is made in ``candidate_frame`` (#438); this one is not."""
    from silkrein.schematic.authoring.sch_gd.verification import emit_cache, golden
    seen = []

    def text(*a, **k):
        seen.append(glyph_clear_for_flip._IN_CANDIDATE_FRAME.get())
        return "(kicad_sch)"

    monkeypatch.setattr(golden, "shipped_text", text)
    monkeypatch.setattr(emit_cache, "cached_run_once", lambda *a, **k: None)
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    with contextlib.suppress(Exception):
        ship_guard.shipped_diag_lex(SPEC, ALT)
    ship_finish._read(SPEC, ALT)
    assert seen == [True, False]


@pytest.fixture
def lanes_decide(sheets, monkeypatch):
    """The replacement wins only because its lanes open: 0 HARD with them, 6 without, where
    the refused pick has 4 either way."""
    unfinished, _finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})

    def read(spec, c):
        n = 4 if PICK.items() <= c.items() else 0 if "open_lanes" in c else 6
        return (0, n, 0, 0), (0, 0, 0, 0)

    monkeypatch.setattr(ship_finish, "_read", read)


@pytest.mark.usefixtures("lanes_decide")
def test_a_build_that_opens_no_lanes_takes_the_look_again_without_them():
    picked = _select()
    assert picked == ALT
    assert ship_finish.without_lanes(SPEC, picked) == PICK
    # a pick no second look answered is left alone
    assert ship_finish.without_lanes(SPEC, {"align_decaps": True}) == {"align_decaps": True}


@pytest.mark.usefixtures("lanes_decide")
def test_a_pick_kept_with_lanes_is_asked_again_too(monkeypatch):
    """The other direction: lanes clear the refused pick, and without them it loses."""
    def read(spec, c):
        n = (0 if "open_lanes" in c else 4) if PICK.items() <= c.items() else 1
        return (0, n, 0, 0), (0, 0, 0, 0)

    monkeypatch.setattr(ship_finish, "_read", read)
    assert _select() == PICK
    assert ship_finish.without_lanes(SPEC, PICK) == ALT


@pytest.mark.usefixtures("lanes_decide")
@pytest.mark.parametrize(("context", "built"), [
    ({}, ALT), ({"wire_net_names": True}, PICK), ({"hex_label_nets": ("SDA",)}, PICK),
    ({"pinned_refs": frozenset({"U1"})}, PICK)])
def test_the_build_with_a_context_ships_the_pick_made_without_lanes(monkeypatch, context, built):
    from silkrein.schematic.authoring.sch_gd import glue, registry, selection
    picked = _select()
    monkeypatch.setattr(registry, "select_lever_combo_registry", lambda spec, **k: picked)

    class BuiltError(Exception):
        pass

    def run_once(spec, **kw):
        raise BuiltError({k: v for k, v in kw.items() if k in {**PICK, **ALT}})

    monkeypatch.setattr(glue, "_run_once", run_once)
    with pytest.raises(BuiltError) as got:
        selection._auto_select_levers(SPEC, **context)
    assert got.value.args[0] == built


def _stops(select):
    with search_stops.collecting() as got:
        picked = select()
    return picked, [r for r in got.values() if r["reason"] == "finished_sheet_not_measured"]


def test_a_sheet_that_could_not_be_measured_is_on_the_record(sheets):
    """Kept because nothing could be compared is not kept because it compared better."""
    unfinished, finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    picked, rows = _stops(_select)                      # the refused pick itself fails
    assert picked == PICK
    assert [(r["stage"], r["count"]) for r in rows] == [("ship_guard", 1)]
    assert rows[0]["detail"] == f"{key(PICK)}: ValueError: {key({**PICK, 'open_lanes': '0'})}"

    finished[key(PICK)] = 4                             # now both replacements do
    picked, rows = _stops(_select)
    assert (picked, rows[0]["count"]) == (PICK, 2)
    assert key(ALT) in rows[0]["detail"]
    # the failure is not remembered as an answer: asked again, it is said again
    assert _stops(_select)[1] == rows

    finished.update({key(ALT): 0, key(BASE_SHIPS): 0})  # and a comparison leaves no note
    assert _stops(_select) == (ALT, [])


def test_a_lane_search_a_clock_cut_is_on_the_record(sheets, monkeypatch):
    unfinished, _finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})
    cut = []

    def search(spec, c, stop=None):                     # the clock runs out in here
        cut.append(True)
        return dict(c)

    monkeypatch.setattr(open_lanes, "finished_combo", search)
    monkeypatch.setattr(build_deadline, "cut_short", lambda: bool(cut))
    picked, rows = _stops(_select)
    assert picked == PICK
    assert rows[0]["detail"] == f"{key(PICK)}: the lane search was cut short"


@pytest.mark.parametrize("where", ["finished_combo", "_read"])
@pytest.mark.parametrize("bug", [TypeError, NameError])
def test_a_bug_in_the_second_look_is_raised(sheets, monkeypatch, where, bug):
    """Swallowed, a changed signature would switch the comparison off without a word."""
    unfinished, _finished, _asked = sheets
    unfinished.update({key(PICK): 5, key(ALT): 6, key(BASE_SHIPS): 6})

    def broken(*a, **k):
        raise bug("drifted")

    monkeypatch.setattr(open_lanes if where == "finished_combo" else ship_finish, where, broken)
    with pytest.raises(bug, match="drifted"):
        _select()


@pytest.mark.usefixtures("sheets")
def test_the_note_reaches_the_build_result():
    """``lever_selection["stopped_early"]``, which the build result carries."""
    @search_stops.reported
    def select():
        ship_finish.second_look(SPEC, PICK, [], lambda c: False)
        return SimpleNamespace(lever_selection={})

    assert [r["reason"] for r in select().lever_selection["stopped_early"]] == [
        "finished_sheet_not_measured"]
