"""The height knob (SR-2272): the tuner's third coordinate, the arm's height
above the ground edge, stepped to zero the SERIES REACTANCE at the dip.

The arm sets *where* the IFA resonates and the tap sets *R* there; nothing
in the pre-SR-2272 search moved X. SR-2192's X-knob sweep
(``design/openems_2192_x_sweep_A.json``, 33 solves on the eval's BLE board)
measured ``height_mm`` as the series-reactance knob — X at the dip
+44 → +32 → +15 → −4 → −20 Ω over 4 → 5 → 6 → 8 → 10 mm, about
**−11 Ω/mm at 2.44 GHz on 1.6 mm FR4**, zero near 7.5 mm where the board
read −24.9 dB and covered all of BLE unmatched — while ``feed_frac`` moved X
together with R and could not zero it.

Pure math, no solver: :func:`height_step` is one secant step of the height
on ``ΔX / slope``; :func:`grade_height_step` grades the step the next solve
measured, in flight, the way :func:`~.ifa_laws._grade_tap_law` grades the
tap's; :func:`height_law` is the fitted slope block beside ``scaling_law`` /
``tap_law``; :func:`height_check` is the ``control.checks`` entry and
:func:`height_hint` what the result says when the knob is OFF and X is the
problem.
"""
from __future__ import annotations

from itertools import pairwise

from .ifa_coverage import series_element_for_x

#: The prior slope of X at the dip against the arm height, and the frequency
#: it was measured at (SR-2192, the A board: 0.6 mm trace on 1.6 mm FR4,
#: 20 × 35 mm counterpoise). Used for the FIRST height step only; from the
#: second height point on the slope is the secant measured on this board.
#: A reactance per unit length goes as ω, so the prior scales with f0 —
#: inside :data:`X_PER_MM_PRIOR_RANGE_HZ` only.
X_PER_MM_PRIOR_OHM = -11.0
X_PER_MM_PRIOR_F0_HZ = 2.44175e9
#: Where the prior may be stepped on (#515): the 2.4 GHz ISM band, the one
#: band it was measured in. On the LTE mid board at 1.94 GHz X at the dip RISES
#: with height, +4 to +6 Ω/mm against a scaled prior of −8.74
#: (``design/openems_515_dxdh_lte_mid.md``), so the ω scaling is not a law
#: across bands; above 2.5 GHz nothing has been measured.
X_PER_MM_PRIOR_RANGE_HZ = (2.4e9, 2.5e9)
#: How far X at the dip may sit from zero before the height steps: 50 ± j10
#: is −20 dB on a 50 Ω port, well inside any bar a brief states.
X_TOL_OHM_DEFAULT = 10.0
#: The floor of the height search; the sweep lost the dip below 4 mm at
#: 2.44 GHz (a 9.6 Ω series crossing at 3 mm) — a floor, not a law.
HEIGHT_MIN_MM_DEFAULT = 1.0
#: A step may not move the height by more than this fraction of its current
#: value: the law is local (above 8 mm X went capacitive AND R fell).
_MAX_HEIGHT_STEP_FRAC = 0.5
#: A measured secant flatter than this is not a knob: stop stepping on it.
_MIN_USABLE_SLOPE_OHM_PER_MM = 2.0
#: The arm is warm-started at ``arm − Δh`` (the quarter wave is on L + H),
#: but never below this fraction of the arm it came from.
_MIN_ARM_CARRY_FRAC = 0.5
#: SR-2776: with X at the dip in tolerance and the band still uncovered, the
#: height steps UP by this fraction of itself — a taller IFA has a lower Q,
#: the bandwidth the arm and the tap cannot buy. Round 7 C stopped at 10 mm
#: (96.37 %, refused) with 3 mm of headroom unused; round 6 C, whose X sent
#: its height to 12.38 mm, covered 100 %.
COVERAGE_HEIGHT_STEP_FRAC = 0.25


