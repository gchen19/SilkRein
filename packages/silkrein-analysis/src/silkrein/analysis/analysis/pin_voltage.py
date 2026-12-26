"""Per-component pin-voltage overlay (Phase 12c) and ERC tolerance check (Phase 13b).

Phase 12c: ``build_pin_voltage_overlay`` produces a dict
    ``{(ref, pin): PinVoltageEntry}``
describing each pin's voltage tolerance. Population tiers (in order of priority):

  1. **caller ``overrides``** — explicit per-(ref, pin) dicts supplied at call
     time (highest authority).
  2. **curated part table** — ``_PART_VOLTAGE_TABLE``, keyed by value-pattern
     substring. Covers a handful of very common families (STM32, BQ25622, …)
     where we know the IO-supply relationship without a datasheet fetch.
  3. **structural inference** — for every other pin, voltage tolerance is
     inferred from the rail it connects to: a ``power_in`` pin on ``+5V`` →
     v_nom=5.0, v_max=5.5 (10% headroom); a signal-kind pin's tolerance follows
     its component's primary-power-rail voltage. A window made from the pin's own
     rail says so in ``own_rail_bounds``: the check does not compare against it.

Phase 12c full (SR-3177): datasheet-derived population. When the caller passes
  ``pin_limits`` / ``pin_limits_dir`` (``kicad_mcp.pin_limits/1`` tables, made
  by :mod:`kicad_mcp.extraction.pin_limit_extractor` or by hand),
  ``_datasheet_populate`` replaces STRUCTURAL entries with the datasheet's
  abs-max / recommended limits (``source='datasheet'``). Curated and override
  entries are never replaced. No anthropic dependency or network call here.

Phase 13b: ``check_pin_voltage_tolerance`` walks every (ref, pin) in the
overlay, finds the driving voltage on the connected net, and flags pins where
the driver voltage exceeds v_max (error) or falls below v_min (warning).
"""
from __future__ import annotations

import re
from typing import Any, Optional, TypedDict

from silkrein.analysis.analysis.annotate import classify_pin_function as _classify_pin_function
from silkrein.analysis.analysis.annotate import infer_rail_voltage
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.graph import PinTags as _PinTags
from silkrein.analysis.analysis.pin_voltage_coverage import Coverage

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

class PinVoltageEntry(TypedDict, total=False):
    """Tolerance window and classification for a single pin.

    All voltages in volts (float). Fields:
      v_nom   — nominal operating voltage (may be None for truly generic pins).
      v_min   — minimum acceptable driving voltage (for power inputs; rarely flagged).
      v_max   — maximum safe input / supply voltage.
      kind    — 'power_in' | 'power_out' | 'ground' | 'io' | 'signal' | 'other'.
      source  — 'override' | 'curated_table' | 'structural' | 'datasheet'.

    A ``'datasheet'`` entry (SR-3177) also carries ``v_abs_min``, ``v_rec_min``,
    ``v_rec_max`` and ``datasheet`` (mpn, match, pin, pages, reviewed). ``match`` is
    ``'exact'``, ``'prefix'`` or ``'unconfirmed'`` (#695).

    ``own_rail_bounds`` names the bounds (``v_min``, ``v_max``) that were made from
    the voltage of the pin's own net (#698). They cannot judge that net, so the
    tolerance check does not use them.
    """
    v_nom: Optional[float]
    v_min: Optional[float]
    v_max: Optional[float]
    kind: str
    source: str
    v_abs_min: float | None
    v_rec_min: float | None
    v_rec_max: float | None
    datasheet: dict
    own_rail_bounds: list[str]


# ---------------------------------------------------------------------------
# Curated part table
# ---------------------------------------------------------------------------
# Structure:
#   _PART_VOLTAGE_TABLE[value_pattern_upper_substring] = list of per-pin specs:
#       {"pin_name_re": compiled regex matching pin name/function,
#        "v_nom", "v_min", "v_max", "kind"}
#
# This table is intentionally narrow — only parts that appear in solar_charger
# or are very common.  Extend as needed; the structural fallback handles the rest.

_PinSpec = dict[str, Any]

