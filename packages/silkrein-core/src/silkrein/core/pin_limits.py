"""SR-3177 — per-pin voltage limits read from a datasheet, as a cached file.

The pin-voltage tolerance check (:mod:`kicad_mcp.analysis.pin_voltage`) knows
a pin's limit from a caller override, a short curated table, or — for every
other part — the rail it sits on plus 10 %. That last guess passes a
3.6 V-max pin on a 5 V net. This module is the file format that carries the
datasheet's own numbers to the check: the Absolute Maximum Ratings and
Recommended Operating Conditions tables, one entry per pin, written once per
MPN by :mod:`kicad_mcp.extraction.pin_limit_extractor` (one billed call) and
readable and correctable by hand afterwards.

It lives in core because both sides use it: the extractor (parts) writes it
and the overlay (analysis) reads it, and neither may import the other. It is
needs nothing beyond the standard library and core, and makes no network call.

The file, ``kicad_mcp.pin_limits/1``::

    {"format": "kicad_mcp.pin_limits/1",
     "mpn": "TPS61235P",                 # the cache key
     "aliases": ["TPS61235PRWLR"],        # other names it answers to
     "origin": "datasheet extraction (LLM)", "reviewed": false,
     "detail": "...", "notes": ["..."],
     "pins": [
       {"name": "VIN", "numbers": ["1"],
        "abs_max": {"min": -0.3, "max": 6.0},
        "recommended": {"min": 2.3, "max": 5.5},
        "pages": [4]},
       {"name": "EN",
        "abs_max": {"min": -0.3, "max": {"ref": "VIN", "offset": 0.3, "cap": 6.0}}},
       {"name": "BOOT",
        "pin_to_pin": [{"from": "SW", "min": -0.3, "max": 6.0}]},
       {"name": "GPIO7", "io_supply": "VDDIO2"}]}

A bound is ``null``, a number of volts measured from ground, or a limit
relative to a supply pin of the same part: ``{"ref", "offset", "cap"}`` is
``V(ref) + offset``, and for an upper bound no more than ``cap`` (``"VDD +
0.3 V, 4.0 V max"``). A rating measured between two pins (``BOOT to SW``) is
kept under ``pin_to_pin`` for the reader and never used as a ground-referenced
limit.

``io_supply`` is optional and written by hand: the supply pin of the same part
whose voltage sets this pin's logic level, or ``"none"`` when no supply does (a
fixed-threshold input, an open-drain output, an analog pin). A limit stated
against a supply is not the same fact, so the extractor does not fill it in.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from silkrein.core.mpn_suffix import another_number, order_suffix

__all__ = [
    "FILE_SUFFIX", "LIMITS_FORMAT", "MPN_PROPERTIES", "NO_SUPPLY", "NearTable",
    "PinLimitError", "PinLimitTable",
    "cache_path", "find_cached", "is_ground_name", "limits_json",
    "load_cache_dir", "load_limits_json", "match_notes", "match_table",
    "name_tokens", "near_table", "normalize_mpn", "resolve_bound", "save_limits", "table_from_rows",
    "write_cached",
]

LIMITS_FORMAT = "kicad_mcp.pin_limits/1"
FILE_SUFFIX = ".pin_limits.json"
# shortest cache key a longer orderable MPN may extend (``LM35`` → ``LM35DZ``)
_MIN_PREFIX = 4
_GROUND = re.compile(r"^(A|D|P|S|E)?(GND|VSS|GROUND)\w*$|^0V$|^EP$|^PAD$|^THERMAL\w*$")
TABLES = ("abs_max", "recommended")
#: ``io_supply`` of a pin whose logic level follows no supply of its part
NO_SUPPLY = "none"
#: The names under which a symbol carries its manufacturer's part number.
MPN_PROPERTIES = ("MPN", "mpn", "Manufacturer_Part_Number", "Manufacturer Part Number",
                  "MFR_PN", "MPN1", "Part Number", "PartNumber")


class PinLimitError(ValueError):
    """A pin-limit file this module cannot use, with the reason."""


@dataclass
class PinLimitTable:
    """One part's per-pin voltage limits and where they came from.

    ``pins`` entries are ``{name, numbers, abs_max, recommended, pin_to_pin,
    pages, io_supply}`` with every key but ``name`` optional; see the module docstring
    for the bound forms."""

    mpn: str
    pins: list[dict]
    aliases: list[str] = field(default_factory=list)
    origin: str = "user table"
    detail: str = ""
    reviewed: bool = True
    notes: list[str] = field(default_factory=list)
    file: str | None = None


# --------------------------------------------------------------------------
# names
# --------------------------------------------------------------------------

def normalize_mpn(mpn: str | None) -> str:
    """``'tps61235p-q1 '`` → ``'TPS61235PQ1'``: case and punctuation dropped, but
    for a decimal point: SMBJ5.0A (5 V) and SMBJ50A (50 V) are two parts (#581)."""
    return re.sub(r"(?<!\d)\.|\.(?!\d)|[^A-Z0-9.]", "", str(mpn or "").upper())


def name_tokens(name: str | None) -> frozenset[str]:
    """The names a pin answers to: ``'EN/UVLO'`` → ``{'EN/UVLO', 'EN', 'UVLO'}``,
    ``'~{RESET}'`` → ``{'RESET'}``. Upper-cased, overbar markup dropped."""
    up = (name or "").upper().replace("~{", "").replace("}", "").replace("~", "").strip()
    if not up:
        return frozenset()
    parts = {p for p in re.split(r"[/,\s]+", up) if p}
    return frozenset(parts | {up})


def is_ground_name(name: str | None) -> bool:
    """True for a ground reference: ``GND``, ``AGND``, ``VSS``, ``PGND2``, ``EP``."""
    return bool(name) and any(_GROUND.match(t) for t in name_tokens(name))


# --------------------------------------------------------------------------
# bounds
# --------------------------------------------------------------------------

def _check_bound(raw: Any, where: str) -> float | dict | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        msg = f"{where}: a bound is a number, null or {{ref, offset}}, not {raw!r}"
        raise PinLimitError(msg)
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, dict) and isinstance(raw.get("ref"), str) and raw["ref"].strip():
        try:
            offset = float(raw.get("offset") or 0.0)
            cap = None if raw.get("cap") is None else float(raw["cap"])
        except (TypeError, ValueError) as e:
            msg = f"{where}: offset and cap must be numbers: {raw!r}"
            raise PinLimitError(msg) from e
        return {"ref": raw["ref"].strip(), "offset": offset, "cap": cap}
    msg = f"{where}: a bound is a number, null or {{ref, offset}}, not {raw!r}"
    raise PinLimitError(msg)


