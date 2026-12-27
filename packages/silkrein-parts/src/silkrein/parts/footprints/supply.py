"""Unified part-supply surface: ``resolve_supply`` over DigiKey/Mouser/LCSC.

Issue SR-85: the distributor backends each expose their own selection call
(`DigiKeyBackend.search_parts`, `MouserBackend.search_parts`,
`LCSCBackend.resolve_lcsc_id`) with near-but-not-identical listing shapes.
This module normalizes them behind one call:

    resolve_supply("LM358DR") → {"best": <offer>, "offers": [...],
                                 "rationale": "...", "sources": {...}}

Every offer is a :class:`SupplyOffer` with the same fields regardless of
source. Per-backend failures degrade gracefully: a missing API key or a
network error becomes a ``sources[<name>]`` diagnostic, never an exception.

ToS note: Mouser's Search API results are display/selection-only (see
``MouserBackend.display_only``). Offers carry ``display_only=True`` so a
caller that intends to *persist* results (write MPNs/prices into a spec or
BOM) can pass ``for_persistence=True``, which excludes those sources —
mirroring the ``ToSComplianceError`` guard in ``authoring.mpn_resolver``.

LCSC serves no parametric/stock/price data through our backend — its offer
carries the resolved **LCSC part number** (``source_pn``), which is exactly
what the JLCPCB BOM variant of ``export_fab_package`` needs in the ``LCSC``
symbol field. ``annotate_lcsc_part_numbers`` stamps it onto a circuit spec's
parts for that flow.

JLC assembly enrichment (the rest of SR-85): pass ``jlc_catalog=True`` to
``resolve_supply`` / ``annotate_lcsc_part_numbers`` and LCSC offers gain a
``jlc_assembly`` block — basic-vs-extended library flag, JLC *assembly*
stock (distinct from LCSC retail stock), assembly MOQ, and JLC price tiers —
served by :mod:`kicad_mcp.footprints.jlc_catalog` (live endpoint, TTL cache,
optional on-disk snapshot fallback). Opt-in because it is an extra network
dependency; when the lookup fails the offer ships *without* the block plus a
diagnostic note — it never blocks resolution. Unlike Mouser data, the JLC
block is fine to persist (``for_persistence`` does not strip it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.footprints.backends import FootprintQuery
from silkrein.parts.footprints.supply_backends import (
    SupplyCapabilities,
    SupplyQuery,
    get_supply_backend,
    register_supply_backend,
    registered_supply_backends,
)
from silkrein.parts.footprints.supply_merge import (
    merge_facts,
    merge_parameters,
    stock_summary,
)
from silkrein.parts.footprints.triage_checks import _candidate_moq
from silkrein.parts.footprints.triage_purchase import _break_rows, offer_tie

__all__ = [
    "SupplyOffer",
    "resolve_supply",
    "find_parts_all",
    "list_supply_backends",
    "annotate_lcsc_part_numbers",
    "DEFAULT_SUPPLY_ORDER",
]

# Preference order: DigiKey first (richest parametrics, persistable),
# Mouser second (selection-only), LCSC last (ID resolution only — but the
# one that matters for JLCPCB assembly).
DEFAULT_SUPPLY_ORDER: tuple[str, ...] = ("digikey", "mouser", "lcsc")


@dataclass
class SupplyOffer:
    """One distributor's offer for a part, normalized across sources."""

    source: str                      # "digikey" | "mouser" | "lcsc"
    mpn: str
    source_pn: Optional[str] = None  # DigiKey PN / Mouser PN / LCSC ID
    manufacturer: Optional[str] = None
    description: Optional[str] = None
    package: Optional[str] = None
    unit_price: Optional[float] = None
    currency: Optional[str] = None
    price_breaks: list = field(default_factory=list)  # [{"qty", "unit_price"}]
    stock: Optional[int] = None
    moq: int | None = None        # the listing's, else its smallest break
    lifecycle: Optional[str] = None
    lead_time: Optional[str] = None
    rohs: Optional[str] = None
    datasheet_url: Optional[str] = None
    product_url: Optional[str] = None
    parameters: dict = field(default_factory=dict)
    display_only: bool = False       # ToS: must not be persisted into outputs
    attribution: Optional[str] = None
    # One row per packaging of a part the source sells in several (DigiKey: cut
    # tape, reel, ...), each with its own price breaks, MOQ and stock (#588).
    packagings: list = field(default_factory=list)
    # JLC assembly-catalog block (opt-in enrichment; persistable):
    # {"library_type": "basic"|"extended"|None, "preferred": bool,
    #  "assembly_stock": int|None, "assembly_moq": int|None,
    #  "price_tiers": [{"qty_from", "qty_to", "unit_price"}]}
    jlc_assembly: Optional[dict] = None

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "mpn": self.mpn,
            "source_pn": self.source_pn,
            "manufacturer": self.manufacturer,
            "description": self.description,
            "package": self.package,
            "unit_price": self.unit_price,
            "currency": self.currency,
            "price_breaks": list(self.price_breaks),
            "stock": self.stock,
            "moq": self.moq,
            "lifecycle": self.lifecycle,
            "lead_time": self.lead_time,
            "rohs": self.rohs,
            "datasheet_url": self.datasheet_url,
            "product_url": self.product_url,
            "parameters": dict(self.parameters),
            "display_only": self.display_only,
            **({"attribution": self.attribution} if self.attribution else {}),
            **({"packagings": list(self.packagings)} if self.packagings else {}),
            **({"jlc_assembly": dict(self.jlc_assembly)}
               if self.jlc_assembly is not None else {}),
        }


def _breaks(listing: Any) -> list[dict]:
    """The listing's ``[(qty, price), ...]`` as dict rows, smallest first."""
    return [{"qty": q, "unit_price": p}
            for q, p in _break_rows(getattr(listing, "price_breaks", None))]


