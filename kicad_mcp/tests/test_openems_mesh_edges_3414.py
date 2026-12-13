"""SR-3414 — a metal edge keeps its mesh line through the mesher's merges.

openEMS makes a mesh edge PEC when it lies inside the copper, so an edge with
no line is solved up to a cell away from where it is drawn. Until SR-3414 the
sliver merge and the CFL floor averaged a metal-edge line with whatever sat
beside it (another edge's thirds-rule helper, usually): the edge-coupled
bandpass fixture's 0.444 mm gap was solved 0.50 mm wide by its own gate.

No solve here. The array tests need nothing; the fixture tests need the
CSXCAD bindings for a grid object and go through the shared gate.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pytest
from silkroute.em.openems.mesh_edges import (
    EDGE_ON_LINE_TOL_MM,
    edges_off_line,
    edges_off_line_report,
    edges_off_line_warning,
    merge_lines_edges_first,
    nearest_distance,
    resolve_edge_lines,
    splice_legacy_clusters,
)

from kicad_mcp.openems.mesh import (
    apply_min_gap_floor,
    build_general_mesh,
    lambda_resolution_mm,
    merge_close_lines,
)
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"

requires_openems = requires_openems_bindings


class _Grid:
    """The four grid calls ``build_general_mesh`` makes, without CSXCAD and
    without smoothing — so a test reads the merge stage's own output."""

    def __init__(self):
        self.lines = {"x": [], "y": [], "z": []}

    def AddLine(self, ax, v):
        self.lines[ax] = sorted(set(self.lines[ax]) | set(np.atleast_1d(v).tolist()))

    def GetLines(self, ax):
        return np.asarray(self.lines[ax], dtype=float)

    def SetLines(self, ax, vals):
        self.lines[ax] = sorted(float(v) for v in vals)

    def SmoothMeshLines(self, ax, res, ratio):
        return None


class _Model:
    def __init__(self, xs, ys):
        self.board_bbox_mm = (0.0, 0.0, 20.0, 20.0)
        self.layer_z_mm = {"F.Cu": (1.0, 1.035), "B.Cu": (0.0, 0.035)}
        self.dielectrics = [(4.5, 0.035, 1.0)]
        self.metal_edges_x, self.metal_edges_y = list(xs), list(ys)


def _mesh(xs, ys, **kw):
    grid = _Grid()
    summary = build_general_mesh(grid, _Model(xs, ys), air_margin_mm=5.0, **kw)
    return grid, summary


# --- the merge stage through build_general_mesh (these fail on main) -----------

def test_an_edge_keeps_its_line_when_a_thirds_helper_lands_beside_it():
    """At a 0.75 mm cell the edge at 9.0 puts its +2/3 helper on 9.5, 0.01 mm
    from the edge at 9.49. The sliver merge (tolerance 0.0375 mm) used to
    emit the pair's mean, 9.495, and no line on 9.49."""
    res = 0.75
    edges = [9.0, 9.49, 12.0]                    # 9.0 + 2/3 * 0.75 = 9.5
    grid, summary = _mesh([], edges, resolution_mm=res)
    lines = grid.GetLines("y")
    for e in edges:
        assert np.min(np.abs(lines - e)) == 0.0, e
    assert 9.5 not in lines.tolist()              # the helper gave way
    assert float(np.diff(lines).min()) > res / 20.0
    assert summary["edges_off_line"]["count"] == 0


def test_an_edge_keeps_its_line_under_the_cfl_floor():
    """The bandpass rig's own failure: a 0.1 mm floor, a helper 0.042 mm
    from an edge. The floor used to average the pair."""
    res = 0.7068
    edges = [7.118, 7.3115, 7.4168, 7.562]        # the 0.444 mm gap and a width step
    grid, summary = _mesh([], edges, resolution_mm=res, min_gap_mm=0.1)
    lines = grid.GetLines("y")
    for e in edges:
        assert np.min(np.abs(lines - e)) == 0.0, e
    assert float(np.diff(lines).min()) >= 0.1 - 1e-9
    assert summary["edges_off_line"]["count"] == 0

    _grid, old = _mesh([], edges, resolution_mm=res, min_gap_mm=0.1,
                       edge_priority=False)
    assert old["edges_off_line"]["count"] >= 2     # what main does, and now says
    assert old["edges_off_line"]["max_distance_mm"] > 0.03


