"""Phase 7c D2 — graded meshing + cell-budget guard in ``build_general_mesh``.

These exercise the D2 contribution as integrated into the *model-based*
``build_general_mesh`` (graded two-pass ``SmoothMeshLines`` + ``MeshBudgetError``):

* grading (a coarse air-box background pitch) yields fewer cells than a
  fine-everywhere mesh on the same domain,
* the cell-budget guard raises / warns before an intractable run,
* the graded mesher stays stable on a denser 2-trace board (the diff-pair
  fixture), with no passivity violation.

They need the CSXCAD bindings (a real grid object), so they go through the
shared ``requires_openems_bindings`` gate (SR-1177): still a clean skip without
openEMS, but a hard failure on a lane that sets ``KICAD_MCP_OPENEMS_REQUIRED``.
Only the last actually runs the FDTD engine.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems import (
    MeshBudgetError, export_to_csxcad,
)
from kicad_mcp.openems.mesh import (
    SNAP_TOL_MM, UnmeshedCoordinateError, apply_min_gap_floor,
    build_general_mesh, lambda_resolution_mm, merge_close_lines, snap_lines_to,
)
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"
COUPLED = EX / "coupled_lines_diff.kicad_pcb"
VIA_FENCE = EX / "via_fence.kicad_pcb"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


def _fresh_grid():
    from CSXCAD import ContinuousStructure
    csx = ContinuousStructure()
    g = csx.GetGrid()
    g.SetDeltaUnit(1e-3)
    return g


def test_merge_close_lines_collapses_slivers():
    """Lines closer than tol collapse to their cluster mean; clustering is
    transitive; far lines and degenerate inputs pass through untouched."""
    import numpy as np

    # The real failure shape: an edge line 1.4 µm from a thirds straddle.
    merged = merge_close_lines([0.0, 17.175, 17.1764, 50.0], 0.035)
    assert merged.tolist() == pytest.approx([0.0, 17.17570, 50.0])
    # Transitive chain: pairwise-within-tol lines merge, but only while the
    # cluster's own span stays within tol (issue SR-794 — an unbounded chain
    # walks a line arbitrarily far from where the caller put it). Bounded is
    # the DEFAULT; unbounded is now the thing you have to ask for.
    assert merge_close_lines([1.0, 1.01, 1.02], 0.015).tolist() == \
        pytest.approx([1.005, 1.02])          # default: span 0.02 > tol
    assert merge_close_lines([1.0, 1.01, 1.02], 0.015,
                             max_span_mm=0.015).tolist() == \
        pytest.approx([1.005, 1.02])          # explicit, same thing
    assert merge_close_lines([1.0, 1.01, 1.02], 0.015,
                             max_span_mm=float("inf")).tolist() == \
        pytest.approx([1.01])                 # opt-in unbounded
    # No pair within tol → unchanged (and exact duplicates dedup regardless).
    assert merge_close_lines([0.0, 1.0, 1.0, 2.0], 0.1).tolist() == [0.0, 1.0, 2.0]
    # tol=0 / empty / single-line inputs are safe passthroughs.
    assert merge_close_lines([3.0, 3.001], 0.0).tolist() == [3.0, 3.001]
    assert merge_close_lines([], 0.1).size == 0
    assert isinstance(merge_close_lines([5.0], 0.1), np.ndarray)


@requires_openems
def test_smoothing_drifts_a_line_and_snap_puts_it_back():
    """Issue SR-583, the measurement this helper exists for.

    ``SmoothMeshLines`` returns a line it was given at ``z = 1.575`` as
    ``1.5750000000000028``. Three femtometres, and it is the whole difference
    between a zero-thickness patch and no patch: CSXCAD's inside-test is exact,
    so nothing lands on the sheet and openEMS drops it silently."""
    import numpy as np

    g = _fresh_grid()
    h = 1.575
    g.AddLine("z", list(np.linspace(0.0, h, 5)))
    g.AddLine("z", [-40.788, h + 40.788])
    g.SmoothMeshLines("z", 4.0788, 1.4)

    lines = np.asarray(g.GetLines("z"), dtype=float)
    drift = lines[int(np.argmin(np.abs(lines - h)))] - h
    assert drift != 0.0, "drift is what this test is about — smoothing changed"
    assert abs(drift) < 1e-12, f"drift {drift} is too big to be float noise"

    out = snap_lines_to(g, "z", [0.0, h])
    assert out["snapped"] == 1                    # z=0 accumulates exactly
    assert out["max_drift_mm"] == pytest.approx(abs(drift), rel=1e-9)
    after = np.asarray(g.GetLines("z"), dtype=float)
    assert h in after.tolist(), "the exact coordinate must now be a line"
    assert len(after) == len(lines), "snapping must not add or drop lines"


@requires_openems
def test_snap_refuses_a_coordinate_with_no_line():
    """No line at all is a different failure from a drifted one, and equally
    fatal for a 2-D sheet — so it raises rather than snapping the nearest
    line from millimetres away."""
    g = _fresh_grid()
    g.AddLine("x", [0.0, 1.0, 2.0])
    assert snap_lines_to(g, "x", [1.0])["snapped"] == 0     # already exact
    with pytest.raises(UnmeshedCoordinateError, match="no mesh line within"):
        snap_lines_to(g, "x", [1.5])
    # The tolerance is float noise, not geometry: a µm miss is geometry.
    with pytest.raises(UnmeshedCoordinateError):
        snap_lines_to(g, "x", [1.0 + 1e-6])
    assert snap_lines_to(g, "x", [1.0 + SNAP_TOL_MM / 2])["snapped"] == 1


def test_merge_close_lines_keep_protects_forced_structure():
    """Issue SR-288: on dense copper the transitive chain-merge collapses
    hundreds-of-µm line clusters to their mean, silently destroying forced
    refinement (measured: a width/3 corridor lattice reduced to ~one cell
    across the strip). ``keep`` lines survive verbatim; near-keep lines are
    absorbed (sliver guard intact); merged means never land within tol of a
    keep line."""
    # A 0.0667-pitch lattice inside a dense chain of straddles 8 µm apart:
    # without keep, everything from 0.99 to 1.21 used to chain into ONE mean
    # line. SR-794's span bound — now the default — stops the runaway on its own
    # (it is the same trap seen from the other end), so the measured failure
    # needs the bound explicitly lifted to reproduce. `keep` is still what
    # holds a forced line *exactly* where the caller put it, not merely near.
    lattice = [1.0, 1.0667, 1.1333, 1.2]
    chain = [0.99 + 0.008 * i for i in range(28)]      # 0.99 … 1.206
    assert merge_close_lines(sorted(lattice + chain), 0.01,
                             max_span_mm=float("inf")).size == 1
    bounded = merge_close_lines(sorted(lattice + chain), 0.01)
    assert bounded.size > 1                            # no longer collapsed
    assert not any(abs(bounded - k).min() < 1e-12 for k in lattice)  # but moved
    merged = merge_close_lines(sorted(lattice + chain), 0.01, keep=lattice)
    # Every lattice line survives VERBATIM — that is what `keep` buys over the
    # span bound, which only promises "not far". Chain members within tol are
    # absorbed into them; the rest cluster-merge under the span bound.
    for k in lattice:
        assert min(abs(merged - k)) < 1e-12, f"keep line {k} was moved"
    assert merged.min() == pytest.approx(0.99)      # chain head kept
    assert merged.max() == pytest.approx(1.2)       # tail absorbed into keep
    # no emitted line sits within tol of a keep line (no new slivers)
    for k in lattice:
        others = merged[abs(merged - k) > 1e-12]
        assert (abs(others - k) > 0.01 - 1e-9).all()
    # keep lines that themselves sliver (port centre on a lattice line)
    # dedupe transitively at the same tolerance
    dup = merge_close_lines([0.0, 1.0], 0.01, keep=[0.5, 0.5001, 0.509])
    assert dup.tolist() == pytest.approx([0.0, 0.5030333, 1.0])


@requires_openems
def test_via_fence_mesh_has_no_sliver_cells():
    """Regression for the via-fence CFL collapse: each fence via's pad edge sits
    0.475 mm from its barrel edge — 1.4 µm from the 2·res/3 thirds straddle at
    λ/50 / 4 GHz — which left µm sliver cells and a ~50× smaller FDTD timestep
    (the fenced solver run truncated its excitation pulse and produced no
    physics at all).  The built mesh must carry no in-plane gap below the merge
    tolerance."""
    import numpy as np

    model = export_to_csxcad(VIA_FENCE)
    res = lambda_resolution_mm(4e9, 4.4, n=50)
    grid = _fresh_grid()
    summary = build_general_mesh(grid, model, resolution_mm=res,
                                 air_margin_mm=5.0)
    assert summary["merged_lines"]["x"] > 0     # the slivers existed
    assert summary["merged_lines"]["y"] > 0
    for ax in ("x", "y"):
        gaps = np.diff(np.sort(grid.GetLines(ax)))
        gaps = gaps[gaps > 1e-9]
        assert gaps.min() >= summary["merge_tol_mm"] * 0.99, (ax, gaps.min())


@requires_openems
def test_grading_reduces_cell_count():
    """A coarse background pitch (graded) produces fewer cells than holding the
    fine pitch everywhere, on the same board + air box."""
    model = export_to_csxcad(MICROSTRIP)
    res = lambda_resolution_mm(10e9, 4.4, n=40)

    graded = build_general_mesh(_fresh_grid(), model, resolution_mm=res,
                                air_margin_mm=5.0, res_bg_mm=res * 5.0)
    fine = build_general_mesh(_fresh_grid(), model, resolution_mm=res,
                              air_margin_mm=5.0, res_bg_mm=res,
                              ratio_bg=1.3)
    assert graded["estimated_cells"] < fine["estimated_cells"]
    assert graded["res_bg_mm"] > graded["resolution_mm"]
    assert graded["budget_exceeded"] is False


@requires_openems
def test_budget_guard_raises_then_warns():
    """An impossibly low budget raises MeshBudgetError; with raise_on_budget
    False it returns a budget_exceeded summary + warning instead."""
    model = export_to_csxcad(MICROSTRIP)
    res = lambda_resolution_mm(10e9, 4.4, n=40)

    with pytest.raises(MeshBudgetError) as exc:
        build_general_mesh(_fresh_grid(), model, resolution_mm=res,
                           air_margin_mm=5.0, max_cells=1000)
    assert exc.value.estimated_cells > 1000

    soft = build_general_mesh(_fresh_grid(), model, resolution_mm=res,
                              air_margin_mm=5.0, max_cells=1000,
                              raise_on_budget=False)
    assert soft["budget_exceeded"] is True
    assert "warning" in soft


@requires_openems
def test_graded_mesh_handles_denser_two_trace_geometry():
    """The graded mesher meshes a denser 2-trace (diff-pair) board within budget:
    more transverse metal edges than the single microstrip, yet a bounded,
    self-consistent cell count. Pure geometry — an FDTD run on this board needs
    all four trace ends terminated (a 4-port setup like simulate_coupled_lines),
    so simulate_net (single net) would leave the other line an open resonator;
    the mesher's engine correctness is covered by the microstrip FDTD tests."""
    res = lambda_resolution_mm(10e9, 4.4, n=40)
    micro_model = export_to_csxcad(MICROSTRIP)
    coupled_model = export_to_csxcad(COUPLED)
    # The denser board genuinely has more transverse metal edges (2 traces).
    assert len(coupled_model.metal_edges_y) > len(micro_model.metal_edges_y)

    summary = build_general_mesh(_fresh_grid(), coupled_model,
                                 resolution_mm=res, air_margin_mm=5.0)
    n = summary["lines"]
    assert summary["estimated_cells"] == n["x"] * n["y"] * n["z"]
    assert summary["budget_exceeded"] is False


