"""#596 — the figures of one finished run, and how far each can be trusted."""
from __future__ import annotations

from itertools import pairwise

import numpy as np
from silkrein.analysis.spice_models import UNVERIFIED, USER_SUPPLIED

from . import figures as fig
from . import opamp, switchers
from .benches import Bench, Times, edge_s, output_levels
from .linear import LDO
from .request import Values
from .waveform import Steady, as_waves, mean, rising_edges, steady_window

VENDOR, DATASHEET, GENERIC = "vendor", "from_datasheet", "generic"
FIDELITY = {
    VENDOR: "the vendor's own SPICE model ran; how far it follows the part is the vendor's word",
    DATASHEET: ("a behavioural model filled with the numbers given for this part, and none of "
                "the numbers this figure hangs on was assumed. That they are the datasheet's is "
                "the caller's word ('source'), and the control loop is a textbook one, not "
                "the part's. Or a model file of which the caller says that it was made from the "
                "datasheet"),
    USER_SUPPLIED: ("a model file ran, and nothing says who made it: 'fidelity' in the candidate's "
                    "'model' does"),
    UNVERIFIED: ("a model file from a site that is no known vendor's ran, and nothing says who "
                 "made it: 'fidelity' in the candidate's 'model' does"),
    GENERIC: ("a behavioural model in which a number this figure hangs on was assumed; 'assumed' "
              "names it. Or a model file of which the caller says that it is generic. It says what "
              "such a part does, not what this one does"),
}
CONVERTER_METRICS = {
    "droop_v": "V", "overshoot_v": "V", "settling_s": "s",
    "ripple_low_load_v": "V", "ripple_high_load_v": "V",
    "switching_frequency_low_load_hz": "Hz", "switching_frequency_high_load_hz": "Hz",
    "efficiency_low_load": "1", "efficiency_high_load": "1",
}
OPAMP_METRICS = {"overshoot_v": "V", "settling_s": "s", "slew_rate_v_per_s": "V/s",
                 "gain_error_v": "V", "supply_current_a": "A"}
STARTUP_METRICS = {"startup_time_s": "s", "startup_overshoot_v": "V"}


def metric_units(bench: Bench) -> dict[str, str]:
    if bench.kind == opamp.OPAMP:
        return OPAMP_METRICS
    return CONVERTER_METRICS | (STARTUP_METRICS if bench.startup else {})


def _edges(bench: Bench, t: np.ndarray, w: dict[str, np.ndarray]) -> np.ndarray | None:
    """When current starts to build in the inductor: the pulses, read the same way for a
    model and for a vendor's part."""
    if bench.kind == LDO:
        return None
    vin = bench.values["vin_v"]
    across = (w["sw"] - w["out"]) if bench.kind == switchers.BUCK else (vin - w["sw"])
    on = vin - bench.values["vout_v"] if bench.kind == switchers.BUCK else vin
    return rising_edges(t, across, 0.4 * on, 0.15 * on)


class Failed(Exception):
    """The run finished and has no figures: ``status`` and a reason. ``sides``: where the output
    was, ``low`` or ``high``, when it was not where it belongs. ``longer``: the times to make
    longer, when it was still moving at the end of each phase that it missed. ``nearer``: did it
    come nearer in all of them? ``bench``: the numbers that decided it and that the bench
    assumes."""

    def __init__(self, status: str, reasons: list[str], sides: frozenset[str] = frozenset(),
                 longer: tuple[str, ...] = (), *, nearer: bool = True,
                 bench: tuple[str, ...] = ()) -> None:
        super().__init__("; ".join(reasons))
        self.status, self.reasons = status, reasons
        self.sides, self.longer, self.nearer = sides, longer, nearer
        self.bench = bench


