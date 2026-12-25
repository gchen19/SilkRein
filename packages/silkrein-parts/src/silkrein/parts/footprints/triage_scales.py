"""How a weighted ranking turns a value into a score that no third part can move (#713).

A min-max scale over whatever is in the list made the order of two parts hang on a third:
10 uV and 1 mA tied with 100 uV and 20 uA, until a part with 5 mV, or one with 20 mA, was
added. Here each value has a *level*: how many factors of ten it is better than another
one, on a scale fixed by what is measured (:func:`level`). An attribute's score is ten to
the difference from the best level present, so 1.0 is the best part and 0.1 is ten times
worse, and a part's score is the weighted geometric mean of those. In the ratio of two
parts' scores the best value cancels, and a part that is best at nothing changes no score.

* A size (an offset, a current, a price, an outline) counts by its ratio.
* What is logarithmic already counts by its difference: 20 dB, or 10 dBm, is a factor of ten.
* A temperature and a distance to a rail can be zero or negative, so they have no ratio:
  10 K count as a factor of two, 1 V as a factor of ten.
* An efficiency counts by what is lost: 95 % is twice as good as 90 %.
* Ten times the stock counts as a factor of two: it is not ten times as good.
* A target (``==``) counts by the distance, 10 % off as a factor of two; a ``range`` by how
  far inside it the value lies, its edge as a factor of two against its middle.
* A value checked in words: ``marginal`` is a factor of two, ``fails`` one of ten; so is a
  lifecycle that is not active.

A missing value scores :data:`MISSING`, or as the worst value present where that is lower.
"""
from __future__ import annotations

import math

from silkrein.parts.footprints.triage_directions import RAIL_FIELDS
from silkrein.parts.footprints.triage_units import Quantity

#: The score of a value that is not known: as good as one a thousand times worse than the best.
MISSING = 1e-3
_HALF = math.log10(2.0)

#: How much of a value with no meaningful ratio makes a factor of ten, by unit or field.
_STEP_BY_UNIT = {"dB": 20.0, "dBm": 10.0, "degC": 10.0 / _HALF}
_STEP_BY_FIELD = {"input_headroom_low": 1.0, "input_headroom_high": 1.0}
_CHECKED = {1.0: 0.0, 0.5: -_HALF, 0.0: -1.0}

_RULES = {
    "dB": "20 dB worse scores 0.1", "dBm": "10 dBm worse scores 0.1",
    "degC": "10 K worse scores 0.5"}
RATIO = "ten times worse scores 0.1"


def _step(field: str, unit: str) -> float | None:
    return _STEP_BY_FIELD.get(field) or _STEP_BY_UNIT.get(unit)


def ratio_level(value: float, *, higher: bool) -> float:
    """The level of a size. Zero has no ratio: it is infinitely good or bad."""
    level = math.log10(value) if value > 0 else -math.inf
    return level if higher else -level


def level(field: str, q: Quantity, *, higher: bool) -> float:
    """The level of a value, more being better: one more is ten times better."""
    value = q.value
    if field == "efficiency_pct":
        return ratio_level(100.0 - value, higher=not higher)
    if step := _step(field, q.unit):
        return value / step if higher else -value / step
    if field in RAIL_FIELDS and value < 0:      # -40 V reaches further than -20 V
        return ratio_level(-value, higher=not higher)
    return ratio_level(value, higher=higher)


def target_level(margin: float, op: str) -> float:
    """The level of a value held to ``==`` or ``range``, from its margin."""
    return _HALF * (margin / 0.1 if op == "==" else (margin - 0.5) / 0.5)


def check_level(score: float) -> float:
    """The level of a constraint checked in words: 1 meets, 0.5 marginal, 0 fails."""
    return _CHECKED[score]


def stock_level(stock: float) -> float:
    return _HALF * ratio_level(stock, higher=True)


def scores(levels: list[float | None]) -> list[float]:
    """Each level's score against the best of them; ``None`` is a missing value. One with
    no ratio (a price of 0) is level with the best, or counts as missing on the bad side."""
    finite = [x for x in levels if x is not None and math.isfinite(x)]
    best = max(finite, default=0.0)
    unknown = min([MISSING, *(10.0 ** (x - best) for x in finite)])
    return [unknown if x is None or x == -math.inf else
            1.0 if x == math.inf else 10.0 ** (x - best) for x in levels]


def combine(row: list[float], weights: list[float]) -> float:
    """The weighted geometric mean of one part's scores. Rounded, so that two parts with
    the same figures tie whatever the order they were multiplied in."""
    total = sum(weights) or 1.0
    # a score can be too small for a float, and then has no logarithm
    logs = (w * math.log10(max(s, 1e-300)) for s, w in zip(row, weights, strict=True))
    return float(f"{10.0 ** (sum(logs) / total):.12g}")


def rule(field: str, unit: str | None, op: str | None) -> str:
    """The scale in words, for the result."""
    said = {"stock": "ten times less scores 0.5", "lifecycle": "not Active scores 0.1",
            "efficiency_pct": "ten times the loss (100 % - value) scores 0.1",
            "==": "10 % off the target scores 0.5",
            "range": "the edge of the range scores 0.5, its middle 1",
            "check": "marginal scores 0.5, fails 0.1"}
    if op in ("==", "range", "check"):
        return said[op]
    if field in _STEP_BY_FIELD:
        return f"{_STEP_BY_FIELD[field]:g} V worse scores 0.1"
    return said.get(field) or _RULES.get(unit or "") or RATIO


__all__ = ["MISSING", "RATIO", "check_level", "combine", "level", "ratio_level", "rule",
           "scores", "stock_level", "target_level"]
