"""#589 — "the tool ran" must not be recorded as "the requirement is met".

``triage_parts`` answers ``ok: true`` when every candidate fails, and a caller
who read the verdict off ``ok`` got a requirement marked ``verified``.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from silkrein.analysis.traceability.verdicts import RAN_ONLY_OK, VERDICT_FIELDS, read_instead

from kicad_mcp import traceability as tr
from kicad_mcp.footprints.triage import triage_parts
from tests.util.product_tree import product_files

SPEC = {"part_class": "opamp",
        "constraints": [{"field": "gain_bandwidth_hz", "op": ">=", "value": 100, "unit": "MHz"}]}


def _opamp(mpn: str, gbw: str | None) -> dict:
    return {"mpn": mpn, "manufacturer": "X", "quantity_available": 100, "unit_price": 1.0,
            "parameters": {"Gain Bandwidth Product": gbw} if gbw else {}}


def _triage(*candidates: dict, **kw) -> dict:
    return triage_parts(SPEC, list(candidates), **kw)


@pytest.fixture
def trace(tmp_path):
    path = tmp_path / "t.trace.json"
    data = tr.new_trace("t")
    tr.upsert_requirements(data, [{"id": "R-1", "text": "op amp GBW >= 100 MHz",
                                   "verification_method": "analysis"}])
    tr.save(data, path)
    return data, path


def _record(trace, result, field, tool="triage_parts", **kw):
    data, path = trace
    return tr.record_check(data, path, tool=tool, result=result, verdict_field=field,
                           requirement_ids=["R-1"], **kw)


def _status(trace) -> str:
    return tr.evaluate(*trace)["requirements"][0]["status"]


# --- the verdict triage_parts now gives -------------------------------------

@pytest.mark.parametrize(("candidates", "expected"), [
    ([_opamp("SLOW", "1 MHz")], False),
    ([], False),
    ([_opamp("NEAR", "95 MHz")], False),                # marginal: inside the 10 % band
    ([_opamp("UNKNOWN", None)], False),                 # marginal: value missing
    ([_opamp("FAST", "200 MHz")], True),
    ([_opamp("SLOW", "1 MHz"), _opamp("NEAR", "95 MHz"), _opamp("FAST", "200 MHz")], True),
])
def test_selection_ok_is_the_best_part_meeting_everything(candidates, expected):
    result = _triage(*candidates)
    assert result["ok"] is True
    assert result["selection_ok"] is expected


def test_selection_ok_is_undecided_without_constraints(trace):
    spec = {"part_class": "opamp", "constraints": []}
    result = triage_parts(spec, [_opamp("ANY", "1 MHz")])
    assert result["ok"] is True and result["selection_ok"] is None
    assert triage_parts(spec, [])["selection_ok"] is False      # and no part at all
    assert _record(trace, result, "selection_ok")["evidence"]["verdict"][
        "outcome"] == "inconclusive"
    assert _status(trace) == "inconclusive"


def test_selection_ok_with_several_best_parts():
    """Pareto can name no single best: each one it offers must meet the spec, and a
    marginal part is not offered beside those that do (#577)."""
    spec = {**SPEC, "priorities": ["gain_bandwidth_hz", "price"]}
    fast = {**_opamp("FAST", "900 MHz"), "unit_price": 5.0}
    cheap = {**_opamp("CHEAP", "200 MHz"), "unit_price": 1.0}
    near = {**_opamp("NEAR", "95 MHz"), "unit_price": 0.1}
    both = triage_parts(spec, [fast, cheap], ranking="pareto")
    assert both["best"] is None and both["selection_ok"] is True
    front = triage_parts(spec, [fast, cheap, near], ranking="pareto")
    assert "NEAR" not in front["rationale"] and front["selection_ok"] is True
    nearer = {**_opamp("NEARER", "98 MHz"), "unit_price": 2.0}
    marginal = triage_parts(spec, [near, nearer], ranking="pareto")
    assert marginal["best"] is None and marginal["selection_ok"] is False


# --- recording it -----------------------------------------------------------

def test_a_triage_without_a_survivor_is_never_verified(trace):
    result = _triage(_opamp("SLOW", "1 MHz"))
    assert result["best"] is None
    for kw in ({}, {"pass_when": {"op": "eq", "value": True}}):
        with pytest.raises(tr.TraceError, match="selection_ok"):
            _record(trace, result, "ok", **kw)
    assert _status(trace) == "unverified" and not trace[0]["checks"]
    check = _record(trace, result, "selection_ok")
    assert check["evidence"]["verdict"]["outcome"] == "fail"
    assert _status(trace) == "failed" and tr.evaluate(*trace)["ok"] is False


@pytest.mark.parametrize(("tool", "wrap", "field"), [
    ("triage_parts", lambda r: {"result": r}, "result.ok"),
    ("triage_parts", lambda r: {"mine": [r]}, "mine.0.ok"),
    ("my_own_name_for_it", dict, "ok")])
def test_another_name_or_a_wrapper_does_not_hide_it(trace, tool, wrap, field):
    result = wrap(_triage(_opamp("SLOW", "1 MHz")))
    with pytest.raises(tr.TraceError, match=field.replace("ok", "selection_ok")):
        _record(trace, result, field, tool=tool)
    assert _status(trace) == "unverified"


def test_an_ok_beside_a_failed_verdict_is_no_pass(trace):
    """analyze_ac_pdn_tool: ``ok: true`` for a rail that misses its target."""
    from kicad_mcp.analysis.ac_pdn import analyze_pdn_impedance
    result = analyze_pdn_impedance(caps=[{"c": 1e-7, "esr": 0.02, "esl": 5e-10}],
                                   v_ripple_v=0.001, i_transient_a=10.0)
    assert result["ok"] is True and result["within_target"] is False
    with pytest.raises(tr.TraceError, match="use verdict_field within_target"):
        _record(trace, result, "ok", tool="analyze_ac_pdn_tool")
    # not judged at all is no pass either; a verdict that holds is
    with pytest.raises(tr.TraceError, match="within_target is null"):
        _record(trace, {**result, "within_target": None}, "ok", tool="analyze_ac_pdn_tool")
    # a false field elsewhere in the result says nothing about this ok
    good = {**result, "within_target": True, "rows": {"passed": False}}
    assert _record(trace, good, "ok", tool="analyze_ac_pdn_tool")["evidence"]["verdict"][
        "outcome"] == "pass"


SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.mark.skipif(not SOLAR.exists(), reason="board not present")
def test_the_board_checks_that_fail_beside_a_true_ok(trace):
    """A net over its ampacity budget, a track off its impedance, a signal over
    a split plane, an antenna rule that failed: each answered ``ok: true`` and
    was recorded verified."""
    from kicad_mcp.analysis.impedance import analyze_impedance
    from kicad_mcp.analysis.pdn_ampacity import check_ampacity
    from kicad_mcp.analysis.pdn_reference_plane import find_reference_plane_crossings
    from kicad_mcp.openems.antenna_gate import antenna_gate
    for tool, field, result in (
            ("check_ampacity_tool", "all_within_budget", check_ampacity(SOLAR, {"GND": 50.0})),
            ("analyze_impedance_tool", "all_within_tolerance",
             analyze_impedance(SOLAR, default_target_ohm=50)),
            ("analyze_reference_plane_crossings_tool", "no_crossings",
             find_reference_plane_crossings(SOLAR)),
            ("openems_antenna_gate", "passed",
             antenna_gate(SOLAR, antenna_ref="U1", f0_hz=2.4e9, rules_only=True))):
        assert result["ok"] is True and not result[field]
        with pytest.raises(tr.TraceError, match=f"use verdict_field {field}"):
            _record(trace, result, "ok", tool=tool)
    assert _status(trace) == "unverified"


def _verdict_keys(tree: ast.AST) -> set[str]:
    """Result keys whose value is made by ``roll_up``."""
    def rolls_up(value):
        return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                   and n.func.id == "roll_up" for n in ast.walk(value))
    keys = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys |= {k.value for k, v in zip(node.keys, node.values, strict=True)
                     if isinstance(k, ast.Constant) and not isinstance(v, ast.Dict)
                     and rolls_up(v)}
        elif isinstance(node, ast.Assign) and rolls_up(node.value):
            keys |= {t.slice.value for t in node.targets
                     if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)}
    return keys


