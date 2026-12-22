"""3. Distributor-field extraction: what each class field reads (:mod:`triage_classes`).

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Optional

from silkroute.parts.footprints.triage_classes import (
    _OUTPUT_MAX,
    _OUTPUT_TYPE,
    CLASS_ATTRIBUTE_MAPS,
    AttributeSpec,
)
from silkroute.parts.footprints.triage_conditions import read_qualifier
from silkroute.parts.footprints.triage_directions import (
    MAGNITUDE_FIELDS,
    badness,
    better_direction,
)
from silkroute.parts.footprints.triage_packages import (
    contradicts_name,
    normalize_package,
    package_size,
    package_text,
    packages_agree,
)
from silkroute.parts.footprints.triage_text import fold
from silkroute.parts.footprints.triage_units import (
    Quantity,
    parse_quantity,
    parse_range,
    same_quantity,
    tidy,
)

_FLAG_TRUE = {"yes", "true", "1", "integrated"}
_FLAG_FALSE = {"no", "false", "0", "external"}
_BOTH_INPUTS = {"input", "rail-to-rail input", "input and output", "input, output",
                "input/output", "rrio"}

# "200k" / "1M" / "153.6k" / "2.4MSPS" — DigiKey's Sampling Rate (Per Second)
# is a bare number with an SI multiplier and no unit text.
_SAMPLE_RATE_RE = re.compile(
    r"^(\d+(?:\.\d+)?)\s*([kKMG]?)\s*(?:S/s|SPS)?$", re.IGNORECASE)
# Case-exact for M (SR-2615): "1m" is not a megasample, it is unparseable.
_SI_MULT = {"": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "g": 1e9}


_MEM_ORG_RE = re.compile(r"^\s*([\d.]+)\s*([KMG]?)\s*[x×]\s*(\d+)\b", re.IGNORECASE)
_MEM_SIZE_RE = re.compile(r"^\s*([\d.]+)\s*(GB|MB|KB|G|M|K|B)\b", re.IGNORECASE)
_MEM_KB_PER = {"B": 1.0 / 1024.0, "KB": 1.0, "K": 1.0,
               "MB": 1024.0, "M": 1024.0, "GB": 1024.0 * 1024.0,
               "G": 1024.0 * 1024.0}
_MEM_ORG_KMULT = {"": 1.0, "K": 1.0, "M": 1024.0, "G": 1024.0 * 1024.0}


def parse_memory_kb(text: Any) -> Optional[Quantity]:
    """Parse a flash/RAM size into a dimensionless :class:`Quantity` in KB.

    Two DigiKey forms:
      * explicit byte size — ``"256KB"`` / ``"1MB"`` / ``"512B"`` / ``"2GB"``;
      * organization — ``"256K x 8"`` (addresses × width-bits) → ``256`` KB,
        ``"16K x 16"`` → ``32`` KB, ``"512K x 16"`` → ``1024`` KB.
    A trailing parenthetical (``"256KB (256K x 8)"``) is stripped; the explicit
    byte size wins. Returns ``None`` when neither form is present.
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return Quantity(float(text), "")
    if not isinstance(text, str):
        return None
    head = re.sub(r"\([^)]*\)", " ", text).strip()
    # Organization form first — it is the more specific match ("512K x 16"
    # would otherwise be truncated to "512K" by the byte-size regex).
    m = _MEM_ORG_RE.match(head)
    if m:
        kbits = float(m.group(1)) * _MEM_ORG_KMULT[(m.group(2) or "").upper()]
        return Quantity(kbits * float(m.group(3)) / 8.0, "")
    m = _MEM_SIZE_RE.match(head)
    if m:
        return Quantity(float(m.group(1)) * _MEM_KB_PER[m.group(2).upper()], "")
    return None


_NUM_MM = r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*"
# "4 x 4 x 2.1mm", "(15.0mm x 15.0mm x 4.3mm)", "4mm L x 4mm W x 2mm H", not in inches
_THREE_SIZES = re.compile(
    rf"(?<![\d.]){_NUM_MM}L?\s*[x\u00d7]\s*{_NUM_MM}W?\s*[x\u00d7]\s*{_NUM_MM}"
    r"(?!\s*(?:[\d.\"″]|in\b|inch))",
    re.IGNORECASE)
