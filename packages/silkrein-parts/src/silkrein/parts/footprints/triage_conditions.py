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
symbol are left unread, and the text is shown as it stands. A common mode counts from
the negative rail, which a row gives only together with its supply.

**How it is compared** (:func:`gaps`). A value is *shown* at the operating point
when its condition includes the whole of the project's range. With a
``tolerance_pct`` the project has one value: a condition that includes it, or lies
within its tolerance, will do. Few pairs have a harder direction that can be relied
on (``more_covers``, ``less_covers``): a dropout or an output swing at more current
than the project draws, a MOSFET's on-resistance at less gate drive and its gate
charge at more, and what an op-amp or a comparator draws per channel at a higher supply
(#927), are upper limits for the project's own. Everything else must be given where it is
used; a bandwidth at a lower supply says nothing of a higher one, nor the reverse, and
neither does a regulator's supply current.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from silkrein.parts.footprints.triage_units import (
    Quantity,
    _le,
    _resolve_unit,
    _same,
    refuse_unknown_keys,
    tidy,
)

#: The conditions a row can state, with the unit each is compared in.
CONDITION_UNITS = {"vs": "V", "vin": "V", "vout": "V", "iout": "A", "vcm": "V",
                   "freq": "Hz", "temperature": "degC", "vgs": "V"}

#: The current that a switch current limit is on: the inductor's highest, or its lowest.
SENSES = ("peak", "valley")
#: The one quantity that has such a kind (#727).
SENSED = "switch_current_limit"

Span = tuple[float, float]


# =============================================================================
# The rules: one row per thing a project can state
# =============================================================================

_AMPLIFIER = frozenset({
    "gain_bandwidth_hz", "slew_rate_v_per_us", "input_noise_density_nv_sqrthz",
    "input_offset_voltage", "input_bias_current", "input_offset_current", "cmrr_db",
    "input_offset_drift", "input_current_noise_density", "open_loop_gain_db", "phase_margin"})
#: What is given at one frequency each.
_AT_FREQUENCY = frozenset({"input_noise_density_nv_sqrthz", "input_current_noise_density",
                           "cmrr_db", "psrr_db", "efficiency_pct"})
_SUPPLY_CURRENT = frozenset({"quiescent_current", "quiescent_current_per_channel"})
_ERRORS = _AMPLIFIER | _SUPPLY_CURRENT | {"psrr_db", "output_voltage_accuracy"}
#: What a part loses, for which two figures compare only at one condition (#591). Not a
#: MOSFET's on-resistance, which has a gate voltage and no supply.
_SUPPLIED_LOSS = frozenset({
    "efficiency_pct", "high_side_rds_on", "low_side_rds_on", "on_resistance",
    "output_swing_headroom"})
LOSS_FIELDS = _SUPPLIED_LOSS | {"dropout_voltage", "rds_on", "gate_charge"}

_AT_COMMON_MODE = frozenset({"cmrr_db", "input_offset_voltage", "input_bias_current"})
_LOADED = frozenset({"dropout_voltage", "output_voltage_accuracy", "psrr_db",
                     "efficiency_pct", "output_swing_headroom"})
# A datasheet tests these at a drain current of its own for each gate voltage.
_OWN_CURRENT = frozenset({"rds_on", "gate_charge"})
# Copper and silicon resistance rise with temperature; a gate charge hardly does.
_HEATED = (LOSS_FIELDS - {"gate_charge"}) | {"dc_resistance", "propagation_delay"}


@dataclass(frozen=True)
class Rule:
    """How one project condition is compared with a value's.

    ``bears_on``: the fields it is compared for. ``must_state``: those of them that
    are not shown at the operating point when the value does not say. ``more_covers``:
    the fields where a value at more of it also holds at less; ``less_covers``: those
    where one at less also holds at more."""

    word: str
    asked: tuple[str, ...]            # keys of the spec's operating_point
    given: tuple[str, ...]            # keys of a row's conditions, first that is there
    bears_on: frozenset[str]
    must_state: frozenset[str]
    more_covers: frozenset[str] = frozenset()
    less_covers: frozenset[str] = frozenset()


