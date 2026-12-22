"""#590 — the conditions a value was measured at.

Read from a datasheet row's ``measured_at`` structure, and for each condition it
leaves out from the ``conditions`` text (:func:`read_conditions`). The text reader is
conservative: a clause is read only when all of it is ``symbol = value``,
``symbol = low to high`` or an inequality with a unit. ``VIN = VOUT + 0.3 V``,
``VCM < (V+) - 1.4 V``, a list of values, or two clauses that differ on one
symbol are left unread, and the text is shown as it stands.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from silkroute.parts.footprints.triage_units import (
    _resolve_unit,
    refuse_unknown_keys,
    tidy,
)

#: The conditions a row can state, with the unit each is compared in.
CONDITION_UNITS = {"vs": "V", "vin": "V", "vout": "V", "iout": "A", "vcm": "V",
                   "freq": "Hz", "temperature": "degC"}

Span = tuple[float, float]


# =============================================================================
# Reading the conditions of a value
# =============================================================================

@dataclass(frozen=True)
class Given:
    """What a value says of where it was measured: ``{condition: (low, high)}`` and
    the clauses that were not read."""

    spans: dict[str, Span]
    unread: tuple[str, ...] = ()


_SYMBOLS = {
    "VS": "vs", "VDD": "vs", "VCC": "vs", "VSUPPLY": "vs", "VIN": "vin", "VI": "vin",
    "VOUT": "vout", "VO": "vout", "IOUT": "iout", "IO": "iout", "ILOAD": "iout",
    "IL": "iout", "VCM": "vcm", "VIC": "vcm", "F": "freq", "FREQ": "freq",
    "TA": "temperature", "TJ": "temperature", "TAMB": "temperature"}
_SAME_SIGN = str.maketrans({
    "–": "-", "—": "-", "−": "-", "‑": "-", "℃": "°C", "˚": "°", "º": "°",
    "≤": "<=", "≥": ">=", "\n": " ", "\t": " ", "\u00a0": " "})
_NUM = r"[+-]?\d+(?:\.\d+)?"
_UNIT = r"[A-Za-z°µμ]+"
_SYM = r"[A-Za-z][A-Za-z_]*"
_POINT = re.compile(rf"(±?)\s*({_NUM})\s*({_UNIT})(?:\s*±\s*(\d+(?:\.\d+)?)\s*%)?")
_SPAN = re.compile(rf"(±?)\s*({_NUM})\s*({_UNIT})?\s*(?:to|~|\.\.|-)\s*"
                   rf"(±?)\s*({_NUM})\s*({_UNIT})")
_CHAIN = re.compile(rf"((?:{_SYM}\s*=\s*)+)(.*)")
_ONE_SIDED = re.compile(rf"({_SYM})\s*([<>])=?\s*(.*)")
_BETWEEN = re.compile(rf"([^<>=]*)<=?\s*({_SYM})\s*<=?([^<>=]*)")
# a new clause without a comma: "IOUT = 0 mA TJ = 25°C", "5.5V at TA = 25°C"
_NEXT = re.compile(rf"(?<![=<>])\s(?:(?:at|for|with|and|when)\s)?(?={_SYM}\s?=)")
_NOISE = re.compile(
    r"\(±[^)]*\)|\(\d\)|\(nom\)|\(unless otherwise noted\)"   # "(±2.5 V)", footnotes
    r"|\((?:total )?supply voltage\)|\(V\+\)\s*-\s*\(V-\)\s*=", re.IGNORECASE)


def to_unit(value: float, unit: str, want: str) -> float | None:
    """``value`` in the canonical unit ``want``, or ``None`` when ``unit`` is not one
    of its kind. A temperature may be written °C, C or degC."""
    if want == "degC":
        plain = unit.replace("°", "").replace(" ", "").upper()
        return float(value) if plain in ("C", "DEGC") else None
    known = _resolve_unit(unit)
    return tidy(value * known[1]) if unit and known and known[0] == want else None


def _value(text: str, key: str) -> Span | None:
    """``"1.8 V to 5.5 V"`` in ``key``'s unit; ``None`` unless all of it is read.
    A split supply counts from rail to rail: ±15 V is 30 V."""
    want, text = CONDITION_UNITS[key], text.strip()
    if m := _POINT.fullmatch(text):
        split, num, unit, pct = m.groups()
        at = to_unit(float(num), unit, want)
        ends = None if at is None else [at, at] if pct is None else sorted(
            tidy(at * (1 + s * float(pct) / 100)) for s in (-1, 1))
        splits = {split}
    elif m := _SPAN.fullmatch(text):
        split, low, unit_low, split_high, high, unit = m.groups()
        ends = [to_unit(float(low), unit_low or unit, want), to_unit(float(high), unit, want)]
        splits = {split, split_high}
    else:
        return None
    if ends is None or None in ends or ends[0] > ends[1] or len(splits) > 1:
        return None                     # "5 V - 0.1 V" is a difference, not a range
    if splits == {"±"}:
        return (2 * ends[0], 2 * ends[1]) if key == "vs" else None
    return ends[0], ends[1]


def _key(symbol: str) -> str | None:
    return _SYMBOLS.get(symbol.replace("_", "").strip().upper())


def _clause(text: str) -> dict[str, Span] | None:
    """One clause's conditions, ``None`` when it is not read as a whole."""
    if m := _CHAIN.fullmatch(text):                       # "VEN = VIN = 6 V"
        keys = {k for s in m[1].split("=") if (k := _key(s))}
        got = {k: _value(m[2], k) for k in keys}
        return got if got and None not in got.values() else None
    if m := _BETWEEN.fullmatch(text):                     # "1.5 V <= VOUT < 2.5 V"
        key = _key(m[2])
        ends = [_value(end, key) for end in (m[1], m[3])] if key else [None]
        return None if None in ends else {key: (ends[0][0], ends[1][1])}
    m = _ONE_SIDED.fullmatch(text)                        # "VOUT >= 1.8 V"
    key = _key(m[1]) if m else None
    limit = _value(m[3], key) if key else None
    if limit is None:
        return None
    return {key: (limit[0], math.inf) if m[2] == ">" else (-math.inf, limit[1])}


