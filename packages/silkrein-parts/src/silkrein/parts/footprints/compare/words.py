"""#597 — values, field names and conditions as a reader of the comparison sees them."""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from functools import cache
from typing import Any

from silkrein.parts.extraction.electrical_characteristics import QUANTITIES
from silkrein.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_directions import COMPUTED_FIELDS, SIZE_FIELDS
from silkrein.parts.footprints.triage_units import Quantity, _resolve_unit, tidy

UNKNOWN = "unknown"
NOT_PUBLISHED = "not published"

_PREFIXES = {-15: "f", -12: "p", -9: "n", -6: "µ", -3: "m", 0: "", 3: "k", 6: "M", 9: "G"}
_SCALED = {"V": "V", "A": "A", "ohm": "Ω", "F": "F", "H": "H", "s": "s", "Hz": "Hz", "W": "W",
           "C": "C", "bps": "bit/s", "Vpp": "Vpp", "V/sqrtHz": "V/√Hz",
           "A/sqrtHz": "A/√Hz", "V/degC": "V/°C"}
_PLAIN = {"degC": "°C", "degC/W": "°C/W", "ppm/degC": "ppm/°C", "V/us": "V/µs", "deg": "°"}
_KELVIN = frozenset({"junction_margin"})        # a difference of temperatures

_LABELS = {
    "gain_bandwidth_hz": "Gain-bandwidth product", "slew_rate_v_per_us": "Slew rate",
    "input_noise_density_nv_sqrthz": "Input noise density", "cmrr_db": "CMRR",
    "psrr_db": "PSRR", "efficiency_pct": "Efficiency", "supply_voltage_v": "Supply voltage",
    "theta_ja": "Junction to ambient, θJA (JEDEC board)", "sample_rate_hz": "Sample rate",
    "speed_hz": "Clock speed", "flash_kb": "Flash", "ram_kb": "RAM", "gpio": "GPIO",
    "tx_power_dbm": "Transmit power", "rx_sensitivity_dbm": "Receive sensitivity",
    "data_rate_bps": "Data rate", "frequency_hz": "Frequency", "bits": "Resolution, bits",
    "input_headroom_low": "Input headroom to the low rail",
    "input_headroom_high": "Input headroom to the high rail",
    "rds_on": "On-resistance, RDS(on)", "high_side_rds_on": "High-side RDS(on)",
    "low_side_rds_on": "Low-side RDS(on)", "dc_resistance": "DC resistance",
    "fet_integrated": "FETs integrated", "gnss": "GNSS", "wifi_standard": "Wi-Fi standard",
    "rail_to_rail_input": "Rail-to-rail input", "rail_to_rail_output": "Rail-to-rail output",
    "power_loss": "Loss in the part", "junction_margin": "Margin to the junction limit",
    "number_of_channels": "Channels", "price": "Unit price", "stock": "Stock", "moq":
    "Minimum order", "lifecycle": "Lifecycle", "package": "Package", "iout": "Load current",
    "vin": "Input voltage", "vs": "Supply voltage", "vout": "Output voltage",
    "vgs": "Gate voltage", "vcm": "Common-mode voltage", "freq": "Frequency",
    "min_stable_gain": "Smallest stable gain, V/V", "open_loop_gain_db": "Open-loop gain",
    "temperature": "Temperature", "height_mm": "Height", "area_mm2": "Outline area"}
#: What may not be right is not hidden in a colour: each has a word.
STATUS = {"meets": "meets", "marginal": "not shown", "fails": "fails"}


def label(field: str) -> str:
    return _LABELS.get(field) or field.replace("_", " ").capitalize()


def digits(v: float, n: int = 4, toward: str | None = None) -> str:
    """``v`` with ``n`` digits; ``toward`` "higher" or "lower" is where the rest goes, so
    that a limit that is said to be enough is."""
    if toward is None or v == 0 or not math.isfinite(v):
        return f"{v:.{n}g}"
    exact = Decimal(repr(float(v)))
    kept = exact.quantize(Decimal(1).scaleb(exact.adjusted() - n + 1),
                          ROUND_CEILING if toward == "higher" else ROUND_FLOOR)
    return f"{float(kept):.{n}g}"


def number(v: float, unit: str, toward: str | None = None) -> str:
    """``0.0002, "A"`` as ``200 µA``."""
    if unit in _SCALED:
        if v == 0 or not math.isfinite(v):
            return f"{v:g} {_SCALED[unit]}"
        power = 3 * math.floor(math.log10(abs(float(f"{v:.4g}"))) / 3)
        power = min(max(power, -15), 9)
        scaled = tidy(v / 10.0 ** power)
        return f"{digits(scaled, 4, toward)} {_PREFIXES[power]}{_SCALED[unit]}"
    if unit not in _PLAIN and unit not in ("", "K", "KB") and (base := _resolve_unit(unit)) \
            and base[0] != unit and base[0] in _SCALED:
        # "nV/sqrtHz", a plot's own unit
        return number(tidy(v * base[1]), base[0], toward)
    return f"{digits(v, 6, toward)} {_PLAIN.get(unit, unit)}".rstrip()