def _moq(listing: Any) -> int | None:
    """The minimum order by triage's rule: the listing's, else its smallest break."""
    return _candidate_moq({
        "minimum_order_quantity": getattr(listing, "minimum_order_quantity", None),
        "price_breaks": _breaks(listing)})


def _offer_from_digikey(listing: Any) -> SupplyOffer:
    return SupplyOffer(
        source="digikey",
        mpn=getattr(listing, "mpn", "") or "",
        source_pn=getattr(listing, "digikey_pn", None),
        manufacturer=getattr(listing, "manufacturer", None),
        description=getattr(listing, "description", None),
        package=(getattr(listing, "parameters", None) or {}).get("Package / Case"),
        unit_price=getattr(listing, "unit_price", None),
        currency=getattr(listing, "currency", None),
        price_breaks=_breaks(listing),
        moq=_moq(listing),
        stock=getattr(listing, "quantity_available", None),
        lifecycle=getattr(listing, "product_status", None),
        rohs=getattr(listing, "rohs_status", None),
        datasheet_url=getattr(listing, "datasheet_url", None),
        product_url=getattr(listing, "product_url", None),
        parameters=dict(getattr(listing, "parameters", None) or {}),
        packagings=list(getattr(listing, "packagings", None) or []),
    )


def _offer_from_mouser(listing: Any) -> SupplyOffer:
    return SupplyOffer(
        source="mouser",
        mpn=getattr(listing, "mpn", "") or "",
        source_pn=getattr(listing, "mouser_pn", None),
        manufacturer=getattr(listing, "manufacturer", None),
        description=getattr(listing, "description", None),
        unit_price=getattr(listing, "unit_price", None),
        currency=getattr(listing, "currency", None),
        price_breaks=_breaks(listing),
        moq=_moq(listing),
        stock=getattr(listing, "quantity_available", None),
        lifecycle=getattr(listing, "product_status", None),
        lead_time=getattr(listing, "lead_time", None),
        rohs=getattr(listing, "rohs_status", None),
        datasheet_url=getattr(listing, "datasheet_url", None),
        product_url=getattr(listing, "product_url", None),
        parameters=dict(getattr(listing, "parameters", None) or {}),
        display_only=True,
        attribution="Data provided by Mouser Electronics (selection/display only)",
    )


def _offer_from_lcsc(
    lcsc_id: str, meta: dict, query: str,
    jlc_assembly: Optional[dict] = None,
) -> SupplyOffer:
    return SupplyOffer(
        source="lcsc",
        mpn=query,
        source_pn=lcsc_id,
        description=meta.get("matched_name"),
        package=meta.get("matched_package"),
        # LCSC retail supply data (stock/price) is not served by our
        # backend — fields stay None by design; see module docstring.
        # jlc_assembly (opt-in) carries the JLCPCB *assembly* catalog block.
        jlc_assembly=jlc_assembly,
    )


# --- JLC assembly-catalog enrichment ------------------------------------------


def _default_jlc_lookup() -> Callable[[str], dict]:
    """Build the real catalog lookup lazily (network + disk cache); tests
    inject their own ``jlc_lookup`` instead."""
    from silkrein.parts.footprints.jlc_catalog import JlcCatalog

    return JlcCatalog().lookup


def _jlc_assembly_block(part: dict) -> dict:
    """The normalized offer-level subset of a jlc_catalog part record."""
    return {
        "library_type": part.get("library_type"),
        "preferred": bool(part.get("preferred")),
        "assembly_stock": part.get("assembly_stock"),
        "assembly_moq": part.get("assembly_moq"),
        "price_tiers": list(part.get("price_tiers") or []),
    }


def _jlc_enrich(
    lcsc_id: str, lookup: Callable[[str], dict],
) -> tuple[Optional[dict], dict]:
    """Run one catalog lookup, degrade gracefully.

    Returns ``(jlc_assembly_block | None, diagnostic_meta)`` — a failed or
    not-found lookup yields ``(None, {...why...})`` and must never block
    supply resolution.
    """
    try:
        res = lookup(lcsc_id)
    except Exception as exc:  # noqa: BLE001 — enrichment is best-effort
        return None, {"error": f"jlc catalog lookup failed: {exc}"}
    if not isinstance(res, dict):
        return None, {"error": "jlc catalog lookup returned a non-dict"}
    diag = {k: res[k] for k in ("source", "found", "error", "note")
            if res.get(k) is not None}
    if res.get("ok") and res.get("found") and isinstance(res.get("part"), dict):
        return _jlc_assembly_block(res["part"]), diag
    return None, diag


# --- ranking -------------------------------------------------------------------


def _source_rank(source: str, prefer_order: tuple) -> int:
    try:
        return prefer_order.index(source)
    except ValueError:
        return len(prefer_order)


def _offer_sort_key(o: SupplyOffer, prefer_order: tuple) -> tuple:
    """Best-first ordering (lower sorts first).

    Generalizes ``mpn_resolver._candidate_sort_key`` across sources:
    in-stock, then Active lifecycle, then *has supply data at all* (an
    LCSC ID-only offer never outranks a real stocked offer), then price,
    then the caller's source preference, then MPN for determinism.
    """
    stock = o.stock or 0
    active = (o.lifecycle or "").strip().lower() == "active"
    has_supply_data = o.unit_price is not None or o.stock is not None
    price = o.unit_price if isinstance(o.unit_price, (int, float)) else float("inf")
    return (
        0 if stock > 0 else 1,
        0 if active else 1,
        0 if has_supply_data else 1,
        price,
        _source_rank(o.source, prefer_order),
        o.mpn or "",
    )