def test_two_edges_closer_than_the_tolerance_are_both_kept_above_half_of_it():
    res = 1.0                                     # tolerance 0.05, minimum cell 0.025
    grid, summary = _mesh([5.0, 5.03, 8.0], [], resolution_mm=res)
    lines = grid.GetLines("x")
    assert {5.0, 5.03} <= set(lines.tolist())
    assert summary["edges_off_line"]["count"] == 0
    assert float(np.diff(lines).min()) == pytest.approx(0.03, rel=1e-12)


def test_two_edges_closer_than_half_the_tolerance_are_a_reported_conflict():
    res = 1.0
    grid, summary = _mesh([5.0, 5.02, 8.0], [], resolution_mm=res)
    lines = grid.GetLines("x")
    assert 5.01 in [round(float(v), 12) for v in lines]
    report = summary["edges_off_line"]
    assert report["count"] == 2 and report["by_axis"] == {"x": 2, "y": 0}
    assert report["by_reason"] == {"edge_conflict": 2}
    assert report["max_distance_mm"] == pytest.approx(0.01, rel=1e-9)
    assert sorted(r["edge_mm"] for r in report["edges"]) == [5.0, 5.02]
    assert all(r["axis"] == "x" and r["reason"] == "edge_conflict"
               for r in report["edges"])
    assert "2 metal edge(s) have no mesh line" in edges_off_line_warning(report)


def test_under_a_floor_the_floor_is_the_minimum_cell():
    """``min_gap_mm`` keeps its guarantee: two edges 0.06 mm apart under a
    0.1 mm floor are a conflict (their mean, both reported — and, a collapsed
    run, through the old merge: ``legacy_fallback``), two edges 0.1 mm apart
    are both kept, and no gap undercuts the floor."""
    grid, summary = _mesh([5.0, 5.06, 8.0, 8.1], [], resolution_mm=1.0,
                          min_gap_mm=0.1)
    lines = grid.GetLines("x")
    assert {8.0, 8.1} <= set(lines.tolist())
    assert not {5.0, 5.06} & set(lines.tolist())
    assert np.min(np.abs(lines - 5.03)) < 1e-12
    assert float(np.diff(lines).min()) >= 0.1 - 1e-9
    report = summary["edges_off_line"]
    assert report["count"] == 2 and report["by_reason"] == {"legacy_fallback": 2}
    assert report["max_distance_mm"] == pytest.approx(0.03, rel=1e-9)
    assert summary["floor_legacy_fallback"]["by_axis"]["x"] == {
        "clusters": 1, "edges": 2, "span_mm": pytest.approx(0.06, rel=1e-9)}


# --- rule 4: a collapsed run under the floor takes the old merge's lines -------

#: The emitted 915 MHz IFA's short via, as its gate meshes it (0.6 mm cell,
#: 0.2 mm floor): a 0.6 mm landing square, the via's pad disc inscribed in it
#: and the barrel inside that, all at one priority. The square's edge and the
#: barrel's tangent are 0.125 mm apart on each side.
_VIA_C = (1.3, 59.7)
_VIA_SQUARE, _VIA_PAD_R, _VIA_BARREL_R = 0.3, 0.3, 0.175
_VIA_X = [1.0, 1.125, 1.475, 1.6]
_VIA_Y = [59.4, 59.525000000000006, 59.875, 60.0]


def _via_stack_census(grid) -> dict:
    """In-plane mesh edges inside the square, by the only primitive that can
    own each midpoint: outside the pad disc (the square alone), in the disc
    but outside the barrel (square or pad), inside the barrel."""
    cx, cy = _VIA_C
    xs = [v for v in grid.GetLines("x") if abs(v - cx) <= _VIA_SQUARE + 1e-9]
    ys = [v for v in grid.GetLines("y") if abs(v - cy) <= _VIA_SQUARE + 1e-9]
    mids = ([((a + b) / 2, y) for a, b in itertools.pairwise(xs) for y in ys]
            + [(x, (a + b) / 2) for a, b in itertools.pairwise(ys) for x in xs])
    r = np.array([np.hypot(x - cx, y - cy) for x, y in mids])
    return {"square_only": int((r > _VIA_PAD_R + 1e-9).sum()),
            "pad_not_barrel": int(((r > _VIA_BARREL_R) & (r <= _VIA_PAD_R)).sum()),
            "barrel": int((r <= _VIA_BARREL_R).sum())}


