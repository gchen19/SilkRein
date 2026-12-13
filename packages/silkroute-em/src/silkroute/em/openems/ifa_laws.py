"""The tuning laws: the tap and scaling laws, the law-break crossing, tap steps, the match window
and joint cost.

Split out of :mod:`ifa` (SR-1834); re-exported there.
"""
from __future__ import annotations

import math

from .ifa_coverage import coverage_of_resonance, coverage_rank
from .ifa_geometry import (
    _MAX_TAP_STEP_FRAC,
    _MEANDER_LIMB_ETA,
    _TAP_FRAC_BOUNDS,
    _TAP_LAW_BREAK_RATIO,
    _meander_hidden_mm,
    _reachable_taps,
    meander_arm_mm,
)


def _usable_points(history: list, hidden_mm: float, height_mm: float) -> list:
    """``(effective_total, f_res, arm)`` for the history rows worth stepping on.

    Drops any row whose resonance did not come from the **series** mode — an
    ``argmin |S11|`` pinned to a window edge or an anti-resonance is not a
    measurement of the antenna, and SR-744's runaway is what fitting to them
    looks like. Rows recorded before the detector grew ``f_res_from`` are kept
    (``.get`` with no default), because an absent grade is not a bad one.
    """
    bad = {"argmin_s11_fallback", "im_z_anti_crossing"}
    out = []
    for h in history:
        if h.get("f_res_from") in bad or h.get("resonance_in_window") is False:
            continue
        arm, f = h.get("arm_mm"), h.get("f_res_hz")
        if arm is None or not f or f <= 0:
            continue
        # SR-2272: a row records the height it was solved at; the height knob
        # moves it between passes, so the law reads each row's own.
        total = arm - hidden_mm + float(h.get("height_mm", height_mm))
        if total > 0:
            out.append((total, float(f), float(arm)))
    return out

def _grade_tap_law(tap_steps: list, res: dict, feed_frac: float) -> str | None:
    """Grade the last tap step against what the solve actually measured.

    ``_scaling_law`` grades the arm's law after the fact; the tap's is graded
    **during** the search, because SR-837 measured it failing by 34× over one
    large move *and* by 5.7× over a capped one — a search that keeps stepping
    on a broken law spends 20-minute solves walking the wrong way.

    Records ``r_measured_ohm`` and ``law_ratio`` on the step in place, and
    returns a stop reason when the miss exceeds
    :data:`_TAP_LAW_BREAK_RATIO`, else ``None``.
    """
    if not tap_steps:
        return None
    pred = tap_steps[-1].get("r_predicted_ohm")
    meas = res.get("r_at_res_ohm")
    if not (pred and meas and meas > 0):
        return None
    ratio = max(pred / meas, meas / pred)
    tap_steps[-1]["r_measured_ohm"] = meas
    tap_steps[-1]["law_ratio"] = round(ratio, 2)
    if ratio <= _TAP_LAW_BREAK_RATIO:
        return None
    return (f"tap law broke: the step predicted R = {pred:.2f} ohm "
            f"at feed_frac={feed_frac:g} and the solve measured "
            f"{meas:.2f} ohm ({ratio:.1f}x). The sin^2 "
            f"tapped-resonator picture assumes the feed perturbs a "
            f"fixed current distribution; where it does not, the "
            f"step is a guess. Stopping rather than stepping again "
            f"on a law this run has just falsified")


#: Largest tap move the search takes AFTER the dB bar is met at f0 (SR-2292),
#: as a fraction of the arm. Past the bar the loop is centring R inside a
#: window it already stands in (SR-2192), so it has a matched board to lose and
#: takes a smaller hop than the pre-bar :data:`_MAX_TAP_STEP_FRAC`. SR-2192's own
#: case (E, R = 94.6 Ω) asked for 0.25 → 0.1797, a 0.07 move, inside this.
_POST_BAR_TAP_STEP_FRAC = 0.10
#: A post-bar tap probe whose ``|detuning|`` lands beyond this many tolerances
#: has jumped mode rather than nudged the one it was on (SR-2292: −1.0 % →
#: +14.8 % at tol 1.5 %).
_POST_BAR_DETUNE_JUMP = 3.0


