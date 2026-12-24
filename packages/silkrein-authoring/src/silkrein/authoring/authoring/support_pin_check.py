"""``build_project``'s check of the BOOT, COMP and SS pins, and its note on the sheet (#743)."""
from __future__ import annotations

import re

from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.support_pins import SymbolPin, check_support_pins
from silkrein.core.authoring.sch.support_pins import FIELD, read_roles
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch.support_pin_notes import (
    note_text,
    write_support_pin_notes,
)

_FIELD_VALUE = re.compile(rf'\(property\s+"{FIELD}"\s+"([^"]*)"')


def spec_support_pins(circuit, *, stock_library_root=None, extra_lib_symbols=None) -> dict:
    """:func:`check_support_pins` on a spec, with names and types from its symbols. A part
    whose symbol cannot be resolved has no pin names, so none of its pins is judged."""
    from silkrein.schematic.authoring.sch_gd._util import _lib_id
    catalog = SymbolCatalog(stock_library_root=stock_library_root,
                            preloaded=extra_lib_symbols or {})
    symbols: dict[str, dict[str, SymbolPin]] = {}
    recorded: dict[str, dict[str, str]] = {}
    for part in circuit.parts:
        lib_id = _lib_id(part)
        try:
            pads = catalog.pin_numbers(lib_id)
            block = catalog.block(lib_id)
        except (KeyError, ValueError, OSError):
            continue
        symbols[part.ref] = {
            pad: SymbolPin(catalog.pin_name(lib_id, pad), catalog.pin_type(lib_id, pad))
            for pad in pads}
        if m := _FIELD_VALUE.search(block):
            recorded[part.ref] = read_roles(m.group(1))
    graph = NetGraph.from_circuit(circuit)
    for part in circuit.parts:              # the symbol drawn, also where the spec names none
        graph.components[part.ref]["lib_id"] = _lib_id(part)
    return check_support_pins(graph, symbols=symbols, recorded=recorded)


def note_support_pins(opts, sheet_paths, circuit, *, reused: bool = False) -> dict | None:
    """Check the circuit, then bring the notes on its sheets in line. ``None`` when there
    is nothing to say. A sheet the user asked to reuse is theirs and is not written."""
    report = spec_support_pins(circuit, stock_library_root=opts.stock_library_root,
                               extra_lib_symbols=opts.extra_lib_symbols)
    noted = [] if reused else write_support_pin_notes(sheet_paths, report["violations"])
    if not report["violations"] and not report["suppressed"]:
        return None
    return {"violations": report["violations"], "suppressed": report["suppressed"],
            "noted_on_sheet": [f"{v['ref']}.{v['pin']}" for v in noted]}


def with_support_pins(report: dict | None, result: dict) -> dict:
    """``support_pins`` and one warning per finding (absent when there is none)."""
    if report:
        result["support_pins"] = report
        result["warnings"] = [*(result.get("warnings") or []),
                              *(f"{note_text(v)}. {v['suggested_fix']}"
                                for v in report["violations"])]
    return result


__all__ = ["note_support_pins", "spec_support_pins", "with_support_pins"]