_PART_VOLTAGE_TABLE: dict[str, list[_PinSpec]] = {
    # STM32 MCUs: digital I/O is CMOS 3.3V VDD-tolerant by default.
    # VDD pins are 3.3V; VDDA (analog) also 3.3V.
    # 5V-tolerant I/O pins exist per STM32 family; we conservatively keep 3.6V max.
    "STM32": [
        {"pin_name_re": re.compile(r"^(VDD|VDDA|VDDIO\d*)$", re.I),
         "v_nom": 3.3, "v_min": 2.0, "v_max": 3.6, "kind": "power_in"},
        {"pin_name_re": re.compile(r"^P[A-Z]\d+$", re.I),
         "v_nom": None, "v_min": -0.3, "v_max": 4.0, "kind": "io"},
    ],
    # BQ25622 battery charger (TI): logic interface is VBUS-domain but
    # signalling pins (SDA, SCL, INT, STAT, etc.) are 3V3-compatible up to 5.5V.
    "BQ25622": [
        {"pin_name_re": re.compile(r"^(VBUS|VAC)$", re.I),
         "v_nom": 5.0, "v_min": 3.5, "v_max": 14.5, "kind": "power_in"},
        {"pin_name_re": re.compile(r"^(VSYS|SYS|BAT)$", re.I),
         "v_nom": 3.7, "v_min": 2.5, "v_max": 8.5, "kind": "power_out"},
        # I2C + interrupt pins are logic-level, specified as 0–5.5V.
        {"pin_name_re": re.compile(r"^(SDA|SCL|INT|STAT|PG|ISET|TS)$", re.I),
         "v_nom": 3.3, "v_min": -0.1, "v_max": 5.5, "kind": "io"},
    ],
    # TPS61235P boost converter: VIN is battery, VOUT is 5V.
    "TPS61235": [
        {"pin_name_re": re.compile(r"^(VIN|IN)$", re.I),
         "v_nom": 3.7, "v_min": 2.0, "v_max": 5.5, "kind": "power_in"},
        {"pin_name_re": re.compile(r"^(VOUT|OUT)$", re.I),
         "v_nom": 5.0, "v_min": 0.0, "v_max": 6.5, "kind": "power_out"},
        {"pin_name_re": re.compile(r"^EN$", re.I),
         "v_nom": None, "v_min": -0.3, "v_max": 6.0, "kind": "io"},
    ],
    # MAX38641 LDO (Maxim): 5.5V input, 3.3V output.
    "MAX38641": [
        {"pin_name_re": re.compile(r"^(IN|VIN)$", re.I),
         "v_nom": 5.0, "v_min": 1.7, "v_max": 5.5, "kind": "power_in"},
        {"pin_name_re": re.compile(r"^(OUT|VOUT)$", re.I),
         "v_nom": 3.3, "v_min": 0.0, "v_max": 5.5, "kind": "power_out"},
        {"pin_name_re": re.compile(r"^(EN|SEL)$", re.I),
         "v_nom": None, "v_min": -0.3, "v_max": 5.5, "kind": "io"},
    ],
    # Generic 3.3V LDO (LDO keyword)
    "LDO": [
        {"pin_name_re": re.compile(r"^(IN|VIN)$", re.I),
         "v_nom": 5.0, "v_min": 1.5, "v_max": 6.0, "kind": "power_in"},
        {"pin_name_re": re.compile(r"^(OUT|VOUT|GND)$", re.I),
         "v_nom": 3.3, "v_min": 0.0, "v_max": 5.0, "kind": "power_out"},
    ],
}

# Headroom fraction applied to structural power-rail inference for v_max.
# v_max = v_nom * (1 + _RAIL_HEADROOM).  Conservative 10% overvoltage tolerance.
_RAIL_HEADROOM = 0.10
# Undershoot: v_min = v_nom * (1 - _RAIL_UNDERSHOOT) for power_in pins.
_RAIL_UNDERSHOOT = 0.15


# ---------------------------------------------------------------------------
# Datasheet population (SR-3177)
# ---------------------------------------------------------------------------

