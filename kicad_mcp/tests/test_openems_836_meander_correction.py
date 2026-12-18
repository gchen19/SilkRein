"""Issue SR-836 — the meander-aware frequency correction, without the solver.

The correction is arithmetic plus a search policy, and both deserve a
deterministic oracle: an FDTD solve on this rig costs ~15 minutes, so anything
that can be falsified in milliseconds must be.

Three groups:

* the **effective-length model** and its boundary conditions,
* the **step policy** — law, secant, bracket — against planted antennas whose
  answer is known in closed form,
* the **resonance detector**, because SR-744's law was fitted to detector
  artefacts and this is the guard that stops that recurring.
"""
from __future__ import annotations

import math
from itertools import pairwise

import numpy as np
import pytest

from kicad_mcp.openems.farfield import _port_resonance
from kicad_mcp.openems.ifa import (
    _MIN_USABLE_EXPONENT,
    _arm_connectivity,
    _arm_step,
    _feed_width_mm,
    _ifa_layout,
    _meander_hidden_mm,
    _scaling_law,
    _usable_points,
    ifa_dimensions_mm,
    meander_arm_mm,
    meander_effective_arm_mm,
)
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import require_openems_solver_run
from tests.util.rebind import rebind_everywhere

HEIGHT = 5.0


def _layout(arm_mm, *, n_limbs=8, amplitude_mm=4.0, feed_frac=0.25,
            f0_hz=1.0e9, trace_width_mm=0.6):
    """A layout at a chosen arm, folded or (``amplitude_mm=0``) straight."""
    d = ifa_dimensions_mm(f0_hz, 4.4, 0.8, height_mm=HEIGHT,
                          trace_width_mm=trace_width_mm, feed_frac=feed_frac)
    d = {**d, "arm_mm": arm_mm, "feed_offset_mm": feed_frac * arm_mm,
         "total_length_mm": arm_mm + HEIGHT}
    fold = (meander_arm_mm(arm_mm, trace_width_mm, n_limbs=n_limbs,
                           amplitude_mm=amplitude_mm)
            if amplitude_mm > 0 else None)
    # A 200 mm edge: these tests sweep the arm to 170 mm to grade the tap's
    # reach, and since SR-2194 the layout refuses an arm the edge cannot carry
    # instead of growing the board under it.
    return _ifa_layout(d, gnd_len_mm=60.0, gnd_width_mm=200.0,
                       feed_width_mm=_feed_width_mm(50.0, 0.8, 4.4),
                       edge_gap_mm=1.0, meander=fold)


# --- the effective-length model --------------------------------------------

def test_eta_one_recovers_the_unfolded_arm_exactly():
    """The boundary condition that makes this a *generalisation* rather than a
    replacement: with full limb participation the fold is electrically
    invisible and the model must return the arm it was given, to the bit."""
    for arm, n, amp in ((100.0, 8, 4.0), (62.36, 12, 2.0), (85.0, 4, 8.0)):
        assert meander_effective_arm_mm(
            arm, n_limbs=n, amplitude_mm=amp, eta=1.0) == pytest.approx(arm)


def test_eta_zero_leaves_only_the_span():
    """The opposite limit: limbs contribute nothing, so what resonates is the
    horizontal span — which is exactly ``meander_arm_mm``'s ``span_mm``."""
    assert meander_effective_arm_mm(
        100.0, n_limbs=8, amplitude_mm=4.0, eta=0.0) == pytest.approx(68.0)


def test_the_hidden_length_is_independent_of_the_arm():
    """**The structural fact the whole correction rests on.** ``n_limbs`` and
    ``amplitude`` are the fold's parameters, so growing the arm grows the span
    and never the limbs — the discounted copper is a CONSTANT offset, which is
    why the meander step is the quarter-wave step on a shifted length and needs
    no iterative inversion."""
    m = {"n_limbs": 8, "amplitude_mm": 4.0}
    hidden = _meander_hidden_mm(m, eta=0.25)
    assert hidden == pytest.approx(0.75 * 32.0)
    for arm in (70.0, 100.0, 160.0):
        assert (arm - meander_effective_arm_mm(
            arm, n_limbs=8, amplitude_mm=4.0, eta=0.25)) == pytest.approx(hidden)


def test_a_straight_arm_hides_nothing():
    """No fold, no offset — the arithmetic guarantee that SR-583 slice B's tuning
    sequence is untouched."""
    assert _meander_hidden_mm(None) == 0.0
    assert _meander_hidden_mm({}) == 0.0


def test_a_fold_that_eats_the_whole_arm_is_refused():
    with pytest.raises(ValueError, match="no span left"):
        meander_effective_arm_mm(20.0, n_limbs=8, amplitude_mm=4.0)


# --- the step policy --------------------------------------------------------

def _row(arm, f_hz, src="s11_minimum"):
    return {"arm_mm": arm, "f_res_hz": f_hz, "f_res_from": src,
            "resonance_in_window": True}


def _planted(c_mm_hz, hidden_mm, m=1.0):
    """An antenna obeying ``f = C / (L − hidden + H)^m``, in closed form."""
    def f_of(arm):
        return c_mm_hz / (arm - hidden_mm + HEIGHT) ** m
    return f_of


def test_straight_arm_step_is_the_quarter_wave_step_it_replaces():
    """**The non-regression.** With one measured point and no fold, the step
    must reproduce ``L_next = (L+H)·f_meas/f0 − H`` exactly — same expression,
    same float, so slice B's converge-in-2 sequence cannot drift."""
    f0, arm, f_meas = 2.45e9, 18.87, 2.95e9
    got = _arm_step([_row(arm, f_meas)], f0_hz=f0, height_mm=HEIGHT)
    assert got["arm_mm"] == pytest.approx((arm + HEIGHT) * f_meas / f0 - HEIGHT)
    assert got["hidden_mm"] == 0.0
    assert got["m"] == 1.0
    assert got["how"] == "quarter-wave law"


def test_one_meander_step_lands_on_f0_when_the_model_is_right():
    """The model's own claim, stated so it can fail: if the antenna really
    resonates on ``L_eff + H``, one step from ANY start is exact."""
    hidden, f0 = 24.0, 868e6
    f_of = _planted(c_mm_hz=6.7e10, hidden_mm=hidden)
    meander = {"n_limbs": 8, "amplitude_mm": 4.0}
    eta = 1.0 - hidden / 32.0
    for start in (70.0, 100.0, 150.0):
        step = _arm_step([_row(start, f_of(start))], f0_hz=f0,
                         height_mm=HEIGHT, meander=meander, eta=eta)
        assert f_of(step["arm_mm"]) == pytest.approx(f0, rel=1e-9)