def prior_slope_ohm_per_mm(f0_hz: float) -> float:
    """The sweep's −11 Ω/mm scaled to ``f0_hz``. Arithmetic only: whether it
    may be stepped on is :func:`prior_out_of_range`'s answer (#515)."""
    return X_PER_MM_PRIOR_OHM * float(f0_hz) / X_PER_MM_PRIOR_F0_HZ


def prior_out_of_range(f0_hz: float) -> str | None:
    """Why the prior slope says nothing at ``f0_hz`` (#515), or ``None``
    inside :data:`X_PER_MM_PRIOR_RANGE_HZ`."""
    lo, hi = X_PER_MM_PRIOR_RANGE_HZ
    if lo <= float(f0_hz) <= hi:
        return None
    return (f"the height's effect on X is measured only at "
            f"{lo / 1e9:g}-{hi / 1e9:g} GHz, and {float(f0_hz) / 1e9:g} GHz is "
            f"outside that")


def x_at_res(resonance: dict | None) -> float | None:
    """The series reactance AT THE DIP (``resonance.x_at_res_ohm``, SR-2272);
    for a resonance recorded before that key, the tracked candidate's
    ``x_ohm``. ``None`` when neither is there. Read this, not
    ``z_at_f0_ohm[1]``: a detuned dip adds its slope to X at f0 (SR-2192)."""
    if not resonance:
        return None
    x = resonance.get("x_at_res_ohm")
    if x is not None:
        return float(x)
    f_res = resonance.get("f_res_hz")
    for c in resonance.get("candidates") or []:
        if c.get("x_ohm") is not None and f_res is not None \
                and abs(float(c.get("f_hz", -1)) - float(f_res)) < 1e-6:
            return float(c["x_ohm"])
    return None


def measured_slope(points: list) -> dict | None:
    """The secant of X against height over the LAST two distinct heights in
    ``points`` (``[(height_mm, x_ohm), …]`` in solve order), or ``None``
    with fewer than two. The first measured slope is therefore the one
    from the first two solves at different heights; later steps use the
    most recent pair, because the law is local."""
    pts = [(float(h), float(x)) for h, x in points if h is not None and x is not None]
    if len(pts) < 2:
        return None
    h1, x1 = pts[-1]
    prev = next(((h, x) for h, x in reversed(pts[:-1]) if abs(h - h1) > 1e-9), None)
    if prev is None:
        return None
    h0, x0 = prev
    return {"slope_ohm_per_mm": (x1 - x0) / (h1 - h0),
            "from_heights_mm": [round(h0, 4), round(h1, 4)],
            "from_x_ohm": [round(x0, 3), round(x1, 3)]}


def step_secants(height_steps: list) -> list:
    """The secant of every graded height step (#115): X at the dip before
    the move (``x_ohm``) against the first pass after it (``x_measured_ohm``),
    in solve order. Both ends are at the SAME tap, with the arm kept on
    resonance — the law SR-2192's sweep measured. A pass-to-pass secant is
    not: after a height step the tap may step at the new height, and that
    solve's X (round 9 C: +9.3 -> +21.9 Ω on a 0.25 -> 0.22 tap step) is the
    tap's move, not the height's."""
    out = []
    for s in height_steps or []:
        h0, h1 = s.get("height_mm"), s.get("next_height_mm")
        x0, x1 = s.get("x_ohm"), s.get("x_measured_ohm")
        if None in (h0, h1, x0, x1) or abs(float(h1) - float(h0)) < 1e-9:
            continue
        out.append({
            "slope_ohm_per_mm": (float(x1) - float(x0)) / (float(h1) - float(h0)),
            "from_heights_mm": [round(float(h0), 4), round(float(h1), 4)],
            "from_x_ohm": [round(float(x0), 3), round(float(x1), 3)]})
    return out


def step_slope(height_steps: list) -> dict | None:
    """The most recent :func:`step_secants` entry — the slope the next
    height step uses — or ``None`` before any step has been graded."""
    sec = step_secants(height_steps)
    return sec[-1] if sec else None


