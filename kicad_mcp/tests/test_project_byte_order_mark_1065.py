"""#1065: every reader of a ``.kicad_pro`` in ``silkrein.route`` reads one that starts with a
byte-order mark, as KiCad does. Each of them took it for a missing project before, in silence,
and routed or graded the board by KiCad's defaults.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.route import explain, explain_errors, run_record
from silkrein.route.autorouter import (
    dsn,
    edge_keepout,
    fanout_prepass,
    freerouting,
    isolation_dsn,
    pour_confirm,
    route_verdict,
)
from silkrein.route.autorouter import routability_board_rules as board_rules
from silkrein.route.intent import RoutingIntent

#: No value here is one of KiCad's defaults, so a project that is not read shows.
PROJECT = {
    "board": {"design_settings": {"rules": {
        "min_track_width": 0.13, "min_hole_to_hole": 0.37, "min_hole_clearance": 0.19,
        "min_copper_edge_clearance": 0.41, "min_via_annular_width": 0.11}}},
    "net_settings": {
        "classes": [
            {"name": "Default", "clearance": 0.17, "track_width": 0.12, "via_diameter": 0.71,
             "via_drill": 0.33, "diff_pair_gap": 0.21, "diff_pair_width": 0.23},
            {"name": "HV", "track_width": 0.9}, {"name": "LV", "track_width": 0.3}],
        "netclass_patterns": [{"netclass": "HV", "pattern": "HV_*"},
                              {"netclass": "LV", "pattern": "LV_*"}]},
}
BOARD = """(kicad_pcb
\t(net 0 "")
\t(net 1 "HV_A")
\t(segment
\t\t(start 0 0)
\t\t(end 5 0)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net 1)
\t)
)
"""


RULES = """(version 1)
(rule "iso_clearance_a_b"
  (condition "A.NetClass == 'HV' && B.NetClass == 'LV'")
  (constraint clearance (min 2mm)))
"""


def _narrow_minimum(pcb: Path):
    """The class widths are read only when no fab makes the board's own minimum."""
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text(encoding="utf-8").replace("0.13", "0.0079"), encoding="utf-8")
    return pour_confirm.confirm_trace_width(pcb)


def _with_classes(pcb: Path):
    explain._with_classes(pcb, RoutingIntent())
    return json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8"))


#: reader -> what it makes of the board
READERS = {
    "default_netclass": board_rules._default_netclass,
    "diff_pair_rules": board_rules._board_diff_pair_rules,
    "hole_rules": board_rules.board_hole_rules,
    "hole_to_hole": dsn.hole_to_hole_floor_um,
    "edge_rule": edge_keepout.board_edge_rule_mm,
    "fanout_rules": fanout_prepass.board_design_rules,
    "min_track": freerouting.board_min_track_um,
    "pour_min_track": pour_confirm.board_min_track_width,
    "pour_trace_width": _narrow_minimum,
    "floor_check": route_verdict.netclass_floor_check,
    "narrow_tracks": lambda pcb: route_verdict.narrow_class_tracks(pcb, pcb),
    "isolation": isolation_dsn.isolation_rules_from_project,
    "error_rules": explain_errors.board_rules,
    "run_fingerprint": run_record.fingerprint,
    "explain_classes": _with_classes,
}


def _board(folder: Path, encoding: str | None) -> Path:
    folder.mkdir()
    pcb = folder / "b.kicad_pcb"
    pcb.write_text(BOARD, encoding="utf-8")
    pcb.with_suffix(".kicad_dru").write_text(RULES, encoding="utf-8")
    if encoding:
        pcb.with_suffix(".kicad_pro").write_text(json.dumps(PROJECT), encoding=encoding)
    return pcb


@pytest.mark.parametrize("name", READERS)
def test_a_project_with_a_byte_order_mark_reads_as_the_same_project(name, tmp_path):
    read = READERS[name]
    plain = read(_board(tmp_path / "plain", "utf-8"))
    assert read(_board(tmp_path / "marked", "utf-8-sig")) == plain
    if name not in ("pour_trace_width", "explain_classes"):     # these two rewrite the project
        assert read(_board(tmp_path / "none", None)) != plain   # the project does decide
