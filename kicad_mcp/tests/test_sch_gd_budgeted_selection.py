"""SR-708 slice 3: budgeted lever selection — a truncated search, not no search.

The size gate (`_AUTO_LEVER_MAX_PARTS = 30`) is a COST bound: above it a design
gets ONE unselected pass, and SR-801 showed the corpus's three large fixtures
(47/68/115 parts) all emit netlist-correct that way, with their levers switched
off. Slice 2 measured why the ceiling cannot simply be raised — cost is ~N^3.0,
so a *selected* 115-part pass is >= 7 h.

This slice adds the third option the issue asks for: run candidates against a
budget and keep the best so far.

⚠ `max_candidates` IS COUNTED IN CANDIDATES, NOT SECONDS. The selector's output is
locked by `<fx>.combo.json`, by the `<fx>.canon.sch` emits those combos produce,
and by `test_registry_order_independent`; a count cap keeps a truncated search a
pure function of the spec, and `test_budget_is_not_wall_clock` is the tripwire
for that path.

SR-3277: `lever_budget_seconds` no longer converts to such a count. The static
`n_parts` model priced a 106-pin sheet at 12.3 s a pass against 27 s measured and
a 120 s budget ran for 342-492 s, so that budget is now metered in measured
seconds (`lever_budget.SearchBudget`, tests in
`test_sch_gd_lever_budget_3277.py`). It reads a clock by design; nothing that is
not handed a budget does.

Default OFF. Nothing selects differently unless a caller passes
`lever_budget_seconds`, which is asserted here rather than assumed.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.selection import (
    _AUTO_LEVER_MAX_PARTS,
    candidate_budget,
    candidate_cost_units,
    estimated_candidate_seconds,
    estimated_pass_seconds,
)
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec
from tests.util.rebind import rebind_everywhere

# --- the cost model (pure, no builds) ---------------------------------------

def test_cost_model_matches_the_801_measurement():
    """Anchored at 47 parts / 133.9 s with exponent 2.96 (SR-801). The 68- and
    115-part points are PREDICTIONS from that anchor, so they may not match the
    measurement exactly — but they must stay the right order of magnitude, or the
    budget is handing out allowances against a curve that no longer describes the
    emitter."""
    assert estimated_pass_seconds(47) == pytest.approx(133.9, rel=1e-6)
    # measured 479.3 s and 1897.1 s
    assert estimated_pass_seconds(68) == pytest.approx(479.3, rel=0.35)
    assert estimated_pass_seconds(115) == pytest.approx(1897.1, rel=0.35)


def test_cost_model_is_monotone_and_defensive():
    assert estimated_pass_seconds(10) < estimated_pass_seconds(30) \
        < estimated_pass_seconds(115)
    for bad in (0, -1, None, "x"):
        assert estimated_pass_seconds(bad) == float("inf")


def test_candidate_budget_floors_at_one():
    """A budget too small for even one candidate still gets the default `{}`
    build — a budgeted run searches less, it never EMITS less."""
    assert candidate_budget(115, 1) == 1
    assert candidate_budget(115, 0) == 1
    assert candidate_budget(3, 100_000) > 1
    assert candidate_budget(0, 100) == 0          # malformed design


def test_bigger_budget_buys_at_least_as_many_candidates():
    prev = 0
    for secs in (60, 600, 3600, 36_000):
        n = candidate_budget(68, secs)
        assert n >= prev
        prev = n


# --- determinism: the reason this is not a wall-clock budget ----------------

def test_budget_is_not_wall_clock():
    """The tripwire. The selector itself must not READ a clock — if it does, the
    same spec picks different combos on a loaded box than on a quiet one and every
    combo / canon golden becomes load-dependent. The one clock in lever selection
    is `lever_budget._clock`, read only by a `SearchBudget`, which only a caller
    passing `lever_budget_seconds` constructs (SR-3277;
    `test_no_budget_never_reads_the_clock`)."""
    for mod_fn in (reg.select_lever_combo_registry, reg._fold, reg._budgeted_build,
                   candidate_budget, estimated_pass_seconds,
                   estimated_candidate_seconds, candidate_cost_units):
        src = inspect.getsource(mod_fn)
        for forbidden in ("time.monotonic", "time.time", "perf_counter",
                          "datetime.now", "time.process_time"):
            assert forbidden not in src, (
                f"{mod_fn.__qualname__} consults a clock ({forbidden}) — a "
                f"budgeted selection must stay a pure function of the spec")


def test_same_budget_selects_identically():
    """Determinism, end to end: repeat a budgeted selection and get the same
    combo AND the same candidate count. Run twice with a cold-ish and a warm
    cache — the budget charges every candidate EVALUATION, not cache misses,
    precisely so process history cannot change the truncation point."""
    fx = _small_fixture()
    spec = load_spec(fx)
    seen = []
    for _ in range(3):
        st: dict = {}
        combo = reg.select_lever_combo_registry(spec, max_candidates=3, stats=st)
        seen.append((tuple(sorted(combo.items())), st["candidates_tried"],
                     st["budget_exhausted"]))
    assert len(set(seen)) == 1, f"{fx}: budgeted selection drifted across runs: {seen}"


def test_budget_truncation_is_permutation_invariant():
    """The kickoff offers a choice: preserve order-independence under budgeting or
    declare it traded away. It is PRESERVED — the fold walks
    `sorted(LEVERS, key=rank)`, so a truncation cuts at the same RANK boundary
    whatever order the caller supplies. That is why the existing (D) gate covers
    budgeted mode without an exemption."""
    fx = _small_fixture()
    spec = load_spec(fx)
    fwd = reg.select_lever_combo_registry(
        spec, levers=list(reg.LEVERS), max_candidates=4)
    rev = reg.select_lever_combo_registry(
        spec, levers=list(reversed(list(reg.LEVERS))), max_candidates=4)
    assert fwd == rev, f"{fx}: budgeted selection is order-dependent: {fwd} vs {rev}"


# --- the budget actually bounds the search ----------------------------------

def test_budget_caps_candidates_and_latches_exhausted():
    fx = _small_fixture()
    spec = load_spec(fx)
    st: dict = {}
    reg.select_lever_combo_registry(spec, max_candidates=2, stats=st)
    assert st["candidates_tried"] <= 2
    assert st["candidates_available"] == 2
    # 2 candidates cannot cover the 5-combo base sweep, so it must have truncated.
    assert st["budget_exhausted"] is True


def test_unbudgeted_search_reports_complete():
    fx = _small_fixture()
    st: dict = {}
    reg.select_lever_combo_registry(load_spec(fx), stats=st)
    assert st["budget_exhausted"] is False
    assert st["candidates_available"] is None


def test_generous_budget_matches_the_unbudgeted_pick():
    """A budget large enough to never bind must select what the unbudgeted
    selector selects — otherwise budgeting is not a truncation of the same
    search, it is a different search."""
    fx = _small_fixture()
    spec = load_spec(fx)
    assert reg.select_lever_combo_registry(spec, max_candidates=10_000) == \
        reg.select_lever_combo_registry(spec)


# --- the report -------------------------------------------------------------

def test_budget_opens_the_size_gate_and_reports_the_truncation():
    """The point of the slice: a design ABOVE the ceiling that states a budget
    gets a real (if truncated) selection, and the report says which."""
    big = _over_gate_spec()
    res = run_on_spec(big, lever_budget_seconds=600)     # SR-3277: seconds, measured
    sel = res.lever_selection
    assert sel["ran"] is True, "a budgeted large design must not be size-gated out"
    assert sel["parts"] > _AUTO_LEVER_MAX_PARTS
    assert sel["budget_seconds"] == 600
    assert isinstance(sel["candidates_tried"], int)
    assert "est_pass_seconds" in sel
    if sel["budget_exhausted"]:
        assert sel["reason"] == "budget_exhausted", (
            "a truncated search must not read as a complete one")


def test_no_budget_leaves_the_size_gate_exactly_as_it_was():
    """Default-OFF, asserted. Without a budget a large design still reports the
    size-gate skip verbatim — slice 1's contract is untouched."""
    res = run_on_spec(_over_gate_spec())
    sel = res.lever_selection
    assert sel["ran"] is False
    assert sel["reason"] == "size_gate"
    assert "budget_seconds" not in sel


