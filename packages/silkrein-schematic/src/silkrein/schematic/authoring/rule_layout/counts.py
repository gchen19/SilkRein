"""What is wrong with a finished drawing, counted."""

from __future__ import annotations

import itertools
from collections import defaultdict

from .grid import CHAR_W, boxes_overlap, on_segment, segment_in_box
from .loops import idle_nets
from .sheet import Drawing

_ON_EDGE = 0.1  # millimetres

def _away(pin, to):
    """Does ``to`` lie straight out from the pin?"""
    dx, dy = to[0] - pin.at[0], to[1] - pin.at[1]
    ox, oy = pin.out
    return dx * ox + dy * oy > 0 and dx * oy == dy * ox


def solid_body(box, pins):
    """The body of a two-pin part as a wire meets it: no further along its axis than its pins.
    The arrows of an LED stick out past them."""
    if len(pins) != 2:
        return box
    (x0, y0), (x1, y1) = (q.at for q in pins)
    if x0 == x1:
        return box[0], max(box[1], min(y0, y1)), box[2], min(box[3], max(y0, y1))
    if y0 == y1:
        return max(box[0], min(x0, x1)), box[1], min(box[2], max(x0, x1)), box[3]
    return box


def edge_riders(d: Drawing) -> list[tuple[str, str]]:
    """``(net, ref)`` of the wires that run along a side of a body. Across the end of a two-pin
    part a wire may run: it meets the pin there, and only the arrows of an LED reach so far."""
    out = []
    for ref in d.parts:
        pins = d.pins(ref)
        x0, y0, x1, y1 = solid_body(d.body(ref), pins)
        ends = set() if len(pins) != 2 else {"x"} if pins[0].at[1] == pins[1].at[1] else {"y"}
        for net, (ax, ay), (bx, by) in d.wires:
            upright = "x" not in ends and ax == bx and min(abs(ax - x0), abs(ax - x1)) < _ON_EDGE
            level = "y" not in ends and ay == by and min(abs(ay - y0), abs(ay - y1)) < _ON_EDGE
            along = upright and min(max(ay, by), y1) - max(min(ay, by), y0)
            across = level and min(max(ax, bx), x1) - max(min(ax, bx), x0)
            if max(along, across) > _ON_EDGE:
                out.append((net, ref))
    return out