def height_step(points: list, *, f0_hz: float, bounds: tuple,
                x_tol_ohm: float = X_TOL_OHM_DEFAULT,
                height_steps: list | None = None) -> dict:
    """One law-driven step of the height from the measured X at the dip.

    ``points`` is ``[(height_mm, x_ohm), …]`` for the on-frequency solve of
    every pass so far (the last one is the current state). The step is
    ``Δh = −X / slope`` — the prior slope (:func:`prior_slope_ohm_per_mm`)
    until two heights have been measured, the secant after — capped at
    :data:`_MAX_HEIGHT_STEP_FRAC` of the current height and clamped to
    ``bounds``. Returns ``{next_height_mm, …}`` with ``next_height_mm`` of
    ``None`` and a ``detail`` when the step cannot be taken: X already
    within tolerance, no measured slope and an ``f0_hz`` the prior was not
    measured at (#515, ``slope_from`` ``"none"``), a flat or wrong-signed
    measured slope, or a bound that has already been visited.

    With ``height_steps`` (the tuner always passes them) the measured slope
    is the last graded step's own secant (:func:`step_slope`, #115), not
    the secant over ``points``, whose ends may sit at different taps.
    """
    h, x = float(points[-1][0]), float(points[-1][1])
    lo, hi = float(bounds[0]), float(bounds[1])
    out: dict = {"height_mm": round(h, 4), "x_ohm": round(x, 3),
                 "x_tol_ohm": x_tol_ohm, "bounds_mm": [lo, hi]}
    if abs(x) <= x_tol_ohm:
        return {**out, "next_height_mm": None,
                "detail": f"X at the dip {x:+.1f} Ω is within {x_tol_ohm:g} Ω"}
    meas = (measured_slope(points) if height_steps is None
            else step_slope(height_steps))
    if meas is None:
        unmeasured = prior_out_of_range(f0_hz)
        if unmeasured:
            return {**out, "slope_ohm_per_mm": None, "slope_from": "none",
                    "next_height_mm": None,
                    "detail": f"no height step: {unmeasured}. X at the dip is "
                              f"{x:+.1f} Ω — the series element that cancels it "
                              f"is {series_element_for_x(f0_hz, x)['note']}"}
        slope, src = prior_slope_ohm_per_mm(f0_hz), "prior"
    else:
        slope, src = meas["slope_ohm_per_mm"], "measured"
        out["measured"] = meas
        broke = _slope_unusable(slope)
        if broke:
            return {**out, "slope_ohm_per_mm": round(slope, 3), "slope_from": src,
                    "next_height_mm": None,
                    "detail": f"height law broke: {broke} — the series element "
                              f"that cancels the residual is "
                              f"{series_element_for_x(f0_hz, x)['note']}"}
    dh_raw = -x / slope
    cap = _MAX_HEIGHT_STEP_FRAC * h
    dh = max(-cap, min(cap, dh_raw))
    capped = abs(dh - dh_raw) > 1e-9
    nxt = max(lo, min(hi, h + dh))
    clamped = abs(nxt - (h + dh)) > 1e-9
    visited = [float(p[0]) for p in points]
    out.update({"slope_ohm_per_mm": round(slope, 3), "slope_from": src,
                "dh_raw_mm": round(dh_raw, 4), "dh_mm": round(nxt - h, 4),
                "step_capped": capped, "clamped": clamped,
                "x_predicted_ohm": round(x + slope * (nxt - h), 3)})
    if abs(nxt - h) < 1e-3 or any(abs(nxt - v) < 1e-3 for v in visited):
        where = "its floor" if nxt <= lo + 1e-9 else "its ceiling"
        return {**out, "next_height_mm": None,
                "detail": (f"height pinned at {where} ({nxt:g} mm, bounds "
                           f"[{lo:g}, {hi:g}]) with X at the dip {x:+.1f} Ω — "
                           f"the series element that cancels it is "
                           f"{series_element_for_x(f0_hz, x)['note']}; raise "
                           f"height_max_mm if the packaging allows")}
    out["next_height_mm"] = round(nxt, 4)
    out["detail"] = (f"height {h:.3f} -> {nxt:.3f} mm to move X at the dip "
                     f"{x:+.1f} -> {out['x_predicted_ohm']:+.1f} Ω on the {src} "
                     f"slope {slope:+.2f} Ω/mm"
                     + (" (step capped)" if capped else "")
                     + (" (clamped to the bounds)" if clamped else ""))
    return out


