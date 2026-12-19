"""#238 — the PDN analyzers read the filled copper, not the zone outline.

The DC IR-drop mesh and the AC plane-capacitance area both used to treat a
pour's drawn outline as solid copper. These boards carry an outline plus a
``filled_polygon`` that is not the outline — a slot, a hole around a pad, a
split, a floating island — and check that the result follows the fill, says
so (``copper_basis``), and warns when it had to fall back to the outline.
"""
from __future__ import annotations

from pathlib import Path

import networkx as nx
import numpy as np
import pytest

from kicad_mcp.analysis import analyze_pdn
from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn, plane_capacitance

OUTLINE = [(100, 85), (180, 85), (180, 113), (100, 113)]
# A slot from the top edge down to y=109 at x 138..142: the copper between the
# two pads is a 4 mm neck under it.
SLOTTED = [(100, 85), (138, 85), (138, 109), (142, 109), (142, 85),
           (180, 85), (180, 113), (100, 113)]
# The two halves of a fully split plane.
SPLIT_LEFT = [(100, 85), (138, 85), (138, 113), (100, 113)]
SPLIT_RIGHT = [(142, 85), (180, 85), (180, 113), (142, 113)]
# A floating island far from either pad.
FLOATER = [(150, 120), (160, 120), (160, 125), (150, 125)]


def _fractured(outer, hole):
    """One KiCad-style fractured ring: ``hole`` joined to ``outer`` by a
    zero-width slit from ``outer``'s first edge, traversed the other way."""
    hx0 = hole[0][0]
    return [outer[0], (hx0, outer[0][1]), *hole, hole[0], (hx0, outer[0][1]),
            *outer[1:]]


# The sink pad (175, 90) sits in a 2 × 2 mm thermal-relief hole of the fill,
# with no spoke left in it, and with two 0.5 mm spokes as the filler draws them:
# fingers of the pour reaching into the 0.9 × 1 mm pad.
RELIEF_HOLE = [(174, 89), (174, 91), (176, 91), (176, 89)]
SPOKED_HOLE = [(174, 89), (174, 89.75), (174.8, 89.75), (174.8, 90.25), (174, 90.25),
               (174, 91), (176, 91), (176, 90.25), (175.2, 90.25), (175.2, 89.75),
               (176, 89.75), (176, 89)]


def _pts(poly) -> str:
    return " ".join(f"(xy {x} {y})" for x, y in poly)


def _write_board(path: Path, fills: list[list[tuple[float, float]]] | None) -> None:
    """The test_pdn plane board — J1.1 source at (105, 90), U1.1 sink at
    (175, 90), a GND pour on F.Cu, no tracks — with the given fills (``None``
    = never filled)."""
    fill_sx = "".join(
        f'\t\t(filled_polygon (layer "F.Cu") (pts {_pts(p)}))\n' for p in fills or [])
    pcb = f'''(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "GND")
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 105 90)
\t\t(property "Reference" "J1" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "GND"))
\t)
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 175 90)
\t\t(property "Reference" "U1" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "GND"))
\t)
\t(zone
\t\t(net 1)
\t\t(net_name "GND")
\t\t(layer "F.Cu")
\t\t(uuid "00000000-0000-0000-0000-0000000000aa")
\t\t(polygon (pts {_pts(OUTLINE)}))
{fill_sx}\t)
)
'''
    path.write_text(pcb)


LOAD = {
    "net": "GND",
    "source": {"ref": "J1", "pad": "1"},
    "sinks": [{"ref": "U1", "pad": "1", "current_a": 1.0}],
    "rail_voltage_v": 3.3,
    "max_drop_pct": 50.0,
}


def _run(tmp_path, name, fills):
    pcb = tmp_path / f"{name}.kicad_pcb"
    _write_board(pcb, fills)
    res = analyze_pdn(pcb, dict(LOAD))
    assert res["ok"], res
    return res


def test_unfilled_board_meshes_outline_and_warns(tmp_path):
    res = _run(tmp_path, "unfilled", None)
    assert res["mesh"]["copper_basis"] == "outline"
    assert res["mesh"]["zones"] == [
        {"zone": 0, "layer": "F.Cu", "basis": "outline",
         "islands": 1, "islands_meshed": 1}]
    assert any("no filled copper" in w for w in res["warnings"]), res["warnings"]
    assert res["paths"][0]["reachable"]


