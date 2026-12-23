"""#595 — what a whole solution costs, covers and reaches, and what is not known of it.

A total is a dict: ``value``, ``at_least`` (true where a part of it is unknown, so that the
real figure is that or more) and ``unknown``, the parts that make it so. A total in which
nothing is known has no value, and is never 0. The rules:

* **cost** Pieces of one part number are bought together, whatever they are for. The order
  is triage's (#579, #588): price breaks, minimum orders, one currency. ``cost_per_board`` is
  all the money divided by the boards; how much of it is for pieces left over stands apart.
* **area** is the sum of the parts' courtyard boxes, each drawn square to the board. No
  placement is this dense: the room between parts, the copper and the keep-outs come on top.
  Where a part has no footprint with a courtyard its outline counts, and the total is at
  least that.
* **height** is that of the tallest part. A height that is not said to be a maximum can be
  exceeded, so it makes the total a lower bound too.
* **stock** is in boards: how many the scarcest part is enough for. A part of unknown stock
  makes it *at most* that.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from silkrein.parts.footprints.triage_attributes import extract_fields
from silkrein.parts.footprints.triage_packages import normalize_package, package_size
from silkrein.parts.footprints.triage_size import Size, height_of, outline_of
from silkrein.parts.footprints.triage_units import tidy

from .bill import Line
from .choose import Prices, number_key
from .inputs import Spec


class Courtyard(NamedTuple):
    """A footprint's courtyard box in mm, or why there is none."""

    size: tuple[float, float] | None
    why: str = ""


#: ``(name) -> Courtyard`` for a footprint of the built-in catalogue or of KiCad's libraries.
#: The geometry is in ``silkrein-layout``, which this package may not import: the server
#: passes it in (``authoring/solution_area.py``).
CourtyardOf = Callable[[str], Courtyard]


@dataclass
class Total:
    value: float | None = None
    at_least: bool = False
    unknown: list[str] = field(default_factory=list)
    of: str = ""                    # the part that decides it, where one does

    def to_dict(self) -> dict:
        return {"value": self.value, "at_least": self.at_least,
                **({"part": self.of} if self.of else {}),
                **({"unknown": self.unknown} if self.unknown else {})}


@dataclass
class Purchase:
    """One part number, for all the places it is in."""

    part: dict
    per_board: int
    plan: dict
    lines: list[Line]
    boards_per_piece: float
    enough: float                   # boards; more need not be known

    @property
    def boards(self) -> int | None:
        """How many boards the stock is enough for. ``None`` where a vendor gives none and
        the others' is not enough, or no order of theirs covers the build."""
        if self.plan["stock_total"] is None:
            return None
        boards = math.floor(round(self.plan["stock_total"] * self.boards_per_piece, 6))
        unknown = self.plan["stock_unknown_at"] and not (
            self.plan["covered"] and boards >= self.enough)
        return None if unknown else boards

    @property
    def money(self) -> float | None:
        """All of the order, for the whole build."""
        if self.plan["cost_per_board"] is None:
            return None
        return sum(o["qty"] * o["unit_price"] for o in self.plan["orders"])


@dataclass
class LineSize:
    area: float | None
    exact: bool                     # a courtyard, and not only an outline
    area_from: str
    height: Size


@dataclass
class Totals:
    cost: Total
    leftover_per_board: float | None
    build_cost: Total
    leftover_cost: float | None
    area: Total
    height: Total
    count: Total
    stock: Total                    # ``at_least`` here reads "at most"
    single_source: list[str]
    sources_unknown: list[str]
    purchases: list[Purchase]
    sizes: list[LineSize]           # one per line

    def metric(self, name: str) -> Total:
        return {"cost_per_board": self.cost, "area_mm2": self.area, "height_mm": self.height,
                "part_count": self.count, "stock_boards": self.stock}[name]


# --- buying -----------------------------------------------------------------

def purchase_of(records: list[dict], per_board: int, spec: Spec, prices: Prices,
                lines: list[Line] | None = None) -> Purchase:
    """One order for ``per_board`` pieces a board of the part that ``records`` are of."""
    # two records of one part: the fuller one, in an order nobody's list can change
    part = max(records, key=lambda p: (len(p), json.dumps(p, sort_keys=True, default=str)))
    plan = prices.plan(part, per_board)
    return Purchase(part, per_board, plan, lines or [], spec.build.boards / plan["need"],
                    max(spec.build.boards, spec.limits["stock_boards"]))


def _purchases(lines: list[Line], spec: Spec, prices: Prices) -> list[Purchase]:
    groups: dict[str, list[Line]] = {}
    for x in lines:
        if x.part and x.state == "part":
            groups.setdefault(number_key(x.part), []).append(x)
    return [purchase_of([x.part for x in some], sum(x.qty for x in some), spec, prices, some)
            for some in groups.values()]


def _cost(lines: list[Line], purchases: list[Purchase], spec: Spec) -> dict:
    boards = spec.build.boards
    missing = [x.name for x in lines if x.state != "part"]
    money = leftover = 0.0
    known = False
    for p in purchases:
        if p.money is None:
            missing.append(p.lines[0].name)
            continue
        known = True
        money += p.money
        leftover += p.plan["leftover_cost"]
    if not known:
        return {"cost": Total(None, True, missing), "leftover_per_board": None,
                "build_cost": Total(None, True, missing), "leftover_cost": None}
    return {"cost": Total(tidy(round(money / boards, 6)), bool(missing), missing),
            "leftover_per_board": round(leftover / boards, 6),
            "build_cost": Total(round(money, 4), bool(missing), missing),
            "leftover_cost": round(leftover, 4)}


