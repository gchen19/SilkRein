"""Dashed outlines round the blocks and isolation domains the spec names (O8)."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from .grid import G, drawn_width, snap
from .rails import _owners, groups
from .scene import Scene


def _sections(spec):
    """[{title: refs}] of what is to be outlined: isolation domains when declared, and
    subsystems when there are several."""
    sub = defaultdict(set)
    for r, g in groups(spec).items():
        if g:
            sub[g].add(r)
    out = [sub] if len(sub) > 1 else []
    iso = defaultdict(set)
    tag = {n["name"]: str(n["isolation_domain"]) for n in spec["nets"] if n.get("isolation_domain")}
    on = defaultdict(set)
    for n in spec["nets"]:
        for r, _p in n["nodes"]:
            if n["name"] in tag:
                on[str(r)].add(tag[n["name"]])
    for p in spec["parts"]:
        r = str(p["ref"])
        if p.get("isolation_domain"):
            iso[str(p["isolation_domain"])].add(r)
        elif len(on[r]) == 1 and not p.get("isolation_rating"):
            iso[next(iter(on[r]))].add(r)
    if len(iso) > 1 and sorted(map(sorted, iso.values())) != sorted(map(sorted, sub.values())):
        out.append(iso)
    return out


def _hull(bs):
    return [
        min(b[0] for b in bs),
        min(b[1] for b in bs),
        max(b[2] for b in bs),
        max(b[3] for b in bs),
    ]


def regions(d, spec, said=()):
    """One dashed, titled outline per group of two or more parts. An outline holds its own parts
    and texts, no other part, and its sides keep off every text, glyph and parallel wire. Groups
    that would overlap are reported, not outlined. ``said``: ``[(text, parts)]`` of the author's
    notes; one of the layout's own begins with the part it is about."""
    failed = []
    of = {" ".join(t.split()): set(refs) for t, refs in said}
    for secs in _sections(spec):
        own, _find = _owners(d, {r: g for g, rs in secs.items() for r in rs})
        cap = {
            r: [d.body(r)]
            + [
                d.text_box(s, x, y, j)
                for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)
            ]
            for r in d.parts
        }
        items = defaultdict(list)
        for g, rs in secs.items():
            for r in rs:
                items[g] += cap[r]
        for gl, g in own.items():
            if g in items:
                items[g] += d.glyph_boxes(*gl)
        ends = defaultdict(set)
        for q in (q for r in d.parts for q in d.pins(r) if q.net):
            ends[q.net].add(q.ref)
        for label in d.labels:  # the name of a net of this block alone
            for g, rs in secs.items():
                if ends[label[0]] and ends[label[0]] <= set(rs):
                    items[g].append(d.label_box(*label))
        for t, at in d.notes:
            mine = of.get(" ".join(t.split())) or {re.match(r"\w*", t)[0]}
            g = next((g for g, rs in secs.items() if mine <= set(rs)), None)
            if g:
                items[g].append(d.note_box(t, at))
        soft = [b for bs in items.values() for b in bs] + [d.label_box(*q) for q in d.labels]
        soft += [bx for _name, bx in d.bus_labels()]
        done = {}
        for g in sorted(items, key=lambda g: -len(items[g])):
            if len(secs[g]) < 2:
                continue
            for keep in (
                items[g],
                [b for r in secs[g] for b in cap[r]],
                [d.body(r) for r in secs[g]],
            ):
                core = _hull(keep)
                others = [b for h, rs in secs.items() if h != g for r in rs for b in cap[r]] + [
                    q for h, q in done.items()
                ]
                box = _grow(d, core, others, soft, drawn_width(g) * 1.45)
                if box:
                    break
            if box:
                done[g] = box
                d.region(re.sub(r"[_\s]+", " ", g).upper(), box)
            else:
                failed.append(g)
    _level(d)
    return failed


def _level(d):
    """Outlines that stand side by side get one top and one bottom line, where the added strip
    is empty."""
    for k in (1, 3):
        for i, (t, b) in enumerate(d.regions):
            mates = [
                o
                for j, (_t, o) in enumerate(d.regions)
                if j != i
                and (o[2] <= b[0] or b[2] <= o[0])
                and abs(o[k] - b[k]) < 20 * G
                and min(o[3], b[3]) - max(o[1], b[1]) > 0.5 * min(o[3] - o[1], b[3] - b[1])
            ]
            if not mates:
                continue
            v = (
                min([b[1], *[o[1] for o in mates]])
                if k == 1
                else max([b[3], *[o[3] for o in mates]])
            )
            if v == b[k]:
                continue
            strip = (
                (b[0] - 1, v - 1, b[2] + 1, b[1] - 0.1)
                if k == 1
                else (b[0] - 1, b[3] + 0.1, b[2] + 1, v + 1)
            )

            def hit(o, s=strip):
                return s[0] < o[2] and o[0] < s[2] and s[1] < o[3] and o[1] < s[3]

            if Scene(d).clear(strip) and not any(
                hit(o) for j, (_t, o) in enumerate(d.regions) if j != i
            ):
                d.regions[i] = (t, tuple(v if q == k else w for q, w in enumerate(b)))


def _grow(d, core, others, soft, wide=0.0):
    x0, y0, x1, y1 = core

    def hit(a, b):
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    if any(hit(core, o) for o in others):
        return None
    lines = [(a, b) for _n, a, b in d.wires] + [
        s for _m, pts, *_ in d.buses for s in itertools.pairwise(pts)
    ]

    def side(k, near, far):
        """First clean place for one side, outwards from the core. `near`, `far`: span of that
        side."""
        sg = -1 if k in (0, 1) else 1
        first = 2 if k != 1 else 4  # the title stands under the top side
        for step in range(first, first + 9):
            v = snap(core[k] + sg * step * G)
            if k == 1 and any(
                hit((out[0] or x0, v, (out[0] or x0) + 2.6 + wide, v + 3.6), b) for b in soft
            ):
                continue
            strip = (v - 0.5, near, v + 0.5, far) if k in (0, 2) else (near, v - 0.5, far, v + 0.5)
            if any(hit(strip, b) for b in soft) or any(hit(strip, b) for b in others):
                continue
            i = 0 if k in (0, 2) else 1
            if any(
                abs(a[i] - v) < 1.0
                and abs(b[i] - v) < 1.0
                and max(min(a[1 - i], b[1 - i]), near) < min(max(a[1 - i], b[1 - i]), far)
                for a, b in lines
            ):
                continue
            return v
        return None

    out = [side(0, y0, y1)]
    out += [side(1, x0, x1), side(2, y0, y1), side(3, x0, x1)]
    if None in out:
        # a neighbour is close: go as far as the middle of the gap
        for k in range(4):
            if out[k] is None:
                sg = -1 if k in (0, 1) else 1
                out[k] = snap(core[k] + sg * G * (1 if k != 1 else 3))
    out[2] = max(out[2], snap(out[0] + 2.6 + wide))  # room for the title
    box = tuple(out)
    return None if any(hit(box, o) for o in others) else box
