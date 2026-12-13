"""SR-1253 — a rotated library pass-through footprint carries the rotation on every pad's
``(at x y angle)``: KiCad orients a pad's SHAPE from that absolute angle and only moves
its centre by the footprint rotation. Unrotated parts stay byte-identical (no angle)."""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.library_footprint import (
    emit_library_footprint,
    register_library_footprint,
    resolve_library_footprint_path,
)
from kicad_mcp.authoring.pcb.footprint_registry import FOOTPRINT_CATALOG
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

FP = "Capacitor_SMD:C_1210_3225Metric"


def _emit(rot: float, layer: str = "F.Cu") -> str:
    if resolve_library_footprint_path(FP)[0] is None:
        pytest.skip("stock KiCad footprint libraries not installed")
    key = register_library_footprint(FP)
    spec = {"board": {"layers": 2},
            "parts": [{"ref": "C1", "value": "10uF", "footprint": FP}], "nets": []}
    part = parse_spec(spec).parts[0]
    part = type(part)(**{**part.__dict__, "layer": layer}) if hasattr(part, "__dict__") else part
    return emit_library_footprint(part, FOOTPRINT_CATALOG[key], {}, 10.0, 20.0, rot, "u-1")


def _pad_angles(text: str) -> list[str]:
    return re.findall(r'\(pad "[^"]+"[^\n]*\n\s*\(at [-\d.]+ [-\d.]+ ?([-\d.]*)\)', text)


def test_unrotated_pads_carry_no_angle():
    assert _pad_angles(_emit(0.0)) == ["", ""]


@pytest.mark.parametrize("rot,expect", [(90.0, "90"), (-120.439724, "239.560276"), (180.0, "180")])
def test_rotated_pads_carry_the_footprint_angle(rot, expect):
    angles = _pad_angles(_emit(rot))
    assert len(angles) == 2
    for a in angles:
        assert a and abs(float(a) - float(expect)) < 1e-6, (angles, expect)