def test_budget_is_context_not_an_override():
    """`lever_budget_seconds` must not count as an explicit lever — if it did,
    asking for a budget would BYPASS the selection the budget exists to enable."""
    fx = _small_fixture()
    res = run_on_spec(load_spec(fx), lever_budget_seconds=10_000)
    assert res.lever_selection["ran"] is True
    assert res.lever_selection["reason"] != "explicit_levers"


# --- helpers ----------------------------------------------------------------

def _small_fixture() -> str:
    for fx in list_fixtures():
        n = len(load_spec(fx).get("parts", []))
        if 0 < n <= 8:                     # keep the per-candidate cost tiny
            return fx
    pytest.skip("no small corpus fixture")


def _over_gate_spec() -> dict:
    """A synthetic design just over the ceiling. Synthetic on purpose: the real
    large fixtures are 133.9 s+ PER CANDIDATE (SR-801) and cannot ride a routine
    tier, and this asserts gate/report plumbing, not layout quality."""
    n = _AUTO_LEVER_MAX_PARTS + 2
    return {
        "parts": [{"ref": f"R{i}", "value": "10k", "footprint": "R_0402_1005Metric"}
                  for i in range(n)],
        "nets": [{"name": "N1", "connections": [{"ref": "R0", "pin": "1"},
                                                {"ref": "R1", "pin": "1"}]}],
    }