def test_the_unfolded_law_does_NOT_land_it_and_that_is_744s_bug():
    """The control for the test above, and the issue in one assertion: step the
    SAME antenna on the unfolded arm and it misses — which is why SR-744's tuner
    walked the arm 2.6x without arriving."""
    hidden, f0 = 24.0, 868e6
    f_of = _planted(c_mm_hz=6.7e10, hidden_mm=hidden)
    meander = {"n_limbs": 8, "amplitude_mm": 4.0}
    eta = 1.0 - hidden / 32.0

    naive = _arm_step([_row(100.0, f_of(100.0))], f0_hz=f0, height_mm=HEIGHT)
    aware = _arm_step([_row(100.0, f_of(100.0))], f0_hz=f0, height_mm=HEIGHT,
                      meander=meander, eta=eta)
    naive_miss = abs(f_of(naive["arm_mm"]) / f0 - 1.0)
    aware_miss = abs(f_of(aware["arm_mm"]) / f0 - 1.0)
    assert naive_miss > 0.01, (
        "the unfolded step must MISS a folded antenna — if it lands, this "
        "test is not exercising the fold at all")
    assert aware_miss < 1e-9, "the meander-aware step must land"
    # And it does not merely miss, it under-corrects: it asks for too little
    # arm, so the next step asks again — which is the runaway SR-744 measured.
    assert naive["arm_mm"] < aware["arm_mm"]


def test_the_secant_measures_a_planted_exponent_and_rescues_a_wrong_eta():
    """**Why a wrong fit is survivable.** Plant an antenna whose frequency goes
    as ``T^-1.6``, step it with the default ``eta`` (i.e. the wrong offset),
    and the second step must MEASURE the exponent rather than assume 1.0 — the
    self-correction that keeps the tuner from inheriting the fit's errors."""
    f0 = 868e6
    # Plant the law so its answer sits ~115 mm — within one capped step of the
    # last measured arm, so this test exercises the EXPONENT and not the cap.
    f_of = _planted(c_mm_hz=f0 * 120.0 ** 1.6, hidden_mm=0.0, m=1.6)
    hist = [_row(90.0, f_of(90.0)), _row(110.0, f_of(110.0))]
    step = _arm_step(hist, f0_hz=f0, height_mm=HEIGHT)
    assert step["m"] == pytest.approx(1.6, rel=1e-6)
    assert "exponent fitted over" in step["how"]
    assert step["step_capped"] is False, "this fixture must not hit the cap"
    # And with the true exponent in hand the step is exact.
    assert f_of(step["arm_mm"]) == pytest.approx(f0, rel=1e-9)


def test_744s_own_dead_axis_points_are_refused_not_extrapolated():
    """**SR-744's pathology, on SR-744's own numbers.** Its two middle iterates
    moved the arm 35 % and the resonance 0.2 %. A raw secant divides by ~0 and
    asks for a kilometre of copper; clamping the exponent merely makes the
    runaway finite. The right answer is to refuse — there is no bracket, and
    every further step is extrapolation on a falsified law.

    (Those two points are now known to have been measured on a DISCONNECTED
    feed — see SR-991 — which is precisely why a tuner must not step on them.)"""
    f0 = 868e6
    hist = [_row(90.0, 1.1632e9), _row(121.0, 1.1605e9)]   # SR-744's own points
    step = _arm_step(hist, f0_hz=f0, height_mm=HEIGHT)
    assert step["arm_mm"] is None
    assert step["law_inverted"] is True
    assert step["m"] < _MIN_USABLE_EXPONENT


def test_the_bracket_catches_a_step_that_would_leave_it():
    """The assumption-free guarantee (SR-836 candidate *c*). Two points straddle
    f0, so the answer is between them; a law that says otherwise is overruled
    and the interval is bisected."""
    f0 = 868e6
    # 80 mm resonates high, 120 mm resonates low => answer is in (80, 120).
    hist = [_row(80.0, 1.05e9), _row(120.0, 0.70e9)]
    step = _arm_step(hist, f0_hz=f0, height_mm=HEIGHT)
    assert step["bracket"] == [80.0, 120.0]
    assert 80.0 < step["arm_mm"] < 120.0
    # Now a NON-MONOTONE history, which is not hypothetical: SR-836's series C
    # measured f_res rising then falling as the fold was subdivided. A shorter
    # arm resonating HIGHER than a longer one makes the fitted law point past
    # the bracket, and the bracket must overrule it.
    hist2 = [_row(80.0, 1.05e9), _row(120.0, 0.70e9), _row(100.0, 1.10e9)]
    step2 = _arm_step(hist2, f0_hz=f0, height_mm=HEIGHT)
    assert step2["bracket"] == [100.0, 120.0]
    assert step2["bisected"] is True, step2["how"]
    assert step2["arm_mm"] == pytest.approx(110.0)
    assert "bracket" in step2["how"]


def test_an_inverted_arm_axis_is_refused_rather_than_extrapolated():
    """**The runaway, from the real acceptance run.** These are the measured
    points of SR-836's coarse (out-of-envelope) case: every one sits ABOVE f0 and
    the resonance *rises* as the arm grows, so no bracket can form and the
    fitted exponent goes negative. Clamping that into the exponent bounds is
    what turned "the arm is not working" into 74 -> 163 -> 634 mm — SR-744's
    runaway, reproduced by the corrector meant to prevent it."""
    f0 = 868e6
    measured = [(62.360, 1076.32e6), (74.287, 1084.86e6),
                (163.030, 1237.77e6)]
    hist = [_row(a, f) for a, f in measured]
    step = _arm_step(hist, f0_hz=f0, height_mm=HEIGHT,
                     meander={"n_limbs": 4, "amplitude_mm": 8.0})
    assert step["arm_mm"] is None, (
        f"must refuse, got a step to {step['arm_mm']} mm")
    assert step["law_inverted"] is True
    assert step["m"] < 0.0, "the measured exponent really is negative here"
    assert "did NOT fall as the arm grew" in step["detail"]
    assert "tap" in step["detail"], "the diagnosis must point somewhere useful"