def test_every_rolled_up_verdict_is_on_the_list():
    """The list is kept by hand and missed ``no_crossings`` (#791). ``roll_up``
    makes the verdict of a check over many items, so its keys belong there."""
    keys = {k for path in product_files().values()
            if "roll_up" in (text := path.read_text(encoding="utf-8"))
            for k in _verdict_keys(ast.parse(text))}
    assert {"no_crossings", "all_within_budget", "all_matched"} <= keys    # the scan sees them
    assert keys <= set(VERDICT_FIELDS)


def test_a_triage_with_a_part_that_meets_the_spec_verifies(trace):
    _record(trace, _triage(_opamp("FAST", "200 MHz")), "selection_ok")
    assert _status(trace) == "verified"


def test_a_result_that_carries_an_error_cannot_pass(trace):
    result = triage_parts({"part_class": "no_such_class"}, [])
    assert result["ok"] is False
    for field, when in (("ok", {"op": "eq", "value": False}),
                        ("error", {"op": "truthy"})):
        with pytest.raises(tr.TraceError, match="stopped with an error"):
            _record(trace, result, field, pass_when=when)
    assert _record(trace, result, "ok")["evidence"]["verdict"]["outcome"] == "fail"


def test_an_error_without_an_ok_key_cannot_pass(trace):
    """An empty list beside an error is not a clean result."""
    clean = {"op": "eq", "value": 0}
    result = {"error": "drc_failed", "violations": []}
    with pytest.raises(tr.TraceError, match="drc_failed"):
        _record(trace, result, "violations.len()", tool="run_drc", pass_when=clean)
    for fine in ({"error": None}, {"ok": True, "error": "one source was down"}):
        check = _record(trace, {**result, **fine}, "violations.len()", tool="run_drc",
                        pass_when=clean)
        assert check["evidence"]["verdict"]["outcome"] == "pass"


