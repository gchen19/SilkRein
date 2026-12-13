"""SR-2481 — the SR-126 guard may not swap a refused pick for a sheet that is worse
under the INK lens.

On tps546c25 the guard (ink-off) refused ``{decap_anchor, label_eclipse_slides}``
— (0,1,10,11), one wire_through_body HARD — and its fallback landed on
``{connection_aware_orient, pullup_column}``: clean ink-off, but (0,7,10,26)
with ink on against the pick's (0,5,10,12). The blind judge (both orders) and
the legibility floor both rated the fallback worse.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import ship_guard


def _t(combo, serial=(0, 0, 0, 0), area=0.0):
    return (dict(combo), None, area, serial)


def key(c):
    return "+".join(sorted(c)) or "{}"


@pytest.fixture
def stub(monkeypatch):
    rescued, lex, ink, fires = {}, {}, {}, set()
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    monkeypatch.setattr(ship_guard, "PICK_INK_LEX", {})
    monkeypatch.setattr(ship_guard, "post_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    # The fallback probes through ``probe_rescue`` (the capped ladder);
    # rescue the same way there.
    monkeypatch.setattr(ship_guard, "probe_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, c, res=None: lex.get(key(c)))
    monkeypatch.setattr(ship_guard, "shipped_ink_lex",
                        lambda spec, c, res=None: ink.get(key(c)))
    monkeypatch.setattr(ship_guard, "guard_fires",
                        lambda spec, c, metered=False: key(c) in fires)
    return rescued, lex, ink, fires


def _pick_ink(pick, val):
    ship_guard.PICK_INK_LEX[ship_guard._key({}, pick[0])] = val


def _fallback(chosen, pool, base):
    return ship_guard.guarded_fallback({}, chosen, pool, base, family=lambda t: (0,))


def test_the_tps546c25_shape_keeps_the_pick(stub):
    """The only built closure is worse on ink, and so is rescued ``{}``."""
    rescued, lex, ink, _ = stub
    rescued["{}"] = {"derake_body_ride": True, "derake_uncross": True}
    lex["derake_body_ride+derake_uncross"] = (0, 0, 8, 33)
    ink["derake_body_ride+derake_uncross"] = (0, 6, 9, 33)
    lex["connection_aware_orient+pullup_column"] = (0, 0, 8, 26)
    ink["connection_aware_orient+pullup_column"] = (0, 7, 10, 26)
    pick, base = _t({"decap_anchor": True, "label_eclipse_slides": True}), _t({})
    _pick_ink(pick, (0, 5, 10, 12))
    alt = _t({"connection_aware_orient": True, "pullup_column": True})
    assert _fallback(pick, [base, pick, alt], base) is pick


def test_an_alternative_no_worse_on_ink_is_still_taken(stub):
    _r, lex, ink, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = (0, 0, 1, 1)
    ink["a"] = (0, 5, 1, 1)
    pick, base = _t({"p": True}), _t({})
    _pick_ink(pick, (0, 5, 0, 0))
    a = _t({"a": True})
    assert _fallback(pick, [a], base) is a


def test_a_worse_alternative_is_skipped_for_the_next(stub):
    _r, lex, ink, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = lex["b"] = (0, 0, 1, 1)
    ink["a"], ink["b"] = (0, 6, 0, 0), (0, 4, 0, 0)
    pick, base = _t({"p": True}), _t({})
    _pick_ink(pick, (0, 5, 0, 0))
    a, b = _t({"a": True}), _t({"b": True})
    assert _fallback(pick, [a, b], base) is b


def test_the_default_still_wins_when_it_is_no_worse_on_ink(stub):
    _r, lex, ink, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    ink["{}"] = (0, 2, 9, 9)
    ship_guard.rescued_base_lex({})
    pick, base = _t({"p": True}), _t({})
    _pick_ink(pick, (0, 5, 0, 0))
    assert _fallback(pick, [], base) is base


def test_an_unmeasured_pick_leaves_the_guard_verdict_alone(stub):
    _r, lex, ink, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = (0, 0, 1, 1)
    ink["a"] = (9, 9, 9, 9)
    pick, base = _t({"p": True}), _t({})
    a = _t({"a": True})
    assert _fallback(pick, [a], base) is a
