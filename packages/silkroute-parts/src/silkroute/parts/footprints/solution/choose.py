"""#595 — real parts for a solution, taken from those the caller has found.

``passives`` is ``{"inductor": [records], "mlcc": [records], "resistor": [records]}``. For
each place the cheapest record that does the job is taken: first of those that keep to the
height limit, then of those in stock for the build, at the price of the whole order with its
leftovers. Where that breaks a limit, :mod:`.settle` has the parts chosen again by the
limit's own figure (:class:`Prefer`). Nothing depends on the order the records are in.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

from silkroute.core.pin_limits import normalize_mpn
from silkroute.parts.footprints.triage_attributes import extract_fields
from silkroute.parts.footprints.triage_model import Build, PartRequirement
from silkroute.parts.footprints.triage_purchase import plan_purchase
from silkroute.parts.footprints.triage_size import height_of
from silkroute.parts.footprints.triage_units import Quantity, _same

from .derating import Effective, effective
from .inputs import Spec, as_record, refuse
from .stage import Stage

CLASSES = ("inductor", "mlcc", "resistor")
#: More capacitors than this in one place are a sign that the wrong ones were offered.
_MOST = 12
#: An inductor this many times larger than needed slows the loop down for no use.
_LARGEST = 3.0
_ASSUMED_TOLERANCE = 0.20


def read_passives(raw: Any) -> dict[str, list[dict]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or any(k not in CLASSES or not isinstance(v, (list, tuple))
                                        for k, v in raw.items()):
        refuse(f"passives must be a dict of lists of part records under {', '.join(CLASSES)}")
    out: dict[str, list[dict]] = {}
    for name, records in raw.items():
        out[name] = [as_record(r, f"passives.{name}[{i}]") for i, r in enumerate(records)]
    return out


def number_of(fields: dict, name: str, unit: str) -> float | None:
    q = fields.get(name)
    return q.value if isinstance(q, Quantity) and q.unit == unit else None


class Prefer(NamedTuple):
    """What a choice goes by before anything else, where a limit takes it: one of the
    metrics. ``unknown_first`` puts a part whose figure is not known before the others: if
    even that breaks the limit, no choice keeps it."""

    metric: str
    unknown_first: bool = False


class Prices:
    """What pieces of a part cost for the build, and which part to take of several.

    ``area`` gives a part's area in mm² as the totals count it. ``taken`` has the pieces a
    board already takes of each part number: one stock serves all the places it is in."""

    def __init__(self, spec: Spec, currency: str,
                 area: Callable[[dict], float | None] = lambda _part: None,
                 prefer: Prefer | None = None) -> None:
        self.spec, self.currency, self.area, self.prefer = spec, currency, area, prefer
        self.taken: dict[str, int] = {}

    def take(self, part: dict, per_board: int) -> None:
        key = _number_key(part)
        self.taken[key] = self.taken.get(key, 0) + per_board

    def plan(self, part: dict, per_board: int) -> dict:
        b = self.spec.build
        req = PartRequirement("mlcc", build=Build(b.boards, per_board, b.attrition_pct),
                              currency=self.spec.currency)
        return plan_purchase(req, part, self.currency)

    def cost_key(self, part: dict, per_board: int) -> tuple:
        plan = self.plan(part, per_board)
        cost, more = plan["cost_per_board"], self.taken.get(_number_key(part), 0)
        covered = plan["covered"] and (not more or self.plan(part, per_board + more)["covered"])
        return not covered, cost is None, cost or 0.0

    def limit_key(self, part: dict, per_board: int) -> tuple:
        """The figure that the limit in ``prefer`` is on; a height is looked at in any case."""
        if self.prefer is None or self.prefer.metric == "height_mm":
            return ()
        metric = self.prefer.metric
        if metric == "area_mm2":
            each = self.area(part)
            value = None if each is None else each * per_board
        elif metric == "part_count":
            value = per_board
        elif metric == "cost_per_board":
            value = self.plan(part, per_board)["cost_per_board"]
        else:
            stock = self.plan(part, per_board)["stock_total"]
            value = None if stock is None else -stock / per_board
        return ((value is None) != self.prefer.unknown_first, value or 0.0)


def _number_key(part: dict) -> str:
    return normalize_mpn(str(part["mpn"])) or str(part["mpn"])


def _size_key(part: dict, limit: float | None) -> int:
    """0 where the part is shown to keep to the height limit, 1 where that is not known, 2
    where it does not."""
    if limit is None:
        return 0
    size = height_of(part)
    if size.value is None:
        return 1
    return 2 if size.value > limit else 0 if size.at_most else 1


def _cheapest(some: list[tuple[tuple, dict, int, Any]], prices: Prices, limit: float | None,
              ) -> tuple[dict, int, Any] | None:
    """Of ``(what to prefer first, part, pieces, more)``."""
    def key(x: tuple[tuple, dict, int, Any]) -> tuple:
        first, part, n, _ = x
        high = _size_key(part, limit)
        area = prices.area(part)
        status = str(part.get("product_status") or "").strip().lower()
        return (high == 2, prices.limit_key(part, n), first, high,
                status not in ("", "active"), *prices.cost_key(part, n),
                math.inf if area is None else area * n, str(part["mpn"]),
                json.dumps(part, sort_keys=True, default=str))
    best = min(some, key=key, default=None)
    return None if best is None else best[1:]


# --- the inductor -----------------------------------------------------------

@dataclass(frozen=True)
class Coil:
    """An inductor in the stage: ``low`` and ``high`` are its inductance at the ends of its
    tolerance."""

    nominal: float
    low: float
    high: float
    ripple: float                   # A peak to peak, at the lowest inductance
    peak: float
    rms: float
    saturation: float | None
    rated_rms: float | None
    assumed: tuple[str, ...]


def coil(stage: Stage, nominal: float, part: dict | None) -> Coil:
    fields = extract_fields("inductor", part) if part else {}
    tolerance, assumed = number_of(fields, "tolerance", "%"), ()
    if tolerance is None:
        assumed = (f"a tolerance of {_ASSUMED_TOLERANCE:.0%} of the inductor",)
    share = min(_ASSUMED_TOLERANCE if tolerance is None else tolerance / 100, 0.9)
    low = nominal * (1 - share)
    return Coil(nominal, low, nominal * (1 + share), stage.ripple(low), stage.peak(low),
                stage.rms(low), number_of(fields, "saturation_current", "A"),
                number_of(fields, "rms_current", "A"), assumed)


def choose_inductor(records: list[dict], stage: Stage, fits: Callable[[float], bool],
                    current_limit: float | None, prices: Prices, limit: float | None,
                    ) -> tuple[dict | None, str]:
    """``(record, why none)``. ``fits`` says whether a nominal inductance will do. The
    saturation current must reach the peak at the lowest inductance; of those that do, one
    that also reaches the regulator's current limit is preferred."""
    good, missed = [], {"another inductance": 0, "too little saturation current": 0,
                        "too little rms current": 0, "a figure missing": 0}
    for part in records:
        nominal = number_of(extract_fields("inductor", part), "inductance", "H")
        if nominal is None:
            missed["a figure missing"] += 1
        elif not fits(nominal):
            missed["another inductance"] += 1
        else:
            c = coil(stage, nominal, part)
            if c.saturation is None or c.rated_rms is None:
                missed["a figure missing"] += 1
            elif c.saturation < c.peak:
                missed["too little saturation current"] += 1
            elif c.rated_rms < c.rms:
                missed["too little rms current"] += 1
            else:
                short = current_limit is not None and c.saturation < current_limit
                good.append(((short,), part, 1, None))
    best = _cheapest(good, prices, limit)
    return (best[0], "") if best else (None, _why(missed, "inductors", len(records)))