def coverage_height_step(points: list, *, bounds: tuple,
                         covered_frac: float | None,
                         x_tol_ohm: float = X_TOL_OHM_DEFAULT) -> dict:
    """One step of the height UP on a band-coverage miss (SR-2776), for a pass
    whose X at the dip is already within ``x_tol_ohm`` — the case
    :func:`height_step` has nothing to say about. The step is
    :data:`COVERAGE_HEIGHT_STEP_FRAC` of the current height, clamped to the
    ceiling; ``next_height_mm`` is ``None`` with a ``detail`` naming the
    unused allowance when the ceiling is reached or already visited."""
    h = float(points[-1][0])
    x = points[-1][1]
    lo, hi = float(bounds[0]), float(bounds[1])
    cov = None if covered_frac is None else float(covered_frac)
    cov_txt = "not measured" if cov is None else f"{cov * 100:.1f} %"
    out: dict = {"driver": "coverage", "height_mm": round(h, 4),
                 "x_ohm": None if x is None else round(float(x), 3),
                 "x_tol_ohm": x_tol_ohm, "bounds_mm": [lo, hi],
                 "covered_frac": cov}
    nxt = min(hi, h * (1.0 + COVERAGE_HEIGHT_STEP_FRAC))
    visited = [float(p[0]) for p in points]
    if nxt - h < 1e-3 or any(abs(nxt - v) < 1e-3 for v in visited):
        return {**out, "next_height_mm": None,
                "detail": (f"height at its ceiling ({h:g} mm, height_max_mm "
                           f"{hi:g}) with the band {cov_txt} covered at the "
                           f"bar — raise height_max_mm if the packaging "
                           f"allows")}
    out.update({"next_height_mm": round(nxt, 4), "dh_mm": round(nxt - h, 4),
                "clamped": nxt >= hi - 1e-9})
    out["detail"] = (f"height {h:.3f} -> {nxt:.3f} mm for bandwidth: the band "
                     f"is {cov_txt} covered with X at the dip within "
                     f"{x_tol_ohm:g} Ω, and a taller arm has a lower Q"
                     + (" (clamped to the ceiling)" if out["clamped"] else ""))
    return out


def _slope_unusable(slope: float) -> str | None:
    if abs(slope) < _MIN_USABLE_SLOPE_OHM_PER_MM:
        return (f"the measured slope {slope:+.2f} Ω/mm is under "
                f"{_MIN_USABLE_SLOPE_OHM_PER_MM:g} Ω/mm — height is not the "
                f"knob on this board")
    if slope > 0:
        return (f"the measured slope {slope:+.2f} Ω/mm has the WRONG sign "
                f"(X at the dip should fall as the height rises) — "
                f"not the law this step is built on")
    return None


