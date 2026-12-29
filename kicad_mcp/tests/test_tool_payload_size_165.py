"""#165 — five MCP tool results are measured in bytes, and their summary form is ratcheted.

``autoroute``, ``verify``, ``analyze_all_power_rails_tool``, ``recommend_stackup``
and ``build_project`` returned 18-23 KB each on a 17-part board. They now take
``max_rows`` (the knob ``report_board_craft`` already had): ``0`` is the
complete result; ``> 0`` is the summary form of
``silkrein.server.result_detail``. ``0`` is the default of every tool but
``verify``, which is capped at ``VERIFY_DEFAULT_ROWS`` unless the caller
passes ``max_rows=0``.

The first half needs no KiCad: it pins what the summary form does to a result.
The second half runs the five tools on ``fixtures/payload_165`` through
``scripts/measure_tool_payloads.py`` (the script that made the PR's table) and
holds each summary under a ceiling in bytes. No router runs: ``autoroute``
imports a recorded session file.
"""
from __future__ import annotations

import asyncio
import copy
import importlib.util
import inspect
import json
import shutil
import sys
from pathlib import Path

import pytest
from silkrein.server import result_detail as rd

from kicad_mcp import server

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_tool_payloads.py"
_spec = importlib.util.spec_from_file_location("measure_tool_payloads", _SCRIPT)
measure = importlib.util.module_from_spec(_spec)
sys.modules["measure_tool_payloads"] = measure
_spec.loader.exec_module(measure)

TOOLS = ("autoroute", "verify", "analyze_all_power_rails_tool", "recommend_stackup",
         "build_project")

#: Bytes of each tool's summary form (``max_rows=5``) on the fixture, measured
#: 2026-12-14, plus about 15 %. A result that grows past its number is a
#: decision: cut the new block in ``result_detail``, or raise the number here
#: with the reason. The complete form has no ceiling: it is the full report.
CEILING = {
    # measured 7200 (complete: 22595); #370: 8258 by then, + placement_preflight
    "autoroute": 8400,
    # 5605 (21639); #402: + the bring_up and legibility blocks; #701: 8708, + one bring_up row
    "verify": 8900,
    "analyze_all_power_rails_tool": 12700,      # 11087 (20166)
    "recommend_stackup": 12300,                 # 10677 (18459)
    "build_project": 10000,                     # 8686 (16942)
}


def _unconnected(n: int) -> list[dict]:
    return [{"type": "unconnected_items", "severity": "error",
             "description": "Missing connection between items",
             "items": [{"description": f"Pad 1 [{'GND' if i % 2 else 'VBUS'}] of C{i} on F.Cu",
                        "pos": {"x": i, "y": 0}, "uuid": f"u{i}"},
                       {"description": f"Pad 2 [{'GND' if i % 2 else 'VBUS'}] of R{i} on F.Cu",
                        "pos": {"x": i, "y": 1}, "uuid": f"v{i}"}]}
            for i in range(n)]


def _drc_report(n: int = 7) -> dict:
    return {"source": "b.kicad_pcb", "schematic_parity": [],
            "ignored_checks": [{"key": "silk_over_copper", "description": "long prose"}],
            "unconnected_items": _unconnected(n),
            "violations": [{"type": "clearance", "severity": "error", "items": []},
                           {"type": "clearance", "severity": "error", "items": []},
                           {"type": "silk_overlap", "severity": "warning", "items": []}]}


# --- the knob ----------------------------------------------------------------

@pytest.fixture(scope="module")
def registered() -> dict:
    """``{name: tool}`` as an MCP client lists them."""
    return {t.name: t for t in asyncio.run(server.mcp.list_tools())}


#: the default an MCP client is told, per tool: ``verify`` alone is capped
DEFAULT_ROWS = dict.fromkeys(TOOLS, 0) | {"verify": 5}


@pytest.mark.parametrize("tool", TOOLS)
def test_every_tool_has_the_same_knob_and_its_declared_default(registered, tool):
    knob = registered[tool].inputSchema["properties"][rd.KNOB]
    assert knob["type"] == "integer" and knob["default"] == DEFAULT_ROWS[tool]
    assert rd.KNOB not in registered[tool].inputSchema.get("required", ())
    # the client cuts a description at 2048 characters (SR-2196): the knob is before it
    assert 0 <= registered[tool].description.find(rd.KNOB) < 2000


