"""#381 — the placement plan of a ``build_project`` build.

A plan made at the ``build_pcb`` level does not see what ``build_project`` hands
the placer. On a build that compiles a layout recipe every part of that plan is
somewhere else than the board puts it; the project-level plan is the board.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest
from silkroute.authoring.authoring.placement_plan_project import plan_project_placement
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_plan import apply_placement_plan, plan_placement

from kicad_mcp.authoring import build_project

REPO = Path(__file__).resolve().parents[2]
RECIPE_KW = {"place_board": True, "use_library_recipes": True, "schematic": False}


def _recipe_spec() -> dict:
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build
    return max38641_build.spec()


def _board_poses(pcb: Path) -> dict:
    return {ref: (round(p.at[0], 4), round(p.at[1], 4), round(p.rot % 360, 3), p.side)
            for ref, p in read_placed_board(pcb).parts.items()}


def _plan_poses(plan: dict) -> dict:
    return {ref: (p["x_mm"], p["y_mm"], round(p["rotation_deg"] % 360, 3),
                  "B" if p["layer"].startswith("B") else "F")
            for ref, p in plan["parts"].items()}


@pytest.fixture(scope="module")
def recipe_build(tmp_path_factory):
    root = tmp_path_factory.mktemp("plan_381")
    direct = root / "direct"
    res = build_project(_recipe_spec(), str(direct), project_name="x", **RECIPE_KW)
    assert res["ok"] and res["layout_recipes"]["matched_ics"] == ["U1"]
    return {"root": root, "result": res, "poses": _board_poses(direct / "x.kicad_pcb")}


def test_the_project_plan_is_the_recipe_boards_placement(recipe_build):
    out = recipe_build["root"] / "planned_only"
    plan = plan_project_placement(_recipe_spec(), out, project_name="x", write=True,
                                  **RECIPE_KW)
    assert _plan_poses(plan) == recipe_build["poses"]
    assert sorted(p.name for p in out.iterdir()) == ["x.placement.json"]
    anchored = set(recipe_build["result"]["layout_recipes"]["anchored_refs"])
    assert {r for r, p in plan["parts"].items() if p["source"] == "anchor"} == anchored
    assert plan["sources"] == {"anchor": len(anchored), "placer": 7 - len(anchored)}
    assert plan["level"] == "build_project"
    assert plan["layout_recipes"]["matched_ics"] == ["U1"]
    assert json.loads(Path(plan["path"]).read_text())["parts"] == plan["parts"]


def test_a_build_pcb_level_plan_is_not(recipe_build):
    """The gap #381 closes: without the recipe's anchors the plan is another
    placement — pinned so the reason for the project-level plan stays visible."""
    low = plan_placement(_recipe_spec(), recipe_build["root"] / "low" / "x.kicad_pcb",
                         place_board=True)
    assert _plan_poses(low) != recipe_build["poses"]
    assert set(low["sources"]) == {"placer"}


def test_the_planned_build_puts_every_part_where_the_direct_build_did(recipe_build):
    out = recipe_build["root"] / "rebuilt"
    plan = plan_project_placement(_recipe_spec(), recipe_build["root"] / "p2",
                                  project_name="x", **RECIPE_KW)
    posed, applied = apply_placement_plan(_recipe_spec(), plan)
    assert applied["not_in_plan"] == []
    res = build_project(posed, str(out), project_name="x",
                        **{**RECIPE_KW, "place_board": False})
    assert res["ok"]
    assert _board_poses(out / "x.kicad_pcb") == recipe_build["poses"]


def test_a_spec_without_recipes_round_trips_byte_for_byte(tmp_path):
    spec = json.loads((REPO / "experiments" / "authoring_ab_1792" / "specs"
                       / "afe4ch.spec.json").read_text(encoding="utf-8"))
    kw = {"schematic": False, "generate_pours": True}
    build_project(copy.deepcopy(spec), str(tmp_path / "a"), project_name="afe4ch",
                  place_board=True, **kw)
    plan = plan_project_placement(copy.deepcopy(spec), tmp_path / "b", project_name="afe4ch",
                                  place_board=True, **kw)
    posed, _ = apply_placement_plan(spec, plan)
    build_project(posed, str(tmp_path / "b"), project_name="afe4ch", place_board=False, **kw)
    sha = [hashlib.sha256((tmp_path / d / "afe4ch.kicad_pcb").read_bytes()).hexdigest()
           for d in ("a", "b")]
    assert sha[0] == sha[1]


def test_an_unknown_keyword_is_refused(tmp_path):
    with pytest.raises(TypeError, match="unexpected keyword"):
        plan_project_placement(_recipe_spec(), tmp_path, no_such_option=True)


def test_the_tool_plans_a_build_project_build(recipe_build):
    from silkroute.server.tools import placement_plan as tools
    out = recipe_build["root"] / "tool" / "x.kicad_pcb"
    plan = tools.plan_placement(_recipe_spec(), str(out), build_project_options={
        "use_library_recipes": True, "schematic": False})
    assert _plan_poses(plan) == recipe_build["poses"]
    assert Path(plan["path"]).name == "x.placement.json" and not out.exists()
