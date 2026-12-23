"""#596 — droop, overshoot, settling, ripple, switching frequency and efficiency.

A figure is ``{"value", "unit", "window_s"}``, or ``{"value": None, "unit", "reason"}`` when
the waveform does not hold it: the reason is the answer then, never a zero.
"""
from __future__ import annotations

import numpy as np

from .waveform import Steady, crop, integral

#: What each figure means. The result carries this text once.
DEFINITIONS = {
    "droop_v": (
        "mean output before the load rises, minus the lowest sample from the rise until the "
        "load falls again; ripple and the ESR step are part of it"),
    "overshoot_v": (
        "highest sample after the load falls back, minus the same mean before the first step. "
        "Op-amp: highest sample after the output's rise, minus the level it settles to"),
    "settling_s": (
        "time from the start of the step until the output stays within the stated band around "
        "the level it ends at; the slower of the two load steps. A run that ends outside the "
        "band, or is not steady at its end, did not settle"),
    "ripple_v": (
        "highest minus lowest output sample of one switching period (one burst with its pause "
        "when pulses come in bursts), the mean over the whole periods in the second half of a "
        "load phase; refused when the output still drifts there. whole_window_v is highest "
        "minus lowest over all of them, nearly twice as much where time steps "
        "miss a switching instant by a few ns. Where it is more than twice as much, the "
        "periods do differ, the output has that ripple, and it is the figure; per_period_v is "
        "the mean then"),
    "switching_frequency_hz": (
        "pulses per second over the same whole periods, counted from the voltage across the "
        "inductor. When pulses come in bursts, burst_hz is the rate of bursts and in_burst_hz "
        "the pulse rate inside one"),
    "efficiency": (
        "energy into the load, divided by the energy from the supply less the rise of the "
        "energy stored in the output capacitor and the inductor, over the same whole periods. "
        "Losses the model does not have (core loss, and what 'assumed' lists) are not in it"),
}
#: More stored energy than this share of the input is no steady state.
MOST_STORED = 0.25
#: Below this share of the input the output's energy is the solver's leakage, and no load.
LEAST_LOAD = 1e-6
#: The whole window's ripple against one period's from which on the periods are not alike.
UNEVEN = 2.0


def figure(value: float, unit: str, window: tuple[float, float] | None = None, **more) -> dict:
    out = {"value": float(f"{value:.6g}"), "unit": unit}
    if window is not None:
        out["window_s"] = [float(f"{w:.6g}") for w in window]
    return {**out, **more}


def missing(unit: str, reason: str, **more) -> dict:
    return {"value": None, "unit": unit, "reason": reason, **more}


def droop(t, v, before: Steady, start: float, end: float) -> dict:
    """The fall after a load step at ``start``, from the mean before it."""
    if not before.ok:
        return missing("V", f"no steady output before the step: {before.reason}")
    _, y = crop(t, v, start, end)
    return figure(max(before.mean - y.min(), 0.0), "V", (start, end),
                  from_v=float(f"{before.mean:.6g}"))


def overshoot(t, v, reference: Steady, start: float, end: float) -> dict:
    """The rise after a step at ``start``, above the mean of ``reference``."""
    if not reference.ok:
        return missing("V", f"no steady output to measure from: {reference.reason}")
    _, y = crop(t, v, start, end)
    return figure(max(y.max() - reference.mean, 0.0), "V", (start, end),
                  from_v=float(f"{reference.mean:.6g}"))


