"""Which part a capacitor is there for: by the spec's own words, else by what is on its rail."""

from __future__ import annotations

import re
from collections import defaultdict

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .values import CHIPS, CONSUMERS, _padkey, value_num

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


_GUARD = re.compile(r"Power_Protection:")  # it hangs on a supply and draws nothing from it


def rail_chips(d, reading, net):
    """``(makers, eaters)``: the chips that give this rail, and those it supplies."""
    makers, eaters = set(), set()
    for (r, p), n in d.net_of.items():
        if n == net and d.kinds.get(r) in CHIPS:
            if reading.gives(r, p):
                makers.add(r)
            elif reading.role(r, p) == "supply" and not _GUARD.match(d.parts[r].symbol):
                eaters.add(r)
    return makers, eaters - makers


def share(d, spec, reading):
    """``{capacitor: chip or connector}``. What the spec says holds. Of the rest a bulk capacitor
    goes to the regulator that makes the rail; then every chip on the rail gets one, the regulator
    the largest. A capacitor nobody can place is left out: it serves the rail as a whole."""
    out, rails, row = {}, defaultdict(list), list(d.parts)
    for c in sorted(d.parts, key=_padkey):
        role = reading.capacitor_role(c)
        live = [q.net for q in d.pins(c) if q.net and not is_ground_net(q.net)]
        if not role or not live:
            continue
        if who := serves(d, spec, c, live[0]):
            out[c] = who
        rails[live[0]].append((c, role))
    for net, caps in rails.items():
        makers, eaters = rail_chips(d, reading, net)
        maker = min(makers) if len(makers) == 1 else None
        left = [c for c, role in caps if c not in out and role != "bulk"]
        if maker:
            out |= {c: maker for c, role in caps if c not in out and role == "bulk"}
        have = [out[c] for c, _role in caps if c in out]
        chips = [r for r in sorted(eaters, key=row.index) if r not in have]
        if maker and maker not in have and (len(left) > len(chips) or not chips):
            big = max(left, key=lambda c: value_num(d.parts[c].value), default=None)
            if big:
                out[big] = maker
                left.remove(big)
        if len(left) < len(chips):
            continue  # too few: nothing says who goes without
        queue = chips + sorted(eaters, key=row.index) * len(left)
        out |= dict(zip(left, queue, strict=False))
    return out