# --- SR-817: the rescue draws on the same allowance ----------------------------
#
# The SR-708 meter covered the lever SEARCH; ``rescue_levers`` ran after it,
# unmetered — and it was both the expensive phase (every cold k=1 row overran
# 4-12x) and the only phase that changed the pick (the deepest budgeted search
# never moved the emit; the rescue at k=1 did). The design doc's "a 1-candidate
# budget yields the default build" was FALSE until the rescue was metered from
# the search's remaining allowance.

def _rescue_active_fixture() -> str:
    """wheatstone_bridge_rail: the fixture the registry tests pin as
    rescue-COMPOSING (its golden records label_outward_justify that the
    registry never picks — the rescue adds it)."""
    return "wheatstone_bridge_rail"


def _clear_selection_caches():
    reg._REGISTRY_COMBO_CACHE.clear()
    reg._RESCUE_COMBO_CACHE.clear()


def test_k1_budget_yields_the_default_build_cold(monkeypatch):
    """THE restored contract. At a budget buying exactly one candidate the
    search returns {} and the rescue — previously unmetered — must not spend
    builds the caller never granted: cold, the shipped combo IS the default.
    (Warm is different by design: a CACHED complete rescue costs nothing and
    metered calls may read it.)

    SR-3277: the budget is seconds now, so "exactly one candidate" is a budget of
    one pin-modelled pass — under the two a search needs, so no pass starts."""
    from silkroute.schematic.authoring.sch_gd import lever_budget
    _clear_selection_caches()
    spec = load_spec(_rescue_active_fixture())
    n = len(spec.get("parts", []))
    monkeypatch.setattr(lever_budget, "_clock", lambda: 0.0)
    monkeypatch.setattr(lever_budget, "prior_pass_seconds", lambda pins: 10.0)
    res = run_on_spec(spec, lever_budget_seconds=10.0)
    sel = res.lever_selection
    assert candidate_budget(n, estimated_pass_seconds(n)) == 1
    assert sel["candidates_afforded"] == 1 and sel["candidates_run"] == 0
    assert sel["combo"] == {}, (
        f"k=1 shipped {sel['combo']} — the rescue spent builds the budget "
        f"never granted (SR-817)")
    assert sel["rescue_builds_used"] == 0
    assert sel["rescue_truncated"] is True, (
        "a skipped ladder must not read as 'no rung engaged'")


def test_unbudgeted_rescue_is_byte_identical_to_history():
    """Default-OFF, asserted: without a budget the rescue still engages and the
    shipped combo matches the recorded golden (which was recorded THROUGH the
    unmetered rescue)."""
    import json
    from pathlib import Path
    _clear_selection_caches()
    fx = _rescue_active_fixture()
    res = run_on_spec(load_spec(fx))
    recorded = json.loads(
        (Path(__file__).parent / "goldens" / "sch_gd_emit" / f"{fx}.combo.json")
        .read_text())["combo"]
    assert res.lever_selection["combo"] == recorded
    assert "rescue_truncated" not in res.lever_selection