_ONE_SIZE = re.compile(r"""(?:[\d.]+\s*["″]\s*)?\(?(\d+(?:\.\d+)?)\s*mm\)?(?:\s*max\.?)?""",
                       re.IGNORECASE)
#: What marks a supply current as one channel's: "per amplifier", "/Ch".
SAYS_PER_CHANNEL = re.compile(
    r"\b(?:per|each)[\s-]+(?:amplifier|channel|comparator|op[\s-]?amp|amp)\b"
    r"|/\s?(?:channel|amplifier|comparator|ch|amp)\b", re.IGNORECASE)
# "(x4 Channels)", "(x4 Amplifiers)", "(x4)"
_TIMES = re.compile(r"\(\s*x\s*(\d+)\s*(?:(?:channel|amplifier|comparator|circuit)s?)?\s*\)",
                    re.IGNORECASE)
_SAYS_BOUND = re.compile(r"\(\s*(?:max|typ|min)\b\.?\s*\)", re.IGNORECASE)


def _plain(raw: str) -> str:
    """``"36mOhm Max"`` and ``"5.7A (Ta)"`` without what a distributor adds."""
    bare = SAYS_PER_CHANNEL.sub(" ", re.sub(r"\([^)]*\)", " ", raw))
    return re.sub(r"\s+(?:max|typ|min)\b\.?", " ", bare, flags=re.IGNORECASE).strip()


def _first_quantity(raw: str) -> Quantity | None:
    """The first of a value's spellings that is read: ``"0.1W, 1/10W"``."""
    return next((q for part in str(raw).split(",") if (q := parse_quantity(part.strip()))), None)


def _sides(raw: str) -> list[Quantity]:
    """The sizes of a two-sided rating, the smaller first: ``"+6V, -4V"``."""
    sizes = [q for part in str(raw).split(",") if (q := parse_quantity(part.strip()))]
    return sorted((Quantity(abs(q.value), q.unit) for q in sizes), key=lambda q: q.value)


def _height(raw: str, attribute: str) -> Quantity | None:
    """A part's height in mm: the third size of three, or the one size of a parameter
    named for the height. Under "Size / Dimension" one size is a length or a diameter."""
    if m := _THREE_SIZES.search(raw):
        return Quantity(float(m[3]), "mm")
    m = _ONE_SIZE.fullmatch(raw.strip()) if attribute.startswith("Height") else None
    return Quantity(float(m[1]), "mm") if m else None


def _marked_current(raw: str, parser: str) -> Quantity | None:
    """One figure of ``"11A (Ta), 52A (Tc)"`` or ``"3.7A (Switch)"``. A drain current
    without a mark counts as the ambient one, which it is on small parts."""
    mark = {"switch_current": "switch", "case_current": "tc", "ambient_current": "ta"}[parser]
    for part in str(raw).split(","):
        found = re.search(r"\(([^)]*)\)", part)
        if found.group(1).strip().lower() == mark if found else parser == "ambient_current":
            return parse_quantity(_plain(part))
    return None


def _parse_range(raw: str) -> tuple[Quantity, Quantity] | None:
    """``parse_range``, of a list whose other entries are the same supply split in
    two (``"2V ~ 36V, ±1V ~ 18V"``). Only split, it is twice as much from rail to rail."""
    parts = [re.sub(r"\([^)]*\)", " ", p).strip() for p in str(raw).split(",")]
    whole = [p for p in parts if not p.startswith("±")] or parts
    rng = parse_range(whole[0]) if len(whole) == 1 else None
    if rng and whole[0].startswith("±"):
        return tuple(Quantity(2 * q.value, q.unit) for q in rng)
    return rng


def _parse_ranged(raw: str, parser: str) -> Any:
    """The parsers that read an ``a ~ b`` range."""
    rng = _parse_range(raw)
    if parser == "temperature_range":
        return rng if rng and rng[0].unit == rng[1].unit == "degC" else None
    if parser == "range_low":
        return rng and rng[0]
    if rng is not None:
        return rng
    q = parse_quantity(raw)
    if parser == "quantity_or_range":
        return q
    if q is None:
        return None
    if str(raw).strip().startswith("±"):            # a split supply counts from rail to rail
        q = Quantity(2 * q.value, q.unit)
    return q, q                                     # quantity_range


