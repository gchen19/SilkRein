"""3. Per-class attribute maps (data, not code per class) and distributor-field extraction.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

from silkroute.parts.footprints.triage_conditions import read_qualifier
from silkroute.parts.footprints.triage_directions import better_direction
from silkroute.parts.footprints.triage_packages import (
    contradicts_name,
    normalize_package,
    package_size,
    package_text,
    packages_agree,
)
from silkroute.parts.footprints.triage_units import (
    Quantity,
    parse_quantity,
    parse_range,
    same_quantity,
    tidy,
)

# =============================================================================
# 3. Per-class attribute maps — data, not code per class
# =============================================================================

@dataclass(frozen=True)
class AttributeSpec:
    """canonical field ← DigiKey ``ParameterText`` names (checked in order).

    ``parser``: ``quantity`` (single value; an ``@`` qualifier is
    :attr:`Reading.qualifier`) |
    ``quantity_max`` (single value, or the max of an ``a ~ b`` range) |
    ``quantity_paren`` (strips a trailing parenthetical first — DigiKey
    annotates e.g. ``"17µA (x2 Channels)"``) |
    ``quantity_range`` (an ``a ~ b`` range → ``(lo, hi)`` Quantity interval;
    a single value degrades to a zero-width interval) |
    ``output_setting`` (what a regulator can produce, from its Min/Fixed and Max
    voltages and its Output Type: one value when fixed, a ``(lo, hi)`` interval
    when adjustable, #582) |
    ``span_pair`` (exactly two attribute names = the Min/Max halves of an
    interval published as separate parameters) |
    ``sample_rate`` (bare SI count-per-second — ``"200k"``/``"1M"`` → Hz) |
    ``count_max`` (max of a comma list — ``"4, 8"`` inputs → 8) |
    ``rail_to_rail`` (Output Type text → does it say rail-to-rail?) |
    ``interface`` (text with ``²`` normalized so ``I²C`` == ``I2C``) |
    ``memory_kb`` (flash/RAM size → dimensionless Quantity in KB; handles both
    ``"256KB"`` / ``"1MB"`` and DigiKey's organization form ``"256K x 8"``) |
    ``package`` | ``text`` | ``flag`` (Yes/No → bool).
    """

    field: str
    attributes: tuple[str, ...]
    parser: str


# A regulator's Min/Fixed voltage is the output of a fixed part and the reference
# of an adjustable one; these two parameters tell which.
_OUTPUT_MAX = "Voltage - Output (Max)"
_OUTPUT_TYPE = "Output Type"

CLASS_ATTRIBUTE_MAPS: dict[str, dict] = {
    "ldo": {
        "display": "LDO linear regulator",
        "search_keywords": "LDO linear voltage regulator",
        "fields": (
            AttributeSpec("output_voltage",
                          ("Voltage - Output (Min/Fixed)", "Voltage - Output",
                           _OUTPUT_MAX, _OUTPUT_TYPE),
                          "output_setting"),
            AttributeSpec("dropout_voltage", ("Voltage Dropout (Max)",),
                          "quantity"),
            AttributeSpec("output_current", ("Current - Output",), "quantity"),
            AttributeSpec("input_voltage_max", ("Voltage - Input (Max)",),
                          "quantity"),
            AttributeSpec("quiescent_current", ("Current - Quiescent (Iq)",),
                          "quantity"),
            AttributeSpec("output_type", ("Output Type",), "text"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    "buck": {
        "display": "buck (step-down) switching regulator",
        "search_keywords": "buck switching regulator step-down",
        "fields": (
            AttributeSpec("input_voltage_min", ("Voltage - Input (Min)",),
                          "quantity"),
            AttributeSpec("input_voltage_max", ("Voltage - Input (Max)",),
                          "quantity"),
            AttributeSpec("output_voltage",
                          ("Voltage - Output (Min/Fixed)", _OUTPUT_MAX,
                           _OUTPUT_TYPE),
                          "output_setting"),
            AttributeSpec("output_voltage_max", (_OUTPUT_MAX,), "quantity"),
            AttributeSpec("output_current", ("Current - Output",), "quantity"),
            AttributeSpec("switching_frequency", ("Frequency - Switching",),
                          "quantity_max"),
            AttributeSpec("fet_integrated", ("FET - Integrated",), "flag"),
            AttributeSpec("synchronous", ("Synchronous Rectifier",), "flag"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    "mlcc": {
        "display": "multilayer ceramic capacitor",
        "search_keywords": "ceramic capacitor",
        "fields": (
            AttributeSpec("capacitance", ("Capacitance",), "quantity"),
            AttributeSpec("voltage_rating", ("Voltage - Rated",), "quantity"),
            AttributeSpec("tolerance", ("Tolerance",), "quantity"),
            AttributeSpec("dielectric", ("Temperature Coefficient",), "text"),
            AttributeSpec("package",
                          ("Package / Case", "Supplier Device Package"),
                          "package"),
        ),
    },
    "resistor": {
        "display": "fixed resistor",
        "search_keywords": "chip resistor",
        "fields": (
            AttributeSpec("resistance", ("Resistance",), "quantity"),
            AttributeSpec("tolerance", ("Tolerance",), "quantity"),
            AttributeSpec("power_rating", ("Power (Watts)",), "quantity"),
            AttributeSpec("temp_coefficient", ("Temperature Coefficient",),
                          "text"),
            AttributeSpec("package",
                          ("Package / Case", "Supplier Device Package"),
                          "package"),
        ),
    },
    # Attribute names below were captured from live DigiKey Product Search V4
    # keyword payloads on 2026-07-11 (fixtures: tests/data/triage/
    # opamp_digikey_search.json + adc_digikey_search.json) — they are the real
    # ``ParameterText`` strings, not guesses, except where marked UNVERIFIED.
    # Canonical field names match what authoring.design_architect emits in
    # its SR-89 requirement handoff (gain_bandwidth_hz / slew_rate_v_per_us /
    # input_noise_density_nv_sqrthz / supply_voltage_v / rail_to_rail_output)
    # so the architect→triage path connects without translation.
    "opamp": {
        "display": "operational amplifier",
        "search_keywords": "rail-to-rail op amp operational amplifier",
        "fields": (
            AttributeSpec("gain_bandwidth_hz", ("Gain Bandwidth Product",),
                          "quantity"),
            AttributeSpec("slew_rate_v_per_us", ("Slew Rate",), "quantity"),
            # UNVERIFIED attribute name: DigiKey's op-amp keyword payloads
            # carried no noise-density parameter at capture time (checked on
            # general-purpose AND zero-drift precision parts). Kept so the
            # architect's noise constraint lands *marginal* ("missing this
            # field") — loud, never a silent pass — and starts extracting the
            # moment DigiKey ships the parameter under this name.
            AttributeSpec("input_noise_density_nv_sqrthz", ("Noise Density",),
                          "quantity"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply Span (Min)",
                           "Voltage - Supply Span (Max)"),
                          "span_pair"),
            AttributeSpec("rail_to_rail_output", ("Output Type",),
                          "rail_to_rail"),
            AttributeSpec("output_type", ("Output Type",), "text"),
            AttributeSpec("quiescent_current", ("Current - Supply",),
                          "quantity_paren"),
            AttributeSpec("number_of_channels", ("Number of Circuits",),
                          "count_max"),
            AttributeSpec("input_offset_voltage", ("Voltage - Input Offset",),
                          "quantity"),
            AttributeSpec("input_bias_current", ("Current - Input Bias",),
                          "quantity"),
            AttributeSpec("output_current", ("Current - Output / Channel",),
                          "quantity"),
            AttributeSpec("amplifier_type", ("Amplifier Type",), "text"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    "adc": {
        "display": "analog-to-digital converter",
        "search_keywords": "analog to digital converter ADC",
        "fields": (
            AttributeSpec("bits", ("Number of Bits",), "quantity"),
            AttributeSpec("sample_rate_hz", ("Sampling Rate (Per Second)",),
                          "sample_rate"),
            # "Number of Inputs" is a comma list when differential and
            # single-ended counts differ ("4, 8") — count_max reports the
            # single-ended (larger) count.
            AttributeSpec("number_of_channels", ("Number of Inputs",),
                          "count_max"),
            AttributeSpec("interface", ("Data Interface", "Interface"),
                          "interface"),
            AttributeSpec("architecture", ("Architecture",), "text"),
            AttributeSpec("input_type", ("Input Type",), "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply, Analog", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    # ---- digital / wireless silicon (SR-331) -------------------------------
    # DigiKey ``ParameterText`` names for the "Embedded - Microcontrollers",
    # "RF" (transceiver/SoC), and RF/Cellular "Module" categories. These are
    # the well-known, long-stable names (Core Processor / Speed / Program
    # Memory Size / RAM Size / Connectivity / Frequency / Data Rate / Power -
    # Output / Sensitivity …) but were NOT re-captured from a live payload for
    # this slice — treat as UNVERIFIED like the op-amp noise-density field: a
    # name that doesn't match lands the constraint *marginal* ("candidate is
    # missing this field"), loud and never a silent pass, and starts extracting
    # the moment the real name is confirmed. Memory sizes use the ``memory_kb``
    # parser (dimensionless KB); RF power/sensitivity are dBm and data rate is
    # bps (units added to _UNIT_ALIASES).
    "mcu": {
        "display": "microcontroller",
        "search_keywords": "microcontroller MCU",
        "fields": (
            AttributeSpec("core", ("Core Processor",), "text"),
            AttributeSpec("core_size", ("Core Size",), "text"),
            AttributeSpec("speed_hz", ("Speed",), "quantity"),
            AttributeSpec("flash_kb", ("Program Memory Size",), "memory_kb"),
            AttributeSpec("ram_kb", ("RAM Size",), "memory_kb"),
            AttributeSpec("gpio", ("Number of I/O",), "quantity"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply (Vcc/Vdd)", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("connectivity", ("Connectivity",), "interface"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    "wireless_soc": {
        "display": "wireless SoC (BLE / Thread / Zigbee / 802.15.4)",
        "search_keywords": "wireless SoC Bluetooth BLE 802.15.4 Thread Zigbee",
        "fields": (
            AttributeSpec("core", ("Core Processor",), "text"),
            AttributeSpec("speed_hz", ("Speed",), "quantity"),
            AttributeSpec("flash_kb", ("Program Memory Size",), "memory_kb"),
            AttributeSpec("ram_kb", ("RAM Size",), "memory_kb"),
            AttributeSpec("protocol",
                          ("Protocol", "Modulation or Protocol",
                           "RF Family/Standard"),
                          "interface"),
            AttributeSpec("frequency_hz", ("Frequency",), "quantity_max"),
            AttributeSpec("tx_power_dbm", ("Power - Output",), "quantity"),
            AttributeSpec("rx_sensitivity_dbm", ("Sensitivity",), "quantity"),
            AttributeSpec("data_rate_bps", ("Data Rate",), "quantity_max"),
            AttributeSpec("connectivity", ("Connectivity",), "interface"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply (Vcc/Vdd)", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    "wifi_module": {
        "display": "Wi-Fi module",
        "search_keywords": "WiFi module 802.11 transceiver",
        "fields": (
            AttributeSpec("wifi_standard", ("Protocol", "Standard"),
                          "interface"),
            AttributeSpec("frequency_hz", ("Frequency",), "quantity_max"),
            AttributeSpec("data_rate_bps", ("Data Rate",), "quantity_max"),
            AttributeSpec("host_interface", ("Interface", "Serial Interfaces"),
                          "interface"),
            AttributeSpec("antenna", ("Antenna Connector", "Antenna Type"),
                          "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply", "Voltage - Supply (Vcc/Vdd)"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Package", "Package / Case",
                           "Supplier Device Package"),
                          "package"),
        ),
    },
    "cellular_module": {
        "display": "cellular module (LTE-M / NB-IoT / Cat-1)",
        "search_keywords": "cellular module LTE NB-IoT Cat-M1 modem",
        "fields": (
            AttributeSpec("protocol", ("Protocol", "Cellular Standard"),
                          "interface"),
            AttributeSpec("data_rate_bps", ("Data Rate (Max)", "Data Rate"),
                          "quantity_max"),
            AttributeSpec("host_interface", ("Interface", "Serial Interfaces"),
                          "interface"),
            AttributeSpec("gnss", ("Feature", "GNSS"), "text"),
            AttributeSpec("antenna", ("Antenna Connector",), "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply", "Voltage - Supply (Vcc/Vdd)"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Package", "Package / Case"), "package"),
        ),
    },
}

_FLAG_TRUE = {"yes", "true", "1", "integrated"}
_FLAG_FALSE = {"no", "false", "0", "external"}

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
        # "17µA (x2 Channels)" → parse the 17µA; the parenthetical is a
        # DigiKey annotation, not part of the value.
        return parse_quantity(re.sub(r"\([^)]*\)", " ", str(raw)).strip())
    if parser == "quantity_range":
        rng = parse_range(raw)
        if rng is not None:
            return rng
        q = parse_quantity(raw)
        return (q, q) if q is not None else None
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
    for low in _attribute_readings(AttributeSpec(spec.field, names, "quantity"), candidate):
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


def _attribute_readings(spec: AttributeSpec, candidate: dict) -> list[Reading]:
    """Each vendor's value: its first attribute, in the spec's order, that parses."""
    out: list[Reading] = []
    for attr in spec.attributes:
        heard = {x.source for x in out}
        for vendor, raw in _raw_rows(candidate, attr):
            parsed = None if vendor in heard else _parse_attribute(raw, spec.parser)
            if parsed is not None:
                out.append(Reading(parsed, raw, vendor))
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
    return str(a.value).casefold() == str(b.value).casefold()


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
                "output_setting": _output_readings}.get(spec.parser, _attribute_readings)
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
    want = op or {"higher": ">=", "lower": "<="}.get(better_direction(field) or "")
    badness = (None if not all(isinstance(level(x.value), Quantity) for x in readings)
               else (lambda v: tidy(abs(v - target))) if target is not None
               else {">=": lambda v: -v, "<=": lambda v: v}.get(want))
    return (readings[0] if badness is None
            else max(readings, key=lambda x: badness(level(x.value).value)))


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
