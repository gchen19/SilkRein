"""#656 — an argument the tool does not declare is refused, not dropped.

FastMCP's argument models ignore extra keys, so a made-up dial or a misspelled
optional argument used to run the tool on its defaults and return ``ok: true``.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from silkrein.server import call_log, mcp_app, server

ALL_TOOLS = server.mcp._tool_manager.list_tools()


def _call(app, name: str, args: dict) -> dict:
    got = asyncio.run(app.call_tool(name, args))
    blocks = got[0] if isinstance(got, tuple) else got
    return json.loads(blocks[0].text)


@pytest.fixture
def app():
    """A server with the product's boundary and two tools that say if they ran."""
    m = FastMCP("undeclared-656")
    mcp_app._install_structured_errors(m)
    ran: list = []

    @m.tool()
    def route(pcb_path: str, timeout_s: float = 60.0, json: str = "") -> dict:
        ran.append((pcb_path, timeout_s, json))
        return {"ok": True, "timeout_s": timeout_s}

    @m.tool()
    async def version() -> str:
        ran.append("version")
        return "1"

    return m, ran


def test_every_registered_tool_refuses_by_schema_and_by_call():
    """Over the whole registry: nothing runs, whatever the tool."""
    assert len(ALL_TOOLS) > 200
    for tool in ALL_TOOLS:
        assert tool.parameters.get("additionalProperties") is False, tool.name
        try:
            got = _call(server.mcp, tool.name, {"no_such_argument_656": 1})
        except ToolError as exc:              # a tool that does not return a dict
            got = json.loads(str(exc).split(": ", 1)[1])
        assert (got["ok"], got["error"]) == (False, "undeclared_argument"), tool.name
        assert got["undeclared"] == ["no_such_argument_656"]


def test_the_wire_schema_says_so():
    listed = asyncio.run(server.mcp.list_tools())
    assert all(t.inputSchema["additionalProperties"] is False for t in listed)


def test_a_made_up_dial_is_named_and_the_real_ones_are_listed():
    got = _call(server.mcp, "autoroute", {"pcb_path": "/nowhere.kicad_pcb", "via_cost": 120})
    assert got["error_type"] == "input" and "'via_cost'" in got["reason"]
    assert "engine" in got["declared"] and "did_you_mean" not in got


def test_a_misspelled_argument_gets_the_right_name(app):
    m, ran = app
    got = _call(m, "route", {"pcb_path": "a", "timeout_sec": 5})
    assert got["did_you_mean"] == {"timeout_sec": ["timeout_s"]}
    assert got["declared"] == ["pcb_path", "timeout_s", "json"]
    assert ran == []


def test_a_wrong_neighbour_does_not_hide_the_right_name():
    """``pcb`` is closer to ``out_pcb`` than to ``pcb_path``, the one it means."""
    got = _call(server.mcp, "autoroute", {"pcb": "/n.kicad_pcb"})
    assert "pcb_path" in got["declared"]
    got = _call(server.mcp, "autoroute", {"pcb": "/n.kicad_pcb", "out_pcb": "/o.kicad_pcb"})
    assert "did_you_mean" not in got          # out_pcb is already in the call


def test_declared_arguments_still_run(app):
    """``json`` is a name pydantic keeps for itself, so FastMCP stores it under an
    alias: the check must go by the name the client sends."""
    m, ran = app
    assert _call(m, "route", {"pcb_path": "a", "timeout_s": 5, "json": "{}"})["ok"] is True
    assert ran == [("a", 5.0, "{}")]


def test_a_tool_that_returns_text_still_delivers_the_refusal(app):
    m, ran = app
    with pytest.raises(ToolError, match="undeclared_argument"):
        asyncio.run(m.call_tool("version", {"x": 1}))
    assert ran == []


def test_the_refusal_is_in_the_audit_log_without_values(app, tmp_path):
    log = tmp_path / "calls.jsonl"
    call_log.configure(log)
    try:
        _call(app[0], "route", {"pcb_path": "a", "secret_dial": "do-not-log-me"})
    finally:
        call_log.configure("")
    (rec,) = call_log.read_log(log)
    assert (rec["tool"], rec["ok"], rec["error"]) == ("route", False, "UndeclaredArgumentError")
    assert rec["arg_types"] == {"pcb_path": "str", "secret_dial": "str"}
    assert "do-not-log-me" not in log.read_text()
