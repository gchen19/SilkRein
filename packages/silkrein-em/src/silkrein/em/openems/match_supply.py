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
from dataclasses import replace
from pathlib import Path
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

__all__ = ["SUPPLIERS", "Pools", "bill", "body_size", "buyable", "code_of", "offers", "order_cost",
           "over_ordered", "own_part", "pools_of", "tolerance_text", "uses"]

SUPPLIERS = ("jlcpcb", "digikey", "mouser")
_DISTRIBUTORS = ("digikey", "mouser")
#: What an order may cost over the pieces it needs before the part is named.
_LEFT_OVER_USD = 1.0
_OWN_KEYS = ("mpn", "value", "s2p", "slot", "q", "q_hz", "srf_hz", "tolerance")


class Pools(NamedTuple):
    """The stocked parts, one per value: ``closest`` the tightest tolerance (wire-wound
    before multilayer and before a part known by its listed figures only), ``cheapest``
    the lowest price, its minimum order paid for."""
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


def _supply_row(known: Mapping, listing: Mapping) -> dict:
    return {**{k: listing.get(k) for k in ("lcsc", "assembly_stock", "assembly_moq",
                                           "price_tiers", "library_type", "preferred",
                                           "product_url", "datasheet_url", "package")},
            "supplier": "jlcpcb",
            "manufacturer": listing.get("manufacturer") or known.get("manufacturer"),
            "family": known.get("family")}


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
                    or (row["assembly_stock"] or 0) < max(need, row["assembly_moq"] or 0)):
                continue
            parts.append(_listed_part(known, row))
            n += 1
        read.append({"series": s.prefix, "manufacturer": s.maker, "family": s.family,
                     "part_numbers_in_stock": n, "fetched_at": got["fetched_at"]})
    if not parts:
        msg = "; ".join(problems) or f"no part of the known series has {need} in stock"
        raise ConnectionError(msg)
    return pools_of(parts, f_tops_hz, rig, boards,
                    {"supplier": "JLCPCB", "series": read, "problems": problems,
                     "needed_of_each": need})


def pools_of(parts: list, f_tops_hz: list, rig: mt.Rig, boards: int, about: dict) -> Pools:
    """The best of ``parts`` for each value, those too near their self-resonance left out
    and counted. ``ConnectionError`` when that leaves none: a network without parts is
    then no choice of anybody's (#1097)."""
    usable = mt.clear_of_resonance(parts, f_tops_hz, rig)
    if not usable:
        msg = f"all {len(parts)} parts in stock are too near their self-resonance for this band"
        raise ConnectionError(msg)
    if len(usable) < len(parts):
        about = {**about, "left_out": {**about.get("left_out", {}),
                                       "too near its self-resonance": len(parts) - len(usable)}}

    def one_a_value(rank: Callable) -> list:
        best: dict = {}
        for p in sorted(usable, key=rank):
            best.setdefault((p.kind, p.value_si), p)
        return sorted(best.values(), key=lambda p: (p.kind, p.value_si))

    def price(p: mt.Part) -> float:
        pieces = max(boards, p.data.row["assembly_moq"] or 0)
        return pieces * price_at(p.data.row, pieces) / boards

    def less_known(p: mt.Part) -> bool:
        return p.data.row["family"] == "multilayer" or p.data.basis != "typical"

    return Pools(one_a_value(lambda p: (less_known(p), _spread(p), price(p))),
                 one_a_value(lambda p: (price(p), _spread(p))), about)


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
    if "srf_hz" in out and "q" not in out and "s2p" not in out:
        msg = "own_parts srf_hz goes with q and q_hz; one without the other models no part"
        raise ValueError(msg)
    return out


def _same_mpn(a: object, b: object) -> bool:
    def bare(v: object) -> str:
        return re.sub(r"[^A-Z0-9]", "", str(v).upper())
    return bool(bare(a)) and bare(a) == bare(b)


def _at_jlcpcb(mpn: str, catalogue: JlcSeries) -> tuple[dict | None, str | None]:
    got = catalogue.search(mpn, stocked=False)
    row = next((r for r in got["rows"] if _same_mpn(r["mpn"], mpn)), None)
    why = got["error"] or ("not in JLCPCB's catalogue" if got["complete"] else
                           f"not among the first rows of the {got['total']} JLCPCB answered")
    return row, None if row else why


def _at_digikey(mpn: str) -> tuple[dict | None, str | None, str | None]:
    """``(figures, package, why not)`` DigiKey lists for exactly this part number.
    Mouser is not asked: its data may be shown and not used on in a design."""
    got = find_parts_all(mpn, sources=["digikey"], limit=5)
    hit = next((c for c in got.get("candidates") or [] if _same_mpn(c.get("mpn"), mpn)), None)
    if hit is None:
        said = [f"{name}: {row.get('error') or row.get('skipped') or 'no such part number'}"
                for name, row in (got.get("sources") or {}).items()]
        return None, None, "; ".join(said)
    table = hit.get("parameters") or {}
    return (listed_figures(table, str(hit.get("description") or "")),
            str(table.get("Package / Case") or "") or None, None)


