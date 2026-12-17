"""#162 — the opt-in board-placer passes: cluster by function, re-seat a far decoupler.

``placement_prefs.group_by: "function"`` and ``placement_prefs.reseat_decouplers``
are both off by default. These tests hold:

* the default is untouched (same poses, no new report key);
* the keys are validated at parse;
* the grouping rules (declared label, hub, minor hub, follower vote,
  ``decouples``, chain, unattached) and that a tie does not move with the hash
  seed;
* on the 17-part ``sensor_node`` spec that showed the defect: parts land with
  their sheet, the LED's resistor and the pull-ups are near what they serve,
  the power entry is near the regulator, and the board is still legal;
* a far decoupler is re-seated inside the bound, and one with no legal pose
  says what is in the way.
"""
from __future__ import annotations

import copy
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.layout.authoring.pcb import placer_function_groups as fg

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import parse_spec

FIXTURE = Path(__file__).parent / "fixtures" / "placement_162" / "sensor_node.spec.json"


def _spec(prefs=None) -> dict:
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if prefs is not None:
        spec["placement_prefs"] = prefs
    return spec


@pytest.fixture(scope="module")
def placements():
    return {name: place_board(parse_spec(_spec(prefs))) for name, prefs in {
        "base": None,
        "role": {"group_by": "role"},
        "function": {"group_by": "function"},
        "reseat": {"reseat_decouplers": True},
        "both": {"group_by": "function", "reseat_decouplers": True},
    }.items()}


def _pad(pl, circuit, ref, num):
    part = next(p for p in circuit.parts if p.ref == ref)
    return geom.pad_world_positions(
        part, at=pl.positions[ref], rot_deg=pl.rotations[ref])[num]


def _pad_dist(pl, a, b):
    circuit = parse_spec(_spec())
    return math.dist(_pad(pl, circuit, *a), _pad(pl, circuit, *b))


def _legal(pl) -> bool:
    return not pl.score.courtyard_overlaps and not pl.score.off_board_parts


# --- parse ---------------------------------------------------------------------

def test_prefs_parse_and_default_off():
    assert parse_spec(_spec()).placement_prefs is None
    prefs = parse_spec(
        _spec({"group_by": "function", "reseat_decouplers": True})).placement_prefs
    assert (prefs.group_by, prefs.reseat_decouplers) == ("function", True)
    plain = parse_spec(_spec({"density": "compact"})).placement_prefs
    assert (plain.group_by, plain.reseat_decouplers) == (None, False)


@pytest.mark.parametrize("prefs, needle", [
    ({"group_by": "sheet"}, "group_by"),
    ({"reseat_decouplers": "yes"}, "reseat_decouplers"),
])
def test_prefs_reject_bad_values(prefs, needle):
    with pytest.raises(ValueError, match=needle):
        parse_spec(_spec(prefs))


# --- the default is untouched ----------------------------------------------------

def test_default_and_role_are_the_same_board(placements):
    base, role = placements["base"], placements["role"]
    assert base.positions == role.positions and base.rotations == role.rotations
    for key in ("function_groups", "decoupler_reseat"):
        assert key not in base.report and key not in role.report
    assert set(base.report["clusters"]) >= {"decoupling", "passive"}     # by role


# --- grouping rules --------------------------------------------------------------

def _part(ref, **kw):
    return SimpleNamespace(ref=ref, subsystem=None, sheet=None, decouples=None, **kw)


def _net(name, *nodes):
    return SimpleNamespace(name=name, nodes=[tuple(n.split(".")) for n in nodes])


