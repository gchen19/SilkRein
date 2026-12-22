"""What a candidate costs for one build: the price triage ranks on (#579).

A distributor listing's ``unit_price`` is the price of ONE piece. Ranking on it
put a part at 0.90 @1 / 0.80 @1000 ahead of one at 1.00 @1 / 0.35 @1000 for a
build of 1,000. With a ``build`` in the spec, :func:`plan_purchase` works out
what each vendor offer costs for the pieces the build needs — the price break
that quantity reaches, the minimum order, the leftover — and
:func:`purchase_view` returns the candidate restated in those terms, so the
checks and all three ranking modes read the build's price and stock without
knowing about builds.

Rules:

* **Price** is money spent divided by pieces *needed*, so a minimum order the
  build cannot use counts against the part.
* **Stock** is summed over distributors, one figure per distributor (two
  packagings of a part share one stock). An order is split only when no single
  offer covers the need, and takes one packaging from each distributor.
* **Whether the need can be bought** is a question of stock and minimum order
  over every offer, priced or not. When only an offer without a price can fill
  it, the build's price is unknown; when an offer's stock is unknown, so is the
  answer (``marginal``).
* **Packagings** a listing carries (``packagings``: cut tape and reel at
  DigiKey) are separate offers, each with its own breaks, minimum order and,
  where the vendor gives it, stock (#588).
* **Currencies** are never compared without a rate. With no rates given, a
  mixed list is refused where price was asked for, and otherwise ranked without
  price, with a warning.

BOM pricing (``price_bom_mouser``, ``estimate_pcba_cost``) reads the same rules
through :func:`quote_offers`, :func:`best_quote` and :func:`stock_covers`.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from silkroute.parts.footprints.triage_checks import (
    CandidateEvaluation,
    Check,
    _candidate_moq,
)
from silkroute.parts.footprints.triage_model import (
    AvailabilityFloor,
    PartRequirement,
)

__all__ = [
    "CHECK_QUANTITIES", "annotate_checks", "best_quote", "break_price",
    "build_floor", "currency_plan", "offer_currencies", "offer_tie", "plan_purchase",
    "purchase_view", "quote_offers", "stock_covers", "stock_figures",
]

#: Build sizes the one-off ranking is re-run at, to say when its winner changes.
#: All of them, always: a price break, a minimum order or a short stock can each
#: move the winner, below the first break too.
CHECK_QUANTITIES = (10, 100, 1000, 10000)


def _num(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x)


def _break_rows(breaks: Any) -> list[tuple[int, float]]:
    """``(qty, unit price)`` rows from the dict or the tuple spelling."""
    rows = []
    for row in breaks or []:
        raw = ((row.get("qty"), row.get("unit_price")) if isinstance(row, dict)
               else tuple(row)[:2] if isinstance(row, (list, tuple)) else ())
        try:
            qty, price = raw
            rows.append((int(qty), float(price)))
        except (TypeError, ValueError):
            continue
    return sorted(rows)


def break_price(breaks: Any, qty: int, fallback: float | None = None) -> float | None:
    """The unit price at ``qty``: the largest break not above it. Below the
    smallest break that break's price; with no breaks, ``fallback``."""
    rows = _break_rows(breaks)
    if not rows:
        return fallback
    return next((p for q, p in reversed(rows) if q <= qty), rows[0][1])


def _currency(offer: dict) -> str:
    # A listing without a currency is USD, as triage has always displayed it.
    return str(offer.get("currency") or "USD").strip().upper()


def _source_of(offer: dict, candidate: dict) -> str:
    """Who sells ``offer``: its ``source``, the candidate's only one, or the
    distributor whose part number the listing carries."""
    named = offer.get("source") or candidate.get("source")
    sources = candidate.get("sources") or []
    if named or len(sources) == 1:
        return str(named or sources[0])
    return next((name for name, pn in (("digikey", "digikey_pn"), ("mouser", "mouser_pn"))
                 if offer.get(pn) or candidate.get(pn)), "unknown")


