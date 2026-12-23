"""Distributor part numbers on a spec's parts and on its symbols (issue #470).

``resolve_circuit_mpns`` and the design orchestrator pick a part from a DigiKey
search result, which also names DigiKey's own part number. Both report that number;
**neither writes it into the spec unless asked** (see the terms below). A spec that
has it carries it to the schematic symbol, where the ``digikey`` BOM variant reads
it::

    part["distributor_pns"] = {"digikey": {"pn": "296-1395-5-ND",
                                           "mpn": "LM358P",
                                           "packaging": "Tube", "moq": 1}}

**A number belongs to one MPN and one packaging.** So it is stored beside the
MPN it was quoted for, and :func:`promote` writes it onto the symbol only when
that is still the part's MPN, character for character. A spec whose ``mpn`` was
edited after the search loses the number, and :func:`number_warnings` says so once
in ``build_project``'s ``warnings``. :func:`stamp` and :func:`drop_stale` do the
same when a new search changes the MPN.

**A number has a minimum order.** One above 1 goes on the symbol too
(:data:`MOQ_PROPERTY`), together with the number it is for, so that the BOM can
mark a line that buys fewer.

**Mouser numbers are never carried.** The Mouser Search API's terms (section 4,
``design/mouser_search_api_tos_2013-03-11.txt``) forbid recording or storing
returned content, and a symbol property is a file. :func:`stamp` reads DigiKey
listings only, and :func:`promote` refuses a ``mouser`` entry. A person can
still type a number into the symbol's ``Mouser`` property themselves.

**DigiKey numbers are kept only on request.** DigiKey's API User Agreement
(``developer.digikey.com/api-user-agreement``, text read 2026-12-23) allows the use
of its data in an internal purchasing application (1, 3.1). It forbids passing the
data to third parties (3.2 iv) and building a database of one's own from it (5.1 e),
and asks for its deletion when the agreement ends (7, 9). A schematic is a file that
gets shared, so whoever asks for the numbers has to keep the project inside their own
organisation or take them out first. This is a reading by the authors of this code,
not legal advice, and DigiKey may change the terms (12).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

#: The spec key a part carries its quoted numbers under.
SPEC_KEY = "distributor_pns"

#: Said with a DigiKey number that was found and not written.
NOT_KEPT = ("DigiKey's numbers for these picks are in this report only: DigiKey's API "
            "agreement (3.2 iv) forbids passing its data to third parties, and a schematic "
            "gets shared. keep_digikey_numbers=True writes them, for a project that stays "
            "inside your organisation")

#: Symbol property → every spelling read for it, first non-empty wins. The key
#: itself is the spelling written.
PROPERTY_ALIASES: dict[str, tuple[str, ...]] = {
    "DigiKey": ("DigiKey", "DigiKey_PN", "Digi-Key_PN", "DigiKey Part Number",
                "Digi-Key Part Number"),
    "Mouser": ("Mouser", "Mouser_PN", "Mouser Part Number"),
}

#: Symbol property with a number's minimum order, ``"<number>: <quantity>"``. The
#: number is in it so that a number edited in KiCad does not keep the old minimum.
MOQ_PROPERTY = "DigiKey_MOQ"

#: Distributors whose number this code writes to a file → the property it goes in.
#: Only from a spec that has the number, which takes a request (module docstring).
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
        if any(minimum_order(props, d["value"]) for d in dropped):
            gone.add(MOQ_PROPERTY)
        part["properties"] = {k: v for k, v in props.items() if k not in gone}
    return dropped


def _checked_numbers(part: dict) -> dict[str, dict]:
    """``part``'s quoted numbers by distributor; raises on a malformed block."""
    numbers = part.get(SPEC_KEY)
    if not numbers:
        return {}
    if not isinstance(numbers, dict) or not all(
            isinstance(v, dict) and _text(v.get("pn")) for v in numbers.values()):
        msg = (f"part {part.get('ref', '?')}: {SPEC_KEY} must map a distributor to "
               f'{{"pn": ..., "mpn": ...}}, got {numbers!r}')
        raise ValueError(msg)
    return numbers


