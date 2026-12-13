"""An edge two primitives share has ONE coordinate in the openEMS rig (SR-3335).

The exporter reaches the same copper edge by different arithmetic: a track's
corner is ``y0 + width / 2``, a pad's edge is ``cy - h / 2``, a via's tangent
is ``cx + r``, and a polygon's vertex is the decimal in the file. Those can
differ in the last bit. The mesher collapses the two lines to one (their mean,
which in floating point is one of the two), and the engine takes a mesh edge
lying on a polygon's boundary as metal only where the boundary EQUALS the line:
the primitive that lost the tie loses its whole row of PEC edges on that side.
Measured in SR-3315 on the bandpass: the solved centre moved 1.5 %.

SR-3315 fixed one pair (a board-level ``gr_poly`` against copper already drawn).
These tests hold every pair the exporter emits to it, on the exported polygons
and on the mesh lines built from them. No solve.
"""
from __future__ import annotations

import bisect
import itertools
import math
from pathlib import Path

import pytest

from tests.conftest import requires_openems_bindings

_REPO = Path(__file__).resolve().parents[2]
_TOL_MM = 1e-7          # export_geometry._SAME_EDGE_TOL_MM

# One edge, y = 13.9555, reached four ways, and one, x = 5.7, reached two ways:
#   track    12.5865 + 2.738 / 2   = 13.955499999999999
#   pad      14.4555 - 1.0 / 2     = 13.9555
#   fp_poly  13.9555 (the file)
#   zone     13.9555 (the file)
#   via      5.35 + 0.7 / 2        = 5.699999999999999
#   zone     5.7 (the file)
_BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(net 0 "") (net 1 "SIG") (net 2 "GND")
\t(segment (start 5 12.5865) (end 25 12.5865) (width 2.738) (layer "F.Cu") (net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001"))
\t(via (at 5.35 20) (size 0.7) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2)
\t\t(uuid "00000000-0000-0000-0000-000000000002"))
\t(zone (net 2) (net_name "GND") (layer "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000003")
\t\t(polygon (pts (xy 5.7 13.9555) (xy 40 13.9555) (xy 40 30) (xy 5.7 30))))
\t(footprint "T:Pad" (layer "F.Cu") (at 0 0)
\t\t(property "Reference" "J1" (at 0 0 0) (layer "F.SilkS")
\t\t\t(uuid "00000000-0000-0000-0000-000000000004"))
\t\t(pad "1" smd rect (at 27 14.4555) (size 4 1) (layers "F.Cu") (net 1 "SIG")
\t\t\t(uuid "00000000-0000-0000-0000-000000000005"))
\t\t(fp_poly (pts (xy 30 13.9555) (xy 34 13.9555) (xy 34 16) (xy 30 16))
\t\t\t(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu")
\t\t\t(uuid "00000000-0000-0000-0000-000000000006"))
\t)
)
"""

# Committed boards the issue's census found a tie on, as the antenna tools
# export them (footprint graphics against pads and tracks).
_COMMITTED = [
    ("evals/fixtures/rf_layout_seed/project/tag_pcb_antenna.kicad_pcb", False),
    ("evals/fixtures/rf_layout_seed/project/tag_pcb_antenna.kicad_pcb", True),
    ("kicad_mcp/tests/fixtures/openems_2762/lte_mid_ifa.kicad_pcb", True),
]


def _near_duplicates(values) -> list[tuple]:
    ordered = sorted(set(values))
    return [(a, b) for a, b in itertools.pairwise(ordered) if 0.0 < b - a < _TOL_MM]


def _drawn(model) -> dict:
    """Every extruded polygon in the rig: ``{"x": [...], "y": [...]}`` and the
    per-material coordinates."""
    out = {"x": [], "y": [], "by_material": {}}
    for prop in model.csx.GetAllProperties():
        for prim in prop.GetAllPrimitives():
            if prim.GetTypeName() != "LinPoly":
                continue
            xs, ys = (list(map(float, row)) for row in prim.GetCoords())
            out["x"] += xs
            out["y"] += ys
            out["by_material"].setdefault(prop.GetName(), []).append((xs, ys))
    return out


def _off_line_by_dust(coords, lines) -> list[tuple]:
    """Drawn coordinates that sit within float dust of a mesh line without
    being it — the polygon edges the engine will not see as metal."""
    lines = sorted(float(v) for v in lines)
    return [(c, lines[j])
            for c in sorted(set(coords))
            for j in (bisect.bisect_left(lines, c) - 1, bisect.bisect_left(lines, c))
            if 0 <= j < len(lines) and 0.0 < abs(lines[j] - c) < _TOL_MM]


def _unshared(monkeypatch):
    """The exporter as it was before any sharing: every coordinate as each
    primitive computed it."""
    from silkroute.em.openems import export_stages
    monkeypatch.setattr(export_stages, "_snap_to_edges",
                        lambda values, edges: list(values))


# --- the registry -------------------------------------------------------------------

def test_shared_edges_reads_like_the_set_it_replaced_and_keeps_notes_off_the_mesh():
    from silkroute.em.openems.export_geometry import _SharedEdges, _snap_to_edges

    edges = _SharedEdges([3.0, 1.0])
    edges.update([2.0, 1.0])
    assert list(edges) == [1.0, 2.0, 3.0] and len(edges) == 3
    assert 2.0 in edges and 2.5 not in edges

    # a pour fill's vertex: something to land ON, never a mesh line
    fill_vertex = math.nextafter(7.0, math.inf)
    edges.note([fill_vertex])
    assert list(edges) == [1.0, 2.0, 3.0] and fill_vertex not in edges
    assert _snap_to_edges([7.0], edges) == [fill_vertex]
    assert _snap_to_edges([7.0 + 1e-6], edges) == [7.0 + 1e-6]   # 1 nm is another edge

    only_notes = _SharedEdges()
    only_notes.note([fill_vertex])
    assert _snap_to_edges([7.0], only_notes) == [fill_vertex]


def test_one_primitives_own_corners_agree_with_each_other():
    """Sharing goes coordinate by coordinate, so a polygon whose own two
    vertices are a last bit apart is drawn with one."""
    from silkroute.em.openems.export_geometry import _SharedEdges
    from silkroute.em.openems.export_stages import _shared

    edges = _SharedEdges()
    up = math.nextafter(4.0, math.inf)
    assert _shared([4.0, up, 9.0, 4.0], edges, force=True) == [4.0, 4.0, 9.0, 4.0]
    assert list(edges) == [4.0, 9.0]
    # not forced: snapped, and the mesher is told nothing
    assert _shared([up, 5.0], edges, force=False) == [4.0, 5.0]
    assert list(edges) == [4.0, 9.0]


# --- every pair the exporter draws ---------------------------------------------------

@requires_openems_bindings
def test_track_pad_footprint_graphic_zone_and_via_share_one_coordinate(
        tmp_path, monkeypatch):
    from kicad_mcp.openems.export import export_to_csxcad

    pcb = tmp_path / "shared.kicad_pcb"
    pcb.write_text(_BOARD)
    model = export_to_csxcad(pcb, draw_pads=True)
    assert model.summary["traces"] == 1 and model.summary["pads_drawn"] == 1
    assert model.summary["graphic_polys"] == 1 and model.summary["vias"] == 1
    drawn = _drawn(model)

    # the track is drawn first, so its corner is the edge; pad, zone and
    # footprint graphic are drawn ON it
    track_top = max(drawn["by_material"]["metal_SIG"][0][1])
    assert abs(track_top - 13.9555) < _TOL_MM
    for material, polys in drawn["by_material"].items():
        near = {y for _xs, ys in polys for y in ys if abs(y - 13.9555) < _TOL_MM}
        assert near == {track_top}, material
    # the zone's edge is the line the via's tangent is forced on
    assert 5.7 in model.metal_edges_x
    assert _near_duplicates(model.metal_edges_x) == []
    assert _near_duplicates(model.metal_edges_y) == []
    assert _near_duplicates(drawn["x"]) == [] and _near_duplicates(drawn["y"]) == []
    # … and every polygon corner is a forced line (outline pours: no fills here)
    assert set(drawn["x"]) <= set(model.metal_edges_x)
    assert set(drawn["y"]) <= set(model.metal_edges_y)

    # the premise: computed each its own way, the same edges come out twice
    _unshared(monkeypatch)
    raw = export_to_csxcad(pcb, draw_pads=True)
    assert len(_near_duplicates(raw.metal_edges_y)) == 1
    assert len(_near_duplicates(raw.metal_edges_x)) == 1


@requires_openems_bindings
def test_no_polygon_edge_sits_a_last_bit_off_its_mesh_line(tmp_path, monkeypatch):
    """What the engine reads: after meshing, a polygon's edge either IS a mesh
    line or is a real distance from one. Unshared, the mesher's one line for
    the pair leaves the other primitive's edge 2e-15 mm off it."""
    from kicad_mcp.openems.export import export_to_csxcad
    from kicad_mcp.openems.mesh import build_general_mesh

    pcb = tmp_path / "shared.kicad_pcb"
    pcb.write_text(_BOARD)

    def off_line():
        model = export_to_csxcad(pcb, draw_pads=True)
        mesh = model.csx.GetGrid()
        build_general_mesh(mesh, model, resolution_mm=0.5, air_margin_mm=5.0)
        drawn = _drawn(model)
        return (_off_line_by_dust(drawn["x"], mesh.GetLines("x"))
                + _off_line_by_dust(drawn["y"], mesh.GetLines("y")))

    assert off_line() == []
    _unshared(monkeypatch)
    assert off_line()


@requires_openems_bindings
@pytest.mark.parametrize(("board", "draw_pads"), _COMMITTED)
def test_committed_antenna_boards_export_one_coordinate_per_edge(
        board, draw_pads, monkeypatch):
    """SR-3335's census: a footprint's radiator polygon against its feed pad
    (x 6.57 on the IFA boards, 18.65 on the tag) and a track corner (y 8.45)."""
    from kicad_mcp.openems.export import export_to_csxcad

    model = export_to_csxcad(_REPO / board, draw_pads=draw_pads,
                             honor_copper_keepouts=True)
    drawn = _drawn(model)
    assert model.summary["graphic_polys"] >= 1
    assert _near_duplicates(model.metal_edges_x + drawn["x"]) == []
    assert _near_duplicates(model.metal_edges_y + drawn["y"]) == []

    _unshared(monkeypatch)
    raw = export_to_csxcad(_REPO / board, draw_pads=draw_pads,
                           honor_copper_keepouts=True)
    assert _near_duplicates(raw.metal_edges_x + raw.metal_edges_y)
