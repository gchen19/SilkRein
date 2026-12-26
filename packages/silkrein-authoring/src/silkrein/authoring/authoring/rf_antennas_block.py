"""The ``antenna`` block of a ``build_project`` result: a spec's ``rf.antennas``, graded.

Stage 7b of the build. A spec says which of its parts are antennas::

    "rf": {"antennas": [{"ref": "AE1", "mpn": "2450AT18A0100001E"},
                        {"ref": "AE2", "f0_hz": 868e6, "band_hz": [863e6, 870e6]}]}

An entry with ``mpn`` is a catalog chip antenna and gets the chip rules: the
vendor's clearance rectangle, mounting location, ground plane, matching slots.
One with ``f0_hz`` alone is a printed antenna and gets the keep-out and
substrate rules. An antenna for two bands is one entry: ``also_bands`` holds the
others, as ``openems_antenna_gate`` takes them (#924).
The two are not interchangeable: a chip has no drawn radiator,
so the printed rules cannot see that its clearance is short.

A key nobody knows is refused by name. ``rf: {"antenas": ...}`` used to build
with no antenna verdict and no word about it.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["rf_spec_problems"]

_RF_KEYS = ("antennas",)
_ENTRY_KEYS = ("ref", "mpn", "f0_hz", "band_hz", "also_bands")
#: Outside this a frequency was not given in Hz (2.45, 2450).
_F_MIN_HZ, _F_MAX_HZ = 1e6, 1e11
#: What a chip entry carries into the build result; the rest of
#: ``evaluate_chip_antenna``'s report repeats the catalog.
_CHIP_KEEP = ("ok", "stage", "passed", "reasons", "rules", "counts", "warnings",
              "mpn", "chip", "note")


@dataclass(frozen=True)
class _AntennaGrade:
    """What :func:`_grade_antennas` made (SR-1715): the result's ``antenna`` block and the
    warnings its ``warnings`` list gets."""
    block: dict
    warnings: list


def _entry_problem(a) -> str | None:
    if not isinstance(a, dict):
        return f"an rf.antennas entry must be an object, got {type(a).__name__}"
    unknown = sorted(set(a) - set(_ENTRY_KEYS))
    if unknown:
        return f"unknown rf.antennas key(s) {unknown}; known: {list(_ENTRY_KEYS)}"
    if not isinstance(a.get("ref"), str) or not a["ref"]:
        return "an rf.antennas entry needs 'ref', the antenna's designator"
    if a.get("mpn") is None and a.get("f0_hz") is None:
        return ("needs 'mpn' (a catalog chip antenna) or 'f0_hz' (a printed one)")
    if a.get("mpn") is not None and not (isinstance(a["mpn"], str) and a["mpn"].strip()):
        return f"mpn must be a part number, got {a['mpn']!r}"
    from silkrein.em.openems.gate_bands import problem

    return (_frequency_problem(a.get("f0_hz"), a.get("band_hz"))
            or problem(a.get("also_bands"), a.get("band_hz")))


def _is_hz(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and _F_MIN_HZ <= v <= _F_MAX_HZ)


def _frequency_problem(f0_hz, band_hz) -> str | None:
    if f0_hz is not None and not _is_hz(f0_hz):
        return f"f0_hz must be a frequency in Hz (1e6 to 1e11), got {f0_hz!r}"
    if band_hz is None:
        return None
    if (not isinstance(band_hz, (list, tuple)) or len(band_hz) != 2
            or not all(_is_hz(v) for v in band_hz) or not band_hz[0] < band_hz[1]):
        return f"band_hz must be [low, high] in Hz (1e6 to 1e11), low first, got {band_hz!r}"
    if f0_hz is not None and not band_hz[0] <= f0_hz <= band_hz[1]:
        return f"f0_hz {f0_hz:g} is outside band_hz {list(band_hz)}"
    return None


def rf_spec_problems(spec) -> list[str]:
    """What is wrong with a spec's ``rf`` block, by name; empty when nothing is."""
    rf = spec.get("rf") if isinstance(spec, dict) else None
    if rf is None:
        return []
    if not isinstance(rf, dict):
        return [f"rf must be an object, got {type(rf).__name__}"]
    out = []
    unknown = sorted(set(rf) - set(_RF_KEYS))
    if unknown:
        out.append(f"unknown rf key(s) {unknown}; known: {list(_RF_KEYS)}")
    antennas = rf.get("antennas")
    if antennas is not None and not isinstance(antennas, list):
        return [*out, f"rf.antennas must be a list, got {type(antennas).__name__}"]
    out += [f"rf.antennas[{i}]: {p}" for i, a in enumerate(antennas or [])
            if (p := _entry_problem(a))]
    refs = [a.get("ref") for a in antennas or [] if isinstance(a, dict)]
    twice = sorted({r for r in refs if isinstance(r, str) and refs.count(r) > 1})
    if twice:
        out.append(f"rf.antennas names {twice} more than once (an antenna for two bands is "
                   "one entry with also_bands)")
    return out


