"""The 2-D / 3-D search's move: one knob step after an arm pass (SR-837, SR-2192,
SR-2292, SR-2272).

Split out of :mod:`ifa_tune` (SR-2272, the SR-1663 size ratchet): the tap step
(:func:`_take_tap_step`, :func:`_step_tap_on_pass`), the height step
(:func:`_take_height_step`), the knob decision (:func:`_advance_search`) and
the height knob's settings and verdict (:func:`_height_control`,
:func:`_record_height_verdict`). ``ifa_tune`` imports what it drives.
"""
from __future__ import annotations

from .ifa_height import (
    _MIN_ARM_CARRY_FRAC,
    HEIGHT_MIN_MM_DEFAULT,
    coverage_height_step,
    height_check,
    height_hint,
    height_step,
    x_at_res,
)
from .ifa_laws import (
    _grade_tap_law,
    _limb_bound_tap_step,
    _post_bar_tap_step,
    _record_law_break_cross,
    _tap_step,
)
from .ifa_tap_floor import apply_tap_floor, arm_floor_mm


def _height_control(*, tune_height: bool, tune_tap: bool, height: float,
                    height_max_mm: float | None, height_min_mm: float | None,
                    x_tol_ohm: float) -> dict | None:
    """The height knob's settings for the search (SR-2272), or ``None`` when
    it is off. The step is taken after the arm and tap steps, so it needs
    the 2-D search; the bounds are the brief's allowance."""
    if not tune_height:
        return None
    if not tune_tap:
        msg = ("tune_height=True needs tune_tap=True: the height step is "
               "taken after the arm and tap steps")
        raise ValueError(msg)
    lo = float(height_min_mm) if height_min_mm is not None else HEIGHT_MIN_MM_DEFAULT
    hi = float(height_max_mm) if height_max_mm is not None else 2.0 * float(height)
    if not (lo <= float(height) <= hi):
        msg = (f"height_mm={height:g} is outside the height bounds "
               f"[{lo:g}, {hi:g}] mm (height_min_mm / height_max_mm)")
        raise ValueError(msg)
    return {"on": True, "x_tol_ohm": float(x_tol_ohm), "min_mm": lo,
            "max_mm": hi, "start_mm": float(height)}


def _record_height_verdict(result: dict, *, f0_hz: float,
                           height_ctl: dict | None, x_tol_ohm: float) -> None:
    """SR-2272: with the knob on, the ``control.checks`` entry on the final
    ``best`` (the polish replaces ``best``, so this runs after it) and
    ``control.passed`` recomputed; with it off, ``height_hint`` when X at
    the dip is what the tune could not fix."""
    best = result["best"]
    if height_ctl is None:
        hint = height_hint(best, x_tol_ohm=x_tol_ohm, f0_hz=f0_hz)
        if hint is not None:
            result["height_hint"] = hint
        return
    ctl = best.setdefault("control", {"passed": True, "checks": []})
    checks = [c for c in ctl.get("checks", [])
              if c.get("name") != "series_reactance_zeroed_at_the_dip"]
    # SR-2464: the objective as the search and the coverage block read it —
    # either says "met" and the residual X is a record, not a failure.
    objective_met = bool((result.get("match") or {}).get("met")) or bool(
        (result.get("coverage") or {}).get("covered"))
    checks.append(height_check(
        best, x_tol_ohm=height_ctl["x_tol_ohm"], f0_hz=f0_hz,
        height_steps=result.get("height_steps") or [],
        law=result.get("height_law") or {},
        start_height_mm=height_ctl["start_mm"],
        objective_met=objective_met))
    ctl["checks"] = checks
    ctl["passed"] = all(c.get("pass") for c in checks)


def _take_tap_step(tap_steps: list, *, t: int, feed_frac: float, arm: float,
                   height: float, run: dict, why: str, match_target_db: float,
                   bounds: tuple, kw: dict,
                   post_bar: bool = False) -> tuple[float | None, str | None]:
    """One tap step on the sin² law from the measured R, recorded on
    ``tap_steps`` with the reason the loop is still stepping (SR-2192).
    ``post_bar`` (the bar already met at f0) bounds it with
    :func:`_post_bar_tap_step` (SR-2292).
    Returns ``(next_feed_frac, None)`` or ``(None, stop_reason)``."""
    res = run["resonance"]
    step = _limb_bound_tap_step(
        _tap_step(feed_frac, arm, height, res["r_at_res_ohm"],
                  match_target_db=match_target_db, bounds=bounds),
        feed_frac=feed_frac, arm_mm=arm, height_mm=height,
        tap_arc_mm=run.get("layout", {}).get("feed_arc_mm"),
        meander=kw.get("meander"),
        trace_width_mm=kw.get("trace_width_mm", 0.6))
    if post_bar:
        step = _post_bar_tap_step(step, feed_frac=feed_frac, arm_mm=arm,
                                  height_mm=height)
    step = apply_tap_floor(step, feed_frac=feed_frac, arm_mm=arm,   # SR-2321
                           height_mm=height, meander=kw.get("meander"),
                           trace_width_mm=kw.get("trace_width_mm", 0.6))
    tap_steps.append({"tap_iter": t, "feed_frac": feed_frac,
                      "arm_mm": arm, "why": why, **step})
    if step["next_feed_frac"] is None:
        return None, step["detail"]
    if abs(step["next_feed_frac"] - feed_frac) < 1e-3:
        return None, ("tap step is below 0.001 of the arm — the tap has "
                      "converged and the match is what it is")
    return step["next_feed_frac"], None


