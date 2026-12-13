"""SR-1255 / SR-1256 — every emitted ``.kicad_pro`` carries the fab profile's DRC floors as
``design_settings.rules`` (they used to be written only on the HDI path), the
hole-to-hole floor exists and is an error, and the EP thermal via field is pitched
from those rules instead of a hard-coded 0.4 mm."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    board_design_rules,
    get_fab_profile,
    resolve_design_rules,
)
from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK, spec_buck
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.recipes.hot_loop import thermal_via_pitch_mm


def test_jlc_profile_has_a_hole_to_hole_floor():
    assert get_fab_profile("jlcpcb_2layer").min_hole_to_hole_mm == 0.5
    assert get_fab_profile("generic_2layer").min_hole_to_hole_mm == 0.25   # KiCad's built-in


def test_board_design_rules_use_kicad_key_names():
    rules = board_design_rules(BoardSpec(layers=2, fab_profile="jlcpcb_2layer"))
    # SR-2093: min_via_diameter is the derived consistent floor 0.30 + 2 x 0.13 =
    # 0.56 (the profile's 0.45 cannot hold with its own drill and annulus).
    assert rules == {"min_clearance": 0.127, "min_track_width": 0.127, "min_via_diameter": 0.56,
                     "min_via_annular_width": 0.13, "min_through_hole_diameter": 0.3,
                     "min_hole_to_hole": 0.5,
                     # SR-1455: KiCad's implicit 0.25 made explicit so KRT reads it
                     "min_hole_clearance": 0.25}


def test_thermal_via_pitch_derives_from_the_rules():
    jlc = BoardSpec(layers=2, fab_profile="jlcpcb_2layer")
    assert thermal_via_pitch_mm(jlc) == 0.8            # 0.3 drill + 0.5 hole-to-hole
    assert thermal_via_pitch_mm(None) == 0.8           # 0.6 + 0.2 KiCad clearance
    assert thermal_via_pitch_mm(jlc, via_size_mm=0.45, via_drill_mm=0.3) == 0.8
    dr = resolve_design_rules(jlc)
    assert thermal_via_pitch_mm(jlc) >= dr.min_via_drill_mm + dr.min_hole_to_hole_mm


def test_every_project_file_carries_the_rules_and_hole_to_hole_is_an_error(tmp_path):
    spec = spec_buck()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = build_project(spec, out_dir=tmp_path, project_name="t", place_board=True,
                          schematic=False, layout_recipes=[dict(RECIPE_BUCK)])
    ds = json.loads(Path(r["files"]["pro"]).read_text())["board"]["design_settings"]
    assert "rules" in ds and ds["rules"]["min_hole_to_hole"] > 0
    assert ds["rule_severities"]["hole_to_hole"] == "error"
