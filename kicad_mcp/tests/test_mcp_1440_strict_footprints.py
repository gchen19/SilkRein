"""SR-1440 — ``strict_footprints`` is REACHABLE from the MCP ``build_project`` tool.

The library has taken it since SR-791 and the MCP ``build_pcb`` tool exposes it,
but the MCP ``build_project`` tool did not — so the library default (``True``)
was forced on every agent call and ONE footprint outside the catalog refused
the whole build, schematic included. 3 of the 14 smallest routine corpus
fixtures (the crystal ones) could not be built from the tool at all. Same
"built but unreachable" class as SR-708 / SR-1010 / SR-1438.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring.pcb.footprint_registry import UnregisteredFootprintError
from kicad_mcp.authoring.project_builder import build_project as lib_build_project

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
# 3 parts; Y1 carries ``Crystal-3225``, which is not in FOOTPRINT_CATALOG.
_UNCATALOGUED = "crystal_damping_r"

_mcp_build_project = (tools_authoring.build_project.fn
                      if hasattr(tools_authoring.build_project, "fn")
                      else tools_authoring.build_project)


def _spec(name: str = _UNCATALOGUED) -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


def test_mcp_build_project_exposes_strict_footprints_defaulting_true():
    params = inspect.signature(_mcp_build_project).parameters
    assert "strict_footprints" in params, "the SR-791 knob never reached the MCP build_project"
    assert params["strict_footprints"].default is True, (
        "the default must stay True — relaxing it would silently ship boards "
        "missing parts to every caller who never asked")


def test_default_still_refuses_an_uncatalogued_footprint_up_front(tmp_path):
    """The pre-SR-1440 behaviour, locked: strict by default, nothing written."""
    with pytest.raises(UnregisteredFootprintError, match="Crystal-3225"):
        _mcp_build_project(_spec(), str(tmp_path), project_name="p", engine="sch_gd")
    assert not list(tmp_path.iterdir())


def test_non_strict_emits_the_schematic_and_reports_the_dropped_part(tmp_path):
    res = _mcp_build_project(_spec(), str(tmp_path), project_name="p", engine="sch_gd",
                             strict_footprints=False)
    assert res["ok"], res
    assert Path(res["files"]["sch"]).is_file()
    assert Path(res["files"]["pcb"]).is_file()
    assert [(d["ref"], d["footprint"]) for d in res["skipped_parts"]] == [("Y1", "Crystal-3225")]
    assert any("Y1" in w and "Crystal-3225" in w for w in res["warnings"]), res["warnings"]


def test_non_strict_mcp_emit_equals_the_library_emit(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = _mcp_build_project(_spec(), str(tmp_path / "a"), project_name="p", engine="sch_gd",
                           preserve_edits=False, strict_footprints=False)
    b = lib_build_project(_spec(), tmp_path / "b", project_name="p", engine="sch_gd",
                          preserve_edits=False, strict_footprints=False)
    assert Path(a["files"]["sch"]).read_bytes() == Path(b["files"]["sch"]).read_bytes()
    assert Path(a["files"]["pcb"]).read_bytes() == Path(b["files"]["pcb"]).read_bytes()