def test_no_single_step_may_more_than_half_again_the_arm():
    """Even a well-behaved law is not trusted over a 2x extrapolation. The cap
    is what bounds the damage when the fit is wrong in a direction the bracket
    cannot yet see."""
    f0 = 868e6
    # One point, wildly off f0 -> the raw law wants an enormous arm.
    step = _arm_step([_row(60.0, 3.0e9)], f0_hz=f0, height_mm=HEIGHT)
    assert step["step_capped"] is True
    assert step["arm_mm"] == pytest.approx(60.0 * 1.5)
    assert "step capped" in step["how"]
    # ...and shrinking is capped just as hard.
    shrink = _arm_step([_row(60.0, 0.2e9)], f0_hz=f0, height_mm=HEIGHT)
    assert shrink["step_capped"] is True
    assert shrink["arm_mm"] == pytest.approx(30.0)


def test_points_from_a_band_edge_or_an_anti_resonance_are_not_stepped_on():
    """The guard that stops SR-744 recurring. An ``argmin |S11|`` pinned to a
    window edge is a property of the window; an anti-resonance is a different
    mode. Neither is evidence about the arm."""
    hist = [
        _row(62.36, 1.2152e9, src="argmin_s11_fallback"),
        _row(89.30, 1.1632e9, src="im_z_anti_crossing"),
        _row(121.37, 0.65e9, src="im_z_series_crossing"),
    ]
    usable = _usable_points(hist, 0.0, HEIGHT)
    assert [round(a, 2) for _t, _f, a in usable] == [121.37]
    # With only one usable point the step falls back to the law, not to a
    # secant through an artefact.
    step = _arm_step(hist, f0_hz=868e6, height_mm=HEIGHT)
    assert step["m"] == 1.0

    none_usable = _arm_step(hist[:2], f0_hz=868e6, height_mm=HEIGHT)
    assert none_usable["arm_mm"] is None
    assert "anti-resonance" in none_usable["detail"]


# --- the law grade ----------------------------------------------------------

def test_scaling_law_reads_flat_on_L_eff_and_drifting_on_the_unfolded_arm():
    """**SR-744's 58.2 %, reproduced and then explained, in one test.** The same
    four solves graded two ways: against the unfolded arm the product runs
    away; against the effective length it is constant. That difference IS the
    correction."""
    hidden = 24.0
    f_of = _planted(c_mm_hz=6.7e10, hidden_mm=hidden)
    meander = {"n_limbs": 8, "amplitude_mm": 4.0}
    eta = 1.0 - hidden / 32.0
    hist = [_row(a, f_of(a)) for a in (70.0, 100.0, 130.0, 160.0)]

    good = _scaling_law(hist, HEIGHT, meander, eta=eta)
    assert good["ok"] is True
    assert good["product_spread_pct"] == pytest.approx(0.0, abs=1e-6)
    assert good["meander_hidden_mm"] == pytest.approx(hidden)

    naive = _scaling_law(hist, HEIGHT)          # graded on the unfolded arm
    assert naive["ok"] is False
    assert naive["product_spread_pct"] > 20.0


def test_scaling_law_reports_what_it_threw_away():
    """A grade computed over two points when four were offered must say so —
    silently averaging artefacts is how a green law hides a broken detector."""
    hist = [_row(70.0, 1.2e9, src="argmin_s11_fallback"),
            _row(100.0, 0.9e9), _row(130.0, 0.72e9)]
    law = _scaling_law(hist, HEIGHT)
    assert law["n_points"] == 2
    assert law["dropped_points"] == 1
    assert "dropped as artefacts" in law["detail"]


def test_the_step_will_not_walk_the_arm_below_a_buildable_fold():
    """The tuner *walks the arm*, and a fold that is fine at 100 mm is
    unbuildable at 70 mm — ``pitch = span/n`` shrinks with the arm until the
    limb-to-limb gap hits the 0.3 mm fab floor. Refusing is right; discovering
    it as an exception three solves into a tune is not."""
    from kicad_mcp.openems.ifa import _min_buildable_arm_mm, meander_arm_mm

    meander = {"n_limbs": 8, "amplitude_mm": 4.0}
    floor = _min_buildable_arm_mm(meander, 0.6)
    # The floor is exactly where meander_arm_mm stops refusing.
    meander_arm_mm(floor + 1e-6, 0.6, n_limbs=8, amplitude_mm=4.0)
    with pytest.raises(ValueError, match="limb-to-limb gap"):
        meander_arm_mm(floor - 0.05, 0.6, n_limbs=8, amplitude_mm=4.0)

    # A measurement demanding a much shorter arm gets clamped, and says so.
    # Start just above the floor so even the CAPPED step lands under it.
    step = _arm_step([_row(45.0, 300e6)], f0_hz=2.0e9, height_mm=HEIGHT,
                     meander=meander, min_arm_mm=floor)
    assert step["clamped_short"] is True
    assert step["arm_mm"] == pytest.approx(floor)
    assert "shortest buildable arm" in step["how"]
    # And a straight arm has no such floor.
    assert _min_buildable_arm_mm(None, 0.6) == 0.0


# --- the feed tap has to land on copper (SR-991) ------------------------------

def test_the_feed_tap_reaches_the_arm_at_every_arm_length():
    """**The regression that unblocked SR-836.** Before the snap, the default
    ``feed_frac=0.25`` tap missed a folded arm on 66 % of arm lengths, leaving
    the port coupled to a floating radiator through stray capacitance — with
    every other control still green. Sweeping the same range must now connect
    everywhere."""
    tested = 0
    for i in range(0, 1101, 7):
        arm = 60.0 + i * 0.1
        con = _arm_connectivity(_layout(arm))
        tested += 1
        assert con["feed"], f"feed tap missed the arm at arm_mm={arm}"
        assert con["short"], f"short missed the arm at arm_mm={arm}"
    assert tested > 100


def test_the_straight_arm_tap_is_not_moved_at_all():
    """The snap must be inert without a fold — on a straight arm the requested
    arc IS the x offset, so slice B's geometry cannot shift by a nanometre."""
    for arm in (18.87, 22.71, 71.15):
        lay = _layout(arm, amplitude_mm=0.0)
        assert lay["feed_tap_moved_mm"] == 0.0
        assert lay["feed_arc_mm"] == pytest.approx(0.25 * arm)
        assert lay["x_feed_mm"] == pytest.approx(lay["x_short_mm"] + 0.25 * arm)


def test_a_tap_that_had_to_walk_reports_how_far():
    """A coarse fold has few reachable points, so the tap can land a long way
    from where it was asked for. That is allowed — silently pretending it did
    not happen is not, because ``sin^2(beta.l)`` is evaluated at the arc the
    tap ACTUALLY got."""
    lay = _layout(100.0, n_limbs=4, amplitude_mm=8.0)
    assert _arm_connectivity(lay)["feed"] is True
    assert lay["feed_arc_requested_mm"] == pytest.approx(25.0)
    assert abs(lay["feed_tap_moved_mm"]) > 5.0
    assert lay["feed_arc_mm"] == pytest.approx(
        lay["feed_arc_requested_mm"] + lay["feed_tap_moved_mm"])


