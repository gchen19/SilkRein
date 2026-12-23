"""#596 — the short form of a ``spice_simulate`` or ``spice_sweep_parameter`` result.

``simulation.simulate`` gives every time point, which for a switching converter is megabytes.
The tools return figures of each probe and curves shortened so that every extreme stays; the
file ngspice wrote has all points. The keys of the curves do not change (``time_s`` and
``data``), only the number of points, and a result that is small anyway is not shortened.
"""
from __future__ import annotations

import math
import re
from itertools import pairwise
from pathlib import Path

import numpy as np

from . import curves
from . import figures as fig
from .request import refuse
from .waveform import (
    Steady,
    as_waves,
    crop,
    find_cycles,
    mean,
    rising_edges,
    steady_window,
)

#: Bytes a default result may take, as the server sends it.
SHORT_BYTES = 90_000
#: Bytes a result with ``full_data`` may take.
FULL_BYTES = 2_000_000
_AXES = {"tran": "time_s", "ac": "freq_hz", "dc": "sweep_v", "noise": "freq_hz"}
_NAMES = {"tran": "time", "ac": "frequency", "dc": "sweep", "noise": "frequency"}
_MEASURED = re.compile(
    r"^\s*([A-Za-z_]\w*)\s*=\s*([-+]?\d[\d.]*(?:[eE][-+]?\d+)?)"
    r"(\s+(?:at|from|to|targ|trig|with)=.*)?\s*$")
_FAILED = re.compile(
    r"^\s*(?:([A-Za-z_]\w*)\s*=\s*failed\s*$"
    r"|\.?meas(?:ure)?\s+(?:tran|ac|dc|sp|noise|op)\s+(\S+)\s.*failed\s*!?\s*$)",
    re.IGNORECASE)
_HEADING = re.compile(r"Measurements for ", re.IGNORECASE)
_MOVES = "the output still moves at the end of the run"
_SLOW = ("the output goes up and down slowly, and the run has too few periods of that after the "
         "step to tell a ripple from an output that still moves")
TRAN_DEFINITIONS = {
    "min / max": "lowest and highest sample of the run, and when",
    "mean / rms": "over time, not over samples, for the whole run",
    "ripple_v": ("highest minus lowest sample of one period, the mean over the whole periods "
                 "in the last half of the run, or over all of them where that is more than "
                 "twice as much; no value when that half is not steady"),
    "frequency_hz": "periods per second there, counted at the middle level",
    "after_step": ("with step_at_s. level_before is the mean of the tenth of the run before the "
                   "step, level_after that of the last tenth, or of the whole ripple "
                   "periods that hold it. overshoot is the highest sample "
                   "above the higher level, undershoot the lowest below the lower one. settling "
                   "is the time until the output stays within settle_band_pct of the change "
                   "(of the level, when the change is under 1 % of it) around level_after. All "
                   "but level_before are left out when the last three of these spans show "
                   "more than a tenth of the band still to come"),
}


def measured(log: str) -> dict[str, float]:
    """``.meas`` and ``meas`` results out of ngspice's log.

    The cards print under a heading; the command prints the same line anywhere, always with
    ``at=``, ``from=``, ``targ=`` or ``with=`` after it, which tells it from other lines."""
    out: dict[str, float] = {}
    under = False
    for line in log.split("--- stderr ---")[0].splitlines():
        if _HEADING.search(line):
            under = True
            continue
        m = _MEASURED.match(line)
        if m and (under or m.group(3)):
            out[m.group(1)] = float(m.group(2))
        elif line.strip():
            under = False
    return out


def measured_failed(log: str) -> list[str]:
    """The names of the ``.meas`` that gave no value, as ngspice says it: ``name = failed`` in
    its output, ``.meas tran name ... failed!`` in its errors."""
    found = [m[1] or m[2] for line in log.splitlines() if (m := _FAILED.match(line))]
    return sorted(set(found))


def _periodic(t: np.ndarray, y: np.ndarray) -> dict:
    """Ripple and frequency of the last half of a run."""
    half = (t[0] + t[-1]) / 2
    _, late = crop(t, y, half, t[-1])
    low, high = float(late.min()), float(late.max())
    size = max(abs(low), abs(high))
    if high - low <= 1e-6 * max(size, 1e-6):
        why = "the last half of the run is flat"
        return {"ripple_v": fig.missing("V", why), "frequency_hz": fig.missing("Hz", why)}
    middle, arm = (high + low) / 2, 0.15 * (high - low)
    at = steady_window(t, y, half, float(t[-1]), rising_edges(t, y, middle, middle - arm), size)
    return {"ripple_v": fig.ripple(at),
            "frequency_hz": {k: v for k, v in fig.switching_frequency(at).items()
                             if k not in ("note", "pulses_skipped")}}


