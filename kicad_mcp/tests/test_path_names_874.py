"""#874 — one published name per path argument, compact JSON, and three more ``max_rows``.

An existing client sees none of it: the older names do what they did, and the JSON on the
wire is the same value.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from silkrein.server import (
    assessment,
    mcp_app,
    path_names,
    result_detail,
    server,
    undeclared_args,
    wire_boundary,
)
from silkrein.server.command import arguments, verdict

BOARD = next((Path(__file__).resolve().parents[2] / "evals" / "fixtures" / "planted_defects"
              / "buck_5v_2a" / "project").glob("*.kicad_pcb"))
TOOLS = {t.name: t for t in server.mcp._tool_manager.list_tools()}
PAIRS = [(tool, old, new) for tool, names in path_names.RENAMED.items()
         for old, new in names.items()]
_VALUE = {"string": "x", "integer": 1, "number": 1.0, "array": [], "object": {}, "boolean": True}


def _wire(tool: str, args: dict, app=server.mcp):
    async def go():
        async with create_connected_server_and_client_session(app._mcp_server) as s:
            return await s.call_tool(tool, args)
    got = asyncio.run(go())
    return got, json.loads(got.content[0].text)


def _least(tool: str) -> dict:
    """A value for every required argument, by its published name."""
    schema = TOOLS[tool].parameters
    return {k: _VALUE[next(iter(arguments.types(schema["properties"][k]) - {"null"}))]
            for k in schema.get("required", [])}


# --- names ----------------------------------------------------------------------------

@pytest.mark.parametrize(("tool", "old", "new"), PAIRS)
def test_both_names_reach_the_function_alike_and_only_the_new_one_is_shown(
        tool, old, new, monkeypatch):
    t = TOOLS[tool]
    assert new in t.parameters["properties"] and old not in t.parameters["properties"]
    assert old not in t.parameters.get("required", [])
    assert f"``{old}``" not in t.description
    seen = []

    async def body(**kwargs):
        seen.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(t, "fn", body)
    rest = {k: v for k, v in _least(tool).items() if k != new}
    for name in (old, new):
        asyncio.run(t.run({**rest, name: "/some/where"}))
    asyncio.run(t.run({**rest, old: "/some/where", new: "/some/where"}))
    assert seen[0][old] == "/some/where" and new not in seen[0]
    assert seen[0] == seen[1] == seen[2]


def test_every_renamed_tool_and_no_leftover_name():
    assert set(path_names.RENAMED) <= set(TOOLS)
    shown = {n for t in TOOLS.values() for n in t.parameters["properties"]}
    assert not shown & {"pcb", "pcb_in", "pcb_out", "routed_pcb", "baseline_routed_pcb",
                        "project", "directory"}


def test_old_and_new_name_give_the_same_result_on_the_wire():
    for tool in ("dft_coverage", "component_heights"):
        old, new = _wire(tool, {"pcb": str(BOARD)}), _wire(tool, {"pcb_path": str(BOARD)})
        assert old[1] == new[1] and old[0].isError is False
        assert old[0].content[0].text == new[0].content[0].text


def test_two_values_for_one_argument_are_refused_and_nothing_runs(monkeypatch):
    t = TOOLS["dft_coverage"]

    async def body(**_kwargs):
        pytest.fail("the tool ran")

    monkeypatch.setattr(t, "fn", body)
    got, said = _wire("dft_coverage", {"pcb": "a", "pcb_path": "b"})
    assert got.isError is True
    assert said["ok"] is False and said["error_type"] == "input"
    assert said["error"] == undeclared_args.TWICE
    assert said["given_twice"] == {"pcb": "pcb_path"} and "Nothing was run" in said["reason"]


@pytest.mark.parametrize(("args", "offered"), [
    ({"pcb_pth": "x"}, "pcb_path"), ({"pcbb": "x"}, "pcb_path"),
    ({"pcb": "x", "test_methd": "y"}, "test_method")])
def test_a_mistyped_name_is_offered_the_published_one(args, offered):
    said = _wire("dft_coverage", args)[1]
    [near] = said["did_you_mean"].values()
    assert near[0] == offered and "pcb" not in near
    assert "pcb" not in said["declared"] and "pcb_path" in said["declared"]


def test_a_refusal_names_the_argument_as_the_call_did(tmp_path):
    cut = tmp_path / "cut.kicad_pcb"
    cut.write_text("garbage")
    for name in ("pcb", "pcb_path"):
        assert _wire("dft_coverage", {name: str(cut)})[1]["argument"] == name
        assert name in _wire("dft_coverage", {name: 5})[1]["invalid"]
    assert _wire("dft_coverage", {})[1]["missing"] == ["pcb_path"]


@pytest.mark.parametrize(("tool", "name"), [
    ("dft_coverage", "pcb"), ("dft_coverage", "pcb_path"),
    ("inspect_gerbers", "directory"), ("inspect_gerbers", "gerber_dir")])
def test_the_workspace_root_holds_under_both_names(tool, name, tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(tmp_path))
    said = _wire(tool, {name: "/etc/passwd"})[1]
    assert said["ok"] is False and "KICAD_MCP_WORKSPACE_ROOT" in said["reason"]


def test_the_command_line_takes_both_names():
    schema, older = TOOLS["dft_coverage"].parameters, path_names.of("dft_coverage")
    want = {"pcb_path": "b.kicad_pcb"}
    for words in (["b.kicad_pcb"], ["--pcb", "b.kicad_pcb"], ["--pcb-path=b.kicad_pcb"],
                  ["--pcb", "b.kicad_pcb", "--pcb_path", "b.kicad_pcb"]):
        assert arguments.parse(words, schema, older) == want, words
    with pytest.raises(arguments.UsageError, match="are one argument"):
        arguments.parse(["--pcb", "a", "--pcb-path", "b"], schema, older)
    with pytest.raises(arguments.UsageError, match="Closest: --pcb_path"):
        arguments.parse(["--pcbb", "a"], schema, older)


def test_a_check_run_again_under_the_new_name_supersedes_the_old_record(tmp_path):
    trace = str(tmp_path / "t.trace.json")
    server.trace_requirements(trace, requirements=[
        {"id": "R-1", "text": "Every net can be probed", "verification_method": "test"}])
    for name, ok in (("pcb", False), ("pcb_path", True)):
        server.record_trace_check(
            trace, tool="dft_coverage", result={"ok": True, "all_covered": ok},
            verdict_field="all_covered", requirement_ids=["R-1"],
            parameters={name: str(BOARD)})
    [row] = server.report_requirements_trace(trace)["requirements"]
    assert row["status"] == "verified", row


# --- compact JSON -----------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    m = FastMCP("compact-874")
    mcp_app._install_structured_errors(m)
    value = {"ok": True, "Ω": 1e-05, "big": 2**60, "none": None,
             "deep": [{"a": 0.1}, "x\ny", "two  spaces, \"quoted\" \\"], "e": {}}

    @m.tool()
    def one() -> dict:
        return value

    @m.tool()
    def text() -> str:
        return '{\n  "kept": "as it is"\n}'

    @m.tool()
    def rows() -> list[dict]:
        return [value, value]

    @m.tool()
    def words() -> list[str]:
        return ["a b", "{ }"]

    wire_boundary.install(m)
    return m, value


def test_the_wire_carries_the_same_value_without_whitespace(app):
    m, value = app
    for tool, args, blocks in (("one", {}, [value]), ("rows", {}, [value, value])):
        got, _ = _wire(tool, args, m)
        indented = asyncio.run(m._tool_manager.get_tool(tool).run({}, convert_result=True))
        before = [c.text for c in (indented[0] if isinstance(indented, tuple) else indented)]
        texts = [c.text for c in got.content]
        assert [json.loads(t) for t in texts] == [json.loads(t) for t in before] == blocks
        assert all("\n" not in t and len(t) < len(b)
                   for t, b in zip(texts, before, strict=True))


def test_a_result_that_is_text_is_sent_as_it_is(app):
    m, _ = app

    async def go():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            return await s.call_tool("text", {}), await s.call_tool("words", {})
    text, words = asyncio.run(go())
    assert text.content[0].text == '{\n  "kept": "as it is"\n}'
    assert [c.text for c in words.content] == ["a b", "{ }"]
    assert words.structuredContent == {"result": ["a b", "{ }"]}


# --- max_rows ---------------------------------------------------------------------------

_VIA = {"at_mm": [1, 2], "within_budget": False}
_FULL = {
    "check_via_ampacity_tool": (result_detail.summarize_via_ampacity, {
        "ok": True, "all_within_budget": False, "not_checked": [],
        "nets": [{"net": n, "via_count": 9, "vias": [_VIA] * 9, "hot_vias": [_VIA] * 9,
                  "unchecked_vias": [], "worst": _VIA, "all_within_budget": False}
                 for n in ("GND", "VIN")]}),
    "dft_coverage": (result_detail.summarize_dft_coverage, {
        "ok": True, "counts": {"nets": 9, "uncovered": 5, "skipped": 6},
        "covered": list("abcd"), "uncovered": list("efghi"), "must_cover_uncovered": ["i"],
        "skipped": [{"net": str(i)} for i in range(6)],
        "violations": [{"rule": "pitch"}] * 5, "warnings": [{"rule": "w"}] * 5,
        "nets": [{"net": c, "covered": c < "e", "access": [{}] * 7, "rejected": []}
                 for c in "abcdefghi"]}),
    "score_schematic": (result_detail.summarize_score, {
        "ok": True, "items_scored": 40, "lex": [0, 5, 1, 0],
        "summary": {"lethal": 0, "hard": 5, "soft": 1, "cosmetic": 0, "total": 6},
        "violations": {"lethal": [], "hard": [{"kind": "k"}] * 5, "soft": [{"kind": "s"}],
                       "cosmetic": []}}),
}


@pytest.mark.parametrize("tool", _FULL)
def test_a_cut_result_says_what_is_missing_and_keeps_its_verdict(tool):
    cut_down, full = _FULL[tool]
    kept = copy.deepcopy(full)
    assert cut_down(full, 0) is full                        # the default: today's result
    cut = cut_down(full, 2)
    assert full == kept and cut["truncated"]
    assert {p: n - 2 for p, n in cut["truncated"].items()} == cut["rows_left_out"]
    assert verdict.judge(tool, cut) == verdict.judge(tool, full)
    key = assessment.KEY
    assert assessment.attach(tool, dict(cut))[key] == assessment.attach(tool, dict(full))[key]
    whole = cut_down(full, 99)
    assert whole["truncated"] == whole["rows_left_out"] == {}
    refused = {"ok": False, "reason": "no such file"}
    assert cut_down(refused, 2) is refused


def test_dft_coverage_shows_the_uncovered_nets_first_and_never_cuts_a_finding():
    cut = result_detail.summarize_dft_coverage(_FULL["dft_coverage"][1], 2)
    assert [n["net"] for n in cut["nets"]] == ["e", "f"]
    assert len(cut["violations"]) == len(cut["warnings"]) == len(cut["uncovered"]) == 5


@pytest.mark.parametrize("tool", _FULL)
def test_the_knob_is_published_with_todays_default(tool):
    knob = TOOLS[tool].parameters["properties"][result_detail.KNOB]
    assert knob == {"type": "integer", "default": 0}
    assert "rows_left_out" in TOOLS[tool].description
