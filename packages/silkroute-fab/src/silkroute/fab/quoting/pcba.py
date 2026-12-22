"""Full PCBA per-unit cost rollup (issue SR-265): board + assembly + BOM.

``estimate_pcba_cost`` folds the bare-board fab quote (this epic) together
with the repo's existing component pricing into the number a user actually
cares about: **what does one finished, assembled unit cost at qty N** —
and where that cost crosses over as volume grows.

Three sections, each separately flagged estimated-vs-live:

* ``board_fab`` — ``quote_with_backend`` (real vendor when configured,
  analytical estimate otherwise), re-quoted at every point of the volume
  curve.
* ``assembly`` — a documented parametric model of JLC-style SMT assembly
  economics (:data:`_ASSEMBLY_MODEL`): per-order setup + stencil, a
  per-joint placement rate, and the per-unique-extended-part feeder fee
  (``EXTENDED_FEEDER_FEE_USD``, via the injectable ``jlc_lookup`` and
  ``summarize_jlc_lookups``). Always an estimate.
* ``components`` — per-BOM-line pricing with priority: explicit line prices
  → JLC assembly-catalog ``price_tiers`` (persistable) → an injectable
  ``supply_resolver`` (``resolve_supply``-shaped). A source whose stock is
  short of the order gives way to the next one that covers it with the same
  MPN. Lines for one part are one order, minimum and stock included, and the
  last of them carries the leftover. On every path
  MOQ is honored (you pay for ``max(needed, moq)``) and the price break is
  the ordered quantity's; each line reports what is left over and whether
  the stock covers the order. The board and assembly are priced in USD, so a
  price in another currency counts only with an exchange rate. Any
  ``display_only`` (Mouser ToS) price taints the whole result's
  ``display_only`` flag rather than being silently mixed in.

DNP parts are excluded from both the component spend and the
placement/feeder counts, and reported.

No network happens in this module itself — live lookups only run through
whatever callables the caller injects (the MCP layer wires the real ones).
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Iterator, Optional

from silkroute.fab.quoting import QuoteSpec, quote_with_backend
from silkroute.parts.footprints.triage_model import Currency
from silkroute.parts.footprints.triage_purchase import (
    _break_rows,
    best_quote,
    offer_currencies,
    quote_offers,
    stock_covers,
)

__all__ = ["estimate_pcba_cost", "bom_lines_from_circuit",
           "_ASSEMBLY_MODEL"]

# JLC-style SMT assembly economics (published fee sheet, order pages
# 2026). Estimates by construction — real assembly quotes vary with joint
# counts, sides, and stock of the day.
_ASSEMBLY_MODEL: dict[str, float] = {
    "setup_usd": 8.0,            # SMT setup fee per order
    "stencil_usd": 1.5,          # laser stencil per order
    "per_joint_usd": 0.0017,     # per solder joint placed
    # Without per-footprint pad counts, joints/part is estimated: a BOM is
    # typically 2-pad passives with a tail of multi-pin ICs/connectors.
    "joints_per_part_estimate": 3.0,
}

# Default volume curve for the crossover view.
_DEFAULT_CURVE_QTYS: tuple[int, ...] = (1, 5, 10, 25, 50, 100, 250, 500,
                                        1000)


def bom_lines_from_circuit(circuit: dict) -> tuple[list[dict], list[str]]:
    """Aggregate a circuit spec's ``parts`` into BOM lines.

    Groups by sourcing identity — ``properties.LCSC``, else ``mpn`` /
    ``properties.MPN``, else ``value|footprint`` — counting refs per line.
    Returns ``(lines, dnp_refs)``; DNP parts are excluded from lines.
    Multi-unit symbol entries sharing one ref count once.

    A part carrying an ``isolation_rating`` (SR-748) puts its rating on the
    line as ``isolation`` — the BOM leg of SR-753. A barrier part's certified
    ratings are what a safety reviewer checks the purchase order against, so
    they must not stop at the schematic. Lines with no rating carry no
    ``isolation`` key at all, so BOMs without isolation intent are unchanged.
    """
    from silkroute.parts.footprints.isolation_parts import _bom_field, _rating_fields
    lines: dict[str, dict] = {}
    dnp_refs: list[str] = []
    seen_refs: set[str] = set()
    for part in circuit.get("parts", []):
        ref = str(part.get("ref", "?"))
        if ref in seen_refs:
            continue                      # multi-unit: one physical part
        seen_refs.add(ref)
        if part.get("dnp"):
            dnp_refs.append(ref)
            continue
        props = part.get("properties") or {}
        lcsc = props.get("LCSC")
        mpn = part.get("mpn") or props.get("MPN")
        value = part.get("value", "?")
        key = lcsc or mpn or f"{value}|{part.get('footprint', '?')}"
        line = lines.setdefault(key, {
            "key": key,
            "lcsc": lcsc,
            "mpn": mpn,
            "value": value,
            "footprint": part.get("footprint"),
            "refs": [],
            "qty_per_board": 0,
        })
        line["refs"].append(ref)
        line["qty_per_board"] += 1

        rating = part.get("isolation_rating")
        if rating is not None:
            fields = _rating_fields(rating)
            unknown = sorted(k for k in ("working_voltage_v", "creepage_mm",
                                         "clearance_mm")
                             if fields.get(k) is None)
            iso = {**fields, "declared_unknown": unknown,
                   "bom_field": _bom_field(fields, unknown)}
            prior = line.get("isolation")
            if prior is not None and prior != iso:
                # Same sourcing identity, two different declared ratings —
                # one of them is wrong, and silently keeping the first would
                # ship the wrong one to the reviewer.
                line.setdefault("isolation_conflict", []).append(iso)
            else:
                line["isolation"] = iso
    return list(lines.values()), sorted(dnp_refs)


def _part_key(number: Any) -> str:
    """An MPN or LCSC number to compare by: any case. Punctuation counts, as
    SMBJ5.0A and SMBJ50A are two parts."""
    return str(number or "").strip().upper()


def _stated_price(line: dict) -> tuple | None:
    """The price a BOM line states itself, as a comparable key."""
    if line.get("unit_price") is None and not line.get("price_breaks"):
        return None
    return (line.get("unit_price"), tuple(_break_rows(line.get("price_breaks"))),
            str(line.get("currency") or "USD").strip().upper())


def _orders(lines: list[dict]) -> list[list[int]]:
    """The BOM lines (by index) grouped into purchase orders.

    Lines for one part are one order: the same LCSC number, the same MPN, or,
    with neither, the same value and footprint. Two different LCSC numbers, or
    two different stated prices, stay two orders. A line that fits both joins
    the lowest LCSC number, then the first price, whatever the BOM's order."""
    def rank(i: int) -> tuple:
        lcsc = _part_key(lines[i].get("lcsc"))
        price = _stated_price(lines[i])
        return (not lcsc, len(lcsc), lcsc, price is None, str(price),
                _part_key(lines[i].get("mpn")))

    orders: list[dict] = []
    for i in sorted(range(len(lines)), key=rank):
        line = lines[i]
        price = _stated_price(line)
        lcsc = _part_key(line.get("lcsc"))
        ids = {row for row in (("lcsc", lcsc), ("mpn", _part_key(line.get("mpn"))))
               if row[1]}
        if not ids:
            ids = {("value", str(line["value"]), str(line.get("footprint")), price)
                   if line.get("value") else ("line", i)}
        new = {"ids": ids, "lcsc": lcsc, "price": price, "lines": [i]}
        apart, at = [], None
        for o in orders:
            if not o["ids"] & new["ids"] or any(
                    o[k] and new[k] and o[k] != new[k] for k in ("lcsc", "price")):
                apart.append(o)
            else:
                at = len(apart) if at is None else at
                new = {"ids": o["ids"] | new["ids"], "lcsc": o["lcsc"] or new["lcsc"],
                       "price": o["price"] or new["price"],
                       "lines": o["lines"] + new["lines"]}
        # in its first match's place, so that the next such line joins it too
        orders = [*apart[:at], new, *([] if at is None else apart[at:])]
    return [sorted(o["lines"]) for o in orders]


