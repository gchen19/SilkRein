"""#597 — axis ranges, ticks and positions of a comparison chart."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .words import number


@dataclass(frozen=True)
class Scale:
    low: float
    high: float
    log: bool
    ticks: tuple[float, ...]

    def part(self, v: float) -> float:
        """Where ``v`` is along the axis, from 0 to 1."""
        if self.log:
            return math.log10(v / self.low) / math.log10(self.high / self.low)
        return (v - self.low) / (self.high - self.low)

    def at(self, part: float) -> float:
        if self.log:
            return self.low * (self.high / self.low) ** part
        return self.low + part * (self.high - self.low)


def _step(span: float, wanted: int) -> float:
    raw = span / wanted
    base = 10.0 ** math.floor(math.log10(raw))
    return next(m * base for m in (1, 2, 5, 10) if m * base >= raw * 0.999)


def scale_for(values: list[float], *, log: bool, wanted: int = 5) -> Scale:
    """An axis over ``values`` that ends on ticks. A log axis has whole decades as ticks,
    and 2 and 5 of each where there are few of them."""
    low, high = min(values), max(values)
    if log and low > 0:
        first, last = math.floor(math.log10(low) + 1e-9), math.ceil(math.log10(high) - 1e-9)
        last = max(last, first + 1)
        every = max(1, math.ceil((last - first) / (wanted + 1)))
        # a decade that is nearly empty is cut: 0.5 to 1.2 A needs no axis up to 10 A
        ends = [m * 10.0 ** d for d in range(first, last + 1) for m in (1, 2, 5)]
        lo = max(e for e in ends if e <= low * 1.000001)
        hi = min(e for e in ends if e >= high * 0.999999)
        if lo == hi:
            hi = min(e for e in [*ends, 10.0 ** (last + 1)] if e > lo)
        fine = [e for e in ends if lo <= e <= hi]
        ticks = fine if len(fine) <= wanted + 2 else [
            10.0 ** d for d in range(first, last + 1, every) if lo <= 10.0 ** d <= hi]
        return Scale(lo, hi, True, tuple(float(f"{t:.6g}") for t in ticks))
    if low == high:
        low, high = low - (abs(low) or 1) / 2, high + (abs(high) or 1) / 2
    step = _step(high - low, wanted)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    ticks = tuple(float(f"{i * step:.10g}") for i in range(first, last + 1))
    return Scale(ticks[0], ticks[-1], False, ticks)


def tick_texts(ticks: tuple[float, ...], unit: str) -> tuple[list[str], str]:
    """``(the ticks as text, the unit for the axis title)``. ``0.01, "A"`` is ``10 mA``
    where the ticks span many decades; otherwise the unit is said once, in the title."""
    sizes = [abs(t) for t in ticks if t]
    if min(sizes) >= 0.01 and max(sizes) < 1e5:
        return [f"{t:g}" for t in ticks], _WRITTEN.get(unit, unit)
    return [number(t, unit) for t in ticks], ""


_WRITTEN = {"nV/sqrtHz": "nV/√Hz", "V/sqrtHz": "V/√Hz", "uA": "µA", "ohm": "Ω", "mohm": "mΩ",
            "C": "°C", "degC": "°C"}

__all__ = ["Scale", "scale_for", "tick_texts"]