def test_truncated_rescue_never_poisons_the_cache():
    """The registry's memo rule, applied to the rescue cache: a truncated
    metered call writes NOTHING, so a later unmetered caller still gets the
    full ladder (and only that complete result is cached)."""
    _clear_selection_caches()
    fx = _rescue_active_fixture()
    spec = load_spec(fx)
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    base = _run_once(spec)
    st: dict = {}
    combo, _ = reg.rescue_levers(spec, {}, base, max_builds=0, stats=st)
    assert combo == {} and st["rescue_truncated"] is True
    assert not reg._RESCUE_COMBO_CACHE, (
        "a truncated rescue was cached — it would be served to a later "
        "unbudgeted caller")
    full_combo, _ = reg.rescue_levers(spec, {}, base)
    assert full_combo, "the unmetered ladder should engage on this fixture"
    assert reg._RESCUE_COMBO_CACHE, "the COMPLETE rescue should cache"


def test_metered_rescue_charges_and_reports_builds():
    """With allowance for the ladder, builds are counted and the result matches
    the unmetered ladder (a big-enough meter is a no-op, same property as
    test_generous_budget_matches_the_unbudgeted_pick)."""
    _clear_selection_caches()
    fx = _rescue_active_fixture()
    spec = load_spec(fx)
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    base = _run_once(spec)
    st: dict = {}
    combo, _ = reg.rescue_levers(spec, {}, base, max_builds=100, stats=st)
    _clear_selection_caches()
    full_combo, _ = reg.rescue_levers(spec, {}, base)
    assert combo == full_combo
    assert st["rescue_builds_used"] >= 1
    assert st["rescue_truncated"] is False


# --- SR-816: per-candidate pricing — an O(N²) candidate is not a 20 s one ------
#
# `candidate_budget` converts seconds to an allowance assuming every candidate
# costs one plain pass, but `connection_aware_orient`'s gate is an O(N²)
# emit-and-score: on tps65263 (31 parts) a grid candidate is ~20 s while the
# orient emit is 28-45 min (the ci_deselect ledger's own measurement), so a k=8
# budget overran its stated seconds 15x. The fix prices each candidate build by
# its combo: plain = 1 unit, orient-carrying = ceil(~2.23 * n_parts) units, and
# a candidate that does not fit the REMAINING allowance is refused while the
# walk continues (cheaper later levers still fit).

def test_orient_candidate_prices_at_the_ledger_anchor():
    """The multiplier is anchored at the ledger's tps65263 measurement (31
    parts, 28-45 min per orient emit): the model must land in that measured
    band at the anchor, price a plain candidate unchanged, and never price
    orient below a plain pass."""
    orient = {"connection_aware_orient": True}
    est = estimated_candidate_seconds(31, orient)
    assert 1680 <= est <= 2700, f"orient(31p) modelled {est}s, measured 28-45 min"
    assert estimated_candidate_seconds(31, {}) == estimated_pass_seconds(31)
    assert estimated_candidate_seconds(31, None) == estimated_pass_seconds(31)
    for n in (1, 4, 31, 68):
        assert estimated_candidate_seconds(n, orient) >= estimated_pass_seconds(n)
    assert candidate_cost_units(31, {}) == 1
    assert candidate_cost_units(31, orient) >= 40
    assert candidate_cost_units(1, orient) >= 1
    # composed combos carry the orient term too — the build re-runs the gate
    assert candidate_cost_units(
        31, {"connection_aware_orient": True, "pin_anchor": True}) == \
        candidate_cost_units(31, orient)


def _record_builds(monkeypatch):
    """Record every combo `_cached_build` actually evaluates."""
    built: list[dict] = []
    real = reg._cached_build

    def spy(spec, circuit, combo, spec_key):
        built.append(dict(combo))
        return real(spec, circuit, combo, spec_key)

    rebind_everywhere(monkeypatch, reg, "_cached_build", spy)
    return built


