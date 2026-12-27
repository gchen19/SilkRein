"""What a tool may be given: one check for every figure, key and name (#845).

A tool that drops a key it does not know, or computes with a figure no design can have,
answers "within budget" for a question nobody asked: -20 A drops -302 mV, which is under
any budget, and a part whose ``power_mw`` was ignored sits at ambient. The rules started in
``rf_link_budget``; every tool that grades a caller's figures shares them from here:

* :func:`number` — a finite number inside its range, refused with the key, the range, the
  unit and, where it helps, the usual mistake;
* :func:`refuse_unknown` — a key the reader does not know, with the nearest one it does;
* :func:`names_missing` — a reference (or any other name) that is not there.

A value that is unusual but possible is the tool's to warn about, never refused here.
:class:`InputError` is a ``ValueError``: the MCP boundary answers it with
``{"ok": false, "error_type": "input", "reason": …}``.
"""
from __future__ import annotations

import contextlib
import difflib
import math
from collections.abc import Collection, Iterable, Mapping
from numbers import Real
from typing import Any

#: Copper in micrometres. Below 5 um (1/8 oz foil) it is an ounce count or millimetres;
#: above 2 mm no board is made. 1 oz is 35.
COPPER_UM = (5.0, 2000.0)
#: Via plating in micrometres; IPC-6012 asks for 20 to 25, heavy plating is about 100.
PLATING_UM = (5.0, 500.0)


class InputError(ValueError):
    """An input no design can have, or one the tool would have ignored."""


def number(value: Any, what: str, lo: float | None = None, hi: float | None = None,
           why: str = "", *, above: float | None = None, unit: str = "") -> float:
    """``value`` as a finite float inside ``[lo, hi]``, or a refusal naming it. ``above``
    is a lower limit that is itself refused (a current of 0 A is no load)."""
    if (isinstance(value, bool) or not isinstance(value, Real)
            or abs(value) > 1e300 or not math.isfinite(value)):
        of = f" ({unit})" if unit else ""
        msg = f"{what} must be a finite number{of}, got {value!r}"
        raise InputError(msg)
    unit, tail = f" {unit}" if unit else "", f": {why}" if why else ""
    if above is not None and (value <= above or (hi is not None and value > hi)):
        top = "" if hi is None else f" and at most {hi:g}{unit}"
        msg = f"{what} = {value} must be above {above:g}{unit}{top}{tail}"
        raise InputError(msg)
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        span = f"{'-inf' if lo is None else lo:} .. {'inf' if hi is None else hi:}{unit}"
        msg = f"{what} = {value} is outside {span}{tail}"
        raise InputError(msg)
    return float(value)


def as_number(value: Any) -> Any:
    """A number written as text (``"0.25"``) as that number, for the readers that always
    took one; anything else as it is, for :func:`number` to refuse."""
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return float(value)
    return value


def whole(value: Any, what: str, lo: int) -> int:
    """``value`` as an int of at least ``lo``. ``2.0`` is 2; ``1.9`` is refused, not cut."""
    given = number(value, what)
    if given != int(given) or given < lo:
        msg = f"{what} = {value} must be a whole number >= {lo}"
        raise InputError(msg)
    return int(given)


def nearest(name: str, known: Iterable[str]) -> str | None:
    """The ``known`` name closest to ``name``, or ``None`` when nothing is close. One that
    starts with the same word is meant first: ``rail_width_mm`` is ``rail_mm``, not
    ``tab_width_mm``."""
    want, by_fold = str(name).casefold(), {k.casefold(): k for k in known}
    got = difflib.get_close_matches(want, by_fold, n=3, cutoff=0.6)
    same = [g for g in got if g.split("_")[0] == want.split("_")[0]]
    return by_fold[(same or got)[0]] if got else None


def refuse_unknown(given: Mapping, known: Iterable[str], what: str) -> None:
    """Refuse keys the reader would otherwise drop in silence."""
    known = sorted(known) if isinstance(known, (set, frozenset)) else list(known)
    extra = sorted(str(k) for k in given if k not in known)
    if not extra:
        return
    near = {k: n for k in extra if (n := nearest(k, known))}
    meant = " or ".join(repr(n) for n in dict.fromkeys(near.values()))
    hint = f"did you mean {meant}? " if meant else ""
    msg = f"{what}: unknown key(s) {', '.join(extra)}; {hint}known: {', '.join(known)}"
    raise InputError(msg)


def a_dict(value: Any, what: str, example: str) -> dict:
    """``value`` when it is a dict; else a refusal that shows one."""
    if not isinstance(value, dict):
        msg = f"{what} must be a dict, e.g. {example}, got {value!r}"
        raise InputError(msg)
    return value


def names_missing(given: Iterable[str], there: Collection[str], what: str, where: str) -> None:
    """Refuse names that are not among ``there``: their value would judge nothing."""
    lost = sorted(str(n) for n in given if n not in there)
    if lost:
        near = nearest(lost[0], there)
        hint = f"; did you mean {near!r}?" if near else ""
        msg = f"{what}: {', '.join(lost)} not {where}{hint}"
        raise InputError(msg)


def copper_thickness_m(value: Any, what: str = "copper_thickness_m") -> float:
    """A copper thickness given in METRES, beside arguments in mm and um."""
    return number(value, what, COPPER_UM[0] * 1e-6, COPPER_UM[1] * 1e-6, _as_length(value)
                  + "the unit is metres, 1 oz is 3.5e-05", unit="m")


def _as_length(metres: Any) -> str:
    """``0.035`` is "35 mm of copper": the figure as what it says."""
    good = isinstance(metres, Real) and 0 < metres < 1e300
    return f"that is {metres * 1e3:g} mm of copper; " if good else ""


def copper_um(value: Any, what: str) -> float:
    """A copper thickness given in micrometres."""
    return number(value, what, *COPPER_UM, "the unit is micrometres, 1 oz is 35", unit="um")


def plating_um(value: Any, what: str = "via_plating_um") -> float:
    """A via's plating thickness, in micrometres."""
    return number(value, what, *PLATING_UM, "the unit is micrometres, 25 is usual", unit="um")
