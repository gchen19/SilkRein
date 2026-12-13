"""SR-1692 — the ship-frame LETHAL floor must not stop at ``{}``.

SR-1679 (which closed SR-1596) gave the selector a ship-frame LETHAL floor whose
only alternative is the default ``{}`` build. That covers the case where the
clean candidate IS ``{}``. It misses the case SR-1596's own title names — "it
picks a combo that ships one WHEN A CLEAN CANDIDATE EXISTS" — when that clean
candidate is some OTHER combo and ``{}`` merely TRADES one LETHAL kind for
another, so the (correct) strictly-cleaner test declines and the floor stops
looking.

``tps61088`` is the live instance. Measured with the combo as the only variable
and ``registry._final_frame_lethal_kinds`` as the oracle, on the tree where
SR-1429's ``dense_anchor_cluster`` gap test moves its pick:

    {connection_aware_orient, pin_anchor, port_labels}  (1,0,7,17)  {power_glyph_on_label: 1}
    {}                                                  (0,0,5,13)  {wire_on_body: 1}
    {decap_anchor, port_labels}                         (0,0,6,10)  {wire_on_body: 1}

Row 2 is a TRADE against row 1, so SR-1679's arm declines. Row 3 is in the pool of
closures the selection ALREADY BUILT and is the combo ``main`` itself picks —
the SR-102 rescue's ``derake_body_ride`` rung clears its edge-ride one stage later
and the sheet ships ``(0, 0, 6, 11)``, LETHAL-free.

The widened arm's three acceptance clauses live in
``authoring/sch_gd/lethal_floor.py`` with the measurement behind each; the tests
below pin all three, plus the ordering, the cap, the blind-oracle posture, and
that SR-1679's ``{}`` arm still goes first and is unchanged.

Hermetic: the oracle is stubbed, no fixture is emitted.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import lethal_floor as lf
from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.util.rebind import rebind_everywhere

# --- the helper -------------------------------------------------------------
#
# Build tuples are (combo, RunResult, honest_area, serial_lex, xnet, overlay,
# crossing) — see selection._build_candidate. `_family` is stubbed to read the
# serial lex so the fakes need no RunResult.


def _t(combo, *, area=1.0, lex=(0, 0, 0, 0)):
    return (dict(combo), None, area, lex, 0, 0, 0)


def _d(bare=None, wob=0, lex=(0, 0, 0, 0)):
    return {"bare": dict(bare or {}), "wob": wob, "lex": lex}


@pytest.fixture()
def lenses(monkeypatch):
    """Stub the oracle with a per-combo detail table and count the probes."""
    state: dict = {"detail": {}, "probes": []}

    def _detail(spec, combo):
        k = frozenset(combo or {})
        state["probes"].append(k)
        return state["detail"].get(k)

    rebind_everywhere(monkeypatch, reg, "_final_frame_detail", _detail)
    rebind_everywhere(monkeypatch, reg, "_family", lambda ctx, t: (*t[3][:2], 0))
    return state


def _alt(lenses, pick, pool):
    return reg._cleaner_built_alternative(object(), {}, pick, pool)


def test_it_finds_a_clean_candidate_the_default_arm_cannot_reach(lenses):
    """THE tps61088 shape: `{}` trades, another BUILT closure is clean."""
    pick = _t({"orient": True, "pin_anchor": True}, lex=(1, 0, 7, 17))
    clean = _t({"decap_anchor": True, "port_labels": True}, lex=(0, 0, 6, 11))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 7, 17)),
        frozenset(): _d(wob=1, lex=(0, 0, 5, 13)),
        frozenset(clean[0]): _d(wob=1, lex=(0, 0, 6, 11))}
    got = _alt(lenses, pick, [_t({}), clean, pick])
    assert got is clean, got


def test_a_trade_is_still_not_a_repair(lenses):
    """SR-1679's per-kind contract is inherited verbatim by the widened arm."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    other = _t({"y": True}, lex=(1, 0, 0, 0))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 0)),
        frozenset(): _d(wob=1),
        frozenset(other[0]): _d({"wire_through_body": 1}, lex=(1, 0, 0, 0))}
    assert _alt(lenses, pick, [_t({}), other, pick]) is None


