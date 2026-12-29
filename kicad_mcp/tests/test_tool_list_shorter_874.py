"""#874 — what an agent pays for the tool list before it has asked anything.

A description opens with what the tool does, in one short sentence that starts with a
verb, and carries no tracker or phase label. The schemas carry no generated titles.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from mcp.server.fastmcp import FastMCP
from silkrein.server.tool_descriptions import drop_schema_titles

from kicad_mcp import server
from tests.test_docstring_ratchet_ledger import ratchet


@pytest.fixture(scope="module")
def tools():
    return {t.name: t for t in asyncio.run(server.mcp.list_tools())}


def test_every_description_opens_with_what_the_tool_does(tools):
    problems = ratchet.check_openings({n: t.description or "" for n, t in tools.items()})
    assert problems == [], "\n".join(problems)


@pytest.mark.parametrize(("desc", "said"), [
    # openings of this server before #874
    ("SR-2633 — eye diagram of a point-to-point net.", "opens with 'SR-2633'"),
    ("Phase 7b — via ampacity check.", "opens with 'Phase'"),
    ("Is this placement LEGAL, and exactly where is it not?", "opens with 'Is'"),
    ("Check a board " + "very " * 25 + "well.", "over 120"),
    ("Check a board (SR-1892).", "label 'SR-1892'"),
    ("Check a board.\n\n``coverage`` (#612) says how much.", "label '#612'"),
    ("Check a board.\n\nPairs with Phase 12d output.", "label 'Phase 12d'"),
])
def test_an_opening_an_agent_cannot_use_is_named(desc, said):
    problems = ratchet.check_openings({"t": desc})
    assert any(said in p for p in problems), problems


@pytest.mark.parametrize("desc", [
    "Check a board: is it legal? " + "x" * 300,
    "Check a value, e.g. 5 V, against its limit.\n\nLonger text.",
    "Report a board.\n\nColour ``#ff0000``, pin ``#1a``, glyph ``#PWR_0_GND``.",
])
def test_a_good_opening_passes(desc):
    assert ratchet.check_openings({"t": desc}) == []


def _titles(schema):
    if isinstance(schema, list):
        return [t for s in schema for t in _titles(s)]
    if not isinstance(schema, dict):
        return []
    found = [schema["title"]] if isinstance(schema.get("title"), str) else []
    for key, value in schema.items():
        subs = value.values() if key in ("properties", "$defs") else [value]
        found += [t for sub in subs for t in _titles(sub)]
    return found


def test_no_input_schema_carries_a_generated_title(tools):
    assert {n: _titles(t.inputSchema) for n, t in tools.items() if _titles(t.inputSchema)} == {}


def test_an_argument_called_title_stays_and_calls_are_still_checked():
    app = FastMCP("t")

    @app.tool()
    def note(title: str, options: dict | None = None, size_mm: float = 1.5) -> str:
        """Write a note."""
        return f"{title} {size_mm}"

    [before] = asyncio.run(app.list_tools())
    assert "Size Mm" in json.dumps(before.inputSchema)
    assert drop_schema_titles(app) == 1
    [after] = asyncio.run(app.list_tools())
    assert after.inputSchema["properties"]["title"] == {"type": "string"}
    assert after.inputSchema["properties"]["size_mm"] == {"default": 1.5, "type": "number"}
    assert after.inputSchema["required"] == ["title"]
    assert _titles(after.inputSchema) == []
    assert drop_schema_titles(app) == 0

    assert "hello 1.5" in str(asyncio.run(app.call_tool("note", {"title": "hello"})))
    with pytest.raises(Exception, match="title"):
        asyncio.run(app.call_tool("note", {"size_mm": 2}))
