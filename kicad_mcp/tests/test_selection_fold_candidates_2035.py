"""SR-2035 — the absolute-floor rescue weighs the fold candidates a lever DECLINED.

The issue inferred an early exit ("a lethal-free base stops the selector from
folding levers in"). Traced, there is none: the fold always runs, and the rescue
is gated only on the pick's own ``_family``. What actually lost ``tps56a37``'s
clean closure is that the rescue weighs each seed fold's END closure only, so
``{bootstrap_cap, decap_anchor}`` — (lethal, HARD) (0, 0) in the candidate, final
and ship frames, shipping (0, 0, 11, 12) — was built inside a fold, declined by
the ``bootstrap_cap`` lever on one guard dimension (in-memory
``wire_over_foreign_pin`` 0 -> 1), and never seen again, while the pick shipped
(0, 1, 10, 12). (SR-2842 has since retired the ``bootstrap_cap`` lever, so no fold
builds that candidate today; the mechanism it exposed is what is tested here.)

Hermetic: ``_family`` and the netlist measure are stubbed, no fixture is emitted.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import registry_frames as rf
from kicad_mcp.authoring.sch_gd import registry_select as rs


def _t(combo, fam, *, area=1.0, lex=(0, 0, 0, 0)):
    # (combo, RunResult, honest_area, serial_lex, ...) — RunResult slot carries
    # the stub family so `_family` needs no real build.
    return (dict(combo), {"fam": fam, "netlist": True}, area, lex, 0, 0, 0)


@pytest.fixture()
def stubs(monkeypatch):
    monkeypatch.setattr(rs, "_family", lambda ctx, t: tuple(t[1]["fam"]))
    # SR-3493's wire guard reads the build's labels; these stubs carry none. It
    # has its own tests in test_wire_first_3245.
    monkeypatch.setattr(rs._wire_first, "family_keeps_wires", lambda alt, chosen: True)
    monkeypatch.setattr(rf, "_netlist_preserved_or_unknown",
                        lambda res, spec: res["netlist"])
    worse: set = set()
    monkeypatch.setattr(rs, "_legibility_not_worse",
                        lambda spec, a, c: tuple(sorted(a)) not in worse)
    return worse


def test_takes_the_strictly_cleaner_declined_candidate(stubs):
    chosen = _t({"decap_anchor": True, "pin_anchor": True}, (1, 0, 3))
    clean = _t({"bootstrap_cap": True, "decap_anchor": True}, (0, 0, 2))
    worse = _t({"pin_anchor": True}, (2, 0, 6))
    got = rs._cleanest_fold_candidate(None, {}, chosen, [worse, clean, chosen])
    assert got is clean


def test_never_trades_hard_for_lethal(stubs):
    # (0, 2, 0) is lex-smaller than (1, 0, 3) but raises HARD: declined, like
    # the seed-fold acceptance above it.
    chosen = _t({"a": True}, (1, 0, 3))
    trade = _t({"b": True}, (0, 2, 0))
    assert rs._cleanest_fold_candidate(None, {}, chosen, [trade]) is None


def test_tie_keeps_the_incumbent(stubs):
    chosen = _t({"a": True}, (0, 1, 2))
    same = _t({"b": True}, (0, 1, 2))
    assert rs._cleanest_fold_candidate(None, {}, chosen, [same]) is None


def test_netlist_floor_skips_to_the_next_cleanest(stubs):
    chosen = _t({"a": True}, (1, 0, 3))
    broken = _t({"b": True}, (0, 0, 0))
    broken[1]["netlist"] = False                 # MEASURED partition change
    unknown = _t({"c": True}, (0, 0, 1))
    unknown[1]["netlist"] = None                 # unmeasurable is not "broken"
    got = rs._cleanest_fold_candidate(None, {}, chosen, [broken, unknown])
    assert got is unknown


def test_order_is_a_pure_function_of_the_pool(stubs):
    chosen = _t({"a": True}, (1, 0, 3))
    x = _t({"x": True}, (0, 0, 1), area=2.0)
    y = _t({"y": True}, (0, 0, 1), area=1.0)     # same family, smaller area
    for pool in ([x, y], [y, x]):
        assert rs._cleanest_fold_candidate(None, {}, chosen, pool) is y


def test_fold_reports_declined_candidates():
    """``_fold(seen=...)`` collects every candidate built, accepted or not."""
    class _L:
        name = "l"
        rank = 0

        @staticmethod
        def trigger(ctx, chosen):
            return True

        @staticmethod
        def candidates(ctx, chosen):
            return ({"p": True}, {"q": True})

        @staticmethod
        def accept(ctx, cand, chosen):
            return cand[0] == {"q": True}

    seed = _t({}, (0, 0, 0))
    built = {"p": _t({"p": True}, (0, 0, 0)), "q": _t({"q": True}, (0, 0, 0))}
    orig = rs._budgeted_build
    rs._budgeted_build = lambda spec, c, combo, key, budget: built[next(iter(combo))]
    try:
        seen: list = []
        out = rs._fold(None, {}, None, None, seed, [_L], seen=seen)
    finally:
        rs._budgeted_build = orig
    assert out is built["q"]
    assert seen == [built["p"], built["q"]]


def test_legibility_floor_regression_declines(stubs):
    """lmr33630's shape: strictly cleaner in the family, but the legibility
    floor's tier lex rises — skipped, and the next-cleanest that holds wins."""
    chosen = _t({"a": True}, (1, 0, 3))
    trade = _t({"b": True}, (0, 0, 0))
    holds = _t({"c": True}, (0, 0, 2))
    stubs.add(("b",))
    assert rs._cleanest_fold_candidate(None, {}, chosen, [trade, holds]) is holds
    stubs.add(("c",))
    assert rs._cleanest_fold_candidate(None, {}, chosen, [trade, holds]) is None


