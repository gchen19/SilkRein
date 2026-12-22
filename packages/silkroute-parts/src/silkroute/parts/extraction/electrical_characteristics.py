"""#462 — a part's electrical-characteristics table, as a cached file.

``triage_parts`` ranks on what a distributor publishes, and a distributor
does not publish an op-amp's input noise density or a regulator's PSRR, and
publishes a typical value where a design needs a guaranteed one. This module
is the file format that carries the datasheet's own table to triage: one row
per parameter with its test conditions and min / typ / max, written once per
MPN by :mod:`.electrical_characteristics_extractor` (one billed model call)
and readable and correctable by hand afterwards.

The file, ``kicad_mcp.electrical_characteristics/1``::

    {"format": "kicad_mcp.electrical_characteristics/1",
     "mpn": "OPA1234",                    # the cache key
     "aliases": ["OPA1234IDR"],           # other names it answers to
     "origin": "datasheet extraction (LLM)", "reviewed": false,
     "detail": "...", "notes": ["..."],
     "parameters": [
       {"quantity": "gain_bandwidth_hz",  # a QUANTITIES key, or null
        "parameter": "Gain-bandwidth product", "symbol": "GBW",
        "min": null, "typ": 10, "max": null, "unit": "MHz",
        "conditions": "VS = 5 V, RL = 10 kOhm, TA = 25 C",  # the datasheet's words
        "measured_at": {                 # optional: the same, readable by a program
          "vs": {"min": 5, "max": 5, "unit": "V"},
          "temperature": {"min": 25, "max": 25, "unit": "C"}},
        "page": 6}]}

``measured_at`` (#590) is optional and never replaces ``conditions``, which keeps
the datasheet's own words and is what a person is shown. Its keys:

=============== ==== ==========================================================
key             unit the condition
=============== ==== ==========================================================
``vs``          V    supply, rail to rail (VS, VDD, VCC); ±2.5 V is 5 V
``vin``         V    a regulator's input voltage
``vout``        V    output voltage
``iout``        A    output or load current
``vcm``         V    input common mode, from the negative rail
``freq``        Hz   frequency
``temperature`` °C   ambient or junction temperature (TA, TJ)
=============== ==== ==========================================================

Each is ``{"min", "max", "unit"}`` in any unit of its kind (``mA``, ``kHz``, ``C``).
One value has ``min`` equal to ``max``; an open end (``VOUT >= 1.8 V``) is ``null``
or left out; at least one end is a number. State only conditions the row or the
table's header gives as numbers. The row's own replaces the header's: a row over
-40 to 125 °C under a "TA = 25 °C" header has that range alone. A key left out is
read from ``conditions`` where that text is plain (``VS = 5 V``, ``IOUT = 1 mA to
300 mA``); what can be read from neither counts as not stated.

The trust rules are the pin-limit tables' (:mod:`silkroute.core.pin_limits`):
an extraction is written ``"reviewed": false``; a file with no ``reviewed``
key is a person's own table and counts as reviewed; an unreviewed table is
still used, and every value taken from it says so.

``quantity`` names what a row measures in triage's own field names (a
:data:`QUANTITIES` key), so a row can replace a distributor field. A row with
``quantity: null`` is kept for the reader and never merged. A row with a known
``quantity`` must carry a unit that converts to that quantity's unit.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from silkroute.core.pin_limits import match_table, normalize_mpn, write_cached
from silkroute.parts.footprints.triage_conditions import measured_at_problems
from silkroute.parts.footprints.triage_units import Quantity, parse_quantity, tidy

__all__ = [
    "EC_FORMAT", "FILE_SUFFIX", "QUANTITIES", "ECError", "ECTable",
    "cache_path", "ec_json", "load_ec_dir", "load_ec_json", "match_tables",
    "merge_same_part", "row_quantity", "save_ec", "table_from_dict", "validate_table",
]

EC_FORMAT = "kicad_mcp.electrical_characteristics/1"
FILE_SUFFIX = ".electrical_characteristics.json"
_BOUNDS = ("min", "typ", "max")

#: What a row can measure: key (triage's field name) → (canonical unit of the
#: converted value, kind, description for the model). ``kind`` is ``value``
#: (one number) or ``interval`` (an operating span, needs min and max).
QUANTITIES: dict[str, tuple[str, str, str]] = {
    # amplifiers
    "gain_bandwidth_hz": ("Hz", "value", "gain-bandwidth product (GBW, GBP)"),
    "slew_rate_v_per_us": ("V/us", "value", "slew rate (SR)"),
    "input_noise_density_nv_sqrthz": (
        "V/sqrtHz", "value", "input voltage noise density (en), at the flat-band frequency"),
    "input_offset_voltage": ("V", "value", "input offset voltage (VOS), its magnitude"),
    "input_bias_current": ("A", "value", "input bias current (IB), its magnitude"),
    "input_offset_current": ("A", "value", "input offset current (IOS), its magnitude"),
    "cmrr_db": ("dB", "value", "common-mode rejection ratio (CMRR)"),
    "output_current": ("A", "value",
                       "output current: short-circuit or rated output current"),
    "supply_voltage_v": ("V", "interval", "operating supply voltage range (VS, VDD)"),
    # regulators
    "output_voltage": ("V", "value", "output voltage (VOUT) of a fixed-output part"),
    "output_voltage_accuracy": ("%", "value", "output voltage accuracy / tolerance"),
    "dropout_voltage": ("V", "value", "dropout voltage (VDO)"),
    "input_voltage_max": ("V", "value", "maximum operating input voltage"),
    # both
    "quiescent_current": ("A", "value", "quiescent / supply current (IQ, IS, IDD)"),
    "psrr_db": ("dB", "value", "power-supply rejection ratio (PSRR)"),
}


class ECError(ValueError):
    """An electrical-characteristics file this module cannot use, with every
    reason found."""


@dataclass
class ECTable:
    """One part's electrical-characteristics rows and where they came from."""

    mpn: str
    parameters: list[dict]
    aliases: list[str] = field(default_factory=list)
    origin: str = "user table"
    detail: str = ""
    reviewed: bool = True
    notes: list[str] = field(default_factory=list)
    file: str | None = None