def resolve_bound(bound: float | dict | None, ref_voltage: float | None, *,
                  upper: bool = True) -> float | None:
    """A bound in volts, or ``None`` when it is absent or relative to a supply
    whose voltage is unknown. ``cap`` limits an upper bound from above and a
    lower bound from below."""
    if bound is None or isinstance(bound, (int, float)):
        return None if bound is None else float(bound)
    if ref_voltage is None:
        return None
    value = ref_voltage + float(bound.get("offset") or 0.0)
    cap = bound.get("cap")
    if cap is not None:
        value = min(value, cap) if upper else max(value, cap)
    return round(value, 4)


# --------------------------------------------------------------------------
# the file
# --------------------------------------------------------------------------

def _check_pin(p: Any, where: str) -> dict:
    if not isinstance(p, dict) or not str(p.get("name") or "").strip():
        msg = f"{where}: a pin entry needs a name: {p!r}"
        raise PinLimitError(msg)
    out: dict = {"name": str(p["name"]).strip()}
    nums = p.get("numbers")
    if nums:
        out["numbers"] = [str(n) for n in nums]
    for table in TABLES:
        window = p.get(table)
        if window is None:
            continue
        if not isinstance(window, dict):
            msg = f"{where} {out['name']}: {table} must be {{min, max}}: {window!r}"
            raise PinLimitError(msg)
        out[table] = {k: _check_bound(window.get(k), f"{where} {out['name']}.{table}.{k}")
                      for k in ("min", "max")}
    p2p = [{"from": str(r.get("from")),
            "min": _check_bound(r.get("min"), f"{where} {out['name']}.pin_to_pin"),
            "max": _check_bound(r.get("max"), f"{where} {out['name']}.pin_to_pin")}
           for r in p.get("pin_to_pin") or [] if isinstance(r, dict) and r.get("from")]
    if p2p:
        out["pin_to_pin"] = p2p
    if p.get("pages"):
        out["pages"] = sorted({int(x) for x in p["pages"]})
    if p.get("io_supply") is not None:
        out["io_supply"] = _check_io_supply(p["io_supply"], f"{where} {out['name']}")
    return out