def _part_names(comp: dict) -> list[str]:
    """What a component may be cached under: its MPN fields, then its value."""
    from silkrein.core.pin_limits import MPN_PROPERTIES
    props = comp.get("properties") or {}
    names = [comp.get("mpn"), *(props.get(k) for k in MPN_PROPERTIES), comp.get("value")]
    return [str(n) for n in names if n and str(n).strip() not in ("", "~")]


def _limit_tables(pin_limits, pin_limits_dir) -> tuple[dict, list[str]]:
    """``{normalised MPN: PinLimitTable}`` from a cache dir and/or the tables
    passed in (a dict, or a list of tables / files); passed ones win."""
    from silkrein.core import pin_limits as PL
    tables, problems = ({}, []) if pin_limits_dir is None else PL.load_cache_dir(pin_limits_dir)
    items = pin_limits.values() if isinstance(pin_limits, dict) else (pin_limits or [])
    for item in items:
        try:
            t = item if isinstance(item, PL.PinLimitTable) else PL.load_limits_json(item)
        except PL.PinLimitError as e:
            problems.append(str(e))
            continue
        tables[PL.normalize_mpn(t.mpn)] = t
    return tables, problems


def table_notes(graph: NetGraph, tables: dict) -> list[str]:
    """The parts whose table is not confirmed to be theirs, and the tables that matched
    no part."""
    from silkrein.core.pin_limits import match_notes
    return match_notes({ref: _part_names(comp or {}) for ref, comp in graph.components.items()},
                       tables.values())


def _limit_for_pin(table, pin_name: str, pin: str) -> dict | None:
    """The table's entry for a pin: by name (any ``/``-separated alias), else —
    only when the netlist gives the pin no name — by number."""
    from silkrein.core.pin_limits import name_tokens
    tokens = name_tokens(pin_name)
    if tokens:
        exact = [e for e in table.pins if e["name"].upper() in tokens]
        loose = [e for e in table.pins if name_tokens(e["name"]) & tokens]
        hits = exact or loose
        return hits[0] if len(hits) == 1 or exact else None
    by_num = [e for e in table.pins if pin in (e.get("numbers") or [])]
    return by_num[0] if len(by_num) == 1 else None


def _supply_voltage(graph: NetGraph, ref: str, names: dict[str, str],
                    supply: str) -> float | None:
    """The nominal voltage on the net of ``ref``'s pin named ``supply`` (the
    lowest, when several such pins sit on different rails); 0 for ground."""
    from silkrein.core.pin_limits import is_ground_name, name_tokens
    if is_ground_name(supply):
        return 0.0
    want = name_tokens(supply)
    volts = []
    for pin, name in names.items():
        if not (name_tokens(name) & want):
            continue
        net = graph.net_of(ref, pin)
        ntags = graph.net_tags.get(net) if net else None
        if ntags is not None and ntags.voltage_nominal_v is not None:
            volts.append(ntags.voltage_nominal_v)
    return min(volts) if volts else None


def _bound(window: dict | None, key: str, resolve) -> float | None:
    return None if not window else resolve(window.get(key), upper=(key == "max"))


def _datasheet_entry(graph: NetGraph, ref: str, names: dict[str, str],
                     base: PinVoltageEntry, limit: dict) -> tuple[PinVoltageEntry | None, str]:
    """The datasheet-backed entry for one pin, or ``(None, reason)`` when the
    abs-max upper bound cannot be resolved (it is relative to a supply whose
    voltage is unknown, or absent) — that pin stays structural."""
    from silkrein.core.pin_limits import resolve_bound

    def resolve(bound, *, upper):
        ref_v = (_supply_voltage(graph, ref, names, bound["ref"])
                 if isinstance(bound, dict) else None)
        return resolve_bound(bound, ref_v, upper=upper)

    abs_w, rec_w = limit.get("abs_max"), limit.get("recommended")
    v_max = _bound(abs_w, "max", resolve)
    if v_max is None:
        why = ("abs-max upper bound is relative to a supply whose voltage is unknown"
               if abs_w and isinstance(abs_w.get("max"), dict) else "no abs-max upper bound")
        return None, why
    v_abs_min, v_rec_min = _bound(abs_w, "min", resolve), _bound(rec_w, "min", resolve)
    v_min = (v_rec_min if base.get("kind") == "power_in" and v_rec_min is not None
             else v_abs_min)
    entry = PinVoltageEntry(**base)
    entry["v_max"] = v_max
    if v_min is not None:
        entry["v_min"] = v_min
    _bounds_given(entry, {"v_max"} if v_min is None else {"v_min", "v_max"})
    entry["v_abs_min"] = v_abs_min
    entry["v_rec_min"] = v_rec_min
    entry["v_rec_max"] = _bound(rec_w, "max", resolve)
    entry["source"] = "datasheet"
    return entry, ""