def test_the_snap_only_offers_arcs_the_tap_can_actually_rise_to():
    """The tap comes up from the ground edge, so it may only attach to copper
    on the arm's baseline. Attaching to an upper run would cross the lower runs
    and short the fold into a loop, which is a different circuit entirely."""
    fold = meander_arm_mm(100.0, 0.6, n_limbs=8, amplitude_mm=4.0)
    lay = _layout(100.0)
    y_arm = lay["y_arm_mm"]
    # Whatever arc is requested, the landing point sits on baseline copper.
    for want in (0.0, 5.0, 12.0, 25.0, 40.0, 60.0, 99.0):
        snap = fold["snap_tap"](want)
        x = lay["x_short_mm"] + snap["dx_mm"]
        on_baseline = any(
            x1 - 1e-9 <= x <= x2 + 1e-9 and y1 - 1e-9 <= y_arm <= y2 + 1e-9
            for x1, y1, x2, y2 in lay["arm_rects"])
        assert on_baseline, f"arc {want} snapped to {x}, which is not on copper"


def test_the_emitted_board_carries_the_arm_that_was_simulated(tmp_path):
    """``_ifa_layout`` is shared by the solver and the emitter so the board
    that gets fabricated is the one that was verified. The tap snap moves
    copper, so that contract has to be re-checked: every arm rectangle, and the
    snapped tap, must appear in the file."""
    from kicad_mcp.openems.ifa import emit_ifa_board

    lay = _layout(100.0)
    dims = {"arm_mm": 100.0, "height_mm": HEIGHT, "trace_width_mm": 0.6}
    res = {"layout": lay, "dims": dims,
           "setup": {"h_mm": 0.8, "eps_r": 4.4}}
    out = tmp_path / "meander.kicad_pcb"
    emit_ifa_board(res, out)
    text = out.read_text()

    # Every arm rectangle reached the file...
    assert len(lay["arm_rects"]) > 1, "this fixture must actually be folded"
    for x1, y1, x2, y2 in lay["arm_rects"]:
        assert f"(xy {x1} {y1})" in text, f"arm rect {x1},{y1} missing"
        assert f"(xy {x2} {y2})" in text
    # ...and so did the tap, at the snapped x rather than the requested one.
    assert f"(xy {lay['feed_tap'][0]} " in text
    assert lay["x_feed_mm"] != pytest.approx(
        lay["x_short_mm"] + lay["feed_arc_requested_mm"]), (
        "this fold should have moved the tap's x off the naive arc position")


def test_a_tap_snapped_onto_a_limb_lands_on_its_CENTRE_not_its_edge():
    """**Sliver regression.** A limb is a *point* tap, so the snap must return
    the limb's centreline. Returning its edge still overlapped the limb — so
    connectivity passed — but only by half a trace width, and it left the tap's
    edge 0.3 mm from the limb's: above ``merge_close_lines``' tolerance and
    below the fine pitch. MEASURED: that one sliver graded the x axis from 192
    to **1074 lines**, a 6.5 M-cell mesh and a 4x slower solve (SR-288's class,
    reached by a new road).

    The assertion is on the mesh's own terms: every pair of forced x lines must
    stay clear of the merge tolerance, i.e. no near-coincident edges.
    """
    from kicad_mcp.openems.mesh import merge_close_lines

    for n, amp in ((4, 8.0), (8, 4.0), (12, 8.0 / 3.0)):
        for arm in (62.36, 86.0, 100.0):
            lay = _layout(arm, n_limbs=n, amplitude_mm=amp)
            xs = set()
            for x1, _y1, x2, _y2 in lay["arm_rects"]:
                xs.update((x1, x2))
            for key in ("short", "feed_ms", "feed_tap", "ground", "short_via"):
                xs.update((lay[key][0], lay[key][2]))
            lines = sorted(xs)
            gaps = [b - a for a, b in pairwise(lines) if b - a > 1e-9]
            # Nothing may sit in the danger band: too far apart to be merged
            # away, too close together to mesh without a graded chain.
            assert min(gaps) > 0.3, (
                f"n={n} amp={amp} arm={arm}: forced x lines {min(gaps):.4f} mm "
                f"apart — that is a sliver")
            # And merging must be a no-op, i.e. nothing was near-coincident.
            assert len(merge_close_lines(lines, 0.6 / 20.0)) == len(lines)


def test_the_control_check_fails_loudly_on_a_disconnected_radiator():
    """The guard itself must be falsifiable: hand it a layout whose arm has
    been moved out of reach and it has to fail, or it is decoration."""
    from kicad_mcp.openems.ifa import _ifa_control_checks

    lay = _layout(100.0)
    floating = {**lay, "arm_rects": [(x1, y1 + 50.0, x2, y2 + 50.0)
                                     for x1, y1, x2, y2 in lay["arm_rects"]]}
    con = _arm_connectivity(floating)
    assert con["feed"] is False

    checks = _ifa_control_checks(
        {"arm_mm": 100.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0},
        {"s11_at_f0_db": -20.0},
        {"directivity_dbi": 2.0, "radiation_efficiency": 0.9},
        connectivity=con)
    named = {c["name"]: c for c in checks}
    assert named["feed_and_short_touch_the_radiator"]["pass"] is False
    assert "disconnected radiator" in named[
        "feed_and_short_touch_the_radiator"]["detail"]
    # ...and passes on the untouched layout, so it discriminates.
    ok = _ifa_control_checks(
        {"arm_mm": 100.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0},
        {"s11_at_f0_db": -20.0},
        {"directivity_dbi": 2.0, "radiation_efficiency": 0.9},
        connectivity=_arm_connectivity(lay))
    assert {c["name"]: c["pass"] for c in ok}[
        "feed_and_short_touch_the_radiator"] is True


