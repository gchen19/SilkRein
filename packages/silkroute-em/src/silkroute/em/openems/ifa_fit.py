"""The longest arm a fold fits on the declared counterpoise edge (#116).

:func:`_ifa_layout` refuses an arm whose span needs a longer counterpoise
edge than the brief declared (SR-2194) — rightly, since the ground is the
antenna's other half. But it is reached only when that arm is BUILT, so the
tuner used to find the limit by walking into it, and the refusal threw the
whole tune away. The span is pure geometry, so the limit is known before the
first solve:

    need = x0 + (arm − n_limbs · amplitude) + w/2 + edge_gap  ≤  gnd_width

and inverting it gives ``arm_max_fit_mm``. This module computes it and acts
on it at three points:

1. **Before the first solve** (:func:`fit_before_solve`): refuse with zero
   solves when ``arm_max_fit_mm`` is below the synthesis bracket's lower edge
   — no arm that fits can resonate in band — and start at the limit, not
   past it, when the start estimate does not fit.
2. **In the start pass** (:func:`fit_the_step`, ``start_pass=True``): a step
   past the limit refuses when the law, from the solves made so far, puts
   the resonance at the limit more than :data:`FIT_REFUSE_MARGIN_PCT` above
   f0. Otherwise the step is clamped to the limit and that arm is solved once.
3. **In a later pass** (a tap, height or polish pass): a step past the limit
   is clamped and the pass ends at the limit instead of refusing. MEASURED,
   round 9 brief D call 5 (14 limbs × 6.5 mm, 50 mm edge, limit 138.4 mm):
   the start pass reached 815 MHz at arm 133.89 mm (f0 829 MHz, 1.7 % off);
   the tap step 0.25 → 0.297 moved the resonance to 935 MHz; the next arm
   step asked for 146.1 mm, the layout refused it, and the tune returned a
   refusal — discarding a solve 1.7 % from f0 that fitted. A pass that stops
   at the limit leaves that solve in ``best``.

The short side lives here too — :func:`_min_buildable_arm_mm` and
:func:`_min_arm_for`, the shortest arm a step may ask for (SR-2321), moved
from ``ifa_tune`` so both of the arm's geometric limits sit in one module.
"""
from __future__ import annotations

import inspect
import math

from .ifa_geometry import (
    _MEANDER_LIMB_ETA,
    _MIN_MEANDER_GAP_MM,
    _meander_hidden_mm,
    ifa_dimensions_mm,
)
from .ifa_sim import simulate_ifa as _simulate_ifa
from .ifa_tap_floor import arm_floor_mm, arm_floor_why

#: The start pass refuses a step past the limit only when the law puts the
#: resonance AT the limit more than this far above f0; inside it the limit is
#: solved once instead. MEASURED on round 9 D call 5: the one-point
#: quarter-wave step 108.76 → 125.27 mm predicted 829 MHz and measured 885
#: (6.7 % off), so a margin under that would refuse folds the next solve could
#: have shown to fit. Calls 1 and 2 (6 and 10 limbs) put the limit 26 % and
#: 12 % above f0 and still refuse after their one solve.
FIT_REFUSE_MARGIN_PCT = 10.0


#: ``simulate_ifa``'s own defaults for the edge terms — the layout is built
#: with them, so the limit must be computed with them, not a re-stated copy.
#: Read once at import, from the unwrapped function: a test that monkeypatches
#: ``simulate_ifa`` with a stand-in must not change the board's geometry.
_SIM_DEFAULTS = {
    k: p.default for k, p in
    inspect.signature(inspect.unwrap(_simulate_ifa)).parameters.items()
    if k in ("trace_width_mm", "edge_gap_mm", "gnd_width_mm")}


def _sim_default(name: str):
    return _SIM_DEFAULTS[name]


