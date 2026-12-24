"""#595 — compared solutions as data, ``kicad_mcp.solution_comparison/1``.

:func:`build_model` has the shape of the part comparison of #597, so its page and its CSV show
it: a column for each solution, rows for the limits, the totals, what the sizing found and
each part. ``solutions`` in it are the full parts lists.
"""
from __future__ import annotations

from typing import Any

from silkrein.parts.footprints.compare.cells import word_cell
from silkrein.parts.footprints.compare.model import _link
from silkrein.parts.footprints.compare.supply_cells import supply_dates, undated
from silkrein.parts.footprints.compare.words import UNKNOWN, listed, number, sentence
from silkrein.parts.footprints.supply_dates import now_utc

from .bill import NAMES, Line
from .inputs import ROLES, Spec
from .totals import LineSize, Total, distributors
from .verdict import (
    WORDS,
    Solution,
    by_default,
    figure,
    leader,
    level_with,
    ranks,
    said,
    why_after,
)

SCHEMA = "kicad_mcp.solution_comparison/1"
AREA_NOTE = ("The area is the sum of the parts' own courtyards. It is not the area the solution "
             "takes on a board: the room between parts, copper and keep-outs come on top.")
_STATES = {"part": "", "wanted": "needed, no part chosen",
           "unsure": "not known whether it is needed"}


# --- one solution as data ---------------------------------------------------

def _line(s: Solution, x: Line, size: LineSize) -> dict:
    p = next((p for p in s.totals.purchases if x in p.lines), None)
    out: dict[str, Any] = {
        "role": x.role, "ref": x.ref, "qty": x.qty, "from": x.source, "state": x.state,
        "mpn": x.part["mpn"] if x.part else None, "value": x.value or None,
        "area_mm2": {"value": size.area, "at_least": not size.exact, "from": size.area_from},
        "height_mm": {"value": size.height.value, "at_least": not size.height.at_most,
                      "from": size.height.note}}
    if p is not None:
        out["purchase"] = {k: p.plan[k] for k in (
            "need", "buy_qty", "unit_price", "leftover_qty", "leftover_cost", "stock_total",
            "orders", "price_unknown_at", "stock_unknown_at")}
        out["purchase"]["for_all_places_of_this_part"] = len(p.lines) > 1
        out["distributors"] = sorted(distributors(p))
    if x.search:
        out["search"] = x.search
    if x.notes:
        out["notes"] = list(dict.fromkeys(x.notes))
    return out


def sizing(s: Solution) -> dict:
    """What the parts were sized by, in base units."""
    if s.stage is None:
        return {"why_none": s.needs.why}
    out: dict[str, Any] = {"lowest_frequency_hz": s.stage.f_low,
                           "frequency_from": s.needs.frequency_from}
    c = s.coil
    if c is not None:
        out.update(inductance_h=c.nominal, lowest_inductance_h=c.low, ripple_current_a=c.ripple,
                   peak_current_a=c.peak, rms_current_a=c.rms,
                   mean_current_a=s.stage.mean)
    return {k: float(f"{v:.5g}") if isinstance(v, float) else v for k, v in out.items()}


def _total(t: Total, *, most: bool = False) -> dict:
    d = t.to_dict()
    if most:
        d["at_most"] = d.pop("at_least")
    return d


def solution_dict(s: Solution, rank: int | None) -> dict:
    t = s.totals
    return {
        "name": s.name, "kind": s.candidate.kind, "mpn": s.candidate.part["mpn"],
        "status": s.status, "rank": rank,
        "totals": {
            "currency": s.currency, "cost_per_board": _total(t.cost),
            "of_which_leftover_per_board": t.leftover_per_board,
            "build_cost": _total(t.build_cost), "of_which_leftover": t.leftover_cost,
            "area_mm2": _total(t.area), "height_mm": _total(t.height),
            "part_count": _total(t.count), "stock_boards": _total(t.stock, most=True),
            "single_source": {"parts": t.single_source, "not_known_for": t.sources_unknown}},
        "limits": [{"metric": c.metric, "limit": c.limit, "status": c.status, "text": c.text}
                   for c in s.checks],
        "fails": s.failures(), "not_shown": s.unshown(),
        "assumed": list(dict.fromkeys(s.findings.assumed)),
        "notes": list(dict.fromkeys(s.findings.notes)), "sizing": sizing(s),
        "parts": [_line(s, x, z) for x, z in zip(s.lines, t.sizes, strict=True)]}


# --- the table --------------------------------------------------------------

