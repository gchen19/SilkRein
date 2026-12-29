"""What is wrong with a finished drawing, counted."""

from __future__ import annotations

import itertools
from collections import defaultdict

from .crosses import crosses
from .grid import boxes_overlap, drawn_width, on_segment, segment_in_box
from .loops import idle_nets
from .near_misses import beside_names, turned_back
from .open_back import behind_headers
from .sheet import Drawing
from .sources import source_boxes
from .symbol_texts import symbol_texts

_ON_EDGE = 0.1  # millimetres
_APART = 0.5  # two names with less between them read as one word
TOUCH_NUMBER = 0.1  # by so much the box of a text may lie on the number of a pin

def _away(pin, to):
    """Does ``to`` lie straight out from the pin?"""
    dx, dy = to[0] - pin.at[0], to[1] - pin.at[1]
    ox, oy = pin.out
    return dx * ox + dy * oy > 0 and dx * oy == dy * ox


def crossing(a, b, c, e) -> bool:
    """Do a level and an upright wire meet?"""
    if (a[0] == b[0]) == (c[0] == e[0]):
        return False
    v, h = ((a, b), (c, e)) if a[0] == b[0] else ((c, e), (a, b))
    return (min(h[0][0], h[1][0]) <= v[0][0] <= max(h[0][0], h[1][0])
            and min(v[0][1], v[1][1]) <= h[0][1] <= max(v[0][1], v[1][1]))  # fmt: skip


def solid_body(box, pins):
    """The body of a two-pin part as a wire meets it: no further along its axis than its pins.
    The arrows of an LED stick out past them. Two pins on one side, as those of an antenna, say
    nothing of the body."""
    if len(pins) != 2 or pins[0].out == pins[1].out:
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
        ends = set() if len(pins) != 2 else {"x"} if pins[0].at[1] == pins[1].at[1] else {"y"}
        sides = [solid_body(b, pins) for b in d.bodies(ref).values()]
        for (x0, y0, x1, y1), (net, (ax, ay), (bx, by)) in itertools.product(sides, d.wires):
            upright = "x" not in ends and ax == bx and min(abs(ax - x0), abs(ax - x1)) < _ON_EDGE
            level = "y" not in ends and ay == by and min(abs(ay - y0), abs(ay - y1)) < _ON_EDGE
            along = upright and min(max(ay, by), y1) - max(min(ay, by), y0)
            across = level and min(max(ax, bx), x1) - max(min(ax, bx), x0)
            if max(along, across) > _ON_EDGE:
                out.append((net, ref))
    return out


def _covered(d, texts, glyphs):
    """What the name at a supply or ground symbol lies on, another symbol, its name or a wire,
    and which text, name or cross covers the number of a pin."""
    names = [(f"name {n}", b) for n, _at, bs in glyphs for b in bs[1:]]
    numbers = [(r, b) for r in d.parts for b in d.number_boxes(r)]
    said = [(t, b) for t, b, _own in texts] + names
    return {
        "name_on_glyph": [
            (n, k) for (n, _p, bs), (k, _q, cs) in itertools.combinations(glyphs, 2)
            if any(boxes_overlap(b, cs[0]) for b in bs[1:])
            or any(boxes_overlap(c, bs[0]) for c in cs[1:])
            or any(boxes_overlap(b, c, -_APART) for b in bs[1:] for c in cs[1:])],
        "wire_on_name": [
            (n, k) for n, b in names for k, p, q in d.wires if segment_in_box(p, q, b, _ON_EDGE)],
        "text_on_number": [
            (t, f"number at {r}") for t, b in said for r, o in numbers
            if boxes_overlap(b, o, TOUCH_NUMBER)],
        "cross_on_number": [
            (pin, f"number at {r}") for pin, b in crosses(d) for r, o in numbers
            if boxes_overlap(b, o, TOUCH_NUMBER)],
    }  # fmt: skip


def _on_symbol_texts(d, texts, glyphs):
    """What lies on a text that is part of a symbol (:mod:`.symbol_texts`)."""
    drawn = [(f"{t} of {r}", box) for r in d.parts for t, box in symbol_texts(d, r)]
    return {
        "wire_on_text": [(t, n) for t, box in drawn for n, a, b in d.wires
                         if segment_in_box(a, b, box, _ON_EDGE)],
        "text_on_text": [(t, u) for t, box in drawn for u, by, _own in texts
                         if boxes_overlap(box, by)],
        "glyph_on_text": [(n, t) for t, box in drawn for n, _at, bs in glyphs
                          if any(boxes_overlap(b, box) for b in bs)],
    }  # fmt: skip