def _swing(t: np.ndarray, y: np.ndarray, step: float, end: float) -> tuple[float | None, bool]:
    """``(the period of the ripple, does the output go up and down at all?)`` in the last half
    after the step. No period where fewer than two whole ones are there."""
    ct, cv = crop(t, y, (step + end) / 2, end)
    middle, arm = float(cv.max() + cv.min()) / 2, 0.15 * float(np.ptp(cv))
    if arm == 0:
        return None, False
    up = rising_edges(ct, cv, middle, middle - arm)
    cycles = find_cycles(up)
    if cycles.count >= 2:
        return (cycles.end - cycles.start) / cycles.count, True
    return None, bool(up.size and rising_edges(ct, -cv, -middle, -middle - arm).size)


def _to_come(t: np.ndarray, y: np.ndarray, span: float, end: float, ripple: float) -> float:
    """How far the output has still to go at the end of a run, in V.

    From the means of the last three spans: what an exponential that moves by ``a`` and then by
    ``b`` still does is b²/(a - b). The movement of the last span alone says little: a run of
    two time constants hardly moves there, and has 14 % of the way to go."""
    marks = [end - k * span for k in (3, 2, 1, 0)]
    m = [mean(t, y, a, b) for a, b in pairwise(marks)]
    a, b = abs(m[1] - m[0]), abs(m[2] - m[1])
    # what goes back and forth ends between the two
    if b <= 0.05 * ripple or (m[1] - m[0]) * (m[2] - m[1]) <= 0:
        return b
    return b * b / (a - b) if b < 0.99 * a else 100 * b


def _after_step(t: np.ndarray, y: np.ndarray, step: float, band_pct: float) -> dict:
    end = float(t[-1])
    level = mean(t, y, max(float(t[0]), step - 0.1 * (end - float(t[0]))), step)
    tenth = 0.1 * (end - step)
    period, swings = _swing(t, y, step, end)
    # whole periods, so that a slow ripple does not move the mean of a span
    span = tenth if period is None else math.ceil(tenth / period) * period
    room = 3 * span <= end - step
    last = end - (span if room else tenth)
    final = mean(t, y, last, end)
    change = abs(final - level)
    band = band_pct / 100 * (change if change > 0.01 * abs(level) else abs(level))
    ripple = float(np.ptp(crop(t, y, last, end)[1]))
    moving = not room or _to_come(t, y, span, end, ripple) > max(0.1 * band, 0.05 * ripple)
    slow = swings and (period is None or period > tenth)
    reason = None if not moving else _SLOW if slow else _MOVES
    at = Steady(end - tenth, end, mean=None if moving else final, ripple=ripple, reason=reason)
    _, after = crop(t, y, step, end)
    over = max(float(after.max()) - max(final, level), 0.0)
    under = max(min(final, level) - float(after.min()), 0.0)
    return {"level_before_v": float(f"{level:.6g}"),
            "level_after_v": None if moving else float(f"{final:.6g}"),
            "settling": fig.settling(t, y, step, end, at, band),
            "overshoot_v": fig.missing("V", at.reason) if moving else fig.figure(over, "V"),
            "undershoot_v": fig.missing("V", at.reason) if moving else fig.figure(under, "V")}


def _extremes(x: np.ndarray, y: np.ndarray, axis: str) -> dict:
    low, high = int(np.argmin(y)), int(np.argmax(y))
    return {"first": float(y[0]), "last": float(y[-1]),
            "min": {"value": float(y[low]), axis: float(x[low])},
            "max": {"value": float(y[high]), axis: float(x[high])}}


def _tran(time, y, step: float | None, band_pct: float) -> dict:
    t, v = as_waves(time, y)
    out = _extremes(t, v, "at_s")
    out |= {"mean": mean(t, v, t[0], t[-1]),
            "rms": float(np.sqrt(mean(t, v ** 2, t[0], t[-1]))), **_periodic(t, v)}
    if step is not None:
        out["after_step"] = _after_step(t, v, step, band_pct)
    return out


def _series(kind: str, data: dict) -> dict[str, list]:
    """The curves of a result, flat: AC has two per probe."""
    if kind != "ac":
        return data
    return {f"{p}\0{k}": s for p, d in data.items() for k, s in d.items()}


def _shape(kind: str, flat: dict[str, list]) -> dict:
    if kind != "ac":
        return flat
    out: dict = {}
    for name, s in flat.items():
        probe, key = name.split("\0")
        out.setdefault(probe, {})[key] = s
    return out


def _figure_or_reason(figures, y) -> dict:
    """No figure of a series that holds an infinity or a NaN, such as the dB of nothing."""
    if len(y) < 2 or not np.isfinite(np.asarray(y, dtype=float)).all():
        return {"reason": "no figures: a single sample, or one that is not a finite number"}
    return figures()


def _figures(kind: str, x, flat: dict[str, list], step: float | None,
             band_pct: float) -> dict:
    if kind == "tran":
        if step is not None and not x[0] < step < x[-1]:
            refuse(f"step_at_s {step:g} s is not within the run, {x[0]:g} s to {x[-1]:g} s")
        return {p: _figure_or_reason(lambda y=y: _tran(x, y, step, band_pct), y)
                for p, y in flat.items()}
    axis = "at_hz" if kind in ("ac", "noise") else "at_v"
    each = {k: _figure_or_reason(lambda y=y: _extremes(np.asarray(x), np.asarray(y), axis), y)
            for k, y in flat.items()}
    return _shape(kind, each) if kind == "ac" else each


