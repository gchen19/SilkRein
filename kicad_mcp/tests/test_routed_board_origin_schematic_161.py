"""#161 — PDN discovery on the board ``autoroute`` writes reads the schematic it
was routed from.

``autoroute`` ships ``<stem>.routed.kicad_pcb`` with its ``.kicad_pro`` and
``.kicad_dru`` and no ``<stem>.routed.kicad_sch``. Discovery asked for the
same-stem schematic only, found none, and fell back to refdes prefixes: the
regulator's rail was shared out over every ``U`` and ``J`` on it, pin headers
included. The routed board is the one a caller analyses, so that was the
default path.

No router runs here: a copy of the built board under the routed name, with its
project beside it, is exactly what discovery sees after a route.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn_sinks import _power_tree_gap, discover_rail_sinks
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.schematic import describe_project, origin_schematic, schematic_candidates

_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
_C0603 = "Capacitor_SMD:C_0603_1608Metric"


def _spec() -> dict:
    """An LDO rail with one IC consumer and one pin header on it — the header is
    what the refdes rule wrongly calls a load."""
    return {
        "board": {"layers": 2},
        "parts": [
            {"ref": "J1", "value": "PWR_IN", "symbol": "Connector_Generic:Conn_01x02",
             "footprint": _HEADER},
            {"ref": "U1", "value": "AP2112K-3.3", "symbol": "Regulator_Linear:AP2112K-3.3",
             "footprint": "Package_TO_SOT_SMD:SOT-23-5"},
            {"ref": "C1", "value": "1uF", "symbol": "Device:C", "footprint": _C0603},
            {"ref": "C2", "value": "1uF", "symbol": "Device:C", "footprint": _C0603},
            {"ref": "U2", "value": "ATtiny85-20S",
             "symbol": "MCU_Microchip_ATtiny:ATtiny85-20S",
             "footprint": "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"},
            {"ref": "J2", "value": "EXP", "symbol": "Connector_Generic:Conn_01x02",
             "footprint": _HEADER},
        ],
        "nets": [
            {"name": "VBUS", "nodes": [["J1", "1"], ["U1", "1"], ["U1", "3"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "2"], ["C1", "2"], ["C2", "2"],
                                      ["U2", "4"], ["J2", "2"]]},
            {"name": "+3V3", "nodes": [["U1", "5"], ["C2", "1"], ["U2", "8"], ["J2", "1"]]},
        ],
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """The built (unrouted) board; module-scoped, never written to by a test."""
    out_dir = tmp_path_factory.mktemp("origin161")
    out = build_project(_spec(), out_dir, project_name="node", sch_gd_levers={})
    assert out.get("ok", True), out
    pcb = out_dir / "node.kicad_pcb"
    assert pcb.is_file() and pcb.with_suffix(".kicad_sch").is_file()
    return pcb


def _as_routed(pcb: Path, name: str = "node.routed") -> Path:
    """What ``autoroute`` leaves beside its input: the board and its project
    under the routed stem, and no schematic of that stem."""
    routed = pcb.with_name(f"{name}.kicad_pcb")
    shutil.copy(pcb, routed)
    shutil.copy(pcb.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    assert not routed.with_suffix(".kicad_sch").exists()
    return routed


def _summary(result: dict) -> dict:
    (rail,) = result["rails"]
    return {
        "ok": result["ok"],
        "source": rail.get("source"),
        "discovery_method": rail.get("discovery_method"),
        "loads": [(c["ref"], c["pads"], c["current_a"])
                  for c in rail.get("load_components", [])],
        "pads": rail.get("pads"),
        "warnings": rail["warnings"],
    }


def test_candidates_strip_the_routed_suffix_only(tmp_path):
    names = [c.name for c in schematic_candidates(tmp_path / "a.routed.kicad_pcb")]
    assert names == ["a.routed.kicad_sch", "a.kicad_sch"]
    names = [c.name for c in schematic_candidates(tmp_path / "a.routed.routed.kicad_pro")]
    assert names == ["a.routed.routed.kicad_sch", "a.routed.kicad_sch", "a.kicad_sch"]
    # Not a routed stem: the same-stem sheet and nothing else.
    assert [c.name for c in schematic_candidates(tmp_path / "a.v2.kicad_pcb")] == [
        "a.v2.kicad_sch"]
    assert [c.name for c in schematic_candidates(tmp_path / ".routed.kicad_pcb")] == [
        ".routed.kicad_sch"]
    assert origin_schematic(tmp_path / "a.routed.kicad_pcb") is None


def test_a_same_stem_schematic_wins_over_the_origin(tmp_path):
    (tmp_path / "a.kicad_sch").write_text("")
    assert origin_schematic(tmp_path / "a.routed.kicad_pcb") == tmp_path / "a.kicad_sch"
    (tmp_path / "a.routed.kicad_sch").write_text("")
    assert origin_schematic(tmp_path / "a.routed.kicad_pro") == tmp_path / "a.routed.kicad_sch"


def test_unrouted_board_uses_the_power_tree(built):
    """The control: what the routed board has to reproduce."""
    got = _summary(discover_rail_sinks(built, r"^\+3V3$", total_current_a=0.3))
    assert got["ok"], got
    assert got["source"] == {"ref": "U1", "pad": "5", "method": "power_tree"}
    assert got["discovery_method"] == "power_in_pins"
    assert got["loads"] == [("U2", ["8"], 0.3)]      # not the J2 header
    assert got["warnings"] == []


def test_routed_board_reports_the_same_source_and_loads(built):
    want = discover_rail_sinks(built, r"^\+3V3$", total_current_a=0.3)
    routed = _as_routed(built)
    got = discover_rail_sinks(routed, r"^\+3V3$", total_current_a=0.3)
    assert _summary(got) == _summary(want)
    assert got["schematic"] == want["schematic"] == str(built.with_suffix(".kicad_sch"))


def test_describe_project_follows_a_routed_project_to_its_schematic(built):
    routed = _as_routed(built)
    want = describe_project(built.with_suffix(".kicad_pro"))
    got = describe_project(routed.with_suffix(".kicad_pro"))
    assert got["source"] == str(built.with_suffix(".kicad_sch"))
    assert got == want


def test_fallback_warning_names_the_missing_schematic(built, tmp_path):
    """A routed board moved away from its origin: the project is there, the
    schematic is not, and the warning says exactly that."""
    routed = _as_routed(built)
    shutil.copy(routed, tmp_path / routed.name)
    shutil.copy(routed.with_suffix(".kicad_pro"), tmp_path / "node.routed.kicad_pro")
    got = discover_rail_sinks(tmp_path / routed.name, r"^\+3V3$", total_current_a=0.3)
    assert got["schematic"] is None
    (rail,) = got["rails"]
    assert rail["source"]["method"] == "refdes_prefix"
    (warning,) = [w for w in rail["warnings"] if w.startswith("source for")]
    assert "node.routed.kicad_pro is there but its schematic is not" in warning
    assert "node.routed.kicad_sch or node.kicad_sch" in warning
    assert "no node.routed.kicad_pro" not in warning


def test_fallback_warning_names_a_missing_project(built, tmp_path):
    bare = tmp_path / "bare.kicad_pcb"
    shutil.copy(built, bare)
    gap = _power_tree_gap(bare)
    assert gap.startswith("no bare.kicad_pro beside the board")
    assert "schematic is not" not in gap


def test_describe_project_error_lists_what_it_tried(tmp_path):
    (tmp_path / "x.routed.kicad_pro").write_text("{}")
    with pytest.raises(FileNotFoundError, match=r"x\.routed\.kicad_sch.*x\.kicad_sch"):
        describe_project(tmp_path / "x.routed.kicad_pro")
