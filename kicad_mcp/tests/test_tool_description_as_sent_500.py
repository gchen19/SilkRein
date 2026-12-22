"""#500 — the docstring budget is measured on the text the client receives.

Python 3.13 strips a docstring's common indentation at compile time; 3.11 / 3.12
do not, and FastMCP sends what it finds. The ratchet used to measure a text
with every line's indentation stripped, so it passed tools at 2,000 characters
that a 3.12 client received at 2,100 and cut (hosted CI runs 3.12).

Now the server registers ``as_sent(docstring)`` on every Python and the ratchet
measures the registered text as it is. These tests pin both halves, and read
each tool's RAW docstring from its source with ``ast`` (``clean=False``), which
is what a 3.12 interpreter compiles, so they hold on 3.13 boxes too.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import sys
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP
from silkroute.server.tool_descriptions import as_sent, dedent_registered

_SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "docstring_ratchet.py"
_spec = importlib.util.spec_from_file_location("docstring_ratchet", _SCRIPT)
ratchet = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("docstring_ratchet", ratchet)
_spec.loader.exec_module(ratchet)

B = ratchet.BUDGET

#: Tools whose docstring is extended at import (a shared contract appended), so
#: the source docstring alone is not their description.
APPENDED = {"move_symbol", "rotate_symbol", "mirror_symbol"}


@pytest.fixture(scope="module")
def registered():
    from kicad_mcp import server
    return {t.name: t for t in server.mcp._tool_manager.list_tools()}


def _raw_docstring(fn) -> str | None:
    """``fn``'s docstring exactly as written in its source: what Python 3.12
    compiles, whichever Python runs this test."""
    fn = inspect.unwrap(fn)
    src = Path(inspect.getsourcefile(fn)).read_text(encoding="utf-8")
    line = fn.__code__.co_firstlineno
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == fn.__name__
                and min([node.lineno, *(d.lineno for d in node.decorator_list)])
                <= line <= node.body[0].lineno):
            return ast.get_docstring(node, clean=False)
    return None


def test_as_sent_is_the_same_text_for_an_indented_and_a_dedented_docstring():
    indented = "Head line.\n\n    Body, para one.\n\n    * a bullet\n      continued\n    "
    dedented = "Head line.\n\nBody, para one.\n\n* a bullet\n  continued\n"
    assert as_sent(indented) == as_sent(dedented) == (
        "Head line.\n\nBody, para one.\n\n* a bullet\n  continued")
    assert as_sent(as_sent(indented)) == as_sent(indented)
    assert as_sent(None) == as_sent("") == ""


def test_every_registered_description_is_as_sent(registered):
    bad = {n: len(t.description or "") for n, t in registered.items()
           if (t.description or "") != as_sent(t.description)}
    assert bad == {}, bad


def test_a_tool_is_sent_its_source_docstring_dedented_on_every_python(registered):
    """The registered text is ``as_sent`` of the raw (3.12) docstring, so a 3.12
    and a 3.13 client receive the same description and the ratchet's number."""
    mismatched, checked, indent_chars = [], 0, 0
    for name, tool in registered.items():
        raw = _raw_docstring(tool.fn)
        if raw is None or name in APPENDED:
            continue
        checked += 1
        indent_chars += len(raw) - len(as_sent(raw))
        if as_sent(raw) != tool.description:
            mismatched.append(name)
    assert mismatched == []
    assert checked >= 150, checked
    assert indent_chars > 10_000          # what 3.12 used to send on top


def test_the_appended_contract_is_dedented_with_its_body(registered):
    for name in APPENDED:
        desc = registered[name].description
        assert desc.count("**The delta**") == 1, name
        assert "\n    **The delta**" not in desc, name
        assert "\n**The delta**" in desc, name


def test_the_tools_that_failed_hosted_ci_are_measured_as_3_12_sends_them(registered):
    """``export_pin_map`` / ``spice_monte_carlo`` measured 2103 / 2112 on 3.12 while
    the ratchet passed them; the measure is now the 3.12 wire text."""
    for name in ("export_pin_map", "spice_monte_carlo", "triage_parts"):
        raw = _raw_docstring(registered[name].fn)
        assert len(raw) > len(as_sent(raw)), name       # 3.12 compiles it indented
        assert len(registered[name].description) == len(as_sent(raw)) <= B, name


def _ledger_ok(**over) -> dict[str, str]:
    descs = {name: "x" * n for name, n in ratchet.OVER_BUDGET.items()}
    for name, pos in ratchet.LATE_WARNING_DEBT.items():
        d = descs[name]
        descs[name] = d[:pos] + ratchet.WARNING + d[pos + 1:]
    descs.update(over)
    return descs


def test_a_tool_in_budget_cleaned_but_over_as_sent_fails_the_ratchet():
    # Relative indentation is sent: a nested list the old measure stripped.
    lines = ["Head.", "Items:"] + ["    " + "y" * 56] * 34
    desc = "\n".join(lines)
    assert desc == as_sent(desc)
    assert len("\n".join(ln.strip() for ln in lines)) <= B < len(desc)
    [p] = ratchet.check(_ledger_ok(nested=desc))
    assert p.startswith(f"nested: {len(desc)} chars exceeds the {B}-char budget")


def test_a_registered_description_that_still_carries_its_indentation_fails():
    # What 3.12 sent before the server dedented: in budget dedented, over as sent.
    body = "\n".join(["Head."] + ["    " + "z" * 60] * 31)
    assert len(as_sent(body)) <= B < len(body)
    problems = ratchet.check(_ledger_ok(indented=body))
    assert any(p.startswith("indented: registered description is not as_sent")
               for p in problems), problems
    assert any("exceeds the" in p for p in problems), problems


def test_dedent_registered_rewrites_an_indented_registration():
    app = FastMCP("t")

    def tool_a():
        """Head.

        Body line.
        """

    app.add_tool(tool_a, description="Head.\n\n        Body line.\n        ")
    assert dedent_registered(app) == 1
    [t] = asyncio.run(app.list_tools())
    assert t.description == "Head.\n\nBody line."
    assert dedent_registered(app) == 0
