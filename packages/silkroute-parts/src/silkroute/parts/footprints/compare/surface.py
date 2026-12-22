"""#597 — ``compare_parts``: candidates side by side, with the reasons for their order."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from silkroute.core.pin_limits import normalize_mpn
from silkroute.parts.footprints.mouser import ATTRIBUTION
from silkroute.parts.footprints.supply import _candidate_from_listing, _merge_candidates
from silkroute.parts.footprints.triage_board import BoardSolver, read_part_thermal
from silkroute.parts.footprints.triage_curves import load_curve_tables
from silkroute.parts.footprints.triage_datasheet import load_tables
from silkroute.parts.footprints.triage_surface import (
    Judged,
    _order_survivors,
    triage_parts,
)

from .cells import own_vendor
from .display_only import figures, holds_display_only, names_vendor, without_display_only
from .files import write_text
from .model import build_model
from .page import render_page
from .reasons import Case
from .table_csv import render_csv
from .words import numbers_in

MAX_PARTS = 12
_CLASS_NAMES = {"opamp": "Op-amp", "ldo": "LDO", "mcu": "MCU", "adc": "ADC", "mosfet": "MOSFET",
                "mlcc": "Ceramic capacitor", "wireless_soc": "Wireless SoC",
                "wifi_module": "Wi-Fi module"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")


class CompareError(ValueError):
    """What was asked for cannot be compared."""


# --- the candidates ---------------------------------------------------------

def _as_record(raw: Any) -> dict:
    if isinstance(raw, str) and raw.strip():
        return {"mpn": raw.strip()}
    if hasattr(raw, "to_dict"):
        raw = raw.to_dict()
    if not isinstance(raw, dict) or not str(raw.get("mpn") or "").strip():
        msg = f"each candidate is a part record with an mpn, or a part number, not {raw!r:.80}"
        raise CompareError(msg)
    return raw


def _one_each(records: list[dict]) -> list[dict]:
    """One record per part number: listings of one part from several vendors are merged as
    ``find_parts_all`` merges them. In an order the caller's cannot change."""
    groups: dict[str, list[dict]] = {}
    for r in records:
        groups.setdefault(normalize_mpn(str(r["mpn"])) or str(r["mpn"]), []).append(r)
    out = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda r: json.dumps(r, sort_keys=True, default=str))
        full = [r for r in group if set(r) != {"mpn"}] or group[:1]
        if len(full) > 1:
            if any(r.get("vendor_offers") or own_vendor(r) is None for r in full):
                msg = (f"{full[0]['mpn']} is given more than once; pass one record of it (as "
                       f"find_parts_all returns), or listings that name their source")
                raise CompareError(msg)
            full = _merge_candidates([_candidate_from_listing(own_vendor(r), r) for r in full],
                                     ("digikey", "mouser", "lcsc"))
        out.append(full[0])
    return out


# --- one run ----------------------------------------------------------------

def _without_folders(text: str, sources: tuple) -> str:
    """A message about a file without the folder it lies in, which says something of the
    machine and nothing of the part."""
    for source in sources:
        for item in source if isinstance(source, (list, tuple)) else [source]:
            if isinstance(item, (str, Path)):
                here = Path(item)
                for folder in {str(here), str(here.parent), str(here.resolve()),
                               str(here.resolve().parent)} - {"", ".", "/"}:
                    text = text.replace(folder.rstrip("/\\") + "/", "")
    return text


def _title(part_class: str) -> str:
    name = _CLASS_NAMES.get(part_class) or part_class.replace("_", " ").capitalize()
    return f"{name} comparison"


class _Inputs:
    """Everything of a call but its candidates."""

    def __init__(self, spec: Any, ranking: str, weights: dict | None, tables: Any,
                 part_thermal: dict | None, solver: BoardSolver | None, curves: Any,
                 title: str | None) -> None:
        self.spec, self.ranking, self.weights = spec, ranking, weights
        self.part_thermal, self.solver, self.title = part_thermal, solver, title
        self.tables, problems = load_tables(tables) if tables is not None else ([], [])
        self.curves, more = load_curve_tables(curves) if curves is not None else ({}, [])
        self.problems = [_without_folders(p, (tables, curves)) for p in (*problems, *more)]
        self.chips = read_part_thermal(part_thermal)

    def known(self) -> list[str]:
        """The part numbers the caller has from a datasheet or typed in himself."""
        return [*(n for t in self.tables for n in (t.mpn, *t.aliases)),
                *(n for t in self.curves.values() for n in (t.mpn, *t.aliases)),
                *(name for name, _ in self.chips.values())]

    def compare(self, candidates: list[dict], *, withheld: bool) -> dict:
        """The comparison of ``candidates``, or triage's own error."""
        held: list[Judged] = []
        result = triage_parts(
            self.spec, candidates, ranking=self.ranking, weights=self.weights,
            electrical_characteristics=self.tables or None, part_thermal=self.part_thermal,
            board_solver=self.solver, curves=list(self.curves.values()) or None,
            inspect=held.append)
        if not result["ok"]:
            return result
        judged = held[0]

        def order(some: list[dict]) -> tuple:
            return _order_survivors(some, judged.req, judged.priorities, self.ranking,
                                    self.weights)

        case = Case(judged, order, self.ranking, {
            id(e): row for e, row in zip(judged.survivors, result["ranked"], strict=True)})
        return build_model(
            case, result, tables=self.tables, curves=self.curves, chips=self.chips,
            title=self.title or _title(judged.req.part_class),
            withheld=withheld, weights=self.weights, problems=self.problems)


# --- what a call returns ----------------------------------------------------

