"""MCP seam for the chip-antenna catalog (SR-1100).

A library knob is not a feature until a tool forwards it (CLAUDE.md, "check
the MCP seam"). Three places have to agree for ``find_antennas`` to exist on
the surface — ``tools/parts.py`` (registration), ``server.py`` (re-export the
test suite and direct callers import), ``evals/tool_groups.json`` (the
hand-maintained coverage map whose partition guard fails on an unclassified
tool) — and this file pins each one, driving the registered tool's ``.fn``
in-process rather than trusting the re-export alone.
"""
from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path

import kicad_mcp.server as srv
from kicad_mcp.mcp_app import mcp


def _registered_tool(name: str):
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    assert name in tools, sorted(tools)[:5]
    return tools[name]


def _call(fn, **kwargs):
    """Drive the REGISTERED callable. ``mcp_app._install_structured_errors``
    wraps every tool body in an ``async`` wrapper (the structured-error /
    offload boundary the agent actually hits), so ``.fn`` returns a coroutine."""
    out = fn(**kwargs)
    return asyncio.run(out) if inspect.isawaitable(out) else out


def test_find_antennas_is_registered_and_fn_runs_in_process():
    tool = _registered_tool("find_antennas")
    r = _call(tool.fn, band="2.4GHz", antenna_type="ceramic", max_clearance_area_mm2=30.0)
    assert r["ok"] and r["count"] >= 2
    assert all(m["clearance_area_mm2"] <= 30.0 for m in r["matches"])
    assert r["provenance"]


def test_find_antennas_server_reexport_delegates():
    r = srv.find_antennas(band="gnss")
    assert r["ok"] and [m["id"] for m in r["matches"]] == ["johanson-1575at43a0040001e"]
    assert r["matches"][0]["datasheet"]["url"].startswith("https://")


def test_find_antennas_mpn_alias_through_the_tool():
    r = srv.find_antennas(mpn="AH316M245001-T")
    assert r["count"] == 1 and r["matches"][0]["mpn"] == "TSA5NA2K2G45NS001T"


def test_find_antennas_bad_type_is_a_structured_error_not_an_exception():
    r = srv.find_antennas(antenna_type="patch")
    assert r["ok"] is False and "antenna_type" in r["error"]


def test_find_antennas_forwards_every_parameter():
    """The tool signature and the library signature must not drift: every
    keyword the library accepts (bar the test-only ``catalog_path``) is
    exposed, and nothing extra is."""
    from kicad_mcp.footprints.antenna_catalog import find_antennas as lib
    lib_params = set(inspect.signature(lib).parameters) - {"catalog_path"}
    tool_params = set(inspect.signature(_registered_tool("find_antennas").fn).parameters)
    assert tool_params == lib_params


def test_find_antennas_is_grouped_for_eval_coverage():
    root = Path(__file__).resolve().parents[2]
    groups = json.loads((root / "evals/tool_groups.json").read_text())["groups"]
    assert "find_antennas" in groups["sourcing"]["tools"]
    assert sum(t == "find_antennas" for g in groups.values() for t in g["tools"]) == 1
