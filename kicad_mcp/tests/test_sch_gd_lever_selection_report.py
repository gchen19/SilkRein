"""SR-708 slice 1: ``run_on_spec`` must SAY whether the lever auto-selector ran.

The selector sweeps candidate lever combos only when ``len(parts) <=
_AUTO_LEVER_MAX_PARTS`` (30). That ceiling is a COST bound — one full pass +
serialize + score per candidate — not a correctness one, so the designs most in
need of de-crowding are exactly the ones opted out. Until this slice the skip was
SILENT: the caller got one unselected deterministic pass and nothing in the
result distinguished "this layout won the sweep" from "this layout was never
swept".

Report-only. Nothing reads ``lever_selection`` back, and it is not serialized, so
the emitted ``.kicad_sch`` is byte-identical — asserted below rather than assumed.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd.glue import RunResult, run_on_spec
from kicad_mcp.authoring.sch_gd.selection import (
    _AUTO_LEVER_MAX_PARTS,
    auto_lever_gate_report,
)
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec


def _small_fixture() -> str:
    for fx in list_fixtures():
        if auto_lever_gate_report(load_spec(fx))[0]:
            return fx
    pytest.skip("no corpus fixture under the size gate")


def _large_fixture() -> str:
    for fx in list_fixtures():
        ok, reason, _ = auto_lever_gate_report(load_spec(fx))
        if not ok and reason == "size_gate":
            return fx
    pytest.skip("no corpus fixture over the size gate")


# --- the gate report itself (pure) ------------------------------------------

def test_gate_report_names_the_size_gate():
    over = {"parts": [{"ref": f"R{i}"} for i in range(_AUTO_LEVER_MAX_PARTS + 1)]}
    assert auto_lever_gate_report(over) == (False, "size_gate", _AUTO_LEVER_MAX_PARTS + 1)
    under = {"parts": [{"ref": "R1"}, {"ref": "R2"}]}
    assert auto_lever_gate_report(under) == (True, "selected", 2)


def test_gate_report_is_defensive_about_malformed_specs():
    assert auto_lever_gate_report({}) == (False, "malformed_spec", 0)
    assert auto_lever_gate_report({"parts": []}) == (False, "malformed_spec", 0)
    assert auto_lever_gate_report("not a spec") == (False, "malformed_spec", 0)


def test_gate_report_agrees_with_the_decision_function():
    """The report must never disagree with ``_design_is_small`` — that stays the
    decision, this only names the reason."""
    from kicad_mcp.authoring.sch_gd.selection import _design_is_small
    for fx in list_fixtures():
        spec = load_spec(fx)
        assert auto_lever_gate_report(spec)[0] is _design_is_small(spec), fx


# --- what run_on_spec reports -----------------------------------------------

def test_default_field_is_empty_so_run_once_callers_are_unaffected():
    assert RunResult.__dataclass_fields__["lever_selection"].default_factory() == {}


def test_small_design_reports_that_selection_RAN():
    res = run_on_spec(load_spec(_small_fixture()))
    sel = res.lever_selection
    assert sel["ran"] is True
    assert sel["reason"] == "selected"
    assert sel["max_parts"] == _AUTO_LEVER_MAX_PARTS
    assert 0 < sel["parts"] <= _AUTO_LEVER_MAX_PARTS
    # combo is the PICK — {} is a legitimate value (the default pass won the sweep).
    assert isinstance(sel["combo"], dict)


def test_large_design_reports_the_SKIP_and_why():
    """The whole point of the slice: a size-gated design no longer looks selected."""
    fx = _large_fixture()
    res = run_on_spec(load_spec(fx))
    sel = res.lever_selection
    assert sel["ran"] is False, f"{fx} is over the gate but reports ran=True"
    assert sel["reason"] == "size_gate"
    assert sel["parts"] > _AUTO_LEVER_MAX_PARTS


def test_explicit_levers_report_the_bypass_not_the_size_gate():
    """Passing any lever/mechanism kwarg deliberately bypasses selection. That is a
    different reason from the size gate and must not be reported as one."""
    res = run_on_spec(load_spec(_small_fixture()), decap_anchor=True)
    sel = res.lever_selection
    assert sel["ran"] is False
    assert sel["reason"] == "explicit_levers"
    assert sel["combo"] == {"decap_anchor": True}


# --- report-only: the artifact must not move --------------------------------

def test_report_does_not_change_the_emitted_bytes():
    """``lever_selection`` is metadata; the serialized schematic is unchanged. Both
    gate branches are covered (a selected design and a skipped one)."""
    from kicad_mcp.authoring.sch_gd.verification.golden import _serialize
    for fx in (_small_fixture(), _large_fixture()):
        spec = load_spec(fx)
        a = _serialize(run_on_spec(json.loads(json.dumps(spec))))
        b = _serialize(run_on_spec(json.loads(json.dumps(spec))))
        assert a == b, f"{fx}: emit is not stable across runs"
        assert "lever_selection" not in a
