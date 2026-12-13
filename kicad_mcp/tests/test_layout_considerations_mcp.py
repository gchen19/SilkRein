"""SR-1010 — the rule-primary datasheet placement path is reachable from MCP.

`score_layout_considerations` (the gate `design/datasheet_considerations_scoring_
scope_2026-06-23.md` locked as **primary**, displacing figure/gold resemblance)
and `place_best_by_rules` both shipped Python-only, and the `place_considerations`
objective could not be selected from `build_project` at any argument value. Worse,
the MCP `build_project` declared `place_intent: bool = False` against a library
default of `True` and forwarded it unconditionally — so an agent passing a
datasheet recipe got the **plain HPWL cascade**, neither datasheet objective.

These tests pin all three seams:

* the objective seam — MCP and library agree on the default, and both objectives
  are selectable and self-identifying;
* `grade_layout_considerations` — parity with the Python API, plus the
  "recipe declares no rules" honesty case;
* `place_by_rules` — selects by the rules and reports its spread.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp import server
from kicad_mcp.authoring import build_project as lib_build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    library_recipe,
    score_layout_considerations,
)

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
# lmr33630 carries the richest rule set in the library (9 considerations) and
# rides stock catalog footprints, so it needs no genuine-footprint registration.
_PART = "lmr33630"
_RECIPE = "lmr33630"


def _spec() -> dict:
    return json.loads((CORPUS / _PART / "spec.json").read_text())


def _bound(spec: dict):
    circuit = parse_spec(spec, strict=False)
    return bind_recipe(circuit, library_recipe(_RECIPE))[0], circuit


def _objective(res) -> str | None:
    io = (res.get("layout_recipes") or {}).get("intent_objective")
    return io.get("objective") if io else None


# --- the objective seam (SR-1010 slice 0 + 2) ---------------------------------

def test_mcp_build_project_does_not_override_the_library_default(tmp_path):
    """The regression: an MCP `bool` default forwarded an explicit value and
    defeated the library's. Both seams must resolve to the SAME objective."""
    spec = _spec()
    kw = {"project_name": "p", "place_board": True,
          "layout_recipes": [_RECIPE], "schematic": False}
    lib = lib_build_project(spec, tmp_path / "lib", **kw)
    mcp = server.build_project(spec, str(tmp_path / "mcp"), **kw)
    assert _objective(lib) == _objective(mcp) == "intent", (
        "MCP build_project must inherit the library's placement objective, not "
        "hardcode a second copy of the default")


def test_place_considerations_is_selectable_from_mcp(tmp_path):
    """The rule-primary objective must be reachable — it previously was not, at
    any argument value (TypeError: unexpected keyword argument)."""
    res = server.build_project(
        _spec(), str(tmp_path / "r"), project_name="p", place_board=True,
        layout_recipes=[_RECIPE], schematic=False, place_considerations=True)
    assert _objective(res) == "considerations"


def test_both_objectives_are_self_identifying(tmp_path):
    """A caller must be able to tell which objective ran from the report alone."""
    spec = _spec()
    kw = {"project_name": "p", "place_board": True,
          "layout_recipes": [_RECIPE], "schematic": False}
    intent = server.build_project(spec, str(tmp_path / "i"), place_intent=True, **kw)
    rules = server.build_project(spec, str(tmp_path / "r"),
                                 place_considerations=True, **kw)
    assert _objective(intent) == "intent"
    assert _objective(rules) == "considerations"


# --- grade_layout_considerations (SR-1010 slice 1) -----------------------------

def test_grade_tool_matches_the_python_api(tmp_path):
    """Oracle is parity: the tool returns the Python scorer's own numbers."""
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    pcb = res["files"]["pcb"]
    bound, circuit = _bound(spec)
    want = score_layout_considerations(pcb, bound, circuit, part=_RECIPE)

    out = server.grade_layout_considerations(pcb, spec, _RECIPE)
    assert out["ok"]
    g = out["grades"][0]
    # ``summary()`` rounds to 4 dp — parity is against ITS numbers, not the raw
    # float, so the tool never quietly re-rounds differently.
    assert g["mean"] == pytest.approx(want.mean, abs=5e-5)
    assert g["placement_mean"] == pytest.approx(want.placement_mean, abs=5e-5)
    assert g["mean"] == want.summary()["mean"]
    assert g["placement_mean"] == want.summary()["placement_mean"]
    assert g["rule_scores"] == want.rule_scores()
    assert g["checks"] == [c.to_dict() for c in want.checks]


