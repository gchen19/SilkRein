"""Live BOM sourcing rollup against Mouser — DISPLAY-ONLY.

Given a bill of materials (list of ``{mpn, qty}`` lines), batch-look-up each
part on Mouser and produce a sourcing summary: per-line unit + extended cost at
the build quantity, total cost, out-of-stock / not-found / NRND flags, lead
times, and alternates. This is the composite feature on top of
:meth:`kicad_mcp.footprints.mouser.MouserBackend.search_part_numbers` (exact
part-number lookup, batched ≤10/call, so a 100-line BOM costs ~10 rate-limited
calls).

**ToS — DISPLAY ONLY** (https://www.mouser.com/apiterms/, §4): the returned
report carries live Mouser price/stock and MUST NOT be persisted — don't write
it into a saved spec, a file, or the fab package. Re-query when you need fresh
numbers. The report is attributed to Mouser and flagged ``display_only=True``.
This path is deliberately separate from ``resolve_circuit_mpns`` (which would
bake the data into a saved spec and is guarded against display-only backends).

``search_fn`` is injectable — any callable with the
``search_part_numbers(mpns, *, exact, customs_paid) -> (listings, meta)`` shape
— so the rollup is unit-testable offline with no API key / network.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from silkroute.parts.footprints.mouser import ATTRIBUTION, price_at_quantity

# A lookup backend: (mpns, *, exact, customs_paid) -> (listings, meta_dict).
SearchPartNumbersFn = Callable[..., Any]


def _norm(mpn: str) -> str:
    return (mpn or "").strip().lower()


def _line_qty(line: dict) -> int:
    """Per-board quantity for a BOM line (accepts ``qty`` or ``quantity``)."""
    for key in ("qty", "quantity"):
        v = line.get(key)
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
    return 1


def _line_refs(line: dict) -> list[str]:
    refs = line.get("refs")
    if isinstance(refs, (list, tuple)):
        return [str(r) for r in refs]
    ref = line.get("ref")
    return [str(ref)] if ref else []


def _best_for_mpn(candidates: list) -> Any:
    """Deterministic best listing for one MPN: in-stock first, then cheapest,
    then the Mouser PN as a stable tie-break."""
    def key(c):
        stock = getattr(c, "quantity_available", None) or 0
        price = getattr(c, "unit_price", None)
        price_key = price if isinstance(price, (int, float)) else float("inf")
        return (0 if stock > 0 else 1, price_key, getattr(c, "mouser_pn", "") or "")
    return min(candidates, key=key)


@dataclass
class BomLineQuote:
    """Live sourcing for one BOM line. Display-only (do not persist)."""
    mpn: str
    refs: list[str]
    qty_per_board: int
    total_qty: int
    found: bool
    manufacturer: str = ""
    description: str = ""
    unit_price: Optional[float] = None
    extended_price: Optional[float] = None
    currency: str = "USD"
    stock: Optional[int] = None
    in_stock_sufficient: Optional[bool] = None
    lifecycle: str = ""
    lead_time: str = ""
    datasheet_url: str = ""
    product_url: str = ""
    alternate_mpns: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mpn": self.mpn,
            "refs": self.refs,
            "qty_per_board": self.qty_per_board,
            "total_qty": self.total_qty,
            "found": self.found,
            "manufacturer": self.manufacturer,
            "description": self.description,
            "unit_price": self.unit_price,
            "extended_price": self.extended_price,
            "currency": self.currency,
            "stock": self.stock,
            "in_stock_sufficient": self.in_stock_sufficient,
            "lifecycle": self.lifecycle,
            "lead_time": self.lead_time,
            "datasheet_url": self.datasheet_url,
            "product_url": self.product_url,
            "alternate_mpns": self.alternate_mpns,
        }


@dataclass
class BomSourcingReport:
    """Outcome of :func:`price_bom_mouser` — a live, display-only summary."""
    build_qty: int
    lines: list[BomLineQuote] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    out_of_stock: list[str] = field(default_factory=list)
    total_cost: Optional[float] = None
    currency: str = "USD"
    calls: int = 0
    errors: list[str] = field(default_factory=list)
    source: str = "mouser"
    attribution: str = ATTRIBUTION
    display_only: bool = True

    @property
    def ok(self) -> bool:
        """All lines found, in sufficient stock, and no lookup errors."""
        return not self.not_found and not self.out_of_stock and not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "source": self.source,
            "attribution": self.attribution,
            "display_only": self.display_only,
            "build_qty": self.build_qty,
            "total_cost": (
                round(self.total_cost, 4) if self.total_cost is not None else None
            ),
            "currency": self.currency,
            "line_count": len(self.lines),
            "lines": [l.to_dict() for l in self.lines],
            "not_found": self.not_found,
            "out_of_stock": self.out_of_stock,
            "calls": self.calls,
            "errors": self.errors,
        }


def price_bom_mouser(
    lines: list[dict],
    *,
    search_fn: Optional[SearchPartNumbersFn] = None,
    build_qty: int = 1,
    customs_paid: bool = False,
) -> BomSourcingReport:
    """Price a BOM against live Mouser stock/pricing. DISPLAY-ONLY (ToS §4).

    ``lines`` is a list of ``{"mpn": str, "qty": int, "ref"/"refs": ...}`` dicts
    (``qty`` is per-board, default 1). All unique MPNs are looked up exactly in
    batches of ≤10 via ``search_fn`` (defaults to a fresh
    :class:`MouserBackend`'s ``search_part_numbers``). Per line we quote the
    unit price at the *total* quantity (``qty * build_qty``) and the extended
    cost; lines whose stock can't cover the total are flagged ``out_of_stock``;
    MPNs Mouser doesn't return are listed in ``not_found``.

    Returns a :class:`BomSourcingReport`. Never raises on a lookup failure —
    surfaces it in ``report.errors``. The result is display-only: do not persist
    the price/stock it contains.
    """
    if search_fn is None:
        from silkroute.parts.footprints.mouser import MouserBackend
        search_fn = MouserBackend().search_part_numbers

    build_qty = max(1, int(build_qty))
    report = BomSourcingReport(build_qty=build_qty)

    # Collapse to unique MPNs (a BOM may repeat an MPN across refs).
    wanted: list[str] = []
    seen: set[str] = set()
    for line in lines or []:
        mpn = str(line.get("mpn") or "").strip()
        if mpn and _norm(mpn) not in seen:
            seen.add(_norm(mpn))
            wanted.append(mpn)

    by_mpn: dict[str, list] = {}
    if wanted:
        try:
            listings, meta = search_fn(
                wanted, exact=True, customs_paid=customs_paid)
        except Exception as exc:  # never let a backend error sink the report
            report.errors.append(f"lookup failed: {exc}")
            listings, meta = [], {}
        report.calls = int(meta.get("calls") or 0)
        for e in (meta.get("errors") or []):
            report.errors.append(str(e))
        for lst in listings:
            by_mpn.setdefault(_norm(getattr(lst, "mpn", "")), []).append(lst)

    total = 0.0
    have_cost = False
    for line in lines or []:
        mpn = str(line.get("mpn") or "").strip()
        if not mpn:
            continue
        qpb = _line_qty(line)
        total_qty = qpb * build_qty
        refs = _line_refs(line)
        candidates = by_mpn.get(_norm(mpn))
        if not candidates:
            report.not_found.append(mpn)
            report.lines.append(BomLineQuote(
                mpn=mpn, refs=refs, qty_per_board=qpb,
                total_qty=total_qty, found=False))
            continue

        best = _best_for_mpn(candidates)
        unit = price_at_quantity(getattr(best, "price_breaks", []) or [], total_qty)
        ext = round(unit * total_qty, 4) if unit is not None else None
        stock = getattr(best, "quantity_available", None)
        sufficient = (stock >= total_qty) if isinstance(stock, int) else None
        if sufficient is False or (stock == 0):
            report.out_of_stock.append(mpn)

        report.lines.append(BomLineQuote(
            mpn=mpn, refs=refs, qty_per_board=qpb, total_qty=total_qty,
            found=True,
            manufacturer=getattr(best, "manufacturer", "") or "",
            description=getattr(best, "description", "") or "",
            unit_price=unit,
            extended_price=ext,
            currency=getattr(best, "currency", "USD") or "USD",
            stock=stock,
            in_stock_sufficient=sufficient,
            lifecycle=getattr(best, "product_status", "") or "",
            lead_time=getattr(best, "lead_time", "") or "",
            datasheet_url=getattr(best, "datasheet_url", "") or "",
            product_url=getattr(best, "product_url", "") or "",
            alternate_mpns=list(getattr(best, "alternate_mpns", []) or []),
        ))
        if ext is not None:
            total += ext
            have_cost = True
            report.currency = getattr(best, "currency", "USD") or "USD"

    report.total_cost = round(total, 4) if have_cost else None
    return report


__all__ = ["BomLineQuote", "BomSourcingReport", "price_bom_mouser"]