def test_the_synthesis_bracket_is_widened_by_the_copper_the_fold_hides():
    """``ifa_dimensions_mm``'s bracket is a bracket on the EFFECTIVE length —
    for a straight arm that is the arm, but a folded arm needs extra unfolded
    copper to reach the same effective length. Comparing a meander's unfolded
    arm against the straight bracket fails a correctly-tuned antenna.

    These are the real numbers from SR-836's 868 MHz acceptance run: it converged
    at 86.06 mm against a straight-arm bracket of [47.55, 81.35]."""
    from kicad_mcp.openems.ifa import _ifa_control_checks

    dims = {"arm_mm": 86.0557, "arm_min_mm": 47.55, "arm_max_mm": 81.35}
    res = {"s11_at_f0_db": -1.54}
    met = {"directivity_dbi": 2.0, "radiation_efficiency": 0.9}

    def check(meander):
        return {c["name"]: c for c in _ifa_control_checks(
            dims, res, met, meander=meander)}["arm_within_synthesis_bracket"]

    assert check(None)["pass"] is False, (
        "the straight-arm bracket must still reject this arm — otherwise the "
        "test is not showing that the fold is what makes it legal")
    folded = check({"n_limbs": 8, "amplitude_mm": 4.0})
    assert folded["pass"] is True
    assert "limb copper this fold hides" in folded["detail"]
    # And the widening is exactly the hidden length, not a fudge factor.
    assert f"{47.55 + _meander_hidden_mm({'n_limbs': 8, 'amplitude_mm': 4.0}):.2f}" \
        in folded["detail"]


# --- the resonance detector -------------------------------------------------

class _FakePort:
    """A port whose ``Z(f)`` is whatever the test plants.

    ``_port_resonance`` only ever reads ``uf_ref/uf_inc`` (for |S11|) and
    ``uf_tot/if_tot`` (for Z), so a handful of arrays is a complete stand-in
    for a recorded FDTD port — and lets the detector's decision rules be
    falsified without a solver.
    """

    def __init__(self, z_of_f):
        self._z_of_f = z_of_f

    def CalcPort(self, path, band, ref_impedance=50.0):
        z = np.array([self._z_of_f(f) for f in band], dtype=complex)
        s11 = (z - ref_impedance) / (z + ref_impedance)
        self.uf_tot = z
        self.if_tot = np.ones_like(z)
        self.uf_inc = np.ones_like(z)
        self.uf_ref = s11
        self.if_inc = np.ones_like(z) / ref_impedance


def _series(f_res, r, q=12.0):
    """Series RLC: Im(Z) RISES through zero, Re(Z) is small there."""
    def z(f):
        return complex(r, r * q * (f / f_res - f_res / f))
    return z


def _anti(f_res, r, q=12.0):
    """Parallel RLC: Im(Z) FALLS through zero, Re(Z) is large there."""
    def z(f):
        y = complex(1.0 / r, (f / f_res - f_res / f) * q / r)
        return 1.0 / y
    return z


def test_the_detector_prefers_the_series_crossing_over_a_nearer_anti_one():
    """**SR-744's 290 ohm crossing, as a unit test.** Both modes are in the
    window and the anti-resonance is NEARER f0, so a nearest-crossing rule
    picks it. The antenna resonates on the series mode."""
    f0 = 868e6

    def z(f):
        return _series(1.05e9, 4.0)(f) + _anti(760e6, 900.0)(f)

    res, _s11, _p = _port_resonance(_FakePort(z), "/x", f0, span=0.45,
                                    n_freq=601)
    by_kind = {c["kind"]: c for c in res["crossings"]}
    assert set(by_kind) == {"series", "anti"}, res["crossings"]
    series, anti = by_kind["series"], by_kind["anti"]

    # The trap, made explicit: the WRONG mode is the nearer one.
    assert abs(anti["f_hz"] - f0) < abs(series["f_hz"] - f0), (
        "this test only bites while the anti-resonance is nearer f0")
    assert anti["r_ohm"] > 100.0, "an anti-resonance carries a large R"
    assert series["r_ohm"] < 100.0

    assert res["f_res_from"] == "im_z_series_crossing"
    assert res["f_res_hz"] == pytest.approx(series["f_hz"])


def _patch_like(f0):
    """**SR-1046's crossing list, as a unit test.** A probe-fed patch at f0:
    the radiating TM010 mode is the ANTI-crossing (Im(Z) falling, ~160 Ω at
    the probe) 2.5 % below f0, and a ~1 Ω series crossing sits 13 % above it.
    Measured on the patch control: ``{2.3387 GHz, 161.7 Ω, anti}`` and
    ``{2.7145 GHz, 0.93 Ω, series}`` against f0 = 2.4 GHz.

    Modelled as the cavity's parallel RLC seen THROUGH the probe's own
    inductance — which is where a probe-fed patch's upper series crossing
    physically comes from: above the TM010 mode the cavity is capacitive and
    the probe reactance cancels it at a point where the cavity's R has
    collapsed. (Summing two independent RLCs instead plants a third crossing
    below the band.)"""
    cavity = _anti(f0 * 0.9745, 180.0, q=40.0)   # a thin-substrate patch Q
    f_series = f0 * 1.131
    x_probe = -cavity(f_series).imag          # jωL that nulls the cavity there

    def z(f):
        return cavity(f) + 1j * x_probe * (f / f_series)
    return z


def test_a_patch_declares_the_anti_mode_and_the_detector_honours_it():
    """**SR-1046.** The series preference SR-836 earned on the IFA is inverted on
    an edge-fed patch, which radiates on the parallel mode. The caller knows
    which antenna it built; ``mode`` is how it says so."""
    f0 = 2.4e9
    kw = {"span": 0.4, "n_freq": 161}

    # The trap, made explicit: under the IFA's rule the patch reads +13 %.
    res, _s11, _p = _port_resonance(_FakePort(_patch_like(f0)), "/x", f0, **kw)
    by_kind = {c["kind"]: c for c in res["crossings"]}
    assert set(by_kind) == {"series", "anti"}, res["crossings"]
    assert res["s11_min_db"] > -6.0, (
        "this test only bites while the 180 Ω anti-resonance is not a real "
        "50 Ω dip — otherwise s11_minimum would fire first")
    assert res["mode"] == "series"
    assert res["f_res_from"] == "im_z_series_crossing"
    assert res["detuning_pct"] > 10.0, res

    # Declared as what it is, the same sweep reports the radiating mode.
    res, _s11, _p = _port_resonance(_FakePort(_patch_like(f0)), "/x", f0,
                                    mode="anti", **kw)
    assert res["mode"] == "anti"
    assert res["f_res_from"] == "im_z_anti_crossing"
    assert res["f_res_hz"] == pytest.approx(by_kind["anti"]["f_hz"])
    assert res["r_at_res_ohm"] > 100.0
    assert -4.0 < res["detuning_pct"] < 0.0, res


