"""The symbol of a part whose spec names none, where its kind says enough: KiCad's own symbol of an
LED, a ferrite bead, a diode, a header in one row or a test point. ``default_symbol_for`` would
draw a resistor."""

from __future__ import annotations

import re

from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from ..part_identity.kinds import footprint_kind
from .box_need import stock_copy

_USUAL = {"diode": "Device:D", "led": "Device:LED", "ferrite_bead": "Device:FerriteBead"}
_POINT = "Connector:TestPoint"
_PLUG = re.compile(r"(J|P|CN|CON)\d")
_SAYS_PLUG = re.compile(r"CONN|HEADER|SOCKET|RECEPTACLE|PLUG|JACK|TERMINAL")
_ROWS = re.compile(r"(?<!\d)0*([2-9]|[1-9]\d)X\d")


def usual_symbol(part, spec, index):
    """KiCad's symbol for a part of ``spec`` without one, ``None`` where the guess stays or nothing
    fits every pad by its number."""
    new, wired = _USUAL.get(part.kind), part.pins.keys()
    if part.kind in ("connector", "test_point"):
        wired = {p for p, q in part.pins.items() if q.net}
        pads = _one_row(part, spec) or ()
        if not wired or not wired <= set(pads):
            return None
        if part.kind == "test_point":
            new = _POINT if len(pads) == 1 else None
        elif _is_plug(part):
            new = f"Connector_Generic:Conn_01x{len(pads):02d}"
    elif not wired <= {"1", "2"}:
        return None
    if new == part.symbol or new not in index:
        return None
    own = (spec.get("_lib_symbols") or {}).get(new)  # another part may carry it
    return new if own is None or stock_copy(new, own, index) else None


def _is_plug(part):
    """``X1`` may be a crystal: there the value or the footprint has to say connector."""
    return bool(
        _PLUG.match(part.ref)
        or footprint_kind(part.footprint) == "connector"
        or _SAYS_PLUG.search(str(part.value).upper())
    )


def _one_row(part, spec):
    """The pads ``1`` to ``n`` of a footprint that has these alone, in one line; of a footprint
    nobody knows the wired ones, unless its name speaks of rows. Else ``None``."""
    parse_spec(spec, strict=False)  # it registers the footprints of the libraries
    try:
        pads = [p for p in catalog_entry(part)["pads"] if str(p[0])]
    except LookupError:
        if _ROWS.search(str(part.footprint).upper()):
            return None
        names = {p for p, q in part.pins.items() if q.net}
    else:
        if min(len({round(p[1][i], 3) for p in pads}) for i in (0, 1)) > 1:
            return None
        names = {str(p[0]) for p in pads}
    row = [str(i) for i in range(1, len(names) + 1)]
    return row if names == set(row) else None
