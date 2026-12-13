"""SR-3277 — ``lever_budget_seconds`` is metered in measured seconds.

The paid panel's ``usb_hs_si`` build #3 (21 parts, 106 connected pins) passed
``lever_budget_seconds=120``. The part-count model priced a pass at 12.3 s, bought
9 candidates, a pass really cost about 27 s, and the build took 342-492 s.

Every test here runs on a stubbed clock: a real small fixture is built (well under a
second a pass) and each candidate pass advances the fake clock by the seconds the
test says a pass costs. No test waits.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch_gd import lever_budget
from silkroute.schematic.authoring.sch_gd.lever_budget import SearchBudget, prior_pass_seconds

from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.selection import (
    _connected_pins,
    estimated_pass_seconds,
    pin_gate_warnings,
)
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec
from tests.util.rebind import rebind_everywhere

PANEL = json.loads((Path(__file__).parent / "data" / "lever_budget_3277"
                    / "usb_hs_si_3.json").read_text())
PANEL_PASS_S = 27.2          # measured: 9 candidate passes in 244.6 s (SR-3260 run 1)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _small_fixture() -> str:
    for fx in list_fixtures():
        if 0 < len(load_spec(fx).get("parts", [])) <= 8:
            return fx
    pytest.skip("no small corpus fixture")


def _stub(monkeypatch, *, pass_seconds, prior=None):
    """A fake clock that each candidate pass advances by ``pass_seconds`` (a number,
    or a function of how many passes ran before), and optionally a fixed pin-model
    price. Returns ``(clock, combos built)``. The build memo is emptied so every
    pass is a real build, as on a cold server."""
    clock = FakeClock()
    built: list[dict] = []
    real = reg._cached_build

    def timed(spec, circuit, combo, spec_key):
        try:
            return real(spec, circuit, combo, spec_key)
        finally:
            clock.now += pass_seconds(len(built)) if callable(pass_seconds) else pass_seconds
            built.append(dict(combo))

    monkeypatch.setattr(lever_budget, "_clock", clock)
    if prior is not None:
        monkeypatch.setattr(lever_budget, "prior_pass_seconds", lambda pins: prior)
    rebind_everywhere(monkeypatch, reg, "_cached_build", timed)
    reg._BUILD_CACHE.clear()
    reg._REGISTRY_COMBO_CACHE.clear()
    reg._RESCUE_COMBO_CACHE.clear()
    return clock, built


# --- the pin model (the price before any pass has run) -------------------------

def test_the_panel_sheet_is_no_longer_priced_from_its_part_count():
    spec = PANEL["spec"]
    assert (len(spec["parts"]), _connected_pins(spec)) == (21, 106)
    assert PANEL["kwargs"]["lever_budget_seconds"] == 120
    assert estimated_pass_seconds(21) == pytest.approx(12.3, abs=0.05)   # the old price
    # measured per pass: 27.2 s mean (SR-3260 run 1, load 8); 53.1 s baseline and
    # 35.7 s mean on this replay (load 10)
    prior = prior_pass_seconds(106)
    assert PANEL_PASS_S <= prior <= 60.0, prior
    assert 2 * prior <= 120, "the panel's budget must still open the search"
    budget = SearchBudget(spec, 120)
    assert budget.pins == 106 and budget.est_pass == prior


def test_pin_model_is_monotone_and_defensive():
    assert prior_pass_seconds(27) < prior_pass_seconds(48) < prior_pass_seconds(106)
    for bad in (0, -5, None, "x"):
        assert prior_pass_seconds(bad) == lever_budget._PRIOR_FLOOR_SECONDS


# --- the panel overrun ---------------------------------------------------------

def test_panel_overrun_stops_inside_the_budget(monkeypatch):
    """THE regression. A 120 s budget on a sheet whose pass costs 27.2 s: the old
    conversion bought 9 passes (245 s of search). Now the search stops when one more
    pass would cross the budget: 4 passes, 109 s."""
    spec = load_spec(_small_fixture())
    clock, built = _stub(monkeypatch, pass_seconds=PANEL_PASS_S,
                         prior=prior_pass_seconds(106))
    t0 = clock.now
    res = run_on_spec(spec, lever_budget_seconds=120)
    sel = res.lever_selection
    assert len(built) == 4 == sel["candidates_run"], built
    assert sel["search_seconds"] == pytest.approx(4 * PANEL_PASS_S, abs=0.1)
    assert clock.now - t0 <= 120
    assert sel["ran"] is True and sel["reason"] == "budget_exhausted"
    assert sel["stop_reason"] == "budget_spent"
    assert sel["est_pass_source"] == "measured"
    assert sel["est_pass_seconds"] == sel["baseline_pass_seconds"] == PANEL_PASS_S
    assert sel["candidates_afforded"] == 4 and sel["budget_seconds"] == 120
    assert "27 s" in sel["stop_detail"] and "4 candidates" in sel["stop_detail"]
    assert sel["rescue_builds_used"] == 0 and sel["rescue_truncated"] is True


def test_a_pin_model_that_is_half_the_real_cost_still_stops_inside_the_budget(monkeypatch):
    """The panel's failure exactly: the price before the search is 12.3 s, a pass
    costs 27.2 s. The baseline's measured time replaces the price."""
    spec = load_spec(_small_fixture())
    clock, built = _stub(monkeypatch, pass_seconds=PANEL_PASS_S, prior=12.3)
    t0 = clock.now
    sel = run_on_spec(spec, lever_budget_seconds=120).lever_selection
    assert len(built) == 4, built
    assert clock.now - t0 <= 120
    assert sel["pin_model_pass_seconds"] == 12.3
    assert sel["est_pass_seconds"] == PANEL_PASS_S