def body_size(package: str) -> str | None:
    """The imperial size of a package text: ``01005`` of ``01005 (0402 Metric)``."""
    m = re.search(r"(?<!\d)\d{4,5}(?!\d)", package)
    return m[0] if m else None


class _Listed(NamedTuple):
    """What suppliers say about a part number."""
    known: dict             # the part number itself, decoded
    row: dict | None        # JLCPCB's listing
    figures: dict
    notes: list

    @property
    def source(self) -> dict:
        """What gives the kind and value: the part number before its listing."""
        return self.known or (self.figures if self.figures.get("value_si") else {})


def _look_up(mpn: str | None, suppliers: list, catalogue: JlcSeries | None) -> _Listed:
    if not mpn:
        return _Listed({}, None, {}, [])
    known, listing, figures, package = decode_mpn(mpn) or {}, None, {}, None
    notes: list[str] = []
    if "jlcpcb" in suppliers:
        listing, why = _at_jlcpcb(mpn, catalogue or JlcSeries())
        figures = listing["figures"] if listing else {}
        package = listing["package"] if listing else None
        notes += [f"{mpn}: {why}"] if why else []
    if not known and not figures.get("value_si") and "digikey" in suppliers:
        found, package, why = _at_digikey(mpn)
        figures = found or figures
        notes += [f"{mpn}: {why}"] if why else []
    if package and body_size(package) != "0402":
        notes.append(f"{mpn} is {package}: the pads are modelled for 0402")
    return _Listed(known, listing, figures, notes)


def _own_tolerance(text: object, kind: str) -> Tolerance:
    table = {"tolerance": text, **({"capacitance": "1pF"} if kind == "C"
                                   else {"inductance": "1nH"})}
    got = listed_figures(table)["tolerance"]
    if got is None:
        like = "±0.1 pF" if kind == "C" else "±0.1 nH"
        msg = f"own_parts tolerance is a text like {like!r} or '5 %', got {text!r}"
        raise ValueError(msg)
    return got


def _stated(text: str) -> mt.Part:
    part = mt.parse_part(text)
    if not part.counts:
        msg = f"own_parts value {text!r} is no inductor or capacitor"
        raise ValueError(msg)
    return part


def own_part(spec: object, *, need_hz: tuple[float, float], suppliers: list,
             catalogue: JlcSeries | None = None) -> tuple[mt.Part, str | None, list[str]]:
    """``(part, slot or None, notes)``. The value comes from ``value``, the part
    number, its listing or the ``.s2p``; the curve from the ``.s2p``, else the caller's
    figures, else the family, else the listing's figures. ``ValueError`` when none of
    them tells what the part is, or a figure given has no model."""
    spec = _own_spec(spec)
    mpn = str(spec.get("mpn") or "").strip() or None
    listed = _look_up(mpn, suppliers, catalogue)
    notes, source = list(listed.notes), listed.source
    stated = _stated(spec["value"]) if spec.get("value") else None
    kind = stated.kind if stated else source.get("kind")
    value = stated.value_si if stated else source.get("value_si")
    if stated and source and (source["kind"] != kind
                              or abs(source["value_si"] / value - 1.0) > 0.01):
        other = mt.make_part(source["kind"], source["value_si"]).label
        msg = f"{mpn} is {other} and not the {stated.label} given"
        raise ValueError(msg)
    if spec.get("s2p"):
        data = mpd.measured(spec["s2p"], kind=kind, value_si=value, need_hz=need_hz)
        if "q" in spec or "srf_hz" in spec:
            notes.append(f"{Path(spec['s2p']).name} describes the part; q and srf_hz are not used")
        value = data.value_si
    elif value is None:
        msg = (f"what {mpn} is could not be read ({'; '.join(notes) or 'no supplier asked'}): "
               "give its value, and its s2p if you have the maker's file")
        raise ValueError(msg)
    else:
        data = _modelled(kind, value, listed, {k: spec[k] for k in ("q", "q_hz", "srf_hz")
                                               if k in spec})
    kind = data.kind
    tolerance = (_own_tolerance(spec["tolerance"], kind) if spec.get("tolerance")
                 else listed.known.get("tolerance") or listed.figures.get("tolerance"))
    data = replace(data, value_si=value, mpn=mpn,
                   tolerance=tuple(tolerance) if tolerance else None,
                   row=_supply_row(listed.known, listed.row) if listed.row else None)
    shown = mt.make_part(kind, value if stated or source else float(f"{value:.3g}")).label
    return mt.Part(kind, value, shown, data=data), spec.get("slot"), notes


