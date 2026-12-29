"""How a transistor or a shunt reference stands: its current runs down the page (O14)."""

from __future__ import annotations

from ..part_identity.kinds import TRANSISTORS
from .values import CHIPS

_LEVEL = {"P": 2, "S": 1, "G": 0}
_WAY = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def level(m, n):
    """How high a net lies: a supply 2, a signal 1, ground 0, a negative supply -1."""
    return -1 if n in m.neg else _LEVEL[m.c(n)]


def turns(m):
    """``{ref: rotation}`` of the upright parts whose symbol draws the current across the sheet,
    as KiCad's shunt references do."""
    out = {}
    for r in sorted(m.upright):
        want = {p: _WAY[way] for p, way in m.reading.sides(r).items()}
        if len(want) < 3:
            continue
        for rot in (0, 90, 270, 180):
            for mirror in (None, "x"):
                m.d.place(r, (0, 0), rot, mirror)
                if all(q.out == want.get(q.num, q.out) for q in m.d.pins(r)):
                    break
            else:
                continue
            if rot:
                out[r] = rot
            break
    return out


def standing(m, r):
    """How a plain part stands. A pair of diodes has its common pin at a supply up and at a ground
    down. A pot, or another plain part with a track or a contact between its top and its bottom
    pin, is upside-down when it would have a ground over a signal or a signal over a supply."""
    if r in m.strip or r in m.conn or r in m.turn or m.reading.kind(r) in CHIPS | TRANSISTORS:
        return None
    ends = {}
    for _p, n, _t, _a, o in m.dev_pins(r)[0]:
        if o[0] == 0:
            ends.setdefault(o, []).append(n)
    if m.reading.kind(r) == "diode" and len(ends) == 1:
        return _pair(m, *ends.popitem())
    if len(ends) != 2 or any(len(v) != 1 or v[0] is None for v in ends.values()):
        return None
    return "x" if level(m, ends[0, -1][0]) < level(m, ends[0, 1][0]) else None


def _pair(m, out, nets):
    """Upside-down when the common pin of a diode pair, which leaves at ``out``, would hang from
    its supply or stand on its ground: the symbol there points the other way."""
    if len(nets) != 1 or nets[0] is None:
        return None
    way = {2: (0, -1), 0: (0, 1), -1: (0, 1)}.get(level(m, nets[0]), out)
    return "x" if way != out else None


def upright(m, r):
    """Upside-down when the symbol draws the pin at the higher potential at the bottom. The
    convention of the kind says which pin that is (the source of a P-channel transistor); for a
    transistor of unknown kind the nets say it."""
    pins = m.dev_pins(r)[0]
    ends = {o: (p, n) for p, n, _t, _a, o in pins if o[0] == 0 and n}
    if len(ends) < 2:
        return None
    (top, a), (_low, b) = ends[0, -1], ends[0, 1]
    side = m.reading.sides(r).get(top)
    if side in ("up", "down"):
        return "x" if side == "down" else None

    def height(n):
        if m.c(n) != "S":
            return level(m, n)
        far = [q if p == n else p for _refs, (p, *_mid, q) in m.branches if n in (p, q)]
        far = [v for v in (level(m, k) for k in far) if v != 1]
        return sum(far) / len(far) if far else 1

    return "x" if height(a) < height(b) else None
