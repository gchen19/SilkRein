"""Is a changed drawing sound, and is it worse than the one before? By the engine's own counts,
and by a few of this package: texts that touch, a name on the shape of a port, nets that fell
apart."""

from __future__ import annotations

import collections
import itertools

from ..rule_layout.connectivity import netcheck
from ..rule_layout.counts import metrics
from ..rule_layout.grid import segment_in_box
from .boxes import name_boxes, overlap, struck
from .wiring import all_pins, piece_at


def wrong_nets(d) -> set:
    """The nets that do not come out as the circuit has them, by the engine's own check."""
    return netcheck(d)


def text_faults(d):
    """Texts that run into one another on the finished block: the check the owner asked for."""
    boxes = [(n, b) for n, _at, _s, _f, b in name_boxes(d)]
    for r in d.parts:
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False):
            boxes.append((s, d.text_box(s, x, y, j)))
    boxes += [(g[0], b) for g in d.powers for b in d.glyph_boxes(*g)[1:]]
    boxes += [(t, d.note_box(t, at)) for t, at in d.notes]
    found = {f"{a} / {b}" for (a, x), (b, y) in itertools.combinations(boxes, 2) if overlap(x, y)}
    return sorted(
        found
        | {f"{a} / open pin {p}" for a, x in boxes for p, y in d.cross_boxes() if overlap(x, y)}
    )


def faults_of(d) -> collections.Counter:
    """The engine's counts, texts and symbols on the shape of a port, and pins that lost their
    net."""
    out = collections.Counter(metrics(d)["counts"])
    out["texts"] = len(text_faults(d))
    out["apart"] = len(_apart(d))
    out["wrong nets"] = len(wrong_nets(d))
    flags = [(n, b) for n, _at, _s, flag, b in name_boxes(d) if flag]
    solid = [b for g in d.powers for b in d.glyph_boxes(*g)] + [
        b for x in d.parts for b in d.bodies(x).values()
    ]
    out["on_port"] = sum(overlap(f, b, 0.1) for _n, f in flags for b in solid) + sum(
        n != net and segment_in_box(a, b, f) for n, f in flags for net, a, b in d.wires
    )
    out["struck"] = len(struck(d))
    return out


def _apart(d) -> list:
    """Nets in pieces of which one has no name and no symbol, and wires that hold no pin."""
    pins, out = collections.defaultdict(set), []
    for q in all_pins(d):
        if q.net:
            pins[q.net].add(q.at)
    said = collections.defaultdict(set)
    for n, at, *_ in (*d.powers, *d.labels):
        said[n].add(at)
    for ms, *_ in d.buses:
        for n in ms:
            pins.pop(n, None)  # a bus holds these together
    for n, own in pins.items():
        left, pieces = own | said[n], []
        while left:
            piece = piece_at(d, n, min(left))[0]
            pieces.append(piece)
            left = left - piece
        if len(pieces) > 1:
            out += [n for piece in pieces if not piece & said[n]]
        out += [n for piece in pieces if not piece & own]
    return out


def worse(old, new, crossings=0) -> bool:
    """Is any count higher than before? ``crossings``: so many more wires may cross."""
    return any(n > old[k] + (crossings if k == "crossing" else 0) for k, n in new.items())