# --- issues SR-712/SR-794: the transitive chain must be bounded -----------------

def test_merge_close_lines_chain_cannot_run_away():
    """Lines each within tol of the next chain transitively. Unbounded, that
    collapses an arbitrarily long run to one mean — measured on solar_charger's
    fill geometry: 52 153 lines spanning 25.7 mm of a 27.3 mm board became a
    single line, and the mesh silently became 146x23x15 instead of millions of
    cells. Fast, plausible, and not the board. Bounded is now the default."""
    import numpy as np

    tol = 0.01
    # 4000 lines at tol/2 pitch → a 20 mm run with no gap ever exceeding tol.
    lines = np.arange(4000) * (tol / 2.0)
    merged = merge_close_lines(lines, tol)

    # The promise made by this function's introducing commit (729325da): a line
    # moves at most the tolerance. That is what the bound restores.
    disp = np.min(np.abs(lines[:, None] - merged[None, :]), axis=1)
    assert disp.max() <= tol + 1e-12, disp.max()
    # and the run is not collapsed into a handful of lines
    assert len(merged) > 500, len(merged)
    assert merged.max() - merged.min() > 19.0    # the span survives


def test_merge_close_lines_span_bound_is_tunable():
    """The bound defaults to ``tol_mm`` (SR-794) and is tunable in both
    directions: a caller can widen it, or opt all the way back out to the old
    unbounded chain with ``inf`` — which no production path does."""
    import numpy as np

    tol = 0.01
    lines = np.arange(400) * (tol / 2.0)
    assert len(merge_close_lines(lines, tol)) > 50                    # default
    assert len(merge_close_lines(lines, tol, max_span_mm=tol)) > 50   # explicit
    assert len(merge_close_lines(lines, tol,
                                 max_span_mm=float("inf"))) == 1      # opted out
    # a wider bound merges more aggressively, but still boundedly
    wide = merge_close_lines(lines, tol, max_span_mm=10 * tol)
    assert 1 < len(wide) < len(merge_close_lines(lines, tol))
    disp = np.min(np.abs(lines[:, None] - wide[None, :]), axis=1)
    assert disp.max() <= 10 * tol + 1e-12