def test_assign_groups_rules():
    parts = [_part(r) for r in ("U1", "U2", "Q1", "R1", "R2", "R3", "D1", "C1", "C2", "C9")]
    parts[7].decouples = "U2.6"                       # C1
    nets = [
        _net("GND", "U1.1", "U2.1", "Q1.2", "C1.2", "C2.2", "D1.1", "C9.2"),
        _net("+3V3", "U1.2", "U2.6", "C1.1", "C2.1", "R3.1", "C9.1"),
        _net("A", "U1.3", "R1.1"), _net("B", "U1.4", "R1.2"),
        _net("C", "U1.5", "U2.2"), _net("D", "U1.6", "U2.3"), _net("E", "U2.4", "U2.5"),
        _net("GATE", "U1.7", "Q1.1"), _net("DRAIN", "Q1.3", "R2.1"), _net("LOAD", "R2.2", "U2.7"),
        _net("LED_A", "R3.2", "D1.2"),
    ]
    group_of, how = fg.assign_groups(parts, nets)
    assert (group_of["U1"], how["U1"]) == ("U1", "hub")
    assert (group_of["U2"], how["U2"]) == ("U2", "hub")
    assert (group_of["Q1"], how["Q1"]) == ("U1", "minor_hub")       # GATE reaches U1
    assert (group_of["R1"], how["R1"]) == ("U1", "net")
    assert how["R2"] == "net" and group_of["R2"] in ("U1", "U2")      # DRAIN -> U1, LOAD -> U2
    assert group_of["R2"] == "U1"                                    # a tie: the group formed first
    assert (group_of["C1"], how["C1"]) == ("U2", "decouples")
    assert (group_of["R3"], group_of["D1"]) == ("fn_R3", "fn_R3") and how["D1"] == "chain"
    assert (group_of["C2"], how["C2"]) == ("misc", "unattached")


def test_declared_label_wins_and_subsystem_beats_sheet():
    parts = [_part("U1"), _part("R1"), _part("R2")]
    parts[0].sheet, parts[1].sheet, parts[1].subsystem = "mcu", "mcu", "reset"
    nets = [_net("A", "U1.1", "R1.1", "R2.1"), _net("B", "U1.2", "U1.3", "U1.4", "U1.5")]
    group_of, how = fg.assign_groups(parts, nets)
    assert group_of == {"U1": "mcu", "R1": "reset", "R2": "mcu"}
    assert how == {"U1": "declared", "R1": "declared", "R2": "net"}


def test_one_follower_per_pin():
    parts = [_part(r) for r in ("U1", "R1", "SW1")]
    nets = [_net("RESET", "U1.1", "R1.2", "SW1.1"), _net("X", "U1.2", "U1.3", "U1.4", "U1.5")]
    group_of, _ = fg.assign_groups(parts, nets)
    assert fg.served_pins(parts, nets, group_of) == {"R1": "U1.1"}


