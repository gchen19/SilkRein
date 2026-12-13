"""SR-2381 — say when the FOLD bounded the tap, and name the fold that would not.

On a folded arm the tap can only land on the reachable segments
(:func:`ifa_geometry._reachable_taps`, SR-991), and SR-1094's
:func:`ifa_laws._limb_bound_tap_step` clamps every tap step to the segment
the tap is on. That record lived only in the step that was clamped. MEASURED
(SR-2362 round 2, brief E, LoRa 915 MHz on a 60 mm edge): a 4 × 8 mm fold left
4.9 mm of straight arm between the short and the first limb, the tap law
wanted ≈ 26 mm of arc to lift R from 26.7 Ω toward 50 Ω, and the tune spent
seven solves (5272 s) walking the tap to the end of that segment before
stopping on a bare ``matched_at_f0`` failure. A 2 × 8 mm fold of the same arm
converged in four. The antenna was fine; the fold was the limit, and nothing
at the top of the result said so.

:func:`tap_reach_block` reads the search's own record — the tap steps the
fold bounded, the arc each one wanted, and the measured R on the segment the
tap ended on — and reports the two numbers plus a **remedy** computed from
:func:`ifa_geometry.meander_arm_mm` and the SR-2194 edge check, with no solve.
It does not choose the fold: SR-1094's rule stands (a different segment, and a
different fold, is a different antenna), so the call stays the agent's.

A straight arm, or a fold whose tap was never bounded, carries no block —
which is what separates "the fold held the tap" from "the counterpoise holds
the match" (the B/C/D briefs' diagnosis).
"""
from __future__ import annotations

from .ifa_geometry import _reachable_taps, meander_arm_mm

_EPS = 1e-3

#: The lever when no fold at this arm holds the wanted arc (SR-2321's pattern:
#: name what moves the bound, since the tap cannot).
SECOND_KNOB = ("the rest of the match is a second knob, not the tap: "
               "tune_height=True steps the height on X at the dip, or "
               "add a series element at the feed")


def _bounded_steps(tap_steps: list) -> list:
    return [s for s in tap_steps or []
            if s.get("limb_bounded") or s.get("segment_cross")]


def _fold_fit(arm_mm: float, n_limbs: int, amplitude_mm: float, *,
              trace_width_mm: float, gnd_width_mm: float,
              edge_gap_mm: float) -> dict | None:
    """One candidate fold at this arm: its first reachable segment and the
    counterpoise edge it needs (the same sum ``_ifa_layout`` refuses on,
    SR-2194). ``None`` when the fold is not buildable."""
    try:
        fold = meander_arm_mm(arm_mm, trace_width_mm, n_limbs=n_limbs,
                              amplitude_mm=amplitude_mm)
    except ValueError:
        return None
    x0 = max(edge_gap_mm + trace_width_mm / 2.0, 1.0)
    need = x0 + fold["span_mm"] + trace_width_mm / 2.0 + edge_gap_mm
    return {"n_limbs": int(n_limbs), "amplitude_mm": round(amplitude_mm, 3),
            "first_segment_mm": round(fold["pitch_mm"] / 2.0, 3),
            "span_mm": round(fold["span_mm"], 3),
            "edge_needed_mm": round(need, 3),
            "fits_edge": need <= gnd_width_mm + 1e-6}


