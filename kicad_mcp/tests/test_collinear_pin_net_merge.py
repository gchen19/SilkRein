"""SR-542 — a 2-pin symbol with collinear HORIZONTAL pins must not be shorted.

``Device:Crystal``'s pins sit at local ``x = ±3.81, y = 0``. The legacy +X
label stub from pin 1 runs straight through the body and terminates on pin 2,
so both net labels land on one wire component and KiCad reports
``multiple_net_names: Both XL1 and XL2 are attached to the same items; XL1
will be used in the netlist`` — one of the two declared nets is silently
discarded. Every crystal oscillator emitted by ``build_project`` was
electrically wrong, and the default gate said green (SR-543).

``Device:R`` / ``Device:C`` have VERTICAL pins and never reproduced it, which
is what identifies the trigger as the collinear-horizontal pin pair rather
than the part or the oscillator topology.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch.boundary_score import (
    ViolationKind, score_schematic,
)


def _osc_spec(y_pin_part: bool = False) -> dict:
    """MCU + a 2-pin part between two distinct nets + two load caps.

    ``y_pin_part`` swaps the crystal for a vertical-pin ``Device:R`` — the
    control that never shorted.
    """
    two_pin = (
        {"ref": "Y1", "value": "1k", "footprint": "0402",
         "symbol": "Device:R", "at_mm": [140, 100]}
        if y_pin_part else
        {"ref": "Y1", "value": "32.768kHz",
         "footprint": "Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm",
         "symbol": "Device:Crystal", "at_mm": [140, 100]}
    )
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32",
             "symbol": "MCU_Microchip_ATmega:ATmega328P-A",
             "at_mm": [120, 100], "no_connect": {"18": "AVCC, not the subject"}},
            two_pin,
            {"ref": "C1", "value": "12p", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [150, 95]},
            {"ref": "C2", "value": "12p", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [150, 105]},
        ],
        "nets": [
            {"name": "XL1", "nodes": [["U1", "7"], ["Y1", "1"], ["C1", "1"]]},
            {"name": "XL2", "nodes": [["U1", "8"], ["Y1", "2"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["U1", "5"]]},
            {"name": "VCC", "nodes": [["U1", "4"]]},
        ],
    }


def _net_merges(sch_path):
    sc = score_schematic(sch_path, detect_net_merge=True)
    return [v for v in sc.lethal if v.kind == ViolationKind.NET_MERGE]


@pytest.mark.parametrize("symbol", ["Device:Crystal", "Device:Crystal_GND24"])
def test_crystal_nets_are_not_bonded(tmp_path, symbol):
    spec = _osc_spec()
    spec["parts"][1]["symbol"] = symbol
    build_project(spec=spec, out_dir=str(tmp_path), project_name="x")
    merges = _net_merges(tmp_path / "x.kicad_sch")
    assert not merges, (
        f"{symbol} bonded its two nets: "
        + "; ".join(v.description for v in merges)
    )


def test_vertical_pin_control_still_clean(tmp_path):
    """The control that never reproduced — guards against a fix that works by
    perturbing every 2-pin emission instead of the collinear case."""
    build_project(spec=_osc_spec(y_pin_part=True), out_dir=str(tmp_path),
                  project_name="x")
    assert not _net_merges(tmp_path / "x.kicad_sch")


def test_no_stub_terminates_on_a_foreign_net_pin(tmp_path):
    """The mechanism, not just the symptom: no emitted wire endpoint may
    coincide with a pin tip carrying a different net."""
    import re

    build_project(spec=_osc_spec(), out_dir=str(tmp_path), project_name="x")
    text = (tmp_path / "x.kicad_sch").read_text()

    # Y1 is placed by the placer; find it, then derive its two pin tips from
    # Device:Crystal's known local pin x offsets.
    m = re.search(
        r'\(lib_id "Device:Crystal"\)\s*\(at ([\d.\-]+) ([\d.\-]+) ([\d.\-]+)\)',
        text)
    assert m, "crystal symbol not emitted"
    cx, cy = float(m.group(1)), float(m.group(2))
    pin1 = (round(cx - 3.81, 2), round(cy, 2))
    pin2 = (round(cx + 3.81, 2), round(cy, 2))

    wires = [
        (round(float(a), 2), round(float(b), 2),
         round(float(c), 2), round(float(d), 2))
        for a, b, c, d in re.findall(
            r"\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*"
            r"\(xy ([\d.\-]+) ([\d.\-]+)\)",
            text)
    ]
    # A wire spanning pin1 -> pin2 (in either order) is the short itself.
    for ax, ay, bx, by in wires:
        assert {(ax, ay), (bx, by)} != {pin1, pin2}, (
            f"wire runs pin1 {pin1} -> pin2 {pin2} through the crystal body — "
            "that bonds XL1 and XL2"
        )
