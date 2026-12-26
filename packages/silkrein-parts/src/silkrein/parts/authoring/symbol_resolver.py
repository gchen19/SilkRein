"""Phase 11e — generic placeholder symbols -> real stock KiCad symbols.

Phase 11c resolves a part to a concrete MPN; 11d swaps its generic catalog
land for the real ``.kicad_mod``. But the *schematic* symbol is still a
placeholder: ``pcb_writer.default_symbol_for`` maps every multi-pin package to
a pin-count-matched ``Connector_Generic:Conn_01xNN`` black box, and every
unrecognized ref prefix to ``Device:R``. This module closes that gap for the
symbol the way 11d closed it for the footprint.

Why it matters beyond cosmetics: the Layer-2 motif recognizers classify pins by
``SymbolCatalog.pin_name`` / ``pin_type``. A ``Conn_01x08`` has eight *unnamed,
all-passive* pins, so ``_opamp_role`` returns None for every pin, every op-amp
recognizer silently returns zero matches, and the design falls back to generic
placement. Measured on the ``motif_test`` AFE spec: 1 of 33 recognizers fires
with ``Conn_01x08`` op-amps, 4 of 33 with real ones.

Design choices (mirroring :mod:`footprint_resolver`, which worked for 11d):
  - ``match_fn`` is injectable, so the resolver is unit-testable with a fake
    matcher — no disk, no network. The default binds the existing
    :mod:`footprints.kicad_builtin` index (22k stock symbols, wildcard-aware,
    ``lru_cache``d) — the same matcher ``generate_part`` uses as its Tier 1.5.
  - **Offline and free.** Stock KiCad libraries only; no vendor fetch, no
    credentials, no API cost. Vendor ``.kicad_sym`` (via ``FetchResult.
    symbol_path``) and ``generate_part``-built symbols are a later tier.
  - Per-part GRACEFUL FALLBACK to today's placeholder, always with a logged
    reason — no silent substitution. Mirrors ``FootprintReport.fallback``.
  - **Never substitutes a different part.** If the matched symbol is
    multi-unit, that is reported as a warning, not fixed by picking another
    MPN — changing the symbol must not silently change the BOM.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# A matcher is any callable ``(query: str)`` returning a KiCad ``lib_id``
# ("Amplifier_Operational:OPA196xD") or None; ``(lib_id, warning)`` when the
# match does not prove the part (#576).
MatchFn = Callable[[str], "str | tuple[str, str] | None"]

# Part ``type`` values that denote a two-pin passive. Mirrors
# ``footprint_resolver._PASSIVE_CLASSES`` so the two resolvers agree on what
# counts as an IC.
_PASSIVE_CLASSES = {
    "capacitor", "resistor", "inductor", "diode", "led",
    "thermistor", "ferrite", "crystal", "fuse",
}

# Ref prefix -> stock Device symbol, for parts whose ``type`` is absent.
#
# NOTE (issue SR-407): this map must return None on an unknown prefix. The
# legacy ``pcb_writer.default_symbol_for`` catch-alls anything unrecognized to
# ``Device:R``, which silently turns ICs into resistors — three corpus ICs
# resolve that way today. A resolver that guesses is worse than one that
# declines, because a wrong symbol is indistinguishable from a right one
# downstream.
_PASSIVE_SYMBOL_BY_REF_PREFIX: dict[str, str] = {
    "R": "Device:R",
    "C": "Device:C",
    "L": "Device:L",
    "D": "Device:D",
}

# A query shorter than this can't discriminate a part family — the underlying
# matcher applies the same floor (``mpn_match``).
_MIN_QUERY_LEN = 3

# Values that are a quantity, not a part number ("10uF", "4.7k", "100nF").
# Searching the stock index for these produces confident nonsense, so ICs whose
# only identifier is a value like this are declined rather than guessed.
_QUANTITY_RE = re.compile(
    r"^\s*\d+(\.\d+)?\s*(([pnumkKMG]|[mM]eg)?([FfHhΩ]|[Oo]hm|R|k|K|M)?)\s*%?\s*$"
)


def _is_ic(part: dict) -> bool:
    """True when ``part`` is not a two-pin passive.

    Prefers the declared ``type``. Hand-authored specs frequently omit it, so
    an absent type falls back to the ref prefix — ``R1``/``C2``/``L3``/``D4``
    are passives, everything else is treated as an IC. An unknown prefix with
    no type is an IC, which is the safe direction: an IC that fails to match is
    reported as a fallback, whereas a misclassified passive would be silently
    assigned ``Device:R``.
    """
    ptype = (part.get("type") or "").strip().lower()
    if ptype:
        return ptype not in _PASSIVE_CLASSES
    ref = (part.get("ref") or "").strip()
    prefix = ref[0].upper() if ref else ""
    return prefix not in _PASSIVE_SYMBOL_BY_REF_PREFIX


def _passive_symbol(part: dict) -> Optional[str]:
    """Stock ``Device:*`` lib_id for a two-pin passive, or None if unknown.

    Prefers the declared ``type``; falls back to the ref prefix. Returns None
    rather than guessing — see the note on ``_PASSIVE_SYMBOL_BY_REF_PREFIX``.
    """
    ptype = (part.get("type") or "").strip().lower()
    by_type = {
        "resistor": "Device:R", "capacitor": "Device:C",
        "inductor": "Device:L", "diode": "Device:D", "led": "Device:LED",
        "crystal": "Device:Crystal", "fuse": "Device:Fuse",
        "ferrite": "Device:FerriteBead", "thermistor": "Device:R",
    }
    if ptype in by_type:
        return by_type[ptype]
    ref = (part.get("ref") or "").strip()
    prefix = ref[0].upper() if ref else ""
    return _PASSIVE_SYMBOL_BY_REF_PREFIX.get(prefix)


def _looks_like_quantity(value: str) -> bool:
    """True when ``value`` reads as a component quantity, not a part number."""
    return bool(_QUANTITY_RE.match(value or ""))


def _query_for(part: dict) -> tuple[Optional[str], Optional[str]]:
    """Identifier to search the stock index with, plus its provenance.

    Prefers an 11c-resolved ``mpn``; falls back to ``value``, which is where a
    hand-authored spec usually carries the part number ("OPA2196"). Returns
    ``(None, reason)`` when there is nothing searchable.
    """
    mpn = (part.get("mpn") or "").strip()
    if mpn:
        return mpn, "mpn"
    value = (part.get("value") or "").strip()
    if not value:
        return None, "no MPN and no value to search on"
    if _looks_like_quantity(value):
        return None, f"value {value!r} is a quantity, not a part number"
    if len(value) < _MIN_QUERY_LEN:
        return None, f"value {value!r} too short to match on"
    return value, "value"


def _default_match_fn() -> MatchFn:
    """Bind the stock-library matcher from :mod:`footprints.kicad_builtin`.

    Reuses the existing cached index + matcher rather than re-implementing
    enumeration; ``kicad_builtin`` is the only module in the tree that
    enumerates stock symbols. A family match (``NE555PWR`` found as ``NE555P``)
    is what ``generate_part`` takes no footprint from; here the symbol is kept
    and the report says what it was matched to (#576).
    """
    from silkrein.parts.footprints import kicad_builtin

    def match(query: str) -> str | tuple[str, str] | None:
        roots = kicad_builtin._symbol_roots()
        key = roots if isinstance(roots, tuple) else tuple(str(r) for r in roots)
        found = kicad_builtin.match_stock(kicad_builtin._build_index(key), query)
        if found is None or found.how.proven:
            return found.lib_id if found else None
        packages = ", ".join(
            f"{c['lib_id']} = {c['footprint_id']}" for c in found.candidate_packages())
        return found.lib_id, (
            f"{found.lib_id} matches {query!r} by family only, not by its full order "
            f"code: check the pin numbers against the ordered package"
            + (f" (stock candidates: {packages})" if packages else ""))

    return match


# --- reporting -------------------------------------------------------------


@dataclass
class SymbolChoice:
    """One part resolved to a real stock symbol, for the review gate."""
    ref: str
    lib_id: str
    query: str                 # the identifier matched on
    query_source: str          # "mpn" | "value" | "passive-class" | "explicit"
    unit_count: int = 1
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "lib_id": self.lib_id,
            "query": self.query, "query_source": self.query_source,
            "unit_count": self.unit_count, "warnings": self.warnings,
        }


@dataclass
class SymbolReport:
    """What the symbol resolver did, per part."""
    resolved: list[SymbolChoice] = field(default_factory=list)
    fallback: list[dict] = field(default_factory=list)  # {ref, query, reason}

    @property
    def ok(self) -> bool:
        # Mirrors FootprintReport.ok: "nothing fell back". A partial resolve is
        # still a usable schematic; the caller decides what to do about it.
        return not self.fallback

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "resolved": [c.to_dict() for c in self.resolved],
            "fallback": self.fallback,
            "resolved_count": len(self.resolved),
            "fallback_count": len(self.fallback),
        }


# --- top-level resolver ----------------------------------------------------


def resolve_circuit_symbols(
    circuit: dict,
    *,
    match_fn: Optional[MatchFn] = None,
    resolve_passives: bool = True,
    warn_multi_unit: bool = True,
) -> tuple[dict, SymbolReport]:
    """Resolve each part to a real stock KiCad symbol; rewrite ``symbol``.

    ``circuit`` is the 11c-annotated ``to_spec_dict()`` shape — parts carrying
    ``ref`` and optionally ``mpn`` / ``value`` / ``type``. Resolution order per
    part:

    1. An explicit ``symbol`` already on the part wins (author intent).
    2. A two-pin passive maps to its ``Device:*`` symbol by ``type`` or ref
       prefix (skipped when ``resolve_passives=False``).
    3. An IC is matched against the stock symbol index by ``mpn``, else by
       ``value`` when that reads as a part number rather than a quantity.
    4. Anything else falls back — ``symbol`` is left untouched for
       ``default_symbol_for`` to fill — and is recorded with a reason.

    ``warn_multi_unit`` flags a resolved symbol that declares more than one
    unit. Multi-unit symbols are emitted with their power unit coincident with
    the gate body (``sch/emit.py:626``), which currently reads as a lethal
    ``power_glyph_on_body``. The part is still resolved — picking a different
    MPN to dodge a rendering bug would silently change the BOM.

    Returns ``(annotated_circuit, report)``. Never raises on a match miss.
    """
    if match_fn is None:
        match_fn = _default_match_fn()

    report = SymbolReport()
    parts_out: list[dict] = []

    for part in circuit.get("parts", []):
        ref = part.get("ref", "")
        new_part = dict(part)

        explicit = (part.get("symbol") or "").strip()
        if explicit:
            report.resolved.append(SymbolChoice(
                ref=ref, lib_id=explicit, query=explicit,
                query_source="explicit",
                unit_count=_unit_count(explicit),
            ))
            parts_out.append(new_part)
            continue

        if not _is_ic(part):
            if not resolve_passives:
                report.fallback.append({
                    "ref": ref, "query": None,
                    "reason": "passive skipped (resolve_passives=False)",
                })
                parts_out.append(new_part)
                continue
            sym = _passive_symbol(part)
            if sym is None:
                report.fallback.append({
                    "ref": ref, "query": None,
                    "reason": "passive with unrecognized type and ref prefix",
                })
                parts_out.append(new_part)
                continue
            new_part["symbol"] = sym
            report.resolved.append(SymbolChoice(
                ref=ref, lib_id=sym, query=(part.get("type") or ref),
                query_source="passive-class",
            ))
            parts_out.append(new_part)
            continue

        query, source = _query_for(part)
        if query is None:
            report.fallback.append({"ref": ref, "query": None, "reason": source})
            parts_out.append(new_part)
            continue

        try:
            matched = match_fn(query)
        except Exception as e:  # a matcher fault must not break the build
            report.fallback.append(
                {"ref": ref, "query": query, "reason": f"match error: {e}"})
            parts_out.append(new_part)
            continue

        lib_id, note = matched if isinstance(matched, tuple) else (matched, None)
        if not lib_id:
            report.fallback.append({
                "ref": ref, "query": query,
                "reason": f"no stock symbol matches {query!r}",
            })
            parts_out.append(new_part)
            continue

        units = _unit_count(lib_id)
        warns: list[str] = [note] if note else []
        if warn_multi_unit and units > 1:
            warns.append(
                f"{lib_id} declares {units} units; the power unit currently "
                f"emits coincident with the gate body (lethal "
                f"power_glyph_on_body). A single-unit part avoids this.")

        new_part["symbol"] = lib_id
        report.resolved.append(SymbolChoice(
            ref=ref, lib_id=lib_id, query=query, query_source=source,
            unit_count=units, warnings=warns,
        ))
        parts_out.append(new_part)

    annotated = {**circuit, "parts": parts_out}
    return annotated, report


def _unit_count(lib_id: str) -> int:
    """Number of units a stock symbol declares; 1 when it can't be read.

    Unit 0 is the "common to all units" bucket, not a real unit, so it is
    excluded from the count.
    """
    try:
        from silkrein.parts.authoring import symbol_lib

        block = symbol_lib.extract_symbol_block(lib_id)
        units = set(symbol_lib.parse_pin_units(symbol_lib.select_body_style(block)).values())
    except Exception:
        return 1
    real = {u for u in units if u >= 1}
    return len(real) or 1


# --- pin/pad agreement check ----------------------------------------------


def check_pin_pad_agreement(
    lib_id: str,
    footprint: str,
    *,
    allow_extra_pads: int = 0,
    pin_map: dict | None = None,
) -> Optional[str]:
    """Reason a symbol's pin numbers disagree with its footprint's pad names.

    Returns None when the two SETS are equal (or when either side can't be
    resolved — an unresolvable side is unknown, not wrong). Equal counts are not
    enough (#693): ``Device:D_Photo`` numbers its pins 1, 2 and a footprint with pads
    A, K has two of them, and no net reaches either. Pins are taken where the board
    binds them: through ``pin_map``, else the SOT-23 transistor pinout
    (``pin_pad_map``), and a pin in stacked notation is all of its pads.

    A QFN whose thermal/EP lands legitimately exceed its pin count is what
    ``allow_extra_pads`` is for; it never excuses a pin that has no pad.
    """
    from silkrein.parts.authoring.pcb.pin_pad_map import bind_pins

    pins = _pin_numbers(lib_id)
    pads = _pad_names(footprint)
    if pins is None or pads is None:
        return None
    bound = bind_pins(footprint, pins, pads, pin_map)
    no_pad, no_pin = pins - set(bound), pads - set(bound.values())
    if not no_pad and len(no_pin) <= allow_extra_pads:
        return None
    if len(pads) == len(pins):
        direction = "as many pads as pins, but under other names"
    else:
        direction = "more pads than pins" if len(pads) > len(pins) else "fewer pads than pins"
    named = "".join(f"; {what}: {_shown(which)}" for what, which in (
        ("pins with no pad", no_pad), ("pads with no pin", no_pin)) if which)
    return (f"{lib_id} has {len(pins)} pins but footprint {footprint} has {len(pads)} "
            f"pads ({direction}){named}")


def _shown(names: set[str], limit: int = 12) -> str:
    """Up to ``limit`` names in pad order, then how many more."""
    from silkrein.parts.authoring.pcb.pin_pad_map import pad_sort_key
    ordered = sorted(names, key=pad_sort_key)
    more = f",… ({len(ordered)} in all)" if len(ordered) > limit else ""
    return ",".join(ordered[:limit]) + more


def _pin_numbers(lib_id: str) -> set[str] | None:
    """The pads a symbol's pins stand for, or ``None`` when it cannot be read."""
    try:
        from silkrein.core.authoring.stacked_pin_numbers import expand_pin_number
        from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

        catalog = SymbolCatalog()      # reads a derived symbol through its parent
        return {n for p in catalog.pin_numbers(lib_id) for n in expand_pin_number(p)} or None
    except Exception:
        return None


# SR-414 — many corpus footprints are bare stock names with no library prefix
# ("C_0805_2012Metric", "SOT-23", "PinHeader_1x02_P2.54mm_Vertical"), which
# `is_library_footprint_id` rejects, so 40% of parts were silently
# unresolvable. Map a bare name's family to the stock libraries that plausibly
# carry it, in probe order. Every candidate is VERIFIED on disk via
# ``resolve_library_footprint_path`` — a family whose libraries don't hold the
# name still returns None (unknown, never a guess).
_STOCK_LIB_CANDIDATES_BY_FAMILY: list[tuple[re.Pattern, tuple[str, ...]]] = [
    (re.compile(r"^R_"), ("Resistor_SMD", "Resistor_THT")),
    (re.compile(r"^CP?_"), ("Capacitor_SMD", "Capacitor_THT")),
    (re.compile(r"^L_"), ("Inductor_SMD", "Inductor_THT")),
    (re.compile(r"^LED_"), ("LED_SMD", "LED_THT")),
    (re.compile(r"^D_"), ("Diode_SMD", "Diode_THT")),
    (re.compile(r"^SOT-"), ("Package_TO_SOT_SMD", "Package_TO_SOT_THT")),
    (re.compile(r"^DIP-"), ("Package_DIP",)),
    (re.compile(r"^(SOIC|SSOP|TSSOP|MSOP|SOP|HTSSOP)-"), ("Package_SO",)),
    (re.compile(r"^PinHeader_"), ("Connector_PinHeader_2.54mm",
                                  "Connector_PinHeader_2.00mm",
                                  "Connector_PinHeader_1.27mm")),
    (re.compile(r"^MountingHole"), ("MountingHole",)),
    (re.compile(r"^Crystal"), ("Crystal",)),
    (re.compile(r"^SW_"), ("Button_Switch_SMD", "Button_Switch_THT")),
]


def _bare_name_stock_footprint_path(name: str):
    """Resolve a bare stock footprint name by probing family libraries.

    Returns the ``.kicad_mod`` path of the first candidate library that
    actually contains ``name``, else None. Purely disk-verified — no library
    is ever assumed.
    """
    from silkrein.parts.authoring import library_footprint

    for pat, libs in _STOCK_LIB_CANDIDATES_BY_FAMILY:
        if not pat.match(name):
            continue
        for lib in libs:
            path, _ = library_footprint.resolve_library_footprint_path(
                f"{lib}:{name}")
            if path is not None:
                return path
    return None


def _pad_count(footprint: str) -> Optional[int]:
    """How many distinct pad names ``footprint`` has (:func:`_pad_names`)."""
    names = _pad_names(footprint)
    return None if names is None else len(names)


def _pad_names(footprint: str) -> set[str] | None:
    """Pad names from the generated catalog, else a stock ``.kicad_mod``.

    Handles all four footprint dialects the emitter accepts: a parametric
    catalog key (``0402``, ``SOIC-8``), a SR-315 through-hole alias
    (``PinHeader_1x3``), a full ``Lib:Footprint`` id, and — per SR-414 — a bare
    stock name (``C_0805_2012Metric``) resolved by probing its family's stock
    libraries.
    """
    from silkrein.parts.authoring import library_footprint
    from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

    key = footprint.split(":")[-1]
    # SR-3056: a rewritten file's old pad count must not outlive it.
    library_footprint.refresh_library_footprints((key, footprint))
    entry = FOOTPRINT_CATALOG.get(key) or FOOTPRINT_CATALOG.get(footprint)
    if entry is not None:
        # Distinct pad NAMES, as for a stock file below: SOT-223's tab is a
        # second aperture of pad "2" (KiCad's TabPin2, SR-2715), one pin.
        return {str(p[0]) for p in entry.get("pads") or [] if str(p[0])}
    try:
        fp_id = library_footprint.resolve_th_alias(footprint) or footprint
        path, _ = library_footprint.resolve_library_footprint_path(fp_id)
        if path is None and ":" not in footprint:
            path = _bare_name_stock_footprint_path(footprint)
        text = path.read_text()
    except Exception:
        return None
    # Pad NAMES, deduped: a through-hole header's pads are named "1".."N", and
    # a multi-pad net (an EP split across lands) shares one name.
    return {n for n in re.findall(r'\(pad\s+"([^"]*)"', text) if n} or None