def _clears_a_finding(graph: NetGraph, ref: str, pin: str, base: PinVoltageEntry,
                      entry: PinVoltageEntry) -> bool:
    """Would ``entry`` pass a voltage that ``base`` flags? A table that may be another
    part's (#695) can add a finding, and must not take one away."""
    net = graph.net_of(ref, pin)
    volts = _driving_voltage_on_net(graph, net) if net else None

    def flagged(e: PinVoltageEntry) -> bool:
        low, high = e.get("v_min"), e.get("v_max")
        return (high is not None and volts > high + 1e-9) or (
            e.get("kind") == "power_in" and low is not None and volts < low - 1e-9)

    return volts is not None and flagged(base) and not flagged(entry)


def _datasheet_populate(
    graph: NetGraph,
    entries: dict[tuple[str, str], PinVoltageEntry],
    pin_limits=None,
    pin_limits_dir=None,
) -> dict:
    """Fill ``entries`` from datasheet pin limits (Phase 12c full, SR-3177).

    ``pin_limits`` is ``{mpn: PinLimitTable}`` or a list of tables / paths to
    ``kicad_mcp.pin_limits/1`` files; ``pin_limits_dir`` is a cache directory
    of such files (:mod:`kicad_mcp.pin_limits`). With neither, nothing
    changes. Only entries whose ``source`` is ``'structural'`` are replaced —
    a curated or caller-override entry is never touched. A part is matched by
    its MPN property or value; a pin by name. ``v_max`` becomes the abs-max
    upper bound, resolved against the voltage of the supply pin a relative
    limit names (``VDD + 0.3 V``); when that voltage is unknown the pin stays
    structural. ``v_min`` is the recommended minimum for a ``power_in`` pin
    and the abs-max minimum otherwise.

    A table whose number begins the part's with a remainder that is no known order
    code may be another part's (#695). It is used where it clears no finding, its
    entries say ``match: 'unconfirmed'``, and ``notes`` names it.

    Pure: reads local files only, no network. Returns a report
    ``{applied, skipped, parts, problems, notes}``; ``notes`` also names the tables
    that matched no part.
    """
    report: dict = {"applied": [], "skipped": [], "parts": {}, "problems": [], "notes": []}
    if pin_limits is None and pin_limits_dir is None:
        return report
    from silkrein.core.pin_limits import match_table, near_table
    tables, report["problems"] = _limit_tables(pin_limits, pin_limits_dir)
    if not tables:
        return report
    report["notes"] = table_notes(graph, tables)
    names_by_ref: dict[str, dict[str, str]] = {}
    for nodes in graph.nets.values():
        for node in nodes:
            names_by_ref.setdefault(node["ref"], {})[str(node["pin"])] = (
                _normalize_pin_name(node.get("pinfunction")))
    for (ref, pin), base in list(entries.items()):
        if base.get("source") != "structural" or ref not in graph.components:
            continue
        part = _part_names(graph.components[ref])
        hit = match_table(part, tables)
        if hit is None and (near := near_table(part, tables)):
            hit = near.table, "unconfirmed"
        if hit is None:
            continue
        table, how = hit
        report["parts"][ref] = {"mpn": table.mpn, "match": how}
        names = names_by_ref.get(ref, {})
        limit = _limit_for_pin(table, names.get(pin, ""), pin)
        if limit is None:
            report["skipped"].append({"ref": ref, "pin": pin, "reason": "pin not in table"})
            continue
        entry, why = _datasheet_entry(graph, ref, names, base, limit)
        if entry is not None and how == "unconfirmed" and _clears_a_finding(
                graph, ref, pin, base, entry):
            entry, why = None, "the table is not confirmed for this part, and clears a finding"
        if entry is None:
            report["skipped"].append({"ref": ref, "pin": pin, "reason": why})
            continue
        entry["datasheet"] = {"mpn": table.mpn, "match": how, "pin": limit["name"],
                              "pages": limit.get("pages", []), "reviewed": table.reviewed}
        entries[(ref, pin)] = entry
        report["applied"].append((ref, pin))
    return report


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _bounds_given(entry: PinVoltageEntry, bounds) -> None:
    """``bounds`` of ``entry`` now come from a rating: they are no longer its own rail's."""
    left = [b for b in entry.pop("own_rail_bounds", []) if b not in bounds]
    if left:
        entry["own_rail_bounds"] = left