def _stated_listing(priced: list[dict], mpn: str | None) -> dict:
    """The price the BOM lines of one order state, as a listing. A
    ``unit_price`` beside volume breaks is the price below the first of them,
    so that break is not a minimum order."""
    first = priced[0]
    unit, breaks = first.get("unit_price"), first.get("price_breaks")
    rows = _break_rows(breaks)
    if isinstance(unit, (int, float)) and rows and rows[0][0] > 1:
        breaks = [(1, unit), *rows]

    def stated(key: str) -> list:
        return [p[key] for p in priced if isinstance(p.get(key), (int, float))]

    return {"source": "bom_line", "mpn": mpn, "currency": first.get("currency"),
            "unit_price": unit, "price_breaks": breaks,
            "minimum_order_quantity": max(stated("moq"), default=None),
            "quantity_available": min(stated("stock"), default=None)}


def _jlc_listing(part: dict) -> dict:
    """A JLC catalog part as the listing ``quote_offers`` prices."""
    return {
        "source": "jlc_catalog", "mpn": part.get("mpn"), "currency": "USD",
        "price_breaks": [{"qty": t.get("qty_from") or 0,
                          "unit_price": t.get("unit_price")}
                         for t in part.get("price_tiers") or []
                         if isinstance(t, dict)],
        "minimum_order_quantity": part.get("assembly_moq"),
        "quantity_available": part.get("assembly_stock"),
    }