def test_grade_tool_reports_every_rule_with_its_citation(tmp_path):
    """Verbosity contract: full per-rule list, and a rule that does not apply is
    reported with a reason, never silently dropped."""
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    g = server.grade_layout_considerations(res["files"]["pcb"], spec,
                                           _RECIPE)["grades"][0]
    n_declared = len(library_recipe(_RECIPE).layout_considerations)
    assert g["n_rules"] == n_declared > 0
    assert len(g["checks"]) == n_declared
    # every rule carries the datasheet §-citation that authorised it
    assert all(c["cite"] for c in g["checks"]), \
        "a rule with no datasheet citation is unprovenanced (see the recipe schema)"
    for c in g["checks"]:
        if not c["applicable"]:
            assert c["detail"], "a non-applicable rule must say why"


def test_grade_tool_is_honest_about_a_recipe_with_no_rules(tmp_path):
    """21 of 29 library recipes carry zero considerations (SR-1014). Grading one
    must warn rather than return a silent, meaningless pass."""
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    ruleless = {"name": "ruleless", "part_match": {"value_regex": "LMR33630"},
                "pin_map": {}, "companions": []}
    out = server.grade_layout_considerations(res["files"]["pcb"], spec, ruleless)
    if out["ok"]:
        assert out["grades"][0]["n_rules"] == 0
        assert "warning" in out and "layout_considerations" in out["warning"]


def test_grade_tool_rejects_a_recipe_that_matches_nothing(tmp_path):
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    out = server.grade_layout_considerations(
        res["files"]["pcb"], spec,
        {"name": "nope", "part_match": {"value_regex": "NO_SUCH_PART_XYZ"},
         "pin_map": {}, "companions": []})
    assert out["ok"] is False and "matched no IC" in out["reason"]


def test_hand_gold_outscores_the_auto_placement(tmp_path):
    """The scope doc's sanity check, through the TOOL: `a correct rule scorer
    must rank the hand layout high, else the metric (or the budget) is wrong`."""
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    auto = server.grade_layout_considerations(
        res["files"]["pcb"], spec, _RECIPE)["grades"][0]["placement_mean"]
    gold = server.grade_layout_considerations(
        str(CORPUS / _PART / "good_placement.kicad_pcb"), spec,
        _RECIPE)["grades"][0]["placement_mean"]
    assert gold >= auto, f"hand gold {gold} must not rank below auto {auto}"


def test_grade_tool_baseline_comparison_is_a_per_rule_delta(tmp_path):
    """Self-comparison is the fixed point: every per-rule delta is zero."""
    spec = _spec()
    res = server.build_project(spec, str(tmp_path / "b"), project_name="p",
                               place_board=True, layout_recipes=[_RECIPE],
                               schematic=False)
    pcb = res["files"]["pcb"]
    out = server.grade_layout_considerations(pcb, spec, _RECIPE,
                                             baseline_pcb_path=pcb)
    assert out["ok"]
    c = out["comparison"][0]
    assert c["mean"] == c["baseline_mean"]
    assert set(c["per_rule_delta"].values()) == {0.0}
    assert c["improved"] is False   # strictly-better, so a tie does not count


# --- place_by_rules (SR-1010 slice 3) ------------------------------------------

def test_place_by_rules_selects_by_the_rules_and_reports_its_spread(tmp_path):
    out = server.place_by_rules(_spec(), str(tmp_path / "pbr"), "p", _RECIPE,
                                n_seeds=2)
    assert out["ok"], out.get("reason")
    assert Path(out["path"]).exists()
    assert 0.0 <= out["placement_mean"] <= 1.0
    # the winner is the best of the candidates it reports, not just the last one
    means = [t[-1] for t in out["all_seed_means"]]
    assert len(means) == 2
    assert out["placement_mean"] == pytest.approx(max(means), abs=1e-4)
    # and it carries the same full grade the grader tool returns
    assert out["grade"]["n_rules"] == len(library_recipe(_RECIPE).layout_considerations)


def test_place_by_rules_refuses_a_recipe_with_no_rules(tmp_path):
    """Selecting on an empty rule set would silently return an arbitrary seed."""
    out = server.place_by_rules(
        _spec(), str(tmp_path / "x"), "p",
        {"name": "ruleless", "part_match": {"value_regex": "LMR33630"},
         "pin_map": {}, "companions": []})
    assert out["ok"] is False
    assert "layout_considerations" in out["reason"]


# --- the eval surface contract ------------------------------------------------

def test_new_tools_are_grouped_for_eval_coverage():
    """A new @mcp.tool() absent from tool_groups.json is invisible to the
    coverage report rather than being counted as uncovered."""
    root = Path(__file__).resolve().parents[2]
    groups = json.loads((root / "evals/tool_groups.json").read_text())["groups"]
    grouped = {t for g in groups.values() for t in g["tools"]}
    assert {"grade_layout_considerations", "place_by_rules"} <= grouped