def _primary_rail_voltage(graph: NetGraph, ref: str) -> Optional[float]:
    """Return the nominal voltage of the component's primary power rail.

    Mirrors the logic in checks._primary_power_rail_per_component but returns
    the voltage directly. A negative rail (one the caller gave) is no logic level.
    """
    for (r, pin), tags in graph.pin_tags.items():
        if r != ref:
            continue
        if tags.function != "power_in":
            continue
        net = graph.net_of(ref, pin)
        if net is None:
            continue
        ntags = graph.net_tags.get(net)
        if ntags is None or ntags.voltage_nominal_v is None:
            continue
        if ntags.voltage_nominal_v >= 0:
            return ntags.voltage_nominal_v
    return None


def _lookup_curated(value: str, pin_name: str) -> Optional[_PinSpec]:
    """Return the first curated spec that matches value × pin_name, or None."""
    v_upper = value.upper()
    for pattern_key, specs in _PART_VOLTAGE_TABLE.items():
        if pattern_key not in v_upper:
            continue
        for spec in specs:
            if spec["pin_name_re"].match(pin_name):
                return spec
    return None


def _normalize_pin_name(pinfunction: Optional[str]) -> str:
    """Strip trailing _<digits> suffix (KiCad pin numbering)."""
    if not pinfunction:
        return ""
    return re.sub(r"_\d+$", "", pinfunction)


def _structural_entry(
    kind: str,
    rail_voltage: Optional[float],
) -> PinVoltageEntry:
    """Build a structural PinVoltageEntry from kind + nominal rail voltage."""
    if rail_voltage is None:
        return PinVoltageEntry(
            v_nom=None, v_min=None, v_max=None,
            kind=kind, source="structural",
        )
    if kind == "power_in":
        return PinVoltageEntry(
            v_nom=rail_voltage,
            v_min=round(rail_voltage * (1 - _RAIL_UNDERSHOOT), 3),
            v_max=round(rail_voltage * (1 + _RAIL_HEADROOM), 3),
            kind=kind, source="structural",
        )
    if kind == "power_out":
        return PinVoltageEntry(
            v_nom=rail_voltage, v_min=0.0,
            v_max=round(rail_voltage * (1 + _RAIL_HEADROOM), 3),
            kind=kind, source="structural",
        )
    # io / signal: tolerance follows component's supply rail
    return PinVoltageEntry(
        v_nom=rail_voltage,
        v_min=-0.3,
        v_max=round(rail_voltage * (1 + _RAIL_HEADROOM), 3),
        kind=kind, source="structural",
    )


# ---------------------------------------------------------------------------
# Public API: build_pin_voltage_overlay
# ---------------------------------------------------------------------------

