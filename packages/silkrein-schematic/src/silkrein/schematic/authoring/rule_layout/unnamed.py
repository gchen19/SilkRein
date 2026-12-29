"""The symbol of a part whose spec names none. ``default_symbol_for`` guesses a header strip, or a
two-pin resistor, capacitor, coil or diode. Such a guess stands only where the pads of the part
bear it out; else KiCad's own symbol of its kind is taken, or a box with the pads of its footprint.
"""

from __future__ import annotations

import re

from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry

from ..part_identity.identify import pad_order
from ..part_identity.kinds import footprint_kind, reference_kind
from .box_need import stock_copy

#: What a two-pin symbol that nobody asked for may stand for.
_GUESSED = {
    "Device:R": {"resistor"}, "Device:C": {"capacitor", "polarized_capacitor"},
    "Device:L": {"inductor"}, "Device:D": {"diode", "led"},
}  # fmt: skip
_USUAL = {"diode": "Device:D", "led": "Device:LED", "ferrite_bead": "Device:FerriteBead"}
_TWO_PIN = set().union(*_GUESSED.values(), _USUAL)
_POINT = "Connector:TestPoint"
_BOTH_WAYS = "Device:D_TVS"
_TVS = re.compile(r"(SM[A-DF]J?|P[46]SM[AB]J?|P[46]KE|1\.5(KE|SMCJ?)|SMDJ|5KP)[\d.]+CA(?![A-Z\d])")
_PLUG = re.compile(r"(J|P|CN|CON)\d")
_SAYS_PLUG = re.compile(r"CONN|HEADER|SOCKET|RECEPTACLE|PLUG|JACK|TERMINAL")
_ROWS = re.compile(r"(?<!\d)0*([2-9]|[1-9]\d)X\d")


def usual_symbol(part, spec, index):
    """KiCad's symbol for a part of ``spec`` without one; ``None`` where the guess stays or nothing
    fits every pad by its number."""
    new = None
    if part.kind in ("connector", "test_point"):
        pads = _one_row(part) or ()
        if part.kind == "test_point":
            new = _POINT if len(pads) == 1 else None
        elif pads and _is_plug(part):
            new = f"Connector_Generic:Conn_01x{len(pads):02d}"
    elif has_two_pads(part):
        both = part.kind == "diode" and _TVS.match(str(part.value).upper())
        new = _BOTH_WAYS if both else _USUAL.get(part.kind)
    if new == part.symbol or new not in index:
        return None
    own = (spec.get("_lib_symbols") or {}).get(new)  # another part may carry it
    return new if own is None or stock_copy(new, own, index) else None


def fits_pads(part, symbol, index):
    """May a part without a symbol take this one? A two-pin symbol says that the part has two
    pads."""
    pads = footprint_pads(part)
    return pads is None or index.pins(symbol).keys() != {"1", "2"} or pads == {"1", "2"}


def guess_stands(part):
    """Is the symbol guessed for a part right: a header strip, which is looked at elsewhere, or the
    two-pin symbol of just such a part?"""
    fits = _GUESSED.get(part.symbol)
    return fits is None or (part.kind in fits and has_two_pads(part))


def has_two_pads(part):
    """Are ``1`` and ``2`` the pads of the footprint? Of a footprint nobody knows: are no others
    wired, and does the reference stand for a two-pin part?"""
    pads = footprint_pads(part)
    if pads is not None:
        return pads == {"1", "2"}
    named = reference_kind(part.ref) in _TWO_PIN or part.ref.startswith("TVS")
    return named and _wired(part) <= {"1", "2"}


def footprint_pads(part):
    """The pads of the footprint by their numbers, ``None`` when nobody knows it. ``parse_spec``
    registers those of the libraries."""
    try:
        return {str(p[0]) for p in catalog_entry(part)["pads"] if str(p[0])}
    except LookupError:
        return None


def box_pads(part, declared):
    """The pads of the box of a part without a symbol: the wired ones and those of the footprint;
    of a footprint nobody knows, those ``declared`` in the spec. The guessed symbol has no say."""
    pads = footprint_pads(part)
    return sorted(_wired(part) | (set(declared) if pads is None else pads), key=pad_order)


def _wired(part):
    return {p for p, q in part.pins.items() if q.net}


def _is_plug(part):
    """``X1`` may be a crystal: there the value or the footprint has to say connector."""
    return bool(
        _PLUG.match(part.ref)
        or footprint_kind(part.footprint) == "connector"
        or _SAYS_PLUG.search(str(part.value).upper())
    )


def _one_row(part):
    """The pads ``1`` to ``n`` of a footprint that has these alone, in one line; of a footprint
    nobody knows the wired ones, unless its name speaks of rows. ``None`` when a wired pad is not
    among them."""
    wired, names = _wired(part), footprint_pads(part)
    if names is None:
        names = set() if _ROWS.search(str(part.footprint).upper()) else wired
    else:
        at = [p[1] for p in catalog_entry(part)["pads"] if str(p[0])]
        if min((len({round(p[i], 3) for p in at}) for i in (0, 1)), default=0) > 1:
            return None
    row = [str(i) for i in range(1, len(names) + 1)]
    return row if wired and names == set(row) and wired <= names else None