def test_the_declared_mode_falls_through_to_the_other_kind_and_names_it():
    """No crossing of the declared mode in the window: report the other so
    the caller has a number, but ``f_res_from`` must name the kind it IS —
    ``ifa._usable_points`` drops rows on that name."""
    f0 = 868e6
    res, _s11, _p = _port_resonance(_FakePort(_anti(900e6, 300.0)), "/x", f0,
                                    span=0.4, n_freq=201)
    assert res["f_res_from"] == "im_z_anti_crossing"     # default mode=series

    res, _s11, _p = _port_resonance(_FakePort(_series(1.0e9, 4.0)), "/x", f0,
                                    span=0.4, n_freq=201, mode="anti")
    assert res["f_res_from"] == "im_z_series_crossing"
    assert res["mode"] == "anti"


def test_an_unknown_mode_is_refused_before_the_sweep():
    with pytest.raises(ValueError, match="mode='parallel'"):
        _port_resonance(_FakePort(_series(868e6, 48.0)), "/x", 868e6,
                        mode="parallel")


def test_a_resonance_pinned_to_the_window_edge_is_flagged_not_reported():
    """**SR-744's first point.** A structure whose resonance is far above the
    search window has no dip and no crossing inside it, so the detector can
    only return the window's own edge — and must say that is what it did."""
    f0 = 868e6
    res, _s11, _p = _port_resonance(_FakePort(_series(4.0e9, 4.0)), "/x", f0,
                                    span=0.4, n_freq=401)
    assert res["f_res_from"] == "argmin_s11_fallback"
    assert res["resonance_in_window"] is False
    assert res["f_res_hz"] == pytest.approx(res["search_window_hz"][1])


def test_a_real_resonance_inside_the_window_is_not_flagged():
    """The control for the test above — the flag must discriminate, not fire
    on everything."""
    res, _s11, _p = _port_resonance(_FakePort(_series(868e6, 48.0)), "/x",
                                    868e6, span=0.4, n_freq=401)
    assert res["resonance_in_window"] is True
    assert res["f_res_from"] == "s11_minimum"
    assert res["passive_ok"] is True


def test_passive_gain_on_a_passive_port_is_graded_as_a_rig_failure():
    """Grade the RUN before the physics: |S11| > 0 dB means the port returned
    more power than was offered, which no passive antenna does."""
    def hot(f):
        return complex(-30.0, 10.0 * (f / 868e6 - 868e6 / f))   # negative R
    res, _s11, _p = _port_resonance(_FakePort(hot), "/x", 868e6, span=0.4,
                                    n_freq=201)
    assert res["passive_ok"] is False
    assert res["s11_max_db"] > 0.0


@pytest.mark.openems
def test_the_tuner_converges_on_a_folded_arm():
    """**The acceptance bar, against the real solver** (SR-744, carried into
    SR-836): the tuner converges from the bracketed start on a *folded* arm.

    Run at 2.45 GHz rather than at 868 MHz on purpose. The physics under test —
    the effective-length step, the bracket, the tap snap, the series-crossing
    detector — is identical at both, but a sub-GHz counterpoise is 3.4x the
    cells and ~5x the wall clock, and a test nobody can afford to run is not a
    gate. The sub-GHz convergence traces this correction was accepted on are in
    ``design/openems_836_meander_correction_2026-08-15.md``; this is the
    version CI can keep honest.
    """
    from kicad_mcp.openems.ifa import tune_ifa

    # Budget (SR-1047, SR-1056): with the tap HELD on the folded arm and the
    # detector TRACKING the loop's own prediction, the trajectory is
    # deterministic, every solve reads the same observable (the dip), and it
    # converges at solve 5 — measured −4.8, −3.3, +13.8, +3.6, 0.0 %. Before
    # SR-1056 solve 3 came back as +37.7 % (a 3.37 GHz crossing taken over the
    # real −5.47 dB dip); before SR-1047 the tap flipped between limbs. Six
    # leaves one spare; the old 4-solve budget only ever passed when the
    # tap-snap tie happened to fall the same way twice.
    t = tune_ifa(f0_hz=2.45e9, max_iter=6, tol_pct=2.0,
                 meander={"n_limbs": 4, "amplitude_mm": 2.0},
                 gnd_len_mm=30.0, gnd_width_mm=40.0,
                 band_span=0.45, n_band=301)
    # SR-1177 — see the same call in test_openems_744_meander_acceptance.py: a
    # bare skip here let the solver tier report green on a solve that never ran.
    require_openems_solver_run(t)

    # Grade the RUN before the physics, every time.
    best = t["best"]
    assert_run_healthy(best)                    # #257: the energy trace too
    checks = {c["name"]: c for c in best["control"]["checks"]}
    assert checks["feed_and_short_touch_the_radiator"]["pass"], (
        "a disconnected radiator returns a plausible Zin — SR-991")
    assert checks["no_dropped_primitives"]["pass"]
    assert best["resonance"]["passive_ok"] is True, (
        f"|S11| reached {best['resonance']['s11_max_db']} dB on a passive port")
    assert best["resonance"]["resonance_in_window"] is True

    # The bar itself. The message carries each solve's detector rule, R and
    # tap arc (SR-1047): a trajectory that switches rule between solves is a
    # fit across two observables, and that must be readable from the log
    # alone — the arm/frequency pairs by themselves were not.
    trail = [(h["arm_mm"], h["f_res_hz"], h["detuning_pct"], h["f_res_from"],
              h["r_at_res_ohm"], h["feed_arc_mm"]) for h in t["history"]]
    assert t["converged"] is True, (
        f"did not converge in {t['solves']} solves (f0=2.45 GHz, tol=2 %); "
        f"(arm, f_res, det %, rule, R, tap arc) = {trail}, "
        f"steps={[s.get('how') for s in t['arm_steps']]}")
    assert abs(best["resonance"]["detuning_pct"]) <= 2.0

    # It converged BECAUSE of the correction, not in spite of it: the arm
    # really was folded, and the law was graded on the effective length.
    assert best["layout"]["meander"] is not None
    assert t["scaling_law"]["meander_hidden_mm"] >= 0.0
    assert t["arm_steps"], "a converged run still records how it got there"


def test_the_band_trace_is_off_by_default_and_complete_when_asked_for():
    """A 15-minute solve is too expensive to repeat because the post-processing
    changed, so the swept curve can be kept — but nothing in the production
    path pays for it."""
    port = _FakePort(_series(868e6, 48.0))
    plain, _s, _p = _port_resonance(port, "/x", 868e6, n_freq=101)
    assert "band_trace" not in plain

    traced, _s, _p = _port_resonance(port, "/x", 868e6, n_freq=101, trace=True)
    tr = traced["band_trace"]
    assert len(tr["f_hz"]) == len(tr["s11_db"]) == 101
    assert len(tr["re_z_ohm"]) == len(tr["im_z_ohm"]) == 101
    kmin = min(range(101), key=lambda i: tr["s11_db"][i])
    assert tr["f_hz"][kmin] == pytest.approx(traced["f_s11_min_hz"])
    assert math.isclose(tr["re_z_ohm"][kmin], 48.0, rel_tol=0.05)