def _supply_listings(res: Any, mpn: str | None, exact: bool) -> list[dict]:
    """The priced offers of a ``resolve_supply`` result for the part to buy: those
    of ``mpn``. A keyword search returns other parts too. Only when nothing has
    identified the part yet (not ``exact``) is the one the resolver ranked best
    taken instead, its offers marked ``other_part``. An offer without a price
    (LCSC gives only an ID, under the MPN asked for) does not count."""
    res = res if isinstance(res, dict) else {}
    offers = [o for o in res.get("offers") or [res.get("best")]
              if isinstance(o, dict) and offer_currencies([o])]

    def of(wanted: str) -> list[dict]:
        return [o for o in offers if wanted and _part_key(o.get("mpn")) == wanted]

    same, other = of(_part_key(mpn)), False
    if offers and not same and not exact:
        same, other = of(_part_key(offers[0].get("mpn"))) or offers[:1], True
    return [{**o, "quantity_available": o.get("stock"),
             "minimum_order_quantity": o.get("moq"),
             "other_part": other} for o in same]


def _order_sources(members: list[dict], jlc_parts: dict[str, dict],
                   supply_resolver: Callable[[str], dict] | None,
                   supply_cache: dict[str, dict]) -> Iterator[list[dict]]:
    """The listings of each price source of one order, in priority order. Once a
    source has identified the part, a later one may only offer that same MPN."""
    def first(key: str) -> Any:
        return min((ln[key] for ln in members if ln.get(key)), key=str, default=None)

    mpn = first("mpn")
    stated = [ln for ln in members if _stated_price(ln) is not None]
    jlc = next((jlc_parts[ln["lcsc"]] for ln in members
                if ln.get("lcsc") in jlc_parts), None)
    # 1) explicit price on the line (offline/hand-filled BOMs).
    if stated:
        yield [_stated_listing(stated, mpn)]
    # 2) JLC assembly catalog tiers (persistable).
    if jlc is not None:
        yield [_jlc_listing(jlc)]
    # 3) distributor lookup (resolve_supply-shaped). A value is a keyword, not
    # a part: it is searched only when nothing else says what the part is.
    exact = bool(stated) or jlc is not None
    mpn = mpn or (jlc or {}).get("mpn")
    query = mpn or (None if exact else first("value"))
    if supply_resolver is not None and query:
        if query not in supply_cache:
            try:
                supply_cache[query] = supply_resolver(query) or {}
            except Exception as exc:  # noqa: BLE001 — degrade per line
                supply_cache[query] = {"ok": False, "error": str(exc)}
        yield _supply_listings(supply_cache[query], mpn, exact)