def _post_bar_tap_step(step: dict, *, feed_frac: float, arm_mm: float,
                       height_mm: float) -> dict:
    """Bound a tap step taken while the bar is already met at f0 (SR-2292).

    SR-2192 keeps the tap stepping past the bar while ``|R − 50|`` is outside
    ``r_tol_ohm``. On the SR-744 fold (915 MHz, 4 limbs) that step from
    R = 36.4 Ω was a limb-boundary **segment cross**, 0.25 → 0.429: a fresh
    anchor on a different antenna, with no ``r_predicted_ohm`` for
    :func:`_grade_tap_law` to grade. It landed at 5.6 Ω on another mode
    (+14.8 %), the arm loop chased that mode to 107 mm, and the run spent its
    budget walking back — 8 solves where 2 had met the bar, and a 57 %
    scaling-law spread from the off-mode rows.

    So, past the bar: a segment cross is refused (``next_feed_frac`` None,
    ``post_bar_refused`` says why — the bar-met run stands), and any other
    step is capped at :data:`_POST_BAR_TAP_STEP_FRAC` with ``r_predicted_ohm``
    re-evaluated at the capped tap. A refused step passes through.
    """
    nxt = step.get("next_feed_frac")
    if nxt is None:
        return step
    if step.get("segment_cross"):
        return {**step, "next_feed_frac": None,
                "post_bar_refused": "segment_cross",
                "detail": (step["detail"] + " — REFUSED PAST THE BAR: "
                           "the bar is already met at f0, and a segment cross "
                           "is a different antenna, not a step toward 50 ohm "
                           "on this one; the bar-met run stands")}
    cap = _POST_BAR_TAP_STEP_FRAC
    capped = min(max(nxt, feed_frac - cap), feed_frac + cap)
    if abs(capped - nxt) <= 1e-9:
        return {**step, "post_bar": True}
    r_ref, total = step.get("r_ref_ohm"), arm_mm + height_mm
    r_pred = (round(r_ref * math.sin(0.5 * math.pi * capped * arm_mm / total)
                    ** 2, 2) if r_ref and total > 0 else None)
    return {**step, "next_feed_frac": round(capped, 5), "post_bar": True,
            "post_bar_capped": True, "r_predicted_ohm": r_pred,
            "detail": (step["detail"] + f" — POST-BAR CAP: "
                       f"{feed_frac:.4g} -> {capped:.4g}, at most {cap:g} of "
                       f"the arm once the bar is met")}


def _grade_post_bar_probe(anchor: dict, probe: dict, *, tol_pct: float,
                          z0: float = 50.0) -> str | None:
    """Grade the first solve after a post-bar tap step against the bar-met
    solve it left (SR-2292). ``anchor`` / ``probe`` are ``resonance`` dicts.

    Returns a reason to **revert** — the probe moved R away from ``z0``, or
    the detector found another feature (``f_res_from`` changed), or
    ``|detuning|`` jumped past :data:`_POST_BAR_DETUNE_JUMP` tolerances — or
    ``None`` when the step bought what it was taken for. The probe sits at the
    anchor's arm, so a miss is the tap's, and a step that did not help is not
    one to chase with the arm loop.
    """
    r0, r1 = anchor.get("r_at_res_ohm"), probe.get("r_at_res_ohm")
    det0, det1 = anchor.get("detuning_pct"), probe.get("detuning_pct")
    src0, src1 = anchor.get("f_res_from"), probe.get("f_res_from")
    if src0 and src1 and src0 != src1:
        return (f"the post-bar tap probe changed mode: f_res from {src0} -> "
                f"{src1}, detuning {det0:+.2f} % -> {det1:+.2f} %")
    if det1 is not None and abs(det1) > _POST_BAR_DETUNE_JUMP * tol_pct:
        return (f"the post-bar tap probe jumped off frequency: detuning "
                f"{det0:+.2f} % -> {det1:+.2f} % (beyond "
                f"{_POST_BAR_DETUNE_JUMP:g} x the {tol_pct:g} % tolerance)")
    if r0 is not None and r1 is not None and abs(r1 - z0) >= abs(r0 - z0):
        return (f"the post-bar tap probe moved R away from {z0:g} ohm: "
                f"{r0:.2f} -> {r1:.2f} ohm")
    return None


