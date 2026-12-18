"""#208 — ``record_trace_check`` and a tool result in summary form.

``verify`` returns at most 5 rows of each list by default (#165), and four
other tools do when asked (``max_rows``). A trace field ending in ``.len()``
counted the rows it was handed, so ``drc.report.violations.len()`` on a
default ``verify`` result was recorded as 5 whatever the board held.

What these tests pin:

* ``.len()`` of a list the result's own ``truncated`` block names is the
  number that block records, which is the count taken before the cut;
* the record says so (a warning from the tool), and the complete result
  (``max_rows=0``) is counted as it always was;
* a list the result did not cut is counted by its rows, an empty one is 0;
* where the total cannot be tied to the list, the check is refused: a capped
  count is never recorded as the count.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil
from pathlib import Path

import pytest
from silkroute.core import result_marker as marker
from silkroute.server import result_detail as rd

from kicad_mcp import traceability as tr
from kicad_mcp.traceability import model

HERE = Path(__file__).resolve().parent
SOLAR = HERE.parents[1] / "solar_charger"
ROWS = 46                                    # more than any cap used here
CAP = rd.VERIFY_DEFAULT_ROWS


def _unconnected(n: int) -> list[dict]:
    return [{"type": "unconnected_items", "severity": "error",
             "items": [{"description": f"Pad 1 [VBUS] of C{i} on F.Cu"}]} for i in range(n)]


def _verify_result(rows: int = ROWS) -> dict:
    """The shape ``verify`` returns, complete: a DRC report with ``rows``
    unconnected items, 3 violations and no parity rows; an ERC report with
    two sheets, one long and one short."""
    violation = {"type": "pin_not_connected", "severity": "error", "items": []}
    return {
        "erc": {"returncode": 0, "artifacts": ["p.erc.json"], "report": {"sheets": [
            {"path": "/", "violations": [dict(violation) for _ in range(9)]},
            {"path": "/psu/", "violations": [dict(violation) for _ in range(2)]}]}},
        "erc_completeness": {"clean": False, "errors": 11},
        "drc": {"returncode": 0, "artifacts": ["p.drc.json"], "report": {
            "schematic_parity": [],
            "unconnected_items": _unconnected(rows),
            "violations": [{"type": "clearance", "severity": "error", "items": []}
                           for _ in range(3)]}},
    }


def _capped(rows: int = ROWS) -> dict:
    return rd.summarize_verify(_verify_result(rows), CAP)


def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


@pytest.fixture
def trace_path(tmp_path) -> str:
    path = str(tmp_path / "t.trace.json")
    _call("trace_requirements", {"trace_path": path, "requirements": [
        {"id": "R-1", "text": "No unconnected items.", "verification_method": "analysis"}]})
    return path


def _record(trace_path: str, result: dict, field: str, **kw) -> dict:
    return _call("record_trace_check", {
        "trace_path": trace_path, "tool": "verify", "result": result,
        "verdict_field": field, "requirement_ids": ["R-1"],
        "parameters": {"project_path": "p.kicad_pro"}, **kw})


# --- the hazard, at the MCP seam ----------------------------------------------

def test_len_of_a_capped_list_is_the_count_before_the_cut(trace_path):
    """The reproduction: this recorded 5 before the fix."""
    result = _capped()
    assert len(result["drc"]["report"]["unconnected_items"]) == CAP      # it IS cut
    got = _record(trace_path, result, "drc.report.unconnected_items.len()",
                  pass_when={"op": "eq", "value": 0})
    assert got["verdict"]["value"] == ROWS
    assert got["outcome"] == "fail"


def test_a_key_number_is_resolved_the_same_way(trace_path):
    got = _record(trace_path, _capped(), "erc_completeness.clean",
                  key_fields=["drc.report.unconnected_items.len()",
                              "erc.report.sheets.0.violations.len()",
                              "erc.report.sheets.1.violations.len()"])
    assert got["key_numbers"] == {"drc.report.unconnected_items.len()": ROWS,
                                  "erc.report.sheets.0.violations.len()": 9,
                                  "erc.report.sheets.1.violations.len()": 2}


def test_the_tool_says_the_count_came_from_the_marker(trace_path):
    got = _record(trace_path, _capped(), "drc.report.unconnected_items.len()",
                  pass_when={"op": "eq", "value": 0},
                  key_fields=["drc.report.violations.len()"])
    said = [w for w in got["warnings"] if "truncated" in w]
    assert len(said) == 1
    assert "drc.report.unconnected_items.len()" in said[0]
    assert str(ROWS) in said[0] and f"{CAP} rows" in said[0]
    assert "drc.report.violations" not in said[0]          # 3 rows, never cut


def test_the_complete_result_is_counted_as_before(trace_path):
    result = rd.summarize_verify(_verify_result(), 0)
    assert marker.TRUNCATED not in result
    got = _record(trace_path, result, "drc.report.unconnected_items.len()",
                  pass_when={"op": "eq", "value": 0},
                  key_fields=["drc.report.violations.len()",
                              "erc.report.sheets.0.violations.len()"])
    assert got["verdict"]["value"] == ROWS
    assert got["key_numbers"] == {"drc.report.violations.len()": 3,
                                  "erc.report.sheets.0.violations.len()": 9}
    assert not [w for w in got["warnings"] if "truncated" in w]


@pytest.mark.parametrize("result", [_capped(), _capped(0), _verify_result()],
                         ids=["capped", "capped-nothing-cut", "complete"])
def test_an_empty_list_is_still_zero(trace_path, result):
    got = _record(trace_path, result, "drc.report.schematic_parity.len()",
                  pass_when={"op": "eq", "value": 0})
    assert got["verdict"]["value"] == 0 and got["outcome"] == "pass"
    assert not [w for w in got["warnings"] if "truncated" in w]


def test_a_list_the_capped_result_did_not_cut_is_counted_by_its_rows(trace_path):
    got = _record(trace_path, _capped(), "drc.report.violations.len()",
                  pass_when={"op": "eq", "value": 3})
    assert got["verdict"]["value"] == 3 and got["outcome"] == "pass"


# --- the reader ----------------------------------------------------------------

def test_read_field_and_the_marker_agree_with_the_reports_own_counts():
    result = _capped()
    counts = result["drc"]["report"]["counts"]
    assert model.read_field(result, "drc.report.unconnected_items.len()") \
        == counts["unconnected_items"]["total"] == ROWS
    assert marker.cut_total(result, "drc.report.unconnected_items") == ROWS
    assert marker.cut_total(result, "drc.report.violations") is None
    assert marker.cut_total(_verify_result(), "drc.report.unconnected_items") is None


def test_rows_inside_a_cut_list_are_not_the_cut_list():
    result = _capped()
    assert model.read_field(result, "drc.report.unconnected_items.0.items.len()") == 1
    assert model.read_field(result, "drc.report.len()") == len(result["drc"]["report"])


def test_other_capped_tools_are_read_the_same_way(tmp_path):
    """The marker is one format for every tool with ``max_rows``."""
    stackup = rd.summarize_stackup({"candidates": [{"rank": i} for i in range(10)]}, 3)
    assert model.read_field(stackup, "candidates.len()") == 10
    board = tmp_path / "b.kicad_pcb"
    pdn = rd.summarize_power_rails(
        {"ok": True, "rails": [{"net": "+3V3", "paths": [{"path_segments": list(range(40))}
                                                         for _ in range(8)]}]}, 2, str(board))
    assert pdn["truncated"]["rails[0].paths"] == 8
    assert model.read_field(pdn, "rails.0.paths.len()") == 8
    assert model.read_field(pdn, "rails.0.paths.1.path_segments.len()") == 40
    assert model.read_field(pdn, "rails.len()") == 1


# --- refused: a capped count is never recorded as the count ---------------------

def _refused(result: dict, field: str, match: str, tmp_path: Path) -> None:
    trace = tr.new_trace("unit")
    with pytest.raises(tr.TraceError, match=match):
        tr.record_check(trace, tmp_path / "u.trace.json", tool="verify", result=result,
                        verdict_field=field, save_result=False)
    assert trace["checks"] == []


def test_a_marker_that_disagrees_with_the_reports_counts_is_refused(tmp_path):
    result = copy.deepcopy(_capped())
    result["drc"]["report"]["counts"]["unconnected_items"]["total"] = ROWS + 1
    _refused(result, "drc.report.unconnected_items.len()", "disagree", tmp_path)


@pytest.mark.parametrize("total", [CAP - 1, "46", None, True])
def test_a_marker_total_that_cannot_be_a_count_is_refused(tmp_path, total):
    result = copy.deepcopy(_capped())
    result["truncated"]["drc.report.unconnected_items"] = total
    _refused(result, "drc.report.unconnected_items.len()", "not a count", tmp_path)


def test_a_marker_key_that_names_no_list_in_the_result_is_refused(tmp_path):
    """``report_bga_escape`` keys its marker by reference (``U1.rows``), which
    is not a path: the total cannot be tied to the list, so nothing is
    recorded."""
    result = {"packages": [{"ref": "U1", "rows": [1, 2, 3]}], "truncated": {"U1.rows": 12}}
    _refused(result, "packages.0.rows.len()", "max_rows=0", tmp_path)
    assert model.read_field(result, "packages.len()") == 1          # no such doubt here


def test_cut_text_has_no_row_count(tmp_path):
    """``autoroute`` cuts the router log to its last lines and records the
    number of LINES; ``len()`` of text counts characters."""
    result = rd.summarize_autoroute(
        {"backend_result": {"log": "\n".join(f"pass {i}" for i in range(30))}}, 5)
    assert result["truncated"] == {"backend_result.log": 30}
    _refused(result, "backend_result.log.len()", "max_rows=0", tmp_path)


def test_a_truncated_key_that_is_not_the_marker_changes_nothing():
    """Other tools use ``truncated`` for a flag (``mesh_edges``)."""
    assert model.read_field({"edges": [1, 2], "truncated": True}, "edges.len()") == 2
    assert model.read_field({"edges": [1, 2], "truncated": {}}, "edges.len()") == 2


# --- solar_charger: the real verify, called with no knob -------------------------

def test_default_verify_on_solar_charger_records_the_true_counts(tmp_path):
    """No absolute count is asserted (SR-2616): the trace must hold what the
    report file kicad-cli wrote holds."""
    if not (SOLAR / "solar_charger.kicad_pro").exists():
        pytest.skip("solar_charger project not found")
    for f in SOLAR.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_pcb") or f.name in (
                "sym-lib-table", "fp-lib-table"):
            shutil.copy(f, tmp_path / f.name)
    project = str(tmp_path / "solar_charger.kicad_pro")
    result = _call("verify", {"project_path": project})                # the default
    if not (result.get("drc") or {}).get("report"):
        pytest.skip(f"kicad-cli DRC unavailable: {str(result)[:200]}")
    full = json.loads(Path(result["full_report"]["drc"]).read_text())
    cut = [k for k in ("violations", "unconnected_items", "schematic_parity")
           if len(full[k]) > CAP]
    if not cut:
        pytest.skip("solar_charger's DRC report has no list over the cap")
    path = str(tmp_path / "solar.trace.json")
    _call("trace_requirements", {"trace_path": path, "project_path": project, "requirements": [
        {"id": "R-1", "text": "DRC shall be clean.", "verification_method": "analysis"}]})
    fields = [f"drc.report.{k}.len()" for k in ("violations", "unconnected_items",
                                                 "schematic_parity")]
    got = _call("record_trace_check", {
        "trace_path": path, "tool": "verify", "parameters": {"project_path": project},
        "result": result, "verdict_field": fields[0], "pass_when": {"op": "eq", "value": 0},
        "key_fields": fields, "requirement_ids": ["R-1"]})
    assert got["key_numbers"] == {
        f"drc.report.{k}.len()": len(full[k])
        for k in ("violations", "unconnected_items", "schematic_parity")}
    assert got["verdict"]["value"] == len(full["violations"])
    for k in cut:
        assert len(result["drc"]["report"][k]) == CAP