def _mentions(text: str, key: str) -> bool:
    """Does an unread clause set ``key`` too (``VOUT = 1.55 V or``)?"""
    return any(_key(s) == key for s in re.findall(rf"({_SYM})\s*[=<>]", text))


@lru_cache(maxsize=4096)
def _read_text(text: str) -> Given:
    text = _NOISE.sub(" ", text.translate(_SAME_SIGN))
    clauses = [c for part in re.split(r"[,;]", text)
               for c in _NEXT.split(re.sub(r"\s+", " ", part).strip()) if c.strip()]
    found: list[tuple[str, Span]] = []
    unread = []
    dropped = set()
    for clause in clauses:
        clause = re.sub(r"^(?:at|for|with|and|when)\s", "", clause.strip(), flags=re.I)
        got = _clause(clause)
        if got is None:
            unread.append(clause)
            if found and _value(clause, found[-1][0]):    # "VS = 5 V, 3.3 V": a list
                dropped.add(found[-1][0])
        else:
            found.extend(got.items())
    spans = dict(found)
    dropped |= {k for k, span in found if span != spans[k]}
    dropped |= {k for k in spans if any(_mentions(c, k) for c in unread)}
    return Given({k: v for k, v in sorted(spans.items()) if k not in dropped}, tuple(unread))


def read_conditions(text: str | None, measured_at: dict | None = None) -> Given:
    """The conditions of a datasheet row: its ``measured_at`` structure, and from
    ``text`` each condition the structure leaves out."""
    got = _read_text(text) if text else Given({})
    stated = {k: _limits(v, CONDITION_UNITS[k]) for k, v in (measured_at or {}).items()}
    return Given({**got.spans, **stated}, got.unread)


@lru_cache(maxsize=4096)
def read_qualifier(text: str | None, supply: bool = False) -> Given:
    """The conditions a distributor writes after ``@`` (``500mA``, ``10kHz``), told
    apart by unit. A bare voltage is the supply only where ``supply`` says so (an
    op-amp's): a regulator's could be its input or its output."""
    if not text:
        return Given({})
    bare = {"iout", "freq", "temperature"} | ({"vs"} if supply else set())
    whole = _read_text(text)
    spans, unread = dict(whole.spans), []
    for clause in whole.unread:
        hits = {k: v for k in bare if (v := _value(clause, k)) is not None}
        if hits and not hits.keys() & spans.keys():
            spans.update(hits)
        else:                                             # not one, or a second one
            unread.append("".join(clause.split()).casefold())
            spans = {k: v for k, v in spans.items() if k not in hits}
    return Given(spans, tuple(unread))


def _limits(d: dict, unit: str) -> Span:
    low, high = (d.get(b) for b in ("min", "max"))
    return (-math.inf if low is None else to_unit(low, d["unit"], unit),
            math.inf if high is None else to_unit(high, d["unit"], unit))


def measured_at_problems(data: Any) -> list[str]:
    """What is wrong with a row's ``measured_at``, if anything."""
    if not isinstance(data, dict):
        return [f"must be an object of conditions, not {data!r}"]
    out = []
    for key, d in data.items():
        if key not in CONDITION_UNITS:
            out.append(f"{key!r} is not one of {', '.join(CONDITION_UNITS)}")
            continue
        try:
            if not isinstance(d, dict):
                msg = f'must be {{"min", "max", "unit"}}, not {d!r}'
                raise ValueError(msg)  # noqa: TRY004 — one list of problems
            refuse_unknown_keys(d, "it", ("min", "max", "unit"))
            _check_ends(d.get("min"), d.get("max"), d.get("unit"), CONDITION_UNITS[key])
        except ValueError as e:
            out.append(f"{key}: {e}")
    return out


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_ends(low: Any, high: Any, unit: Any, want: str) -> None:
    ends = [v for v in (low, high) if v is not None]
    if not ends or not all(_is_number(v) for v in ends):
        msg = "needs a number as min, max or both"
        raise ValueError(msg)
    if ends[0] > ends[-1]:
        msg = f"min {low:g} is above max {high:g}"
        raise ValueError(msg)
    if not isinstance(unit, str) or to_unit(1.0, unit, want) is None:
        msg = f"unit {unit!r} does not convert to {want}"
        raise ValueError(msg)