def _take_height_step(height_steps: list, x_points: list, *, hctl: dict,
                      f0_hz: float, t: int, arm: float, feed_frac: float,
                      why: str, tap_stopped: str | None, kw: dict
                      ) -> tuple[float, float, str | None]:
    """One height step on ΔX / slope from the pass's X at the dip (SR-2272),
    recorded on ``height_steps`` with the reason the loop is still stepping
    (and the tap's stop, when the tap handed over). Returns ``(height, arm,
    None)`` — the arm warm-started at ``arm − Δh``, the quarter wave being
    on L + H, and held at the arm the current tap can still be built at
    (SR-2321's floor, ``arm_floor_clamped``) — or ``(height, arm,
    stop_reason)`` when no step can be taken."""
    hs = height_step(x_points, f0_hz=f0_hz,
                     bounds=(hctl["min_mm"], hctl["max_mm"]),
                     x_tol_ohm=hctl["x_tol_ohm"], height_steps=height_steps)
    height = float(x_points[-1][0])
    hs.update({"tap_iter": t, "arm_mm": arm, "feed_frac": feed_frac,
               "why": why + (f"; {tap_stopped}" if tap_stopped else "")})
    height_steps.append(hs)
    if hs["next_height_mm"] is None:
        return height, arm, hs["detail"]
    return hs["next_height_mm"], _carry_arm(hs, height=height, arm=arm,
                                            feed_frac=feed_frac, kw=kw), None


def _carry_arm(hs: dict, *, height: float, arm: float, feed_frac: float,
               kw: dict) -> float:
    """The arm after a height step: ``arm − Δh`` (the quarter wave is on
    L + H), at least :data:`_MIN_ARM_CARRY_FRAC` of it, and held at the arm
    the current tap can still be built at (SR-2321, ``arm_floor_clamped``)."""
    dh = hs["next_height_mm"] - height
    carry = max(arm - dh, _MIN_ARM_CARRY_FRAC * arm)
    floor = arm_floor_mm(feed_frac, kw.get("trace_width_mm", 0.6),
                         kw.get("meander"))
    if carry < floor:
        carry = floor
        hs["arm_floor_clamped"] = round(floor, 4)
    return carry


def _take_coverage_height_step(height_steps: list, x_points: list, *,
                               hctl: dict, t: int, arm: float,
                               feed_frac: float, match: dict,
                               covered_frac: float | None,
                               tap_stopped: str, kw: dict
                               ) -> tuple[float, float, str | None]:
    """SR-2776: the tap has stopped, X at the dip is within tolerance, and the
    band is still uncovered — the case the X-driven step skips. Step the
    height UP (:func:`coverage_height_step`), recorded on ``height_steps``
    with ``driver: "coverage"``. Returns like :func:`_take_height_step`;
    the stop reason keeps the tap's and names the unused allowance."""
    hs = coverage_height_step(x_points, bounds=(hctl["min_mm"], hctl["max_mm"]),
                              covered_frac=covered_frac,
                              x_tol_ohm=hctl["x_tol_ohm"])
    height = float(x_points[-1][0])
    hs.update({"tap_iter": t, "arm_mm": arm, "feed_frac": feed_frac,
               "why": f"{match['why']}; {tap_stopped}"})
    height_steps.append(hs)
    if hs["next_height_mm"] is None:
        return height, arm, f"{tap_stopped}; {hs['detail']}"
    return hs["next_height_mm"], _carry_arm(hs, height=height, arm=arm,
                                            feed_frac=feed_frac, kw=kw), None


