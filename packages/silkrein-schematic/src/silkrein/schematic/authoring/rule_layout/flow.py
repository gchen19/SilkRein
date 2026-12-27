"""Which way each signal runs, and which end of a lying part is its left."""

from __future__ import annotations

import re
from collections import defaultdict

from ..part_identity import CONNECTOR
from ..part_identity.pin_names import name_role
from .values import AMPLIFIERS

_SINK = re.compile(r"\b(?:consumer|sink|receiver|load|downstream)\b", re.IGNORECASE)


_SOURCE = re.compile(r"\b(?:signal source|source|sensor|transmitter|upstream)\b", re.IGNORECASE)


_WAY = {"input": "in", "output": "out", "status": "out"}


def _port(net):
    """ "in" / "out" when the name of an open net says so: V_IN, IN_P, SIG_IN, OUT, VOUT2."""
    u = net.upper()
    if re.search(r"(?:^|_)[AVI]?IN(?:PUT)?\d*(?:$|[_+-])", u):
        return "in"
    if re.search(r"(?:^|_)[AVI]?OUT(?:PUT)?\d*(?:$|[_+-])", u):
        return "out"
    return None


def _word(text):
    """Does a text call the part a receiver ("in") or a source ("out")?"""
    a, b = _SINK.search(text), _SOURCE.search(text)
    return "in" if a and not b else "out" if b and not a else None


def _through(m, net):
    """The signal nets joined to ``net`` by series parts."""
    seen, todo = {net}, [net]
    while todo:
        k = todo.pop()
        for r, _p in m.nodes_of[k]:
            far = m.other(r, k) if r in m.two else None
            if far and far not in seen and m.c(far) == "S":
                seen.add(far)
                if not any(q in m.dev for q, _p2 in m.nodes_of[far]):
                    todo.append(far)
    return seen - {net}


def directions(m):
    """``{(chip, signal net): "in" | "out"}`` where the spec says it. For a chip whose own symbol
    names no pins, the name of the open net at the end of the path says it (``V_IN``, ``OUT``),
    or else what the spec calls the chip (a load, a source). Then the pin's own role, and last the
    net's declared driver. Of two chips on one net, the second is the opposite of the first."""
    raw = {str(p["ref"]): p for p in m.source["parts"]}
    driver = {n["name"]: re.split(r"[/.]", str(n.get("driver") or ""))[0] for n in m.source["nets"]}
    chips = [r for r in m.dev if r in m.reading.chips]
    out = {}
    for r in chips:
        said = _word(f"{raw[r].get('value') or ''}. {raw[r].get('purpose') or ''}")
        nets = defaultdict(set)
        for (q, p), n in m.d.net_of.items():
            if q == r and m.c(n) == "S":
                nets[n].add(_WAY.get(m.reading.role(r, p)))
        for n, pins in nets.items():
            ports = set()
            if r in m.strip:
                ports = {_port(k) for k in _through(m, n) if len(m.nodes_of[k]) == 1} - {None}
            if len(ports) == 1:
                out[r, n] = ports.pop()
            elif said and r in m.strip:
                out[r, n] = said
            elif len(pins - {None}) == 1:
                out[r, n] = (pins - {None}).pop()
            elif driver.get(n):
                out[r, n] = "out" if driver[n] == r else "in"
    for n, nodes in m.nodes_of.items():
        ends = sorted({r for r, _p in nodes if r in chips})
        if len(ends) == 2 and len([r for r in ends if (r, n) in out]) == 1:
            a, b = ends if (ends[0], n) in out else ends[::-1]
            if b in m.strip:
                out[b, n] = "in" if out[a, n] == "out" else "out"
    return out


_READS = {"control", "enable", "input", "reset", "clock", "supply"}  # a pin that only listens


