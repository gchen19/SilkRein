"""SR-548 — an author-declared ``rotation_deg`` must reach the emitted symbol.

The field was accepted by the spec, validated, and then overwritten by the
placer's per-footprint default with no warning: the worst of the three
options. It also removed the only user-side lever to try against SR-542, so
that failure read as "rotation doesn't help" rather than "rotation was never
applied".
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec


def _spec(rotation=None) -> dict:
    y1 = {"ref": "Y1", "value": "32.768kHz",
          "footprint": "Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm",
          "symbol": "Device:Crystal", "at_mm": [140, 100]}
    if rotation is not None:
        y1["rotation_deg"] = rotation
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32",
             "symbol": "MCU_Microchip_ATmega:ATmega328P-A", "no_connect": {"18": "AVCC"},
             "at_mm": [120, 100]},
            y1,
            {"ref": "C1", "value": "12p", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [150, 95]},
        ],
        "nets": [
            {"name": "XL1", "nodes": [["U1", "7"], ["Y1", "1"], ["C1", "1"]]},
            {"name": "XL2", "nodes": [["U1", "8"], ["Y1", "2"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["U1", "5"]]},
            {"name": "VCC", "nodes": [["U1", "4"]]},
        ],
    }


def _emitted_rotation(sch_text: str, lib_id: str) -> float:
    m = re.search(
        r'\(lib_id "' + re.escape(lib_id) + r'"\)\s*'
        r"\(at ([\d.\-]+) ([\d.\-]+) ([\d.\-]+)\)",
        sch_text)
    assert m, f"{lib_id} not emitted"
    return float(m.group(3))


def test_parse_spec_distinguishes_declared_from_default():
    """"declared 0°" and "didn't say" must not collapse — that ambiguity is
    why honouring the field at all needs a separate channel."""
    declared = parse_spec(_spec(rotation=0))
    silent = parse_spec(_spec())
    y_declared = next(p for p in declared.parts if p.ref == "Y1")
    y_silent = next(p for p in silent.parts if p.ref == "Y1")
    assert y_declared.sch_rotation_deg == 0.0
    assert y_silent.sch_rotation_deg is None


@pytest.mark.parametrize("angle", [90.0, 270.0])
def test_declared_rotation_reaches_the_symbol(tmp_path, angle):
    build_project(spec=_spec(rotation=angle), out_dir=str(tmp_path),
                  project_name="x", sheet_layout="search")
    text = (tmp_path / "x.kicad_sch").read_text()
    assert _emitted_rotation(text, "Device:Crystal") == angle


def test_undeclared_parts_keep_the_placer_default(tmp_path):
    """Off-path byte-behaviour: a part that declares nothing is untouched."""
    build_project(spec=_spec(rotation=90.0), out_dir=str(tmp_path),
                  project_name="x", sheet_layout="search")
    text = (tmp_path / "x.kicad_sch").read_text()
    assert _emitted_rotation(text, "Device:C") == 0.0