def _via_mesh(**kw):
    grid = _Grid()
    model = _Model(_VIA_X, _VIA_Y)
    model.board_bbox_mm = (0.0, 0.0, 90.0, 74.3)
    summary = build_general_mesh(grid, model, air_margin_mm=5.0, resolution_mm=0.6,
                                 min_gap_mm=0.2, **kw)
    return grid, summary


def test_a_via_in_its_landing_square_keeps_a_cell_for_each_of_the_three():
    """The SR-3418 meander-acceptance refusal, reduced. Edges-first alone
    averaged {1.0, 1.125} and {1.475, 1.6}: no line on any edge of the square,
    every mesh edge inside it under the pad disc, the square dropped by the
    engine. The collapsed runs now hand the chain to the old floor."""
    grid, summary = _via_mesh()
    for ax, edges in (("x", _VIA_X), ("y", _VIA_Y)):
        lines = grid.GetLines(ax)
        for e in (edges[0], edges[-1]):                  # the square's four edges
            assert np.min(np.abs(lines - e)) == 0.0, (ax, e)
        assert float(np.diff(lines).min()) >= 0.2 - 1e-9
    census = _via_stack_census(grid)
    assert census["square_only"] > 0 and census["pad_not_barrel"] > 0
    assert census["barrel"] > 0, census

    # inside the spans it is the old merge to the bit, and it says so
    old_grid, _ = _via_mesh(edge_priority=False)
    fb = summary["floor_legacy_fallback"]
    assert fb["clusters"] == 2 and fb["edges"] == 8 and not fb["truncated"]
    assert fb["by_axis"]["x"]["clusters"] == fb["by_axis"]["y"]["clusters"] == 1
    for span in fb["spans"]:
        ax, lo, hi = span["axis"], span["lo_mm"], span["hi_mm"]
        assert lo < _VIA_C["xy".index(ax)] - _VIA_SQUARE + 1e-9 < hi
        got, want = (g.GetLines(ax) for g in (grid, old_grid))
        assert np.array_equal(got[(got >= lo) & (got <= hi)],
                              want[(want >= lo) & (want <= hi)])
    report = summary["edges_off_line"]
    assert report["count"] == 4 and report["by_reason"] == {"legacy_fallback": 4}
    assert sorted(r["edge_mm"] for r in report["edges"]) == sorted(
        _VIA_X[1:3] + _VIA_Y[1:3])                       # the barrel's tangents
    assert "4 legacy_fallback" in edges_off_line_warning(report)


def test_without_the_fallback_the_landing_square_owns_no_mesh_edge(monkeypatch):
    """The control: with rule 4 switched off the same stack is the mesh the
    engine dropped the square on."""
    from kicad_mcp.openems import mesh as mesh_mod
    monkeypatch.setattr(mesh_mod, "_floor_legacy_fallback",
                        lambda before, after, *a, **k: (after, []))
    grid, summary = _via_mesh()
    census = _via_stack_census(grid)
    assert census["square_only"] == 0 and census["pad_not_barrel"] > 0, census
    assert summary["edges_off_line"]["by_reason"] == {"edge_conflict": 8}
    assert summary["floor_legacy_fallback"]["clusters"] == 0


def test_a_thinned_run_and_a_clean_mesh_do_not_fall_back():
    """Only a run that collapses to its mean triggers rule 4: a run thinned
    onto its own edges still has lines on edges, and stays edges-first."""
    grid, summary = _mesh([5.0, 5.15, 5.3, 9.0], [], resolution_mm=1.0, min_gap_mm=0.2)
    assert {5.0, 5.3} <= set(grid.GetLines("x").tolist())
    assert summary["edges_off_line"]["by_reason"] == {"edge_conflict": 1}
    assert summary["floor_legacy_fallback"] == {
        "clusters": 0, "edges": 0, "truncated": False, "spans": [],
        "by_axis": {ax: {"clusters": 0, "edges": 0, "span_mm": 0.0} for ax in "xy"}}
    _grid, summary = _mesh([2.0, 6.0], [3.0, 9.0], resolution_mm=0.5)   # no floor
    assert summary["floor_legacy_fallback"]["clusters"] == 0


