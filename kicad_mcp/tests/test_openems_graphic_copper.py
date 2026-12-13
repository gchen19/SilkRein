"""Issue SR-651 — copper drawn as *graphics* must reach the FDTD model.

`fp_poly` / `fp_line` inside a footprint and board-level `gr_poly` / `gr_line`
on a copper layer are real metal, but they are not tracks, pads, pours or vias
— the four things the exporter used to look at. That mattered because it is
exactly how a library antenna footprint ships its radiator: KiCad's
`RF_Antenna:Texas_SWRA117D_2.4GHz_Left` (TI's 2.4 GHz IFA, app note SWRA117D)
is ONE 53-point `fp_poly` on F.Cu plus a 0.5 mm feed pad. A model built without
it simulates the feed line into empty air and reports a clean, healthy solve.

These tests pin the parse (geometry + footprint transform) and the export
(metal drawn, edges contributed, census emitted, warning raised).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.openems import export_to_csxcad
from tests.conftest import requires_openems_bindings

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings

# A footprint at (20, 10) rotated 90°, carrying a filled copper polygon and a
# stroked copper line, plus non-copper decoration that must be ignored.
_BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(net 0 "") (net 1 "SIG") (net 2 "GND")
\t(segment (start 1 1) (end 11 1) (width 0.3) (layer "F.Cu") (net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001"))
\t(zone (net 2) (net_name "GND") (layer "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000002")
\t\t(polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))
\t(footprint "RF:Ant" (layer "F.Cu") (at 20 10 90)
\t\t(property "Reference" "E1" (at 0 0 0) (layer "F.SilkS")
\t\t\t(uuid "00000000-0000-0000-0000-000000000003"))
\t\t(fp_poly (pts (xy 0 0) (xy 4 0) (xy 4 2) (xy 0 2))
\t\t\t(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu")
\t\t\t(uuid "00000000-0000-0000-0000-000000000004"))
\t\t(fp_line (start 0 0) (end 0 -3)
\t\t\t(stroke (width 0.4) (type solid)) (layer "F.Cu")
\t\t\t(uuid "00000000-0000-0000-0000-000000000005"))
\t\t(fp_poly (pts (xy 0 0) (xy 4 0) (xy 4 2) (xy 0 2))
\t\t\t(stroke (width 0) (type solid)) (fill yes) (layer "F.SilkS")
\t\t\t(uuid "00000000-0000-0000-0000-000000000006"))
\t)
)
"""


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "graphic.kicad_pcb"
    pcb.write_text(_BOARD)
    return pcb


def test_parse_picks_up_copper_graphics_only(tmp_path):
    polys = _parse_pcb(_board(tmp_path))["graphic_polys"]
    # The F.SilkS polygon is decoration and must not appear.
    assert [g.source for g in polys] == ["fp_poly", "fp_line"]
    assert all(g.layers == ["F.Cu"] for g in polys)
    assert all(g.owner == "E1" for g in polys)
    # Netless by design: an IFA radiator runs continuously from the feed pad to
    # the shorting pad, so inferring a net from pad overlap would model the
    # antenna as a feed-to-ground short.
    assert all(g.net_id is None for g in polys)


def test_footprint_rotation_is_clockwise(tmp_path):
    """KiCad's board frame is y-down, so a footprint angle rotates its children
    CLOCKWISE — the same convention `_parse_pads` uses. At frot=90 the local
    +x axis must map to world −y."""
    poly = _parse_pcb(_board(tmp_path))["graphic_polys"][0]
    assert poly.outline[0] == pytest.approx((20.0, 10.0))
    assert poly.outline[1] == pytest.approx((20.0, 6.0))     # local (4, 0)
    assert poly.outline[2] == pytest.approx((22.0, 6.0))     # local (4, 2)


def test_filled_poly_carries_no_stroke_width(tmp_path):
    polys = _parse_pcb(_board(tmp_path))["graphic_polys"]
    assert polys[0].width_mm == 0.0        # (fill yes) → solid inside outline
    assert polys[1].width_mm == pytest.approx(0.4)   # stroked segment


@requires_openems
def test_export_draws_graphic_copper_and_says_so(tmp_path):
    m = export_to_csxcad(_board(tmp_path))
    assert m.summary["graphic_polys"] == 2
    census = {c["source"]: c for c in m.summary["graphic_census"]}
    assert census["fp_poly"]["owner"] == "E1"
    assert census["fp_poly"]["points"] == 4
    # Silence is the failure mode this issue is about: a model that omits
    # copper must never look like a model that has none to omit.
    assert any("graphic" in w for w in m.warnings)


@requires_openems
def test_graphic_copper_contributes_mesh_edges_and_extent(tmp_path):
    m = export_to_csxcad(_board(tmp_path))
    # Rotated polygon corners land at x = 20, 22 and y = 6, 10.
    assert 22.0 in m.metal_edges_x and 6.0 in m.metal_edges_y
    # The stroked line reaches local (0, -3) → world (23, 10); the board extent
    # must grow to hold it, or the mesher clips the radiator away.
    assert m.board_bbox_mm[2] >= 23.0
