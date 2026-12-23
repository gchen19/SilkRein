"""Direct tests for the ``build_project`` pipeline stages (SR-1668).

``build_project`` used to be one 1,660-line function; each stage extracted from it (into
``project_builder_options`` / ``_recipes`` / ``_stages``) takes the frozen ``_BuildOptions``
value plus what earlier stages produced, and returns what it made.
These tests drive the stages on synthetic inputs — no files are written — and pin the one
contract the extraction must never break: the keyword surface of ``build_project`` and the
dataclass are the same thing.
"""
from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError, fields

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.emit_scans import resolve_strict_defaults
from kicad_mcp.authoring.project_builder_options import (
    _OPTION_NAMES,
    _BuildOptions,
    _parse_and_gate,
    _resolve_engine,
)

SPEC = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
              {"ref": "R2", "value": "10k", "footprint": "0402"}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}


# --- the contract --------------------------------------------------------------------------

def test_build_options_mirrors_the_signature():
    """Names, ORDER and defaults of every keyword, and nothing else. A knob added to one and
    not the other fails here, not in a caller."""
    params = inspect.signature(pb.build_project).parameters
    kw = [p for p in params.values() if p.kind is p.KEYWORD_ONLY]
    assert [p.name for p in kw] == [f.name for f in fields(_BuildOptions)]
    assert {p.name: p.default for p in kw} == {f.name: f.default for f in fields(_BuildOptions)}
    assert {p.name for p in kw} == _OPTION_NAMES
    positional = {p.name for p in params.values() if p.kind is not p.KEYWORD_ONLY}
    assert positional == {"spec", "out_dir"}


def test_build_options_is_frozen():
    with pytest.raises(FrozenInstanceError):
        _BuildOptions().engine = "legacy"           # type: ignore[misc]


# --- stage 1: _resolve_engine ------------------------------------------------------------

def test_auto_engine_is_sch_gd_for_a_dict_spec_and_refuses_a_circuit_spec():
    opts, _, warns, gd = _resolve_engine(_BuildOptions(), SPEC)
    assert opts.engine == "sch_gd" and gd is SPEC and warns == []
    circuit = pcb_writer.parse_spec(SPEC)
    with pytest.raises(ValueError, match="got a CircuitSpec") as e:            # SR-1729
        _resolve_engine(_BuildOptions(), circuit)
    assert "schematic=False" in str(e.value)
    with pytest.raises(ValueError, match="removed"):                  # no escape hatch
        _resolve_engine(_BuildOptions(engine="legacy"), circuit)
    opts, _, _, gd = _resolve_engine(_BuildOptions(schematic=False), circuit)   # no engine runs
    assert gd is None
    multi = {**SPEC, "parts": [*SPEC["parts"], {"ref": "R1", "value": "10k", "footprint": "0402",
                                                "unit": 2}]}
    assert _resolve_engine(_BuildOptions(), multi)[0].engine == "sch_gd"   # SR-1730: no fallback


def test_explicit_engine_is_kept_and_unknown_or_impossible_ones_refuse():
    assert _resolve_engine(_BuildOptions(engine="sch_gd"), SPEC)[0].engine == "sch_gd"
    with pytest.raises(ValueError, match="removed"):
        _resolve_engine(_BuildOptions(engine="legacy"), SPEC)
    with pytest.raises(ValueError, match="unknown engine 'bogus'"):
        _resolve_engine(_BuildOptions(engine="bogus"), SPEC)
    with pytest.raises(ValueError, match="requires a dict spec"):
        _resolve_engine(_BuildOptions(engine="sch_gd"), pcb_writer.parse_spec(SPEC))


def test_strict_defaults_are_the_measured_table_and_explicit_args_win():
    """SR-707: the build resolves to sch_gd's measured table (the legacy writer's report-only
    table went with it, SR-1732) and an explicit argument wins in both directions."""
    opts, sd, _, _ = _resolve_engine(_BuildOptions(), SPEC)
    assert opts.engine == "sch_gd"
    assert sd == {k: getattr(opts, k) for k in sd}                  # the copy carries them
    assert sd == resolve_strict_defaults("sch_gd")
    opts2, sd2, _, _ = _resolve_engine(_BuildOptions(strict_net_merge=False,
                                                     strict_visual_short=True), SPEC)
    assert opts2.strict_net_merge is False and sd2["strict_net_merge"] is False
    assert opts2.strict_visual_short is True and sd2["strict_visual_short"] is True


