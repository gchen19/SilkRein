"""SR-2054 — a LETHAL whose kind none of build_project's four ``lethal_*`` fields
reports (``power_glyph_on_label``, ``label_over_label``, ...) is reported in
``lethal_other`` instead of reaching the caller as four empty fields."""
from __future__ import annotations

import shutil
from pathlib import Path

from kicad_mcp.authoring import (
    _scan_lethal_other,
    _scan_lethal_wire_on_body,
    _scan_net_merge,
    _scan_visual_shorts,
    build_project,
)
from kicad_mcp.authoring.sch.boundary_score import score_schematic

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"


def _sheet_dir(tmp_path: Path, src: Path) -> Path:
    d = tmp_path / "out"
    d.mkdir()
    shutil.copy(src, d / "s.kicad_sch")
    return d


def test_a_glyph_on_a_label_is_in_lethal_other_and_in_no_other_field(tmp_path):
    # This sheet's VCC glyph is drawn on label 'D0' — a power_glyph_on_label LETHAL.
    d = _sheet_dir(tmp_path, _FX / "bus_with_third_consumer" / "initial.kicad_sch")
    other = _scan_lethal_other(d)
    assert other["by_kind"].get("power_glyph_on_label", 0) >= 1, other
    assert other["total"] == len(other["items"]) == sum(other["by_kind"].values())

    four = (_scan_visual_shorts(d, False)["items"] + _scan_net_merge(d, False)["items"]
            + _scan_lethal_wire_on_body(d, False)["items"])
    assert not {it["violation"] for it in four} & set(other["by_kind"])


def test_every_lethal_in_the_frame_is_reported_somewhere(tmp_path):
    # The invariant the field exists for: no LETHAL the scorer finds in the
    # visual-short frame is missing from every field of the result.
    d = _sheet_dir(tmp_path, _FX / "ltm4644" / "good_placement.kicad_sch")
    sc = score_schematic(d / "s.kicad_sch", detect_net_merge=True,
                         detect_overlay_short=True)
    found = {v.kind.value for v in sc.lethal}
    reported = {it["violation"] for it in
                _scan_visual_shorts(d, False)["items"] + _scan_net_merge(d, False)["items"]
                + _scan_lethal_wire_on_body(d, False)["items"]
                + _scan_lethal_other(d)["items"]}
    assert "label_over_label" in found
    assert found <= reported, found - reported


def test_a_clean_sheet_reports_nothing(tmp_path):
    d = _sheet_dir(tmp_path, _FX / "opamp_inverter" / "hand_wired.kicad_sch")
    assert _scan_lethal_other(d) == {"total": 0, "by_kind": {}, "items": []}


def test_build_project_carries_the_field(tmp_path):
    spec = {
        "parts": [
            {"ref": "R1", "symbol": "Device:R", "value": "10k",
             "footprint": "Resistor_SMD:R_0603_1608Metric"},
            {"ref": "R2", "symbol": "Device:R", "value": "10k",
             "footprint": "Resistor_SMD:R_0603_1608Metric"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"]]},
        ],
    }
    r = build_project(spec, tmp_path, project_name="t")
    assert set(r["lethal_other"]) == {"total", "by_kind", "items"}
    assert r["lethal_other"]["total"] == len(r["lethal_other"]["items"])
