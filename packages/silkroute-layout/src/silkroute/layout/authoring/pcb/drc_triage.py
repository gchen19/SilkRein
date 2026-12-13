"""Triage a placed board's DRC short/clearance violations into the two classes the
no-gold gallery has to tell apart.

The no-gold gallery routes plane-backed boards and reports ``unconnected_items`` —
a metric that is BLIND to shorts (a placement lever can seat a cap on top of the IC's
exposed pad and still "route to 3"). So after a placement change we have to look at
DRC directly, and partition what we find:

* **PLACEMENT-actionable** — a violation that involves more than one component, or a
  passive/via shorting something. This is the GOODHART class a clustering lever
  regresses (tps546c23: an input cap re-snapped onto U1's exposed pad / the BP cap).
  A non-zero count here means a placement bug to fix.
* **intra-IC FOOTPRINT** — a violation whose pads all belong to the SAME IC (adjacent
  fine-pitch pads ~0.5 mm apart on a synthetic/oversized catalog land pattern). No
  arrangement fixes these; they need a real footprint. Reported separately so they
  don't mask — or get mistaken for — a placement regression.

This is the guardrail the input-cap clearance guard (design/incap_clearance_guard_
2026-06-28.md) earned: a loud, classified warning so the next clustering regression
can't hide behind the routing metric.
"""
from __future__ import annotations

import re

_OF_REF = re.compile(r"\bof\s+(\S+)")
_SHORT_TYPES = ("shorting_items", "clearance")


def _item_refs(items) -> list[str | None]:
    """Component ref named by each DRC item (``Pad 1 [VIN] of C1 on F.Cu`` → ``C1``),
    or ``None`` for an item that names no component (e.g. a bare ``Via [GND]``)."""
    out: list[str | None] = []
    for it in items:
        m = _OF_REF.search(it.get("description", ""))
        out.append(m.group(1) if m else None)
    return out


def _is_intra_ic_footprint(items) -> bool:
    """True iff every item is a pad of the SAME single IC (ref starts ``U``) — an
    adjacent-pad short on a synthetic land pattern, not a placement error."""
    refs = _item_refs(items)
    named = [r for r in refs if r]
    return (len(named) == len(refs) and len(named) >= 2
            and len(set(named)) == 1 and named[0][:1] == "U")


def triage_placement_drc(report, types=_SHORT_TYPES):
    """Partition a ``kicad-cli pcb drc`` ``report``'s short/clearance violations into
    ``(placement, footprint)`` lists (the raw violation dicts). ``placement`` is the
    actionable set; ``footprint`` is the intra-IC synthetic-land-pattern set."""
    placement, footprint = [], []
    for v in (report or {}).get("violations", []):
        if v.get("type") not in types:
            continue
        items = v.get("items", [])
        (footprint if _is_intra_ic_footprint(items) else placement).append(v)
    return placement, footprint


def describe_violation(v) -> str:
    """One-line ``type: descA; descB`` summary for a warning line."""
    descs = "; ".join(i.get("description", "") for i in v.get("items", []))
    return f"{v.get('type')}: {descs}"
