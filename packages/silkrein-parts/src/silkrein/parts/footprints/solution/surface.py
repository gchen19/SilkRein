"""#595 — ``compare_solutions``: regulators compared with everything they need around them."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.footprints.compare.display_only import (
    holds_display_only,
    without_display_only,
)
from silkrein.parts.footprints.compare.surface import (
    _NAME,
    CompareError,
    _one_each,
    _plain,
    _refuse_quotes,
    _write,
    text_rows,
    with_own_figures,
)
from silkrein.parts.footprints.compare.words import listed
from silkrein.parts.footprints.mouser import ATTRIBUTION
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_purchase import currency_plan, offer_currencies

from .bill import Builder
from .choose import Picker, Prices, read_passives
from .inputs import Candidate, External, Spec, read_candidate, refuse, refuse_non_finite
from .needs import Findings, judge_regulator, needs_of
from .report import build_model
from .settle import settle
from .totals import CourtyardOf, area_of, total_up
from .verdict import Solution, check_limits, in_order

MAX_SOLUTIONS = 8
_LARGEST_FILE = 4_000_000            # bytes


class _Call:
    """One call's input, as read."""

    def __init__(self, spec: Any, candidates: Any, passives: Any, circuits: Any,
                 courtyard: CourtyardOf | None, title: str | None) -> None:
        for what, given in (("spec", spec), ("candidates", candidates), ("passives", passives)):
            refuse_non_finite(given, what)
        self.spec = Spec.from_dict(spec)
        if not isinstance(candidates, (list, tuple)) or not candidates:
            refuse("candidates must be a list of regulators with what is around them")
        if len(candidates) > MAX_SOLUTIONS:
            refuse(f"{len(candidates)} solutions are too many to compare side by side: at most "
                   f"{MAX_SOLUTIONS}")
        self.candidates = [read_candidate(c, i) for i, c in enumerate(candidates)]
        names = [normalize_mpn(c.name) or c.name for c in self.candidates]
        if twice := sorted({c.name for c, n in zip(self.candidates, names, strict=True)
                            if names.count(n) > 1}):
            refuse(f"{listed(twice)}: two solutions have one name; give each a name of its own")
        self.passives = {k: with_own_figures(some)
                         for k, some in read_passives(passives).items()}
        self.circuits = self._circuits(circuits)
        self.courtyard, self.title = courtyard, title or "Whole solutions compared"

    def _circuits(self, circuits: Any) -> dict[str, Any]:
        if circuits is None:
            return {}
        if not isinstance(circuits, dict):
            refuse("application_circuits must be {candidate name: saved circuit}")
        known = {c.name for c in self.candidates}
        if strange := sorted(str(k) for k in circuits if k not in known):
            refuse(f"application_circuits: no candidate is called {listed(strange)}")
        if both := sorted(c.name for c in self.candidates
                          if c.circuit is not None and c.name in circuits):
            refuse(f"{listed(both)} has an application circuit in both places")
        return circuits

    def records(self) -> list[dict]:
        """Every part record of the call."""
        return [*(c.part for c in self.candidates),
                *(e.part for c in self.candidates for e in c.externals if e.part),
                *(r for some in self.passives.values() for r in some)]

    # -- without what may not be stored --------------------------------------

    def cleaned(self) -> tuple[list[Candidate], dict[str, list[dict]]]:
        """The input without any data that may not be stored. A solution whose regulator is
        known from such data alone is left out; another part of that kind leaves its place."""
        out = []
        for c in self.candidates:
            part = without_display_only(c.part)
            if part is None:
                continue
            externals = tuple(map(_without_display_only, c.externals))
            out.append(replace(c, part=part, externals=externals))
        return out, {k: [r for x in some if (r := without_display_only(x))]
                     for k, some in self.passives.items()}

    # -- one run -------------------------------------------------------------

    def compare(self, candidates: list[Candidate], passives: dict[str, list[dict]], *,
                withheld: bool) -> dict:
        passives = {k: _merged(some) for k, some in passives.items()}
        records = [*(c.part for c in candidates),
                   *(e.part for c in candidates for e in c.externals if e.part),
                   *(r for some in passives.values() for r in some)]
        req = PartRequirement("mlcc", build=self.spec.build, currency=self.spec.currency)
        currency, usable, problem = currency_plan(req, records, price_asked=True)
        if not usable:
            return {"ok": False, "error": problem, "reason": "currencies_not_comparable"}
        asked = (self.spec.stated.get("limits") or {}).get("cost_per_board")
        code = str(asked["currency"]).strip().upper() if asked else currency
        if code != currency:
            if offer_currencies(records):
                refuse(f"limits.cost_per_board is in {code}, and the prices are in {currency}: "
                       f"give the spec a currency with rates")
            currency = code         # nothing is priced: no price is in another one
        areas: dict[tuple, tuple[float | None, bool]] = {}

        def area(part: dict, given: dict) -> tuple[float | None, bool]:
            key = id(part), given.get("courtyard_mm2"), given.get("footprint")
            if key not in areas:
                areas[key] = area_of(part, given, self.courtyard)[:2]
            return areas[key]

        prices = Prices(self.spec, currency, area)
        solutions = [settle(lambda picker, c=c: self._solve(c, passives, picker, prices),
                            self.spec, prices, self.courtyard) for c in candidates]
        return build_model(in_order(solutions, self.spec.priorities), self.spec,
                           title=self.title, withheld=withheld)

    def _solve(self, c: Candidate, passives: dict[str, list[dict]], picker: Picker,
               prices: Prices) -> Solution:
        if c.name in self.circuits:
            c = replace(c, circuit=_circuit(self.circuits[c.name], c.name))
        found = Findings()
        needs = needs_of(c, self.spec, found)
        judge_regulator(c, self.spec, needs, found)
        builder = Builder(c, self.spec, needs, passives, picker, found)
        lines = builder.build()
        totals = total_up(lines, self.spec, prices, self.courtyard)
        found.open += [f"{p.lines[0].name} is listed as {status}" for p in totals.purchases
                       if (status := str(p.part.get("product_status") or "").strip())
                       and status.lower() != "active"]
        return Solution(c, lines, totals, needs, found, builder.coil,
                        check_limits(self.spec, totals, prices.currency), prices.currency,
                        builder.wants)


