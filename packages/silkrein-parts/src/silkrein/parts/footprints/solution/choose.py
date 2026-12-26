"""#595 — real parts for a solution, taken from those the caller has found.

``passives`` is ``{"inductor": [records], "mlcc": [records], "resistor": [records]}``. For
each place the functions here find the records that do the job, and a :class:`Picker` says
which of them is taken; :mod:`.search` works that out for all the places together. Nothing
depends on the order the records are in.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.footprints.triage_attributes import extract_fields
from silkrein.parts.footprints.triage_model import Build, PartRequirement
from silkrein.parts.footprints.triage_purchase import plan_purchase
from silkrein.parts.footprints.triage_units import Quantity, _same

from .derating import effective
from .inputs import Limits, Spec, as_record, refuse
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


def number_key(part: dict) -> str:
    return normalize_mpn(str(part["mpn"])) or str(part["mpn"])


class Prices:
    """What pieces of a part cost for the build, and ``area``: the area in mm² that a part has
    with what is given beside it, as the totals count it, and whether that is a courtyard."""

    def __init__(self, spec: Spec, currency: str,
                 area: Callable[[dict, dict], tuple[float | None, bool]] =
                 lambda _part, _given: (None, False)) -> None:
        self.spec, self.currency, self.area = spec, currency, area
        self._plans: dict[tuple[int, int], tuple[dict, dict]] = {}

    def plan(self, part: dict, per_board: int) -> dict:
        key = (id(part), per_board)
        if key not in self._plans:
            b = self.spec.build
            req = PartRequirement("mlcc", build=Build(b.boards, per_board, b.attrition_pct),
                                  currency=self.spec.currency)
            # with the part, so that its id stays its own
            self._plans[key] = part, plan_purchase(req, part, self.currency)
        return self._plans[key][1]


@dataclass(frozen=True)
class Option:
    """A part that will do in one place."""

    part: dict
    qty: int
    behind: bool = False            # the others go first, whatever they cost
    open: bool = False              # with it in this place, not all is shown to be kept
    sizes: tuple = ()               # what the sizing of the other places goes by, if any
    role: str = ""
    keeps: float = 0.0              # µF that are effective in the place, as far as is known
    given: dict = field(default_factory=dict)       # the caller's sizes for the place


class Picker:
    """Which part each place takes, in the order in which the places come up. :mod:`.search`
    works ``picks`` out from the options in ``places`` of a first run. ``sizes`` keeps the
    inductor to those that all size the other places alike."""

    def __init__(self, picks: Sequence[dict] = (), sizes: tuple = ()) -> None:
        self.picks, self.sizes = picks, sizes
        self.places: list[list[Option]] = []

    def pick(self, some: list[Option]) -> Option | None:
        some = [o for o in some if not (self.sizes and o.sizes) or o.sizes == self.sizes]
        if not some:
            return None
        n = len(self.places)
        self.places.append(some)
        wanted = self.picks[n] if n < len(self.picks) else None
        return next((o for o in some if o.part is wanted), None) or min(
            some, key=lambda o: json.dumps([str(o.part["mpn"]), o.part], sort_keys=True,
                                           default=str))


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
                    overload: Callable[[Coil], float | None], picker: Picker, qty: int,
                    given: dict, *,
                    alone: bool) -> tuple[dict | None, str]:
    """``(record, why none)``. ``fits`` says whether a nominal inductance will do. The
    saturation current must reach the peak at the lowest inductance; of those that do, one
    that also reaches ``overload``, the most the regulator lets through, is preferred.
    ``alone``: the only inductor, by which the stage and its capacitors are held."""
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
                most = overload(c)
                short = most is not None and c.saturation < most
                good.append(Option(part, qty, behind=short, open=short and alone,
                                   sizes=(c.nominal, c.low) if alone else (), given=given))
    best = picker.pick(good)
    return (best.part, "") if best else (None, _why(missed, "inductors", len(records)))


def _why(missed: dict[str, int], what: str, n: int) -> str:
    if not n:
        return f"no {what} were given to choose from"
    said = ", ".join(f"{k} ({v})" for k, v in missed.items() if v)
    return f"none of the {n} {what} given will do: {said}"


def fits_need(need: float, most: float | None = None) -> Callable[[float], bool]:
    """``most`` is what the datasheet allows; without it, a loop slowed down for no use."""
    top = _LARGEST * need if most is None else most * (1 + 1e-9)
    return lambda nominal: need * (1 - 1e-9) <= nominal <= top


def fits_value(value: float) -> Callable[[float], bool]:
    return lambda nominal: _same(nominal, value) or abs(nominal - value) <= 0.01 * value


# --- capacitors and resistors -----------------------------------------------

def _pieces(need: float, each: float, printed: float | None, allowed: Limits, firm: bool,
            ) -> int | None:
    """How many capacitors of ``each`` effective farads give ``need`` and add up to what is
    ``allowed`` as printed; ``None`` if no number does. A need that is not ``firm`` gives way."""
    n = max(1, math.ceil(need / each * (1 - 1e-9)))
    least, most = allowed
    if printed is None or allowed == (None, None):
        return n
    if least is not None:
        n = max(n, math.ceil(least / printed * (1 - 1e-9)))
    if most is not None and n * printed > most * (1 + 1e-9):
        n = 0 if firm else math.floor(most / printed * (1 + 1e-9))
        if n < 1 or (least is not None and n * printed < least * (1 - 1e-9)):
            return None
    return n


def choose_capacitors(records: list[dict], need: float, volts: float, spec: Spec,
                      picker: Picker, role: str, allowed: Limits = (None, None),
                      firm: bool = True) -> tuple[tuple[dict, int] | None, str]:
    """``((record, pieces), why none)`` for ``need`` farads that are effective at ``volts``.
    ``allowed`` is what they may add up to as printed, see :func:`_pieces`."""
    good, missed = [], {}
    for part in records:
        eff = effective(part, volts, spec.ambient, spec.targets.bias_left)
        if eff.farads is None:
            reason = eff.why.split(",")[0]
            missed[reason] = missed.get(reason, 0) + 1
            continue
        n = _pieces(need, eff.farads, eff.nominal, allowed, firm)
        if n is None:
            missed["outside of what the datasheet allows"] = missed.get(
                "outside of what the datasheet allows", 0) + 1
            continue
        if n > _MOST:
            missed[f"more than {_MOST} would be needed"] = missed.get(
                f"more than {_MOST} would be needed", 0) + 1
            continue
        good.append(Option(part, n, role=role, keeps=n * eff.farads * 1e6))
    best = picker.pick(good)
    if best:
        return (best.part, best.qty), ""
    return None, _why(dict(sorted(missed.items())), "capacitors", len(records))


def choose_value(records: list[dict], part_class: str, value: float, volts: float,
                 qty: int, spec: Spec, picker: Picker, role: str, given: dict,
                 ) -> tuple[dict | None, str]:
    """A capacitor or a resistor of one value. A capacitor's rating must be above ``volts``;
    one whose loss is known goes before one whose loss is not. ``given`` is what the caller
    says of the place, whatever part it takes."""
    good = []
    name, unit = ("capacitance", "F") if part_class == "mlcc" else ("resistance", "ohm")
    for part in records:
        fields = extract_fields(part_class, part)
        nominal = number_of(fields, name, unit)
        if nominal is None or not (nominal == value or fits_value(value)(nominal)):
            continue
        farads = 0.0
        if part_class == "mlcc":
            rated = number_of(fields, "voltage_rating", "V")
            if rated is None or rated < volts:
                continue
            farads = effective(part, volts, spec.ambient, spec.targets.bias_left,
                               given.get("effective_capacitance")).farads
        good.append(Option(part, qty, behind=farads is None, role=role,
                           keeps=qty * (farads or 0) * 1e6, given=given))
    best = picker.pick(good)
    what = "capacitors" if part_class == "mlcc" else "resistors"
    if best:
        return best.part, ""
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


__all__ = ["CLASSES", "Coil", "Option", "Picker", "Prices", "choose_capacitors",
           "choose_inductor", "choose_value", "coil", "e96", "fits_need", "fits_value",
           "number_key", "number_of", "read_passives"]
