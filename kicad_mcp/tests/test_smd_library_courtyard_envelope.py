"""SR-1236 — an SMD KiCad-library pass-through footprint contributes its F.CrtYd to the
placer's envelope, so a body wider than its pad span (Coilcraft XxL4020: pads 3.85 mm,
courtyard 4.52 mm) is spaced by the courtyard, not the pads. Courtyard ONLY for SMD —
silk / Reference text stay out (they are warnings in DRC and would bloat chip parts);
through-hole entries keep the full SR-466 envelope. Skips without the stock libraries.

SR-2828: the drawn courtyard is taken on its centreline and pulled IN by the courtyard
clearance before the clearance is added back, so the default envelope IS the drawn
courtyard (or pads + clearance where that reaches further) — the clearance is counted
once, as it is for a catalog family."""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

XXL = "Inductor_SMD:L_Coilcraft_XxL4020"
R0603 = "Resistor_SMD:R_0603_1608Metric"


def _part(fp):
    path, _ = resolve_library_footprint_path(fp)
    if path is None:
        pytest.skip("stock KiCad footprint libraries not installed")
    spec = {"board": {"layers": 2},
            "parts": [{"ref": "X1", "value": "x", "footprint": fp}],
            "nets": []}
    return parse_spec(spec).parts[0]


def test_smd_library_part_is_bounded_by_its_courtyard():
    p = _part(XXL)
    hw, hh = geom.courtyard_half_extents(p, clearance_mm=0.0)
    # F.CrtYd of L_Coilcraft_XxL4020 is ±2.26 mm; the pad union is ±1.925 mm.
    # Raw envelope = courtyard - clearance (SR-2828), still past the pads.
    assert hw == pytest.approx(2.01, abs=1e-6) and hh == pytest.approx(2.01, abs=1e-6)
    assert geom.courtyard_half_extents(p) == pytest.approx((2.26, 2.26), abs=1e-6)
    env = geom._library_envelope(p.footprint)
    assert env is not None and env["gfx_bbox"] is not None
    assert env["ref"] is None, "SMD: no Reference-text box (courtyard only)"


def test_smd_courtyard_does_not_include_silk_or_text():
    """A chip resistor's Reference text sits ~1.4 mm above its courtyard; the
    envelope must stop at the courtyard (R_0603_1608Metric: ±1.48 x ±0.73 mm),
    not grow to the text."""
    p = _part(R0603)
    hw, hh = geom.courtyard_half_extents(p)
    assert hw == pytest.approx(1.48, abs=1e-6) and hh == pytest.approx(0.73, abs=1e-6), (hw, hh)


@pytest.mark.parametrize("fp, drawn", [
    ("Package_TO_SOT_SMD:SOT-223-3_TabPin2", (-4.4, -3.6, 4.4, 3.6)),
    (XXL, (-2.26, -2.26, 2.26, 2.26)),
    (R0603, (-1.48, -0.73, 1.48, 0.73)),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", (-3.7, -2.7, 3.7, 2.7)),
])
@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_smd_passthrough_envelope_is_its_drawn_courtyard_2828(fp, drawn, rot):
    """SR-2828: the default envelope of an SMD pass-through IS its stock F.CrtYd (each
    of these draws it past pads + 0.25), not that plus half the stroke plus another
    COURTYARD_CLEARANCE_MM. Before: SOT-223 9.35 x 7.75 against 8.80 x 7.20."""
    p = _part(fp)
    x0, y0, x1, y1 = geom.courtyard_offset_rect(p, rot_deg=rot)
    w, h = drawn[2] - drawn[0], drawn[3] - drawn[1]
    if rot == 90.0:
        w, h = h, w
    assert (x1 - x0, y1 - y0) == pytest.approx((w, h), abs=1e-6)


def test_smd_passthrough_matches_its_catalog_land_2828():
    """The catalog ``SOT-223`` is the stock land pad for pad (SR-2715); the two now get
    the same placer envelope."""
    lib = _part("Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    spec = {"board": {"layers": 2},
            "parts": [{"ref": "X1", "value": "x", "footprint": "SOT-223"}], "nets": []}
    cat = parse_spec(spec).parts[0]
    assert geom.courtyard_offset_rect(lib, rot_deg=0.0) == pytest.approx(
        geom.courtyard_offset_rect(cat, rot_deg=0.0), abs=1e-6)


def test_smd_passthrough_envelope_never_inside_pads_plus_clearance_2828():
    """Where a drawn courtyard hugs the pads closer than the clearance, the pad union
    + clearance governs — the inset never shrinks the envelope below it."""
    p = _part(R0603)
    cat = geom.FOOTPRINT_CATALOG[p.footprint]
    px = max(abs(x) + w / 2 for _n, (x, _y), (w, _h) in cat["pads"])
    py = max(abs(y) + h / 2 for _n, (_x, y), (_w, h) in cat["pads"])
    hw, hh = geom.courtyard_half_extents(p, clearance_mm=0.0)
    assert hw >= px - 1e-9 and hh >= py - 1e-9
