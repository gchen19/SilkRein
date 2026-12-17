"""#155 — the direction of a cross-sheet net's port, per sheet.

``NetSpec.direction`` is one value per net, so ``{"name": "SCL", "net_style":
"hierarchical", "direction": "out"}`` drew ``(shape output)`` on the master's
sheet and on the slave's alike. A port has a direction *on a sheet*: the sheet
that drives the net puts it out, the others take it in.

:func:`sheet_port_shape` answers for one net on one sheet, from the first of
these that speaks:

1. ``direction`` given per sheet (``{"mcu": "out", "sensor": "in"}``,
   ``NetSpec.direction_by_sheet``) — the author's word for that sheet. An
   auto-split page ``mcu_p2`` reads the entry of its authored sheet ``mcu``;
2. ``driver`` (R25): ``output`` on the driver's sheet, ``input`` on the others;
3. ``direction`` as one value: that shape on every sheet, exactly as before;
4. for a ``hierarchical`` net only, the pin types (:func:`derive_from_pin_types`):
   one sheet holds every output pin of the net and nothing on the net is
   bidirectional ⇒ that sheet ``output``, the others ``input``;
5. ``bidirectional``, which KiCad's ERC accepts on either end of a port pair.

Rule 4 stops at hierarchical nets on purpose: a ``global`` net with no
direction is every cross-sheet net of an ordinary build, and its labels stay
the ``bidirectional`` they were.
"""
from __future__ import annotations

import warnings
from collections.abc import Callable

from silkroute.core.authoring.pcb.spec_model import DIRECTION_TO_SHAPE

from .root_layout import split_page_suffix

#: Pin types that drive a net / that may drive it or not.
_DRIVES = frozenset({"output", "power_out"})
_EITHER = frozenset({"bidirectional", "tri_state", "open_collector", "open_emitter"})
_TAKES = frozenset({"input", "power_in"})

PinTypeOf = Callable[[str, str], "str | None"]


def pin_type_lookup(circuit, lib_symbols: dict) -> PinTypeOf:
    """``(ref, pad) -> KiCad pin type`` over the whole circuit; ``None`` for a
    pin (or, when the symbols cannot be resolved here, every pin) it cannot type."""
    from ..sch_gd._util import _catalog_for, _lib_id
    try:
        catalog = _catalog_for(circuit, lib_symbols)
    except Exception:
        return lambda _ref, _pad: None
    part_of: dict = {}
    for part in circuit.parts:
        part_of.setdefault(part.ref, part)

    def pin_type_of(ref: str, pad: str):
        part = part_of.get(ref)
        if part is None:
            return None
        try:
            return catalog.pin_type(_lib_id(part), pad)
        except Exception:
            return None

    return pin_type_of


def check_sheet_names(circuit, part_sheet: dict) -> None:
    """Refuse a per-sheet ``direction`` that names a sheet its net does not
    reach — a typo there would otherwise be a direction nobody draws. An
    authored sheet's name also stands for its auto-split pages (``mcu`` for
    ``mcu_p1``)."""
    for net in circuit.nets:
        stated = getattr(net, "direction_by_sheet", None) or {}
        if not stated:
            continue
        sheets = {part_sheet.get(ref) for ref, _pad in net.nodes} - {None}
        known = sheets | {split_page_suffix(s)[0] for s in sheets}
        unknown = sorted(set(stated) - known)
        if unknown:
            msg = (f"net {net.name!r}: direction names sheet(s) {unknown} the net does not "
                   f"reach (its sheets: {sorted(sheets)})")
            raise ValueError(msg)


def derive_from_pin_types(net, part_sheet: dict, pin_type_of: PinTypeOf) -> dict[str, str]:
    """``{sheet: "output" | "input"}`` when the pin types say which sheet drives
    ``net``, else ``{}``.

    They say so when exactly one sheet holds the net's output pins (``output``
    / ``power_out``), every other sheet of the net holds at least one pin that
    takes a signal (``input`` / ``power_in``), and no pin of the net is one
    that may drive or not (``bidirectional``, ``tri_state``, open collector /
    emitter). Passives and untyped pins decide nothing either way.
    """
    by_sheet: dict[str, set[str]] = {}
    for ref, pad in net.nodes:
        sheet = part_sheet.get(ref)
        if sheet is not None:
            by_sheet.setdefault(sheet, set()).add(pin_type_of(ref, str(pad)) or "")
    types = set().union(*by_sheet.values()) if by_sheet else set()
    drivers = sorted(s for s, t in by_sheet.items() if t & _DRIVES)
    if len(by_sheet) < 2 or types & _EITHER or len(drivers) != 1:
        return {}
    if not all(t & _TAKES for s, t in by_sheet.items() if s != drivers[0]):
        return {}
    return {s: "output" if s == drivers[0] else "input" for s in by_sheet}


def sheet_port_shape(net, sheet_name: str, part_sheet: dict, *, style: str,
                     pin_type_of: PinTypeOf | None = None) -> tuple[str, str]:
    """``(shape, source)`` for ``net``'s port on ``sheet_name`` — the module
    docstring's rules; ``source`` is ``"spec_sheet"``, ``"driver"``, ``"spec"``,
    ``"pin_types"`` or ``"default"``."""
    by_sheet = getattr(net, "direction_by_sheet", None) or {}
    stated = by_sheet.get(sheet_name) or by_sheet.get(split_page_suffix(sheet_name)[0])
    if stated:
        return DIRECTION_TO_SHAPE[stated], "spec_sheet"
    direction = getattr(net, "direction", None)
    driver = getattr(net, "driver", None)
    if driver and "/" in driver:
        # Phase 4c-text-2 R25: an explicit driver wins over the one-value
        # ``direction``; when the two disagree the writer says so.
        driver_sheet = part_sheet.get(driver.split("/", 1)[0])
        shape = "output" if driver_sheet == sheet_name else "input"
        if direction and DIRECTION_TO_SHAPE.get(direction) not in (None, shape):
            warnings.warn(
                f"net {net.name!r}: driver={driver!r} implies "
                f"shape={shape!r} on sheet {sheet_name!r}, "
                f"but explicit direction={direction!r} maps to "
                f"shape={DIRECTION_TO_SHAPE.get(direction)!r}. "
                "Driver wins.",
                UserWarning, stacklevel=3,
            )
        return shape, "driver"
    if direction:
        # Phase 4c-3b R8: the one-value form, the same shape on every sheet.
        return DIRECTION_TO_SHAPE.get(direction, "bidirectional"), "spec"
    if style == "hierarchical" and pin_type_of is not None:
        derived = derive_from_pin_types(net, part_sheet, pin_type_of)
        if sheet_name in derived:
            return derived[sheet_name], "pin_types"
    return "bidirectional", "default"