def build_pin_voltage_overlay(
    graph: NetGraph,
    overrides: Optional[dict[tuple[str, str], dict]] = None,
    *,
    pin_limits=None,
    pin_limits_dir=None,
    report: dict | None = None,
) -> dict[tuple[str, str], PinVoltageEntry]:
    """Build the per-component pin-voltage overlay for all non-passive pins.

    Parameters
    ----------
    graph:
        Annotated ``NetGraph`` (must have had ``annotate(graph)`` called).
    overrides:
        Optional ``{(ref, pin): dict}`` of caller-supplied pin specs. Keys
        not present in the graph are silently ignored. The dict values are
        merged over any structurally- or curately-inferred entry, and
        ``source`` is set to ``'override'``.
    pin_limits, pin_limits_dir:
        Optional datasheet pin limits (SR-3177) — tables or a cache directory of
        ``kicad_mcp.pin_limits/1`` files; see :func:`_datasheet_populate`.
        They replace structural entries only.
    report:
        A dict to fill with what became of the tables: what
        :func:`_datasheet_populate` returns.

    Returns
    -------
    dict mapping ``(ref, pin_str) → PinVoltageEntry``.
    """
    entries: dict[tuple[str, str], PinVoltageEntry] = {}

    # Build a (ref, pin) → node index for fast lookup so we can resolve
    # pinfunction + pintype for every pin regardless of whether pin_tags exists.
    _pin_node: dict[tuple[str, str], dict] = {}
    for nodes in graph.nets.values():
        for node in nodes:
            key = (node["ref"], str(node["pin"]))
            if key not in _pin_node:
                _pin_node[key] = node

    for ref, comp in graph.components.items():
        # Connectors are structural but their pin voltages are set by the
        # driving circuit; skip them to avoid noise.
        if ref.startswith("J"):
            continue

        value = comp.get("value") or ""
        primary_v = _primary_rail_voltage(graph, ref)

        # Collect all (pin, ptags) for this ref — from pin_tags AND from
        # net nodes (for pins that didn't get a PinTags entry at annotate time,
        # e.g. input-type GPIO pins).
        pin_items: dict[str, object] = {}
        for (r, pin), ptags in graph.pin_tags.items():
            if r == ref:
                pin_items[pin] = ptags
        # Also add any net-attached pins not already in pin_tags.
        for (r, pin), node in _pin_node.items():
            if r != ref or pin in pin_items:
                continue
            # Try to classify from pinfunction/pintype.
            fn = _classify_pin_function(node.get("pinfunction"), node.get("pintype"))
            pin_items[pin] = _PinTags(function=fn, sources={"function": "inferred"})

        for pin, ptags in pin_items.items():
            fn = ptags.function or "other"
            pin_name = _normalize_pin_name(
                _pin_node.get((ref, pin), {}).get("pinfunction")
            )

            # --- tier 2: curated table lookup ---
            curated = _lookup_curated(value, pin_name) if pin_name else None
            if curated is not None:
                entries[(ref, pin)] = PinVoltageEntry(
                    v_nom=curated["v_nom"],
                    v_min=curated["v_min"],
                    v_max=curated["v_max"],
                    kind=curated["kind"],
                    source="curated_table",
                )
                continue

            # --- tier 3: structural inference ---
            # Determine the connected net's voltage for this pin.
            # Prefer the net's nominal voltage (if it's a power rail),
            # else fall back to the component's primary supply rail.
            ntags = graph.net_tags.get(graph.net_of(ref, pin) or "")
            own_rail_v = None if ntags is None else ntags.voltage_nominal_v
            net_voltage: Optional[float] = own_rail_v or primary_v

            # Map function to kind string.
            kind_map = {
                "power_in": "power_in",
                "power_out": "power_out",
                "ground": "ground",
                "enable": "io",
                "reset": "io",
                "power_good": "io",
                "clock_in": "io",
                "clock_out": "io",
                "digital_io": "io",
                "nc": "other",
            }
            kind = kind_map.get(fn, "signal")

            entries[(ref, pin)] = entry = _structural_entry(kind, net_voltage)
            if own_rail_v:
                entry["own_rail_bounds"] = ["v_min", "v_max"]

    # --- tier 1: caller overrides (highest priority) ---
    if overrides:
        for key, spec in overrides.items():
            ref, pin = key
            if ref not in graph.components:
                continue
            base = entries.get(key, PinVoltageEntry(
                v_nom=None, v_min=None, v_max=None, kind="other", source="override",
            ))
            merged: PinVoltageEntry = {**base, **spec, "source": "override"}
            _bounds_given(merged, spec)
            entries[key] = merged

    # SR-3177: datasheet-derived limits replace structural guesses only.
    found = _datasheet_populate(graph, entries, pin_limits, pin_limits_dir)
    if report is not None:
        report.update(found)

    return entries