def _rationale(ranked: list, prefer_order: tuple) -> str:
    """A stable 'why this one over the next' sentence for the winner."""
    if not ranked:
        return "no offers found"
    best = ranked[0]
    why = [f"{best.source} {best.mpn}"]
    if best.stock:
        why.append(f"{best.stock} in stock")
    if (best.lifecycle or "").strip().lower() == "active":
        why.append("Active lifecycle")
    if best.unit_price is not None:
        cur = best.currency or "USD"
        why.append(f"{best.unit_price} {cur} @1")
    head = "; ".join(why)
    if len(ranked) < 2:
        return f"{head}; only offer"
    nxt = ranked[1]
    kb, kn = (_offer_sort_key(best, prefer_order), _offer_sort_key(nxt, prefer_order))
    if kb[0] < kn[0]:
        edge = "in stock while runner-up is not"
    elif kb[1] < kn[1]:
        edge = f"Active lifecycle vs {nxt.lifecycle or 'unknown'}"
    elif kb[2] < kn[2]:
        edge = f"has stock/price data; {nxt.source} offer is ID-only"
    elif kb[3] < kn[3]:
        edge = f"cheaper than {nxt.source} ({nxt.unit_price} vs {best.unit_price})"
    elif kb[4] < kn[4]:
        edge = f"preferred source over {nxt.source}"
    else:
        edge = f"ties with {nxt.source} {nxt.mpn}; MPN order"
    return f"{head}; beats {nxt.source} {nxt.mpn}: {edge}"


# --- the unified surface ---------------------------------------------------------


def _default_backend(name: str):
    from silkrein.parts.footprints.registry import get_backend

    return get_backend(name)


def resolve_supply(
    query: str,
    *,
    sources: Optional[list] = None,
    limit: int = 5,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
    for_persistence: bool = False,
    prefer_order: Optional[tuple] = None,
    backend_factory: Callable[[str], Any] = _default_backend,
    jlc_catalog: bool = False,
    jlc_lookup: Optional[Callable[[str], dict]] = None,
) -> dict:
    """Resolve stock/price/lifecycle/MOQ for ``query`` across distributors.

    ``query`` is an MPN or keyword string. ``sources`` defaults to
    ``DEFAULT_SUPPLY_ORDER``; unknown or unavailable sources are skipped
    with a per-source diagnostic, and one backend erroring never hides the
    others' results. ``for_persistence=True`` excludes display-only sources
    (Mouser) so the result may legally be written into specs/BOMs.

    ``jlc_catalog=True`` (opt-in: extra network dependency) enriches the
    LCSC offer with a ``jlc_assembly`` block — JLCPCB basic/extended
    library flag, assembly stock, assembly MOQ, price tiers — via
    :mod:`kicad_mcp.footprints.jlc_catalog`. A failed lookup degrades to a
    ``sources["lcsc"]["jlc_catalog"]`` diagnostic; it never blocks
    resolution. The block is persistable (not display-only).

    Returns ``{"ok", "query", "best", "rationale", "offers", "sources"}``
    with offers ranked best-first (see ``_offer_sort_key``), and ``display_only``
    + ``attribution`` when a Mouser offer is among them, as ``find_parts_all``.
    """
    prefer = tuple(prefer_order or DEFAULT_SUPPLY_ORDER)
    wanted = [s.lower().strip() for s in (sources or list(prefer))]
    offers: list = []
    source_meta: dict = {}
    for name in wanted:
        if name not in DEFAULT_SUPPLY_ORDER:
            source_meta[name] = {"skipped": f"unknown supply source {name!r}"}
            continue
        if for_persistence and name == "mouser":
            source_meta[name] = {
                "skipped": "display-only source excluded (for_persistence=True)"
            }
            continue
        try:
            backend = backend_factory(name)
        except Exception as exc:  # noqa: BLE001 — registry/init failure is a skip
            source_meta[name] = {"error": f"backend init failed: {exc}"}
            continue
        ok, why = backend.available()
        if not ok:
            source_meta[name] = {"skipped": why}
            continue
        try:
            if name == "lcsc":
                lcsc_id, meta = backend.resolve_lcsc_id(
                    FootprintQuery(part_number=query, manufacturer=manufacturer)
                )
                if lcsc_id:
                    jlc_block, jlc_diag = (None, None)
                    if jlc_catalog:
                        jlc_block, jlc_diag = _jlc_enrich(
                            lcsc_id, jlc_lookup or _default_jlc_lookup()
                        )
                    offers.append(
                        _offer_from_lcsc(lcsc_id, meta, query, jlc_block)
                    )
                    if jlc_diag is not None:
                        meta = {**meta, "jlc_catalog": jlc_diag}
                source_meta[name] = {"returned": 1 if lcsc_id else 0, **meta}
            else:
                listings, meta = backend.search_parts(
                    query, limit=limit, manufacturer=manufacturer
                )
                adapter = (_offer_from_digikey if name == "digikey"
                           else _offer_from_mouser)
                offers.extend(adapter(li) for li in listings)
                source_meta[name] = {
                    "returned": len(listings),
                    **({"error": meta["error"]} if meta.get("error") else {}),
                }
        except Exception as exc:  # noqa: BLE001 — a backend crash is a diagnostic
            source_meta[name] = {"error": str(exc)}
    if in_stock_only:
        offers = [o for o in offers if (o.stock or 0) > 0]
    offers.sort(key=lambda o: _offer_sort_key(o, prefer))
    best = offers[0] if offers else None
    return {
        "ok": True,
        "query": query,
        "best": best.to_dict() if best else None,
        "rationale": _rationale(offers, prefer),
        "offers": [o.to_dict() for o in offers],
        "sources": source_meta,
        **_display_only_mark(offers),
    }


def _display_only_mark(offers: list) -> dict:
    """The mark of a whole result that holds Mouser's data (ToS §4, §5; #889)."""
    if not any(o.display_only for o in offers):
        return {}
    from silkrein.parts.footprints.mouser import ATTRIBUTION
    return {"display_only": True, "attribution": ATTRIBUTION}


# --- unified cross-vendor keyword search (SR-252) ----------------------------------