def row_quantity(value: float, unit: str) -> Quantity | None:
    """``(10, "MHz")`` → ``Quantity(1e7, "Hz")``; ``(80, "dB")`` →
    ``Quantity(80, "dB")``; a unit triage cannot read → ``None``.

    Only the unit goes through the parser, which reads no exponent: 0.00005 A
    printed as ``5e-05 A`` was dropped."""
    one = parse_quantity(f"1 {unit or ''}".strip())
    return None if one is None else Quantity(tidy(value * one.value), one.unit)


def _number(raw: Any) -> float | str | None:
    """A bound: a finite number, ``None``, or an error string."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        return f"must be a number or null, not {raw!r}"
    return float(raw)


def _check_row(i: int, row: Any, problems: list[str]) -> dict | None:
    where = f"parameters[{i}]"
    if not isinstance(row, dict):
        problems.append(f"{where}: a row is an object, not {row!r}")
        return None
    name = str(row.get("parameter") or "").strip()
    if not name:
        problems.append(f"{where}: a row needs its parameter's name")
        return None
    where = f"{where} ({name})"
    out: dict = {"quantity": row.get("quantity"), "parameter": name}
    bad = len(problems)
    for b in _BOUNDS:
        v = _number(row.get(b))
        if isinstance(v, str):
            problems.append(f"{where}.{b}: {v}")
        out[b] = v if not isinstance(v, str) else None
    given = [out[b] for b in _BOUNDS if out[b] is not None]
    if len(problems) == bad and not given:
        problems.append(f"{where}: no min, typ or max")
    if given != sorted(given):
        problems.append(f"{where}: min <= typ <= max does not hold ({given})")
    unit = row.get("unit")
    if unit is not None and not isinstance(unit, str):
        problems.append(f"{where}.unit: a unit is text, not {unit!r}")
    out["unit"] = (unit or "").strip() if isinstance(unit, str) else ""
    q = out["quantity"]
    if q is not None:
        if q not in QUANTITIES:
            problems.append(f"{where}.quantity: {q!r} is not one of {sorted(QUANTITIES)}")
        else:
            canon, kind, _ = QUANTITIES[q]
            probe = row_quantity(1.0, out["unit"])
            if probe is None or probe.unit != canon:
                problems.append(f"{where}.unit: {out['unit']!r} does not convert to "
                                f"{canon} for {q}")
            if kind == "interval" and (out["min"] is None or out["max"] is None):
                problems.append(f"{where}: {q} is a range and needs both min and max")
    for key in ("symbol", "conditions"):
        v = row.get(key)
        out[key] = str(v).strip() if v not in (None, "") else None
    if row.get("measured_at") is not None:
        problems += [f"{where}.measured_at: {p}"
                     for p in measured_at_problems(row["measured_at"])]
        out["measured_at"] = row["measured_at"]
    page = row.get("page")
    if page is not None and (isinstance(page, bool) or not isinstance(page, int) or page < 1):
        problems.append(f"{where}.page: a page is a number from 1, not {page!r}")
        page = None
    out["page"] = page
    return out


def validate_table(data: Any) -> list[str]:
    """Every problem with a ``kicad_mcp.electrical_characteristics/1`` dict,
    or ``[]`` when it is usable."""
    try:
        table_from_dict(data)
    except ECError as e:
        return list(e.args[1]) if len(e.args) > 1 else [str(e)]
    return []


def table_from_dict(data: Any, *, file: str | None = None) -> ECTable:
    """Check a parsed file and return its :class:`ECTable`. :class:`ECError`
    carries every problem found (``e.args[1]`` is the list)."""
    name = Path(file).name if file else "table"
    if not isinstance(data, dict) or data.get("format") != EC_FORMAT:
        problems = [(f'{name}: expected "format": "{EC_FORMAT}" with "mpn" and '
                     f'"parameters": [{{"parameter", "min", "typ", "max", "unit"}}, ...]')]
        raise ECError("; ".join(problems), problems)
    problems: list[str] = []
    mpn = str(data.get("mpn") or "").strip()
    if not normalize_mpn(mpn):
        problems.append("the table names no mpn")
    raw = data.get("parameters")
    if not isinstance(raw, list) or not raw:
        problems.append("the table lists no parameters")
        raw = []
    rows = [r for i, row in enumerate(raw) if (r := _check_row(i, row, problems))]
    reviewed = data.get("reviewed", True)
    if not isinstance(reviewed, bool):
        problems.append(f"reviewed is true or false, not {reviewed!r}")
    if problems:
        problems = [f"{name}: {p}" for p in problems]
        raise ECError("; ".join(problems), problems)
    return ECTable(
        mpn=mpn, parameters=rows,
        aliases=[str(a) for a in data.get("aliases") or [] if normalize_mpn(str(a))],
        origin=str(data.get("origin") or "user table"),
        detail=str(data.get("detail") or ""), reviewed=reviewed is not False,
        notes=[str(n) for n in data.get("notes") or []], file=file)


def ec_json(table: ECTable) -> str:
    """Serialise a table — the cached form, and one a person can correct."""
    return json.dumps({
        "format": EC_FORMAT, "mpn": table.mpn, "aliases": table.aliases,
        "origin": table.origin, "reviewed": table.reviewed, "detail": table.detail,
        "notes": table.notes, "parameters": table.parameters}, indent=2) + "\n"


def load_ec_json(path: Path | str) -> ECTable:
    """Read and check one file; :class:`ECError` names every problem."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        msg = f"{Path(path).name} is not readable JSON: {e}"
        raise ECError(msg, [msg]) from e
    return table_from_dict(data, file=str(path))