def _quote_order(needed: int, sources: Iterable[list[dict]],
                 currency: Currency) -> tuple[dict | None, set[str]]:
    """``(quote, currencies without a rate)`` for ``needed`` pieces, from the
    first source with a price. If its stock is short, a later source that is
    known to cover the order takes over."""
    quote, no_rate = None, set()
    for listings in sources:
        missing = offer_currencies(listings) - set(currency.rates)
        no_rate |= missing
        # an offer in a currency without a rate is not priced at all
        usable = [o for o in listings if not offer_currencies([o]) & missing]
        found = best_quote(quote_offers(usable, needed, currency.rate))
        if found is None or found["unit"] is None:
            continue
        if quote is None or stock_covers(found):
            quote = found
        if stock_covers(quote) is not False:
            break
    return quote, no_rate


def _priced_line(line: dict, build_qty: int, quote: dict | None, leftover: int,
                 currency: Currency, no_rate: set[str]) -> dict:
    """The BOM line extended with unit/buy economics + provenance, charged
    ``leftover`` pieces of its order on top of its own need."""
    needed = line["qty_per_board"] * build_qty
    out = {
        **line, "needed": needed, "buy_qty": needed, "moq": None, "stock": None,
        "stock_covers_order": None, "unit_price": None,
        "currency": currency.base, "cost_per_board": None, "leftover_qty": None,
        "leftover_cost": None, "source": None, "priced_mpn": None,
        "other_part": False, "display_only": False,
        "no_rate_for": sorted(no_rate),
    }
    if quote is not None:
        unit, offer = quote["unit"], quote["offer"]
        out.update({
            "buy_qty": needed + leftover, "moq": quote["moq"],
            "stock": quote["stock"], "stock_covers_order": stock_covers(quote),
            "unit_price": unit,
            "cost_per_board": round(unit * (needed + leftover) / build_qty, 6),
            "leftover_qty": leftover,
            "leftover_cost": round(unit * leftover, 6),
            "source": quote["source"],
            "priced_mpn": offer.get("mpn"),
            # a line with only a value never named a part to differ from
            "other_part": bool(offer.get("other_part") and offer.get("mpn")
                               and (line.get("mpn") or line.get("lcsc"))),
            "display_only": bool(offer.get("display_only")),
        })
    return out


def _price_lines(lines: list[dict], build_qty: int,
                 sources_of: Callable[[list[dict]], Iterable[list[dict]]],
                 currency: Currency) -> list[dict]:
    """Every BOM line priced for ``build_qty`` boards. Lines for one part share
    one order and its stock; the last of them carries the order's leftover."""
    out: dict[int, dict] = {}
    for order in _orders(lines):
        members = [lines[i] for i in order]
        needed = sum(ln["qty_per_board"] for ln in members) * build_qty
        quote, no_rate = _quote_order(needed, sources_of(members), currency)
        spare = 0 if quote is None else quote["buy"] - needed
        for i in order:
            out[i] = _priced_line(lines[i], build_qty, quote,
                                  spare if i == order[-1] else 0, currency, no_rate)
    return [out[i] for i in range(len(lines))]


def _component_warnings(lines: list[dict], missing: list, short: list) -> list[str]:
    """What the component total leaves out or cannot buy, in words."""
    out = []
    if missing:
        out.append(
            f"{len(missing)} BOM line(s) have no price source and are "
            f"NOT in the component total: {missing[:10]}")
    codes = sorted({c for p in lines for c in p["no_rate_for"]})
    if codes:
        out.append(
            f"offers priced in {', '.join(codes)} were left out: no exchange "
            f'rate. Pass currency={{"base": "USD", "rates": '
            f'{{"{codes[0]}": <USD per {codes[0]}>}}}}')
    other = [f"{p['key']} (as {p['priced_mpn']})" for p in lines if p["other_part"]]
    if other:
        out.append(
            f"no priced offer for the part itself: {len(other)} BOM line(s) are priced "
            f"as another part the search returned: {other[:10]}")
    if short:
        out.append(
            f"stock does not cover the order for {len(short)} BOM line(s); "
            f"their price is not one you can buy at today: {short[:10]}")
    return out