def test_merge_close_lines_still_collapses_a_real_sliver():
    """The bound must not weaken the original guard: two lines 1.4 um apart
    (the SR-288 via barrel/pad collision) still merge."""
    merged = merge_close_lines([0.475, 0.4764, 2.0], 0.0143)
    assert len(merged) == 2
    assert abs(merged[0] - 0.4757) < 1e-3


def test_cfl_floor_needs_the_unbounded_chain():
    """SR-794: the sliver merge and the CFL floor want opposite things, so the
    span bound must NOT be applied to the floor.

    The floor's contract is "no surviving gap is below the floor", and a
    bounded chain cannot deliver it — the cluster closes at the cap, so the
    means it emits land closer together than the floor. This is the shape
    that regressed the solar corridor grid (0.0224 mm against a 0.03 mm
    floor) when the bound was applied there.

    Do not "fix" this by bounding it. A thinning primitive satisfies both
    contracts on paper and was tried; it keeps the FIRST member of a run
    where averaging keeps its MEAN, which moved the survivor outside thin
    polygons and made openEMS drop them (the SR-288 launch-fidelity gate went
    red on `dropped_primitives`). SR-872's answer is a different primitive
    entirely — see :func:`apply_min_gap_floor` and the tests below — which
    keeps this unbounded clustering and changes only what a cluster emits."""
    import numpy as np

    floor = 0.03
    # a dense block one floor wide, plus one line just past it
    lines = np.round(np.arange(0.0, 0.0311, 0.001), 6)

    bounded = merge_close_lines(lines, floor)                    # the default
    assert float(np.diff(bounded).min()) < floor                 # not a floor

    unbounded = merge_close_lines(lines, floor, max_span_mm=float("inf"))
    assert unbounded.size == 1 or float(np.diff(unbounded).min()) >= floor