def test_hdi_master_switch_suppresses_both_microvia_levers():
    o = _BuildOptions(via_in_pad_fanout="plane", gate_escape=True)
    opts, *_ = _resolve_engine(o, SPEC)
    assert opts.via_in_pad_fanout == "" and opts.gate_escape is False
    opts, *_ = _resolve_engine(_BuildOptions(via_in_pad_fanout="plane", gate_escape=None,
                                             hdi_via_escape=True), SPEC)
    assert opts.via_in_pad_fanout == "plane" and opts.gate_escape is None   # caller's values


def test_lever_budget_on_a_board_only_build_is_reported_not_swallowed():
    o = _BuildOptions(lever_budget_seconds=3.0, schematic=False)
    _, _, warns, _ = _resolve_engine(o, SPEC)
    assert len(warns) == 1
    assert "lever_budget_seconds=3.0 ignored" in warns[0] and "schematic=False" in warns[0]
    assert _resolve_engine(_BuildOptions(lever_budget_seconds=3.0), SPEC)[2] == []  # sch_gd uses it


def test_resolve_engine_returns_a_copy_and_leaves_the_input_alone():
    o = _BuildOptions(via_in_pad_fanout="plane")
    opts, *_ = _resolve_engine(o, SPEC)
    assert opts is not o and o.via_in_pad_fanout == "plane" and o.engine == "auto"


# --- stage 2: _parse_and_gate ---------------------------------------------------------------

def test_parse_and_gate_parses_a_dict_and_passes_a_circuit_through():
    opts, circuit, _, _ = _parse_and_gate(_BuildOptions(), SPEC)
    assert [p.ref for p in circuit.parts] == ["R1", "R2"] and opts.extra_lib_symbols is None
    _, circuit2, _, _ = _parse_and_gate(_BuildOptions(), circuit)
    assert circuit2 is circuit


def test_parse_and_gate_takes_lib_symbols_from_the_dict_only_when_the_caller_passed_none():
    spec = {**SPEC, "_lib_symbols": {"X:Y": "(symbol ...)"}}
    opts, *_ = _parse_and_gate(_BuildOptions(), spec)
    assert opts.extra_lib_symbols == {"X:Y": "(symbol ...)"}
    opts, *_ = _parse_and_gate(_BuildOptions(extra_lib_symbols={}), spec)
    assert opts.extra_lib_symbols == {}                             # explicit (even empty) wins


def test_parse_and_gate_runs_the_isolation_gate_and_its_ruleset_is_empty_without_domains():
    _, _, topo, rules = _parse_and_gate(_BuildOptions(), SPEC)
    assert not rules.rules
    assert topo is None or getattr(topo, "ok", True)


def test_parse_and_gate_refuses_an_unregistered_footprint_under_strict_and_not_otherwise():
    bad = {**SPEC, "parts": [{"ref": "U1", "value": "X", "footprint": "NO_SUCH_FP_1668"}],
           "nets": []}
    with pytest.raises(pcb_writer.UnregisteredFootprintError):
        _parse_and_gate(_BuildOptions(), bad)
    _, circuit, _, _ = _parse_and_gate(_BuildOptions(strict_footprints=False), bad)
    assert [p.ref for p in circuit.parts] == ["U1"]


# --- stage 3: _compile_layout_recipes -------------------------------------------------------

def _tps546c23():
    import json
    from pathlib import Path
    p = Path(__file__).parent / "datasets/hand_authored_references/tps546c23/spec.json"
    return pcb_writer.parse_spec(json.loads(p.read_text()))


