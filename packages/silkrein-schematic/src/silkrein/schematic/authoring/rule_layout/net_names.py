"""The names the author gave to nets, written where the sheet does not show them yet.

A wire needs no name, but a reader who looks for ``CAN_H`` wants to find it. The last pass writes
each such name along a free level piece of its wire, and only where there is room; a supply gets
its arrow instead. Nothing is joined by these names: every net is wired as it was.
"""

from __future__ import annotations

import re

from .connectivity import netcheck
from .grid import G, boxes_overlap, drawn_width, on_segment
from .net_use import is_auto_name
from .paint import tidy
from .rail_names import is_known_supply
from .scene import Scene

_PAD = 0.25  # millimetres round a name
_REACH = 2 * G  # how far a name may stand out over the end of its wire


def name_author_nets(d, m):
    """Give every net with a name of its author's that name on the sheet, where there is room."""
    for net in unnamed(d, [n["name"] for n in m.source["nets"] if m.c(n["name"]) != "G"]):
        if m.is_supply(net) and _arrow(d, net, m.below(net)):
            continue
        name_wire(d, net)
    for net in sorted({n for n, *_ in d.labels}):
        if m.c(net) == "S" and is_known_supply(net) and not m.given(net):
            _symbol_for_text(d, net)
    tidy(d)


def _symbol_for_text(d, net):
    """Show a supply by its symbol and not by a text, also one that is wired like a signal, as
    ``VSSA`` at the reference pin of a converter (O18). Where the names join its pieces, each
    piece gets the symbol, or all keep their names."""
    save, was = (list(d.labels), list(d.powers)), netcheck(d)
    d.labels = [lb for lb in d.labels if lb[0] != net]
    if _arrow(d, net, below=False) and netcheck(d) <= was:
        return
    d.labels, d.powers = [lb for lb in save[0] if lb[0] != net], list(save[1])
    texts = [lb for lb in save[0] if lb[0] == net]  # a symbol for each, as each joins a piece
    if not all(_arrow(d, net, False, _piece(d, lb)) for lb in texts) or not netcheck(d) <= was:
        d.labels, d.powers = save


def _piece(d, label):
    """The wires that hang together with the one a text stands on."""
    net, at, _side = label
    rest = [w[1:] for w in d.wires if w[0] == net]
    seen = [w for w in rest if on_segment(at, *w)]
    for w in seen:  # it grows while it is read
        seen += [v for v in rest if v not in seen and (
            any(on_segment(p, *w) for p in v) or any(on_segment(p, *v) for p in w))]  # fmt: skip
    return seen


def unnamed(d, nets):
    """Those of ``nets`` whose name a person gave and the sheet does not show."""
    shown = {n for n, *_ in (*d.labels, *d.powers)} | {n for ns, *_ in d.buses for n in ns}
    said = {q.net for r in d.parts if _names_shown(d, r) for q in d.pins(r)
            if q.net and _says(q.name, q.net)}  # fmt: skip
    return sorted(n for n in {*nets} - shown - said if not is_auto_name(n))


def _names_shown(d, ref):
    """Does the symbol of the part print the names of its pins?"""
    head = d.cat.block(d.parts[ref].symbol).partition("(property")[0]
    return not re.search(r"\(pin_names(?:\s*\(offset [^)]*\))?\s*\(?hide", head)


def _says(pin_name, net):
    """Is the name of the net a word of the pin's own name (``SDA`` at ``GPIO4/SDA``)? Letters
    and digits of every script count; a name of signs alone is no word of anything."""

    def plain(s):
        return re.sub(r"[^\w+-]|_", "", s.upper())

    words = [plain(w) for w in re.split(r"[/ ,()]", str(pin_name))]
    return bool(plain(net)) and plain(net) in [*words, plain(str(pin_name))]


