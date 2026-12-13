"""SR-708 — the lever budget is REACHABLE from production, and the mode is REPORTED.

Slices 1-3 of SR-708 all landed: ``run_on_spec`` reports the size-gate skip
(``lever_selection``), the cost curve was measured (SR-801), and budgeted selection
shipped (``lever_budget_seconds``, PR SR-807). The issue stayed open because
``design/sch_gd_708_enrollment_2026-08-03.md`` declined enrollment over SR-816 (the
rank-1 orient candidate was priced like a plain pass) and SR-817 (the rescue ladder
was unmetered). Both are closed and merged.

What was still broken is the same defect class as SR-1009/SR-1010: the knob existed
and **no production caller could pass it**. ``grep -rn lever_budget_seconds`` hit
only ``sch_gd/selection.py`` and ``sch_gd/glue.py`` — not ``build_sch``, not
``build_project``, not the MCP tool — so a >30-part design got the unselected
default pass in practice no matter what the caller wanted, and nothing in
``build_project``'s result said the layout had never been swept.

This file locks both halves:

* **reachable** — ``lever_budget_seconds`` threads
  ``MCP build_project`` → ``project_builder.build_project`` → ``build_sch`` →
  ``_build_sch_via_sch_gd`` → ``run_on_spec``, and per sub-sheet through
  ``build_multi_sheet_project``;
* **reported** — every sch_gd build result carries ``lever_selection``
  (``{ran, reason, parts, max_parts, combo}``), the ``auto_lever_gate_report``
  verdict that slice 1 stamped on the ``RunResult`` and that stopped there.

The DEFAULT is ``None`` = no budget = the pre-SR-708 behaviour, and
``test_default_keeps_the_run_on_spec_call_bare`` is the byte-identity tripwire:
the default must reach ``run_on_spec`` as a BARE call, because a bare call is the
only shape that takes the unbudgeted combo memo.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import kicad_mcp.authoring.sch.gd_bridge as gd_bridge
import kicad_mcp.authoring.sch_gd.glue as glue
import kicad_mcp.authoring.sch_gd.selection as sel_mod
import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_writer import build_sch

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

# A genuinely small fixture: 5 parts, well under _AUTO_LEVER_MAX_PARTS, and one
# of the cheapest builds in the corpus. Everything here is a SEAM test, so the
# fixture only has to be representative, not large.
_SMALL = "opamp_inverter"


def _spec(name: str = _SMALL) -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


def _spy_run_on_spec(monkeypatch):
    """Record the kwargs every ``run_on_spec`` call receives, then delegate to the
    real one. ``gd_bridge`` imports it INSIDE the function, so patching the glue
    module attribute is what the production path actually resolves."""
    seen: list[dict] = []
    real = glue.run_on_spec

    def spy(spec, **kwargs):
        seen.append(dict(kwargs))
        return real(spec, **kwargs)

    monkeypatch.setattr(glue, "run_on_spec", spy)
    return seen


# --- the seam exists at all -------------------------------------------------

def test_every_production_seam_accepts_a_lever_budget():
    """The SR-708 gap in one assertion: before this change, ``lever_budget_seconds``
    existed ONLY inside sch_gd and none of these four callers could pass it."""
    from kicad_mcp.authoring.project_builder import build_project as lib_build_project
    from kicad_mcp.authoring.sch.hierarchy import build_multi_sheet_project

    for fn in (tools_authoring.build_project.fn
               if hasattr(tools_authoring.build_project, "fn")
               else tools_authoring.build_project,
               lib_build_project, build_sch, build_multi_sheet_project,
               gd_bridge._build_sch_via_sch_gd):
        params = inspect.signature(fn).parameters
        assert "lever_budget_seconds" in params, fn
        assert params["lever_budget_seconds"].default is None, (
            f"{fn}: the default must be None — a real number here would change "
            "the emit for every caller who never asked for a budget")


# --- the DEFAULT must stay byte-identical -----------------------------------

def test_default_keeps_the_run_on_spec_call_bare(tmp_path, monkeypatch):
    """Byte-identity tripwire. ``run_on_spec`` auto-selects only on a BARE call;
    ``lever_budget_seconds`` is CONTEXT so passing None would *happen* to be
    harmless today, but relying on that couples the emit path to a filter inside
    glue. The default must not put the key on the call at all."""
    seen = _spy_run_on_spec(monkeypatch)
    build_sch(_spec(), tmp_path / "p.kicad_sch", engine="sch_gd")
    assert seen == [{}], seen


def test_a_budget_reaches_run_on_spec(tmp_path, monkeypatch):
    seen = _spy_run_on_spec(monkeypatch)
    build_sch(_spec(), tmp_path / "p.kicad_sch", engine="sch_gd",
              lever_budget_seconds=120.0)
    assert seen == [{"lever_budget_seconds": 120.0}], seen


def test_default_emit_is_byte_identical_with_and_without_the_knob(tmp_path):
    """The knob is inert at its default: passing ``lever_budget_seconds=None``
    explicitly must emit the same bytes as not passing it."""
    # Same STEM in different dirs: the sheet UUID is derived from the stem, so
    # ``a.kicad_sch`` vs ``b.kicad_sch`` would differ for a reason that has
    # nothing to do with this knob.
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = tmp_path / "a" / "p.kicad_sch"
    b = tmp_path / "b" / "p.kicad_sch"
    build_sch(_spec(), a, engine="sch_gd", preserve_edits=False)
    build_sch(_spec(), b, engine="sch_gd", preserve_edits=False,
              lever_budget_seconds=None)
    assert a.read_bytes() == b.read_bytes()


# --- the MODE is reported ---------------------------------------------------

def test_build_sch_reports_that_selection_ran(tmp_path):
    res = build_sch(_spec(), tmp_path / "p.kicad_sch", engine="sch_gd")
    sel = res["lever_selection"]
    assert sel["ran"] is True
    assert sel["reason"] == "selected"
    assert sel["max_parts"] == sel_mod._AUTO_LEVER_MAX_PARTS
    assert 0 < sel["parts"] <= sel_mod._AUTO_LEVER_MAX_PARTS
    assert isinstance(sel["combo"], dict)


def test_build_sch_reports_the_size_gate_SKIP_and_why(tmp_path, monkeypatch):
    """The reporting half of SR-708. The ceiling is monkeypatched down rather than
    reaching for a real >30-part fixture: the cheapest one in the corpus is a
    ~40 s build (``estimated_pass_seconds(31)``) and this asserts the REPORT, not
    the cost model. Both module copies of the constant are patched — ``glue``
    imports the name into its own namespace and stamps ``max_parts`` from it,
    while ``selection`` owns the one the gate predicate reads."""
    monkeypatch.setattr(sel_mod, "_AUTO_LEVER_MAX_PARTS", 1)
    monkeypatch.setattr(glue, "_AUTO_LEVER_MAX_PARTS", 1)
    res = build_sch(_spec(), tmp_path / "p.kicad_sch", engine="sch_gd")
    sel = res["lever_selection"]
    assert sel["ran"] is False, "a size-gated design must not look selected"
    assert sel["reason"] == "size_gate"
    assert sel["parts"] > 1
    assert sel["max_parts"] == 1


# --- build_project: the one-call surface ------------------------------------

def test_build_project_surfaces_the_lever_selection(tmp_path):
    res = build_project(_spec(), tmp_path, project_name="p", engine="sch_gd")
    sel = res["lever_selection"]
    assert sel["ran"] is True
    assert sel["reason"] == "selected"
    assert sel["parts"] == res["part_count"]


def test_build_project_forwards_the_budget_to_the_selector(tmp_path, monkeypatch):
    seen = _spy_run_on_spec(monkeypatch)
    build_project(_spec(), tmp_path, project_name="p", engine="sch_gd",
                  lever_budget_seconds=90.0)
    assert seen == [{"lever_budget_seconds": 90.0}], seen


def test_build_project_warns_when_a_budget_cannot_be_honoured(tmp_path):
    """A budget on a LEGACY build is inert — that is the exact "knob exists,
    nothing reaches it" shape SR-708 is about, so it must not be silent."""
    res = build_project(_spec(), tmp_path, project_name="p", schematic=False,
                        lever_budget_seconds=90.0)
    assert "lever_selection" not in res
    assert any("lever_budget_seconds" in w and "ignored" in w
               for w in res["warnings"]), res["warnings"]


