"""#595 — what is left of a ceramic capacitor in the circuit.

A 22 uF X5R part at half its rated voltage may hold 7 uF. The printed value is multiplied by
three shares:

* **tolerance**, from the listing; 20 % is assumed where it gives none.
* **temperature**, from the dielectric's code (EIA RS-198): the third character is the change
  allowed over the range that the first two give, so an X7R has 85 % left at worst. A code
  whose range does not cover the ambient says nothing, and the part is not used.
* **DC bias**. No distributor lists it. The caller's own figures come first: the record's
  ``dc_bias_curve`` ``{"unit": "V", "points": [[0, 1.0], [5, 0.72], ...]}``, the share left
  at each voltage as the maker's tool prints it. Otherwise it is *assumed*, and labelled so:
  1 for a class I dielectric (C0G, NP0, U2J), and for class II the shape of Johnson's
  equation (K. M. Johnson, J. Appl. Phys. 33, 2826, 1962),

      share(V) = (1 + a (V / rated)^2) ^ (-1/3)

  with ``a`` set so that ``bias_left_at_rated_pct`` is left at the rated voltage. That end
  point is this tool's assumption, 20 %, and not a figure of any maker. It is low for a
  large case and about right for a small one of high capacitance. Two real parts of one
  value, rating and dielectric can differ by more than a factor of two.

A record's ``effective_capacitance`` ``{"value", "unit", "at": {"value", "unit": "V"}}`` is
taken as it is, with nothing taken off, where it was given at the voltage of the circuit or
above. Ageing is not counted.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import Any, NamedTuple

from silkroute.parts.footprints.triage_attributes import extract_fields
from silkroute.parts.footprints.triage_board import measure
from silkroute.parts.footprints.triage_units import Quantity, refuse_unknown_keys

from .inputs import Span, finite, refuse

#: Third character of a class II or III code: the largest loss over its temperature range.
_LOSS = {"A": .01, "B": .015, "C": .022, "D": .033, "E": .047, "F": .075, "P": .10, "R": .15,
         "S": .22, "T": .33, "U": .56, "V": .82}
_LOW = {"X": -55, "Y": -30, "Z": 10}
_HIGH = {"2": 45, "4": 65, "5": 85, "6": 105, "7": 125, "8": 150, "9": 200}
_CODE = re.compile(r"\b([XYZ])([24-9])([A-FPR-V])\b")
#: Class I: no loss worth the name with voltage, and the largest one with temperature.
_CLASS_I = {"C0G": 0.01, "COG": 0.01, "NP0": 0.01, "NPO": 0.01, "U2J": 0.10}
_TOLERANCE = 0.20


class Effective(NamedTuple):
    """``farads`` are left of ``nominal``, or ``None`` with the reason in ``why``.
    ``assumed`` names what nobody stated."""

    farads: float | None
    nominal: float | None
    how: str
    assumed: tuple[str, ...] = ()
    why: str = ""


def _curve(raw: Any, mpn: str) -> list[tuple[float, float]]:
    what = f"{mpn}: dc_bias_curve"
    if not isinstance(raw, dict):
        refuse(f'{what} must be {{"unit": "V", "points": [[volts, share left], ...]}}')
    refuse_unknown_keys(raw, what, ("unit", "points"))
    points = raw.get("points")
    if raw.get("unit") != "V" or not isinstance(points, (list, tuple)) or len(points) < 2:
        refuse(f'{what} needs "unit": "V" and two points or more')
    if not all(isinstance(p, (list, tuple)) and len(p) == 2 and all(map(finite, p))
               and p[0] >= 0 and 0 < p[1] <= 1.05 for p in points):
        refuse(f"{what}: each point is [volts, share left], a share from 0 to 1 and not a "
               f"percentage")
    out = sorted((float(v), float(s)) for v, s in points)
    if len({v for v, _ in out}) < len(out):
        refuse(f"{what} has one voltage twice")
    return out


def _on_curve(points: Sequence[tuple[float, float]], volts: float) -> float | None:
    """The share at ``volts``, between the two points around it. Below the first point that
    one's; past the last one nothing is known."""
    if volts > points[-1][0]:
        return None
    if volts <= points[0][0]:
        return points[0][1]
    (v0, s0), (v1, s1) = next(
        (a, b) for a, b in pairwise(points) if volts <= b[0])
    return s0 + (s1 - s0) * (volts - v0) / (v1 - v0)


def class_two_share(ratio: float, left_at_rated: float) -> float:
    """The assumed share left at ``ratio`` of the rated voltage."""
    return (1 + (left_at_rated ** -3 - 1) * ratio ** 2) ** (-1 / 3)


