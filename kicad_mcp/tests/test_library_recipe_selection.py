"""Auto-selection of bundled layout recipes into the placement build path.

``select_library_recipes(circuit)`` picks every bundled recipe whose part_match
matches a part on the board, and ``build_project(use_library_recipes=True)`` wires
that selection into placement so a real board picks up its datasheet recipes
without the caller hand-listing them. Default-off is byte-identical.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.recipes import select_library_recipes


def _names(circuit):
    return sorted(r.part_match.value_regex for r in select_library_recipes(circuit))


def test_select_matches_the_part_on_the_board():
    sel = select_library_recipes({"parts": [
        {"value": "MAX38641AELT+", "footprint": "SOT-23-6"}]})
    assert [r.part_match.value_regex for r in sel] == ["MAX3864[0-3]"]


def test_select_skips_gold_and_variant_siblings():
    """A bq25622 board selects ONLY the canonical recipe (not the two gold
    variants); a tps61235 board selects ONLY the base (not 2layer/split) — the
    same-value_regex alternates would double-anchor the part."""
    assert _names({"parts": [{"value": "BQ25622RYKR"}]}) == ["BQ2562[02]"]
    assert _names({"parts": [{"value": "TPS61235PRWLR"}]}) == ["TPS6123[56]"]


def test_select_prefers_the_more_specific_regex():
    """LT8640's regex also matches an LT8640S value; the part is assigned to the
    MORE SPECIFIC recipe so it is never double-anchored."""
    assert _names({"parts": [{"value": "LT8640S"}]}) == ["LT8640S"]
    assert _names({"parts": [{"value": "LT8640EUDC"}]}) == ["LT8640"]


def test_select_unmatched_is_empty():
    assert select_library_recipes({"parts": [{"value": "NOT_A_REAL_PART"}]}) == []


def test_select_multiple_ics_on_one_board():
    """A board with several distinct ICs selects one recipe per IC."""
    got = _names({"parts": [
        {"value": "MAX38641AELT+"}, {"value": "TPS2514A"},
        {"value": "TPS22917DBVR"}, {"value": "STM32L451CET6"}]})
    assert got == ["MAX3864[0-3]", "STM32L4[0-9]1C[BCE]",
                   "TPS22917", "TPS2514A?"]


def test_build_project_default_off_applies_no_recipes():
    """Default (use_library_recipes=False) applies nothing — the byte-identical
    contract: the recipe report is empty."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    with tempfile.TemporaryDirectory() as d:
        res = build_project(m.spec(), d, project_name="off", place_board=True,
                            schematic=False)
    rep = res["layout_recipes"]
    assert rep.get("matched_ics", []) == []
    assert not rep.get("anchored_refs")


def test_build_project_use_library_recipes_anchors_companions():
    """use_library_recipes=True auto-applies the matching bundled recipe and
    anchors its companions during placement."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    with tempfile.TemporaryDirectory() as d:
        res = build_project(m.spec(), d, project_name="on", place_board=True,
                            use_library_recipes=True, schematic=False)
    rep = res["layout_recipes"]
    assert rep["matched_ics"] == ["U1"]
    # CIN (C1), the two COUT (C2/C3), the inductor (L1), the RSEL resistor (R1)
    assert set(rep["anchored_refs"]) == {"C1", "C2", "C3", "L1", "R1"}


def test_build_project_explicit_recipe_takes_precedence():
    """An explicit layout_recipes entry for a part is NOT doubled by the auto
    selection (matched once)."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    from kicad_mcp.authoring.recipes import library_recipe
    with tempfile.TemporaryDirectory() as d:
        res = build_project(m.spec(), d, project_name="both", place_board=True,
                            layout_recipes=[library_recipe("max38641")],
                            use_library_recipes=True, schematic=False)
    rep = res["layout_recipes"]
    assert rep["matched_ics"] == ["U1"]   # exactly one bind, not two


# --- place_intent: the datasheet-intent placement objective -----------------