def _packagings(offer: dict) -> list[dict]:
    """One offer per packaging the listing gives, or the offer itself. One
    without a price stays an offer: its stock may be what fills the order."""
    packs = [p for p in offer.get("packagings") or [] if isinstance(p, dict)]
    if any(_is_priced(p) for p in packs):
        return [{**offer, "unit_price": None, "price_breaks": [], **p} for p in packs]
    # with no price on any of them, the listing's own is all there is
    return [{**offer, **p, "unit_price": offer.get("unit_price"),
             "price_breaks": offer.get("price_breaks") or []} for p in packs] or [offer]


def _offers(candidate: dict) -> list[dict]:
    """Every offer to buy from, each with its ``source``: the vendor offers (a
    plain listing is its own one), one per packaging."""
    return [p for o in _vendor_offers(candidate)
            for p in _packagings({**o, "source": _source_of(o, candidate)})]


def _vendor_offers(candidate: dict) -> list[dict]:
    offers = [dict(o) for o in candidate.get("vendor_offers") or []
              if isinstance(o, dict) and not o.get("id_only")]
    if not offers:
        return [candidate]
    if not any("price_breaks" in o for o in offers):
        # a merged record from before offers carried their own breaks: the
        # top-level figures are the first offer's
        for k in ("price_breaks", "minimum_order_quantity"):
            offers[0].setdefault(k, candidate.get(k))
    return offers


def _is_priced(offer: dict) -> bool:
    return _num(offer.get("unit_price")) is not None or bool(
        _break_rows(offer.get("price_breaks")))


def offer_currencies(listings: list[dict]) -> set[str]:
    """The currencies the listings' offers are priced in."""
    return {_currency(o) for c in listings for o in _offers(c) if _is_priced(o)}


def currency_plan(req: PartRequirement, candidates: list[dict],
                  price_asked: bool) -> tuple[str, bool, str | None]:
    """``(currency, price usable, problem)`` for the whole candidate list. A
    build can buy from every offer; one piece comes from :func:`_one_off_offer`.

    ``problem`` with ``usable`` False is an error when price was asked for (a
    priority, a weight, a cap or a build) and a warning otherwise."""
    codes = (offer_currencies(candidates) if req.build else
             {_currency(o) for c in candidates
              if _is_priced(o := _one_off_offer(req, c))})
    if req.currency is not None:
        missing = sorted(codes - set(req.currency.rates))
        if missing:
            return req.currency.base, False, (
                f"no exchange rate for {', '.join(missing)}: add it to the "
                f"spec's currency.rates ({req.currency.base} per 1 unit)")
        return req.currency.base, True, None
    if len(codes) <= 1:
        return next(iter(codes), "USD"), True, None
    fix = ('give rates in the spec, e.g. "currency": {"base": "USD", "rates": '
           '{"EUR": <USD per EUR>}}')
    lead = ("prices are in several currencies" if price_asked else
            "price was left out of the ranking: prices are in several currencies")
    return "USD", False, f"{lead} ({', '.join(sorted(codes))}); {fix}"


# -----------------------------------------------------------------------------
# One candidate's purchase
# -----------------------------------------------------------------------------

def _quote(offer: dict, need: int, rate: Any) -> dict:
    """One offer priced for ``need`` pieces."""
    moq = _candidate_moq(offer)
    buy = max(need, moq or 1)
    stock = _num(offer.get("quantity_available"))
    quote = {"source": offer["source"], "offer": offer, "moq": moq, "buy": buy,
             "rate": rate(_currency(offer)) if _is_priced(offer) else 1.0,
             "stock": None if stock is None else int(stock)}
    return {**quote, "unit": _unit_at(quote, buy)}


def _unit_at(q: dict, qty: int) -> float | None:
    """The quote's unit price for an order of ``qty``."""
    unit = break_price(q["offer"].get("price_breaks"), qty,
                       _num(q["offer"].get("unit_price")))
    return None if unit is None else unit * q["rate"]