def test_passes_that_get_slower_overrun_by_at_most_one_pass(monkeypatch):
    """The box gets busy mid-search (27 s, 27 s, then 70 s a pass). The pass that
    was already bought finishes late; nothing is bought after it."""
    spec = load_spec(_small_fixture())
    clock, built = _stub(monkeypatch, prior=27.0,
                         pass_seconds=lambda n: 27.0 if n < 2 else 70.0)
    t0 = clock.now
    sel = run_on_spec(spec, lever_budget_seconds=120).lever_selection
    assert len(built) == 3, built
    assert clock.now - t0 <= 120 + 70.0
    assert sel["est_pass_seconds"] == 70.0, "the slowest measured pass is the price"
    assert sel["stop_reason"] == "budget_spent"


def test_the_shipped_combo_is_one_the_search_evaluated(monkeypatch):
    spec = load_spec(_small_fixture())
    for budget in (60, 120, 200, 400):
        _, built = _stub(monkeypatch, pass_seconds=PANEL_PASS_S, prior=PANEL_PASS_S)
        sel = run_on_spec(spec, lever_budget_seconds=budget).lever_selection
        names = ["+".join(sorted(c)) or "{}" for c in built]
        assert sel["candidates_run_combos"] == names
        assert built[0] == {}, "the baseline is always the first pass"
        if sel["rescue_builds_used"] == 0:
            assert sel["combo"] in built, (budget, sel["combo"], built)
        monkeypatch.undo()


# --- a budget too small to search ----------------------------------------------

def test_budget_under_two_modelled_passes_skips_the_search_without_building(monkeypatch):
    spec = load_spec(_small_fixture())
    _, built = _stub(monkeypatch, pass_seconds=PANEL_PASS_S, prior=PANEL_PASS_S)
    res = run_on_spec(spec, lever_budget_seconds=40)
    sel = res.lever_selection
    assert built == [], "no candidate pass may start"
    assert sel["ran"] is False and sel["reason"] == "budget_too_small"
    assert sel["stop_reason"] == "budget_too_small"
    assert sel["combo"] == {}
    assert (sel["candidates_run"], sel["candidates_afforded"]) == (0, 1)
    assert sel["est_pass_source"] == "pin_model" and sel["baseline_pass_seconds"] is None
    assert sel["rescue_builds_used"] == 0 and sel["rescue_truncated"] is True
    assert sel["stop_detail"].startswith("Search not run.")
    assert "54 s" in sel["stop_detail"] and "40 s" in sel["stop_detail"]
    warns = pin_gate_warnings(sel)
    assert len(warns) == 1 and warns[0].startswith("lever_budget_seconds=40: Search not run.")


def test_baseline_slower_than_modelled_skips_the_search_after_it(monkeypatch):
    """The pin model says two passes fit (2 x 12.3 s in 40 s); the baseline then
    takes 27.2 s and one more would not. One pass ran, nothing was selected."""
    spec = load_spec(_small_fixture())
    _, built = _stub(monkeypatch, pass_seconds=PANEL_PASS_S, prior=12.3)
    sel = run_on_spec(spec, lever_budget_seconds=40).lever_selection
    assert built == [{}]
    assert sel["ran"] is False and sel["reason"] == "budget_too_small"
    assert sel["combo"] == {}
    assert sel["baseline_pass_seconds"] == PANEL_PASS_S
    assert "The plain build took 27 s" in sel["stop_detail"]
    assert "about 55 s buys the first candidate" in sel["stop_detail"]