def test_the_knob_is_the_one_the_report_tools_already_had(registered):
    for tool in ("report_board_craft", "report_bga_escape"):
        assert registered[tool].inputSchema["properties"][rd.KNOB]["default"] == 0


def test_verify_is_the_only_registered_tool_capped_by_default(registered):
    assert rd.VERIFY_DEFAULT_ROWS == DEFAULT_ROWS["verify"] > 0
    capped = {name: tool.inputSchema["properties"][rd.KNOB].get("default")
              for name, tool in registered.items()
              if rd.KNOB in tool.inputSchema.get("properties", {})}
    assert {name for name, rows in capped.items() if rows != 0} == {"verify"}, capped
    # the description says the default and how to get every row
    said = registered["verify"].description[:2000]
    assert "default 5" in said and "max_rows=0" in said and "full_report" in said


@pytest.fixture
def verify_seam(monkeypatch):
    """``verify`` with no project to grade and ``summarize_verify`` recorded:
    ``(call, seen)``, where ``call(**args)`` goes through the MCP server."""
    from silkrein.server.tools import core
    seen: list[int] = []

    def record(result, max_rows):
        seen.append(max_rows)
        return rd.summarize_verify(result, max_rows)
    monkeypatch.setattr(core, "summarize_verify", record)
    monkeypatch.setattr(core, "_resolve_sch_pcb", lambda path: (None, None))
    monkeypatch.setattr(core, "legacy_sibling", lambda path: None)

    def call(**args):
        got = asyncio.run(server.mcp.call_tool(
            "verify", {"project_path": str(Path(__file__)), **args}))
        blocks = got[0] if isinstance(got, tuple) else got
        return json.loads(blocks[0].text)
    return call, seen


def test_a_call_without_the_knob_is_capped_at_the_mcp_seam(verify_seam):
    call, seen = verify_seam
    got = call()
    assert seen == [rd.VERIFY_DEFAULT_ROWS]
    assert got["truncated"] == {} and got["omitted"] == [] and got["full_report"] == {}


def test_an_explicit_zero_is_still_the_complete_result(verify_seam):
    call, seen = verify_seam
    got = call(max_rows=0)
    assert seen == [0]
    absent = {"status": "not_assessed", "reason": "no schematic found"}
    block = got.pop("assessment")       # the server's own key: nothing was there to judge
    assert (block["verdict"], block["judged"], block["not_judged"]) == ("not_assessed", 0, 4)
    assert got == {"erc": {"skipped": "no schematic found"},
                   "erc_completeness": {"skipped": "no schematic found"},
                   "bring_up": absent, "legibility": absent,
                   "drc": {"skipped": "no PCB found"}}


def test_the_python_function_has_the_default_the_schema_declares():
    from silkrein.server.tools import core
    assert inspect.signature(core.verify).parameters[rd.KNOB].default == rd.VERIFY_DEFAULT_ROWS


@pytest.mark.parametrize("summarize, args", [
    (rd.summarize_verify, ()), (rd.summarize_autoroute, ()), (rd.summarize_stackup, ()),
    (rd.summarize_build, ()), (rd.summarize_power_rails, ("b.kicad_pcb",))])
def test_max_rows_zero_returns_the_result_itself(summarize, args):
    result = {"ok": True, "drc_before": _drc_report(), "candidates": [{"rank": 1}] * 9}
    before = copy.deepcopy(result)
    assert summarize(result, 0, *args) is result and result == before


# --- a kicad-cli report --------------------------------------------------------

def test_a_report_keeps_its_counts_and_its_first_rows():
    report = _drc_report(7)
    before = copy.deepcopy(report)
    truncated: dict = {}
    got = rd.summarize_report(report, 3, truncated, "drc.report")
    assert report == before                                  # the caller's report is whole
    assert got["unconnected_items"] == report["unconnected_items"][:3]
    assert got["violations"] == report["violations"]         # 3 rows: not cut
    assert truncated == {"drc.report.unconnected_items": 7}
    assert got["counts"]["unconnected_items"] == {
        "total": 7, "by_type": {"unconnected_items": 7}, "by_severity": {"error": 7},
        "by_net": {"VBUS": 4, "GND": 3}}
    assert got["counts"]["violations"] == {
        "total": 3, "by_type": {"clearance": 2, "silk_overlap": 1},
        "by_severity": {"error": 2, "warning": 1}}
    assert got["counts"]["schematic_parity"] == {"total": 0}
    assert got["ignored_checks"] == ["silk_over_copper"]


