"""#597 — the rows of the comparison that no datasheet has: price, stock and lead time, each
with the day it was retrieved; size; loss and junction temperature."""
from __future__ import annotations

import math
from collections.abc import Callable

from silkroute.parts.footprints.supply_dates import UNDATED, date_of
from silkroute.parts.footprints.triage_directions import SIZE_FIELDS
from silkroute.parts.footprints.triage_model import PartRequirement
from silkroute.parts.footprints.triage_packages import package_size
from silkroute.parts.footprints.triage_size import Size, height_of, outline_of

from .cells import field_cell, judge_cell, own_vendor, vendor, word_cell
from .words import UNKNOWN, listed, number, sentence

_FIGURES = ("unit_price", "price_breaks", "quantity_available", "product_status", "lead_time",
            "minimum_order_quantity")


def offers_of(entry: dict) -> list[dict]:
    """The vendor offers behind a candidate; a plain listing is its own. One without any
    figure (LCSC gives a part number alone, and a bare number was never listed) is none."""
    listing = entry["listing"]
    offers = listing.get("vendor_offers") or [{**listing, "source": own_vendor(listing)}]
    return [o for o in offers if any(o.get(k) not in (None, "", []) for k in _FIGURES)]


def dated(offers: list[dict]) -> str:
    """``DigiKey, retrieved 2026-12-20`` for the offers a figure came from."""
    out: dict[str, set[str]] = {}
    for o in offers:
        out.setdefault(vendor(o.get("source")), set()).add(date_of(o) or "")
    return "; ".join(
        f"{who}, " + (f"retrieved {listed(sorted(days - {''}))}" if days - {""} else UNDATED)
        + (f" and {UNDATED} for a part of it" if len(days) > 1 and "" in days else "")
        for who, days in sorted(out.items()))


def _supply(text: str | None, offers: list[dict], entry: dict, field: str, why: str,
            *notes: str, value: float | None = None, unit: str = "") -> dict:
    if text is None:
        cell = word_cell(UNKNOWN, why)
        if offers:
            cell["from"] = dated(offers)
    else:
        cell = {"text": text, "state": "value", "notes": [n for n in notes if n],
                "from": dated(offers)}
        if value is not None:
            cell.update(number=value, unit=unit)
    return judge_cell(cell, field, entry)


def _money(value: float | None, currency: str) -> str | None:
    return None if value is None else f"{value:.4g} {currency}"


def _num(x: object) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) \
        and math.isfinite(x) else None


def _stock_text(have: float, need: int | None) -> str:
    return f"{have:,.0f}" + (f" for {need:,} needed" if need else "")


def _build_cells(entry: dict, offers: list[dict], boards: int) -> dict[str, dict]:
    plan = entry["purchase"]
    used = {o["source"] for o in plan["orders"]}
    bought = [o for o in offers if o.get("source") in used] or offers
    lines = [f"{o['qty']:,} from {vendor(o['source'])} at "
             f"{_money(o['unit_price'], plan['currency'])}" for o in plan["orders"]]
    unpriced = "no offer with a price can fill the build"
    unit, board = plan["unit_price_needed"], plan["cost_per_board"]
    short = "" if plan["covered"] or not plan["orders"] else \
        "the known stock does not cover the build at this price"
    left = plan.get("leftover_qty")
    stock_notes = [f"stock unknown at {listed([vendor(v) for v in plan['stock_unknown_at']])}"] \
        if plan["stock_unknown_at"] else []
    total = plan["stock_total"]
    return {
        f"Cost per board, for {boards:,} boards": _supply(
            _money(board, plan["currency"]), bought, entry, "cost_per_board", unpriced,
            *lines, short, value=board, unit=plan["currency"]),
        f"Price per piece needed, {plan['need']:,} pieces": _supply(
            _money(unit, plan["currency"]), bought, entry, "price", unpriced,
            f"{left:,} left over" if left else "", value=unit, unit=plan["currency"]),
        "Stock": _supply(None if total is None else _stock_text(total, plan["need"]), offers,
                         entry, "stock", "no stock figure is given", *stock_notes, value=total)}


def _whose(offers: list[dict], key: str, shown: object,
           text: Callable[[float, dict], str | None]) -> tuple[list[dict], list[str]]:
    """``(the offers that state the figure shown, what the others state)``. A figure is
    credited to who gave it: of two vendors with 500 and 120 in stock only one has 500."""
    told = [o for o in offers if o.get(key) not in (None, "")]
    mine = [o for o in told if o[key] == shown] or told         # else it was converted
    rest = [f"{vendor(o.get('source'))}: "
            f"{o[key] if (v := _num(o[key])) is None else text(v, o)}"
            for o in told if o not in mine]
    return mine or offers, list(dict.fromkeys(rest))


