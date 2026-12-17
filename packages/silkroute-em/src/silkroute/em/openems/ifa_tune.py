"""Tuning: the arm step and loop, the folded start, arm-only / arm-and-tap tuning, the verdict-mesh
polish, and ``tune_ifa``.

Split out of :mod:`ifa` (SR-1834); re-exported there.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

from .farfield import lambda0_mm
from .ifa_coverage import coverage_of_resonance, describe_coverage
from .ifa_depth import depth_capped_height_max
from .ifa_geometry import (
    _ARM_EXPONENT_BOUNDS,
    _ARM_LAW_BREAK_RATIO,
    _MAX_ARM_STEP_FRAC,
    _MEANDER_LIMB_ETA,
    _MIN_MEANDER_GAP_MM,
    _MIN_USABLE_EXPONENT,
    _TAP_FRAC_BOUNDS,
    _meander_hidden_mm,
    ifa_dimensions_mm,
)
from .ifa_height import (
    X_TOL_OHM_DEFAULT,
    grade_height_step,
    height_law,
    x_at_res,
)
from .ifa_laws import (
    _grade_post_bar_probe,
    _joint_cost,
    _scaling_law,
    _tap_law,
    _usable_points,
)
from .ifa_lumped_match import apply_lumped_match, real_part_kw, verify_lumped_match
from .ifa_search import _advance_search, _height_control, _record_height_verdict
from .ifa_sim import carry_mask_basis, simulate_ifa
from .ifa_tap_floor import arm_floor_mm, arm_floor_why
from .ifa_tap_reach import apply_tap_reach
from .workdir import refusal_of

#: ``simulate_ifa``'s own sweep window, pinned here for :func:`_sweep_grid`
#: (a test holds them equal to the signature defaults, the SR-1345 pattern).
_SWEEP_DEFAULTS = {"band_span": 0.4, "n_band": 201}
#: The most points the tuner will ask of one solve's DFT. A sweep point costs
#: a DFT of the recorded port signals, not FDTD time, so this is generous.
_N_BAND_CAP = 4001
#: How far ``R`` at resonance may sit from the port's 50 Ω before the tap
#: loop keeps stepping although the dB bar at f0 is met (SR-2192). The −10 dB
#: window is 26–96 Ω, so a bar alone lets R stop anywhere in it; the eval's
#: LoRa run stopped at 94.6 Ω with a 22 MHz band. 10 Ω is |S11| ≈ −20 dB on
#: a purely real Z — well inside any bar, so the loop stops once it is there.
R_TOL_OHM_DEFAULT = 10.0


def _sweep_grid(tol_pct: float, band_span: float, n_band: int) -> dict:
    """The sweep grid a ``tol_pct`` needs, and the point count that gives it
    (SR-2198). ``f_res`` is read off the sweep grid — ``linspace(f0(1−span),
    f0(1+span), n_band)`` — so its resolution is ``2·span/(n_band−1)`` of f0:
    0.40 % at the defaults, and the eval tuned to 0.3 % on it and bisected
    three arms that all read the same grid point. The grid is placed at or
    below ``tol_pct/2`` by raising ``n_band``; that is a longer DFT of the
    same time series, not a longer solve."""
    requested = int(n_band)
    need = math.ceil(400.0 * float(band_span) / float(tol_pct)) + 1
    used = min(max(requested, need), _N_BAND_CAP)
    grid_pct = 200.0 * float(band_span) / (used - 1)
    return {"n_band_requested": requested, "n_band": used,
            "raised": used > requested, "capped": need > _N_BAND_CAP,
            "sweep_grid_pct": round(grid_pct, 4),
            "resolves_tol": grid_pct <= float(tol_pct) / 2.0 + 1e-12}


def _apply_sweep_grid(kw: dict, tol_pct: float) -> dict:
    """Size the sweep for ``tol_pct`` and write it into the solve kwargs."""
    grid = _sweep_grid(tol_pct,
                       kw.get("band_span", _SWEEP_DEFAULTS["band_span"]),
                       kw.get("n_band", _SWEEP_DEFAULTS["n_band"]))
    kw["n_band"] = grid["n_band"]
    return grid


def _mesh_plateau(history: list, run: dict, *, f0_hz: float, kw: dict,
                  tol_pct: float, best: dict) -> str | None:
    """SR-2198: a different arm that reads the SAME ``f_res`` (within half a
    sweep bin) is an arm step the mesh did not resolve — the copper end moved
    less than the cell can represent, so the solve is a repeat and so would
    every bisection after it. MEASURED: A run 5 (1.5 mm trace, tol 0.3 %)
    bisected 18.911 / 18.928 / 18.937 mm and read 2471.051 MHz three times,
    spending the budget on identical measurements. Returns the stop reason,
    or ``None`` when the latest solve is new information."""
    arm_used = run["dims"]["arm_mm"]
    f_res = run["resonance"]["f_res_hz"]
    grid_hz = (2.0 * float(kw.get("band_span", _SWEEP_DEFAULTS["band_span"]))
               * f0_hz / max(int(kw.get("n_band", _SWEEP_DEFAULTS["n_band"])) - 1, 1))
    twin = next((h for h in history[:-1]
                 if abs(h["arm_mm"] - arm_used) > 1e-6
                 and abs(h["f_res_hz"] - f_res) < 0.5 * grid_hz), None)
    if twin is None:
        return None
    history[-1]["mesh_limited"] = True     # the row that repeated, for callers
    cell = (run.get("setup") or {}).get("res_fine_mm")
    return (f"mesh-limited: arms {twin['arm_mm']:.4f} and {arm_used:.4f} mm "
            f"({abs(twin['arm_mm'] - arm_used) * 1e3:.0f} µm apart) read the "
            f"same f_res {f_res / 1e6:.3f} MHz"
            + (f" on a {cell:g} mm cell" if cell else "")
            + f" — the arm step is below what the mesh resolves, so "
            f"tol_pct={tol_pct:g} cannot be reached on this rig; the best "
            f"solve is {abs(best['resonance']['detuning_pct']):.2f} % off. "
            f"Polish on a finer cell, or accept it")


def _resolution(result: dict, grid: dict, tol_pct: float) -> dict:
    """The ``resolution`` block: the sweep grid used, the cell, and whether
    the tune stopped on a mesh plateau (SR-2198)."""
    return {**grid, "tol_pct": tol_pct,
            "res_fine_mm": (result["best"].get("setup") or {}).get("res_fine_mm"),
            "mesh_limited": bool(result.get("mesh_limited"))}


#: The mesh a SR-767 verdict is made on: ``antenna_gate.RECIPE_DEFAULTS
#: ["resolution_mm"]`` for the copper and ``mesh.py``'s 5× rule for the
#: background. Pinned here (not imported) so the tuner does not depend on the
#: gate; ``test_openems_ifa`` asserts the two stay equal.
VERDICT_MESH_RES_FINE_MM = 0.30
VERDICT_MESH_RES_BG_MM = 1.5
#: SR-2274: the verdict cell is ``max(0.30 mm, λ0/420)`` — the floor above
#: 2.38 GHz, the wavelength below it (0.78 mm at 915 MHz) — because a
#: 0.30 mm cell on a sub-GHz board is 22-26 M cells against the 12 M budget
#: (E-1's polish was refused at 22.2 M, SR-2184). Pinned beside the gate's
#: ``CELL_LAMBDA_FRAC``; ``test_openems_2274_gate_cell_rule`` asserts equality.
VERDICT_MESH_LAMBDA_FRAC = 420


def verdict_mesh_for(f0_hz: float) -> dict:
    """The SR-767 verdict mesh at ``f0_hz`` (SR-2274): the cell the gate will
    read this board on and the gate mesher's 5× background, so a polish
    finishes on the SAME mesh at every band, not only at 2.4 GHz."""
    cell = max(VERDICT_MESH_RES_FINE_MM,
               lambda0_mm(f0_hz) / VERDICT_MESH_LAMBDA_FRAC)
    return {"res_fine_mm": round(cell, 4), "res_bg_mm": round(5.0 * cell, 4)}

#: SR-2189 — the tuner's resonance is RIG-DEPENDENT, and the fine mesh is the
#: axis above ~2 GHz (the background was the axis at sub-GHz, SR-1127). Measured
#: on the 2026-10-21 eval boards, same copper re-meshed (LIMITATIONS, "openEMS
#: antenna tuner vs gate"): the resonance read on a cell of ``w`` mm sits below
#: the 0.30 mm reading by ``k × (w − 0.30) / (L + H)`` with ``k`` between
#: 0.4 (2.44 GHz, 1.5 → 0.3 mm on a 23.8 mm resonator: +2.2 %) and 1.0
#: (5.5 GHz, 0.5 → 0.3 mm on 12.4 mm: +1.6 %) — the curve is concave, so the
#: last 0.2 mm costs more per mm than the first. A band, not a correction:
#: SR-1127 showed no constant pre-compensates, and the fix is to FINISH on the
#: verdict mesh (``polish_res_fine_mm``). The band's high end is what gates
#: ``exceeds_tol``.
MESH_BIAS_SLOPE_RANGE = (0.4, 1.0)


def _min_buildable_arm_mm(meander: dict | None, trace_width_mm: float) -> float:
    """Shortest arm this fold can still be built at.

    The tuner *walks the arm*, and a fold that is fine at 100 mm can be
    unbuildable at 70 mm: ``span`` shrinks with the arm, ``pitch = span /
    n_limbs`` shrinks with it, and the limb-to-limb gap hits
    :data:`_MIN_MEANDER_GAP_MM` — at which point :func:`meander_arm_mm` refuses.
    Refusing is right; discovering it as an exception three solves into a tune
    is not, so the step clamps here instead.
    """
    if not meander:
        return 0.0
    n = float(meander["n_limbs"])
    amp = float(meander["amplitude_mm"])
    # span must satisfy span/n - trace_width >= _MIN_MEANDER_GAP_MM
    return n * amp + n * (trace_width_mm + _MIN_MEANDER_GAP_MM)


def _min_arm_for(meander: dict | None, feed_frac: float, kw: dict) -> dict:
    """The shortest arm the next step may ask for, and why (SR-2321): the
    fold's limb-gap floor, or the arm the CURRENT tap can still be built at
    — a straight arm's :func:`_min_buildable_arm_mm` is 0.0, and the SR-2272
    A/B walked the tuner into ``_ifa_layout``'s tap-to-short refusal that
    way. Returns the ``_arm_step`` kwargs."""
    w = kw.get("trace_width_mm", 0.6)
    fold_floor = _min_buildable_arm_mm(meander, w)
    tap_floor = arm_floor_mm(feed_frac, w, meander)
    return {"min_arm_mm": max(fold_floor, tap_floor),
            "min_arm_why": (arm_floor_why(feed_frac, w)
                            if tap_floor > fold_floor else None)}


def _arm_after_step(step: dict, history: list) -> tuple[float | None, str | None]:
    """The arm a step asks for, and the stop reason when it is a floor the
    pass already solved at (to the micron the layout rounds to): another
    solve there is the same measurement (SR-2321)."""
    arm = step["arm_mm"]
    if arm is not None and step.get("clamped_short") and any(
            abs(h["arm_mm"] - arm) < 1e-3 for h in history):
        return arm, (f"arm at the shortest buildable arm ({arm:.3f} mm) "
                     f"already solved — {step['how']}")
    return arm, None


def _arm_step(history: list, *, f0_hz: float, height_mm: float,
              meander: dict | None = None,
              eta: float = _MEANDER_LIMB_ETA,
              min_arm_mm: float = 0.0,
              min_arm_why: str | None = None) -> dict:
    """One correction step on the arm, meander-aware. Pure math, no solver.

    Three mechanisms, in the order the issue ranks them, and they cooperate
    rather than compete:

    1. **The model seeds it** (SR-836 candidate *b*). ``f_res × (L_eff + H)`` is
       constant, with ``L_eff`` from :func:`meander_effective_arm_mm`. With one
       measured point that is the whole step, and for a straight arm it *is*
       the SR-583 step, unchanged.
    2. **The measurement refines it** (SR-836 candidate *a*, locally). With two
       usable points the exponent ``m`` in ``f ∝ T^-m`` is no longer assumed to
       be 1 — it is *measured* from the last two solves and the step is taken
       on the measured one. This is what rescues a wrong ``η``: an offset error
       shows up as ``m ≠ 1`` and the secant walks it out, so the tuner does not
       inherit the fit's mistakes.
    3. **The bracket guarantees it** (SR-836 candidate *c*). ``f_res`` falls as
       the arm grows, so once two points straddle ``f0`` they bracket the
       answer. Any step that would leave the bracket is replaced by a bisection
       of it. That is the part that cannot fail, and it is why this is safe on
       fold geometries the sweep never visited.

    Returns ``{arm_mm, how, m, hidden_mm, bracket, f_predicted_hz, detail}``;
    ``arm_mm`` is ``None`` when no step is available at all.
    """
    hidden = _meander_hidden_mm(meander, eta)
    pts = _usable_points(history, hidden, height_mm)
    if not pts:
        return {"arm_mm": None, "how": "no usable points", "hidden_mm": hidden,
                "detail": ("every measured point was an edge artefact or an "
                           "anti-resonance — widen band_span or excite nearer "
                           "the geometry's actual resonance")}

    total_k, f_k, arm_k = pts[-1]

    # (3) the bracket, from every usable point: below f0 vs above f0.
    above = [(t, f, a) for t, f, a in pts if f > f0_hz]      # arm too short
    below = [(t, f, a) for t, f, a in pts if f < f0_hz]      # arm too long
    lo = max(above, key=lambda p: p[2])[2] if above else None   # longest short
    hi = min(below, key=lambda p: p[2])[2] if below else None   # shortest long

    # (2) the measured exponent in ``f ∝ T^-m``.
    #
    # ⚠ **Fitted over ALL the points, not just the last two.** A two-point
    # secant divides one frequency difference by one length difference, so
    # when consecutive solves land close together the FDTD/detector noise in
    # `f_res` dominates the ratio. MEASURED on the SR-836 acceptance run: three
    # consecutive segments of one converging trace gave m = 0.86, **0.29** and
    # 0.64 — the middle pair differed by 5.8 % in T but only 1.6 % in f, and
    # that spurious 0.29 (a 3.4x extrapolation exponent) threw the next step
    # 8.5 mm past the answer. A least-squares slope through every usable point
    # is barely more code and does not swing on one noisy pair.
    m, how, m_meas = 1.0, "quarter-wave law", None
    xs = [(math.log(t), math.log(f)) for t, f, _a in pts if t > 0 and f > 0]
    xs = [(x, y) for x, y in xs if abs(x - math.log(total_k)) > 1e-9] + [
        (math.log(total_k), math.log(f_k))]
    if len({round(x, 9) for x, _y in xs}) >= 2:
        n = len(xs)
        sx = sum(x for x, _y in xs)
        sy = sum(y for _x, y in xs)
        sxx = sum(x * x for x, _y in xs)
        sxy = sum(x * y for x, y in xs)
        den = n * sxx - sx * sx
        if abs(den) > 1e-15:
            m_meas = -(n * sxy - sx * sy) / den
            m_lo, m_hi = _ARM_EXPONENT_BOUNDS
            m = min(max(m_meas, m_lo), m_hi)
            how = (f"exponent fitted over {n} points"
                   if m == m_meas else
                   f"exponent fitted over {n} points (clamped)")

    # **The arm has stopped working as a knob.** A fitted exponent at or below
    # zero says the resonance moved the wrong way as the arm grew. With a
    # bracket in hand that is survivable — bisect it. Without one there is
    # nothing to interpolate between and no evidence the answer is reachable
    # along this axis at all, so refuse rather than extrapolate: SR-836's coarse
    # acceptance case walked 74 -> 163 -> 634 mm doing exactly that.
    if m_meas is not None and m_meas <= _MIN_USABLE_EXPONENT and not (
            lo is not None and hi is not None):
        return {
            "arm_mm": None, "how": "arm axis inverted", "m": round(m_meas, 4),
            "hidden_mm": round(hidden, 4), "bracket": [lo, hi],
            "law_inverted": True,
            "detail": (
                f"the fitted exponent is {m_meas:.3f} (f ∝ T^-m): across "
                f"{len(pts)} solves the resonance did NOT fall as the arm "
                f"grew, and no measured point sits on the far side of f0, so "
                f"there is nothing to bracket. Lengthening further is "
                f"extrapolation on a law this run has falsified. Likely "
                f"causes: a fold whose tap snaps to a different limb at each "
                f"arm (coarse folds have few reachable taps, and the tap moves "
                f"the frequency ~26 %), or a geometry outside the meander "
                f"envelope — check `feed_arc_mm` across the history"),
        }

    total_next = total_k * (f_k / f0_hz) ** (1.0 / m)
    arm_next = total_next - height_mm + hidden

    # Cap the move. No law here survives a 2x extrapolation, and an uncapped
    # step is how a corrector becomes a runaway (SR-836).
    span_cap = _MAX_ARM_STEP_FRAC * arm_k
    capped = False
    if abs(arm_next - arm_k) > span_cap:
        arm_next = arm_k + math.copysign(span_cap, arm_next - arm_k)
        capped = True
        how = f"{how}, step capped at {_MAX_ARM_STEP_FRAC:g} of the arm"

    # (3) enforce the bracket. `_arm_loop` will not have stepped outside it on
    # a well-behaved law, so this firing is itself a signal that the law is
    # off — it is recorded in `how`, not swallowed.
    bisected = False
    if lo is not None and hi is not None and not (lo < arm_next < hi):
        arm_next, bisected = 0.5 * (lo + hi), True
        how = f"bisected the bracket ({how} stepped outside it)"
    elif hi is not None and arm_next >= hi:
        arm_next, bisected = 0.5 * (arm_k + hi), True
        how = f"halved toward the known-too-long arm ({how} overshot)"
    elif lo is not None and arm_next <= lo:
        arm_next, bisected = 0.5 * (arm_k + lo), True
        how = f"halved toward the known-too-short arm ({how} undershot)"

    # A fold the generator cannot build is not a candidate. Clamp rather than
    # let `meander_arm_mm` raise three solves into a tune.
    clamped_short = False
    if min_arm_mm and arm_next < min_arm_mm:
        arm_next, clamped_short = min_arm_mm, True
        how = (f"{how}, CLAMPED at the shortest buildable arm "
               f"({min_arm_mm:.2f} mm — "
               + (min_arm_why or f"below it the limb-to-limb gap falls "
                                 f"under {_MIN_MEANDER_GAP_MM} mm") + ")")

    total_pred = arm_next - hidden + height_mm
    f_pred = (f_k * (total_k / total_pred) ** m) if total_pred > 0 else None
    return {
        "arm_mm": arm_next,
        "how": how,
        "clamped_short": clamped_short,
        "m": round(m, 4),
        "hidden_mm": round(hidden, 4),
        "bracket": [lo, hi],
        "bisected": bisected,
        "step_capped": capped,
        "f_predicted_hz": f_pred,
        "detail": (
            f"arm {arm_k:.3f} -> {arm_next:.3f} mm on f_res "
            f"{f_k/1e6:.1f} -> {f0_hz/1e6:.1f} MHz via {how} (m={m:.3f}"
            + (f", hiding {hidden:.2f} mm of limb copper" if hidden else "")
            + f", bracket=[{lo}, {hi}])"),
    }


def _refuse_to_fit_on(run: dict, *, arm_used: float) -> str | None:
    """Grade the RUN before the physics; the reason to stop, or ``None``.

    |S11| > 0 dB on a passive port is a rig failure and every number under
    it is void, so stop rather than step on it. And a truncated or unstable
    spectrum is not evidence (SR-1157) — SR-1095 measured truncation FLATTERING
    S-params, and SR-1094's acceptance caught an under_integrated solve feeding
    both laws — so refuse to fit on it exactly as the passivity check does.
    """
    res = run["resonance"]
    if res.get("passive_ok") is False:
        return (f"|S11| reached {res.get('s11_max_db')} dB — a passive antenna "
                f"cannot return more power than is offered. This is a RIG "
                f"failure (port, mesh or an unconverged run), not a tuning "
                f"result")
    verdict = (run.get("engine_health") or {}).get("verdict")
    if verdict in ("under_integrated", "rising"):
        return (f"engine verdict {verdict!r} at arm_mm={arm_used} — the "
                f"spectrum is not integrated/stable enough to fit a law on"
                f". Raise nr_timesteps / excitation_multiple, or fix "
                f"the rig")
    return None


def _grade_arm_step(steps: list, f_res: float) -> None:
    """Grade the step that produced this point, in flight (SR-837's pattern).
    A law that misses by more than ``_ARM_LAW_BREAK_RATIO`` is recorded, not
    fatal — the bracket in :func:`_arm_step` is exactly the fallback — because
    a miss that far is news about the geometry, not noise."""
    if not (steps and steps[-1].get("f_predicted_hz")):
        return
    pred = steps[-1]["f_predicted_hz"]
    ratio = max(pred / f_res, f_res / pred)
    steps[-1]["f_measured_hz"] = f_res
    steps[-1]["law_ratio"] = round(ratio, 3)
    if ratio > _ARM_LAW_BREAK_RATIO and not steps[-1].get("bisected"):
        steps[-1]["law_broke"] = True


def solve_dir(sim_dir: str | None, tag: str, i: int) -> str | None:
    """Where solve ``i`` of the ``tag`` pass puts its files: INSIDE
    ``sim_dir`` (SR-2366). It was ``f"{sim_dir}{tag}_i{i}"``, a name prefix —
    ``sim_dir=…/sim`` wrote ``…/sim_i0`` and ``…/sim_polish_i0`` beside
    ``sim/`` while the gate's files went inside it. ``None`` stays ``None``
    (the solver's own temp dir, removed as it goes)."""
    if sim_dir is None:
        return None
    return str(Path(sim_dir) / f"{tag.lstrip('_') or 'tune'}_i{i}")


def solve_cost(run: dict, wall_s: float) -> dict:
    """One solve's cost for its history row (SR-2366): ``wall_s`` (the whole
    ``simulate_ifa`` call — setup, engine, far field) and the engine's own
    ``engine_s`` / ``engine_mcells_per_s`` / ``run_timesteps`` / ``cells``
    when the run reported them."""
    eh = run.get("engine_health") or {}
    return {"wall_s": round(wall_s, 2),
            "engine_s": eh.get("engine_s"),
            "engine_mcells_per_s": eh.get("engine_mcells_per_s"),
            "run_timesteps": eh.get("run_timesteps"),
            "cells": (run.get("setup") or {}).get("cells")}


def solver_time(history: list, removed: list | None = None) -> dict:
    """The tune's cost in one place (SR-2366), so "how much solver time did
    this spend" is read off the result rather than summed over ``history``:
    ``solves``; ``wall_s`` over every row; ``engine_s`` over the
    ``engine_rows`` rows whose engine log was read (``None`` when none was);
    the same split ``by_rig`` (``tune`` / ``polish``). With ``removed`` —
    ``prune_sim_dirs``'s list (SR-2199) — every row is also marked ``kept``
    (its files are still on disk) and ``kept`` counts them; without it the
    rows are left alone and ``kept`` is ``None``."""
    gone = set(removed or ())
    by_rig: dict[str, dict] = {}
    engine_rows = 0
    for row in history:
        acc = by_rig.setdefault(row.get("rig") or "tune",
                                {"solves": 0, "wall_s": 0.0, "engine_s": 0.0})
        acc["solves"] += 1
        acc["wall_s"] += row.get("wall_s") or 0.0
        if row.get("engine_s") is not None:
            acc["engine_s"] += row["engine_s"]
            engine_rows += 1
        if removed is not None:
            row["kept"] = bool(row.get("sim_path")) and row["sim_path"] not in gone
    for acc in by_rig.values():
        acc["wall_s"] = round(acc["wall_s"], 2)
        acc["engine_s"] = round(acc["engine_s"], 2)
    return {
        "solves": len(history),
        "wall_s": round(sum(a["wall_s"] for a in by_rig.values()), 2),
        "engine_s": (round(sum(a["engine_s"] for a in by_rig.values()), 2)
                     if engine_rows else None),
        "engine_rows": engine_rows,
        "kept": (sum(1 for r in history if r.get("kept"))
                 if removed is not None else None),
        "by_rig": by_rig,
    }


def _arm_loop(*, f0_hz: float, max_iter: int, tol_pct: float,
              sim_dir: str | None, tag: str, arm: float | None,
              height: float, feed_frac: float, iter0: int, kw: dict,
              track0: float | None = None,
              match_target_db: float | None = None,
              band_hz: tuple | None = None,
              first_solve_guard=None,
              knob0: str = "start") -> dict:
    """The arm knob, on its own: measure ``f_res``, correct on ``1/(L+H)``.

    ``knob0`` names the coordinate that moved to produce this pass's first
    solve (``start`` | ``tap`` | ``height`` | ``polish``, SR-2272); every
    later row in the pass is an ``arm`` move. Each row also records the
    ``height_mm`` it was solved at and ``x_at_res_ohm``, the height knob's
    observable.

    Returns two solves, not one (SR-2193): ``nearest`` is the solve closest to
    f0 — the search's state, what the next step and the tap law are fitted
    from — and ``best`` is the solve that ranks first on the caller's
    objective (:func:`_joint_cost` with ``match_target_db``). Without a bar
    they are the same solve. With one they came apart in the eval: a pass
    whose on-frequency solve reflected −1.6 dB and whose 2 %-off solve cleared
    −10 dB returned the first and the matched board was never seen again.

    Lifted verbatim out of :func:`tune_ifa` so the 2-D search can reuse the
    **same** step rather than a re-derived copy of it — two implementations of
    one law is how the two frames drift apart. ``iter0`` continues the global
    solve counter across taps so ``history`` numbers solves, not restarts.

    Returns ``{ok, converged, history, best, nearest, arm_mm}``; on a fatal
    correction it returns ``ok: False`` with whatever history it had.

    ``first_solve_guard(run) -> str | None`` (SR-2292) grades the pass's first
    solve before the arm is stepped on it; a reason ends the pass at once with
    ``aborted`` set and ``probe`` the solve, and ``best`` / ``nearest`` None —
    the caller reverts rather than tuning the arm toward that solve.
    """
    history: list[dict] = []
    steps: list[dict] = []
    best: dict | None = None
    nearest: dict | None = None
    converged = False
    meander = kw.get("meander")
    stop_reason = "max_iter budget spent"

    for i in range(max_iter):
        # **One knob at a time.** On a folded arm the tap is snapped to
        # reachable copper, and `feed_frac × arm` re-snaps at every arm — on
        # the 4-limb 2.45 GHz fold it sits dead between two segments, so the
        # tap flipped 1.9 → 9.3 → 9.4 → 1.8 mm across four solves and the law
        # was fitted across two taps (SR-1047, red 2 of 3 nights on a 5 µm
        # difference in the bisected arm). Re-request the arc the previous
        # solve BUILT — a fixed point on its own segment — so every solve
        # after the first sits on the first solve's tap; the tap loop in
        # `_tune_arm_and_tap` is where the tap moves. A straight arm has no
        # snap and keeps the slice-B `feed_frac × arm` request untouched.
        held = (history[-1].get("feed_arc_mm")
                if meander and history else None)
        hold = {"feed_arc_mm": held} if held is not None else {}
        # `hold` OVERRIDES `kw`, it does not sit beside it (SR-1373). The polish
        # stage warm-starts this loop by seeding the coarse tap arc INTO `kw`
        # (`_polish_on_verdict_mesh`, SR-1127), so on a meandered polish both
        # dicts carry `feed_arc_mm` and `**hold, **kw` was a duplicate-keyword
        # call — `TypeError` out of solve 2, uncaught (only `ValueError` is
        # trapped below), after the coarse tune had already spent its budget.
        # `feed_arc_mm` is the only key that can be in both, which is why a
        # straight arm never tripped it and the SR-1127 unit tests — which drive
        # a straight stand-in antenna — stayed green while the 2 h solver
        # acceptance test was red 8 nights running.
        #
        # The precedence is the one both issues already wanted: on solve 1
        # `hold` is empty and SR-1127's seed applies (the warm start); from
        # solve 2 on, the arc the previous solve BUILT wins (SR-1047's hold),
        # because that is a measured fixed point on its own segment and the
        # seed is a stale request from the coarse rig.
        call_kw = {**kw, **hold}
        # **Track the feature, do not re-detect it** (SR-1056). From the second
        # solve on, the detector is told where this loop's own law expects
        # the resonance and picks the nearest dip-or-crossing there, so a
        # solve whose tap is poorly matched cannot hand back a crossing 25 %
        # away because its dip fell 0.5 dB short of the cold-start threshold.
        # The prediction is the step's own `f_predicted_hz`; a step that made
        # none (clamped, bisected without a law) tracks the last measurement.
        track = track0 if not history else None
        if history:
            track = (steps[-1].get("f_predicted_hz") if steps else None
                     ) or history[-1]["f_res_hz"]
        t_solve = time.perf_counter()
        try:
            run = simulate_ifa(f0_hz=f0_hz, arm_mm=arm, feed_frac=feed_frac,
                               sim_dir=solve_dir(sim_dir, tag, i),
                               track_hz=track, **call_kw)
        except ValueError as exc:
            # An unbuildable geometry is a legitimate answer, not a crash —
            # most often a fold whose limb gap has closed at this arm length.
            return {"ok": False, "history": history,
                    "error": f"geometry refused at arm_mm={arm}: {exc}"}
        if not run.get("ok"):
            return {**refusal_of(run), "ok": False, "error": run.get("error"), "history": history}
        arm_used = run["dims"]["arm_mm"]
        res = run["resonance"]
        f_res = res["f_res_hz"]
        det = res["detuning_pct"]
        # Which solve `best` IS, so a reader can find it in `history`
        # without matching floats (SR-2193).
        run["iter"] = iter0 + i
        history.append({
            "iter": iter0 + i, "arm_mm": arm_used, "feed_frac": feed_frac,
            "f_res_hz": f_res, "detuning_pct": det,
            "s11_at_f0_db": res["s11_at_f0_db"],
            "s11_min_db": res["s11_min_db"],
            # The tap's observable. Kept in the history because it is the
            # evidence `_tap_law` is fitted on, exactly as `f_res` is the
            # evidence `_scaling_law` is fitted on.
            "r_at_res_ohm": res["r_at_res_ohm"],
            # SR-2272: the height knob's observable, the height this solve
            # was made at, and which knob moved to produce it.
            "x_at_res_ohm": x_at_res(res),
            "height_mm": run["dims"].get("height_mm", height),  # SR-2907
            "knob": knob0 if i == 0 else "arm",
            "bw_10db_hz": res["bw_10db_hz"],
            "f_res_from": res["f_res_from"],
            # Where the tap ACTUALLY sits along the conductor. On a straight
            # arm this is `feed_frac x arm`; on a folded one the tap has been
            # snapped to reachable copper (SR-991) and the difference is what
            # `_tap_law` must read.
            "feed_arc_mm": run.get("layout", {}).get("feed_arc_mm"),
            "feed_connected": run.get("connectivity", {}).get("feed"),
            # SR-836: which points a law may be fitted to. A resonance that came
            # from a window edge is a property of the window.
            "resonance_in_window": res.get("resonance_in_window"),
            "passive_ok": res.get("passive_ok"),
            # SR-1056: what the detector was told to track, whether it did,
            # and every feature it could have picked — so a trajectory that
            # jumps is diagnosable from the history alone.
            "track_hz": res.get("track_hz"),
            "tracked": res.get("tracked"),
            "candidates": res.get("candidates"),
            # SR-2199: where this solve's files are, so a caller can keep the
            # best and drop the rest (100–200 MB of nf2ff per solve).
            "sim_path": run.get("sim_path"),
            # SR-2366: what this solve cost, recorded now — the default
            # `keep_sim_dirs="best"` deletes the losers' folders and logs.
            **solve_cost(run, time.perf_counter() - t_solve),
            # SR-2192: the band objective's observables, per solve.
            "covered_frac": (coverage_of_resonance(res) or {}).get("covered_frac"),
            "worst_db": (coverage_of_resonance(res) or {}).get("worst_db"),
        })
        refusal = _refuse_to_fit_on(run, arm_used=arm_used)
        if refusal:
            return {"ok": False, "history": history, "error": refusal}
        _grade_arm_step(steps, f_res)
        aborted = first_solve_guard(run) if (first_solve_guard and i == 0) else None
        if aborted:
            return {"ok": True, "converged": False, "history": history,
                    "arm_steps": steps, "stop_reason": aborted,
                    "aborted": aborted, "probe": run, "mesh_limited": False,
                    "best": None, "nearest": None, "arm_mm": arm_used}

        if (nearest is None
                or abs(det) < abs(nearest["resonance"]["detuning_pct"])):
            nearest = run
        if (best is None
                or _joint_cost(run, tol_pct, match_target_db, band_hz)
                < _joint_cost(best, tol_pct, match_target_db, band_hz)):
            best = run
        if abs(det) <= tol_pct:
            converged = True
            stop_reason = "on frequency"
            break
        # SR-2198: a repeat of an earlier f_res at a different arm is a step the
        # mesh did not resolve — stop, rather than bisect into it again.
        plateau = _mesh_plateau(history, run, f0_hz=f0_hz, kw=kw,
                                tol_pct=tol_pct, best=best)
        if plateau:
            stop_reason = plateau
            break

        step = _arm_step(history, f0_hz=f0_hz, height_mm=height,
                         meander=meander,
                         **_min_arm_for(meander, feed_frac, kw))   # SR-2321
        steps.append(step)
        arm, repeat = _arm_after_step(step, history)
        if arm is None or repeat:
            stop_reason = repeat or step["detail"]
            break
        if arm <= 0:
            return {"ok": False,
                    "error": (f"correction drove the arm negative "
                              f"({arm:.3f} mm) — height_mm={height:g} is too "
                              f"close to the quarter wave at {f0_hz/1e9:.3g} GHz"),
                    "history": history}

    return {"ok": True, "converged": converged, "history": history,
            "arm_steps": steps, "stop_reason": stop_reason,
            "mesh_limited": stop_reason.startswith("mesh-limited"),
            "best": best, "nearest": nearest,
            # The search continues from the solve nearest f0, not from the
            # best-ranked one: the laws are fitted at resonance.
            "arm_mm": nearest["dims"]["arm_mm"] if nearest else arm}


def _best_pick(best: dict, *, tol_pct: float,
               match_target_db: float | None,
               band_hz: tuple | None = None) -> dict:
    """Say which solve ``best`` is and why it was chosen (SR-2193), so a caller
    does not have to re-derive the ranking from ``history``."""
    res = best["resonance"]
    det = res["detuning_pct"]
    on_freq = abs(det) <= tol_pct
    out = {"iter": best.get("iter"), "detuning_pct": det,
           "on_frequency": on_freq,
           "s11_at_f0_db": res.get("s11_at_f0_db")}
    if band_hz is not None:
        # SR-2192: the band leads the ranking; the f0 tuple broke the ties.
        cov = coverage_of_resonance(res)
        out.update({
            "objective": "band_coverage", "match_target_db": match_target_db,
            "band_hz": list(band_hz), "bar_met": (cov or {}).get("covered"),
            "covered_frac": (cov or {}).get("covered_frac"),
            "reason": (f"the solve covering most of the band: "
                       f"{describe_coverage(cov)}; among equals, the match at "
                       f"f0 ({res.get('s11_at_f0_db')} dB, {abs(det):.2f} % off)")})
        return out
    if match_target_db is None:
        out.update({
            "objective": "resonance", "match_target_db": None,
            "bar_met": None,
            "reason": (f"the solve nearest f0 ({abs(det):.2f} % off, "
                       f"tol {tol_pct:g} %); arm-only mode ranks on the "
                       f"resonance and states no match bar")})
        return out
    s11 = res["s11_at_f0_db"]
    met = s11 <= match_target_db
    if met and on_freq:
        why = (f"on frequency ({abs(det):.2f} % <= {tol_pct:g} %) and |S11| "
               f"at f0 {s11:.2f} dB clears the {match_target_db:g} dB bar")
    elif met:
        why = (f"|S11| at f0 {s11:.2f} dB clears the {match_target_db:g} dB "
               f"bar; no solve that cleared it was also within {tol_pct:g} % "
               f"of f0 (this one is {abs(det):.2f} % off)")
    else:
        why = (f"no solve cleared the {match_target_db:g} dB bar at f0; this "
               f"is the deepest, {s11:.2f} dB at {abs(det):.2f} % off f0 — "
               f"the match is what it is, see history")
    out.update({"objective": "match_at_f0",
                "match_target_db": match_target_db, "bar_met": met,
                "reason": why})
    return out


def _folded_start_mm(f0_hz: float, *, height: float, feed_frac: float,
                     kw: dict) -> float | None:
    """Where a tune should begin when the arm is folded (issue SR-836).

    ``None`` for a straight arm — :func:`simulate_ifa` synthesizes its own
    start and that behaviour is untouched.
    """
    meander = kw.get("meander")
    if not meander:
        return None
    base = ifa_dimensions_mm(
        f0_hz, kw.get("eps_r", 4.4), kw.get("h_mm", 0.8), height_mm=height,
        trace_width_mm=kw.get("trace_width_mm", 0.6), feed_frac=feed_frac)
    return base["arm_mm"] + _meander_hidden_mm(meander)


def _tune_arm_only(*, f0_hz: float, max_iter: int, tol_pct: float,
                   sim_dir: str | None, arm: float | None, height: float,
                   feed_frac: float, kw: dict,
                   match_target_db: float | None = None,
                   band_hz: tuple | None = None) -> dict:
    """``tune_tap=False`` — the SR-583 slice B path, byte-for-byte the same
    sequence of solves. Lifted out of :func:`tune_ifa` so the two modes read as
    two modes rather than as one function with a branch down the middle.
    ``match_target_db`` is ``None`` here: the arm knob states no match
    objective, so ``best`` is the solve nearest f0 (SR-2193)."""
    inner = _arm_loop(f0_hz=f0_hz, max_iter=max_iter, tol_pct=tol_pct,
                      sim_dir=sim_dir, tag="", arm=arm, height=height,
                      feed_frac=feed_frac, iter0=0, kw=kw,
                      match_target_db=match_target_db, band_hz=band_hz)
    if not inner["ok"]:
        return {"ok": False, "error": inner["error"], **refusal_of(inner),
                "history": inner["history"]}
    history, best = inner["history"], inner["best"]
    return {
        "ok": True,
        "converged": inner["converged"],
        "iterations": len(history),
        "solves": len(history),
        "history": history,
        # The step-by-step correction trace (SR-836): what each step did, why,
        # and how far its prediction missed. It is the convergence evidence,
        # and on a folded arm it is the only way to see the bracket working.
        "arm_steps": inner.get("arm_steps", []),
        "stop_reason": inner.get("stop_reason"),
        "mesh_limited": bool(inner.get("mesh_limited")),
        "scaling_law": _scaling_law(history, height, kw.get("meander")),
        "tap_law": _tap_law(history, height),
        "dims": best["dims"] if best else None,
        "best": best,
        "best_pick": (_best_pick(best, tol_pct=tol_pct,
                                 match_target_db=match_target_db,
                                 band_hz=band_hz)
                      if best else None),
    }


def tune_ifa(
    *,
    f0_hz: float = 2.45e9,
    max_iter: int = 6,
    tol_pct: float = 0.5,
    sim_dir: str | None = None,
    tune_tap: bool = False,
    match_target_db: float = -10.0,
    arm_iter_per_tap: int = 3,
    feed_frac_bounds: tuple = _TAP_FRAC_BOUNDS,
    polish_res_bg_mm: float | None = None,
    polish_res_fine_mm: float | None = None,
    polish_max_iter: int = 2,
    polish_mesher: str = "gate",
    band_hz: tuple | None = None,
    s11_max_db: float | None = None,
    r_tol_ohm: float = R_TOL_OHM_DEFAULT,
    tune_height: bool = False,
    height_max_mm: float | None = None,
    height_min_mm: float | None = None,
    x_tol_ohm: float = X_TOL_OHM_DEFAULT,
    lumped_match: bool = True,
    verify_match: bool = False,
    parts_model: str = "ideal",
    **kw,
) -> dict:
    """**The actual generator**: measure the resonance, correct the arm, repeat.

    A quarter-wave resonator's frequency goes as ``1/(L+H)``, so one measured
    point gives the correction directly: ``L_next + H = (L + H)·f_meas/f0``.
    That is a secant step on a law rather than a blind search, which is why it
    converges in a handful of solves instead of a sweep — each is a full FDTD
    run, so the number of them is the cost.

    Stops when ``|detuning| <= tol_pct`` or ``max_iter`` solves are spent.
    Returns ``{ok, converged, iterations, solves, best, history, scaling_law,
    tap_law, dims}``. ``history`` keeps every ``(arm_mm, feed_frac, f_res_hz,
    s11_at_f0_db, r_at_res_ohm)`` — it is not debug output, it is the evidence
    for ``scaling_law`` and ``tap_law``.

    ``scaling_law`` is the falsifiable part and the reason the history is kept:
    across the iterates, ``f_res × (L+H)`` must be constant, because that *is*
    the quarter-wave condition. It is checked over the visited points, so the
    tuner validates the physics it is exploiting rather than assuming it. A
    tuner that converged while the scaling law failed would be curve-fitting to
    a resonance that is not the one intended — a higher mode, a feed-line
    resonance, or the counterpoise.

    **Two modes, and the default is the validated one.**

    ``tune_tap=False`` (default) — **arm only**, converging on resonance and
    *reporting* the match. This is the SR-583 slice B path that lands −36.3 dB at
    2.45 GHz in 2 solves, and it is untouched: same law, same step, same solve
    sequence. Generality was not bought with a regression.

    ``tune_tap=True`` (issue SR-837) — **the 2-D search over ``(arm_mm,
    feed_frac)``**, converging on resonance *and* ``|S11| ≤ match_target_db``.
    Needed at sub-GHz, where the arm alone is not enough: SR-744 measured
    ``R`` at resonance of **2.5–4.5 Ω against a 50 Ω port in every 868 MHz
    run, straight arm included**. Lengthening the arm moves the resonance onto
    f0; it does not raise ``R_rad``. The tap is the impedance knob.

    ⚠ **It is a genuine 2-D search, not two 1-D searches in sequence**, because
    the tap moves the frequency too — :func:`ifa_dimensions_mm` measured the
    band centre moving **26 %** and the bandwidth **2.5×** across a tap sweep at
    2.45 GHz. So the loop is a coordinate descent in which *each tap step is
    followed by a fresh arm loop*: outer step on :func:`_tap_step`'s law from
    the measured ``r_at_res_ohm``, inner correction on the quarter-wave law,
    warm-started from the previous tap's converged arm. The warm start is what
    keeps the cost sane — the first arm loop pays full price, later ones start
    within a percent and usually converge in one solve.

    **Cost is reported, not hidden.** ``solves`` is the total number of FDTD
    runs the search spent, and ``max_iter`` is the budget it is held to
    (total solves, both modes). Arm-only converges in 2; expect the 2-D search
    to want 5–8.

    ``polish_res_bg_mm`` (issue SR-1127) finishes the tune on the **verdict
    rig's mesh**: the coarse λ/30 background mis-measures the resonance by
    ~2 % at sub-GHz (measured; see
    ``design/openems_1127_rig_calibration_2026-08-23.md``), so after the
    coarse loop converges, up to ``polish_max_iter`` fine-mesh solves at
    ``lambda_frac = λ0 / polish_res_bg_mm`` re-measure and correct the arm on
    the same law, tap held. Pass ``3.0`` to match the SR-651 gate recipe's
    background. ``best``/``converged`` then describe the fine-rig solve and
    ``result["polish"]`` carries the stage's evidence, including
    ``mesh_shift_pct`` — the rig disagreement itself.

    ``polish_res_fine_mm`` (issue SR-2189) is the other mesh axis, and above
    ~2 GHz it is the one that matters: the tuner meshes the copper at the
    trace width (``res_fine_mm = max(w, 0.4)``), and on the 2026-10-21 eval
    boards the resonance read on a 1.5 mm cell sat **2.2 % below** the same
    copper on the gate's 0.30 mm cell at 2.44 GHz, with the background
    moving it 0.1 %. ``converged``, ``control`` and ``scaling_law`` were all
    green on that coarse rig and the SR-767 gate refused the board. Pass
    ``VERDICT_MESH_RES_FINE_MM`` (0.30) — with ``polish_res_bg_mm =
    VERDICT_MESH_RES_BG_MM`` — to finish on the mesh the verdict is made on;
    either knob alone turns the polish on. Every result also carries
    ``mesh_bias``: the tuner's cell against the arm, the band of shift that
    cell is expected to hide (``MESH_BIAS_SLOPE_RANGE``), and ``exceeds_tol``
    when the band's high end is larger than ``tol_pct`` and no polish ran —
    the signal an agent must read before ``converged``.

    ``polish_mesher`` (issue SR-2206, default ``"gate"``) is the third thing
    the verdict rig is: a MESHER. At the same 0.30 mm cell and the same
    copper, the SR-767 gate's general mesher (thirds-rule straddles, foil
    z-lines) read −0.6 % (2.44 GHz) / −1.5 % (5.5 GHz) below the tuner's own
    mesh, so the polish solves are gridded the gate's way
    (``simulate_ifa(mesher="gate")``); ``"tuner"`` keeps the pre-SR-2206
    polish. The rest of the SR-2206 disagreement — the gate reading +3 % / +5 %
    above the tuner — was the exporter sizing the substrate from the copper
    instead of the Edge.Cuts outline, fixed on the gate's side.

    ``tap_law`` is the tap's equivalent of ``scaling_law`` and carries the part
    a search cannot discover by grinding: ``r_ref_ohm``, the resistance referred
    to the current maximum, and ``r_ceiling_ohm``, the **largest ``R_in`` the
    tap can reach on this geometry**. When the ceiling is below 50 Ω the antenna
    cannot be matched by moving the tap at all, at any budget, and the honest
    answer is a bigger counterpoise or more height — not more solves. See
    ``design/openems_837_feed_tap_2026-08-05.md``.

    **How ``best`` is chosen (SR-2193).** With ``tune_tap=True`` the objective
    is the match bar: ``best`` is the solve that clears ``match_target_db``
    at f0 — on frequency first, then the deeper match — and when no solve
    clears it, the deepest |S11| at f0. ``best_pick`` says which solve it is
    and why. Before SR-2193 ``best`` was the solve nearest f0 regardless of its
    match, and the eval's LTE-low run returned a −1.58 dB board (0.6 % off)
    over the −10.07 dB board (2 % off) four solves earlier in the same
    history; ``emit_ifa_board`` writes ``best``, so that is what an agent
    shipped. Arm-only mode states no match bar and keeps the nearest-to-f0
    rule. The search itself is unchanged — each pass still steps from the
    solve nearest f0 — only what is handed back moved.

    **The tuner knows its own resolution (SR-2198).** ``f_res`` is read off the
    sweep grid, 0.40 % of f0 at the defaults, so a ``tol_pct`` below that was
    never resolvable — the eval bisected three arms 17 µm apart that read the
    same grid point. The grid is now placed at or below ``tol_pct/2`` by
    raising ``n_band`` (a longer DFT, not a longer solve; ``resolution`` says
    what was used). An arm step the **mesh** cannot represent — a different
    arm that reads the same ``f_res`` — stops the tune with ``mesh-limited``
    in ``stop_reason`` and ``resolution.mesh_limited`` set, instead of
    spending the budget on identical solves.

    **Band coverage is the objective when a band is declared (SR-2192).**
    ``band_hz=(lo, hi)`` and ``s11_max_db`` (the bar; defaults to
    ``match_target_db``) make every solve report ``resonance.coverage`` —
    covered / uncovered spans of the band at the bar with interpolated edges,
    ``covered_frac``, the worst in-band point — and ``result["coverage"]`` is
    ``best``'s. With a band, ``best`` ranks on coverage first (fraction, then
    the worst point) and the SR-2193 match-at-f0 tuple breaks ties; the eval's
    LoRa run cleared −10 dB at f0 and left 902–906 MHz at −9.8 dB, which
    this ranking sees. ``r_tol_ohm`` (default 10 Ω) is the other half of the
    same fix: with ``tune_tap=True`` the tap loop no longer stops on the dB
    bar alone — it keeps stepping while ``|R − 50| > r_tol_ohm`` (that run
    stopped at R = 94.6 Ω, the reason its band was 22 MHz wide), bounded by
    ``max_iter`` / ``arm_iter_per_tap`` as before. ``converged`` then means
    on frequency, bar met at f0, R within tolerance, and — with a band —
    the band covered; ``match`` reports each part.

    **The height is the third coordinate when asked (SR-2272).** The arm sets
    where the dip is and the tap sets R there; nothing above moves the series
    reactance AT the dip, and SR-2192's sweep measured ``height_mm`` as that
    knob (−11 Ω/mm at 2.44 GHz on 1.6 mm FR4; the eval's A board sat at
    50 + j35 Ω with the arm on f0 and the tap at R = 50). With
    ``tune_height=True`` (needs ``tune_tap=True``: the step is taken after
    the arm and tap steps), a pass whose objective is not met and whose R is
    within ``r_tol_ohm`` — or whose tap can no longer move — steps the
    height by ``−X / slope`` while ``|X| > x_tol_ohm`` (10 Ω): the prior
    slope scaled to f0 for the first step, the secant measured on this board
    from the first two heights after that, each step capped at half the
    height and clamped to ``[height_min_mm, height_max_mm]`` (1 mm, 2× the
    start unless the brief's allowance is passed). The step is graded in
    flight like the tap's (a move the wrong way stops it); ``height_steps``
    records each one, ``height_law`` the fitted slope, every ``history`` row
    its ``height_mm``, ``x_at_res_ohm`` and the ``knob`` that moved, and
    ``best.control.checks`` gains ``series_reactance_zeroed_at_the_dip``.
    The height steps only while the objective is unmet — the "met" test runs
    first — so a search that converges on its first pass leaves
    ``height_steps`` empty, and the check is then waived on the objective
    (``waived_by``, the residual X recorded) rather than failed (SR-2464).
    With the knob off and X off tolerance the result carries ``height_hint``.
    A fold that bounded the tap (SR-1094) adds ``tap_reach`` — the arc the tap
    wanted, what the segment holds and the fold that would (SR-2381).

    **The L match is the second match knob (SR-2415).** Every solve keeps its
    swept ``Z(f)`` (``resonance.band_trace``), and when the objective is not
    met — not converged, band not covered, or the bar missed at f0 — the
    result carries ``lumped_match``: the exact L network for ``Z(f0)`` → 50 Ω
    (:mod:`.ifa_lumped_match`, the SR-95 synthesizer, E24 0402 values),
    cascaded over the whole sweep and graded at the bar, ``bare`` vs
    ``matched`` figures, every candidate, the network's loaded Q, and
    ``residual`` naming what was left (``R`` is B's case: X ≈ 0, R ≈ 100 Ω,
    one tap step from the 5 Ω stub mode). Arithmetic, no solve;
    ``lumped_match=False`` turns it off. ``verify_match=True`` re-solves the
    kept ``best`` ONCE on the verdict mesh and grades the network on that
    sweep with the SR-767 gate rules: ``lumped_match.verified`` carries the
    figures, ``gap_db_at_f0`` and ``matched_verified`` says whether it
    passed. The elements stay at the port's reference plane rather than in
    the field solution — SR-2251 measured an in-FDTD 3.1 nH element reading as
    a wire on 0.30 mm cells. ``parts_model="typical_0402"`` (#82) adds
    ``lumped_match.real_part``: the pick graded with real 0402 parts, beside
    the ideal grade (report-only).
    """
    real_part = real_part_kw(parts_model, kw)     # #82: refused before any solve
    height = kw.get("height_mm", 5.0)
    height_ctl = _height_control(
        tune_height=tune_height, tune_tap=tune_tap, height=height,
        height_max_mm=depth_capped_height_max(height_max_mm, height, kw),
        height_min_mm=height_min_mm, x_tol_ohm=x_tol_ohm)  # SR-2626 depth cap
    arm = kw.pop("arm_mm", None)
    feed_frac = kw.pop("feed_frac", 0.25)
    # SR-2192: the band and bar ride into every solve, so each sweep grades
    # itself; the bar is the match bar unless the brief states its own.
    bar = float(s11_max_db) if s11_max_db is not None else float(match_target_db)
    band = tuple(float(v) for v in band_hz) if band_hz is not None else None
    kw["band_hz"], kw["s11_max_db"] = band, bar

    # **Start a folded arm from a FOLDED bracket** (SR-836). `ifa_dimensions_mm`
    # brackets the *effective* length, and for a straight arm the arm is that
    # length — but a fold needs extra unfolded copper to reach it, exactly the
    # amount the fold hides. Starting a meander at the straight-arm estimate
    # begins the search a whole hidden-length short.
    #
    # MEASURED, and it is not a nicety: the 12-limb acceptance case started at
    # the straight 62.36 mm, where its series resonance sits at ~1.25 GHz —
    # above the excitation's usable band — so the only feature in the window
    # was an ANTI-resonance, and the tuner correctly refused to tune on it and
    # stopped after one solve. Offsetting the start by the hidden length puts
    # the first solve within a few percent of f0 instead.
    if arm is None:
        arm = _folded_start_mm(f0_hz, height=height, feed_frac=feed_frac,
                               kw=kw)

    # SR-2198: the tuner knows its own frequency resolution. Put the sweep grid
    # at or below tol_pct/2 (a longer DFT, not a longer solve) so `f_res` can
    # move by less than the tolerance it is being held to.
    grid = _apply_sweep_grid(kw, tol_pct)
    # SR-2415: keep every solve's swept Z(f) so the L-match arithmetic (and any
    # re-grade) reads the sweep the tune paid for instead of solving again.
    kw.setdefault("band_trace", True)

    if not tune_tap:
        result = _tune_arm_only(f0_hz=f0_hz, max_iter=max_iter,
                                tol_pct=tol_pct, sim_dir=sim_dir, arm=arm,
                                height=height, feed_frac=feed_frac, kw=kw,
                                band_hz=band)
    else:
        result = _tune_arm_and_tap(
            f0_hz=f0_hz, max_iter=max_iter, tol_pct=tol_pct, sim_dir=sim_dir,
            arm=arm, height=height, feed_frac=feed_frac,
            match_target_db=match_target_db, arm_iter_per_tap=arm_iter_per_tap,
            feed_frac_bounds=feed_frac_bounds, kw=kw, band_hz=band,
            r_tol_ohm=r_tol_ohm, height_ctl=height_ctl)
    # SR-2272: the height the search ended on is the one the polish, the mesh
    # bias and the emitted board must use.
    if result.get("best"):
        height = float((result["best"].get("dims") or {}).get("height_mm", height))
    if ((polish_res_bg_mm or polish_res_fine_mm)
            and result.get("ok") and result.get("best")):
        _polish_on_verdict_mesh(
            result, f0_hz=f0_hz, tol_pct=tol_pct, sim_dir=sim_dir,
            height=height,
            match_target_db=match_target_db if tune_tap else None,
            res_bg_mm=(float(polish_res_bg_mm) if polish_res_bg_mm else None),
            res_fine_mm=(float(polish_res_fine_mm) if polish_res_fine_mm
                         else None),
            max_iter=polish_max_iter, kw=kw, mesher=polish_mesher,
            band_hz=band)
    if result.get("best"):
        result.update(
            mesh_bias=_mesh_bias(result, tol_pct=tol_pct, height=height),
            resolution=_resolution(result, grid, tol_pct),
            coverage=_coverage_block(result, band=band, bar=bar))
        _record_height_verdict(result, f0_hz=f0_hz, height_ctl=height_ctl,
                               x_tol_ohm=x_tol_ohm)
    apply_tap_reach(result, kw)   # SR-2381: the fold bounded the tap
    if lumped_match:              # SR-2415: the second match knob, arithmetic
        apply_lumped_match(result, f0_hz=f0_hz, band_hz=band, bar_db=bar,
                           x_tol_ohm=x_tol_ohm, **real_part)
        if verify_match:
            vm = verdict_mesh_for(f0_hz)
            verify_lumped_match(
                result, f0_hz=f0_hz, band_hz=band, bar_db=bar, sim_dir=sim_dir,
                kw=kw, mesher=polish_mesher, solve=simulate_ifa,
                res_bg_mm=(float(polish_res_bg_mm) if polish_res_bg_mm
                           else vm["res_bg_mm"]),
                res_fine_mm=(float(polish_res_fine_mm) if polish_res_fine_mm
                             else vm["res_fine_mm"]))
    return carry_mask_basis(result, kw)   # SR-3500: the mask every solve carried


def _coverage_block(result: dict, *, band: tuple | None, bar: float) -> dict:
    """``result["coverage"]`` (SR-2192): ``best``'s coverage of the declared
    band, with the objective stated, so a reader does not dig for it."""
    cov = coverage_of_resonance((result.get("best") or {}).get("resonance"))
    if cov is None:
        return {"band_hz": list(band) if band else None, "bar_db": bar,
                "declared": band is not None, "covered": None,
                "note": "the best solve carries no coverage block"}
    return {**cov, "objective": ("band_coverage" if band is not None
                                 else "none declared — edges at the bar around f0"),
            "summary": describe_coverage(cov)}


def _match_objective(cand: dict, run: dict, *, tol_pct: float,
                     match_target_db: float, r_tol_ohm: float,
                     band_hz: tuple | None, z0: float = 50.0) -> dict:
    """Is the 2-D search's objective met, part by part (SR-2192)? ``cand`` is
    the pass's best on the ranking; ``run`` the solve nearest f0, whose R the
    tap law is fitted from. Before SR-2192 the test was the first two parts
    only, and the bar is a window (26–96 Ω at −10 dB), so a tap at R = 94.6 Ω
    was "met" and the loop stopped with the band 22 MHz wide."""
    cres = cand["resonance"]
    r = run["resonance"].get("r_at_res_ohm")
    cov = coverage_of_resonance(cres)
    out = {
        "on_frequency": abs(cres["detuning_pct"]) <= tol_pct,
        "bar_met_at_f0": cres["s11_at_f0_db"] <= match_target_db,
        "r_at_res_ohm": r, "r_tol_ohm": r_tol_ohm,
        # SR-2272: the height knob's observable, reported beside R's.
        "x_at_res_ohm": x_at_res(run["resonance"]),
        "r_within_tol": (r is not None and abs(float(r) - z0) <= r_tol_ohm),
        "band_covered": ((cov or {}).get("covered") if band_hz is not None
                         else None),
    }
    out["met"] = bool(out["on_frequency"] and out["bar_met_at_f0"]
                      and out["r_within_tol"]
                      and out["band_covered"] is not False)
    if out["met"]:
        out["why"] = "resonance and match both met"
    elif out["on_frequency"] and out["bar_met_at_f0"]:
        parts = []
        if not out["r_within_tol"]:
            parts.append(f"R = {r} Ω is "
                         + (f"{abs(float(r) - z0):.1f} Ω off {z0:g}"
                            if r is not None else "not measured")
                         + f" (tol {r_tol_ohm:g})")
        if out["band_covered"] is False:
            parts.append(describe_coverage(cov))
        out["why"] = ("bar met at f0 but " + "; ".join(parts)
                      + " — the tap keeps stepping")
    else:
        out["why"] = "resonance or match not yet met"
    return out


def _mesh_bias(result: dict, *, tol_pct: float, height: float) -> dict:
    """SR-2189 — say which rig ``best.resonance`` was measured on and how far
    the verdict rig is expected to sit from it.

    The tuner's cell is ``best.setup.res_fine_mm``; the verdict's is
    :data:`VERDICT_MESH_RES_FINE_MM`. The expected shift is the measured
    slope times the cell excess over the resonant length ``L + H`` — the
    same normalisation the quarter-wave law uses, because that is what the
    cell is coarse *relative to*. After a successful polish the block reports
    the MEASURED shift instead and ``exceeds_tol`` is ``False``: the number
    that ships was read on the verdict mesh.
    """
    best = result["best"]
    setup = best.get("setup") or {}
    dims = best.get("dims") or result.get("dims") or {}
    cell = setup.get("res_fine_mm")
    if cell is None:
        w = dims.get("trace_width_mm")
        cell = max(float(w), 0.4) if w is not None else None
    arm = dims.get("arm_mm")
    length = (float(arm) + float(height)) if arm is not None else None
    f_res = (best.get("resonance") or {}).get("f_res_hz")
    polish = result.get("polish") or {}
    polished = bool(polish.get("ok"))
    # SR-2274: the verdict cell is f0's, not a constant.
    f0 = setup.get("f0_hz")
    verdict_cell = (verdict_mesh_for(float(f0))["res_fine_mm"] if f0
                    else VERDICT_MESH_RES_FINE_MM)
    out: dict = {
        "res_fine_mm": (round(float(cell), 4) if cell is not None else None),
        "verdict_res_fine_mm": verdict_cell,
        "length_mm": (round(length, 4) if length is not None else None),
        "polished": polished,
    }
    if polished:
        shift = polish.get("mesh_shift_pct")
        out.update({
            "measured_shift_pct": shift,
            "expected_shift_pct": [0.0, 0.0],
            "f_res_verdict_mesh_band_hz": [f_res, f_res],
            "exceeds_tol": False,
            "note": (f"finished on the verdict mesh ({polish.get('res_fine_mm')} mm cell); "
                     f"the coarse rig read {shift:+.2f} % away" if shift is not None
                     else "finished on the verdict mesh"),
        })
        return out
    if cell is None or length is None or f_res is None:
        out.update({"expected_shift_pct": None, "exceeds_tol": None,
                    "note": "no cell / length / resonance to grade"})
        return out
    excess = max(0.0, float(cell) - verdict_cell)
    lo, hi = (k * excess / length * 100.0 for k in MESH_BIAS_SLOPE_RANGE)
    out.update({
        "cell_over_length_pct": round(float(cell) / length * 100.0, 3),
        "expected_shift_pct": [round(lo, 3), round(hi, 3)],
        "f_res_verdict_mesh_band_hz": [round(f_res * (1.0 + lo / 100.0)),
                                       round(f_res * (1.0 + hi / 100.0))],
        "exceeds_tol": bool(hi > tol_pct),
    })
    if hi > tol_pct:
        out["note"] = (
            f"measured on a {cell:g} mm cell; the verdict mesh "
            f"({verdict_cell} mm) is expected to read {lo:.1f}-{hi:.1f} % "
            f"higher, more than tol_pct={tol_pct:g} — 'converged' is a coarse-rig "
            f"statement; finish with polish_res_fine_mm")
    else:
        out["note"] = (f"measured on a {cell:g} mm cell; expected verdict-mesh "
                       f"shift {lo:.2f}-{hi:.2f} % is within tol_pct={tol_pct:g}")
    return out


def _polish_on_verdict_mesh(result: dict, *, f0_hz: float, tol_pct: float,
                            sim_dir: str | None, height: float,
                            match_target_db: float | None,
                            res_bg_mm: float | None, max_iter: int,
                            kw: dict,
                            res_fine_mm: float | None = None,
                            mesher: str = "gate",
                            band_hz: tuple | None = None) -> None:
    """Re-tune the converged geometry on the VERDICT rig's mesh (SR-1127).

    The tuner\'s λ/30 background mis-measures the resonance at sub-GHz:
    MEASURED on the SR-744 868 MHz n4/a8 board, λ/30 read 864.53 MHz where a
    3.0 mm background (the SR-651 gate recipe\'s) read 847.17 — a −2.0 %
    mesh-axis shift, while the air margin (115 → 86 mm, both ≥ λ0/4) moved
    it 0.00 % and the exported-board gate solve sat only −0.18 % further.
    A thin-dipole ladder at 868 MHz converges the same way (λ/30 −3.46 %,
    3.0 mm −1.79 %, 1.5 mm −1.51 % from build f0): the fine background is
    the trustworthy one. The sign is geometry-dependent (the 2.45 GHz
    straight IFA measured +1.8 % the OTHER way), so no constant can
    pre-compensate — the fix is to finish the tune on the mesh the verdict
    is made on.

    ``res_fine_mm`` (SR-2189) is the copper cell — the axis that dominates
    above ~2 GHz, where the trace-width cell the tuner meshes at hides a
    2 %-class shift the gate's 0.30 mm cell does not. Either knob may be
    ``None`` (that axis is left at the tuner's own value).

    Runs :func:`_arm_loop` (same law, same step) at
    ``lambda_frac = λ0 / res_bg_mm``, warm-started from the coarse best with
    the tap arc HELD and the detector seeded with the coarse ``f_res`` —
    the coarse phase paid for that knowledge. Mutates ``result`` in place:
    appends the fine solves to ``history`` (rows tagged ``rig="polish"``),
    replaces ``best``/``dims`` with the fine-rig solve, sets ``converged``
    to the polish verdict, and records a ``polish`` block. On a solver
    error the coarse result stands and ``polish`` carries the error.
    """
    best = result["best"]
    coarse_res = best["resonance"]
    dims = best["dims"]
    lay = best.get("layout") or {}
    # SR-2907: re-tune at the KEPT solve's height, not kw's last stepped one.
    pkw = {**kw, "height_mm": float(dims.get("height_mm", height))}
    height = pkw["height_mm"]
    if res_bg_mm:
        pkw["lambda_frac"] = lambda0_mm(f0_hz) / res_bg_mm
    if res_fine_mm:
        pkw["res_fine_mm"] = float(res_fine_mm)
    # SR-2206: the verdict rig is a MESHER as well as a cell. At the same cell
    # and geometry the gate's general mesher read −0.6 % (2.44 GHz) / −1.5 %
    # (5.5 GHz) below the tuner's own; the polish grids like the gate.
    pkw["mesher"] = mesher
    if kw.get("meander") and lay.get("feed_arc_mm") is not None:
        pkw["feed_arc_mm"] = lay["feed_arc_mm"]
    arm0 = dims["arm_mm"]
    ff = (dims["feed_offset_mm"] / arm0
          if arm0 and dims.get("feed_offset_mm") is not None else 0.25)
    inner = _arm_loop(f0_hz=f0_hz, max_iter=max_iter, tol_pct=tol_pct,
                      sim_dir=sim_dir, tag="_polish", arm=arm0,
                      height=height, feed_frac=ff,
                      iter0=result["solves"], kw=pkw,
                      match_target_db=match_target_db, band_hz=band_hz,
                      track0=coarse_res["f_res_hz"], knob0="polish")
    polish: dict = {"mesher": mesher,
                    "res_bg_mm": res_bg_mm,
                    "res_fine_mm": res_fine_mm,
                    "lambda_frac": (round(pkw["lambda_frac"], 2)
                                    if res_bg_mm else None),
                    "coarse_f_res_hz": coarse_res["f_res_hz"],
                    "solves": len(inner.get("history", []))}
    for row in inner.get("history", []):
        row["rig"] = "polish"
    result["history"].extend(inner.get("history", []))
    result["solves"] = result["iterations"] = len(result["history"])
    if not inner.get("ok"):
        polish["ok"] = False
        polish["error"] = inner.get("error")
        polish.update(refusal_of(inner))
        result["polish"] = polish
        return
    pb = inner["best"]
    if pb is None:
        polish["ok"] = False
        polish["error"] = "polish produced no solve"
        result["polish"] = polish
        return
    pres = pb["resonance"]
    on_freq = abs(pres["detuning_pct"]) <= tol_pct
    matched = (match_target_db is None
               or (pres.get("s11_at_f0_db") is not None
                   and pres["s11_at_f0_db"] <= match_target_db))
    # SR-2192: with a band declared, the polish's verdict includes covering it.
    covered = ((coverage_of_resonance(pres) or {}).get("covered")
               if band_hz is not None else None)
    polish.update({
        "ok": True,
        "on_frequency": on_freq,
        "matched": (None if match_target_db is None else matched),
        "band_covered": covered,
        "converged": bool(on_freq and matched and covered is not False),
        "stop_reason": inner.get("stop_reason"),
        "f_res_hz": pres["f_res_hz"],
        # The rig disagreement itself: first polish solve = the SAME geometry
        # the coarse rig converged, re-measured on the verdict mesh.
        "mesh_shift_pct": round(
            (inner["history"][0]["f_res_hz"] / coarse_res["f_res_hz"] - 1.0)
            * 100.0, 3),
    })
    result["polish"] = polish
    result["best"] = pb
    result["dims"] = pb["dims"]
    result["converged"] = polish["converged"]
    result["best_pick"] = {**_best_pick(pb, tol_pct=tol_pct,
                                        match_target_db=match_target_db,
                                        band_hz=band_hz),
                           "rig": "polish"}


def _verdict_when_the_loop_ran_out(best: dict, stop_reason: str, *,
                                   tol_pct: float, match_target_db: float,
                                   r_tol_ohm: float,
                                   band_hz: tuple | None) -> tuple:
    """SR-2192: the loop ran on past the bar to centre R; when it could not
    (budget, a tap that cannot move, a broken law) the pre-SR-2192 verdict
    stands — on frequency and the bar met at f0 (and, with a band, the band
    covered) — and ``match`` says what stayed off. Returns ``(converged,
    match, stop_reason)``."""
    match = _match_objective(best, best, tol_pct=tol_pct,
                             match_target_db=match_target_db,
                             r_tol_ohm=r_tol_ohm, band_hz=band_hz)
    converged = bool(match["on_frequency"] and match["bar_met_at_f0"]
                     and match["band_covered"] is not False)
    if converged and not match["r_within_tol"]:
        stop_reason += (f"; the bar is met at f0 with R = "
                        f"{match['r_at_res_ohm']} Ω, outside "
                        f"{r_tol_ohm:g} Ω of 50")
    return converged, match, stop_reason


def _post_bar_probe_guard(anchor: dict | None, tol_pct: float):
    """The ``first_solve_guard`` for the pass after a post-bar tap step
    (SR-2292), or ``None`` when no such step is outstanding."""
    if anchor is None:
        return None
    return lambda probe: _grade_post_bar_probe(
        anchor["resonance"], probe["resonance"], tol_pct=tol_pct)


def _revert_post_bar_probe(tap_steps: list, history: list, inner: dict,
                           anchor: dict) -> str:
    """Record a reverted post-bar tap probe (SR-2292) on its tap step and its
    history row, and return the stop reason. ``best`` is untouched: the probe
    never ranks, so the bar-met solve it left is what ships."""
    probe = inner["probe"]
    step = tap_steps[-1] if tap_steps else {}
    step.update({"reverted": True, "revert_reason": inner["aborted"],
                 "probe_iter": probe.get("iter"),
                 "r_measured_ohm": probe["resonance"].get("r_at_res_ohm")})
    if history:
        history[-1]["reverted_tap_probe"] = True
    return (f"{inner['aborted']}; reverted to the bar-met solve (iter "
            f"{anchor.get('iter')}, feed_frac {step.get('feed_frac')}) and "
            f"stopped")


def _run_tap_pass(history: list, arm_steps: list, tap_steps: list,
                  probe_anchor: dict | None, *, tol_pct: float,
                  **pass_kw) -> dict:
    """One arm pass of the 2-D search, its solves appended to ``history`` /
    ``arm_steps``. With a post-bar probe outstanding (SR-2292) the pass's first
    solve is graded against ``probe_anchor``; a reverted probe comes back with
    ``aborted`` and its ``stop_reason`` recorded."""
    inner = _arm_loop(tol_pct=tol_pct,
                      first_solve_guard=_post_bar_probe_guard(probe_anchor,
                                                              tol_pct),
                      **pass_kw)
    history.extend(inner["history"])
    arm_steps.extend(inner.get("arm_steps", []))
    if inner.get("aborted"):
        inner["stop_reason"] = _revert_post_bar_probe(tap_steps, history,
                                                      inner, probe_anchor)
    return inner


def _tune_arm_and_tap(*, f0_hz: float, max_iter: int, tol_pct: float,
                      sim_dir: str | None, arm: float | None,
                      height: float, feed_frac: float,
                      match_target_db: float, arm_iter_per_tap: int,
                      feed_frac_bounds: tuple, kw: dict,
                      band_hz: tuple | None = None,
                      r_tol_ohm: float = R_TOL_OHM_DEFAULT,
                      height_ctl: dict | None = None) -> dict:
    """``tune_tap=True`` — the 2-D coordinate descent over ``(arm_mm,
    feed_frac)`` (issue SR-837), and with ``height_ctl`` the 3-D one over
    ``(arm_mm, feed_frac, height_mm)`` (SR-2272): the tap steps first while R
    is off, the height steps while X at the dip is off once R is within
    tolerance or the tap can no longer move (:func:`_advance_search`).
    Lifted out of :func:`tune_ifa` so the two modes read as two modes rather
    than one function with a branch down the middle; the sequence of solves
    is unchanged. SR-2192: the stop test is :func:`_match_objective` — the bar
    at f0 is a window, so R within ``r_tol_ohm`` of the port and (with a
    band) the band covered are part of "met"; ``match`` in the result says
    which parts were."""
    # --- issue SR-837: the 2-D search over (arm_mm, feed_frac) ---
    history: list[dict] = []
    best: dict | None = None
    converged = False
    spent = 0
    tap_steps: list[dict] = []
    arm_steps: list[dict] = []
    bounds = (float(feed_frac_bounds[0]), float(feed_frac_bounds[1]))
    stop_reason = "max_iter budget spent"
    match: dict | None = None
    # SR-2272: the height knob's state — its steps, the (height, X at the dip)
    # point of every pass, and which knob produced the pass in flight.
    hctl = height_ctl or {}
    height_steps: list[dict] = []
    x_points: list[tuple] = []
    # SR-2292: `probe_anchor` is the bar-met solve a post-bar tap step left,
    # while its probe is outstanding — the next pass's first solve is
    # graded against it.
    st = {"arm": arm, "feed_frac": feed_frac, "height": height, "t": 0,
          "last_knob": "start", "probe_anchor": None}

    while spent < max_iter:
        tag = f"_t{st['t']}" + (f"h{len(height_steps)}"
                                if st["last_knob"] == "height" else "")
        inner = _run_tap_pass(
            history, arm_steps, tap_steps, st["probe_anchor"],
            f0_hz=f0_hz, max_iter=min(arm_iter_per_tap, max_iter - spent),
            tol_pct=tol_pct, sim_dir=sim_dir, tag=tag, arm=st["arm"],
            height=st["height"], feed_frac=st["feed_frac"], iter0=spent,
            kw=kw, match_target_db=match_target_db, band_hz=band_hz,
            knob0=st["last_knob"])
        spent += len(inner["history"])
        if not inner["ok"]:
            return {**refusal_of(inner), "ok": False, "error": inner["error"], "history": history}
        if inner.get("aborted"):
            stop_reason = inner["stop_reason"]
            break
        st["probe_anchor"] = None
        # Two solves come back from a pass (SR-2193): `nearest` is the search's
        # state — the tap law is fitted from R at resonance, so the next tap
        # step reads it — and `cand` is the pass's best on the objective.
        # Before SR-2193 they were one solve, picked on detuning, and a −10 dB
        # iterate 2 % off f0 was discarded here for a −1.6 dB one on f0.
        run = inner["nearest"]
        cand = inner["best"]
        if run is None or cand is None:
            break
        # Rank on the joint objective: clears the bar at f0 first, then on
        # frequency, then the deeper match. Ranking on detuning alone would
        # keep a perfectly-tuned, unmatched geometry over a matched one, which
        # is the bug SR-837 and SR-2193 are about.
        if (best is None
                or _joint_cost(cand, tol_pct, match_target_db, band_hz)
                < _joint_cost(best, tol_pct, match_target_db, band_hz)):
            best = cand
        match = _match_objective(cand, run, tol_pct=tol_pct,
                                 match_target_db=match_target_db,
                                 r_tol_ohm=r_tol_ohm, band_hz=band_hz)
        x_points.append((st["height"], x_at_res(run["resonance"])))
        # SR-2272: a pass a height step produced grades THAT step, recorded
        # even on the pass that converges.
        hbroke = (grade_height_step(height_steps, run["resonance"], cand["resonance"])
                  if st["last_knob"] == "height" else None)
        if match["met"]:
            converged = True
            stop_reason = match["why"]
            break
        stopped = hbroke or _advance_search(
            st, inner=inner, run=run, match=match, tap_steps=tap_steps,
            height_steps=height_steps, x_points=x_points, history=history,
            hctl=hctl, f0_hz=f0_hz, match_target_db=match_target_db,
            bounds=bounds, kw=kw, budget_spent=spent >= max_iter)
        if stopped:
            stop_reason = stopped
            break
    height = st["height"]

    if not converged and best is not None:
        converged, match, stop_reason = _verdict_when_the_loop_ran_out(
            best, stop_reason, tol_pct=tol_pct, match_target_db=match_target_db,
            r_tol_ohm=r_tol_ohm, band_hz=band_hz)

    return {
        "ok": True,
        "converged": converged,
        "iterations": len(history),
        "solves": len(history),
        "tap_iterations": len(tap_steps),
        "stop_reason": stop_reason,
        # SR-2198: any pass that stopped on a mesh plateau marks its row.
        "mesh_limited": any(h.get("mesh_limited") for h in history),
        "history": history,
        "tap_steps": tap_steps,
        "arm_steps": arm_steps,
        "scaling_law": _scaling_law(history, height, kw.get("meander")),
        "tap_law": _tap_law(history, height),
        # SR-2272: the height knob's record — each step, the fitted slope,
        # and the height the search ended on.
        "height_steps": height_steps,
        "height_law": height_law(history, height_steps),
        "height_mm": height,
        # SR-2192: which parts of the objective the last pass met.
        "match": match,
        "dims": best["dims"] if best else None,
        "best": best,
        "best_pick": (_best_pick(best, tol_pct=tol_pct,
                                 match_target_db=match_target_db,
                                 band_hz=band_hz)
                      if best else None),
    }