def quote_offers(listings: list[dict], need: int, rate: Any) -> list[dict]:
    """Every offer of the listings priced for ``need`` pieces: ``buy`` is the
    pieces to order (the minimum order when that is more), ``unit`` the price at
    that quantity in the base currency of ``rate`` (code -> factor), ``stock``
    and ``moq`` the offer's own, ``offer`` the listing itself."""
    return [_quote(o, need, rate) for c in listings for o in _offers(c)]


def stock_covers(q: dict) -> bool | None:
    """Whether a quote's stock covers its order; ``None`` when it is unknown."""
    return None if q["stock"] is None else q["stock"] >= q["buy"]


def offer_tie(offer: dict) -> tuple:
    """Orders offers at one price: the smallest minimum order, then the largest
    stock, then the part number, so that the vendor's row order cannot matter."""
    return (_candidate_moq(offer) or 0, -(_num(offer.get("quantity_available")) or 0.0),
            str(offer.get("source_pn") or ""))


def best_quote(quotes: list[dict]) -> dict | None:
    """The one offer to buy from: the cheapest order that its stock covers.
    With none, the cheapest whose stock is short, then one whose stock is
    unknown, then one with no stock; an offer without a price comes last."""
    def key(q: dict) -> tuple:
        stocked = (0 if stock_covers(q) else 2 if q["stock"] is None
                   else 1 if q["stock"] > 0 else 3)
        cost = 0.0 if q["unit"] is None else q["unit"] * q["buy"]
        return (q["unit"] is None, stocked, cost, q["source"], offer_tie(q["offer"]))
    return min(quotes, key=key, default=None)


def _ships(quotes: list[dict]) -> dict[str, list[dict]]:
    """Per source, the quotes whose minimum order its stock reaches."""
    out: dict[str, list[dict]] = {}
    for q in quotes:
        if q["stock"] and (q["moq"] or 1) <= q["stock"]:
            out.setdefault(q["source"], []).append(q)
    return out


def _fill(some: list[dict], want: int) -> tuple[dict, int]:
    """The cheapest ``(quote, pieces)`` for ``want`` pieces at one source, or for
    all it has: two packagings can hold two stocks, and are not added up."""
    want = min(want, max(q["stock"] for q in some))
    return min(((q, max(want, q["moq"] or 1)) for q in some if q["stock"] >= want),
               key=lambda f: (_unit_at(*f) * f[1], offer_tie(f[0]["offer"])))


def _split(quotes: list[dict], need: int) -> list[tuple[dict, int]] | None:
    """Fill ``need`` from several distributors, cheapest per piece first."""
    sources = _ships([q for q in quotes if q["unit"] is not None])
    left, chosen = need, []
    for src in sorted(sources, key=lambda s: (_unit_at(*_fill(sources[s], need)), s)):
        if left <= 0:
            break
        chosen.append(_fill(sources[src], left))
        left -= chosen[-1][1]
    return chosen if left <= 0 else None


def stock_figures(held: list[tuple[Any, Any]]) -> dict[str, int | None]:
    """``(source, stock)`` rows summed over sources, beside the largest one's. Two
    listings or packagings at one source share its stock, so each counts once."""
    by: dict[str, int] = {}
    for source, stock in held:
        if (qty := _num(stock)) is not None:
            by[str(source)] = max(by.get(str(source), 0), int(qty))
    return {"stock_total": sum(by.values()) if by else None,
            "stock_largest_source": max(by.values()) if by else None}


def _choose_orders(quotes: list[dict], need: int, covered: bool) -> list[tuple[dict, int]]:
    """``(quote, pieces)`` to buy: the cheapest single offer that can ship the
    whole order, else a split. When neither has a price for it, nothing if some
    offer could still fill it (the price is then unknown), else the best of the
    offers that might, to show what the part would cost."""
    best = best_quote([q for q in quotes if q["unit"] is not None])
    if best is None or not stock_covers(best):
        split = _split(quotes, need)
        if split or covered:
            return split or []
        # where a stock is unknown, only such an offer might still ship it
        unknown = [q for q in quotes if q["stock"] is None]
        best = best_quote([q for q in unknown or quotes if q["unit"] is not None])
    return [(best, best["buy"])] if best else []


