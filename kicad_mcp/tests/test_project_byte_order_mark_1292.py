"""#1292: every reader of a ``.kicad_pro`` outside ``silkrein.route`` reads one that starts with
a byte-order mark, as KiCad does, and by one function: ``kicad_files.read_project``. Each of
them took it for a missing project, in silence, or stopped on it. (#1065 is the same for the
router; its one reader that was left is here.)
"""
from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.analysis.analysis.layout_rules_derive import LayoutRulesPatch
from silkrein.analysis.analysis.layout_rules_output import apply_layout_rules_to_pro
from silkrein.analysis.traceability import design_inputs
from silkrein.authoring.authoring import return_path_sites, rf_frontend_ground
from silkrein.authoring.sheets import files as sheet_files
from silkrein.core import (
    dru_load,
    ignored_checks,
    kicad_files,
    netclass_patterns,
    zone_fill_transplant,
)
from silkrein.core.authoring import (
    antenna_corners,
    diff_pair_coupling,
    net_constraints,
    pad_holes,
)
from silkrein.em.openems import export_geometry, ifa_geometry
from silkrein.fab import copper_thieving_board, fab_stackup, quoting
from silkrein.fab.authoring import impedance_coupon, panel_project, spacing_evidence
from silkrein.layout.authoring import isolation_rules
from silkrein.layout.authoring.pcb import (
    bga_escape,
    clearance_rules,
    net_rename_rules,
    placement_board,
)
from silkrein.layout.authoring.pcb.router_brief import view
from silkrein.layout.authoring.recipes import hot_loop_drc, hot_loop_no_oracle
from silkrein.route.autorouter import guide_rules

from tests.util.product_tree import product_files

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/connector_constrained/project")
NETS = ["VBUS", "GND"]
#: No value here is one of KiCad's defaults, so a project that is not read shows.
PROJECT = {
    "erc": {"rule_severities": {"pin_to_pin": "ignore"}},
    "board": {"design_settings": {"rules": {
        "min_clearance": 0.13, "min_track_width": 0.13, "min_hole_to_hole": 0.37,
        "min_hole_clearance": 0.43, "min_copper_edge_clearance": 0.61,
        "min_via_annular_width": 0.11}}},
    "net_settings": {
        "classes": [
            {"name": "Default", "clearance": 0.17, "track_width": 0.12, "via_diameter": 0.71,
             "via_drill": 0.33, "diff_pair_gap": 0.21, "diff_pair_width": 0.23},
            {"name": "ISO_HV", "clearance": 0.9, "track_width": 0.9, "via_diameter": 0.8,
             "via_drill": 0.4, "diff_pair_gap": 0.5, "diff_pair_width": 0.45}],
        "netclass_patterns": [{"netclass": "ISO_HV", "pattern": "VBUS"}],
        "netclass_assignments": None},
    "text_variables": {fab_stackup.SOURCE_VAR: min(fab_stackup.SOURCES),
                       fab_stackup.NAME_VAR: "S",
                       antenna_corners.CORNERS_VAR: "required",
                       net_constraints.CONSTRAINTS_VAR: json.dumps({"VBUS": {"voltage_v": 9}})},
}


def _pro(pcb: Path) -> Path:
    return pcb.with_suffix(".kicad_pro")


def _rewritten(change):
    """What ``change`` makes of the project, as the project it leaves."""
    def read(pcb: Path):
        change(pcb)
        return json.loads(_pro(pcb).read_bytes())
    return read


def _panel(pcb: Path):
    out = panel_project.write_panel_project(pcb, pcb.with_name("panel.kicad_pcb"), 2)
    return out and json.loads(out.read_bytes())


def _verified(pcb: Path):
    ruleset = SimpleNamespace(rules=[], netclasses={"HV": "ISO_HV"}, rule_names=[],
                              net_netclass={"VBUS": "ISO_HV"}, unenforced_pairs=[],
                              unassigned_nets=[], warnings=[])
    try:
        return isolation_rules.verify_isolation_emitted(
            ruleset, dru_path=None, pro_path=_pro(pcb))["verified"]
    except ValueError as exc:
        return type(exc)


def _sheets_kept(pcb: Path):
    new = pcb.with_name("new.kicad_pro")
    new.write_text('{"sheets": []}', encoding="utf-8")
    return sheet_files._with_sheets_of(new, _pro(pcb)), json.loads(new.read_bytes())


def _renamed(pcb: Path):
    text, done = net_rename_rules._in_project(
        net_rename_rules._read(_pro(pcb)), {"VBUS": "VIN"})
    return json.loads(text.encode()), done


def _placement_rules(pcb: Path):
    classes, net_classes, *rest = placement_board._read_rules(pcb)
    return classes, vars(net_classes), rest