# --- SR-872: the floor pass stops trading resolution away silently -----------

_FLOOR_RUNS = {
    # name: (input lines, floor_mm)
    "one floor wide":  (np.round(np.arange(0.0, 0.0311, 0.001), 6), 0.03),
    "long dense run":  (np.round(np.arange(0.0, 2.0, 0.001), 6), 0.03),
    "two clusters":    (np.array([0.0, 0.005, 0.01, 0.20, 0.205, 0.21]), 0.03),
    "already sparse":  (np.array([0.0, 0.05, 0.1, 0.2]), 0.03),
    "exact multiple":  (np.round(np.arange(0.0, 0.0601, 0.001), 6), 0.03),
}


@pytest.mark.parametrize("name", sorted(_FLOOR_RUNS))
def test_min_gap_floor_satisfies_all_three_properties(name):
    """SR-872: the replacement has to satisfy jointly what the mean collapse
    and the rejected thinning primitive each satisfied only partly.

    1. no surviving gap below the floor (what thinning and the mean both had);
    2. displacement bounded by the FLOOR — the mean bounds it only by the
       cluster span, which on solar's ``filled_polygon`` was 12.8 mm;
    3. a survivor inside every sub-floor feature — checked here as "a cluster
       narrower than the floor still emits its mean", the exact property
       thinning broke by emitting the run's first member instead."""
    lines, floor = _FLOOR_RUNS[name]
    arr = np.unique(lines)
    out = apply_min_gap_floor(arr, floor)

    # 1. every surviving gap clears the floor (fp slack: 1e-9 of the floor)
    if out.size > 1:
        assert float(np.diff(out).min()) >= floor * (1 - 1e-9), \
            f"{name}: min gap {np.diff(out).min():.6f} < floor {floor}"

    # 2. no input line moved further than the floor
    disp = float(np.abs(arr[:, None] - out[None, :]).min(axis=1).max())
    assert disp < floor, f"{name}: displacement {disp:.6f} >= floor {floor}"

    # 3. sub-floor clusters keep the MEAN, not an endpoint
    for lo, hi in _clusters(arr, floor):
        if hi - lo < floor:
            mean = float(arr[(arr >= lo) & (arr <= hi)].mean())
            assert np.min(np.abs(out - mean)) < 1e-9, \
                f"{name}: sub-floor cluster [{lo}, {hi}] lost its mean"


