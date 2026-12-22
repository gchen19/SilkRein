"""#590 — where a value was measured, and whether that is where the project runs.

A datasheet gives an op-amp's bandwidth at 5 V and a distributor a dropout
``@ 10mA``. Neither says what the part does at 1.8 V or 300 mA. This module
reads such conditions, reads the project's ``operating_point`` from the spec,
and compares the two by one table, :data:`RULES`.

**What is read.** A row's ``measured_at`` structure, and for each condition it
leaves out the ``conditions`` text (:func:`read_conditions`). The text reader is
conservative: a clause is read only when all of it is ``symbol = value``,
``symbol = low to high`` or an inequality with a unit. ``VIN = VOUT + 0.3 V``,
``VCM < (V+) - 1.4 V``, a list of values, or two clauses that differ on one
symbol are left unread, and the text is shown as it stands.

**How it is compared** (:func:`gaps`). A value is *shown* at the operating point
when its condition includes the whole of the project's range. With a
``tolerance_pct`` the project has one value: a condition that includes it, or lies
within its tolerance, will do. Only one pair has a harder direction that can be
relied on: a dropout at more current than the project draws is an upper limit for
its dropout. Everything else must be given where it is used; a bandwidth or a
current at a lower supply says nothing of a higher one, nor the reverse.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from silkroute.parts.footprints.triage_units import (
    Quantity,
    _le,
    _resolve_unit,
    _same,
    refuse_unknown_keys,
    tidy,
)

#: The conditions a row can state, with the unit each is compared in.
CONDITION_UNITS = {"vs": "V", "vin": "V", "vout": "V", "iout": "A", "vcm": "V",
                   "freq": "Hz", "temperature": "degC"}

Span = tuple[float, float]


# =============================================================================
# The rules: one row per thing a project can state
# =============================================================================

_AMPLIFIER = frozenset({
    "gain_bandwidth_hz", "slew_rate_v_per_us", "input_noise_density_nv_sqrthz",
    "input_offset_voltage", "input_bias_current", "input_offset_current", "cmrr_db"})
_ERRORS = _AMPLIFIER | {"quiescent_current", "psrr_db", "output_voltage_accuracy"}


@dataclass(frozen=True)
class Rule:
    """How one project condition is compared with a value's.

    ``bears_on``: the fields it is compared for. ``must_state``: those of them that
    are not shown at the operating point when the value does not say. ``more_covers``:
    the fields where a value at more of it also holds at less."""

    word: str
    asked: tuple[str, ...]            # keys of the spec's operating_point
    given: tuple[str, ...]            # keys of a row's conditions, first that is there
    bears_on: frozenset[str]
    must_state: frozenset[str]
    more_covers: frozenset[str] = frozenset()


RULES = (
    # A regulator's supply is its input, so a project states one of the two. Not for
    # dropout, which is measured where the input has fallen to the output. An output
    # current is a rating, given without conditions.
    Rule("supply", ("supply", "input_voltage"), ("vs", "vin"),
         _ERRORS | {"output_current"}, _ERRORS),
    # A fixed part has one output voltage, so its listing need not repeat it.
    Rule("output voltage", ("output_voltage",), ("vout",),
         frozenset({"dropout_voltage", "output_voltage_accuracy", "psrr_db"}), frozenset()),
    # Not for a quiescent current: that is the current without a load.
    Rule("load", ("load_current",), ("iout",),
         frozenset({"dropout_voltage", "output_voltage_accuracy", "psrr_db"}),
         frozenset({"dropout_voltage", "output_voltage_accuracy", "psrr_db"}),
         more_covers=frozenset({"dropout_voltage"})),
    Rule("frequency", ("frequency",), ("freq",),
         frozenset({"input_noise_density_nv_sqrthz", "cmrr_db", "psrr_db"}),
         frozenset({"input_noise_density_nv_sqrthz", "cmrr_db", "psrr_db"})),
    Rule("common mode", ("input_common_mode",), ("vcm",),
         frozenset({"cmrr_db", "input_offset_voltage", "input_bias_current"}),
         frozenset({"cmrr_db"})),
    # TA and TJ alike: self-heating is not added to the ambient.
    Rule("ambient", ("ambient",), ("temperature",),
         _ERRORS | {"dropout_voltage", "output_current", "supply_voltage_v"},
         _ERRORS | {"dropout_voltage"}),
)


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
    # en dash, em dash, minus sign, non-breaking hyphen
    **dict.fromkeys("\u2013\u2014\u2212\u2011", "-"),
    **dict.fromkeys("\u02da\u00ba", "°"), "\u2103": "°C",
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
_LEAD = re.compile(r"^(?:at|for|with|and|when)\s", re.IGNORECASE)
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
    clauses = [_LEAD.sub("", c.strip()) for part in re.split(r"[,;]", text)
               for c in _NEXT.split(re.sub(r"\s+", " ", part).strip()) if c.strip()]
    found: list[tuple[str, Span]] = []
    unread = []
    dropped = set()
    for clause in clauses:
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
        if not isinstance(d, dict):
            out.append(f'{key}: must be {{"min", "max", "unit"}}, not {d!r}')
            continue
        try:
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


# =============================================================================
# The project's operating point
# =============================================================================

@dataclass(frozen=True)
class Asked:
    """One thing the project states: its range, or with a tolerance its nominal
    value and the range around it. ``implied`` when a constraint says it instead."""

    span: Span
    nominal: float | None = None
    implied: bool = False


_KEYS = tuple(k for rule in RULES for k in rule.asked)
_QUANTITY_KEYS = ("value", "tolerance_pct", "min", "max", "unit")
_SHAPE = '{"value", "unit", "tolerance_pct"} or {"min", "max", "unit"}'


def _asked(key: str, d: Any, unit: str) -> Asked:
    what = f"operating_point.{key}"
    if not isinstance(d, dict):
        msg = f"{what} must be {_SHAPE}, not {d!r}"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    refuse_unknown_keys(d, what, _QUANTITY_KEYS)
    pct = d.get("tolerance_pct")
    ends = [d.get(k) for k in (("min", "max") if d.get("value") is None else ("value",) * 2)]
    if (d.get("value") is not None and not (d.get("min") is d.get("max") is None)) \
            or not all(_is_number(v) for v in ends) \
            or (pct is not None and (d.get("value") is None or not _is_number(pct) or pct < 0)):
        msg = f"{what} must be {_SHAPE}, not {d!r}"
        raise ValueError(msg)
    try:
        _check_ends(*ends, d.get("unit"), unit)
    except ValueError as e:
        msg = f"{what}: {e}"
        raise ValueError(msg) from None
    low, high = (to_unit(v, d["unit"], unit) for v in ends)
    if not pct:
        return Asked((low, high))
    room = abs(low) * pct / 100
    return Asked((tidy(low - room), tidy(high + room)), nominal=low)


@dataclass(frozen=True)
class OperatingPoint:
    """The spec's ``operating_point``: where the project runs the part."""

    stated: dict[str, dict]           # as the caller wrote it
    asked: dict[str, Asked]           # by Rule.word

    def to_dict(self) -> dict:
        return {k: dict(v) for k, v in self.stated.items()}

    @classmethod
    def from_dict(cls, d: dict | None) -> OperatingPoint | None:
        if d is None:
            return None
        if not isinstance(d, dict):
            msg = f"operating_point must be a dict of {', '.join(_KEYS)}"
            raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
        refuse_unknown_keys(d, "operating_point", _KEYS)
        stated = {k: v for k, v in d.items() if v is not None}
        if "supply" in stated and "input_voltage" in stated:
            msg = ("operating_point takes supply or input_voltage, not both: a regulator's "
                   "supply is its input (an op-amp's signal range is input_common_mode)")
            raise ValueError(msg)
        asked = {rule.word: _asked(k, stated[k], CONDITION_UNITS[rule.given[0]])
                 for rule in RULES for k in rule.asked if k in stated}
        return cls(stated, asked) if stated else None