def test_an_erc_report_is_counted_over_every_sheet():
    report = {"sheets": [
        {"path": "/", "violations": [{"type": "pin_not_connected", "severity": "error"}] * 4},
        {"path": "/a", "violations": [{"type": "label_dangling", "severity": "warning"}]}]}
    truncated: dict = {}
    got = rd.summarize_report(report, 2, truncated, "erc.report")
    assert [len(s["violations"]) for s in got["sheets"]] == [2, 1]
    assert truncated == {"erc.report.sheets[0].violations": 4}
    assert got["counts"]["violations"]["by_type"] == {"pin_not_connected": 4,
                                                      "label_dangling": 1}
    assert len(report["sheets"][0]["violations"]) == 4


def test_verify_names_the_report_files_and_what_it_left_out():
    result = {
        "erc": {"ok": True, "returncode": 0, "stdout": "Found 0 violations", "stderr": "",
                "command": ["kicad-cli", "sch", "erc"], "report": {"sheets": []},
                "artifacts": ["p/x.erc.json"]},
        "erc_completeness": {"clean": True, "net_merge_items": []},
        "drc": {"ok": False, "returncode": 5, "stdout": "boom", "stderr": "why",
                "command": ["kicad-cli", "pcb", "drc"], "report": _drc_report(9),
                "artifacts": ["p/x.drc.json"]}}
    got = rd.summarize_verify(result, 2)
    assert got["full_report"] == {"erc": "p/x.erc.json", "drc": "p/x.drc.json"}
    assert got["truncated"] == {"drc.report.unconnected_items": 9,
                                "drc.report.violations": 3}
    assert got["omitted"] == ["erc.command", "erc.stdout", "drc.command"]
    assert got["drc"]["stdout"] == "boom"            # a failed run keeps what it printed
    assert got["erc_completeness"] == result["erc_completeness"]
    assert "command" in result["drc"] and len(result["drc"]["report"]["violations"]) == 3


def test_a_skipped_side_and_a_refused_board_pass_through():
    result = {"erc": {"skipped": "no schematic found"}, "erc_completeness": {"skipped": "x"},
              "drc": {"ok": False, "error": "detached_board", "reason": "no project"}}
    got = rd.summarize_verify(result, 5)
    assert {k: got[k] for k in result} == result
    assert got["truncated"] == {} and got["full_report"] == {}


# --- autoroute -----------------------------------------------------------------

def test_autoroute_writes_the_complete_result_beside_the_routed_board(tmp_path):
    board = tmp_path / "b.routed.kicad_pcb"
    board.write_text("(kicad_pcb)")
    result = {"ok": True, "pcb_out": str(board), "drc_clean": False, "unconnected_after": 7,
              "drc_before": _drc_report(7), "drc_after": _drc_report(7),
              "backend_result": {"ok": True, "log": "\n".join(f"line {i}" for i in range(40))},
              "warnings": [f"w{i}" for i in range(12)]}
    before = copy.deepcopy(result)
    got = rd.summarize_autoroute(result, 2)
    full = Path(got["full_report"]["result"])
    assert full == tmp_path / "b.routed.autoroute.json"
    assert json.loads(full.read_text()) == before and result == before
    assert got["truncated"] == {
        "drc_before.unconnected_items": 7, "drc_before.violations": 3,
        "drc_after.unconnected_items": 7, "drc_after.violations": 3,
        "backend_result.log": 40}
    assert got["backend_result"]["log"] == "line 38\nline 39"        # the tail
    assert got["warnings"] == result["warnings"]                     # never cut
    assert (got["drc_clean"], got["unconnected_after"]) == (False, 7)
    assert got["drc_after"]["counts"]["unconnected_items"]["total"] == 7


def test_a_route_that_wrote_no_board_writes_no_file(tmp_path):
    result = {"ok": False, "stage": "route", "pcb_out": str(tmp_path / "never.kicad_pcb"),
              "reason": "timed out"}
    got = rd.summarize_autoroute(result, 3)
    assert got["full_report"] == {} and list(tmp_path.iterdir()) == []
    assert (got["ok"], got["stage"], got["reason"]) == (False, "route", "timed out")


