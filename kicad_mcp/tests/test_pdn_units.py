"""Direct unit tests for the helpers the SR-1666 ``pdn.py`` split isolates.

Before the split 34 of the file's 63 definitions were never named by any test
— they were reached only through ``analyze_pdn`` / ``check_ampacity`` on a
hand-written ``.kicad_pcb``. That includes three of the four functions in the
nodal solver, the numerical core every PDN number rests on. A wrong sign in the
Laplacian shows up there as "the drop on some board moved", not as a failure
that names the function.

These are pure functions with closed-form ground truth, so each case asserts
physics or geometry that can be checked by hand — not a recorded output.

Each helper is imported from the ``pdn_*`` module that now OWNS it. That is
deliberate: ``ci_affected`` maps a changed file to tests by import, so these
imports are what make a ``pdn_solver.py`` diff select this file.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import networkx as nx
import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import pdn
from kicad_mcp.analysis.pdn_ampacity import (
    _ipc2152_allowed_current,
    _ipc2152_kboard_factor,
    _ipc2152_min_width_mm,
    _ipc2152_temp_rise,
    _ipc2221_min_width_mm,
    _ipc2221_temp_rise,
    _is_external_layer,
    _trace_min_width_mm,
    _trace_temp_rise,
)
from kicad_mcp.analysis.pdn_constants import (
    _IPC2152_F_INTERNAL,
    _IPC2152_K_BOARD_REF_W_MK,
    _MM_PER_MIL,
    COPPER_RHO_OHM_M,
)
from kicad_mcp.analysis.pdn_graph import (
    _node_xy,
    _point_in_poly,
    _qkey,
    _via_barrel_area_m2,
    _via_barrel_resistance_ohm,
)
from kicad_mcp.analysis.pdn_parse import _barred, _extract_net_id, _num, _parse_at, _rotate
from kicad_mcp.analysis.pdn_reference_plane import _chain_detour_mm, _seg_crossing
from kicad_mcp.analysis.pdn_solver import (
    _effective_resistances,
    _nodal_analysis,
    _node_voltages,
    _reduced_laplacian,
)
from kicad_mcp.analysis.pdn_types import PDNLoad, PDNSink

OZ1 = 35e-6          # 1 oz copper, metres


def _net(*edges: tuple[str, str, float]) -> nx.Graph:
    g = nx.Graph()
    for u, v, r in edges:
        g.add_edge(u, v, resistance=r)
    return g


# --- pdn_solver: circuits with a textbook answer ---------------------------------

def test_series_resistors_add():
    g = _net(("S", "A", 2.0), ("A", "B", 3.0))
    r = _effective_resistances(g, "S", ["A", "B"])
    assert r["A"] == pytest.approx(2.0)
    assert r["B"] == pytest.approx(5.0)


def test_parallel_paths_combine_not_shortest_path():
    """Two 4 Ω legs S→T are 2 Ω. A shortest-path model says 4 — the mistake the
    docstring exists to rule out."""
    g = _net(("S", "A", 2.0), ("A", "T", 2.0), ("S", "B", 2.0), ("B", "T", 2.0))
    assert _effective_resistances(g, "S", ["T"])["T"] == pytest.approx(2.0)


def test_balanced_wheatstone_bridge_ignores_the_bridge_resistor():
    """Balanced bridge: no current in the cross arm, so R is independent of it."""
    def bridge(cross: float) -> float:
        g = _net(("S", "A", 1.0), ("S", "B", 1.0), ("A", "T", 1.0), ("B", "T", 1.0),
                 ("A", "B", cross))
        return _effective_resistances(g, "S", ["T"])["T"]
    assert bridge(0.01) == pytest.approx(1.0)
    assert bridge(1e6) == pytest.approx(1.0)


def test_source_as_sink_is_zero_and_unreachable_is_none():
    g = _net(("S", "A", 1.0), ("X", "Y", 1.0))           # X-Y is a separate island
    r = _effective_resistances(g, "S", ["S", "A", "Y"])
    assert r == {"S": 0.0, "A": pytest.approx(1.0), "Y": None}


def test_non_positive_resistance_is_a_near_short_not_a_crash():
    """A 0 Ω edge (coincident nodes) would be a division by zero; the solver
    clamps it to 1e-12 Ω so the matrix stays positive-definite."""
    g = _net(("S", "A", 0.0), ("A", "T", 5.0))
    assert _effective_resistances(g, "S", ["T"])["T"] == pytest.approx(5.0)


def test_reduced_laplacian_is_symmetric_with_the_source_row_deleted():
    g = _net(("S", "A", 2.0), ("A", "B", 4.0), ("S", "B", 1.0))
    lap, index, nodes = _reduced_laplacian(g, "S")
    assert set(nodes) == {"A", "B"} and "S" not in index
    a, b = index["A"], index["B"]
    assert lap[a, b] == lap[b, a] == pytest.approx(-0.25)
    # Diagonal = sum of incident conductances, INCLUDING the edge to the
    # grounded source — that term is what grounds the system.
    assert lap[a, a] == pytest.approx(1 / 2.0 + 1 / 4.0)
    assert lap[b, b] == pytest.approx(1 / 4.0 + 1 / 1.0)


@pytest.mark.parametrize("source_first", [True, False])
def test_the_source_edge_grounds_the_system_whichever_end_the_source_is(source_first):
    """``nx`` hands an edge back as ``(u, v)`` in insertion order, and the
    assembly treats the two ends in separate branches. With the source only ever
    at ``u``, deleting the ``v``-is-source half of the diagonal term survives
    every other test here (it did, under mutation). Pin both orientations."""
    def e(a, b, r):
        return (a, b, r) if source_first else (b, a, r)
    g = _net(e("S", "A", 2.0), e("A", "B", 4.0), e("S", "B", 1.0))
    lap, index, _nodes = _reduced_laplacian(g, "S")
    assert lap[index["A"], index["A"]] == pytest.approx(1 / 2.0 + 1 / 4.0)
    assert lap[index["B"], index["B"]] == pytest.approx(1 / 4.0 + 1 / 1.0)
    # 2 Ω + 4 Ω in series, in parallel with 1 Ω:  R(S, B) = 6·1 / 7
    assert _effective_resistances(g, "S", ["B"])["B"] == pytest.approx(6.0 / 7.0)


def test_coupled_drop_on_a_shared_trunk_exceeds_the_self_drop():
    """S —1Ω— J, then J—1Ω—A and J—1Ω—B. Each sink alone sees 2 Ω; together the
    trunk carries both currents, which the per-sink model misses."""
    g = _net(("S", "J", 1.0), ("J", "A", 1.0), ("J", "B", 1.0))
    out = _nodal_analysis(g, "S", {"A": 1.0, "B": 2.0})
    assert out["A"]["self_r_ohm"] == pytest.approx(2.0)
    assert out["B"]["self_r_ohm"] == pytest.approx(2.0)
    assert out["A"]["drop_v"] == pytest.approx(3.0 * 1.0 + 1.0 * 1.0)     # trunk + own leg
    assert out["B"]["drop_v"] == pytest.approx(3.0 * 1.0 + 2.0 * 1.0)


def test_nodal_analysis_is_linear_in_the_sink_currents():
    g = _net(("S", "J", 1.0), ("J", "A", 2.0), ("J", "B", 3.0), ("A", "B", 5.0))
    both = _nodal_analysis(g, "S", {"A": 0.7, "B": 0.4})
    only_a = _nodal_analysis(g, "S", {"A": 0.7, "B": 0.0})
    only_b = _nodal_analysis(g, "S", {"A": 0.0, "B": 0.4})
    for n in ("A", "B"):
        assert both[n]["drop_v"] == pytest.approx(only_a[n]["drop_v"] + only_b[n]["drop_v"])


def test_nodal_analysis_source_and_unreachable_entries():
    g = _net(("S", "A", 1.0), ("X", "Y", 1.0))
    out = _nodal_analysis(g, "S", {"S": 1.0, "Y": 1.0})
    assert out == {"S": {"drop_v": 0.0, "self_r_ohm": 0.0}, "Y": None}


def test_node_voltages_satisfy_kirchhoffs_current_law():
    g = _net(("S", "A", 1.0), ("A", "B", 2.0), ("S", "B", 4.0), ("B", "C", 1.5))
    sinks = {"B": 0.5, "C": 0.25}
    v = _node_voltages(g, "S", sinks)
    assert v["S"] == 0.0
    for node in ("A", "B", "C"):
        leaving = sum((v[node] - v[nbr]) / g[node][nbr]["resistance"] for nbr in g[node])
        assert leaving == pytest.approx(sinks.get(node, 0.0), abs=1e-12)
    # …and everything injected returns through the grounded source.
    into_source = sum((v[nbr] - v["S"]) / g["S"][nbr]["resistance"] for nbr in g["S"])
    assert into_source == pytest.approx(sum(sinks.values()))


def test_node_voltages_of_an_isolated_source():
    g = nx.Graph()
    g.add_node("S")
    assert _node_voltages(g, "S", {"elsewhere": 1.0}) == {"S": 0.0}


# --- pdn_ampacity: the curve fits and their inverses -------------------------------

@pytest.mark.parametrize("external", [True, False])
@pytest.mark.parametrize("amps,dt", [(0.5, 10.0), (3.0, 10.0), (10.0, 30.0)])
def test_ipc2221_min_width_inverts_temp_rise(external, amps, dt):
    w = _ipc2221_min_width_mm(amps, OZ1, external=external, dt_budget_c=dt)
    assert _ipc2221_temp_rise(amps, w, OZ1, external=external) == pytest.approx(dt)


@pytest.mark.parametrize("external", [True, False])
@pytest.mark.parametrize("kboard", [1.0, 0.6, 1.4])
def test_ipc2152_min_width_inverts_temp_rise(external, kboard):
    w = _ipc2152_min_width_mm(3.0, OZ1, external=external, dt_budget_c=10.0,
                              kboard_factor=kboard)
    got = _ipc2152_temp_rise(3.0, w, OZ1, external=external, kboard_factor=kboard)
    assert got == pytest.approx(10.0)


def test_ipc2152_allowed_current_is_the_same_curve_as_temp_rise():
    """Three functions encode one fit; if an exponent drifts in one, this breaks."""
    width_mm, dt = 1.2, 17.0
    area_mils2 = (width_mm / _MM_PER_MIL) * (OZ1 / (_MM_PER_MIL * 1e-3))
    amps = _ipc2152_allowed_current(area_mils2, dt, external=True, kboard_factor=1.0)
    assert _ipc2152_temp_rise(amps, width_mm, OZ1, external=True) == pytest.approx(dt)


def test_known_ipc2221_point_10c_rise_external_1oz():
    """1 A, 10 °C, external 1 oz → ~0.30 mm (11.8 mil): the number every IPC-2221
    calculator gives. Anchors the constants, not just their self-consistency."""
    assert _ipc2221_min_width_mm(1.0, OZ1, external=True, dt_budget_c=10.0) == \
        pytest.approx(0.30, abs=0.01)


def test_internal_layers_need_more_copper_than_external():
    for fn, kw in ((_ipc2221_min_width_mm, {}), (_ipc2152_min_width_mm, {})):
        ext = fn(3.0, OZ1, external=True, dt_budget_c=10.0, **kw)
        inner = fn(3.0, OZ1, external=False, dt_budget_c=10.0, **kw)
        assert inner > ext
    assert 0 < _IPC2152_F_INTERNAL < 1


def test_temp_rise_is_monotone_in_current_and_width():
    for fn in (_ipc2221_temp_rise, _ipc2152_temp_rise):
        assert fn(2.0, 1.0, OZ1, external=True) > fn(1.0, 1.0, OZ1, external=True)
        assert fn(2.0, 0.5, OZ1, external=True) > fn(2.0, 1.0, OZ1, external=True)


@pytest.mark.parametrize("fn", [_ipc2221_temp_rise, _ipc2152_temp_rise])
def test_temp_rise_degenerate_inputs(fn):
    """No current is no heating; a current in no copper is not cool (#845)."""
    assert fn(0.0, 1.0, OZ1, external=True) == 0.0
    assert fn(-1.0, 1.0, OZ1, external=True) == 0.0
    assert fn(1.0, 0.0, OZ1, external=True) == math.inf


def test_min_width_degenerate_inputs():
    assert _ipc2221_min_width_mm(0.0, OZ1, external=True, dt_budget_c=10.0) == 0.0
    assert _ipc2221_min_width_mm(1.0, OZ1, external=True, dt_budget_c=0.0) == 0.0
    for fn in (_ipc2221_min_width_mm, _ipc2152_min_width_mm):     # no copper: no width will do
        assert fn(1.0, 0.0, external=True, dt_budget_c=10.0) == math.inf
    assert _ipc2152_allowed_current(0.0, 10.0, external=True, kboard_factor=1.0) == 0.0


def test_kboard_factor_reference_none_and_square_root():
    assert _ipc2152_kboard_factor(None) == 1.0
    assert _ipc2152_kboard_factor(0.0) == 1.0
    assert _ipc2152_kboard_factor(-3.0) == 1.0
    assert _ipc2152_kboard_factor(_IPC2152_K_BOARD_REF_W_MK) == pytest.approx(1.0)
    assert _ipc2152_kboard_factor(4 * _IPC2152_K_BOARD_REF_W_MK) == pytest.approx(2.0)


def test_a_more_conductive_board_runs_cooler():
    hot = _ipc2152_temp_rise(3.0, 1.0, OZ1, external=True, kboard_factor=0.7)
    cool = _ipc2152_temp_rise(3.0, 1.0, OZ1, external=True, kboard_factor=1.4)
    assert cool < hot


def test_model_dispatch_routes_to_the_named_fit():
    kw = {"external": True, "kboard_factor": 1.3}
    assert _trace_temp_rise(3.0, 1.0, OZ1, model="ipc2152", **kw) == \
        _ipc2152_temp_rise(3.0, 1.0, OZ1, external=True, kboard_factor=1.3)
    # IPC-2221 has no board-conductivity term: the factor must not leak in.
    assert _trace_temp_rise(3.0, 1.0, OZ1, model="ipc2221", **kw) == \
        _ipc2221_temp_rise(3.0, 1.0, OZ1, external=True)
    assert _trace_min_width_mm(3.0, OZ1, dt_budget_c=10.0, model="ipc2221", **kw) == \
        _ipc2221_min_width_mm(3.0, OZ1, external=True, dt_budget_c=10.0)
    assert _trace_min_width_mm(3.0, OZ1, dt_budget_c=10.0, model="ipc2152", **kw) == \
        _ipc2152_min_width_mm(3.0, OZ1, external=True, dt_budget_c=10.0, kboard_factor=1.3)


def test_is_external_layer():
    assert _is_external_layer("F.Cu") and _is_external_layer("B.Cu")
    assert not _is_external_layer("In1.Cu") and not _is_external_layer("F.SilkS")


# --- pdn_graph: keys, barrels, polygons ----------------------------------------------

def test_qkey_quantizes_to_a_micron_and_round_trips():
    assert _qkey(1.2344, 5.0, "F.Cu") == _qkey(1.2336, 5.0, "F.Cu") == (1234, 5000, "F.Cu")
    assert _qkey(1.234, 5.0, "F.Cu") != _qkey(1.234, 5.0, "B.Cu")
    assert _node_xy((1234, -5000, "F.Cu")) == pytest.approx((1.234, -5.0))


def test_via_barrel_area_is_the_plated_annulus():
    drill, plating_um = 0.3, 25.0
    r, t = 0.15e-3, 25e-6
    assert _via_barrel_area_m2(drill, plating_um) == \
        pytest.approx(math.pi * ((r + t) ** 2 - r ** 2))
    assert _via_barrel_area_m2(0.0, 25.0) == 0.0
    assert _via_barrel_area_m2(0.3, 0.0) == 0.0


def test_via_barrel_resistance_is_rho_l_over_a():
    area = _via_barrel_area_m2(0.3, 25.0)
    got = _via_barrel_resistance_ohm(0.3, 1.6, 25.0)
    assert got == pytest.approx(COPPER_RHO_OHM_M * 1.6e-3 / area)
    assert 0.2e-3 < got < 5e-3                   # a through via is ~1 mΩ, not µΩ or Ω
    # linear in length and in resistivity; degenerate geometry falls back to 0
    assert _via_barrel_resistance_ohm(0.3, 3.2, 25.0) == pytest.approx(2 * got)
    assert _via_barrel_resistance_ohm(0.3, 1.6, 25.0, rho_ohm_m=2 * COPPER_RHO_OHM_M) == \
        pytest.approx(2 * got)
    assert _via_barrel_resistance_ohm(0.3, 0.0, 25.0) == 0.0
    assert _via_barrel_resistance_ohm(0.0, 1.6, 25.0) == 0.0


def test_point_in_poly_convex_and_concave():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert _point_in_poly(5, 5, square)
    assert not _point_in_poly(15, 5, square)
    assert not _point_in_poly(5, -0.001, square)
    # A "U": the notch is outside even though it is inside the bounding box.
    u = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
    assert _point_in_poly(1.5, 8, u) and _point_in_poly(8.5, 8, u)
    assert not _point_in_poly(5, 8, u)
    assert _point_in_poly(5, 1.5, u)
    # Winding direction must not matter.
    assert _point_in_poly(5, 5, square[::-1])


# --- pdn_reference_plane: crossing + detour geometry -------------------------------------

def test_seg_crossing_transversal():
    assert _seg_crossing((0, 0), (10, 10), (0, 10), (10, 0)) == pytest.approx((5, 5))


def test_seg_crossing_misses_beyond_either_end():
    assert _seg_crossing((0, 0), (4, 4), (0, 10), (10, 0)) is None       # a too short
    assert _seg_crossing((0, 0), (10, 10), (0, 10), (4, 6)) is None      # b too short


def test_seg_crossing_touching_endpoint_counts():
    """A T-junction is a crossing: the offender reaches the trace's centre line."""
    assert _seg_crossing((0, 0), (10, 0), (5, 0), (5, 7)) == pytest.approx((5, 0))


def test_seg_crossing_parallel_and_collinear_are_not_crossings():
    assert _seg_crossing((0, 0), (10, 0), (0, 1), (10, 1)) is None
    assert _seg_crossing((0, 0), (10, 0), (5, 0), (15, 0)) is None


def _trk(a, b):
    return SimpleNamespace(start=a, end=b)


def test_chain_detour_is_the_distance_to_the_nearer_free_end():
    # One straight run 0→10 mm in three pieces; the crossing sits at x = 2.
    run = [_trk((0, 0), (3, 0)), _trk((3, 0), (7, 0)), _trk((7, 0), (10, 0))]
    assert _chain_detour_mm(run, run[0], (2, 0)) == pytest.approx(2.0)
    assert _chain_detour_mm(run, run[2], (9, 0)) == pytest.approx(1.0)
    # From the middle piece the walk has to pass through a joint to find an end.
    assert _chain_detour_mm(run, run[1], (4, 0)) == pytest.approx(4.0)


def test_chain_detour_follows_corners_not_the_crow():
    run = [_trk((0, 0), (10, 0)), _trk((10, 0), (10, 10))]
    # 9 mm to the corner + 10 mm up = 19 one way, 1 mm the other.
    assert _chain_detour_mm(run, run[0], (1, 0)) == pytest.approx(1.0)
    assert _chain_detour_mm(run, run[1], (10, 9)) == pytest.approx(1.0)
    assert _chain_detour_mm(run, run[0], (9, 0)) == pytest.approx(9.0)


def test_chain_detour_of_a_closed_ring_is_none():
    """No free end: the return current has no short way around — the worst case."""
    ring = [_trk((0, 0), (10, 0)), _trk((10, 0), (10, 10)),
            _trk((10, 10), (0, 10)), _trk((0, 10), (0, 0))]
    assert _chain_detour_mm(ring, ring[0], (5, 0)) is None


# --- pdn_parse: the small readers --------------------------------------------------------

def test_num_accepts_numbers_and_numeric_tokens():
    assert _num(3) == 3.0 and isinstance(_num(3), float)
    assert _num("1.25") == 1.25
    with pytest.raises(ValueError):
        _num("wide")


def test_rotate_is_a_ccw_rotation_and_none_is_zero():
    assert _rotate(1.0, 0.0, 90.0) == pytest.approx((0.0, 1.0))
    assert _rotate(1.0, 0.0, 180.0) == pytest.approx((-1.0, 0.0))
    assert _rotate(1.0, 2.0, None) == pytest.approx((1.0, 2.0))
    x, y = _rotate(3.0, 4.0, 37.0)
    assert math.hypot(x, y) == pytest.approx(5.0)            # length-preserving


def test_parse_at_with_and_without_rotation():
    assert _parse_at(sexpr.loads("(pad (at 1.5 -2 90))")) == (1.5, -2.0, 90.0)
    assert _parse_at(sexpr.loads("(pad (at 1.5 -2))")) == (1.5, -2.0, 0.0)
    assert _parse_at(sexpr.loads("(pad (size 1 1))")) == (0.0, 0.0, 0.0)


def test_extract_net_id_accepts_kicad_ids_and_freerouting_names():
    """KiCad saves ``(net 3)``; Freerouting's SES writeback saves ``(net "GND")``."""
    names = {"GND": 3, "VIN": 4}
    assert _extract_net_id(sexpr.loads("(segment (net 4))"), names) == 4
    assert _extract_net_id(sexpr.loads('(segment (net "GND"))'), names) == 3
    assert _extract_net_id(sexpr.loads('(segment (net "NOPE"))'), names) is None
    assert _extract_net_id(sexpr.loads("(segment (width 0.2))"), names) is None
    assert _extract_net_id(sexpr.loads("(segment (net))"), names) is None


def test_barred_reads_only_not_allowed():
    ko = sexpr.loads("(keepout (tracks not_allowed) (vias allowed) (pads))")
    assert _barred(ko, "tracks")
    assert not _barred(ko, "vias")
    assert not _barred(ko, "pads")               # present but valueless
    assert not _barred(ko, "copperpour")         # absent


# --- pdn_types -------------------------------------------------------------------------

def test_pdnload_from_dict_defaults_and_coercions():
    load = PDNLoad.from_dict(
        {"net": "+3V3", "sinks": [{"ref": "U1", "pad": 7, "current_a": "0.25"}]})
    # pad -> str, amps -> float
    assert load.sinks == [PDNSink(ref="U1", pad="7", current_a=0.25)]
    assert (load.source_ref, load.source_pad) == ("", "")                 # ⇒ auto-resolve
    # no voltage is not 3.3 V: the analyzer finds it, or gives no verdict (#845)
    assert (load.rail_voltage_v, load.max_drop_pct) == (None, 5.0)


def test_pdnload_from_dict_explicit_source_and_budget():
    load = PDNLoad.from_dict({"net": "VBUS", "source": {"ref": "J1", "pad": 1},
                              "rail_voltage_v": 5, "max_drop_pct": 2, "sinks": []})
    assert (load.source_ref, load.source_pad) == ("J1", "1")
    assert (load.rail_voltage_v, load.max_drop_pct, load.sinks) == (5.0, 2.0, [])


# --- the façade contract ------------------------------------------------------------------

def test_facade_reexports_the_same_objects_not_copies():
    """``pdn.X is pdn_<home>.X`` — a re-export, so ``isinstance`` and identity
    checks agree whichever path a caller imported through."""
    assert pdn.PDNLoad is PDNLoad
    assert pdn._effective_resistances is _effective_resistances
    assert pdn._ipc2221_temp_rise is _ipc2221_temp_rise
    assert pdn._seg_crossing is _seg_crossing
    assert pdn._qkey is _qkey and pdn._rotate is _rotate
