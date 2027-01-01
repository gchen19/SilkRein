"""#1254 — a ``decouples`` target names a pin that its part has.

The placer has no pad to seat the capacitor at and puts it by the middle of the part. So
``parse_spec`` refuses the name. The board reads a pin's name as the pad it is bound to, and
says so when a pin only the symbol has reaches none (#1269, ``pcb.decap_supply.on_pads``).

A pin goes by the number of its pad, by the number the part's symbol gives it, and by what
the part's ``pin_map`` calls it. The symbol is read only where the pads do not have the pin.
A symbol nobody named (the default for the footprint) says nothing of the part.
"""
from __future__ import annotations

import warnings

from silkrein.core.authoring.stacked_pin_numbers import expand_pin_number
from silkrein.parts.authoring.pcb.pin_pad_map import (
    bind_pins,
    footprint_pad_names,
    pad_sort_key,
)

# How many pins a refusal lists.
_SAMPLE = 24


def _symbol_pins(entries: list, lib_symbols: dict) -> dict[str, str]:
    """``{pin number: pin name}`` of the symbols the entries of one part name, ``{}`` when
    none can be read. The two numbers in ``[1,2]`` are pins too."""
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    catalog = SymbolCatalog(preloaded=lib_symbols)
    out: dict[str, str] = {}
    for lib_id in dict.fromkeys(e.symbol for e in entries if e.symbol):
        try:
            names = {num: catalog.pin_name(lib_id, num) for num in catalog.pin_numbers(lib_id)}
        except (LookupError, ValueError, TypeError, OSError):
            continue            # the sheet writer and check_spec say so
        for num, name in names.items():
            out.update(dict.fromkeys((num, *expand_pin_number(num)), name))
    return out


def _refusal(cap: str, target: str, pads: set[str], symbol: dict[str, str]) -> str:
    ref, _, pin = target.partition(".")
    pins = sorted(pads or symbol, key=pad_sort_key)
    listed = ", ".join(pins[:_SAMPLE]) + (", …" if len(pins) > _SAMPLE else "")
    said = [num for num, name in symbol.items() if name == pin]
    hint = (f". {pin} is the name of pin {' and '.join(said[:4])}: write '{ref}.{said[0]}'"
            if said else "")
    return (f"parts[{cap!r}] decouples {target!r}, a pin that {ref} does not have. Its "
            f"{len(pins)} pins are {listed}{hint}")


def check_decoupled_pins(parts: list, lib_symbols) -> None:
    """Raise ``ValueError`` for the first ``decouples`` that names a pin its part does not
    have. One whose part has neither known pads nor a symbol that can be read is left, with a
    warning. The part itself is known to be in the spec."""
    entries: dict[str, list] = {}
    for part in parts:
        entries.setdefault(part.ref, []).append(part)
    for cap in parts:
        ref, _, pin = str(cap.decouples or "").partition(".")
        if not pin:
            continue
        of = entries[ref]
        pads = footprint_pad_names(of[0]) or set()
        if pin in pads or any(bind_pins(e.footprint, {pin}, pads, e.pin_map) for e in of):
            continue
        symbol = _symbol_pins(of, lib_symbols if isinstance(lib_symbols, dict) else {})
        if pin in symbol or (not pads and any(pin in (e.pin_map or {}) for e in of)):
            continue
        if pads or symbol:
            raise ValueError(_refusal(cap.ref, cap.decouples, pads, symbol))
        warnings.warn(f"parts[{cap.ref!r}] decouples: {cap.decouples!r} was not checked, since "
                      f"neither the footprint nor the symbol of {ref} can be read",
                      UserWarning, stacklevel=4)


__all__ = ["check_decoupled_pins"]
