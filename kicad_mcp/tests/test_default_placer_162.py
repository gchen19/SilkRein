"""#162: which placer a build uses when nobody chose one, and what it says about it."""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb import default_placer
from silkrein.layout.authoring.pcb.board_emit import plan_board
from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig, placer_config
from silkrein.layout.authoring.pcb.default_placer import place_default, within_budget
from silkrein.layout.authoring.pcb.floorplan import from_circuit
from silkrein.layout.authoring.pcb.placer_types import CASCADE
from silkrein.layout.authoring.pcb_writer import parse_spec

R0603 = "Resistor_SMD:R_0603_1608Metric"


def _spec(**more) -> dict:
    """A chain of four resistors on a board of 20 x 15 mm."""
    parts = [
        {"ref": f"R{i}", "value": "1k", "symbol": "Device:R", "footprint": R0603}
        for i in range(1, 5)
    ]
    nets = [{"name": f"N{i}", "nodes": [[f"R{i}", "2"], [f"R{i + 1}", "1"]]} for i in range(1, 4)]
    return {"parts": parts, "nets": nets, "board": {"size_mm": [20, 15]}, **more}


def _place(spec, **kw):
    _, placement, told = place_default(parse_spec(spec), **kw)
    return placement.report["placer"], told


def test_a_board_with_a_size_gets_the_floorplan():
    placer, told = _place(_spec())
    assert placer == {"used": "floorplan", "why": "it is the default"}
    assert told == []


def _back(spec):
    spec["parts"][0]["layer"] = "B.Cu"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda s: s.pop("board"), "no board size"),
        (lambda s: s["board"].update(backside_decouplers=True), "backside_decouplers"),
        (lambda s: s["board"].update(silk_references="library"), 'silk_references is "library"'),
        (lambda s: s.update(placement_prefs={"density": "spaced"}), "density"),
        (lambda s: s.update(placement_prefs={"group_by": "function"}), "group_by"),
        (_back, "on the back: R1"),
    ],
)
def test_what_only_the_cascade_has_keeps_the_cascade_quietly(change, why):
    spec = _spec()
    change(spec)
    placer, told = _place(spec)
    assert placer["used"] == "cascade"
    assert why in placer["why"]
    assert told == []


def test_a_compact_density_is_what_the_floorplan_does():
    spec = _spec(placement_prefs={"density": "compact"})
    board = plan_board(parse_spec(spec), "b.kicad_pcb", place_board=True)
    assert board.placement_report["placer"]["used"] == "floorplan"
    assert board.placement_report["options_not_used"] == [] and board.warnings_out == []


@pytest.mark.parametrize("config", [CASCADE, BoardPlacerConfig(), placer_config("global")])
def test_a_chosen_placer_is_the_one_that_runs(config):
    placer, told = _place(_spec(), config=config)
    assert placer["used"] == "cascade"
    assert told == []


def test_the_names_of_the_tools_option():
    assert placer_config() is None
    assert placer_config("auto") is None
    assert placer_config("cascade") is CASCADE
    assert placer_config("auto", refine=True).refine is True


def test_a_board_with_nothing_left_to_place_keeps_the_cascade():
    spec = _spec()
    for n, part in enumerate(spec["parts"]):
        part["pcb_at_mm"] = [4 + 4 * n, 7]
    report = plan_board(spec, "x.kicad_pcb", place_board=True).placement_report
    assert report["placer"] == {"used": "cascade", "why": "every part has its position already"}
    del spec["parts"][0]["pcb_at_mm"]
    report = plan_board(spec, "x.kicad_pcb", place_board=True).placement_report
    assert report["placer"]["used"] == "floorplan"


def test_both_placers_report_what_was_asked_of_them_in_one_shape():
    held = {
        "R1": Constraint(ref="R1", x_mm=5.0, y_mm=5.0, lock=True),
        "R2": Constraint(ref="R2", region=(8.0, 2.0, 18.0, 12.0)),
    }
    asked = Constraints(version=1, path=None, fixed=held)
    for config, used in ((None, "floorplan"), (CASCADE, "cascade")):
        _, placed, _ = place_default(parse_spec(_spec()), constraints=asked, config=config)
        assert placed.report["placer"]["used"] == used
        assert placed.report["locked_anchors"] == {"R1": [5.0, 5.0]}
        assert placed.report["regions"] == {"R2": [8.0, 2.0, 18.0, 12.0]}