def _parse_attribute(raw: str, parser: str) -> Any:
    """Apply one AttributeSpec parser to a raw ValueText. None = unparseable."""
    if parser == "quantity":
        return parse_quantity(raw)
    if parser == "memory_kb":
        return parse_memory_kb(raw)
    if parser == "quantity_max":
        q = parse_quantity(raw)
        if q is not None:
            return q
        rng = parse_range(raw)
        if rng is not None:
            lo, hi = rng
            return hi if hi.value >= lo.value else lo
        return None
    if parser == "quantity_paren":
        return parse_quantity(_plain(str(raw)))
    if parser in ("quantity_range", "quantity_or_range", "range_low", "temperature_range"):
        return _parse_ranged(raw, parser)
    if parser in ("switch_current", "ambient_current", "case_current"):
        return _marked_current(raw, parser)
    if parser == "quantity_first":
        return _first_quantity(raw)
    if parser == "smallest_size":
        return next(iter(_sides(raw)), None)
    if parser == "sample_rate":
        m = _SAMPLE_RATE_RE.match(str(raw).strip())
        if not m:
            return None
        mult = _SI_MULT.get(m.group(2))
        return None if mult is None else Quantity(float(m.group(1)) * mult, "Hz")
    if parser == "count_max":
        counts = []
        for part in str(raw).split(","):
            q = parse_quantity(part.strip())
            if q is None or q.unit != "":
                return None
            counts.append(q.value)
        return Quantity(max(counts), "") if counts else None
    if parser == "rail_to_rail":
        s = str(raw).strip().lower()
        if not s:
            return None
        return "rail-to-rail" in s or "rail to rail" in s
    if parser == "rail_to_rail_input":
        s = str(raw).strip().lower()
        said = {**dict.fromkeys(_FLAG_TRUE, True), **dict.fromkeys(_FLAG_FALSE, False)}
        # only what is known to say yes: "No Rail-to-Rail Input" has the same words
        return said.get(s, True if s in _BOTH_INPUTS else None)
    if parser == "interface":
        s = str(raw).replace("²", "2").strip()
        return s or None
    if parser == "package":
        return normalize_package(raw)
    if parser == "text":
        s = str(raw).strip()
        return s or None
    if parser == "flag":
        s = str(raw).strip().lower()
        if s in _FLAG_TRUE:
            return True
        if s in _FLAG_FALSE:
            return False
        return None
    raise ValueError(f"unknown attribute parser {parser!r}")


@dataclass(frozen=True)
class Reading:
    """One vendor's value for a field: parsed, as published, and whose it is."""

    value: Any
    raw: str
    source: str | None
    kind: str | None = None     # of an ``output_setting``: fixed | adjustable | assumed fixed
    basis: str | None = None    # how the value was counted, where the raw text needs it
    larger: Quantity | None = None      # the other side of a two-sided rating

    @property
    def qualifier(self) -> str | None:
        """What the vendor writes after ``@``: where the value was measured (#590)."""
        return self.raw.partition("@")[2].strip() or None

    def to_dict(self) -> dict:
        return {"source": self.source, "value": self.raw}


def _raw_rows(candidate: dict, attribute: str) -> list[tuple[str | None, str]]:
    """``(vendor, text)`` for one parameter: every vendor's own where a merged
    candidate says they differ (#581), else the one value, once per vendor."""
    raw = (candidate.get("parameters") or {}).get(attribute)
    conflict = next((c.get("values") for c in candidate.get("parameter_conflicts") or []
                     if isinstance(c, dict) and c.get("parameter") == attribute), None)
    if conflict:
        rows = [(v.get("source"), v.get("value")) for v in conflict]
    else:
        vendors = (candidate.get("parameter_sources") or {}).get(attribute)
        rows = [(v, raw) for v in vendors or [candidate.get("source")]]
    return [(vendor, str(v)) for vendor, v in rows if v not in (None, "", "-")]