def _leads(d, pins):
    """``{(ref, end, end)}``, both ways round, of the wires that go straight away from a pin of
    the part: such a lead meets no body, only the box of an LED's arrows."""
    tips = defaultdict(list)
    for q in pins:
        tips[q.at].append(q)
    leads = {
        (q.ref, *ends)
        for _n, a, b in d.wires
        for ends in ((a, b), (b, a))
        for q in tips.get(ends[0], ())
        if _away(q, ends[1])
    }
    return leads | {(r, b, a) for r, a, b in leads}


def _meets(line, a, b):
    """Do a wire and the drawn line of a pin share a point?"""
    p, q = line
    return all(min(p[i], q[i]) <= max(a[i], b[i]) + 1e-6
               and min(a[i], b[i]) <= max(p[i], q[i]) + 1e-6 for i in (0, 1))  # fmt: skip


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
    drawn = [(r, b) for r in d.parts for b in d.bodies(r).values()]  # each unit by itself
    solid = [(r, solid_body(b, d.pins(r))) for r, b in drawn]
    lines = {k: d.lead(q) for k, q in pins.items()}  # a wire over a pin's line looks joined to it
    leads = _leads(d, pins.values())
    for n, a, b in d.wires:
        m["wire_through_body"] += [
            (n, r) for r, by in solid if segment_in_box(a, b, by) and (r, a, b) not in leads
        ]
        m["wire_on_foreign_pin"] += [
            (n, f"{q.ref}.{q.num}")
            for q in pins.values()
            if q.net != n and (on_segment(q.at, a, b) or _meets(lines[q.ref, q.num], a, b))
        ]
    for i, (n1, a, b) in enumerate(d.wires):
        for n2, c, e in d.wires[i + 1 :]:
            if n1 != n2 and crossing(a, b, c, e):
                m["crossing"].append((n1, n2))
    m["idle_wire"] = [(n,) for n in idle_nets(d)]
    m["wire_turns_back"] = turned_back(d)
    m["wire_beside_name"] = beside_names(d)
    m["wire_behind_header"] = behind_headers(d)
    texts = []
    for r in d.parts:
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False):
            texts.append((f"{r}:{s}", d.text_box(s, x, y, j), r))
    texts += [(f"label {n}", d.label_box(n, at, s), None) for n, at, s in d.labels]
    texts += [(f"bus {n}", b, None) for n, b in d.bus_labels()]
    texts += [(f"note {t[:24]}", d.note_box(t, at), None) for t, at in d.notes]
    texts += [
        (
            f"region {t}",
            (b[0] + 1.27, b[1] + 0.9, b[0] + 1.27 + drawn_width(t) * 1.35, b[1] + 2.9),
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
                (d.bus_name(ms), r) for r, bx in drawn if segment_in_box(a, b, bx)
            ]
    glyphs = [(n, at, d.glyph_boxes(n, at, r)) for n, at, r in d.powers]
    for i, (n, at, bs) in enumerate(glyphs):
        m["glyph_on_body"] += [
            (n, r) for r, by in drawn if any(boxes_overlap(b, by) for b in bs)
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
    m |= _covered(d, texts, glyphs)
    for n, b in source_boxes(d):
        m["glyph_on_text"] += [(f"source {n}", t) for t, by, _o in texts if boxes_overlap(b, by)]
        m["source_on_body"] += [(n, r) for r, by in drawn if boxes_overlap(b, by)]
    for r in d.parts:  # the drawn pin lines, tip to body
        for q in d.pins(r):
            lead = d.lead(q)
            m["text_on_pin"] += [
                (t, f"{r}.{q.num}") for t, by, _o in texts if segment_in_box(*lead, by)
            ]
    for pin, b in d.cross_boxes():
        m["text_on_cross"] += [(t, pin) for t, by, _o in texts if boxes_overlap(b, by)]
    for i, (t, bx, own) in enumerate(texts):
        m["text_on_text"] += [(t, u) for u, by, _ in texts[i + 1 :] if boxes_overlap(bx, by)]
        m["text_on_body"] += [(t, r) for r, by in drawn if boxes_overlap(bx, by)]
        m["wire_on_text"] += [
            (t, n)
            for n, a, b in d.wires
            if segment_in_box((a[0], a[1]), (b[0], b[1]), bx)
            and not (own is None and t == f"label {n}")
        ]
    for kind, pairs in _on_symbol_texts(d, texts, glyphs).items():
        m[kind] += pairs
    out = dict(m.items())
    out["counts"] = {k: len(v) for k, v in m.items() if v}
    out["wire_mm"] = round(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for _n, a, b in d.wires), 1)
    out["labels"] = len(d.labels)
    out["powers"] = len(d.powers)
    x0, y0, x1, y1 = d.extent()
    out["size_mm"] = (round(x1 - x0, 1), round(y1 - y0, 1))
    return out
