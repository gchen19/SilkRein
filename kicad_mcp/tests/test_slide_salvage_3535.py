"""SR-3535 — a label-slide pass over the salvage cap is salvaged when the shipped sheet gains.

The guarded label slide reverts every slide when the sheet's tuple rose, and
its per-label salvage is skipped past twelve moves. tps61088 with the honest
count on has thirteen (R4 seated at U1 to wire FSW adds one), so every label
stayed on its pin tip. ``slide_salvage`` makes the salvage past the cap a
build option that the selector takes only when the shipped sheet is better.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import open_lanes, ship_guard, slide_salvage
from silkroute.schematic.authoring.sch_gd.diagnostics import Diagnostics
from silkroute.schematic.authoring.sch_gd.glue_options import _RunOptions
from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
from silkroute.schematic.authoring.sch_gd.layer1_geometry.wire_label import (
    _SLIDE_GREEDY_CAP,
    _SLIDE_GREEDY_CAP_ECLIPSE,
)
from silkroute.schematic.authoring.sch_gd.verification import emit_cache, golden

#: What the selector ships for tps61088 with the honest count on, before SR-3535.
_TPS61088 = {"decap_anchor": True, "derake_body_ride": True, "port_labels": True,
             "open_lanes": "R4:-38.1,-33.02"}


@pytest.fixture
def honest_count(monkeypatch):
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    monkeypatch.setattr(ship_guard, "SHIPPED_TEXT_CACHE", {})
    emit_cache.clear()
    yield
    emit_cache.clear()


def test_the_option_ships_off_and_the_search_on():
    assert _RunOptions().slide_salvage is False
    assert slide_salvage.ENABLED is True
    assert slide_salvage.KEY == "slide_salvage"


def test_the_cap_is_lifted_only_by_the_option_or_the_eclipse_lever():
    assert slide_salvage.cap(_RunOptions()) == _SLIDE_GREEDY_CAP
    assert slide_salvage.cap(_RunOptions(slide_salvage=True)) == _SLIDE_GREEDY_CAP_ECLIPSE
    assert slide_salvage.cap(_RunOptions(label_eclipse_slides=True)) == _SLIDE_GREEDY_CAP_ECLIPSE


def test_a_revert_over_the_cap_is_noted_and_one_under_it_is_not():
    diag = Diagnostics()
    slide_salvage.note(diag, _SLIDE_GREEDY_CAP, _SLIDE_GREEDY_CAP)
    assert not slide_salvage.reverted_over_cap(SimpleNamespace(diag=diag))
    slide_salvage.note(diag, _SLIDE_GREEDY_CAP + 1, _SLIDE_GREEDY_CAP)
    assert slide_salvage.reverted_over_cap(SimpleNamespace(diag=diag))
    slide_salvage.note(None, 99, _SLIDE_GREEDY_CAP)             # no diagnostics: no error
    assert not slide_salvage.reverted_over_cap(SimpleNamespace())


def _lenses(monkeypatch, cur, trial):
    """Every shipped lens reads ``trial`` for a combo with the key, else ``cur``."""
    def lens(_spec, combo, res=None):
        return trial if combo.get(slide_salvage.KEY) else cur
    for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(ship_guard, name, lens)


def _stub_step(monkeypatch, *, labels, why=None):
    monkeypatch.setattr(open_lanes, "_labels", lambda res: frozenset(labels[res]))
    monkeypatch.setattr(open_lanes, "ink_area", lambda res: 1.0)
    monkeypatch.setattr(open_lanes, "step_refusal", lambda ctx, t, c, area: why)


@pytest.mark.parametrize(("cur", "trial", "labels", "step", "want"), [
    ((0, 0, 4, 12), (0, 0, 4, 10), {"t": {"A"}, "c": {"A"}}, None, None),
    ((0, 0, 4, 12), (0, 0, 4, 12), {"t": {"A"}, "c": {"A"}}, None, "shipped lex falls in no lens"),
    ((0, 0, 4, 12), (0, 0, 5, 3), {"t": {"A"}, "c": {"A"}}, None, "shipped lex rises in a lens"),
    ((0, 0, 4, 12), None, {"t": {"A"}, "c": {"A"}}, None, "shipped lex rises in a lens"),
    ((0, 0, 4, 12), (0, 0, 4, 10), {"t": {"A", "B"}, "c": {"A"}}, None, "puts a net on labels"),
    ((0, 0, 4, 12), (0, 0, 4, 10), {"t": {"A"}, "c": {"A"}}, "wire-on family rises",
     "wire-on family rises"),
])
def test_the_salvaged_sheet_is_kept_only_when_it_is_better(monkeypatch, cur, trial, labels,
                                                           step, want):
    _lenses(monkeypatch, cur, trial)
    _stub_step(monkeypatch, labels=labels, why=step)
    ctx = SimpleNamespace(spec={}, circuit=None)
    got = slide_salvage.refusal(ctx, ({slide_salvage.KEY: True}, "t"), ({}, "c"))
    assert got == want


def _note_res(over: bool):
    diag = Diagnostics()
    slide_salvage.note(diag, 13 if over else 3, _SLIDE_GREEDY_CAP)
    return SimpleNamespace(diag=diag)


def test_last_word_builds_a_second_sheet_only_for_a_noted_revert(monkeypatch):
    built = []

    def shipped(_spec, combo):
        built.append(dict(combo))
        return _note_res(over=False)
    monkeypatch.setattr(open_lanes, "shipped", shipped)
    assert slide_salvage.last_word({}, {"port_labels": True}) == {"port_labels": True}
    assert built == [{"port_labels": True}]
    built.clear()
    monkeypatch.setattr(slide_salvage, "ENABLED", False)
    assert slide_salvage.last_word({}, {}) == {} and built == []
    monkeypatch.setattr(slide_salvage, "ENABLED", True)
    done = {slide_salvage.KEY: True}
    assert slide_salvage.last_word({}, done) is done and built == []


def test_last_word_keeps_the_combo_when_the_salvage_cannot_be_built(monkeypatch):
    monkeypatch.setattr(
        open_lanes, "shipped",
        lambda _spec, combo: None if combo.get(slide_salvage.KEY) else _note_res(over=True))
    trace: list = []
    monkeypatch.setattr(slide_salvage, "TRACE", trace)
    assert slide_salvage.last_word({}, {"a": True}) == {"a": True}
    assert trace == [{"combo": {"a": True}, "outcome": "no build"}]


def test_after_rescue_does_not_ask_under_a_build_context(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("asked")
    monkeypatch.setattr(slide_salvage, "last_word", boom)
    combo = {"open_lanes": "0"}
    assert open_lanes.after_rescue({}, combo, "res", context={"pinned_refs": ("U1",)}) == (
        combo, "res")
    assert open_lanes.after_rescue({}, combo, "res", metered=True) == (combo, "res")


def _slides(res) -> list:
    return [r.rule for r in res.diag.records if r.rule.startswith("slide_guard")]


def test_tps61088_thirteen_moves_revert_whole_without_the_option(honest_count):
    spec = golden.load_spec("tps61088")
    res = open_lanes.shipped(spec, _TPS61088)
    assert _slides(res) == ["slide_guard", "slide_guard_over_cap"]
    assert slide_salvage.reverted_over_cap(res)


def test_tps61088_the_selector_takes_the_salvage_and_the_sheet_gains(honest_count):
    spec = golden.load_spec("tps61088")
    took = slide_salvage.last_word(spec, dict(_TPS61088))
    assert took == {**_TPS61088, slide_salvage.KEY: True}
    res = open_lanes.shipped(spec, took)
    assert _slides(res) == ["slide_guard", "slide_guard_greedy"]
    for lens in (ship_guard.shipped_diag_lex, ship_guard.shipped_ink_lex,
                 ship_guard.shipped_prod_lex):
        new, old = lens(spec, took), lens(spec, _TPS61088)
        assert new[:2] == old[:2] and new < old, (lens.__name__, old, new)
    # No net goes back on labels, no wire is lost.
    assert open_lanes._labels(res) == open_lanes._labels(open_lanes.shipped(spec, _TPS61088))


def test_tps61088_the_switch_keeps_the_combo(honest_count, monkeypatch):
    monkeypatch.setattr(slide_salvage, "ENABLED", False)
    assert slide_salvage.last_word(golden.load_spec("tps61088"), dict(_TPS61088)) == _TPS61088