def test_splice_takes_whole_chains_and_leaves_no_gap_under_the_floor():
    raw = [0.0, 0.15, 0.3, 1.0, 1.1, 1.25, 3.0]          # chains at a 0.2 floor
    new = np.array([0.0, 0.3, 1.125, 3.0])
    old = np.array([0.0, 0.3, 1.0, 1.25, 3.0])
    lines, spans = splice_legacy_clusters(raw, new, old, 0.2, [1.1])
    assert spans == [(1.0, 1.25)]
    assert lines.tolist() == [0.0, 0.3, 1.0, 1.25, 3.0]
    lines, spans = splice_legacy_clusters(raw, new, old, 0.2, [])
    assert spans == [] and np.array_equal(lines, new)
    # a collapsed edge at a chain's first line is found in that chain
    _lines, spans = splice_legacy_clusters(raw, new, old, 0.2, [1.0, 0.0])
    assert spans == [(0.0, 0.3), (1.0, 1.25)]


def test_the_summary_reports_nothing_for_a_mesh_with_every_edge_on_a_line():
    _grid, summary = _mesh([2.0, 6.0], [3.0, 9.0], resolution_mm=0.5)
    report = summary["edges_off_line"]
    assert report == {"tol_mm": EDGE_ON_LINE_TOL_MM, "count": 0,
                      "by_axis": {"x": 0, "y": 0}, "by_reason": {},
                      "max_distance_mm": 0.0, "edges": [], "truncated": False}
    assert edges_off_line_warning(report) is None


def test_a_keep_line_still_wins_and_the_edge_it_absorbs_is_reported():
    """A caller's keep line never moves. An edge inside the minimum cell of it
    loses its line and says so; one outside keeps it."""
    grid, summary = _mesh([5.0, 6.0], [], resolution_mm=1.0,
                          keep_lines={"x": [5.01, 6.04], "y": [], "z": []})
    lines = set(grid.GetLines("x").tolist())
    assert {5.01, 6.0, 6.04} <= lines and 5.0 not in lines
    rows = summary["edges_off_line"]["edges"]
    assert [(r["edge_mm"], r["line_mm"], r["reason"]) for r in rows] == [
        (5.0, 5.01, "keep_line")]
    assert summary["keep_lines_surviving"]["x"] == 2


# --- the array functions -----------------------------------------------------------

def test_resolve_edge_lines_thins_a_dense_run_onto_its_own_edges():
    """An arc's vertices 0.02 mm apart at a 0.05 mm threshold: both ends keep
    their line, and every line the run keeps is one of its edges."""
    run = np.round(np.arange(0.0, 0.301, 0.02), 6)
    lines, displaced = resolve_edge_lines(run, 0.05)
    assert lines[0] == run[0] and lines[-1] == run[-1]
    assert set(lines.tolist()) <= set(run.tolist())
    gaps = np.diff(lines)
    assert gaps.min() >= 0.025 - 1e-12 and gaps.max() < 0.1
    assert set(displaced) == set(run.tolist()) - set(lines.tolist())
    assert set(displaced.values()) == {"edge_conflict"}


def test_resolve_edge_lines_drops_the_last_interior_line_for_the_far_end():
    lines, displaced = resolve_edge_lines([0.0, 0.03, 0.06, 0.07], 0.05)
    assert lines.tolist() == [0.0, 0.07]          # 0.06 is 0.01 from the end
    assert displaced == {0.03: "edge_conflict", 0.06: "edge_conflict"}


def test_resolve_edge_lines_without_a_threshold_or_edges_is_a_passthrough():
    assert resolve_edge_lines([], 0.05)[0].size == 0
    lines, displaced = resolve_edge_lines([1.0, 1.0001], 0.0)
    assert lines.tolist() == [1.0, 1.0001] and displaced == {}