def stated_quantities(candidate: dict, attribute: str) -> list[Quantity]:
    """Every vendor's figure for one distributor parameter that is a quantity."""
    return [q for _, raw in _raw_rows(candidate, attribute)
            if (q := parse_quantity(raw)) is not None]


def _span_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's own span. The attributes are the (min, max) halves of one
    published interval; a half that a vendor leaves out is taken from the others,
    and with no such half the field stays missing (marginal, honest)."""
    lows, highs = ([(who, raw, q) for who, raw in _raw_rows(candidate, a)
                    if (q := parse_quantity(raw)) is not None] for a in spec.attributes)
    whole = {x[0] for x in lows} & {x[0] for x in highs}
    out = []
    for lo_from, lo_raw, lo in lows:
        for hi_from, hi_raw, hi in highs:
            if lo.unit != hi.unit or (
                    lo_from != hi_from and lo_from in whole and hi_from in whole):
                continue
            who = lo_from if lo_from == hi_from else f"{lo_from} and {hi_from}"
            out.append(Reading((lo, hi), f"{lo_raw} ~ {hi_raw}", who))
    return out


def _output_setting(low: Quantity, high: Quantity | None,
                    kind: str) -> tuple[Any, str]:
    """``(value, kind)`` of a regulator's output (#582).

    An adjustable part with no maximum published gets an infinite one, which no
    check passes on. With neither a maximum nor an output type the voltage is
    taken as a fixed one, and ``kind`` says that is assumed."""
    text = kind.lower()
    adjustable = "adjust" in text or "program" in text
    if high is not None and (high.unit != low.unit
                             or (high.value == low.value and not adjustable)):
        high = None
    if "fixed" in text and not adjustable:
        return low, "fixed"
    if high is not None:                       # sorted: a negative rail's max is lower
        lo, hi = sorted((low, high), key=lambda q: q.value)
        return (lo, hi), "adjustable"
    if adjustable:
        return (low, Quantity(math.inf, low.unit)), "adjustable"
    return low, "assumed fixed"


def _output_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's output setting. A vendor that leaves out the maximum or the
    output type is read with what the others say of it, and they are named."""
    names = tuple(a for a in spec.attributes if a not in (_OUTPUT_MAX, _OUTPUT_TYPE))
    out = []
    for low in _attribute_readings(AttributeSpec(spec.field, names, "quantity_or_range"),
                                   candidate):
        if isinstance(low.value, tuple):                # "0.6V ~ 5.5V" in one parameter
            out.append(replace(low, kind="adjustable"))
            continue
        highs, kinds = (
            [x for x in rows if x[0] == low.source] or rows or [(low.source, "")]
            for rows in (_raw_rows(candidate, a) for a in (_OUTPUT_MAX, _OUTPUT_TYPE)))
        for high_from, high in highs:
            for kind_from, kind in kinds:
                value, how = _output_setting(low.value, parse_quantity(high), kind)
                said = [(low.source, low.raw), (kind_from, kind)]
                if isinstance(value, tuple) and high:       # else the maximum is not used
                    said.insert(1, (high_from, f"~ {high}"))
                out.append(Reading(
                    value, " ".join(text for _, text in said if text),
                    " and ".join(dict.fromkeys(str(who) for who, _ in said if who)) or None,
                    how))
    return out


