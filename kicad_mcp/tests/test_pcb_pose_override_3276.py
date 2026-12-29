"""SR-3276 — which spec fields pose the sheet, which place the board, and a warning
when the board placer does not keep a board pose the spec gave.

Agents turned footprints with ``rotation_deg`` and got a redrawn schematic; the
fields that place the board (``pcb_at_mm`` / ``pcb_rotation_deg``) were described
nowhere an agent reads. Since SR-3279 the placer HOLDS those fields, so the
warning is for the cases where a pose still is not kept. Two things are
protected here:

* the placer never drops an explicit ``pcb_`` pose silently — when a recipe or
  ``.constraints.json`` entry overrides it, or two parts share one point, the
  result names the parts — and stays quiet when it kept the pose or did not run;
* the tool descriptions say the same thing about these fields, where the client
  delivers it (the first 2000 characters).
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from silkrein.layout.authoring.pcb.pose_override import overridden_parts, override_warning

from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

REPO = Path(__file__).resolve().parents[2]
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


def _spec(positions: bool = True, **per_ref) -> dict:
    parts = []
    for ref, (value, fp) in _FP.items():
        part = {"ref": ref, "value": value, "footprint": fp}
        if positions:
            part["at_mm"] = _AT_MM[ref]
        part.update(per_ref.get(ref, {}))
        parts.append(part)
    return {"parts": parts, "nets": _NETS}


def _poses(pcb: Path) -> dict[str, list[float]]:
    return {ref: [float(v) for v in at.split()] for at, ref in _AT.findall(pcb.read_text())}


def _override_warnings(res: dict) -> list[str]:
    return [w for w in res.get("warnings", [])
            if "did not keep the pcb_at_mm / pcb_rotation_deg" in w]


_U1_POSED = {"U1": {"pcb_at_mm": [130, 80], "pcb_rotation_deg": 90}}


# --- the pose is held, so nothing is said (SR-3279) -----------------------------

def test_place_board_true_holds_the_board_pose_and_says_nothing(tmp_path):
    res = build_pcb(_spec(**_U1_POSED), tmp_path / "b.kicad_pcb", place_board=True)
    assert _poses(tmp_path / "b.kicad_pcb")["U1"] == [130.0, 80.0, 90.0]
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


def test_a_lone_pcb_at_and_a_lone_rotation_are_both_kept(tmp_path):
    res = build_pcb(_spec(U1={"pcb_at_mm": [130, 80]}, C2={"pcb_rotation_deg": 90}),
                    tmp_path / "b.kicad_pcb", place_board=True)
    poses = _poses(tmp_path / "b.kicad_pcb")
    assert poses["U1"][:2] == [130.0, 80.0]
    assert poses["C2"][2] == 90.0
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


def test_a_stacked_part_keeps_its_rotation(tmp_path):
    """``place_board`` unset: the placer runs only for parts stacked on one point.
    A stacked part's ``pcb_rotation_deg`` is kept, so nothing is said."""
    spec = _spec(positions=False, U1={"pcb_rotation_deg": 90},
                 C1={"at_mm": [110, 50]}, C2={"at_mm": [110, 55]})
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    assert res["placement"]["auto_placed"]["stacked_refs"] == ["U1", "R1", "R2"]
    assert _poses(tmp_path / "b.kicad_pcb")["U1"][2] == 90.0
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


# --- the warning fires when a pose still is not kept --------------------------

def test_the_place_board_tool_names_it_too(tmp_path):
    from silkrein.server.command.verdict import judge

    from kicad_mcp.server import place_board
    (tmp_path / "b.constraints.json").write_text(json.dumps(
        {"version": 1, "fixed": [{"ref": "U1", "x_mm": 120, "y_mm": 70, "rotation_deg": 0}]}))
    res = place_board(_spec(**_U1_POSED), str(tmp_path / "b.kicad_pcb"))
    assert res["report"]["pcb_pose_overridden"] == ["U1"] and len(_override_warnings(res)) == 1
    assert judge("place_board", res)[2] == 3


def test_a_constraint_that_moves_the_part_is_named(tmp_path):
    (tmp_path / "b.constraints.json").write_text(json.dumps(
        {"version": 1, "fixed": [{"ref": "U1", "x_mm": 120, "y_mm": 70, "rotation_deg": 0}]}))
    res = build_pcb(_spec(**_U1_POSED), tmp_path / "b.kicad_pcb", place_board=True)
    assert _poses(tmp_path / "b.kicad_pcb")["U1"][:2] == [120.0, 70.0]
    assert res["placement"]["pcb_pose_overridden"] == ["U1"]
    (warning,) = _override_warnings(res)
    assert "on: U1." in warning
    assert "place_board=False" in warning
    assert ".constraints.json" in warning


def test_two_parts_given_one_point_are_placed_apart_and_named(tmp_path):
    res = build_pcb(_spec(R1={"pcb_at_mm": [130, 80]}, R2={"pcb_at_mm": [130, 80]}),
                    tmp_path / "b.kicad_pcb", place_board=True)
    poses = _poses(tmp_path / "b.kicad_pcb")
    assert poses["R1"][:2] != poses["R2"][:2]
    assert "held_explicit_pose" not in res["placement"]  # neither is pinned
    named = res["placement"]["pcb_pose_overridden"]
    assert named and set(named) <= {"R1", "R2"}
    assert len(_override_warnings(res)) == 1