# Compact per-vendor offer keys carried on every merged candidate.
_VENDOR_OFFER_FIELDS = (
    "mpn", "source_pn", "unit_price", "currency", "quantity_available",
    "product_status", "product_url", "display_only",
    # what a build of N pieces costs at this vendor (#579), and how it arrives
    "price_breaks", "minimum_order_quantity", "packaging", "lead_time", "retrieved_at",
    # MPNs are matched without the maker, so each offer says whose part it is
    "manufacturer",
)


def _candidate_from_listing(source: str, d: dict) -> dict:
    """Normalize a DigiKey/Mouser ``PartListing.to_dict()`` into a triage-
    consumable candidate dict tagged with its ``source``.

    Field names match what ``triage_parts`` reads (``mpn``,
    ``quantity_available``, ``product_status``, ``unit_price``,
    ``price_breaks``, ``minimum_order_quantity``, ``parameters``) so the two
    tools compose without translation.
    """
    return {
        "mpn": d.get("mpn") or "",
        "manufacturer": d.get("manufacturer"),
        "description": d.get("description"),
        "unit_price": d.get("unit_price"),
        "currency": d.get("currency"),
        "price_breaks": list(d.get("price_breaks") or []),
        "quantity_available": d.get("quantity_available"),
        "minimum_order_quantity": d.get("minimum_order_quantity"),
        "packaging": d.get("packaging") or (d.get("parameters") or {}).get("Packaging"),
        "lead_time": d.get("lead_time") or None,
        "retrieved_at": d.get("retrieved_at") or None,
        "product_status": d.get("product_status"),
        "datasheet_url": d.get("datasheet_url"),
        "product_url": d.get("product_url"),
        "category": d.get("category"),
        "rohs_status": d.get("rohs_status"),
        "parameters": dict(d.get("parameters") or {}),
        "source": source,
        "source_pn": d.get("digikey_pn") or d.get("mouser_pn"),
        "display_only": source == "mouser",
        **({"packagings": d["packagings"]} if d.get("packagings") else {}),
    }


def _candidate_from_lcsc(query: str, lcsc_id: str, meta: dict) -> dict:
    """Build an ID-only candidate from ``LCSCBackend.resolve_lcsc_id``.

    LCSC exposes no parametric keyword search through our backend — only a
    best-match resolve to a single LCSC part number — so stock/price/spec
    fields stay ``None`` by design (``id_only`` marks it).

    ``mpn`` is the number of the part that was found: for a search in words the query is no
    part number, and triage would match no datasheet table by it (#824). A number that was
    asked for stays as it was written, since the hit is proven to be that order code.
    """
    found = (meta.get("matched_model") or meta.get("matched_name")) if meta.get("keyword") else None
    return {
        "mpn": found or query,
        "manufacturer": meta.get("matched_brand") if found else None,
        "description": meta.get("matched_name"),
        "unit_price": None,
        "currency": None,
        "price_breaks": [],
        "quantity_available": None,
        "minimum_order_quantity": None,
        "product_status": None,
        "datasheet_url": None,
        "product_url": None,
        "category": None,
        "rohs_status": None,
        "parameters": ({"Package / Case": meta["matched_package"]}
                       if meta.get("matched_package") else {}),
        "source": "lcsc",
        "source_pn": lcsc_id,
        "display_only": False,
        "id_only": True,
    }


def _cand_sources(c: dict) -> list:
    srcs = c.get("sources")
    if srcs:
        return list(srcs)
    return [c["source"]] if c.get("source") else []


def _best_first(cands: list, prefer_order: tuple) -> list:
    """``cands`` sorted by :func:`_cand_sort_key`."""
    mixed = len({c.get("currency") or "USD" for c in cands
                 if c.get("unit_price") is not None}) > 1
    return sorted(cands, key=lambda c: _cand_sort_key(c, prefer_order, mixed))


def _cand_sort_key(c: dict, prefer_order: tuple, mixed: bool = False) -> tuple:
    """Best-first ordering for merged candidates (lower sorts first).

    in-stock → cross-vendor match quality (more distributors carrying the
    same MPN) → Active lifecycle → has stock/price data at all → lowest unit
    price → preferred source → MPN, then smallest minimum order, largest stock
    and vendor part number (determinism). With ``mixed`` currencies there is no
    rate to compare prices by: the preferred source goes before the price.
    """
    stock = c.get("quantity_available") or 0
    active = str(c.get("product_status") or "").strip().lower() == "active"
    price_raw = c.get("unit_price")
    price = price_raw if isinstance(price_raw, (int, float)) else float("inf")
    has_data = c.get("unit_price") is not None or c.get("quantity_available") is not None
    srcs = _cand_sources(c)
    best_src = min((_source_rank(s, prefer_order) for s in srcs),
                   default=len(prefer_order))
    return (
        0 if stock > 0 else 1,
        -len(srcs),
        0 if active else 1,
        0 if has_data else 1,
        *((best_src, c.get("currency") or "USD") if mixed else ()),
        price,
        best_src,
        c.get("mpn") or "",
        *offer_tie(c),
    )


def _vendor_offer(c: dict) -> dict:
    offer = {"source": c.get("source")}
    for k in _VENDOR_OFFER_FIELDS:
        offer[k] = c.get(k)
    if c.get("packagings"):             # sold in several: cut tape, reel (#588)
        offer["packagings"] = c["packagings"]
    if c.get("id_only"):
        offer["id_only"] = True
    return offer