def _supply_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's supply current for the whole package, or for one channel (#591).

    ``"60µA (x4 Channels)"`` and ``"60µA (per channel)"`` are a channel's: a quad draws
    240 µA. A figure without such a mark is taken as the package's, and the basis says
    that nobody says so. One with a remark that is not understood is left out. Where
    vendors differ on the number of channels the one that gives the larger current counts."""
    out = []
    counts = channel_counts(candidate)
    for x in _attribute_readings(replace(spec, parser="quantity_paren"), candidate):
        times = _TIMES.search(x.raw)
        marked = bool(times or SAYS_PER_CHANNEL.search(x.raw))
        total = spec.parser == "supply_total"
        n = int(times[1]) if times else counted_for(counts, total=total)
        if not n and total == marked:
            continue                    # the number of channels decides, and is not known
        if not marked and "(" in _SAYS_BOUND.sub("", x.raw):
            continue
        scale = (n if total else 1) if marked else (1 if total else 1 / n)
        basis = (f"{n} channels at {_plain(x.raw)} each" if marked and (n or 0) > 1 else
                 "taken as the whole package's, which the listing does not say"
                 if not marked and n != 1 else None)
        out.append(replace(x, value=Quantity(tidy(x.value.value * scale), x.value.unit),
                           basis=basis))
    return out


def channel_counts(candidate: dict) -> list[int]:
    """How many amplifiers, comparators, regulators or FETs the package holds, one number
    for each different answer of a vendor, sorted."""
    for key in ("Number of Circuits", "Number of Elements", "Number of Outputs",
                "Number of Regulators"):
        read = [_parse_attribute(raw, "count_max") for _, raw in _raw_rows(candidate, key)]
        if counts := {int(n.value) for n in read if n is not None and n.value >= 1}:
            return sorted(counts)
    return sorted({n for _, raw in _raw_rows(candidate, "FET Type")
                   if (n := _fet_count(raw)) is not None})


_FETS = re.compile(r"(?<![A-Z])(\d+)?\s*([NP])\b", re.IGNORECASE)


def _fet_count(raw: str) -> int | None:
    """``"2 N-Channel (Dual)"`` holds two, ``"N and P-Channel"`` and ``"N-Channel, P-Channel"``
    too, and a ``"Half Bridge"`` at least that."""
    kinds = _FETS.findall(raw.split("(")[0])
    if not kinds:
        return None
    named = sum(int(n or 1) for n, _ in kinds)
    return max(named, 2) if re.search(r"dual|half[- ]bridge", raw, re.IGNORECASE) else named


def counted_for(counts: list[int], *, total: bool) -> int | None:
    """Of several channel counts the one that gives the larger current: the most channels
    for the whole package's, the fewest for one channel's share of it."""
    return (max if total else min)(counts, default=None)


def _attribute_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's value: its first attribute, in the spec's order, that parses."""
    out: list[Reading] = []
    for attr in spec.attributes:
        heard = {x.source for x in out}
        for vendor, raw in _raw_rows(candidate, attr):
            # "Vgs(th) (Max) @ Id" with "1V @ 250µA (Min)": the other end
            other = "(Max)" in attr and "(min)" in raw.lower()
            parsed = (None if vendor in heard or other else
                      _height(raw, attr) if spec.parser == "height" else
                      _parse_attribute(raw, spec.parser))
            if parsed is not None:
                if spec.field in MAGNITUDE_FIELDS and isinstance(parsed, Quantity):
                    parsed = Quantity(abs(parsed.value), parsed.unit)
                sides = _sides(raw) if spec.parser == "smallest_size" else []
                two = len(sides) > 1 and not same_quantity(sides[0], sides[-1])
                out.append(Reading(
                    parsed, raw, vendor, larger=sides[-1] if two else None,
                    basis=f"the smaller side of {raw}" if two else None))
    return out