def _edge_terms(kw: dict) -> tuple[float, float, float, float]:
    """``(gnd_width, x0, w, edge_gap)`` exactly as :func:`_ifa_layout` reads
    them, ``x0`` rounded the way it rounds it."""
    w = float(kw.get("trace_width_mm", _sim_default("trace_width_mm")))
    gap = float(kw.get("edge_gap_mm", _sim_default("edge_gap_mm")))
    gnd = float(kw.get("gnd_width_mm", _sim_default("gnd_width_mm")))
    x0 = round(max(gap + w / 2.0, 1.0), 6)
    return gnd, x0, w, gap


def _fold_mm(meander: dict | None) -> float:
    """``n_limbs × amplitude`` — the copper the fold stands up off the span."""
    if not meander:
        return 0.0
    return float(meander["n_limbs"]) * float(meander["amplitude_mm"])


def arm_max_fit_mm(kw: dict) -> float:
    """The longest arm (unfolded centreline, mm) whose span fits the declared
    ``gnd_width_mm`` edge — :func:`_ifa_layout`'s refusal inverted. Floored to
    0.1 µm so an arm AT the limit builds."""
    gnd, x0, w, gap = _edge_terms(kw)
    arm = gnd - x0 - w / 2.0 - gap + _fold_mm(kw.get("meander"))
    return math.floor(arm * 1e4) / 1e4


def _lower_edge_mm(kw: dict, *, f0_hz: float, height: float,
                   feed_frac: float) -> float:
    """The synthesis bracket's lower edge on the unfolded arm: SR-2964's
    ``arm_min_mm`` plus the copper the fold hides (as ``ifa_sim`` widens it)."""
    dims = ifa_dimensions_mm(
        f0_hz, kw.get("eps_r", 4.4), kw.get("h_mm", 0.8), height_mm=height,
        trace_width_mm=float(kw.get("trace_width_mm",
                                    _sim_default("trace_width_mm"))),
        feed_frac=feed_frac)
    return float(dims["arm_min_mm"]) + _meander_hidden_mm(kw.get("meander"))


def _edge_sentence(kw: dict, fit: float) -> str:
    gnd, x0, w, gap = _edge_terms(kw)
    m = kw.get("meander")
    fold = (f"a {m['n_limbs']}-limb x {float(m['amplitude_mm']):g} mm fold"
            if m else "a straight arm")
    return (f"{fold} fits arms up to arm_max_fit_mm={fit:.2f} on the declared "
            f"gnd_width_mm={gnd:g} edge (short {x0:g} mm in, {gap:g} mm edge "
            f"gap, {w:g} mm trace)")


