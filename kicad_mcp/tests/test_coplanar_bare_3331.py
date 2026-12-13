"""SR-3331 — the bare grounded-coplanar figure is a 2-D solve, not a closed form.

Before: ``coplanar_z0`` / ``coplanar_eps_eff`` were Ghione's conductor-backed
CPW closed form with a strip-widening thickness correction, described as
exact. Against the 2-D finite-difference oracle (``tests/_fd_line_oracle.py``
with ``coplanar=``) on the nine distinct catalog outer layers it read Z0
-16..+30 % and eps_eff -70..+11 %: the correction closes a fab-floor slot
beside a wide trace, and its eps_eff term is 10-50 % low at t/s 0.2-0.4.

Now: ``coplanar_mask.coplanar_bare``, the boundary-element solve the masked
figure of SR-3304 already used, on panels of its own.

The pass rule, fixed before any result was seen: bare Z0 and bare eps_eff
within 2.5 % of the oracle at its default mesh, on the catalog outer layers
and on corner boards (``test_coplanar_bare_corners_3331.py``). Measured over
the full grids (414 catalog sections, 199 corner boards): Z0 +0.04..+1.27 %
and eps_eff -1.02..+0.92 % on the catalog, -0.27..+2.24 % and -2.19..+1.53 %
on the corners.

Cost: about 20 s on one core (about 150 oracle solves; the rest is
milliseconds).
"""
from __future__ import annotations

import math

import pytest
from silkroute.core.analysis import coplanar_mask as cm

from kicad_mcp.analysis.impedance import (
    BASIS_BARE,
    OutsideModelRange,
    _ellipk,
    analyze_impedance,
    analyze_length_match,
    coplanar_eps_eff,
    coplanar_z0,
    solve_coplanar_gap_for_z0,
    solve_coplanar_width_for_z0,
)
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests.test_coplanar_mask_3304 import (
    _LINES,
    DISTINCT,
    GAP,
    _outer,
    _write,
    coplanar_reading,
    floor_mm,
    oracle,
)
from tests.test_mask_openings_3150 import W, _net

Z_TOL = cm.BARE_ACCURACY_PCT["z0"] / 100
E_TOL = cm.BARE_ACCURACY_PCT["eps_eff"] / 100


# --- the pass rule: each catalog outer layer, bare ---------------------------------

@pytest.mark.parametrize("name", DISTINCT)
def test_the_bare_figure_reads_within_the_stated_accuracy_of_the_2d_solver(name):
    """Through the public functions: widths 0.09 mm to an RF feed, slots from
    the fab's clearance floor to 2 h."""
    geo = _outer(name)
    h, t, er = geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"]
    lo = floor_mm(name, geo)
    worst_z = worst_e = 0.0
    for w in (0.09, 0.15, 0.5, 1.2) + ((3.0,) if h > 1.0 else ()):
        for s in (lo, 0.2, max(2 * h, 0.5)):
            z, e = oracle(geo, w, s, None)
            got_z, got_e = coplanar_z0(w, s, h, t, er), coplanar_eps_eff(w, s, h, er, t)
            assert got_z == pytest.approx(z, rel=Z_TOL), (name, w, s)
            assert got_e == pytest.approx(e, rel=E_TOL), (name, w, s)
            worst_z = max(worst_z, abs(got_z / z - 1))
            worst_e = max(worst_e, abs(got_e / e - 1))
    # a regression guard set AFTER the measurement (1.27 % and 1.02 % over the
    # full catalog grid); the pass rule is the 2.5 % above
    assert worst_z < 0.015 and worst_e < 0.015, (name, worst_z, worst_e)


@pytest.mark.parametrize(("name", "w", "s", "was_z", "was_e"), [
    # the 2-layer 50 ohm feed the model exists for: the closed form read 45.23 ohm
    ("JLC-2L-1.6", 0.8, 0.15, 45.23, 2.349),
    ("JLC-2L-1.6", 1.2, 0.2, 44.66, None),
    # a 1 oz trace at the fab-floor slot: eps_eff 22 % low
    ("JLC04161H-7628", 0.15, 0.09, 52.43, 1.912),
    # the thickness correction closed the slot: eps_eff 1.03 on a 4.1 laminate
    ("JLC04161H-3313", 1.2, 0.09, 15.14, 1.031)])
def test_the_points_the_issue_named_now_read_the_solvers_figure(name, w, s, was_z, was_e):
    geo = _outer(name)
    h, t, er = geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"]
    z, e = oracle(geo, w, s, None, n=12)
    got_z, got_e = coplanar_z0(w, s, h, t, er), coplanar_eps_eff(w, s, h, er, t)
    assert got_z == pytest.approx(z, rel=0.015) and got_e == pytest.approx(e, rel=0.015)
    assert abs(was_z / z - 1) > 0.05                    # what the closed form said
    if was_e is not None:
        assert abs(was_e / e - 1) > 0.09