def test_a_clean_candidate_that_is_worse_on_another_tier_is_declined(lenses):
    """``main``'s ``tps61088`` pool, and why the widened arm needs a tier guard
    the ``{}`` arm does not: a LETHAL-clean closure that ships two HARDs and 19
    more cosmetics is not a repair."""
    pick = _t({"decap_anchor": True, "port_labels": True}, lex=(0, 0, 4, 10))
    clean = _t({"decap_anchor": True, "lane_arbiter": True, "pin_anchor": True},
               lex=(0, 2, 9, 29))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(0, 0, 4, 10)),
        frozenset(): _d(wob=1),
        frozenset(clean[0]): _d(lex=(0, 2, 9, 29))}
    assert _alt(lenses, pick, [_t({}), clean, pick]) is None


def test_the_injected_edge_ride_is_not_priced_against_the_pick(lenses):
    """``main``'s ``tps61088``, and clause 1.

    The pick's ONLY LETHAL is the injected ``wire_on_body`` — the kind the
    boundary scorer never emits and the SR-102 rescue's ``derake_body_ride`` rung
    clears one stage later (main ships ``(0, 0, 6, 11)`` LETHAL-free). Pricing
    it here would send the floor hunting a "repair" for a sheet that is already
    fine, and the pool holds one: a LETHAL-clean closure shipping
    ``(0, 2, 9, 29)``."""
    pick = _t({"decap_anchor": True, "port_labels": True}, lex=(0, 0, 4, 10))
    clean = _t({"lane_arbiter": True}, lex=(0, 2, 9, 29))
    lenses["detail"] = {
        frozenset(pick[0]): _d(wob=1, lex=(0, 0, 4, 10)),
        frozenset(): _d(wob=1),
        frozenset(clean[0]): _d(lex=(0, 2, 9, 29))}
    assert _alt(lenses, pick, [_t({}), clean, pick]) is None
    assert lenses["probes"][:1] == [frozenset(pick[0])], (
        "a pick whose bare LETHAL surface is empty must cost the search NOTHING "
        "beyond the pass the floor already paid")


def test_an_edge_ride_the_default_does_not_carry_is_a_ceiling(lenses):
    """Clause 2. Clause 1 stops pricing the edge-ride and clause 3 cannot bound
    it (the scorer emits no such tier), so the ceiling is what ``{}`` already
    ships — not an unbounded trade."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    ride = _t({"y": True}, lex=(0, 0, 0, 0))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 0)),
        frozenset(): _d(wob=1),
        frozenset(ride[0]): _d(wob=4, lex=(0, 0, 0, 0))}
    assert _alt(lenses, pick, [_t({}), ride, pick]) is None
    lenses["detail"][frozenset(ride[0])] = _d(wob=1, lex=(0, 0, 0, 0))
    assert _alt(lenses, pick, [_t({}), ride, pick]) is ride


def test_the_default_build_is_never_probed_as_a_candidate(lenses):
    """``{}`` is the arm ABOVE this one and has already declined; re-probing it
    as a candidate would burn one of the four allowed passes on a known
    answer."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 0)),
        frozenset(): _d()}
    assert _alt(lenses, pick, [_t({}), pick]) is None
    # probe 0 is the pick, probe 1 is the `{}` edge-ride ceiling — no more.
    assert lenses["probes"] == [frozenset(pick[0]), frozenset()], lenses["probes"]


def test_an_unmeasurable_pick_skips_the_search(lenses):
    """Blind-oracle posture: a lens the caller cannot read must not authorise a
    swap on dimensions it never measured."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    clean = _t({"y": True}, lex=(0, 0, 0, 0))
    lenses["detail"] = {frozenset(clean[0]): _d()}      # the pick is unmeasurable
    assert _alt(lenses, pick, [clean, pick]) is None


def test_the_search_is_capped(lenses):
    """The cap is a number, never a clock — the truncation point has to be a
    function of the spec alone (the SR-708 cost-model rule)."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    pool = [pick] + [_t({f"f{i}": True}, area=float(i), lex=(1, 0, 0, 0))
                     for i in range(12)]
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 0)),
        frozenset(): _d()}
    assert _alt(lenses, pick, pool) is None
    cands = [p for p in lenses["probes"] if p and p != frozenset(pick[0])]
    assert len(cands) <= lf.MAX_PROBES, lenses["probes"]


