"""3. Per-class attribute maps (data, not code per class) and distributor-field extraction.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from silkroute.parts.footprints.triage_packages import (
    normalize_package,
)
from silkroute.parts.footprints.triage_units import (
    Quantity,
    parse_quantity,
    parse_range,
)

# =============================================================================
# 3. Per-class attribute maps — data, not code per class
# =============================================================================

@dataclass(frozen=True)
class AttributeSpec:
    """canonical field ← DigiKey ``ParameterText`` names (checked in order).

    ``parser``: ``quantity`` (single value, drops an ``@`` qualifier) |
    ``quantity_max`` (single value, or the max of an ``a ~ b`` range) |
    ``quantity_paren`` (strips a trailing parenthetical first — DigiKey
    annotates e.g. ``"17µA (x2 Channels)"``) |
    ``quantity_range`` (an ``a ~ b`` range → ``(lo, hi)`` Quantity interval;
    a single value degrades to a zero-width interval) |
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


CLASS_ATTRIBUTE_MAPS: dict[str, dict] = {
    "ldo": {
        "display": "LDO linear regulator",
        "search_keywords": "LDO linear voltage regulator",
        "fields": (
            AttributeSpec("output_voltage",
                          ("Voltage - Output (Min/Fixed)", "Voltage - Output"),
                          "quantity"),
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
                          ("Voltage - Output (Min/Fixed)",), "quantity"),
            AttributeSpec("output_voltage_max", ("Voltage - Output (Max)",),
                          "quantity"),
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


def extract_fields(part_class: str, candidate: dict) -> dict:
    """Map a candidate's distributor parametrics to canonical fields.

    ``candidate`` is a PartListing-shaped dict (``parameters`` is the
    ``ParameterText → ValueText`` map). Fields that are absent or unparseable
    are simply omitted — the engine treats a missing field as *marginal*,
    never as a pass. ``package_raw`` keeps the raw string so dims like
    ``"(3x2)"`` stay available for area ordering.
    """
    cmap = CLASS_ATTRIBUTE_MAPS[part_class]
    params = candidate.get("parameters") or {}
    out: dict[str, Any] = {}
    for spec in cmap["fields"]:
        if spec.parser == "span_pair":
            # attributes are the (min, max) halves of one published interval;
            # both must parse or the field stays missing (marginal, honest).
            lo_raw, hi_raw = (params.get(a) for a in spec.attributes)
            if lo_raw in (None, "", "-") or hi_raw in (None, "", "-"):
                continue
            lo = parse_quantity(str(lo_raw))
            hi = parse_quantity(str(hi_raw))
            if lo is None or hi is None or lo.unit != hi.unit:
                continue
            out[spec.field] = (lo, hi)
            continue
        for attr in spec.attributes:
            raw = params.get(attr)
            if raw in (None, "", "-"):
                continue
            parsed = _parse_attribute(str(raw), spec.parser)
            if parsed is None:
                continue
            out[spec.field] = parsed
            if spec.field == "package":
                out["package_raw"] = str(raw)
            break
    return out