def _still_moving(t, y, start: float, end: float, target: float, band_v: float,
                  edges: np.ndarray | None, *, short: bool) -> str | None:
    """Is ``y`` at the end of a phase still on a way that may lead to ``target``? "nearer" or
    "away", as it came or went; else ``None``. Read from the means of three equal
    parts. One that comes nearer has to be fast enough, as for one exponential. One that goes
    away counts where it does so ever more slowly, as before the loop turns it round after a
    load step. In a phase that is ``short``, less than the loop needs, any movement counts:
    there the loop has hardly begun to act."""
    inside = [] if edges is None else edges[(edges >= start) & (edges <= end)]
    bounds = inside if len(inside) > 9 else np.linspace(start, end, 25)    # whole periods
    means = np.asarray([mean(t, y, a, b) for a, b in pairwise(bounds)])
    each = means.size // 3
    means = means[-3 * each:]
    first, mid, last = means.reshape(3, each).mean(axis=1)
    at = np.arange(means.size)
    rest = means - np.polyval(np.polyfit(at, means, 2), at)
    loose = 2 * float(rest.std()) / each ** 0.5     # what such a mean moves by without a cause
    side = 1 if target > first else -1
    before, now, gap = side * (mid - first), side * (last - mid), side * (target - last)
    if before + now < -max(loose, 0.01 * abs(gap)):
        return "away" if short or now > 0.9 * before else None      # a steady fall is no trough
    if short and max(abs(before), abs(now), before + now) > max(loose, 1e-3 * abs(gap)):
        return "nearer" if now > 0 else "away"
    if gap <= band_v:                               # it came into the band during the phase
        return "nearer" if before + now > loose else None
    if now <= max(loose, 0.01 * gap):
        return None
    slower = now / before if before > now else 1.0
    return "nearer" if slower == 1 or now * slower / (1 - slower) >= gap - band_v else None


def _regulated(bench: Bench, t, out, edges, times: Times) -> tuple[Steady, Steady, Steady]:
    """The three steady windows, or :class:`Failed` when the output is not where it belongs."""
    target, band = bench.values["vout_v"], bench.values["regulation_band_pct"]
    spans = (((times.step + times.ready) / 2, times.step),
             ((times.step + times.back) / 2, times.back),
             ((times.back + times.end) / 2, times.end))
    found = tuple(steady_window(t, out, a, b, edges, target) for a, b in spans)
    wrong, sides, longer = [], set(), {}
    for word, key, (a, b) in zip(("before the step", "at the high load"), ("settle_s", "high_s"),
                                 spans[:2], strict=True):
        level = mean(t, out, a, b)
        if abs(level - target) > band / 100 * target:
            wrong.append(f"never reaches regulation {word}: the output is {level:.4g} V on "
                         f"average, not {target:g} V +/-{band:g} %")
            sides.add("low" if level < target else "high")
            if way := _still_moving(t, out, a, b, target, band / 100 * target, edges,
                                    short=key in times.short):
                longer[key] = way
    if wrong:
        raise Failed("no_regulation", wrong, frozenset(sides),
                     tuple(longer) if len(longer) == len(wrong) else (),
                     nearer="away" not in longer.values())
    return found


def on_assumptions(found: Failed, certain: str | None, suspects: list[str],
                   p: Values | None) -> Failed:
    """A part is not said to fail because of a number that this tool made up, nor because the
    run was too short, and is said to where the numbers that were given are reason enough
    (``certain``). ``p`` is ``None`` for a vendor's model. An output that goes away may do so
    for want of time or because of an assumed number; then both are named."""
    if found.status != "no_regulation":
        return found
    again = f"give a longer {' and '.join(found.longer)}"
    if found.longer and not certain and (found.nearer or not suspects):
        why = ("the output still moves when the phase ends, so the run is too short to say "
               f"whether it gets there: {again}")
        return Failed("too_short", [
            *(r.replace("never reaches", "has not reached") for r in found.reasons), why])
    if not suspects:
        loop = [k for k in ("crossover_hz", "loop_zero_hz") if p and k in p.assumed]
        if certain or loop:
            found.reasons.append(certain or f"its loop is an assumed one ({', '.join(loop)})")
        return found
    said = ", ".join(f"{k} {p.assumed[k]['value']:g} {p.assumed[k]['unit']}" for k in suspects)
    return Failed("not_known", [*found.reasons, (
        f"that hangs on what was assumed and not given for this part: {said}. Whether the part "
        f"regulates here is not known without it"),
        *([f"the output still moves when the phase ends: {again} as well"]
          if found.longer else [])])