def _chip_rules_block(pcb_path, a: dict) -> dict:
    from silkrein.em.openems.chip_antenna import resolve_entry
    from silkrein.em.openems.chip_antenna_static import evaluate_chip_antenna

    entry = resolve_entry(a["mpn"])
    if entry.antenna_type != "chip":
        return {"ok": False, "error": (f"{entry.mpn} is a cabled {entry.antenna_type} antenna: "
                                       "it is not mounted on the board")}
    report = evaluate_chip_antenna(pcb_path, a["mpn"], a["ref"], stage="rules")
    if report["footprint"]["lib_id"] is None:
        return {"ok": False, "error": f"no footprint {a['ref']!r} on the board"}
    block = {k: report[k] for k in _CHIP_KEEP}
    # The build's own list already carries the board's stackup warnings.
    block["warnings"] = [w for w in report["warnings"]
                         if w.startswith(("static rule", "land mismatch"))]
    bands = [f"{b.f_low_mhz:g}-{b.f_high_mhz:g} MHz" for b in entry.bands]
    asked = [("f0_hz", [a.get("f0_hz")]), ("band_hz", a.get("band_hz") or [None]),
             *((f"also_bands[{i}]", b["band_hz"])
               for i, b in enumerate(a.get("also_bands") or []))]
    for key, want in asked:
        mhz = [v / 1e6 for v in want if v is not None]
        # The whole band inside ONE of the part's: 2.4 to 5.8 GHz is not covered
        # by a dual-band part.
        if mhz and not any(all(b.contains(f) for f in mhz) for b in entry.bands):
            block["passed"] = False
            block["reasons"] = [*block["reasons"], (
                f"{entry.mpn} covers {bands}, not {key} "
                f"{' to '.join(f'{f:g}' for f in mhz)} MHz")]
    return block


def _antenna_rules_block(antenna_gate: Callable, pcb_path, a) -> dict:
    """SR-767 — the static antenna rules for one declared antenna, never raising
    into the build: a malformed declaration is reported, not fatal."""
    problem = _entry_problem(a)
    if problem:
        return {"ok": False, "error": problem}
    try:
        if a.get("mpn") is not None:
            return _chip_rules_block(pcb_path, a)
        return antenna_gate(pcb_path, antenna_ref=a["ref"],
                            f0_hz=float(a["f0_hz"]), band_hz=a.get("band_hz"),
                            also_bands=a.get("also_bands"), rules_only=True)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def _catalog_part_of(part: dict):
    """The catalog antenna a spec part names in its ``mpn`` or ``value``."""
    from silkrein.em.openems.chip_antenna import resolve_entry

    for key in ("mpn", "value"):
        if not isinstance(part.get(key), str) or not part[key]:
            continue
        try:
            return resolve_entry(part[key])
        except ValueError:
            continue
    return None