def show(v: Any, field: str = "", toward: str | None = None) -> str:
    """A parsed value in words."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, tuple) and len(v) == 2:
        return f"{show(v[0], field)} to {show(v[1], field)}"
    if isinstance(v, Quantity):
        unit = "K" if field in _KELVIN else "KB" if field.endswith("_kb") else v.unit
        return number(v.value, unit, toward)
    return str(v)


_RAW = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?) (V|A|ohm|F|H|s|Hz|W|C|Vpp|V/sqrtHz"
                  r"|A/sqrtHz|V/°C|bps)(?![\w/])")


def tidy_numbers(text: str) -> str:
    """Triage writes values in base units: ``5e-05 A``, ``10000000.0 Hz``. Only those a
    prefix makes shorter are rewritten."""
    def one(m: re.Match) -> str:
        v = float(m[1])
        return m[0] if v == 0 or 0.1 <= abs(v) < 1000 else number(v, m[2])
    return _RAW.sub(one, text)


def sentence(text: str) -> str:
    text = in_words(tidy_numbers(text.strip()))
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")


def clauses(text: str) -> list[str]:
    """The parts of a triage note, which are joined with ``; ``. One inside brackets is no
    end of a part."""
    out, depth, start = [], 0, 0
    for i, c in enumerate(text):
        depth += (c == "(") - (c == ")")
        if depth <= 0 and text.startswith("; ", i):
            out.append(text[start:i])
            start = i + 2
    return [t.strip() for t in (*out, text[start:]) if t.strip()]


def asked(required: str, field: str = "") -> str:
    """A check's requirement without the words its field's name already says."""
    text = re.sub(r" (?:in stock|unit price|minimum order)$|^lifecycle ", "", required)
    text = text.replace(">=", "≥").replace("<=", "≤").replace("_", " ")
    if "temperature" in field:
        text = re.sub(r"(?<=\d) (?:deg)?C\b", " °C", text)
    return text.replace("nV/sqrtHz", "nV/√Hz")


@cache
def _field_names() -> re.Pattern:
    names = {*QUANTITIES, *COMPUTED_FIELDS, *SIZE_FIELDS, *_LABELS, "transition_time",
             "switching_frequency",
             *(s.field for m in CLASS_ATTRIBUTE_MAPS.values() for s in m["fields"])}
    long_first = sorted((n for n in names if "_" in n), key=len, reverse=True)
    return re.compile(rf"\b(?:{'|'.join(long_first)})\b")


def in_words(text: str) -> str:
    """A triage sentence with its field names as the page calls them."""
    return _field_names().sub(lambda m: low(m[0]), text)


def low(field: str) -> str:
    """A field's name inside a sentence; an abbreviation keeps its capitals."""
    name = label(field)
    return name if name[1:2].isupper() else name[:1].lower() + name[1:]


#: A number as a person writes it, with a comma in either of its two meanings.
FIGURE = re.compile(r"(?<![\d.])\.\d+|\d+(?:[.,]\d+)*")
_DATE = re.compile(r"\d{4}-\d\d-\d\d(?:T[\d:.]*(?:[+-]\d\d:\d\d)?)?")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    """The numbers of a text. ``1,234`` is read both ways, ``0,31`` as 0.31."""
    out = set()
    for n in FIGURE.findall(text):
        forms = {n.replace(",", ".")}
        if _THOUSANDS.fullmatch(n):
            forms.add(n.replace(",", ""))
        # one with two points is a date or a section, and stays as it is written
        out |= {f if f.count(".") > 1 else f"{float(f):.12g}" for f in forms}
    return out


def new_figures(text: str, comparison: dict, mine: Iterable[str] = ()) -> list[str]:
    """The figures of a text of the caller's that a saved comparison does not have, apart
    from those in his own names ``mine``. Its title is his text too, and vouches for none; a
    date vouches for that date, not for its day as a price."""
    whole = json.dumps({**comparison, "title": ""}, ensure_ascii=False)
    saved = numbers_in(_DATE.sub(" ", whole))
    dates = {d[:10] for d in _DATE.findall(whole)}
    for known in sorted({*mine, *dates}, key=len, reverse=True):
        text = re.sub(re.escape(known), " ", text, flags=re.IGNORECASE)
    return list(dict.fromkeys(n for n in FIGURE.findall(text) if not numbers_in(n) & saved))


def listed(names: list[str], word: str = "and") -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {word} {names[-1]}" \
        if names else ""


__all__ = ["FIGURE", "NOT_PUBLISHED", "STATUS", "UNKNOWN", "asked", "clauses", "digits", "label",
           "listed", "low", "new_figures", "number", "numbers_in", "sentence", "show",
           "tidy_numbers"]