@pytest.mark.parametrize("helpers", [merge_close_lines, apply_min_gap_floor])
def test_without_edges_the_pass_is_the_merge_it_replaced(helpers):
    """``edges=None`` is main's behaviour to the bit, with and without keep
    lines — the A/B switch and every keep-only caller rely on it."""
    rng = np.random.default_rng(3414)
    lines = np.sort(rng.uniform(0.0, 10.0, 400))
    keep = np.sort(rng.uniform(0.0, 10.0, 12))
    for thr in (0.01, 0.05, 0.2):
        # the caller hands in the keep set as each primitive treats it: the
        # sliver merge dedupes it at the tolerance, the floor takes it verbatim
        mine = merge_close_lines(keep, thr) if helpers is merge_close_lines else keep
        got, displaced = merge_lines_edges_first(
            np.concatenate([lines, keep]), thr, keep=mine, edges=None,
            merge_helpers=helpers)
        want = helpers(np.concatenate([lines, keep]), thr, keep=keep)
        assert np.array_equal(got, np.unique(want)) and displaced == {}
        got, _ = merge_lines_edges_first(lines, thr, keep=None, edges=None,
                                         merge_helpers=helpers)
        assert np.array_equal(got, np.unique(helpers(lines, thr)))


def test_nearest_distance_matches_the_dense_matrix():
    rng = np.random.default_rng(1)
    ref = np.sort(rng.uniform(0.0, 5.0, 60))
    vals = rng.uniform(-1.0, 6.0, 200)
    dist, near = nearest_distance(vals, ref)
    dense = np.abs(vals[:, None] - ref[None, :])
    assert np.array_equal(dist, dense.min(axis=1))
    assert np.array_equal(np.abs(vals - near), dist)


def test_edges_off_line_lists_only_edges_past_the_tolerance():
    grid = [0.0, 1.0, 2.0]
    assert edges_off_line(grid, [1.0, 1.0 + 5e-7]) == []
    (edge, line, dist), = edges_off_line(grid, [1.0, 1.25])
    assert (edge, line) == (1.25, 1.0) and dist == pytest.approx(0.25, rel=1e-12)
    assert len(edges_off_line(grid, [1.0, 1.25], tol_mm=-1.0)) == 2


def test_the_report_keeps_its_count_when_the_list_is_capped():
    edges = np.arange(0.0, 50.0, 0.1) + 0.03
    report = edges_off_line_report({"x": np.arange(0.0, 51.0, 0.1), "y": [0.0]},
                                   {"x": edges, "y": []}, list_cap=7)
    assert report["count"] == 500 and len(report["edges"]) == 7
    assert report["truncated"] is True
    assert report["by_reason"] == {"moved_after_merge": 500}


# --- the two distributed-element gate fixtures, through their own rigs -----------

def _gate_setup(which: str):
    from kicad_mcp.openems import run_ports as rp

    if which == "bandpass":
        exp = json.loads((EX / "expected_edge_coupled_bandpass.json").read_text())
        board = EX / "edge_coupled_bandpass.kicad_pcb"
        width = exp["synthesized"]["feed_width_mm"]
    else:
        exp = json.loads((EX / "expected_stub_notch.json").read_text())
        board = EX / "stub_notch.kicad_pcb"
        width = exp["synthesized"]["through_line"]["width_mm"]
    rig = exp["rig"]
    ports = [{"at": p["at"], "width_mm": width, "axis": "y",
              "signal_layer": "F.Cu", "ref_layer": "B.Cu"}
             for p in exp["fdtd_ports"]]
    prep = rp._prepare_sim(
        board, ports, signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0,
        f_max_hz=rig["f_max_hz"], lambda_frac=rig.get("lambda_frac", 50),
        resolution_mm=rig.get("resolution_mm"), air_margin_mm=5.0,
        boundary=rig["boundary"], end_criteria=1e-4,
        nr_timesteps=rig["nr_timesteps"],
        mesh_override=rig.get("mesh_override"), mesh_keep=rig.get("mesh_keep"),
        min_gap_mm=rig.get("min_gap_mm"), max_cells=12_000_000, region_mm=None,
        draw_pads=False, stitch_crop_nets=None)
    assert prep["ok"], prep
    return prep