def _why(missed: dict[str, int], what: str, n: int) -> str:
    if not n:
        return f"no {what} were given to choose from"
    said = ", ".join(f"{k} ({v})" for k, v in missed.items() if v)
    return f"none of the {n} {what} given will do: {said}"


def fits_need(need: float) -> Callable[[float], bool]:
    return lambda nominal: need * (1 - 1e-9) <= nominal <= _LARGEST * need


def fits_value(value: float) -> Callable[[float], bool]:
    return lambda nominal: _same(nominal, value) or abs(nominal - value) <= 0.01 * value


# --- capacitors and resistors -----------------------------------------------

def choose_capacitors(records: list[dict], need: float, volts: float, spec: Spec,
                      prices: Prices) -> tuple[tuple[dict, int, Effective] | None, str]:
    """``((record, pieces, what each is worth), why none)`` for ``need`` farads that are
    effective at ``volts``."""
    good, missed = [], {}
    for part in records:
        eff = effective(part, volts, spec.ambient, spec.targets.bias_left)
        if eff.farads is None:
            reason = eff.why.split(",")[0]
            missed[reason] = missed.get(reason, 0) + 1
            continue
        n = max(1, math.ceil(need / eff.farads * (1 - 1e-9)))
        if n > _MOST:
            missed[f"more than {_MOST} would be needed"] = missed.get(
                f"more than {_MOST} would be needed", 0) + 1
            continue
        good.append(((), part, n, eff))
    best = _cheapest(good, prices, spec.limits.get("height_mm"))
    return best, "" if best else _why(dict(sorted(missed.items())), "capacitors", len(records))


def choose_value(records: list[dict], part_class: str, value: float, volts: float,
                 qty: int, spec: Spec, prices: Prices) -> tuple[dict | None, str]:
    """A capacitor or a resistor of one value. A capacitor's rating must be above ``volts``;
    one whose loss is known goes before one whose loss is not."""
    good = []
    name, unit = ("capacitance", "F") if part_class == "mlcc" else ("resistance", "ohm")
    for part in records:
        fields = extract_fields(part_class, part)
        nominal = number_of(fields, name, unit)
        if nominal is None or not (nominal == value or fits_value(value)(nominal)):
            continue
        first = ()
        if part_class == "mlcc":
            rated = number_of(fields, "voltage_rating", "V")
            if rated is None or rated < volts:
                continue
            first = (effective(part, volts, spec.ambient, spec.targets.bias_left).farads is None,)
        good.append((first, part, qty, None))
    best = _cheapest(good, prices, spec.limits.get("height_mm"))
    what = "capacitors" if part_class == "mlcc" else "resistors"
    if best:
        return best[0], ""
    if not records:
        return None, f"no {what} were given to choose from"
    rated = f" rated {volts:g} V or more" if part_class == "mlcc" else ""
    return None, f"none of the {len(records)} {what} given has this value{rated}"


def e96(ohms: float) -> float:
    """The nearest standard 1 % value."""
    if ohms <= 0:
        return 0.0
    power = math.floor(math.log10(ohms))
    near = [round(10 ** (i / 96), 2) * 10.0 ** p for p in (power - 1, power, power + 1)
            for i in range(96)]
    return float(f"{min(near, key=lambda v: (abs(math.log(v / ohms)), v)):.6g}")


__all__ = ["CLASSES", "Coil", "Prefer", "Prices", "choose_capacitors", "choose_inductor",
           "choose_value", "coil", "e96", "fits_need", "fits_value", "number_of", "read_passives"]
