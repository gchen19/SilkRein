"""Phase 17 T6 — the route-level recipe grader is reachable from MCP.

``grade_route_compliance`` + ``compare_route_grades`` (E3, ``test_route_grader.py``)
ship but were Python-only. ``server.grade_route_layout`` mirrors the placement
``grade_layout_recipe`` tool. The oracle is parity: the tool must return the same
numbers as the Python API on the committed routed fixtures (no Freerouting).
"""
from __future__ import annotations

import pytest

from kicad_mcp import server
from kicad_mcp.authoring.recipes import (
    compare_route_grades, grade_route_compliance,
)
from tests.conftest import seeded_footprints

# Reuse the TPS61235 boost fixture + binding helpers from the Python-API tests.
from .test_route_grader import _DATASET, _SPEC, _bound, _register_footprint

_RECIPE_ROUTED = _DATASET / "recipe.routed.kicad_pcb"
_BASELINE_ROUTED = _DATASET / "baseline.routed.kicad_pcb"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def test_tool_matches_python_api_single_board():
    """No baseline → ``grades`` equals the Python ``grade_route_compliance``."""
    _register_footprint()
    bound = _bound()
    rg = grade_route_compliance(_RECIPE_ROUTED, bound)

    out = server.grade_route_layout(str(_RECIPE_ROUTED), _SPEC, "tps61235")
    assert out["ok"]
    assert "comparison" not in out
    assert out["grades"] == [rg.to_dict()]


def test_tool_matches_python_api_with_baseline():
    """With a baseline → ``comparison`` + ``beats_baseline`` match the Python gate."""
    _register_footprint()
    bound = _bound()
    rg = grade_route_compliance(_RECIPE_ROUTED, bound)
    bg = grade_route_compliance(_BASELINE_ROUTED, bound)
    cmp = compare_route_grades(rg, bg)

    out = server.grade_route_layout(
        str(_RECIPE_ROUTED), _SPEC, "tps61235",
        baseline_routed_pcb=str(_BASELINE_ROUTED))
    assert out["ok"]
    assert out["grades"] == [rg.to_dict()]
    assert out["comparison"] == [cmp.to_dict()]
    assert out["beats_baseline"] is True          # the anti-Goodhart verdict


def test_tool_accepts_inline_recipe_dict():
    """``recipe`` as an inline dict resolves the same as the library name."""
    import json
    from kicad_mcp.authoring.recipes import schema as _schema
    _register_footprint()
    rec_dict = json.loads((_schema._LIBRARY_DIR / "tps61235.json").read_text())

    by_name = server.grade_route_layout(str(_RECIPE_ROUTED), _SPEC, "tps61235")
    by_dict = server.grade_route_layout(str(_RECIPE_ROUTED), _SPEC, rec_dict)
    assert by_dict["grades"] == by_name["grades"]


def test_tool_reports_no_matched_ic():
    """A recipe that matches no part in the spec returns ``ok=False``."""
    spec_no_ic = {"board": {"layers": 4}, "parts": [], "nets": []}
    out = server.grade_route_layout(str(_RECIPE_ROUTED), spec_no_ic, "tps61235")
    assert out["ok"] is False
    assert "matched no IC" in out["reason"]