def _total_cell(s: Solution, metric: str, t: Total, *notes: str, status: bool = True) -> dict:
    checks = [c for c in s.checks if c.metric == metric] if status else []
    lacks = [f"not known for {listed(t.unknown)}"] if t.unknown else []
    if t.value is None:
        cell = word_cell(UNKNOWN, *lacks, *notes)
    else:
        unit = {"cost_per_board": s.currency, "area_mm2": "mm2", "height_mm": "mm"}.get(
            metric, "")
        cell = {"text": said(metric, t, s.currency), "state": "value", "number": t.value,
                "unit": unit, "notes": [*lacks, *notes]}
    if checks:
        cell["status"] = checks[0].status
        if checks[0].status == "fails":
            cell["notes"].insert(0, checks[0].text)
    return cell


def _main_rows(solutions: list[Solution], spec: Spec) -> list[dict]:
    """The totals, each with its limit."""
    def of(s: Solution, metric: str) -> dict:
        t = s.totals.metric(metric)
        note = ""
        if metric == "cost_per_board" and s.totals.leftover_per_board:
            note = (f"{figure(metric, s.totals.leftover_per_board, s.currency)} of it is for "
                    f"pieces left over from minimum orders")
        elif metric in ("height_mm", "stock_boards") and t.of:
            note = f"the {'tallest' if metric == 'height_mm' else 'scarcest'} part is {t.of}"
        return _total_cell(s, metric, t, *([note] if note else []))

    rows = []
    for metric, name in WORDS.items():
        limit = spec.limits.get(metric)
        asked = None if limit is None else (
            ("≥ " if metric == "stock_boards" else "≤ ")
            + figure(metric, limit, solutions[0].currency))
        rows.append({"group": "Totals", "field": metric, "label": name.capitalize(),
                     "asked": asked, "cells": [of(s, metric) for s in solutions]})
    build = [_total_cell(s, "cost_per_board", s.totals.build_cost, *(
        [f"{s.totals.leftover_cost:.2f} {s.currency} of it is left over"]
        if s.totals.leftover_cost else []), status=False) for s in solutions]
    rows.insert(1, {"group": "Totals", "field": None, "label": f"Whole build, "
                    f"{spec.build.boards:,} boards", "cells": build})
    rows.append({"group": "Totals", "field": None, "label": "Parts with one distributor",
                 "cells": [_single(s) for s in solutions]})
    return rows


def _single(s: Solution) -> dict:
    t = s.totals
    notes = [f"not known for {listed(t.sources_unknown)}"] if t.sources_unknown else []
    if not t.single_source and t.sources_unknown:
        return word_cell(UNKNOWN, *notes)
    return {"text": listed(t.single_source) if t.single_source else "none", "state": "value",
            "notes": [*notes, "counts the distributors in the data given, not all there are"]}


def _words(*texts: str) -> dict:
    return {"text": "; ".join(t for t in texts if t), "state": "value", "notes": []}


def _design_rows(solutions: list[Solution]) -> list[dict]:
    """What the sizing found for the switching stage."""
    def cell(s: Solution, name: str, unit: str) -> dict:
        got = sizing(s)
        if name not in got:
            return word_cell(UNKNOWN if s.candidate.kind != "ldo" else "none",
                             got.get("why_none") or "the inductance is not known")
        return {"text": number(got[name], unit), "state": "value", "number": got[name],
                "unit": unit, "from": "computed", "notes": []}

    if all(s.stage is None for s in solutions):
        return []
    return [{"group": "Switching stage, worst case", "field": None, "label": label,
             "cells": [cell(s, name, unit) for s in solutions]} for label, name, unit in (
        ("Lowest frequency", "lowest_frequency_hz", "Hz"),
        ("Lowest inductance", "lowest_inductance_h", "H"),
        ("Ripple current", "ripple_current_a", "A"),
        ("Peak inductor current", "peak_current_a", "A"),
        ("Rms inductor current", "rms_current_a", "A"))]


def _part_text(x: Line, size: LineSize) -> tuple[str, list[str]]:
    count = f"{x.qty} x " if x.qty > 1 else ""
    what = str(x.part["mpn"]) if x.part else x.value or _STATES[x.state]
    high = size.height
    dims = [f"{size.area:.3g} mm² each" + ("" if size.exact else ", outline only")
            if size.area is not None else "area unknown",
            f"{high.value:g} mm high" + ("" if high.at_most else ", not said to be a maximum")
            if high.value is not None else "height unknown"]
    text = f"{count}{what}" + (f" ({x.value})" if x.part and x.value else "")
    return text, [_STATES[x.state] if not x.part and x.value else "", "; ".join(dims), *x.notes]


def _part_cell(s: Solution, role: str) -> dict:
    found = [(x, z) for x, z in zip(s.lines, s.totals.sizes, strict=True) if x.role == role]
    if not found:
        if role in s.candidate.internal:
            return _words("inside the part")
        return _words("not needed" if role in s.candidate.not_needed else "none")
    texts, notes = [], []
    for x, z in found:
        text, more = _part_text(x, z)
        texts.append(text)
        notes += [f"{x.ref or text}: {n}" if len(found) > 1 else n for n in more if n]
    sure = any(x.state != "unsure" for x, _ in found)
    return {"text": "; ".join(texts) if sure else UNKNOWN, "state": "value" if sure else UNKNOWN,
            "from": listed(list(dict.fromkeys(x.source for x, _ in found))), "notes": notes}