# --- multi-sheet: gated PER SHEET -------------------------------------------

def _two_sheet_spec() -> dict:
    spec = _spec()
    for i, part in enumerate(spec["parts"]):
        part["sheet"] = "a" if i % 2 == 0 else "b"
    return spec


def test_multi_sheet_reports_selection_per_sub_sheet(tmp_path):
    res = build_project(_two_sheet_spec(), tmp_path, project_name="p",
                        engine="sch_gd", auto_split=False)
    assert len(res["sub_sheets"]) == 2
    for sub in res["sub_sheets"]:
        sel = sub["lever_selection"]
        assert sel["ran"] is True, sub["name"]
        assert sel["parts"] > 0


def test_multi_sheet_forwards_the_budget_to_every_sub_sheet(tmp_path, monkeypatch):
    seen = _spy_run_on_spec(monkeypatch)
    build_project(_two_sheet_spec(), tmp_path, project_name="p",
                  engine="sch_gd", auto_split=False, lever_budget_seconds=45.0)
    assert len(seen) == 2, seen
    assert all(k.get("lever_budget_seconds") == 45.0 for k in seen), seen
    # SR-1293: the exact-dict form used to stand here. Its real subject is the
    # budget, but it ALSO guarded something worth keeping — that no sub-sheet
    # build silently pins a lever, since any non-context kwarg sets
    # ``overriding`` in ``run_on_spec`` and BYPASSES the very selection the
    # budget exists to enable. So assert that directly instead of freezing the
    # kwarg dict, which broke the moment a legitimate CONTEXT kwarg was added
    # (``hex_label_nets``, carrying each sheet's promoted global-label nets).
    from kicad_mcp.authoring.sch_gd.glue import CONTEXT_KWARGS
    ctx = set(CONTEXT_KWARGS)
    for k in seen:
        extra = set(k) - ctx
        assert not extra, (
            f"a sub-sheet build passed {extra}, which run_on_spec counts as an "
            f"override and would bypass lever selection: {k}")