#: reader -> what it makes of the board
READERS = {
    "netclass_patterns": lambda p: netclass_patterns._settings(_pro(p)),
    "erc_severities": lambda p: ignored_checks._severities(p, "erc"),
    "classes_in_use": lambda p: dru_load._classes_in_use(p, set(NETS)),
    "fill_rules": zone_fill_transplant._rules,
    "hole_floors": pad_holes.read_hole_floors,
    "pair_classes": lambda p: diff_pair_coupling.nets_by_pair_class(p, NETS),
    "antenna_corners": antenna_corners.required_by_project,
    "net_constraints": net_constraints.project_net_constraints,
    "trace_settings": lambda p: design_inputs.file_row(_pro(p), p.parent)["sha256"],
    "layout_rules": _rewritten(lambda p: apply_layout_rules_to_pro(
        _pro(p), LayoutRulesPatch([], []))),
    "return_path_rules": lambda p: return_path_sites._pro_rules(_pro(p)),
    "rf_ground_via": rf_frontend_ground.via_rule,
    "composed_sheets": _sheets_kept,
    "pour_clearance": export_geometry._netclass_clearance_mm,
    "class_clearances": lambda p: vars(export_geometry._net_classes(p)),
    "ifa_edge": ifa_geometry.board_edge_clearance_mm,
    "thieving_classes": lambda p: vars(copper_thieving_board._project_classes(p)),
    "declared_impedance": lambda p: impedance_coupon.declared_impedance_classes(p)["classes"],
    "coupon_project": lambda p: impedance_coupon.coupon_project(p, [], "c"),
    "coupon_clearance": impedance_coupon.default_clearance,
    "coupon_gap": impedance_coupon.default_diff_gap,
    "isolation_classes": lambda p: spacing_evidence._iso_netclasses(_pro(p)),
    "panel_classes": panel_project._read_net_settings,
    "panel_project": _panel,
    "stackup_decision": fab_stackup.recorded_decision,
    "quoted_space": lambda p: quoting.quote_spec_from_pcb(p, 5).min_space_mm,
    "isolation_emitted": _verified,
    "hot_loop_minimum": hot_loop_drc._board_min_clearance_mm,
    "hot_loop_pair": lambda p: hot_loop_no_oracle._pair_clearance(p)("VBUS", "GND"),
    "bga_floors": bga_escape._board_floors,
    "clearance_rules": lambda p: clearance_rules.from_project(_pro(p)),
    "router_brief": lambda p: view.read_view(p).project,
    "placement_rules": _placement_rules,
    "renamed_nets": _renamed,
    "router_guide": guide_rules._project_settings,
}


def _board(folder: Path, encoding: str | None) -> Path:
    shutil.copytree(FIXTURE, folder)
    pcb = folder / "usb_uart.kicad_pcb"
    _pro(pcb).unlink()
    if encoding:
        _pro(pcb).write_text(json.dumps(PROJECT), encoding=encoding)
    return pcb


#: These open the project without asking whether it is there: their callers have.
NEED_A_PROJECT = {"trace_settings", "layout_rules", "renamed_nets"}


@pytest.mark.parametrize("name", READERS)
def test_a_project_with_a_byte_order_mark_reads_as_the_same_project(name, tmp_path):
    read = READERS[name]
    plain = read(_board(tmp_path / "plain", "utf-8"))
    assert read(_board(tmp_path / "marked", "utf-8-sig")) == plain
    if name not in NEED_A_PROJECT:
        assert read(_board(tmp_path / "none", None)) != plain     # the project does decide


def test_the_shared_reader(tmp_path):
    pro = tmp_path / "b.kicad_pro"
    with pytest.raises(FileNotFoundError):
        kicad_files.read_project(pro)
    for data in (b'{"a": "\xc2\xb5"}', b'\xef\xbb\xbf{"a": "\xc2\xb5"}'):
        pro.write_bytes(data)
        assert kicad_files.read_project(pro) == {"a": "\u00b5"}
        assert kicad_files.read_project(str(pro)) == {"a": "\u00b5"}
    for data in (b"", b"{", b'{"a": "\xe9"}'):
        pro.write_bytes(data)
        with pytest.raises(ValueError):
            kicad_files.read_project(pro)


def _own_json_reads(source: str) -> list[int]:
    """Lines that read a project's text and parse it without :func:`read_project`."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("loads", "load") and node.args
                and getattr(node.func.value, "id", "") in ("json", "_json")):
            said = ast.unparse(node.args[0])
            named = ".kicad_pro" in said or any(
                isinstance(n, ast.Name) and n.id in ("pro", "pro_path")
                for n in ast.walk(node.args[0]))
            if named and ".read_" in said:
                lines.append(node.lineno)
    return lines


def test_the_scan_sees_a_reader_of_its_own():
    assert _own_json_reads("json.loads(pro.read_text())") == [1]
    assert _own_json_reads('json.loads(p.with_suffix(".kicad_pro").read_bytes())') == [1]
    assert _own_json_reads("read_project(pro); json.loads(spec.read_text())") == []


def test_no_product_module_outside_routing_reads_a_project_its_own_way():
    """The router's readers handle the mark themselves (#1065)."""
    found = {f"{path.name}:{line}" for path in product_files().values()
             if "/silkrein/route/" not in path.as_posix()
             for line in _own_json_reads(path.read_text(encoding="utf-8"))}
    assert found == set()