def _merged(group: list) -> dict:
    """One candidate from the listings of one part, best-ranked first."""
    primary = group[0]
    merged = {
        k: primary.get(k) for k in (
            "mpn", "manufacturer", "description", "unit_price", "currency",
            "price_breaks", "quantity_available", "minimum_order_quantity",
            "product_status", "datasheet_url", "product_url", "category",
            "rohs_status", "retrieved_at",
        )
    }
    merged.update(merge_facts(group))
    merged.update(merge_parameters(group))
    merged.update(stock_summary(group))
    merged["sources"] = sorted({c["source"] for c in group})
    merged["vendor_offers"] = [_vendor_offer(c) for c in group]
    # ToS-safe: if any contributing offer is display-only (Mouser), the
    # whole merged candidate is flagged so callers don't persist it.
    merged["display_only"] = any(c.get("display_only") for c in group)
    keep = [c for c in group if not c.get("display_only")]
    if keep and len(keep) < len(group):
        # what differs without the display-only vendor, for a file that may not hold its
        # data (#597); None where a key goes
        rest = _merged(keep)
        merged["without_display_only"] = {
            k: rest.get(k) for k in merged.keys() | rest.keys()
            if k != "vendor_offers" and rest.get(k) != merged.get(k)}
    return merged


def _merge_candidates(raw: list, prefer_order: tuple) -> list:
    """Dedupe raw per-vendor candidates by MPN, merging their offers.

    Same-MPN hits across vendors collapse into one candidate whose
    top-level price, stock and MOQ are the best-ranked vendor listing's. The
    facts about the part — ``parameters``, lifecycle, maker, datasheet — come
    from whichever listing states them, with ``parameter_sources`` and
    ``parameter_conflicts`` (:mod:`.supply_merge`, #581), so a sparse listing
    cannot hide another vendor's failing value. Every distributor's offer is
    kept under ``vendor_offers`` and the contributing distributors under
    ``sources``. A part that every listing of it calls ``filtered_out`` is left
    out. The list is returned best-first per :func:`_best_first`.
    """
    groups: dict = {}
    order: list = []
    for c in raw:
        key = normalize_mpn(c.get("mpn") or "") or f"__nomatch_{id(c)}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(c)

    merged_list: list = []
    for key in order:
        if all(c.get("filtered_out") for c in groups[key]):
            continue
        merged_list.append(_merged(_best_first(groups[key], prefer_order)))

    return _best_first(merged_list, prefer_order)


# --- search-backend adapters + registry wiring (SR-327) ----------------------------
#
# The per-source search logic that used to live inline in ``find_parts_all`` is
# encapsulated here as ``SupplyBackend`` adapters over the existing footprint
# backends, and registered into the search registry. ``find_parts_all`` then
# iterates the registry instead of hard-wiring digikey/mouser/lcsc — so a new
# vendor (or a SR-328 plugin) joins the fan-out with zero edits to this function.

_LCSC_SEARCH_NOTE = ("LCSC backend resolves a query to a single best LCSC "
                     "part number (ID-only: no stock/price/parametric "
                     "keyword listing); no cross-vendor keyword-search "
                     "endpoint is exposed. See resolve_lcsc_id.")


class _DistributorSearchBackend:
    """Adapter: a DigiKey/Mouser footprint backend's keyword ``search_parts``
    → triage candidate dicts. Wraps the underlying backend so credential
    gating (``available``) and the listing→candidate normalization live behind
    the ``SupplyBackend`` surface."""

    def __init__(self, name: str, underlying: Any):
        self.name = name
        self._be = underlying

    def available(self) -> tuple:
        return self._be.available()

    def capabilities(self) -> SupplyCapabilities:
        display = self.name == "mouser"
        attribution = None
        if display:
            from silkrein.parts.footprints.mouser import ATTRIBUTION
            attribution = ATTRIBUTION
        return SupplyCapabilities(
            keyword_search=True, parametric=False, resolve_only=False,
            display_only=display, provides_cad=(self.name == "digikey"),
            attribution=attribution,
        )

    def search(self, q: SupplyQuery) -> tuple:
        listings, meta = self._be.search_parts(
            q.query, limit=q.limit, manufacturer=q.manufacturer,
        )
        cands = [_candidate_from_listing(self.name, li.to_dict())
                 for li in listings]
        out = {"returned": len(listings), "total": meta.get("total")}
        if meta.get("error"):
            out["error"] = meta["error"]
        if meta.get("rate_limited"):
            out["rate_limited"] = True
        return cands, out


class _DigiKeySearchBackend(_DistributorSearchBackend):
    """DigiKey adapter with server-side parametric push-down (issue SR-368).

    Upgrades the keyword-only distributor adapter: when a ``SupplyQuery`` carries
    triage ``filters`` + a ``part_class``, it discovers DigiKey's FilterOptions
    for the query, translates the constraints it can express into a
    ``ParameterFilterRequest``, and re-queries *filtered* — marking its source
    ``filtered: "server"`` (or ``"partial"`` when some constraints fall back to
    the client-side pass, ``"client"`` when none push down). A query with no
    filters is byte-identical to the base keyword adapter. Because
    ``find_parts_all`` re-applies every constraint client-side over the merged
    candidates, a partial push-down is always finished client-side (no silent
    drop); the push-down is a server-side *narrowing*, not the authority. The
    first call's listings that the filter removed are returned too, marked
    ``filtered_out``: they count only where another vendor lists the same part. The
    filter sees one category, so hits of another one are returned as they are.
    """

    def __init__(self, underlying: Any):
        super().__init__("digikey", underlying)

    def capabilities(self) -> SupplyCapabilities:
        return SupplyCapabilities(
            keyword_search=True, parametric=True, resolve_only=False,
            display_only=False, provides_cad=True,
        )

    def search(self, q: SupplyQuery) -> tuple:
        # No parametric intent → the plain keyword path (byte-identical).
        if not (q.filters and q.part_class):
            return super().search(q)

        from silkrein.parts.footprints.digikey_parametric import filtered_search

        def _cands(listings: list) -> list:
            return [_candidate_from_listing(self.name, li.to_dict())
                    for li in listings]

        found = filtered_search(self._be, q.query, part_class=q.part_class,
                                constraints=q.filters, limit=q.limit,
                                manufacturer=q.manufacturer)
        out = {"returned": len(found.listings), "total": found.meta.get("total"),
               "filtered": found.filtered}
        if found.meta.get("error"):
            # Degrade: hand back whatever we got; find_parts_all's client pass
            # still enforces the constraints over the merged set.
            return _cands(found.listings), {**out, "error": found.meta["error"]}
        out["parametric_pushdown"] = {
            "pushed": found.pushed, "residual": found.residual} if found.request else {
            "pushed": [], "residual": list(dict.fromkeys(c.field for c in q.filters))}
        if found.request and found.category:
            out["category"] = found.category
        if found.let_through:
            out["let_through"] = found.let_through
        if found.problem:       # the filter was not used, and why
            out["problem"] = found.problem
        if found.meta.get("rate_limited"):
            out["rate_limited"] = True
        # What DigiKey filtered out still goes to the merge, as evidence only: a part
        # it gives a failing value for must not come back as another vendor's listing
        # without that value (#581). It judged no hit of another category: the client
        # pass does (#886).
        removed = [li for li in found.refused if li not in found.elsewhere]
        if found.elsewhere:
            out["other_categories"] = len(found.elsewhere)      # not in returned or total
        return _cands([*found.listings, *found.elsewhere]) + [
            {**c, "filtered_out": True} for c in _cands(removed)], out


