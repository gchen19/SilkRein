"""What arm B settles before it places anything.

    pair_order(spec, boxes)   a connector whose D+ / D- pins stand the other way round than on the part they run to gets a copy
                              of its symbol with the two groups exchanged: the pair then runs straight instead of crossing once
    serves(d, spec, cap, net) the one part a bypass capacitor is there for, by the spec's own words, or None
"""
from __future__ import annotations

import copy
import re

from kit import Drawing, is_ground_net, is_power_net


def _polarity(net):
    """("USB", +1) for USB_DP / USB_D+ / LVDS_P, ("USB", -1) for the other one; None for anything else."""
    for rx in (r"(.*?)[_ ]?D(P|\+|M|N|-)((?:[_ ].*)?)$", r"(.*?)(?:[_ ](P|N)|(\+|-))$"):
        if m := re.fullmatch(rx, net, re.IGNORECASE):
            s = next(g for g in m.groups()[1:] if g)
            return (m[1] + (m[3] or "" if rx.startswith("(.*?)[_ ]?D") else ""), 1 if s.upper() in ("P", "+") else -1)
    return None


def _exchange(block, ys):
    """The symbol text with the pins `{number: new y}` moved."""
    out, i = [], 0
    for m in re.finditer(r"\(pin\s+\w+\s+\w+", block):
        depth = 0
        for j in range(m.start(), len(block)):
            depth += {"(": 1, ")": -1}.get(block[j], 0)
            if depth == 0:
                break
        pin = block[m.start():j + 1]
        num = re.search(r'\(number\s+"([^"]*)"', pin)
        if num and num[1] in ys:
            pin = re.sub(r"\(at\s+(\S+)\s+(\S+)", lambda q: f"(at {q[1]} {ys[num[1]]}", pin, count=1)
        out += [block[i:m.start()], pin]
        i = j + 1
    return "".join([*out, block[i:]])


def pair_order(spec, boxes):
    d = Drawing(copy.deepcopy(spec))
    for r in d.parts:
        d.place(r, (0, 0))
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    nets = {n["name"]: [(r, str(p)) for r, p in n["nodes"]] for n in spec["nets"]}
    pairs = {}
    for n in nets:
        if (q := _polarity(n)) and not is_ground_net(n) and not is_power_net(n):
            pairs.setdefault(q[0], {})[q[1]] = n
    pairs = [v for v in pairs.values() if len(v) == 2]
    for v in pairs:
        plus, minus = v[1], v[-1]
        for r in sorted({r for r, _p in nets[plus]} & {r for r, _p in nets[minus]} - two - set(boxes)):
            if not re.match(r"[JP]\d", r):
                continue
            mine = {n: [q for q in d.pins(r) if q.net == n] for n in (plus, minus)}
            if len({q.out for qs in mine.values() for q in qs}) != 1 or len(mine[plus]) != len(mine[minus]) or mine[plus][0].out[1]:
                continue
            for o in sorted({q for q, _p in nets[plus]} & {q for q, _p in nets[minus]} - two - {r}):
                there = {n: [q.at[1] for q in d.pins(o) if q.net == n and q.out[1] == 0] for n in (plus, minus)}
                if o in boxes or not there[plus] or not there[minus]:
                    continue
                up = lambda a, b: max(a) < min(b)
                a, b = ([q.at[1] for q in mine[n]] for n in (plus, minus))
                if not (up(a, b) and up(there[minus], there[plus]) or up(b, a) and up(there[plus], there[minus])):
                    continue
                lib = d.parts[r].symbol
                block = next((t for t in d.cat.all_blocks() if re.search(rf'\(symbol\s+"{re.escape(lib)}"', t)), None)
                if block is None:
                    continue
                order = lambda qs: sorted(qs, key=lambda q: q.at[1])
                ys = {}
                for q, w in [*zip(order(mine[plus]), order(mine[minus])), *zip(order(mine[minus]), order(mine[plus]))]:
                    ys[q.num] = round(-w.at[1], 4)                    # symbol coordinates run upwards
                new = f"rule_layout:{lib.split(':', 1)[-1]}_{r}"
                spec = copy.deepcopy(spec)
                spec.setdefault("_lib_symbols", {})[new] = _exchange(block, ys).replace(f'"{lib}"', f'"{new}"', 1) \
                    .replace(f'(symbol "{lib.split(":", 1)[-1]}_', f'(symbol "{new.split(":", 1)[-1]}_')
                next(p for p in spec["parts"] if p["ref"] == r)["symbol"] = new
                break
    return spec


_PLAIN = {"decap", "bypass", "decoupling", "decoupler", "capacitor", "supply", "input", "output", "bulk", "rail", "power", "local", "near", "with", "from", "this"}


def serves(d, spec, cap, net):
    raw = {str(p["ref"]): p for p in spec["parts"]}
    p = raw.get(cap, {})
    on = {r for (r, _p), n in d.net_of.items() if n == net and r != cap and re.match(r"(U|IC|J|P|Q)\d", r)}
    if (said := str(p.get("decouples") or "").partition(".")[0]) in on:
        return said
    text = str(p.get("purpose") or "")
    named = {r for r in on if re.search(rf"(?<![A-Za-z0-9_]){re.escape(r)}(?![0-9_])", text)}
    if len(named) == 1:
        return named.pop()
    words = lambda t: set(re.findall(r"[a-z]{4,}", t.lower())) - _PLAIN
    hit = {r for r in on if words(text) & words(f"{raw[r].get('value') or ''} {raw[r].get('purpose') or ''}")}
    if len(hit) == 1:
        return hit.pop()
    chips = {r for r in on if r[0] in "UI"}
    if len({str(raw[r].get("subsystem") or "") for r in on}) > 1:
        chips = {r for r in chips if raw[r].get("subsystem") == p.get("subsystem")}
        if len(chips) == 1:
            return chips.pop()
    return None