def _modelled(kind: str, value: float, listed: _Listed, given: Mapping) -> mpd.PartData:
    """The curve of a part without a file. The caller's figures describe the part; a
    listing's are a guaranteed minimum, so a known family goes before them."""
    if given and kind == "C":
        msg = "own_parts q and srf_hz describe an inductor; for a capacitor give its s2p"
        raise ValueError(msg)
    family = listed.known.get("family")
    figures = {**listed.figures, **given}
    if kind == "L" and figures.get("q") and (given or family is None):
        return mpd.from_figures(value, q=figures["q"], q_hz=figures["q_hz"],
                                srf_hz=figures.get("srf_hz"), dcr_ohm=figures.get("dcr_ohm"))
    return mpd.typical(kind, value, family)


# ---------------------------------------------------------------------------
# what it costs
# ---------------------------------------------------------------------------

def code_of(row: Mapping) -> str:
    """The supplier's own number of a part."""
    return row.get("lcsc") or row["source_pn"]


def uses(parts: list) -> dict[str, tuple[dict, int]]:
    """``{supplier's number: (its row, how many on a board)}`` of the parts that have one."""
    out: dict = {}
    for p in parts:
        row = p.data.row if p.counts and p.data else None
        if row:
            out[code_of(row)] = (row, out.get(code_of(row), (row, 0))[1] + 1)
    return out


def _priced(parts: list) -> bool:
    return all(p.data and p.data.row and p.data.row["price_tiers"] for p in parts if p.counts)


def _loading(rows: list) -> float:
    """JLCPCB's fee of every part not known to be free of it: an unknown type counts."""
    return EXTENDED_FEEDER_FEE_USD * sum(
        row.get("supplier") != "digikey" and row["library_type"] != "basic" and not row["preferred"]
        for row in rows)


def bill(parts: list, boards: int) -> dict:
    """Part cost per board at the price tier ``boards`` boards reach, JLCPCB's loading
    fee of an order (none on parts bought elsewhere), and :func:`order_cost`, which has
    both and the minimum orders in it; ``None`` where a part has no price."""
    if not _priced(parts):
        return {"parts_usd_per_board": None, "loading_fee_usd_per_order": None,
                "order_usd_per_board": None}
    used = uses(parts).values()
    return {"parts_usd_per_board": round(sum(n * price_at(row, boards * n) for row, n in used), 4),
            "loading_fee_usd_per_order": _loading([row for row, _n in used]),
            "order_usd_per_board": round(order_cost(parts, boards), 4)}


def order_cost(parts: list, boards: int) -> float | None:
    """What the parts of an order of ``boards`` cost, a board: the loading fee and
    the supplier's minimum quantity of each part in it. The figure to compare networks by."""
    if not _priced(parts):
        return None
    used = uses(parts).values()
    total = _loading([row for row, _n in used])
    for row, n in used:
        pieces = max(boards * n, row["assembly_moq"] or 0)
        total += pieces * price_at(row, pieces)
    return total / boards


def over_ordered(parts: list, boards: int) -> list[str]:
    """The parts whose minimum order leaves over ``_LEFT_OVER_USD`` of them unused."""
    names = {code_of(p.data.row): p.data.mpn for p in parts if p.counts and p.data and p.data.row}
    out = []
    for code, (row, n) in uses(parts).items():
        need, least = boards * n, row["assembly_moq"] or 0
        price = price_at(row, max(need, least))
        if price and (least - need) * price > _LEFT_OVER_USD:
            out.append(f"{names[code]}: the smallest order is {least} (${least * price:.2f}), "
                       f"{need} needed")
    return out


def offers(mpns: list[str], suppliers: list) -> tuple[dict, dict, list[str]]:
    """``({mpn: [offer]}, {supplier: why it was not asked}, [what failed])`` from DigiKey
    and Mouser, exact part numbers only."""
    asked = [s for s in _DISTRIBUTORS if s in suppliers]
    out: dict = {}
    skipped: dict = {}
    failed: list[str] = []
    for mpn in mpns:
        if not asked:
            break
        got = resolve_supply(mpn, sources=asked, limit=5)
        for name, row in got["sources"].items():
            if row.get("skipped"):
                skipped[name] = row["skipped"]
            elif row.get("error"):
                failed.append(f"{name} did not answer for {mpn}: {row['error']}")
        out[mpn] = [o for o in got["offers"] if _same_mpn(o.get("mpn"), mpn)]
        asked = [s for s in asked if s not in skipped]
    return out, skipped, failed


def tolerance_text(part: mt.Part) -> str | None:
    t = part.data.tolerance if part.data else None
    return Tolerance(*t).text(part.kind) if t else None