def test_fill_equal_to_outline_gives_the_outline_answer(tmp_path):
    """A fill that IS the outline must not move the answer: the basis changes,
    the copper does not."""
    out = _run(tmp_path, "unfilled", None)
    same = _run(tmp_path, "same", [OUTLINE])
    assert same["mesh"]["copper_basis"] == "filled"
    assert not any("no filled copper" in w for w in same["warnings"])
    assert same["paths"][0]["resistance_mohm"] == pytest.approx(
        out["paths"][0]["resistance_mohm"], rel=1e-9)


def test_slotted_fill_drops_more_than_outline(tmp_path):
    """Done-when 1: the slot forces the current through a 4 mm neck, so the
    drop through the fill is higher than through the outline — and that
    higher figure is the one returned."""
    out = _run(tmp_path, "unfilled", None)
    slot = _run(tmp_path, "slotted", [SLOTTED])
    r_out = out["paths"][0]["resistance_mohm"]
    r_fill = slot["paths"][0]["resistance_mohm"]
    assert slot["mesh"]["copper_basis"] == "filled"
    assert slot["paths"][0]["reachable"]
    assert r_fill > 1.2 * r_out, (r_fill, r_out)
    assert slot["paths"][0]["voltage_drop_mv"] > out["paths"][0]["voltage_drop_mv"]


def test_split_fill_is_open_where_outline_was_closed(tmp_path):
    """A plane split in two: the outline reads one sheet, the fill reads the
    truth — the sink's island never meets the source's."""
    out = _run(tmp_path, "unfilled", None)
    split = _run(tmp_path, "split", [SPLIT_LEFT, SPLIT_RIGHT])
    assert out["paths"][0]["reachable"]
    assert not split["paths"][0]["reachable"]
    assert split["mesh"]["zones"][0]["islands"] == 2


def test_floating_island_is_dropped(tmp_path):
    res = _run(tmp_path, "floater", [OUTLINE, FLOATER])
    assert res["mesh"]["islands_dropped"] == 1
    assert res["paths"][0]["reachable"]


def test_pad_in_thermal_relief_hole_still_connects(tmp_path):
    """The sink pad sits in a relief whose spokes the grid cannot see; it
    connects through them, and its drop is higher than with the hole filled
    in. With no spoke left there is no copper between the pad and the pour,
    and it reads as the open it is (#271)."""
    solid = _run(tmp_path, "solid", [OUTLINE])
    relief = _run(tmp_path, "relief", [_fractured(OUTLINE, SPOKED_HOLE)])
    assert relief["paths"][0]["reachable"], relief
    assert relief["paths"][0]["thermal_relief"]["spokes"] == 2
    assert relief["paths"][0]["resistance_mohm"] > solid["paths"][0]["resistance_mohm"]
    starved = _run(tmp_path, "starved", [_fractured(OUTLINE, RELIEF_HOLE)])
    assert not starved["paths"][0]["reachable"]


def test_fractured_hole_reads_as_void():
    from silkroute.analysis.analysis.ac_pdn import _polygon_area_mm2
    from silkroute.analysis.analysis.pdn_mesh import _points_in_poly

    ring = _fractured(OUTLINE, RELIEF_HOLE)
    assert _polygon_area_mm2(ring) == pytest.approx(80 * 28 - 4)
    inside = _points_in_poly(np.array([175.0, 120.0, 150.0]),
                             np.array([90.0, 99.0, 99.0]), np.asarray(ring, float))
    assert inside.tolist() == [False, True, True]