def test_the_order_is_the_selectors_own_preference(lenses):
    """Deterministic, and the strongest closure first — so the cap truncates the
    weakest candidates rather than an arbitrary slice of build order."""
    pick = _t({"x": True}, lex=(1, 0, 0, 0))
    weak = _t({"weak": True}, area=9.0, lex=(0, 1, 0, 0))
    strong = _t({"strong": True}, area=1.0, lex=(0, 0, 0, 0))
    lenses["detail"] = {
        frozenset(pick[0]): _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 0)),
        frozenset(): _d(),
        frozenset(weak[0]): _d(lex=(0, 0, 0, 0)),
        frozenset(strong[0]): _d(lex=(0, 0, 0, 0))}
    # weak is FIRST in build order; the preference order must still probe strong.
    assert _alt(lenses, pick, [weak, strong, pick]) is strong


# --- the floor is WIRED INTO the selector -----------------------------------
#
# The predicate existing is not the fix. `current_source` picks `{port_labels}`
# in ~1 s and builds 6 combos, so this drives the REAL
# `select_lever_combo_registry` with only the two lenses faked.

_WIRING_FX = "current_source"


def _select(monkeypatch, detail):
    rebind_everywhere(monkeypatch, reg, "_REGISTRY_COMBO_CACHE", {})
    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds", lambda spec, combo: dict(
            detail(frozenset(combo or {}))["bare"],
            **({"wire_on_body": detail(frozenset(combo or {}))["wob"]}
               if detail(frozenset(combo or {}))["wob"] else {})))
    rebind_everywhere(monkeypatch, reg, "_final_frame_detail",
        lambda spec, combo: detail(frozenset(combo or {})))
    return reg.select_lever_combo_registry(gh.load_spec(_WIRING_FX))


_CLEAN = frozenset({"decap_anchor"})


def test_the_selector_falls_back_to_a_BUILT_clean_candidate(monkeypatch):
    """Fails on SR-1679's selector, which only ever offered ``{}``.

    ``{}`` carries a ``wire_on_body`` the pick does not, so the default arm
    declines exactly as it declines on ``tps61088`` — and the pick still ships a
    ``power_glyph_on_label`` while ``{decap_anchor}``, which this selection
    built, ships nothing."""
    def detail(c):
        if not c:
            return _d(wob=1, lex=(0, 0, 0, 1))
        if c == _CLEAN:
            return _d(wob=1, lex=(0, 0, 0, 1))
        return _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 1))

    control = _select(monkeypatch, lambda c: _d(lex=(0, 0, 0, 1)))
    assert control and frozenset(control) != _CLEAN, (
        f"{_WIRING_FX} no longer picks a non-{{}}, non-{sorted(_CLEAN)} combo — "
        f"this test's control is vacuous; move it to a fixture that does")

    picked = _select(monkeypatch, detail)
    assert frozenset(picked) == _CLEAN, (
        f"the selector shipped {picked}, whose final emit carries a "
        f"power_glyph_on_label, while the {sorted(_CLEAN)} build it had ALREADY "
        f"MADE carries none — SR-1692's widened fallback is not wired in")


def test_the_selector_still_prefers_the_default_when_it_is_cleaner(monkeypatch):
    """SR-1679's arm is untouched and still goes FIRST: where ``{}`` is itself
    strictly cleaner, the pick falls back to ``{}`` and not to some other
    closure that merely happens to sort earlier."""
    picked = _select(
        monkeypatch,
        lambda c: _d(lex=(0, 0, 0, 1)) if not c
        else _d({"power_glyph_on_label": 1}, lex=(1, 0, 0, 1)))
    assert picked == {}, picked


def test_a_lethal_clean_pick_costs_ONE_oracle_pass(monkeypatch):
    """The short-circuit that pays for the widened search.

    The floor cannot fire when the pick carries nothing — per-kind ``<=`` with
    one strict ``<`` is unsatisfiable against an empty incumbent — so asking the
    ``{}`` oracle at all was already dead work. Every fixture with a
    LETHAL-clean pick (the overwhelming majority of the corpus) now pays one
    ship-frame pass where SR-1679 paid two."""
    seen: list[frozenset] = []

    def kinds(spec, combo):
        seen.append(frozenset(combo or {}))
        return {}

    rebind_everywhere(monkeypatch, reg, "_REGISTRY_COMBO_CACHE", {})
    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds", kinds)
    picked = reg.select_lever_combo_registry(gh.load_spec(_WIRING_FX))
    assert picked, "control is vacuous — the fixture picked {}"
    assert seen == [frozenset(picked)], (
        f"the floor asked the ship-frame oracle {seen} on a pick that carries "
        f"no LETHAL; only the pick's own gate should have been paid")