RULES = (
    # A regulator's supply is its input, so a project states one of the two. Not for
    # dropout, which is measured where the input has fallen to the output. An output
    # current is a rating, given without conditions.
    Rule("supply", ("supply", "input_voltage"), ("vs", "vin"),
         _ERRORS | _SUPPLIED_LOSS | {"output_current", "switch_current_limit",
                                     "propagation_delay"},
         _ERRORS | _SUPPLIED_LOSS | {"propagation_delay"},
         # An amplifier draws no less at a higher supply (#927). Not so for a regulator,
         # which can draw more near dropout, nor for a converter at no load.
         more_covers=frozenset({"quiescent_current_per_channel"})),
    # A fixed part has one output voltage, so its listing need not repeat it; for an
    # adjustable one Asked.open says that a value must.
    Rule("output voltage", ("output_voltage",), ("vout",),
         frozenset({"dropout_voltage", "output_voltage_accuracy", "psrr_db",
                    "efficiency_pct"}), frozenset({"efficiency_pct"})),
    # Not for a quiescent current: that is the current without a load.
    Rule("load", ("load_current",), ("iout",),
         _LOADED, _LOADED,
         more_covers=frozenset({"dropout_voltage", "output_swing_headroom"})),
    # A MOSFET's, without its sign: a P-channel part is driven with -4.5 V.
    Rule("gate drive", ("gate_voltage",), ("vgs",),
         frozenset({"rds_on", "gate_charge"}), frozenset({"rds_on", "gate_charge"}),
         more_covers=frozenset({"gate_charge"}), less_covers=frozenset({"rds_on"})),
    # An efficiency is the converter's at one switching frequency.
    Rule("frequency", ("frequency",), ("freq",), _AT_FREQUENCY, _AT_FREQUENCY),
    # An offset moves with the common mode by the rejection: 76 dB over 1.65 V is 261 uV.
    Rule("common mode", ("input_common_mode",), ("vcm",), _AT_COMMON_MODE, _AT_COMMON_MODE),
    # TA and TJ alike: self-heating is not added to the ambient.
    Rule("ambient", ("ambient",), ("temperature",),
         _ERRORS | _HEATED | {"output_current", "supply_voltage_v", "saturation_current",
                              "rms_current", "drain_current", "switch_current_limit"},
         _ERRORS | _HEATED),
)


# =============================================================================
# Reading the conditions of a value
# =============================================================================

#: Conditions compared by size: -4.5 V drives a P-channel part as 4.5 V does an
#: N-channel one, and an output that sources -5 mA is loaded as one that sinks 5 mA.
_SIZES = ("vgs", "iout")


def _unsigned(span: Span) -> Span:
    """A gate voltage's or a load's range as sizes; one that crosses zero starts there."""
    low, high = span
    if low < 0 < high:              # "VGS <= 8 V" has no lower end
        return 0.0, max(abs(v) for v in span if math.isfinite(v))
    # plus 0.0, or a load of 0 A reads "-0 A"
    return (0.0 - high, 0.0 - low) if low < 0 else (low + 0.0, high + 0.0)


@dataclass(frozen=True)
class Given:
    """What a value says of where it was measured: ``{condition: (low, high)}`` and
    the clauses that were not read. A gate voltage and a load have no sign. ``strict``
    holds the ends the text gives with ``<`` or ``>``, as ``(condition, 0 or 1)``, and
    ``unsure`` the conditions it gives a value for in a form that is not read.
    ``mid_supply``: the inputs were at half the supply, whichever that was. ``header``: the
    conditions of a curve for which only its page's header gives a range."""

    spans: dict[str, Span]
    unread: tuple[str, ...] = ()
    strict: frozenset[tuple[str, int]] = frozenset()
    unsure: frozenset[str] = frozenset()
    mid_supply: bool = False
    header: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        self.spans.update({k: _unsigned(self.spans[k]) for k in _SIZES if k in self.spans})