def grade_height_step(height_steps: list, resonance: dict,
                      pass_resonance: dict | None = None) -> str | None:
    """Grade the last height step against what the next pass measured, in
    place (``x_measured_ohm``, ``dx_measured_ohm``, ``law_ratio``), and
    return a stop reason when the move went the WRONG way — X at the dip
    grew in magnitude past where it started — else ``None``. A miss in
    size is not a break: the secant re-measures it on the next step. A
    coverage step (SR-2776) is graded on ``pass_resonance`` — the pass's best
    solve — by its covered fraction, and breaks when it FELL."""
    if not height_steps:
        return None
    step = height_steps[-1]
    x_meas = x_at_res(resonance)
    if step.get("driver") == "coverage":
        # Its X is recorded too: the move is at a fixed tap, so it is a
        # point on the height law like any other (#115).
        if x_meas is not None and step.get("next_height_mm") is not None:
            step["x_measured_ohm"] = round(x_meas, 3)
        return _grade_coverage_step(step, (pass_resonance or {}).get("coverage"))
    if x_meas is None or step.get("next_height_mm") is None:
        return None
    x0 = float(step["x_ohm"])
    pred = float(step.get("x_predicted_ohm", 0.0))
    step["x_measured_ohm"] = round(x_meas, 3)
    step["dx_measured_ohm"] = round(x_meas - x0, 3)
    dx_pred = pred - x0
    if abs(dx_pred) > 1e-9:
        step["law_ratio"] = round((x_meas - x0) / dx_pred, 3)
    if abs(x_meas) > abs(x0) + 1e-9 and (x_meas - x0) * dx_pred < 0:
        step["law_broke"] = True
        return (f"height law broke: height {step['height_mm']} -> "
                f"{step['next_height_mm']} mm was to move X at the dip "
                f"{x0:+.1f} -> {pred:+.1f} Ω and the solve measured "
                f"{x_meas:+.1f} Ω — the other way. Stopping rather than "
                f"stepping again on a law this run has just falsified")
    return None


def _grade_coverage_step(step: dict, coverage: dict | None) -> str | None:
    frac = (coverage or {}).get("covered_frac")
    if frac is None or step.get("next_height_mm") is None:
        return None
    frac = float(frac)
    step["covered_frac_measured"] = round(frac, 4)
    before = step.get("covered_frac")
    if before is not None and frac < float(before) - 1e-9:
        step["law_broke"] = True
        return (f"height {step['height_mm']} -> {step['next_height_mm']} mm "
                f"was to widen the band and coverage FELL "
                f"{float(before) * 100:.1f} -> {frac * 100:.1f} % — stopping; "
                f"the kept solve is the better of the two")
    return None


def height_law(history: list, height_steps: list | None = None) -> dict:
    """Is X at the dip linear in the height across the visited heights? The
    height's falsifiable statement beside ``scaling_law`` / ``tap_law``:
    the secant of every move, its spread, and whether the sign is the
    sweep's. ``ok: None`` until the height has moved (arm-only / tap-only
    tuning never moves it).

    With ``height_steps`` (the tuner passes them) the secants are the steps'
    own (:func:`step_secants`, #115): each pairs two solves at the same
    tap. The pass-to-pass secant over ``history`` stays beside it as
    ``pass_secant_ohm_per_mm``, reported and never graded: it mixes in
    whatever the tap did at the new height. Without ``height_steps`` the
    law is that pass-to-pass secant, as before."""
    passes = _pass_points_law(history)
    if height_steps is None:
        return passes
    sec = step_secants(height_steps)
    if not sec:
        return {**passes, "ok": None, "from": "height_steps", "n_points": 0,
                "pass_secant_ohm_per_mm": passes.get("slope_ohm_per_mm"),
                "detail": "no height step has been graded against the solve "
                          "after it; the height never moved"}
    out = _law_block([c["slope_ohm_per_mm"] for c in sec])
    out.update({
        "from": "height_steps",
        "n_points": len(sec) + 1,
        "secants": [{**c, "slope_ohm_per_mm": round(c["slope_ohm_per_mm"], 3)}
                    for c in sec],
        "heights_mm": sorted({h for c in sec for h in c["from_heights_mm"]}),
        "x_at_res_ohm": None,
        "pass_secant_ohm_per_mm": passes.get("slope_ohm_per_mm"),
    })
    out["detail"] = ("each height step's own secant, at a fixed tap — "
                     + out["detail"])
    return out


