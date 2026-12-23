"""Distributor part numbers on a spec's parts and on its symbols (issue #470).

``resolve_circuit_mpns`` and the design orchestrator pick a part from a DigiKey
search result, which also names DigiKey's own part number. This module carries
that number to the schematic symbol, where the ``digikey`` BOM variant reads it::

    part["distributor_pns"] = {"digikey": {"pn": "296-1395-5-ND",
                                           "mpn": "LM358P",
                                           "packaging": "Tube", "moq": 1}}

**A number belongs to one MPN and one packaging.** So it is stored beside the
MPN it was quoted for, and :func:`promote` writes it onto the symbol only when
that is still the part's MPN, character for character. A spec whose ``mpn`` was
edited after the search loses the number, with a warning. :func:`stamp` and
:func:`drop_stale` do the same when a new search changes the MPN.

**Mouser numbers are never carried.** The Mouser Search API's terms (section 4,
``design/mouser_search_api_tos_2013-03-11.txt``) forbid recording or storing
returned content, and a symbol property is a file. :func:`stamp` reads DigiKey
listings only, and :func:`promote` refuses a ``mouser`` entry. A person can
still type a number into the symbol's ``Mouser`` property themselves.
"""
from __future__ import annotations

import warnings
from typing import Any

#: The spec key a part carries its quoted numbers under.
SPEC_KEY = "distributor_pns"

#: Symbol property → every spelling read for it, first non-empty wins. The key
#: itself is the spelling written.
PROPERTY_ALIASES: dict[str, tuple[str, ...]] = {
    "DigiKey": ("DigiKey", "DigiKey_PN", "Digi-Key_PN", "DigiKey Part Number",
                "Digi-Key Part Number"),
    "Mouser": ("Mouser", "Mouser_PN", "Mouser Part Number"),
}

#: Distributors whose number may be written to a file → the property it goes in.
STORABLE: dict[str, str] = {"digikey": "DigiKey"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def quoted_number(listing: Any, mpn: str) -> dict | None:
    """The DigiKey entry for ``listing`` (a ``PartListing`` or its dict form),
    or ``None`` when it has no DigiKey number, belongs to another MPN, or comes
    from a source whose terms forbid storing it."""
    def get(name: str) -> Any:
        if isinstance(listing, dict):
            return listing.get(name)
        return getattr(listing, name, None)

    pn = _text(get("digikey_pn"))
    if not pn or not _text(mpn) or _text(get("mpn")) != _text(mpn) or get("display_only"):
        return None
    entry: dict = {"pn": pn, "mpn": _text(mpn)}
    if _text(get("packaging")):
        entry["packaging"] = _text(get("packaging"))
    if get("minimum_order_quantity") is not None:
        entry["moq"] = get("minimum_order_quantity")
    return entry


def stamp(part: dict, entry: dict | None) -> None:
    """Replace ``part``'s DigiKey entry with ``entry``; ``None`` removes it, so
    a new pick never keeps the previous one's number."""
    numbers = {k: v for k, v in (part.get(SPEC_KEY) or {}).items() if k != "digikey"}
    if entry is not None:
        numbers["digikey"] = dict(entry)
    if numbers:
        part[SPEC_KEY] = numbers
    else:
        part.pop(SPEC_KEY, None)


def drop_stale(part: dict, old_mpn: str | None, new_mpn: str,
               new_pn: str | None = None) -> list[dict]:
    """Remove the distributor numbers in ``part["properties"]`` that were for
    another MPN than ``new_mpn``; returns what was removed.

    Nothing is removed when ``properties["MPN"]`` is set (it wins over the new
    pick, so the numbers still describe the part) or when the MPN did not
    change. With no earlier MPN there is no way to tell what a number was for,
    so it is kept only when it equals ``new_pn``."""
    props = part.get("properties")
    if not isinstance(props, dict) or _text(props.get("MPN")):
        return []
    if _text(old_mpn) and _text(old_mpn) == _text(new_mpn):
        return []
    dropped = [{"ref": part.get("ref", "?"), "property": name, "value": _text(props[name]),
                "was_for": _text(old_mpn) or None, "mpn": new_mpn}
               for names in PROPERTY_ALIASES.values() for name in names
               if _text(props.get(name)) and _text(props[name]) != _text(new_pn)]
    if dropped:
        gone = {d["property"] for d in dropped}
        part["properties"] = {k: v for k, v in props.items() if k not in gone}
    return dropped


def promote(part: dict, props: dict) -> dict:
    """``props`` plus the property of each number that may be written.

    ``props`` is the part's merged symbol properties, ``MPN`` included. A
    spelling already set by hand wins. Returns ``props`` itself when there is
    nothing to add, so a spec without numbers emits what it always did."""
    numbers = part.get(SPEC_KEY)
    if not numbers:
        return props
    ref = part.get("ref", "?")
    if not isinstance(numbers, dict) or not all(
            isinstance(v, dict) and _text(v.get("pn")) for v in numbers.values()):
        msg = (f"part {ref}: {SPEC_KEY} must map a distributor to "
               f'{{"pn": ..., "mpn": ...}}, got {numbers!r}')
        raise ValueError(msg)
    out = props
    for source, entry in numbers.items():
        prop = STORABLE.get(source)
        if prop is None:
            _warn(f"part {ref}: the {source} part number was not written to the schematic"
                  + (" (Mouser's API terms, section 4, forbid storing it)"
                     if source == "mouser" else " (unknown distributor)"))
            continue
        if any(_text(out.get(name)) for name in PROPERTY_ALIASES[prop]):
            continue
        mpn = _text(out.get("MPN"))
        if not mpn or _text(entry.get("mpn")) != mpn:
            _warn(f"part {ref}: {prop} number {entry['pn']} is for MPN "
                  f"{_text(entry.get('mpn')) or '(not stated)'}, but the part's MPN is "
                  f"{mpn or '(none)'}; the number was not written")
            continue
        out = {**out, prop: _text(entry["pn"])}
    return out


def _warn(message: str) -> None:
    # promote -> _promote_sourcing_props -> _parse_part_entry -> parse_spec -> caller
    warnings.warn(message, UserWarning, stacklevel=6)