def outside(bench: Bench, times: Times, w: dict[str, np.ndarray], said: list[str],
            p: Values, model: Values | None) -> Failed:
    """An op-amp's run that met a limit. It says nothing of the part where only the passage from
    one level to the other met it, and an assumed number sets how fast that is. Nor where it
    rests at a limit because of a level or a load that the bench assumes (#726)."""
    t = w["time"]
    still = np.zeros(t.size, dtype=bool)
    for start, end in pairwise((0.0, times.step, times.back, times.end)):
        still |= (t >= (start + end) / 2) & (t <= end)
    b = bench.numbers()
    resting = opamp.violations(p, b, {k: x[still] if k != "inp" else x for k, x in w.items()})
    if resting:
        return _outside_at_rest(p, b, bench.values, said)
    some = [] if model is None else opamp.suspects(model, b, edge_s(bench))
    if not some:
        return Failed("outside_limits", said)
    named = ", ".join(k if model[k] is None else f"{k} {model.assumed[k]['value']:g} "
                      f"{model.assumed[k]['unit']}" for k in some)
    return Failed("not_known", [*said, (
        f"only while the output moves, and how fast it moves hangs on what was assumed and not "
        f"given for this part: {named}. Whether the part stays inside is not known without it")])


def _outside_at_rest(p: Values, bench: dict, asked: Values, said: list[str]) -> Failed:
    keys, every = opamp.hangs_on(p, bench, asked.assumed)
    if not keys:
        return Failed("outside_limits", said)
    named = ", ".join(f"{k} {asked[k]:g} {asked.assumed[k]['unit']}" for k in keys)
    if not every:
        return Failed("outside_limits", [*said, (
            f"the bench assumes {named}, which was not given; another value would keep one of "
            "these limits, but not all of them")])
    hint = "; for a circuit that is referenced to ground give vref_v 0" if "vref_v" in keys else ""
    return Failed("not_known", [*said, (
        f"that hangs on what the bench assumes and was not given: {named}. Whether the part "
        f"stays inside its limits is not known without it{hint}")], bench=tuple(keys))


def _startup(bench: Bench, t, out, times: Times, before: Steady) -> dict:
    target = bench.values["vout_v"]
    band = bench.values["regulation_band_pct"] / 100 * target
    final = Steady(times.step, times.step, mean=target, ripple=0.0)
    time = fig.settling(t, out, 0.0, times.step, final, band)
    return {"startup_time_s": time,
            "startup_overshoot_v": fig.overshoot(t, out, before, 0.0, times.step)}