def cache_path(cache_dir: Path | str, mpn: str) -> Path:
    """Where ``mpn``'s table lives under ``cache_dir``."""
    key = normalize_mpn(mpn)
    if not key:
        msg = f"cannot name a cache file for MPN {mpn!r}"
        raise ECError(msg, [msg])
    return Path(cache_dir) / f"{key}{FILE_SUFFIX}"


def save_ec(table: ECTable, cache_dir: Path | str) -> Path:
    """Write ``table`` to its cache file; returns the path."""
    return write_cached(cache_path(cache_dir, table.mpn), table.mpn, ec_json(table))


def load_ec_dir(source: Path | str) -> tuple[list[ECTable], list[str]]:
    """Every usable table in a directory (``*`` :data:`FILE_SUFFIX`) or one
    file, and one line per problem. A missing path is one problem."""
    p = Path(source)
    files = sorted(p.glob(f"*{FILE_SUFFIX}")) if p.is_dir() else [p] if p.is_file() else []
    if not files:
        return [], [] if p.is_dir() else [f"{p.name}: no such file or directory"]
    loaded = [_load_one(f) for f in files]
    return ([t for t, _ in loaded if t is not None],
            [p for _, probs in loaded for p in probs])


def _load_one(path: Path) -> tuple[ECTable | None, list[str]]:
    try:
        return load_ec_json(path), []
    except ECError as e:
        return None, list(e.args[1]) if len(e.args) > 1 else [str(e)]


def merge_same_part(tables: list[ECTable]) -> tuple[list[ECTable], list[str]]:
    """Tables of one MPN, equally reviewed, as one with all their rows, and a line
    naming each group: the last in the list used to win, unsaid. Rows that then
    disagree are judged like those of one table. Sorted by MPN, so that the
    list's order cannot matter."""
    groups: dict[tuple, list[ECTable]] = {}
    for t in tables:
        group = groups.setdefault((normalize_mpn(t.mpn), not t.reviewed), [])
        if t not in group:              # one file may be given twice
            group.append(t)
    notes = [f"{len(group)} datasheet tables for {min(t.mpn for t in group)} were "
             "read as one: " + ", ".join(sorted(t.file or t.origin for t in group))
             for _, group in sorted(groups.items(), key=lambda g: g[0]) if len(group) > 1]
    return [_as_one(groups[key]) for key in sorted(groups)], notes


def _as_one(group: list[ECTable]) -> ECTable:
    if len(group) == 1:
        return group[0]
    group = sorted(group, key=lambda t: (t.file or "", ec_json(t)))
    return replace(
        group[0], parameters=[r for t in group for r in t.parameters],
        aliases=list(dict.fromkeys(a for t in group for a in t.aliases)),
        origin="; ".join(dict.fromkeys(t.origin for t in group)),
        file="; ".join(t.file for t in group if t.file) or None)


def match_tables(names: list[str], tables: list[ECTable]) -> list[tuple[ECTable, str]]:
    """The tables for a part known by ``names`` (its MPN, …), reviewed tables
    first, each with how it matched (``exact`` / ``prefix``, as
    :func:`silkroute.core.pin_limits.match_table`)."""
    out: list[tuple[ECTable, str]] = []
    for reviewed in (True, False):
        pool = [t for t in tables if t.reviewed is reviewed]
        while pool:
            hit = match_table(names, {normalize_mpn(t.mpn): t for t in pool})
            if hit is None:
                break
            out.append(hit)
            pool = [t for t in pool if t is not hit[0]]
    return out