def test_a_skipped_search_emits_what_no_budget_emits_over_the_gate(monkeypatch):
    """Over the size gate, a budget too small to search ships the same geometry the
    build with no budget ships."""
    big = {
        "parts": [{"ref": f"R{i}", "value": "10k", "footprint": "R_0402_1005Metric"}
                  for i in range(32)],
        "nets": [{"name": "N1", "nodes": [["R0", "1"], ["R1", "1"]]}],
    }
    plain = run_on_spec(big)
    assert plain.lever_selection["reason"] == "size_gate"
    _stub(monkeypatch, pass_seconds=5.0, prior=5.0)
    skipped = run_on_spec(big, lever_budget_seconds=1)
    assert skipped.lever_selection["reason"] == "budget_too_small"
    assert skipped.lever_selection["parts"] == 32

    def _pose(res):
        return sorted((ref, repr(pose)) for ref, pose in res.geometry.part_poses.items())
    assert _pose(skipped) == _pose(plain)


# --- a budget that never binds ---------------------------------------------------

def test_a_generous_budget_picks_what_no_budget_picks(monkeypatch):
    spec = load_spec(_small_fixture())
    unbudgeted = run_on_spec(spec).lever_selection
    _, built = _stub(monkeypatch, pass_seconds=1.0, prior=1.0)
    sel = run_on_spec(spec, lever_budget_seconds=100_000).lever_selection
    assert sel["combo"] == unbudgeted["combo"]
    assert sel["ran"] is True and sel["reason"] == "selected"
    assert sel["stop_reason"] == "search_complete" and sel["budget_exhausted"] is False
    assert sel["candidates_run"] == len(built) >= 5


# --- the meter, alone --------------------------------------------------------------

def _budget(monkeypatch, seconds, *, prior=10.0):
    clock = FakeClock()
    monkeypatch.setattr(lever_budget, "_clock", clock)
    monkeypatch.setattr(lever_budget, "prior_pass_seconds", lambda pins: prior)
    return clock, SearchBudget(load_spec(_small_fixture()), seconds)


def test_a_pass_served_from_the_build_memo_does_not_reprice(monkeypatch):
    clock, b = _budget(monkeypatch, 100)
    assert b.take(1)
    b.settle(1, {}, served=True)                 # took no time: tells nothing
    assert b.est_pass == 10.0 and b.baseline is None
    assert b.take(1)
    clock.now += 30.0
    b.settle(1, {"decap_anchor": True})
    assert b.est_pass == 30.0
    assert b.report()["est_pass_source"] == "measured"


def test_a_costly_candidate_is_refused_and_the_walk_goes_on(monkeypatch):
    """SR-816 in seconds: a candidate priced at 50 passes does not fit, a plain one
    after it does, and the report says candidates were left out."""
    clock, b = _budget(monkeypatch, 100)
    assert b.take(1)
    clock.now += 10.0
    b.settle(1, {})
    assert not b.take(50)
    assert b.truncated and not b.exhausted and b.skipped == 1
    assert b.take(1)
    clock.now += 10.0
    b.settle(1, {"align_decaps": True})
    rep = b.report()
    assert rep["stop_reason"] == "costly_candidates_skipped"
    assert rep["reason"] == "budget_exhausted" and rep["candidates_skipped_cost"] == 1
    assert b.passes_left() == 8


def test_zero_and_malformed_budgets_skip_the_search(monkeypatch):
    for seconds in (0, -3, None, "soon"):
        _, b = _budget(monkeypatch, seconds)
        assert not b.take(1)
        assert b.skipped_search and b.passes_left() == 0
        assert b.report()["reason"] == "budget_too_small"


def test_over_the_gate_a_complete_search_reads_selected(monkeypatch):
    _, b = _budget(monkeypatch, 100)
    assert b.take(1)
    b.settle(1, {})
    assert b.report({}, "pin_gate")["reason"] == "selected"
    assert b.report({}, "work_bound")["reason"] == "work_bound"


# --- no budget: nothing here runs ------------------------------------------------

def test_no_budget_never_reads_the_clock(monkeypatch):
    """The default path builds no ``SearchBudget`` and reads no clock, below the
    gate and above it, so its output cannot depend on the box."""
    def boom(*a, **k):
        pytest.fail("an unbudgeted build touched the seconds budget")

    monkeypatch.setattr(lever_budget, "_clock", boom)
    monkeypatch.setattr(SearchBudget, "__init__", boom)
    reg._REGISTRY_COMBO_CACHE.clear()
    fx = _small_fixture()
    sel = run_on_spec(load_spec(fx)).lever_selection
    assert sel == {"ran": True, "reason": "selected", "parts": sel["parts"],
                   "max_parts": 30, "combo": sel["combo"]}
    recorded = json.loads((Path(__file__).parent / "goldens" / "sch_gd_emit"
                           / f"{fx}.combo.json").read_text())["combo"]
    assert sel["combo"] == recorded
    big = {"parts": [{"ref": f"R{i}", "value": "10k", "footprint": "R_0402_1005Metric"}
                     for i in range(32)],
           "nets": [{"name": "N1", "nodes": [["R0", "1"], ["R1", "1"]]}]}
    assert "budget_seconds" not in run_on_spec(big).lever_selection
