"""Which part a capacitor is there for, by the spec's own words."""

from __future__ import annotations

import re

from .values import CHIPS, CONSUMERS

_PLAIN = {
    "decap",
    "bypass",
    "decoupling",
    "decoupler",
    "capacitor",
    "supply",
    "input",
    "output",
    "bulk",
    "rail",
    "power",
    "local",
    "near",
    "with",
    "from",
    "this",
}


def serves(d, spec, cap, net):
    """The ref of the part, or ``None`` when the spec does not say."""
    raw = {str(p["ref"]): p for p in spec["parts"]}
    p = raw.get(cap, {})
    on = {
        r
        for (r, _p), n in d.net_of.items()
        if n == net and r != cap and d.kinds.get(r) in CONSUMERS
    }
    if (said := str(p.get("decouples") or "").partition(".")[0]) in on:
        return said
    text = str(p.get("purpose") or "")
    refs = {d.parts[r].ref for r in on}  # a text names the package, not one of its gates
    named = {r for r in refs if re.search(rf"(?<![A-Za-z0-9_]){re.escape(r)}(?![0-9_])", text)}
    named = {r for r in on if d.parts[r].ref in named}
    if len(named) == 1:
        return named.pop()

    def words(t):
        return set(re.findall(r"[a-z]{4,}", t.lower())) - _PLAIN

    hit = {
        r
        for r in on
        if words(text) & words(f"{raw[r].get('value') or ''} {raw[r].get('purpose') or ''}")
    }
    if len(hit) == 1:
        return hit.pop()
    chips = {r for r in on if d.kinds.get(r) in CHIPS}
    if len({str(raw[r].get("subsystem") or "") for r in on}) > 1:
        chips = {r for r in chips if raw[r].get("subsystem") == p.get("subsystem")}
        if len(chips) == 1:
            return chips.pop()
    return None
