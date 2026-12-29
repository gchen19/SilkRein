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
``vgs``         V    a MOSFET's gate drive; the sign does not matter
=============== ==== ==========================================================

Each is ``{"min", "max", "unit"}`` in any unit of its kind (``mA``, ``kHz``, ``C``).
One value has ``min`` equal to ``max``; an open end (``VOUT >= 1.8 V``) is ``null``
or left out; at least one end is a number. State only conditions the row or the
table's header gives as numbers. The row's own replaces the header's: a row over
-40 to 125 °C under a "TA = 25 °C" header has that range alone. A key left out is
read from ``conditions`` where that text is plain (``VS = 5 V``, ``IOUT = 1 mA to
300 mA``); what can be read from neither counts as not stated.

The trust rules are the pin-limit tables' (:mod:`silkrein.core.pin_limits`):
an extraction is written ``"reviewed": false``; a file with no ``reviewed``
key is a person's own table and counts as reviewed; an unreviewed table is
still used, and every value taken from it says so.

``quantity`` names what a row measures in triage's own field names (a
:data:`QUANTITIES` key), so a row can replace a distributor field. A row with
``quantity: null`` is kept for the reader and never merged. A row with a known
``quantity`` must carry a unit that converts to that quantity's unit. A row whose
``quantity`` is no key of :data:`QUANTITIES` is skipped and named in
:attr:`ECTable.skipped`; the table's other rows are used (#591). Every other fault
refuses the table.

A quantity of the kind ``text`` (``light_load_mode``, ``channel_type``) has its answer
in ``text`` instead of min, typ and max. A supply current per amplifier is a
``quiescent_current_per_channel`` row, or one whose parameter or conditions say "per
channel"; triage multiplies it by the number of channels.