def _joint_cost(run: dict, tol_pct: float,
                match_target_db: float | None = None,
                band_hz: tuple | None = None) -> tuple:
    """Rank runs on the objective the caller stated (SR-837, SR-2193, SR-2192).

    **With a band** (``band_hz``), coverage of that band at the run's bar
    leads: the larger covered fraction first, then the shallower worst
    in-band point deeper, read from ``resonance.coverage`` (SR-2192). The
    match-at-f0 tuple below breaks ties — a band fully covered at −10 dB is
    what the brief asked for, and ranking resonance-at-f0 ahead of it is how
    the eval's LoRa run stopped at −10.21 dB with 902–906 MHz uncovered.

    **With a match bar**, a run that clears ``|S11| <= match_target_db`` *at
    f0* outranks every run that does not, whatever its detuning. The bar is
    the deliverable: a geometry on f0 to 0.0 % that reflects −1.6 dB is not an
    antenna, and ranking "on frequency" ahead of "matched" is how the eval's
    LTE-low run shipped exactly that board over a −10.07 dB iterate sitting in
    the same history (SR-2193). Among runs that clear the bar: on frequency
    (``|detuning| <= tol_pct``) first, then the deeper match, then the
    detuning. Among runs that miss it: the deepest |S11| at f0 — the one
    nearest the bar — then the detuning.

    **Without a bar** (arm-only mode) the objective is the resonance: on
    frequency first, then the detuning, which is the ordering by detuning.

    A tuple, not a scalar, and deliberately: once a run has cleared the bar
    the only thing that separates it from another is the detuning, then the
    margin. Blending them into one number needs a weight nobody can defend.
    """
    res = run["resonance"]
    det = abs(res["detuning_pct"])
    on_freq = 0 if det <= tol_pct else 1
    lead = (coverage_rank(coverage_of_resonance(res))
            if band_hz is not None else ())
    if match_target_db is None:
        return (*lead, on_freq, det)
    s11 = round(res["s11_at_f0_db"], 2)
    if s11 <= match_target_db:
        return (*lead, 0, on_freq, s11, det)
    return (*lead, 1, s11, det)


def match_window_ohm(match_target_db: float = -10.0,
                     z0: float = 50.0) -> tuple:
    """The purely-real ``R`` window that clears ``|S11| <= match_target_db``.

    ``|S11| = |R − z0| / (R + z0)``, so the target return loss is not a target
    *resistance* — it is an interval, and a wide one: at −10 dB on a 50 Ω port
    it runs **26.0 to 96.2 Ω**, a factor of 3.7.

    ⚠ **This distinction is load-bearing and getting it wrong understates what
    the tap can do by a long way.** A tap whose reachable ceiling is 31.7 Ω
    looks hopeless against "match to 50 Ω" and is in fact a **−13.2 dB** match.
    :func:`_tap_step` aims at ``z0`` because that is the centre of the window
    and the best place to stand, but it declares failure only against the
    window's *lower edge*.
    """
    rho = 10.0 ** (match_target_db / 20.0)
    if not 0.0 < rho < 1.0:
        msg = f"match_target_db must be < 0 dB, got {match_target_db}"
        raise ValueError(msg)
    return (z0 * (1.0 - rho) / (1.0 + rho), z0 * (1.0 + rho) / (1.0 - rho))


def _cross_on_law_break(*, arm_mm: float, tap_arc_mm: float | None,
                        meander: dict | None, trace_width_mm: float,
                        visited_arcs: list, bounds: tuple) -> dict | None:
    """After a WITHIN-segment tap-law break on a fold, the next probe is the
    adjacent UNVISITED reachable segment, as a fresh anchor (SR-1094).

    The n8/a4 acceptance case measured why the plain stop is wrong here: R
    fell 13.0 → 4.0 Ω across one segment (a 4.3× law miss) while the segment
    beyond read 110 Ω — the landscape is law-free but the reachable set is
    DISCRETE and small, so the honest search probes the next segment with no
    prediction rather than giving up with most of its budget unspent. Outward
    first (toward the open end, where the ideal picture and the measured
    110 Ω both point), inward when outward is exhausted; ``None`` when every
    reachable segment has been visited — then the break stands as the stop.
    """
    if not meander or tap_arc_mm is None:
        return None
    fold = meander_arm_mm(arm_mm, trace_width_mm,
                          n_limbs=int(meander["n_limbs"]),
                          amplitude_mm=float(meander["amplitude_mm"]))
    reach = _reachable_taps(int(meander["n_limbs"]),
                            float(meander["amplitude_mm"]),
                            fold["pitch_mm"], trace_width_mm)
    eps = 1e-3
    def _holds(seg, arc):
        return seg[2] - eps <= arc <= seg[3] + eps
    visited = [seg for seg in reach
               if any(_holds(seg, a) for a in visited_arcs if a is not None)]
    cur_arc = float(tap_arc_mm)
    lo, hi = float(bounds[0]), float(bounds[1])
    outward = [seg for seg in reach
               if seg[2] > cur_arc + eps and seg not in visited]
    inward = [seg for seg in reversed(reach)
              if seg[3] < cur_arc - eps and seg not in visited]
    for seg, entry in ([(sg, sg[2]) for sg in outward]
                       + [(sg, sg[3]) for sg in inward]):
        ff = entry / arm_mm
        if lo - 1e-9 <= ff <= hi + 1e-9:
            return {"next_feed_frac": round(min(max(ff, lo), hi), 5),
                    "segment_cross": True,
                    "segment_arc_mm": [round(seg[2], 4), round(seg[3], 4)],
                    "r_predicted_ohm": None,
                    "r_ref_ohm": None, "r_ceiling_ohm": None,
                    "saturated": False, "clamped": False,
                    "step_capped": False,
                    "detail": (
                        f"SEGMENT CROSS after a within-segment law break"
                        f": the sin² law just measured wrong on "
                        f"[{cur_arc:.2f}] mm's segment, so its prediction "
                        f"cannot pick the next tap — probing the adjacent "
                        f"unvisited reachable segment at {entry:.2f} mm as a "
                        f"FRESH anchor instead of stopping with budget "
                        f"unspent")}
    return None