def test_a_recipes_anchor_keeps_the_cascade():
    anchor = Constraint(ref="R1", relative_to="R2", max_dist_mm=3.0, reason="recipe: X1")
    placer, _ = _place(_spec(), constraints=Constraints(version=1, path=None, fixed={"R1": anchor}))
    assert placer == {"used": "cascade", "why": "a layout recipe says where parts go"}


def test_a_rotation_alone_is_not_dropped():
    """The floorplan has no place for it, so it does not place the board; and it says why."""
    spec = _spec()
    spec["parts"][0]["pcb_rotation_deg"] = 90
    bp = plan_board(spec, "x.kicad_pcb", place_board=True)
    assert bp.placement_report["placer"]["used"] == "cascade"
    assert "R1: rotation_deg without a position" in bp.placement_report["placer"]["why"]
    assert next(p for p in bp.circuit.parts if p.ref == "R1").pcb_rotation_deg == 90


def test_a_budget_too_short_for_it_keeps_the_cascade():
    with within_budget(10):
        placer, _ = _place(_spec())
    assert placer["used"] == "cascade"
    assert "build_budget_seconds=10" in placer["why"]
    with within_budget(100):
        assert _place(_spec())[0]["used"] == "floorplan"


def _searches(monkeypatch):
    """Counts the searches, each of few moves: one entry for each start of one."""
    from importlib import import_module

    runs, real = [], from_circuit.solve
    run = import_module("silkrein.layout.authoring.pcb.floorplan.solve").Annealer.run

    def counted(self, moves, **more):
        runs.append(moves)
        return run(self, moves, **more)

    monkeypatch.setattr(from_circuit.Annealer, "run", counted)
    monkeypatch.setattr(from_circuit, "solve", lambda *a, **k: real(*a, moves=300, starts=1, **k))
    monkeypatch.setattr(from_circuit, "_SOLVED", type(from_circuit._SOLVED)())
    return runs


def _searched_again_for_a_clearance():
    """R2 belongs between R1 and R3, where a hole is that asks for 0.8 mm."""
    spec = _spec()
    at = {"R1": [6, 7.5], "R3": [14, 7.5], "R4": [18, 3]}
    for part in spec["parts"]:
        if part["ref"] in at:
            part["pcb_at_mm"] = at[part["ref"]]
    hole = {"at_mm": [10, 7.5], "diameter_mm": 2}
    spec["board"].update(mounting_holes=[hole], design_rules={"min_hole_clearance_mm": 0.8})
    return spec


def _searched_again_for_its_corners():
    """The header has to be on the left edge and takes nearly all of it."""
    spec = _spec(board={"size_mm": [50, 40]})
    row = "Connector_PinHeader_2.54mm:PinHeader_1x14_P2.54mm_Vertical"
    spec["parts"].append({"ref": "J1", "value": "x", "footprint": row, "edge": "left"})
    spec["nets"][0]["nodes"].append(["J1", "1"])
    hole = "MountingHole:MountingHole_3.2mm_M3"
    spec["parts"] += [{"ref": f"H{n}", "value": "M3", "footprint": hole} for n in range(1, 5)]
    return spec


@pytest.mark.parametrize("spec", [_searched_again_for_a_clearance, _searched_again_for_its_corners])
def test_a_budget_covers_every_search_of_a_board(spec, monkeypatch):
    """#1271: it allowed for one, and such a board was searched up to four times."""
    runs = _searches(monkeypatch)
    placer, told = _place(spec())
    assert placer["used"] == "floorplan" and told == []
    needed = len(runs)
    assert needed >= 2
    from_circuit._SOLVED.clear()
    runs.clear()
    with within_budget(80):  # a quarter of it is one search of up to ten parts
        placer, told = _place(spec())
        first = len(runs)
        assert _place(spec())[0] == placer  # a build places its board up to three times
    assert first == len(runs) == 1
    assert placer["used"] == "cascade"
    assert "build_budget_seconds=80 leaves no time for another floorplan" in placer["why"]
    assert len(told) == 1 and placer["why"] in told[0]
    from_circuit._SOLVED.clear()
    runs.clear()
    with within_budget(80 * needed):
        assert _place(spec())[0]["used"] == "floorplan"
    assert len(runs) == needed


