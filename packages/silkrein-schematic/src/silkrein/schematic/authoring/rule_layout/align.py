"""The last straightening: like parts end on one line, and leads lose a needless bend.

A standing part slides along its own leads, so nothing else moves. Every slide that would add a
fault to the drawing is taken back.
"""

from __future__ import annotations

from collections import defaultdict

from .connectivity import netcheck
from .counts import metrics
from .grid import G, on_segment

FAR = 16 * G  # longest slide


def _r(v):
    return round(v, 4)


class _Unit:
    """A string of standing two-pin parts joined pin to pin: upper and lower end, and the free
    lead at both."""

    def __init__(self, parts, top, bot):
        self.parts, self.top, self.bot = parts, top, bot


def _units(d):
    stand = {}
    for r in d.parts:
        q = d.pins(r)
        if len(q) == 2 and {k.out for k in q} == {(0, -1), (0, 1)}:
            stand[r] = tuple(sorted(q, key=lambda k: k.at[1]))
    count = defaultdict(int)
    for r in d.parts:
        for q in d.pins(r):
            count[q.net] += 1
    out, used = [], set()
    for r in sorted(stand, key=lambda r: (stand[r][0].at[1], r)):
        if r in used:
            continue
        run = [r]
        while True:
            low = stand[run[-1]][1]
            nx = [
                k
                for k, (a, _b) in stand.items()
                if k not in used
                and k not in run
                and a.net == low.net
                and count[a.net] == 2
                and a.at[0] == low.at[0]
                and 0 <= a.at[1] - low.at[1] <= 3 * G
            ]
            if not nx:
                break
            run.append(nx[0])
        used |= set(run)
        out.append(_Unit(run, stand[run[0]][0], stand[run[-1]][1]))
    return out


def _lead(d, pin, sg):
    """(length of the bare lead at this pin along `sg`, the glyph that sits right at the pin or
    None)."""
    x, y = pin.at
    here = [(a, b) for n, a, b in d.wires if n == pin.net and pin.at in (a, b)]
    glyph = [g for g in d.powers if g[1] == pin.at]
    if not here and len(glyph) == 1:
        return FAR, glyph[0]
    if len(here) != 1 or glyph or any(lb[1] == pin.at for lb in d.labels):
        return 0.0, None
    others = (
        {q.at for r in d.parts for q in d.pins(r)}
        | {g[1] for g in d.powers}
        | {lb[1] for lb in d.labels}
    )
    length, at = 0.0, pin.at
    while True:
        nx = [(b if a == at else a) for n, a, b in d.wires if n == pin.net and at in (a, b)]
        nx = [p for p in nx if p[0] == x and (p[1] - at[1]) * sg > 0]
        if len(nx) != 1:
            return length, None
        lo, hi = sorted((at[1], nx[0][1]))
        stops = [
            v
            for n, a, b in d.wires
            if n == pin.net
            for v in (a[1], b[1])
            if (a[0] == x and lo < a[1] < hi and v == a[1])
            or (
                a[1] == b[1]
                and v == a[1]
                and lo < v < hi
                and min(a[0], b[0]) <= x <= max(a[0], b[0])
            )
        ]
        end = nx[0][1] if not stops else (min(stops) if sg > 0 else max(stops))
        length, at = abs(end - y), (x, end)
        if (
            stops
            or at in others
            or sum(1 for n, a, b in d.wires if n == pin.net and at in (a, b)) != 2
        ):
            return length, None


def _above(d, u, up):
    """Another pin stands on the same line at this end (the string goes on past a tap)."""
    pin, sg = (u.top, -1) if up else (u.bot, 1)
    return any(
        q.net == pin.net
        and q.at[0] == pin.at[0]
        and q.out == (0, -sg)
        and 0 <= (q.at[1] - pin.at[1]) * sg <= 60 * G
        for r in d.parts
        if r not in u.parts
        for q in d.pins(r)
    )


def _bad(d):
    c = metrics(d)["counts"]
    return sum(c.values())


def _slide(d, u, dy):
    """Move the unit by dy (down positive) along its leads; the leads and a glyph at its end
    follow. False when it got worse."""
    save = (list(d.wires), list(d.powers), dict(d.parts), dict(d.text), list(d.notes), set(d.local))
    was = _bad(d)
    inner = {q.at for r in u.parts for q in d.pins(r)} - {u.top.at, u.bot.at}

    def move(p):
        return (p[0], _r(p[1] + dy))

    wires = []
    for n, a, b in d.wires:
        wires.append((n, move(a), move(b)) if a in inner and b in inner else (n, a, b))
    caps = {r: d.captions(r) for r in u.parts}
    for r in u.parts:
        p = d.parts[r]
        d.place(r, (p.at_mm[0], p.at_mm[1] + dy), p.rotation_deg, p.mirror)
        d.text[r] = tuple((x, y + dy, j) for x, y, j in caps[r])
    d.notes = [
        (t, (at[0], _r(at[1] + dy)) if t.split(":")[0] in u.parts else at) for t, at in d.notes
    ]
    for pin, sg in ((u.top, -1), (u.bot, 1)):
        g = next(
            (
                g
                for g in d.powers
                if g[1] == pin.at and not any(pin.at in (a, b) for n, a, b in wires if n == pin.net)
            ),
            None,
        )
        if g:
            d.powers = [
                (n, move(at), rot) if (n, at, rot) == g else (n, at, rot) for n, at, rot in d.powers
            ]
            if g[1] in d.local:
                d.local = d.local - {g[1]} | {move(g[1])}
            continue
        if dy * sg < 0:  # the lead grows
            wires.append((pin.net, pin.at, move(pin.at)))
        else:  # the lead shrinks: cut it at the pin's new place
            to, y0 = move(pin.at), pin.at[1]
            out = []
            for n, a, b in wires:
                if (
                    n == pin.net
                    and a[0] == b[0] == to[0]
                    and (min(a[1], b[1]) - y0) * sg >= -1e-6
                    and (max(a[1], b[1]) - y0) * sg >= -1e-6
                ):
                    lo, hi = sorted((a, b), key=lambda p: (p[1] - y0) * sg)
                    if (hi[1] - to[1]) * sg <= 1e-6:
                        continue
                    if (lo[1] - to[1]) * sg < 0:
                        lo = to
                    out.append((n, lo, hi))
                else:
                    out.append((n, a, b))
            wires = out
    d.wires = wires
    if _bad(d) > was:
        d.wires, d.powers, d.parts, d.text, d.notes, d.local = save
        return False
    return True