@requires_openems
@pytest.mark.parametrize("which", ["bandpass", "stub_notch"])
def test_the_gate_rigs_solve_the_drawn_copper(which):
    """Setup only: under each gate's own rig every metal edge of the fixture is
    on a mesh line of the finished mesh (after smoothing and the port fix),
    and the summary says so."""
    prep = _gate_setup(which)
    model, grid = prep["model"], prep["model"].csx.GetGrid()
    assert len(model.metal_edges_x) + len(model.metal_edges_y) >= 15
    for ax in ("x", "y"):
        off = edges_off_line(grid.GetLines(ax), getattr(model, f"metal_edges_{ax}"))
        assert off == [], (ax, off)
    assert prep["mesh_summary"]["edges_off_line"]["count"] == 0
    assert not [w for w in model.warnings if "no mesh line" in w]


@requires_openems
def test_the_bandpass_gap_is_meshed_as_drawn():
    """The defect's own number: the 0.444 mm gap of section 1 has a y line on
    each of its edges (7.118 / 7.562), where the rig used to put 7.076 and
    7.5755 and solve a 0.4995 mm gap."""
    prep = _gate_setup("bandpass")
    y = np.asarray(prep["model"].csx.GetGrid().GetLines("y"), dtype=float)
    exp = json.loads((EX / "expected_edge_coupled_bandpass.json").read_text())
    gap = exp["synthesized"]["sections"][0]["gap_mm"]
    for edge in (7.118, 7.562):
        assert np.min(np.abs(y - edge)) <= EDGE_ON_LINE_TOL_MM, edge
    assert gap == pytest.approx(7.562 - 7.118, abs=1e-9)


@requires_openems
def test_an_edge_left_off_its_line_reaches_the_result_warnings():
    """A keep line 0.01 mm inside the feed's edge takes that edge's line; the
    prepared run carries the count, the list and a warning."""
    from kicad_mcp.openems import run_ports as rp
    from kicad_mcp.openems.export import export_to_csxcad

    board = EX / "stub_notch.kicad_pcb"
    exp = json.loads((EX / "expected_stub_notch.json").read_text())
    edge = export_to_csxcad(board).metal_edges_y[1]
    ports = [{"at": p["at"], "width_mm": exp["synthesized"]["through_line"]["width_mm"],
              "axis": "y", "signal_layer": "F.Cu", "ref_layer": "B.Cu"}
             for p in exp["fdtd_ports"]]
    prep = rp._prepare_sim(
        board, ports, signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0,
        f_max_hz=10e9, lambda_frac=50, resolution_mm=None, air_margin_mm=5.0,
        boundary="PML_8", end_criteria=1e-4, nr_timesteps=30000,
        mesh_override=None, mesh_keep={"y": [edge + 0.005]}, min_gap_mm=None,
        max_cells=12_000_000, region_mm=None, draw_pads=False,
        stitch_crop_nets=None)
    assert prep["ok"], prep
    report = prep["mesh_summary"]["edges_off_line"]
    assert report["count"] == 1
    row, = report["edges"]
    assert row["axis"] == "y" and row["reason"] == "keep_line"
    assert row["edge_mm"] == edge
    assert row["distance_mm"] == pytest.approx(0.005, rel=1e-6)
    assert any("1 metal edge(s) have no mesh line" in w
               for w in prep["model"].warnings)


@requires_openems
def test_real_grid_every_edge_of_the_microstrip_fixture_is_on_a_line():
    """Through CSXCAD's own smoother (the stub grid above skips it): the
    plain microstrip fixture at the default resolution."""
    from kicad_mcp.openems.export import export_to_csxcad

    model = export_to_csxcad(EX / "microstrip_50ohm.kicad_pcb")
    res = lambda_resolution_mm(10e9, 4.5)
    summary = build_general_mesh(model.csx.GetGrid(), model,
                                 resolution_mm=res, air_margin_mm=5.0)
    assert summary["edges_off_line"]["count"] == 0
    for ax in ("x", "y"):
        assert edges_off_line(model.csx.GetGrid().GetLines(ax),
                              getattr(model, f"metal_edges_{ax}")) == []