def _pass_points_law(history: list) -> dict:
    """The pre-#115 law: one point per height (the last dip solved at it),
    the secant between consecutive heights."""
    pts: list = []
    for h in history:
        hm, x = h.get("height_mm"), h.get("x_at_res_ohm")
        # Dips only: X at a series CROSSING is zero by definition (the sweep's
        # 3 mm row, a 9.6 Ω crossing with no dip), and a window edge or an
        # anti-resonance is not the antenna (SR-836).
        if hm is None or x is None or h.get("f_res_from") not in (
                None, "s11_minimum"):
            continue
        # One point per height: the LAST solve at it (the arm-converged one).
        pts = [p for p in pts if abs(p[0] - float(hm)) > 1e-9] + [(float(hm), float(x))]
    if len(pts) < 2:
        return {"ok": None, "n_points": len(pts),
                "detail": "needs >= 2 distinct heights measured at a real "
                          "series resonance; the height never moved"}
    pts.sort()
    slopes = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in pairwise(pts)]
    out = _law_block(slopes)
    out.update({"n_points": len(pts),
                "heights_mm": [round(h, 4) for h, _ in pts],
                "x_at_res_ohm": [round(x, 3) for _, x in pts]})
    return out


def _law_block(slopes: list) -> dict:
    """``ok`` / ``monotonic`` / mean / spread over a list of secants."""
    mean = sum(slopes) / len(slopes)
    spread = ((max(slopes) - min(slopes)) / abs(mean) * 100.0) if mean else float("inf")
    # The bar is monotonic, negative and usable — NOT a spread: the sweep's
    # own law is concave (−12, −17.4, −9.6, −7.9 Ω/mm over 4 → 10 mm, an 82 %
    # spread) and the secant step is built for exactly that.
    monotonic = all(s < 0 for s in slopes)
    return {
        "ok": bool(monotonic and abs(mean) >= _MIN_USABLE_SLOPE_OHM_PER_MM),
        "monotonic": monotonic,
        "slope_ohm_per_mm": round(mean, 3),
        "slope_spread_pct": round(spread, 2),
        "prior_slope_ohm_per_mm": None,
        "detail": (f"X at the dip vs height: {mean:+.2f} Ω/mm over "
                   f"{len(slopes)} secant(s) (spread {spread:.1f} %, "
                   + ("monotonic" if monotonic else "NOT monotonic")
                   + f"; the reference sweep measured {X_PER_MM_PRIOR_OHM:g} Ω/mm at 2.44 GHz on "
                   f"1.6 mm FR4; every secant negative and the mean >= "
                   f"{_MIN_USABLE_SLOPE_OHM_PER_MM:g} Ω/mm is the bar — the law "
                   f"is concave, so the spread is reported, not graded)"),
    }


def height_check(best: dict, *, x_tol_ohm: float, f0_hz: float,
                 height_steps: list, law: dict, start_height_mm: float,
                 objective_met: bool | None = None) -> dict:
    """The ``control.checks`` entry the height knob adds (SR-2272):
    ``series_reactance_zeroed_at_the_dip``.

    SR-2464: the check grades the knob's OBJECTIVE, not its instrument. The
    search's "met" test runs before the height step, so a pass that lands on
    frequency, within ``r_tol_ohm`` and with the band covered at the bar
    stops with ``height_steps`` empty and |X| possibly past ``x_tol_ohm``
    (round 3 B: 0 steps, X = −18 Ω, the SR-767 gate PASSED the board). With
    ``objective_met`` true that residual is recorded, not graded — the entry
    passes and carries ``waived_by``. It still fails when X is off tolerance
    AND the objective is unmet (the ceiling-pinned case keeps naming the
    series element the knob could not supply)."""
    res = best.get("resonance") or {}
    x = x_at_res(res)
    h = (best.get("dims") or {}).get("height_mm")
    ok = x is not None and abs(x) <= x_tol_ohm
    waived = (not ok) and x is not None and bool(objective_met)
    walked = (f"height {start_height_mm:g} -> {h:g} mm in "
              f"{len([s for s in height_steps if s.get('next_height_mm') is not None])} "
              f"step(s)")
    slope = law.get("slope_ohm_per_mm")
    no_prior = prior_out_of_range(f0_hz)
    out = {
        "name": "series_reactance_zeroed_at_the_dip",
        "pass": bool(ok or waived),
        "detail": (("X at the dip not measured" if x is None else
                    f"X at the dip = {x:+.1f} Ω (tol {x_tol_ohm:g} Ω)")
                   + f"; {walked}"
                   + (f"; slope measured {slope:+.2f} Ω/mm" if slope is not None
                      else f"; {no_prior}" if no_prior
                      else f"; slope prior {prior_slope_ohm_per_mm(f0_hz):+.2f} Ω/mm, "
                           f"not yet measured")
                   + (" — waived: the objective is met at the bar on the kept "
                      "solve, so the residual is recorded, not graded"
                      if waived else "")
                   + ("" if ok or waived or x is None else
                      f" — the series element that cancels the residual is "
                      f"{series_element_for_x(f0_hz, x)['note']}")),
    }
    if waived:
        out["waived_by"] = "objective met at the bar"
        out["x_residual_ohm"] = round(float(x), 3)
    return out