def converter_metrics(bench: Bench, times: Times, w: dict[str, np.ndarray],
                      nominal_hz: float | None) -> dict:
    v, t, out = bench.values, w["time"], w["out"]
    edges = _edges(bench, t, w)
    before, high, after = _regulated(bench, t, out, edges, times)
    band = v["settle_band_pct"] / 100 * v["vout_v"]
    stored = 0.5 * v["cout_f"] * w["vcap"] ** 2
    if bench.kind != LDO:
        stored = stored + 0.5 * v["l_h"] * w["il"] ** 2
    p_in, p_out = v["vin_v"] * w["iin"], out * w["iload"]
    none = fig.missing("V", "an LDO does not switch")
    back = fig.settling(t, out, times.back, times.end, after, band)
    level = mean(t, out, (times.back + times.end) / 2, times.end)
    if abs(level - v["vout_v"]) > v["regulation_band_pct"] / 100 * v["vout_v"]:
        # it may be flat there: the level it ends at is not the one it belongs at
        back = fig.missing("s", f"does not come back: the output is at {level:.4g} V on average "
                                f"after the load falls, not {v['vout_v']:g} V +/-"
                                f"{v['regulation_band_pct']:g} %", settled=False)
    out_metrics = {
        "droop_v": fig.droop(t, out, before, times.step, times.back),
        "overshoot_v": fig.overshoot(t, out, before, times.back, times.end),
        "settling_s": fig.slower(fig.settling(t, out, times.step, times.back, high, band),
                                 back, ("load rise", "load fall")),
        "ripple_low_load_v": none if edges is None else fig.ripple(before),
        "ripple_high_load_v": none if edges is None else fig.ripple(high),
        "switching_frequency_low_load_hz": {**none, "unit": "Hz"} if edges is None else
            fig.switching_frequency(before, nominal_hz),
        "switching_frequency_high_load_hz": {**none, "unit": "Hz"} if edges is None else
            fig.switching_frequency(high, nominal_hz),
        "efficiency_low_load": fig.efficiency(t, p_in, p_out, stored, before),
        "efficiency_high_load": fig.efficiency(t, p_in, p_out, stored, high),
    }
    if bench.startup:
        out_metrics |= _startup(bench, t, out, times, before)
    return out_metrics


def current_limits(p: Values, w: dict[str, np.ndarray], metrics: dict) -> list[str]:
    """Say when the run met a current limit, and make an assumed one count."""
    notes = []
    for key, hit in (("peak_current_limit_a", float(w["il"].max())),
                     ("negative_current_limit_a", -float(w["il"].min()))):
        if p.values.get(key) and hit >= 0.98 * p[key]:
            notes.append(f"the inductor current met {key} ({p[key]:.4g} A"
                         f"{', assumed' if key in p.assumed else ''}) during the run")
            if key in p.assumed:
                p.assumed[key]["decides"] = [m for m in metrics if m.startswith((
                    "droop", "overshoot", "settling", "startup"))]
    return notes


def pass_limit(p: Values, bench: Bench, w: dict[str, np.ndarray], metrics: dict) -> list[str]:
    limit = p["output_current_limit_a"]
    passed = float(w["iin"].max()) - p["quiescent_current_a"]
    if passed < 0.98 * limit:
        return []
    if "output_current_limit_a" in p.assumed:
        p.assumed["output_current_limit_a"]["decides"] = [m for m in metrics if not m.startswith(
            ("ripple", "switching", "efficiency"))]
    assumed = ", assumed" if "output_current_limit_a" in p.assumed else ""
    return [f"the pass current met output_current_limit_a ({limit:.4g} A{assumed}) during the run"]


def _slew(t, y, start: float, end: float, low: float, high: float) -> dict:
    """The mean rate between 10 % and 90 % of a step, in whichever direction it goes."""
    ten, ninety = low + 0.1 * (high - low), low + 0.9 * (high - low)
    sign = 1 if high > low else -1
    inside = (t >= start) & (t <= end)
    ts, ys = t[inside], sign * y[inside]
    a, b = np.flatnonzero(ys >= sign * ten), np.flatnonzero(ys >= sign * ninety)
    if a.size == 0 or b.size == 0 or a[0] == 0 or b[0] == 0:
        return fig.missing("V/s", "the output does not go through 10 % and 90 % of the step")
    at = [float(np.interp(sign * lvl, ys[i - 1:i + 1], ts[i - 1:i + 1]))
          for i, lvl in ((a[0], ten), (b[0], ninety))]
    if at[1] <= at[0]:
        return fig.missing("V/s", "the step is faster than the time step")
    return fig.figure(0.8 * abs(high - low) / (at[1] - at[0]), "V/s", tuple(at))


