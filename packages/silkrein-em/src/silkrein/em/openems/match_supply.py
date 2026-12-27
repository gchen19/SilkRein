"""Matching parts that can be ordered, and the ones a user brings.

:func:`buyable` reads the RF series of :data:`~silkrein.parts.footprints.rf_series.SERIES`
from JLCPCB's catalogue and turns the stocked rows into
:class:`~.match_tuner.Part` s with their own curve, tolerance and price.
:func:`own_part` does the same for one part somebody names, by part number, by the
maker's ``.s2p`` or by its figures. :func:`offers` asks DigiKey and Mouser about the
few part numbers an answer ends up with.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from typing import NamedTuple

from silkrein.parts.footprints.jlc_catalog import EXTENDED_FEEDER_FEE_USD
from silkrein.parts.footprints.jlc_series import JlcSeries, price_at
from silkrein.parts.footprints.rf_series import (
    SERIES,
    Tolerance,
    decode_mpn,
    listed_figures,
    series_row,
)
from silkrein.parts.footprints.supply import find_parts_all, resolve_supply

from . import match_part_data as mpd
from . import match_tuner as mt

__all__ = ["SUPPLIERS", "Pools", "bill", "buyable", "offers", "order_cost", "own_part", "tolerance_text"]

SUPPLIERS = ("jlcpcb", "digikey", "mouser")
_DISTRIBUTORS = ("digikey", "mouser")
#: Neighbouring values closer than this do not both enter a search: 0.1 pF steps at
#: 5 pF are inside the parts' own tolerance.
_STEP = 1.04
_OWN_KEYS = ("mpn", "value", "s2p", "slot", "q", "q_hz", "srf_hz", "tolerance")


class Pools(NamedTuple):
    """The stocked parts, one per value: ``closest`` the tightest tolerance (wire-wound
    before multilayer), ``cheapest`` the lowest price."""
    closest: list
    cheapest: list
    about: dict


def _spread(part: mt.Part) -> float:
    pct, fixed = part.data.tolerance
    return max(pct / 100.0, fixed / part.value_si)


def _listed_part(known: Mapping, listing: Mapping | None) -> mt.Part:
    """A part of a decoded series: its family's typical curve, its own tolerance."""
    data = mpd.typical(known["kind"], known["value_si"], known["family"], mpn=known["mpn"],
                       tolerance=tuple(known["tolerance"]),
                       row=_supply_row(known, listing) if listing else None)
    return mt.make_part(known["kind"], known["value_si"])._replace(data=data)


def order_cost(parts: list, boards: int) -> float | None:
    """What the parts of one board cost in an order of ``boards``, its share of
    JLCPCB's loading fee in it: the figure to compare two networks by."""
    cost = bill(parts, boards)
    if cost["parts_usd_per_board"] is None:
        return None
    return cost["parts_usd_per_board"] + cost["loading_fee_usd_per_order"] / boards


def _supply_row(known: Mapping, listing: Mapping) -> dict:
    return {**{k: listing.get(k) for k in ("lcsc", "assembly_stock", "assembly_moq",
                                           "price_tiers", "library_type", "preferred",
                                           "product_url", "datasheet_url", "package")},
            "manufacturer": listing.get("manufacturer") or known.get("manufacturer"),
            "family": known.get("family")}


def _thinned(parts: list) -> list:
    out: list = []
    for p in sorted(parts, key=lambda p: (p.kind, p.value_si)):
        if out and out[-1].kind == p.kind and p.value_si < out[-1].value_si * _STEP:
            continue
        out.append(p)
    return out


def buyable(f_tops_hz: list, rig: mt.Rig, *, boards: int, slots: int,
            catalogue: JlcSeries | None = None) -> Pools:
    """The stocked parts of every known series, enough of each to fill every slot of
    ``boards`` boards. ``about`` says when they were read and what is missing;
    ``ConnectionError`` when no inductor and no capacitor could be read."""
    catalogue = catalogue or JlcSeries()
    need = boards * slots
    parts, read, problems = [], [], []
    for s in SERIES:
        got = catalogue.search(s.prefix, package=s.package)
        if got["error"]:
            problems.append(f"{s.prefix}: {got['error']}")
        elif not got["complete"]:
            problems.append(f"{s.prefix}: {len(got['rows'])} of {got['total']} rows read")
        n = 0
        for row in got["rows"]:
            known = series_row(row["mpn"], row["figures"])
            if (known is None or row["package"] != s.package or not row["price_tiers"]
                    or (row["assembly_stock"] or 0) < need):
                continue
            parts.append(_listed_part(known, row))
            n += 1
        read.append({"series": s.prefix, "manufacturer": s.maker, "family": s.family,
                     "part_numbers_in_stock": n, "fetched_at": got["fetched_at"]})
    if not parts:
        msg = "; ".join(problems) or f"no part of the known series has {need} in stock"
        raise ConnectionError(msg)
    usable = mt.clear_of_resonance(parts, f_tops_hz, rig)

    def one_a_value(rank: Callable) -> list:
        best: dict = {}
        for p in sorted(usable, key=rank):
            best.setdefault((p.kind, p.value_si), p)
        return _thinned(list(best.values()))

    def price(p: mt.Part) -> float:
        return price_at(p.data.row, boards)

    closest = one_a_value(lambda p: (p.data.row["family"] == "multilayer", _spread(p), price(p)))
    cheapest = one_a_value(lambda p: (price(p), _spread(p)))
    return Pools(closest, cheapest, {"supplier": "JLCPCB", "series": read, "problems": problems,
                                     "needed_of_each": need})