def _one_off_cells(entry: dict, offers: list[dict]) -> dict[str, dict]:
    c = entry["candidate"]
    price, have = _num(c.get("unit_price")), _num(c.get("quantity_available"))
    code = str(c.get("currency") or "USD")
    priced, dearer = _whose(offers, "unit_price", c.get("unit_price"),
                            lambda v, o: _money(v, str(o.get("currency") or "USD")))
    stocked, others = _whose(offers, "quantity_available", c.get("quantity_available"),
                             lambda v, _: _stock_text(v, None))
    return {"Price of one piece": _supply(_money(price, code), priced, entry, "price",
                                          "no price is given", *dearer, value=price, unit=code),
            "Stock": _supply(None if have is None else _stock_text(have, None), stocked, entry,
                             "stock", "no stock figure is given", *others, value=have)}


def supply_rows(entry: dict, req: PartRequirement) -> dict[str, dict]:
    """``{row label: cell}`` of what buying the part means."""
    offers = offers_of(entry)
    out = (_build_cells(entry, offers, req.build.boards) if entry["purchase"] else
           _one_off_cells(entry, offers))
    timed = [o for o in offers if o.get("lead_time")]
    out["Lead time"] = _supply(
        "; ".join(dict.fromkeys(str(o["lead_time"]) for o in timed)) or None, timed or offers,
        entry, "lead_time", "no lead time is given")
    c = entry["candidate"]
    state, differ = _whose(offers, "product_status", c.get("product_status"),
                           lambda v, _: str(v))
    out["Lifecycle"] = _supply(str(c.get("product_status") or "") or None, state, entry,
                               "lifecycle", "no lifecycle status is given", *differ)
    moq = _num(c.get("minimum_order_quantity"))
    least, more = _whose(offers, "minimum_order_quantity", c.get("minimum_order_quantity"),
                         lambda v, _: f"{v:,.0f}")
    out["Minimum order"] = _supply(None if moq is None else f"{moq:,.0f}", least, entry, "moq",
                                   "no minimum order is given", *more, value=moq)
    return out


# --- size -------------------------------------------------------------------

def area_cell(entry: dict) -> dict:
    if entry["candidate"].get("area_mm2") is not None:
        return size_cell("area_mm2", entry)
    raw = entry["fields"].get("package_raw") or entry["fields"].get("package")
    size = package_size(raw)
    if size.area is None:
        return word_cell(UNKNOWN, "no package is given" if raw is None else
                         f"{raw} does not say its size")
    how = {"string": "from the size in the package's name", "table": "from the package's name",
           "typical": "the usual body for this name is assumed"}[size.source]
    return {"text": f"{size.area:.3g} mm²", "state": "value", "number": size.area, "unit": "mm2",
            "from": "computed", "at": "outline, with leads", "notes": [how],
            **({"assumed": True} if size.source == "typical" else {})}


def _sized(size: Size, unit: str, entry: dict) -> dict:
    """The cell of a height or an outline, however it was found."""
    if size.value is None:
        return word_cell(UNKNOWN, size.note)
    if size.source == "listing":
        who = f"{vendor(size.vendor or own_vendor(entry['listing']))} listing"
        kind = "maximum, as listed" if size.at_most else "as listed"
        note = "; ".join(t for t in size.note.split("; ") if t.startswith("the tallest"))
    else:
        kind, note = "maximum" if size.at_most else "typical", size.note
        who = {"caller": "your record", "datasheet": "datasheet"}.get(size.source, "computed")
    outline = "outline, with leads" if size.at_most else "the body, leads may stick out"
    text = f"{size.value:.3g} mm²" if unit == "mm2" else number(size.value, unit)
    return {"text": text, "state": "value", "number": size.value, "unit": unit, "from": who,
            **({"at": outline} if unit == "mm2" else {"kind": kind}),
            "notes": [note] if note else []}


def size_cell(field: str, entry: dict) -> dict:
    """``height_mm`` or ``area_mm2`` (#595), with its verdict."""
    if field == "height_mm":
        size = height_of(entry["candidate"], entry["field_sources"].get("height"))
    else:
        size = outline_of(entry["candidate"],
                          entry["fields"].get("package_raw") or entry["fields"].get("package"))
    cell = judge_cell(_sized(size, SIZE_FIELDS[field], entry), field, entry)
    cell["notes"] = list(dict.fromkeys(cell["notes"]))
    return cell