def align(d, cls):
    """Bring the ends of neighbouring standing parts on one line."""

    def c(n):
        return cls.get(n, "S")

    units = _units(d)
    row = defaultdict(list)
    for u in units:
        kind = c(u.top.net) + c(u.bot.net)
        if kind == "SS" and _above(d, u, True) and _above(d, u, False):
            up, dn = _lead(d, u.top, -1)[0], _lead(d, u.bot, 1)[0]
            k = round((dn - up) / 2 / G) * G
            if k:
                _slide(d, u, _r(k))
        elif (kind == "SG" and not _above(d, u, True)) or (
            kind == "PS" and not _above(d, u, False)
        ):
            row[kind].append(u)
    chips = [d.body(r) for r in d.parts if len(d.pins(r)) > 3]
    for kind, us in row.items():
        us.sort(key=lambda u: u.top.at[0])
        runs = []
        for u in us:  # neighbours: no chip stands between them
            x = u.top.at[0]
            prev = runs[-1][-1].top.at[0] if runs else None
            if (
                prev is not None
                and x > prev
                and not any(prev < (b[0] + b[2]) / 2 < x for b in chips)
            ):
                runs[-1].append(u)
            else:
                runs.append([u])
        for run in runs:

            def at(u, kind=kind):
                return (u.bot if kind == "SG" else u.top).at[1]

            goal = max(map(at, run)) if kind == "SG" else min(map(at, run))
            for u in run:
                k = _r(goal - at(u))
                if (
                    k
                    and abs(k) <= FAR
                    and _lead(d, u.bot if k > 0 else u.top, 1 if k > 0 else -1)[0] >= abs(k) - 1e-6
                ):
                    _slide(d, u, k)


def over_wire(d):
    """A standing part whose own glyph sits at its far pin and whose other lead runs aside
    before it turns away from the part (a pull-up beside the wire it pulls) moves over that
    turn: the lead is straight. True when something moved."""
    moved = False
    for r in sorted(d.parts):
        q = d.pins(r)
        if len(q) != 2 or {k.out for k in q} != {(0, -1), (0, 1)}:
            continue
        for pin, far in (q, q[::-1]):
            glyph = [g for g in d.powers if g[1] == far.at]
            at_far = [w for w in d.wires if w[0] == far.net and far.at in w[1:]]
            lead = [w for w in d.wires if w[0] == pin.net and pin.at in w[1:]]
            if len(glyph) != 1 or at_far or len(lead) != 1 or lead[0][1][1] != lead[0][2][1]:
                continue
            turn = lead[0][2] if lead[0][1] == pin.at else lead[0][1]
            on = [w for w in d.wires if w[0] == pin.net and turn in w[1:] and w != lead[0]]
            if (
                len(on) != 1
                or on[0][1][0] != on[0][2][0]
                or any(lb[0] == pin.net and on_segment(lb[1], *lead[0][1:]) for lb in d.labels)
                or any(g[1] in (turn, pin.at) for g in d.powers)
            ):
                continue
            end = on[0][2] if on[0][1] == turn else on[0][1]
            if (end[1] - turn[1]) * pin.out[1] <= 0:
                continue
            dx = turn[0] - pin.at[0]
            save = (
                list(d.wires),
                list(d.powers),
                dict(d.parts),
                dict(d.text),
                list(d.notes),
                set(d.local),
            )
            was, caps, p = (_bad(d), netcheck(d)), d.captions(r), d.parts[r]
            d.place(r, (p.at_mm[0] + dx, p.at_mm[1]), p.rotation_deg, p.mirror)
            d.text[r] = tuple((x + dx, y, j) for x, y, j in caps)
            d.wires = [w for w in d.wires if w != lead[0]]
            d.powers = [
                (n, (_r(at[0] + dx), at[1]), rot) if (n, at, rot) == glyph[0] else (n, at, rot)
                for n, at, rot in d.powers
            ]
            d.notes = [
                (t, (_r(at[0] + dx), at[1])) if t.split(":")[0] == r else (t, at)
                for t, at in d.notes
            ]
            d.local = {(_r(at[0] + dx), at[1]) if at == glyph[0][1] else at for at in d.local}
            # another pin may have hung on the lead that is gone
            if _bad(d) > was[0] or not netcheck(d) <= was[1]:
                d.wires, d.powers, d.parts, d.text, d.notes, d.local = save
                continue
            moved = True
            break
    return moved
