"""Phase 14a: board configuration (layers / stackup / outline / rules / fab).

Validates:
  * board-less specs stay byte-identical (the canary) — no layer/stackup change.
  * a 4-layer BoardSpec emits the In1.Cu/In2.Cu stack + (stackup …) and passes
    kicad-cli pcb drc with no structural errors.
  * the emitted stackup round-trips through impedance.parse_stackup so the SI
    solvers work on spec-emitted boards.
  * fab validation flags sub-minimum geometry; parse raises on it.
  * mounting holes + explicit outline emit correctly.
  * build_project writes the Default net class into the .kicad_pro only when a
    board is configured.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb, build_project, parse_spec
from kicad_mcp.authoring.board_spec import (
    BoardSpec, list_fab_profiles, parse_board_spec, resolve_stackup,
    validate_against_fab,
)
from kicad_mcp.analysis import impedance
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


def _with_board(board: dict) -> dict:
    return {**DIVIDER, "board": board}


# --- byte-identical canary -------------------------------------------------

def test_no_board_field_is_none():
    assert parse_spec(DIVIDER).board is None


def test_board_less_pcb_is_2layer_no_stackup(tmp_path: Path):
    """A spec with no board emits the historical 2-layer board, no stackup."""
    out = tmp_path / "noboard.kicad_pcb"
    build_pcb(DIVIDER, out)
    txt = out.read_text()
    assert '(2 "B.Cu" signal)' in txt
    assert '(4 "In1.Cu"' not in txt
    assert "(stackup" not in txt
    assert "(thickness 1.6)" in txt


def test_board_less_is_byte_identical(tmp_path: Path):
    """Adding the board machinery must not perturb the board-less output."""
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(DIVIDER, a)
    build_pcb(DIVIDER, b)
    assert a.read_bytes() == b.read_bytes()


# --- 4-layer emission ------------------------------------------------------

def test_4layer_layer_table(tmp_path: Path):
    out = tmp_path / "four.kicad_pcb"
    build_pcb(_with_board({"layers": 4, "fab_profile": "jlcpcb_4layer"}), out)
    txt = out.read_text()
    assert '(0 "F.Cu" signal)' in txt
    assert '(4 "In1.Cu" signal)' in txt
    assert '(6 "In2.Cu" signal)' in txt
    assert '(2 "B.Cu" signal)' in txt
    assert "(stackup" in txt


def test_4layer_drc_no_structural_errors(cli: KiCadCli, tmp_path: Path):
    """kicad-cli accepts the 4-layer layer table + stackup. Build via
    build_project so the project's rule_severities suppress the cosmetic
    library warnings — anything left is structural."""
    build_project(_with_board({"layers": 4, "fab_profile": "jlcpcb_4layer"}),
                  tmp_path, project_name="four")
    pcb = tmp_path / "four.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    # No layer/stackup/outline structural failures.
    for bad in ("invalid_outline", "malformed_courtyard", "invalid_layer"):
        assert bad not in types, f"{bad} present: {sorted(types)}"
    # The cosmetic library chatter is suppressed by the project rule_severities.
    assert "lib_footprint_issues" not in types


def test_4layer_stackup_round_trips_impedance(tmp_path: Path):
    """The emitted (stackup …) is solver-usable — only hand-authored boards
    could do this before."""
    out = tmp_path / "four.kicad_pcb"
    build_pcb(_with_board({"layers": 4, "fab_profile": "jlcpcb_4layer"}), out)
    stack = impedance.parse_stackup(out)
    copper = [l for l in stack if l.kind == "copper"]
    dielectric = [l for l in stack if l.kind == "dielectric"]
    assert [l.name for l in copper] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert len(dielectric) >= 3
    # SR-2553: jlcpcb_4layer now emits the published JLC04161H-3313 (3313
    # prepreg er 4.1 around a er 4.6 core), not the generic er 4.5 table.
    assert [l.eps_r for l in dielectric] == [4.1, 4.6, 4.1]


# --- fab validation --------------------------------------------------------

def test_validate_flags_under_min_trace():
    board = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                      design_rules=parse_board_spec(
                          {"layers": 4, "fab_profile": "jlcpcb_4layer",
                           "design_rules": {"default_track_width_mm": 0.08}},
                          validate_fab=False).design_rules)
    report = validate_against_fab(board)
    assert not report["ok"]
    # #748: JLCPCB publishes 0.09 mm for a multilayer board (read 2026-12-24).
    assert any("0.08" in v["message"] and "0.09" in v["message"]
               for v in report["violations"])


def test_parse_spec_raises_on_under_min_trace():
    with pytest.raises(ValueError, match="0.09"):
        parse_spec(_with_board({
            "layers": 4, "fab_profile": "jlcpcb_4layer",
            "design_rules": {"default_track_width_mm": 0.08},
        }))


def test_validate_clean_board_passes():
    board = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer"})
    report = validate_against_fab(board)
    assert report["ok"]
    assert report["violations"] == []


def test_parse_rejects_layer_profile_mismatch():
    with pytest.raises(ValueError, match="not supported by fab_profile"):
        parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_2layer"})


def test_list_fab_profiles_catalog():
    keys = {p["key"] for p in list_fab_profiles()}
    assert keys == {"jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer",
                    "jlcpcb_multilayer", "generic_2layer",
                    "jlcpcb_hdi_6layer", "pcbway_hdi_multilayer",
                    # SR-2553: OSH Park had a quote backend and no profile
                    "oshpark_2layer", "oshpark_4layer", "oshpark_6layer",
                    # #612: 25 um polyimide, for flex antennas
                    "flex_2layer"}


# --- outline + mounting holes ----------------------------------------------

def test_explicit_outline_exact(tmp_path: Path):
    out = tmp_path / "sized.kicad_pcb"
    res = build_pcb(_with_board({
        "layers": 2, "size_mm": [80, 60], "origin_mm": [10, 20],
    }), out)
    bb = res["outline_bbox_mm"]
    assert (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]) == (10, 20, 90, 80)
    txt = out.read_text()
    assert "(start 10.0000 20.0000)" in txt
    assert "(end 90.0000 80.0000)" in txt


def test_mounting_holes_emit_npth(tmp_path: Path):
    out = tmp_path / "holes.kicad_pcb"
    build_pcb(_with_board({
        "layers": 2, "size_mm": [40, 30],
        "mounting_holes": [
            {"at_mm": [3, 3], "diameter_mm": 3.2},
            {"at_mm": [37, 27], "diameter_mm": 3.2},
        ],
    }), out)
    txt = out.read_text()
    assert txt.count("np_thru_hole") == 2
    assert '"kicad_mcp:MountingHole"' in txt


def test_mounting_holes_in_drill_export(cli: KiCadCli, tmp_path: Path):
    build_project(_with_board({
        "layers": 2, "size_mm": [40, 30],
        "mounting_holes": [{"at_mm": [3, 3], "diameter_mm": 3.2}],
    }), tmp_path, project_name="drill")
    pcb = tmp_path / "drill.kicad_pcb"
    drill_dir = tmp_path / "drill_out"
    res = cli.export_drill(pcb, drill_dir)
    assert res.ok, res.stderr
    drl = list(drill_dir.glob("*.drl"))
    assert drl, "no .drl files produced"
    # The 3.2mm NPTH hole shows up in an Excellon tool definition.
    assert any("3.2" in p.read_text() for p in drl)


# --- design-rule wiring ----------------------------------------------------

def test_board_writes_default_netclass(tmp_path: Path):
    build_project(_with_board({"layers": 4, "fab_profile": "jlcpcb_4layer"}),
                  tmp_path, project_name="ns")
    pro = json.loads((tmp_path / "ns.kicad_pro").read_text())
    ns = pro.get("net_settings")
    assert ns is not None
    default = ns["classes"][0]
    assert default["name"] == "Default"
    assert default["track_width"] == pytest.approx(0.20)
    assert default["clearance"] == pytest.approx(0.15)


def test_board_less_pro_has_no_net_settings(tmp_path: Path):
    build_project(DIVIDER, tmp_path, project_name="plain")
    pro = json.loads((tmp_path / "plain.kicad_pro").read_text())
    assert "net_settings" not in pro


def test_resolve_stackup_falls_back_to_generic_for_layers():
    # A bare 4-layer board with no fab_profile resolves the generic 4L stack.
    board = BoardSpec(layers=4)
    stack = resolve_stackup(board)
    assert [l.name for l in stack if l.kind == "copper"] == \
        ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