class _LCSCSearchBackend:
    """Adapter: LCSC's ``resolve_lcsc_id`` → at most one ID-only candidate.
    LCSC exposes no keyword/parametric search, so this is resolve-only."""

    name = "lcsc"

    def __init__(self, underlying: Any):
        self._be = underlying

    def available(self) -> tuple:
        return self._be.available()

    def capabilities(self) -> SupplyCapabilities:
        return SupplyCapabilities(
            keyword_search=False, parametric=False, resolve_only=True,
            display_only=False, provides_cad=True, note=_LCSC_SEARCH_NOTE,
        )

    def search(self, q: SupplyQuery) -> tuple:
        lcsc_id, meta = self._be.resolve_lcsc_id(
            FootprintQuery(part_number=q.query, manufacturer=q.manufacturer)
        )
        cands = [_candidate_from_lcsc(q.query, lcsc_id, meta)] if lcsc_id else []
        out = {"keyword_search": False, "returned": 1 if lcsc_id else 0,
               "note": _LCSC_SEARCH_NOTE}
        if meta.get("error"):
            out["error"] = meta["error"]
        return cands, out


def _register_default_supply_backends() -> None:
    register_supply_backend(
        "digikey",
        lambda bf: _DigiKeySearchBackend(bf("digikey")))
    register_supply_backend(
        "mouser",
        lambda bf: _DistributorSearchBackend("mouser", bf("mouser")))
    register_supply_backend(
        "lcsc",
        lambda bf: _LCSCSearchBackend(bf("lcsc")))


_register_default_supply_backends()

# Third-party vendor plugins (SR-328): opt-in via SILKREIN_LOAD_PLUGINS, no-op
# and hermetic otherwise. Registered after the built-ins so a plugin can
# deliberately override a built-in name if the operator installs one.
from silkrein.parts.footprints.plugins import load_supply_plugins  # noqa: E402 — after registry is populated

load_supply_plugins()

# Reference vendor-catalog backend (SR-332): the lowest-bar non-distributor
# source. Env-gated so the default registry is unchanged when unconfigured
# (no clutter, no impact on the built-in set); set SILKREIN_CATALOG_FILE to a
# .json/.csv catalog to register a "catalog" search source. It can also be
# shipped as a SR-328 plugin. Unlike the distributors it is parametric-capable.
import os as _os  # noqa: E402

_catalog_file = _os.environ.get("SILKREIN_CATALOG_FILE")
if _catalog_file:
    from silkrein.parts.footprints.catalog_backend import CatalogFileBackend  # noqa: E402

    register_supply_backend(
        "catalog", lambda bf, _p=_catalog_file: CatalogFileBackend(_p))


def list_supply_backends(
    *, backend_factory: Callable[[str], Any] = _default_backend,
) -> dict:
    """List registered part-search backends with availability + capabilities.

    The search-side analogue of ``list_footprint_backends``. Each entry:
    ``{"name", "available", "detail", "capabilities"}`` where ``capabilities``
    reflects the backend's :class:`SupplyCapabilities` (keyword vs parametric,
    ``display_only`` ToS, ``resolve_only``, ``provides_cad``).
    """
    from silkrein.core.unrun_check import TOOL_FAILURES, unrun
    out = []
    for name in registered_supply_backends():
        try:
            be = get_supply_backend(name, backend_factory)
            avail, why = be.available()
            caps = be.capabilities().to_dict()
        except Exception as exc:  # noqa: BLE001 — construction failure is a diagnostic
            # SR-3371: as list_footprint_backends (SR-3354); ``reason`` repeats ``detail``.
            why = f"backend construction failed: {exc}"
            out.append(unrun(exc, expected=(ImportError, *TOOL_FAILURES), key="available",
                             limit=None, reason=why, what=f"supply backend {name!r}",
                             name=name, detail=why, capabilities={}))
            continue
        out.append({"name": name, "available": avail, "detail": why,
                    "capabilities": caps})
    return {"backends": out}


# --- parametric filtering (SR-329) -------------------------------------------
#
# Free-text search yields candidates; a caller can additionally pass typed
# ``filters`` (triage Constraints) + a ``part_class`` to narrow parametrically.
# A backend whose ``capabilities().parametric`` is True may honor the filters
# server-side; otherwise ``find_parts_all`` applies the *same* constraints
# client-side via ``triage`` after the merge. Default (no filters) is
# byte-identical to the keyword-only path.


def _coerce_constraints(filters: Any) -> list:
    """Normalize ``filters`` (Constraint objects or their dict interchange)
    into a list of ``triage.Constraint``. Raises ``ValueError`` on a bad entry."""
    if not filters:
        return []
    from silkrein.parts.footprints import triage
    out = []
    for f in filters:
        out.append(f if isinstance(f, triage.Constraint)
                   else triage.Constraint.from_dict(f))
    return out