A ``switch_current_limit`` row says in ``senses`` which current it limits, as
``compare_solutions`` does: ``peak``, the highest of a switching period, or ``valley``, the
lowest (#727). One without it says neither. A part with both limits has a row for each.
"""
from __future__ import annotations

import difflib
import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import (
    NearTable,
    match_table,
    near_table,
    normalize_mpn,
    write_cached,
)
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    SENSED,
    SENSES,
    measured_at_problems,
)
from silkrein.parts.footprints.triage_directions import MAGNITUDE_FIELDS
from silkrein.parts.footprints.triage_units import Quantity, parse_quantity, tidy

__all__ = [
    "CONDITION_WORDS",
    "EC_FORMAT",
    "FILE_SUFFIX",
    "QUANTITIES",
    "ECError",
    "ECTable",
    "cache_path",
    "ec_json",
    "load_ec_dir",
    "load_ec_json",
    "match_tables",
    "merge_same_part",
    "near",
    "row_quantity",
    "row_schema",
    "save_ec",
    "table_from_dict",
    "validate_table",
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
        "V/sqrtHz", "value", "input voltage noise density (en), a row for each frequency"),
    "input_offset_voltage": ("V", "value", "input offset voltage (VOS), its magnitude"),
    "input_bias_current": ("A", "value", "input bias current (IB), its magnitude"),
    "input_offset_current": ("A", "value", "input offset current (IOS), its magnitude"),
    "input_offset_drift": (
        "V/degC", "value", "input offset voltage drift (dVOS/dT, TCVOS), its magnitude"),
    "input_current_noise_density": (
        "A/sqrtHz", "value", "input current noise density (in), a row for each frequency"),
    "open_loop_gain_db": (
        "dB", "value", "open-loop voltage gain (AOL, AVOL), a row for each load"),
    "phase_margin": (
        "deg", "value", "phase margin; its gain and load capacitance go in conditions"),
    "min_stable_gain": (
        "", "value", ("the smallest closed-loop gain, in V/V, at which the amplifier is stable, "
                      "given as min: 1 where the pages say unity-gain stable, 5 where they say "
                      "stable at gains of 5 or more; no row where they do not say, never a "
                      "guess from the phase margin")),
    "cmrr_db": ("dB", "value", "common-mode rejection ratio (CMRR)"),
    "output_current": (
        "A", "value", ("an amplifier's short-circuit or rated output current; a regulator's "
                       "rated output current, never its current limit")),
    "supply_voltage_v": ("V", "interval", "operating supply voltage range (VS, VDD)"),
    "input_headroom_low": (
        "V", "value", ("how far the lowest input common-mode voltage is ABOVE the negative "
                       "rail: 0 for V-, -0.1 for (V-) - 0.1 V")),
    "input_headroom_high": (
        "V", "value", ("how far the highest input common-mode voltage is BELOW the positive "
                       "rail: 1.4 for (V+) - 1.4 V, -0.1 for (V+) + 0.1 V")),
    "rail_to_rail_input": ("", "text", "yes or no: may the inputs go to both rails"),
    "output_swing_headroom": (
        "V", "value", "output voltage swing from a rail, a row for each rail and load"),
    "number_of_channels": ("", "value", "amplifiers or comparators in the package"),
    "propagation_delay": ("s", "value", "a comparator's propagation delay"),
    "hysteresis": ("V", "value", "a comparator's internal hysteresis"),
    # regulators
    "output_voltage": ("V", "value", "output voltage (VOUT) of a fixed-output part"),
    "output_voltage_accuracy": ("%", "value", "output voltage accuracy / tolerance"),
    "feedback_voltage": (
        "V", "value", ("the reference voltage an adjustable regulator holds its feedback pin at "
                       "(VFB, VREF, VADJ)")),
    "dropout_voltage": ("V", "value", "dropout voltage (VDO)"),
    "output_voltage_max": ("V", "value", "highest voltage an adjustable part can be set to"),
    "input_voltage_min": ("V", "value", "minimum operating input voltage"),
    "input_voltage_max": ("V", "value", "maximum operating input voltage"),
    "switching_frequency": ("Hz", "value", "switching frequency"),
    "efficiency_pct": ("%", "value", "efficiency, only where a table prints it"),
    "light_load_mode": (
        "", "text", ("what a converter does at light load, in the datasheet's words: PFM, "
                     "power save, forced PWM; both if it can be set")),
    "high_side_rds_on": ("ohm", "value", "on-resistance of the integrated high-side FET"),
    "low_side_rds_on": ("ohm", "value", "on-resistance of the integrated low-side FET"),
    "switch_current_limit": (
        "A", "value", ("a converter's switch (peak or valley) current limit in operation, not "
                       "the reduced one of soft start")),
    "isolation_voltage": ("V", "value", "isolation voltage, input to output"),
    # references
    "temperature_drift": ("ppm/degC", "value", "output voltage temperature coefficient"),
    "low_frequency_noise": ("Vpp", "value", "output noise, 0.1 Hz to 10 Hz, peak to peak"),
    "reference_type": ("", "text", "Series or Shunt"),
    # inductors
    "inductance": ("H", "value", "nominal inductance"),
    "tolerance": ("%", "value", "tolerance of the nominal value"),
    "saturation_current": (
        "A", "value", ("saturation current (Isat); the inductance drop it is defined at goes "
                       "in conditions")),
    "rms_current": (
        "A", "value", ("rated or heating current (Irms), never the saturation current; the "
                       "temperature rise goes in conditions")),
    "dc_resistance": ("ohm", "value", "DC resistance (DCR)"),
    "self_resonant_frequency": ("Hz", "value", "self-resonant frequency (SRF)"),
    "shielding": ("", "text", "Shielded, Semi-Shielded or Unshielded"),
    "height": ("mm", "value", "height of the part above the board"),
    # MOSFETs and load switches
    "channel_type": ("", "text", "N-Channel or P-Channel"),
    "drain_source_voltage": ("V", "value", "drain-source voltage rating (VDS, V(BR)DSS)"),
    "gate_source_voltage_max": ("V", "value", "gate-source voltage rating (VGS)"),
    "gate_threshold_voltage": ("V", "value", "gate threshold voltage (VGS(th))"),
    "drain_current": (
        "A", "value", "continuous drain current at an AMBIENT temperature (TA)"),
    "drain_current_case": ("A", "value", "continuous drain current at a CASE temperature (TC)"),
    "rds_on": (
        "ohm", "value", ("a MOSFET's on-resistance, a row for each gate voltage, which goes "
                         "in conditions")),
    "gate_charge": ("C", "value", "total gate charge (Qg); its gate voltage goes in conditions"),
    "on_resistance": (
        "ohm", "value", "a load switch's on-resistance, a row for each input voltage"),
    "current_limit": ("A", "value", "a load switch's current limit"),
    # any
    "quiescent_current": (
        "A", "value", ("quiescent / supply current (IQ, IS, IDD, a regulator's IQ into VIN) of "
                       "the whole part, without a load: not switching, and switching at no "
                       "load; not in shutdown")),
    "quiescent_current_per_channel": (
        "A", "value", "supply current where the row says per amplifier, channel or comparator"),
    "psrr_db": ("dB", "value", "power-supply rejection ratio (PSRR)"),
    "operating_temperature": ("degC", "interval", "operating temperature range (TA or TJ)"),
    "theta_ja": ("degC/W", "value", "junction-to-ambient thermal resistance (RθJA)"),
}


#: What each condition of ``measured_at`` is, for whoever fills one in.
CONDITION_WORDS = {
    "vs": "supply voltage, rail to rail: ±2.5 V is 5 V", "vin": "a regulator's input voltage",
    "vout": "output voltage", "iout": "output or load current",
    "vcm": "input common mode, from the negative rail", "freq": "frequency",
    "temperature": "TA or TJ", "vgs": "a MOSFET's gate drive"}

#: What each key of a row holds, for :func:`row_schema`.
_ROW_KEYS = {
    "quantity": "a key of quantities when the row measures it, else null",
    "parameter": "the row's name (required)",
    "symbol": "its symbol, or null",
    "min": "number or null, in unit", "typ": "number or null, in unit",
    "max": "number or null, in unit; at least one of the three, min <= typ <= max",
    "unit": "the unit as printed; with a quantity it must convert to that quantity's unit",
    "conditions": "the row's test conditions and the table-wide ones, as text, or null",
    "measured_at": ('optional, those conditions as numbers: {"vs": {"min": 5, "max": 5, '
                    '"unit": "V"}, ...}, keyed by conditions; an open end is null'),
    "text": "the answer in words for a quantity of the kind text, without min, typ, max",
    "senses": ("of a switch_current_limit alone: peak or valley, the current that is limited; "
               "null when the datasheet does not say"),
    "page": "the PDF page the row is on, counting from 1",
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
    skipped: list[str] = field(default_factory=list)    # rows no reader of QUANTITIES uses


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


def _unknown_quantity(q: str) -> str:
    near = difflib.get_close_matches(q, QUANTITIES, n=1)
    return (f"skipped, {q!r} is not a quantity triage reads"
            + (f" (did you mean {near[0]!r}?)" if near else ""))


def _is_text(quantity: Any) -> bool:
    """Does a row of this quantity need no number? One this version does not know
    may be such a row of a newer one."""
    return isinstance(quantity, str) and QUANTITIES.get(quantity, ("", "text"))[1] == "text"


def _check_quantity(out: dict, where: str, problems: list[str],
                    skipped: list[str]) -> None:
    """The faults of a row that names a quantity."""
    q = out["quantity"]
    if not isinstance(q, str):
        problems.append(f"{where}.quantity: a quantity is a name, not {q!r}")
        return
    if q not in QUANTITIES:
        skipped.append(f"{where}: {_unknown_quantity(q)}")
        return
    canon, kind, _ = QUANTITIES[q]
    if kind == "text":
        if not out.get("text"):
            problems.append(f"{where}: {q} is a text, and the row has none")
        return
    probe = row_quantity(1.0, out["unit"])
    if probe is None or probe.unit != canon:
        problems.append(f"{where}.unit: {out['unit']!r} does not convert to "
                        f"{canon or 'a plain number'} for {q}")
    if kind == "interval" and (out["min"] is None or out["max"] is None):
        problems.append(f"{where}: {q} is a range and needs both min and max")


def _check_senses(row: dict, where: str, problems: list[str]) -> dict:
    """``{"senses": ...}`` of a row that says which current its limit is on."""
    senses, quantity = row.get("senses"), row.get("quantity")
    if senses is None:
        return {}
    if senses not in SENSES:
        problems.append(f"{where}.senses: must be one of {', '.join(SENSES)}, not {senses!r}")
    elif isinstance(quantity, str) and quantity in QUANTITIES.keys() - {SENSED}:
        problems.append(f"{where}.senses: only a {SENSED} is on the peak or valley current")
    return {"senses": senses}


def _check_row(i: int, row: Any, problems: list[str], skipped: list[str]) -> dict | None:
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
    if row.get("text") not in (None, ""):
        out["text"] = str(row["text"]).strip()
    if len(problems) == bad and not given and not _is_text(out["quantity"]):
        problems.append(f"{where}: no min, typ or max")
    if given != sorted(given) and not (out["quantity"] in MAGNITUDE_FIELDS
                                       and given == sorted(given, reverse=True)
                                       and given[0] <= 0):    # P-channel: -0.4 to -1 V
        problems.append(f"{where}: min <= typ <= max does not hold ({given})"
                        + (": give a signed current's magnitude" if max(given) <= 0 else ""))
    unit = row.get("unit")
    if unit is not None and not isinstance(unit, str):
        problems.append(f"{where}.unit: a unit is text, not {unit!r}")
    out["unit"] = (unit or "").strip() if isinstance(unit, str) else ""
    if out["quantity"] is not None:
        _check_quantity(out, where, problems, skipped)
    out.update(_check_senses(row, where, problems))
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
    or ``[]`` when it is usable. A row that would only be skipped is none."""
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
    skipped: list[str] = []
    rows = [r for i, row in enumerate(raw) if (r := _check_row(i, row, problems, skipped))]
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
        notes=[str(n) for n in data.get("notes") or []], file=file,
        skipped=[f"{name}: {s}" for s in skipped])