# --- SR-1047: the tap must not move while the arm loop turns the arm ---------

def _fold_layout(arm_mm, *, feed_offset_mm=None):
    """The folded-arm test's own geometry (4 limbs, 2 mm, 2.45 GHz), at an
    arm, with the tap either at ``feed_frac × arm`` or at an explicit arc."""
    d = ifa_dimensions_mm(2.45e9, 4.4, 0.8, height_mm=5.0,
                          trace_width_mm=0.6, feed_frac=0.25)
    d = {**d, "arm_mm": round(arm_mm, 4),
         "feed_offset_mm": round(0.25 * arm_mm, 4),
         "total_length_mm": round(arm_mm + 5.0, 4)}
    if feed_offset_mm is not None:
        d["feed_offset_mm"] = round(feed_offset_mm, 4)
    fold = meander_arm_mm(d["arm_mm"], d["trace_width_mm"], n_limbs=4,
                          amplitude_mm=2.0)
    return _ifa_layout(d, gnd_len_mm=30.0, gnd_width_mm=40.0,
                       feed_width_mm=_feed_width_mm(50.0, 0.8, 4.4),
                       edge_gap_mm=1.0, meander=fold)


def test_the_feed_frac_tap_sits_on_a_snap_tie_on_the_folded_arm():
    """**The mechanism behind SR-1047, without the solver.** On the 4-limb fold
    ``0.25 × arm`` lands on a vertical limb, equidistant from the reachable
    segment before it and the one after it — so the built tap flips between
    ~1.8 mm and ~9.4 mm of arc on a 5 µm change of arm. The nightly's four
    solves were built at 1.91 / 9.30 / 9.43 / 1.79 mm."""
    arcs = {arm: _fold_layout(arm)["feed_arc_mm"]
            for arm in (22.49, 22.495, 22.50)}
    low = [a for a in arcs.values() if a < 3.0]
    high = [a for a in arcs.values() if a > 8.0]
    assert low and high, (
        f"this test only bites while the request sits on the tie: {arcs}")
    moved = [abs(_fold_layout(arm)["feed_tap_moved_mm"]) for arm in arcs]
    assert max(moved) - min(moved) < 0.05, (
        f"the two candidate taps are (nearly) equidistant: {moved}")


def test_an_explicit_tap_arc_holds_the_segment_while_the_arm_moves():
    """Request the arc the previous solve BUILT and the snap is a fixed point
    on that segment for every arm in the tie — which is what ``_arm_loop``
    relies on to fit its law at one tap."""
    built = _fold_layout(22.1351)["feed_arc_mm"]          # the 9.30 mm tap
    assert built > 8.0
    for arm in (22.49, 22.495, 22.50, 22.3137, 23.2806):
        lay = _fold_layout(arm, feed_offset_mm=built)
        assert lay["feed_arc_mm"] > 8.0, (arm, lay["feed_arc_mm"])
        assert abs(lay["feed_tap_moved_mm"]) < 0.5, (arm, lay)


def test_the_arm_loop_holds_the_tap_it_built_on_a_folded_arm(monkeypatch):
    """Every solve after the first asks for the FIRST solve's built arc, so
    the law is fitted at one tap. The straight arm keeps the slice-B
    ``feed_frac × arm`` request exactly (SR-837's non-regression)."""
    from kicad_mcp.openems import ifa as ifa_mod

    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None,
             feed_arc_mm=None, meander=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 30.0
        calls.append({"arm_mm": arm, "feed_arc_mm": feed_arc_mm})
        # A snap that FLIPS with the arm when asked by fraction, and is a
        # fixed point when asked by arc — the measured behaviour.
        if meander and feed_arc_mm is None:
            arc = 1.9 if round(arm * 1000) % 2 else 9.4
        else:
            arc = feed_arc_mm if feed_arc_mm is not None else 0.25 * arm
        f_res = 7.0e10 / (arm + 5.0) * (1.0 + 0.05 * (arc > 5.0))
        return {"ok": True,
                "dims": {"arm_mm": round(arm, 4), "height_mm": 5.0},
                "layout": {"feed_arc_mm": arc, "meander": meander},
                "connectivity": {"feed": True},
                "resonance": {"f_res_hz": f_res, "f_res_from": "s11_minimum",
                              "detuning_pct": round(
                                  100.0 * (f_res - f0_hz) / f0_hz, 2),
                              "s11_at_f0_db": -8.0, "s11_min_db": -12.0,
                              "r_at_res_ohm": 30.0, "bw_10db_hz": 1e8,
                              "resonance_in_window": True,
                              "passive_ok": True}}

    rebind_everywhere(monkeypatch, ifa_mod, "simulate_ifa", fake)
    t = ifa_mod.tune_ifa(f0_hz=2.45e9, max_iter=5, tol_pct=0.5,
                         meander={"n_limbs": 4, "amplitude_mm": 2.0})
    assert t["ok"], t
    assert calls[0]["feed_arc_mm"] is None, "the first solve asks by fraction"
    first_built = t["history"][0]["feed_arc_mm"]
    assert len(calls) >= 2
    assert all(c["feed_arc_mm"] == first_built for c in calls[1:]), calls
    assert len({h["feed_arc_mm"] for h in t["history"]}) == 1, (
        "the held tap is the tap every solve was built at")

    calls.clear()
    t = ifa_mod.tune_ifa(f0_hz=2.45e9, max_iter=5, tol_pct=0.5)
    assert t["ok"]
    assert all(c["feed_arc_mm"] is None for c in calls), (
        "a straight arm must keep the feed_frac x arm request")


# --- SR-1056: track the feature, do not re-detect it -------------------------

def _near_short_tap(f0):
    """**The +35.5 % solve, as a unit test** (held tap 1.48 mm, arm 19.86 mm).
    The fundamental at a near-short tap is a DIP with no crossing: R peaks
    (3 → 23 Ω) at +9.3 % under a reactance that stays capacitive there and
    rises slowly through zero at +35.5 % with ~4 Ω — a 'series crossing' the
    cold-start ladder takes over the real −5 dB dip because the dip is half
    a decibel short of ``dip_db``."""
    f_dip, f_x = 1.093 * f0, 1.355 * f0

    def z(f):
        r = 3.0 + 20.0 / (1.0 + (16.0 * (f / f_dip - 1.0)) ** 2)
        x = 80.0 * (f / f_x - f_x / f)
        return complex(r, x)
    return z