def _orient_building_fixture() -> str:
    """tlv70033: 4 parts, and its recorded combo carries
    connection_aware_orient — the unbudgeted selector demonstrably evaluates an
    orient candidate on it (asserted in the test, not assumed)."""
    return "tlv70033"


def _discriminating_allowance(monkeypatch, spec) -> int:
    """The allowance at which the OLD 1-unit-per-build accounting reaches and
    STARTS the first orient build (its 1-based index in the recorded unbudgeted
    build sequence) — while the priced accounting must refuse it there. Derived
    from a generous recorded run rather than hardcoded, so the boundary tracks
    the selector's real build order."""
    built = _record_builds(monkeypatch)
    reg.select_lever_combo_registry(spec, max_candidates=10_000)
    monkeypatch.undo()
    idx = next(i for i, c in enumerate(built)
               if c.get("connection_aware_orient"))
    return idx + 1


def test_unaffordable_orient_is_refused_and_the_walk_continues(monkeypatch):
    """THE SR-816 gate. At the exact allowance where the old flat accounting
    STARTED the O(N²) orient build (a 15x wall overrun on tps65263), the priced
    accounting must refuse it: no orient-carrying build starts, the refusal is
    reported as a truncation, the spend ledger stays within the allowance —
    and the walk continues past the refusal instead of stopping at the orient
    boundary."""
    spec = load_spec(_orient_building_fixture())
    n = len(spec["parts"])
    orient_units = candidate_cost_units(n, {"connection_aware_orient": True})
    allowance = _discriminating_allowance(monkeypatch, spec)
    assert orient_units > 1, "fixture too small to price orient above a pass"
    built = _record_builds(monkeypatch)
    st: dict = {}
    reg.select_lever_combo_registry(spec, max_candidates=allowance, stats=st)
    assert not any(c.get("connection_aware_orient") for c in built), (
        f"an orient build was started against a {allowance}-unit allowance "
        f"that cannot afford its {orient_units}-unit price")
    assert st["candidates_skipped_cost"] >= 1
    assert st["budget_exhausted"] is True, (
        "a search that skipped an unaffordable candidate must not read complete")
    assert st["budget_units_spent"] <= allowance
    # the walk went on past the refusal: with the pre-orient builds all priced
    # at 1 unit, refusing orient leaves allowance for later cheap candidates —
    # the search must keep spending it rather than stop at the boundary.
    assert st["candidates_tried"] >= allowance - 1


def test_modelled_spend_stays_within_the_stated_budget(monkeypatch):
    """The issue-level invariant, in the model's own currency: the summed
    modelled seconds of every build the search STARTED must not exceed the
    stated allowance's worth. Before the fix, the allowance that reached the
    orient boundary started a ~`estimated_candidate_seconds(n, orient)` build
    against a budget priced in plain passes."""
    spec = load_spec(_orient_building_fixture())
    n = len(spec["parts"])
    per = estimated_pass_seconds(n)
    boundary = _discriminating_allowance(monkeypatch, spec)
    for allowance in (1, 2, boundary):
        built = _record_builds(monkeypatch)
        st: dict = {}
        reg.select_lever_combo_registry(spec, max_candidates=allowance, stats=st)
        spent = sum(estimated_candidate_seconds(n, c) for c in built)
        assert spent <= allowance * per + 1e-9, (
            f"allowance {allowance}: modelled spend {spent:.0f}s exceeds the "
            f"stated {allowance * per:.0f}s")
        monkeypatch.undo()


def test_generous_budget_still_buys_the_orient_candidate(monkeypatch):
    """Pricing must not become a ban: a budget that genuinely covers the O(N²)
    price gets the orient build (and test_generous_budget_matches_the_unbudgeted_pick
    already pins that the resulting pick equals the unbudgeted one)."""
    spec = load_spec(_orient_building_fixture())
    built = _record_builds(monkeypatch)
    reg.select_lever_combo_registry(spec, max_candidates=10_000)
    assert any(c.get("connection_aware_orient") for c in built), (
        "the unbudgeted-equivalent allowance never evaluated orient — the "
        "fixture no longer exercises the orient path; re-anchor these tests")
