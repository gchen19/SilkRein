"""Which way a signal runs, from what the spec and the net graph say, and which chips get a box because of it.

    directions(m)              {(ref, net): "in" | "out"} for the signal pins of chips where something says so
    awkward(d, ref, facts)     a project symbol whose pin sides fight the flow (supply on the right, a net on both sides, ...)

Order of the evidence, strongest first:
  1. the net graph: the pin meets, through series parts only, an open port of the sheet whose name says IN or OUT;
  2. the part is said to be an end of the chain ("downstream consumer", "sink", "load"; "signal source", "sensor");
  3. the pin is said to be one ("3=SIG (output, ...)"), or the net names its driver;
  4. the other end of a net between two chips is the opposite of the known end.
"""
from __future__ import annotations

import re

from kit import is_ground_net, is_power_net

_SINK = re.compile(r"\b(?:consumer|sink|receiver|load|downstream)\b", re.IGNORECASE)
_SOURCE = re.compile(r"\b(?:signal source|source|sensor|transmitter|upstream)\b", re.IGNORECASE)
_PIN = re.compile(r"\b(\w{1,4})\s*=\s*([A-Za-z0-9_+~/-]+)\s*\(([^)]*)\)")


def _port(net):
    """"in" / "out" when the name of an open net says so: V_IN, IN_P, SIG_IN, OUT, VOUT2."""
    u = net.upper()
    if re.search(r"(?:^|_)[AVI]?IN(?:PUT)?\d*(?:$|[_+-])", u):
        return "in"
    if re.search(r"(?:^|_)[AVI]?OUT(?:PUT)?\d*(?:$|[_+-])", u):
        return "out"
    return None


def _word(text, first, second):
    a, b = first.search(text), second.search(text)
    return "a" if a and not b else "b" if b and not a else None


def directions(m):
    raw = {str(p["ref"]): p for p in m.source["parts"]}
    chips = [r for r in m.dev if r not in m.conn and re.match(r"(U|IC)\d", r)]
    out = {}

    def through(n):
        """Nets joined to `n` by series parts (signal nets only)."""
        seen, todo = {n}, [n]
        while todo:
            k = todo.pop()
            for r, _p in m.nodes_of[k]:
                if r in m.two:
                    o = m.other(r, k)
                    if o and o not in seen and m.c(o) == "S":
                        seen.add(o)
                        if not any(q in m.dev for q, _p2 in m.nodes_of[o]):
                            todo.append(o)
        return seen - {n}
    for r in chips:
        text = f"{raw[r].get('value') or ''}. {raw[r].get('purpose') or ''}"
        end = _word(text, _SINK, _SOURCE)
        said = {p: _word(w, re.compile(r"\binput\b", re.IGNORECASE), re.compile(r"\boutput\b", re.IGNORECASE))
                for p, _n, w in _PIN.findall(text)}
        nets = {}
        for (q, p), n in m.d.net_of.items():
            if q == r and m.c(n) == "S":
                nets.setdefault(n, []).append(str(p))
        for n, pads in nets.items():
            guess = all(m.facts["pins"].get(f"{r}.{p}", {}).get("name_source") != "symbol" for p in pads)
            ports = {_port(k) for k in through(n) if len(m.nodes_of[k]) == 1} - {None} if guess else set()
            pin = {said.get(p) for p in pads} - {None}
            if len(ports) == 1:
                out[r, n] = ports.pop()
            elif end and guess:
                out[r, n] = "in" if end == "a" else "out"
            elif len(pin) == 1:
                out[r, n] = "in" if pin.pop() == "a" else "out"
            elif drv := next((str(k["driver"]) for k in m.source["nets"] if k["name"] == n and k.get("driver")), ""):
                out[r, n] = "out" if re.split(r"[/.]", drv)[0] == r else "in"
    for n in m.nodes_of:
        ends = sorted({r for r, _p in m.nodes_of[n] if r in chips})
        if len(ends) == 2 and len([r for r in ends if (r, n) in out]) == 1:
            a, b = ends if (ends[0], n) in out else ends[::-1]
            if all(m.facts["pins"].get(f"{b}.{p}", {}).get("name_source") != "symbol" for r, p in m.nodes_of[n] if r == b):
                out[b, n] = "in" if out[a, n] == "out" else "out"
    return out


