"""Which part a capacitor is there for: by the spec's own words, else by what is on its rail.

A build works this out once for the whole circuit (:mod:`.pairing`) and leaves it in the spec under
:data:`KEY`, where the board reads it too (#1305). Without it a sheet works it out for itself."""

from __future__ import annotations

import re
from collections import defaultdict

from .values import CHIPS, CONSUMERS, _padkey, value_num

KEY = "_decoupling"  # of a spec: ``{capacitor: "U3.5"}``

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


def serves(d, spec, cap, net, among=None):
    """The ref of the part, or ``None`` when the spec does not say. ``among``: no other counts."""
    raw = {str(p["ref"]): p for p in spec["parts"]}
    p = raw.get(cap, {})
    on = {
        r
        for (r, _p), n in d.net_of.items()
        if n == net and r != cap and d.kinds.get(r) in CONSUMERS and (among is None or r in among)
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
    """``{capacitor: chip or connector}``: what was worked out for the whole circuit, else
    :func:`dealt`."""
    told = spec.get(KEY)
    return dealt(d, spec, reading) if told is None else _told(d, told)


def _told(d, told):
    """The parts of this drawing that ``{capacitor: "U3.5"}`` means: of a package drawn as several
    bodies the one with the pin. A part that stands on another sheet is none."""
    bodies, out = defaultdict(list), {}
    for r, p in d.parts.items():
        bodies[p.ref].append(r)
    for cap, target in told.items():
        ref, _, pad = str(target).partition(".")
        if cap in d.parts and ref in bodies:
            out[cap] = next((r for r in bodies[ref] if (r, pad) in d.net_of), bodies[ref][0])
    return out


def _in_blocks(d, home):
    """``(capacitor, net) -> its block``, or ``None`` for one whose block has no chip on the net:
    that one is dealt with the whole circuit."""
    if not home:
        return lambda _cap, _net: None
    block = {r: home.get(p.ref) for r, p in d.parts.items()}
    chips = {(block[r], n) for (r, _p), n in d.net_of.items() if d.kinds.get(r) in CHIPS}
    return lambda cap, net: block[cap] if (block[cap], net) in chips else None


def dealt(d, spec, reading, home=None):
    """``{capacitor: chip or connector}``. What the spec says holds. Of the rest a bulk capacitor
    goes to the regulator that makes the rail; then every chip on the rail gets one, the regulator
    the largest. A capacitor nobody can place is left out: it serves the rail as a whole.
    ``home``: ``{part: its block}`` of a circuit drawn in blocks; a block deals its capacitors to
    its own chips, as it does when it is drawn alone."""
    out, rails, row = {}, defaultdict(list), list(d.parts)
    block_of = _in_blocks(d, home)

    def members(block):
        return None if block is None else {r for r, p in d.parts.items()
                                           if home.get(p.ref) == block}  # fmt: skip

    for c in sorted(d.parts, key=_padkey):
        role = reading.capacitor_role(c)
        live = [q.net for q in d.pins(c) if q.net and not d.is_ground(q.net)]
        if not role or not live:
            continue
        block = block_of(c, live[0])
        if who := serves(d, spec, c, live[0], members(block)):
            out[c] = who
        rails[live[0], block].append((c, role))
    for (net, block), caps in sorted(rails.items(), key=lambda t: t[0][1] is None):
        makers, eaters = rail_chips(d, reading, net)
        if block is not None:
            makers, eaters = makers & members(block), eaters & members(block)
        maker = min(makers) if len(makers) == 1 else None
        left = [c for c, role in caps if c not in out and role != "bulk"]
        if maker:
            out |= {c: maker for c, role in caps if c not in out and role == "bulk"}
        have = [out[c] for (n, _b), on in rails.items() if n == net and block in (None, _b)
                for c, _role in on if c in out]  # fmt: skip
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