def fit_before_solve(kw: dict, *, f0_hz: float, height: float,
                     feed_frac: float, arm: float | None) -> dict:
    """Step 1, before ``tune_ifa`` solves anything:
    ``{arm_max_fit_mm, arm, refusal, start_clamped}``.

    ``refusal`` — a whole ``tune_ifa`` result, ``ok`` False at zero solves —
    is set when no arm that fits can reach the bracket, or when the caller
    asked for an arm (``arm`` given) that does not fit: that is a request for
    a board the edge cannot hold, refused as the layout would refuse it.
    ``arm`` is the start to use: the caller's, or ``None`` (the tuner's own
    start) — unless that start would not fit, in which case it is the limit
    and ``start_clamped`` carries the estimate it replaced. The start is a
    guess; the longest arm that fits is the nearest guess that can be built.
    """
    fit = arm_max_fit_mm(kw)
    meander = kw.get("meander")
    lo = _lower_edge_mm(kw, f0_hz=f0_hz, height=height, feed_frac=feed_frac)
    out = {"arm_max_fit_mm": fit, "arm": arm, "refusal": None,
           "start_clamped": None}

    def refuse(why: str) -> dict:
        out["refusal"] = {"ok": False, "error": why, "history": [],
                          "solves": 0, "arm_max_fit_mm": fit}
        return out

    if fit < lo:
        return refuse(
            f"{_edge_sentence(kw, fit)}, and the synthesis bracket's shortest "
            f"arm at {f0_hz / 1e6:.1f} MHz is {lo:.2f} mm (#116): no arm that "
            f"fits can resonate in band, so nothing was solved. "
            + _would_fit_sentence(kw, eff_need=lo - _meander_hidden_mm(meander),
                                  height=height))
    if arm is not None:
        if arm > fit:
            _gnd, x0, w, gap = _edge_terms(kw)
            need = x0 + arm - _fold_mm(meander) + w / 2.0 + gap
            return refuse(
                f"arm_mm={arm:g} was requested and does not fit: it needs a "
                f"{need:.2f} mm counterpoise edge, and "
                f"{_edge_sentence(kw, fit)} (#116). Nothing was solved.")
        return out
    # The tuner's own start: ``_folded_start_mm`` for a fold, the synthesized
    # quarter wave for a straight arm — the same number either way.
    start = float(ifa_dimensions_mm(
        f0_hz, kw.get("eps_r", 4.4), kw.get("h_mm", 0.8), height_mm=height,
        trace_width_mm=float(kw.get("trace_width_mm",
                                    _sim_default("trace_width_mm"))),
        feed_frac=feed_frac)["arm_mm"]) + _meander_hidden_mm(meander)
    if start > fit:
        out["arm"], out["start_clamped"] = fit, round(start, 4)
    return out


def stamp_fit(result: dict, fit: dict) -> dict:
    """Put the limit (and a clamped start) on a finished ``tune_ifa`` result."""
    result["arm_max_fit_mm"] = fit["arm_max_fit_mm"]
    if fit["start_clamped"] is not None:
        result["start_clamped_to_fit_from_mm"] = fit["start_clamped"]
    return result