def height_hint(best: dict | None, *, x_tol_ohm: float, f0_hz: float) -> dict | None:
    """With the knob OFF: name it when X at the dip is the problem, with the
    arithmetic fix beside it. ``None`` when there is nothing to say."""
    res = (best or {}).get("resonance") or {}
    x = x_at_res(res)
    if x is not None and abs(x) <= x_tol_ohm:
        return _coverage_hint(best, res, x)
    if x is None:
        return None
    el = series_element_for_x(f0_hz, x)
    h = (best.get("dims") or {}).get("height_mm")
    series = {k: el.get(k) for k in ("kind", "value", "unit", "note")}
    unmeasured = prior_out_of_range(f0_hz)
    if unmeasured:
        return {
            "knob": None, "x_at_res_ohm": round(x, 3), "x_tol_ohm": x_tol_ohm,
            "height_mm": h, "height_suggested_mm": None, "series_cancel": series,
            "note": (f"X at the dip is {x:+.1f} Ω and neither the arm nor the tap "
                     f"zeroes it; no height is suggested because {unmeasured}. "
                     f"Add {el['note']} at the port"),
        }
    dh = -x / prior_slope_ohm_per_mm(f0_hz)
    return {
        "knob": "height_mm", "x_at_res_ohm": round(x, 3), "x_tol_ohm": x_tol_ohm,
        "height_mm": h,
        "height_suggested_mm": (round(float(h) + dh, 2) if h is not None else None),
        "series_cancel": series,
        "note": (f"X at the dip is {x:+.1f} Ω and neither the arm nor the tap "
                 f"zeroes it; height_mm is the knob (about "
                 f"{prior_slope_ohm_per_mm(f0_hz):+.1f} Ω/mm at this frequency) — "
                 f"pass tune_height=True, or add {el['note']} at the port"),
    }


def _coverage_hint(best: dict, res: dict, x: float) -> dict | None:
    """SR-2776, the knob OFF: X at the dip is in tolerance but the declared
    band is not covered — name the height as the bandwidth knob."""
    cov = res.get("coverage") or {}
    if not cov.get("declared") or cov.get("covered") is not False:
        return None
    frac = cov.get("covered_frac")
    h = (best.get("dims") or {}).get("height_mm")
    return {
        "knob": "height_mm", "x_at_res_ohm": round(x, 3), "height_mm": h,
        "covered_frac": frac, "height_suggested_mm": None,
        "note": ("the band is "
                 + ("not measured" if frac is None else f"{float(frac) * 100:.1f} %")
                 + " covered at the bar with X at the dip already in tolerance; "
                 "a taller arm has a lower Q — pass tune_height=True with a "
                 "height_max_mm and the search steps the height up for "
                 "bandwidth"),
    }