# --- the MCP tool surface ---------------------------------------------------

def _tool_fn():
    t = tools_authoring.build_project
    return getattr(t, "fn", t)


def test_mcp_tool_exposes_the_budget_in_its_input_schema():
    """It is not enough for the Python function to take the kwarg — the agent
    only ever sees the JSON schema FastMCP derives from it."""
    import asyncio

    from kicad_mcp.server import mcp
    tools = asyncio.run(mcp.list_tools())
    tool = next(t for t in tools if t.name == "build_project")
    props = tool.inputSchema["properties"]
    assert "lever_budget_seconds" in props, sorted(props)
    assert props["lever_budget_seconds"]["default"] is None


def test_mcp_tool_forwards_the_budget(monkeypatch):
    captured: dict = {}

    def fake(spec, out_dir, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(tools_authoring, "_build_project", fake)
    _tool_fn()(_spec(), "/tmp/ignored", lever_budget_seconds=300.0)
    assert captured["lever_budget_seconds"] == 300.0


def test_mcp_tool_default_forwards_none(monkeypatch):
    captured: dict = {}

    def fake(spec, out_dir, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(tools_authoring, "_build_project", fake)
    _tool_fn()(_spec(), "/tmp/ignored")
    assert captured["lever_budget_seconds"] is None


def test_mcp_tool_docstring_names_the_report_keys():
    """The agent's only documentation of the mode report is this docstring
    (SR-1010/SR-1011 shape: expose the knob AND say which mode it ran in)."""
    doc = _tool_fn().__doc__ or ""
    for token in ("lever_budget_seconds", "lever_selection", "size_gate",
                  "budget_exhausted"):
        assert token in doc, token
