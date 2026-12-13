"""SR-3332 — the MCP server imports, lists its tools and answers without kicad-cli.

``mcp_app`` built its process-wide ``KiCadCli`` at import, and ``KiCadCli()``
looks the binary up in its constructor, so on a machine with no KiCad
``from kicad_mcp import server`` raised ``FileNotFoundError`` — every tool
gone, including the ones that never run kicad-cli. The lookup now happens on
first use, inside the tool call that needs it.

Each case runs the server in a fresh interpreter, because the thing under test
is what happens at import. kicad-cli is hidden INSIDE that interpreter (the
three places ``find_kicad_cli`` looks: ``$KICAD_BIN``, ``PATH``, the
conventional install paths), so the test means the same on a CI box whose
kicad-cli sits in ``/usr/bin`` as on one with none.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PKG_DIR = str(Path(__file__).resolve().parents[1])

_HIDE = """
import shutil
import kicad_mcp  # puts this checkout's packages on sys.path
from silkroute.core import cli as _cli_mod

_real_which = shutil.which
shutil.which = lambda cmd, *a, **k: (
    None if "kicad-cli" in str(cmd) else _real_which(cmd, *a, **k))
_cli_mod._POSIX_FALLBACK_PATHS = ()
_cli_mod._windows_fallback_paths = lambda: []
"""

_PROBE = """
import asyncio, json, sys
{hide}
from kicad_mcp import server

def _tool(t):
    return {{"name": t.name, "description": t.description,
            "inputSchema": t.inputSchema,
            "outputSchema": getattr(t, "outputSchema", None)}}

out = {{"tools": sorted((_tool(t) for t in asyncio.run(server.mcp.list_tools())),
                       key=lambda d: d["name"])}}
call = server.mcp._tool_manager.call_tool
for name, args in json.loads(sys.argv[1]):
    out[name] = asyncio.run(call(name, args))
print("PROBE_JSON=" + json.dumps(out, default=str))
"""


def _probe(calls: list, *, hide: bool) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "KICAD_BIN" or not hide}
    env["PYTHONPATH"] = PKG_DIR + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE.format(hide=_HIDE if hide else ""),
         json.dumps(calls)],
        capture_output=True, text=True, env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("PROBE_JSON="))
    return json.loads(line[len("PROBE_JSON="):])


@pytest.fixture(scope="module")
def hidden(tmp_path_factory) -> dict:
    board = tmp_path_factory.mktemp("i3332") / "b.kicad_pcb"
    board.write_text("(kicad_pcb (version 20241229) (generator \"t\"))\n")
    return _probe([
        ["server_info", {}],
        ["list_fab_profiles", {}],
        ["export_board_layers_pdf", {"pcb_path": str(board)}],
    ], hide=True)


def test_the_server_imports_and_lists_its_tools_without_kicad_cli(hidden):
    names = {t["name"] for t in hidden["tools"]}
    assert {"verify", "build_project", "kicad_version", "server_info"} <= names
    assert len(names) > 100


def test_a_tool_that_needs_no_kicad_cli_still_answers(hidden):
    assert hidden["list_fab_profiles"].get("ok") is not False
    assert "error" not in hidden["list_fab_profiles"]


def test_a_tool_that_needs_kicad_cli_names_what_is_missing(hidden):
    r = hidden["export_board_layers_pdf"]
    assert r["ok"] is False
    assert r["error"] == "kicad_cli_not_found"
    assert r["error_type"] == "environment"
    assert r["missing"] == "kicad-cli"
    assert "kicad-cli not found" in r["reason"] and "KICAD_BIN" in r["reason"]


def test_server_info_reports_the_missing_kicad_cli_instead_of_failing(hidden):
    r = hidden["server_info"]
    assert r["kicad_cli"] is None
    assert "kicad-cli not found" in r["kicad_cli_error"]
    assert "tool_profile" in r and "release" in r


def test_the_tool_list_does_not_depend_on_kicad_cli(hidden):
    """Names, descriptions and schemas are the same with and without it — a
    client sees one surface, and learns what is missing at the call."""
    plain = _probe([], hide=False)
    assert [t["name"] for t in plain["tools"]] == [t["name"] for t in hidden["tools"]]
    assert plain["tools"] == hidden["tools"]


def test_the_lazy_cli_resolves_once_and_retries_a_miss(monkeypatch):
    from kicad_mcp import cli

    seen = []

    def fake():
        seen.append(1)
        if len(seen) == 1:
            raise cli.KiCadCliNotFoundError
        return "/opt/somewhere/kicad-cli"

    monkeypatch.setattr(cli, "find_kicad_cli", fake)
    lazy = cli.LazyKiCadCli()
    assert seen == []                       # nothing looked up at construction
    with pytest.raises(FileNotFoundError):  # the old except clauses still catch it
        _ = lazy.binary
    assert lazy.binary == "/opt/somewhere/kicad-cli"   # a miss is not cached
    assert lazy.binary == "/opt/somewhere/kicad-cli" and len(seen) == 2  # a hit is
    assert isinstance(lazy, cli.KiCadCli)
    assert cli.LazyKiCadCli("/x/kicad-cli").binary == "/x/kicad-cli"
