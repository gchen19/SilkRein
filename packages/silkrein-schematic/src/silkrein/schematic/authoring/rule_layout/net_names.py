"""The names the author gave to nets, written where the sheet does not show them yet.

A wire needs no name, but a reader who looks for ``CAN_H`` wants to find it. The last pass writes
each such name along a free level piece of its wire, and only where there is room; a supply gets
its arrow instead. Nothing is joined by these names: every net is wired as it was.
"""

from __future__ import annotations

import re

from ..part_identity.rails import VOLTS, is_below_ground, is_positive_supply
from .grid import CHAR_W, G, boxes_overlap
from .paint import tidy
from .scene import Scene

_BY_KICAD = re.compile(r"(?:Net|unconnected)-\(")  # KiCad made this name, nobody gave it
_RAIL = re.compile(rf"{VOLTS}|^V")  # what a rail under ground has in its name as well
_IDLE = {"passive", "power_in", "power_out", "unspecified", "free"}  # no pin type of a signal
_PAD = 0.25  # millimetres round a name
_REACH = 2 * G  # how far a name may stand out over the end of its wire


def name_author_nets(d, m):
    """Give every net with a name of its author's that name on the sheet, where there is room."""
    for net in unnamed(d, [n["name"] for n in m.source["nets"] if m.c(n["name"]) != "G"]):
        if _is_rail(m, net) and _arrow(d, net, net in m.neg or is_below_ground(net)):
            continue
        name_wire(d, net)
    tidy(d)


def unnamed(d, nets):
    """Those of ``nets`` whose name a person gave and the sheet does not show."""
    shown = {n for n, *_ in (*d.labels, *d.powers)} | {n for ns, *_ in d.buses for n in ns}
    said = {q.net for r in d.parts if _names_shown(d, r) for q in d.pins(r)
            if q.net and _says(q.name, q.net)}  # fmt: skip
    return sorted(n for n in {*nets} - shown - said if not _BY_KICAD.match(n))


def _names_shown(d, ref):
    """Does the symbol of the part print the names of its pins?"""
    head = d.cat.block(d.parts[ref].symbol).partition("(property")[0]
    return not re.search(r"\(pin_names(?:\s*\(offset [^)]*\))?\s*\(?hide", head)


def _says(pin_name, net):
    """Is the name of the net a word of the pin's own name (``SDA`` at ``GPIO4/SDA``)?"""

    def plain(s):
        return re.sub(r"[^A-Z0-9+-]", "", s.upper())

    words = [plain(w) for w in re.split(r"[/ ,()]", str(pin_name))]
    return plain(net) in [*words, plain(str(pin_name))]


def _is_rail(m, net):
    """Is this a supply that the layout wired like a signal? By its name where no pin gives or
    reads a signal, or by what is on it."""
    if m.output_name(net):
        return False
    if m.types[net] <= _IDLE:
        below = is_below_ground(net) and _RAIL.search(net.upper())
        if below or is_positive_supply(net):
            return True
    return _feeds_a_chip(m, net)


def _feeds_a_chip(m, net):
    """A supply pin of a chip, at most its enable pin as well, and a capacitor to ground."""
    pins = [(r, p) for r, p in m.nodes_of[net] if r in m.dev]
    roles = {m.reading.role(r, p) for r, p in pins if r not in m.conn}
    stores = any(m.kind[r] == "C" and m.c(m.other(r, net)) == "G"
                 for r, _p in m.nodes_of[net] if r in m.two)  # fmt: skip
    return stores and "supply" in roles and roles <= {"supply", "enable"} \
        and m.types[net] <= _IDLE | {"input"}


def _arrow(d, net, below):
    """The supply symbol of the net on one of its wires: on an end of a level one, the left one
    first and the tip of a chip's pin last, else on the way."""
    scene, turn = Scene(d), 180 if below else 0
    tips = {q.at for r in d.parts if len(d.pins(r)) > 2 for q in d.pins(r)}
    ends = sorted({p for n, a, b in d.wires if n == net and a[1] == b[1] for p in (a, b)},
                  key=lambda p: (p in tips, p))  # fmt: skip
    inner = sorted({(round(lo + k * G, 4), y) for lo, hi, y in _level_runs(d, net)
                    for k in range(1, int((hi - lo) / G))})  # fmt: skip
    for at in (*ends, *inner):
        glyph = (net, at, turn)
        if scene.glyph_ok(glyph) and not _on_digits(d, scene, glyph):
            d.power(*glyph)
            return True
    return False


def _on_digits(d, scene, glyph):
    """Does the symbol cover a pin number?"""
    return any(boxes_overlap(b, o) for b in d.glyph_boxes(*glyph) for o in scene.numbers)


def name_wire(d, net) -> bool:
    """Write the name along the longest level run of the net that has room for it."""
    scene, wide = Scene(d), len(net) * CHAR_W
    for lo, hi, y in sorted(_level_runs(d, net), key=lambda r: (r[0] - r[1], r[2], r[0])):
        if wide > hi - lo + _REACH:
            return False
        steps = [round(lo + k * G, 4) for k in range(int((hi - lo) / G) + 1)]
        middle, column = (lo + hi - wide) / 2, _column(d, y)
        for x in sorted(steps, key=lambda x: (x + wide > hi, x not in column, abs(x - middle), x)):
            box = d.label_box(net, (x, y), "right")
            if box[2] <= hi + _REACH and scene.clear(box, _PAD) and not _on_outline(d, box):
                d.label(net, (x, y), "right")
                d.named.add(net)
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
        head = (x0, y0, x0 + 1.27 + len(title) * CHAR_W * 1.35, y0 + 2.9)
        if boxes_overlap(box, head) or (not inside and boxes_overlap(box, (x0, y0, x1, y1))):
            return True
    return False
