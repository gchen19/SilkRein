"""Collapse the violations kicad-cli writes more than once, byte-identical (SR-3435).

``kicad-cli pcb drc`` (10.0.0) lists some violations twice — same type,
description, severity, items and positions. ``--all-track-errors`` (SR-3423, which
every DRC we run passes) makes more of them: the hole of a via too close to a pad
is listed twice. An error COUNT (``drc_delta``, ``autoroute(engine="best")``'s
key, the layout-ruler guard's ``veto.drc_errors``) then weighs that via double.

:func:`collapse_duplicates` keeps the first of each run of identical entries,
marks it with how many copies were dropped (``silkrein_duplicates``), and returns
the record of what it did, so nothing is hidden: the count is on the entry and
on the result. Entries that differ in anything at all — a position, a
description, a severity — are distinct and stay.
"""
from __future__ import annotations

import json
from collections import Counter

from .legacy_keys import with_old_keys

#: The report lists a duplicate can sit in. ``schematic_parity`` entries are
#: collapsed the same way; their shape is the same ``{type, items, ...}``.
REPORT_LISTS: tuple[str, ...] = ("violations", "unconnected_items", "schematic_parity")
#: The field written on a kept entry: how many identical copies were dropped.
MARK = "silkrein_duplicates"


def _key(entry: object) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"))


def collapse_duplicates(report: dict | None) -> dict:
    """Drop byte-identical repeats from ``report``'s lists in place.

    Returns ``{"collapsed": n, "by_list": {list: n}, "by_type": {type: n}}`` — the
    number of entries REMOVED (a pair written twice counts 1). ``collapsed == 0``
    means the report was checked and had none; the report is left untouched then.
    """
    out: dict = {"collapsed": 0, "by_list": {}, "by_type": {}}
    if not isinstance(report, dict):
        return out
    by_type: Counter[str] = Counter()
    for name in REPORT_LISTS:
        entries = report.get(name)
        if not isinstance(entries, list) or len(entries) < 2:
            continue
        kept: list = []
        first: dict[str, int] = {}
        for entry in entries:
            k = _key(entry)
            if k in first:
                held = kept[first[k]]
                if isinstance(held, dict):
                    held[MARK] = held.get(MARK, 0) + 1
                    with_old_keys(held)
                if isinstance(entry, dict):
                    by_type[str(entry.get("type", "?"))] += 1
                continue
            first[k] = len(kept)
            kept.append(entry)
        dropped = len(entries) - len(kept)
        if dropped:
            report[name] = kept
            out["by_list"][name] = dropped
            out["collapsed"] += dropped
    out["by_type"] = dict(sorted(by_type.items()))
    return out