def opamp_metrics(bench: Bench, times: Times, w: dict[str, np.ndarray],
                  p: Values | None) -> dict:
    t, out = w["time"], w["out"]
    low, high = output_levels(bench)
    step = abs(high - low)
    before = steady_window(t, out, times.step / 2, times.step, None, step)
    top = steady_window(t, out, (times.step + times.back) / 2, times.back, None, step)
    end = steady_window(t, out, (times.back + times.end) / 2, times.end, None, step)
    band = bench.values["settle_band_pct"] / 100 * step
    # an inverting stage falls first: turn it over, so that a step up is a step up
    sign = 1 if high > low else -1
    up = Steady(top.start, top.end, None if top.mean is None else sign * top.mean,
                top.ripple, reason=top.reason)
    metrics = {
        "overshoot_v": fig.overshoot(t, sign * out, up, times.step, times.back),
        "settling_s": fig.slower(fig.settling(t, out, times.step, times.back, top, band),
                                 fig.settling(t, out, times.back, times.end, end, band),
                                 ("first step", "step back")),
        "slew_rate_v_per_s": _slew(t, out, times.step, times.back, low, high),
        "gain_error_v": fig.figure(top.mean - high, "V", (top.start, top.end)) if top.ok
            else fig.missing("V", top.reason),
        "supply_current_a": fig.figure(mean(t, w["icc"], before.start, before.end) - max(
            mean(t, w["iload"], before.start, before.end), 0.0), "A", (before.start, before.end))
            if before.ok else fig.missing("A", before.reason),
    }
    if p is not None and p["supply_current_a"] is None:
        metrics["supply_current_a"] = fig.missing("A", "supply_current_a was not given")
    return metrics


def waves_of(result: dict, probes: list[str], times: Times) -> dict[str, np.ndarray]:
    """The series of a finished run, or :class:`Failed` when it ended early."""
    data = {k.lower(): s for k, s in result["data"].items()}
    try:
        t, *series = as_waves(result["time_s"], *(data[p] for p in probes))
    except ValueError as exc:
        raise Failed("simulation_failed", [str(exc)]) from exc
    if t[-1] < times.end * (1 - 1e-5):     # the deck gives the end with six digits
        why = f"the simulation ended at {t[-1] * 1e6:.5g} us of {times.end * 1e6:.5g} us"
        raise Failed("stopped_early", [why])
    return {"time": t, **dict(zip(probes, series, strict=True))}


def with_fidelity(metrics: dict, parts: tuple[Values | str, Values]) -> tuple[dict, str]:
    """Each figure with its fidelity and the assumed numbers it hangs on; and the row's own,
    the lowest of them. ``parts``: the numbers of the behavioural model, or what a model file is
    (a key of :data:`FIDELITY`); and the bench's numbers.

    What the bench assumes is the same for every part. It is named, and does not make a
    figure generic: the parts are still told apart by their own numbers."""
    model, bench = parts
    a_file = isinstance(model, str)
    whole = model if a_file else DATASHEET
    out = {}
    for name, metric in metrics.items():
        own = [] if a_file else sorted(
            k for k, a in model.assumed.items() if name in a["decides"])
        shared = sorted(f"bench.{k}" for k, a in bench.assumed.items() if name in a["decides"])
        fidelity = model if a_file else GENERIC if own else DATASHEET
        if fidelity == GENERIC and metric["value"] is not None:
            whole = GENERIC
        out[name] = {**metric, "fidelity": fidelity, "assumed": own + shared}
    return out, whole


__all__ = ["DATASHEET", "FIDELITY", "GENERIC", "UNVERIFIED", "USER_SUPPLIED", "VENDOR", "Failed",
           "converter_metrics", "current_limits", "metric_units", "on_assumptions",
           "opamp_metrics", "outside", "pass_limit", "waves_of", "with_fidelity"]
