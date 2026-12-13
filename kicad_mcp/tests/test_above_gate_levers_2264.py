"""SR-2264: a bare build ABOVE the size gate runs ``ABOVE_GATE_LEVERS``.

Above ``_AUTO_LEVER_MAX_PARTS`` nothing is selected and no rescue rung runs, so
``interior_pin_labels`` cannot reach a large sheet unless the caller pins it.
The knob ships OFF (measured: it raised HARD on 2 of 14 over-gate sheets). These
tests pin the wiring only — which pass gets the levers and what the report says
— with ``_run_once`` stubbed, so they cost no build.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import glue, selection
from kicad_mcp.authoring.sch_gd.glue_result import RunResult
from kicad_mcp.authoring.sch_gd.selection import (
    _AUTO_LEVER_MAX_PARTS,
    ABOVE_GATE_LEVERS,
    above_gate_levers,
)

# selection.ABOVE_GATE_LEVERS is read at call time; ``ABOVE_GATE_LEVERS`` here is
# the value this module imported (the shipped default).


def _spec(n: int) -> dict:
    return {"parts": [{"ref": f"R{i}"} for i in range(n)], "nets": []}


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    def fake_run_once(spec, **kw):
        calls.append(kw)
        return RunResult(positions={}, ref_bboxes={}, net_render={}, counts={},
                         geometry=None, whitespace_global=0.0,
                         whitespace_netaware=0.0, score=None, legibility=None)

    monkeypatch.setattr(glue, "_run_once", fake_run_once)
    monkeypatch.setattr(glue, "_ship_label_flip", lambda *a, **k: None)
    return calls


_IPL = {"interior_pin_labels": True}


def test_the_shipped_default_is_off():
    """OFF until a lever holds LETHAL/HARD on every over-gate sheet (SR-2264:
    interior_pin_labels raised HARD on two of fourteen). Turning it on is a
    measured change, not an edit to this test."""
    assert ABOVE_GATE_LEVERS == {}


def test_only_a_design_over_the_gate_gets_the_levers(monkeypatch):
    monkeypatch.setattr(selection, "ABOVE_GATE_LEVERS", _IPL)
    assert above_gate_levers(_spec(_AUTO_LEVER_MAX_PARTS)) == {}
    assert above_gate_levers(_spec(_AUTO_LEVER_MAX_PARTS + 1)) == _IPL
    assert above_gate_levers({"parts": []}) == {}
    assert above_gate_levers(None) == {}


def test_a_bare_over_gate_build_runs_them_and_says_so(captured, monkeypatch):
    monkeypatch.setattr(selection, "ABOVE_GATE_LEVERS", _IPL)
    res = glue.run_on_spec(_spec(_AUTO_LEVER_MAX_PARTS + 5))
    assert len(captured) == 1
    assert captured[0]["interior_pin_labels"] is True
    sel = res.lever_selection
    assert sel["reason"] == "size_gate" and sel["ran"] is False
    assert sel["above_gate_levers"] == _IPL
    assert sel["combo"] is None


def test_an_explicit_combo_gets_exactly_itself(captured, monkeypatch):
    monkeypatch.setattr(selection, "ABOVE_GATE_LEVERS", _IPL)
    res = glue.run_on_spec(_spec(_AUTO_LEVER_MAX_PARTS + 5), decap_anchor=True)
    assert "interior_pin_labels" not in captured[0]
    assert captured[0]["decap_anchor"] is True
    assert "above_gate_levers" not in res.lever_selection


def test_context_kwargs_do_not_drop_the_levers(captured, monkeypatch):
    monkeypatch.setattr(selection, "ABOVE_GATE_LEVERS", _IPL)
    glue.run_on_spec(_spec(_AUTO_LEVER_MAX_PARTS + 5), pinned_refs={"R0"},
                     wire_net_names=True)
    assert captured[0]["interior_pin_labels"] is True


def test_the_knob_off_restores_the_plain_pass(captured, monkeypatch):
    monkeypatch.setattr(selection, "ABOVE_GATE_LEVERS", {})
    res = glue.run_on_spec(_spec(_AUTO_LEVER_MAX_PARTS + 5))
    assert "interior_pin_labels" not in captured[0]
    assert "above_gate_levers" not in res.lever_selection
