"""Sections of a block that no wire joins stand in rows on the smallest paper, each with its
title."""

from __future__ import annotations

import re

from ..rule_layout.document import ink_boxes, on_page
from ..rule_layout.grid import G, point
from .boxes import extent
from .moving import carried
from .supplies import cut_run, long_runs
from .verdict import faults_of, worse
from .wiring import all_pieces, copied, flood, take_over

SECTION = 8  # pins of a part that makes a section of its own
UNTITLED = "section without a title: "  # how the count of what was done names one
PAPERS = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))


def paper_for(w, h) -> int:
    """The place in ``PAPERS`` of the smallest that takes this much, clear of the title block."""
    return next(
        (
            i
            for i, (_n, pw, ph) in enumerate(PAPERS)
            if w <= pw - 45 and h <= ph - 45 and not (w > pw - 125 and h > ph - 60)
        ),
        len(PAPERS),
    )


def on_its_paper(d):
    """``(the drawing in the middle, the paper)``: the layout chose a paper before the passes here
    changed the size of the drawing."""
    ink = ink_boxes(d)
    w, h = (max(b[i + 2] for b in ink) - min(b[i] for b in ink) for i in (0, 1))
    k = paper_for(w, h)
    return on_page(d, PAPERS[k][0]) if k < len(PAPERS) else None


def folded(d, done, titles):
    """Sections that no wire joins, in rows on the smallest paper that takes them."""
    if d.buses or sum(len(d.pins(r)) > SECTION for r in d.parts) < 2:
        return
    base = copied(d)
    _parted(base)
    pieces, groups, seen = all_pieces(base), [], set()
    for r in sorted(base.parts, key=lambda r: base.parts[r].at_mm):
        if r not in seen:
            groups.append(flood(base, r, (), pieces))
            seen |= groups[-1]
    boxes = [extent(base, g) for g in groups]
    if len(groups) < 2:
        return
    heads = [next((r for r in sorted(g) if r in titles), None) for g in groups]
    for g, h in zip(groups, heads, strict=True):
        for r in () if h else sorted(g):
            if re.fullmatch(r"[A-Z]+\d+[A-Z]+", r) and len(d.pins(r)) > SECTION:
                done[UNTITLED + r] += 1
    sizes = [
        (b[2] - b[0], b[3] - b[1] + (5 if h else 0)) for b, h in zip(boxes, heads, strict=True)
    ]

    whole = extent(base, set(base.parts))
    now = paper_for(whole[2] - whole[0], whole[3] - whole[1])
    best = None
    for wide in sorted(
        {
            sum(s[0] + 12 for s in sizes[i:j])
            for i in range(len(sizes))
            for j in range(i + 1, len(sizes) + 1)
        }
    ):
        rows, spots = [[0.0, 0.0, 0.0]], []
        for w, h in sizes:
            if rows[-1][0] and rows[-1][0] + w > wide:
                rows.append([0.0, rows[-1][1] + rows[-1][2] + 10, 0.0])
            spots.append((rows[-1][0], rows[-1][1]))
            rows[-1][0] += w + 12
            rows[-1][2] = max(rows[-1][2], h)
        w, h = max(r[0] for r in rows) - 12, rows[-1][1] + rows[-1][2]
        rank = paper_for(w, h), len(rows), w
        if best is None or rank < best[0]:
            best = rank, spots
    if best is None or (best[0][0] >= now and not any(heads)):
        return
    new = base
    x0, y0 = whole[:2]
    fold = best[0][0] < now
    for g, b, h, spot in zip(groups, boxes, heads, best[1], strict=True):
        ex, ey = (
            (
                round((x0 + spot[0] - b[0]) / G) * G,
                round((y0 + spot[1] - b[1] + (5 if h else 0)) / G) * G,
            )
            if fold
            else (0, 0)
        )
        if fold:
            got = carried(
                new, g, lambda p, ex=ex, ey=ey: point((p[0] + ex, p[1] + ey)), keep_text=True
            )
            if got is None or got[1]:
                return
            new.notes, new = [*new.notes], got[0]
        if h:
            new.notes.append((titles[h], point((b[0] + ex, b[1] + ey - 2.5))))
    if not worse(faults_of(d), faults_of(new)):
        take_over(d, new)
        done["sections in rows"] += fold
        done["sections with a title"] += sum(h is not None for h in heads)


def _parted(d):
    """A supply wire between two sections is cut; both sides keep a symbol."""
    for net in sorted({n for n, *_ in d.powers}):
        for _ in range(4):
            for run in long_runs(d, net):
                if cut_run(d, net, run):
                    break
            else:
                break