# =============================================================================
# Comparing the two
# =============================================================================

@dataclass(frozen=True)
class Gap:
    """Why one condition does not show the value at the operating point.

    ``level`` 3: given where it is easier, so the project's own is worse. 2: given
    elsewhere. 1: not stated. 0: given where it is harder, so the project's own is no
    worse and may be better."""

    level: int
    text: str


def span_text(span: Span, unit: str) -> str:
    low, high = (Quantity(v, unit).display() for v in span)
    if math.isinf(span[0]):
        return f"at most {high}"
    if math.isinf(span[1]):
        return f"at least {low}"
    return low if _same(*span) else f"{low} to {high}"


def _within(inner: Span, outer: Span) -> bool:
    return _le(outer[0], inner[0]) and _le(inner[1], outer[1])


def _shown(asked: Asked, given: Span) -> bool:
    if _within(asked.span, given):
        return True
    n = asked.nominal
    return n is not None and (_within((n, n), given) or _within(given, asked.span))


def _span_for(rule: Rule, given: Given) -> Span | None:
    return next((given.spans[k] for k in rule.given if k in given.spans), None)


def _gap(rule: Rule, quantity: str, asked: Asked, given: Given) -> Gap | None:
    unit, span = CONDITION_UNITS[rule.given[0]], _span_for(rule, given)
    project = span_text(asked.span, unit)
    if span is None:
        return (Gap(1, f"{rule.word}: not stated, project is {project}")
                if quantity in rule.must_state and not asked.implied else None)
    at = span_text(span, unit)
    if quantity in rule.more_covers and _le(asked.span[1], span[1]):
        harder = not _le(span[0], asked.span[1])
        return Gap(0, f"{rule.word}: given at {at}, more than the project's {project}"
                   ) if harder else None
    if _shown(asked, span):
        return None
    return Gap(3 if quantity in rule.more_covers else 2,
               f"{rule.word}: given at {at}, project is {project}")