def test_place_intent_default_on_explicit_off_disables_objective():
    """On the PCB trunk ``place_intent`` defaults ON (``b4f09e3`` — datasheet-intent
    placement is the default, guarded by the figure-anchor + real-loop gate and
    golden-backed), so a recipe-bound board engages the intent objective by
    default; an explicit ``place_intent=False`` restores the plain HPWL path.

    Reconciled in the phase19→pcb-pipeline-dev merge: phase19 shipped this flag
    default-OFF and asserted "no objective by default", but the trunk had already
    promoted it to default-ON. Keep the trunk contract and guard BOTH paths."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    # default (on): the bound IC engages the intent objective
    with tempfile.TemporaryDirectory() as d:
        on = build_project(m.spec(), d, project_name="def", place_board=True,
                           use_library_recipes=True, schematic=False)
    # SR-1010 added ``objective`` so a caller can tell the figure-anchored rubric
    # (``intent``) from the rule-primary one (``considerations``).
    assert on["layout_recipes"]["intent_objective"] == {
        "objective": "intent", "plans": 1, "ics": ["U1"]}
    # explicit off: plain HPWL path, no objective engaged
    with tempfile.TemporaryDirectory() as d:
        off = build_project(m.spec(), d, project_name="noi", place_board=True,
                            use_library_recipes=True, place_intent=False,
                            schematic=False)
    assert "intent_objective" not in off["layout_recipes"]


def test_place_intent_engages_objective_with_bound_ic():
    """place_intent builds an IntentPlan per bound IC and reports it."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    with tempfile.TemporaryDirectory() as d:
        res = build_project(m.spec(), d, project_name="i", place_board=True,
                            use_library_recipes=True, place_intent=True,
                            schematic=False)
    rep = res["layout_recipes"]["intent_objective"]
    assert rep["plans"] == 1 and rep["ics"] == ["U1"]


def test_place_intent_no_bound_ic_is_byte_identical():
    """place_intent on a board with no recipe-matched IC is a no-op (no objective
    engaged) — byte-identical to the plain path."""
    spec = {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
            "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
                      {"ref": "R2", "value": "10k", "footprint": "0402"}],
            "nets": [{"name": "N", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}]}
    with tempfile.TemporaryDirectory() as d:
        res = build_project(spec, d, project_name="none", place_board=True,
                            use_library_recipes=True, place_intent=True,
                            schematic=False)
    assert "intent_objective" not in res["layout_recipes"]


def test_place_intent_multi_ic_one_plan_per_ic():
    """A board with two recipe-matched ICs gets one IntentPlan each."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m, tps2514a_build as t
    ms, ts = m.spec(), t.spec()
    ref = {"U1": "U2", "C1": "C10", "J1": "J10"}
    for p in ts["parts"]:
        p["ref"] = ref[p["ref"]]
    for n in ts["nets"]:                       # all-distinct nets (own ground)
        n["name"] = n["name"] + "2"
        for nd in n["nodes"]:
            nd[0] = ref[nd[0]]
    ms["parts"] += ts["parts"]
    ms["nets"] += ts["nets"]
    with tempfile.TemporaryDirectory() as d:
        res = build_project(ms, d, project_name="multi", place_board=True,
                            use_library_recipes=True, place_intent=True,
                            schematic=False)
    rep = res["layout_recipes"]["intent_objective"]
    assert rep["plans"] == 2 and sorted(rep["ics"]) == ["U1", "U2"]


def test_place_intent_refine_not_worse_than_hpwl_on_rubric():
    """The intent objective optimises the datasheet rubric, so an intent refine
    scores no worse than a plain wirelength refine on that rubric (on lt7826 it
    is strictly better)."""
    sys.path.insert(0, str(Path(__file__).parent))
    import lt7826_build as L
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    from kicad_mcp.authoring.recipes import (
        bind_recipe, library_recipe, score_datasheet_intent)
    spec = L.spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("lt7826"))[0]

    def _score(res):
        return score_datasheet_intent(res["files"]["pcb"], bound, circ).placement_score

    with tempfile.TemporaryDirectory() as d:
        hpwl = _score(build_project(
            spec, d, project_name="h", place_board=True, use_library_recipes=True,
            schematic=False, placer=BoardPlacerConfig(refine=True, refine_objective="hpwl")))
    with tempfile.TemporaryDirectory() as d:
        intent = _score(build_project(
            spec, d, project_name="i", place_board=True,
            use_library_recipes=True, place_intent=True, schematic=False))
    assert intent >= hpwl - 1e-9


def test_mcp_build_project_tool_exposes_both_flags():
    """The MCP build_project tool threads use_library_recipes + place_intent
    through to the build path (the agent-facing surface)."""
    import kicad_mcp.server as server
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build as m
    with tempfile.TemporaryDirectory() as d:
        res = server.build_project(
            m.spec(), d, project_name="mcp", place_board=True,
            use_library_recipes=True, place_intent=True)
    rep = res["layout_recipes"]
    assert rep["matched_ics"] == ["U1"]
    assert set(rep["anchored_refs"]) == {"C1", "C2", "C3", "L1", "R1"}
    assert rep["intent_objective"] == {
        "objective": "intent", "plans": 1, "ics": ["U1"]}