def test_a_refused_board_goes_to_the_cascade_with_a_warning(monkeypatch):
    def refuse(*_a, **_k):
        bad = ["no edge has room"]
        raise from_circuit.BriefError(bad)

    monkeypatch.setattr(from_circuit, "place_by_brief", refuse)
    placer, told = _place(_spec())
    assert placer["used"] == "cascade"
    assert len(told) == 1
    assert "no edge has room" in told[0]


def test_a_crash_of_the_floorplan_does_not_end_the_build_and_is_not_hidden(monkeypatch):
    monkeypatch.setattr(from_circuit, "place_by_brief", lambda *_a, **_k: 1 / 0)
    placer, told = _place(_spec())
    assert placer["used"] == "cascade"
    assert "it failed" in placer["why"]
    assert any("ZeroDivisionError" in t for t in told)


def test_a_floorplan_that_is_not_legal_is_not_shipped(monkeypatch):
    real = from_circuit.place_by_brief

    def stacked(circuit, constraints=None, **more):
        got = real(circuit, constraints, **more)
        got.positions["R1"] = got.positions["R2"]
        return got

    monkeypatch.setattr(from_circuit, "place_by_brief", stacked)
    placer, told = _place(_spec())
    assert placer["used"] == "cascade"
    assert "not legal" in told[0]


def test_a_placement_block_is_never_handed_to_the_cascade():
    with pytest.raises(from_circuit.BriefError):
        _place({**_spec(placement={}), "board": {}})
    assert _place(_spec(placement={}), config=CASCADE)[0]["used"] == "floorplan"