def test_no_recipe_means_no_change_and_an_empty_plan():
    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes, _RecipePlan
    o = _BuildOptions(place_board=True)
    opts, plan = _compile_layout_recipes(o, pcb_writer.parse_spec(SPEC))
    assert opts == o and plan == _RecipePlan()
    assert plan.report == {} and plan.objective_warnings == [] and plan.constraints is None


def test_library_recipe_binds_arms_the_intent_placer_and_only_the_stamps_asked_for():
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes
    o = _BuildOptions(place_board=True, use_library_recipes=True,
                      return_vias=True, thermal_via_field=False)
    opts, plan = _compile_layout_recipes(o, _tps546c23())
    assert plan.report["matched_ics"] == ["U1"] and plan.constraints is not None
    assert isinstance(opts.placer, BoardPlacerConfig)          # the recipe built the placer
    assert opts.placer.refine_objective == "intent"
    assert plan.report["intent_objective"]["objective"] == "intent"
    assert plan.report["placement_mode"] == "intent"
    assert plan.return_bounds and plan.thermal_bounds is None  # gated on the caller's knobs
    assert plan.wide_via_bounds is None and plan.stub_bounds is None
    assert opts.layout_recipes and o.layout_recipes is None   # the auto-pick is handed back
    assert opts.switcher_keepouts is True                     # the recipe asked for a keep-out


def test_an_explicit_placer_is_never_overridden_by_a_recipe():
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes
    mine = BoardPlacerConfig()
    o = _BuildOptions(place_board=True, use_library_recipes=True, placer=mine)
    opts, plan = _compile_layout_recipes(o, _tps546c23())
    assert opts.placer is mine and "intent_objective" not in plan.report
    assert "objective_requested" not in plan.report               # SR-1224: caller's placer wins


def test_place_considerations_without_a_recipe_warns_instead_of_falling_through_silently():
    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes
    o = _BuildOptions(place_board=True, place_considerations=True)
    _, plan = _compile_layout_recipes(o, pcb_writer.parse_spec(SPEC))
    assert plan.report["objective_requested"] == "considerations"
    assert plan.report["objective_engaged"] is None and plan.report["placement_mode"] == "cascade"
    assert len(plan.objective_warnings) == 1 and "SR-1224" not in plan.objective_warnings[0]
    # not placing the board: nothing to report, nothing to warn about
    o2 = _BuildOptions(place_considerations=True)
    _, plan2 = _compile_layout_recipes(o2, pcb_writer.parse_spec(SPEC))
    assert plan2.report == {} and plan2.objective_warnings == []


def test_thermal_field_declared_by_a_recipe_but_not_asked_for_is_reported():
    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes
    o = _BuildOptions(place_board=True, use_library_recipes=True)
    _, plan = _compile_layout_recipes(o, _tps546c23())
    if plan.report.get("thermal_via_field_declared"):
        assert plan.report["thermal_via_field_stamped"] is False   # SR-1228
    o2 = _BuildOptions(place_board=True, use_library_recipes=True,
                       thermal_via_field=True)
    _, plan2 = _compile_layout_recipes(o2, _tps546c23())
    assert "thermal_via_field_stamped" not in plan2.report and plan2.thermal_bounds


# --- stage 4: _project_rules / _plan_sheets -----------------------------------------------