def _arrow(d, net, below, piece=None):
    """The supply symbol of the net on one of its wires, or of those of a ``piece``: on an end of a
    level one, the left one first and the tip of a chip's pin last, else on the way. On a piece it
    may also lie at a free end, pointing on."""
    scene, turn = Scene(d), 180 if below else 0
    tips = {q.at for r in d.parts if len(d.pins(r)) > 2 for q in d.pins(r)}
    level = [w[1:] for w in d.wires if w[0] == net and w[1][1] == w[2][1]
             and (piece is None or w[1:] in piece)]  # fmt: skip
    ends = sorted({p for w in level for p in w}, key=lambda p: (p in tips, p))
    inner = sorted({(round(lo + k * G, 4), y) for lo, hi, y in _level_runs(d, net)
                    for k in range(1, int((hi - lo) / G))
                    if piece is None or any(on_segment((round(lo + k * G, 4), y), *w)
                                            for w in level)})  # fmt: skip
    lying = [(at, 90 if at[0] < max(p[0] for w in level if at in w for p in w) else 270)
             for at in ends if piece is not None and at not in tips]  # fmt: skip
    for at, way in (*((at, turn) for at in (*ends, *inner)), *lying):
        glyph = (net, at, way)
        if scene.glyph_ok(glyph) and not _on_digits(d, scene, glyph):
            d.power(*glyph)
            return True
    return False


def _on_digits(d, scene, glyph):
    """Does the symbol cover a pin number?"""
    return any(boxes_overlap(b, o) for b in d.glyph_boxes(*glyph) for o in scene.numbers)


def name_wire(d, net) -> bool:
    """Write the name along the longest level run of the net that has room for it, and off the tip
    of the ground and supply symbols of other nets where any place on its wire is."""
    first = None
    for at, box in _name_places(d, net):
        if not _at_a_tip(d, net, box):
            first = at
            break
        first = first or at
    if first is None:
        return False
    d.label(net, first, "right")
    d.named.add(net)
    return True


def _name_places(d, net):
    """``(point, box)`` of each free place for the name, the best first."""
    scene, wide = Scene(d), drawn_width(net)
    for lo, hi, y in sorted(_level_runs(d, net), key=lambda r: (r[0] - r[1], r[2], r[0])):
        if wide > hi - lo + _REACH:
            return
        steps = [round(lo + k * G, 4) for k in range(int((hi - lo) / G) + 1)]
        middle, column = (lo + hi - wide) / 2, _column(d, y)
        for x in sorted(steps, key=lambda x: (x + wide > hi, x not in column, abs(x - middle), x)):
            box = d.label_box(net, (x, y), "right")
            if box[2] <= hi + _REACH and scene.clear(box, _PAD) and not _on_outline(d, box):
                yield (x, y), box


def _at_a_tip(d, net, box):
    """Does a ground or supply symbol of another net point at the box from less than a grid step
    away? It touches nothing, but reads as if it belonged to the name."""
    for n, at, turn in d.powers:
        x0, y0, x1, y1 = d.glyph_boxes(n, at, turn)[0]
        dx, dy = (x0 + x1) / 2 - at[0], (y0 + y1) / 2 - at[1]  # the way it points
        ahead = (x0 - G * (dx < -_PAD), y0 - G * (dy < -_PAD),
                 x1 + G * (dx > _PAD), y1 + G * (dy > _PAD))  # fmt: skip
        if n != net and boxes_overlap(box, ahead):
            return True
    return False


def _column(d, y):
    """Where the names this pass wrote on the wires next to this one start."""
    return {at[0] for n, at, _s in d.labels if n in d.named and abs(at[1] - y) <= 4 * G}


def _level_runs(d, net):
    """``(left end, right end, height)`` of the straight level runs, joints in them left out."""
    out = []
    for y, x0, x1 in sorted(
        (a[1], *sorted((a[0], b[0]))) for n, a, b in d.wires if n == net and a[1] == b[1]
    ):
        if out and out[-1][2] == y and x0 <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], x1), y)
        else:
            out.append((x0, x1, y))
    return out


def _on_outline(d, box):
    """Does the box lie on a side or on the title of a dashed outline?"""
    for title, (x0, y0, x1, y1) in d.regions:
        inside = x0 < box[0] and y0 < box[1] and x1 > box[2] and y1 > box[3]
        head = (x0, y0, x0 + 1.27 + drawn_width(title) * 1.35, y0 + 2.9)
        if boxes_overlap(box, head) or (not inside and boxes_overlap(box, (x0, y0, x1, y1))):
            return True
    return False