# ---------------------------------------------------------------------------
# a part the user brings
# ---------------------------------------------------------------------------

def _figure(spec: Mapping, key: str) -> float | None:
    v = spec.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < math.inf:
        msg = f"own_parts {key} is a positive number, got {v!r}"
        raise ValueError(msg)
    return float(v)


def _own_spec(spec: object) -> dict:
    if isinstance(spec, str):
        spec = {"mpn": spec}
    if not isinstance(spec, dict):
        msg = f"a part in own_parts is a part number or a dict, got {type(spec).__name__}"
        raise TypeError(msg)
    unknown = sorted(str(k) for k in spec if k not in _OWN_KEYS)
    if unknown:
        msg = f"own_parts has unknown key(s) {', '.join(unknown)}; it takes {', '.join(_OWN_KEYS)}"
        raise ValueError(msg)
    for key in ("mpn", "value", "s2p", "slot"):
        if spec.get(key) is not None and not (isinstance(spec[key], str) and spec[key].strip()):
            msg = f"own_parts {key} is a text, got {spec[key]!r}"
            raise TypeError(msg)
    if not any(spec.get(k) for k in ("mpn", "value", "s2p")):
        msg = "a part in own_parts needs mpn, value or s2p"
        raise ValueError(msg)
    out = {k: v for k, v in spec.items() if v is not None}
    out.update({k: _figure(spec, k) for k in ("q", "q_hz", "srf_hz") if spec.get(k) is not None})
    if ("q" in out) != ("q_hz" in out):
        msg = "own_parts q goes with q_hz, the frequency it is stated at"
        raise ValueError(msg)
    return out


def _same_mpn(a: object, b: object) -> bool:
    def bare(v: object) -> str:
        return re.sub(r"[^A-Z0-9]", "", str(v).upper())
    return bool(bare(a)) and bare(a) == bare(b)


def _at_jlcpcb(mpn: str, catalogue: JlcSeries) -> tuple[dict | None, str | None]:
    got = catalogue.search(mpn, stocked=False)
    row = next((r for r in got["rows"] if _same_mpn(r["mpn"], mpn)), None)
    return row, None if row else (got["error"] or "not in JLCPCB's catalogue")


def _at_digikey(mpn: str) -> tuple[dict | None, str | None]:
    """The figures DigiKey lists for exactly this part number. Mouser is not asked:
    its data may be shown and not used on in a design."""
    got = find_parts_all(mpn, sources=["digikey"], limit=5)
    hit = next((c for c in got.get("candidates") or [] if _same_mpn(c.get("mpn"), mpn)), None)
    if hit is None:
        said = [f"{name}: {row.get('error') or row.get('skipped') or 'no such part number'}"
                for name, row in (got.get("sources") or {}).items()]
        return None, "; ".join(said)
    return listed_figures(hit.get("parameters") or {}, str(hit.get("description") or "")), None


