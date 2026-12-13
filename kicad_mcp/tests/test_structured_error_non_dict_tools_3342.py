"""SR-3342 — a structured tool error reaches the caller from a tool that does not
return a dict.

The boundary wrapper turns an exception in a tool body into the structured
error dict and returns it as the tool's result. FastMCP validates a result
against the tool's declared return type, and three registered tools declare
one that is not a dict (``kicad_version`` → ``str``, ``bom_variants_supported``
→ ``list[str]``, ``router_backends`` → ``list[dict]``). For those the caller
got a ``ToolError`` about the *output schema*, with the reason cut short inside
a pydantic repr. The wrapper now raises the dict as a tool error whose text is
the whole dict as JSON.

Everything here goes through the protocol path — ``mcp.call_tool`` and an
in-memory client session. ``mcp._tool_manager.call_tool``, which most of the
suite uses, skips the output conversion and never saw the failure.

The real-server cases run in a fresh interpreter with kicad-cli hidden INSIDE
it (as in ``test_server_imports_without_kicad_cli_3332.py``), so they mean the
same on a box with KiCad installed as on one without.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session
from silkroute.server import mcp_app

from kicad_mcp import server

PKG_DIR = str(Path(__file__).resolve().parents[1])
NON_DICT_TOOLS = ("kicad_version", "bom_variants_supported", "router_backends")

_PROBE = """
import asyncio, json, shutil
import kicad_mcp  # puts this checkout's packages on sys.path
from silkroute.core import cli as _cli_mod

_real_which = shutil.which
shutil.which = lambda cmd, *a, **k: (
    None if "kicad-cli" in str(cmd) else _real_which(cmd, *a, **k))
_cli_mod._POSIX_FALLBACK_PATHS = ()
_cli_mod._windows_fallback_paths = lambda: []

from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session
from kicad_mcp import server
from silkroute.fab import manufacturing
from silkroute.server.tools import routing

NAMES = ("kicad_version", "bom_variants_supported", "router_backends")


async def _session_calls(names):
    out = {}
    async with create_connected_server_and_client_session(
            server.mcp._mcp_server) as s:
        for name in names:
            r = await s.call_tool(name, {})
            out[name] = {"isError": bool(r.isError),
                         "text": [c.text for c in r.content],
                         "structured": r.structuredContent}
    return out


def _direct(name):
    try:
        return {"returned": repr(asyncio.run(server.mcp.call_tool(name, {})))}
    except ToolError as exc:
        return {"tool_error": str(exc)}


out = {"ok_session": asyncio.run(_session_calls(NAMES[1:]))}


def _boom(*_a, **_k):
    raise RuntimeError("backend table unreadable")


manufacturing.bom_variants_supported = _boom
routing._list_router_backends = _boom
out["session"] = asyncio.run(_session_calls(NAMES))
out["direct"] = {name: _direct(name) for name in NAMES}
print("PROBE_JSON=" + json.dumps(out, default=str))
"""


def _payload(text: str) -> dict:
    """The structured error out of a tool-error text: the JSON object after
    FastMCP's ``Error executing tool <name>: `` prefix."""
    return json.loads(text[text.index("{"):])


@pytest.fixture(scope="module")
def probe() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "KICAD_BIN"}
    env["PYTHONPATH"] = PKG_DIR + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True,
                          text=True, env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("PROBE_JSON="))
    return json.loads(line[len("PROBE_JSON="):])


def test_kicad_version_names_the_missing_kicad_cli_through_a_client_session(probe):
    r = probe["session"]["kicad_version"]
    assert r["isError"] is True
    assert len(r["text"]) == 1 and "validation error" not in r["text"][0]
    p = _payload(r["text"][0])
    assert p["ok"] is False
    assert p["error"] == "kicad_cli_not_found"
    assert p["error_type"] == "environment"
    assert p["missing"] == "kicad-cli"
    assert "kicad-cli not found" in p["reason"] and "KICAD_BIN" in p["reason"]


def test_kicad_version_names_the_missing_kicad_cli_through_mcp_call_tool(probe):
    r = probe["direct"]["kicad_version"]
    assert "tool_error" in r, r
    assert r["tool_error"].startswith("Error executing tool kicad_version: {")
    assert "validation error" not in r["tool_error"]
    assert _payload(r["tool_error"])["error"] == "kicad_cli_not_found"


@pytest.mark.parametrize("name", ["bom_variants_supported", "router_backends"])
def test_a_list_tool_that_raises_delivers_the_whole_reason(probe, name):
    for text in (probe["session"][name]["text"][0],
                 probe["direct"][name]["tool_error"]):
        assert "validation error" not in text
        p = _payload(text)
        assert p["ok"] is False
        assert p["error_type"] == "internal"
        assert p["error"] == "RuntimeError"
        assert p["reason"] == "backend table unreadable"
    assert probe["session"][name]["isError"] is True