def test_grid_edge_does_not_bridge_a_narrow_slot():
    """Two grid nodes either side of a slot narrower than the step are both
    copper, but the edge between them is not."""
    from silkroute.analysis.analysis.pdn_mesh import _mesh_island

    # 10 × 10 mm square with a 0.4 mm slot at x 4.8..5.2 from y=0 to y=10
    # except a 1 mm neck at the bottom.
    poly = np.array([(0, 0), (4.8, 0), (4.8, 9), (5.2, 9), (5.2, 0), (10, 0),
                     (10, 10), (0, 10)], float)
    g = nx.Graph()
    mesh = _mesh_island(g, poly, "F.Cu", 1.0, 1.0)
    assert mesh.keys
    # With a 1 mm grid the slot falls between columns x=4.5 and x=5.5 only if
    # the grid straddles it; either way no plane edge may cross x=5 above y=9.
    for u, v in g.edges:
        (xu, yu), (xv, yv) = (u[0] / 1000, u[1] / 1000), (v[0] / 1000, v[1] / 1000)
        if min(xu, xv) < 5 < max(xu, xv):
            assert yu > 9 and yv > 9, (u, v)


# --- AC plane capacitance ---------------------------------------------------


def _write_ac_board(path: Path, fill: list | None) -> None:
    fill_sx = (f'\t\t(filled_polygon (layer "In1.Cu") (pts {_pts(fill)}))\n'
               if fill else "")
    pcb = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers',
        '\t\t(0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power)',
        '\t\t(31 "B.Cu" signal) (44 "Edge.Cuts" user)',
        '\t)',
        '\t(setup (stackup',
        '\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        ('\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.1) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))',
        '\t\t(layer "dielectric 2" (type "core") (thickness 1.2) (material "FR4") (epsilon_r 4.5))',
        '\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        ('\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.1) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        '\t))',
        '\t(net 0 "")', '\t(net 1 "+3V3")', '\t(net 2 "GND")',
        '\t(footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (at 20 20)',
        '\t\t(property "Reference" "C1" (at 0 -1 0) (layer "F.SilkS"))',
        '\t\t(property "Value" "100nF" (at 0 1 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))',
        '\t\t(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))',
        '\t(zone (net 1) (net_name "+3V3") (layer "In1.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a1")',
        '\t\t(polygon (pts (xy 10 10) (xy 50 10) (xy 50 40) (xy 10 40)))',
        fill_sx + "\t)",
        # The return plane it faces: solid GND on F.Cu, always filled.
        '\t(zone (net 2) (net_name "GND") (layer "F.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a2")',
        f'\t\t(polygon (pts {_pts(AC_OUTLINE)}))',
        f'\t\t(filled_polygon (layer "F.Cu") (pts {_pts(AC_OUTLINE)})))',
        ")",
    ]) + "\n"
    path.write_text(pcb)


AC_OUTLINE = [(10, 10), (50, 10), (50, 40), (10, 40)]
# 10 × 10 mm of anti-pads / reliefs in the middle of the 40 × 30 mm pour.
AC_VOID = [(25, 20), (25, 30), (35, 30), (35, 20)]


def test_ac_plane_cap_shrinks_by_the_void_area(tmp_path):
    """Done-when 2: the plane capacitance shrinks by the anti-pad/relief area —
    exactly, since C is linear in area."""
    unfilled = tmp_path / "unfilled.kicad_pcb"
    filled = tmp_path / "filled.kicad_pcb"
    _write_ac_board(unfilled, None)
    _write_ac_board(filled, _fractured(AC_OUTLINE, AC_VOID))
    r_out = analyze_ac_pdn(unfilled, "+3V3", v_ripple_v=0.05, i_transient_a=1.0)
    r_fill = analyze_ac_pdn(filled, "+3V3", v_ripple_v=0.05, i_transient_a=1.0)
    assert r_out["plane_copper_basis"] == "mixed"     # only the GND pour is filled
    assert r_fill["plane_copper_basis"] == "filled"
    assert r_out["plane_area_mm2"] == pytest.approx(1200.0)
    assert r_fill["plane_area_mm2"] == pytest.approx(1100.0)
    c_out = r_out["branches"]["plane_cap_f"]
    c_fill = r_fill["branches"]["plane_cap_f"]
    assert c_fill / c_out == pytest.approx(1100 / 1200, rel=1e-9)
    assert c_out - c_fill == pytest.approx(plane_capacitance(100.0, 4.5, 0.1), rel=1e-9)
    assert any("outline area was used" in w for w in r_out["warnings"])
    assert not any("outline area was used" in w for w in r_fill["warnings"])