def _apply_parametric_filters(
    candidates: list, part_class: str, constraints: list,
) -> tuple[list, int]:
    """Score each candidate against ``constraints`` with triage's field
    extraction + checks. Drop candidates that FAIL any constraint; annotate
    survivors with ``filter_status`` (meets|marginal) + ``filter_checks``.
    Returns ``(kept, dropped_count)``."""
    from silkrein.parts.footprints import triage
    req = triage.PartRequirement(part_class=part_class, constraints=constraints)
    kept: list = []
    dropped = 0
    for c in candidates:
        ev = triage.evaluate_candidate(req, c)
        if ev.status == "fails":
            dropped += 1
            continue
        c = dict(c)
        c["filter_status"] = ev.status
        c["filter_checks"] = [ch.to_dict() for ch in ev.checks]
        kept.append(c)
    return kept, dropped


def find_parts_all(
    query: str,
    *,
    sources: Optional[list] = None,
    limit: int = 10,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
    filters: Optional[list] = None,
    part_class: Optional[str] = None,
    prefer_order: Optional[tuple] = None,
    backend_factory: Callable[[str], Any] = _default_backend,
) -> dict:
    """Fan a keyword/parametric query across DigiKey + Mouser (+ LCSC) and
    return a merged, ranked candidate list — the search-side complement to
    :func:`resolve_supply`.

    Each distributor is queried through the *same* backend the single-vendor
    tools use (``DigiKeyBackend.search_parts`` / ``MouserBackend.search_parts``
    / ``LCSCBackend.resolve_lcsc_id``). A source with missing credentials or a
    backend error becomes a per-source diagnostic in ``sources`` and never
    sinks the others — mirroring ``resolve_supply``'s degradation.

    **LCSC limitation:** our LCSC backend exposes no parametric keyword-search
    endpoint — only a best-match *resolve* to a single LCSC part number. So
    LCSC contributes at most one ID-only candidate (no stock/price/specs) and
    its ``sources["lcsc"]`` entry carries ``keyword_search: false`` with a
    ``note``. We do not fabricate an LCSC keyword endpoint.

    Candidates are deduped by MPN — the same part from two distributors
    collapses into one candidate carrying both under ``vendor_offers`` and
    both vendor names under ``sources`` — and ranked best-first: in-stock →
    cross-vendor match quality → Active lifecycle → has supply data → lowest
    unit price → preferred source. Each candidate's top-level fields
    (``mpn``, ``quantity_available``, ``product_status``, ``unit_price``,
    ``price_breaks``, ``parameters`` …) use ``triage_parts``' candidate shape,
    so the intended pipeline is ``find_parts_all → triage_parts``. Values two
    vendors disagree on are listed in ``parameter_conflicts``, and the filters
    judge the least favourable; ``stock_total`` and ``stock_largest_source``
    stand beside the best-ranked vendor's ``quantity_available``.

    **Parametric filters (SR-329):** pass ``filters`` (a list of triage
    ``Constraint``/dicts) with ``part_class`` (the triage class whose fields
    they target) to narrow the candidates parametrically — e.g. a ``wireless_soc``
    query with ``flash_kb >= 256``. A backend that can push filters down does so
    (its ``sources[<name>]["filtered"] == "server"``); everyone else's
    candidates are filtered client-side after the merge (``"client"``) using the
    same triage checks. Survivors gain ``filter_status`` (meets|marginal) +
    ``filter_checks``; candidates that FAIL any constraint are dropped and
    counted in ``result["filters"]["dropped"]``. ``filters`` without
    ``part_class`` (or an unknown class) is a structured error. Omitting both is
    byte-identical to the keyword-only search.

    Returns ``{"ok", "query", "count", "candidates", "sources",
    "display_only", "attribution"}`` plus ``"filters"`` when filters were
    applied.
    """
    # Validate a parametric request up front (needs a triage class to target).
    constraints: list = []
    if filters:
        if not part_class:
            return {"ok": False, "query": query,
                    "error": "filters require part_class (the triage class "
                             "whose canonical fields the constraints target)"}
        try:
            constraints = _coerce_constraints(filters)
        except ValueError as exc:
            return {"ok": False, "query": query,
                    "error": f"invalid filters: {exc}"}
        from silkrein.parts.footprints import triage
        if part_class not in triage.CLASS_ATTRIBUTE_MAPS:
            known_cls = ", ".join(sorted(triage.CLASS_ATTRIBUTE_MAPS))
            return {"ok": False, "query": query,
                    "error": f"unknown part_class {part_class!r} "
                             f"(known: {known_cls})"}

    prefer = tuple(prefer_order or DEFAULT_SUPPLY_ORDER)
    wanted = [s.lower().strip() for s in (sources or list(prefer))]
    raw: list = []
    source_meta: dict = {}
    display_only_hit = False
    attribution: Optional[str] = None
    known = set(registered_supply_backends())

    for name in wanted:
        if name not in known:
            source_meta[name] = {"searched": False,
                                 "skipped": f"unknown supply source {name!r}"}
            continue
        try:
            backend = get_supply_backend(name, backend_factory)
        except Exception as exc:  # noqa: BLE001 — registry/init failure is a skip
            source_meta[name] = {"searched": False,
                                 "error": f"backend init failed: {exc}"}
            continue
        ok, why = backend.available()
        if not ok:
            source_meta[name] = {"searched": False, "skipped": why}
            continue
        try:
            cands, meta = backend.search(SupplyQuery(
                query, limit=limit, manufacturer=manufacturer,
                in_stock_only=in_stock_only,
                filters=constraints or None, part_class=part_class,
            ))
            raw.extend(cands)
            caps = backend.capabilities() if (cands or constraints) else None
            if cands and caps.display_only:
                display_only_hit = True
                if caps.attribution:
                    attribution = caps.attribution
            if constraints and "filtered" not in meta:
                # A parametric backend that resolved its own push-down reports
                # ``filtered`` in meta (server|partial|client — SR-368); respect
                # it. Otherwise fall back to the capability flag: a
                # parametric-capable backend applied the filters itself,
                # everyone else gets the client-side pass below.
                meta = {**meta,
                        "filtered": "server" if caps and caps.parametric
                        else "client"}
            source_meta[name] = {"searched": True, **meta}
        except Exception as exc:  # noqa: BLE001 — a backend crash is a diagnostic
            source_meta[name] = {"searched": True, "error": str(exc)}

    candidates = _merge_candidates(raw, prefer)
    if in_stock_only:
        candidates = [c for c in candidates
                      if (c.get("quantity_available") or 0) > 0]

    filters_meta: Optional[dict] = None
    if constraints:
        candidates, dropped = _apply_parametric_filters(
            candidates, part_class, constraints)
        filters_meta = {
            "part_class": part_class,
            "constraints": [c.to_dict() for c in constraints],
            "dropped": dropped,
        }

    result = {
        "ok": True,
        "query": query,
        "count": len(candidates),
        "candidates": candidates,
        "sources": source_meta,
    }
    if filters_meta is not None:
        result["filters"] = filters_meta
    if display_only_hit:
        # ToS: a display/selection-only source (e.g. Mouser) contributed; flag
        # + attribute so callers don't persist the merged result.
        result["display_only"] = True
        result["attribution"] = attribution
    return result