def _rules(quantity: str, point: dict[str, Asked]) -> list[Rule]:
    """The rules that compare ``quantity`` at ``point``. What a constraint implies
    (the load, from ``output_current >= 300 mA``) counts only for the harder
    direction: a spec without an operating point is otherwise judged as it was."""
    return [r for r in RULES if r.word in point and quantity in r.bears_on
            and (not point[r.word].implied or quantity in r.more_covers)]


def gaps(quantity: str, given: Given, point: dict[str, Asked]) -> dict[str, Gap]:
    """``{Rule.word: Gap}`` for a value of ``quantity``, empty when it is shown at
    the operating point (or the spec states none)."""
    found = {r.word: _gap(r, quantity, point[r.word], given) for r in _rules(quantity, point)}
    return {word: gap for word, gap in found.items() if gap}


def as_point(given: Given) -> dict[str, Asked]:
    """A value's own conditions as an operating point, to hold another value to."""
    return {rule.word: Asked(span) for rule in RULES
            if (span := _span_for(rule, given)) is not None}


def _nearer(a: tuple, b: tuple, quantity: str, rules: list[Rule]) -> bool:
    """Does value ``a`` say more about the operating point than ``b``?

    It does when no condition is worse and one is better. Of two that are level, the
    one given closer around the point does (25 °C, for a 25 °C ambient, before -40 to
    125 °C), if they differ in nothing else and it gives every bound the other gives."""
    (ga, bounds_a, gaps_a), (gb, bounds_b, gaps_b) = a, b
    levels = [(gaps_a[r.word].level if r.word in gaps_a else 0,
               gaps_b[r.word].level if r.word in gaps_b else 0) for r in rules]
    if any(x > y for x, y in levels):
        return False
    if any(x < y for x, y in levels):
        return True
    ruled = {k for r in rules for k in r.given}
    if (not bounds_a >= bounds_b or ga.unread != gb.unread
            or any(ga.spans.get(k) != gb.spans.get(k)
                   for k in ga.spans.keys() | gb.spans.keys() if k not in ruled)):
        return False
    closer = False
    for rule in rules:
        x, y = _span_for(rule, ga), _span_for(rule, gb)
        if x == y:
            continue
        if x is None or y is None or gaps_a.get(rule.word, Gap(0, "")).level:
            return False
        if quantity in rule.more_covers:                  # only the top counts
            x, y = (x[1], x[1]), (-math.inf, y[1])
        if not _within(x, y):
            return False
        closer = closer or quantity not in rule.more_covers or not _same(x[1], y[1])
    return closer


def at_point(quantity: str, items: list, point: dict[str, Asked],
             read: Callable[[Any], tuple[Given, frozenset[str]]]) -> list:
    """The ``items`` (rows, or vendors' values) that say most about ``point``, in
    their own order; all of them when the point says nothing about ``quantity``.
    ``read`` gives an item's conditions and the bounds it has."""
    rules = _rules(quantity, point)
    if not rules or len(items) < 2:
        return items
    seen = [(given, bounds, gaps(quantity, given, point))
            for given, bounds in map(read, items)]
    return [x for x, b in zip(items, seen, strict=True)
            if not any(_nearer(a, b, quantity, rules) for a in seen if a is not b)]