def _dielectric(text: str, ambient: Span | None) -> tuple[bool, float] | str:
    """``(class II or III?, share left over temperature)``, or why it cannot be said."""
    upper = text.upper()
    if name := next((n for n in _CLASS_I if n in upper), None):
        return False, 1 - _CLASS_I[name]
    codes = {m.groups() for m in _CODE.finditer(upper)}
    if len(codes) != 1:
        return f"its dielectric is {text or 'not given'}, which says nothing of its losses"
    first, second, third = codes.pop()
    if ambient and not (_LOW[first] <= ambient[0] and ambient[1] <= _HIGH[second]):
        return (f"{first}{second}{third} is specified from {_LOW[first]} to {_HIGH[second]} °C, "
                f"which does not cover the ambient")
    return True, 1 - _LOSS[third]


def _stated(raw: Any, volts: float, mpn: str) -> float | str:
    """The caller's ``effective_capacitance``, or why it does not hold at ``volts``."""
    what = f"{mpn}: effective_capacitance"
    if not isinstance(raw, dict) or "at" not in raw:
        refuse(f'{what} must be {{"value", "unit", "at": {{"value", "unit": "V"}}}}: it means '
               f"nothing without its voltage")
    refuse_unknown_keys(raw, what, ("value", "unit", "at"))
    farads = measure({k: raw.get(k) for k in ("value", "unit")}, what, "F")
    at = measure(raw["at"], f"{what}.at", "V", zero_ok=True)
    if at < volts * (1 - 1e-9):
        return f"its effective capacitance is given at {at:g} V, and the circuit has {volts:g} V"
    return farads


def effective(part: dict, volts: float, ambient: Span | None, left_at_rated: float,
              stated: Any = None) -> Effective:
    """What is left of a capacitor record at ``volts``. ``stated`` is an
    ``effective_capacitance`` given beside the record, which comes before the record's own."""
    mpn = str(part.get("mpn") or "?")
    fields = extract_fields("mlcc", part)
    nominal = _number(fields.get("capacitance"), "F")
    rated = _number(fields.get("voltage_rating"), "V")
    if rated is not None and rated < volts * (1 - 1e-9):
        return Effective(None, nominal, "", why=f"it is rated {rated:g} V, below {volts:g} V")
    raw, note = stated if stated is not None else part.get("effective_capacitance"), ()
    if raw is not None:
        got = _stated(raw, volts, mpn)
        if not isinstance(got, str):
            return Effective(got, nominal, f"given as effective at {volts:g} V or more")
        note = (got,)
    kind = _dielectric(str(fields.get("dielectric") or ""), ambient)
    why = ("its capacitance is not given" if nominal is None else
           kind if isinstance(kind, str) else
           "its rated voltage is not given" if rated is None else "")
    if why:
        return Effective(None, nominal, "", why=why)
    return _derated(part, fields, volts, kind, left_at_rated, note)


def _derated(part: dict, fields: dict, volts: float, kind: tuple[bool, float],
             left_at_rated: float, note: tuple[str, ...]) -> Effective:
    """The printed value times its three shares."""
    mpn = str(part.get("mpn") or "?")
    nominal = _number(fields["capacitance"], "F")
    rated = _number(fields["voltage_rating"], "V")
    second, warm = kind
    assumed = list(note)
    tolerance = _number(fields.get("tolerance"), "%")
    if tolerance is None:
        assumed.append(f"a tolerance of {_TOLERANCE:.0%} of {mpn}")
    left = 1 - (_TOLERANCE if tolerance is None else tolerance / 100)
    share, how = 1.0, "class I, no loss with voltage"
    if part.get("dc_bias_curve") is not None:
        share = _on_curve(_curve(part["dc_bias_curve"], mpn), volts)
        if share is None:
            return Effective(None, nominal, "", why=f"its DC bias curve ends below {volts:g} V")
        how = f"{share:.0%} left at {volts:g} V by its DC bias curve"
    elif second:
        share = class_two_share(volts / rated, left_at_rated)
        how = f"{share:.0%} assumed left at {volts:g} V of {rated:g} V"
        assumed.append(f"the DC bias loss of {mpn}")
    if left <= 0:
        return Effective(None, nominal, "", why="its tolerance leaves nothing for sure")
    return Effective(nominal * left * warm * share, nominal,
                     f"{how}, {left:.0%} for tolerance, {warm:.0%} for temperature",
                     tuple(assumed))


def _number(q: Any, unit: str) -> float | None:
    return q.value if isinstance(q, Quantity) and q.unit == unit else None


__all__ = ["Effective", "class_two_share", "effective"]