def _stock(lines: list[Line], purchases: list[Purchase]) -> Total:
    unknown = [x.name for x in lines if x.state != "part"]
    known = []
    for p in purchases:
        if p.boards is None:
            unknown.append(p.lines[0].name)
        else:
            known.append((p.boards, p.lines[0].name))
    if not known:
        return Total(None, True, unknown)
    boards, name = min(known)
    return Total(boards, bool(unknown), unknown, name)


def distributors(p: Purchase) -> set[str]:
    """Who offers the part, by the data given. A record that names no vendor names none."""
    offers = p.part.get("vendor_offers") or [p.part]
    named = {str(o.get("source") or "") for o in offers if isinstance(o, dict)
             and not o.get("id_only")} | {str(s) for s in p.part.get("sources") or ()}
    return named - {""}


# --- size -------------------------------------------------------------------

def _footprint_names(part: dict, given: dict) -> tuple[str | None, str | None]:
    """``(the footprint somebody states, the one that the package's name fixes)``."""
    stated = given.get("footprint") or part.get("footprint")
    if isinstance(stated, str) and stated.strip():
        return stated.strip(), None
    package = _package(part)
    size, name = package_size(package), normalize_package(package)
    # a name with several bodies, or with only a usual one, fixes no footprint. The short name
    # drops the body's width: a wide SOIC-16 does not go on the footprint of the narrow one
    return None, name if size.source == "table" and package_size(name) == size else None


def _package(part: dict) -> str | None:
    fields = extract_fields("mlcc", part) if part else {}
    return fields.get("package_raw") or fields.get("package")


def area_of(part: dict, given: dict, courtyard: CourtyardOf | None,
            ) -> tuple[float | None, bool, str]:
    """``(mm², is it a courtyard?, where it is from)`` for one part. ``given`` is what the
    caller says beside its record."""
    own = given.get("courtyard_mm2") or part.get("courtyard_mm2")
    if own is not None:
        return float(own), True, "as given"
    stated, implied = _footprint_names(part, given)
    why = "no footprint is given"
    for name in (stated, implied):
        if name and courtyard:
            got = courtyard(name)
            if got.size:
                how = f"courtyard of {name}" + ("" if stated else ", by the package's name")
                return tidy(got.size[0] * got.size[1]), True, how
            why = got.why if stated else why
    outline = outline_of(part, _package(part))
    if outline.value is None:
        return None, False, f"{why}; {outline.note}"
    return outline.value, False, f"only its outline: {why}"


def height_in(part: dict | None, given: dict) -> Size:
    """The height of a part in its place. ``given`` is what the caller says beside it."""
    own = given.get("height_mm")
    if own is not None:
        return Size(float(own), "caller", True, "as given")
    if not part:
        return Size(None, "unknown", False, "no part is chosen")
    return height_of(part)


def _sizes(lines: list[Line], courtyard: CourtyardOf | None) -> list[LineSize]:
    out = []
    for x in lines:
        area, exact, how = area_of(x.part or {}, x.given, courtyard)
        out.append(LineSize(area, exact, how, height_in(x.part, x.given)))
    return out


def _area_total(lines: list[Line], sizes: list[LineSize]) -> Total:
    unknown = [x.name for x, s in zip(lines, sizes, strict=True) if not s.exact]
    known = [x.qty * s.area for x, s in zip(lines, sizes, strict=True) if s.area is not None]
    return Total(tidy(round(sum(known), 3)) if known else None, bool(unknown), unknown)


def _height_total(lines: list[Line], sizes: list[LineSize]) -> Total:
    unknown = [x.name for x, s in zip(lines, sizes, strict=True)
               if s.height.value is None or not s.height.at_most]
    known = [(s.height.value, x.name) for x, s in zip(lines, sizes, strict=True)
             if s.height.value is not None]
    if not known:
        return Total(None, True, unknown)
    top, name = max(known)
    return Total(top, bool(unknown), unknown, name)


def total_up(lines: list[Line], spec: Spec, prices: Prices,
             courtyard: CourtyardOf | None) -> Totals:
    purchases, sizes = _purchases(lines, spec, prices), _sizes(lines, courtyard)
    unsure = [x.name for x in lines if x.state == "unsure" or not x.counted]
    made = {p.lines[0].name: distributors(p) for p in purchases}
    totals = Totals(
        **_cost(lines, purchases, spec), area=_area_total(lines, sizes),
        height=_height_total(lines, sizes),
        count=Total(sum(x.qty for x in lines if x.state != "unsure"), bool(unsure), unsure),
        stock=_stock(lines, purchases),
        single_source=[n for n, who in made.items() if len(who) == 1],
        sources_unknown=[n for n, who in made.items() if not who]
        + [x.name for x in lines if x.state != "part"],
        purchases=purchases, sizes=sizes)
    for name in ("cost", "build_cost", "area", "height", "count", "stock"):
        t = getattr(totals, name)
        setattr(totals, name, replace(t, unknown=list(dict.fromkeys(t.unknown))))
    return totals


__all__ = ["Courtyard", "CourtyardOf", "LineSize", "Purchase", "Total", "Totals", "area_of",
           "distributors", "height_in", "purchase_of", "total_up"]
