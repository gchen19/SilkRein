"""SR-1892 / SR-2042 — the ``pin_order`` section of the channel report.

An IC against each part it shares >= ``min_shared`` signal nets with. Round 4
of SR-1892 (three agents, ``rp2040_min``) found the single ``crossings`` number
unusable on its own: it read 3 for the flash at rotation 0 and at 270, it did
not say which nets crossed, and it could not tell a crossing the pinout forces
(RUN lands on the far end of the header) from one a rotation removes. One
agent spent a build turning the flash and reverted. So each row now carries
four things:

* ``crossings`` — crossings among the straight pin-to-pin connections now;
* ``by_rotation`` — the same count with the neighbour turned about its own
  centre by each candidate angle (``"0"`` is now), so the effect of every
  rotation is on the page instead of being inferred from one number;
* ``crossing_nets`` — the nets taking part, with how many crossings each is in;
* ``detour`` — the fewest nets (greedy) that, taken the long way round a part
  or to another layer, leave the rest crossing-free where the parts stand:
  seven crossings that are all one net (RUN) are one detour, not seven problems;
* ``forced`` / ``forced_by`` — the floor the pinout sets, and the nets that
  set it.

``forced`` is a property of the two pinouts, not of the placement: read the
shared nets in order round each part's perimeter; the connections can be drawn
on one layer without crossing exactly when one cyclic order is the reverse of
the other. The fewest crossings is the fewest inversions over every place the
two cycles can be cut open — a cut is a track going round the back of a part
instead of straight across. Turning or moving either part does not change a
cyclic order, so no placement goes below ``forced`` on one layer; the
difference ``crossings - forced`` is what placement (or a longer way round)
can still remove. A single-row part (a pin header) can be approached from
either side, so it is read in both directions.

Model limits: straight connections, pad centres, one layer, tracks stay
outside both parts' pad rings. A track that passes between two pins of a
header, or under a body, can beat ``forced``; where the straight-line count at
some rotation already does, ``forced`` is lowered to it.
"""
from __future__ import annotations

import math

from .placement_board import BoardPad, BoardPart, PlacedBoard

_ROW_ASPECT = 3.0          # a part this elongated is a row (header): only 180 makes sense
_MAX_NETS = 6              # crossing_nets / forced_by entries per row
_COLLINEAR_MM = 0.05


def _r(v: float) -> float:
    return round(float(v), 3)


def _crossing_pairs(links: list[tuple]) -> list[tuple[int, int]]:
    """Index pairs of ``links`` (``(net, a_xy, b_xy)``) whose straight segments cross."""
    from .routability_oracle import _segments_cross
    return [(i, j) for i, (_n, a, b) in enumerate(links) for j in range(i + 1, len(links))
            if _segments_cross(a, b, links[j][1], links[j][2])]


def _tally(nets: list[str], pairs: list[tuple[int, int]]) -> dict[str, int]:
    """``{net: crossings it takes part in}``, most-crossed first, capped."""
    count: dict[str, int] = {}
    for i, j in pairs:
        count[nets[i]] = count.get(nets[i], 0) + 1
        count[nets[j]] = count.get(nets[j], 0) + 1
    top = sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:_MAX_NETS]
    return dict(top)


def _detour(nets: list[str], pairs: list[tuple[int, int]]) -> list[str]:
    """Nets to take out of the straight-line drawing, most-crossed first, until
    nothing crosses."""
    out: list[str] = []
    left = list(pairs)
    while left:
        count: dict[int, int] = {}
        for i, j in left:
            count[i] = count.get(i, 0) + 1
            count[j] = count.get(j, 0) + 1
        worst = max(sorted(count, key=lambda k: nets[k]), key=lambda k: count[k])
        out.append(nets[worst])
        left = [pair for pair in left if worst not in pair]
    return out


def _perimeter_orders(points: list[tuple[float, float]], centre) -> list[list[int]]:
    """Indices of ``points`` in clockwise order (on screen, y down) round
    ``centre`` — one order for a part with a real perimeter, both directions
    for points on one line (a single-row header is reachable from either
    side, so its reading direction is free)."""
    n = len(points)
    if n < 3:
        return [list(range(n))]
    (x0, y0), far = points[0], max(points, key=lambda p: math.dist(p, points[0]))
    dx, dy = far[0] - x0, far[1] - y0
    norm = math.hypot(dx, dy) or 1.0
    if all(abs((p[0] - x0) * dy - (p[1] - y0) * dx) / norm <= _COLLINEAR_MM for p in points):
        along = sorted(range(n), key=lambda i: (points[i][0] - x0) * dx + (points[i][1] - y0) * dy)
        return [along, along[::-1]]
    return [sorted(range(n), key=lambda i: math.atan2(points[i][1] - centre[1],
                                                      points[i][0] - centre[0]))]


def _inversions(seq: list[int]) -> list[tuple[int, int]]:
    """Out-of-order pairs of ``seq``, as pairs of its values."""
    return [(seq[i], seq[j]) for i in range(len(seq)) for j in range(i + 1, len(seq))
            if seq[i] > seq[j]]


