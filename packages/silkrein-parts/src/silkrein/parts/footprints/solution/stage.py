"""#595 — the currents of a switching stage, and what they ask of its parts.

Continuous conduction, ideal switches: the duty follows from the voltages alone, which is
what the application notes size by. Every worst case is looked for over the whole input and
output range and not at one corner: the ripple of a buck is largest at the highest input,
that of a boost where the input is half the output.

==========  ===================  ==========================  =========================
kind        duty D               inductor's mean current     volt-seconds times f
==========  ===================  ==========================  =========================
buck        Vo / Vi              Io                          Vo (1 - D)
boost       1 - Vi / Vo          Io Vo / (Vi eff)            Vi D
inverting   Vo / (Vi + Vo)       Io Vo / (Vi eff) + Io       Vi D
==========  ===================  ==========================  =========================

A four-switch buck-boost is the buck above and the boost below its output voltage.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from typing import NamedTuple

from .inputs import Span

_STEPS = 48


class Point(NamedTuple):
    """One pair of voltages."""

    vin: float
    vout: float
    mode: str
    duty: float
    mean: float                     # A, in the inductor at full load
    volt_hz: float                  # V: the ripple is volt_hz / (f L)


class Stage(NamedTuple):
    kind: str
    points: tuple[Point, ...]
    load: float                     # A, the most
    f_low: float                    # Hz
    f_high: float

    @property
    def mean(self) -> float:
        return max(p.mean for p in self.points)

    def ripple(self, inductance: float) -> float:
        """The largest peak-to-peak ripple current, at the lowest frequency."""
        return max(p.volt_hz for p in self.points) / (self.f_low * inductance)

    def inductance(self, ripple: float) -> float:
        """What keeps the ripple current at ``ripple`` amperes in the worst case."""
        return max(p.volt_hz for p in self.points) / (self.f_low * ripple)

    def peak(self, inductance: float) -> float:
        return max(p.mean + p.volt_hz / (2 * self.f_low * inductance) for p in self.points)

    def valley(self, inductance: float) -> float:
        """The highest that the lowest inductor current gets at full load: at the highest
        frequency, where the ripple is least."""
        return max(p.mean - p.volt_hz / (2 * self.f_high * inductance) for p in self.points)

    def rms(self, inductance: float) -> float:
        return max(math.hypot(p.mean, p.volt_hz / (self.f_low * inductance) / math.sqrt(12))
                   for p in self.points)

    def output_capacitance(self, ripple_v: float, inductance: float) -> float:
        """For an output ripple of ``ripple_v`` peak to peak, the capacitors' resistance left
        out: a buck's capacitor takes the ripple current, any other's the whole load while
        the switch is on."""
        return max(p.volt_hz / (8 * self.f_low ** 2 * inductance * ripple_v)
                   if p.mode == "buck" else self.load * p.duty / (self.f_low * ripple_v)
                   for p in self.points)

    def input_capacitance(self, ripple_v: float, inductance: float | None) -> float | None:
        """For an input ripple of ``ripple_v``. ``None`` where it takes the inductance."""
        out = []
        for p in self.points:
            if p.mode == "boost":
                if inductance is None:
                    return None
                out.append(p.volt_hz / (8 * self.f_low ** 2 * inductance * ripple_v))
            elif p.mode == "buck":
                out.append(self.load * p.duty * (1 - p.duty) / (self.f_low * ripple_v))
            else:
                out.append(self.load * p.duty / (self.f_low * ripple_v))
        return max(out)

    def step_capacitance(self, step: tuple[float, float], inductance: float,
                         crossover: float) -> tuple[float, str]:
        """``(farads, what sets it)`` for a load step of ``(A, V)``. The loop answers within
        about 1 / (2 pi crossover); before the inductor has caught up, or run down, the
        capacitor gives the difference however fast the loop is."""
        amps, volts = step
        out = [(amps / (2 * math.pi * crossover * volts), "the loop's crossover frequency")]
        for p in self.points:
            # four switches put the whole input, or the whole output, across the inductor
            up, down = {"buck": (p.vin - p.vout, p.vout), "module": (p.vin - p.vout, p.vout),
                        "boost": (p.vin, p.vout - p.vin)}.get(self.kind, (p.vin, p.vout))
            # the output sees the inductor's current only while the switch lets it through
            share = 1.0 if p.mode == "buck" else 1 - p.duty
            for drive, what in ((up, "the inductor's rise after the step"),
                                (down, "the inductor's energy after the load drops")):
                out.append((inductance * (amps / share) ** 2 / (2 * drive * volts), what))
        return max(out)

    def zero(self, inductance: float) -> float | None:
        """The lowest right-half-plane zero, above which no loop of a boost can be closed."""
        got = [(1 - p.duty) ** 2 * p.vout / (self.load * 2 * math.pi * inductance
                                             * (1 if p.mode == "boost" else p.duty))
               for p in self.points if p.mode != "buck"]
        return min(got, default=None)

    def diode(self) -> tuple[float, float]:
        """``(V, A)``: the reverse voltage and the mean current of a rectifier diode."""
        volts = max({"buck": p.vin, "boost": p.vout}.get(p.mode, p.vin + p.vout)
                    for p in self.points)
        return volts, self.load * max(
            1 - p.duty if p.mode == "buck" else 1.0 for p in self.points)


def _along(span: Span, *more: float) -> Iterator[float]:
    lo, hi = span
    yield from (lo + (hi - lo) * i / _STEPS for i in range(_STEPS + 1 if hi > lo else 1))
    yield from (x for x in more if lo < x < hi)


def cannot(kind: str, vin: Span, vout: Span) -> str | None:
    """Why a topology cannot make the output from the input, if it cannot."""
    if kind in ("buck", "ldo", "module") and vin[0] <= vout[1]:
        name = {"ldo": "an LDO", "module": "a step-down module"}.get(kind, "a buck")
        return (f"the input goes down to {vin[0]:g} V, which is not above the output of "
                f"{vout[1]:g} V: {name} cannot make it")
    if kind == "boost" and vin[1] >= vout[0]:
        return (f"the input goes up to {vin[1]:g} V, which is not below the output of "
                f"{vout[0]:g} V: a boost passes it through")
    return None


def _point(mode: str, vi: float, vo: float, load: float, eff: float) -> Point:
    if mode == "buck":
        duty = vo / vi
        return Point(vi, vo, mode, duty, load, vo * (1 - duty))
    drawn = load * vo / (vi * eff)
    if mode == "boost":
        duty = 1 - vi / vo
        return Point(vi, vo, mode, duty, drawn, vi * duty)
    duty = vo / (vi + vo)
    return Point(vi, vo, mode, duty, drawn + load, vi * duty)


def stage_of(kind: str, vin: Span, vout: Span, load: float, f_low: float, eff: float,
             f_high: float | None = None) -> Stage:
    """The stage over the whole range. ``kind`` "module" is a buck."""
    points = []
    for vo in _along(vout):
        for vi in _along(vin, vo / 2, 2 * vo, vo):
            mode = {"module": "buck", "buck_boost": "buck" if vi > vo else "boost"}.get(kind, kind)
            points.append(_point(mode, vi, vo, load, eff))
    return Stage(kind, tuple(points), load, f_low, f_high or f_low)


__all__ = ["Point", "Stage", "cannot", "stage_of"]
