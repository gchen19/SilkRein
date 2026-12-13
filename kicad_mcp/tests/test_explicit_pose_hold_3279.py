"""SR-3279 — ``place_board=True`` holds the board pose a spec gives a part.

The placer used to seed rotations from ``rotation_deg`` and overwrite every
part's ``pcb_at_mm`` / ``pcb_rotation_deg``: U1 at ``[130, 80]`` turned 90
produced the same board as U1 with no board pose, with no warning. Now such a
part is a hard anchor (``pcb_at_mm``) or starts at the asked rotation
(``pcb_rotation_deg`` alone), the other parts are still placed, and the result
says which parts were held.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkroute.core.constraints import Constraint, Constraints
from silkroute.layout.authoring.pcb.explicit_pose_hold import (
    check_held_poses,
    hold_explicit_poses,
)

from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_AT = re.compile(
    r'\(footprint "[^"]+"\s*\(layer "[^"]+"\)\s*(?:\(uuid [^)]+\)\s*)?\(at ([^)]+)\)'
    r'.*?\(property "Reference" "([^"]+)"', re.DOTALL)

_NETS = [
    {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"], ["C1", "1"]]},
    {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"]]},
    {"name": "DIS", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
    {"name": "THR", "nodes": [["U1", "6"], ["U1", "2"], ["R2", "2"], ["C2", "1"]]},
]
_AT_MM = {"U1": [100, 50], "R1": [90, 50], "R2": [90, 55], "C1": [110, 50], "C2": [110, 55]}
_FP = {"U1": ("NE555", "SOIC-8"), "R1": ("10k", "0603"), "R2": ("47k", "0603"),
       "C1": ("100n", "0603"), "C2": ("10n", "0603")}


def _spec(**per_ref) -> dict:
    parts = []
    for ref, (value, fp) in _FP.items():
        part = {"ref": ref, "value": value, "footprint": fp, "at_mm": _AT_MM[ref]}
        part.update(per_ref.get(ref, {}))
        parts.append(part)
    return {"parts": parts, "nets": _NETS}


def _poses(pcb: Path) -> dict[str, list[float]]:
    out = {}
    for at, ref in _AT.findall(pcb.read_text()):
        vals = [float(v) for v in at.split()]
        out[ref] = vals + [0.0] * (3 - len(vals))
    return out


def test_pcb_at_and_rotation_survive_place_board(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(_spec(U1={"pcb_at_mm": [130, 80], "pcb_rotation_deg": 90}),
                    pcb, place_board=True)
    poses = _poses(pcb)
    assert poses["U1"] == [130.0, 80.0, 90.0]
    held = res["placement"]["held_explicit_pose"]
    assert held["held_refs"] == ["U1"]
    assert held["not_kept"] == []
    assert "pcb_pose_overridden" not in res["placement"]
    assert not [w for w in res.get("warnings", []) if "did not keep" in w]


def test_unspecified_parts_are_still_placed(tmp_path):
    free = tmp_path / "free.kicad_pcb"
    build_pcb(_spec(), free, place_board=True)
    pinned = tmp_path / "pinned.kicad_pcb"
    build_pcb(_spec(U1={"pcb_at_mm": [130, 80], "pcb_rotation_deg": 90}),
              pinned, place_board=True)
    poses = _poses(pinned)
    # Every other part was placed (not left at its schematic at_mm) ...
    for ref in ("R1", "R2", "C1", "C2"):
        assert poses[ref][:2] != [float(v) for v in _AT_MM[ref]], ref
    # ... around U1: the arrangement differs from the unpinned board, and the
    # parts sit near U1, not where the free board put them.
    assert poses != _poses(free)
    for ref in ("R1", "R2", "C1", "C2"):
        dx, dy = poses[ref][0] - 130.0, poses[ref][1] - 80.0
        assert (dx * dx + dy * dy) ** 0.5 < 30.0, (ref, poses[ref])


def test_rotation_only_is_held_and_position_is_chosen(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(_spec(C2={"pcb_rotation_deg": 90}), pcb, place_board=True)
    poses = _poses(pcb)
    assert poses["C2"][2] == 90.0
    held = res["placement"]["held_explicit_pose"]
    assert held["held_refs"] == [] and held["rotation_held_refs"] == ["C2"]
    assert held["not_kept"] == []


def test_pcb_at_alone_keeps_the_schematic_rotation(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(U1={"pcb_at_mm": [130, 80], "rotation_deg": 0}), pcb, place_board=True)
    assert _poses(pcb)["U1"] == [130.0, 80.0, 0.0]


def test_no_explicit_pose_is_byte_identical_and_unreported(tmp_path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    res = build_pcb(_spec(), a, place_board=True)
    assert "held_explicit_pose" not in res["placement"]
    build_pcb(_spec(), b, place_board=True)
    assert a.read_text() == b.read_text()


def test_place_board_false_is_untouched():
    circuit = parse_spec(_spec(U1={"pcb_at_mm": [130, 80]}))
    extra, info = hold_explicit_poses(circuit, place_board=False,
                                      extra_constraints=None, out_path="x.kicad_pcb")
    assert extra is None and info is None


def test_recipe_anchor_wins_for_the_same_ref():
    circuit = parse_spec(_spec(U1={"pcb_at_mm": [130, 80]}, R1={"pcb_at_mm": [5, 5]}))
    recipe = Constraints(version=1, path=Path("x"), fixed={
        "U1": Constraint(ref="U1", x_mm=1.0, y_mm=2.0, reason="recipe")})
    extra, info = hold_explicit_poses(circuit, place_board=True,
                                      extra_constraints=recipe, out_path="x.kicad_pcb")
    assert extra.fixed["U1"].x_mm == 1.0
    assert extra.fixed["R1"].x_mm == 5.0
    assert info["held_refs"] == ["R1"]


def test_stacked_refs_keep_rotation_but_not_position():
    circuit = parse_spec(_spec(R1={"pcb_at_mm": [5, 5], "pcb_rotation_deg": 90},
                               R2={"pcb_at_mm": [5, 5]}))
    extra, info = hold_explicit_poses(circuit, place_board=True, extra_constraints=None,
                                      out_path="x.kicad_pcb",
                                      skip_position_refs=("R1", "R2"))
    assert info["held_refs"] == []
    assert info["rotation_held_refs"] == ["R1"]
    assert extra.fixed["R1"].x_mm is None and extra.fixed["R1"].rotation_deg == 90.0
    assert "R2" not in extra.fixed


def test_a_pose_not_kept_is_named():
    circuit = parse_spec(_spec(U1={"pcb_at_mm": [130, 80], "pcb_rotation_deg": 90}))
    _extra, info = hold_explicit_poses(circuit, place_board=True,
                                       extra_constraints=None, out_path="x.kicad_pcb")
    moved = parse_spec(_spec(U1={"pcb_at_mm": [10, 10], "pcb_rotation_deg": 90}))
    check_held_poses(info, moved)
    assert info["not_kept"] == ["U1"]


def test_parts_given_one_pcb_point_are_not_pinned_on_top_of_each_other():
    circuit = parse_spec(_spec(R1={"pcb_at_mm": [5, 5], "pcb_rotation_deg": 90},
                               R2={"pcb_at_mm": [5, 5]}, U1={"pcb_at_mm": [130, 80]}))
    extra, info = hold_explicit_poses(circuit, place_board=True, extra_constraints=None,
                                      out_path="x.kicad_pcb")
    assert info["held_refs"] == ["U1"]
    assert info["rotation_held_refs"] == ["R1"]
    assert extra.fixed["R1"].x_mm is None
    assert "R2" not in extra.fixed