def _forced(a_orders: list[list[int]], b_orders: list[list[int]],
            prefer: frozenset = frozenset()) -> tuple[int, list[int]]:
    """``(fewest crossings, link indices that force them)`` for two parts'
    perimeter orders of the same links.

    Clockwise round A must meet counter-clockwise round B for a crossing-free
    drawing, so B is read reversed; then the minimum over every cut of both
    cycles of the inversion count. The forcing links are found greedily on
    the best cut: drop the link in the most inversions until none are left.
    Several cuts can tie (a swapped pair read one way round is a displaced
    end pin read the other); the tie goes to the cut whose inversions involve
    the most links in ``prefer`` — the ones that cross as placed — so the nets
    named are the ones the caller is already looking at.
    """
    best: list[tuple[int, int]] | None = None
    best_hits = 0
    for a in a_orders:
        n = len(a)
        for b in b_orders:
            rev = b[::-1]
            for ca in range(n):
                a_cut = a[ca:] + a[:ca]
                rank = {link: k for k, link in enumerate(a_cut)}
                for cb in range(n):
                    inv = _inversions([rank[link] for link in rev[cb:] + rev[:cb]])
                    if best is not None and len(inv) > len(best):
                        continue
                    pairs = [(a_cut[i], a_cut[j]) for i, j in inv]
                    hits = sum(1 for pair in pairs for k in pair if k in prefer)
                    if best is None or len(inv) < len(best) or hits > best_hits:
                        best, best_hits = pairs, hits
    if not best:
        return 0, []
    pairs, by = list(best), []
    while pairs:
        tally: dict[int, int] = {}
        for i, j in pairs:
            tally[i] = tally.get(i, 0) + 1
            tally[j] = tally.get(j, 0) + 1
        worst = max(sorted(tally), key=lambda k: tally[k])
        by.append(worst)
        pairs = [pair for pair in pairs if worst not in pair]
    return len(best), by


def _centre(part: BoardPart) -> tuple[float, float]:
    rect = part.copper_rect
    return ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)


def _row(a: BoardPart, b: BoardPart, a_pad: dict, b_pad: dict) -> dict:
    rect = b.copper_rect
    cx, cy = _centre(b)

    def turned(at, deg):
        # +deg is KiCad's rotation: counter-clockwise on a y-down screen.
        rad = math.radians(-deg)
        dx, dy = at[0] - cx, at[1] - cy
        return (cx + dx * math.cos(rad) - dy * math.sin(rad),
                cy + dx * math.sin(rad) + dy * math.cos(rad))

    def links(deg) -> list[tuple]:
        """``(net, a pad centre, b pad centre turned by deg)`` — per net the
        closest pair of pads at that rotation."""
        out = []
        for net, bps in sorted(b_pad.items()):
            pa, pb = min(((pa.at, turned(pb.at, deg)) for pa in a_pad[net] for pb in bps),
                         key=lambda s: math.dist(*s))
            out.append((net, pa, pb))
        return out

    now = links(0)
    nets = [link[0] for link in now]
    now_pairs = _crossing_pairs(now)
    now_len = sum(math.dist(link[1], link[2]) for link in now)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    row_like = max(w, h) > _ROW_ASPECT * max(min(w, h), 1e-6)
    by_rotation = {"0": len(now_pairs)}
    scored = []
    for deg in ((180,) if row_like else (90, 180, 270)):
        turned_links = links(deg)
        n = len(_crossing_pairs(turned_links))
        by_rotation[str(deg)] = n
        scored.append((n, sum(math.dist(link[1], link[2]) for link in turned_links), deg))
    best_x, best_len, best_deg = min(scored)

    forced, forcing = _forced(_perimeter_orders([link[1] for link in now], _centre(a)),
                              _perimeter_orders([link[2] for link in now], (cx, cy)),
                              frozenset(k for pair in now_pairs for k in pair))
    floor = min(by_rotation.values())
    a_pins = sorted((p.num for net in b_pad for p in a_pad[net]), key=lambda s: (len(s), s))
    row = {"ic": a.ref, "with": b.ref, "shared_nets": len(b_pad),
           "ic_pins": [a_pins[0], a_pins[-1]], "crossings": len(now_pairs),
           "by_rotation": by_rotation, "forced": min(forced, floor)}
    if now_pairs:
        row["crossing_nets"] = _tally(nets, now_pairs)
        row["detour"] = _detour(nets, now_pairs)[:_MAX_NETS]
    if 0 < forced <= floor:
        row["forced_by"] = [nets[i] for i in forcing[:_MAX_NETS]]
    if best_x < len(now_pairs):
        row["rotate"] = {"ref": b.ref, "by_deg": best_deg, "crossings": best_x,
                         "d_length_mm": _r(best_len - now_len)}
    return row


def pin_order(board: PlacedBoard, ics: list[BoardPart], skip: set, min_shared: int) -> list[dict]:
    """Each IC against each part sharing >= ``min_shared`` signal nets with it
    (nets in ``skip`` — power and poured — excluded). Rows that a rotation
    improves most come first."""
    out: list[dict] = []
    seen: set[frozenset] = set()
    for a in sorted(ics, key=lambda p: (-len(p.pads), p.ref)):
        a_pad: dict[str, list[BoardPad]] = {}
        for pad in a.pads:
            if pad.net and pad.net not in skip:
                a_pad.setdefault(pad.net, []).append(pad)
        for b in board.parts.values():
            key = frozenset((a.ref, b.ref))
            if b.ref == a.ref or key in seen:
                continue
            b_pad: dict[str, list[BoardPad]] = {}
            for pad in b.pads:
                if pad.net in a_pad:
                    b_pad.setdefault(pad.net, []).append(pad)
            if len(b_pad) < min_shared:
                continue
            seen.add(key)
            out.append(_row(a, b, a_pad, b_pad))
    out.sort(key=lambda r: (-(r["crossings"] - r.get("rotate", r)["crossings"]),
                            -r["crossings"], r["ic"], r["with"]))
    return out
