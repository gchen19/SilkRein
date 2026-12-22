"""#589 — "the tool ran" must not be recorded as "the requirement is met".

``triage_parts`` answers ``ok: true`` when every candidate fails, and a caller
who read the verdict off ``ok`` got a requirement marked ``verified``.
"""
from __future__ import annotations

import inspect

import pytest
from silkroute.analysis.traceability.verdicts import RAN_ONLY_OK, read_instead

from kicad_mcp import traceability as tr
from kicad_mcp.footprints.triage import triage_parts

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


def test_selection_ok_with_several_best_parts():
    """Pareto can name no single best: each one it offers must meet the spec."""
    spec = {**SPEC, "priorities": ["gain_bandwidth_hz", "price"]}
    fast = {**_opamp("FAST", "900 MHz"), "unit_price": 5.0}
    cheap = {**_opamp("CHEAP", "200 MHz"), "unit_price": 1.0}
    near = {**_opamp("NEAR", "95 MHz"), "unit_price": 0.1}
    both = triage_parts(spec, [fast, cheap], ranking="pareto")
    assert both["best"] is None and both["selection_ok"] is True
    front = triage_parts(spec, [fast, cheap, near], ranking="pareto")
    assert "NEAR" in front["rationale"] and front["selection_ok"] is False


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
