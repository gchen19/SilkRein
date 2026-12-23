"""Phase 11c — generic extracted parts -> real buyable MPNs.

Phase 11a/11b produce a circuit whose parts are GENERIC: the primary IC keeps
its datasheet part number, but passives are class+value only ("capacitor",
"10uF") and footprints are placeholder catalog keys. To actually order a board
the agent needs concrete manufacturer part numbers (MPNs) with stock, price,
and the real package.

This module bridges that gap by querying a part-search backend (DigiKey's
``search_parts`` by default) and picking the best in-stock candidate per part.
It is deliberately decoupled from the CAD-download path (Phase 10b/10d): here
we only SELECT a part (MPN + specs); fetching its footprint/symbol is a
separate, already-built step.

Design choices:
  - ``search_fn`` is injectable, so the whole resolver is unit-testable
    offline with a fake search — no API key, no network. The default lazily
    constructs a :class:`DigiKeyBackend` and calls ``search_parts``.
  - DESIGN-DEPENDENT values (feedback dividers, current-program resistors —
    the ones Phase 11 already flags) are NOT resolved: their value isn't
    fixed until the user picks a target rail, so an MPN would be misleading.
    They're reported for the user to fill in.
  - "Best" candidate is deterministic: prefer in-stock, then Active
    lifecycle, then a manufacturer preference list, then lowest unit price,
    with the MPN string as the final stable tie-break. Same inputs -> same
    pick, every run.
  - Never raises on a search miss: an unresolved part is recorded in the
    report and left generic, so the template still builds.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from silkrein.parts.authoring import distributor_pn


class ToSComplianceError(RuntimeError):
    """Raised when a search backend's licensing terms forbid this operation.

    A backend that marks itself ``display_only`` (e.g. the Mouser Search API,
    whose ToS §4 forbids caching/recording/storing any returned content) cannot
    be used with :func:`resolve_circuit_mpns`: that function bakes the resolved
    MPN / price / stock into the circuit it returns, which the caller then saves
    to a spec — i.e. it *persists* the content. Use the backend's
    ``search_parts`` directly for live, non-persisted display instead.
    """

# A search backend is any callable matching DigiKeyBackend.search_parts:
#   (keywords, *, limit, manufacturer) -> (list[PartListing], meta_dict)
# We accept either the (listings, meta) tuple or a bare list, and read only
# PartListing attributes, so any object with those fields works.
SearchFn = Callable[..., Any]


# Parameter keys DigiKey uses for the physical package (checked in order).
_PACKAGE_PARAM_KEYS = (
    "Package / Case", "Supplier Device Package", "Package", "Case",
)


def _listing_package(c: Any) -> Optional[str]:
    """Best-effort package string from a PartListing's parameters dict."""
    params = getattr(c, "parameters", None) or {}
    for k in _PACKAGE_PARAM_KEYS:
        v = params.get(k)
        if v:
            return str(v)
    return None