def stays(m, n):
    """Does the net end on this sheet? Every chip pin on it only reads (a reset with its pull-up,
    a strap, a lamp behind its resistor), or an output drives a lamp here. An output nobody reads,
    or a bus line of a single chip, is there for another sheet and carries a tag (O12)."""
    ends = [(r, p) for r, p in m.nodes_of[n] if r in m.dev]
    others = {r for r, _p in m.nodes_of[n] if r in m.two}
    if not others:
        return False
    if m.types[n] == {"power_in"}:
        return True
    reset = (name_role(n, False) or ("",))[0] == "reset"
    if all(reset or m.reading.role(r, p) in _READS for r, p in ends):
        return True
    lit = (v for v in m.nodes.values() if v.kind == "V" and n in (v.nets[0], v.nets[-1]))
    return any(m.kind[r] == "LED" for v in lit for r in v.refs)


def signal_flow(m, strings):
    """``m.drv`` and ``m.use``: which parts drive and which read a net. ``m.left``: the net on
    the left of every part that lies in the path. ``m.fb``: ``{part: (net, net, device)}`` of the
    parts that lead back to their own device. A connector learns which way it faces."""
    m.drv, m.use = defaultdict(set), defaultdict(set)
    for r in m.dev:
        if r not in m.conn:
            _device_flow(m, r)
    for r in m.conn:
        _connector_flow(m, r, strings)
    joins = defaultdict(list)  # net -> [(part, net at its other end)]
    for r, a, b in m.S:
        joins[a].append((r, b))
        joins[b].append((r, a))
    m.fb = _feedback(m, joins)
    m.loops = _loop_inputs(m)
    fed = _distance(m, joins, sorted(n for n in m.drv if m.drv[n]))
    read = _distance(m, joins, sorted(n for n in m.use if m.use[n]))
    m.pot = {n: min(fed.get(n, 9), 9) - min(read.get(n, 9), 9) for n in m.cls}
    m.left = {}
    for r, a, b in m.S:
        if r in m.fb:
            m.left[r] = m.fb[r][0]
            continue
        pa, pb = m.pot[a], m.pot[b]
        if pa == pb:
            pa, pb = _pin_row(m, a), _pin_row(m, b)
        m.left[r] = a if pa <= pb else b


def _device_flow(m, r):
    """What leaves on the right is driven, what enters on the left is read; a transistor drives
    the nets on its top and bottom."""
    q = m.is_q(r)
    for _p, n, _t, _a, o in m.dev_pins(r, m.mirror[r])[0]:
        if not n or m.c(n) == "G" or (m.c(n) == "P" and n not in m.lane):
            continue
        if o[1] == 0:
            (m.drv if o[0] > 0 else m.use)[n].add(r)
        elif q:
            m.drv[n].add(r)


def _connector_flow(m, r, strings):
    """A connector the circuit is fed from stands on the left and faces right, one it feeds on
    the right (``CONNECTOR.faces``). A plain power connector says which it is; for a header with
    signals the count of its nets that others read decides."""
    pins = m.dev_pins(r)[0]
    score = sum(_reads(m, r, n) for _p, n, *_ in pins if n and m.c(n) != "G")
    legs = {n for refs, nets in strings if refs[0] in m.bridge for n in nets}
    if len(legs & {n for _p, n, *_ in pins}) > 2:
        score += 2  # the header that feeds and reads a bridge stands before it
    drawn = [n for _p, n, *_ in pins if n and (m.c(n) == "S" or n in m.lane)]
    drawn = [n for n in drawn if m.c(n) != "G"]
    way = _power_way(m, r)
    score = way or score
    m.mirror[r] = _turned_to(m, r, way or (1 if score > 0 or not drawn else -1))
    for n in drawn:
        (m.drv if score > 0 else m.use)[n].add(r)


def _turned_to(m, r, way):
    """The mirror state in which the pins of a connector leave to the right (1) or the left (-1):
    one symbol has them on its left, the next on its right."""
    return next((k for k in (None, "y") if face(m, r, k) == way), None)


def face(m, r, mirror):
    """The side the pins of a one-sided part leave on: right (1), left (-1), or neither (0)."""
    ways = {o[0] for *_pin, o in m.dev_pins(r, mirror)[0]}
    return ways.pop() if len(ways) == 1 else 0