def _would_fit_sentence(kw: dict, *, eff_need: float, height: float) -> str:
    """Step 4 — what fold would fit an arm whose EFFECTIVE length must be
    ``eff_need``. A fold of ``n`` limbs × ``A`` fits when
    ``eff_need + (1 − η)·n·A ≤ C + n·A``, i.e. ``n·A ≥ (eff_need − C) / η``
    with ``C`` the straight span the edge allows; ``η`` is the fitted limb
    weight (:data:`_MEANDER_LIMB_ETA`), so the figure is a model estimate."""
    gnd, x0, w, gap = _edge_terms(kw)
    c = gnd - x0 - w / 2.0 - gap
    if eff_need <= c:
        return ""
    need_na = (eff_need - c) / _MEANDER_LIMB_ETA
    m = kw.get("meander") or {}
    parts = [(f"By the η={_MEANDER_LIMB_ETA:g} fold model the edge needs "
              f"n_limbs x amplitude ≥ {need_na:.0f} mm at height_mm="
              f"{height:g} (a taller arm lowers it)")]
    n_max = int(c // (w + _MIN_MEANDER_GAP_MM)) // 2 * 2   # limb-gap floor
    amp = float(m.get("amplitude_mm") or 0.0)
    depth = kw.get("antenna_depth_max_mm")
    amp_cap = (float(depth) - height - w / 2.0 - gap) if depth else None
    if amp > 0:
        n = 2 * math.ceil(need_na / amp / 2.0)
        parts.append(f"{n} limbs at {amp:g} mm"
                     + ("" if n <= n_max else
                        f" (over the {n_max}-limb gap floor at this trace)"))
    if amp_cap and amp_cap > 0:
        n = 2 * math.ceil(need_na / amp_cap / 2.0)
        parts.append(f"{n} limbs at the {amp_cap:.2f} mm amplitude the "
                     f"antenna_depth_max_mm={float(depth):g} region allows"
                     + ("" if n <= n_max else
                        f" (over the {n_max}-limb gap floor at this trace)"))
    return "; e.g. ".join(parts) + "."


def _last_point(history: list, hidden: float, height: float):
    """``(total_k, f_k, arm_k)`` of the last in-window solve, or ``None``."""
    for h in reversed(history):
        if h.get("resonance_in_window") is False or not h.get("f_res_hz"):
            continue
        return h["arm_mm"] - hidden + height, float(h["f_res_hz"]), h["arm_mm"]
    return None


def fit_the_step(step: dict, history: list, *, f0_hz: float, height: float,
                 kw: dict, start_pass: bool) -> dict | None:
    """Steps 2 and 3, on one arm step. Pure math, no solver.

    ``None`` when the step fits (or asks for nothing). A step past the limit
    is CLAMPED to it in place (``clamped_long``, ``how``, ``f_predicted_hz``
    at the limit) and ``None`` is returned, so the limit is solved — unless
    the limit has already been solved in this pass, or this is the start pass
    and the law puts the limit more than :data:`FIT_REFUSE_MARGIN_PCT` above
    f0. Then ``{refuse, reason}``: ``refuse`` True in the start pass (the
    tune refuses), False in a later one (the pass stops and keeps its best).
    """
    arm = step.get("arm_mm")
    fit = arm_max_fit_mm(kw)
    if arm is None or arm <= fit:
        return None
    meander = kw.get("meander")
    hidden = _meander_hidden_mm(meander)
    pt = _last_point(history, hidden, height)
    m = float(step.get("m") or 1.0)
    f_edge = (pt[1] * (pt[0] / (fit - hidden + height)) ** m
              if pt and fit - hidden + height > 0 else None)
    over_pct = (f_edge / f0_hz - 1.0) * 100.0 if f_edge else None
    solved_at_limit = any(abs(h["arm_mm"] - fit) < 1e-3 for h in history)
    if solved_at_limit or (start_pass and over_pct is not None
                           and over_pct > FIT_REFUSE_MARGIN_PCT):
        f_k = f"{pt[1] / 1e6:.1f} MHz at arm {pt[2]:.2f} mm" if pt else "n/a"
        eff_need = (pt[0] * (pt[1] / f0_hz) ** (1.0 / m) - height
                    if pt else fit - hidden)
        reason = (
            f"the arm needed to reach {f0_hz / 1e6:.1f} MHz ({arm:.2f} mm by "
            f"{step.get('how', 'the arm law')}, from {f_k}) does not fit: "
            f"{_edge_sentence(kw, fit)} (#116)"
            + ("; the solve at the limit already measured above f0"
               if solved_at_limit else
               f"; the law puts the resonance at the limit "
               f"{over_pct:.1f} % above f0")
            + ". " + _would_fit_sentence(kw, eff_need=eff_need, height=height))
        return {"refuse": start_pass, "reason": reason.rstrip(" "),
                "arm_max_fit_mm": fit}
    step.update(arm_mm=fit, clamped_long=True, f_predicted_hz=f_edge,
                how=(f"{step.get('how', '')}, CLAMPED at the longest arm the "
                     f"fold fits ({fit:.2f} mm, #116; asked {arm:.2f})"))
    return None


def fit_next_arm(step: dict, history: list, *, after, f0_hz: float,
                 height: float, kw: dict, start_pass: bool) -> tuple:
    """``(arm, stop_reason, refusal)`` for the arm loop's next solve.

    A step that fits goes through ``after`` (``_arm_after_step``) untouched;
    one past the limit is clamped, or ends the pass (``stop_reason``), or —
    in the start pass, see :func:`fit_the_step` — refuses the tune
    (``refusal``, which is also the stop reason)."""
    over = fit_the_step(step, history, f0_hz=f0_hz, height=height, kw=kw,
                        start_pass=start_pass)
    if over:
        return None, over["reason"], over["reason"] if over["refuse"] else None
    arm, repeat = after(step, history)
    return arm, repeat, None


# --- the short side: the shortest arm a step may ask for (moved from ifa_tune) ---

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
