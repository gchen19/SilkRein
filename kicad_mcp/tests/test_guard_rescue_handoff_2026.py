"""SR-2026 — the SR-102 rescue ladder runs ONCE per selection, not twice.

The SR-126 ship guard (``ship_guard.guard_fires``, SR-1874) judges the POST-rescue
pick, so it walks the rescue ladder on the pick's build. It used to restore the
rescue memo afterwards, and ``_auto_select_levers`` then walked the identical
ladder again (tps546c25: ~1725 s of a 7747 s selection). The guard now hands a
COMPLETE answer to the rescue memo under an input-combo-keyed slot, which only a
caller asking the identical question reads: same input combo, a
``_rescue_context`` key equal to the guard's (no pins, no naming context),
unmetered and unstatted.

Pinned here, on ``i2c_pullup_pair`` (its ladder engages: the rescue composes
``label_outward_justify`` onto the pick):
  * a bare selection walks the ladder exactly once, ships the same combo as the
    two-walk path, and still reports the walk's decision records in ``diag``;
  * with the hand-off disabled the same call walks twice — so the count above
    measures the duplicate rather than passing vacuously;
  * a caller with a different context (``wire_net_names``) still gets its own
    walk, and a metered/statted caller never reads the slot.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd import ship_guard
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.verification import emit_cache
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

_CARRIER = "i2c_pullup_pair"
_RUNG = "label_outward_justify"


def _clear():
    emit_cache.clear()
    ship_guard.SHIPPED_LEX_CACHE.clear()
    reg._REGISTRY_COMBO_CACHE.clear()
    RR._RESCUE_COMBO_CACHE.clear()


@pytest.fixture(autouse=True)
def _cold():
    _clear()
    yield
    _clear()


@pytest.fixture
def walks(monkeypatch):
    """Count ladder WALKS — ``rescue_levers`` calls that build at least one
    rung — through both seams that call it (the guard imports it from
    ``registry_rescue``, ``_auto_select_levers`` from ``registry``)."""
    n = {"walks": 0, "rungs": 0}
    real_rung, real_rescue = RR._try_rescue_rung, RR.rescue_levers

    def _rung(*a, **k):
        n["rungs"] += 1
        return real_rung(*a, **k)

    def _rescue(*a, **k):
        before = n["rungs"]
        out = real_rescue(*a, **k)
        n["walks"] += n["rungs"] > before
        return out

    monkeypatch.setattr(RR, "_try_rescue_rung", _rung)
    monkeypatch.setattr(RR, "rescue_levers", _rescue)
    monkeypatch.setattr(reg, "rescue_levers", _rescue)
    return n


def _rescue_records(diag):
    return [(r.decision, r.rule, r.rationale) for r in diag.records
            if r.component == "legibility_rescue"]


def test_one_ladder_walk_per_selection(walks, monkeypatch):
    spec = load_spec(_CARRIER)
    diag = Diagnostics()
    res = run_on_spec(spec, diag=diag)
    combo = dict(res.lever_selection["combo"])
    assert combo.get(_RUNG), (
        f"{_CARRIER}: the rescue no longer engages ({sorted(combo)}) — pick a "
        f"fixture whose ladder does, or this test goes vacuous")
    assert walks["walks"] == 1, (
        f"{walks['walks']} ladder walks for one selection — the guard's answer "
        f"was not handed to _auto_select_levers (SR-2026)")
    handed = _rescue_records(diag)
    assert any(d == "engaged" for d, _, _ in handed), (
        "the hand-off dropped the walk's decision records from diag")

    # Control: hand-off disabled ⇒ the historical two walks, same shipped
    # combo, same rescue records.
    _clear()
    walks.update(walks=0, rungs=0)
    monkeypatch.setattr(RR, "guard_handoff_key", lambda spec, combo: None)
    diag2 = Diagnostics()
    res2 = run_on_spec(spec, diag=diag2)
    assert walks["walks"] == 2, "the control no longer pays the duplicate walk"
    assert dict(res2.lever_selection["combo"]) == combo
    assert _rescue_records(diag2) == handed


def test_different_context_caller_gets_its_own_walk(walks):
    """``wire_net_names`` keys the rescue memo differently, so the guard's
    context-free answer must not be served to it."""
    spec = load_spec(_CARRIER)
    res = run_on_spec(spec, wire_net_names=True)
    assert walks["walks"] == 2, (
        f"{walks['walks']} walks — a naming-context caller was served the "
        f"guard's context-free answer")
    assert dict(res.lever_selection["combo"]).get(_RUNG)


def test_metered_or_statted_caller_never_reads_the_handoff():
    """SR-817: a budgeted rescue keeps its own metered ladder; the slot is left
    for the caller it was meant for."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    spec = load_spec(_CARRIER)
    pick = reg.select_lever_combo_registry(spec)
    slot = RR.guard_handoff_key(spec, pick)
    assert slot in RR._RESCUE_COMBO_CACHE, "the guard handed nothing off"
    res = _run_once(spec, **pick)
    st: dict = {}
    combo, _ = RR.rescue_levers(spec, dict(pick), res, max_builds=0, stats=st)
    assert combo == pick and st["rescue_truncated"] is True
    assert slot in RR._RESCUE_COMBO_CACHE, "a metered call consumed the slot"
