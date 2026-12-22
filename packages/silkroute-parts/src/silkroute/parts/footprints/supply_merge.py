"""One candidate from several distributors' listings of the same part (#581).

The merged record used to take every field from the best-ranked listing. When
that was a cheap one with few parameters, the other vendor's failing value was
lost, and a part that fails the spec came back as ``marginal`` and as ``best``.
Here each fact is taken from whichever listing states it, and vendors that
state different values are named:

* ``parameters`` stays a flat ``{name: value}`` map: every parameter any vendor
  gives, with the best-ranked vendor's value where several give one.
* ``parameter_sources`` says which vendors gave each.
* ``parameter_conflicts`` lists each parameter whose values differ, with every
  vendor's value. Triage judges all of them and keeps the least favourable
  (:func:`~silkroute.parts.footprints.triage_attributes.field_readings`).
"""
from __future__ import annotations

from typing import Any

from silkroute.parts.footprints.triage_checks import (
    _LIFECYCLE_FAIL,
    _LIFECYCLE_MARGINAL,
)
from silkroute.parts.footprints.triage_packages import packages_agree
from silkroute.parts.footprints.triage_units import parse_quantity, parse_range

__all__ = ["merge_facts", "merge_parameters", "stock_summary"]

#: Parameters of a vendor's offer, not of the part: they differ by nature.
_OFFER_PARAMETERS = frozenset({
    "Packaging", "Standard Pack Qty", "Standard Package", "Factory Pack Quantity"})
#: Facts about the part that a better-ranked listing may leave blank.
_DESCRIPTIVE = ("manufacturer", "description", "datasheet_url", "category", "rohs_status")


def _blank(v: Any) -> bool:
    return v is None or str(v).strip() in ("", "-")


def _fold(v: str) -> frozenset[str]:
    return frozenset(" ".join(p.split()).casefold() for p in v.split(","))


def _same_value(name: str, a: str, b: str) -> bool:
    """Do two vendors' texts say the same thing (``500mA`` and ``0.5 A``)?

    Letter case is ignored only where neither text is a quantity: ``10 mOhms`` is
    not ``10 MOhms``, and ``10UF`` cannot be read while ``10uF`` can."""
    if "package" in name.lower():
        return _fold(a) == _fold(b) or packages_agree(a, b)
    if "@" in a or "@" in b:            # the condition is part of the value
        pa, pb = a.split("@"), b.split("@")
        return len(pa) == len(pb) and all(
            _same_value(name, x, y) for x, y in zip(pa, pb, strict=True))
    for parse in (parse_quantity, parse_range):
        qa, qb = parse(a), parse(b)
        if (qa is None) != (qb is None):
            return False
        if qa is not None and qb is not None:
            pa, pb = (q if isinstance(q, tuple) else (q,) for q in (qa, qb))
            return all(x.unit == y.unit and abs(x.value - y.value)
                       <= 1e-9 * max(abs(x.value), abs(y.value))
                       for x, y in zip(pa, pb, strict=True))
    return _fold(a) == _fold(b)


def _parameter_rows(group: list[dict]) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {}
    for c in group:
        for name, value in (c.get("parameters") or {}).items():
            row = {"source": c.get("source"), "value": value}
            if not _blank(value) and row not in rows.setdefault(name, []):
                rows[name].append(row)
    return rows


def merge_parameters(group: list[dict]) -> dict:
    """``parameters`` of the listings in ``group`` (best-ranked first), with
    ``parameter_sources`` when there are several listings and
    ``parameter_conflicts`` when any two of them differ."""
    rows = {k: v for k, v in _parameter_rows(group).items() if v}
    out: dict[str, Any] = {"parameters": {k: v[0]["value"] for k, v in rows.items()}}
    if len(group) < 2:
        return out
    out["parameter_sources"] = {
        k: list(dict.fromkeys(r["source"] for r in v)) for k, v in rows.items()}
    conflicts = [
        {"parameter": k, "values": v} for k, v in rows.items()
        if k not in _OFFER_PARAMETERS
        and any(not _same_value(k, str(v[0]["value"]), str(r["value"])) for r in v[1:])]
    status = _status_rows(group)
    if len({_status_rank(r["value"]) for r in status}) > 1:
        conflicts.append({"parameter": "product_status", "values": status})
    if conflicts:
        out["parameter_conflicts"] = conflicts
    return out


def _status_rank(status: Any) -> int:
    """0 the part is going away, 1 not for new designs, 2 active, 3 a status that
    says nothing about the part (``New at Mouser``, ``Discontinued at Digi-Key``)."""
    low = str(status or "").strip().lower()
    if " at " in low:
        return 3
    if any(k in low for k in _LIFECYCLE_FAIL):
        return 0
    if any(k in low for k in _LIFECYCLE_MARGINAL):
        return 1
    return 2 if low == "active" else 3


def _status_rows(group: list[dict]) -> list[dict]:
    return [{"source": c.get("source"), "value": c["product_status"]} for c in group
            if _status_rank(c.get("product_status")) < 3]


def merge_facts(group: list[dict]) -> dict:
    """The descriptive fields, each from the first listing that states it, and the
    lifecycle status: the least favourable one a vendor gives for the part."""
    out = {k: next((c[k] for c in group if not _blank(c.get(k))), group[0].get(k))
           for k in _DESCRIPTIVE}
    stated = [r["value"] for r in _status_rows(group)] or [
        c["product_status"] for c in group if not _blank(c.get("product_status"))]
    out["product_status"] = (min(stated, key=_status_rank) if stated
                             else group[0].get("product_status"))
    return out


def stock_summary(group: list[dict]) -> dict:
    """Stock over all vendors beside the largest one's. Two listings from one
    vendor share its stock, so each vendor counts once."""
    held: dict[str, int] = {}
    for c in group:
        qty = c.get("quantity_available")
        if isinstance(qty, (int, float)) and not isinstance(qty, bool):
            key = str(c.get("source"))
            held[key] = max(held.get(key, 0), int(qty))
    return {"stock_total": sum(held.values()) if held else None,
            "stock_largest_source": max(held.values()) if held else None}
