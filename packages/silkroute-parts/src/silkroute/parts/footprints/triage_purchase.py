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

* **Offers** are taken per packaging: a DigiKey listing sells cut tape and a
  reel under one part number, each with its own minimum order and breaks (#588).
* **Price** is money spent divided by pieces *needed*, so a minimum order the
  build cannot use counts against the part.
* **Stock** is summed over distributors, one figure per distributor (two
  packagings of a part share one stock). An order is split only when no single
  offer covers the need.
* **Currencies** are never compared without a rate. With no rates given, a
  mixed list is refused where price was asked for, and otherwise ranked without
  price, with a warning.
"""
from __future__ import annotations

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
    "annotate_checks", "at_quantity", "best_quote", "break_price", "build_floor",
    "currency_plan", "offer_currencies", "plan_purchase", "purchase_view",
    "quote_offers",
]

#: Quantities the one-off ranking is re-run at, to say when its winner changes.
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


def _packagings(offer: dict) -> list[dict]:
    """``offer`` once per priced packaging it lists (cut tape, reel, ...), each
    with that packaging's price breaks, minimum order and stock (#588)."""
    return [{**offer, **p} for p in offer.get("packagings") or []
            if isinstance(p, dict) and _is_priced(p)] or [offer]


def _offers(candidate: dict) -> list[dict]:
    """The vendor offers to buy from, one per packaging; a plain listing is its
    own one offer."""
    offers = [dict(o) for o in candidate.get("vendor_offers") or []
              if isinstance(o, dict) and not o.get("id_only")]
    if not offers:
        return _packagings(candidate)
    if not any("price_breaks" in o for o in offers):
        # a merged record from before offers carried their own breaks: the
        # top-level figures are the first offer's
        for k in ("price_breaks", "minimum_order_quantity"):
            offers[0].setdefault(k, candidate.get(k))
    return [p for o in offers for p in _packagings(o)]


def _is_priced(offer: dict) -> bool:
    return _num(offer.get("unit_price")) is not None or bool(
        _break_rows(offer.get("price_breaks")))


def offer_currencies(listings: list[dict]) -> set[str]:
    """The currencies the listings' offers are priced in."""
    return {_currency(o) for c in listings for o in _offers(c) if _is_priced(o)}


def currency_plan(req: PartRequirement, candidates: list[dict],
                  price_asked: bool) -> tuple[str, bool, str | None]:
    """``(currency, price usable, problem)`` for the whole candidate list.

    ``problem`` with ``usable`` False is an error when price was asked for (a
    priority, a weight, a cap or a build) and a warning otherwise."""
    codes = (offer_currencies(candidates) if req.build else
             {_currency(c) for c in candidates if _is_priced(c)})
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
    unit = break_price(offer.get("price_breaks"), buy, _num(offer.get("unit_price")))
    stock = _num(offer.get("quantity_available"))
    return {"source": offer.get("source"), "offer": offer, "moq": moq, "buy": buy,
            "unit": None if unit is None else unit * rate(_currency(offer)),
            "stock": None if stock is None else int(stock)}


def quote_offers(listings: list[dict], need: int, rate: Any) -> list[dict]:
    """Every offer of the listings priced for ``need`` pieces: ``buy`` is the
    pieces to order (the minimum order when that is more), ``unit`` the price at
    that quantity in the base currency of ``rate`` (code -> factor), ``stock``
    and ``moq`` the offer's own, ``offer`` the listing itself."""
    return [_quote(o, need, rate) for c in listings for o in _offers(c)]


def _covers(q: dict) -> bool:
    return q["stock"] is not None and q["stock"] >= q["buy"]


def best_quote(quotes: list[dict]) -> dict | None:
    """The one offer to buy from: the cheapest order that its stock covers.
    With none, the cheapest whose stock is short, then one whose stock is
    unknown, then one with no stock; an offer without a price comes last."""
    def key(q: dict) -> tuple:
        stocked = (0 if _covers(q) else 2 if q["stock"] is None
                   else 1 if q["stock"] > 0 else 3)
        cost = 0.0 if q["unit"] is None else q["unit"] * q["buy"]
        return (q["unit"] is None, stocked, cost, str(q["source"]))
    return min(quotes, key=key, default=None)


def _order(q: dict, qty: int, unit: float) -> dict:
    """One order line; the packaging is named where the offer has one."""
    named = {k: q["offer"][k] for k in ("packaging", "source_pn")
             if q["offer"].get("packaging") and q["offer"].get(k)}
    return {"source": q["source"], **named, "qty": qty, "unit_price": unit}


def _line(q: dict, qty: int, rate: Any) -> dict:
    unit = break_price(q["offer"].get("price_breaks"), qty,
                       _num(q["offer"].get("unit_price")))
    return _order(q, qty, unit * rate(_currency(q["offer"])))


def _split(quotes: list[dict], need: int, rate: Any) -> list[dict] | None:
    """Fill ``need`` from several distributors, cheapest per piece first."""
    left, lines, used = need, [], set()
    pool = [q for q in quotes if q["unit"] is not None and q["stock"]]
    for q in sorted(pool, key=lambda q: (_line(q, min(need, q["stock"]), rate)["unit_price"],
                                         str(q["source"]))):
        qty = max(min(left, q["stock"]), q["moq"] or 1)
        if left <= 0 or q["source"] in used or qty > q["stock"]:
            continue
        used.add(q["source"])
        lines.append(_line(q, qty, rate))
        left -= qty
    return lines if left <= 0 else None


def _stock_by_source(quotes: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for q in quotes:
        if q["stock"] is not None:
            key = str(q["source"])
            out[key] = max(out.get(key, 0), q["stock"])
    return out


def plan_purchase(req: PartRequirement, candidate: dict, currency: str) -> dict:
    """What the build's pieces of this candidate cost, and from whom.

    The cheapest single offer that can ship the whole order; else a split;
    else the cheapest offer regardless of stock (``covered`` False)."""
    need = req.build.need
    rate = req.currency.rate if req.currency else (lambda _code: 1.0)
    quotes = quote_offers([candidate], need, rate)
    cap = req.availability.max_moq if req.availability else None
    if cap is not None:
        quotes = [q for q in quotes if (q["moq"] or 0) <= cap] or quotes
    priced = sorted((q for q in quotes if q["unit"] is not None),
                    key=lambda q: (q["unit"] * q["buy"], str(q["source"])))
    single = next((q for q in priced if _covers(q)), None)
    lines = None if single else _split(quotes, need, rate)
    pick = single or (priced[0] if priced and lines is None else None)
    if pick is not None:
        lines = [_order(pick, pick["buy"], pick["unit"])]
    stocks = _stock_by_source(quotes)
    out = {
        "need": need, "currency": currency,
        "one_off_unit_price": _num(candidate.get("unit_price")),
        "one_off_currency": _currency(candidate),
        "stock_total": sum(stocks.values()) if stocks else None,
        "stock_largest_source": max(stocks.values()) if stocks else None,
        "stock_unknown_at": sorted({str(q["source"]) for q in quotes
                                    if q["stock"] is None}),
        "covered": single is not None or (lines is not None and pick is None),
        "moq": (pick["moq"] if pick else max(
            (q["moq"] for q in quotes if q["moq"] is not None
             and q["source"] in {x["source"] for x in lines or ()}), default=None)),
        "buy_qty": None, "unit_price": None, "unit_price_needed": None,
        "cost_per_board": None, "leftover_qty": None, "leftover_cost": None,
        "orders": [],
    }
    if not lines:
        return out
    buy = sum(x["qty"] for x in lines)
    total = sum(x["qty"] * x["unit_price"] for x in lines)
    out.update(
        buy_qty=buy, unit_price=round(total / buy, 6),
        unit_price_needed=round(total / need, 6),
        cost_per_board=round(total / req.build.boards, 6),
        leftover_qty=buy - need, leftover_cost=round(total * (buy - need) / buy, 6),
        orders=[{**x, "unit_price": round(x["unit_price"], 6)} for x in lines])
    return out


# -----------------------------------------------------------------------------
# The candidate as triage should see it
# -----------------------------------------------------------------------------

def purchase_view(req: PartRequirement, candidate: dict,
                  currency: str) -> tuple[dict, dict | None]:
    """``(view, purchase)``: the candidate with ``unit_price``,
    ``quantity_available`` and the MOQ restated for the build (and in one
    currency), and the plan behind them. Without a build, only the currency
    is converted; with neither, the candidate itself comes back."""
    if req.build is None:
        price = _num(candidate.get("unit_price"))
        if req.currency is None or price is None or _currency(candidate) == currency:
            return candidate, None
        rate = req.currency.rate(_currency(candidate))
        return {**candidate, "unit_price": price * rate, "currency": currency,
                "price_breaks": [{"qty": q, "unit_price": p * rate} for q, p
                                 in _break_rows(candidate.get("price_breaks"))]}, None
    plan = plan_purchase(req, candidate, currency)
    total = plan["stock_total"]
    if plan["stock_unknown_at"] and (total or 0) < plan["need"]:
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
    if plan["covered"] and len(plan["orders"]) > 1:
        parts = " + ".join(f"{o['qty']} from {o['source']}" for o in plan["orders"])
        chk.note = (f"split order: {parts}; the largest single source has "
                    f"{plan['stock_largest_source']}")
    elif chk.status == "meets" and not plan["covered"] and plan["orders"]:
        chk.status = "fails"
        chk.note = (f"{plan['stock_total']} in stock, but no order covers "
                    f"{plan['need']} within the vendors' minimum orders")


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


# -----------------------------------------------------------------------------
# Without a build: when would the answer change?
# -----------------------------------------------------------------------------

def at_quantity(candidate: dict, qty: int) -> dict:
    """The candidate with its unit price at ``qty`` (stock and MOQ ignored)."""
    return {**candidate, "unit_price": break_price(
        candidate.get("price_breaks"), qty, _num(candidate.get("unit_price")))}


def quantities_to_check(candidates: list[dict]) -> list[int]:
    """The :data:`CHECK_QUANTITIES` at which some candidate's price has moved."""
    first = min((q for c in candidates
                 for q, _ in _break_rows(c.get("price_breaks")) if q > 1),
                default=None)
    return [] if first is None else [q for q in CHECK_QUANTITIES if q >= first]