_SYMBOLS = {
    "VS": "vs", "VDD": "vs", "VCC": "vs", "VSUPPLY": "vs", "VIN": "vin", "VI": "vin",
    "VOUT": "vout", "VO": "vout", "IOUT": "iout", "IO": "iout", "ILOAD": "iout",
    "IL": "iout", "ID": "iout", "VGS": "vgs", "VCM": "vcm", "VIC": "vcm", "F": "freq",
    "FREQ": "freq", "FSW": "freq",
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
_ONE_SIDED = re.compile(rf"({_SYM})\s*([<>]=?)\s*(.*)")
_BETWEEN = re.compile(rf"([^<>=]*)(<=?)\s*({_SYM})\s*(<=?)([^<>=]*)")
# a new clause without a comma: "IOUT = 0 mA TJ = 25°C", "5.5V at TA = 25°C"; not the
# second half of "VIN - VOUT = 3 V", which is no output voltage
_NEXT = re.compile(rf"(?<![=<>+*/\u00d7-])(?<!\sx)\s(?:(?:at|for|with|and|when)\s)?(?={_SYM}\s?=)")
_LEAD = re.compile(r"^(?:at|for|with|and|when)\s", re.IGNORECASE)
_NOISE = re.compile(
    r"\(±[^)]*\)|\(\d\)|\(nom\)|\(unless otherwise noted\)"   # "(±2.5 V)", footnotes
    r"|\((?:total )?supply voltage\)|\(V\+\)\s*-\s*\(V-\)\s*=", re.IGNORECASE)
# "VCC± = ±15 V" is the supply; "VCC+ = 5 V" too, where no VCC- is given beside it
_BOTH_RAILS = re.compile(r"\b(VCC|VDD|VS)\s?±(?=\s*=)", re.IGNORECASE)
_TOP_RAIL = re.compile(r"\b(VCC|VDD|VS)\s?\+(?=\s*=)", re.IGNORECASE)
_LOW_RAIL = re.compile(r"\b(?:VCC|VDD|VS)\s?-|\bVEE\b", re.IGNORECASE)
# "VCC = +15 V, VEE = -15 V": a low rail that is not at ground, so the VCC beside it is not
# the supply from rail to rail
_BELOW_GROUND = re.compile(
    r"(?:\b(?:VEE|VSS|V(?:CC|DD|S)?\s?-)|(?<![\w)])-\s?V(?:CC|DD|S)|\bV(?:CC|DD|S)N)"
    r"\s*[=<>]+\s*-\s*(?=[\d.]*[1-9])", re.IGNORECASE)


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
        key = _key(m[3])
        ends = [_value(end, key) for end in (m[1], m[5])] if key else [None]
        return None if None in ends else {key: (ends[0][0], ends[1][1])}
    m = _ONE_SIDED.fullmatch(text)                        # "VOUT >= 1.8 V"
    key = _key(m[1]) if m else None
    limit = _value(m[3], key) if key else None
    if limit is None:
        return None
    return {key: (limit[0], math.inf) if m[2][0] == ">" else (-math.inf, limit[1])}


def _strict_ends(text: str) -> set[tuple[str, int]]:
    """The ends a clause that was read leaves out: ``VOUT < 2.5 V``. Not for a gate
    voltage, whose ends change places with its sign."""
    if m := _BETWEEN.fullmatch(text):
        ends = {(_key(m[3]), i) for i, op in enumerate((m[2], m[4])) if op == "<"}
    else:
        m = _ONE_SIDED.fullmatch(text)
        ends = {(_key(m[1]), int(m[2] == "<"))} if m and len(m[2]) == 1 else set()
    return {(k, i) for k, i in ends if k and k != "vgs"}


# "VCM = VS / 2", "VCM = VOUT = (V+) / 2", "VCM = mid-supply", and nothing after it
_HALF_SUPPLY = re.compile(
    r"\bV_?(?:CM|IC)\s*=\s*(?:V_?O(?:UT)?\s*=\s*)?"
    r"(?:(?:V_?(?:S|DD|CC)\+?|V\+|\((?:V_?S|V\+)\))\s*/\s*2|mid[\s-]?supply)\s*",
    re.IGNORECASE)
# what a figure shows, after a value in its caption: "VOUT = 3.3 V Efficiency" (#677)
_SHOWN = re.compile(
    rf"({_NUM}\s*{_UNIT})\s+(?=(?:efficiency|(?:load|line) regulation|(?:load|line) transient|"
    r"power loss|switching frequency|output (?:voltage )?ripple)\b)", re.IGNORECASE)
# a symbol that a clause sets; the VOUT of "VIN - VOUT = 3 V" is not set to 3 V
_SETS = re.compile(rf"(?<![A-Za-z_])(?<![+*/\u00d7-])(?<![+*/\u00d7-]\s)(?<!\sx\s)({_SYM})"
                   rf"[+±-]?\s*[=<>]+\s*(?:±?\s*{_NUM}\s*({_UNIT}))?")


def _mentions(text: str, key: str) -> bool:
    """Does an unread clause set ``key`` too (``VOUT = 1.55 V or``)?"""
    return any(_key(s) == key for s, _ in _SETS.findall(text))


def _lists(text: str, key: str) -> bool:
    """Does an unread clause go on with a value of ``key`` (``VS = 5 V, 3.3 V and 1.8 V``)?"""
    m = _POINT.match(text)
    return bool(m) and not re.match(r"[/\w]", text[m.end():]) \
        and to_unit(1.0, m[3], CONDITION_UNITS[key]) is not None


def _gives(text: str) -> set[str]:
    """The conditions an unread clause gives a value for: ``VOUT = 3.3 V or 5 V``, but
    not ``VOUT = 95% x VOUT(NOM)``."""
    return {k for s, unit in _SETS.findall(text) if unit and (k := _key(s))
            and to_unit(1.0, unit, CONDITION_UNITS[k]) is not None}


def _from_low_rail(text: str, spans: dict[str, Span], clauses: list[str]) -> Span | None:
    """The common mode from the negative rail, as a project states it: 0 V on ±15 V is
    15 V. ``None`` where the row does not say if its supply is split."""
    vs = spans.get("vs")
    if vs is None or "(±" in text:
        return None
    if not any("±" in c and _mentions(c, "vs") for c in clauses):
        return spans["vcm"]
    if not _same(*vs):
        return None
    return tuple(tidy(v + vs[0] / 2) for v in spans["vcm"])


@lru_cache(maxsize=4096)
def _read_text(text: str) -> Given:
    whole = _BOTH_RAILS.sub(r"\1", text.translate(_SAME_SIGN))
    if not _LOW_RAIL.search(whole):
        whole = _TOP_RAIL.sub(r"\1", whole)
    text = _SHOWN.sub(r"\1, ", _NOISE.sub(" ", whole))
    clauses = [_LEAD.sub("", c.strip()) for part in re.split(r"[,;]", text)
               for c in _NEXT.split(re.sub(r"\s+", " ", part).strip()) if c.strip()]
    found: list[tuple[str, Span]] = []
    unread = []
    dropped = set()
    strict = set()
    for clause in clauses:
        got = _clause(clause)
        if got is None:
            unread.append(clause)
            if found and _lists(clause, found[-1][0]):    # "VS = 5 V, 3.3 V": a list
                dropped.add(found[-1][0])
        else:
            found.extend(got.items())
            strict |= _strict_ends(clause)
    spans = dict(found)
    dropped |= {k for k, span in found if span != spans[k]}
    if _BELOW_GROUND.search(whole):
        dropped.add("vs")
    unsure = dropped.union(*map(_gives, unread))
    dropped |= {k for k in spans if any(_mentions(c, k) for c in unread)}
    spans = {k: v for k, v in sorted(spans.items()) if k not in dropped}
    if "vcm" in spans:
        vcm = _from_low_rail(whole, spans, clauses)
        spans = {k: vcm if k == "vcm" else v for k, v in spans.items() if k != "vcm" or vcm}
    # on rails that are not at ground, half of VS or V+ may be meant from either of them
    one_rail = "±" not in whole and not _BELOW_GROUND.search(whole)
    halves = one_rail and not any(k == "vcm" for k, _ in found) and [
        bool(_HALF_SUPPLY.fullmatch(c)) for c in unread if _mentions(c, "vcm")]
    return Given(spans, tuple(unread), frozenset(e for e in strict if e[0] in spans),
                 frozenset(unsure), bool(halves) and all(halves))


def read_conditions(text: str | None, measured_at: dict | None = None) -> Given:
    """The conditions of a datasheet row: its ``measured_at`` structure, and from
    ``text`` each condition the structure leaves out."""
    got = _read_text(text) if text else Given({})
    stated = {k: _limits(v, CONDITION_UNITS[k]) for k, v in (measured_at or {}).items()}
    # {"min": 1.5, "max": 2.5} cannot say "< 2.5 V", so the text says it for the structure
    return Given({**got.spans, **stated}, got.unread, frozenset(
        (k, i) for k, i in got.strict if k not in stated
        or _same(stated[k][i], got.spans[k][i])), got.unsure - stated.keys(),
        got.mid_supply and "vcm" not in stated)


def for_class(given: Given, part_class: str) -> Given:
    """``given`` with one supply. An amplifier's VI is its signal; any other part runs
    from its VIN, and a VCC beside that is a bias."""
    drop = ("vin" if part_class in ("opamp", "comparator") else
            "vs" if "vin" in given.spans else None)
    if drop not in given.spans:
        return given
    return replace(given, spans={k: v for k, v in given.spans.items() if k != drop})


@lru_cache(maxsize=4096)
def read_qualifier(text: str | None, volts: str | None = None) -> Given:
    """The conditions a distributor writes after ``@`` (``500mA``, ``10kHz``), told
    apart by unit. ``volts`` is the condition a bare voltage states: an op-amp's
    supply, a MOSFET's gate voltage. A regulator's could be its input or its output."""
    if not text:
        return Given({})
    bare = {"iout", "freq", "temperature"} | ({volts} if volts else set())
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
    value and the range around it. ``implied`` when a constraint says it instead.
    ``open`` when the part itself leaves it open, so that a value must say it.
    ``followed`` when the caller follows the condition itself: no value is held to it, and
    rows that differ in nothing else are all kept."""

    span: Span
    nominal: float | None = None
    implied: bool = False
    open: bool = False
    followed: bool = False


#: What the project states of its circuit and no value is given at (#713).
_GAIN = "closed_loop_gain"
_KEYS = (*(k for rule in RULES for k in rule.asked), _GAIN)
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
    if key in ("supply", "input_voltage") and low < 0 < high:
        msg = (f"{what} goes from {low:g} to {high:g} V: give a split supply from rail to "
               f"rail, {high - low:g} V, and a range of one sign")
        raise ValueError(msg)
    if key in ("gate_voltage", "load_current"):
        low, high = _unsigned((low, high))
    if not pct:
        return Asked((low, high))
    room = abs(low) * pct / 100
    return Asked((tidy(low - room), tidy(high + room)), nominal=low)


def _noise_gain(d: Any) -> float:
    """The lowest noise gain of a stated closed-loop gain, which is what stability hangs on
    (#713). An inverting stage of -1 has a noise gain of 2."""
    shape = (f'operating_point.{_GAIN} must be {{"value"}} or {{"min", "max"}} in V/V, 1 for a '
             f"buffer and negative for an inverting stage, not {d!r}")
    if not isinstance(d, dict):
        raise ValueError(shape)  # noqa: TRY004 — every spec error is a ValueError
    refuse_unknown_keys(d, f"operating_point.{_GAIN}", ("value", "min", "max", "unit"))
    ends = [v for k in ("value", "min", "max") if (v := d.get(k)) is not None]
    whole = len(ends) == (1 if d.get("value") is not None else 2)
    if not whole or not all(_is_number(v) for v in ends) or d.get("unit") not in (
            None, "", "V/V") or ends[0] > ends[-1] or not (ends[0] >= 1 or ends[-1] < 0):
        raise ValueError(shape)
    return float(ends[0]) if ends[0] >= 1 else tidy(1 - ends[-1])


@dataclass(frozen=True)
class OperatingPoint:
    """The spec's ``operating_point``: where the project runs the part. ``noise_gain`` is an
    amplifier's lowest one, from its closed-loop gain."""

    stated: dict[str, dict]           # as the caller wrote it
    asked: dict[str, Asked]           # by Rule.word
    noise_gain: float | None = None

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
        gain = _noise_gain(stated[_GAIN]) if _GAIN in stated else None
        return cls(stated, asked, gain) if stated else None


# =============================================================================
# Comparing the two
# =============================================================================

@dataclass(frozen=True)
class Gap:
    """Why one condition does not show the value at the operating point.

    ``level`` 4: it is another figure than the one asked for, so that neither a pass nor a
    miss counts. 3: given where it is easier, so the project's own is worse. 2: given
    elsewhere. 1: not stated. 0: given where it is harder, so the project's own is no
    worse and may be better.

    ``optimistic``: the value may look better than the project's own only because of this
    (#720). It is given where it is easier, or for a part of the project's range, or does
    not say, where one end is known to be the easy one: a part warms up, it is not cooled."""

    level: int
    text: str
    optimistic: bool = False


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


def span_for(rule: Rule, given: Given) -> Span | None:
    return next((given.spans[k] for k in rule.given if k in given.spans), None)


def _unread_gap(rule: Rule, quantity: str, asked: Asked, given: Given,
                project: str) -> Gap | None:
    """The gap of a value that does not say at what ``rule`` it was given."""
    unsure = any(k in given.unsure for k in rule.given)
    if asked.implied or not (unsure or asked.open or quantity in rule.must_state):
        return None
    what = ("only the page's header gives a range, which does not say at what point of it "
            "the curve was measured" if any(k in given.header for k in rule.given) else
            "given in a form that is not read" if unsure else "not stated")
    return Gap(1, f"{rule.word}: {what}, project is {project}",
               optimistic=_easy_end(rule, quantity))


def _easy_end(rule: Rule, quantity: str) -> bool:
    """Is it known at which end of the condition a value of ``quantity`` is at its best?"""
    return rule.word == "ambient" or quantity in rule.more_covers | rule.less_covers


def _gap(rule: Rule, quantity: str, asked: Asked, given: Given) -> Gap | None:
    unit, span = CONDITION_UNITS[rule.given[0]], span_for(rule, given)
    project = span_text(asked.span, unit)
    if span is None:
        return _unread_gap(rule, quantity, asked, given, project)
    at = span_text(span, unit)
    # the end that decides, and whether the value is given at or past it
    if quantity in rule.more_covers and _le(asked.span[1], span[1]):
        harder = not _le(span[0], asked.span[1])
        return Gap(0, f"{rule.word}: given at {at}, more than the project's {project}"
                   ) if harder else None
    if quantity in rule.less_covers and _le(span[0], asked.span[0]):
        harder = not _le(asked.span[0], span[1])
        return Gap(0, f"{rule.word}: given at {at}, less than the project's {project}"
                   ) if harder else None
    if _shown(asked, span):
        return None
    return Gap(3 if quantity in rule.more_covers | rule.less_covers else 2,
               f"{rule.word}: given at {at}, project is {project}",
               optimistic=_easy_end(rule, quantity) or _within(span, asked.span))


def _mid_supply_gap(rule: Rule, given: Given, point: dict[str, Asked]) -> Gap | None:
    """The gap of a value that was measured with the inputs at half the supply. That
    follows the supply, so it is held against half of the project's own; without one,
    against half of the value's."""
    supply, asked = point.get("supply"), point[rule.word]
    at = supply.span if supply else given.spans.get("vs")
    project = span_text(asked.span, "V")
    if at is None or (supply is None and not _same(*at)):
        return Gap(1, f"{rule.word}: given at half the supply, project is {project} of a "
                      f"supply that is not stated")
    half = (at[0] / 2, at[1] / 2)
    if _shown(asked, half):
        return None
    return Gap(2, f"{rule.word}: given at half the supply, here {span_text(half, 'V')}, "
                  f"project is {project}")


def _rules(quantity: str, point: dict[str, Asked]) -> list[Rule]:
    """The rules that compare ``quantity`` at ``point``. What a constraint implies
    (the load, from ``output_current >= 300 mA``) counts only for the harder
    direction: a spec without an operating point is otherwise judged as it was."""
    return [r for r in RULES if r.word in point and quantity in r.bears_on
            and not point[r.word].followed
            and (not point[r.word].implied or quantity in r.more_covers)]


def gaps(quantity: str, given: Given, point: dict[str, Asked]) -> dict[str, Gap]:
    """``{Rule.word: Gap}`` for a value of ``quantity``, empty when it is shown at
    the operating point (or the spec states none)."""
    found = {r.word: _mid_supply_gap(r, given, point)
             if r.word == "common mode" and given.mid_supply
             else _gap(r, quantity, point[r.word], given) for r in _rules(quantity, point)}
    return {word: gap for word, gap in found.items() if gap}


def says_load(quantity: str, given: Given, point: dict[str, Asked]) -> bool:
    """Does the value say at what load, where a constraint implies one? If not it
    passes as it always did, but no other value gives way to it."""
    return all(span_for(r, given) is not None for r in _rules(quantity, point)
               if point[r.word].implied)


def elsewhere(quantity: str, given: Given, point: dict[str, Asked]) -> set[str]:
    """The conditions a value is given for at another place than the project's."""
    return {word for word, gap in gaps(quantity, given, point).items() if gap.level >= 2}


def silent(quantity: str, given: Given, point: dict[str, Asked]) -> set[str]:
    """The conditions that bear on a value and that it does not state."""
    return {r.word for r in _rules(quantity, point) if span_for(r, given) is None
            and not (r.word == "common mode" and given.mid_supply)}


def one_sided(quantity: str, a: Given, b: Given) -> bool:
    """Does one of two values state a condition that decides ``quantity`` and the other
    not? Then they cannot be compared. The ambient is left out: hardly any listing
    gives it."""
    return any((span_for(r, a) is None) != (span_for(r, b) is None) for r in RULES
               if quantity in r.must_state and r.word != "ambient")


def sense_gap(asked: str | None, said: str | None) -> dict[str, Gap]:
    """The gap of a switch current limit that is not on the current a constraint asks
    about (#727). The two differ by the ripple, which is not known here, so a limit on the
    one is taken as neither a pass nor a miss for the other."""
    if asked in (None, said):
        return {}
    is_on = f"this one is on the {said}" if said else \
        "whether this one is on the peak or the valley is not said (senses)"
    return {"current": Gap(4, f"current limit: one on the {asked} current is asked for, "
                              f"and {is_on}")}


def header_gaps(quantity: str, given: Given) -> list[str]:
    """Which of supply and ambient a value of ``quantity`` needs and does not state, not
    even in words ("VIN = VOUT + 0.3 V"). A datasheet gives these two in the table's
    header, where the reader of one row overlooks them."""
    return [r.word for r in RULES if r.word in ("supply", "ambient")
            and quantity in r.must_state and span_for(r, given) is None
            and not any(_mentions(c, k) for c in given.unread for k in r.given)]


def as_point(given: Given) -> dict[str, Asked]:
    """A value's own conditions as an operating point, to hold another value to."""
    return {rule.word: Asked(span) for rule in RULES
            if (span := span_for(rule, given)) is not None}


def _levels(given: Given, quantity: str, point: dict[str, Asked],
            rules: list[Rule]) -> dict[str, float]:
    """:attr:`Gap.level` by :attr:`Rule.word`, 0 without a gap. Of two ranges that meet at
    the project's value (``VOUT < 2.5 V``, ``2.5 V <= VOUT``) the one that leaves it out
    is a little further away."""
    found = gaps(quantity, given, point)
    out: dict[str, float] = {}
    for rule in rules:
        asked, key = point[rule.word], next((k for k in rule.given if k in given.spans), None)
        ends = asked.span if asked.nominal is None else (asked.nominal,) * 2
        left_out = any(k == key and _same(given.spans[k][i], ends[i]) for k, i in given.strict)
        gap = found.get(rule.word)
        out[rule.word] = gap.level if gap else 0.5 if left_out else 0
    return out


def _nearer(a: tuple, b: tuple, quantity: str, rules: list[Rule], aside: set[str]) -> bool:
    """Does value ``a`` say more about the operating point than ``b``?

    It does when no condition is worse and one is better. Of two that are level, the
    one given closer around the point does (25 °C, for a 25 °C ambient, before -40 to
    125 °C), if they differ in nothing else and it gives every bound the other gives.

    A dropout without a load never displaces a larger one given at less than the
    project's: at the project's load the part drops at least that much.

    ``aside`` are the conditions the caller follows itself: a difference in them is none."""
    (ga, bounds_a, levels_a), (gb, bounds_b, levels_b) = a, b
    hides_a_larger = any(levels_b[r.word] == 3 and span_for(r, ga) is None for r in rules) and max(
        bounds_b.values(), default=0) > max(bounds_a.values(), default=0)
    if hides_a_larger or any(levels_a[w] > levels_b[w] for w in levels_a):
        return False
    if any(levels_a[w] < levels_b[w] for w in levels_a):
        return True
    ruled = aside | {k for r in rules for k in r.given}
    if quantity in _OWN_CURRENT:
        ruled.add("iout")
    if (not bounds_a.keys() >= bounds_b.keys() or ga.unread != gb.unread
            or any(ga.spans.get(k) != gb.spans.get(k)
                   for k in ga.spans.keys() | gb.spans.keys() if k not in ruled)):
        return False
    closer = False
    for rule in rules:
        x, y = span_for(rule, ga), span_for(rule, gb)
        if x == y:
            continue
        if x is None or y is None or levels_a[rule.word] >= 1:
            return False
        if quantity in rule.more_covers:                  # only the top counts
            x, y = (x[1], x[1]), (-math.inf, y[1])
            same = _same(x[1], y[1])
        elif quantity in rule.less_covers:                # only the bottom does
            x, y = (x[0], x[0]), (y[0], math.inf)
            same = _same(x[0], y[0])
        else:
            same = False
        if not _within(x, y):
            return False
        closer = closer or not same
    return closer


def at_point(quantity: str, items: list, point: dict[str, Asked],
             read: Callable[[Any], tuple[Given, dict[str, float]]]) -> list:
    """The ``items`` (rows, or vendors' values) that say most about ``point``, in
    their own order; all of them when the point says nothing about ``quantity``.
    ``read`` gives an item's conditions and its value for each bound it has."""
    rules = _rules(quantity, point)
    if not rules or len(items) < 2:
        return items
    seen = [(given, bounds, _levels(given, quantity, point, rules))
            for given, bounds in map(read, items)]
    aside = {k for r in RULES if r.word in point and point[r.word].followed for k in r.given}
    return [x for x, b in zip(items, seen, strict=True)
            if not any(_nearer(a, b, quantity, rules, aside) for a in seen if a is not b)]
