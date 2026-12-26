"""The guard's fallback walks back the fold's own steps before it settles on ``{}``.

Measured on tps546c25. Its fold goes ``{port_labels}`` then ``{port_labels,
pullup_column}``; the family rescue moves the pick to ``{decap_anchor}``; the
guard refuses that, and every built END closure fails the fallback's tests. The
selection then landed on ``{}``, whose rescued sheet reads (0, 0, 8, 38), while
``{port_labels}`` (a step the fold accepted and passed through) ships
(0, 0, 7, 30) and passes the guard. The fallback's pool holds end closures only,
so that step was never probed.
"""
from __future__ import annotations

import pytest
from silkrein.schematic.authoring.sch_gd import build_deadline, registry_select, ship_guard


def _t(combo, serial=(0, 0, 0, 0), area=0.0):
    return (dict(combo), None, area, serial)


@pytest.fixture
def stub(monkeypatch):
    """Rescue = identity; lex and verdicts from tables; every probe recorded."""
    lex, fires, probed = {}, set(), []
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})

    def key(c):
        return "+".join(sorted(c)) or "{}"

    def probe(spec, c, metered=False):
        probed.append(key(c))
        return dict(c), None

    monkeypatch.setattr(ship_guard, "post_rescue",
                        lambda spec, c, metered=False: (dict(c), None))
    monkeypatch.setattr(ship_guard, "probe_rescue", probe)
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, c, res=None: lex.get(key(c)))
    monkeypatch.setattr(ship_guard, "guard_fires",
                        lambda spec, c, metered=False: key(c) in fires)
    return lex, fires, probed


def _fallback(chosen, pool, base, steps=()):
    return ship_guard.guarded_fallback({}, chosen, pool, base,
                                       family=lambda t: (0, 0, 0), steps=steps)


def test_a_fold_step_is_taken_when_every_end_closure_fails(stub):
    """The tps546c25 shape."""
    lex, fires, _probed = stub
    lex["{}"] = (0, 0, 8, 38)
    lex["port_labels"] = (0, 0, 7, 30)
    lex["port_labels+pullup_column"] = (0, 2, 10, 36)
    fires.add("port_labels+pullup_column")
    pick, base = _t({"decap_anchor": True}), _t({})
    step, end = _t({"port_labels": True}), _t({"port_labels": True, "pullup_column": True})
    assert _fallback(pick, [base, end, pick], base, steps=[step, end]) is step


def test_without_steps_the_old_answer_stands(stub):
    lex, fires, _probed = stub
    lex["{}"] = (0, 0, 8, 38)
    lex["port_labels+pullup_column"] = (0, 2, 10, 36)
    fires.add("port_labels+pullup_column")
    pick, base = _t({"decap_anchor": True}), _t({})
    end = _t({"port_labels": True, "pullup_column": True})
    assert _fallback(pick, [base, end, pick], base) is base


def test_an_end_closure_that_passes_still_wins_over_a_step(stub):
    lex, _fires, probed = stub
    lex["{}"] = lex["a"] = lex["s"] = (0, 0, 1, 1)
    pick, base, a, s = _t({"p": True}), _t({}), _t({"a": True}), _t({"s": True})
    assert _fallback(pick, [base, a], base, steps=[s]) is a
    assert "s" not in probed


def test_a_step_the_guard_refuses_or_that_ships_worse_is_skipped(stub):
    lex, fires, _probed = stub
    lex["{}"] = (0, 0, 5, 5)
    lex["s1"] = (0, 0, 1, 1)
    lex["s1+s2"] = (0, 1, 0, 0)          # worse than what {} ships on HARD
    fires.add("s1")                      # and the guard refuses the earlier one
    pick, base = _t({"p": True}), _t({})
    steps = [_t({"s1": True}), _t({"s1": True, "s2": True})]
    assert _fallback(pick, [base], base, steps=steps) is base


def test_steps_are_walked_back_from_the_end_and_capped(stub):
    lex, fires, probed = stub
    lex["{}"] = (0, 0, 0, 0)
    n = ship_guard.MAX_STEP_PROBES + 2
    steps = [_t({f"s{j}": True for j in range(i + 1)}) for i in range(n)]
    for t in steps:
        lex["+".join(sorted(t[0]))] = (0, 0, 0, 0)
        fires.add("+".join(sorted(t[0])))
    fires.discard("s0")                  # the only acceptable step is past the cap
    pick, base = _t({"p": True}), _t({})
    assert _fallback(pick, [base], base, steps=steps) is base
    assert probed == ["+".join(sorted(t[0])) for t in steps[::-1][:ship_guard.MAX_STEP_PROBES]]


def test_the_refused_pick_and_an_already_probed_closure_are_not_probed_again(stub):
    lex, fires, probed = stub
    lex["{}"] = lex["a"] = lex["p"] = (0, 0, 0, 0)
    fires.update({"a", "p"})
    pick, base, a = _t({"p": True}), _t({}), _t({"a": True})
    assert _fallback(pick, [base, a], base, steps=[a, pick]) is base
    assert probed == ["a"]


@pytest.mark.parametrize(("why", "probes"), [
    (None, ["a", "s"]),                         # a complete search
    (build_deadline.REQUESTED, ["a", "s"]),     # a stop on request keeps its checks
    (build_deadline.DEADLINE, []),              # #669: no time is left for other picks
])
def test_a_search_cut_by_its_deadline_probes_neither_the_pool_nor_the_steps(stub, why, probes):
    lex, fires, probed = stub
    lex["{}"] = lex["a"] = lex["s"] = (0, 0, 0, 0)
    fires.update({"a", "s"})
    pick, base, a, s = _t({"p": True}), _t({}), _t({"a": True}), _t({"s": True})
    with build_deadline.deadline(1000.0):
        if why:
            build_deadline.ended("lever_search", why)
        pool, steps = registry_select._fallback_picks([base, a], [s])
        assert _fallback(pick, pool, base, steps=steps) is base
    assert probed == probes
