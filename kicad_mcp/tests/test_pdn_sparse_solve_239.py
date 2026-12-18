"""#239 — the PDN nodal solve is a sparse LU, and the 2,500-node cap is gone.

The dense ``np.linalg.solve`` it replaces is kept here as the oracle: both
paths must agree to well under 0.1 % on every graph the existing PDN fixtures
build, and the sparse path must reach meshes the dense one could not
(a 20 k-node sheet), where it still matches the analytic ``R = ρ/t · L/W``.
"""
from __future__ import annotations

from pathlib import Path

import networkx as nx
import numpy as np
import pytest
import silkroute.analysis.analysis.pdn_solver as ps
from silkroute.core.analysis.pdn_constants import _MAX_MESH_NODES

from kicad_mcp.analysis import analyze_pdn
from kicad_mcp.analysis.pdn import (
    COPPER_RHO_OHM_M,
    _add_zones_to_graph,
    _effective_resistances,
    _node_xy,
    _Zone,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


def _dense_solve(lap, rhs):
    return np.linalg.solve(lap.toarray(), np.asarray(rhs, dtype=float))


def _sheet(length_mm, width_mm, step_mm, t=35e-6):
    """A ``length × width`` sheet meshed at ``step``, its two short edges tied
    to busbar nodes S and T."""
    zone = _Zone(net_id=1, layers=["F.Cu"],
                 outline=[(0, 0), (length_mm, 0), (length_mm, width_mm), (0, width_mm)])
    g = nx.Graph()
    info = _add_zones_to_graph(g, [zone], 1, resolution_mm=step_mm, copper_thickness_m=t)
    xs = [_node_xy(n)[0] for n in g.nodes]
    lo, hi = min(xs), max(xs)
    for n in list(g.nodes):
        x = _node_xy(n)[0]
        if abs(x - lo) < 1e-9:
            g.add_edge("S", n, resistance=1e-9)
        elif abs(x - hi) < 1e-9:
            g.add_edge("T", n, resistance=1e-9)
    return g, info


def test_laplacian_is_sparse():
    g, _info = _sheet(20, 10, 1.0)
    lap, _index, nodes = ps._reduced_laplacian(g, "S")
    assert lap.format == "csc"
    # A 5-point stencil: at most 5 entries a row (busbar rows have more).
    assert lap.nnz < 6 * len(nodes)


def test_dense_and_sparse_agree_on_a_mesh():
    g, _info = _sheet(20, 10, 0.5)
    lap, _index, _nodes = ps._reduced_laplacian(g, "S")
    rhs = np.eye(lap.shape[0])[:, :7]
    dense = _dense_solve(lap, rhs)
    # The 1 nΩ busbar ties put round-off at ~1e-9 relative; 1e-6 is still
    # three orders inside the 0.1 % bar.
    np.testing.assert_allclose(ps._solve(lap, rhs), dense, rtol=1e-6,
                               atol=1e-9 * np.abs(dense).max())


def test_sheet_matches_analytic_rho_over_t_l_over_w():
    """Done-when: R = ρ/t · L/W on a 20 × 10 mm sheet, meshed at 0.1 mm —
    20 k nodes, which the dense path (2,500-node cap) could never reach. The
    grid's end-column error shrinks with the step: (ncols−1)/nrows → L/W."""
    t = 35e-6
    analytic = COPPER_RHO_OHM_M / t * 20 / 10
    errs = []
    for step in (1.0, 0.5, 0.1):
        g, info = _sheet(20, 10, step, t)
        assert not info["coarsened"]
        r = _effective_resistances(g, "S", ["T"])["T"]
        errs.append(abs(r - analytic) / analytic)
    assert info["mesh_nodes"] >= 20_000
    assert errs[-1] < 0.011, errs
    assert errs[0] > errs[1] > errs[2], errs


def test_cap_no_longer_coarsens_a_board_sized_plane():
    """An 80 × 60 mm plane on four layers at 1 mm is ~20 k nodes: it used to be
    coarsened to ~3 mm, now it meshes at the requested step."""
    zone = _Zone(net_id=1, layers=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                 outline=[(0, 0), (80, 0), (80, 60), (0, 60)])
    info = _add_zones_to_graph(nx.Graph(), [zone], 1, resolution_mm=1.0,
                               copper_thickness_m=35e-6)
    assert info["coarsened"] is False and info["step_mm"] == 1.0
    # 80 × 60 nodes a layer: the grid is half-open (a node on the far edge
    # reads as outside the polygon).
    assert info["mesh_nodes"] == 4 * 80 * 60
    assert _MAX_MESH_NODES >= 100_000


def _plane_board(tmp_path):
    from tests.test_pdn import _PLANE_LOAD, _write_plane_pcb

    pcb = tmp_path / "plane.kicad_pcb"
    _write_plane_pcb(pcb)
    return pcb, dict(_PLANE_LOAD)


def _solar_batt():
    return SOLAR_PCB, {"net": "+BATT",
                       "sinks": [{"ref": "U3", "pad": "8", "current_a": 2.0}],
                       "rail_voltage_v": 3.7, "max_drop_pct": 5.0}


@pytest.mark.parametrize("coupled", [False, True])
@pytest.mark.parametrize("board", ["plane", "solar_batt"])
def test_analyze_pdn_dense_and_sparse_agree(tmp_path, monkeypatch, board, coupled):
    """Done-when: dense and sparse agree to < 0.1 % on the PDN fixtures."""
    if board == "plane":
        pcb, load = _plane_board(tmp_path)
    else:
        if not SOLAR_PCB.is_file():
            pytest.skip("solar_charger PCB missing")
        pcb, load = _solar_batt()
    sparse = analyze_pdn(pcb, dict(load), coupled=coupled)
    monkeypatch.setattr(ps, "_solve", _dense_solve)
    dense = analyze_pdn(pcb, dict(load), coupled=coupled)
    assert sparse["ok"] and dense["ok"]
    for a, b in zip(sparse["paths"], dense["paths"], strict=True):
        assert a["reachable"] and b["reachable"]
        assert a["resistance_mohm"] == pytest.approx(b["resistance_mohm"], rel=1e-3)
        assert a["voltage_drop_mv"] == pytest.approx(b["voltage_drop_mv"], rel=1e-3)


@pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger PCB missing")
def test_solar_gnd_solves_uncoarsened_and_refines_a_cut_fill():
    """Done-when: solar_charger's 4-layer GND solves at the requested 1 mm or
    finer with ``coarsened: False``. On the filled copper (#238) the 1 mm grid
    leaves the USB source on a sliver, so the mesh refines itself to 0.5 mm and
    every sink is reached."""
    res = analyze_pdn(SOLAR_PCB, {
        "net": "GND", "source": {"ref": "J1", "pad": "B12"},
        "sinks": [{"ref": "U1", "pad": "35", "current_a": 1.0},
                  {"ref": "C26", "pad": "2", "current_a": 0.5},
                  {"ref": "U8", "pad": "3", "current_a": 0.5},
                  {"ref": "J5", "pad": "MP", "current_a": 0.2}],
        "rail_voltage_v": 3.3, "max_drop_pct": 5.0,
    })
    assert res["ok"], res
    mesh = res["mesh"]
    assert mesh["coarsened"] is False
    assert mesh["step_mm"] <= 1.0
    assert sorted(mesh["layers"]) == ["B.Cu", "F.Cu", "In1.Cu", "In2.Cu"]
    assert all(p["reachable"] for p in res["paths"]), res["paths"]
    if mesh["step_mm"] < 1.0:
        assert mesh["refined_from_mm"] == 1.0
        assert any("refined from 1.0 mm" in w for w in res["warnings"])


def test_a_real_open_is_not_blamed_on_the_grid(tmp_path):
    """A split fill cuts the sink off with no island broken apart on the grid:
    refining cannot help, and the warning says so instead of blaming a neck."""
    from tests.test_pdn_fill_copper_238 import SPLIT_LEFT, SPLIT_RIGHT, _run

    res = _run(tmp_path, "split", [SPLIT_LEFT, SPLIT_RIGHT])
    assert not res["paths"][0]["reachable"]
    mesh = res["mesh"]
    assert mesh["refined_from_mm"] is None and mesh["step_mm"] == 1.0
    assert "real open" in mesh["still_cut_off"]
    assert not any("refined from" in w for w in res["warnings"])
    assert any("still cut off" in w and "real open" in w for w in res["warnings"])