def metrics(d: Drawing) -> dict:
    """Independent geometry counts on the Drawing itself (not the repo scorer). Lists, not just
    totals."""
    m = defaultdict(list)
    bodies = {r: d.body(r) for r in d.parts}
    m["unplaced"] = sorted(set(d.parts) - d.placed)
    rs = list(bodies)
    m["body_overlap"] = [
        (a, b) for i, a in enumerate(rs) for b in rs[i + 1 :] if boxes_overlap(bodies[a], bodies[b])
    ]
    pins = {(q.ref, q.num): q for r in d.parts for q in d.pins(r)}
    solid = {r: solid_body(bodies[r], d.pins(r)) for r in bodies}
    # a lead that goes straight away from its own pin meets no body, only the box of an LED's arrows
    leads = {
        (q.ref, *ends)
        for q in pins.values()
        for _n, a, b in d.wires
        for ends in ((a, b), (b, a))
        if q.at == ends[0] and _away(q, ends[1])
    }
    leads |= {(r, b, a) for r, a, b in leads}
    for n, a, b in d.wires:
        m["wire_through_body"] += [
            (n, r) for r in bodies if segment_in_box(a, b, solid[r]) and (r, a, b) not in leads
        ]
        m["wire_on_foreign_pin"] += [
            (n, f"{q.ref}.{q.num}") for q in pins.values() if q.net != n and on_segment(q.at, a, b)
        ]
    for i, (n1, a, b) in enumerate(d.wires):
        for n2, c, e in d.wires[i + 1 :]:
            if n1 != n2 and (a[0] == b[0]) != (c[0] == e[0]):
                v, h = ((a, b), (c, e)) if a[0] == b[0] else ((c, e), (a, b))
                if min(h[0][0], h[1][0]) <= v[0][0] <= max(h[0][0], h[1][0]) and min(
                    v[0][1], v[1][1]
                ) <= h[0][1] <= max(v[0][1], v[1][1]):
                    m["crossing"].append((n1, n2))
    m["idle_wire"] = [(n,) for n in idle_nets(d)]
    texts = []
    for r in d.parts:
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False):
            texts.append((f"{r}:{s}", d.text_box(s, x, y, j), r))
    texts += [(f"label {n}", d.label_box(n, at, s), None) for n, at, s in d.labels]
    texts += [(f"bus {n}", bx, None) for n, bx in d.bus_labels()]
    texts += [(f"note {t[:24]}", d.note_box(t, at), None) for t, at in d.notes]
    texts += [
        (
            f"region {t}",
            (b[0] + 1.27, b[1] + 0.9, b[0] + 1.27 + len(t) * CHAR_W * 1.35, b[1] + 2.9),
            None,
        )
        for t, b in d.regions
    ]
    for t, b in d.regions:
        m["region_cuts_body"] += [
            (t, r)
            for r, by in bodies.items()
            if boxes_overlap(b, by)
            and not (b[0] <= by[0] and b[1] <= by[1] and b[2] >= by[2] and b[3] >= by[3])
        ]
    for ms, pts, _l, _s in d.buses:
        for a, b in itertools.pairwise(pts):
            m["bus_through_body"] += [
                (d.bus_name(ms), r) for r, bx in bodies.items() if segment_in_box(a, b, bx)
            ]
    glyphs = [(n, at, d.glyph_boxes(n, at, r)) for n, at, r in d.powers]
    for i, (n, at, bs) in enumerate(glyphs):
        m["glyph_on_body"] += [
            (n, r) for r, by in bodies.items() if any(boxes_overlap(b, by) for b in bs)
        ]
        m["glyph_on_glyph"] += [
            (n, k)
            for k, at2, cs in glyphs[i + 1 :]
            if any(boxes_overlap(b, c) for b in bs for c in cs)
        ]
        m["glyph_on_text"] += [
            (n, t) for t, by, _o in texts if any(boxes_overlap(b, by) for b in bs)
        ]
        m["wire_on_glyph"] += [
            (n, k)
            for k, a, b in d.wires
            if any(segment_in_box(a, b, x) for x in bs)
            and not (k == n and at in (a, b) and not any(segment_in_box(a, b, x, 0.4) for x in bs))
        ]
        m["glyph_on_bus"] += [
            (n, d.bus_name(ms))
            for ms, pts, *_ in d.buses
            if any(
                on_segment(at, a, b) or any(segment_in_box(a, b, x) for x in bs)
                for a, b in itertools.pairwise(pts)
            )
        ]
    for r in d.parts:  # the drawn pin lines, tip to body
        bx = bodies[r]
        for q in d.pins(r):
            end = (min(max(q.at[0], bx[0]), bx[2]), min(max(q.at[1], bx[1]), bx[3]))
            m["text_on_pin"] += [
                (t, f"{r}.{q.num}") for t, by, _o in texts if segment_in_box(q.at, end, by)
            ]
    for i, (t, bx, own) in enumerate(texts):
        m["text_on_text"] += [(t, u) for u, by, _ in texts[i + 1 :] if boxes_overlap(bx, by)]
        m["text_on_body"] += [(t, r) for r, by in bodies.items() if boxes_overlap(bx, by)]
        m["wire_on_text"] += [
            (t, n)
            for n, a, b in d.wires
            if segment_in_box((a[0], a[1]), (b[0], b[1]), bx)
            and not (own is None and t == f"label {n}")
        ]
    out = dict(m.items())
    out["counts"] = {k: len(v) for k, v in m.items() if v}
    out["wire_mm"] = round(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for _n, a, b in d.wires), 1)
    out["labels"] = len(d.labels)
    out["powers"] = len(d.powers)
    x0, y0, x1, y1 = d.extent()
    out["size_mm"] = (round(x1 - x0, 1), round(y1 - y0, 1))
    return out