def _order_line(q: dict, qty: int) -> dict:
    """One order line; the packaging is named where the offer has one."""
    named = {k: q["offer"][k] for k in ("packaging", "source_pn")
             if q["offer"].get("packaging") and q["offer"].get(k)}
    return {"source": q["source"], **named, "qty": qty,
            "unit_price": round(_unit_at(q, qty), 6)}


def plan_purchase(req: PartRequirement, candidate: dict, currency: str) -> dict:
    """What the build's pieces of this candidate cost, and from whom.

    ``covered`` says whether known stock can fill the need within the minimum
    orders, at a known price or not; the orders are :func:`_choose_orders`'s."""
    need = req.build.need
    rate = req.currency.rate if req.currency else (lambda _code: 1.0)
    quotes = quote_offers([candidate], need, rate)
    cap = req.availability.max_moq if req.availability else None
    if cap is not None:
        quotes = [q for q in quotes if (q["moq"] or 0) <= cap] or quotes
    covered = sum(max(q["stock"] for q in some)
                  for some in _ships(quotes).values()) >= need
    chosen = _choose_orders(quotes, need, covered)
    moqs = [q["moq"] for q, _ in chosen if q["moq"] is not None]
    out = {
        "need": need, "currency": currency,
        "one_off_unit_price": _num(candidate.get("unit_price")),
        "one_off_currency": _currency(candidate),
        **stock_figures([(q["source"], q["stock"]) for q in quotes]),
        "stock_unknown_at": sorted({q["source"] for q in quotes if q["stock"] is None}),
        "price_unknown_at": sorted({q["source"] for q in quotes if q["unit"] is None}),
        "covered": covered,
        # nothing to order: the smallest minimum order there is
        "moq": max(moqs, default=None) if chosen else min(
            (q["moq"] for q in quotes if q["moq"] is not None), default=None),
        "buy_qty": None, "unit_price": None, "unit_price_needed": None,
        "cost_per_board": None, "leftover_qty": None, "leftover_cost": None,
        "orders": [_order_line(q, qty) for q, qty in chosen],
    }
    if not chosen:
        return out
    buy = sum(qty for _, qty in chosen)
    total = sum(qty * _unit_at(q, qty) for q, qty in chosen)
    out.update(
        buy_qty=buy, unit_price=round(total / buy, 6),
        unit_price_needed=round(total / need, 6),
        cost_per_board=round(total / req.build.boards, 6),
        leftover_qty=buy - need, leftover_cost=round(total * (buy - need) / buy, 6))
    return out


# -----------------------------------------------------------------------------
# The candidate as triage should see it
# -----------------------------------------------------------------------------

def _one_off_offer(req: PartRequirement, candidate: dict) -> dict:
    """The candidate as one piece of it is bought: from the vendor offer that
    keeps to the stock floor and the minimum-order cap and, given exchange rates,
    is cheapest once converted. Otherwise the first, which the merge ranks best,
    and without rates none in another currency than that one's. The price stays
    in the offer's own currency."""
    floor = req.availability or AvailabilityFloor()
    rates = req.currency.rates if req.currency else {}
    offers = _vendor_offers(candidate)
    if not rates:
        offers = [o for o in offers if _currency(o) == _currency(offers[0])]

    def price(o: dict) -> float:
        at, rate = _num(o.get("unit_price")), rates.get(_currency(o))
        return math.inf if at is None or rate is None else at * rate

    def key(o: dict) -> tuple:              # 0 within a limit, 1 unknown, 2 outside
        stock, moq = _num(o.get("quantity_available")), _candidate_moq(o)
        short = 1 if stock is None else 2 * (stock < max(floor.min_stock, 1))
        over = (0 if floor.max_moq is None else 1 if moq is None
                else 2 * (moq > floor.max_moq))
        inactive = str(o.get("product_status") or "").strip().lower() != "active"
        return (max(short, over), short, over,
                *((inactive, price(o), offer_tie(o)) if rates else ()))

    best = min(offers, key=key)
    if best is offers[0]:
        return candidate
    return {**candidate, **{k: best.get(k) for k in (
        "unit_price", "currency", "price_breaks", "quantity_available",
        "minimum_order_quantity")}}