def _check_io_supply(raw: Any, where: str) -> str:
    supply = raw.strip() if isinstance(raw, str) else ""
    if not supply or is_ground_name(supply):
        msg = f'{where}: io_supply is a supply pin\'s name or "{NO_SUPPLY}", not {raw!r}'
        raise PinLimitError(msg)
    return NO_SUPPLY if supply.lower() == NO_SUPPLY else supply


def limits_json(table: PinLimitTable) -> str:
    """Serialise a table — the form an extraction is cached in, and one a user
    can write or correct by hand."""
    return json.dumps({
        "format": LIMITS_FORMAT, "mpn": table.mpn, "aliases": table.aliases,
        "origin": table.origin, "reviewed": table.reviewed, "detail": table.detail,
        "notes": table.notes, "pins": table.pins}, indent=2) + "\n"


def load_limits_json(path: Path | str) -> PinLimitTable:
    """Read and check one ``kicad_mcp.pin_limits/1`` file; :class:`PinLimitError`
    names what is wrong. A file with no ``reviewed`` key is a person's own
    table and counts as reviewed."""
    name = Path(path).name
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        msg = f"{name} is not readable JSON: {e}"
        raise PinLimitError(msg) from e
    if not isinstance(data, dict) or data.get("format") != LIMITS_FORMAT:
        msg = (f'{name}: expected "format": "{LIMITS_FORMAT}" with "mpn" and '
               f'"pins": [{{"name", "abs_max": {{"min", "max"}}, ...}}]')
        raise PinLimitError(msg)
    mpn = str(data.get("mpn") or "").strip()
    if not normalize_mpn(mpn):
        msg = f"{name}: the table names no mpn"
        raise PinLimitError(msg)
    pins = [_check_pin(p, name) for p in data.get("pins") or []]
    if not pins:
        msg = f"{name}: the table lists no pins"
        raise PinLimitError(msg)
    return PinLimitTable(
        mpn=mpn, pins=pins,
        aliases=[str(a) for a in data.get("aliases") or [] if normalize_mpn(str(a))],
        origin=str(data.get("origin") or "user table"),
        detail=str(data.get("detail") or ""),
        reviewed=data.get("reviewed", True) is not False,
        notes=[str(n) for n in data.get("notes") or []], file=str(path))


def cache_path(cache_dir: Path | str, mpn: str) -> Path:
    """Where ``mpn``'s table lives under ``cache_dir``."""
    key = normalize_mpn(mpn)
    if not key:
        msg = f"cannot name a cache file for MPN {mpn!r}"
        raise PinLimitError(msg)
    return Path(cache_dir) / f"{key}{FILE_SUFFIX}"


def _names_in(path: Path) -> list[str]:
    """The normalised MPN and aliases a cached table answers to; empty when the
    file cannot be read or names none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        names = [data.get("mpn"), *(data.get("aliases") or [])]
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    return [key for n in names if (key := normalize_mpn(n))]


def find_cached(path: Path, mpn: str) -> Path | None:
    """The file that holds ``mpn``'s table: ``path`` (a cache path of any table
    format), or the same without the decimal point, as files were named before
    #581. A table of another part is passed over: LT1763-5.0 and LT1763-50 once
    shared a name. A file that cannot be read is returned, for its loader to say
    why, so that nothing is extracted again over it."""
    key = normalize_mpn(mpn)
    older = path.with_name(key.replace(".", "") + path.name[len(key):])
    return next((f for f in dict.fromkeys((path, older)) if f.is_file()
                 and key in (_names_in(f) or [key])), None)


def write_cached(path: Path, mpn: str, text: str) -> Path:
    """Write ``mpn``'s table to ``path``. Another part's table there is first
    moved to that part's own name: it may be a corrected one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    key, held = normalize_mpn(mpn), _names_in(path)
    if held and key not in held:
        own = path.with_name(held[0] + path.name[len(key):])
        if not own.exists():
            path.rename(own)
    path.write_text(text, encoding="utf-8")
    return path


def save_limits(table: PinLimitTable, cache_dir: Path | str) -> Path:
    """Write ``table`` to its cache file; returns the path."""
    return write_cached(cache_path(cache_dir, table.mpn), table.mpn, limits_json(table))