def test_a_false_ok_without_an_error_still_lets_one_part_of_it_pass(trace):
    """``verify`` is not ok when DRC fails; its ERC half can still be clean."""
    result = {"ok": False, "erc_completeness": {"clean": True}}
    check = _record(trace, result, "erc_completeness.clean", tool="verify")
    assert check["evidence"]["verdict"]["outcome"] == "pass"


def test_an_ok_that_is_a_verdict_is_accepted(trace):
    assert _record(trace, {"ok": True}, "ok", tool="export_fab_package")
    assert _status(trace) == "verified"


@pytest.mark.parametrize("tool", sorted(RAN_ONLY_OK))
def test_every_ran_only_tool_is_refused(trace, tool):
    for name in (tool, f"mcp__kicad__{tool}"):
        with pytest.raises(tr.TraceError, match="says only that"):
            _record(trace, {"ok": True}, "ok", tool=name)
    # a run that failed is recorded as such
    assert _record(trace, {"ok": False}, "ok", tool=tool)["evidence"]["verdict"][
        "outcome"] == "fail"


def test_an_older_trace_that_holds_such_a_pass_is_not_verified(trace):
    check = _record(trace, _triage(_opamp("SLOW", "1 MHz")), "selection_ok")
    # what recording it before #589 left in the file
    check["evidence"]["verdict"] = {"field": "ok", "value": True, "outcome": "pass"}
    report = tr.evaluate(*trace)
    assert report["requirements"][0]["status"] == "inconclusive" and not report["ok"]
    assert "selection_ok" in report["inconclusive"][0]["why"]


# --- the tools --------------------------------------------------------------

def test_the_table_names_registered_tools():
    from kicad_mcp.server import mcp
    assert set(RAN_ONLY_OK) <= {t.name for t in mcp._tool_manager.list_tools()}


def test_the_docstrings_name_the_field():
    from kicad_mcp import server
    for name in ("record_trace_check", "triage_parts"):
        assert "selection_ok" in inspect.getdoc(getattr(server, name))
    assert read_instead("triage_parts", "ok") == "selection_ok"
    assert read_instead("triage_parts", "counts.meets") is None
    assert read_instead("autoroute", "refill.ok") is None       # another step's own ok


def test_mcp_seam(trace):
    from tests.test_requirements_trace_2591 import _call
    path = str(trace[1])
    ask = {"trace_path": path, "tool": "triage_parts", "requirement_ids": ["R-1"],
           "result": _triage(_opamp("SLOW", "1 MHz"))}
    refused = _call("record_trace_check", {**ask, "verdict_field": "ok"})
    assert refused["ok"] is False and "selection_ok" in str(refused)
    assert _call("record_trace_check", {**ask, "verdict_field": "selection_ok"})[
        "outcome"] == "fail"
    assert _call("report_requirements_trace", {"trace_path": path})["ok"] is False
    half = _call("record_trace_check", {
        **ask, "tool": "verify", "result": {"ok": False, "erc": {"clean": True}},
        "verdict_field": "erc.clean"})
    assert half["outcome"] == "pass"
    assert any("own ok is false" in w for w in half["warnings"])