def row_schema() -> dict:
    """What one row of ``parameters`` may hold, for a caller that fills in a table
    itself. What each quantity measures is in the extractor's prompt, which goes with it."""
    return {"format": EC_FORMAT, "row": dict(_ROW_KEYS),
            "conditions": {k: {"unit": CONDITION_UNITS[k], "is": words}
                           for k, words in CONDITION_WORDS.items()},
            "quantities": {q: {"unit": unit, "kind": kind}
                           for q, (unit, kind, _) in QUANTITIES.items()}}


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
    file, and one line per problem, a skipped row included. A missing path is one
    problem."""
    p = Path(source)
    files = sorted(p.glob(f"*{FILE_SUFFIX}")) if p.is_dir() else [p] if p.is_file() else []
    if not files:
        return [], [] if p.is_dir() else [f"{p.name}: no such file or directory"]
    loaded = [_load_one(f) for f in files]
    return ([t for t, _ in loaded if t is not None],
            [p for _, probs in loaded for p in probs])


def _load_one(path: Path) -> tuple[ECTable | None, list[str]]:
    try:
        table = load_ec_json(path)
    except ECError as e:
        return None, list(e.args[1]) if len(e.args) > 1 else [str(e)]
    return table, table.skipped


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
        file="; ".join(t.file for t in group if t.file) or None,
        skipped=[s for t in group for s in t.skipped])


def match_tables(names: list[str], tables: list[ECTable]) -> list[tuple[ECTable, str]]:
    """The tables for a part known by ``names`` (its MPN, …), reviewed tables
    first, each with how it matched (``exact`` / ``prefix``, as
    :func:`silkrein.core.pin_limits.match_table`)."""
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


def near(names: list[str], tables: list[ECTable]) -> NearTable | None:
    """The table that may or may not be the part's, when :func:`match_tables` finds none
    (:func:`silkrein.core.pin_limits.near_table`)."""
    return near_table(names, {normalize_mpn(t.mpn): t for t in tables})
