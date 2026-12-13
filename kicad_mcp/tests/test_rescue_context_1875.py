"""SR-1875 — the SR-102 rescue must run for a caller that sets naming CONTEXT.

``_auto_select_levers`` forwards its build context (``pinned_refs``,
``hex_label_nets``, ``wire_net_names``) into ``rescue_levers`` as ``**_ctx``.
``rescue_levers`` accepted only ``pinned_refs``, so the call raised
``TypeError`` for either naming key — and a bare ``except Exception: pass``
swallowed it. The legibility rescue silently never ran for exactly the callers
SR-1001 tells to set ``wire_net_names=True`` (and SR-1465 plans to make that the
default, which would have turned the rescue off for every build).

Measured on ``i2c_pullup_pair`` before the fix: the pick is
``{decap_anchor, decap_power_hop}``; the rescue adds ``label_outward_justify``
with the flag OFF, and with ``wire_net_names=True`` the shipped combo stayed the
bare pick.

Pinned here:
  * the rescue signature accepts every context key the caller can forward;
  * the rescue CHANGES the combo on the carrier with the flags off (so the
    next two tests are not vacuous), and it still does so with either flag on;
  * a TypeError/NameError out of the rescue is re-raised, and any other
    failure is recorded in ``diag`` rather than vanishing.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import CONTEXT_KWARGS
from kicad_mcp.authoring.sch_gd.selection import _auto_select_levers
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from tests.util.rebind import rebind_everywhere

_CARRIER = "i2c_pullup_pair"
_RUNG = "label_outward_justify"


def _shipped_combo(**ctx) -> dict:
    RR._RESCUE_COMBO_CACHE.clear()
    res = _auto_select_levers(load_spec(_CARRIER), **ctx)
    return dict(res.lever_selection["combo"])


def test_rescue_accepts_every_forwarded_context_kwarg():
    """The drift itself: every context key ``_auto_select_levers`` can put in
    ``_ctx`` must be a ``rescue_levers`` parameter. ``lever_budget_seconds`` is
    not forwarded (the caller converts it to ``max_builds``)."""
    params = inspect.signature(RR.rescue_levers).parameters
    forwarded = set(CONTEXT_KWARGS) - {"lever_budget_seconds"}
    assert forwarded <= set(params), sorted(forwarded - set(params))


def _sans_lanes(combo: dict) -> dict:
    """``combo`` without ``open_lanes`` (SR-3166). The lane search follows the
    ladder and is not run under a build context, so a context build carries no
    mark and the bare one does; what these tests hold is the ladder's answer."""
    return {k: v for k, v in combo.items() if k != "open_lanes"}


@pytest.fixture(scope="module", autouse=True)
def _no_pin_pose():
    """SR-3382: with its pull-up hung on the pin the carrier needs no rescue. The
    pose search is switched off here so the ladder still has its rung to add."""
    from silkroute.schematic.authoring.sch_gd import open_lanes, pin_pose
    from silkroute.schematic.authoring.sch_gd.registry_select import _REGISTRY_COMBO_CACHE
    mp = pytest.MonkeyPatch()
    mp.setattr(pin_pose, "ENABLED", False)
    memos = (open_lanes._AFTER_RESCUE, _REGISTRY_COMBO_CACHE, RR._RESCUE_COMBO_CACHE)
    for memo in memos:
        memo.clear()
    yield
    mp.undo()
    for memo in memos:
        memo.clear()


@pytest.fixture(scope="module")
def baseline_combo():
    combo = _shipped_combo()
    pre = dict(R.select_lever_combo_registry(load_spec(_CARRIER)))
    assert _RUNG not in pre and combo.get(_RUNG), (
        f"{_CARRIER} no longer carries a rescue that changes the combo "
        f"(pre={sorted(pre)}, shipped={sorted(combo)}) — pick another carrier "
        "or these tests go vacuous")
    return combo


def test_rescue_runs_under_wire_net_names(baseline_combo):
    assert _shipped_combo(wire_net_names=True) == _sans_lanes(baseline_combo)


def test_rescue_runs_under_hex_label_nets(baseline_combo):
    assert _shipped_combo(
        hex_label_nets=frozenset({"SDA", "SCL"})) == _sans_lanes(baseline_combo)


def test_context_rescue_does_not_poison_the_bare_memo(baseline_combo):
    """A naming-context rescue judged a different sheet, so it is memoised
    under its own key; the bare spec key keeps the context-free answer."""
    from kicad_mcp.authoring.sch_gd.selection import _spec_key
    _shipped_combo(wire_net_names=True)
    key = _spec_key(load_spec(_CARRIER))
    assert key not in RR._RESCUE_COMBO_CACHE
    assert any(isinstance(k, tuple) and k[0] == key
               for k in RR._RESCUE_COMBO_CACHE)


@pytest.mark.parametrize("exc", [TypeError, NameError])
def test_signature_drift_is_not_swallowed(monkeypatch, exc):
    def _boom(*a, **k):
        raise exc("drift")
    rebind_everywhere(monkeypatch, R, "rescue_levers", _boom)
    with pytest.raises(exc):
        _auto_select_levers(load_spec(_CARRIER), wire_net_names=True)


def test_a_rescue_failure_keeps_the_pick_and_is_recorded(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError
    rebind_everywhere(monkeypatch, R, "rescue_levers", _boom)
    diag = Diagnostics()
    res = _auto_select_levers(load_spec(_CARRIER), diag=diag)
    assert _sans_lanes(res.lever_selection["combo"]) == _sans_lanes(dict(
        R.select_lever_combo_registry(load_spec(_CARRIER))))
    failed = [r for r in diag.records
              if r.component == "legibility_rescue" and r.decision == "failed"]
    assert failed and "RuntimeError" in failed[0].rationale