def _part_rows(solutions: list[Solution]) -> list[dict]:
    present = {x.role for s in solutions for x in s.lines}
    return [{"group": "Parts", "field": None, "label": NAMES[role],
             "cells": [_part_cell(s, role) for s in solutions]}
            for role in ("regulator", *ROLES) if role in present]


# --- the whole --------------------------------------------------------------

def _verdict(ordered: list[Solution], spec: Spec) -> dict:
    best, why = leader(ordered, spec.priorities)
    notes = [sentence(AREA_NOTE)]
    if best is None:
        none = all(s.status == "fails" for s in ordered)
        return {"state": "none" if none else "several", "best": [], "headline": why,
                "notes": notes}
    if best.status == "meets":
        state, head = "meets", f"{best.name} is the first choice and meets everything asked."
    else:
        state = "marginal"
        head = f"{best.name} ranks first, but nothing here shows that it meets everything asked."
        notes = [*(sentence(t) for t in best.unshown()), *notes]
    if level := level_with(best, ordered, spec.priorities):
        head = f"{head} {level}"
    more, settle = by_default(best, ordered, spec.priorities)
    if more:
        head = f"{head} {more}"
        notes = [sentence(settle), *notes]
    notes = [*(sentence(t) for t in (*best.findings.unasked, *best.findings.left_out)),
             *notes]
    if best.findings.assumed:
        notes.append(sentence(f"The sizing of {best.name} assumes "
                              f"{listed(list(dict.fromkeys(best.findings.assumed)))}"))
    return {"state": state, "best": [best.name], "headline": head, "notes": notes}


def _missing(s: Solution) -> list[str]:
    """What to find for a solution that is not complete."""
    out = []
    for x in s.lines:
        if x.state == "wanted":
            what = "; ".join(t for t in (x.value, *x.notes[:1]) if t)
            out.append(sentence(f"Choose a part for the {x.name}" + (f": {what}" if what else "")))
        elif x.state == "unsure":
            out.append(sentence(f"Find out whether it needs the {x.name}"))
    return list(dict.fromkeys(out))


def _head(s: Solution, first: Solution | None, rank: int | None, spec: Spec) -> dict:
    c = s.candidate.part
    links = {k: u for k, u in (("datasheet", _link(c.get("datasheet_url"))),
                               ("product page", _link(c.get("product_url")))) if u}
    best = first is s
    why = [] if best else why_after(first, s, spec.priorities) if first else [
        sentence(t) for t in (*s.failures(), *s.unshown())]
    return {"mpn": s.name, "manufacturer": c.get("manufacturer"), "status": s.status,
            "rank": rank, "best": best, "why": why, "change": _missing(s),
            "meets": [c.text for c in s.checks if c.status == "meets"], "links": links}


def _requirement(spec: Spec) -> dict:
    return {**{k: v for k, v in spec.stated.items() if v is not None},
            "build": spec.build.to_dict()}


def build_model(ordered: list[Solution], spec: Spec, *, title: str, withheld: bool) -> dict:
    place = ranks(ordered, spec.priorities)
    first, _ = leader(ordered, spec.priorities)
    # the price and stock dates of every part on a list, each once
    entries = [{"listing": p.part, "candidate": p.part}
               for s in ordered for p in s.totals.purchases]
    entries = list({e["listing"]["mpn"]: e for e in entries}.values())
    return {
        "schema": SCHEMA, "about": "solutions", "title": title, "created_at": now_utc(),
        "requirement": _requirement(spec), "part_class": None,
        "ranking": {"mode": "lexicographic", "by": [WORDS[m] for m in spec.priorities],
                    "weights": None},
        "verdict": _verdict(ordered, spec),
        "candidates": [_head(s, first, place.get(s.name), spec) for s in ordered],
        "rows": [*_main_rows(ordered, spec), *_design_rows(ordered), *_part_rows(ordered)],
        "not_stated": [], "charts": [], "not_compared": [],
        "supply_dates": supply_dates(entries),
        "sources": [f"{s.name} assumes {listed(got)}." for s in ordered
                    if (got := list(dict.fromkeys(s.findings.assumed)))]
        + [f"{s.name}: {n}." for s in ordered for n in s.findings.notes],
        "warnings": [*(f"{s.name}: {n}" for s in ordered
                       for n in (*s.findings.unasked, *s.findings.left_out)),
                     *undated(entries)], "withheld": withheld,
        "solutions": [solution_dict(s, place.get(s.name)) for s in ordered]}


__all__ = ["AREA_NOTE", "SCHEMA", "build_model", "solution_dict"]
