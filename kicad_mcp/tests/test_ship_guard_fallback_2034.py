"""SR-2034 — once the SR-126 guard refuses a pick, it falls back over the closures the
selection built, not straight to ``{}``.

Measured on tps61088. Once SR-2034's glyph gate clears the
``power_glyph_on_label`` LETHAL that the SR-1692 floor used to repair, the guard is
what refuses the fold's ``{connection_aware_orient, pin_anchor, port_labels}``.
Handed only ``{}``, the selection then shipped the rescue's ``{derake_body_ride,
power_glyph_avoid_pierce}``, and that sheet carries a ``power_symbol_inside_body``
HARD. The built ``{align_decaps, decap_anchor}`` (+ ``derake_body_ride`` from the
rescue) ships clean, and it is the pick main records.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import ship_guard


def _t(combo, serial=(0, 0, 0, 0), area=0.0):
    return (dict(combo), None, area, serial)


@pytest.fixture
def stub(monkeypatch):
    """Rescue = identity unless mapped; lex and verdicts from tables."""
    rescued, lex, fires = {}, {}, set()
    # SR-2500: rescued_base_lex memoises {}'s lex per spec, and every test here
    # passes spec={} — a shared cache hands one test the last one's baseline.
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    def key(c):
        return "+".join(sorted(c)) or "{}"

    monkeypatch.setattr(ship_guard, "post_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    # The fallback probes through ``probe_rescue`` (the capped ladder);
    # rescue the same way there.
    monkeypatch.setattr(ship_guard, "probe_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, c, res=None: lex.get(key(c)))
    monkeypatch.setattr(ship_guard, "guard_fires",
                        lambda spec, c, metered=False: key(c) in fires)
    return rescued, lex, fires


def _fallback(chosen, pool, base, family=lambda t: (0, 0, 0)):
    return ship_guard.guarded_fallback({}, chosen, pool, base, family=family)


def test_a_built_closure_the_guard_passes_beats_a_rescued_default(stub):
    """The tps61088 shape: ``{}`` ships a HARD once rescued, a built one does not."""
    rescued, lex, _fires = stub
    rescued["{}"] = {"derake_body_ride": True, "power_glyph_avoid_pierce": True}
    lex["derake_body_ride+power_glyph_avoid_pierce"] = (0, 1, 6, 9)
    lex["align_decaps+decap_anchor"] = (0, 0, 2, 14)
    pick, base = _t({"connection_aware_orient": True}), _t({})
    alt = _t({"align_decaps": True, "decap_anchor": True})
    assert _fallback(pick, [base, pick, alt], base) is alt


def test_an_alternative_the_guard_refuses_is_skipped(stub):
    _rescued, lex, fires = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = lex["b"] = (0, 0, 1, 1)
    fires.add("a")
    pick, base = _t({"p": True}), _t({})
    a, b = _t({"a": True}), _t({"b": True})
    assert _fallback(pick, [a, b], base, family=lambda t: tuple(sorted(t[0]))) is b


def test_worse_than_the_rescued_default_falls_back_to_it(stub):
    """No built closure is as clean as what ``{}`` ships: the old answer stands."""
    _rescued, lex, _fires = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = (0, 1, 0, 0)
    pick, base = _t({"p": True}), _t({})
    assert _fallback(pick, [_t({"a": True})], base) is base


def test_an_unmeasurable_default_keeps_the_old_fallback(stub):
    pick, base = _t({"p": True}), _t({})
    assert _fallback(pick, [_t({"a": True})], base) is base


def test_probes_are_capped_and_follow_the_selectors_order(stub):
    _rescued, lex, fires = stub
    lex["{}"] = (0, 0, 0, 0)
    names = [f"c{i}" for i in range(ship_guard.MAX_FALLBACK_PROBES + 2)]
    for n in names:
        lex[n] = (0, 0, 0, 0)
        fires.add(n)
    fires.discard(names[-1])        # the only acceptable one sorts past the cap
    # Listed best-last, so an unsorted probe would reach the acceptable one first.
    pool = [_t({n: True}, serial=(0, 0, 0, i)) for i, n in enumerate(names)][::-1]
    base = _t({})
    assert _fallback(_t({"p": True}), pool, base) is base
