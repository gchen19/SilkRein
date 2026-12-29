"""Live BOM sourcing rollup against Mouser — DISPLAY-ONLY.

Given a bill of materials (list of ``{mpn, qty}`` lines), batch-look-up each
part on Mouser and produce a sourcing summary: per line the pieces needed, the
pieces to buy (the minimum order when that is more), their price and the cost of
the leftover, plus the total cost, out-of-stock / not-found / NRND flags, lead
times, and alternates. Mouser may list one MPN several times (cut tape, reel):
the listing taken is the cheapest order its stock covers. Prices in different
currencies are added only at rates the caller gives. This is the composite feature on top of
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

from silkrein.parts.footprints.mouser import ATTRIBUTION
from silkrein.parts.footprints.triage_model import Currency
from silkrein.parts.footprints.triage_purchase import (
    best_quote,
    offer_currencies,
    quote_offers,
    stock_covers,
)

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


def _rates_hint(codes: set[str]) -> str:
    base = "USD" if "USD" in codes else min(codes)
    rates = ", ".join(f'"{c}": <{base} per {c}>' for c in sorted(codes - {base}))
    return f'pass currency={{"base": "{base}", "rates": {{{rates}}}}}'


def _order_for(listings: list, need: int,
               currency: Currency | None) -> tuple[dict, str | None]:
    """``(quote, problem)``: the listing to order ``need`` pieces from.

    The quote is :func:`triage_purchase.quote_offers`' row with the Mouser
    listing under ``offer["listing"]``. ``problem`` names a missing exchange
    rate: with ``currency`` given, the listings without a rate are left out;
    with none, listings in several currencies cannot be compared. If that leaves
    no price, the quote carries none."""
    offers = [{"listing": c,
               "unit_price": getattr(c, "unit_price", None),
               "price_breaks": getattr(c, "price_breaks", None) or [],
               "quantity_available": getattr(c, "quantity_available", None),
               "minimum_order_quantity": getattr(c, "minimum_order_quantity", None),
               "currency": getattr(c, "currency", None)}
              for c in sorted(listings, key=lambda c: getattr(c, "mouser_pn", "") or "")]
    codes = offer_currencies(offers)
    problem = None
    if currency is not None and codes - set(currency.rates):
        missing = ", ".join(sorted(codes - set(currency.rates)))
        problem = (f"no exchange rate for {missing}: add it to currency.rates "
                   f"({currency.base} per 1 unit)")
    elif currency is None and len(codes) > 1:
        problem = (f"listings are priced in {', '.join(sorted(codes))}; "
                   f"{_rates_hint(codes)}")
    usable = [o for o in offers if currency is not None
              and offer_currencies([o]) and offer_currencies([o]) <= set(currency.rates)]
    if problem and usable:
        offers = usable
    elif problem:
        offers = [{**o, "unit_price": None, "price_breaks": []} for o in offers]
    rate = currency.rate if currency else (lambda _code: 1.0)
    return best_quote(quote_offers(offers, need, rate)), problem


@dataclass
class BomLineQuote:
    """Live sourcing for one BOM line. Display-only (do not persist)."""
    mpn: str
    refs: list[str]
    qty_per_board: int
    total_qty: int                         # pieces the build needs
    found: bool
    mouser_pn: str = ""                    # the listing chosen
    moq: int | None = None
    buy_qty: int | None = None          # pieces to order: need + leftover
    leftover_qty: int | None = None
    leftover_cost: float | None = None
    manufacturer: str = ""
    description: str = ""
    unit_price: Optional[float] = None
    extended_price: float | None = None  # buy_qty * unit_price
    currency: str = "USD"
    stock: Optional[int] = None
    in_stock_sufficient: bool | None = None  # stock covers the whole order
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
            "mouser_pn": self.mouser_pn,
            "moq": self.moq,
            "buy_qty": self.buy_qty,
            "leftover_qty": self.leftover_qty,
            "leftover_cost": self.leftover_cost,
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
    #: The call for these failed or was never made: Mouser may have them (#922).
    not_checked: list[str] = field(default_factory=list)
    out_of_stock: list[str] = field(default_factory=list)
    #: Found, but with no price to quote: not in ``total_cost``.
    unpriced: list[str] = field(default_factory=list)
    #: ``None`` when no line has a price, and when the lines are in several
    #: currencies and no rates were given (``currency`` is then ``None`` too).
    total_cost: Optional[float] = None
    currency: str | None = "USD"
    totals_by_currency: dict[str, float] = field(default_factory=dict)
    calls: int = 0
    errors: list[str] = field(default_factory=list)
    source: str = "mouser"
    attribution: str = ATTRIBUTION
    display_only: bool = True

    @property
    def ok(self) -> bool:
        """All lines found, priced, in sufficient stock, and no errors."""
        return not (self.not_found or self.not_checked or self.out_of_stock or self.unpriced
                    or self.errors)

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
            "totals_by_currency": self.totals_by_currency,
            "line_count": len(self.lines),
            "lines": [l.to_dict() for l in self.lines],
            "not_found": self.not_found,
            "not_checked": self.not_checked,
            "out_of_stock": self.out_of_stock,
            "unpriced": self.unpriced,
            "calls": self.calls,
            "errors": self.errors,
        }


def _unchecked(asked: list[str], meta: dict) -> set[str]:
    """The normalized MPNs a lookup says nothing about. With an ``error`` for the
    whole lookup that is all of them but the ``skipped``, which Mouser cannot have."""
    if meta.get("error"):
        return {_norm(m) for m in asked} - {_norm(m) for m in meta.get("skipped") or []}
    return {_norm(m) for m in meta.get("not_checked") or []}


def _needs_by_mpn(lines: list[dict], build_qty: int) -> dict[str, list]:
    """``{normalized mpn: [first spelling, pieces, lines]}``; a BOM may repeat
    an MPN over several lines."""
    out: dict[str, list] = {}
    for line in lines:
        mpn = str(line.get("mpn") or "").strip()
        if mpn:
            row = out.setdefault(_norm(mpn), [mpn, 0, 0])
            row[1] += _line_qty(line) * build_qty
            row[2] += 1
    return out


def _line_quote(line: dict, build_qty: int, quote: dict, leftover: int,
                currency: Currency | None) -> BomLineQuote:
    """One found line, charged ``leftover`` pieces on top of its own need."""
    best, unit = quote["offer"]["listing"], quote["unit"]
    qpb = _line_qty(line)
    buy = qpb * build_qty + leftover
    return BomLineQuote(
        mpn=str(line["mpn"]).strip(), refs=_line_refs(line), qty_per_board=qpb,
        total_qty=qpb * build_qty, found=True,
        mouser_pn=getattr(best, "mouser_pn", "") or "",
        moq=quote["moq"], buy_qty=buy, leftover_qty=leftover,
        leftover_cost=None if unit is None else round(unit * leftover, 4),
        manufacturer=getattr(best, "manufacturer", "") or "",
        description=getattr(best, "description", "") or "",
        unit_price=unit,
        extended_price=None if unit is None else round(unit * buy, 4),
        currency=(currency.base if currency and unit is not None
                  else getattr(best, "currency", "USD") or "USD"),
        stock=quote["stock"],
        in_stock_sufficient=stock_covers(quote),
        lifecycle=getattr(best, "product_status", "") or "",
        lead_time=getattr(best, "lead_time", "") or "",
        datasheet_url=getattr(best, "datasheet_url", "") or "",
        product_url=getattr(best, "product_url", "") or "",
        alternate_mpns=list(getattr(best, "alternate_mpns", []) or []),
    )


def _add_totals(report: BomSourcingReport) -> None:
    """Total per currency, and one total when there is one currency."""
    totals = report.totals_by_currency
    for ln in report.lines:
        if ln.extended_price is not None:
            totals[ln.currency] = round(
                totals.get(ln.currency, 0.0) + ln.extended_price, 4)
    if len(totals) == 1:
        [(report.currency, report.total_cost)] = totals.items()
    elif totals:
        report.currency = None
        report.errors.append(
            f"no total: lines are priced in {', '.join(sorted(totals))}; "
            f"{_rates_hint(set(totals))}")


def price_bom_mouser(
    lines: list[dict],
    *,
    search_fn: Optional[SearchPartNumbersFn] = None,
    build_qty: int = 1,
    customs_paid: bool = False,
    currency: dict | None = None,
) -> BomSourcingReport:
    """Price a BOM against live Mouser stock/pricing. DISPLAY-ONLY (ToS §4).

    ``lines`` is a list of ``{"mpn": str, "qty": int, "ref"/"refs": ...}`` dicts
    (``qty`` is per-board, default 1). All unique MPNs are looked up exactly in
    batches of ≤10 via ``search_fn`` (defaults to a fresh
    :class:`MouserBackend`'s ``search_part_numbers``).

    Each MPN is one order for the pieces all its lines need: the cheapest
    listing whose stock covers that order, or the minimum order if larger. The
    unit price is the one at the ordered quantity. A line reports its need
    (``total_qty``), ``buy_qty``, ``stock``, ``leftover_qty`` and
    ``leftover_cost``; when an MPN is on several lines, the last of them carries
    the order's leftover. Lines whose stock can't cover the order are flagged
    ``out_of_stock``; MPNs Mouser doesn't return are listed in ``not_found``,
    those whose call failed in ``not_checked``, those with no price in ``unpriced``.
    An order is for the maker's number as written, but for its case: ``MAX3232ESE``
    is not priced as ``MAX3232ESE+``, nor Mouser's own ``595-LM358P`` as ``LM358P``.
    ``search_part_numbers`` finds both.

    ``currency`` (``{"base": "USD", "rates": {"JPY": <USD per JPY>}}``, as in a
    ``triage_parts`` spec) converts every price to the base; an ill-formed one
    raises ``ValueError``. A listing in a currency without a rate is left out and
    named in ``errors``. Without ``currency``, amounts in different currencies are
    reported apart (``totals_by_currency``) and there is no ``total_cost``.

    Returns a :class:`BomSourcingReport`. Never raises on a lookup failure —
    surfaces it in ``report.errors``. The result is display-only: do not persist
    the price/stock it contains.
    """
    rates = Currency.from_dict(currency)
    if search_fn is None:
        from silkrein.parts.footprints.mouser import MouserBackend
        search_fn = MouserBackend().search_part_numbers

    build_qty = max(1, int(build_qty))
    report = BomSourcingReport(build_qty=build_qty)
    needs = _needs_by_mpn(lines or [], build_qty)

    by_mpn: dict[str, list] = {}
    unchecked: set[str] = set()
    if needs:
        asked = [mpn for mpn, _, _ in needs.values()]
        try:
            listings, meta = search_fn(asked, exact=True, customs_paid=customs_paid)
        except Exception as exc:  # never let a backend error sink the report
            report.errors.append(f"lookup failed: {exc}")
            listings, meta = [], {"not_checked": asked}
        report.calls = int(meta.get("calls") or 0)
        for e in (meta.get("errors") or []):
            report.errors.append(str(e))
        if meta.get("error"):       # no call was made at all
            report.errors.append(str(meta["error"]))
        unchecked = _unchecked(asked, meta)
        for lst in listings:
            by_mpn.setdefault(_norm(getattr(lst, "mpn", "")), []).append(lst)

    orders: dict[str, dict] = {}
    for key, (mpn, need, _) in needs.items():
        if key in by_mpn:
            orders[key], problem = _order_for(by_mpn[key], need, rates)
            if problem:
                report.errors.append(f"{mpn}: {problem}")

    for line in lines or []:
        mpn = str(line.get("mpn") or "").strip()
        if not mpn:
            continue
        needs[_norm(mpn)][2] -= 1
        _, need, lines_left = needs[_norm(mpn)]
        quote = orders.get(_norm(mpn))
        if quote is None:
            qpb = _line_qty(line)
            (report.not_checked if _norm(mpn) in unchecked else report.not_found).append(mpn)
            report.lines.append(BomLineQuote(
                mpn=mpn, refs=_line_refs(line), qty_per_board=qpb,
                total_qty=qpb * build_qty, found=False))
            continue
        row = _line_quote(line, build_qty, quote,
                          0 if lines_left else quote["buy"] - need, rates)
        report.lines.append(row)
        if row.in_stock_sufficient is False:
            report.out_of_stock.append(mpn)
        if row.unit_price is None:
            report.unpriced.append(mpn)

    _add_totals(report)
    return report


__all__ = ["BomLineQuote", "BomSourcingReport", "price_bom_mouser"]