# --- and does not -------------------------------------------------------------

def test_no_board_pose_no_warning(tmp_path):
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True)
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


def test_schematic_fields_alone_do_not_warn(tmp_path):
    """``at_mm`` / ``rotation_deg`` are not board poses; the placer moving a part
    off its ``at_mm`` is what ``place_board=True`` asks for."""
    res = build_pcb(_spec(U1={"rotation_deg": 90}), tmp_path / "b.kicad_pcb", place_board=True)
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


def test_a_constraint_holds_the_pose_and_nothing_is_said(tmp_path):
    (tmp_path / "b.constraints.json").write_text(json.dumps(
        {"version": 1, "fixed": [{"ref": "U1", "x_mm": 130, "y_mm": 80, "rotation_deg": 90}]}))
    res = build_pcb(_spec(**_U1_POSED), tmp_path / "b.kicad_pcb", place_board=True)
    assert _poses(tmp_path / "b.kicad_pcb")["U1"] == [130.0, 80.0, 90.0]
    assert "pcb_pose_overridden" not in res["placement"]
    assert not _override_warnings(res)


@pytest.mark.parametrize("place_board", [False, None])
def test_without_the_placer_the_board_pose_is_used(tmp_path, place_board):
    """The worked example in the tool descriptions: ``pcb_rotation_deg`` turns the
    footprint when the placer does not run — ``False``, or unset with every part
    at its own position."""
    res = build_pcb(_spec(**_U1_POSED), tmp_path / "b.kicad_pcb", place_board=place_board)
    poses = _poses(tmp_path / "b.kicad_pcb")
    assert poses["U1"] == [130.0, 80.0, 90.0]
    assert poses["R1"] == [90.0, 50.0]
    assert "placement" not in res
    assert not _override_warnings(res)


def test_a_part_the_default_guard_holds_keeps_its_board_pose(tmp_path):
    """``place_board`` unset with a stack: a part with its own position is held
    where the spec put it, ``pcb_`` fields included."""
    spec = _spec(positions=False, **_U1_POSED)
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    assert res["placement"]["auto_placed"]["held_refs"] == ["U1"]
    assert _poses(tmp_path / "b.kicad_pcb")["U1"] == [130.0, 80.0, 90.0]
    assert not _override_warnings(res)


# --- the comparison itself ----------------------------------------------------

def _parts(**per_ref):
    return parse_spec(_spec(**per_ref), strict=False).parts


def test_overridden_parts_compares_only_the_fields_the_spec_set():
    parts = _parts(U1={"pcb_rotation_deg": 90}, R1={"pcb_at_mm": [5, 5]})
    positions = {p.ref: (1.0, 2.0) for p in parts}
    # U1 kept its rotation and has no pcb_at_mm: moving it is not an override
    hit = overridden_parts(parts, positions, {"U1": 90.0})
    assert [p.ref for p in hit] == ["R1"]
    # 450° is 90°
    assert not overridden_parts(parts[:1], positions, {"U1": 450.0})
    assert [p.ref for p in overridden_parts(parts[:1], positions, {"U1": 0.0})] == ["U1"]
    # a part the placer did not place is not judged
    assert not overridden_parts(parts, {}, {})


def test_the_warning_lists_at_most_twelve_refs():
    parts = _parts(**{r: {"pcb_at_mm": [1, 1]} for r in _FP}) * 3
    text = override_warning(parts)
    assert "and 3 more" in text


# --- the descriptions ---------------------------------------------------------

FOLD = 2000   # what the client reliably delivers (.github/docstring_ratchet.py)
_BLOCK = re.compile(r"\*\*Where parts go\.\*\*.*?Parts stacked on one point go to the placer\.",
                    re.DOTALL)


def _flat(text: str) -> str:
    return " ".join(text.split())


@pytest.fixture(scope="module")
def descriptions() -> dict[str, str]:
    from kicad_mcp import server
    return {t.name: t.description or "" for t in asyncio.run(server.mcp.list_tools())}


@pytest.mark.parametrize("tool", ["build_project", "build_pcb", "describe_circuit"])
def test_the_description_names_the_board_fields_before_the_fold(descriptions, tool):
    head = "\n".join(line.strip() for line in descriptions[tool].splitlines()).strip()[:FOLD]
    for field in ("pcb_at_mm", "pcb_rotation_deg", "at_mm", "rotation_deg", "place_board=False"):
        assert field in head, f"{tool}: {field} is not in the first {FOLD} characters"
    assert '"pcb_rotation_deg": 90' in head, f"{tool}: the worked example is past the fold"


def _block(text: str) -> str:
    found = _BLOCK.search(_flat(text))
    assert found, "the part-position paragraph is missing"
    return found.group(0)


def test_every_place_says_it_in_the_same_words(descriptions):
    blocks = {tool: _block(descriptions[tool])
              for tool in ("build_project", "build_pcb", "describe_circuit")}
    blocks["README.md"] = _block((REPO / "README.md").read_text()).replace("`", "``")
    assert len(set(blocks.values())) == 1, {k: v[:80] for k, v in blocks.items()}


def test_the_agent_facing_paragraph_carries_no_issue_numbers(descriptions):
    block = _block(descriptions["build_project"])
    assert not re.search(r"#\d+", block)
    assert "redraw the schematic" in block
    assert "never change the schematic" in block
