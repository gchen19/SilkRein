"""SR-1228 — ``thermal_via_field`` reaches the MCP ``build_project``, and a recipe that
declares the field is reported when the build declines to stamp it."""
from __future__ import annotations

import inspect
import warnings

from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK, spec_buck
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.recipes.schema import LayoutRecipe
from kicad_mcp.tools import authoring as tools_authoring


def test_mcp_build_project_exposes_thermal_via_field():
    sig = inspect.signature(tools_authoring.build_project)
    assert "thermal_via_field" in sig.parameters
    assert sig.parameters["thermal_via_field"].default is None


def test_recipe_declaration_survives_parsing():
    rec = dict(RECIPE_BUCK)
    rec["_thermal_via_field"] = True
    assert LayoutRecipe.from_dict(rec).thermal_via_field is True
    assert LayoutRecipe.from_dict(dict(RECIPE_BUCK)).thermal_via_field is False


def test_declared_but_unstamped_is_reported(tmp_path):
    rec = dict(RECIPE_BUCK)
    rec["_thermal_via_field"] = True
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = build_project(spec_buck(), out_dir=tmp_path, project_name="t",
                          place_board=True, schematic=False, layout_recipes=[rec])
    lr = r["layout_recipes"]
    assert lr["thermal_via_field_declared"] == ["U1"]
    assert lr["thermal_via_field_stamped"] is False


def test_undeclared_recipe_report_unchanged(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = build_project(spec_buck(), out_dir=tmp_path, project_name="t",
                          place_board=True, schematic=False,
                          layout_recipes=[dict(RECIPE_BUCK)])
    assert "thermal_via_field_declared" not in r["layout_recipes"]
