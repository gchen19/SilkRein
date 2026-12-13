"""SR-3156 — the two-unknown inverse of an edge-coupled pair lives beside the
forward model, each mode's permittivity comes out of the solve that gives its
impedance, and BOTH modes are held to the 2-D oracle over the whole of
``LIMITS``.

SR-3037 compared the odd mode with the oracle on seven catalog pairs per layer;
SR-3119 added the even mode on the sections one filter solved. Here every
distinct catalog cross-section (each outer layer, each inner layer of the top
half) and a set of corner boards is swept over a grid of width and gap that
reaches each end of ``LIMITS`` a board can reach (``tests/_pair_sweep.py``;
the surface half runs in ``test_pair_sweep_surface_3156.py``), both modes,
impedance and effective permittivity.

**Pass rule (set before the sweep was run).** At every grid point inside
``LIMITS``, Z0e and Z0o are each within the model's ``ACCURACY_PCT`` (2.5 %
surface pair, 1.5 % inner pair) of ``tests/_fd_line_oracle.py``. A point that
is not narrows ``LIMITS`` or is named as an exception; none was (worst: surface
even 1.33 %, odd 2.33 %; inner even 0.97 %, odd 1.34 %).

The effective permittivities had no stated figure before. Theirs,
``PAIR_EPS_EFF_ACCURACY_PCT``, is what this sweep measured, rounded up: it was
set AFTER the result and is a record, not a rule the model was held to.

The oracle shares no code with the model (a volume mesh and scipy's sparse
solver against a boundary-element solve over the conductor surface).
"""
from __future__ import annotations

import math

import pytest

pytest.importorskip("scipy", reason="the oracle is a sparse finite-difference solve")

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import StackLayer, layer_geometry
from kicad_mcp.authoring import coupled_line_synthesis as cls
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests._fd_line_oracle import fd_z0
from tests._pair_sweep import boards, grid, ratios, swept

# --- the sweep -----------------------------------------------------------------

@pytest.mark.parametrize(("label", "board"), boards("stripline"),
                         ids=[b[0] for b in boards("stripline")])
def test_both_modes_of_an_inner_pair_over_limits(label, board):
    swept("stripline", lm.DIFF_STRIPLINE_MODEL, label, board)


@pytest.mark.parametrize(("kind", "limits", "not_reached"), [
    # t/h and t/w start at 0: a trace has a thickness (0.005 and 1e-4 swept)
    ("microstrip", lm.MICROSTRIP_MODEL, {("t/h", 0), ("t/w", 0)}),
    ("stripline", lm.STRIPLINE_MODEL, set())])
def test_the_sweep_reaches_the_ends_of_limits(kind, limits, not_reached):
    """Otherwise "over ``LIMITS``" would be a claim about the grid's interior."""
    seen: dict[str, list[float]] = {}
    for _, board in boards(kind):
        for width, gap in grid(kind, board):
            for name, value in ratios(kind, board, width, gap).items():
                lo, hi = seen.setdefault(name, [value, value])
                seen[name] = [min(lo, value), max(hi, value)]
    assert set(seen) == set(lm.LIMITS[limits])
    for name, ends in lm.LIMITS[limits].items():
        for i, end in enumerate(ends):
            if (name, i) in not_reached:
                assert seen[name][i] < 0.01
                continue
            # within 5 % of the end (2.5 % for a contrast, whose span is 1..1.2)
            tol = 0.005 if name == "eps_max/eps_min" else 0.05
            assert seen[name][i] == pytest.approx(end, rel=tol), (name, ends, seen[name])


def test_the_stated_accuracy_did_not_have_to_move():
    assert lm.ACCURACY_PCT[lm.DIFF_MICROSTRIP_MODEL] == 2.5
    assert lm.ACCURACY_PCT[lm.DIFF_STRIPLINE_MODEL] == 1.5
    assert set(lm.PAIR_EPS_EFF_ACCURACY_PCT) == {lm.DIFF_MICROSTRIP_MODEL,
                                                 lm.DIFF_STRIPLINE_MODEL}


# --- the move ------------------------------------------------------------------

def test_the_old_names_are_the_functions_in_line_models():
    assert cls.pair_modes is lm.microstrip_pair_modes
    assert cls.solve_pair is lm.solve_microstrip_pair
    assert cls.masked_modes is lm.microstrip_pair_masked_modes
    assert cls.model_block is lm.microstrip_pair_model_block
    assert cls.MODEL == lm.DIFF_MICROSTRIP_MODEL
    assert cls.model_block() == {
        "name": lm.DIFF_MICROSTRIP_MODEL, "basis": "bare_copper",
        "accuracy_pct": lm.ACCURACY_PCT[lm.DIFF_MICROSTRIP_MODEL],
        "valid_for": {k: list(v) for k, v in lm.LIMITS[lm.MICROSTRIP_MODEL].items()}}


