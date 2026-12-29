"""Matching parts from DigiKey, asked for by value (#1084).

:mod:`.match_supply` reads whole series at JLCPCB. DigiKey's API terms forbid bulk
download, so this asks for the few values that the best typical networks of one antenna
use (:func:`values_in_play`), in stock now. Its listing states an inductor's Q at one
frequency, its self-resonance and DC resistance, so a part of any maker can be modelled
(:func:`.match_part_data.from_figures`). It states no Q of a capacitor: one counts only
if its series is known or it is listed as high Q.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from silkrein.parts.footprints.digikey import DigiKeyBackend
from silkrein.parts.footprints.rf_series import listed_figures, series_row

from . import match_part_data as mpd
from . import match_supply as ms
from . import match_tuner as mt

__all__ = ["buyable", "values_in_play"]

#: Values asked for, of each kind: one request a value.
_VALUES = 6
_ROWS = 50
_AT_ONCE = 3
_IN_STOCK = {"SearchOptions": ["InStock"]}
#: Over this, listed figures were seen to understate the loss of a part: at 5.5 GHz they
#: gave 0.25 to 0.85 of the resistance of families whose curve is known.
_LOSS_KNOWN_TO_HZ = 3e9
_LOSS_NOTE = ("; at this frequency it can lose up to four times what those figures say: "
              "get its s2p for a match near the bar")


def values_in_play(nets: list[dict], worth_db: float) -> list[mt.Part]:
    """The values to ask for: those of the best network of each part count, then of the
    next best within ``worth_db``, a network's all or none, up to ``_VALUES`` a kind."""
    ranked = sorted((n for n in nets if n["n_parts"]), key=lambda n: -n["delivered_worst_db"])
    if not ranked:
        return []
    first = {n["n_parts"]: n for n in reversed(ranked)}
    floor = ranked[0]["delivered_worst_db"] - worth_db
    out: dict = {}
    for net in [*first.values(), *(n for n in ranked if n["delivered_worst_db"] >= floor)]:
        new = {(p.kind, p.value_si): p for p in net["parts"] if p.counts} | out
        if all(sum(kind == k for k, _v in new) <= _VALUES for kind in ("L", "C")):
            out = new
    return sorted(out.values(), key=lambda p: (p.kind, p.value_si))


def _question(part: mt.Part) -> str:
    return f"{part.label} 0402" + (" high Q" if part.kind == "C" else "")


def _row(listing: Mapping, family: str) -> dict:
    """The listing in the form of :func:`.match_supply.bill`'s rows."""
    return {"supplier": "digikey", "family": family,
            "manufacturer": listing["manufacturer"], "source_pn": listing["digikey_pn"],
            "assembly_stock": listing["quantity_available"],
            "assembly_moq": listing["minimum_order_quantity"],
            "price_tiers": [{"qty_from": b["qty"], "unit_price": b["unit_price"]}
                            for b in listing["price_breaks"]],
            "product_url": listing["product_url"], "datasheet_url": listing["datasheet_url"]}


def _refused(listing: Mapping, figures: Mapping, known: bool, wanted: mt.Part,
             need: int) -> str | None:
    """Why a listing is left out, or ``None``."""
    table = listing["parameters"]
    size = str(table.get("Package / Case") or "")
    unlike = (figures["kind"] != wanted.kind
              or abs(figures["value_si"] / wanted.value_si - 1.0) > 0.005)
    enough = max(need, listing["minimum_order_quantity"] or 0)
    reasons = (
        ("another value", unlike),
        ("another size", ms.body_size(size) != "0402"
         or ("Metric" in size and "1005 Metric" not in size)),
        ("not enough in stock", listing["product_status"] != "Active"
         or not listing["price_breaks"] or (listing["quantity_available"] or 0) < enough),
        ("no tolerance listed", not known and figures["tolerance"] is None),
        ("not listed as high Q", not known and wanted.kind == "C"
         and not re.search(r"high q", str(table.get("Features")), re.IGNORECASE)),
        ("no Q or self-resonance listed", not known and wanted.kind == "L"
         and not (figures["q"] and figures["srf_hz"] and figures["q_hz"] < figures["srf_hz"])),
    )
    return next((why for why, so in reasons if so), None)


def _part(listing: Mapping, wanted: mt.Part, need: int, top_hz: float) -> mt.Part | str:
    """The listed part, or why it is left out."""
    table, kind, value = listing["parameters"], wanted.kind, wanted.value_si
    figures = listed_figures(table, listing["description"])
    known = series_row(listing["mpn"], figures) or {}
    why = _refused(listing, figures, bool(known), wanted, need)
    if why:
        return why
    about = {"mpn": listing["mpn"],
             "tolerance": tuple(known.get("tolerance") or figures["tolerance"])}
    if known:
        data = mpd.typical(kind, value, known["family"], row=_row(listing, known["family"]),
                           **about)
    elif kind == "C":
        data = mpd.typical(kind, value, row=_row(listing, "listed as high Q"), **about)
    else:
        family = str(table.get("Type") or "").lower() or "not listed"
        data = mpd.from_figures(
            value, **{k: figures[k] for k in ("q", "q_hz", "srf_hz", "dcr_ohm")},
            row=_row(listing, family), **about)
        if top_hz > _LOSS_KNOWN_TO_HZ:
            data = replace(data, note=data.note + _LOSS_NOTE)
    return wanted._replace(data=data)


def buyable(wanted: list[mt.Part], f_tops_hz: list, rig: mt.Rig, *, boards: int, slots: int,
            backend_factory: Callable | None = None) -> tuple[ms.Pools | None, str | None]:
    """``(pools, None)`` of DigiKey's parts of the ``wanted`` values, or ``(None, why it was
    not asked)``. ``ConnectionError`` when it was asked and no part came back."""
    backend = (backend_factory or DigiKeyBackend)()
    ok, why = backend.available()
    if not ok:
        return None, why

    def ask(p: mt.Part) -> tuple[list, dict]:
        return backend.search_parts(_question(p), limit=_ROWS, filter_request=_IN_STOCK)

    answers = [ask(p) for p in wanted[:1]]                   # alone: it fetches the token
    with ThreadPoolExecutor(_AT_ONCE) as pool:
        answers += pool.map(ask, wanted[1:])
    need = boards * slots
    parts: dict = {}
    left_out: dict = {}
    problems, read_at = [], []
    for p, (listings, meta) in zip(wanted, answers, strict=True):
        if meta.get("error"):
            problems.append(f"{p.label}: {meta['error']}")
        for listing in (x.to_dict() for x in listings):
            read_at.append(listing.get("retrieved_at") or "")
            got = _part(listing, p, need, max(f_tops_hz))
            if isinstance(got, str):
                left_out[got] = left_out.get(got, 0) + 1
            else:
                parts.setdefault(got.data.mpn, got)
    if not parts:
        msg = "; ".join(problems) or f"no part of the {len(wanted)} values has {need} in stock"
        raise ConnectionError(msg)
    return ms.pools_of(list(parts.values()), f_tops_hz, rig, boards, {
        "values_asked": [p.label for p in wanted], "part_numbers_in_stock": len(parts),
        "left_out": left_out, "fetched_at": min(filter(None, read_at), default=None),
        "problems": problems, "needed_of_each": need,
        "attribution": "Part data, price and stock: DigiKey"}), None
