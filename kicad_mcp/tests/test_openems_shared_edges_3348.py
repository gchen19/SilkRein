"""After the export, too: no drawn edge sits a last bit off its mesh line (SR-3348).

SR-3335 made the board exporter draw one coordinate per shared edge. The engine
takes a mesh edge as inside a box or polygon only where the boundary EQUALS
the line (``CSPrimBox::IsInside`` and the excitation's inside test are exact
comparisons), so the same tie can come back after the export:

* the mesher hands an edge's line back a last bit off — the sliver / CFL merge
  replaces a cluster with its mean (solar corridor rig: y = 110.0 became
  110.00000000000001) and ``SmoothMeshLines`` re-accumulates (via-transition
  stack: z = 1.07 became 1.0699999999999998);
* a port's face is ``at - w / 2`` and can land one ulp off the trace edge it
  meets (the 1575AT43 chip rig: 85.16295000000001 against 85.16295), which
  drops the excitation's column of edges there;
* a ``mesh_keep`` line or a port centre one ulp off an edge replaces that
  edge's line (the keep channel is emitted verbatim; ``_ensure_port_mesh_lines``
  moves the nearest line onto a port).

The census behind this (every ``-m openems`` rig plus 98 self-drawn rigs across
parameters, no solve) found exactly the first two; these tests hold all three.
No solve.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from tests.conftest import require_openems_bindings, requires_openems_bindings
from tests.test_openems_shared_edges_3335 import _BOARD, _off_line_by_dust

_REPO = Path(__file__).resolve().parents[2]
_SOLAR = _REPO / "solar_charger" / "solar_charger.kicad_pcb"
_SOLAR_NET = "/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX"
_VIA = _REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "via_transition.kicad_pcb"

# What an exact inside test reads: metal and dielectric, and the excitation.
# Lumped elements and probes are snapped to the grid by the engine.
_EXACT = ("Metal", "ConductingSheet", "Material", "Excitation")


def _rig_off_line(csx, axes="xyz") -> list[tuple]:
    """``(property, axis, coordinate, line)`` for every box / polygon face of
    an exactly-tested primitive that sits within 1e-7 mm of a mesh line
    without being it."""
    grid = csx.GetGrid()
    lines = {a: grid.GetLines(a) for a in "xyz"}
    out = []
    for prop in csx.GetAllProperties():
        if not any(k in prop.GetTypeString() for k in _EXACT):
            continue
        for prim in prop.GetAllPrimitives():
            coords = {a: [] for a in "xyz"}
            if prim.GetTypeName() == "Box":
                for i, a in enumerate("xyz"):
                    coords[a] += [float(prim.GetStart()[i]), float(prim.GetStop()[i])]
            elif prim.GetTypeName() in ("LinPoly", "Polygon"):
                nd = int(prim.GetNormDir())
                c0, c1 = prim.GetCoords()
                coords["xyz"[(nd + 1) % 3]] += [float(v) for v in c0]
                coords["xyz"[(nd + 2) % 3]] += [float(v) for v in c1]
            for a in axes:
                out += [(prop.GetName(), a, c, line)
                        for c, line in _off_line_by_dust(coords[a], lines[a])]
    return out


class _Stop(Exception):
    pass


@pytest.fixture
def captured_rigs(monkeypatch):
    """Every CSX an FDTD engine is handed, with ``Run`` stopped before the
    engine starts (the census's instrument)."""
    require_openems_bindings()        # the gate on the test runs after its fixtures
    import openEMS

    rigs = []
    engines = []                  # held: an FDTD's dealloc frees its CSX

    class _Capture(openEMS.openEMS):
        def SetCSX(self, csx):
            engines.append(self)
            rigs.append(csx)
            return super().SetCSX(csx)

        def Run(self, *a, **kw):
            raise _Stop

    monkeypatch.setattr(openEMS, "openEMS", _Capture)
    return rigs


# --- the pieces ----------------------------------------------------------------------

def test_reland_lines_moves_dust_and_nothing_else():
    from kicad_mcp.openems.mesh import reland_lines

    class Grid:
        def __init__(self, lines):
            self.lines = list(lines)

        def GetLines(self, _ax):
            return self.lines

        def SetLines(self, _ax, lines):
            self.lines = [float(v) for v in lines]

    up = math.nextafter(110.0, math.inf)
    g = Grid([100.0, up, 110.5, 120.0 + 2e-7])
    assert reland_lines(g, "y", [110.0, 120.0]) == 1
    # one line moved onto the edge; 2e-7 mm is a real distance, left alone
    assert g.lines == [100.0, 110.0, 110.5, 120.0 + 2e-7]
    assert reland_lines(g, "y", [110.0]) == 0
    assert reland_lines(g, "y", []) == 0


def test_a_lumped_port_box_lands_on_the_edge_it_meets():
    from kicad_mcp.openems.ports import lumped_port_box

    # 85.7 - 1.0741 / 2 = 85.16295000000001; the trace's edge is 85.16295
    start, stop = lumped_port_box((85.7, 13.0), 1.0741, "x", 0.0, 0.8)
    assert start[0] == 85.16295000000001
    start, stop = lumped_port_box((85.7, 13.0), 1.0741, "x", 0.0, 0.8,
                                  snap_to={"x": [85.16295, 86.0], "y": []})
    assert start == [85.16295, 13.0, 0.0] and stop == [86.23705, 13.0, 0.8]
    # a real distance is not a tie
    start, _ = lumped_port_box((85.7, 13.0), 1.0741, "x", 0.0, 0.8,
                               snap_to={"x": [85.1629]})
    assert start[0] == 85.16295000000001


# --- the rigs the census found a tie on -----------------------------------------------

def _solar_prep():
    from kicad_mcp.openems.region import plan_region_mesh, region_of_net
    from kicad_mcp.openems.run import _prepare_sim, auto_ports

    reg = region_of_net(_SOLAR, _SOLAR_NET, margin_mm=2.0)
    plan = plan_region_mesh(_SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                            draw_pads=True, corridor_net=_SOLAR_NET, corridor_cells=3)
    ports = auto_ports(_SOLAR, _SOLAR_NET, ref_layer="In2.Cu", z0=50.0, anchor="pads")
    prep = _prepare_sim(
        _SOLAR, ports, signal_layer="F.Cu", ref_layer="In2.Cu", driven_port=0,
        f_max_hz=5e9, lambda_frac=50, resolution_mm=plan["resolution_mm"],
        air_margin_mm=5.0, boundary="MUR", end_criteria=1e-4, nr_timesteps=100,
        mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
        min_gap_mm=plan["min_gap_mm"], max_cells=12_000_000, region_mm=reg,
        draw_pads=True, stitch_crop_nets=["GND"])
    assert prep["ok"], prep.get("error")
    return prep


@requires_openems_bindings
def test_the_solar_corridor_rig_keeps_its_pour_edge_on_its_line(monkeypatch):
    """``test_openems_diagnose``'s and ``test_solar_pad_ports``' rig: the CFL
    merge's mean put the 5V pour's y = 110.0 edge's line at
    110.00000000000001."""
    prep = _solar_prep()
    assert _rig_off_line(prep["model"].csx, "xy") == []
    assert prep["mesh_summary"]["relanded_lines"]["y"] >= 1

    from silkroute.em.openems import mesh
    monkeypatch.setattr(mesh, "reland_lines", lambda *a, **kw: 0)
    prep = _solar_prep()          # held: the FDTD's dealloc frees its CSX
    off = _rig_off_line(prep["model"].csx, "xy")
    assert ("metal_5V", "y", 110.0, 110.00000000000001) in off


@requires_openems_bindings
def test_the_via_transition_stack_keeps_its_copper_faces_on_their_lines(monkeypatch):
    """``test_via_transition_fdtd_transmits``' rig: the inner GND slab's z =
    1.07 / 1.105 faces came back from ``SmoothMeshLines`` one ulp low, which
    left the slab's bottom row unmetalled."""
    from kicad_mcp.openems.run import _prepare_sim

    ports = [{"at": [2.0, 5.0], "width_mm": 0.35, "axis": "y",
              "signal_layer": "F.Cu", "ref_layer": "In1.Cu"},
             {"at": [18.0, 5.0], "width_mm": 0.35, "axis": "y",
              "signal_layer": "B.Cu", "ref_layer": "In2.Cu"}]

    def prep():
        p = _prepare_sim(
            _VIA, ports, signal_layer="F.Cu", ref_layer="In1.Cu", driven_port=0,
            f_max_hz=10e9, lambda_frac=50, resolution_mm=None, air_margin_mm=5.0,
            boundary="MUR", end_criteria=1e-4, nr_timesteps=100,
            mesh_override=None, mesh_keep=None, min_gap_mm=None,
            max_cells=12_000_000, region_mm=None, draw_pads=False,
            stitch_crop_nets=None)
        assert p["ok"], p.get("error")
        return p

    p = prep()
    z = set(map(float, p["model"].csx.GetGrid().GetLines("z")))
    assert {zz for pair in p["model"].layer_z_mm.values() for zz in pair} <= z
    assert [t for t in _rig_off_line(p["model"].csx) if t[0].startswith("metal")] == []

    from silkroute.em.openems import mesh
    monkeypatch.setattr(mesh, "reland_lines", lambda *a, **kw: 0)
    p = prep()                    # held: the FDTD's dealloc frees its CSX
    assert [t for t in _rig_off_line(p["model"].csx) if t[1] == "z"]


@requires_openems_bindings
def test_the_1575at43_chip_rig_excites_its_whole_feed(captured_rigs, monkeypatch):
    """The port's left face was 85.16295000000001, its trace's edge (and the
    line) 85.16295: one column of excitation edges outside the box."""
    from kicad_mcp.openems.chip_antenna import calibrate_chip_surrogate

    def rig():
        captured_rigs.clear()
        with pytest.raises(_Stop):
            calibrate_chip_surrogate("1575AT43A0040001E", max_solves=1, end_criteria=1e-4)
        return captured_rigs[0]

    assert _rig_off_line(rig(), "xy") == []

    from silkroute.em.openems import export_geometry
    monkeypatch.setattr(export_geometry, "_snap_to_edges", lambda values, edges: list(values))
    off = _rig_off_line(rig(), "xy")
    assert [t[:2] for t in off] == [("port_excite_1", "x")], off


# --- what was censused clean, held there ----------------------------------------------

@requires_openems_bindings
@pytest.mark.parametrize("mesher", ["tuner", "gate"])
@pytest.mark.parametrize("f0_hz", [2.45e9, 5.5e9])
def test_ifa_rigs_draw_every_face_on_its_line(captured_rigs, mesher, f0_hz):
    from kicad_mcp.openems.ifa_sim import simulate_ifa

    with pytest.raises(_Stop):
        simulate_ifa(f0_hz=f0_hz, mesher=mesher)
    assert captured_rigs
    assert _rig_off_line(captured_rigs[0]) == []


@requires_openems_bindings
def test_keep_lines_and_port_centres_land_on_the_board_edges(tmp_path):
    """A keep line and a port centre one ulp off a drawn edge are drawn ON it,
    so neither displaces that edge's mesh line."""
    from kicad_mcp.openems.run import _prepare_sim

    pcb = tmp_path / "shared.kicad_pcb"
    pcb.write_text(_BOARD)
    edge = 13.955499999999999            # the track's top edge (12.5865 + 2.738/2)
    up = math.nextafter(edge, math.inf)
    p = _prepare_sim(
        pcb, [{"at": [15.0, up], "width_mm": 1.0, "axis": "x",
               "signal_layer": "F.Cu", "ref_layer": "B.Cu"}],
        signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0, f_max_hz=5e9,
        lambda_frac=30, resolution_mm=0.5, air_margin_mm=5.0, boundary="MUR",
        end_criteria=1e-4, nr_timesteps=100, mesh_override={"y": [up]},
        mesh_keep={"y": [up]}, min_gap_mm=None, max_cells=12_000_000,
        region_mm=None, draw_pads=True, stitch_crop_nets=None)
    assert p["ok"], p.get("error")
    assert p["resolved"][0]["at"][1] == edge
    lines = set(map(float, p["model"].csx.GetGrid().GetLines("y")))
    assert edge in lines and up not in lines
    assert _rig_off_line(p["model"].csx, "xy") == []
