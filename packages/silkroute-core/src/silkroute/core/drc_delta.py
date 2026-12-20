"""Which DRC violations are new, gone, moved or untouched between two reports (#248).

A violation's JSON carries the coordinates of its items, so a footprint nudged by
0.1 mm used to turn every violation it already had into one ``removed`` plus one
``added``. Identity is the items' uuids; the coordinates are what may change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


def _item_id(item: dict) -> str:
    """The item's uuid, or its description when KiCad gave it none."""
    return str(item.get("uuid") or item.get("description", ""))


def violation_key(v: dict) -> tuple:
    """``(type, severity, sorted item uuids)`` — no coordinates, no measured value.

    A violation that names no item is identified by its description.
    """
    items = v.get("items") or []
    ids = tuple(sorted(map(_item_id, items))) if items else (str(v.get("description", "")),)
    return str(v.get("type")), str(v.get("severity")), ids


def _places(v: dict) -> tuple:
    """Each item's description and position (µm), whatever its uuid."""
    return tuple(sorted(
        (str(i.get("description", "")),
         round(float((i.get("pos") or {}).get("x", 0)), 3),
         round(float((i.get("pos") or {}).get("y", 0)), 3))
        for i in v.get("items") or []))


def _looks(v: dict) -> tuple:
    """What a reader of the report sees: everything but the uuids."""
    return (str(v.get("type")), str(v.get("severity")), str(v.get("description", "")),
            _places(v))


def _nets(v: dict) -> tuple:
    """The net names an open's items carry (``Pad 1 [GND] of C1 on F.Cu``)."""
    found = (re.search(r"\[(.*)\]", str(i.get("description", ""))) for i in v.get("items") or [])
    return tuple(sorted({m.group(1) for m in found if m}))


def _changed(before: dict, after: dict) -> list[str]:
    out = []
    if _places(before) != _places(after):
        out.append("items")
    if before.get("description") != after.get("description"):
        out.append("description")
    return out


@dataclass
class ViolationMatch:
    """Every violation of both reports, in exactly one list."""

    added: list[dict] = field(default_factory=list)
    removed: list[dict] = field(default_factory=list)
    #: ``{"before", "after", "changed"}``; ``changed`` names what differs:
    #: ``items`` (position or item text), ``description`` (the measured value),
    #: ``endpoints`` (an open redrawn between other items of its net).
    moved: list[dict[str, Any]] = field(default_factory=list)
    unchanged: int = 0


def _pair(before: list[dict], after: list[dict], key) -> tuple[list, list, list]:
    """Pair entries one to one by ``key``. Returns (pairs, left before, left after)."""
    pool: dict[tuple, list[dict]] = {}
    for v in before:
        pool.setdefault(key(v), []).append(v)
    pairs, left_after = [], []
    for v in after:
        same = pool.get(key(v))
        if same:
            pairs.append((same.pop(0), v))
        else:
            left_after.append(v)
    return pairs, [v for vs in pool.values() for v in vs], left_after


def match_violations(before: list[dict], after: list[dict], *,
                     opens: bool = False) -> ViolationMatch:
    """Pair the violations of two reports, one to one.

    First the ones that read the same (so a board whose items have no stored uuid,
    which KiCad numbers afresh on every load, still matches itself), then the rest
    by :func:`violation_key`. Two violations of one item pair are two entries: a
    second one appearing is ``added``, not swallowed by the first.

    ``opens``: the lists are ``unconnected_items``. KiCad names other endpoints for
    the same missing connection from run to run, so what is left is then paired by
    net: one more open on a net is ``added``, the same number redrawn is ``moved``.
    """
    same, gone, new = _pair(before, after, _looks)
    moved, gone, new = _pair(sorted(gone, key=_looks), sorted(new, key=_looks), violation_key)
    records = [{"before": b, "after": a, "changed": _changed(b, a)} for b, a in moved]
    if opens:
        nameless = [[v for v in vs if not _nets(v)] for vs in (gone, new)]
        redrawn, gone, new = _pair([v for v in gone if _nets(v)],
                                   [v for v in new if _nets(v)], _nets)
        records += [{"before": b, "after": a, "changed": ["endpoints"]} for b, a in redrawn]
        gone, new = gone + nameless[0], new + nameless[1]
    return ViolationMatch(added=new, removed=gone, moved=records, unchanged=len(same))