def _power_way(m, r):
    """Which way a connector faces that carries nothing but power (O14); 0 for any other."""
    return {"right": 1, "left": -1, None: 0}[CONNECTOR.faces.get(power_flow(m, r))]


def backwards(m, r, mirror):
    """Does a connector that carries nothing but power face the wrong way (O14)?"""
    return face(m, r, mirror) * _power_way(m, r) < 0


def power_flow(m, r):
    """``input`` or ``output`` for a connector that carries nothing but power, else ``None``."""
    part = m.reading.parts[r]
    nets = {p.net for p in part.pins.values() if p.net}
    known = part.flow != "unknown" and all(m.c(n) != "S" or _in_line(m, r, n) for n in nets)
    return part.flow if known else None


def _in_line(m, r, n):
    """Is there nothing on the net but a fuse, a diode, a bead or a coil, and capacitors?"""
    kinds = {m.kind[q] for q, _p in m.nodes_of[n] if q != r}
    return kinds <= {"F", "D", "FB", "L", "C"} and bool(kinds - {"C"})


def _reads(m, r, n):
    """Is net ``n`` of connector ``r`` read (above 0) or driven (below 0) by the circuit?"""
    w = 1 if m.c(n) == "S" else 1.5
    if m.drv[n]:
        return -w
    if m.use[n]:
        return w
    if m.c(n) == "P":
        return 0.5 if n in m.lane or any(x != r for x, *_ in m.lr[n] + m.ud[n]) else 0
    far = [b if a == n else a for _s, a, b in m.S if n in (a, b)]
    return sum(w if m.use[k] else -w if m.drv[k] else 0 for k in far)


def _feedback(m, joins):
    """``{part: (net read, net driven, device)}`` of the parts from an output of a device back to
    its own input."""

    def reach(n, ban):
        seen, todo = {n}, [n]
        while todo:
            for r, k in joins[todo.pop()]:
                if r != ban and k not in seen and not m.drv[k]:
                    seen.add(k)
                    todo.append(k)
        return seen

    out = {}
    for r, a, b in m.S:
        for x, y in ((a, b), (b, a)):  # x driven by a device that reads y
            for dev in sorted(m.drv[x]):
                if not m.drv[y] and any(dev in m.use[k] for k in reach(y, r)):
                    out[r] = (y, x, dev)
    for _ in range(4):  # the rest of a series chain in the same loop
        for r, a, b in m.S:
            if r in out:
                continue
            for x, y in ((a, b), (b, a)):
                rest = [q for q, _n in joins[x] if q != r]
                private = not m.use[x] and not m.drv[x] and len(m.nodes_of.get(x, ())) == 2
                if rest and private and all(q in out for q in rest):
                    out[r] = (y, x, out[rest[0]][2])
    return out


def _loop_inputs(m):
    """The inverting inputs an amplifier's feedback returns to (O3), through a part or straight."""
    amps = {dev for _a, _b, dev in m.fb.values() if m.kind[dev] in AMPLIFIERS}
    amps |= {r for r, n in m.taps if m.kind[r] in AMPLIFIERS and m.c(n) == "S"}
    return {
        n for (r, p), n in m.d.net_of.items() if r in amps and m.reading.role(r, p) == "inverting"
    }


def _distance(m, joins, start):
    """How many series parts away each net is from the nets of ``start``."""
    dist, todo = dict.fromkeys(start, 0), list(start)
    while todo:
        x = todo.pop(0)
        for r, k in joins[x]:
            if r not in m.fb and k not in dist:
                dist[k] = dist[x] + 1
                todo.append(k)
    return dist


def _pin_row(m, n):
    """The highest row on which a device meets the net."""
    pins = (q for r in m.dev for q in m.dev_pins(r, m.mirror[r])[0])
    return min((at[1] for _p, k, _t, at, _o in pins if k == n), default=0)