# ---------------------------------------------------------------------------
# Public API: check_pin_voltage_tolerance
# ---------------------------------------------------------------------------

def check_pin_voltage_tolerance(
    graph: NetGraph,
    overlay: dict[tuple[str, str], PinVoltageEntry],
    *,
    bidirectional_as_warning: bool = True,
    small_gap_threshold_v: float = 0.3,
) -> dict:
    """Flag pins driven outside their voltage-tolerance window.

    For each pin in ``overlay``:
      - Determine the *driving voltage* on the connected net: the highest
        nominal voltage from any power/ground rail connected to that net
        (for power nets: ``voltage_nominal_v``; for signal nets pulled up to a
        rail: ``effective_voltage_v`` if set).
      - If driving voltage > pin's ``v_max`` → flag.
      - If pin has ``v_min`` and driving voltage < ``v_min`` (and pin is
        ``power_in``) → flag (under-voltage warning).
      - Skip pins where the overlay has no ``v_max`` (unknown tolerance), and
        bounds made from the voltage of the pin's own net (``own_rail_bounds``):
        rail + 10 % holds at any rail voltage, so it judges nothing (#698).
      - Ground, power-output and unclassed (``other``) pins are not checked;
        each one is named in ``skipped_by_class``.
      - Bidirectional buses (I²C/SPI/SWD) and gaps ≤ ``small_gap_threshold_v``
        are downgraded to warnings (consistent with ``check_voltage_mismatch``).

    Returns
    -------
    dict with:
      ``violation_count``, ``warning_count``,
      ``violations`` (list of records), ``warnings`` (list of records),
      ``skipped_by_class_count``, ``skipped_by_class`` (``ref``, ``pin``,
      ``net``, ``kind``, ``v_max``, ``driving_v`` of each pin left out because
      of its class),
      ``compared`` (pins whose upper limit was compared), ``not_compared``,
      ``not_compared_by_reason`` (``{reason: {count, meaning}}``),
      ``self_referential`` (those of them whose only limit came from their own
      rail), ``not_assessed`` (``ref``, ``pin``, ``net``, ``kind``,
      ``driving_v``, ``reason`` of each pin of a checked class not compared) and
      ``undecided_outputs`` (pins that are outputs by name only; one above a
      datasheet limit is also a warning, whichever way it works).

    Each violation or warning contains: ``ref``, ``pin``, ``net``, ``kind``,
    ``v_max_allowed``, ``driving_v``, ``excess_v``, ``severity``,
    ``reason``, ``suggested_fix``, ``overlay_source``.
    """
    violations: list[dict] = []
    warnings: list[dict] = []
    skipped: list[dict] = []
    coverage = Coverage(graph)

    for (ref, pin), entry in overlay.items():
        own = entry.get("own_rail_bounds", ())
        v_max = entry.get("v_max")
        v_min = None if "v_min" in own else entry.get("v_min")
        kind = entry.get("kind", "other")
        source = entry.get("source", "structural")

        if kind in ("ground", "power_out", "other"):
            # Ground and power-output pins are driven by the component itself —
            # checking an external-driver limit against them is meaningless here. Say which
            # pins those are: a wrong class would otherwise read as a pass.
            skipped.append(_class_skip(graph, ref, pin, entry))
            if coverage.skipped_class(skipped[-1], entry):
                record = _over_voltage_record(skipped[-1], source)
                record["severity"] = "warning"
                warnings.append(record)
            continue

        net = graph.net_of(ref, pin)
        driving_v = None if net is None else _driving_voltage_on_net(graph, net)
        upper_known = coverage.pin(ref, pin, entry, driving_v)
        if driving_v is None:
            continue  # unresolved rail — can't make a finding

        # --- over-voltage check ---
        if upper_known and driving_v > v_max + 1e-9:
            # Check whether this is a bidirectional/bus signal.
            ntags = graph.net_tags.get(net)
            is_bidi = ntags and ntags.signal_class in ("i2c", "spi", "swd", "status")
            record = _over_voltage_record(
                {"ref": ref, "pin": pin, "net": net, "kind": kind, "v_max": v_max,
                 "driving_v": driving_v}, source)
            small_gap = record["excess_v"] <= small_gap_threshold_v

            if small_gap or (bidirectional_as_warning and is_bidi):
                record["severity"] = "warning"
                warnings.append(record)
            else:
                record["severity"] = "error"
                violations.append(record)

        # --- under-voltage check (power_in only) ---
        if kind == "power_in" and v_min is not None and driving_v < v_min - 1e-9:
            deficit = round(v_min - driving_v, 3)
            record = {
                "ref": ref,
                "pin": pin,
                "net": net,
                "kind": kind,
                "v_min_required": v_min,
                "driving_v": driving_v,
                "deficit_v": deficit,
                "overlay_source": source,
                "severity": "warning",
                "reason": (
                    f"power_in pin {ref}.{pin} on net '{net}' has v_min={v_min}V "
                    f"but net nominal voltage is only {driving_v}V (deficit {deficit}V)"
                ),
                "suggested_fix": (
                    "Check whether the supply rail voltage is correct. "
                    "If this is a variable-voltage rail (battery, VSYS), "
                    "verify the datasheet's minimum operating voltage is met."
                ),
            }
            warnings.append(record)

    return {
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations": violations,
        "warnings": warnings,
        "skipped_by_class_count": len(skipped),
        "skipped_by_class": skipped,
        **coverage.result(overlay),
    }