def _count_dense_solves(monkeypatch) -> list[int]:
    calls = [0]
    real = lm._solve_on_one_thread

    def counted(a, b):
        calls[0] += 1
        return real(a, b)

    monkeypatch.setattr(lm, "_solve_on_one_thread", counted)
    return calls


def test_the_mode_permittivities_come_from_the_solve_that_gives_the_impedances(monkeypatch):
    """Six dense solves (single, odd, even; on the laminate and in air), where
    two calls of the public forward model took twelve."""
    args = (0.3171, 0.1493, 0.2, 0.035, 4.4)
    calls = _count_dense_solves(monkeypatch)
    lm.microstrip_pair_ratio.cache_clear()
    got = lm.microstrip_pair_modes(*args)
    assert calls[0] == 6
    z0o, z0e = lm.microstrip_pair(*args)
    assert calls[0] == 6                                # the same cached solve
    assert (got["z0o_ohm"], got["z0e_ohm"]) == (z0o, z0e)
    # what SR-3119 computed: (Z_air / Z)^2, the laminate replaced by air
    air_o, air_e = lm.microstrip_pair(*args[:4], 1.0)
    assert calls[0] == 12
    assert got["eps_eff_even"] == pytest.approx((air_e / z0e) ** 2, rel=1e-12)
    assert got["eps_eff_odd"] == pytest.approx((air_o / z0o) ** 2, rel=1e-12)
    assert 1.0 < got["eps_eff_odd"] < got["eps_eff_even"] < 4.4


def test_in_air_both_modes_have_a_permittivity_of_one():
    got = lm.microstrip_pair_modes(0.3, 0.15, 0.2, 0.035, 1.0)
    assert got["eps_eff_even"] == pytest.approx(1.0, rel=1e-12)
    assert got["eps_eff_odd"] == pytest.approx(1.0, rel=1e-12)


def test_an_inner_pairs_modes_are_the_one_solve_too(monkeypatch):
    args = (0.2, 0.15, 0.2104, 1.065, 0.0152, 4.4, 4.6)
    calls = _count_dense_solves(monkeypatch)
    lm.offset_stripline_pair.cache_clear()
    got = lm.offset_stripline_pair_modes(*args)
    assert calls[0] == 2                                # odd, even
    assert (got["z0o_ohm"], got["z0e_ohm"]) == lm.offset_stripline_pair(*args)
    assert calls[0] == 2
    assert 4.4 < got["eps_eff_even"] < 4.6 and 4.4 < got["eps_eff_odd"] < 4.6


def test_clearing_a_pair_figures_cache_clears_the_solve_behind_it(monkeypatch):
    """``test_blas_one_thread_3148`` clears these caches to re-solve under
    another thread count; a wrapper over a cached solve must not make that a
    cache hit."""
    calls = _count_dense_solves(monkeypatch)
    for cached, args in ((lm.microstrip_pair_ratio, (0.5, 0.1, 0.0764, 0.035, 3.91)),
                         (lm.offset_stripline_pair, (0.5, 0.15, 0.2, 0.2, 0.035, 4.4, 4.4))):
        cached.cache_clear()
        first = cached(*args)
        solved = calls[0]
        assert solved > 0 and cached.cache_info().misses == 1
        assert cached(*args) == first and calls[0] == solved
        assert cached.cache_info().hits == 1
        cached.cache_clear()
        assert cached(*args) == first and calls[0] == 2 * solved
        calls[0] = 0


# --- the inner-layer inverse ------------------------------------------------------

def _inner(name: str, layer: str = "In1.Cu") -> tuple[float, ...]:
    catalog = load_catalog()[name]
    stack = [StackLayer(name=ly.name, kind=ly.kind, thickness_mm=ly.thickness_mm,
                        eps_r=ly.epsilon_r) for ly in catalog.to_layers()]
    geo = layer_geometry(stack, layer)
    (h1, h2), (e1, e2) = geo["heights_mm"], geo["eps_r_sides"]
    return h1, h2, geo["copper_thickness_mm"], e1, e2


@pytest.mark.parametrize(("board", "z0e", "z0o"), [
    ("JLC04161H-7628", 58.0, 44.0), ("JLC04161H-7628", 70.6, 39.24),
    ("JLC04161H-7628", 52.0, 48.5), ("JLC04161H-1080", 58.0, 44.0),
    ("OSHPark-4L-FR408HR", 65.0, 45.0), ("centred", 70.6, 39.24)])
