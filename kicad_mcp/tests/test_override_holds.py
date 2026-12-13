"""Unit truth-table for glue._override_holds — the single-sourced lazy-override
acceptance guard (kickoff #4). Pure (no run_on_spec): builds synthetic _build-result
tuples and checks the non-regression contract per dimension."""
from __future__ import annotations

import pytest

import kicad_mcp.authoring.sch_gd.selection as S
from kicad_mcp.authoring.sch_gd.glue import _override_holds


def _mk(lex, geo=0, ov=0, cr=0, wire=(0, 0, 0, 0)):
    """A _build-result-shaped tuple: (combo, res, _, lex, geo_crossing, overlay,
    crossing). ``res`` carries the wire-family vector so the patched metrics fn can
    read it back per-candidate."""
    res = type("R", (), {"_wire": wire})()
    return ({}, res, None, lex, geo, ov, cr)


@pytest.fixture(autouse=True)
def _patch_metrics(monkeypatch):
    # _override_holds reads the wire-family via _orient_override_metrics(res, circuit)[1:];
    # serve it from the synthetic res so each candidate controls its own vector.
    # _override_holds lives in selection.py and resolves _orient_override_metrics
    # from selection's module globals (imported from scoring) — patch it THERE, not
    # on glue, which only re-exports the name (Slice-6 relocated both out of glue).
    monkeypatch.setattr(
        S, "_orient_override_metrics",
        lambda res, circ: (0,) + tuple(getattr(res, "_wire", (0, 0, 0, 0))))


def test_identical_holds():
    chosen = _mk((0, 0, 5, 4))
    assert _override_holds(_mk((0, 0, 5, 4)), chosen, None) is True


def test_each_guarded_dimension_rejects_a_regression():
    chosen = _mk((0, 0, 5, 4))
    assert _override_holds(_mk((1, 0, 5, 4)), chosen, None) is False           # lethal
    assert _override_holds(_mk((0, 1, 5, 4)), chosen, None) is False           # HARD
    assert _override_holds(_mk((0, 0, 5, 4), ov=1), chosen, None) is False     # overlay short
    assert _override_holds(_mk((0, 0, 5, 4), cr=1), chosen, None) is False     # faithful crossing
    assert _override_holds(_mk((0, 0, 5, 4), geo=1), chosen, None) is False    # geometry crossing


def test_soft_and_cosmetic_only_guarded_when_requested():
    chosen = _mk((0, 0, 5, 4))
    # SOFT rises: unguarded by default (pin_anchor/stat_fanout/caption/coupled_mirror)
    assert _override_holds(_mk((0, 0, 6, 4)), chosen, None) is True
    assert _override_holds(_mk((0, 0, 6, 4)), chosen, None, soft=True) is False
    # COSMETIC rises: unguarded by default, guarded for port_labels
    assert _override_holds(_mk((0, 0, 5, 5)), chosen, None) is True
    assert _override_holds(_mk((0, 0, 5, 5)), chosen, None, cosmetic=True) is False


def test_wire_family_regression_rejects():
    chosen = _mk((0, 0, 5, 4), wire=(0, 0, 0, 0))
    # candidate raises wob (last wire-family element) -> reject even with every lex tier held
    assert _override_holds(_mk((0, 0, 5, 4), wire=(0, 0, 0, 1)), chosen, None) is False
    # candidate LOWERS a wire-family member -> holds
    chosen2 = _mk((0, 0, 5, 4), wire=(0, 0, 0, 1))
    assert _override_holds(_mk((0, 0, 5, 4), wire=(0, 0, 0, 0)), chosen2, None) is True