def _refusal(source: str, entry: dict, props: dict) -> str | None:
    """Why ``entry`` may not go on a symbol with ``props``, or ``None``."""
    prop = STORABLE.get(source)
    if prop is None:
        return (f"the {source} part number was not written to the schematic"
                + (" (Mouser's API terms, section 4, forbid storing it)"
                   if source == "mouser" else " (unknown distributor)"))
    mpn = _text(props.get("MPN"))
    if mpn and _text(entry.get("mpn")) == mpn:
        return None
    return (f"{prop} number {entry['pn']} is for MPN "
            f"{_text(entry.get('mpn')) or '(not stated)'}, but the part's MPN is "
            f"{mpn or '(none)'}; the number was not written")


def _set_by_hand(source: str, props: dict) -> bool:
    names = PROPERTY_ALIASES.get(STORABLE.get(source, ""), ())
    return any(_text(props.get(name)) for name in names)


def _minimum(entry: dict) -> int:
    """``entry``'s minimum order; 1 when it states none that can be read."""
    try:
        return int(entry.get("moq") or 1)
    except (TypeError, ValueError):
        return 1


def promote(part: dict, props: dict) -> dict:
    """``props`` plus the property of each number that may be written.

    ``props`` is the part's merged symbol properties, ``MPN`` included. A
    spelling already set by hand wins. Returns ``props`` itself when there is
    nothing to add, so a spec without numbers emits what it always did. Silent
    about a number it leaves out, because a build parses its spec many times:
    :func:`number_warnings` names them."""
    out = props
    for source, entry in _checked_numbers(part).items():
        if _set_by_hand(source, out) or _refusal(source, entry, out):
            continue
        pn = _text(entry["pn"])
        out = {**out, STORABLE[source]: pn}
        if _minimum(entry) > 1:
            out[MOQ_PROPERTY] = f"{pn}: {_minimum(entry)}"
    return out


def minimum_order(props: dict, pn: str) -> int | None:
    """The minimum order :data:`MOQ_PROPERTY` in ``props`` states for ``pn``."""
    number, _, quantity = _text(props.get(MOQ_PROPERTY)).rpartition(": ")
    return int(quantity) if pn and number == pn and quantity.isdigit() else None


def number_warnings(spec: Any, parts: Iterable[Any]) -> list[str]:
    """What a build has to say about its spec's quoted numbers, once each.

    ``parts`` are the parsed parts (``ref``, ``properties``, ``dnp``). Two things
    are named: a number that was not written, and a number whose minimum order is
    more than one board uses."""
    raw = spec.get("parts") if isinstance(spec, dict) else None
    entries = {p.get("ref"): p for p in raw or [] if isinstance(p, dict) and p.get(SPEC_KEY)}
    out: list[str] = []
    short: dict[tuple[str, int], list[str]] = {}
    seen = set()
    for part in parts:
        if part.ref not in entries or part.ref in seen:   # a multi-unit part repeats
            continue
        seen.add(part.ref)
        for source, entry in _checked_numbers(entries[part.ref]).items():
            why = None if _set_by_hand(source, part.properties) else _refusal(
                source, entry, part.properties)
            if why:
                out.append(f"part {part.ref}: {why}")
            pn = _text(part.properties.get(STORABLE.get(source, "")))
            minimum = minimum_order(part.properties, pn)
            if minimum and not part.dnp:
                short.setdefault((pn, minimum), []).append(part.ref)
    out += [f"DigiKey number {pn} has a minimum order of {minimum}; one board uses "
            f"{len(refs)} ({', '.join(refs)})"
            for (pn, minimum), refs in short.items() if len(refs) < minimum]
    return out