def test_a_solved_inner_section_reads_its_z0e_and_z0o_in_the_oracle(board, z0e, z0o):
    h1, h2, t, e1, e2 = (0.2, 0.2, 0.035, 4.4, 4.4) if board == "centred" else _inner(board)
    r = lm.solve_stripline_pair(z0e, z0o, h1, h2, t, e1, e2,
                                min_width_mm=0.09, min_gap_mm=0.09)
    assert r["status"] == "solved" and r["feasible"] is True, r
    w, s = r["width_mm"], r["gap_mm"]
    assert w >= 0.09 and s >= 0.09
    assert not lm.out_of_range("stripline", w, h1, t, e1, h2, e2, gap_mm=s)
    assert r["model"]["name"] == lm.DIFF_STRIPLINE_MODEL
    assert r["model"]["valid_for"]["h_max/h_min"] == [1.0, 20.0]
    # the model reads its own rounded dimensions back (1 um of rounding)
    assert abs(r["z0e_error_pct"]) < 0.5 and abs(r["z0o_error_pct"]) < 0.5
    odd, even = lm.offset_stripline_pair(w, s, h1, h2, t, e1, e2)
    assert (r["achieved_z0e_ohm"], r["achieved_z0o_ohm"]) == (round(even, 3), round(odd, 3))
    lo, hi = min(e1, e2), max(e1, e2)
    assert lo - 1e-6 <= r["eps_eff_odd"] <= hi + 1e-6
    assert lo - 1e-6 <= r["eps_eff_even"] <= hi + 1e-6
    # and so does the oracle
    assert fd_z0("stripline", w, h1, t, e1, h2, e2, gap=s, mode="even") == pytest.approx(
        z0e, rel=0.03)
    assert fd_z0("stripline", w, h1, t, e1, h2, e2, gap=s) == pytest.approx(z0o, rel=0.03)


def test_an_inner_section_is_refused_as_a_surface_one_is():
    thin = _inner("JLC04161H-1080")
    tight = lm.solve_stripline_pair(70.6, 39.24, *thin, min_width_mm=0.09, min_gap_mm=0.09)
    assert tight["status"] == "below_clearance_floor" and tight["feasible"] is False
    assert tight["width_mm"] is None and tight["gap_mm"] is None
    assert tight["required_gap_mm"] < 0.09 <= tight["at_gap_floor"]["gap_mm"]
    floor = tight["at_gap_floor"]
    assert floor["z0e_ohm"] < 70.6 and floor["z0o_ohm"] > 39.24     # less coupling
    assert "clearance floor" in tight["reason"]
    # the same target with the floor out of the way
    ok = lm.solve_stripline_pair(70.6, 39.24, *thin, min_width_mm=0.05, min_gap_mm=0.05)
    assert ok["status"] == "solved"
    assert (ok["width_mm"], ok["gap_mm"]) == (tight["required_width_mm"],
                                              tight["required_gap_mm"])

    narrow = lm.solve_stripline_pair(120.0, 90.0, *thin, min_width_mm=0.09, min_gap_mm=0.09)
    assert narrow["status"] == "below_width_floor" and narrow["width_mm"] is None
    assert "an estimate" in narrow["reason"]            # the need is outside LIMITS

    centred = (0.2, 0.2, 0.035, 4.4, 4.4)
    cannot = lm.solve_stripline_pair(120.0, 90.0, *centred, min_width_mm=0.09,
                                     min_gap_mm=0.09)
    assert cannot["status"] == "unreachable" and "0.2 / 0.2 mm" in cannot["reason"]
    swapped = lm.solve_stripline_pair(40.0, 60.0, *centred, min_width_mm=0.09,
                                      min_gap_mm=0.09)
    assert swapped["status"] == "unreachable" and "Z0e > Z0o" in swapped["reason"]

    lopsided = lm.solve_stripline_pair(58.0, 44.0, 0.05, 1.5, 0.0152, 4.4, 4.4,
                                       min_width_mm=0.09, min_gap_mm=0.09)
    assert lopsided["status"] == "outside_model_range"
    assert lopsided["reasons"] and "h_max/h_min" in lopsided["reasons"][0]
    assert "coupled stripline" in lopsided["reason"]
    for refused in (tight, narrow, cannot, swapped, lopsided):
        assert set(refused) >= {"z0e_ohm", "z0o_ohm", "width_floor_mm", "gap_floor_mm",
                                "model", "feasible", "status", "reason"}


def test_the_inner_inverse_is_deterministic_and_a_few_dozen_field_solves():
    board = _inner("JLC04161H-7628")
    lm.offset_stripline_pair.cache_clear()
    a = lm.solve_stripline_pair(58.0, 44.0, *board, min_width_mm=0.09, min_gap_mm=0.09)
    assert lm.offset_stripline_pair.cache_info().misses <= 40
    lm.offset_stripline_pair.cache_clear()
    b = lm.solve_stripline_pair(58.0, 44.0, *board, min_width_mm=0.09, min_gap_mm=0.09)
    assert a == b
    assert math.isfinite(a["width_mm"]) and math.isfinite(a["gap_mm"])
