"""#456 — what kept two of three paid ``soc_bringup_straps`` runs from finishing in an hour.

1. A rebuild that changed only the board (a fab profile, a part's ``pcb_at_mm``) kept
   every sheet, then spent 7-8 minutes laying the authored sheets out whole again for the
   auto-split decision: the scratch layout had no reuse record to read. It now starts
   from the records beside the build's sheets, and the drawing it measures is the same.
2. Freerouting was asked to neck a failed net to the board minimum, 88.9 um, and laid
   88.8 um: a finished route came back with 10-14 ``track_width`` DRC errors, and
   ``neck_repair`` read 0.1 um under the rule as at the rule.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch import sheet_reuse

import kicad_mcp.authoring.authored_split_gate as gate
import kicad_mcp.authoring.sch.cluster_sheet_planner as planner_mod
from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import freerouting as fr
from kicad_mcp.autorouter.neck_repair import rule_width_targets, sub_min_tracks
from tests.test_authored_split_gate_2460 import _halve_first_sheet

_SPEC = (Path(__file__).parent / "datasets" / "cross_sheet"
         / "cross_sheet_with_local_routing.spec.json")


# --- 1. the split probe reads the reuse records ------------------------------------------

@pytest.mark.parametrize("count, decision", [(0, "kept_whole"), (99, "split")])
def test_a_board_only_rebuild_does_not_search_for_the_split_decision(
        tmp_path, monkeypatch, count, decision):
    measured = []

    def fake(path):
        measured.append(Path(path).read_bytes())
        return {"count": count, "kinds": {}}
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _halve_first_sheet)
    monkeypatch.setattr(gate, "label_collisions", fake)
    spec = json.loads(_SPEC.read_text())

    def build(**kw):
        return build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                             engine="sch_gd", strict_footprints=False, **kw)

    first = build()
    assert set(first["auto_split"]["density"]["schematic_reuse"].values()) == {"searched"}
    spec["board"] = {**(spec.get("board") or {}), "size_mm": [120, 90]}
    again = build()
    density = again["auto_split"]["density"]
    assert density["schematic_reuse"]["sheet_a"] == "pinned"
    assert density["sheets"]["sheet_a"]["decision"] == decision
    assert measured[0] == measured[1]                       # the same drawing was measured
    assert again["schematic_reuse"]["how"] != "searched"
    build(reuse_schematic="search")                         # the forced search still forces
    assert measured[2] == measured[0]


def test_carry_runs_takes_the_runs_and_leaves_the_file_entry(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    entry = {"schema": sheet_reuse.SCHEMA, "runs": {"k1": {"combo": {}, "lever_selection": {}}},
             "file": {"key": "x", "sha256": "y", "result": {}}}
    for name in ("s1", "s2"):
        (a / f"{name}{sheet_reuse.SUFFIX}").write_text(json.dumps(entry))
    assert sheet_reuse.carry_runs(a, b, sheets={"s1"}) == ["s1"]
    got = json.loads((b / f"s1{sheet_reuse.SUFFIX}").read_text())
    assert got["runs"] == entry["runs"] and "file" not in got
    assert not (b / f"s2{sheet_reuse.SUFFIX}").exists()
    # into a directory that has a record: its file entry stays, the runs are merged
    more = {**entry, "runs": {"k2": {"combo": {"x": 1}, "lever_selection": {}}}}
    (b / f"s1{sheet_reuse.SUFFIX}").write_text(json.dumps(more))
    sheet_reuse.carry_runs(a, b, sheets={"s1"})
    got = json.loads((b / f"s1{sheet_reuse.SUFFIX}").read_text())
    assert set(got["runs"]) == {"k1", "k2"} and got["file"] == entry["file"]
    assert sheet_reuse.carry_runs(tmp_path / "missing", b) == []


# --- 2. the neck width Freerouting can lay -----------------------------------------------

@pytest.mark.parametrize("asked, sent", [
    (88.9, 89.0), (63.5, 63.6), (127.0, 127.0), (150.0, 150.0), (101.6, 101.6), (88.8, 88.8)])
def test_neck_width_is_rounded_up_to_what_the_jar_reproduces(asked, sent):
    assert fr.neck_width_arg_um(asked) == sent
    units = round(sent * 10)
    assert 2 * (units // 2) / 10 >= asked           # the jar halves it and truncates


def test_the_argv_carries_the_rounded_width(tmp_path):
    argv = fr.freerouting_cli_args("2.5.0", tmp_path / "a.dsn", tmp_path / "a.ses", tmp_path,
                                   {"neck_width_um": 88.9})
    assert "--router.neck_width_um=89" in argv


_BOARD = ('(kicad_pcb\n\t(version 20241229)\n\t(segment\n\t\t(start 0 0)\n\t\t(end 1 0)\n'
          '\t\t(width {w})\n\t\t(layer "F.Cu")\n\t\t(net "A")\n\t\t(uuid "f1")\n\t)\n)\n')


@pytest.mark.parametrize("width, found", [(0.0888, 1), (0.0889, 0), (0.089, 0)])
def test_one_width_step_under_the_minimum_is_repaired(width, found):
    empty = re.sub(r"\t\(segment.*\t\)\n", "", _BOARD, flags=re.DOTALL)
    routed = _BOARD.format(w=width)
    assert len(sub_min_tracks(routed, empty, 0.0889)) == found
    # KiCad's own report for the same track names it, and the repair takes its width
    report = {"violations": [{"type": "track_width", "severity": "error", "description":
              f"Track width (min width 0.0889 mm; actual {width} mm)",
              "items": [{"uuid": "f1"}]}]}
    assert len(rule_width_targets(report, routed, empty)) == found