def test_project_rules_makes_the_out_dir_and_names_the_three_files(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _project_rules
    o = _BuildOptions(project_name="pn")
    _, circuit, _, iso = _parse_and_gate(o, SPEC)
    rules = _project_rules(o, tmp_path / "nested" / "out", circuit, iso, None)
    assert rules.out.is_dir() and rules.out == tmp_path / "nested" / "out"
    assert (rules.sch_path.name, rules.pcb_path.name, rules.pro_path.name) == (
        "pn.kicad_sch", "pn.kicad_pcb", "pn.kicad_pro")
    # no BoardSpec ⇒ no net class, no rules block ⇒ the pre-14a .kicad_pro, byte for byte
    assert rules.board_net_settings is None and rules.design_rules is None
    assert rules.board_cfg is None and rules.iso_superseded in (None, False, [], {})


def test_project_rules_carries_the_fab_floors_when_the_spec_declares_a_board(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _project_rules
    spec = {**SPEC, "board": {"layers": 2, "width_mm": 20, "height_mm": 20}}
    o = _BuildOptions()
    _, circuit, _, iso = _parse_and_gate(o, spec)
    rules = _project_rules(o, tmp_path, circuit, iso, None)
    assert rules.board_cfg is circuit.board and rules.board_cfg is not None
    assert isinstance(rules.design_rules, dict) and rules.design_rules      # SR-1256
    assert isinstance(rules.board_net_settings, dict)                       # Phase 14a


def _flat_two_subsystems():
    parts = [{"ref": "R1", "value": "1k", "footprint": "0402", "subsystem": "A"},
             {"ref": "R2", "value": "1k", "footprint": "0402", "subsystem": "A"},
             {"ref": "R3", "value": "1k", "footprint": "0402", "subsystem": "B"},
             {"ref": "R4", "value": "1k", "footprint": "0402", "subsystem": "B"}]
    nets = [{"name": "A1", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "B1", "nodes": [["R3", "1"], ["R4", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"], ["R4", "2"]]}]
    return {"parts": parts, "nets": nets}


def test_plan_sheets_keeps_a_flat_spec_flat_and_reports_why_it_did_not_split():
    from kicad_mcp.authoring.project_builder_stages import _plan_sheets
    o = _BuildOptions(auto_split=False)
    _, circuit, _, _ = _parse_and_gate(o, SPEC)
    out, hierarchical, info = _plan_sheets(o, circuit, None)
    assert hierarchical is False and info["applied"] is False
    assert info["skipped_reason"] == "auto_split=False" and info["warnings"] == []
    assert [p.ref for p in out.parts] == ["R1", "R2"]


def test_plan_sheets_partitions_two_subsystems_only_when_no_part_names_a_sheet():
    from kicad_mcp.authoring.project_builder_stages import _plan_sheets
    o = _BuildOptions()
    _, circuit, _, _ = _parse_and_gate(o, _flat_two_subsystems())
    out, hierarchical, info = _plan_sheets(o, circuit, None)
    assert info["applied"] is True and info["skipped_reason"] is None
    sheets = {p.sheet for p in out.parts}
    assert hierarchical == (len(sheets) > 1 and None not in sheets)
    # author intent wins: every part on the SAME named sheet is never split (SR-338)
    spec = _flat_two_subsystems()
    for p in spec["parts"]:
        p["sheet"] = "main"
    _, circuit2, _, _ = _parse_and_gate(o, spec)
    out2, hier2, info2 = _plan_sheets(o, circuit2, None)
    assert hier2 is False and info2["skipped_reason"] == "author_explicit_single_sheet"
    assert {p.sheet for p in out2.parts} == {"main"}


def test_plan_sheets_reattaches_the_board_config_the_rebuild_dropped():
    from kicad_mcp.authoring.project_builder_stages import _plan_sheets
    spec = {**_flat_two_subsystems(), "board": {"layers": 2, "width_mm": 30, "height_mm": 30}}
    o = _BuildOptions()
    _, circuit, _, _ = _parse_and_gate(o, spec)
    out, _, _ = _plan_sheets(o, circuit, circuit.board)
    assert out.board is not None and out.board.layers == circuit.board.layers


# --- stages 5-8: the schematic emits, the ONE board tail, the scans, the two result shapes --

def _single_sheet_pipeline(tmp_path, spec=None, **kw):
    """Run the stages up to the board emit on a single-sheet build."""
    from silkrein.authoring.authoring import ground_pour_default

    from kicad_mcp.authoring.project_builder_recipes import _compile_layout_recipes
    from kicad_mcp.authoring.project_builder_stages import (
        _emit_board,
        _emit_schematic_single,
        _plan_sheets,
        _project_rules,
    )
    spec = spec or SPEC
    o = _BuildOptions(project_name="p", **kw)
    o, sd, warns, gd = _resolve_engine(o, spec)
    o, circuit, topo, iso = _parse_and_gate(o, spec)
    # #163: the ground-pour stage sits on either side of the recipes, as in build_project.
    o, pour = ground_pour_default.resolve(o, circuit, topo)
    o, recipes = _compile_layout_recipes(o, circuit)
    recipes = ground_pour_default.with_default_pour_spec(o, recipes, pour)
    rules = _project_rules(o, tmp_path, circuit, iso, recipes.width_overrides)
    circuit, hierarchical, info = _plan_sheets(o, circuit, rules.board_cfg)
    assert not hierarchical
    sch, reuse = _emit_schematic_single(o, circuit, spec, gd, rules.sch_path)
    board = _emit_board(o, circuit, rules, recipes, iso, sch["sheet_uuid"], None)
    return o, circuit, rules, recipes, iso, topo, sch, reuse, board, sd, warns, info


def test_emit_schematic_single_reports_why_it_did_or_did_not_reuse(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _emit_schematic_single
    o, circuit, rules = _single_sheet_pipeline(tmp_path)[:3]
    _, _, _, gd = _resolve_engine(o, SPEC)
    assert _emit_schematic_single(o, circuit, SPEC, gd, rules.sch_path)[1] is None   # not asked
    o2 = _BuildOptions(project_name="p", reuse_schematic=True)
    sch, reuse = _emit_schematic_single(o2, circuit, SPEC, SPEC, rules.sch_path)
    assert reuse == {"schematic_reused": True, "reason": "netlist_hash matches the lock"}
    assert sch["placed_refs"] == [] and sch["preserved_refs"] == ["R1", "R2"]   # SR-1231
    changed = {**SPEC, "nets": SPEC["nets"][:1]}
    _, circuit2, _, _ = _parse_and_gate(o2, changed)
    _, reuse2 = _emit_schematic_single(o2, circuit2, changed, changed, rules.sch_path)
    assert reuse2["schematic_reused"] is False and "netlist changed" in reuse2["reason"]
    _, reuse3 = _emit_schematic_single(o2, circuit, SPEC, SPEC, tmp_path / "none.kicad_sch")
    assert reuse3 == {"schematic_reused": False, "reason": "no schematic in out_dir yet"}


def test_emit_board_writes_the_project_and_board_and_no_dru_without_a_rule(tmp_path):
    run = _single_sheet_pipeline(tmp_path)
    rules, recipes, board = run[2], run[3], run[8]
    assert rules.pro_path.is_file() and rules.pcb_path.is_file()
    assert board.pro_result["path"] == str(rules.pro_path)
    assert board.pcb_result["path"] == str(rules.pcb_path)
    assert board.dru_path is None and board.xtalk_report == {}
    assert recipes.report == {}                                     # nothing stamped, nothing said


def test_emit_board_takes_the_multi_sheet_sub_sheets_into_the_project_file(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _emit_board
    o, circuit, rules, recipes, iso, _, sch = _single_sheet_pipeline(tmp_path)[:7]
    plain = rules.pro_path.read_text()
    subs = [("11111111-2222-3333-4444-555555555555", "power")]
    _emit_board(o, circuit, rules, recipes, iso, sch["sheet_uuid"], subs)
    with_subs = rules.pro_path.read_text()
    assert with_subs != plain and "power" in with_subs
    _emit_board(o, circuit, rules, recipes, iso, sch["sheet_uuid"], None)
    assert rules.pro_path.read_text() == plain                      # None == omitted


def test_scan_and_grade_returns_the_four_lethal_scans_and_the_isolation_verdict(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _scan_and_grade
    o, circuit, rules, _, iso, topo, sch, _, board = _single_sheet_pipeline(tmp_path)[:9]
    lethal, iso_report = _scan_and_grade(o, rules.out, topo, iso, rules.iso_superseded,
                                         board.dru_path, board.pro_result["path"],
                                         circuit=circuit, root_sch=sch["path"], sch_result=sch)
    assert set(lethal) == {"wire_on_pin", "net_merge", "visual_short", "wire_on_body",
                           "other",                                 # SR-2054
                           "netlist_partition",                     # SR-1868
                           "wires_across_flags",                    # SR-2434
                           "stacked_symbols"}                       # SR-2563
    assert lethal["stacked_symbols"] == {"total": 0, "items": []}
    # exported once, reused — every key build_sch reported, as it reported it; the stage
    # adds the name half (SR-1974), which was not handed in here and says so
    assert sch["netlist_partition"].items() <= lethal["netlist_partition"].items()
    assert lethal["netlist_partition"]["ok"] is True
    assert lethal["netlist_partition"]["names_checked"] is False
    assert iso_report["ok"] is True


def test_single_sheet_result_carries_every_key_the_old_dict_had(tmp_path):
    from kicad_mcp.authoring.project_builder_stages import _scan_and_grade, _single_sheet_result
    o, circuit, rules, recipes, iso, topo, sch, reuse, board, sd, warns, info = \
        _single_sheet_pipeline(tmp_path, lever_budget_seconds=3600.0)
    lethal, iso_report = _scan_and_grade(o, rules.out, topo, iso, rules.iso_superseded,
                                         board.dru_path, board.pro_result["path"],
                                         circuit=circuit, root_sch=sch["path"], sch_result=sch,
                                         net_names=board.net_names)
    r = _single_sheet_result(
        o, circuit=circuit, out=rules.out, sheet_uuid=sch["sheet_uuid"], strict_defaults=sd,
        iso_report=iso_report, sch_result=sch, reuse=reuse, board=board, lethal=lethal,
        recipe_report=recipes.report, auto_split_info=info, lever_budget_warnings=warns,
        objective_warnings=recipes.objective_warnings)
    assert {"ok", "engine", "strict_defaults", "isolation_ok", "isolation", "out_dir",
            "sheet_uuid", "files", "part_count", "net_count", "preserved_refs", "placed_refs",
            "lethal_wire_on_pin", "lethal_net_merge", "lethal_visual_short",
            "lethal_wire_on_body", "netlist_partition", "layout_recipes", "silk_pin_labels",
            "auto_split", "warnings"} <= set(r)
    assert r["engine"] == "sch_gd" and r["files"]["dru"] is None and r["part_count"] == 2
    assert r["lever_selection"]                          # SR-708: sch_gd reports the selection
    assert "schematic_reused" not in r and "crosstalk" not in r  # absent unless asked — shape kept
    # the whole pipeline agrees with the stages run by hand
    full = pb.build_project(SPEC, tmp_path / "full", project_name="p",
                            lever_budget_seconds=3600.0)
    # SR-3277: a budgeted ``lever_selection`` carries measured seconds, which differ
    # between two builds; what the search did and picked does not.
    skip = ("out_dir", "files", "sheet_uuid", "lever_selection")
    same = {k: v for k, v in full.items() if k not in skip}
    # the caption pass is a stage of its own (``caption_stage``), not one run by hand here
    assert same.pop("captions")["applied"] is True
    # #366: so is the choice of the engine (``rule_sheet_stage``); a budget is the search's
    assert same.pop("sheet_layout") == {"asked": "auto", "drawn_by": "search",
                                        "reason": "lever_budget_seconds is set"}
    # SR-3512: the pipeline's last step asks KiCad to load the board; no stage adds that.
    assert "board_load" not in r
    r = pb._finished(board, r)
    assert r["board_load"] == {"checked": True, "ok": True, "tool": "kicad-cli pcb export pos"}
    assert "schematic_overrides" not in r                # #403: added after _finished
    r = pb.with_schematic_overrides(SPEC, r)
    # #366: what the build checked, added when nothing is left to write.
    r = pb.BuildChecks(SPEC, None).add(pb.with_unread_sheets(r, []), {})
    assert same == {k: v for k, v in r.items() if k not in skip}
    stable = ("ran", "reason", "parts", "combo", "budget_seconds", "candidates_run",
              "candidates_run_combos", "stop_reason")
    assert ({k: full["lever_selection"][k] for k in stable}
            == {k: r["lever_selection"][k] for k in stable})
