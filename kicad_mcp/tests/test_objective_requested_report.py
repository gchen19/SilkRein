"""SR-1224 — a requested placement objective that never engaged is reported, not silent.

``build_project(place_board=True, place_considerations=True, use_library_recipes=True)``
on a part with no library recipe used to return ``layout_recipes: {}`` and a bare HPWL
cascade board with no word about it. Now ``layout_recipes`` names what was asked for and
what ran, and the explicit ask carries a warning. ``place_by_rules`` refuses the same
input; the two doors agree."""
from __future__ import annotations

import warnings

from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK, spec_buck
from kicad_mcp.authoring.project_builder import build_project


def _spec_unknown_ic():
    spec = spec_buck()
    for p in spec["parts"]:
        if p["ref"] == "U1":
            p["value"] = "NOSUCHPART-XYZ"     # nothing in recipes/library matches
    return spec


def _build(tmp_path, spec, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(spec, out_dir=tmp_path, project_name="t", place_board=True,
                             schematic=False, **kw)


def test_requested_rule_objective_with_no_recipe_is_reported_and_warned(tmp_path):
    r = _build(tmp_path, _spec_unknown_ic(), place_considerations=True,
               use_library_recipes=True)
    lr = r["layout_recipes"]
    assert lr["objective_requested"] == "considerations"
    assert lr["objective_engaged"] is None
    assert lr["placement_mode"] == "cascade"
    assert any("place_considerations=True requested" in w and "SR-1224" not in w
               for w in r["warnings"]), r["warnings"]


def test_the_mode_names_the_placer_that_placed_the_board(tmp_path):
    """#162: with a board size that is the floorplan, not the cascade."""
    spec = _spec_unknown_ic()
    spec["board"] = {**(spec.get("board") or {}), "size_mm": [40, 30]}
    r = _build(tmp_path, spec, place_considerations=True, use_library_recipes=True)
    assert r["placement"]["placer"]["used"] == "floorplan", r["placement"]["placer"]
    assert r["layout_recipes"]["objective_engaged"] is None
    assert r["layout_recipes"]["placement_mode"] == "floorplan"


def test_nothing_requested_no_recipe_is_quiet(tmp_path):
    r = _build(tmp_path, _spec_unknown_ic())
    assert not any("SR-1224" in w for w in r["warnings"])


def test_engaged_objective_is_named(tmp_path):
    r = _build(tmp_path, spec_buck(), layout_recipes=[dict(RECIPE_BUCK)],
               place_considerations=True)
    lr = r["layout_recipes"]
    assert lr["objective_requested"] == "considerations"
    assert lr["objective_engaged"] == "considerations"
    assert lr["placement_mode"] == "considerations"
    assert not any("SR-1224" in w for w in r["warnings"])


def test_caller_placer_is_left_alone(tmp_path):
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    r = _build(tmp_path, _spec_unknown_ic(), place_considerations=True,
               placer=BoardPlacerConfig())
    assert "objective_requested" not in r["layout_recipes"]
    assert not any("SR-1224" in w for w in r["warnings"])