def _record_law_break_cross(tap_steps: list, broke: str, *, t: int,
                            feed_frac: float, inner: dict, run: dict,
                            history: list, kw: dict,
                            bounds: tuple) -> float | None:
    """Record a :func:`_cross_on_law_break` escalation as a tap step and hand
    back the tap to probe, or ``None`` when the break must stand as the stop
    (straight arm, or every reachable segment visited)."""
    cross = _cross_on_law_break(
        arm_mm=inner["arm_mm"],
        tap_arc_mm=run.get("layout", {}).get("feed_arc_mm"),
        meander=kw.get("meander"),
        trace_width_mm=kw.get("trace_width_mm", 0.6),
        visited_arcs=[h.get("feed_arc_mm") for h in history],
        bounds=bounds)
    if cross is None:
        return None
    tap_steps.append({"tap_iter": t, "feed_frac": feed_frac,
                      "arm_mm": inner["arm_mm"], "after_law_break": broke,
                      **cross})
    return cross["next_feed_frac"]


def _limb_bound_tap_step(step: dict, *, feed_frac: float, arm_mm: float,
                         height_mm: float, tap_arc_mm: float | None,
                         meander: dict | None,
                         trace_width_mm: float) -> dict:
    """Bound a :func:`_tap_step` move to the reachable segment the tap is ON
    (issue SR-1094).

    On a folded arm the reachable taps are disjoint arcs (:func:`_reachable_taps`),
    and the ``sin²(βℓ)`` law has nothing to say ACROSS a limb boundary:
    MEASURED on the 868 MHz ``n_limbs=8, amplitude=4`` fold, a ``feed_frac``
    0.25 → 0.40 request snapped the tap from the 20 mm segment to the 43 mm
    one — a different antenna (+40.8 % in frequency, 13 → 111 Ω) — and SR-837's
    in-flight guard stopped the search unmatched after two more wasted solves.

    Three outcomes, in order:

    * the wanted arc stays inside the current segment — the step passes
      through untouched (the law is local, and this is its locality);
    * the segment has room left toward the want — the step is **clamped to
      the segment edge** (``limb_bounded``), with ``r_predicted_ohm``
      re-evaluated at the clamped arc so the in-flight grading judges the
      move actually taken;
    * the tap is already AT that edge — the step becomes a **deliberate
      segment cross** (``segment_cross``) to the NEAR edge of the adjacent
      reachable segment in the wanted direction, and ``r_predicted_ohm`` is
      dropped: a different segment is a fresh bracket, not a ``sin²``
      extrapolation, so the law guard must anchor on its measurement instead
      of grading a prediction the law never claimed to make.

    A straight arm (``meander`` falsy) and a refused step
    (``next_feed_frac is None``) pass through untouched.
    """
    if not meander or step.get("next_feed_frac") is None:
        return step
    fold = meander_arm_mm(arm_mm, trace_width_mm,
                          n_limbs=int(meander["n_limbs"]),
                          amplitude_mm=float(meander["amplitude_mm"]))
    reach = _reachable_taps(int(meander["n_limbs"]),
                            float(meander["amplitude_mm"]),
                            fold["pitch_mm"], trace_width_mm)
    cur_arc = (float(tap_arc_mm) if tap_arc_mm is not None
               else feed_frac * arm_mm)
    # The segment the tap actually sits on — nearest by arc, exactly as
    # ``snap_tap`` placed it.
    def _dist(seg):
        a_lo, a_hi = seg[2], seg[3]
        return abs(min(max(cur_arc, a_lo), a_hi) - cur_arc)
    idx = min(range(len(reach)), key=lambda i: _dist(reach[i]))
    a_lo, a_hi = reach[idx][2], reach[idx][3]
    want_arc = step["next_feed_frac"] * arm_mm
    eps = 1e-3
    if a_lo - eps <= want_arc <= a_hi + eps:
        return step
    outward = want_arc > a_hi
    edge = a_hi if outward else a_lo
    if abs(cur_arc - edge) > eps:
        # Room left on this segment: walk to its edge and re-measure there.
        # The law is trusted WITHIN the segment, so the prediction is
        # re-evaluated at the arc actually taken — the in-flight guard then
        # grades the move made, not the move wanted.
        ff = min(max(edge / arm_mm, 0.0), 1.0)
        r_ref = step.get("r_ref_ohm")
        r_pred = None
        if r_ref:
            total = arm_mm + height_mm
            r_pred = round(r_ref * math.sin(
                0.5 * math.pi * (ff * arm_mm) / total) ** 2, 2)
        bounded = {**step, "next_feed_frac": round(ff, 5),
                   "r_predicted_ohm": r_pred,
                   "limb_bounded": True,
                   "wanted_arc_mm": round(want_arc, 4),       # SR-2381
                   "segment_arc_mm": [round(a_lo, 4), round(a_hi, 4)],
                   "detail": (step["detail"] +
                              f" — LIMB-BOUNDED: the wanted arc "
                              f"{want_arc:.2f} mm leaves the reachable "
                              f"segment [{a_lo:.2f}, {a_hi:.2f}] mm; clamped "
                              f"to its edge at {edge:.2f} mm")}
        return bounded
    # At the edge already: cross to the adjacent reachable segment, at its
    # near edge, as a fresh anchor.
    nxt = None
    if outward:
        for seg in reach[idx + 1:]:
            if seg[3] > a_hi + eps or seg[2] > a_hi + eps:
                nxt = seg
                break
        entry = nxt[2] if nxt else None
    else:
        for seg in reversed(reach[:idx]):
            if seg[2] < a_lo - eps or seg[3] < a_lo - eps:
                nxt = seg
                break
        entry = nxt[3] if nxt else None
    if nxt is None:
        return {**step, "next_feed_frac": None, "limb_bounded": True,
                "wanted_arc_mm": round(want_arc, 4),
                "segment_arc_mm": [round(a_lo, 4), round(a_hi, 4)],
                "detail": (step["detail"] +
                           f" — LIMB-BOUNDED: the tap sits at the "
                           f"{'outer' if outward else 'inner'} end of the "
                           f"last reachable segment "
                           f"[{a_lo:.2f}, {a_hi:.2f}] mm; no segment lies "
                           f"beyond it to cross to")}
    ff = min(max(entry / arm_mm, 0.0), 1.0)
    crossed = {**step, "next_feed_frac": round(ff, 5),
               "segment_cross": True,
               "wanted_arc_mm": round(want_arc, 4),
               "segment_arc_mm": [round(nxt[2], 4), round(nxt[3], 4)],
               "r_predicted_ohm": None,
               "detail": (step["detail"] +
                          f" — SEGMENT CROSS: the tap exhausted "
                          f"[{a_lo:.2f}, {a_hi:.2f}] mm; crossing to the "
                          f"adjacent reachable segment at {entry:.2f} mm as "
                          f"a FRESH anchor (a different segment is a "
                          f"different antenna — the sin² law is not graded "
                          f"across the boundary)")}
    return crossed