def height_cell(entry: dict, part_class: str, tables: list) -> dict:
    """The height triage reads for the class, or the one a listing gives for the package."""
    if entry["fields"].get("height") is not None and not entry["candidate"].get("height_mm"):
        return field_cell("height", entry, part_class, tables)
    return size_cell("height_mm", entry)


# --- heat -------------------------------------------------------------------

_HOW = {"curve": "computed from its efficiency curve", "estimate": "estimated",
        "efficiency": "computed from its efficiency"}


def _computed(entry: dict, field: str, text: str, value: float, unit: str, at: str,
              notes: list[str]) -> dict:
    src = entry["field_sources"].get(field, {})
    return judge_cell({"text": text, "state": "value", "number": value, "unit": unit,
                       "kind": _HOW.get(src.get("method"), "computed"),
                       "at": at, "from": "at your operating point",
                       "notes": notes}, field, entry)


def _loss_cell(entry: dict) -> dict:
    loss = entry["thermal"]["loss"]
    if loss is None or loss["watts"] is None:
        why = [*entry["thermal"]["unknown"], *(loss["lacks"] if loss else [])]
        return judge_cell(word_cell(UNKNOWN, *why), "power_loss", entry)
    high = loss["high_w"]
    top = "no known upper end" if high is None else f"at most {number(high, 'W')}"
    rails = "".join(f"{number(loss[k], 'V')} {way}, " for k, way in (
        ("input_v", "in"), ("output_v", "out")) if loss[k] is not None)
    return _computed(entry, "power_loss", f"{number(loss['watts'], 'W')}, {top}", loss["watts"],
                     "W", f"{rails}{number(loss['load_a'], 'A')}, {loss['at_c']:g} °C",
                     [*loss["lacks"], *loss["notes"]])


def _junction_cell(entry: dict) -> dict:
    t = entry["thermal"]
    j, field = t["junction_c"], "junction_temperature"
    if j["nominal"] is None:
        why = ["thermal runaway: loss and cooling do not balance"] if t["runaway"] else t["unknown"]
        cell = word_cell(UNKNOWN, *why)
        if j["low"] is not None:
            cell["notes"].insert(0, f"at least {j['low']:g} °C")
        return judge_cell(cell, field, entry)
    high = "no known upper end" if j["high"] is None else f"{j['high']:g} °C"
    return _computed(entry, field, f"{j['nominal']:g} °C", j["nominal"], "degC",
                     f"from {j['low']:g} °C to {high} with the board model's band", t["notes"])


def _margin_cell(entry: dict) -> dict:
    t, field = entry["thermal"], "junction_margin"
    if t["margin_k"] is None:
        why = [] if t["junction_c"]["nominal"] is None else [t["junction_limit_from"]]
        return judge_cell(word_cell(UNKNOWN, *(why or ["the junction temperature is unknown"])),
                          field, entry)
    return _computed(entry, field, f"{t['margin_k']:g} K", t["margin_k"], "K",
                     f"up to {t['junction_limit_c']:g} °C ({t['junction_limit_from']})", [])


def heat_rows(entry: dict) -> dict[str, dict]:
    """``{field: cell}`` of the computed fields; empty where nothing asked for them."""
    if "thermal" not in entry:
        return {}
    return {"power_loss": _loss_cell(entry), "junction_temperature": _junction_cell(entry),
            "junction_margin": _margin_cell(entry)}


def supply_dates(entries: list[dict]) -> dict[str, list[str]]:
    """``{vendor: the days its figures were retrieved}``; ``unknown`` for one without."""
    out: dict[str, set[str]] = {}
    for e in entries:
        for o in offers_of(e):
            out.setdefault(vendor(o.get("source")), set()).add(date_of(o) or UNKNOWN)
    return {k: sorted(v) for k, v in sorted(out.items())}


def undated(entries: list[dict]) -> list[str]:
    """A warning for each part with figures nobody can date."""
    out = []
    for e in entries:
        bad = sorted({vendor(o.get("source")) for o in offers_of(e) if date_of(o) is None})
        if bad:
            out.append(sentence(f"{e['candidate'].get('mpn') or '?'}: the price and stock from "
                                f"{listed(bad)} carry no retrieval date"))
    return out


__all__ = ["area_cell", "dated", "heat_rows", "height_cell", "offers_of", "supply_dates",
           "supply_rows", "undated"]