def _summary(model: dict) -> dict:
    return {"verdict": model["verdict"],
            "candidates": [{k: c[k] for k in ("mpn", "status", "rank", "best", "why", "change")}
                           for c in model["candidates"]],
            "supply_dates": model["supply_dates"], "warnings": model["warnings"]}


def _cell_text(cell: dict) -> str:
    about = [str(cell[k]) for k in ("kind", "at", "from") if cell.get(k)]
    return cell["text"] + (f" ({'; '.join(about)})" if about else "")


def text_rows(model: dict) -> dict[str, dict[str, str]]:
    """``{row: {MPN: "value (kind; condition; source)"}}``."""
    names = [c["mpn"] for c in model["candidates"]]
    return {r["label"]: {n: _cell_text(c) for n, c in zip(names, r["cells"], strict=True)}
            for r in model["rows"]}


def _live_view(live: dict, saved: dict | None) -> dict:
    """The comparison with every vendor's data: for the reader of this result only."""
    order = [[c["mpn"] for c in m["candidates"]] if m else [] for m in (live, saved)]
    return {"display_only": True, "attribution": ATTRIBUTION,
            "note": ("this block has distributor data that may be shown but not stored: do not "
                     "write it to a file, a spec or a record"),
            **_summary(live), "rows": text_rows(live),
            "not_in_the_files": [n for n in order[0] if n not in order[1]],
            "order_differs_from_the_files": [n for n in order[0] if n in order[1]] != order[1]
            or saved is None or live["verdict"]["best"] != saved["verdict"]["best"]}


def _write(model: dict, out_dir: str | Path, name: str) -> dict[str, str]:
    """The three files; nothing is written when one of them names the vendor whose data may
    not be stored."""
    texts = {"html": render_page(model), "csv": render_csv(model),
             "json": json.dumps(model, indent=1, ensure_ascii=False) + "\n"}
    if any(names_vendor(t) for t in texts.values()):
        msg = ("nothing was written: the title, a datasheet table or a source text names "
               "Mouser, whose data may not be stored")
        raise CompareError(msg)
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    return {kind: str(write_text(folder / f"{name}.{kind}", text))
            for kind, text in texts.items()}


def _refuse_quotes(title: str | None, records: list[dict], saved: dict) -> None:
    """A title may not carry over a figure that is kept out of the files."""
    held = set().union(*map(figures, records))
    known = numbers_in(json.dumps({**saved, "title": ""}, ensure_ascii=False))
    if quoted := sorted((numbers_in(title or "") & held) - known):
        msg = (f"nothing was written: the title has a figure ({', '.join(quoted)}) of a vendor "
               f"whose data may not be stored")
        raise CompareError(msg)


def _both(inputs: _Inputs, records: list[dict]) -> tuple[dict | None, dict]:
    """``(the comparison to save, the one to show)``: the same one unless some of the data
    may not be stored. The first is ``None`` when nothing is left of it."""
    tainted = any(map(holds_display_only, records))
    known = inputs.known()
    clean = _one_each([r for c in records if (r := without_display_only(c, known))])
    full = _one_each(records) if tainted else clean
    if len(full) > MAX_PARTS:
        msg = f"{len(full)} parts are too many to compare side by side: at most {MAX_PARTS}"
        raise CompareError(msg)
    saved = inputs.compare(clean, withheld=tainted) if clean else None
    return saved, inputs.compare(full, withheld=False) if tainted else saved


def _result(saved: dict | None, live: dict, records: list[dict], title: str | None,
            out_dir: str | Path | None, name: str) -> dict:
    tainted = any(map(holds_display_only, records))
    out: dict = {"ok": True, "selection_ok": live["verdict"]["state"] == "meets",
                 "withheld_from_files": tainted}
    if tainted:
        out["live_view"] = _live_view(live, saved)
    if not saved:
        why = ("nothing was written: every candidate is known only from a distributor whose "
               "data may not be stored")
        return {**out, "warnings": [why]}
    out.update(_summary(saved))
    if out_dir is None:
        return {**out, "rows": text_rows(saved)}
    if tainted:
        _refuse_quotes(title, records, saved)
    return {**out, "files": _write(saved, out_dir, name)}


def compare_parts(
    spec: Any,
    candidates: list,
    *,
    out_dir: str | Path | None = None,
    name: str = "part_comparison",
    title: str | None = None,
    ranking: str = "lexicographic",
    weights: dict | None = None,
    electrical_characteristics: Any = None,
    part_thermal: dict | None = None,
    board_solver: BoardSolver | None = None,
    curves: Any = None,
) -> dict:
    """Compare ``candidates`` against ``spec`` (a :func:`triage_parts` spec) and write
    ``<name>.html``, ``.csv`` and ``.json`` into ``out_dir``.

    ``candidates`` are part records, as for triage, or bare part numbers of which a
    datasheet table or curves say the rest. The other arguments are triage's. With data of
    a vendor that may not be stored among the candidates, the files are made from a
    comparison without it, and the result adds ``live_view``, which has everything.

    Never raises for bad input: ``{"ok": False, "error"}``."""
    if not isinstance(candidates, (list, tuple)) or not candidates:
        return {"ok": False, "error": "candidates must be a list of part records"}
    if not _NAME.fullmatch(name or ""):
        return {"ok": False, "error": f"name {name!r}: letters, digits, _ and - only"}
    try:
        inputs = _Inputs(spec, ranking, weights, electrical_characteristics, part_thermal,
                         board_solver, curves, title)
        records = [_as_record(c) for c in candidates]
        saved, live = _both(inputs, records)
        for model in (saved, live):
            if model is not None and model.get("ok") is False:
                return model
        return _result(saved, live, records, title, out_dir, name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


__all__ = ["MAX_PARTS", "CompareError", "compare_parts", "text_rows"]