# --- the solve against what is known exactly ---------------------------------------

@pytest.mark.parametrize(("w", "s", "er"), [(0.5, 0.3, 4.5), (0.2, 0.2, 4.5), (0.3, 0.6, 2.2)])
def test_thin_copper_far_from_the_plane_is_the_exact_coplanar_waveguide(w, s, er):
    """With the plane 50 mm away and copper s / 400 thick the line is the
    textbook coplanar waveguide, whose conformal mapping IS exact:
    ``eps_eff = (er + 1) / 2`` and ``Z0 = 30 pi / sqrt(eps_eff) K(k') / K(k)``.
    Outside the validated range (so through the unchecked solve), and the
    remaining copper thickness is part of the difference. Tolerance fixed
    before the result: the model's stated 2.5 %. Measured: Z0 within 0.5 %,
    eps_eff 0.8-1.6 % low."""
    k = w / (w + 2 * s)
    exact_e = (er + 1) / 2
    exact_z = 30 * math.pi / math.sqrt(exact_e) * _ellipk(math.sqrt(1 - k * k)) / _ellipk(k)
    z, e = cm.coplanar_bare(w, s, 50.0, s / 400, er)
    assert z == pytest.approx(exact_z, rel=Z_TOL) and e == pytest.approx(exact_e, rel=E_TOL)


def test_the_solve_is_repeatable_and_the_laminate_drops_out_in_air():
    args = (0.15, 0.1, 0.0994, 0.035)
    first = cm.coplanar_bare(*args, 4.1)
    cm._capacitance.cache_clear()
    assert cm.coplanar_bare(*args, 4.1) == first                    # one process
    assert first[0] == pytest.approx(48.99, abs=0.05)
    assert first[1] == pytest.approx(2.630, abs=0.005)
    assert cm.coplanar_bare(*args, 1.0)[1] == 1.0                   # C / C_air, one solve
    with pytest.raises(ValueError, match="must be positive"):
        cm.coplanar_bare(0.15, 0.1, 0.0994, 0.0, 4.1)


# --- the range ---------------------------------------------------------------------

def test_what_is_outside_the_swept_range_is_refused_not_solved():
    assert set(cm.BARE_LIMITS) == set(cm.LIMITS) - {"s/mask"}
    assert cm.bare_out_of_range(0.15, 0.1, 0.0994, 0.035, 4.1) == []
    assert cm.bare_out_of_range(0.3, 30.0, 0.2, 0.035, 4.4) == [
        "s/h = 150 is outside 0.02..100", "s/w = 100 is outside 0.025..80",
        "t/s = 0.00117 is outside 0.0025..1"]
    assert cm.bare_out_of_range(0.3, 0.15, 0.2, 0.0, 4.4) == [
        "a dimension or dielectric constant is not positive"]
    # every coated section the masked solve takes is a bare section this one takes
    assert cm.out_of_range(0.3, 30.0, 0.2, 0.035, 4.4, 0.02, 3.8)[:3] == cm.bare_out_of_range(
        0.3, 30.0, 0.2, 0.035, 4.4)
    with pytest.raises(OutsideModelRange, match="s/h = 150") as exc:
        coplanar_z0(0.3, 30.0, 0.2, 0.035, 4.4)
    assert exc.value.model == cm.COPLANAR_MODEL == "grounded_coplanar_bem"
    with pytest.raises(OutsideModelRange, match="not positive"):
        coplanar_eps_eff(0.3, 0.15, 0.2, 4.4, 0.0)      # copper of no thickness
    assert cm.bare_model_block() == {
        "model": "grounded_coplanar_bem", "accuracy_pct": {"z0": 2.5, "eps_eff": 2.5},
        "valid_for": {k: list(v) for k, v in cm.BARE_LIMITS.items()}}


def test_a_target_no_width_or_slot_reaches_is_refused_not_a_bracket_end():
    """The bisection this replaces returned 0.02 or 20 mm for a target outside
    its bracket, as if that width were the answer."""
    rest = (1.53, 0.035, 4.5)
    assert cm.solve_bare_width(500.0, 0.2, *rest) is None
    assert cm.solve_bare_gap(5.0, 0.6, *rest) is None
    assert cm.solve_bare_width(50.0, 0.2, 1.53, 0.0, 4.5) is None
    with pytest.raises(OutsideModelRange, match="no trace width inside the model's range"):
        solve_coplanar_width_for_z0(500.0, 0.2, *rest)
    with pytest.raises(OutsideModelRange, match="no slot inside the model's range"):
        solve_coplanar_gap_for_z0(5.0, 0.6, *rest)
    w = cm.solve_bare_width(50.0, 0.2, *rest)
    assert w == pytest.approx(1.026, abs=0.003)          # the closed form said 0.836
    assert cm.coplanar_bare(w, 0.2, *rest)[0] == pytest.approx(50.0, rel=1e-3)