def _package_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's package, with a body size that only its second package
    parameter gives (#583)."""
    out = []
    for first in _attribute_readings(spec, candidate):
        texts = [raw for attr in spec.attributes for vendor, raw in _raw_rows(candidate, attr)
                 if vendor == first.source and raw != first.raw]
        out.append(Reading(first.value, package_text([first.raw, *texts]), first.source))
    return out


def _same_reading(field: str, a: Reading, b: Reading) -> bool:
    """The same value, at the same conditions where both vendors give them."""
    if a.qualifier and b.qualifier and (
            read_qualifier(a.qualifier) != read_qualifier(b.qualifier)):
        return False
    if field == "package":
        return packages_agree(a.raw, b.raw)
    if all(isinstance(x.value, (Quantity, tuple)) for x in (a, b)):
        return same_quantity(a.value, b.value)
    return fold(str(a.value)) == fold(str(b.value))


def _distinct(field: str, readings: list[Reading]) -> list[Reading]:
    """One reading per different value. A package name whose size is unknown (or
    assumed) is another vendor's spelling, not a disagreement, when a vendor
    gives a size; but one that contradicts every size given is kept."""
    if field == "package":
        tier = {"string": 0, "table": 0, "typical": 1, "unknown": 2}
        ranked = [(tier[package_size(x.raw).source], x) for x in readings]
        best = min((t for t, _ in ranked), default=0)
        sized = [x for t, x in ranked if t == best]
        readings = [x for t, x in ranked if t == best or (
            best == 0 and contradicts_name(x.raw)
            and not any(packages_agree(x.raw, y.raw) for y in sized))]
    out: list[Reading] = []
    # of two equal values, the one that says where it was measured
    for x in sorted(readings, key=lambda x: x.qualifier is None):
        if not any(_same_reading(field, x, y) for y in out):
            out.append(x)
    return sorted(out, key=readings.index)


def field_readings(part_class: str, candidate: dict) -> dict[str, list[Reading]]:
    """``{field: readings}``: the different values the candidate's vendors give
    for each class field. One reading unless vendors disagree; the best-ranked
    vendor's comes first. Absent and unparseable values are left out."""
    out: dict[str, list[Reading]] = {}
    specs = CLASS_ATTRIBUTE_MAPS[part_class]["fields"]
    for spec in specs:
        read = {"span_pair": _span_readings, "package": _package_readings,
                "output_setting": _output_readings, "supply_total": _supply_readings,
                "supply_per_channel": _supply_readings,
                }.get(spec.parser, _attribute_readings)
        found = _distinct(spec.field, read(spec, candidate))
        if found:
            out[spec.field] = found
    # a part said to be fixed goes no higher than its one voltage
    fixed = [x for x in out.get("output_voltage", []) if x.kind == "fixed"]
    if fixed and "output_voltage_max" not in out and any(
            spec.field == "output_voltage_max" for spec in specs):
        out["output_voltage_max"] = fixed
    return out


def _breadth(x: Reading) -> tuple:
    return ((0, x.value[1].value - x.value[0].value) if isinstance(x.value, tuple)
            else (1, 0.0))


def least_favourable(field: str, readings: list[Reading], op: str | None = None,
                     target: float | None = None,
                     level: Callable[[Any], Any] = lambda v: v) -> Reading:
    """The reading to judge a part on when its vendors disagree: the one furthest
    from what ``op`` (or, without one, the field's better direction) wants.

    ``level`` turns a value into the one it is compared by: an adjustable part's
    span into what it would be set to. Of readings that are level the narrowest
    span is taken, before a single value, whichever vendor ranks first."""
    if len(readings) == 1:
        return readings[0]
    readings = sorted(readings, key=_breadth)
    if field == "package":
        return max(readings, key=lambda x: package_size(x.raw).area or (
            math.inf if contradicts_name(x.raw) else 0.0))
    bad = None
    if all(isinstance(level(x.value), Quantity) for x in readings):
        if target is not None:
            bad = lambda v: tidy(abs(v - target))  # noqa: E731
        elif op is None and better_direction(field):
            bad = partial(badness, field)
        else:
            bad = {">=": lambda v: -v, "<=": lambda v: v}.get(op)
    return (readings[0] if bad is None
            else max(readings, key=lambda x: bad(level(x.value).value)))


def as_fields(chosen: dict[str, Reading]) -> dict:
    """``{field: value}``, with ``package_raw`` keeping the raw string so a size
    like ``"(3x2)"`` stays available for area ordering, and ``output_kind`` saying
    whether a regulator is fixed or adjustable."""
    out: dict[str, Any] = {}
    for field, x in chosen.items():
        out[field] = x.value
        if field == "package":
            out["package_raw"] = x.raw
        elif field == "output_voltage":
            out["output_kind"] = x.kind
    return out


def extract_fields(part_class: str, candidate: dict) -> dict:
    """Map a candidate's distributor parametrics to canonical fields.

    ``candidate`` is a PartListing-shaped dict (``parameters`` is the
    ``ParameterText → ValueText`` map). Fields that are absent or unparseable
    are simply omitted — the engine treats a missing field as *marginal*,
    never as a pass. Where a merged candidate's vendors disagree the least
    favourable value is used (:func:`least_favourable`, #581).
    """
    return as_fields({f: least_favourable(f, found) for f, found in
                      field_readings(part_class, candidate).items()})
