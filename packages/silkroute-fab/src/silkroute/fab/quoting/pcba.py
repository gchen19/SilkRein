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
  short of the order gives way to the next one that covers it. On every path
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
    best_quote,
    offer_currencies,
    quote_offers,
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


def _jlc_listing(part: dict) -> dict:
    """A JLC catalog part as the listing ``quote_offers`` prices."""
    return {
        "source": "jlc_catalog", "currency": "USD",
        "price_breaks": [{"qty": t.get("qty_from") or 0,
                          "unit_price": t.get("unit_price")}
                         for t in part.get("price_tiers") or []
                         if isinstance(t, dict)],
        "minimum_order_quantity": part.get("assembly_moq"),
        "quantity_available": part.get("assembly_stock"),
    }


def _supply_listings(res: Any, mpn: str | None) -> list[dict]:
    """The offers of a ``resolve_supply`` result for the part to buy: those of
    ``mpn``, else of the MPN the resolver ranked best. A keyword search returns
    other parts too, and those are not alternatives to choose from here."""
    from silkroute.parts.footprints.supply import _mpn_key

    best = res.get("best") if isinstance(res, dict) else None
    if not isinstance(best, dict):
        return []
    offers = [o for o in res.get("offers") or [] if isinstance(o, dict)] or [best]
    for wanted in (_mpn_key(mpn or ""), _mpn_key(best.get("mpn") or "")):
        same = [o for o in offers if wanted and _mpn_key(o.get("mpn") or "") == wanted]
        if same:
            offers = same
            break
    else:
        offers = [best]
    return [{**o, "quantity_available": o.get("stock"),
             "minimum_order_quantity": o.get("moq")} for o in offers]


def _line_sources(line: dict, jlc_parts: dict[str, dict],
                  supply_resolver: Callable[[str], dict] | None,
                  supply_cache: dict[str, dict]) -> Iterator[list[dict]]:
    """The listings of each price source of a BOM line, in priority order."""
    # 1) explicit price on the line (offline/hand-filled BOMs).
    if line.get("unit_price") is not None or line.get("price_breaks"):
        yield [{"source": "bom_line", "currency": line.get("currency"),
                "unit_price": line.get("unit_price"),
                "price_breaks": line.get("price_breaks"),
                "minimum_order_quantity": line.get("moq"),
                "quantity_available": line.get("stock")}]
    # 2) JLC assembly catalog tiers (persistable).
    elif line.get("lcsc") and line["lcsc"] in jlc_parts:
        yield [_jlc_listing(jlc_parts[line["lcsc"]])]
    # 3) distributor lookup (resolve_supply-shaped).
    query = line.get("mpn") or line.get("value")
    if supply_resolver is not None and query:
        if query not in supply_cache:
            try:
                supply_cache[query] = supply_resolver(query) or {}
            except Exception as exc:  # noqa: BLE001 — degrade per line
                supply_cache[query] = {"ok": False, "error": str(exc)}
        yield _supply_listings(supply_cache[query], line.get("mpn"))


def _is_short(quote: dict) -> bool:
    return quote["stock"] is not None and quote["stock"] < quote["buy"]


def _price_line(line: dict, build_qty: int, sources: Iterable[list[dict]],
                currency: Currency) -> dict:
    """Price one BOM line for ``build_qty`` boards from the first of its
    ``sources`` that can ship the order, else the first with a price. Returns
    the line dict extended with unit/buy economics + provenance."""
    needed = line["qty_per_board"] * build_qty
    quote, no_rate = None, set()
    for listings in sources:
        missing = offer_currencies(listings) - set(currency.rates)
        no_rate |= missing
        # an offer in a currency without a rate is not priced at all
        usable = [o for o in listings if not offer_currencies([o]) & missing]
        found = best_quote(quote_offers(usable, needed, currency.rate))
        if found is None or found["unit"] is None:
            continue
        if quote is None or not _is_short(found):
            quote = found
        if not _is_short(found):
            break
    out = {
        **line, "needed": needed, "buy_qty": needed, "moq": None, "stock": None,
        "stock_covers_order": None, "unit_price": None,
        "currency": currency.base, "cost_per_board": None, "leftover_qty": None,
        "leftover_cost": None, "source": None, "display_only": False,
        "no_rate_for": sorted(no_rate),
    }
    if quote is not None:
        unit, buy = quote["unit"], quote["buy"]
        out.update({
            "buy_qty": buy, "moq": quote["moq"], "stock": quote["stock"],
            "stock_covers_order": (None if quote["stock"] is None
                                   else not _is_short(quote)),
            "unit_price": unit,
            "cost_per_board": round(unit * buy / build_qty, 6),
            "leftover_qty": buy - needed,
            "leftover_cost": round(unit * (buy - needed), 6),
            "source": quote["source"],
            "display_only": bool(quote["offer"].get("display_only")),
        })
    return out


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
    (pre-aggregated lines: ``{mpn|lcsc|value, qty_per_board, refs?, dnp?,
    unit_price?, price_breaks?, currency?, moq?, stock?}``) supplies the
    components.

    ``jlc_lookup`` (``JlcCatalog().lookup``-shaped) enables JLC price
    tiers + basic/extended feeder-fee counting; ``supply_resolver``
    (``resolve_supply``-shaped) prices lines the catalog can't. Both are
    optional — with neither, unpriced lines land in ``components.missing``
    and the totals say so instead of guessing.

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
        priced = [_price_line(l, build_qty,
                              _line_sources(l, jlc_parts, supply_resolver,
                                            supply_cache), rates)
                  for l in lines]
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