def awkward(d, ref, facts):
    """The pins of a two-sided project symbol stand in package order, and that order fights the drawing: one net leaves on both
    sides, or the chip is fed from the right, or what it feeds leaves on the left. Such a chip is drawn as a functional box."""
    pins = [q for q in d.pins(ref) if q.net and q.type != "no_connect"]
    side = {}
    role = lambda q: facts["pins"].get(f"{ref}.{q.num}", {}).get("role")
    for q in pins:
        side.setdefault(q.net, set()).add(q.out[0])
    if any({1, -1} <= s for n, s in side.items() if not is_ground_net(n)):
        return True
    fed = {q.out[0] for q in pins if role(q) == "supply_in" and is_power_net(q.net) and q.out[0]}
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    far = lambda q: [(r, k.net) for (r, _p), n in d.net_of.items() if n == q.net and r in two for k in d.pins(r) if k.net != q.net]
    lamp = lambda q: any(re.match(r"LED|D\d", r) or any(re.match(r"LED|D\d", r2) for (r2, _p), n in d.net_of.items() if n == k) for r, k in far(q) if k)
    gives = {q.out[0] for q in pins if q.out[0] and (role(q) in ("output", "switch") and is_power_net(q.net) or role(q) == "switch" or
                                                    role(q) not in ("ground", "supply_in") and lamp(q))}
    return fed == {1} or gives == {-1}


def path_cost(m, s, pullup):
    """How far the power path is from one straight line: supply, chip, inductor, output."""
    out = 0.0
    role = lambda r, p: m.facts["pins"].get(f"{r}.{p}", {}).get("role")
    for r in m.conv:
        if r not in s.at:
            continue
        pins = m.dev_pins(r, s.opt[r].get("mir"), s.opt[r].get("plan"))[0]
        left = [(at[1], p, n) for p, n, _t, at, o in pins if o[0] < 0 and n]
        right = [(at[1], p, n) for p, n, _t, at, o in pins if o[0] > 0 and n]
        fed = [y for y, p, n in left if role(r, p) == "supply_in" and n in m.lane]
        coil = [y for y, _p, n in right if any(m.kind[q] == "L" for q, _k in m.nodes_of[n] if q in m.two)]
        gives = coil or [y for y, _p, n in right if n in m.lane]
        if fed and r in m.strip:
            out += 3 * (min(fed) > min(y for y, *_ in left))
            out += 2 * bool(gives and min(fed) != min(gives))
        for q, a, b in m.S:                                           # an inductor from the switch pin to the output lies in the line
            if q in s.at and m.kind[q] in ("L", "FB", "F"):
                for x, y in ((a, b), (b, a)):
                    if s.opt[q].get("pose", "S") != "S" and r in m.drv[x] and any(n == x for _y, _p, n in right) and y in m.lane and not any(n == y for _y, _p, n in left):
                        out += 16
                    elif r in m.drv[x] and any(n == x for _y, _p, n in right) and y in m.lane:      # what hangs on the output hangs from that line
                        line = s.y[s.key.index((q, 0))]
                        out += 4 * sum(1 for v in s.at if v in m.nodes and m.nodes[v].kind == "V" and m.nodes[v].nets[0] == y and
                                       not (pullup(m.nodes[v]) and not s.opt[v].get("wired")) and s.y[s.key.index((v, 0))] != line)
    for n in s.at:                                                    # a part on a drawn rail that takes the rail by name: two styles
        if n in m.nodes and pullup(m.nodes[n]) and not s.opt[n].get("wired"):
            out += 9
    return out