def _fit(result: dict, kind: str, x, flat: dict[str, list], most_bytes: int) -> dict:
    """``result`` with curves as long as ``most_bytes`` lets them be."""
    axis = _AXES[kind]
    room = most_bytes - curves.json_size({**result, axis: [], "data": {}})
    # about 26 bytes a number, with the indent it is sent with
    most = max(room // (26 * (len(flat) + 1)), 0)
    while most >= 2 * len(flat) + 2:
        sx, sy, note = curves.shorten(x, flat, most, axis=_NAMES[kind], log=kind in ("ac", "noise"))
        out = {**result, axis: sx, "data": _shape(kind, sy), "curves": note}
        if curves.json_size(out) <= most_bytes:
            return out
        most = int(most * 0.7)
    return {**result, axis: [], "data": {}, "curves": {
        "reduced": True, "points": 0, "of": len(x),
        "method": "left out: too many probes for a result of this size"}}


def _ended_early(x: list, stop_s: float | None) -> list[str]:
    if stop_s is None or x[-1] >= stop_s * (1 - 1e-5):
        return []
    return [f"the run ended at {x[-1]:.6g} s, before stop_s ({stop_s:g} s)"]


def _warn(out: dict, *more: str) -> None:
    if more:
        out["warnings"] = [*(out.get("warnings") or []), *more]


def _still_moving(metrics: dict) -> list[str]:
    said = {p: str((m.get("after_step") or {}).get("settling", {}).get("reason"))
            for p, m in metrics.items()}
    return [f"{p}: {why}; a longer run gives the level, the settling time and the overshoot"
            for p, text in said.items() for why in (_MOVES, _SLOW) if why in text]


def summarize(result: dict, *, full_data: bool = False, step_at_s: float | None = None,
              settle_band_pct: float = 1.0, stop_s: float | None = None,
              most_bytes: int = SHORT_BYTES) -> dict:
    """A ``simulate`` result with figures, and with its curves shortened when it is large.

    ``full_data`` keeps every point up to :data:`FULL_BYTES`; a larger result comes shortened,
    with a warning that says where the points are."""
    kind = result.get("kind")
    if not 0 < settle_band_pct <= 50:
        refuse("settle_band_pct must be above 0 and at most 50")
    if step_at_s is not None and kind != "tran":
        refuse("step_at_s goes with a tran analysis")
    if not result.get("ok") or kind not in _AXES or not result.get("data"):
        return result
    axis = _AXES[kind]
    x, flat = result[axis], _series(kind, result["data"])
    if not x:
        return result
    out = {k: v for k, v in result.items() if k not in (axis, "data")}
    out["metrics"] = _figures(kind, x, flat, step_at_s, settle_band_pct)
    if kind == "tran":
        out["metric_definitions"] = {k: v for k, v in TRAN_DEFINITIONS.items()
                                     if k != "after_step" or step_at_s is not None}
        _warn(out, *_ended_early(x, stop_s), *_still_moving(out["metrics"]))
    log = (result.get("artifacts") or {}).get("log")
    if log and Path(log).is_file():
        said = Path(log).read_text(errors="replace")
        found, failed = measured(said), measured_failed(said)
        if found:
            out["measured"] = found
        if failed:
            out["measured_failed"] = failed
            _warn(out, f"ngspice found no value for .meas {', '.join(failed)}; the log says why")
    whole = {**out, axis: x, "data": result["data"],
             "curves": {"reduced": False, "points": len(x)}}
    size = curves.json_size(whole)
    if size <= (FULL_BYTES if full_data else most_bytes):
        return whole
    where = (result.get("artifacts") or {}).get("data")
    if full_data:
        why = (f"full_data would be {size / 1e6:.1f} MB, above the cap of "
               f"{FULL_BYTES / 1e6:g} MB: the curves are shortened; every point is in {where}")
        _warn(out, why)
        most_bytes = FULL_BYTES
    out = _fit(out, kind, x, flat, most_bytes)
    out["curves"]["every_point_in"] = where
    return out


def summarize_sweep(result: dict, *, full_data: bool = False) -> dict:
    """A ``sweep_parameter`` result whose points share the size of one."""
    points = result.get("points") or []
    if not points:
        return result
    share = (FULL_BYTES if full_data else SHORT_BYTES) // len(points)
    done = [{**p, "result": summarize(p["result"], full_data=full_data, most_bytes=share)}
            for p in points]
    defined = {}
    for p in done:
        defined = p["result"].pop("metric_definitions", defined)
    return {**result, "points": done, **({"metric_definitions": defined} if defined else {})}


__all__ = ["FULL_BYTES", "SHORT_BYTES", "measured", "measured_failed", "summarize",
           "summarize_sweep"]