def test_a_directory_that_cannot_be_written_is_reported_not_raised(tmp_path, monkeypatch):
    board = tmp_path / "b.kicad_pcb"
    board.write_text("(kicad_pcb)")

    def refuse(self, *a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "write_text", refuse)
    got = rd.summarize_autoroute({"ok": True, "pcb_out": str(board)}, 3)
    assert got["full_report"] == {"not_written": "PermissionError: read-only"}


# --- analyze_all_power_rails_tool -------------------------------------------------

def _pdn_result() -> dict:
    found_rail = {"net": "VOUT", "pads": [{"ref": f"U{i}", "pad": "1"} for i in range(9)],
                  "sinks": [{"ref": "J1", "pad": "1", "current_a": 1.0}],
                  "load": {"net": "VOUT", "sinks": [{"ref": "J1", "pad": "1"}]}}
    rail = {"ok": True, "net": "VOUT", "worst": {"ref": "J1", "voltage_drop_mv": 3.0},
            "paths": [{"sink": {"ref": f"J{i}"},
                       "path_segments": [{"length_mm": j} for j in range(6)]}
                      for i in range(4)],
            "discovery": found_rail}
    no_match = {"ok": False, "net": None, "error": "matched none",
                "discovery": {"net_pattern": "^VCORE$", "board_nets": ["VOUT"]}}
    return {"ok": True, "pcb": "b.kicad_pcb", "rails": [rail, no_match],
            "all_within_budget": False, "worst": {"net": "VOUT", "voltage_drop_mv": 3.0},
            "discovery": [{"ok": True, "net_pattern": "^VOUT$", "board_nets": ["VOUT"],
                           "rails": [found_rail]}]}


def test_the_discovery_block_is_returned_once():
    got = rd.dedupe_power_rails(_pdn_result())
    assert "discovery" not in got["rails"][0]                        # it was the same object
    assert got["discovery"][0]["rails"][0]["net"] == got["rails"][0]["net"] == "VOUT"
    assert len(got["discovery"][0]["rails"][0]["pads"]) == 9
    # a rail with no net has no entry up there: its block is the only copy
    assert got["rails"][1]["discovery"] == {"net_pattern": "^VCORE$", "board_nets": ["VOUT"]}


def test_explicit_currents_have_no_discovery_to_take_out():
    result = {"ok": True, "rails": [{"ok": True, "net": "VOUT"}]}
    assert rd.dedupe_power_rails(result) == {"ok": True, "rails": [{"ok": True, "net": "VOUT"}]}