def _clusters(arr, tol):
    start = 0
    for i in range(1, arr.size + 1):
        if i == arr.size or arr[i] - arr[i - 1] > tol:
            yield float(arr[start]), float(arr[i - 1])
            start = i


def test_min_gap_floor_beats_the_mean_collapse_it_replaces():
    """The point of SR-872: the old floor answered "raise the gaps" by throwing
    the run away. On a 2 mm dense run at a 0.03 mm floor the unbounded merge
    emits ONE line with 1.0 mm of displacement; this emits the whole ladder."""
    floor = 0.03
    lines = np.round(np.arange(0.0, 2.0, 0.001), 6)

    old = merge_close_lines(lines, floor, max_span_mm=float("inf"))
    new = apply_min_gap_floor(lines, floor)

    assert old.size == 1                                  # the silent collapse
    assert new.size >= 60                                 # 2.0 / 0.03 = 66 int
    old_disp = float(np.abs(lines[:, None] - old[None, :]).min(axis=1).max())
    new_disp = float(np.abs(lines[:, None] - new[None, :]).min(axis=1).max())
    assert old_disp > 0.9 and new_disp < floor, (old_disp, new_disp)
    # both extremes of the run survive — the mean keeps neither
    assert abs(new[0] - lines[0]) < 1e-12
    assert abs(new[-1] - lines[-1]) < 1e-12


def test_min_gap_floor_honours_keep_lines():
    """Keep lines are caller-forced (ports, corridor lattices) and are emitted
    verbatim; nothing the floor emits may sliver against one."""
    floor = 0.03
    lines = np.round(np.arange(0.0, 0.5, 0.002), 6)
    keep = np.array([0.1234, 0.4321])

    out = apply_min_gap_floor(lines, floor, keep=keep)

    for k in keep:
        assert np.min(np.abs(out - k)) < 1e-12, f"keep line {k} not emitted"
    others = out[np.min(np.abs(out[:, None] - keep[None, :]), axis=1) > 1e-12]
    assert float(np.min(np.abs(others[:, None] - keep[None, :]))) > floor


def test_keep_lattice_below_tol_self_merges_the_premise_of_723():
    """The keep channel shields keep lines from NON-keep merging only: the
    keep set still dedupes against itself at the tolerance (coincident forced
    sources must not sliver). A lattice pitched below the tolerance therefore
    loses lines. This locks the PREMISE of the SR-723 plan-time bound; the
    bound itself is tested on plan_region_mesh."""
    lattice = np.round(np.arange(0.0, 0.1001, 0.005), 6)   # pitch 5 µm
    out = merge_close_lines(np.array([0.5]), 0.008, keep=lattice)
    kept = out[np.min(np.abs(out[:, None] - lattice[None, :]), axis=1) < 1e-9]
    assert kept.size < lattice.size   # the lattice self-merged — not honoured