# --- masked and bare are one model -------------------------------------------------

@pytest.mark.parametrize("name", DISTINCT)
def test_a_masked_row_reads_below_its_bare_row_and_the_quotient_is_the_masks_effect(name):
    """The masked figure is the coated solve and the bare one the bare solve
    (two sets of panels), so their order is measured, not built in: on the
    catalog under each fab's mask the masked impedance is 0.6-13 % below the
    bare one and the masked permittivity above it, and masked / bare is the
    oracle's own mask effect to 0.7 % (Z0) and 1.2 % (eps_eff) — 1.5 % here.
    Before SR-3331 the bare row was the closed form, and a masked row could read
    above it."""
    geo = _outer(name)
    mask = load_catalog()[name].mask()
    h = geo["height_mm"]
    for w in (0.09, 0.5, 1.2):
        for s in (floor_mm(name, geo), 0.2, max(2 * h, 0.5)):
            r = coplanar_reading(geo, w, s)
            assert r["z0_masked_ohm"] < r["z0_ohm"], (name, w, s)
            assert r["eps_eff_masked"] > r["eps_eff"], (name, w, s)
            (zm, em), (zb, eb) = oracle(geo, w, s, mask), oracle(geo, w, s, None)
            assert r["z0_masked_ohm"] / r["z0_ohm"] == pytest.approx(zm / zb, rel=0.015)
            assert r["eps_eff_masked"] / r["eps_eff"] == pytest.approx(em / eb, rel=0.015)


# --- the readers -------------------------------------------------------------------

def test_analyze_impedance_reads_a_bare_coplanar_net_from_the_solve(tmp_path):
    pcb = _write(tmp_path, "nomask", _LINES, mask="")
    plain = analyze_impedance(pcb, tolerance_pct=0.5)
    rep = analyze_impedance(pcb, tolerance_pct=0.5, coplanar_gaps={"SIG": GAP})
    row = _net(rep)
    z, e = cm.coplanar_bare(W, GAP, 0.2, 0.035, 4.4)
    assert row["kind"] == "coplanar" and row["status"] == "ok"
    assert row["z0_ohm"] == round(z, 2) and row["eps_eff"] == round(e, 3)
    assert row["impedance_basis"] == row["delay_basis"] == BASIS_BARE
    oz, oe = oracle({"height_mm": 0.2, "copper_thickness_mm": 0.035, "eps_r": 4.4}, W, GAP, None)
    assert z == pytest.approx(oz, rel=Z_TOL) and e == pytest.approx(oe, rel=E_TOL)
    # the report names the model, its accuracy and its range — only when a net reads it
    assert rep["coplanar_model"] == cm.bare_model_block()
    assert "coplanar_model" not in plain
    sw = row["suggested_width_mm"]
    assert cm.coplanar_bare(sw, GAP, 0.2, 0.035, 4.4)[0] == pytest.approx(50.0, rel=5e-3)


def test_a_coplanar_net_outside_the_solves_range_is_a_refusal_on_every_reader(tmp_path):
    """A 30 mm slot on 0.2 mm of laminate is a microstrip; the closed form gave
    it a figure (one that does not tend to the microstrip's)."""
    for name, mask in (("far", ""), ("far_masked", None)):
        pcb = _write(tmp_path, name, _LINES, **({} if mask is None else {"mask": mask}))
        rep = analyze_impedance(pcb, coplanar_gaps={"SIG": 30.0})
        row = _net(rep)
        assert row["kind"] == "coplanar" and row["z0_ohm"] is None
        assert row["status"] == "outside_model_range" and "s/h = 150" in row["reason"]
        assert row["deviation_pct"] is None and not row["within_tolerance"]
        assert row["suggested_width_mm"] is None and "z0_masked_ohm" not in row
        assert rep["outside_model_range"] == ["SIG"] and not rep["all_within_tolerance"]
        assert any("coplanar on F.Cu" in w and "grounded_coplanar_bem" in w
                   for w in rep["warnings"])
        assert row["delay_ps"] > 0 and row["delay_basis"] == BASIS_BARE
        legs = analyze_length_match(pcb, {"g": ["SIG", "REF"]},
                                    coplanar_gaps={"SIG": 30.0})["groups"][0]["legs"]
        assert legs[0]["delay_ps"] == row["delay_ps"]       # a delay is still reportable