def own_part(spec: object, *, need_hz: tuple[float, float], suppliers: list,
             catalogue: JlcSeries | None = None) -> tuple[mt.Part, str | None, list[str]]:
    """``(part, slot or None, notes)``. The value comes from ``value``, the part
    number, its listing or the ``.s2p``; the curve from the ``.s2p``, else the figures,
    else the family. ``ValueError`` when none of them tells what the part is."""
    spec = _own_spec(spec)
    mpn = str(spec.get("mpn") or "").strip() or None
    name = mpn or spec.get("value") or "the part"
    notes: list[str] = []
    known = decode_mpn(mpn) if mpn else None
    listing, figures = None, {}
    if mpn and "jlcpcb" in suppliers:
        listing, why = _at_jlcpcb(mpn, catalogue or JlcSeries())
        figures = listing["figures"] if listing else {}
        notes += [f"{mpn}: {why}"] if why else []
        if listing and listing["package"] and listing["package"] != "0402":
            notes.append(f"{mpn} is {listing['package']}: the pads are modelled for 0402")
    if mpn and known is None and not figures.get("value_si") and "digikey" in suppliers:
        found, why = _at_digikey(mpn)
        figures = found or figures
        notes += [f"{mpn}: {why}"] if why else []
    stated = mt.parse_part(spec["value"]) if spec.get("value") else None
    if stated is not None and not stated.counts:
        msg = f"own_parts value {spec['value']!r} is no inductor or capacitor"
        raise ValueError(msg)
    source = known or (figures if figures.get("value_si") else {})
    kind = stated.kind if stated else source.get("kind")
    value = stated.value_si if stated else source.get("value_si")
    if stated and source and (source["kind"] != kind
                              or abs(source["value_si"] / value - 1.0) > 0.01):
        other = mt.make_part(source["kind"], source["value_si"]).label
        msg = f"{mpn} is {other} and not the {stated.label} given"
        raise ValueError(msg)
    given = (listed_figures({"tolerance": spec["tolerance"], "inductance": "1nH"}
                            if kind != "C" else {"tolerance": spec["tolerance"],
                                                 "capacitance": "1pF"})["tolerance"]
             if spec.get("tolerance") else None)
    if spec.get("tolerance") and given is None:
        msg = f"own_parts tolerance is a text like '±0.1 nH' or '5 %', got {spec['tolerance']!r}"
        raise ValueError(msg)
    tolerance = given or (known or {}).get("tolerance") or figures.get("tolerance")
    about = {"mpn": mpn, "tolerance": tuple(tolerance) if tolerance else None,
             "row": _supply_row(known or {}, listing) if listing else None}
    if spec.get("s2p"):
        data = mpd.measured(spec["s2p"], kind=kind, value_si=value, need_hz=need_hz, **about)
        kind, value = data.kind, data.value_si
    elif value is None:
        msg = (f"what {name} is could not be read ({'; '.join(notes) or 'no supplier asked'}): "
               "give its value, and its s2p if you have the maker's file")
        raise ValueError(msg)
    else:
        data = _from_listing(kind, value, {**figures, **{k: spec[k] for k in
                                                         ("q", "q_hz", "srf_hz") if k in spec}},
                             (known or {}).get("family"), about)
    part = mt.make_part(kind, float(f"{value:.3g}") if stated is None and not source else value)
    return part._replace(value_si=value, data=data), spec.get("slot"), notes


def _from_listing(kind: str, value: float, figures: Mapping, family: str | None,
                  about: dict) -> mpd.PartData:
    if kind == "L" and family is None and figures.get("q"):
        return mpd.from_figures(value, q=figures["q"], q_hz=figures["q_hz"],
                                srf_hz=figures.get("srf_hz"), dcr_ohm=figures.get("dcr_ohm"),
                                **about)
    return mpd.typical(kind, value, family, **about)


# ---------------------------------------------------------------------------
# what it costs
# ---------------------------------------------------------------------------

def bill(parts: list, boards: int) -> dict:
    """Part cost per board at the price tier ``boards`` boards reach, and JLCPCB's
    loading fee of an order; ``None`` where a part has no JLCPCB price."""
    fitted = [p for p in parts if p.counts]
    count: dict = {}
    for p in fitted:
        count[id(p.data)] = count.get(id(p.data), 0) + 1
    if any(p.data is None or p.data.row is None or not p.data.row["price_tiers"]
           for p in fitted):
        return {"parts_usd_per_board": None, "loading_fee_usd_per_order": None}
    each = {id(p.data): price_at(p.data.row, boards * count[id(p.data)]) for p in fitted}
    extended = {p.data.row["lcsc"] for p in fitted
                if p.data.row["library_type"] == "extended" and not p.data.row["preferred"]}
    return {"parts_usd_per_board": round(sum(each[id(p.data)] for p in fitted), 4),
            "loading_fee_usd_per_order": len(extended) * EXTENDED_FEEDER_FEE_USD}


def offers(mpns: list[str], suppliers: list) -> tuple[dict, dict]:
    """``({mpn: [offer]}, {supplier: why it was not asked})`` from DigiKey and Mouser,
    exact part numbers only."""
    asked = [s for s in _DISTRIBUTORS if s in suppliers]
    out: dict = {}
    skipped: dict = {}
    for mpn in mpns:
        if not asked:
            break
        got = resolve_supply(mpn, sources=asked, limit=5)
        for name, row in got["sources"].items():
            if row.get("skipped") or row.get("error"):
                skipped[name] = row.get("skipped") or row["error"]
        out[mpn] = [o for o in got["offers"] if _same_mpn(o.get("mpn"), mpn)]
        asked = [s for s in asked if "skipped" not in got["sources"].get(s, {})]
    return out, skipped


def tolerance_text(part: mt.Part) -> str | None:
    t = part.data.tolerance if part.data else None
    return Tolerance(*t).text(part.kind) if t else None