def load_cache_dir(cache_dir: Path | str) -> tuple[dict[str, PinLimitTable], list[str]]:
    """Every usable table under ``cache_dir`` keyed by normalised MPN, and one
    line per file that could not be used. A missing directory is empty."""
    d = Path(cache_dir)
    tables: dict[str, PinLimitTable] = {}
    problems: list[str] = []
    if not d.is_dir():
        return tables, problems
    for f in sorted(d.glob(f"*{FILE_SUFFIX}")):
        try:
            t = load_limits_json(f)
        except PinLimitError as e:
            problems.append(str(e))
            continue
        tables[normalize_mpn(t.mpn)] = t
    return tables, problems


class NearTable(NamedTuple):
    """A table whose number begins a part's, with a remainder nobody can vouch for."""

    table: PinLimitTable
    name: str       # the part's number, as given
    suffix: str     # what it has beyond the table's

    def why(self) -> str:
        """The reason, for a warning that has named the table and the part."""
        return (f"{self.suffix!r} is not a package, grade or reel code known for this number, "
                f"so {self.name} may be another part. If the table covers it, add {self.name} "
                "to the table's aliases")


def _index(tables: dict[str, PinLimitTable]) -> dict[str, PinLimitTable]:
    """Every name a table answers to; a table's own MPN goes before another's alias."""
    out: dict[str, PinLimitTable] = {}
    own = [(k, t) for key, t in tables.items() for k in (key, normalize_mpn(t.mpn))]
    aliases = [(normalize_mpn(a), t) for t in tables.values() for a in t.aliases]
    for k, t in own + aliases:
        if k:
            out.setdefault(k, t)
    return out


def _split(name: str, key: str) -> tuple[str, str]:
    """``name`` cut behind the characters that make up ``key``, both sides as written:
    a hyphen or a slash there says what kind of suffix follows."""
    n = next((i for i in range(len(key), len(name)) if normalize_mpn(name[:i]) == key),
             len(name))
    return name[:n], name[n:]


def _beginnings(candidates: list[str], index: dict[str, PinLimitTable],
                ) -> list[tuple[str, str, str, str]]:
    """``(key, name, stem, rest)`` for every key that begins a candidate's number and does
    not end inside a run of its digits, the longest key first."""
    out = []
    for name in (str(c).strip().upper() for c in candidates if c):
        whole = normalize_mpn(name)
        for key in index:
            if len(key) >= _MIN_PREFIX and re.search(r"\d", key) and whole.startswith(key):
                stem, rest = _split(name, key)
                if rest and not another_number(stem, rest):
                    out.append((key, name, stem, rest))
    return sorted(out, key=lambda hit: -len(hit[0]))


def match_table(candidates: list[str], tables: dict[str, PinLimitTable]
                ) -> tuple[PinLimitTable, str] | None:
    """The table for a part known by ``candidates`` (its MPN field, value, …),
    and how it matched: ``'exact'`` on the MPN or an alias, else ``'prefix'``
    when a table's name begins the candidate and the rest is an order code
    (package, grade, reel) that :mod:`silkrein.core.mpn_suffix` knows. The
    longest such name wins, and a table's own MPN over another table's alias.
    Give the numbers as written: their punctuation tells suffixes apart.

    ``None`` can still mean that a table comes close: see :func:`near_table`."""
    index = _index(tables)
    for n in (normalize_mpn(c) for c in candidates):
        if n in index:
            return index[n], "exact"
    return next(((index[key], "prefix") for key, _, stem, rest in _beginnings(candidates, index)
                 if order_suffix(stem, rest)), None)


def near_table(candidates: list[str], tables: dict[str, PinLimitTable]) -> NearTable | None:
    """The table that would be the part's if its suffix were known, when
    :func:`match_table` finds none: ``LMV321`` for an ``LMV321AIDBVR``. It may be
    another die's, so its numbers must not clear anything."""
    if match_table(candidates, tables) is not None:
        return None
    index = _index(tables)
    return next((NearTable(index[key], name, rest)
                 for key, name, _, rest in _beginnings(candidates, index)), None)


