"""#596 — arithmetic on ngspice's uneven time steps.

ngspice takes short steps at a switching edge and long ones between. A plain average over the
samples therefore weighs the edges a hundred times too much, so every mean and energy here is
an integral over time, and a window's ends are interpolated rather than moved to a sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import numpy as np

#: A steady window holds at least this many whole cycles.
MIN_CYCLES = 3
#: An interval this much longer than the short ones ends a burst.
BURST_GAP = 1.5
#: The mean may move by this share of the ripple across a steady window ...
DRIFT_OF_RIPPLE = 0.2
#: ... or by this share of the level itself, for a waveform with hardly any ripple.
DRIFT_OF_LEVEL = 5e-5


def as_waves(time_s, *series) -> tuple[np.ndarray, ...]:
    """The time and its series as arrays, without the samples that do not advance time."""
    t = np.asarray(time_s, dtype=float)
    waves = [np.asarray(s, dtype=float) for s in series]
    if t.size < 2 or any(w.size != t.size for w in waves):
        msg = f"a waveform needs two samples or more, and as many times as values ({t.size})"
        raise ValueError(msg)
    if not (np.isfinite(t).all() and all(np.isfinite(w).all() for w in waves)):
        msg = "the waveform holds a value that is not a number"
        raise ValueError(msg)
    keep = np.concatenate(([True], np.diff(np.maximum.accumulate(t)) > 0))
    return (t[keep], *(w[keep] for w in waves))


def crop(t: np.ndarray, y: np.ndarray, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """The waveform between two times, with interpolated samples at both."""
    start, end = max(start, t[0]), min(end, t[-1])
    if end <= start:
        msg = f"no waveform between {start:g} s and {end:g} s"
        raise ValueError(msg)
    inside = (t > start) & (t < end)
    ct = np.concatenate(([start], t[inside], [end]))
    return ct, np.concatenate(([np.interp(start, t, y)], y[inside], [np.interp(end, t, y)]))


def integral(t: np.ndarray, y: np.ndarray, start: float, end: float) -> float:
    ct, cy = crop(t, y, start, end)
    return float(np.sum((cy[1:] + cy[:-1]) * np.diff(ct)) / 2)


def mean(t: np.ndarray, y: np.ndarray, start: float, end: float) -> float:
    start, end = max(start, t[0]), min(end, t[-1])
    return integral(t, y, start, end) / (end - start)


def rising_edges(t: np.ndarray, y: np.ndarray, high: float, low: float) -> np.ndarray:
    """The times at which ``y`` rises through ``high``, each after it was below ``low``."""
    out = []
    armed = bool(y[0] < low)
    marks = np.flatnonzero((y >= high) | (y < low))
    for i in marks:
        if y[i] < low:
            armed = True
        elif armed:
            armed = False
            a, b = y[i - 1], y[i]
            part = 1.0 if b == a else min(max((high - a) / (b - a), 0.0), 1.0)
            out.append(t[i - 1] + part * (t[i] - t[i - 1]))
    return np.asarray(out)


@dataclass(frozen=True)
class Cycles:
    """The pulses in a window, and the times that bound its whole cycles.

    With evenly spaced pulses a cycle is one pulse; where they come in bursts it is one burst
    with the pause after it, because half a burst has neither the ripple nor the mean of one."""

    bounds: np.ndarray
    pulses: np.ndarray          # those from the first bound up to the last
    bursts: bool
    in_burst_s: float | None    # the pulse spacing within a burst

    @property
    def count(self) -> int:
        return max(self.bounds.size - 1, 0)

    @property
    def start(self) -> float:
        return float(self.bounds[0])

    @property
    def end(self) -> float:
        return float(self.bounds[-1])


def find_cycles(edges: np.ndarray) -> Cycles:
    gaps = np.diff(edges)
    if gaps.size == 0:
        return Cycles(edges[:0], edges[:0], bursts=False, in_burst_s=None)
    long = gaps > BURST_GAP * np.quantile(gaps, 0.1)
    if not long.any():
        return Cycles(edges, edges[:-1], bursts=False, in_burst_s=None)
    starts = edges[1:][long]
    pulses = edges[(edges >= starts[0]) & (edges < starts[-1])]
    inner = np.diff(pulses)
    inner = inner[inner <= BURST_GAP * np.quantile(gaps, 0.1)]
    return Cycles(starts, pulses, bursts=True,
                  in_burst_s=float(np.median(inner)) if inner.size else None)


@dataclass(frozen=True)
class Steady:
    """A window of whole cycles in which the waveform repeats; ``reason`` when it does not."""

    start: float
    end: float
    mean: float | None = None
    ripple: float | None = None         # peak to peak of the whole window
    cycle_ripple: float | None = None   # peak to peak of one cycle, the mean of them
    cycles: Cycles | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.reason is None


def _drift(centres: np.ndarray, means: np.ndarray, length: float) -> float:
    return float(abs(np.polyfit(centres - centres[0], means, 1)[0]) * length)


def steady_window(t: np.ndarray, y: np.ndarray, start: float, end: float,
                  edges: np.ndarray | None, scale: float) -> Steady:
    """The steady part of ``y`` between two times. ``scale``: the size of a level that
    matters, such as the output voltage asked for; a mean near zero gives none.

    ``edges``: the pulse times of the whole run, which make the window hold whole cycles only.
    ``None`` for a waveform with no switching: the window is then cut in eight equal parts."""
    if edges is None:
        cycles, bounds = None, np.linspace(start, end, 9)
    else:
        cycles = find_cycles(edges[(edges >= start) & (edges <= end)])
        if cycles.count < MIN_CYCLES:
            what = "bursts" if cycles.bursts else "switching periods"
            return Steady(start, end, cycles=cycles, reason=(
                f"only {cycles.count} whole {what} between {start * 1e6:.4g} us and "
                f"{end * 1e6:.4g} us; {MIN_CYCLES} are needed"))
        bounds = cycles.bounds
    a, b = float(bounds[0]), float(bounds[-1])
    _, inside = crop(t, y, a, b)
    ripple = float(np.ptp(inside))
    means = np.asarray([mean(t, y, p, q) for p, q in pairwise(bounds)])
    level = mean(t, y, a, b)
    own = float(np.mean([np.ptp(crop(t, y, p, q)[1])
                         for p, q in pairwise(bounds)]))
    drift = _drift((bounds[1:] + bounds[:-1]) / 2, means, b - a)
    if drift > max(DRIFT_OF_RIPPLE * ripple * (edges is not None), DRIFT_OF_LEVEL * abs(scale)):
        return Steady(a, b, mean=level, ripple=ripple, cycle_ripple=own, cycles=cycles,
                      reason=(
            f"not steady: the mean moves by {drift * 1e3:.3g} mV between {a * 1e6:.4g} us and "
            f"{b * 1e6:.4g} us"))
    return Steady(a, b, mean=level, ripple=ripple, cycle_ripple=own, cycles=cycles)


__all__ = ["MIN_CYCLES", "Cycles", "Steady", "as_waves", "crop", "find_cycles", "integral",
           "mean", "rising_edges", "steady_window"]