def test_grouping_does_not_move_with_the_hash_seed(tmp_path):
    """A tie in the vote was once broken by set order: U1 held 21 parts under
    one seed and 25 under another."""
    spec = (Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792"
            / "specs" / "rs485_node.spec.json")
    code = (
        "import json, sys, kicad_mcp\n"
        "from kicad_mcp.authoring.pcb_writer import parse_spec\n"
        "from silkroute.layout.authoring.pcb.placer_function_groups import assign_groups\n"
        "c = parse_spec(json.load(open(sys.argv[1])))\n"
        "print(json.dumps(assign_groups([p for p in c.parts if p.role != 'connector'], c.nets)[0],"
        " sort_keys=True))\n")
    seen = set()
    for seed in ("1", "2", "3"):
        env = dict(os.environ, PYTHONHASHSEED=seed,
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        seen.add(subprocess.run([sys.executable, "-c", code, str(spec)], env=env, check=True,
                                capture_output=True, text=True).stdout)
    assert len(seen) == 1


# --- sensor_node: the board the issue measured -----------------------------------

def test_function_groups_follow_the_sheets(placements):
    rep = placements["function"].report
    assert rep["clusters"] == {
        "power": ["U1", "C1", "C2", "D1", "R1"],
        "mcu": ["U2", "C3", "R2", "SW1"],
        "sensor": ["U3", "C4", "C5", "R3", "R4"],
    }
    assert rep["cluster_order"][0] == "power"                 # input rail first
    assert rep["function_groups"]["ordered_by"] == "power_flow"
    assert rep["function_groups"]["serves"] == {"R2": "U2.1", "R3": "U3.3", "R4": "U3.4"}


def test_followers_land_near_what_they_serve(placements):
    base, fn = placements["base"], placements["function"]
    assert _legal(base) and _legal(fn)
    for a, b, bound in ((("R1", "2"), ("D1", "2"), 5.0),      # LED and its series resistor
                        (("R2", "2"), ("U2", "1"), 5.0),      # reset pull-up
                        (("R3", "2"), ("U3", "3"), 5.0),      # I2C pull-ups
                        (("R4", "2"), ("U3", "4"), 6.0)):
        assert _pad_dist(fn, a, b) < bound < _pad_dist(base, a, b), (a, b)
    # power entry -> regulator: the input rail no longer crosses the board
    assert _pad_dist(fn, ("J1", "1"), ("U1", "1")) < 8.0 < _pad_dist(base, ("J1", "1"), ("U1", "1"))
    assert fn.score.hpwl < base.score.hpwl


# --- re-seating a far decoupler --------------------------------------------------

def test_reseat_brings_every_cap_inside_the_bound(placements):
    base = placements["base"]
    assert sorted(base.report["decouplers_far"]) == ["C1", "C3", "C4"]
    for name in ("reseat", "both"):
        pl = placements[name]
        done = pl.report["decoupler_reseat"]
        assert pl.report["decouplers_far"] == {} and not done["blocked"], name
        assert _legal(pl), name
        for ref, row in done["reseated"].items():
            assert row["distance_mm"] < 3.0 < row["from_mm"]
            assert pl.report["decoupler_distances"][ref]["distance_mm"] == row["distance_mm"]
    assert sorted(placements["reseat"].report["decoupler_reseat"]["reseated"]) == ["C1", "C3", "C4"]
    # only the far caps moved
    moved = {r for r in base.positions if base.positions[r] != placements["reseat"].positions[r]}
    assert moved == {"C1", "C3", "C4"}


def test_a_cap_with_no_legal_pose_says_what_is_in_the_way(placements):
    base = placements["base"]
    circuit = parse_spec(_spec())
    cfg = BoardPlacerConfig()
    for kw, needle in (
        # an outline that holds only the cap: no pose near the pin is on the board
        ({"outline": geom.courtyard_rect_world(
            next(p for p in circuit.parts if p.ref == "C1"), at=base.positions["C1"],
            rot_deg=base.rotations["C1"])}, "outline"),
        ({"outline": tuple(base.outline_bbox), "pinned": frozenset({"C1"})}, "held"),
    ):
        positions, rotations = dict(base.positions), dict(base.rotations)
        out = fg.reseat_far_decouplers(
            [p for p in circuit.parts if p.ref in ("U1", "C1")],
            positions, rotations, circuit.nets, cfg=cfg, **kw)
        assert not out["reseated"] and needle in out["blocked"]["C1"]["reason"]
        assert positions["C1"] == base.positions["C1"]


def test_build_project_reports_it_and_the_board_is_legal(tmp_path):
    from silkroute.layout.authoring.pcb.placement_check import check_placement

    from kicad_mcp.authoring import build_project
    spec = _spec({"group_by": "function", "reseat_decouplers": True})
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="sensor_node", schematic=False)
    assert res["ok"]
    placement = res["placement"]
    assert placement["function_groups"]["groups"] == 3
    assert placement["decouplers_far"] == {}
    assert not any("decouplers_far" in w for w in res["warnings"])
    chk = check_placement(tmp_path / "sensor_node.kicad_pcb", spec=spec, run_drc=False)
    counts = chk["counts"]
    assert (counts["courtyard_overlaps"], counts["pad_conflicts"], counts["outside_outline"],
            counts["pth_in_courtyard"], counts["decouplers_far"]) == (0, 0, 0, 0, 0)


def test_the_global_arm_is_not_reseated():
    """#221: the re-seat is a cascade stage. The global arm's poses come out of
    a relaxation; an asked-for re-seat used to run there too, and changed which
    arm a tight outline fell back to."""
    from kicad_mcp.authoring.pcb.board_placer import placer_config
    cfg = placer_config("global")
    assert cfg.global_place
    on = place_board(parse_spec(_spec({"reseat_decouplers": True})), config=cfg)
    off = place_board(parse_spec(_spec()), config=cfg)
    # the fixture must stay on the global arm and have a far cap, or this
    # compares nothing
    assert not off.report["global_place"].get("fell_back_to"), off.report["global_place"]
    assert off.report["decouplers_far"]
    assert on.positions == off.positions and on.rotations == off.rotations
    assert "decoupler_reseat" not in on.report