# --- JLCPCB wiring ---------------------------------------------------------------


def annotate_lcsc_part_numbers(
    circuit: dict,
    *,
    backend_factory: Callable[[str], Any] = _default_backend,
    jlc_catalog: bool = False,
    jlc_lookup: Optional[Callable[[str], dict]] = None,
) -> tuple[dict, dict]:
    """Stamp resolved LCSC IDs onto a circuit spec's parts.

    For each part with an ``mpn``/``value`` (and no ``LCSC`` property yet),
    resolve via the LCSC backend and write ``properties["LCSC"]`` — the
    symbol field the ``jlcpcb`` BOM variant of ``export_fab_package``
    exports. Returns ``(annotated_copy, report)``; the input is not
    mutated. Parts that don't resolve are listed in ``report["unresolved"]``
    with the reason.

    ``jlc_catalog=True`` (opt-in: extra network dependency) additionally
    looks up every stamped C-code — including ones that were already set —
    in the JLCPCB assembly catalog and adds ``report["jlc_catalog"]`` with
    per-ref part records plus a summary (N basic / M extended / K
    not-in-catalog, extended-feeder-fee exposure). Lookup failures land in
    the report; they never fail the annotation.
    """
    import copy

    annotated = copy.deepcopy(circuit)
    report: dict = {"resolved": [], "unresolved": [], "skipped": []}
    try:
        backend = backend_factory("lcsc")
        ok, why = backend.available()
    except Exception as exc:  # noqa: BLE001
        ok, why = False, str(exc)
    if not ok:
        report["error"] = f"lcsc backend unavailable: {why}"
        if jlc_catalog:
            # Parts that already carry an LCSC code can still be enriched —
            # the catalog lookup doesn't need the LCSC resolver backend.
            _apply_jlc_enrichment(annotated, report, jlc_lookup)
        return annotated, report
    for part in annotated.get("parts", []):
        ref = part.get("ref", "?")
        props = part.setdefault("properties", {})
        if props.get("LCSC"):
            report["skipped"].append({"ref": ref, "reason": "LCSC already set"})
            continue
        pn = (part.get("mpn") or props.get("MPN") or part.get("value") or "").strip()
        if not pn or pn.upper() == "DNP":
            report["skipped"].append({"ref": ref, "reason": "no part number"})
            continue
        lcsc_id, meta = backend.resolve_lcsc_id(
            FootprintQuery(part_number=pn,
                           manufacturer=part.get("manufacturer"))
        )
        if lcsc_id:
            props["LCSC"] = lcsc_id
            report["resolved"].append({"ref": ref, "query": pn, "lcsc": lcsc_id,
                                       **{k: v for k, v in meta.items()
                                          if k in ("matched_name",
                                                   "matched_package", "source")}})
        else:
            report["unresolved"].append({"ref": ref, "query": pn,
                                         "reason": meta.get("error")
                                         or f"no match ({meta.get('hits', 0)} hits)"})
    if jlc_catalog:
        _apply_jlc_enrichment(annotated, report, jlc_lookup)
    return annotated, report


def _apply_jlc_enrichment(
    annotated: dict, report: dict,
    jlc_lookup: Optional[Callable[[str], dict]],
) -> None:
    """Look up every stamped LCSC code in the JLC assembly catalog and add
    ``report["jlc_catalog"]`` (per-code results + summary). Best-effort:
    an unusable catalog becomes ``report["jlc_catalog"]["error"]``."""
    from silkrein.parts.footprints.jlc_catalog import summarize_jlc_lookups

    codes_by_ref = {
        part.get("ref", "?"): part.get("properties", {}).get("LCSC")
        for part in annotated.get("parts", [])
        if part.get("properties", {}).get("LCSC")
    }
    try:
        lookup = jlc_lookup or _default_jlc_lookup()
    except Exception as exc:  # noqa: BLE001 — enrichment must not sink annotation
        report["jlc_catalog"] = {
            "error": f"jlc catalog enrichment failed: {exc}"
        }
        return
    results: dict = {}
    for code in codes_by_ref.values():
        key = code.strip().upper()
        if key in results:
            continue
        try:
            results[key] = lookup(key)
        except Exception as exc:  # noqa: BLE001 — a bad code is a per-part diagnostic
            results[key] = {"ok": False, "code": key, "found": False,
                            "part": None, "error": str(exc)}
    report["jlc_catalog"] = {
        "refs": {ref: code.strip().upper() for ref, code in codes_by_ref.items()},
        "parts": results,
        "summary": summarize_jlc_lookups(results),
    }