def test_one_board_is_solved_once(monkeypatch):
    calls = []
    real = from_circuit.solve
    monkeypatch.setattr(from_circuit, "solve", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(from_circuit, "_SOLVED", type(from_circuit._SOLVED)())
    first, second = (place_default(parse_spec(copy.deepcopy(_spec())))[1] for _ in range(2))
    assert len(calls) == 1
    assert first.positions == second.positions
    first.positions["R1"] = first.report["overlaps"] = None
    assert place_default(parse_spec(_spec()))[1].positions == second.positions
    place_default(parse_spec(_spec(board={"size_mm": [21, 15]})))
    assert len(calls) == 2


def test_a_plan_of_the_default_floorplan_is_judged_as_it_was_placed(tmp_path):
    from silkrein.layout.authoring.pcb.placement_plan import (
        apply_placement_plan,
        check_placement_plan,
        plan_placement,
    )

    out = tmp_path / "x.kicad_pcb"
    plan = plan_placement(_spec(), out, place_board=True)
    assert plan["placement"]["placer"]["used"] == "floorplan"
    assert apply_placement_plan(_spec(), plan)[0]["_by_shape"] is True
    again = check_placement_plan(_spec(), plan, out)
    assert again["ok"], again["errors"]
    assert again["placement"]["placer"] == plan["placement"]["placer"]
    cascade = plan_placement(_spec(), out, place_board=True, placer=CASCADE)
    assert "_by_shape" not in apply_placement_plan(_spec(), cascade)[0]


def test_the_build_says_which_placer_ran_and_asks_for_no_density():
    bp = plan_board(_spec(), "x.kicad_pcb", place_board=True)
    assert bp.placement_report["placer"]["used"] == "floorplan"
    assert not any("density" in w for w in bp.warnings_out)
    bp = plan_board(_spec(), "x.kicad_pcb", place_board=True, placer=CASCADE)
    assert any("density" in w for w in bp.warnings_out)


def test_it_does_not_take_a_circuit_larger_than_it_was_measured_on(monkeypatch):
    monkeypatch.setattr(default_placer, "MAX_PARTS", 3)
    assert "4 parts" in _place(_spec())[0]["why"]


def test_a_terminal_the_floorplan_sent_to_an_edge_is_named_when_its_wire_side_is_unknown():
    from silkrein.layout.authoring.pcb.terminal_facing import edge_facing_warnings

    spec = _spec()
    spec["parts"][0]["ref"] = "J1"
    spec["nets"][0]["nodes"][0][0] = "J1"
    circuit, placement, _ = place_default(parse_spec(spec))
    assert "J1" in placement.report["connector_arrangement"]["edges"]
    assert edge_facing_warnings(circuit, None, placement.report) == []
    name = "TerminalBlock_Dinkle:TerminalBlock_Dinkle_DT-55-B01X-02_P10.00mm"
    parts = [replace(p, footprint=name) if p.ref == "J1" else p for p in circuit.parts]
    (said,) = edge_facing_warnings(replace(circuit, parts=parts), None, placement.report)
    assert "J1" in said


def test_refine_counts_beside_the_cascade_asked_for_by_name():
    board = plan_board(parse_spec(_spec()), "b.kicad_pcb", place_board=True,
                       placer=CASCADE, refine=True)
    assert board.placement_report["placer"]["used"] == "cascade"
    assert board.placement_report["refine"]["enabled"] is True


def test_a_build_with_a_short_budget_and_its_plan_choose_the_same_placer(tmp_path):
    from silkrein.authoring.authoring import build_project
    from silkrein.authoring.authoring.placement_plan_project import plan_project_placement

    opts = {"schematic": False, "place_board": True, "build_budget_seconds": 12}
    built = build_project(_spec(), str(tmp_path / "a"), project_name="b", **opts)
    plan = plan_project_placement(_spec(), str(tmp_path / "p"), project_name="b", **opts)
    for placed in (built["placement"], plan["placement"]):
        assert placed["placer"]["used"] == "cascade"
        assert "build_budget_seconds=12" in placed["placer"]["why"]


def _with_plug(ref, footprint, **more):
    spec = _spec()
    spec["parts"].append({"ref": ref, "value": "plug", "footprint": footprint, **more})
    spec["nets"][0]["nodes"].append([ref, "1"])
    spec["nets"][2]["nodes"].append([ref, "2"])
    spec["board"]["size_mm"] = [40, 30]
    return spec


MKDS = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"


def test_a_part_the_spec_calls_a_connector_goes_to_an_edge_whatever_its_name():
    _, placement, _ = place_default(parse_spec(_with_plug("TB1", MKDS, role="connector")))
    assert placement.report["placer"]["used"] == "floorplan"
    assert "TB1" in placement.report["connector_arrangement"]["edges"]


def test_an_area_in_the_sidecar_beats_the_edge_nobody_named():
    circuit = parse_spec(_with_plug("J1", MKDS, role="edge_connector"))
    area = Constraint(ref="J1", region=(15, 5, 39, 25))
    _, placement, told = place_default(circuit, constraints=Constraints(1, "", {"J1": area}))
    assert placement.report["placer"]["used"] == "floorplan" and told == []
    assert all(row["met"] for row in placement.report["constraints"])


def test_an_unedited_plan_breaks_no_rule_the_board_kept(tmp_path):
    from silkrein.layout.authoring.pcb.placement_plan import check_placement_plan, plan_placement

    row = "Connector_PinHeader_2.54mm:PinHeader_1x08_P2.54mm_Vertical"
    spec = _with_plug("J2", row, pcb_at_mm=[3, 5], pcb_rotation_deg=0)
    spec["parts"].append({"ref": "J1", "value": "x", "footprint": row, "role": "edge_connector"})
    spec["nets"][1]["nodes"].append(["J1", "1"])
    out = tmp_path / "b.kicad_pcb"
    plan = plan_placement(spec, out, place_board=True)
    assert plan["placement"]["placer"]["used"] == "floorplan"
    assert not [w for w in plan["build_warnings"] if "not met" in w]
    again = check_placement_plan(spec, plan, out)
    assert not [w for w in again["build_warnings"] if "not met" in w]


def test_the_tool_holds_the_poses_of_the_spec_as_a_build_does(tmp_path):
    from kicad_mcp.server import place_board

    spec = _spec()
    for k, part in enumerate(spec["parts"]):
        part["pcb_at_mm"] = [4 + 4 * k, 7]
    got = place_board(spec, str(tmp_path / "b.kicad_pcb"))
    assert got["report"]["placer"] == {
        "used": "cascade", "why": "every part has its position already"}
    assert "pcb_pose_overridden" not in got["report"]