# --- the guard itself: tier lex AND own-body captions -------------------------

@pytest.fixture()
def lenses(monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification import legibility_floor as lf
    table: dict = {}

    def _key(combo):
        return tuple(sorted(k for k, v in (combo or {}).items() if v))
    monkeypatch.setattr(lf, "legibility_measure",
                        lambda spec, c: (True, table[_key(c)][0]))
    monkeypatch.setattr(lf, "shipped_own_body_captions",
                        lambda spec, c: table[_key(c)][1])
    return table


def test_guard_declines_a_new_own_body_caption(lenses):
    """tps56a37's shape: {bootstrap_cap, decap_anchor} is legibility-clean but
    draws C4's 22uF over C4 — every scorer lens exempts that, the corpus caption
    gate does not."""
    lenses[("a",)] = ({}, 0)
    lenses[("b",)] = ({}, 1)
    lenses[("c",)] = ({}, 0)
    assert not rs._legibility_not_worse({}, {"b": True}, {"a": True})
    assert rs._legibility_not_worse({}, {"c": True}, {"a": True})


def test_guard_unmeasurable_caption_declines(lenses):
    lenses[("a",)] = ({}, 0)
    lenses[("b",)] = ({}, None)
    assert not rs._legibility_not_worse({}, {"b": True}, {"a": True})


def test_own_body_caption_measure_matches_the_corpus_gate(tmp_path):
    """The selector's measure IS the SR-1742 gate's: same count on the
    back_to_back_fet golden, whose two 'DMN3404' are known own-body captions
    (tps61235's C2 '22uF' was the example until SR-2142 cleared it)."""
    import re
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        own_body_captions,
    )
    from tests.test_1742_symbol_field_justify import _own_body_overlaps
    g = (Path(__file__).parent / "goldens" / "sch_gd_emit" / "back_to_back_fet.canon.sch")
    text = g.read_text()
    want = len(_own_body_overlaps(text, tmp_path / "a.kicad_sch"))
    n = iter(range(10 ** 6))
    (tmp_path / "b.kicad_sch").write_text(re.sub(
        r'"<UUID>"', lambda _m: f'"{next(n):08x}-0000-4000-8000-000000000000"', text))
    assert want >= 1
    assert own_body_captions(tmp_path / "b.kicad_sch") == want
