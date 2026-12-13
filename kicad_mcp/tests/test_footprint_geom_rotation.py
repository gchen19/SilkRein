"""Phase 17 F1 — ``footprint_geom`` pad/courtyard world math agrees with pcbnew.

The placer reasons about where a part's pads land via
``footprint_geom.pad_world_positions``; the emitter bounds the Edge.Cuts outline
via ``pcb_writer._compute_pad_bbox``. KiCad's board frame is **y-down**, so a
footprint rotated by ``frot`` lands its pads at ``R(-frot)`` of their local
offsets — the convention ``analysis.pdn._parse_pads`` was verified to share with
pcbnew ``GetPosition``. Before F1 both emitter and placer rotated CCW
(``R(+frot)``), y-mirroring every pad of a 90°/270° part (≈6.6 mm off on a
SOIC-8). These tests pin the corrected agreement at 0/90/180/270°.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import pdn
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG, PartSpec, _emit_footprint,
)

# SOIC-8: pad 1 at local (-2.7, -1.905) — per-pad asymmetric about the x-axis, so
# the rotation *sign* is observable per pad (a y-symmetric chip would hide it).
_FP = "SOIC-8"
_AT = (50.0, 40.0)


def _real_pads(part: PartSpec, doc_path) -> dict[str, tuple[float, float]]:
    """World pad centres via the pcbnew-verified parser, keyed by pad number."""
    cat = FOOTPRINT_CATALOG[part.footprint]
    assigns = {num: (0, "") for (num, _pos, _sz) in cat["pads"]}
    fp = _emit_footprint(part, assigns)
    doc_path.write_text(f"(kicad_pcb (version 20241229)\n{fp}\n)")
    parsed = pdn._parse_pads(sexpr.load(doc_path))
    return {num: parsed[(part.ref, num)].world_at for (num, _p, _s) in cat["pads"]}


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_pad_world_positions_match_parse_pads(rot, tmp_path):
    """``pad_world_positions(rot_deg=rot)`` (the call every placer site makes)
    equals ``_parse_pads`` (pcbnew) for the SOIC-8 at each cardinal rotation."""
    part = PartSpec(ref="U1", value="X", footprint=_FP,
                    at_mm=_AT, pcb_at_mm=_AT, pcb_rotation_deg=float(rot))
    real = _real_pads(part, tmp_path / f"u_{rot}.kicad_pcb")
    model = geom.pad_world_positions(part, at=_AT, rot_deg=rot)
    for num, (rx, ry) in real.items():
        mx, my = model[num]
        assert math.isclose(mx, rx, abs_tol=1e-4) and math.isclose(my, ry, abs_tol=1e-4), \
            f"pad {num} at {rot}°: model {(mx, my)} != pcbnew {(rx, ry)}"


def test_wrong_sign_would_be_detected():
    """Guard against a silent regression to the old CCW convention: at 90° the
    pcbnew position and the y-mirrored (``R(+rot)``) position must differ — so
    the equality test above is actually discriminating, not trivially true."""
    part = PartSpec(ref="U1", value="X", footprint=_FP,
                    at_mm=_AT, pcb_at_mm=_AT, pcb_rotation_deg=90.0)
    # local (-2.7, -1.905) under R(+90) (the old bug) vs R(-90) (correct):
    px, py = -2.7, -1.905
    ax, ay = _AT
    ccw = (ax + (px * 0 - py * 1), ay + (px * 1 + py * 0))   # R(+90)
    cw = geom.pad_world_positions(part, at=_AT, rot_deg=90)["1"]
    assert not math.isclose(cw[0], ccw[0], abs_tol=1e-3) or \
           not math.isclose(cw[1], ccw[1], abs_tol=1e-3)