def test_power_rails_summary_cuts_paths_and_pads_and_keeps_the_worst(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text("(kicad_pcb)")
    result = rd.dedupe_power_rails(_pdn_result())
    before = copy.deepcopy(result)
    got = rd.summarize_power_rails(result, 2, str(board))
    assert result == before
    assert json.loads((tmp_path / "b.pdn.json").read_text()) == before
    assert got["full_report"] == {"result": str(tmp_path / "b.pdn.json")}
    assert got["truncated"] == {
        "rails[0].paths": 4, "rails[0].paths[0].path_segments": 6,
        "rails[0].paths[1].path_segments": 6, "discovery[0].rails[0].pads": 9}
    assert got["omitted"] == ["discovery[].rails[].load"]
    assert got["worst"] == before["worst"] and got["rails"][0]["worst"] == {
        "ref": "J1", "voltage_drop_mv": 3.0}
    assert got["all_within_budget"] is False and got["rails"][1] == before["rails"][1]


# --- recommend_stackup -----------------------------------------------------------

def test_stackup_keeps_the_best_candidates_whole_and_names_the_rest():
    cands = [{"rank": i + 1, "name": f"S{i}", "fab_profile": "p", "layers": 2 + 2 * (i // 4),
              "fab_default": i == 0, "hard_checks_not_met": i // 5,
              "soft_checks_not_met": 0, "checks": {"escape": {"status": "met"}},
              "spec_patch": {"board": {"fab_stackup": f"S{i}"}}} for i in range(10)]
    result = {"ok": True, "ranking_rule": "r", "candidates": cands}
    got = rd.summarize_stackup(result, 3)
    assert got["candidates"] == cands[:3] and len(result["candidates"]) == 10
    assert got["truncated"] == {"candidates": 10} and got["full_report"] == {}
    assert [r["rank"] for r in got["also_ranked"]] == [4, 5, 6, 7, 8, 9, 10]
    assert got["also_ranked"][-1] == {
        "rank": 10, "name": "S9", "fab_profile": "p", "layers": 6, "fab_default": False,
        "hard_checks_not_met": 1, "soft_checks_not_met": 0}
    assert "also_ranked" not in rd.summarize_stackup(result, 10)


def test_a_refused_stackup_request_passes_through():
    refused = {"ok": False, "reason": "unknown fab profile"}
    assert rd.summarize_stackup(refused, 3) is refused


# --- build_project ---------------------------------------------------------------

def _build_result(tmp_path: Path) -> dict:
    block = {"ok": True, "hits": [], "stages": {"lever_work": {"count": 3, "limit": 9}}}
    hit = {"ok": False, "hits": [{"stage": "bus_run", "count": 9, "limit": 9, "unit": "u"}],
           "stages": {"bus_run": {"count": 9, "limit": 9, "hit": True}}}
    pro = tmp_path / "p.kicad_pro"
    pro.write_text("{}")
    return {
        "ok": True, "warnings": [f"w{i}" for i in range(9)],
        "files": {"pro": str(pro), "sub_sheets": [{"name": "a"}, {"name": "b"}]},
        "placed_refs": [f"R{i}" for i in range(8)],
        "lethal_visual_short": {"total": 4, "items": [{"kind": "overlay"}] * 4},
        "placement": {"clusters": {"mcu": ["U1"]}},
        "work_bound": {"ok": False, "hits": [{"sheet": "b", **hit["hits"][0]}],
                       "sheets": {"a": block, "b": hit}},
        "sub_sheets": [
            {"name": "a", "path": "a.kicad_sch", "work_bound": block,
             "parts": [{"ref": "U1"}], "one_global_label": {"promoted": []}},
            {"name": "b", "path": "b.kicad_sch", "work_bound": hit,
             "parts": [{"ref": "U2"}], "lever_selection": {"ran": True}}]}


def test_the_per_sheet_work_bound_is_returned_once(tmp_path):
    result = _build_result(tmp_path)
    sheets = copy.deepcopy(result["work_bound"]["sheets"])
    got = rd.dedupe_build(result)
    assert all("work_bound" not in sub for sub in got["sub_sheets"])
    assert got["work_bound"]["sheets"] == sheets
    assert [s["name"] for s in got["sub_sheets"]] == ["a", "b"]


def test_a_per_sheet_block_that_differs_is_kept(tmp_path):
    result = _build_result(tmp_path)
    result["sub_sheets"][0]["work_bound"] = {"ok": True, "hits": [], "stages": {}}
    got = rd.dedupe_build(result)
    assert "work_bound" in got["sub_sheets"][0] and "work_bound" not in got["sub_sheets"][1]


def test_a_single_sheet_build_is_left_alone():
    result = {"ok": True, "work_bound": {"ok": True, "hits": [], "stages": {}}}
    assert rd.dedupe_build(result) == {"ok": True,
                                       "work_bound": {"ok": True, "hits": [], "stages": {}}}


def test_build_summary_keeps_warnings_verdicts_and_a_stage_that_hit(tmp_path):
    result = rd.dedupe_build(_build_result(tmp_path))
    before = copy.deepcopy(result)
    got = rd.summarize_build(result, 2)
    assert result == before
    full = tmp_path / "p.build_result.json"
    assert got["full_report"] == {"result": str(full)}
    assert json.loads(full.read_text()) == before
    assert got["warnings"] == before["warnings"]                      # all nine
    assert got["lethal_visual_short"] == {"total": 4, "items": [{"kind": "overlay"}] * 2}
    assert got["truncated"] == {"placed_refs": 8, "lethal_visual_short.items": 4}
    assert "placement" not in got and "parts" not in got["sub_sheets"][0]
    assert set(got["omitted"]) == {
        "placement", "sub_sheets[].parts", "sub_sheets[].one_global_label",
        "sub_sheets[].lever_selection", "work_bound.sheets.a.stages"}
    assert "stages" not in got["work_bound"]["sheets"]["a"]
    assert got["work_bound"]["sheets"]["b"] == before["work_bound"]["sheets"]["b"]
    assert got["work_bound"]["hits"] == before["work_bound"]["hits"]
    assert got["files"] == before["files"]


def test_build_summary_keeps_what_a_caller_acts_on_of_the_sheet_blocks(tmp_path):
    """#366: who drew the sheet, why, and what is left to do; no timing, no empty list."""
    swap = {"ref": "Q1", "old": "Conn", "new": "Q_NMOS", "how": "own", "why": "value"}
    missed = {"rule": "O7", "text": "t", "findings": ["f"]}
    whole = {"asked": "auto", "drawn_by": "rule", "reason": "small", "seconds": 1.2,
             "substitutions": [swap] * 3, "rules_missed": [missed], "hidden_pads": {"U1": ["3"]},
             "unidentified": {}, "hand_placed": ["C1"]}
    captions = {"applied": True, "captions": 9, "moved": 8, "overlaps_before": 4,
                "overlaps_after": 0, "cost": 1.0, "seconds": 5.0, "unplaced": [],
                "sheets": {"a.kicad_sch": {}}}
    result = {**_build_result(tmp_path), "sheet_layout": whole, "captions": captions}
    got = rd.summarize_build(result, 2)
    assert got["sheet_layout"] == {"drawn_by": "rule", "reason": "small", "hand_placed": ["C1"],
                                   "substitutions": [swap] * 2, "rules_missed": [missed]}
    assert got["captions"] == {"applied": True, "overlaps_after": 0}
    assert got["truncated"]["sheet_layout.substitutions"] == 3
    assert {"sheet_layout.*", "captions.*"} <= set(got["omitted"])
    on_disk = json.loads(Path(got["full_report"]["result"]).read_text())
    assert (on_disk["sheet_layout"], on_disk["captions"]) == (whole, captions)
    refused = {"applied": False, "reason": "kicad-cli was not found"}
    assert rd.summarize_build({"ok": True, "captions": refused}, 2)["captions"] == refused


def test_the_build_tail_stamps_cost_before_it_summarizes(tmp_path):
    result = _build_result(tmp_path)
    got = rd.finish_build(result, 1.5, {"runs": 1}, lambda s, st: {"build_s": s, **st}, 0)
    assert got["build_s"] == 1.5 and got["runs"] == 1
    assert "work_bound" not in got["sub_sheets"][0] and "truncated" not in got
    assert rd.finish_build("not a dict", 1.0, {}, dict, 3) == "not a dict"


# --- the five tools, measured ------------------------------------------------------

@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli")
    from kicad_mcp.autorouter.dsn import find_kicad_python
    try:
        find_kicad_python()
    except FileNotFoundError as exc:
        pytest.skip(f"no KiCad python with pcbnew: {exc}")
    workdir = tmp_path_factory.mktemp("payload_165")
    found = measure.results(workdir, max_rows=measure.MAX_ROWS)
    return {"workdir": workdir, "results": found, "sizes": measure.sizes(found, workdir)}


def test_all_five_tools_were_measured(measured):
    assert set(measured["sizes"]) == set(TOOLS)
    assert all(m["summary"] is not None for m in measured["sizes"].values())


@pytest.mark.parametrize("tool", TOOLS)
def test_the_summary_form_stays_under_its_ceiling(measured, tool):
    got = measured["sizes"][tool]
    assert got["summary"] <= CEILING[tool], (
        f"{tool}: summary form is {got['summary']} bytes, ceiling {CEILING[tool]} "
        f"(complete: {got['full']})")
    assert got["summary"] < got["full"]


@pytest.mark.parametrize("tool", ("autoroute", "analyze_all_power_rails_tool",
                                  "build_project"))
def test_the_full_report_on_disk_is_the_complete_result(measured, tool):
    pair = measured["results"][tool]
    on_disk = json.loads(Path(pair["summary"]["full_report"]["result"]).read_text())
    whole = json.loads(json.dumps(pair["full"], default=str))
    volatile = {"build_s", "build_work", "pipeline_runs", "budget", "hole_clearance_guard",
                "drc_before", "drc_after", "schematic_reuse", "sub_sheets", "work_bound",
                "captions"}
    # the index entry holds this file's own hash, so the file cannot carry it (#471)
    assert whole.pop("design_records", {"recorded": True})["recorded"]
    assert set(on_disk) == set(whole)
    for key in set(whole) - volatile:
        assert on_disk[key] == whole[key], key


def _said(rows: list[dict]) -> list:
    return [[it["description"] for it in row["items"]] for row in rows]


def test_verify_counts_what_the_complete_report_lists(measured):
    pair = measured["results"]["verify"]
    whole, cut = pair["full"]["drc"]["report"], pair["summary"]["drc"]["report"]
    assert len(whole["unconnected_items"]) > measure.MAX_ROWS        # the fixture is unrouted
    assert cut["counts"]["unconnected_items"]["total"] == len(whole["unconnected_items"])
    # the two calls are two DRC runs: same rows, in the same order
    assert _said(cut["unconnected_items"]) == _said(
        whole["unconnected_items"][:measure.MAX_ROWS])
    assert sum(cut["counts"]["unconnected_items"]["by_net"].values()) >= len(
        whole["unconnected_items"])
    assert pair["summary"]["erc_completeness"] == pair["full"]["erc_completeness"]
    for side in ("erc", "drc"):
        assert Path(pair["summary"]["full_report"][side]).is_file()
    # the file a capped call names holds every row the complete call returns
    on_disk = json.loads(Path(pair["summary"]["full_report"]["drc"]).read_text())
    assert _said(on_disk["unconnected_items"]) == _said(whole["unconnected_items"])
    assert set(pair["summary"]["truncated"]) >= {"drc.report.unconnected_items"}
    assert "truncated" not in pair["full"] and "full_report" not in pair["full"]


def test_verify_called_with_no_knob_returns_the_capped_form(measured):
    from silkrein.server.tools import core
    project = measured["workdir"] / "build" / f"{measure.NAME}.kicad_pro"
    got = core.verify(str(project))
    want = measured["results"]["verify"]["summary"]
    assert got["truncated"] == want["truncated"] and got["full_report"] == want["full_report"]
    assert len(got["drc"]["report"]["unconnected_items"]) == rd.VERIFY_DEFAULT_ROWS
    assert got["drc"]["report"]["counts"] == want["drc"]["report"]["counts"]


def test_autoroute_keeps_its_verdict_in_the_summary(measured):
    pair = measured["results"]["autoroute"]
    for key in ("ok", "drc_clean", "not_clean_reasons", "unconnected_after",
                "drc_errors_by_type", "drc_errors_added_by_type", "drc_delta", "pcb_out",
                "edge_keepout"):
        assert pair["summary"][key] == pair["full"][key], key
    assert pair["full"]["unconnected_after"] == 0                    # the recorded route
    before = pair["summary"]["drc_before"]
    assert before["counts"]["unconnected_items"]["total"] == len(
        pair["full"]["drc_before"]["unconnected_items"]) > measure.MAX_ROWS


def test_the_duplicates_are_gone_from_the_complete_results(measured):
    build = measured["results"]["build_project"]["full"]
    assert len(build["sub_sheets"]) == 3
    assert all("work_bound" not in sub for sub in build["sub_sheets"])
    assert set(build["work_bound"]["sheets"]) == {s["name"] for s in build["sub_sheets"]}
    pdn = measured["results"]["analyze_all_power_rails_tool"]["full"]
    nets = [r["net"] for r in pdn["rails"]]
    assert nets and all("discovery" not in r for r in pdn["rails"])
    assert [r["net"] for found in pdn["discovery"] for r in found["rails"]] == nets


def test_build_summary_keeps_every_warning_and_verdict(measured):
    pair = measured["results"]["build_project"]
    for key in ("ok", "warnings", "netlist_partition", "files", "part_count", "net_count",
                "outline_ok", "isolation_ok", "lethal_net_merge", "erc_flag_straps"):
        assert pair["summary"][key] == pair["full"][key], key


def test_stackup_summary_ranks_every_candidate(measured):
    pair = measured["results"]["recommend_stackup"]
    names = [c["name"] for c in pair["full"]["candidates"]]
    cut = pair["summary"]
    assert [c["name"] for c in cut["candidates"]] + [
        c["name"] for c in cut["also_ranked"]] == names
    assert cut["candidates"] == pair["full"]["candidates"][:measure.MAX_ROWS]