def _step_tap_on_pass(tap_steps: list, *, t: int, feed_frac: float,
                      inner: dict, run: dict, match: dict, height: float,
                      match_target_db: float, bounds: tuple, kw: dict):
    """The tap step at the end of a 2-D pass, from the measured R at
    resonance — bounded to the reachable segment the tap is actually on
    (SR-1094). Past the bar (on frequency, bar met at f0 — stepping only to
    centre R or cover the band) the step is bounded and then probed (SR-2292).
    Returns ``(arm, next_feed_frac, stop_reason, probe_anchor)``."""
    arm = inner["arm_mm"]
    post_bar = bool(match["on_frequency"] and match["bar_met_at_f0"])
    nxt, stopped = _take_tap_step(
        tap_steps, t=t, feed_frac=feed_frac, arm=arm, height=height,
        run=run, why=match["why"], match_target_db=match_target_db,
        bounds=bounds, kw=kw, post_bar=post_bar)
    return arm, nxt, stopped, (run if post_bar else None)


def _advance_search(st: dict, *, inner: dict, run: dict, match: dict,
                    tap_steps: list, height_steps: list, x_points: list,
                    history: list, hctl: dict, f0_hz: float,
                    match_target_db: float, bounds: tuple, kw: dict,
                    budget_spent: bool) -> str | None:
    """One move of the coordinate descent after a pass whose objective is
    not met: grade the tap law, then step the tap (R off) or the height (R
    centred or the tap stuck, X at the dip off, SR-2272). Mutates ``st``
    (``arm``, ``feed_frac``, ``height``, ``t``, ``last_knob``,
    ``probe_anchor`` — the SR-2292 post-bar probe's anchor) and
    ``kw["height_mm"]``; returns the stop reason when no move can be made."""
    res = run["resonance"]
    feed_frac, height = st["feed_frac"], st["height"]
    # Validate the law before stepping on it again. `scaling_law` grades
    # the arm's law after the fact; the tap's is graded DURING the search
    # because SR-837 measured it failing by 34x over one large move, and a
    # search that keeps stepping on a broken law spends 20-minute solves
    # walking the wrong way. A pass a height step produced grades THAT step
    # (above); the stale tap step before it is not re-graded here.
    broke = (_grade_tap_law(tap_steps, res, feed_frac)
             if st["last_knob"] != "height" else None)
    tap_stopped: str | None = None
    if broke:
        # On a fold, a broken law is not the end of the road: the
        # reachable taps are discrete, so probe the adjacent unvisited
        # segment as a fresh anchor instead of stopping (SR-1094).
        nxt = _record_law_break_cross(
            tap_steps, broke, t=st["t"], feed_frac=feed_frac, inner=inner,
            run=run, history=history, kw=kw, bounds=bounds)
        if nxt is not None:
            st.update(feed_frac=nxt, t=st["t"] + 1, last_knob="tap")
            return None
        tap_stopped = broke
    if budget_spent:
        return tap_stopped or "max_iter budget spent"

    arm = inner["arm_mm"]
    x_res = x_at_res(res)
    x_off = bool(hctl and x_res is not None and abs(x_res) > hctl["x_tol_ohm"])
    # Tap first, then height (SR-2272): the sweep measured the tap moving X
    # together with R, so R is centred before the height is read.
    if tap_stopped is None and not (x_off and match["r_within_tol"]):
        # Step the tap on its own law (SR-1094; bounded past the bar, SR-2292).
        arm, nxt, tap_stopped, anchor = _step_tap_on_pass(
            tap_steps, t=st["t"], feed_frac=feed_frac, inner=inner, run=run,
            match=match, height=height, match_target_db=match_target_db,
            bounds=bounds, kw=kw)
        if tap_stopped is None:
            st.update(arm=arm, feed_frac=nxt, t=st["t"] + 1, last_knob="tap",
                      probe_anchor=anchor)
            return None
    if not x_off:
        if not (hctl and tap_stopped and match.get("band_covered") is False):
            return tap_stopped
        # SR-2776: X is in tolerance and the band is not covered — the tap's
        # stop hands over to a height step for bandwidth, not for X.
        height, arm, stopped = _take_coverage_height_step(
            height_steps, x_points, hctl=hctl, t=st["t"], arm=arm,
            feed_frac=feed_frac, match=match, tap_stopped=tap_stopped, kw=kw,
            covered_frac=((inner.get("best") or {}).get("resonance") or {})
            .get("coverage", {}).get("covered_frac"))
    else:
        # The tap is centred (or cannot move) and X at the dip is the
        # residual: step the height on ΔX / slope.
        height, arm, stopped = _take_height_step(
            height_steps, x_points, hctl=hctl, f0_hz=f0_hz, t=st["t"],
            arm=arm, feed_frac=feed_frac, why=match["why"],
            tap_stopped=tap_stopped, kw=kw)
    if stopped:
        return stopped
    kw["height_mm"] = height
    st.update(arm=arm, height=height, last_knob="height")
    return None