def estimate_pcba_cost(
    quote_spec: QuoteSpec,
    circuit: Optional[dict] = None,
    bom: Optional[list[dict]] = None,
    *,
    board_backend: str = "auto",
    assembly: bool = True,
    quantities: Optional[list[int]] = None,
    jlc_lookup: Optional[Callable[[str], dict]] = None,
    supply_resolver: Optional[Callable[[str], dict]] = None,
    currency: dict | None = None,
) -> dict:
    """Per-unit PCBA cost at ``quote_spec.quantity`` + a volume curve.

    Exactly one of ``circuit`` (spec dict with ``parts``) or ``bom``
    (lines: ``{mpn|lcsc|value, qty_per_board, refs?, dnp?, unit_price?,
    price_breaks?, currency?, moq?, stock?}``; a part may be on several)
    supplies the components.

    ``jlc_lookup`` (``JlcCatalog().lookup``-shaped) enables JLC price
    tiers + basic/extended feeder-fee counting; ``supply_resolver``
    (``resolve_supply``-shaped) prices lines the catalog can't. Both are
    optional — with neither, unpriced lines land in ``components.missing``
    and the totals say so instead of guessing. A line's ``priced_mpn`` is the
    part its price is for; when the resolver only knows another one, the line
    has ``other_part`` set and a warning names it.

    ``currency`` (``{"base": "USD", "rates": {"EUR": <USD per EUR>}}``, as in a
    ``triage_parts`` spec) converts prices in other currencies. The base must
    be USD, which the board and assembly are priced in; an offer in a currency
    without a rate is left out, with a warning.
    """
    from dataclasses import replace

    if (circuit is None) == (bom is None):
        raise ValueError("pass exactly one of circuit= or bom=")

    rates = Currency.from_dict(currency or {"base": "USD"})
    if rates.base != "USD":
        msg = f"currency.base must be USD, not {rates.base}: the board is priced in USD"
        raise ValueError(msg)

    warnings: list[str] = []
    if circuit is not None:
        lines, dnp_refs = bom_lines_from_circuit(circuit)
    else:
        lines = []
        dnp_refs = []
        for raw in bom:
            if raw.get("dnp"):
                dnp_refs.extend(raw.get("refs") or [raw.get("ref", "?")])
                continue
            row = dict(raw)
            row.setdefault("key", row.get("lcsc") or row.get("mpn")
                           or row.get("value", "?"))
            row.setdefault("refs", row.get("refs") or [])
            row["qty_per_board"] = int(row.get("qty_per_board")
                                       or row.get("qty") or 1)
            lines.append(row)

    qty = quote_spec.quantity
    curve_qtys = sorted(set(quantities or (*_DEFAULT_CURVE_QTYS, qty)))

    # --- board fab -----------------------------------------------------------
    board_curve: dict[int, Optional[float]] = {}
    board_main: Optional[dict] = None
    for q in curve_qtys:
        res = quote_with_backend(replace(quote_spec, quantity=q),
                                 board_backend)
        board_curve[q] = (res["quote"]["unit_price"] if res.get("ok")
                          else None)
        if q == qty:
            board_main = res
    if board_main is None or not board_main.get("ok"):
        raise ValueError(
            f"no fab backend could quote the board: "
            f"{(board_main or {}).get('error', 'unknown')}")
    board_quote = board_main["quote"]
    board_estimated = board_main["backend"] == "analytical"

    # --- JLC catalog enrichment (feeder fees + tiers) -------------------------
    jlc_parts: dict[str, dict] = {}
    jlc_results: dict[str, dict] = {}
    if jlc_lookup is not None:
        for line in lines:
            code = line.get("lcsc")
            if not code or code in jlc_results:
                continue
            try:
                jlc_results[code] = jlc_lookup(code) or {}
            except Exception as exc:  # noqa: BLE001 — degrade per part
                jlc_results[code] = {"ok": False, "error": str(exc)}
            part = (jlc_results[code] or {}).get("part")
            if isinstance(part, dict):
                jlc_parts[code] = part

    # --- components ----------------------------------------------------------
    supply_cache: dict[str, dict] = {}

    def _components_at(build_qty: int) -> tuple[list[dict], float, list]:
        priced = _price_lines(
            lines, build_qty,
            lambda members: _order_sources(members, jlc_parts, supply_resolver,
                                           supply_cache), rates)
        total = sum(p["cost_per_board"] for p in priced
                    if p["cost_per_board"] is not None)
        missing = [p["key"] for p in priced if p["unit_price"] is None]
        return priced, round(total, 4), missing

    comp_lines, comp_unit, comp_missing = _components_at(qty)
    comp_short = [p["key"] for p in comp_lines
                  if p["stock_covers_order"] is False]
    curve_lines = {q: _components_at(q) for q in curve_qtys}
    comp_curve = {q: total for q, (_, total, _) in curve_lines.items()}
    # the offer bought from can differ along the curve, so every point counts
    display_only = any(p["display_only"]
                       for priced, _, _ in curve_lines.values() for p in priced)
    warnings.extend(_component_warnings(comp_lines, comp_missing, comp_short))
    if display_only:
        warnings.append(
            "component costs include display-only (Mouser ToS) prices — "
            "do not persist this rollup into specs/BOMs/fab packages")

    # --- assembly -------------------------------------------------------------
    m = _ASSEMBLY_MODEL
    parts_per_board = sum(l["qty_per_board"] for l in lines)
    joints_per_board = parts_per_board * m["joints_per_part_estimate"]

    feeder_fee = 0.0
    jlc_summary: Optional[dict] = None
    if jlc_results:
        from silkroute.parts.footprints.jlc_catalog import summarize_jlc_lookups

        jlc_summary = summarize_jlc_lookups(jlc_results)
        feeder_fee = float(jlc_summary["extended_feeder_fee_usd"])
    elif assembly and lines:
        warnings.append(
            "no jlc_lookup wired — extended-feeder-fee exposure unknown "
            "(assembly setup underestimates orders with extended parts)")

    def _assembly_at(build_qty: int) -> dict:
        per_order = m["setup_usd"] + m["stencil_usd"] + feeder_fee
        placement = joints_per_board * m["per_joint_usd"]
        return {
            "unit_cost": round(per_order / build_qty + placement, 4),
            "line_items": {
                "setup_amortized": round(m["setup_usd"] / build_qty, 4),
                "stencil_amortized": round(m["stencil_usd"] / build_qty, 4),
                "feeder_fees_amortized": round(feeder_fee / build_qty, 4),
                "placement": round(placement, 4),
            },
        }

    if assembly:
        asm_main = _assembly_at(qty)
        asm_curve = {q: _assembly_at(q)["unit_cost"] for q in curve_qtys}
    else:
        asm_main = {"unit_cost": 0.0, "line_items": {}}
        asm_curve = {q: 0.0 for q in curve_qtys}

    # --- rollup ---------------------------------------------------------------
    def _total(q: int) -> Optional[float]:
        if board_curve[q] is None:
            return None
        return round(board_curve[q] + asm_curve[q] + comp_curve[q], 4)

    total_curve = {q: _total(q) for q in curve_qtys}

    return {
        "ok": True,
        "quantity": qty,
        "quantities": curve_qtys,
        "display_only": display_only,
        "warnings": warnings + list(board_quote.get("warnings") or []),
        "board_fab": {
            "backend": board_main["backend"],
            "estimated": board_estimated,
            "unit_price": board_quote["unit_price"],
            "quote": board_quote,
            "attempts": board_main.get("attempts", []),
            "curve": board_curve,
        },
        "assembly": {
            "enabled": assembly,
            "estimated": True,
            "unit_cost": asm_main["unit_cost"],
            "line_items": asm_main["line_items"],
            "parts_per_board": parts_per_board,
            "joints_per_board_estimate": joints_per_board,
            "jlc_summary": jlc_summary,
            "curve": asm_curve,
        },
        "components": {
            "estimated": bool(comp_missing) or (
                supply_resolver is None and not jlc_parts and bool(lines)),
            "unit_cost": comp_unit,
            "lines": comp_lines,
            "missing": comp_missing,
            "short_stock": comp_short,
            "dnp_refs": dnp_refs,
            "curve": comp_curve,
        },
        "total_unit_cost": _total(qty),
        "curve": total_curve,
    }