def _unwrap(result: Any) -> list:
    """search_parts returns (listings, meta); tolerate a bare list too."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], list):
        return result[0]
    return list(result or [])


_PASSIVE_CLASSES = {
    "capacitor", "resistor", "inductor", "diode", "led",
    "thermistor", "ferrite", "crystal", "fuse",
}

# Generic class -> the noun used in a keyword search.
_CLASS_QUERY_NOUN = {
    "capacitor": "capacitor",
    "resistor": "resistor",
    "inductor": "inductor",
    "diode": "diode",
    "led": "LED",
    "thermistor": "thermistor NTC",
    "ferrite": "ferrite bead",
    "crystal": "crystal",
    "fuse": "fuse",
}


@dataclass
class MpnChoice:
    """The resolved MPN for one part, plus the runner-up count for review."""
    ref: str
    mpn: str
    manufacturer: str
    unit_price: Optional[float]
    currency: str
    stock: Optional[int]
    package: Optional[str]
    datasheet_url: Optional[str]
    lifecycle: Optional[str]
    query: str
    candidates_considered: int
    # DigiKey's number for exactly this MPN, and the packaging it buys (#470).
    digikey_pn: str | None = None
    digikey_packaging: str | None = None
    digikey_moq: int | None = None

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "mpn": self.mpn, "manufacturer": self.manufacturer,
            "unit_price": self.unit_price, "currency": self.currency,
            "stock": self.stock, "package": self.package,
            "datasheet_url": self.datasheet_url, "lifecycle": self.lifecycle,
            "query": self.query, "candidates_considered": self.candidates_considered,
            "digikey_pn": self.digikey_pn,
            "digikey_packaging": self.digikey_packaging,
            "digikey_moq": self.digikey_moq,
        }


@dataclass
class MpnReport:
    """What the resolver did, for the agent loop / review gate."""
    resolved: list[MpnChoice] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)        # {ref, query, reason}
    skipped_design_dependent: list[str] = field(default_factory=list)  # refs
    total_unit_cost: float = 0.0
    currency: str = "USD"
    # hand-set distributor numbers removed because the MPN changed (#470)
    dropped_distributor_numbers: list[dict] = field(default_factory=list)
    # why the DigiKey numbers above are not in the circuit, when they are not
    note: str | None = None

    @property
    def ok(self) -> bool:
        return not self.unresolved

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "resolved": [c.to_dict() for c in self.resolved],
            "unresolved": self.unresolved,
            "skipped_design_dependent": self.skipped_design_dependent,
            "resolved_count": len(self.resolved),
            "total_unit_cost": round(self.total_unit_cost, 4),
            "currency": self.currency,
            "dropped_distributor_numbers": self.dropped_distributor_numbers,
            **({"note": self.note} if self.note else {}),
        }


# Manufacturer preference for ties — broadly-available, well-characterized
# vendors first. Not exhaustive; only breaks ties between otherwise-equal hits.
_MFR_PREFERENCE = [
    "murata", "tdk", "samsung", "yageo", "kemet", "vishay", "taiyo yuden",
    "wurth", "bourns", "texas instruments", "nexperia", "onsemi", "diodes",
]


def _mfr_rank(manufacturer: Optional[str]) -> int:
    m = (manufacturer or "").strip().lower()
    for i, pref in enumerate(_MFR_PREFERENCE):
        if pref in m:
            return i
    return len(_MFR_PREFERENCE)


def _candidate_sort_key(c: Any, prefer_in_stock: bool) -> tuple:
    """Deterministic best-first ordering. Lower tuple sorts first (= better)."""
    stock = getattr(c, "quantity_available", None) or 0
    in_stock = stock > 0
    status = (getattr(c, "product_status", None) or "").strip().lower()
    active = status == "active"
    price = getattr(c, "unit_price", None)
    price_key = price if isinstance(price, (int, float)) else float("inf")
    mpn = getattr(c, "mpn", "") or ""
    return (
        0 if (in_stock or not prefer_in_stock) else 1,  # in-stock first
        0 if active else 1,                              # Active lifecycle first
        _mfr_rank(getattr(c, "manufacturer", None)),     # preferred mfr
        price_key,                                       # cheapest
        mpn,                                             # stable tie-break
    )


def _build_query(part: dict) -> str:
    """Keyword query for one generic part: '<value> <class-noun> [package]'."""
    ptype = (part.get("type") or "").strip().lower()
    value = (part.get("value") or "").strip()
    pkg = (part.get("package") or "").strip()
    if ptype not in _PASSIVE_CLASSES:
        # An IC / part-numbered component — search by its part number directly.
        return value or ptype
    noun = _CLASS_QUERY_NOUN.get(ptype, ptype)
    parts = [p for p in (value, noun, pkg) if p]
    return " ".join(parts)


def _is_ic(part: dict) -> bool:
    return (part.get("type") or "").strip().lower() not in _PASSIVE_CLASSES


def resolve_circuit_mpns(
    circuit: dict,
    *,
    search_fn: Optional[SearchFn] = None,
    prefer_in_stock: bool = True,
    search_limit: int = 10,
    resolve_passives: bool = True,
    keep_digikey_numbers: bool = False,
) -> tuple[dict, MpnReport]:
    """Resolve each generic part in ``circuit`` to a concrete MPN.

    ``circuit`` is the 11a ``to_spec_dict()`` / ground-truth shape (the parts
    list with ``ref``/``type``/``value``; ``design_dependent_values`` naming
    the refs whose value the user must choose).

    ``search_fn`` is any callable with the ``search_parts`` shape; when None a
    :class:`DigiKeyBackend` is constructed lazily (needs DIGIKEY_CLIENT_ID/
    SECRET). Returns ``(annotated_circuit, report)``: a copy of ``circuit``
    whose parts gain ``mpn``/``manufacturer``/``unit_price``/``stock``/
    ``package``/``datasheet_url`` when resolved, plus an :class:`MpnReport`.
    DigiKey's own number for a pick is in the report. With
    ``keep_digikey_numbers=True`` the part also gains it as ``distributor_pns``
    (for exactly that MPN), which ``build_project`` writes to the symbol's
    ``DigiKey`` property; DigiKey's terms then ask you not to pass the project on
    (:mod:`silkrein.parts.authoring.distributor_pn`).
    Design-dependent parts and search misses are left generic and reported.
    """
    if search_fn is None:
        from silkrein.parts.footprints.digikey import DigiKeyBackend
        search_fn = DigiKeyBackend().search_parts

    # ToS guard: a display-only backend (e.g. Mouser) forbids persisting its
    # returned content (no cache/record/store, §4). This function bakes the
    # resolved MPN/price/stock into the circuit it returns — which the caller
    # saves — so refuse such a backend outright rather than silently violating
    # its terms. The check reads the bound backend behind a search_fn method;
    # plain-function fakes (no ``__self__``) and non-marked backends pass through.
    _backend = getattr(search_fn, "__self__", None)
    if getattr(_backend, "display_only", False):
        _name = getattr(_backend, "name", type(_backend).__name__)
        raise ToSComplianceError(
            f"backend {_name!r} is display-only: its terms forbid caching or "
            f"storing returned content, but resolve_circuit_mpns persists the "
            f"resolved MPN/price/stock into the circuit spec. Use "
            f"{_name}.search_parts() for live, non-persisted display instead."
        )

    design_dep = set(circuit.get("design_dependent_values", []) or [])
    report = MpnReport()

    parts_out: list[dict] = []
    for part in circuit.get("parts", []):
        ref = part.get("ref", "")
        new_part = dict(part)
        is_ic = _is_ic(part)

        # Skip passives entirely if asked (IC-only mode), and skip any part
        # whose value the user still has to choose.
        if (not is_ic and not resolve_passives):
            parts_out.append(new_part)
            continue
        if ref in design_dep:
            report.skipped_design_dependent.append(ref)
            parts_out.append(new_part)
            continue
        # A passive with no value can't be searched meaningfully.
        if not is_ic and not (part.get("value") or "").strip():
            report.unresolved.append(
                {"ref": ref, "query": "", "reason": "passive has no value"})
            parts_out.append(new_part)
            continue

        query = _build_query(part)
        mfr_hint = part.get("manufacturer")
        try:
            candidates = _unwrap(search_fn(
                query, limit=search_limit, manufacturer=mfr_hint))
        except Exception as e:  # never let a backend error break the template
            report.unresolved.append(
                {"ref": ref, "query": query, "reason": f"search error: {e}"})
            parts_out.append(new_part)
            continue

        if not candidates:
            report.unresolved.append(
                {"ref": ref, "query": query, "reason": "no candidates"})
            parts_out.append(new_part)
            continue

        best = min(candidates,
                   key=lambda c: _candidate_sort_key(c, prefer_in_stock))
        choice = MpnChoice(
            ref=ref,
            mpn=getattr(best, "mpn", "") or "",
            manufacturer=getattr(best, "manufacturer", "") or "",
            unit_price=getattr(best, "unit_price", None),
            currency=getattr(best, "currency", "USD") or "USD",
            stock=getattr(best, "quantity_available", None),
            package=_listing_package(best),
            datasheet_url=getattr(best, "datasheet_url", None) or None,
            lifecycle=getattr(best, "product_status", None) or None,
            query=query,
            candidates_considered=len(candidates),
        )
        quoted = distributor_pn.quoted_number(best, choice.mpn)
        if quoted:
            choice.digikey_pn = quoted["pn"]
            choice.digikey_packaging = quoted.get("packaging")
            choice.digikey_moq = quoted.get("moq")
        report.resolved.append(choice)
        report.dropped_distributor_numbers += distributor_pn.drop_stale(
            new_part, part.get("mpn"), choice.mpn, choice.digikey_pn)
        distributor_pn.stamp(new_part, quoted if keep_digikey_numbers else None)
        if quoted and not keep_digikey_numbers:
            report.note = distributor_pn.NOT_KEPT
        if isinstance(choice.unit_price, (int, float)):
            report.total_unit_cost += choice.unit_price
            report.currency = choice.currency

        new_part["mpn"] = choice.mpn
        new_part["manufacturer"] = choice.manufacturer
        if choice.unit_price is not None:
            new_part["unit_price"] = choice.unit_price
        if choice.stock is not None:
            new_part["stock"] = choice.stock
        if choice.package:
            new_part["package"] = choice.package
        if choice.datasheet_url:
            new_part["datasheet_url"] = choice.datasheet_url
        parts_out.append(new_part)

    annotated = {**circuit, "parts": parts_out}
    return annotated, report


__all__ = ["MpnChoice", "MpnReport", "ToSComplianceError", "resolve_circuit_mpns"]