def _part_notes(spec: dict, antennas: list) -> list[str]:
    """Entries at odds with their own part: a catalog chip graded as a printed
    antenna, or graded as another catalog part."""
    from silkrein.em.openems.chip_antenna import resolve_entry

    parts = {p["ref"]: p for p in spec.get("parts") or []
             if isinstance(p, dict) and isinstance(p.get("ref"), str)}
    out = []
    for a in antennas:
        if not isinstance(a, dict) or not isinstance(a.get("ref"), str):
            continue
        entry = _catalog_part_of(parts.get(a["ref"]) or {})
        if entry is None:
            continue
        if a.get("mpn") is None:
            out.append(f"antenna {a['ref']} is catalog chip antenna {entry.mpn}, graded "
                       f"here as a printed one: add mpn to its rf.antennas entry for the "
                       f"vendor's clearance, mounting and matching rules")
            continue
        try:
            graded = resolve_entry(a["mpn"])
        except ValueError:
            continue                    # already the entry's own error
        if graded.id != entry.id:
            out.append(f"antenna {a['ref']} is graded as {graded.mpn}, and its part in the "
                       f"spec is {entry.mpn}: one of the two is wrong")
    return out


def _grade_antennas(spec, pcb_path) -> _AntennaGrade | None:
    """Stage 7b — SR-767: a spec that declares PCB antennas (``rf.antennas``) gets the static
    antenna rules (SR-583 C1-C3 keepout, SR-745 D1 substrate; the chip rules for an entry with
    ``mpn``) graded on the emitted board, the
    same way SR-749's isolation verdict rides in the completeness delta. The openEMS verdict is
    a standalone tool (``openems_antenna_gate``) — minutes of solver, recorded beside the
    board and checked again by ``export_fab_package(antennas=…)``. ``None`` for a spec that
    declares none (or a CircuitSpec input), so every other result shape is unchanged.

    SR-1715: until now this ran inside the MULTI-sheet result builder only, so a flat spec
    declaring antennas — the common case for a small RF board — built with no antenna
    verdict while the same parts split across two sheets got one. It is one stage now,
    after the board exists, and both result builders carry what it made."""
    problems = rf_spec_problems(spec)
    rf = spec.get("rf") if isinstance(spec, dict) else None
    rf_antennas = rf.get("antennas") if isinstance(rf, dict) else None
    if not problems and not rf_antennas:
        return None
    from silkrein.em.openems.antenna_gate import antenna_gate
    rows = rf_antennas if isinstance(rf_antennas, list) else []
    blocks = {}
    for i, a in enumerate(rows):
        ref = a.get("ref") if isinstance(a, dict) else None
        key = ref if isinstance(ref, str) and ref else "?"
        blocks[key if key not in blocks else f"{key}#{i}"] = _antenna_rules_block(
            antenna_gate, pcb_path, a)
    block = {
        "antennas": blocks,
        "rules_ok": not problems and all(not b.get("reasons") and b.get("ok", False)
                                         for b in blocks.values()),
        "note": ("static rules only — run openems_antenna_gate for "
                 "the openEMS PASS/REFUSED verdict; "
                 "export_fab_package(antennas=…) checks for it"),
    }
    if problems:
        block["error"] = "; ".join(problems)
    warnings = [f"antenna {ref}: {r}" for ref, b in blocks.items()
                for r in (b.get("reasons") or [])]
    warnings += [f"antenna {ref}: {w}" for ref, b in blocks.items() if b.get("mpn")
                 for w in b["warnings"]]
    # An entry's own shape problem is in ``problems`` already.
    warnings += [f"antenna {ref} not graded: {b['error']}" for ref, b in blocks.items()
                 if b.get("error") and not any(b["error"] in p for p in problems)]
    warnings += [f"rf spec refused: {p}" for p in problems]
    return _AntennaGrade(block=block, warnings=warnings + _part_notes(spec, rows))
