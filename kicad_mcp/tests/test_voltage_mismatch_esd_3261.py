"""SR-3261 — a protection part's rail pin does not put its I/O pins in that domain.

soc_bringup_straps (both Opus runs of SR-3209) reported two voltage mismatches:
USB_DP / USB_DM "3.3 V vs 5 V". The 5 V endpoint was U5, a USBLC6-2SC6 ESD
array whose VBUS reference pin sits on the 5 V rail. A clamp neither drives
nor receives the data lines, so its reference rail says nothing about their
logic level. ``check_voltage_mismatch`` now leaves protection parts (as
``connector_protection._protection`` recognises them) out of the domain
census — and still flags a real 5 V driver on a 3.3 V input, ESD array or not.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis import NetGraph, annotate, check_voltage_mismatch


def _node(ref, pin, fn=None, pt=None):
    return {"ref": ref, "pin": pin, "pinfunction": fn, "pintype": pt}


def _esd(ref="U5", **over):
    comp = {"ref": ref, "value": "USBLC6-2SC6",
            "lib_id": "Power_Protection:USBLC6-2SC6",
            "description": "Very low capacitance ESD protection diode, "
                           "2 data-line, SOT-23-6"}
    comp.update(over)
    return comp


def _soc_usb(esd: dict, *, driver_5v: bool = False) -> dict:
    """ESP32-S3 (3.3 V) USB D+/D- to a USB-C receptacle through an ESD array
    whose VBUS reference pin is on the 5 V rail — the soc_bringup_straps shape.

    ``driver_5v`` adds U9, a 5 V part driving USB_DP: a genuine mismatch.
    """
    comps = [
        {"ref": "U1", "value": "ESP32-S3-WROOM-1",
         "lib_id": "RF_Module:ESP32-S3-WROOM-1"},
        {"ref": "J1", "value": "USB_C_Receptacle_USB2.0_16P",
         "lib_id": "Connector:USB_C_Receptacle_USB2.0_16P"},
        esd,
    ]
    vbus = [_node("J1", "A4", "VBUS", "passive"),
            _node(esd["ref"], "5", "VBUS", "passive")]
    dp = [_node("U1", "14", "USB_D+", "bidirectional"),
          _node("J1", "A6", "D+", "bidirectional"),
          _node(esd["ref"], "1", "I/O1", "passive"),
          _node(esd["ref"], "6", "I/O1", "passive")]
    if driver_5v:
        comps.append({"ref": "U9", "value": "74HCT1G125",
                      "lib_id": "74xGxx:74AHCT1G125"})
        vbus.append(_node("U9", "5", "VCC", "power_in"))
        dp.append(_node("U9", "4", "Y", "output"))
    return {
        "components": comps,
        "nets": [
            {"name": "VBUS", "code": "1", "nodes": vbus},
            {"name": "+3V3", "code": "2", "nodes": [
                _node("U1", "2", "3V3", "power_in")]},
            {"name": "GND", "code": "3", "nodes": [
                _node("U1", "1", "GND", "power_in"),
                _node(esd["ref"], "2", "GND", "passive")]},
            {"name": "USB_DP", "code": "4", "nodes": dp},
            {"name": "USB_DM", "code": "5", "nodes": [
                _node("U1", "13", "USB_D-", "bidirectional"),
                _node("J1", "A7", "D-", "bidirectional"),
                _node(esd["ref"], "3", "I/O2", "passive"),
                _node(esd["ref"], "4", "I/O2", "passive")]},
        ],
    }


def _check(describe: dict) -> dict:
    g = NetGraph.from_describe(describe)
    annotate(g)
    return check_voltage_mismatch(g)


def _flagged_nets(result: dict) -> set[str]:
    return {r["net"] for r in result["violations"] + result["warnings"]}


def _endpoint_refs(result: dict, net: str) -> set[str]:
    rec = next(r for r in result["violations"] + result["warnings"]
               if r["net"] == net)
    return {e["ref"] for d in rec["voltage_domains"] for e in d["endpoints"]}


def test_esd_array_vbus_pin_is_a_5v_rail():
    """Precondition: the ESD array's VBUS pin IS read as power_in on a 5 V
    rail — that is what put USB_DP/USB_DM in two domains before SR-3261."""
    g = NetGraph.from_describe(_soc_usb(_esd()))
    annotate(g)
    assert g.pin_function("U5", "5") == "power_in"
    assert g.net_tags["VBUS"].voltage_nominal_v == 5.0
    assert g.net_tags["USB_DP"].kind == "signal"


@pytest.mark.parametrize("esd", [
    _esd(),                                                   # library
    _esd(lib_id="soc_node:USBLC6-2SC6"),                      # value
    _esd(lib_id="soc_node:U_ESD", value="U_ESD",
         description="ESD protection array for USB 2.0"),     # description
    _esd(lib_id="soc_node:U_ESD", value="U_ESD", description="",
         role="protection"),                                  # spec role
    _esd(lib_id="Power_Protection:PRTR5V0U2X", value="PRTR5V0U2X"),
], ids=["library", "value", "description", "role", "prtr5v0u2x"])
def test_esd_array_reference_rail_does_not_flag_usb_data(esd):
    result = _check(_soc_usb(esd))
    assert result["violation_count"] == 0, result["violations"]
    assert result["warning_count"] == 0, result["warnings"]
    assert "protection_parts_excluded" in result
    assert result["protection_parts_excluded"] == [
        {"ref": "U5", "kind": "esd_array",
         "recognised_by": result["protection_parts_excluded"][0]["recognised_by"],
         "rail": "VBUS"}]


def test_genuine_5v_driver_on_3v3_usb_line_still_flagged():
    """A real 5 V output on the 3.3 V SoC's line is still an error — the ESD
    array on the same net neither hides it nor is reported as an endpoint."""
    result = _check(_soc_usb(_esd(), driver_5v=True))
    assert "USB_DP" in _flagged_nets(result)
    rec = next(r for r in result["violations"] if r["net"] == "USB_DP")
    assert {d["voltage_v"] for d in rec["voltage_domains"]} == {3.3, 5.0}
    assert _endpoint_refs(result, "USB_DP") == {"U1", "U9"}
    assert "USB_DM" not in _flagged_nets(result)


def test_unrecognised_part_on_5v_still_counts():
    """Only protection parts are excluded: an ordinary 5 V chip whose pins
    happen to look like the ESD array's is still a 5 V endpoint."""
    plain = _esd(lib_id="soc_node:U_HUB", value="USB_HUB", description="")
    result = _check(_soc_usb(plain))
    assert {"USB_DP", "USB_DM"} <= _flagged_nets(result)
    assert result["protection_parts_excluded"] == []
