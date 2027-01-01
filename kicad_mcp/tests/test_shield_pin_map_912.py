"""#912 — an older USB-C symbol numbers the shield pin S1 and KiCad's footprints name the pad SH.

The build still refuses, since nothing says that the two are the same. It now gives the exact
``pin_map`` that says so, ready to paste into the spec.
"""
from __future__ import annotations

import json
import re
import shutil

import pytest
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring.pcb.pin_pad_map import shield_pin_map
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

from kicad_mcp.authoring.project_builder import build_project
from silkrein.authoring.authoring.spec_check import check_spec

_STOCK = "Connector:USB_C_Receptacle_USB2.0_16P"
_OLD = "Old:USB_C_Receptacle_USB2.0_16P"
_LAND = "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12"
_GROUND, _VBUS = ("A1", "A12", "B1", "B12"), ("A4", "A9", "B4", "B9")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _usb(shield: str = "S1", **part) -> dict:
    """The stock receptacle with its shield pin renumbered, as older symbols have it, on a
    footprint whose shield pad is ``SH``."""
    try:
        stock = SymbolCatalog().block(_STOCK)
    except (LookupError, ValueError, OSError):
        pytest.skip("KiCad's symbol library is not installed")
    assert '(number "SH"' in stock
    old = stock.replace('(number "SH"', f'(number "{shield}"').replace(_STOCK, _OLD)
    return {"_lib_symbols": {_OLD: old},
            "parts": [{"ref": "J1", "value": "USB-C", "symbol": _OLD, "footprint": _LAND,
                       **part},
                      {"ref": "R1", "value": "1k", "symbol": "Device:R", "footprint": "0603"}],
            "nets": [{"name": "GND", "nodes": [["J1", p] for p in (*_GROUND, shield)]
                      + [["R1", "1"]]},
                     {"name": "VBUS", "nodes": [["J1", p] for p in _VBUS] + [["R1", "2"]]}]}


def _refusal(spec: dict, tmp_path) -> str:
    with pytest.raises(SchematicBuildError) as exc:
        build_project(spec, tmp_path, project_name="t")
    assert exc.value.code == "node_without_pad" and exc.value.parts == ("J1",)
    return str(exc.value)


def _pasted(message: str) -> dict:
    """The pin_map a reader copies out of the message: JSON as it stands."""
    return json.loads(re.search(r'"pin_map": (\{.*?\})', message).group(1))


def test_the_refusal_has_the_pin_map_to_paste(tmp_path):
    said = _refusal(_usb(), tmp_path)
    assert '"pin_map": {"S1": "SH"}' in said and "has no pad for symbol pin(s) S1 (GND)" in said
    (row,) = [f for f in check_spec(_usb(), forecast=False)["findings"]
              if f["rule"] == "structure.node_without_pad"]
    assert '"pin_map": {"S1": "SH"}' in row["message"]


def test_what_the_part_already_maps_is_kept(tmp_path):
    spec = _usb(pin_map={"X1": "A5"})
    assert _pasted(_refusal(spec, tmp_path)) == {"X1": "A5", "S1": "SH"}


@needs_kicad
def test_the_pasted_pin_map_builds(tmp_path):
    spec = _usb()
    spec["parts"][0]["pin_map"] = _pasted(_refusal(spec, tmp_path / "no"))
    res = build_project(spec, tmp_path / "yes", project_name="t")
    assert res["netlist_partition"]["ok"] is True
    assert "nodes_without_pad" not in res["netlist_partition"]


@pytest.mark.parametrize(("pin", "pads", "want"), [
    ("S1", ["A1", "SH"], {"S1": "SH"}),
    ("SHIELD", ["A1", "SH"], {"SHIELD": "SH"}),
    ("S1", ["A1", "MP"], {}),                   # a mounting pad is not said to be the shield
    ("A13", ["A1", "SH"], {}),                  # another pin that is missing
    ("S", ["A1", "SH"], {}),                    # a source pin
])
def test_only_a_shield_pin_and_a_shield_pad_are_paired(pin, pads, want):
    assert shield_pin_map([{"ref": "J1", "pin": pin, "net": "GND", "pads": pads}]) == want


def test_another_pin_without_a_pad_still_asks_for_the_datasheet(tmp_path):
    spec = _usb()
    spec["nets"][0]["nodes"].append(["J1", "A99"])
    with pytest.raises((SchematicBuildError, ValueError)) as exc:
        build_project(spec, tmp_path, project_name="t")
    assert '"S1": "SH"' in str(exc.value) and "(symbol pin → pad)" in str(exc.value)