def _tap_step(feed_frac: float, arm_mm: float, height_mm: float,
              r_ohm: float, *, z0: float = 50.0,
              match_target_db: float = -10.0,
              bounds: tuple = _TAP_FRAC_BOUNDS) -> dict:
    """One law-driven step of the feed tap, from the measured ``R`` at
    resonance toward ``z0``.

    The tapped shorted resonator: current is maximum at the short and zero at
    the open end, so a tap at electrical distance ``ℓ`` from the short sees

        ``R_in(ℓ) = R_ref · sin²(π/2 · ℓ / (L+H))``

    with ``R_ref`` the resistance referred to the current maximum (the quantity
    that is a property of the *radiator*, not of where it is fed). One measured
    ``(ℓ₀, R₀)`` fixes ``R_ref``, and inverting for ``R_in = z0`` gives the step
    directly — the same shape of move as the arm's ``1/(L+H)`` correction, and
    for the same reason: a step on a law beats a step on a gradient when each
    evaluation is a full FDTD solve.

    ⚠ **The inversion can be impossible, and that is the useful outcome.**
    ``sin²`` is bounded, so ``R_ref`` is a hard ceiling on what the tap can
    reach. When the ceiling falls below :func:`match_window_ohm`'s lower edge
    the antenna cannot be matched by moving the tap **at any budget**, and the
    loop says so instead of walking the tap into its bound and reporting a bare
    failure to converge. That is the sub-GHz case SR-837 is about: an electrically
    tiny counterpoise gives a small ``R_ref``, and no feed position fixes it.

    ⚠ **Do not test the ceiling against ``z0``.** The match target is a window
    (26–96 Ω at −10 dB), not a point; testing against 50 Ω would call a −13 dB
    match impossible. Between the two the step is *clamped* to the tap bound
    rather than abandoned, and ``clamped`` says which happened.

    ⚠⚠ **The law is LOCAL, and that is measured, not assumed.** SR-837 spent a
    solve falsifying its own extrapolation. At 868 MHz on a 60 × 90 mm
    counterpoise with the arm tuned to 71.15 mm, one point at ``feed_frac=0.25``
    (``R = 3.147 Ω``) extrapolated to ``R(0.85) = 21.99 Ω``. The measured value
    at ``feed_frac=0.85`` was **0.644 Ω** — 34× low, and *falling* where the law
    says rising:

    ====== ============ ============== ==============
    tap    predicted R  measured R     f_res
    ====== ============ ============== ==============
    0.25   —            3.147 Ω        873.3 MHz
    0.85   21.99 Ω      **0.644 Ω**    1005.7 MHz
    ====== ============ ============== ==============

    The ``sin²`` picture assumes the feed is a *perturbation* on a fixed current
    distribution. At 80 % of the arm it is not: the tap restructures the mode
    (the resonance moved **+15.9 %**), the stub beyond the tap stops being the
    radiator, and the referred ``R_ref`` collapses from 24.5 Ω to 0.72 Ω.

    ⚠⚠⚠ **It is not local either — the cap does not rescue the law, it only
    bounds the damage.** A second solve took the step the cap actually allows,
    at ``height_mm=10`` on the same counterpoise, ``arm=72.2421``:

    ====== ============ ============== ================
    tap    predicted R  measured R     f_res
    ====== ============ ============== ================
    0.25   —            5.997 Ω        847.1 MHz
    0.40   14.15 Ω      **80.244 Ω**   1128.4 MHz
    0.85   —            1.605 Ω        1068.4 MHz
    ====== ============ ============== ================

    A ``Δtap`` of exactly :data:`_MAX_TAP_STEP_FRAC` missed by **5.7×, high** —
    where the 3.4× extrapolation missed by 34×, low. The law is wrong in both
    directions at both scales, so treat every step as a *probe to be
    re-measured*, never as a predicted landing point. That is what the in-flight
    grading is for (>3× miss ⇒ ``tap law broke``); it fires on this very point.

    What the cap **is** worth is measured too, and it is not small: the
    uncapped search at ``height_mm=10`` jumped 0.25 → 0.85 in one move, landed
    on 1.6 Ω, and from there computed a ceiling of 2.4 Ω — declaring the
    geometry ``saturated`` / "radiation-resistance limited". One *capped* step
    from the same anchor reaches **80 Ω**. The cap turned a false refusal into a
    matchable measurement.

    ⚠ **So ``saturated`` is NOT a conservative verdict.** An earlier reading of
    the h = 5 mm data said it was — the ceiling there came out optimistic
    (22.0 Ω predicted vs 0.64 Ω measured), which would make refusal always
    safe. The h = 10 mm point above is the counter-example: a ceiling computed
    from one bad anchor refused an antenna whose tap reaches 80 Ω. The ceiling
    errs in **both** directions, so ``saturated`` is a *reported extrapolation*
    to re-measure, not a proof of impossibility — and equally, a ceiling above
    the window is not a promise of a match.

    Returns ``{next_feed_frac, r_ref_ohm, r_ceiling_ohm, saturated, clamped,
    step_capped, r_predicted_ohm, detail}``; ``next_feed_frac`` is ``None`` only
    when no step is available at all.
    """
    lo, hi = float(bounds[0]), float(bounds[1])
    total = arm_mm + height_mm
    ell = feed_frac * arm_mm
    s0 = math.sin(0.5 * math.pi * ell / total) if total > 0.0 else 0.0
    if s0 <= 0.0 or r_ohm is None or r_ohm <= 0.0 or total <= 0.0:
        return {"next_feed_frac": None, "r_ref_ohm": None,
                "r_ceiling_ohm": None, "saturated": False, "clamped": False,
                "detail": (f"no usable tap step from r_at_res_ohm={r_ohm} at "
                           f"feed_frac={feed_frac:g} — a non-positive "
                           f"resistance is a rig problem, not a match problem")}
    r_ref = r_ohm / (s0 * s0)
    # The reachable ceiling is at the tap bound, not at sin = 1: the tap cannot
    # walk past `hi` of the arm without running into the open end.
    s_hi = math.sin(0.5 * math.pi * (hi * arm_mm) / total)
    r_ceiling = r_ref * s_hi * s_hi
    r_lo, _r_hi_win = match_window_ohm(match_target_db, z0)

    if r_ceiling < r_lo:
        return {"next_feed_frac": None, "r_ref_ohm": round(r_ref, 2),
                "r_ceiling_ohm": round(r_ceiling, 2), "saturated": True,
                "clamped": False,
                "detail": (
                    f"tap saturated: R_ref = {r_ref:.1f} ohm refers the "
                    f"measured {r_ohm:.2f} ohm to the current maximum, so the "
                    f"most the tap can reach at feed_frac={hi:g} is "
                    f"{r_ceiling:.1f} ohm — below the {r_lo:.1f} ohm lower edge "
                    f"of the {match_target_db:g} dB window on a {z0:g} ohm "
                    f"port. That points at RADIATION RESISTANCE (a bigger "
                    f"counterpoise or more height) rather than the feed — but "
                    f"it is an EXTRAPOLATION FROM THIS ONE POINT, and an earlier study "
                    f"measured it wrong in both directions (34x low at a 3.4x "
                    f"tap move, 5.7x high at a capped one). If this anchor's R "
                    f"is itself small, re-measure one capped step away before "
                    f"believing it: at height 10 mm that turned a 2.4 ohm "
                    f"'saturated' ceiling into a measured 80 ohm")}

    target = s0 * math.sqrt(z0 / r_ohm)
    clamped = bool(target >= s_hi)
    ell_next = (2.0 * total / math.pi) * math.asin(min(target, 1.0 - 1e-12))
    ff_want = min(max(ell_next / arm_mm, lo), hi)
    # Cap the move so the step stays inside the regime where the law holds —
    # the extrapolation was measured wrong by 34x over a 3.4x tap move (SR-837).
    ff_next = min(max(ff_want, feed_frac - _MAX_TAP_STEP_FRAC),
                  feed_frac + _MAX_TAP_STEP_FRAC)
    ff_next = min(max(ff_next, lo), hi)
    step_capped = bool(abs(ff_next - ff_want) > 1e-9)
    r_pred = r_ref * math.sin(0.5 * math.pi * ff_next * arm_mm / total) ** 2
    return {"next_feed_frac": round(ff_next, 5),
            "r_ref_ohm": round(r_ref, 2),
            "r_ceiling_ohm": round(r_ceiling, 2),
            "saturated": False,
            "clamped": clamped,
            "step_capped": step_capped,
            "r_predicted_ohm": round(r_pred, 2),
            "detail": (
                f"tap {feed_frac:.4g} -> {ff_next:.4g} to lift R {r_ohm:.2f} "
                f"-> {r_pred:.1f} ohm (aiming {z0:g}, R_ref = {r_ref:.1f} ohm"
                + (f", STEP CAPPED at {_MAX_TAP_STEP_FRAC:g}/iteration from a "
                   f"wanted {ff_want:.4g} — the sin^2 law is local"
                   if step_capped else "")
                + (f", CLAMPED at the {hi:g} tap bound; the window's lower "
                   f"edge is {r_lo:.1f} ohm so this can still match"
                   if clamped else "") + ")")}