def _one_off_view(req: PartRequirement, candidate: dict, currency: str) -> dict:
    """:func:`_one_off_offer` with its price in ``currency``."""
    candidate = _one_off_offer(req, candidate)
    at, rate = _num(candidate.get("unit_price")), (
        req.currency.rates if req.currency else {}).get(_currency(candidate))
    # with a rate missing the prices stay as listed: price is then refused or
    # left out of the ranking, with a warning (currency_plan)
    if _currency(candidate) == currency or at is None or rate is None:
        return candidate
    return {**candidate, "currency": currency, "unit_price": at * rate,
            "price_breaks": [{"qty": q, "unit_price": p * rate} for q, p
                             in _break_rows(candidate.get("price_breaks"))]}


def purchase_view(req: PartRequirement, candidate: dict,
                  currency: str) -> tuple[dict, dict | None]:
    """``(view, purchase)``: the candidate with ``unit_price``,
    ``quantity_available`` and the MOQ restated for the build (and in one
    currency), and the plan behind them. Without a build it is
    :func:`_one_off_view`'s, and there is no plan."""
    if req.build is None:
        return _one_off_view(req, candidate, currency), None
    plan = plan_purchase(req, candidate, currency)
    total = plan["stock_total"]
    if plan["stock_unknown_at"] and (total or 0) < build_floor(req).availability.min_stock:
        total = None                        # maybe enough, maybe not: unknown
    return {**candidate, "unit_price": plan["unit_price_needed"], "currency": currency,
            "quantity_available": total,
            # the offers bought from, not the listing's own breaks, set the MOQ
            "minimum_order_quantity": plan["moq"], "price_breaks": []}, plan


def build_floor(req: PartRequirement) -> PartRequirement:
    """The spec with its stock floor raised to what the build needs."""
    if req.build is None:
        return req
    need = req.build.need
    floor = req.availability or AvailabilityFloor(min_stock=need, lifecycle="any")
    return replace(req, availability=replace(
        floor, min_stock=max(floor.min_stock, need)))


def _stock_note(chk: Check, plan: dict) -> None:
    extra = None
    if plan["covered"]:
        if len(plan["orders"]) > 1:
            parts = " + ".join(f"{o['qty']} from {o['source']}" for o in plan["orders"])
            extra = (f"split order: {parts}; the largest single source has "
                     f"{plan['stock_largest_source']}")
        elif not plan["orders"]:
            extra = (f"no priced offer covers {plan['need']}; no price at "
                     f"{', '.join(plan['price_unknown_at'])}")
    elif chk.status == "meets":
        chk.status = "marginal" if plan["stock_unknown_at"] else "fails"
        extra = (f"{plan['stock_total']} in stock, but no order covers {plan['need']} "
                 f"within the vendors' minimum orders")
        if plan["stock_unknown_at"]:
            extra += f"; stock unknown at {', '.join(plan['stock_unknown_at'])}"
    if extra:
        chk.note = f"{chk.note}; {extra}" if chk.note else extra


def annotate_checks(evaluation: CandidateEvaluation, plan: dict | None) -> None:
    """Say in the stock and price checks what the build's order is."""
    if plan is None:
        return
    for chk in evaluation.checks:
        if chk.field == "stock":
            _stock_note(chk, plan)
        elif chk.field == "price" and chk.actual is not None:
            extra = (f"per piece needed: {plan['need']} needed, {plan['buy_qty']} "
                     f"bought at {plan['unit_price']:g} {plan['currency']}")
            chk.note = f"{chk.note}; {extra}" if chk.note else extra
    evaluation.rejudge()