def test_the_cold_start_ladder_loses_a_poorly_matched_dip_to_a_far_crossing():
    """The defect, stated so it can be falsified: no tracking → the crossing
    at +35 % wins over the real dip at +9 %, purely because the dip is
    shallower than −6 dB."""
    f0 = 2.45e9
    res, _s, _p = _port_resonance(_FakePort(_near_short_tap(f0)), "/x", f0,
                                  span=0.45, n_freq=301)
    kinds = [c["kind"] for c in res["candidates"]]
    assert kinds == ["s11_minimum", "im_z_series_crossing"], res["candidates"]
    dip, xing = res["candidates"]
    assert -6.0 < dip["s11_db"] < -4.0, "this test only bites just above dip_db"
    assert dip["prominence_db"] > 3.0
    assert 8.0 < 100.0 * (dip["f_hz"] / f0 - 1.0) < 11.0
    assert 30.0 < 100.0 * (xing["f_hz"] / f0 - 1.0) < 40.0
    assert res["tracked"] is False
    assert res["f_res_from"] == "im_z_series_crossing"
    assert res["detuning_pct"] > 30.0, res


def test_tracking_the_laws_prediction_keeps_the_dip():
    """Told where the loop expects the resonance (its own f0-aimed step), the
    detector returns the dip — still named as what it is."""
    f0 = 2.45e9
    res, _s, _p = _port_resonance(_FakePort(_near_short_tap(f0)), "/x", f0,
                                  span=0.45, n_freq=301, track_hz=f0)
    assert res["tracked"] is True
    assert res["track_hz"] == f0
    assert res["f_res_from"] == "s11_minimum"
    assert 8.0 < res["detuning_pct"] < 11.0, res
    assert res["r_at_res_ohm"] > 15.0


def test_tracking_never_wanders_onto_the_other_modes_crossing():
    """SR-744's 290 Ω anti-crossing must not become reachable through tracking:
    the other mode's crossings are not candidates at all, even when the
    prediction lands right on one."""
    f0 = 868e6

    def z(f):
        return _series(1.05e9, 4.0)(f) + _anti(760e6, 900.0)(f)
    res, _s, _p = _port_resonance(_FakePort(z), "/x", f0, span=0.45,
                                  n_freq=601, track_hz=760e6)
    assert all(c["kind"] != "im_z_anti_crossing" for c in res["candidates"])
    assert res["f_res_from"] != "im_z_anti_crossing"
    # A 900 Ω parallel resonance IS a −1 dB dip on a 50 Ω port, so the dip
    # candidate at 760 MHz exists and tracking lands on it — that is the
    # honest answer to "what is nearest 760 MHz", and the loop's own mode
    # filter (`_usable_points`) is what keeps a law from being fitted to it.
    assert res["tracked"] is True


def test_a_window_edge_minimum_and_ripple_are_not_candidates():
    f0 = 868e6
    # Resonance far above the window: |S11| falls monotonically to the top
    # edge — the edge is not a feature, and there is nothing to track.
    res, _s, _p = _port_resonance(_FakePort(_series(4.0e9, 4.0)), "/x", f0,
                                  span=0.4, n_freq=401, track_hz=f0)
    assert res["candidates"] == []
    assert res["tracked"] is False
    assert res["f_res_from"] == "argmin_s11_fallback"

    # 0.1 dB ripple on a flat open circuit: below the prominence floor.
    def ripple(f):
        return complex(0.5 + 0.3 * math.sin(f / 2.0e7), 400.0)
    res, _s, _p = _port_resonance(_FakePort(ripple), "/x", f0, span=0.4,
                                  n_freq=401, track_hz=f0)
    assert res["candidates"] == [], res["candidates"]


def test_a_real_dip_is_still_reported_as_before_when_nothing_is_tracked():
    """Non-regression: with no ``track_hz`` the ladder's answer is unchanged,
    and a clean series resonance is both a candidate dip and a candidate
    crossing at the same frequency."""
    res, _s, _p = _port_resonance(_FakePort(_series(868e6, 48.0)), "/x",
                                  868e6, span=0.4, n_freq=401)
    assert res["f_res_from"] == "s11_minimum"
    assert res["tracked"] is False
    kinds = sorted(c["kind"] for c in res["candidates"])
    assert kinds == ["im_z_series_crossing", "s11_minimum"]
    fs = [c["f_hz"] for c in res["candidates"]]
    assert max(fs) / min(fs) < 1.01


def test_the_arm_loop_tracks_its_own_prediction(monkeypatch):
    """Solve 1 runs cold; every later solve is told the previous step's
    ``f_predicted_hz`` (or, when the step made no prediction, the last
    measurement)."""
    from kicad_mcp.openems import ifa as ifa_mod

    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None,
             track_hz=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 30.0
        calls.append({"arm_mm": arm, "track_hz": track_hz})
        f_res = 7.0e10 / (arm + 5.0)
        return {"ok": True,
                "dims": {"arm_mm": round(arm, 4), "height_mm": 5.0},
                "layout": {"feed_arc_mm": 0.25 * arm, "meander": None},
                "connectivity": {"feed": True},
                "resonance": {"f_res_hz": f_res, "f_res_from": "s11_minimum",
                              "detuning_pct": round(
                                  100.0 * (f_res - f0_hz) / f0_hz, 2),
                              "s11_at_f0_db": -8.0, "s11_min_db": -12.0,
                              "r_at_res_ohm": 30.0, "bw_10db_hz": 1e8,
                              "resonance_in_window": True,
                              "passive_ok": True, "tracked": track_hz is not None,
                              "track_hz": track_hz, "candidates": []}}

    rebind_everywhere(monkeypatch, ifa_mod, "simulate_ifa", fake)
    t = ifa_mod.tune_ifa(f0_hz=2.45e9, max_iter=5, tol_pct=0.5)
    assert t["ok"] and t["converged"], t
    assert calls[0]["track_hz"] is None, "the first solve is cold"
    assert len(calls) >= 2
    for k, c in enumerate(calls[1:], 1):
        pred = t["arm_steps"][k - 1].get("f_predicted_hz")
        assert c["track_hz"] == (pred or t["history"][k - 1]["f_res_hz"]), (
            k, c, t["arm_steps"][k - 1])
    assert t["history"][1]["tracked"] is True
    assert t["history"][1]["track_hz"] == calls[1]["track_hz"]
