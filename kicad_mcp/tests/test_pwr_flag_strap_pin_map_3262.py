"""SR-3262 — a strap pin tied to a flagged net does not warn against the PWR_FLAG.

A sensor's address strap (BME280 SDO, ``bidirectional``) tied to GND is legal.
GND carries the emitter's PWR_FLAG (``power_out``; without it ERC errors
``power_pin_not_driven``), and KiCad's default pin matrix warns ``pin_to_pin``
on ``bidirectional`` × ``power_out``. The project file now ships the matrix
with that one pair cleared, but only when no ``bidirectional`` pin sits on a
net a part drives.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch.pwr_flag_pin_map import (
    KICAD_DEFAULT_PIN_MAP,
    PIN_TYPE_ORDER,
    classify_flag_straps,
    flag_strap_pin_map,
)

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.project_writer import build_pro
from kicad_mcp.cli import KiCadCli, find_kicad_cli


def _kicad_cli_available() -> bool:
    try:
        find_kicad_cli()
    except Exception:
        return False
    return True


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not found")


def _net(name, nodes, **kw):
    return SimpleNamespace(name=name, nodes=nodes, **kw)


TYPES = {
    ("U2", "5"): "bidirectional", ("U2", "3"): "bidirectional",
    ("U2", "1"): "power_in", ("U2", "8"): "power_in",
    ("U1", "5"): "power_out", ("U1", "1"): "power_in",
    ("C1", "1"): "passive", ("C1", "2"): "passive", ("R1", "1"): "passive",
}


def _t(ref, pad):
    return TYPES.get((ref, pad))


_GND_STRAP = _net("GND", [("U2", "1"), ("U2", "5"), ("C1", "2")])
_STRAP = {"net": "GND", "ref": "U2", "pad": "5"}


# --- the decision ------------------------------------------------------------

def test_a_strap_on_a_flagged_net_is_downgraded():
    v = classify_flag_straps(
        [_GND_STRAP, _net("+3V3", [("U1", "5"), ("U2", "8"), ("C1", "1")])], _t)
    assert v == {"flag_straps": [_STRAP], "part_driven": [], "downgrade": True}


def test_a_bidirectional_pin_on_a_part_driven_net_keeps_the_default_matrix():
    on_rail = _net("+3V3", [("U1", "5"), ("U2", "8"), ("U2", "3")])
    v = classify_flag_straps([_GND_STRAP, on_rail], _t)
    assert v["flag_straps"] == [_STRAP]
    assert v["part_driven"] == [{"net": "+3V3", "ref": "U2", "pad": "3"}]
    assert v["downgrade"] is False
    assert classify_flag_straps([on_rail], _t)["downgrade"] is False


def test_a_net_that_gets_no_flag_is_not_a_flag_strap():
    for net in (
        _net("SDA", [("U2", "3"), ("R1", "1")]),                    # a signal
        _net("GND", [("U2", "1"), ("U2", "5")], pwr_flag=False),    # author said no flag
        _net("GND", [("U2", "1"), ("C1", "2")]),                    # no bidirectional pin
    ):
        v = classify_flag_straps([net], _t)
        assert v == {"flag_straps": [], "part_driven": [], "downgrade": False}


def test_a_rail_drawn_with_a_power_symbol_is_flagged_without_a_power_in_pin():
    v = classify_flag_straps([_net("GND", [("U2", "5"), ("C1", "2")])], _t)
    assert v["flag_straps"] == [_STRAP] and v["downgrade"] is True


# --- the matrix --------------------------------------------------------------

def test_the_matrix_differs_from_kicads_default_in_one_pair_only():
    bidi, pout = PIN_TYPE_ORDER.index("bidirectional"), PIN_TYPE_ORDER.index("power_out")
    assert KICAD_DEFAULT_PIN_MAP[bidi][pout] == KICAD_DEFAULT_PIN_MAP[pout][bidi] == 1
    moved = {(r, c) for r in range(12) for c in range(12)
             if flag_strap_pin_map()[r][c] != KICAD_DEFAULT_PIN_MAP[r][c]}
    assert moved == {(bidi, pout), (pout, bidi)}
    assert flag_strap_pin_map()[bidi][pout] == 0
    # a real output against a source is still an error
    out = PIN_TYPE_ORDER.index("output")
    assert flag_strap_pin_map()[out][pout] == 2


def test_build_pro_writes_a_pin_map_only_when_given(tmp_path):
    build_pro(tmp_path / "a.kicad_pro", sheet_uuid="u")
    assert "pin_map" not in json.loads((tmp_path / "a.kicad_pro").read_text())["erc"]
    build_pro(tmp_path / "b.kicad_pro", sheet_uuid="u", erc_pin_map=flag_strap_pin_map())
    assert (json.loads((tmp_path / "b.kicad_pro").read_text())["erc"]["pin_map"]
            == flag_strap_pin_map())


# --- the emitted project, under kicad-cli ------------------------------------
# The issue's shape, cut down: a BME280 with SDO (pin 5) strapped to GND, VDD
# from outside the sheet through a connector.
def _spec(sdo_net: str = "GND", regulator: bool = False) -> dict:
    parts = [
        {"ref": "U2", "value": "BME280", "symbol": "Sensor:BME280",
         "footprint": "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering"},
        {"ref": "C3", "value": "100nF", "footprint": "0402", "symbol": "Device:C"},
        {"ref": "J2", "value": "I2C", "symbol": "Connector_Generic:Conn_01x04",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"},
    ]
    nets = {
        "+3V3": [["U2", "8"], ["U2", "6"], ["U2", "2"], ["C3", "1"], ["J2", "1"]],
        "GND": [["U2", "1"], ["U2", "7"], ["C3", "2"], ["J2", "2"]],
        "SDA": [["U2", "3"], ["J2", "3"]],
        "SCL": [["U2", "4"], ["J2", "4"]],
    }
    nets[sdo_net].append(["U2", "5"])
    if regulator:
        parts.append({"ref": "U1", "value": "AP2112K-3.3", "footprint": "SOT-23-5",
                      "symbol": "Regulator_Linear:AP2112K-3.3"})
        nets["+3V3"].append(["U1", "5"])
        nets["GND"].append(["U1", "2"])
        nets["VBUS"] = [["U1", "1"], ["U1", "3"]]
    return {"parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


def _violations(sch: Path, tmp_path: Path) -> list[tuple[str, str]]:
    report = KiCadCli().erc(sch, tmp_path / "erc.json").report or {}
    return sorted((v["severity"], v["type"])
                  for sheet in report.get("sheets", [])
                  for v in sheet.get("violations", []))


@need_kicad_cli
def test_strap_to_gnd_is_erc_clean_and_keeps_its_flag(tmp_path):
    out = build_project(_spec(), tmp_path / "p", project_name="strap", sch_gd_levers={})
    sch, pro = Path(out["files"]["sch"]), Path(out["files"]["pro"])
    assert out["erc_flag_straps"] == {
        "pins": [{"net": "GND", "ref": "U2", "pad": "5"}],
        "part_driven": [], "downgraded": True}
    # the flag is still there: dropping it would trade the warning for an error
    assert '(lib_id "power:PWR_FLAG")' in sch.read_text()
    got = _violations(sch, tmp_path)
    assert ("warning", "pin_to_pin") not in got
    assert not [v for v in got if v[0] == "error"], got

    # the fixture does have the shape: on KiCad's default matrix it warns
    doc = json.loads(pro.read_text())
    assert doc["erc"].pop("pin_map") == flag_strap_pin_map()
    pro.write_text(json.dumps(doc, indent=2) + "\n")
    assert ("warning", "pin_to_pin") in _violations(sch, tmp_path)


def test_the_strap_sheets_flags_all_sit_on_their_nets(tmp_path):
    """SR-3638 / SR-3104, without kicad-cli: the ERC errors the test above saw on main
    were the +3V3 flag left on a dead lead. ``_relocate_crossing_stubs`` re-stubbed
    the +3V3 glyph off the SDA run and kept the flag's stub on the old lead."""
    from kicad_mcp.authoring.sch_gd.verification.flag_attach import detached_power_flags

    out = build_project(_spec(), tmp_path / "p", project_name="strap", sch_gd_levers={})
    assert detached_power_flags(Path(out["files"]["sch"])) == []


def test_strap_to_a_regulator_rail_keeps_kicads_default_matrix(tmp_path):
    # board-only: the project file is the same one a full build writes
    out = build_project(_spec(sdo_net="+3V3", regulator=True), tmp_path / "p",
                        project_name="strap", schematic=False)
    assert "erc_flag_straps" not in out
    assert "pin_map" not in json.loads(Path(out["files"]["pro"]).read_text())["erc"]


def test_the_board_only_project_file_carries_the_same_matrix(tmp_path):
    out = build_project(_spec(), tmp_path / "p", project_name="strap", schematic=False)
    assert out["erc_flag_straps"]["downgraded"] is True
    doc = json.loads(Path(out["files"]["pro"]).read_text())
    assert doc["erc"]["pin_map"] == flag_strap_pin_map()
