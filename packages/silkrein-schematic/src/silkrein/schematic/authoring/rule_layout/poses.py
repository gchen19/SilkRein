"""How a transistor or a shunt reference stands: its current runs down the page (O14)."""

from __future__ import annotations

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