def _tap_law(history: list, height_mm: float) -> dict:
    """Is ``R_in / sin²(π/2 · ℓ/(L+H))`` constant across the visited taps?

    The tap's falsifiable statement, and the exact counterpart of
    :func:`_scaling_law`: if the tapped-resonator picture is right, every
    visited ``(feed_frac, arm, R)`` point refers back to the **same**
    ``R_ref``. Reported as the spread of ``R_ref`` in percent of its mean,
    alongside the mean itself — which is the number that says whether 50 Ω was
    ever reachable.

    Needs two distinct taps to say anything; with fewer it returns ``ok: None``
    rather than a number that is true by construction. That is why the
    **arm-only** mode reports ``ok: None`` here: it never moves the tap, so it
    has no evidence either way, and inventing a verdict from one point is how a
    report stops being falsifiable.
    """
    pts = []
    for h in history:
        ff, arm, r = h.get("feed_frac"), h.get("arm_mm"), h.get("r_at_res_ohm")
        if ff is None or arm is None or r is None or r <= 0:
            continue
        total = arm + float(h.get("height_mm", height_mm))   # SR-2272
        # `l` is the tap's ARC LENGTH along the conductor, which on a folded
        # arm is not `feed_frac x arm` — the tap was snapped to copper it can
        # reach (SR-991). Falls back to the product for histories recorded
        # before that was tracked, and for straight arms the two are equal.
        ell = h.get("feed_arc_mm")
        if ell is None:
            ell = ff * arm
        s = math.sin(0.5 * math.pi * ell / total)
        if s > 0:
            pts.append((round(float(ff), 6), r / (s * s)))
    if len({ff for ff, _ in pts}) < 2:
        # Two ways to get here, and they mean opposite things — say so rather
        # than pick one. MEASURED (SR-837, 868 MHz, 60 x 90 mm): the 2-D search
        # saturated on its first tap step and reported this branch, and a
        # message that only mentioned arm-only tuning read as a mode error.
        r_ref = round(pts[0][1], 2) if pts else None
        return {"ok": None, "n_points": len(pts),
                "r_ref_ohm": r_ref,
                "detail": (
                    "needs >= 2 distinct feed_frac values and the tap never "
                    "moved: either arm-only tuning (which never moves it) or a "
                    "2-D search that saturated on its first step. Check "
                    "`tap_steps` / `stop_reason` — with one point R_ref is "
                    f"assumed, not fitted (single-point R_ref = {r_ref} ohm)")}
    refs = [v for _, v in pts]
    mean = sum(refs) / len(refs)
    spread = (max(refs) - min(refs)) / mean * 100.0 if mean else float("inf")
    r_lo, r_hi = match_window_ohm(-10.0)
    return {
        "ok": spread <= 25.0,
        "n_points": len(pts),
        "r_ref_ohm": round(mean, 2),
        "r_ref_spread_pct": round(spread, 2),
        # Against the WINDOW's lower edge, not against 50 ohm — see
        # `match_window_ohm`. A ceiling of 31.7 ohm is a -13 dB match.
        "match_window_ohm": [round(r_lo, 2), round(r_hi, 2)],
        "tap_can_reach_the_window": bool(mean >= r_lo),
        "detail": (f"R_ref = R_in / sin^2(pi/2 . l/(L+H)) varies "
                   f"{spread:.1f} % across {len(pts)} solves (tapped-resonator "
                   f"law: constant; <= 25 % is the bar, looser than the arm's "
                   f"5 % because R is read at a fallback-detected resonance "
                   f"until the antenna matches). Mean R_ref = {mean:.1f} ohm "
                   f"is the ceiling the tap can reach; the -10 dB window is "
                   f"{r_lo:.1f}-{r_hi:.1f} ohm"),
    }