def _over_voltage_record(at: dict, source: str) -> dict:
    """The finding for a pin above its limit; ``at`` has the keys of :func:`_class_skip`."""
    excess = round(at["driving_v"] - at["v_max"], 3)
    return {
        "ref": at["ref"], "pin": at["pin"], "net": at["net"], "kind": at["kind"],
        "v_max_allowed": at["v_max"],
        "driving_v": at["driving_v"],
        "excess_v": excess,
        "overlay_source": source,
        "reason": (
            f"pin {at['ref']}.{at['pin']} ({at['kind']}) on net '{at['net']}' has "
            f"v_max={at['v_max']}V but net is driven at {at['driving_v']}V (+{excess}V)"
        ),
        "suggested_fix": (
            "Verify the driving rail's voltage is correct for this pin. "
            "If intentional, add a series resistor or level shifter, "
            "or update the overlay with an explicit override."
        ),
    }


def _class_skip(graph: NetGraph, ref: str, pin: str, entry: PinVoltageEntry) -> dict:
    """The record of a pin the tolerance check left out because of its class."""
    net = graph.net_of(ref, pin)
    return {
        "ref": ref, "pin": pin, "net": net, "kind": entry.get("kind", "other"),
        "v_max": entry.get("v_max"),
        "driving_v": None if net is None else _driving_voltage_on_net(graph, net),
    }


def _driving_voltage_on_net(graph: NetGraph, net: str) -> Optional[float]:
    """Return the nominal voltage actively driving this net.

    Priority:
      1. Net's own ``voltage_nominal_v`` — set when the net IS a named power
         rail (e.g. ``+5V``, ``+3V0``).
      2. Net's ``effective_voltage_v`` — pull-up-derived logic swing (Phase 12a).

    Returns None for signal nets with no resolved voltage.

    Rationale for not falling back to endpoint component supply voltages:
    A signal net endpoint like U5 (TPS25810, powered from +5V) does NOT mean
    the signal swings at 5V — its I/O voltage may be set by a separate 3.3V
    IOVDD pin. Using the component's highest supply voltage would produce
    systematic false positives on every signal pin connected to a 5V-powered
    chip.  The check_pin_voltage_tolerance caller skips pins with driving_v=None,
    keeping only findings that can be resolved from the rail topology.
    """
    ntags = graph.net_tags.get(net)
    if ntags is None:
        return None

    # Case 1: the net itself is a power rail.
    if ntags.voltage_nominal_v is not None:
        return ntags.voltage_nominal_v

    # Case 2: pulled signal — effective voltage set by pull-up rail.
    if ntags.effective_voltage_v is not None:
        return ntags.effective_voltage_v

    return None
