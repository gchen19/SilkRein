"""#594 — which parts the board model cannot tell apart.

Two parts *tie* when their margins (or temperatures) differ by no more than the board
model's band on the larger of their two temperature rises: ±25 % of a 40 K rise is 10 K.
Ties are not transitive. A may tie with B and B with C while A is clearly cooler than C, so
a ranking has to cut somewhere. It is done from the best part down: a group is its best
part and everything down to the last part that ties *with that one*; the next part starts
the next group. Within a group the next priority decides. The groups depend on the values
alone, not on the order of the candidates, and :func:`tied_pairs` lists every pair that
ties, those that a cut separates included.
"""
from __future__ import annotations

from typing import Any, NamedTuple

from silkrein.parts.footprints.triage_directions import JUNCTION_FIELDS, badness
from silkrein.parts.footprints.triage_evidence import evidence

TIE_RULE = ("two parts tie when they differ by no more than the band on the larger of their "
            "temperature rises; ties are not transitive, so a group is its best part and "
            "every part down to the last one that ties with it, and the next priority "
            "decides within a group")


class Standing(NamedTuple):
    """A part's place among the others on one junction field."""

    group: int
    basis: float            # the value of the group's best part, for scores


def _value(entry: dict, field: str) -> float | None:
    v = entry["fields"].get(field)
    return None if v is None else badness(field, v.value)


def _ties(a: dict, b: dict, field: str) -> bool:
    reach = max(a["thermal"]["half_band_k"], b["thermal"]["half_band_k"])
    return abs(_value(a, field) - _value(b, field)) <= reach


def _sorted(entries: list[dict], field: str) -> list[dict]:
    known = [e for e in entries if _value(e, field) is not None]
    return sorted(known, key=lambda e: (_value(e, field), str(e["candidate"].get("mpn") or "")))


def _class(entry: dict, field: str) -> tuple:
    """Parts are only grouped with those a ranking puts beside them: of one status, and
    with a loss that is as well known."""
    return entry["evaluation"].tier, evidence(field, entry)


def group_ties(entries: list[dict]) -> None:
    """Set each entry's ``standing``: ``{field: Standing}``."""
    for e in entries:
        if "thermal" in e:
            e["standing"] = {}
    for field in sorted(JUNCTION_FIELDS):
        rows = _sorted([e for e in entries if e.get("thermal")], field)
        for kind in sorted({_class(e, field) for e in rows}):
            left, number = [e for e in rows if _class(e, field) == kind], 0
            while left:
                last = max(i for i, e in enumerate(left) if _ties(left[0], e, field))
                basis = left[0]["fields"][field].value
                for e in left[:last + 1]:
                    e["standing"][field] = Standing(number, basis)
                left, number = left[last + 1:], number + 1


def tied_pairs(entries: list[dict], field: str) -> list[list[str]]:
    """Every two parts of ``entries`` that the band does not tell apart."""
    rows = _sorted([e for e in entries if e.get("thermal")], field)
    return [[str(a["candidate"].get("mpn") or "?"), str(b["candidate"].get("mpn") or "?")]
            for i, a in enumerate(rows) for b in rows[i + 1:] if _ties(a, b, field)]


def standing(entry: dict, field: str) -> Standing | None:
    return entry.get("standing", {}).get(field)


def tie_note(entry: dict, nxt: dict, priorities: list[str]) -> str:
    """What to add to "why this one over the next" where the two tie on a junction field."""
    fields = [p for p in priorities if p in JUNCTION_FIELDS
              and _value(entry, p) is not None and _value(nxt, p) is not None
              and _ties(entry, nxt, p)]
    if not fields:
        return ""
    name = nxt["candidate"].get("mpn") or "?"
    reach: Any = max(entry["thermal"]["half_band_k"], nxt["thermal"]["half_band_k"])
    return (f"; a tie with {name} on {' and '.join(fields)}, within the board model's "
            f"±{reach:.1f} K")
