"""SR-2712 — a panel's board copies keep their source net classes.

``panelize`` renames each copy's nets ``<net>_<k>``. The source project's
``netclass_patterns`` / ``netclass_assignments`` name the SOURCE nets, so before
the fix every copy's net resolved to Default on the panel: no panel ``.kicad_pro``
without coupons (and ``rules_from=source`` staged the unmatched source one), and
the coupon project replaced the source patterns outright.
"""
from __future__ import annotations

import json
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.panel_project import carry_board_classes
from kicad_mcp.authoring.panelize import panelize
from kicad_mcp.cli import KiCadCli

JLC = "jlcpcb_2layer"
TOY = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [5, 5]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [5, 10]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
    "board": {"layers": 2, "size_mm": [20, 20], "origin_mm": [0, 0],
              "fab_profile": JLC},
}
PANEL = {"rows": 1, "cols": 2, "rail_mm": 5.0, "fab_profile": JLC}
_DEFAULT = {"name": "Default", "clearance": 0.2, "track_width": 0.2,
            "via_diameter": 0.6, "via_drill": 0.3, "microvia_diameter": 0.3,
            "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
            "line_style": 0, "priority": 2147483647,
            "pcb_color": "rgba(0, 0, 0, 0.000)",
            "schematic_color": "rgba(0, 0, 0, 0.000)"}


def _source(tmp_path: Path, *, clearance: float = 6.0,
            assignments: dict | None = None) -> Path:
    """Toy board + project: VIN in a ``Power`` class by pattern."""
    pcb = tmp_path / "toy.kicad_pcb"
    build_pcb(TOY, pcb, center_on_page=False)
    ns = {"meta": {"version": 4},
          "classes": [_DEFAULT, dict(_DEFAULT, name="Power", clearance=clearance,
                                     priority=0)],
          "netclass_patterns": [{"pattern": "VIN", "netclass": "Power"}],
          "netclass_assignments": assignments}
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": "toy.kicad_pro", "version": 3},
        "board": {"design_settings": {
            "rule_severities": {"lib_footprint_issues": "ignore"}}},
        "net_settings": ns}))
    return pcb


def _resolve(pro: Path, net: str) -> str:
    """The class KiCad's wildcard rules give ``net`` under ``pro``."""
    ns = json.loads(pro.read_text())["net_settings"]
    assigned = ns.get("netclass_assignments") or {}
    if net in assigned:
        cls = assigned[net]
        return cls[0] if isinstance(cls, list) else cls
    for row in ns.get("netclass_patterns") or []:
        if fnmatchcase(net, row["pattern"]):
            return row["netclass"]
    return "Default"


def test_each_copy_resolves_to_the_source_class(tmp_path: Path):
    src = _source(tmp_path, assignments={"MID": "Power"})
    out = tmp_path / "panel.kicad_pcb"
    res = panelize(src, out, PANEL)
    pro = out.with_suffix(".kicad_pro")
    assert res["panel_project"] == str(pro)
    assert pro.is_file(), "the panel needs its own project to carry the classes"
    assert json.loads(pro.read_text())["meta"]["filename"] == "panel.kicad_pro"
    src_pro = src.with_suffix(".kicad_pro")
    for net in ("VIN", "MID", "GND"):
        for k in (1, 2):
            assert _resolve(pro, f"{net}_{k}") == _resolve(src_pro, net), (net, k)
    assert _resolve(pro, "VIN_1") == "Power"
    assert _resolve(pro, "GND_2") == "Default"


def test_no_source_project_writes_no_panel_project(tmp_path: Path):
    src = _source(tmp_path)
    src.with_suffix(".kicad_pro").unlink()
    out = tmp_path / "panel.kicad_pcb"
    assert panelize(src, out, PANEL)["panel_project"] is None
    assert not out.with_suffix(".kicad_pro").exists()


def test_wildcard_pattern_is_carried_per_copy(tmp_path: Path):
    src = _source(tmp_path)
    doc = json.loads(src.with_suffix(".kicad_pro").read_text())
    doc["net_settings"]["netclass_patterns"] = [{"pattern": "V*", "netclass": "Power"}]
    src.with_suffix(".kicad_pro").write_text(json.dumps(doc))
    out = tmp_path / "panel.kicad_pcb"
    panelize(src, out, PANEL)
    pats = json.loads(out.with_suffix(".kicad_pro").read_text())[
        "net_settings"]["netclass_patterns"]
    assert [p["pattern"] for p in pats] == ["V*_1", "V*_2"]


def test_coupon_project_keeps_the_board_copies_classes(tmp_path: Path):
    """The coupon path's project REPLACED the source patterns with the lanes'."""
    src = _source(tmp_path)
    coupon_row = {"pattern": "CPN_Z50_A", "netclass": "Coupon_Z50"}
    project = {"net_settings": {"netclass_patterns": [coupon_row]}}
    carry_board_classes(project, src, 3)
    pats = project["net_settings"]["netclass_patterns"]
    assert {"pattern": "VIN_3", "netclass": "Power"} in pats
    assert coupon_row in pats
    assert {"pattern": "VIN", "netclass": "Power"} not in pats


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _clearances(cli: KiCadCli, pcb: Path, rules_from: Path) -> int:
    res = cli.drc(pcb, schematic_parity=False, rules_from=rules_from)
    assert res.report is not None, f"no DRC report for {pcb}"
    return sum(v["type"] == "clearance" for v in res.report["violations"])


def test_kicad_drc_grades_each_copy_under_its_class(cli: KiCadCli, tmp_path: Path):
    """The real oracle: a 6 mm ``Power`` clearance on VIN makes the toy board
    report clearance violations; each panel copy must report the same ones —
    under ``rules_from=source`` too, which used to stage the unmatched project."""
    src = _source(tmp_path)
    single = _clearances(cli, src, src)
    assert single > 0, "fixture: the Power class must bite on the single board"
    out = tmp_path / "panel.kicad_pcb"
    panelize(src, out, PANEL)
    assert _clearances(cli, out, src) == 2 * single
