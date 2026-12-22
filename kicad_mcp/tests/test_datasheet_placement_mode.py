"""SR-1011 — the datasheet placement tools must not hide which reference drove the layout.

`place_to_match_datasheet` advertises "each companion driven to the datasheet
figure's *precise* angle". That path engages only for a recipe with a
`datasheet_ref` **and no `intent_ref`** (which preempts it, `compiler.py:216`).
Across the bundled library that is currently ZERO recipes — yet the call returns
a `datasheet_grade` regardless, which reads as confirmation the figure drove the
board. These tests pin the honest signal:

* `CompiledRecipes.placement_modes` — per bound IC, which reference actually
  supplied the anchors, counted per companion;
* `place_to_match_datasheet` surfaces it as `placement_mode` /
  `datasheet_ref_engaged`, and warns when a declared `datasheet_ref` did not fire;
* a library canary, so adding a `datasheet_ref`-only recipe forces a re-read of
  the docstring's coverage claim.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kicad_mcp import server
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.recipes import library_recipe
from tests.conftest import seeded_footprints

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
LIBRARY = (Path(__file__).parents[1]
           / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library")

_MODES = {"intent_ref", "datasheet_ref", "side_hint"}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _spec(name: str) -> dict:
    return json.loads((CORPUS / name / "spec.json").read_text())


def _tps61235_syms():
    sys.path.insert(0, str(Path(__file__).parent))
    import test_sw_inner_layer as m
    m._register()
    return m.LIB_SYMBOLS


def _modes(res) -> list:
    return res["layout_recipes"]["placement_modes"]


# --- the compiler signal -----------------------------------------------------

def test_side_hint_recipe_reports_side_hint(tmp_path):
    """lmr33630 declares neither ref — every companion rides a side_hint, and the
    report must say so rather than staying silent."""
    res = build_project(_spec("lmr33630"), tmp_path / "b", project_name="p",
                        place_board=True, layout_recipes=["lmr33630"],
                        schematic=False)
    (m,) = _modes(res)
    assert m["mode"] == "side_hint"
    assert m["offset_anchored"] == 0
    assert m["side_hint_anchored"] > 0
    assert m["degraded_from"] is None      # nothing was declared, so nothing degraded


def test_intent_ref_preempts_datasheet_ref(tmp_path):
    """tps61235_2layer declares BOTH; `intent_ref` wins for placement by design
    (its own `_intent_note` says so). The report must name the winner — this is
    the case the docstring got wrong."""
    rec = library_recipe("tps61235_2layer")
    assert rec.datasheet_ref and rec.intent_ref, "fixture premise changed"
    res = build_project(_spec("tps61235"), tmp_path / "b", project_name="p",
                        place_board=True, layout_recipes=["tps61235_2layer"],
                        schematic=False, extra_lib_symbols=_tps61235_syms())
    (m,) = _modes(res)
    assert m["mode"] == "intent_ref"
    assert m["offset_anchored"] > 0


def test_mode_is_reported_for_every_bound_ic(tmp_path):
    res = build_project(_spec("lmr33630"), tmp_path / "b", project_name="p",
                        place_board=True, layout_recipes=["lmr33630"],
                        schematic=False)
    rr = res["layout_recipes"]
    assert len(_modes(res)) == len(rr["matched_ics"])
    for m in _modes(res):
        assert m["mode"] in _MODES
        assert m["ic_ref"] in rr["matched_ics"]
        # the per-companion counts must account for the anchored companions
        assert m["offset_anchored"] >= 0 and m["side_hint_anchored"] >= 0


def test_declared_but_unresolvable_ref_is_reported_as_degraded(tmp_path):
    """A `datasheet_ref` naming an unregistered reference silently falls back.
    `degraded_from` must name it — previously this was free-text warning only."""
    rec = json.loads((LIBRARY / "lmr33630.json").read_text())
    rec["datasheet_ref"] = "no_such_reference_xyz"
    res = build_project(_spec("lmr33630"), tmp_path / "b", project_name="p",
                        place_board=True, layout_recipes=[rec], schematic=False)
    (m,) = _modes(res)
    assert m["mode"] == "side_hint"
    assert m["degraded_from"] == "datasheet_ref"


# --- the agent-facing surface ------------------------------------------------

def test_place_to_match_datasheet_admits_the_figure_did_not_drive_it(tmp_path):
    """The headline case: on the ONE recipe declaring a `datasheet_ref`, the
    figure-angle path does NOT fire — and the tool must say so instead of letting
    the returned `datasheet_grade` imply it did."""
    out = server.place_to_match_datasheet(
        _spec("tps61235"), str(tmp_path / "d"), "p", "tps61235_2layer",
        extra_lib_symbols=_tps61235_syms())
    assert out["placement_mode"] == "intent_ref"
    assert out["datasheet_ref_engaged"] is False
    # the grade is still returned — that is exactly why the flag is needed
    assert "datasheet_grade" in out
    assert out["placement_modes"], "per-IC breakdown must ride along"


def test_place_to_match_datasheet_warns_when_a_declared_ref_did_not_fire(tmp_path):
    """A recipe that declares a `datasheet_ref` but places by side_hint is the
    silent-degradation case; it must warn."""
    rec = json.loads((LIBRARY / "lmr33630.json").read_text())
    rec["datasheet_ref"] = "no_such_reference_xyz"
    out = server.place_to_match_datasheet(
        _spec("lmr33630"), str(tmp_path / "d"), "p", rec,
        ref={"slots": [{"net_role": "VIN", "role": "decouple",
                        "angle_deg": 0.0, "radius_norm": 1.0}]})
    assert out["placement_mode"] == "side_hint"
    assert out["datasheet_ref_engaged"] is False
    assert any("did NOT drive placement" in w for w in out.get("warnings", [])), \
        out.get("warnings")


# --- library canary ----------------------------------------------------------

def test_no_bundled_recipe_currently_drives_placement_from_a_figure():
    """Coverage canary for the docstring claim. `datasheet_ref` drives placement
    only when no `intent_ref` preempts it; today NO bundled recipe qualifies.

    If this fails, a recipe gained a figure-driven placement path — good news, but
    `place_to_match_datasheet`'s docstring says "currently zero recipes" and must
    be updated in the same commit."""
    figure_driven = []
    for f in sorted(LIBRARY.glob("*.json")):
        j = json.loads(f.read_text())
        if j.get("datasheet_ref") and not j.get("intent_ref"):
            figure_driven.append(f.name)
    assert figure_driven == [], (
        f"{figure_driven} now place from a datasheet figure — update the "
        "place_to_match_datasheet docstring's coverage claim")


def test_exactly_one_recipe_declares_a_datasheet_ref():
    """The other half of the claim: one recipe declares a figure at all."""
    declared = [f.name for f in sorted(LIBRARY.glob("*.json"))
                if json.loads(f.read_text()).get("datasheet_ref")]
    assert declared == ["tps61235_2layer.json"], declared