def _without_display_only(e: External) -> External:
    """A part of the caller's list without what may not be stored. With the part goes its
    number, wherever the entry repeats it, as a value in a schematic often does."""
    part = e.part and without_display_only(e.part)
    if part or not e.part:
        return replace(e, part=part)
    number = _plain(e.part["mpn"])
    value, ref = (None if t and number in _plain(t) else t for t in (e.value, e.ref))
    return replace(e, part=None, value=value, ref=ref, given={
        k: v for k, v in e.given.items() if k != "footprint" or number not in _plain(v)})


def _circuit(raw: Any, name: str) -> Any:
    """A saved circuit, or the one in the JSON file that is named."""
    if not isinstance(raw, (str, Path)):
        return raw
    try:
        if Path(raw).stat().st_size > _LARGEST_FILE:
            refuse(f"{name}: the application circuit's file is too large")
        return json.loads(Path(raw).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        if type(e) is ValueError:
            raise
        # its text may have the whole path
        refuse(f"{name}: the application circuit's file cannot be read ({type(e).__name__})")


def _merged(records: list[dict]) -> list[dict]:
    """One record per part number, as ``compare_parts`` has it; one given twice counts once."""
    alike = {json.dumps(r, sort_keys=True, default=str): r for r in records}
    return _one_each(list(alike.values()))


# --- what a call returns ----------------------------------------------------

def _summary(model: dict) -> dict:
    return {"verdict": model["verdict"],
            "order": [{k: c[k] for k in ("mpn", "status", "rank", "best", "why")}
                      for c in model["candidates"]],
            "solutions": model["solutions"], "supply_dates": model["supply_dates"],
            "warnings": model["warnings"]}


def _refuse_held_back(call: _Call, records: list[dict], saved: dict, name: str,
                      title: str | None) -> None:
    """The title and the name may not carry over what is kept out of the files (#597)."""
    kept = [*saved["candidates"], *({"mpn": x["mpn"]} for s in saved["solutions"]
                                    for x in s["parts"] if x["mpn"])]
    _refuse_quotes(title, name, records, {**saved, "candidates": kept})
    # the caller's own texts stand in the files
    there = {_plain(x["mpn"]) for x in kept}
    held = {_plain(m): m for r in records if without_display_only(r) is None
            and _plain(m := str(r["mpn"])) not in there}
    for c in call.cleaned()[0]:
        texts = [("name", c.name)] if c.name != c.part["mpn"] else []
        for e in c.externals:
            texts += [("value", e.value), ("ref", e.ref), ("footprint", e.given.get("footprint"))]
        for what, text in texts:
            if said := sorted(m for key, m in held.items() if key and key in _plain(text or "")):
                refuse(f"nothing was written: a {what} has {listed(said)}, which only a vendor "
                       f"lists whose data may not be stored")


def _result(call: _Call, out_dir: str | Path | None, name: str, title: str | None) -> dict:
    records = call.records()
    tainted = any(map(holds_display_only, records))
    live = call.compare(call.candidates, call.passives, withheld=False)
    if live.get("ok") is False:
        return live
    out: dict = {"ok": True, "selection_ok": live["verdict"]["state"] == "meets",
                 "withheld_from_files": tainted}
    if not tainted:
        saved: dict | None = live
    else:
        out["live_view"] = {
            "display_only": True, "attribution": ATTRIBUTION,
            "note": ("this block has distributor data that may be shown but not stored: do not "
                     "write it to a file, a spec or a record"), **_summary(live)}
        candidates, passives = call.cleaned()
        try:
            saved = call.compare(candidates, passives, withheld=True) if candidates else None
        except ValueError as exc:           # what can be shown is still there
            saved = {"ok": False, "error": str(exc)}
        if saved is None:
            why = ("nothing was written: every regulator is known only from a distributor whose "
                   "data may not be stored")
            return {**out, "warnings": [why]}
        if saved.get("ok") is False:
            return {**out, **saved}
    out.update(_summary(saved))
    if out_dir is None:
        return {**out, "rows": text_rows(saved)}
    if tainted:
        _refuse_held_back(call, records, saved, name, title)
    out["files"], before = _write(saved, out_dir, name)
    if before:
        out["replaced"] = before
    return out


def compare_solutions(
    spec: Any,
    candidates: Any,
    *,
    passives: Any = None,
    application_circuits: Any = None,
    courtyard: CourtyardOf | None = None,
    out_dir: str | Path | None = None,
    name: str = "solution_comparison",
    title: str | None = None,
) -> dict:
    """Compare regulators as whole solutions: each with the parts it needs around it.

    ``spec`` and ``candidates`` are described in :mod:`.inputs`, ``passives`` in
    :mod:`.choose`. ``application_circuits`` are saved circuits by candidate name, for a
    caller that keeps them apart. ``courtyard`` reads a footprint's courtyard
    (:data:`~.totals.CourtyardOf`); without it every area is an outline or unknown. With
    ``out_dir`` the comparison is also written as ``<name>.html``, ``.csv`` and ``.json``,
    without the data of a vendor that may not be stored.

    Never raises for bad input: ``{"ok": False, "error"}``."""
    if not _NAME.fullmatch(name or ""):
        return {"ok": False, "error": f"name {name!r}: letters, digits, _ and - only"}
    try:
        call = _Call(spec, candidates, passives, application_circuits, courtyard, title)
        return _result(call, out_dir, name, title)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except OverflowError:
        return {"ok": False, "error": "a figure is far outside of what any part has"}


__all__ = ["MAX_SOLUTIONS", "CompareError", "compare_solutions"]
