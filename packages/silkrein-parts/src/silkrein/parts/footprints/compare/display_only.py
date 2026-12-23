"""#597 — candidates without the data of a vendor that may not be stored.

Mouser's terms (section 4) forbid storing anything its API returned, so a comparison that
is saved must not depend on it. Filtering the finished page would not do: a rank, a reason
or "this value differs" can give a Mouser value away. The data is therefore taken out
first, and what is saved is computed again from what is left.

* A candidate that only such a vendor lists is left out. Its part number is that vendor's
  answer too, unless the caller has a datasheet table, curves or ``part_thermal`` of
  exactly that number: then it stays as a bare part number.
* A merged candidate falls back to what the other vendors say, which the merge left in
  ``without_display_only``. A merged record without that key keeps only what names another
  vendor as its source, and its part number where an offer that is kept has it, or none has.

A record that says nothing of its vendor cannot be recognised here.
"""
from __future__ import annotations

from collections.abc import Collection
from urllib.parse import urlsplit

from silkrein.core.pin_limits import normalize_mpn

_VENDOR = "mouser"
#: Of a merged record, what one offer states of the part it sells.
_FROM_OFFER = ("mpn", "manufacturer", "unit_price", "currency", "price_breaks",
               "quantity_available", "minimum_order_quantity", "packaging", "packagings",
               "lead_time", "product_status", "product_url", "retrieved_at")
#: What the caller may have added to a record; no search returns it.
CALLERS_OWN = ("footprint", "pins", "pins_source", "height_mm", "area_mm2",
               "courtyard_mm2", "effective_capacitance", "dc_bias_curve")


def names_vendor(text: object) -> bool:
    return _VENDOR in str(text or "").lower()


def _marked(record: dict) -> bool:
    """Is this record or offer itself a display-only vendor's?"""
    return bool(names_vendor(record.get("source")) or record.get("mouser_pn")
                or names_vendor(record.get("attribution"))
                or (record.get("display_only") and not record.get("vendor_offers")))


def holds_display_only(candidate: dict) -> bool:
    """Is any of a candidate's data from a vendor whose data may not be stored?"""
    return bool(
        _marked(candidate) or candidate.get("display_only")
        or any(names_vendor(s) for s in candidate.get("sources") or ())
        or any(_marked(o) for o in candidate.get("vendor_offers") or ())
        or any(names_vendor(v) for vs in (candidate.get("parameter_sources") or {}).values()
               for v in vs)
        or any(names_vendor(v.get("source")) for c in candidate.get("parameter_conflicts") or ()
               for v in c.get("values") or ()))


def _own_parameters(candidate: dict) -> dict:
    """The parameters that another vendor states in its own words."""
    vendors = candidate.get("parameter_sources") or {}
    conflicts = {c.get("parameter"): c.get("values") or ()
                 for c in candidate.get("parameter_conflicts") or ()}
    out = {}
    for name, value in (candidate.get("parameters") or {}).items():
        said = [v["value"] for v in conflicts.get(name, ()) if not names_vendor(v.get("source"))]
        first = next(iter(vendors.get(name) or ()), None)
        if said:
            out[name] = said[0]
        elif first and not names_vendor(first) and name not in conflicts:
            out[name] = value       # the first vendor named is the one it is quoted from
    return out


def _kept_number(candidate: dict, offers: list[dict]) -> str | None:
    """The part number, unless of all the offers only one that is not kept has it."""
    named = next((o["mpn"] for o in offers if o.get("mpn")), None)
    if named or any(o.get("mpn") for o in candidate.get("vendor_offers") or ()):
        return named
    return candidate.get("mpn")


def _rebuilt(candidate: dict, offers: list[dict], number: str) -> dict:
    """A merged candidate from the offers that may be kept."""
    out = {"mpn": number}
    out.update({k: offers[0].get(k) for k in _FROM_OFFER if offers[0].get(k) is not None})
    out.update({k: candidate[k] for k in CALLERS_OWN if k in candidate})
    return {**out, "parameters": _own_parameters(candidate), "vendor_offers": offers,
            "sources": sorted({str(o.get("source")) for o in offers}), "display_only": False}


def without_display_only(candidate: dict, known: Collection[str] = ()) -> dict | None:
    """``candidate`` with nothing of such a vendor in it, or ``None`` when nothing is left.
    ``known`` are the normalised part numbers the caller has from elsewhere."""
    if not holds_display_only(candidate):
        out = {k: v for k, v in candidate.items() if k != "without_display_only"}
    elif (offers := [o for o in candidate.get("vendor_offers") or () if not _marked(o)]) and (
            number := _kept_number(candidate, offers)):
        rest = candidate.get("without_display_only")
        if isinstance(rest, dict):
            out = {**{k: v for k, v in candidate.items() if k != "without_display_only"},
                   **rest, "vendor_offers": offers}
            out = {k: v for k, v in out.items()
                   if v is not None or k not in ("parameter_sources", "parameter_conflicts")}
        else:
            out = _rebuilt(candidate, offers, number)
        if holds_display_only(out):         # a hand-made remainder that does not hold up
            out = _rebuilt({}, offers, number)
    else:
        key = normalize_mpn(str(candidate.get("mpn") or ""))
        name = next((n for n in known if key and normalize_mpn(n) == key), None)
        return None if name is None else {"mpn": name}
    return {k: v for k, v in out.items()
            if not (k.endswith("_url") and names_vendor(urlsplit(str(v or "")).netloc))}


__all__ = ["CALLERS_OWN", "holds_display_only", "names_vendor", "without_display_only"]