def match_notes(parts: dict[str, list[str]], tables: Iterable[PinLimitTable], *,
                what: str = "pin-limit table", part: str = "part") -> list[str]:
    """One line per part whose table is only near (:func:`near_table`), and one that
    names the tables no part matched: a table that is loaded and not used looks like one
    that was checked. ``parts`` is ``{how a line calls it: its names}``."""
    tables = list(tables)
    keyed = {normalize_mpn(t.mpn): t for t in tables}
    used: set[str] = set()
    notes = []
    for ref, names in parts.items():
        hits = {normalize_mpn(t.mpn) for t in tables
                if match_table(names, {normalize_mpn(t.mpn): t})}
        used |= hits
        if not hits and (near := near_table(names, keyed)):
            used.add(normalize_mpn(near.table.mpn))
            notes.append(f"{ref}: the {what} of {near.table.mpn} is not confirmed for it: "
                         f"{near.why()}")
    idle = sorted({t.mpn for t in tables if normalize_mpn(t.mpn) not in used})
    if idle:
        notes.append(f"no {part} matches the {what}{'s' if len(idle) > 1 else ''} of "
                     f"{', '.join(idle)}: nothing was read from "
                     f"{'them' if len(idle) > 1 else 'it'}")
    return list(dict.fromkeys(notes))


# --------------------------------------------------------------------------
# rows → table
# --------------------------------------------------------------------------

def _tighter(a: float | dict | None, b: float | dict | None, upper: bool):
    """Of two bounds for one pin, the tighter when both are numbers; a number
    beats a relative bound only when it is the one already held."""
    if a is None:
        return b
    if b is None or not isinstance(a, float) or not isinstance(b, float):
        return a
    return min(a, b) if upper else max(a, b)


def table_from_rows(rows: list[dict], *, mpn: str, aliases: list[str] | None = None,
                    origin: str = "datasheet extraction (LLM)", detail: str = "",
                    notes: list[str] | None = None) -> PinLimitTable:
    """Expand an extraction's table rows into one entry per pin.

    ``rows`` are ``{table, parameter, pins: [{name, number}], min, max,
    measured_from, page}`` with ``table`` ``'absolute_maximum'`` or
    ``'recommended_operating'`` and each bound ``{volts, relative_to,
    cap_volts}`` or ``None``. A row naming several pins (``EN, PG``) applies
    to each; a pin named by two rows of one table keeps the tighter numbers,
    with a note. A row measured between two pins goes to ``pin_to_pin``. The
    result is unreviewed."""
    notes = list(notes or [])
    pins: dict[str, dict] = {}
    for row in rows:
        which = "abs_max" if row.get("table") == "absolute_maximum" else "recommended"
        lo, hi = _row_bound(row.get("min")), _row_bound(row.get("max"))
        if lo is None and hi is None:
            continue
        ref_from = str(row.get("measured_from") or "GND").strip()
        for p in row.get("pins") or []:
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            entry = pins.setdefault(name.upper(), {"name": name})
            if p.get("number") and str(p["number"]) not in entry.setdefault("numbers", []):
                entry["numbers"].append(str(p["number"]))
            if row.get("page"):
                entry["pages"] = sorted({*entry.get("pages", []), int(row["page"])})
            if not is_ground_name(ref_from):
                if which == "abs_max":
                    entry.setdefault("pin_to_pin", []).append(
                        {"from": ref_from, "min": lo, "max": hi})
                continue
            window = entry.setdefault(which, {"min": None, "max": None})
            if window["min"] is not None or window["max"] is not None:
                notes.append(f"{name}: two {which} rows; the tighter numbers are kept "
                             f"({row.get('parameter') or 'unnamed row'})")
            window["min"] = _tighter(window["min"], lo, upper=False)
            window["max"] = _tighter(window["max"], hi, upper=True)
    out = [_check_pin(e, mpn) for e in pins.values()]
    return PinLimitTable(mpn=mpn, pins=out, aliases=list(aliases or []), origin=origin,
                         detail=detail, reviewed=False, notes=notes)


def _row_bound(b: dict | None) -> float | dict | None:
    if not b:
        return None
    volts, rel, cap = b.get("volts"), b.get("relative_to"), b.get("cap_volts")
    if rel and str(rel).strip() and not is_ground_name(str(rel)):
        return {"ref": str(rel).strip(), "offset": float(volts or 0.0),
                "cap": None if cap is None else float(cap)}
    return None if volts is None else float(volts)