@requires_openems
def test_build_general_mesh_reports_keep_line_survival():
    """SR-723: requested-vs-surviving keep lines are in the summary, and a keep
    lattice denser than the sliver tolerance carries emits a loud
    merge_collapse_warnings entry instead of merging away silently."""
    res = lambda_resolution_mm(10e9, 4.4, n=40)

    # sane lattice (pitch far above res/20): everything survives, no warning
    sane = [1.0 + i * res for i in range(6)]
    ok = build_general_mesh(_fresh_grid(), export_to_csxcad(MICROSTRIP),
                            resolution_mm=res, air_margin_mm=5.0,
                            keep_lines={"x": sane})
    assert ok["keep_lines_requested"]["x"] == 6
    assert ok["keep_lines_surviving"]["x"] == 6
    assert not any("keep lines survived" in w
                   for w in ok["merge_collapse_warnings"])

    # lattice pitched below res/20: lines are lost, and the summary says so
    dense = [1.0 + i * (res / 30.0) for i in range(31)]
    lossy = build_general_mesh(_fresh_grid(), export_to_csxcad(MICROSTRIP),
                               resolution_mm=res, air_margin_mm=5.0,
                               keep_lines={"x": dense})
    assert lossy["keep_lines_requested"]["x"] == 31
    assert lossy["keep_lines_surviving"]["x"] < 31
    assert any("keep lines survived" in w and "SR-723" not in w
               for w in lossy["merge_collapse_warnings"])


# --- issue SR-1159: the CFL floor must not dedupe the keep set ---------------

def test_min_gap_floor_keeps_dense_keep_families_verbatim():
    """The measured SR-1159 scenario: two keep lattices at different pitches
    (0.097 + 0.1296 mm, different origins) interleave to sub-floor mutual
    gaps under a 0.0424 mm floor. The old floor-level keep self-merge kept
    6 of 46 — a silently under-resolved solve (εeff 3.92 vs the honoured
    lattice's 3.37). Keeps pass through verbatim; the floor's gap guarantee
    excludes keep-keep gaps by contract."""
    floor = 0.0424
    fam_a = np.round(np.arange(1.3056, 3.7306, 0.097), 6)
    fam_b = np.round(np.arange(1.3736, 3.65, 0.1296), 6)
    keep = np.unique(np.concatenate([fam_a, fam_b]))
    lines = np.unique(np.concatenate([keep, np.arange(0.0, 5.0, 0.3)]))

    out = apply_min_gap_floor(lines, floor, keep=keep)

    for k in keep:
        assert np.min(np.abs(out - k)) < 1e-12, f"keep line {k} lost"
    # the floor still holds for every gap NOT between two keep lines
    keepset = {round(float(k), 9) for k in keep}
    import itertools
    for a, b in itertools.pairwise(out):
        if round(float(a), 9) in keepset and round(float(b), 9) in keepset:
            continue
        assert b - a > floor - 1e-9, (a, b)


def test_merge_axis_lines_full_survival_above_the_sliver_tolerance():
    """End-to-end through the merge stage: interleaved keep families whose
    mutual pitch clears the SLIVER tolerance survive the floor 100 % — and
    a pair below it still dedupes (the SR-723 premise, unchanged)."""
    from kicad_mcp.openems.mesh import _merge_axis_lines

    merge_tol, floor = 0.014, 0.0424
    # pitches 0.10/0.15 from origins 0.03 apart: every mutual gap is 0.02 or
    # 0.03 — above the sliver tolerance, below the floor (the old floor-level
    # keep dedupe collapsed exactly this class)
    keep = sorted(set(
        list(np.round(np.arange(1.30, 3.00, 0.10), 6))
        + list(np.round(np.arange(1.33, 3.00, 0.15), 6))))
    before = np.unique(np.asarray(keep + list(np.arange(0.0, 5.0, 0.3))))
    req: dict = {}
    surv: dict = {}
    warns: list = []
    _merge_axis_lines("y", before, keep, merge_tol, floor, req, surv, warns)
    assert req["y"] == len(set(keep))
    assert surv["y"] == req["y"], (surv, warns)
    assert not any("keep lines survived" in w for w in warns)

    # a sub-tolerance keep pair still self-merges, with the loud backstop
    keep2 = [1.0, 1.0 + merge_tol / 2.0, 2.0]
    req2: dict = {}
    surv2: dict = {}
    warns2: list = []
    _merge_axis_lines("y", np.asarray([*keep2, 0.0, 5.0]), keep2,
                      merge_tol, floor, req2, surv2, warns2)
    assert surv2["y"] < req2["y"]
    assert any("keep lines survived" in w for w in warns2)
