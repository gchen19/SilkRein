"""The drawing a layout fills in: placed symbols, wires, names, glyphs, notes and outlines.

A :class:`Drawing` works in millimetres, Y down, on the 1.27 mm grid. It knows the drawn size
of everything it holds, so every pass can ask what is in its way before it adds something.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch.geometry import (
    body_world_bbox,
    pin_outward_unit,
    pin_world_position,
    unit_body_world_bboxes,
    unit_world_offsets,
)

from ..part_identity.rails import is_ground_name
from .bodies import UnitBox, is_drawn, like_pads
from .box_need import hides_names
from .grid import TEXT_H, G, drawn_width, on_segment, point, snap
from .net_use import stated_class
from .rail_names import is_supply_name
from .units import keep_wired

_STROKE = r"\((?:rectangle|polyline|arc|circle)"
CROSS = (0.9, 0.6)  # half the cross on an open pin, with some air at the ends of a text


@dataclass(frozen=True)
class Pin:
    """One drawn pin: its number, name and type, the net on it, where its end is, and the
    direction it points away from the body."""

    ref: str
    num: str
    name: str
    type: str
    net: str | None
    at: tuple[float, float]
    out: tuple[int, int]


class DiagonalError(ValueError):
    """A wire or a bus that is neither level nor upright."""

    def __init__(self, what, a, b):
        super().__init__(f"diagonal {what}: {a} -> {b}")


def _beside_grid(v, by):
    """The place ``by`` before a grid line that goes with ``v``: the same way from every line, and
    ``v`` itself when it is such a place already."""
    return math.floor((v + by) / G + 1e-3) * G - by


def _no_diagonal(what, a, b):
    if a[0] != b[0] and a[1] != b[1]:
        raise DiagonalError(what, a, b)


@dataclass
class Drawing:
    """The sheet under construction. ``spec`` carries its own symbols in ``_lib_symbols``; every
    other symbol comes from the catalog, and a symbol neither knows raises ``LookupError``.

    ``parts`` holds what is placed: a body by its name (:mod:`.bodies`). That is the reference of
    the part, but for the bodies of a package with several gates in use, which :attr:`units`
    lists; there ``parts[name].ref`` is the reference and ``parts[name].unit`` the unit."""

    spec: dict
    wires: list = field(default_factory=list)  # (net, (x1, y1), (x2, y2))
    labels: list = field(default_factory=list)  # (net, (x, y), side the text runs to)
    powers: list = field(default_factory=list)  # (net, (x, y), rotation)
    text: dict = field(default_factory=dict)  # ref -> ((x, y, justify) of the name, of the value)
    notes: list = field(default_factory=list)  # (text, (x, y))
    regions: list = field(default_factory=list)  # (title, (x0, y0, x1, y1))
    buses: list = field(default_factory=list)  # (members, points, label point or None, label side)
    bus_entries: list = field(default_factory=list)  # (wire end, (dx, dy) to the bus)
    kinds: dict = field(default_factory=dict)  # ref -> what the part is, from the identity
    named: set = field(default_factory=set)  # nets with a name on a wire that joins them anyway
    own: dict = field(default_factory=dict)  # net -> parts whose pins each have its name (O7)
    ends: tuple = ()  # points where the emitter hangs a flag or a source symbol

    def __post_init__(self):
        self.circuit = parse_spec(self.spec, strict=False)
        self.cat = SymbolCatalog(preloaded=self.spec.get("_lib_symbols") or {})
        self.parts, self.net_of, self.placed = {}, {}, set()
        self.local = set()  # glyphs that stay beside their part: never drawn as a rail
        self.units = {str(p["ref"]): p["package"] for p in self.spec["parts"] if "package" in p}
        self._beside = {}  # wired pins beside the grid, by part and pose
        self._boxes, self._like = {}, {}  # of the units: drawn size, and pads that match
        self._drawn = {}  # (what, ref) -> (the part as it is placed, its pins or its bodies)
        for p in self.circuit.parts:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            self.cat.ensure(lib)
            self.parts[p.ref] = replace(p, symbol=lib, at_mm=(0.0, 0.0), rotation_deg=0,
                                        ref=self.units.get(p.ref, p.ref))  # fmt: skip
        self.left_out = keep_wired(self.parts, self.spec, self.cat, self.units)
        self.classes = {}  # net -> its class, for the nets whose name does not decide it
        for n in self.spec["nets"]:
            self.classes |= stated_class(n)
            for ref, pad in n["nodes"]:
                self.net_of[ref, str(pad)] = n["name"]
        self._part_units()
        grounds = {n["name"] for n in self.spec["nets"] if self.is_ground(n["name"])}
        # one plain GND needs no name; of two grounds, or of AGND, only the name says which it is
        self.named_grounds = grounds if grounds != {"GND"} else set()

    def _units(self, p):
        return {int(getattr(p, "unit", 1) or 1), *map(int, getattr(p, "extra_units", ()) or ())}

    def _part_units(self):
        """Two gates of one package stand side by side: far enough apart for the names on the
        pins that face each other. The catalog is this drawing's own, and its record of the
        offsets is what every later caller reads."""
        need = {}
        for ref, p in self.parts.items():
            off = unit_world_offsets(p, self.cat)
            if any(v != (0.0, 0.0) for v in off.values()):
                long = max(
                    (drawn_width(q.net) for q in self.pins(ref) if q.net and q.out[0]), default=0
                )
                k = p.symbol, tuple(off)
                gap = math.ceil(2 * (long + 1.27) / 2.54) * 2.54 - 5.08
                need[k] = (max(need.get(k, (0, p))[0], gap), p)
        for gap, p in need.values():
            off = unit_world_offsets(p, self.cat)
            for i, u in enumerate(sorted(off, key=lambda u: off[u][0])):
                off[u] = (off[u][0] + i * max(0.0, gap), off[u][1])
        self._drawn.clear()  # the offsets are part of it

    # --- queries
    def is_ground(self, net):
        """Is this net a ground?"""
        return self.classes[net] == "G" if net in self.classes else is_ground_name(net)

    def is_supply(self, net):
        """Is this net a supply, as far as its name or its stated class says?"""
        return self.classes[net] == "P" if net in self.classes else is_supply_name(net)

    def place(self, ref, at, rot=0, mirror=None):
        """Symbol origin at ``at`` (snapped), ``rot`` in 0, 90, 180, 270 (KiCad's direction),
        ``mirror`` None, "x" or "y". Of a symbol drawn beside the grid not the origin but the
        pins are on it."""
        self.parts[ref] = replace(
            self.parts[ref], at_mm=(0.0, 0.0), rotation_deg=rot, mirror=mirror
        )
        off = self.off_grid(ref)
        aside = next(iter(off)) if len(off) == 1 else (0.0, 0.0)
        spot = [_beside_grid(v, by) if by else snap(v) for v, by in zip(at, aside, strict=True)]
        self.parts[ref] = replace(self.parts[ref], at_mm=point(spot))
        self.placed.add(ref)

    def _once(self, what, ref, make):
        """What ``make(ref)`` says of a part, worked out once for each place it is put: the passes
        that finish a sheet ask for it a million times. A part that moves is a new object."""
        p = self.parts[ref]
        known = self._drawn.get((what, ref))
        if known is None or known[0] is not p:
            known = self._drawn[what, ref] = (p, make(ref))
        return known[1]

    def pins(self, ref) -> list[Pin]:
        """The drawn pins of a part, those of the units that are on the sheet."""
        return list(self._once("pins", ref, self._pins))

    def _pins(self, ref):
        p, cat = self.parts[ref], self.cat
        units = self._units(p) | {0} if cat.is_multi_unit(p.symbol) else None
        out = []
        for num in cat.pin_numbers(p.symbol):
            if units and cat.pin_unit(p.symbol, num) not in units:
                continue
            u = pin_outward_unit(p, num, cat)
            out.append(
                Pin(
                    ref,
                    num,
                    cat.pin_name(p.symbol, num),
                    cat.pin_type(p.symbol, num),
                    self.net_of.get((ref, num)),
                    point(pin_world_position(p, num, cat)),
                    (round(u[0]), round(u[1])),
                )
            )
        return out

    def off_grid(self, ref):
        """How far the wired pins of a part lie beside the grid: one ``(dx, dy)`` when they all
        do alike, several when no place of the part has every pin on the grid."""
        p = self.parts[ref]
        key = (ref, p.symbol, p.rotation_deg, p.mirror)
        if key not in self._beside:
            x0, y0 = p.at_mm
            at = [(q.at[0] - x0, q.at[1] - y0) for q in self.pins(ref) if q.net]
            self._beside[key] = frozenset(tuple(round(v % G, 3) % G for v in a) for a in at)
        return self._beside[key]

    def body(self, ref):
        """The drawn body of a part, ``(x0, y0, x1, y1)``."""
        return self._once("body", ref, self._body)

    def _body(self, ref):
        p, cat = self.parts[ref], self.cat
        several = len(self._units(p)) > 1  # units of the symbol that are on the sheet
        if (k := (p.symbol, p.unit, ref in self.units, several)) not in self._boxes:
            whole = several or (
                not cat.is_multi_unit(p.symbol) and is_drawn(cat.block(p.symbol)))
            named = not k[2] and not hides_names(cat.block(p.symbol))
            self._boxes[k] = cat if whole and not k[2] else \
                UnitBox(cat, p.symbol, p.unit, named)
        cat = self._boxes[k]
        return body_world_bbox(p, p.symbol, cat)

    def slot(self, ref, pad):
        """The pad by its place in the symbol: the gates of a package have it in common."""
        if ref not in self.units:
            return pad
        p = self.parts[ref]
        if (k := (p.symbol, p.unit)) not in self._like:
            self._like[k] = like_pads(self.cat, *k)
        return self._like[k].get(pad, pad)

    def bodies(self, ref) -> dict:
        """``{unit: drawn body}``. Units that stand side by side have a body each, with room for
        wires and names between them; any other part has one, under the key 0."""
        return self._once("bodies", ref, self._bodies)

    def _bodies(self, ref):
        p = self.parts[ref]
        return unit_body_world_bboxes(p, p.symbol, self.cat) or {0: self.body(ref)}

    def lead(self, q):
        """The drawn line of a pin: from its end to the body it belongs to."""
        bodies = self.bodies(q.ref)
        unit = self.cat.pin_unit(self.parts[q.ref].symbol, q.num) if len(bodies) > 1 else 0
        x0, y0, x1, y1 = bodies.get(unit) or self.body(q.ref)
        return q.at, (min(max(q.at[0], x0), x1), min(max(q.at[1], y0), y1))

    def cross_boxes(self) -> list:
        """``[(ref.pad, drawn box)]`` of the crosses on the open pins. At a long pin number the
        cross stands one step out where there is room for it, so both places are kept."""
        out = []
        for ref in self.parts:
            for q in self.pins(ref):
                if q.net is None and q.type != "no_connect":
                    (x, y), step = q.at, G if len(q.num) > 1 else 0
                    x0, x1 = sorted((x, x + q.out[0] * step))
                    y0, y1 = sorted((y, y + q.out[1] * step))
                    box = (x0 - CROSS[0], y0 - CROSS[1], x1 + CROSS[0], y1 + CROSS[1])
                    out.append((f"{ref}.{q.num}", box))
        return out

    def boxed_units(self, ref):
        """Pads of the units of ``ref`` that are drawn as a box of supply pins: a wire cannot
        pass there."""
        lib = self.parts[ref].symbol
        block, out = self.cat.block(lib), set()
        for q in self.pins(ref):
            u = self.cat.pin_unit(lib, q.num)
            m = re.search(
                rf'\(symbol "[^"]*_{u}_[01]"(?:(?!\(symbol ").)*?{_STROKE}', block, re.DOTALL
            )
            if m and all(
                k.out[0] == 0 for k in self.pins(ref) if self.cat.pin_unit(lib, k.num) == u
            ):
                out.add(q.num)
        return out

    # --- drawing
    def wire(self, net, *pts):
        """Wire of ``net`` through ``pts``; each leg level or upright."""
        for a, b in itertools.pairwise([point(p) for p in pts]):
            if a != b:
                _no_diagonal(f"wire on {net}", a, b)
                self.wires.append((net, a, b))

    def label(self, net, at, side="right"):
        """The name of ``net`` at ``at``; ``side`` is where its text runs to."""
        self.labels.append((net, tuple(at), side))

    def power(self, net, at, rot=0):
        """The supply or ground symbol of ``net``."""
        self.powers.append((net, tuple(at), rot))

    def note(self, text, at):
        """Plain sheet text, left-justified at ``at``; a newline breaks a line."""
        self.notes.append((text, (snap(at[0]), snap(at[1]))))

    def region(self, title, box):
        """A dashed outline with a title."""
        self.regions.append((title, tuple(snap(v) for v in box)))

    def bus(self, members, *pts, label_at=None, side="right"):
        """Bus carrying the nets ``members``. Every member still needs a net label on its own
        wire: that is what connects."""
        for a, b in itertools.pairwise(pts):
            _no_diagonal("bus", a, b)
        self.buses.append((tuple(members), tuple(pts), label_at or pts[0], side))

    def on_bus(self, at) -> bool:
        """Does the point lie on the line of a bus? A wire may cross there but not end, and it ends
        wherever a name or a symbol sits on it: KiCad would join it to the bus."""
        strokes = (s for _ms, points, *_ in self.buses for s in itertools.pairwise(points))
        return any(on_segment(at, *s) for s in strokes)

    def bus_entry(self, at, toward):
        """Diagonal from the wire end ``at`` to the bus at ``at`` + 2.54 mm * ``toward`` (each
        component +1 or -1)."""
        self.bus_entries.append((tuple(at), (toward[0] * 2.54, toward[1] * 2.54)))

    def bus_name(self, members):
        """A vector name (``D[0..3]``) where the numbers allow it, else one word in braces. KiCad
        reads the word through a bus alias on the sheet, which lists the members
        (:meth:`bus_aliases`)."""
        m = [re.fullmatch(r"(.*?)(\d+)", n) for n in members]
        if all(m) and len({k[1] for k in m}) == 1:
            i = sorted(int(k[2]) for k in m)
            if i == list(range(i[0], i[-1] + 1)) and all(str(int(k[2])) == k[2] for k in m):
                return f"{m[0][1]}[{i[0]}..{i[-1]}]"
        return f"{{{self._bus_words()[tuple(members)]}}}"

    def _bus_words(self):
        """``{members: word}`` of the buses: what their names have in common, or the parts they
        join for want of that (``J1_U1``), with a number where two buses, or a bus and a net, would
        be called the same."""
        words, taken = {}, {n.upper() for n in self.net_of.values()}
        for ms in dict.fromkeys(tuple(ms) for ms, *_ in self.buses):
            word = _prefix(ms) or self._joined(ms) or "BUS"
            tries = itertools.chain([word], (f"{word}_{i}" for i in itertools.count(2)))
            words[ms] = next(w for w in tries if w.upper() not in taken)
            taken.add(words[ms].upper())
        return words

    def bus_labels(self):
        """``[(name of a bus, box of the text)]`` of the buses that have their name already."""
        return [
            (self.bus_name(ms), self.label_box(self.bus_name(ms), at, side))
            for ms, _pts, at, side in self.buses
            if at
        ]

    def _joined(self, members):
        """The first two parts that have all the nets, as one word."""
        parts = [
            {self.units.get(r, r) for (r, _pad), k in self.net_of.items() if k == n}
            for n in members
        ]
        both = sorted(set.intersection(*parts), key=lambda r: (len(r), r))[:2]
        word = "_".join(both)
        return word if len(both) > 1 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", word) else ""

    def bus_aliases(self) -> dict[str, tuple[str, ...]]:
        """``{alias: members}`` of the buses that are named by a common word."""
        named = ((self.bus_name(ms), ms) for ms, *_ in self.buses)
        return {n[1:-1]: ms for n, ms in named if n.startswith("{")}

    # --- the space texts and glyphs take
    @staticmethod
    def note_box(text, at):
        """Drawn box of a note."""
        ls = text.split("\n")
        h = len(ls) * 2.1
        return (at[0], at[1] - h / 2, at[0] + max(map(drawn_width, ls)), at[1] + h / 2)

    def captions(self, ref):
        """``((x, y, justify) of the reference, (x, y, justify) of the value)``."""
        if ref in self.text:
            return self.text[ref]
        x0, y0, x1, y1 = self.body(ref)
        pins = self.pins(ref)
        cy, cx = (y0 + y1) / 2, (x0 + x1) / 2
        if len(pins) == 2 and {q.out for q in pins} <= {(1, 0), (-1, 0)}:  # a lying part
            return (cx, y0 - 1.4, ""), (cx, y1 + 1.4, "")
        if len(pins) <= 3:  # a standing part: stacked on its right
            return (x1 + 1.27, cy - 1.0, "left"), (x1 + 1.27, cy + 1.0, "left")
        top = [q.at[0] for q in pins if q.out == (0, -1)]
        x = max(top) + 2.0 if top else x0  # a chip: above the body, clear of the top pins
        return (x, y0 - 3.0, "left"), (x, y0 - 1.2, "left")

    def number_boxes(self, ref):
        """Drawn boxes of the pin numbers of a part: over the lead of a level pin, and left of an
        upright one."""
        if re.search(r"\(pin_numbers\s*\(?hide", self.cat.block(self.parts[ref].symbol)):
            return []
        out = []
        for q in self.pins(ref):
            ((x, y), end), half = self.lead(q), drawn_width(q.num) / 2
            if q.out[0]:
                x = (x + end[0]) / 2
                out.append((x - half, y - 0.4 - TEXT_H, x + half, y - 0.4))
            else:
                y = (y + end[1]) / 2
                out.append((x - 0.4 - TEXT_H, y - half, x - 0.4, y + half))
        return out

    @staticmethod
    def text_box(s, x, y, just):
        """Drawn box of a caption."""
        w = drawn_width(s)
        x0 = x if just == "left" else x - w if just == "right" else x - w / 2
        return (x0, y - TEXT_H / 2, x0 + w, y + TEXT_H / 2)

    @staticmethod
    def label_box(net, at, side):
        """Drawn box of a net label."""
        w, (x, y) = drawn_width(net), at
        return {
            "right": (x, y - TEXT_H - 0.4, x + w, y - 0.4),
            "left": (x - w, y - TEXT_H - 0.4, x, y - 0.4),
            "up": (x - TEXT_H - 0.4, y - w, x - 0.4, y),
            "down": (x - TEXT_H - 0.4, y, x - 0.4, y + w),
        }[side]

    def glyph_boxes(self, net, at, rot):
        """Drawn box of a rail glyph and of its net name (a lone GND shows none). At rotation 0 a
        supply points up and a ground down."""
        g = self.is_ground(net)
        dx, dy = {0: (0, 1), 90: (1, 0), 180: (0, -1), 270: (-1, 0)}[rot % 360]
        if not g:
            dx, dy = -dx, -dy
        x, y = at
        far = (x + dx * 2.54, y + dy * 2.54)
        hx, hy = (1.27, 0) if dx == 0 else (0, 1.27)
        box = (min(x, far[0]) - hx, min(y, far[1]) - hy, max(x, far[0]) + hx, max(y, far[1]) + hy)
        if g and net not in self.named_grounds:
            return [box]
        w = drawn_width(net)
        c = (x + dx * (3.6 if dx == 0 else 3.0 + w / 2), y + dy * 3.6)
        return [box, (c[0] - w / 2, c[1] - TEXT_H / 2, c[0] + w / 2, c[1] + TEXT_H / 2)]

    def junctions(self):
        """Dots where three or more ends meet; pins that lie on one another count once."""
        ends, segs = defaultdict(int), defaultdict(list)
        for n, a, b in self.wires:
            ends[a] += 1
            ends[b] += 1
            segs[n].append((a, b))
        pins = {(q.at, q.ref): q.net for r in self.parts for q in self.pins(r)}
        for p in [*(at for at, _ref in pins), *(g[1] for g in self.powers), *self.ends]:
            ends[p] += 1
        out = set()
        for n, ss in segs.items():
            points = {p for s in ss for p in s} | {at for (at, _r), net in pins.items() if net == n}
            for p in points:
                through = sum(1 for a, b in ss if p not in (a, b) and on_segment(p, a, b))
                if ends[p] + 2 * through >= 3 and any(p in s or on_segment(p, *s) for s in ss):
                    out.add(p)
        out |= {p for p in self.ends if ends[p] >= 3}  # a flag on the side of two pins that meet
        return sorted(out)

    def extent(self):
        """The box round everything on the sheet."""
        boxes = [self.body(r) for r in self.parts]
        boxes += [(*a, *b) for _n, a, b in self.wires]
        boxes += [(*at, *at) for _n, at, _r in self.powers]
        boxes += [b for _t, b in self.regions] + [self.note_box(*n) for n in self.notes]
        boxes += [(*p, *p) for _m, pts, _l, _s in self.buses for p in pts]
        xs = [v for b in boxes for v in (b[0], b[2])]
        ys = [v for b in boxes for v in (b[1], b[3])]
        return min(xs), min(ys), max(xs), max(ys)


def _prefix(members):
    """What all the names start with, up to a whole word: MEM for MEM_SCLK MEM_SD0 MEM_SD1; empty
    when there is none."""
    k = 0
    while all(len(x) > k for x in members) and len({x[k] for x in members}) == 1:
        k += 1
    p = members[0][:k]
    cut = max(p.rfind("_"), p.rfind("."))
    p = p[:cut] if cut > 0 else p.rstrip("0123456789")
    return p if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*", p) else ""
