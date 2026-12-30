"""SR-545 — multi-sheet builds must not sheet-qualify their net names.

A net used on exactly one sheet became a plain ``(label …)``, which KiCad
qualifies with the sheet path. The schematic netlist then said
``/buzzer/BUZZ_DRV`` while the PCB pad carried the bare spec name
``BUZZ_DRV``, so ``kicad-cli pcb drc --schematic-parity`` reported one
``net_conflict`` per pad — 35 and 41 on the two asset-tag variants, out of
53 / 59 total parity items. The boards were functionally right; the check
that is supposed to PROVE that was unusable on any design with >1 sheet.
"""
from __future__ import annotations

import re

from kicad_mcp.authoring import build_project


def _spec() -> dict:
    """Two sheets. BUZZ_DRV lives only on 'buzzer'; VBUS spans both."""
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32",
             "symbol": "MCU_Microchip_ATmega:ATmega328P-A", "no_connect": {"18": "AVCC"},
             "at_mm": [120, 100], "sheet": "logic"},
            {"ref": "R2", "value": "10k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [150, 100],
             "sheet": "buzzer"},
            {"ref": "R1", "value": "100k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [160, 100], "sheet": "buzzer"},
        ],
        "nets": [
            # Sheet-local: both nodes on 'buzzer'.
            {"name": "BUZZ_DRV", "nodes": [["R2", "1"], ["R1", "1"]]},
            # Cross-sheet.
            {"name": "VBUS", "nodes": [["U1", "4"], ["R1", "2"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["R2", "2"]]},
        ],
    }


def _labels(path):
    """``{net_name: {label kinds}}`` across one emitted sheet file."""
    text = path.read_text()
    out: dict[str, set[str]] = {}
    for kind, name in re.findall(
            r"\((label|global_label|hierarchical_label)\s+\"([^\"]+)\"", text):
        out.setdefault(name, set()).add(kind)
    return out


def _sheet_files(out_dir):
    return sorted(p for p in out_dir.glob("*.kicad_sch"))


def test_sheet_local_net_is_emitted_global_by_default(tmp_path):
    build_project(spec=_spec(), out_dir=str(tmp_path), project_name="x")
    kinds: set[str] = set()
    for f in _sheet_files(tmp_path):
        kinds |= _labels(f).get("BUZZ_DRV", set())
    assert kinds, "BUZZ_DRV was not labelled at all"
    assert "label" not in kinds, (
        "BUZZ_DRV emitted as a plain local label — KiCad will qualify it as "
        "/buzzer/BUZZ_DRV and every pad on it becomes a parity net_conflict"
    )
    assert "global_label" in kinds


def test_single_sheet_design_is_untouched_when_asked(tmp_path):
    """SR-545's every-label promotion is the multi-sheet rule. A flat design gets ONE global
    label per net by default since SR-1797 (test_one_global_label_1797); with that off it
    grows none."""
    spec = _spec()
    for p in spec["parts"]:
        p.pop("sheet", None)
    build_project(spec=spec, out_dir=str(tmp_path), project_name="x",
                  single_sheet_global_labels=False)
    kinds = _labels(tmp_path / "x.kicad_sch").get("BUZZ_DRV", set())
    assert "global_label" not in kinds