def fold_remedy(*, wanted_arc_mm: float | None, arm_mm: float,
                n_limbs: int, amplitude_mm: float, trace_width_mm: float,
                gnd_width_mm: float, edge_gap_mm: float) -> dict:
    """The fold whose FIRST reachable segment holds ``wanted_arc_mm`` at this
    arm and still fits the declared edge — no solve.

    Candidates are the even limb counts from the current one down to 2, each
    at the current amplitude and at the amplitude whose span just fills the
    edge (lower lengthens every run; higher is what lets fewer limbs fit, and
    costs board height). The pick is the
    covering fold with the FEWEST limbs at the current amplitude — the
    longest first segment, so the most margin over the want (SR-2411) — then
    the same at the edge-filling amplitude — except that a CURRENT fold
    which already covers and fits is kept (SR-2443); when none
    covers, the fewest-limb fold that fits at the current amplitude (the most
    a fold at this height holds) with ``covers: False`` and the second knob
    named. ``candidates`` lists every fold that was considered.
    """
    x0 = max(edge_gap_mm + trace_width_mm / 2.0, 1.0)
    span_room = gnd_width_mm - x0 - trace_width_mm / 2.0 - edge_gap_mm
    cands: list[dict] = []
    for n in range(int(n_limbs), 1, -2):
        amps = [float(amplitude_mm)]
        # The amplitude whose span just fills the edge: below the current
        # one it lengthens every run; above it, it is what lets a fold with
        # fewer limbs fit at all (a taller fold — check the height you have).
        a_fit = round((arm_mm - span_room) / n + 0.01, 2)   # just inside
        if a_fit > 0.0 and abs(a_fit - float(amplitude_mm)) > _EPS:
            amps.append(a_fit)
        for a in amps:
            c = _fold_fit(arm_mm, n, a, trace_width_mm=trace_width_mm,
                          gnd_width_mm=gnd_width_mm, edge_gap_mm=edge_gap_mm)
            if c is None:
                continue
            c["covers"] = (wanted_arc_mm is not None
                           and c["first_segment_mm"] + _EPS >= wanted_arc_mm)
            c["current"] = (n == int(n_limbs)
                            and abs(a - float(amplitude_mm)) < _EPS)
            cands.append(c)
    fit = [c for c in cands if c["fits_edge"]]
    same_amp = [c for c in fit if abs(c["amplitude_mm"] - amplitude_mm) < _EPS]
    # SR-2411: the FEWEST-limb covering fold — the longest first segment, so
    # the most margin over the want — at the current amplitude first, then
    # at the edge-filling one.
    def _fewest(pool):
        cov = [c for c in pool if c["covers"]]
        return min(cov, key=lambda c: c["n_limbs"]) if cov else None
    # SR-2443: a current fold that already holds the want is kept — a different
    # fold is a different antenna (SR-1094), and nothing is gained by re-tuning.
    keep = next((c for c in fit if c["current"] and c["covers"]), None)
    pick = keep or _fewest(same_amp) or _fewest(fit)
    covers = pick is not None
    if pick is None and same_amp:
        pick = min(same_amp, key=lambda c: c["n_limbs"])
    out = {"covers": covers, "fold": pick, "candidates": cands,
           "gnd_width_mm": round(gnd_width_mm, 3)}
    want = (f"{wanted_arc_mm:.1f} mm" if wanted_arc_mm is not None
            else "the arc the tap needs")
    if pick is None or (pick["current"] and not covers):
        out["detail"] = (f"no fold of this {arm_mm:.1f} mm arm with fewer "
                         f"limbs fits the {gnd_width_mm:g} mm edge — "
                         f"{SECOND_KNOB}")
        return out
    body = (f"{pick['n_limbs']} limbs x {pick['amplitude_mm']:g} mm puts "
            f"{pick['first_segment_mm']:.1f} mm on the first segment and "
            f"spans {pick['span_mm']:.1f} mm (needs "
            f"{pick['edge_needed_mm']:.1f} of {gnd_width_mm:g} mm)")
    if keep is not None:
        out["kept_current"] = True
        out["detail"] = (f"{body} — the current fold already holds {want}; "
                         f"keep it (a different fold is a different "
                         f"antenna)")
    elif covers:
        out["detail"] = (f"{body} — that holds {want}; a different fold is a "
                         f"different antenna, so the arm re-tunes")
    else:
        most = max(fit, key=lambda c: c["first_segment_mm"])
        stretch = ("" if most is pick else
                   f" (a {most['amplitude_mm']:g} mm amplitude at "
                   f"{most['n_limbs']} limbs stretches it to "
                   f"{most['first_segment_mm']:.1f} mm, the most any fold of "
                   f"this arm holds inside the edge)")
        out["detail"] = (f"{body}{stretch} — short of {want}; {SECOND_KNOB}")
    return out


def _segment_of(arc: float, reach: list) -> tuple:
    return min(reach, key=lambda s: abs(min(max(arc, s[2]), s[3]) - arc))