def _scaling_law(history: list, height_mm: float,
                 meander: dict | None = None,
                 eta: float = _MEANDER_LIMB_ETA) -> dict:
    """Is ``f_res × (L_eff + H)`` constant across the tuner's iterates?

    The quarter-wave condition in one testable sentence. Reported as the
    spread of the product, in percent of its mean. Needs two distinct arm
    lengths to say anything; with fewer it returns ``ok: None`` rather than a
    number that would be true by construction.

    ``L_eff`` is the plain arm for a straight radiator and
    :func:`meander_effective_arm_mm` for a folded one (SR-836) — **the same law,
    measured on the length the antenna actually resonates on.** That is the
    whole claim the meander correction rests on, so grading it here is what
    makes the correction falsifiable rather than merely fitted: if the product
    still drifts once the limb copper is discounted, ``η`` is wrong and the
    report says so.

    Points whose resonance came from a band edge or an anti-resonance are
    **dropped, not averaged in** — SR-744's 58.2 % spread is mostly those, and a
    law graded against detector artefacts grades the detector.
    """
    hidden = _meander_hidden_mm(meander, eta)
    usable = _usable_points(history, hidden, height_mm)
    dropped = len(history) - len(usable)
    pts = [(t, f) for t, f, _a in usable]
    uniq = {round(t, 6) for t, _ in pts}
    if len(uniq) < 2:
        return {"ok": None, "n_points": len(pts), "dropped_points": dropped,
                "detail": ("needs >= 2 distinct arm lengths measured at a "
                           "real series resonance"
                           + (f" ({dropped} point(s) dropped as band-edge or "
                              f"anti-resonance artefacts)" if dropped else ""))}
    prods = [t * f for t, f in pts]
    mean = sum(prods) / len(prods)
    spread = (max(prods) - min(prods)) / mean * 100.0 if mean else float("inf")
    which = "L+H" if not hidden else "L_eff+H"
    return {
        "ok": spread <= 5.0,
        "n_points": len(pts),
        "dropped_points": dropped,
        "product_spread_pct": round(spread, 3),
        "mean_product_mm_hz": mean,
        "meander_hidden_mm": round(hidden, 4),
        "detail": (f"f_res x ({which}) varies {spread:.2f} % across "
                   f"{len(pts)} solves (quarter-wave law: constant; "
                   f"<= 5 % is the bar)"
                   + (f"; L_eff discounts {hidden:.2f} mm of limb copper "
                      f"(eta={eta:g})" if hidden else "")
                   + (f"; {dropped} point(s) dropped as artefacts"
                      if dropped else "")),
    }
