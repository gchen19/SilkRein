"""#783 — a protection array with its pins up stands under the lines of its connector and is wired
to each. The wire of one pin used to run along the ends of the pins beside it, so the drawing came
out wrong and all the lines were joined by name instead."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.loops import way_between

from tests._circuits_366 import written

_CHECKS = Path(__file__).resolve().parents[2] / "experiments" / "rule_layout"
_PARTS = """
J1 | USB_C | Connector:USB_C_Receptacle_USB2.0_14P |
  Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
R1 | 5.1k
R2 | 5.1k
D1 | SP0503BAHT | Power_Protection:SP0503BAHT | Package_TO_SOT_SMD:SOT-143
J2 | HOST | x4
"""
_NETS = """
GND: J1.A1 J1.A12 J1.B1 J1.B12 R1.2 R2.2 D1.1 J2.4
CC2: J1.B5 R2.1
USB_DP: J1.A6 J1.B6 D1.2 J2.1
USB_DM: J1.A7 J1.B7 D1.3 J2.2
"""
_THIRD = {
    "the supply": "CC1: J1.A5 R1.1\nVBUS: J1.A4 J1.A9 J1.B4 J1.B9 D1.4 J2.3",
    "a CC line": "CC1: J1.A5 R1.1 D1.4\nVBUS: J1.A4 J1.A9 J1.B4 J1.B9 J2.3",
}


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Power_Protection:SP0503BAHT" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _support():
    sys.path.insert(0, str(_CHECKS))
    try:
        spec = importlib.util.spec_from_file_location(
            "owner_rules_support_783", _CHECKS / "owner_rules_support.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(_CHECKS))
    return module


@pytest.mark.parametrize("third", sorted(_THIRD))
def test_each_line_of_the_array_is_wired_to_the_connector(third, tmp_path):
    spec = written(_PARTS.strip(), _NETS.strip() + "\n" + _THIRD[third])
    out = draw(spec)
    d = out.drawing
    assert netcheck(d) == set()
    at = {(r, q.net): q.at for r in ("J1", "D1") for q in d.pins(r)}
    shared = ["USB_DP", "USB_DM"] + ["CC1"] * (third == "a CC line")
    for net in shared:
        assert way_between(d, net, at["J1", net], at["D1", net]), f"{net} is joined by name"
    sheet = tmp_path / "usb.kicad_sch"
    sheet.write_text(sheet_text(d))
    said = _support().check(sheet, spec)["protection"]
    assert said["checked"], said
    assert said["findings"] == []