def test_a_list_tool_that_succeeds_answers_as_before(probe):
    """No error, no change: the declared ``{"result": [...]}`` output."""
    from kicad_mcp.manufacturing import bom_variants_supported

    bom = probe["ok_session"]["bom_variants_supported"]
    assert bom["isError"] is False
    assert bom["structured"] == {"result": bom_variants_supported()}
    backends = probe["ok_session"]["router_backends"]
    assert backends["isError"] is False
    names = {b["name"] for b in backends["structured"]["result"]}
    assert "freerouting" in names


def test_every_registered_tool_with_an_output_schema_is_covered():
    """The fix asks the tool, not a list: whatever declares an output schema
    the error dict does not fit raises it as a tool error. This names the
    tools that take that path today — a new one joins without a code change,
    and this set is then the only thing to update."""
    exc = ValueError("x")
    result = mcp_app._tool_error_result(exc)
    raising = set()
    for tool in server.mcp._tool_manager.list_tools():
        try:
            assert mcp_app._deliver(server.mcp, tool.name, dict(result), exc)["ok"] is False
        except mcp_app.StructuredToolError as err:
            assert err.result["reason"] == "x" and err.__cause__ is exc
            raising.add(tool.name)
        # Either way the protocol conversion would now succeed or never run.
        if tool.name not in raising:
            tool.fn_metadata.convert_result(dict(result))
    assert raising == set(NON_DICT_TOOLS)
    with_schema = {t.name for t in server.mcp._tool_manager.list_tools()
                   if t.fn_metadata.output_schema is not None}
    assert with_schema == raising


# --- the wrapper itself, on a fresh FastMCP, for return types the real
# --- surface does not have yet ---------------------------------------------

def _toy() -> FastMCP:
    m = FastMCP("i3342")
    server._install_structured_errors(m)

    @m.tool()
    def as_str(fail: bool = True) -> str:
        if fail:
            raise ValueError("bad " + str(Path.home() / "secret.kicad_pcb"))
        return "fine"

    @m.tool()
    def as_int(fail: bool = True) -> int:
        if fail:
            raise KeyError("nope")
        return 7

    @m.tool()
    def as_typed_dict(fail: bool = True) -> dict[str, int]:
        if fail:
            raise RuntimeError("typed")
        return {"n": 1}

    @m.tool(name="renamed")
    def as_list(fail: bool = True) -> list[str]:
        if fail:
            raise RuntimeError("listed")
        return ["a"]

    @m.tool()
    def as_dict(fail: bool = True) -> dict:
        if fail:
            raise ValueError("plain")
        return {"ok": True}

    @m.tool()
    async def as_async_str(fail: bool = True) -> str:
        if fail:
            raise ValueError("async")
        return "fine"

    return m


@pytest.mark.parametrize("name, error, error_type, reason", [
    ("as_str", "ValueError", "input", "bad ~/secret.kicad_pcb"),
    ("as_int", "KeyError", "input", "'nope'"),
    ("as_typed_dict", "RuntimeError", "internal", "typed"),
    ("renamed", "RuntimeError", "internal", "listed"),
    ("as_async_str", "ValueError", "input", "async"),
])
def test_a_non_dict_tool_raises_its_structured_error(name, error, error_type, reason):
    m = _toy()
    with pytest.raises(ToolError) as info:
        asyncio.run(m.call_tool(name, {}))
    text = str(info.value)
    assert text.startswith(f"Error executing tool {name}: {{")
    assert str(Path.home()) not in text
    assert _payload(text) == {"ok": False, "error_type": error_type,
                              "error": error, "reason": reason}

    async def over_the_wire():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            return await s.call_tool(name, {})

    r = asyncio.run(over_the_wire())
    assert r.isError is True and r.structuredContent is None
    assert _payload(r.content[0].text)["reason"] == reason


def test_a_dict_tool_still_returns_its_structured_error_as_the_result():
    m = _toy()
    content = asyncio.run(m.call_tool("as_dict", {}))
    assert json.loads(content[0].text) == {
        "ok": False, "error_type": "input", "error": "ValueError", "reason": "plain"}


@pytest.mark.parametrize("name, structured", [
    ("as_str", {"result": "fine"}),
    ("as_int", {"result": 7}),
    ("as_typed_dict", {"n": 1}),
    ("renamed", {"result": ["a"]}),
    ("as_async_str", {"result": "fine"}),
])
def test_a_non_dict_tool_that_succeeds_is_untouched(name, structured):
    m = _toy()
    _content, got = asyncio.run(m.call_tool(name, {"fail": False}))
    assert got == structured