def tap_reach_block(tap_steps: list, history: list, *, meander: dict | None,
                    trace_width_mm: float, gnd_width_mm: float,
                    edge_gap_mm: float) -> dict | None:
    """The ``tap_reach`` block, or ``None`` on a straight arm or when no tap
    step was limb-bounded or crossed a segment."""
    steps = _bounded_steps(tap_steps)
    if not meander or not steps:
        return None
    n = int(meander["n_limbs"])
    amp = float(meander["amplitude_mm"])
    wanted = next((s["wanted_arc_mm"] for s in reversed(steps)
                   if s.get("wanted_arc_mm") is not None), None)
    rows = [h for h in history or [] if h.get("feed_arc_mm") is not None
            and h.get("rig") != "polish"]
    arm = float(rows[-1]["arm_mm"] if rows else steps[-1]["arm_mm"])
    fold = meander_arm_mm(arm, trace_width_mm, n_limbs=n, amplitude_mm=amp)
    reach = _reachable_taps(n, amp, fold["pitch_mm"], trace_width_mm)
    first = reach[0][3]
    end_arc = float(rows[-1]["feed_arc_mm"]) if rows else None
    seg = _segment_of(end_arc, reach) if end_arc is not None else None
    on_seg = [h["r_at_res_ohm"] for h in rows
              if seg and h.get("r_at_res_ohm") is not None
              and seg[2] - _EPS <= float(h["feed_arc_mm"]) <= seg[3] + _EPS]
    r_max = round(max(on_seg), 1) if on_seg else None
    remedy = fold_remedy(wanted_arc_mm=wanted, arm_mm=arm, n_limbs=n,
                         amplitude_mm=amp, trace_width_mm=trace_width_mm,
                         gnd_width_mm=gnd_width_mm, edge_gap_mm=edge_gap_mm)
    on_first = seg is not None and seg[2] <= _EPS and seg[3] > _EPS
    where = (f"the first limb of this {n} x {amp:g} mm fold holds "
             f"{first:.1f} mm" if on_first or seg is None else
             f"it ended on the reachable segment [{seg[2]:.1f}, "
             f"{seg[3]:.1f}] mm of this {n} x {amp:g} mm fold (the first "
             f"limb holds {first:.1f} mm)")
    want = (f"the tap wants {wanted:.1f} mm of arc" if wanted is not None
            else "the tap crossed segments without a law to aim by")
    r_txt = (f" — R cannot rise above ~{r_max:.0f} Ω here" if r_max is not None
             and wanted is not None and end_arc is not None and wanted > end_arc
             else (f" — R reached {r_max:.0f} Ω here" if r_max is not None
                   else ""))
    return {
        "bounded_by": "fold",
        "wanted_arc_mm": wanted,
        "segment_arc_mm": ([round(seg[2], 3), round(seg[3], 3)]
                           if seg else None),
        "tap_arc_mm": round(end_arc, 3) if end_arc is not None else None,
        "first_segment_mm": round(first, 3),
        "n_limbs": n,
        "amplitude_mm": amp,
        "arm_mm": round(arm, 3),
        "r_max_on_segment_ohm": r_max,
        "bounded_steps": [s.get("tap_iter") for s in steps],
        "detail": f"{want}; {where}{r_txt}",
        "remedy": remedy,
    }


def apply_tap_reach(result: dict, kw: dict) -> None:
    """Attach ``tap_reach`` to a ``tune_ifa`` result and, when the run did not
    converge, lead ``stop_reason`` with it (SR-2381). Mutates ``result``."""
    if not result.get("ok"):
        return
    block = tap_reach_block(
        result.get("tap_steps") or [], result.get("history") or [],
        meander=kw.get("meander"),
        trace_width_mm=float(kw.get("trace_width_mm", 0.6)),
        gnd_width_mm=float(kw.get("gnd_width_mm", 40.0)),
        edge_gap_mm=float(kw.get("edge_gap_mm", 1.0)))
    if block is None:
        return
    result["tap_reach"] = block
    if not result.get("converged"):
        result["stop_reason"] = (
            f"TAP REACH BOUND BY THE FOLD: {block['detail']}; "
            f"remedy: {block['remedy']['detail']} — then: "
            f"{result.get('stop_reason')}")