def settling(t, v, start: float, end: float, final: Steady, band_v: float) -> dict:
    """The time until ``v`` stays within ``band_v`` of the level it ends at."""
    band = {"band_v": float(f"{band_v:.6g}")}
    if not final.ok:
        return missing("s", f"did not settle: {final.reason}", settled=False, **band)
    ct, cv = crop(t, v, start, end)
    outside = np.flatnonzero(np.abs(cv - final.mean) > band_v)
    if outside.size == 0:
        return figure(0.0, "s", (start, end), settled=True, never_left_the_band=True, **band)
    last = int(outside[-1])
    if last == ct.size - 1 or ct[last] >= final.start:
        why = (f"the steady ripple of {final.ripple * 1e3:.3g} mV leaves the band of "
               f"+/-{band_v * 1e3:.3g} mV" if final.ripple > band_v else
               f"it leaves the band of +/-{band_v * 1e3:.3g} mV until {ct[last] * 1e6:.4g} us")
        return missing("s", f"did not settle: {why}", settled=False, **band)
    a, b = abs(cv[last] - final.mean), abs(cv[last + 1] - final.mean)
    back = ct[last] + (ct[last + 1] - ct[last]) * (a - band_v) / (a - b)
    return figure(back - start, "s", (start, end), settled=True, **band)


def slower(a: dict, b: dict, names: tuple[str, str]) -> dict:
    """The longer of two settling times. One that never came is longer than any."""
    for f, name in ((a, names[0]), (b, names[1])):
        if f["value"] is None:
            return {**f, "after": name}
    return {**a, "after": names[0]} if a["value"] >= b["value"] else {**b, "after": names[1]}


def ripple(at: Steady) -> dict:
    if not at.ok:
        return missing("V", at.reason)
    value, more = at.cycle_ripple, {"cycles": at.cycles.count,
                                    "whole_window_v": float(f"{at.ripple:.6g}")}
    if at.ripple > UNEVEN * at.cycle_ripple:
        value = at.ripple
        more |= {"per_period_v": float(f"{at.cycle_ripple:.6g}"), "note": (
            f"over all periods, because they differ, as when pulses are left out here and "
            f"there; one period has {at.cycle_ripple * 1e3:.3g} mV on average")}
    return figure(value, "V", (at.start, at.end), **more)


def switching_frequency(at: Steady, nominal_hz: float | None = None) -> dict:
    """The pulse rate; with ``nominal_hz``, whether the part left pulses out."""
    if at.cycles is None or at.cycles.count == 0:
        return missing("Hz", at.reason or "no switching pulses")
    if not at.ok:
        return missing("Hz", at.reason)
    c = at.cycles
    rate = c.pulses.size / (c.end - c.start)
    more: dict = {"pulses_skipped": c.bursts or (
        rate < 0.9 * nominal_hz if nominal_hz else None)}
    if c.bursts:
        more |= {"burst_hz": float(f"{c.count / (c.end - c.start):.6g}"),
                 "in_burst_hz": float(f"{1 / c.in_burst_s:.6g}") if c.in_burst_s else None,
                 "pulses_per_burst": float(f"{c.pulses.size / c.count:.3g}")}
    elif nominal_hz is None:
        more["note"] = "evenly spaced pulses: whether some were skipped is not known"
    return figure(rate, "Hz", (c.start, c.end), **more)


def efficiency(t, p_in, p_out, stored, at: Steady) -> dict:
    """``p_in`` / ``p_out`` in W and ``stored`` in J, sample by sample."""
    if not at.ok:
        return missing("1", at.reason)
    e_in = integral(t, p_in, at.start, at.end)
    e_out = integral(t, p_out, at.start, at.end)
    rise = float(np.interp(at.end, t, stored) - np.interp(at.start, t, stored))
    used = e_in - rise
    if e_out <= LEAST_LOAD * max(e_in, 0.0):
        return missing("1", "the load takes no energy in this phase")
    if e_in <= 0 or used <= 0 or abs(rise) > MOST_STORED * e_in:
        return missing("1", f"{rise:.3g} J went into the output capacitor and the inductor, "
                            f"against {e_in:.3g} J from the supply: not a steady state")
    value = e_out / used
    if value > 1.002:
        return missing("1", f"the load takes {value:.4g} times what the supply gives; the model "
                            "makes energy, or holds some that is not counted")
    return figure(min(value, 1.0), "1", (at.start, at.end), input_w=float(
        f"{used / (at.end - at.start):.6g}"), stored_share=float(f"{rise / e_in:.2g}"))


__all__ = ["DEFINITIONS", "droop", "efficiency", "figure", "missing", "overshoot", "ripple",
           "settling", "slower", "switching_frequency"]
