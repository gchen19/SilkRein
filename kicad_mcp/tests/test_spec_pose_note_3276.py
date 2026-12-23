"""SR-3276 — a rebuild after ``rotation_deg`` / ``at_mm`` changed says which fields
turn the footprint. That is a sheet the search engine draws: one drawn by rule (#366) does not
read ``rotation_deg``.

Agents turned a footprint with ``rotation_deg`` and got a different drawing of
the same circuit. The rebuild is legal (SR-3278) and reports
``lock_yielded_to_spec``, but nothing in the result named the fields that move
the board alone. Protected here, through the MCP tool:

* the rebuild warns, names the parts, and names ``pcb_rotation_deg``;
* turning the footprint with ``pcb_rotation_deg`` leaves the schematic byte for
  byte as it was and says nothing;
* a multi-sheet rebuild reports ``lock_yielded_to_spec`` as a single sheet does.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring.spec_pose_note import (
    board_follows,
    merged_lock_yield,
    note_spec_pose_change,
    pose_change_warning,
)

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_NE555 = {
    "parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [90, 50]},
        {"ref": "R2", "value": "47k", "footprint": "0603", "at_mm": [90, 55]},
        {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [110, 50]},
        {"ref": "C2", "value": "10n", "footprint": "0603", "at_mm": [110, 55]},
    ],
    "nets": [
        {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"]]},
        {"name": "DIS", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
        {"name": "THR", "nodes": [["U1", "6"], ["U1", "2"], ["R2", "2"], ["C2", "1"]]},
        {"name": "OUT", "nodes": [["U1", "3"]]},
    ],
}


def _with(**per_ref) -> dict:
    spec = copy.deepcopy(_NE555)
    for part in spec["parts"]:
        part.update(per_ref.get(part["ref"], {}))
    return spec


def _tool(out: Path, spec: dict, **kw) -> dict:
    """``build_project`` as an MCP client calls it."""
    from kicad_mcp import server
    reply = asyncio.run(server.mcp._tool_manager.call_tool(
        "build_project", {"spec": spec, "out_dir": str(out), "project_name": "t", **kw}))
    return reply if isinstance(reply, dict) else json.loads(reply[0].text)


def _pose_warnings(res: dict) -> list[str]:
    return [w for w in res.get("warnings", []) if "at_mm / rotation_deg changed" in w]


# --- through the tool ---------------------------------------------------------

@needs_kicad
@pytest.mark.parametrize("place_board", [None, True])
def test_turning_a_part_with_rotation_deg_says_which_field_turns_the_footprint(
        tmp_path, place_board):
    kw = {} if place_board is None else {"place_board": place_board}
    first = _tool(tmp_path, _NE555, sheet_layout="search", **kw)
    assert first["ok"] and not _pose_warnings(first)
    drawn = (tmp_path / "t.kicad_sch").read_bytes()

    second = _tool(tmp_path, _with(U1={"rotation_deg": 90}), sheet_layout="search", **kw)

    assert second["ok"], second
    assert second["lock_yielded_to_spec"]["changed"] == ["U1"]
    assert (tmp_path / "t.kicad_sch").read_bytes() != drawn      # the sheet was redrawn
    (warning,) = _pose_warnings(second)
    assert "on: U1." in warning
    assert "pcb_rotation_deg" in warning and "pcb_at_mm" in warning
    assert '{"ref": "U1", ..., "pcb_rotation_deg": 90}' in warning
    assert "#" not in warning                                   # no issue numbers


@needs_kicad
def test_turning_the_footprint_with_pcb_rotation_deg_keeps_the_sheet_and_is_quiet(tmp_path):
    _tool(tmp_path, _NE555)
    drawn = (tmp_path / "t.kicad_sch").read_bytes()
    board = (tmp_path / "t.kicad_pcb").read_bytes()

    second = _tool(tmp_path, _with(U1={"pcb_rotation_deg": 90}))

    assert second["ok"], second
    assert (tmp_path / "t.kicad_sch").read_bytes() == drawn
    assert (tmp_path / "t.kicad_pcb").read_bytes() != board      # the footprint did turn
    assert "lock_yielded_to_spec" not in second
    assert not _pose_warnings(second)


@needs_kicad
def test_a_changed_part_with_its_own_board_pose_is_reported_but_not_warned_about(tmp_path):
    """The caller who set both ``pcb_`` fields knows them: the sheet change is
    reported, the advice is not repeated."""
    posed = {"pcb_at_mm": [100, 50], "pcb_rotation_deg": 0}
    _tool(tmp_path, _with(U1=posed), sheet_layout="search")
    second = _tool(tmp_path, _with(U1={**posed, "rotation_deg": 90}), sheet_layout="search")
    assert second["lock_yielded_to_spec"]["changed"] == ["U1"]
    assert not _pose_warnings(second)


def _two_sheet_buck(u1_rotation=None) -> dict:
    from kicad_mcp.authoring.pcb.toys import spec_buck
    spec = spec_buck()
    for part in spec["parts"]:
        part.pop("decouples", None)              # a decouples target may not cross sheets
        part["sheet"] = "pwr" if part["ref"] in ("U1", "C1", "C3") else "out"
        if part["ref"] == "U1" and u1_rotation is not None:
            part["rotation_deg"] = u1_rotation
    return spec


@needs_kicad
def test_a_multi_sheet_rebuild_reports_the_yield_and_warns(tmp_path):
    first = _tool(tmp_path, _two_sheet_buck(), place_board=True)
    assert first["ok"] and "lock_yielded_to_spec" not in first

    second = _tool(tmp_path, _two_sheet_buck(u1_rotation=90), place_board=True)

    assert second["ok"], second
    report = second["lock_yielded_to_spec"]
    assert report["changed"] == ["U1"]
    assert report["released"] == ["C1", "C3"]        # U1's sheet only; ``out`` kept its lock
    assert report["hand_edits_kept"] == []
    assert "hand_edits_overridden" not in report
    by_sheet = {s["name"]: s.get("lock_yielded_to_spec") for s in second["sub_sheets"]}
    assert by_sheet["pwr"]["changed"] == ["U1"] and by_sheet["out"] is None
    (warning,) = _pose_warnings(second)
    assert "on: U1." in warning


# --- the pieces, without a build ----------------------------------------------

def _part(ref, pcb_at=None, pcb_rot=None):
    return SimpleNamespace(ref=ref, pcb_at_mm=pcb_at, pcb_rotation_deg=pcb_rot)


def test_board_follows_names_only_parts_lacking_a_board_field():
    parts = [_part("U1"), _part("R1", (1, 1), 0.0), _part("R2", (1, 1)), _part("C1")]
    assert board_follows(["R1", "R2", "U1"], parts) == ["R2", "U1"]


def test_merged_lock_yield_unions_the_sheets_in_the_single_sheet_shape():
    assert merged_lock_yield([{"name": "a"}, {"name": "b"}]) is None
    merged = merged_lock_yield([
        {"lock_yielded_to_spec": {"changed": ["U2"], "released": ["C9"], "hand_edits_kept": []}},
        {"name": "quiet"},
        {"lock_yielded_to_spec": {"changed": ["U1"], "released": [], "hand_edits_kept": ["R1"],
                                  "hand_edits_overridden": ["U1"]}},
    ])
    assert merged == {"changed": ["U1", "U2"], "released": ["C9"], "hand_edits_kept": ["R1"],
                      "hand_edits_overridden": ["U1"]}


def test_no_report_adds_nothing():
    result = {"warnings": []}
    note_spec_pose_change(result, None, [_part("U1")])
    assert result == {"warnings": []}


def test_the_warning_lists_at_most_twelve_refs():
    assert "and 3 more" in pose_change_warning([f"R{i}" for i in range(15)])
