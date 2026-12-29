"""Checker for the owner's drafting rules O1..O8 and O16..O20 (OWNER_RULES.md), read off a .kicad_sch file plus its spec.

    from owner_rules import check
    r = check("sheet.kicad_sch", spec)          # {"O1": {...}, ..., "O8": {...}, "O16": {...}, ..., "O20": {...}, "sheet": {...}}
    python owner_rules.py OUT.json name=sheet.kicad_sch:spec.json ...
    python owner_rules.py OUT.json --corpus     # 101 goldens + the 18 hand_wired references

Per rule: {"checked": True, "applicable": bool, "ok": bool | None, "findings": [{"ref"|"net", "where": [x, y], "what"}]}
or {"checked": False, "why": ...} when it cannot judge. `ok` is None when the rule does not apply. An unchecked rule is
never a pass. A finding on part of a sheet stands even when another part of it could not be judged.

It knows nothing about how a sheet was made (never kit.Drawing), so one ruler measures shipped, human and new sheets.
Geometry comes from the repo's `composition_sheet` model, whose WIRE COMPONENT is the "wired piece" here: pins joined by
drawn wire, not through a label or a power symbol. Net, pin and part roles come from `enrich.infer`.
"""
from __future__ import annotations

import heapq
import itertools
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import enrich
from enrich import is_ground_net, rail_sign
from silkrein.core import sexpr
from silkrein.core.sexpr import tag_of
from silkrein.schematic.authoring.sch import composition_sheet as CS
from silkrein.schematic.authoring.sch.body_ink import (
    _arc_points,
    rect_touches_ink,
    world_ink_shapes,
)
from silkrein.schematic.authoring.sch.obstacle_pool import Kind
from silkrein.schematic.authoring.rule_layout.net_use import is_auto_name

OWN = tuple(f"O{i}" for i in range(1, 9))
# the rules of owner_rules_support.py: small parts and the part they serve
SUPPORT = {"O16": "protection", "O17": "crystal", "O18": "symbols", "O19": "filter", "O20": "wires"}
RULES = (*OWN, *SUPPORT)
SMALL_SHEET_PARTS = 15        # O2: a "small sheet" has at most this many parts
STEP = 1.27                    # one step of KiCad's grid
RAIL_WIDE_MM = 50.8           # O2: two symbols this far apart may still be asking for one rail
RAIL_CLOSE_MM = 25.4          # O2: the same where no wire joins their parts directly
RAIL_BESIDE_MM = 12.7          # O2: and from a capacitor to the pin of a chip it stands at
RAIL_LEAD_MM = 15.24           # O2: and so far a pin may be from that rail
BYPASS_WIRE_MM = 50.8         # O4: capacitor pin to supply pin along the wire, when that wire also feeds other chips
BYPASS_OWN_WIRE_MM = 101.6    # O4: the same when the wire reaches one chip only, so what it serves is plain
NOTE_REACH_MM = 15.0          # O4/O8: an unframed note belongs to parts within this distance of its text
SHARED_MIN = 5                # and so many that nobody named, where more than two connectors share them
BUS_MIN = 8                   # O7: "QSPI wires or fewer often don't need a bus. It's usually something like 8,16 wires"
CORPUS = enrich.kit.CORPUS
GOLDENS = enrich.kit.REPO / "kicad_mcp/tests/goldens/sch_gd_emit"

# O5: feedback-role pins that sense current or drive a status flag, not the output voltage
_NOT_REGULATION = re.compile(r"PGFB|ISNS|ISENSE|^CS|PGOOD", re.IGNORECASE)
# O4: internal supplies brought out only for a capacitor (VCAP1, DEC1, VREF+, INTVCC, REGN...), not SS / COMP / CT
_INTERNAL_SUPPLY = re.compile(r"^(VCAP|DEC|V?REF[+]?$|A?VCC|A?VDD|VREG|INTVCC|REGN|LDO|BP\d*$|V7V|V5FILT|VDRV|PMID|BIAS$)", re.IGNORECASE)
_PULL = re.compile(r"\bpull|\bstrap\b", re.IGNORECASE)
# O8: a purpose that states a rule about the BOARD. Words about the drawing ("hangs below", "nearest") do not count.
_BOARD_RULE = re.compile(
    r"critical.placement:|must be (?:placed )?(?:next|close|near|within|at)|\bplaced? .{0,25}\b(?:close|near|next|within)\b"
    r"|\bclose to\b|within \d+(?:\.\d+)? ?mm|symmetric pair|goes to the star|star (?:ground|point)|\bisolat(?:ed|ion)\b"
    r"|creepage|clearance|kelvin|guard ring|\bkeep\b.{0,30}\b(?:short|away|apart|clear|close)\b|length.match", re.IGNORECASE)
# O4: what a loose note must talk about besides naming the part (inside a frame the frame says it)
_BYPASS_WORDS = re.compile(r"decoupl|bypass|\bcap(?:s|acitors?)?\b|\bbulk\b", re.IGNORECASE)
# "Driver: SIG: U1/3": an annotation of a net, which names a chip without saying what a capacitor is for
_NET_RECORD = re.compile(r"^\s*(?:driver|consumers?)\s*:", re.IGNORECASE)
_NOTE_WORDS = re.compile(_BOARD_RULE.pattern + r"|\bnear\b|\bnext to\b|\bclose\b|\bstar\b|\bsymmetric|\bat the pin|\bbeside\b|\badjacent\b|\bplace"
                         r"|\bshort\b|\bkeep\b|\baway\b|\bapart\b|\bseparate|\bsame side\b|\bcritical", re.IGNORECASE)
# O1: a pin strip by its library or, when it was copied into a project library, by its symbol name
_STRIP = re.compile(r"^Connector|(?:Conn|Header)_\d+x\d+", re.IGNORECASE)


def _r(p):
    return [round(p[0], 2), round(p[1], 2)]


def _sym(x):
    return x.value() if hasattr(x, "value") else str(x)


def _cross(a, b, c, d, eps=1e-6):
    """Where segment a-b meets c-d away from a shared end: a point, or None. Overlapping collinear runs count."""
    rx, ry, sx, sy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    den, qx, qy = rx * sy - ry * sx, c[0] - a[0], c[1] - a[1]
    if abs(den) > eps:
        t, u = (qx * sy - qy * sx) / den, (qx * ry - qy * rx) / den
        lt, lu = .02 / max(1e-9, (rx * rx + ry * ry) ** .5), .02 / max(1e-9, (sx * sx + sy * sy) ** .5)
        if -lt <= t <= 1 + lt and -lu <= u <= 1 + lu:
            return (a[0] + t * rx, a[1] + t * ry)
        return None
    ln = (rx * rx + ry * ry) ** .5
    if ln < eps or abs(qx * ry - qy * rx) / ln > .02:
        return None
    t0, t1 = sorted(((qx * rx + qy * ry) / ln, ((qx + sx) * rx + (qy + sy) * ry) / ln))
    lo, hi = max(0, t0), min(ln, t1)
    return (a[0] + rx * (lo + hi) / 2 / ln, a[1] + ry * (lo + hi) / 2 / ln) if hi - lo > .1 else None


def _reference(symbol):
    return next((str(p[2]) for p in symbol[1:] if isinstance(p, list) and tag_of(p) == "property" and str(p[1]) == "Reference"), "")


def _placed_pins(symbol, blocks):
    """[(number, place)] of the pins that the placed unit of a symbol has on the sheet."""
    name = sexpr.first(symbol, "lib_name") or sexpr.first(symbol, "lib_id")
    unit = str((sexpr.first(symbol, "unit") or [0, 1])[1])
    at, mir = sexpr.first(symbol, "at"), sexpr.first(symbol, "mirror")
    turn = int(float(at[3])) if len(at) > 3 else 0
    out = []
    for sub in blocks.get(str(name[1]), [])[1:]:
        if not (isinstance(sub, list) and tag_of(sub) == "symbol"):
            continue
        _name, of, style = str(sub[1]).rsplit("_", 2)
        for x in sub[1:] if of in ("0", unit) and style in ("0", "1") else ():
            if isinstance(x, list) and tag_of(x) == "pin":
                p = tuple(float(c) for c in sexpr.first(x, "at")[1:3])
                (_k, (tip, _t), _c), = world_ink_shapes([("poly", (p, p), False)], (float(at[1]), float(at[2])), turn, _sym(mir[1]) if mir else None)
                out.append((str(sexpr.first(x, "number")[1]), tip))
    return out


class _OfPins(CS.Part):
    """A part whose symbol draws nothing but its pins, or of which only such a unit is on the sheet: its pins are its extent."""

    @property
    def bbox(self):
        xs, ys = zip(*(p.xy for p in self.pins), strict=True)
        return min(xs), min(ys), max(xs), max(ys)


class View:
    """One drawn sheet with the spec's nets and roles laid over it."""

    def __init__(self, sch_path, spec):
        self.tree = CS.load_tree(sch_path)
        self.sh = CS.build_sheet(self.tree)
        self.spec, self.n = spec, enrich.Net(spec)
        self.facts = enrich.infer(spec, self.n)
        self.child_sheets = sum(tag_of(x) == "sheet" for x in self.tree[1:])
        self._join()
        self.pin = {(r, q.number): q for r, p in self.sh.parts.items() for q in p.pins}
        self._unswap()
        self.missing = sorted(set(self.n.parts) - set(self.sh.parts))
        self.segs = defaultdict(list)
        for a, b, c in self.sh.wires:
            self.segs[c].append((a, b))
        self._pin_lines()
        self._graph = {}
        self._sheet_items()

    def _join(self):
        """Wire pieces and nets again, by KiCad's own rule. `build_sheet` lets a pin join a wire that merely passes under it;
        kicad-cli 10 does not, without a dot (a label does join there). It also drops the pins of a unit that has no drawn
        body, an op-amp's shared supply unit (V+, V-) or a whole symbol, and cuts a pad number at its last dot."""
        sh = self.sh
        types = CS._pin_types(self.tree)
        placed = [(_reference(x), x) for x in self.tree[1:] if isinstance(x, list) and x and tag_of(x) == "symbol"]
        lib_of = {ref: str(sexpr.first(x, "lib_id")[1]) for ref, x in placed}
        for o in sh.obstacles.values():
            if o.kind is Kind.PIN_TIP and not o.uuid.endswith("/pwrpin") and o.name.count(".") > 1:
                ref, num = self.n.split(o.name)
                for q in sh.parts[ref].pins if ref in sh.parts else ():
                    if q.uuid == o.uuid:
                        q.number, q.etype = num, types.get((lib_of.get(ref), num), "")
        segs, self.junctions = CS._tree_wires_and_junctions(self.tree)
        comp = CS._wire_components(segs, self.junctions, [o.anchor for o, _c in sh.labels])
        power_pin = {}
        have = {(r, q.number) for r, p in sh.parts.items() for q in p.pins}
        for o in sh.obstacles.values():
            if o.kind is not Kind.PIN_TIP:
                continue
            ref, num = self.n.split(o.name)
            if o.uuid.endswith("/pwrpin"):
                power_pin[o.uuid.rsplit("/", 1)[0]] = o.anchor
            elif ref in self.n.parts and (ref, num) not in have:
                part = sh.parts.setdefault(ref, _OfPins(ref, lib_id=lib_of.get(ref, "")))
                part.pins.append(CS.Pin(ref, num, o.anchor, o.uuid, None, types.get((part.lib_id, num), "")))
        blocks = {str(x[1]): x for x in (sexpr.first(self.tree, "lib_symbols") or [])[1:] if isinstance(x, list) and tag_of(x) == "symbol"}
        for ref, x in placed:
            if ref in self.n.parts and (ref not in sh.parts or isinstance(sh.parts[ref], _OfPins)):
                have = {q.number for q in sh.parts[ref].pins} if ref in sh.parts else set()
                for num, at in _placed_pins(x, blocks):
                    if num not in have:
                        part = sh.parts.setdefault(ref, _OfPins(ref, lib_id=lib_of[ref]))
                        part.pins.append(CS.Pin(ref, num, at, f"{ref}/{num}", None, types.get((lib_of[ref], num), "")))
        sh.glyphs = [(g, comp(power_pin.get(g.uuid, g.anchor))) for g, _c in sh.glyphs]
        sh.labels = [(o, comp(o.anchor)) for o, _c in sh.labels]
        named = [(c, g.name, True) for g, c in sh.glyphs if g.name and "PWR_FLAG" not in g.lib_id]
        sh.nets = CS._nets_of(sh.parts, comp, named + [(c, o.name, False) for o, c in sh.labels if o.name])
        sh.wires = [(a, b, comp(a)) for a, b in segs]
        sh.comp_net = {c: i for i, net in enumerate(sh.nets) for c in net.comps}

    def _pin_lines(self):
        """self.leads: (tip, body end, wire piece, pin name) of every pin line, from the length its symbol gives it."""
        self.leads, lib = [], defaultdict(list)

        def walk(node, name):
            for x in node[1:]:
                tag = tag_of(x) if isinstance(x, list) and x else None
                if tag == "symbol":
                    walk(x, name)
                elif tag == "pin" and (at := sexpr.first(x, "at")) and (ln := sexpr.first(x, "length")):
                    a, n = math.radians(float(at[3]) if len(at) > 3 else 0), float(ln[1])
                    px, py = float(at[1]), float(at[2])
                    lib[name].append(("poly", ((px, py), (px + n * math.cos(a), py + n * math.sin(a))), False))
        for x in (sexpr.first(self.tree, "lib_symbols") or [])[1:]:
            if isinstance(x, list) and tag_of(x) == "symbol":
                walk(x, str(x[1]))
        at_tip = {(r, CS._key(q.xy)): q for (r, _p), q in self.pin.items()}
        for x in self.tree[1:]:
            if not (isinstance(x, list) and x and tag_of(x) == "symbol"):
                continue
            name = sexpr.first(x, "lib_name") or sexpr.first(x, "lib_id")
            ref = _reference(x)
            at, mir = sexpr.first(x, "at"), sexpr.first(x, "mirror")
            turn = int(float(at[3])) if len(at) > 3 else 0
            for _k, (tip, end), _c in world_ink_shapes(lib[str(name[1])], (float(at[1]), float(at[2])), turn, _sym(mir[1]) if mir else None):
                if (q := at_tip.get((ref, CS._key(tip)))) and abs(tip[0] - end[0]) + abs(tip[1] - end[1]) > .1:
                    self.leads.append((tip, end, q.comp, q.name))

    def _unswap(self):
        """A resistor drawn end for end is the same circuit: give its pins the pad whose spec net they are drawn on."""
        self.swapped = []
        vote = defaultdict(Counter)
        for (r, p), q in self.pin.items():
            if self.n.net_of.get((r, p)) and r not in self.n.two:
                vote[q.net][self.n.net_of[(r, p)]] += 3
        for i, net in enumerate(self.sh.nets):
            for name in net.names:
                if name.lstrip("/") in self.n.nets or name in self.n.nets:
                    vote[i][name if name in self.n.nets else name.lstrip("/")] += 5
        best = {i: c.most_common(1)[0][0] for i, c in vote.items()}
        for r in self.n.two:
            a, b = self.n._two_pads(r)
            if (r, a) in self.pin and (r, b) in self.pin and self.n.kind(r) in ("R", "C", "L", "FB", "Y", "SW"):
                na, nb = self.n.two[r]
                da, db = best.get(self.pin[(r, a)].net), best.get(self.pin[(r, b)].net)
                if na != nb and (da, db) == (nb, na):
                    self.pin[(r, a)], self.pin[(r, b)] = self.pin[(r, b)], self.pin[(r, a)]
                    self.swapped.append(r)

    def _sheet_items(self):
        self.texts, self.rects, self.buses, self.entries = [], [], [], []      # texts: (string, box)
        self.aliases = {}                                                     # bus alias: its members
        f = lambda x, i: float(x[i])
        for x in self.tree[1:]:
            tag = tag_of(x) if isinstance(x, list) and x else None
            if tag in ("text", "text_box"):
                s, at = str(x[1]).replace("\\n", "\n"), sexpr.first(x, "at")
                hide = sexpr.first(sexpr.first(x, "effects") or [], "hide")
                if hide and _sym(hide[1]) == "yes":                     # nobody can read hidden text
                    continue
                if tag == "text_box":
                    size = sexpr.first(x, "size")
                    self.texts.append((s, (f(at, 1), f(at, 2), f(at, 1) + f(size, 1), f(at, 2) + f(size, 2))))
                    continue
                eff = sexpr.first(x, "effects") or []
                just = {_sym(v) for v in (sexpr.first(eff, "justify") or [])[1:]}
                size = sexpr.first(sexpr.first(eff, "font") or [], "size")
                h = f(size, 1) if size else 1.27
                ls = s.split("\n")
                w, t = max(map(len, ls)) * h * .9, len(ls) * h * 1.65
                x0 = f(at, 1) - (0 if "left" in just else w if "right" in just else w / 2)
                y0 = f(at, 2) - (0 if "top" in just else t if "bottom" in just else t / 2)
                self.texts.append((s, (x0, y0, x0 + w, y0 + t)))
            elif tag == "rectangle":
                s, e = sexpr.first(x, "start"), sexpr.first(x, "end")
                self.rects.append((min(f(s, 1), f(e, 1)), min(f(s, 2), f(e, 2)), max(f(s, 1), f(e, 1)), max(f(s, 2), f(e, 2))))
            elif tag == "polyline":                                    # an outline drawn as a closed line: its corner points
                pts = [(f(c, 1), f(c, 2)) for c in sexpr.first(x, "pts")[1:] if isinstance(c, list)]
                if len(pts) > 3 and CS._key(pts[0]) == CS._key(pts[-1]):
                    self.rects.append(tuple(pts))
            elif tag == "bus_alias":
                self.aliases[str(x[1])] = [str(m) for m in (sexpr.first(x, "members") or [])[1:]]
            elif tag == "bus":
                pts = [(f(c, 1), f(c, 2)) for c in sexpr.first(x, "pts")[1:] if isinstance(c, list)]
                self.buses += list(itertools.pairwise(pts))
            elif tag == "bus_entry":
                at, size = sexpr.first(x, "at"), sexpr.first(x, "size")
                self.entries.append(((f(at, 1), f(at, 2)), (f(at, 1) + f(size, 1), f(at, 2) + f(size, 2))))

    # --- queries ---
    def role(self, ref, pad):
        return self.facts["pins"].get(f"{ref}.{pad}", {}).get("role")

    def pname(self, ref, pad):
        return enrich._norm(self.facts["pins"].get(f"{ref}.{pad}", {}).get("name") or "")

    def cls(self, net):
        return self.facts["nets"].get(net, {}).get("class", "open")

    def is_rail(self, net):
        """A supply or ground net. An amplifier's or follower's signal that is merely called VIN or VOUT is not one, unless a
        capacitor holds it to ground."""
        if not any(is_ground_net(o) for _c, o in self.n.hang(net, ("C",))) and \
                (self.cls(net) in ("signal_in", "signal_out") or self._follower_output(net)):
            return False
        return self.cls(net) in ("ground", "supply", "supply_neg", "reg_output") or rail_sign(net) is not None

    def _follower_output(self, net):
        """VOUT on the source or emitter of a transistor whose load resistor goes to ground, with no chip on it."""
        on = self.n.nets.get(net, ())
        return enrich._norm(net) == "VOUT" and not any(self.n.kind(r) in ("IC", "J") for r, _p in on) and \
            any(self.n.kind(r) == "Q" and self.pname(r, p) in ("S", "E") for r, p in on) and \
            any(is_ground_net(o) for _r, o in self.n.hang(net, ("R",)))

    def purpose(self, ref):
        return str(self.n.parts[ref].get("purpose") or "")

    def drawn(self, net, but=()):
        """Drawn pins of a spec net, test points left out."""
        return [self.pin[q] for q in self.n.nets.get(net, ()) if q in self.pin and self.n.kind(q[0]) != "TP" and q[0] not in but]

    def active(self, ref):
        return ref not in self.n.two and self.n.kind(ref) != "TP"

    # --- wire paths ---
    def graph(self, comp):
        """Adjacency of one wired piece, split at every point where something really connects."""
        if comp in self._graph:
            return self._graph[comp]
        k = CS._key
        segs = self.segs.get(comp, [])
        pts = {k(p): p for s in segs for p in s}
        at = [*self.junctions, *(q.xy for q in self.pin.values() if q.comp == comp)]
        g = defaultdict(list)
        for a, b in segs:
            on = [p for p in at if k(p) not in (k(a), k(b)) and CS._on_interior(p, a, b)]
            run = sorted({k(p): p for p in (a, b, *on)}.values(), key=lambda p: (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2)
            for p, q in itertools.pairwise(run):
                d = ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** .5
                g[k(p)].append((k(q), d, (p, q)))
                g[k(q)].append((k(p), d, (p, q)))
                pts.setdefault(k(p), p)
        self._graph[comp] = g
        return g

    def path(self, a, b):
        """(length mm, [segments]) along the wire between two pins, or None."""
        if a is None or b is None or a.comp != b.comp:
            return None
        g, src, dst = self.graph(a.comp), CS._key(a.xy), CS._key(b.xy)
        seen, heap, tie = {}, [(0.0, 0, src, ())], itertools.count(1)
        while heap:
            d, _t, u, via = heapq.heappop(heap)
            if u in seen:
                continue
            seen[u] = True
            if u == dst:
                out = []
                while via:
                    out.append(via[0])
                    via = via[1]
                return d, out
            for v, w, seg in g.get(u, ()):
                if v not in seen:
                    heapq.heappush(heap, (d + w, next(tie), v, (seg, via)))
        return None

    def crossings(self, segs, comp):
        """[(point, what)] where a foreign wire or pin line meets these segments, or the piece crosses itself undotted."""
        out = {}
        attach = {CS._key(p) for p in self.junctions} | {CS._key(q.xy) for q in self.pin.values() if q.comp == comp}
        for a, b in segs:
            for c, d, k in self.sh.wires:
                if k == comp and {CS._key(a), CS._key(b)} & {CS._key(c), CS._key(d)}:
                    continue
                p = _cross(a, b, c, d)
                if p is None or (k == comp and (CS._key(p) in attach or CS._on_interior(a, c, d) or CS._on_interior(b, c, d))):
                    continue
                net = self.net_name(k)
                out.setdefault(CS._key(p), (p, "itself, without a dot" if k == comp else f"the wire of {net}"))
            for tip, end, k, name in self.leads:
                if k != comp and (p := _cross(a, b, tip, end)):
                    out.setdefault(CS._key(p), (p, f"the pin line of {name}"))
        return list(out.values())

    def strangers(self, comp, net):
        """Other spec nets on this wired piece: a dot (or a shared end) where two nets were meant to cross."""
        found = {self.n.net_of[k] for k, q in self.pin.items() if q.comp == comp and k in self.n.net_of}
        found |= {o.name.lstrip("/") for o, c in (*self.sh.labels, *self.sh.glyphs) if c == comp and o.name.lstrip("/") in self.n.nets}
        return sorted(found - {net, net.lstrip("/")})

    def net_name(self, comp):
        for k, q in self.pin.items():                                    # by key: `_unswap` may have exchanged two pads
            if q.comp == comp and k in self.n.net_of:
                return self.n.net_of[k]
        i = self.sh.comp_net.get(comp)
        return self.sh.nets[i].name if i is not None else "?"

    def over_bodies(self, segs):
        """[(ref, point)] of the part bodies these wires are drawn across: a drawn stroke, or the space between strokes (a wire
        between the plates of a capacitor), but not an empty corner of the bounding box."""
        out = {}
        for r, p in self.sh.parts.items():
            for b in p.bodies:
                x0, y0, x1, y1 = b.bbox
                for a, c in segs:
                    lo, hi = (min(a[0], c[0]), min(a[1], c[1])), (max(a[0], c[0]), max(a[1], c[1]))
                    if hi[0] <= x0 + .05 or lo[0] >= x1 - .05 or hi[1] <= y0 + .05 or lo[1] >= y1 - .05:
                        continue
                    if b.ink_shapes is None or rect_touches_ink((*lo, *hi), b.ink_shapes) or _through_hull(a, c, b.ink_shapes):
                        out.setdefault(r, ((max(lo[0], x0) + min(hi[0], x1)) / 2, (max(lo[1], y0) + min(hi[1], y1)) / 2))
        return sorted(out.items())

    # --- notes ---
    def notes_naming(self, ref):
        return [(s, bx) for s, bx in self.texts if names_ref(s, ref) and not _NET_RECORD.match(s)]


def _through_hull(a, b, shapes):
    """Does segment a-b run for more than 0.1 mm inside the convex hull of these strokes?"""
    pts = set()
    for sh in shapes:
        pts |= set(sh[1]) if sh[0] == "poly" else set(_arc_points(*sh[1:4])) if sh[0] == "arc" else \
            {(sh[1] + sh[3] * math.cos(i * math.pi / 8), sh[2] + sh[3] * math.sin(i * math.pi / 8)) for i in range(16)}
    half = lambda ps: list(_chain(ps))[:-1]
    hull = half(sorted(pts)) + half(sorted(pts, reverse=True))
    if len(hull) < 3:
        return False
    t0, t1, d = 0.0, 1.0, (b[0] - a[0], b[1] - a[1])
    for p, q in itertools.pairwise([*hull, hull[0]]):                    # counter-clockwise: the inside is on the left
        e = (q[0] - p[0], q[1] - p[1])
        ln = math.hypot(*e)
        at_a, slope = (e[0] * (a[1] - p[1]) - e[1] * (a[0] - p[0])) / ln - .05, (e[0] * d[1] - e[1] * d[0]) / ln
        if abs(slope) < 1e-9:
            if at_a < 0:
                return False
        elif slope > 0:
            t0 = max(t0, -at_a / slope)
        else:
            t1 = min(t1, -at_a / slope)
    return (t1 - t0) * math.hypot(*d) > .1


def _chain(pts):
    out = []
    for p in pts:
        while len(out) > 1 and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0]) <= 1e-9:
            out.pop()
        out.append(p)
    return out


def names_ref(text, ref):
    """"C1-C4" and "C1-4" name C3. "U1-14" is pin 14 of U1, not a range of chips."""
    if re.search(rf"(?<![A-Za-z0-9_]){re.escape(ref)}(?![0-9_])(?![A-Za-z]{{2}})", text):
        return True
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
    return bool(m) and any(a == m[1] and (b == a or not b and a not in ("U", "IC", "Q", "J")) and int(lo) <= int(m[2]) <= int(hi) for a, lo, b, hi in
                           re.findall(r"\b([A-Za-z]+)(\d+)\s*(?:-|–|\.\.\.?|to)\s*([A-Za-z]*)(\d+)\b", text))


def verdict(applicable, findings, unjudged=(), **info):
    """ok only if everything that applies was judged; a finding stands regardless."""
    if unjudged and not findings:
        return {"checked": False, "why": "; ".join(sorted(set(unjudged))), "applicable": True, **info}
    r = {"checked": True, "applicable": bool(applicable), "ok": not findings if applicable else None, "findings": findings, **info}
    if unjudged:
        r["unjudged"] = sorted(set(unjudged))
    return r


def _find(where, what, ref=None, net=None, **more):
    return {k: v for k, v in (("ref", ref), ("net", net)) if v} | {"where": _r(where), "what": what} | more


# --- O1 ---------------------------------------------------------------------------------------------------------
def o1(v: View):
    chips = [p for r, p in sorted(v.sh.parts.items()) if re.match(r"^(U|IC)\d*", r) and v.n.kind(r) in ("IC", "Q", "J")
             or re.match(r"^U\d", r)]
    bad = [_find(p.centre, f"{p.ref} is a chip drawn as {p.lib_id}, a connector strip", ref=p.ref)
           for p in chips if _STRIP.search(p.lib_id)]
    other = [r for r, p in sorted(v.sh.parts.items()) if r[:1] in "QT" and _STRIP.search(p.lib_id)]
    un = [f"{r} is not on this sheet" for r in v.missing if re.match(r"^(U|IC)\d", r)]
    return verdict(chips or un, bad, un, strips_with_other_refs=other)


# --- O2 ---------------------------------------------------------------------------------------------------------
def amp_bypass_grounds(v: View):
    """Ground pins of the capacitors wired to an amplifier's supply pin: there the capacitor at the pin with its own ground
    symbol wins over one drawn ground wire (owner, page 2)."""
    amps, wired = {a[0] for a in enrich._amps(v.n)}, {c["ref"] for c in o4(v)["caps"] if c["wire_mm"] is not None and c["ok"]}
    return {(c, p) for c, _rail, serve, _said in bypass_caps(v) if c in wired and serve and set(serve) <= amps
            for p, net in v.n.pads[c].items() if net and is_ground_net(net)}


def o2(v: View):
    """Per rail and block of the spec (its `subsystem`; none declared = the sheet is one block). A rail may be in several pieces
    when each has the rail's own symbol: "1 symbol at each group is fine" (owner, 2026-12-24). A miss are symbols inside one
    group (`_one_rail`), and a piece that no symbol names."""
    if len(v.n.parts) > SMALL_SHEET_PARTS:
        return verdict(False, [], why=f"{len(v.n.parts)} parts; the rule is for sheets of at most {SMALL_SHEET_PARTS}")
    findings, rails, un, own = [], [], [], _own_symbols(v)
    symbols = {c for g, c in v.sh.glyphs if "PWR_FLAG" not in g.lib_id}
    group = {r: str(p.get("subsystem") or "") for r, p in v.n.parts.items()}
    for net in v.n.nets:
        if not v.is_rail(net):
            continue
        for g in sorted(set(group.values())):
            refs = {r for r, _p in v.n.nets[net] if group[r] == g and v.n.kind(r) != "TP"}
            if len(refs) < 2:
                continue
            un += [f"{r} is not on this sheet" for r in refs if r in v.missing]
            pins = [q for q in v.drawn(net) if q.ref in refs]
            if not pins:
                continue
            pieces = defaultdict(list)
            for q in pins:
                pieces[q.comp].append(q)
            main = max(pieces.values(), key=lambda qs: (len({q.ref for q in qs}), len(qs)))
            rails.append({"net": net, "group": g, "pins": len(pins), "on_the_rail": len(main), "pieces": len(pieces),
                          "straight": _straight_share(v, main)})
            where = f"{net}{f' in {g}' if g else ''}"
            for qs in _one_rail(v, net, [q for q in pins if q.name not in own]):
                findings.append(_find(qs[0].xy, f"{where}: {len(qs)} symbols where one straight rail fits: "
                                      + ", ".join(q.name for q in qs[:8]) + (" ..." if len(qs) > 8 else ""), net=net))
            if len(pieces) > 1 and (bare := [qs for c, qs in pieces.items() if c not in symbols]):
                findings.append(_find(bare[0][0].xy, f"{where}: no symbol and no wire to the rest, at most a text, at "
                                      + ", ".join(q.name for qs in bare for q in qs[:8]), net=net))
    return verdict(rails, findings, un, rails=rails, small_sheet_max_parts=SMALL_SHEET_PARTS)


def _own_symbols(v):
    """Pins that keep a symbol of their own: those of an amplifier, the ground of the capacitor at its supply pin, and a crystal
    with its load capacitors."""
    clocks = {r for r in v.n.parts if v.n.kind(r) == "Y"}
    clocks |= {r for y in clocks for _p, x in v.n.pads[y].items() if x and not is_ground_net(x) for r, _q in v.n.hang(x, ("C",))}
    whole = clocks | {a[0] for a in enrich._amps(v.n)}
    return {f"{r}.{p}" for r, p in amp_bypass_grounds(v)} | {q.name for (r, _p), q in v.pin.items() if r in whole}


def _one_rail(v, net, pins):
    """[[pin, ...]]: the pins that have a symbol each and are one group. One straight level wire, below them for a ground and
    above them for a supply, would join two of the pins over nothing else, and a wire of another net joins the two parts, or
    they are close and either wired both to one third part or in one row, or one is a capacitor right beside a chip.
    Neighbours on one part are a group too, two chips or connectors are two groups. One pin per symbol."""
    way = {name: (round((t[0] - e[0]) / ln), round((t[1] - e[1]) / ln)) for t, e, _c, name in v.leads
           if (ln := math.dist(t, e))}
    on = defaultdict(set)
    for (r, p), q in v.pin.items():
        if v.n.net_of.get((r, p)) != net:
            on[q.comp].add(r)
    wired = {r: {r}.union(*(refs for refs in on.values() if r in refs)) for r in v.sh.parts}
    down, clear, group = 1 if is_ground_net(net) else -1, _clear(v, net), {q.comp: [q] for q in pins}

    def feet(q):
        """Where a lead to the rail can start: at a pin that points there, a few steps beside one on the side of a part."""
        x, y = way.get(q.name, (0, 0))
        return [q.xy] if (x, y) == (0, down) else [(q.xy[0] + x * k * STEP, q.xy[1]) for k in (1, 2, 3) if x]

    def big(ref):
        """A chip or a connector. A two-pin part with an unknown symbol is neither, whatever `kind` says."""
        return v.n.kind(ref) == "J" or (v.n.kind(ref) == "IC" and len(v.n.pads[ref]) > 2)

    def in_row(p, q):
        return way.get(p.name) == way.get(q.name) == (0, down) and abs(p.xy[1] - q.xy[1]) < .1

    def at_a_chip(p, q):
        return {v.n.kind(k.ref) for k in (p, q)} == {"C", "IC"} and (big(p.ref) or big(q.ref))

    def along(p, q):
        if big(p.ref) and big(q.ref):
            return False
        near = in_row(p, q) or wired[p.ref] & wired[q.ref]
        wide = RAIL_WIDE_MM if q.ref in wired[p.ref] else RAIL_CLOSE_MM if near else RAIL_BESIDE_MM if at_a_chip(p, q) else 0
        for a, b in itertools.product(feet(p), feet(q)):
            far = down * max(down * a[1], down * b[1])
            for y in (far + down * k * STEP for k in range(7)):
                if (a == p.xy or b == q.xy) and round(abs(a[0] - b[0]), 3) <= wide \
                        and round(max(abs(y - a[1]), abs(y - b[1])), 3) <= RAIL_LEAD_MM \
                        and clear(p.xy, a, (a[0], y), (b[0], y), b, q.xy):
                    return True
        return False

    def beside(p, q):
        out = way.get(p.name)
        if not out or out != way.get(q.name):
            return False
        i = 1 if out[0] else 0
        lo, hi = sorted((p.xy[i], q.xy[i]))
        if any(way.get(k.name) == out and lo + .1 < k.xy[i] < hi - .1 for k in v.sh.parts[p.ref].pins):
            return False
        ends = ([(t.xy[0] + out[0] * k * STEP, t.xy[1] + out[1] * k * STEP) for t in (p, q)] for k in range(3))
        return any(abs(a[1 - i] - b[1 - i]) < .1 and clear(p.xy, a, b, q.xy) for a, b in ends)

    for p, q in itertools.combinations(pins, 2):
        a, b = group[p.comp], group[q.comp]
        if a is not b and (beside(p, q) if p.ref == q.ref else along(p, q)):
            a += b
            group |= {k: a for k, g in group.items() if g is b}
    return [g for g in {id(g): g for g in group.values()}.values() if len(g) > 1]


def _clear(v, net):
    """A test whether a wire of the net through some points would meet no part, and no wire, pin, name or symbol of another."""
    mine = {i for i, x in enumerate(v.sh.nets) for q in x.pins if v.n.net_of.get((q.ref, q.number)) == net}
    lines = [(a, b) for a, b, c in v.sh.wires if v.sh.comp_net.get(c) not in mine] + v.buses
    lines += [(t, e) for t, e, _c, name in v.leads if v.n.net_of.get(tuple(name.rsplit(".", 1))) != net]
    boxes = [CS.band(o) for o, c in (*v.sh.labels, *v.sh.glyphs) if v.sh.comp_net.get(c) not in mine]

    def clear(*points):
        segs = [(a, b) for a, b in itertools.pairwise(points) if math.dist(a, b) > .1]
        for a, b in segs:
            lo, hi = tuple(map(min, a, b)), tuple(map(max, a, b))
            if any(_cross(a, b, c, d) for c, d in lines) or any(
                    lo[0] < x1 and x0 < hi[0] and lo[1] < y1 and y0 < hi[1] for x0, y0, x1, y1 in boxes):
                return False
        return not v.over_bodies(segs)
    return clear


def _straight_share(v, pins):
    """Share of the piece's pins that sit on, or drop straight onto, its longest straight run (reported, not judged)."""
    runs = defaultdict(list)
    for a, b in v.segs.get(pins[0].comp, []):
        if abs(a[1] - b[1]) < .02:
            runs[("h", round(a[1], 1))].append((min(a[0], b[0]), max(a[0], b[0])))
        elif abs(a[0] - b[0]) < .02:
            runs[("v", round(a[0], 1))].append((min(a[1], b[1]), max(a[1], b[1])))
    best = 0
    for (way, c), spans in runs.items():
        lo, hi = min(s[0] for s in spans), max(s[1] for s in spans)
        n = 0
        for q in pins:
            along, across = (q.xy[0], q.xy[1]) if way == "h" else (q.xy[1], q.xy[0])
            if lo - .1 <= along <= hi + .1:
                foot = (along, c) if way == "h" else (c, along)
                n += abs(across - c) < .1 or any(
                    CS._on_interior(CS_mid(q.xy, foot), a, b) for a, b in v.segs[q.comp])
        best = max(best, n)
    return round(best / len(pins), 2)


def CS_mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


# --- O3 / O5: feedback -----------------------------------------------------------------------------------------
def amp_loops(v: View):
    """Feedback loops round each amplifier: [{"amp", "elem", "legs": [(net, pad, pad)], "taps": [net]}].
    A leg is one wire to draw; pads are (ref, pad). Direct part or wire from output to an input, or output - part - node -
    resistor - input (Sallen-Key)."""
    n, out = v.n, []
    for r, _u, o, p, m, comp in enrich._amps(n):
        onet = n.pads[r].get(o)
        if not onet or v.is_rail(onet) and is_ground_net(onet):
            continue
        for inp in (m, p):
            inet = n.pads[r].get(inp)
            if not inet or (v.is_rail(inet) and inet != onet):
                continue
            base = {"amp": r, "comparator": comp, "sign": "-" if inp == m else "+"}
            if inet == onet:
                out.append({**base, "elem": None, "legs": [(onet, (r, o), (r, inp))], "taps": []})
                continue
            pad = lambda x, net: next((x, q) for q in n._two_pads(x) if n.pads[x].get(q) == net)
            for x, far in n.hang(onet, ("R", "C", "L", "D")):
                if far == inet:
                    out.append({**base, "elem": x, "legs": [(onet, (r, o), pad(x, onet)), (inet, pad(x, inet), (r, inp))],
                                "taps": [inet]})
                elif rail_sign(far) is None:
                    for s, end in n.hang(far, ("R",)):
                        if end == inet and s != x:
                            out.append({**base, "elem": x, "legs": [(onet, (r, o), pad(x, onet)), (far, pad(x, far), pad(s, far)),
                                                                    (inet, pad(s, inet), (r, inp))], "taps": [far, inet]})
    return out


def unread_amps(v: View):
    """Chips that are amplifiers by value or purpose but whose pins could not be told apart."""
    known = {a[0] for a in enrich._amps(v.n)}
    return [r for r, p in v.n.parts.items() if v.n.kind(r) == "IC" and r not in known and
            (re.match(r"(LM358|LM324|LM2904|TL0[678]\d|MCP60\d|NE5532|OP-?AMP)", str(p.get("value")), re.IGNORECASE)
             or re.match(r"\s*op-?amp\b", v.purpose(r), re.IGNORECASE))]


def o3(v: View):
    findings, un, judged = [], [f"{r}: an amplifier whose pins are not known" for r in unread_amps(v)], []
    loops = amp_loops(v)
    for lp in loops:
        for net, a, b in lp["legs"]:
            pa, pb = v.pin.get(a), v.pin.get(b)
            got = v.path(pa, pb)
            if got is None:
                un.append(f"{lp['amp']}: feedback net {net} has no wire between {'.'.join(a)} and {'.'.join(b)} (see O5)")
                continue
            judged.append(net)
            # the input side of the loop is judged whole, its branches included; the output may run on to the rest of the sheet
            for p, what in v.crossings(v.segs[pa.comp] if net in lp["taps"] else got[1], pa.comp):
                findings.append(_find(p, f"the feedback wire {net} of {lp['amp']} crosses {what}", net=net))
            if other := v.strangers(pa.comp, net):
                findings.append(_find(pb.xy, f"the feedback wire {net} of {lp['amp']} is joined to {', '.join(other)}, against the spec", net=net))
    findings = list({(tuple(f["where"]), f["net"]): f for f in findings}.values())
    return verdict(loops or un, findings, un, feedback_nets=sorted(set(judged)))


def regulator_taps(v: View):
    """[(ref, [sense pads], net, direct)]: `direct` = the pin senses the output rail itself, no divider."""
    n, by = v.n, defaultdict(list)
    for q, f in v.facts["pins"].items():
        r, pad = n.split(q)
        net = f["net"]
        if n.kind(r) != "IC" or not net or is_ground_net(net) or len(n.nets[net]) < 2:
            continue
        name = enrich._norm(f["name"] or net)
        if _NOT_REGULATION.search(name) or _NOT_REGULATION.search(net):
            continue
        if f["role"] == "feedback" or _divider_from_own_output(v, r, pad, net):
            by[(r, net)].append(pad)
    out = []
    for (r, net), pads in by.items():
        makers = _output_pins(v, r, net, pads)
        direct = bool(makers) or v.cls(net) in ("supply", "reg_output")
        out.append((r, pads, net, direct))
    return out


def _output_pins(v, r, net, but=()):
    """Pads that put the output on a net: an inductor, or this regulator's own output pins."""
    coils = [q for q in v.n.nets[net] if v.n.kind(q[0]) == "L"]
    mine = [q for q in coils if any(x != net and x in v.n.pads[r].values() for x in v.n.two[q[0]])]      # from this chip's switch node
    return (mine or coils) + [q for q in v.n.nets[net] if q[0] == r and q[1] not in but and
                              (v.role(*q) == "output" or v.pname(*q) in ("K", "CATHODE", "OUT", "VO", "VOUT"))]


def _divider_from_own_output(v, r, pad, net):
    """An ADJ / REF pin the lexicon does not know: resistor to an output this part makes, resistor to ground."""
    if v.role(r, pad) in ("supply_in", "ground", "output", "control", "switch") or v.is_rail(net):
        return False
    hang = v.n.hang(net, ("R",))
    return any(is_ground_net(o) for _x, o in hang) and any(
        not is_ground_net(o) and any(q[0] == r and v.pname(*q) in ("K", "CATHODE", "OUT", "VO", "VOUT") for q in v.n.nets[o])
        for _x, o in hang)


def o5(v: View):
    findings, nets = [], []
    un = [f"{r}: an amplifier whose pins are not known" for r in unread_amps(v)]
    for r, pads, net, direct in regulator_taps(v):
        sense = [v.pin.get((r, p)) for p in pads]
        if None in sense:
            un.append(f"{r}.{pads[sense.index(None)]} is not on this sheet")
            continue
        name = ", ".join(q.name for q in sense)
        rec = {"net": net, "sense": name, "kind": "output rail sensed directly" if direct else "divider tap"}
        if direct:
            makers = [v.pin[q] for q in _output_pins(v, r, net, pads) if q in v.pin]
            if not makers:
                un.append(f"{name} senses {net}, but what makes that output is not on this sheet")
                continue
            segs, comps = [], {q.comp for q in makers}
            for q in sense:
                if q.comp not in comps:
                    findings.append(_find(q.xy, f"{q.name} senses {net} but no wire joins it to the output ({makers[0].name})",
                                          net=net, ref=r))
                else:
                    segs += min((v.path(q, m) for m in makers if m.comp == q.comp), key=lambda t: t[0])[1]
            rec["crossings"] = len(v.crossings(segs, sense[0].comp)) if segs else 0
        else:
            pins = v.drawn(net)
            un += _gone(v, net)
            away = [q for q in pins if q.comp != sense[0].comp]
            if away:
                findings.append(_find(sense[0].xy, f"feedback net {net}: {name} is not wired to {', '.join(q.name for q in away)}",
                                      net=net, ref=r))
            parts = {q.comp for q in pins}
            segs = [s for c in parts for s in v.segs.get(c, [])]
            rec["crossings"] = sum(len(v.crossings(v.segs.get(c, []), c)) for c in parts)
            rec["top_wired_to_output"] = _top_reaches_output(v, r, net)
        findings += [_find(p, f"feedback wire {net} runs over {b}", net=net, ref=b) for b, p in v.over_bodies(segs)]
        if other := sorted({x for q in sense for x in v.strangers(q.comp, net)}):
            findings.append(_find(sense[0].xy, f"feedback net {net} is joined to {', '.join(other)}, against the spec", net=net, ref=r))
        nets.append(rec)
    for lp in amp_loops(v):
        rec = {"net": lp["legs"][-1][0], "sense": f"{lp['amp']} input {lp['sign']}", "kind": "amplifier loop", "crossings": 0}
        for net, a, b in lp["legs"]:
            pa, pb = v.pin.get(a), v.pin.get(b)
            if pa is None or pb is None:
                un.append(f"{'.'.join(a if pa is None else b)} is not on this sheet")
                continue
            got = v.path(pa, pb)
            if got is None:
                findings.append(_find(pb.xy, f"feedback of {lp['amp']}: {pa.name} and {pb.name} are joined by name only ({net})",
                                      net=net, ref=lp["amp"]))
                continue
            rec["crossings"] += len(v.crossings(got[1], pa.comp))
            if other := v.strangers(pa.comp, net):
                findings.append(_find(pb.xy, f"feedback net {net} is joined to {', '.join(other)}, against the spec", net=net, ref=lp["amp"]))
            un += _gone(v, net) if net in lp["taps"] else []
            findings += [_find(p, f"feedback wire {net} runs over {r}", net=net, ref=r) for r, p in v.over_bodies(got[1])]
            if net in lp["taps"] and (away := [q for q in v.drawn(net) if q.comp != pa.comp]):
                findings.append(_find(pb.xy, f"feedback net {net}: {pb.name} is not wired to {', '.join(q.name for q in away)}",
                                      net=net, ref=lp["amp"]))
        nets.append(rec)
    findings = list({(tuple(f["where"]), f["what"]): f for f in findings}.values())
    return verdict(nets or un, findings, un, feedback=nets)


def _gone(v, net):
    return [f"{r}, on feedback net {net}, is not on this sheet" for r, _p in v.n.nets[net] if r in v.missing and v.n.kind(r) != "TP"]


def _top_reaches_output(v, r, net):
    """Does the top of the divider reach the inductor / output pin by wire? None when that cannot be told."""
    said = []
    for x, o in v.n.hang(net, ("R",)):
        if is_ground_net(o) or (x, v.n._two_pads(x)[0]) not in v.pin:
            continue
        top = next(v.pin[(x, p)] for p in v.n._two_pads(x) if v.n.pads[x].get(p) == o)
        makers = [v.pin[q] for q in _output_pins(v, r, o) if q in v.pin]
        if makers:
            said.append(any(m.comp == top.comp for m in makers))
    return all(said) if said else None


# --- O4 ---------------------------------------------------------------------------------------------------------
def bypass_caps(v: View):
    """[(cap, rail net, {ref: [pads it may serve]}, declared)]"""
    n, out = v.n, []
    for c in n.two:
        if n.kind(c) != "C":
            continue
        role = v.facts["parts"][c]["role"]
        said = str(n.parts[c].get("decouples") or "")
        rail = next((x for x in n.two[c] if x and not is_ground_net(x)), None)
        if rail is None or not (said or any(x and is_ground_net(x) for x in n.two[c])):
            continue
        if said:
            ref, _, pad = said.partition(".")                         # a part the spec does not have leaves no pads: unchecked
            pads = [pad] if pad and n.pads[ref].get(pad) == rail else [p for p, x in n.pads.get(ref, {}).items() if x == rail]
            out.append((c, rail, {ref: pads}, True))
            continue
        if role not in ("bypass", "bulk", "pin_bypass"):
            continue
        serve = defaultdict(list)
        for r, p in n.nets[rail]:
            if n.kind(r) != "IC":
                continue
            reg = v.facts["parts"][r]["role"] == "regulator"
            if role == "pin_bypass":
                ok = bool(_INTERNAL_SUPPLY.match(v.pname(r, p)) or _INTERNAL_SUPPLY.match(rail))
            else:
                ok = v.role(r, p) == "supply_in" or (reg and v.role(r, p) in ("output", "bias"))
                ok = ok and (role == "bypass" or reg)          # a bulk capacitor on a load's rail serves the rail
            if ok:
                serve[r].append(p)
        named = {r: ps for r, ps in serve.items() if names_ref(v.purpose(c), r)} or _named_by_kind(v, c, serve)
        serve = named if len(named) == 1 else serve
        same = {r: ps for r, ps in serve.items() if n.parts[r].get("subsystem") == n.parts[c].get("subsystem")}
        if serve:
            out.append((c, rail, dict(same or serve), False))
    return out


def _named_by_kind(v, cap, serve):
    """"flash VCC decap." serves the one chip that is called a flash; {} when the words fit none or several."""
    words = lambda s: set(re.findall(r"[a-z]{3,}", s.lower())) - {"the", "and", "for", "vcc", "vdd", "supply", "decap", "bypass", "cap", "pin"}
    mine = words(v.purpose(cap))
    hit = {r: ps for r, ps in serve.items() if mine & words(f"{v.n.parts[r].get('value') or ''} {v.purpose(r)}")}
    return hit if len(hit) == 1 else {}


def _says(v, text, cap, ref):
    """Does this note say that `cap` serves `ref`? A line about other capacitors, or that gives this one another chip, does not."""
    caps = lambda s: {c for c in v.n.two if v.n.kind(c) == "C" and names_ref(s, c)}
    chips = lambda s: re.search(r"\b(?:U|IC)\d", s) or any(names_ref(s, r) for r in v.n.parts if v.n.kind(r) == "IC")
    if not caps(text):
        return names_ref(text, ref)
    lines = []
    for ln in re.split(r"[\n;]|\.\s", text):
        bits = ln.split(",")
        lines += bits if len(bits) > 1 and all(caps(b) and chips(b) for b in bits) else [ln]
    mine = [ln for ln in lines if cap in caps(ln)]
    if any(names_ref(ln, ref) for ln in mine):
        return True
    return bool(mine) and not any(chips(ln) for ln in mine) and \
        any(names_ref(ln, ref) and not caps(ln) for ln in lines)             # one sentence broken over two lines


def _note_group(v, cap, refs, rail_piece):
    """A note saying what the capacitor serves, in the same frame, or next to it or to capacitors on its piece of the rail."""
    part = v.sh.parts[cap]
    mates = {cap} | {q.ref for q in v.sh.comp_pins(rail_piece) if v.n.kind(q.ref) == "C"}
    for r in refs:
        for s, bx in v.notes_naming(r):
            if not _says(v, s, cap, r):
                continue
            if any(_inside(part.bbox, R) and _inside(bx, R, 2.6) for R in v.rects if _group_frame(v, R)):
                return s
            if (_BYPASS_WORDS.search(s) or names_ref(s, cap)) and \
                    any(CS.gap(v.sh.parts[m].bbox, bx) <= NOTE_REACH_MM for m in mates if m in v.sh.parts):
                return s
    return None


def _group_frame(v, R):
    """A frame that groups something: not one drawn round every part of a sheet of several chips."""
    return any(not _inside(p.bbox, R) for p in v.sh.parts.values()) or sum(v.n.kind(r) == "IC" for r in v.n.parts) < 2


def _inside(b, R, slack=.3):
    """Is box b inside outline R: a box, or the corner points of a closed line?"""
    if isinstance(R[0], tuple):
        return rect_touches_ink(b, [("poly", R, True)]) and not rect_touches_ink(b, [("poly", R, False)])
    return b[0] >= R[0] - slack and b[1] >= R[1] - slack and b[2] <= R[2] + slack and b[3] <= R[3] + slack


def _bounds(R):
    return R if not isinstance(R[0], tuple) else tuple(f(p[i] for p in R) for f, i in ((min, 0), (min, 1), (max, 0), (max, 1)))


def _apart(b, R, slack=.3):
    """Is box b wholly outside outline R?"""
    if isinstance(R[0], tuple):
        return not rect_touches_ink(b, [("poly", R, True)])
    return b[2] <= R[0] + slack or b[0] >= R[2] - slack or b[3] <= R[1] + slack or b[1] >= R[3] - slack


def o4(v: View):
    findings, un, caps = [], [], []
    for c, rail, serve, declared in bypass_caps(v):
        pc = next((v.pin.get((c, p)) for p in v.n._two_pads(c) if v.n.pads[c].get(p) == rail), None)
        targets = [v.pin[(r, p)] for r, ps in serve.items() for p in ps if (r, p) in v.pin]
        if pc is None or not targets:
            un.append(f"{c} or the part it serves is not on this sheet")
            continue
        if all(t.net != pc.net for t in targets):
            un.append(f"{c}: the sheet connects it to another net than {targets[0].name}, against the spec")
            continue
        runs = [(got[0], t) for t in targets if (got := v.path(pc, t))]
        d, t = min(runs, key=lambda x: x[0], default=(None, None))
        note = _note_group(v, c, serve, pc.comp)
        others = {q.ref for q in v.pin.values() if q.comp == pc.comp and v.n.kind(q.ref) == "IC"} - set(serve)
        limit = BYPASS_WIRE_MM if others else BYPASS_OWN_WIRE_MM
        ok = (d is not None and d <= limit) or note is not None
        caps.append({"ref": c, "serves": sorted(serve), "declared": declared, "guess": len(serve) > 1, "wire_mm": None if d is None else round(d, 1),
                     "pin": t.name if t else None, "note": note, "ok": ok})
        if not ok:
            who = "/".join(sorted(serve))
            near = min(CS.gap((*pc.xy, *pc.xy), (*q.xy, *q.xy)) for q in targets)
            findings.append(_find(pc.xy, f"{c} on {rail} is not wired to a supply pin of {who} ({near:.0f} mm away) and no note says "
                                  "what it serves" if d is None else f"{c} on {rail} reaches {t.name} only after {d:.0f} mm of wire "
                                  f"(limit {limit:g}) and no note names {who}", ref=c, net=rail))
    return verdict(caps or un, findings, un, caps=caps, limit_mm=[BYPASS_WIRE_MM, BYPASS_OWN_WIRE_MM])


# --- O6 ---------------------------------------------------------------------------------------------------------
def pulls(v: View):
    """[(resistor, signal net, rail net, [pads pulled])]. A purpose text decides when there is one; else the topology,
    without load, bias, divider and op-amp resistors."""
    n, out = v.n, []
    amp_in = {n.pads[a[0]].get(p) for a in enrich._amps(n) for p in (a[3], a[4])}
    for r, (a, b) in n.two.items():
        if n.kind(r) != "R" or not a or not b or v.is_rail(a) == v.is_rail(b):
            continue
        rail, sig = (a, b) if v.is_rail(a) else (b, a)
        said = v.purpose(r)
        if said:
            if not _PULL.search(said):
                continue
        elif v.facts["parts"][r]["role"] not in ("pullup", "pulldown") or sig in amp_in or \
                any(o and not v.is_rail(o) for _c, o in n.hang(sig, ("C",))) or \
                any(v.pname(*q).startswith("DISCH") for q in n.nets[sig]):
            continue
        pulled = [q for q in n.nets[sig] if v.active(q[0])]
        if not said and all(n.kind(q[0]) == "Q" and v.pname(*q) != "G" for q in pulled):
            continue
        if pulled:
            out.append((r, sig, rail, pulled))
    return out


def o6(v: View):
    findings, un, seen = [], [], []
    for r, sig, rail, pulled in pulls(v):
        me = next((v.pin.get((r, p)) for p in v.n._two_pads(r) if v.n.pads[r].get(p) == sig), None)
        chips = [q for q in pulled if v.n.kind(q[0]) != "J"]             # a header on the same net is not what is pulled
        pins = [v.pin[q] for q in chips or pulled if q in v.pin]
        if me is None or not pins:
            un.append(f"{r} or the pin it pulls is not on this sheet")
            continue
        if all(q.net != me.net for q in pins):
            un.append(f"{r}: the sheet connects it to another net than {pins[0].name}, against the spec")
            continue
        if other := v.strangers(me.comp, sig):
            un.append(f"{r}: its wire also joins {', '.join(other)}, against the spec")
            continue
        seen.append(r)
        if all(q.comp != me.comp for q in pins):
            q = min(pins, key=lambda q: abs(q.xy[0] - me.xy[0]) + abs(q.xy[1] - me.xy[1]))
            findings.append(_find(me.xy, f"{r} pulls {sig} to {rail} but no wire joins it to {q.name}", ref=r, net=sig))
    return verdict(seen or un, findings, un, pulls=seen)


# --- O7 ---------------------------------------------------------------------------------------------------------
def families(names, least=None):
    """Groups of at least `least` (BUS_MIN) like-named nets: D0 D1 D2, or one prefix (SPI_SCK SPI_MOSI SPI_MISO). Differential
    pairs never make a family; a name like CS_N whose other half is absent is active-low, not half a pair."""
    by, pair = defaultdict(set), re.compile(r"(.*?)(_?DP|_?DM|_?DN|[+-]|_P|_N)$", re.IGNORECASE)
    halves = defaultdict(set)
    for x in names:
        if m := pair.match(x.rsplit("/", 1)[-1]):
            halves[m[1].upper()].add(m[2].upper())
    for x in names:
        u = x.rsplit("/", 1)[-1]
        if (m := pair.match(u)) and len(halves[m[1].upper()]) > 1:
            continue
        if m := re.fullmatch(r"(.*?)(\d+)(\D*)", u):
            by[(m[1], m[3])].add(x)
        if m := re.match(r"([A-Za-z][A-Za-z0-9]*)[_.](?=.)", u):
            by[(m[1] + "_",)].add(x)
    out = []
    for s in sorted((s for s in by.values() if len(s) >= (least or BUS_MIN)), key=len, reverse=True):
        if not any(s <= t for t in out):
            out.append(s)
    return [sorted(s, key=lambda x: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]) for s in out]


def bus_members(label, aliases=None):
    """Nets a KiCad bus name carries: D[0..3], {A B}, PRE{A B[0..1]}, {ALIAS}."""
    s = label.strip().lstrip("/")
    if m := re.fullmatch(r"(.*?)\{(.*)\}", s):
        return {(f"{m[1]}." if m[1] else "") + y for z in m[2].split() for x in (aliases or {}).get(z, [z])
                for y in (bus_members(x) or {x})}
    if m := re.fullmatch(r"(.*)\[(\d+)\.\.(\d+)\]", s):
        a, b = sorted((int(m[2]), int(m[3])))
        return {f"{m[1]}{i}" for i in range(a, b + 1)}
    return set()


def _bus_index(v, by_name=True):
    """{wire component: {(bus id)}} through bus entries, and {bus id: nets its name carries}. Without ``by_name`` two
    buses that only share a name are two."""
    uf = CS._UF()
    key = lambda s: (CS._key(s[0]), CS._key(s[1]))
    on = lambda p, s: CS._key(p) in key(s) or CS._on_interior(p, *s)
    for s in v.buses:
        uf.find(key(s))
        for t in v.buses:
            if any(on(p, t) for p in s):
                uf.union(key(s), key(t))
    carries, first, named = defaultdict(set), {}, []
    for lab, _c in v.sh.labels:
        for s in v.buses:
            if (ms := bus_members(lab.name, v.aliases)) and on(lab.anchor, s):
                if by_name:
                    uf.union(key(s), first.setdefault(lab.name, key(s)))  # one bus name in two places is one bus
                named.append((s, ms))
    for s, ms in named:
        carries[uf.find(key(s))] |= ms
    reach = defaultdict(set)
    for e in v.entries:
        for tip, far in (e, e[::-1]):
            hit = {uf.find(key(s)) for s in v.buses if on(far, s)}
            if hit:
                comps = {c for a, b, c in v.sh.wires if on(tip, (a, b))} | {q.comp for q in v.pin.values() if CS._key(q.xy) == CS._key(tip)}
                for c in comps:
                    reach[c] |= hit
    return reach, carries


def on_one_bus(v, net, here, there, index):
    """Does a bus carry this net from the one set of drawn pins to the other?"""
    reach, carries = index
    name = net.lstrip("/")
    # it is the label on the wire that picks the bus member: a wire without it reaches the bus and connects to nothing
    told = {c for o, c in v.sh.labels if o.name.lstrip("/") == name}
    a, b = (set().union(*(reach.get(q.comp, set()) for q in qs if q.comp in told)) for qs in (here, there))
    return any(name in carries.get(k, ()) for k in a & b)


def _protects(v, a, b):
    """Is one of two parts a clamp at the other, a connector?"""
    from owner_rules_support import _is_clamp                                 # it is built on this file
    return any(_is_clamp(v, x) and v.n.kind(y) == "J" for x, y in ((a, b), (b, a)))


def o7(v: View):
    n, by, through = v.n, defaultdict(set), defaultdict(set)
    shared = {x for x in n.nets if len({r for r, _p in n.nets[x] if n.kind(r) == "J"}) > 2}
    # a net nobody named is a wire of its own, but where more than two connectors share it
    sig = [x for x in n.nets if not v.is_rail(x) and (x in shared or not is_auto_name(x))]
    ends = {x: {r for r, _p in n.nets[x] if v.active(r)} for x in sig}
    for x in sig:
        for a, b in itertools.combinations(sorted(ends[x]), 2):
            by[(a, b)].add(x)
        for _r1, y in n.hang(x, ("R",)):                             # one series resistor in the way
            if y in ends:
                for a, b in itertools.product(ends[x], ends[y]):
                    if a != b:
                        through[tuple(sorted((a, b)))].add(x)
    index = _bus_index(v)
    findings, groups, un = [], [], []
    for (a, b), names in sorted(by.items()):
        by_ends = defaultdict(list)
        for x in sorted(filter(is_auto_name, names)):
            by_ends[frozenset(ends[x])].append(x)
        # what somebody named has its names at the pins (2026-12-25); what nobody named is on a bus
        alike = [(fam, False) for fam in families({x for x in names if not is_auto_name(x)})]
        for fam, bus in alike + [(xs, True) for xs in by_ends.values() if len(xs) >= SHARED_MIN]:
            un += [f"{r} is not on this sheet" for r in (a, b) if r in v.missing]
            if a in v.missing or b in v.missing:
                continue
            at = {x: [[q for q in v.drawn(x) if q.ref == r] for r in (a, b)] for x in fam}
            on = [x for x in fam if on_one_bus(v, x, *at[x], index)]
            wired = [x for x in fam if {q.comp for q in at[x][0]} & {q.comp for q in at[x][1]}]
            if _protects(v, a, b):                                       # a clamp is wired to its connector (O16)
                wired = []
            groups.append({"between": [a, b], "nets": fam, "on_a_bus": len(on), "wired": len(wired)})
            faults = [("not on a bus", [x for x in fam if x not in on])] if bus else [
                ("named, but on a bus", on), ("named, but wired", [x for x in wired if x not in on])]
            for what, those in faults:
                if those:
                    q = next(q for q in v.drawn(those[0]) if q.ref == a)
                    findings.append(_find(q.xy, f"{len(fam)} like signals {a} to {b} ({', '.join(fam)}); {what}: {', '.join(those)}",
                                          net=those[0], ref=a))
    border = [{"between": list(k), "nets": f} for k, ns in sorted(through.items()) for f in families(ns)
              if not any(set(g["between"]) == set(k) for g in groups)]
    return verdict(groups or un, findings, un, groups=groups, through_series_resistors_not_judged=border)


# --- O8 ---------------------------------------------------------------------------------------------------------
def _isolation_domains(v):
    out = defaultdict(set)
    tag = {x["name"]: x["isolation_domain"] for x in v.spec.get("nets", []) if x.get("isolation_domain")}
    for r, p in v.n.parts.items():
        ds = {tag[x] for x in v.n.pads[r].values() if x in tag}
        if p.get("isolation_domain"):
            out[str(p["isolation_domain"])].add(r)
        elif len(ds) == 1 and not p.get("isolation_rating"):
            out[str(ds.pop())].add(r)
    return out if len(out) > 1 else {}


def _subject(v, text):
    """The part a note opens with: "R3: place close to the load" is about R3."""
    m = re.match(r"\W*([A-Za-z]+\w*)\s*:", text)
    return m[1] if m and m[1] in v.n.parts else None


def _states_rule(v, r, text):
    """A note that says something about placing the part: a placement word, or two words of its purpose."""
    words = lambda s: set(re.findall(r"[a-z]{4,}", s.lower()))
    return len(text.split()) >= 3 and bool(_NOTE_WORDS.search(text) or len(words(text) & words(v.purpose(r))) > 1)


def _about_another(v, r, text):
    return not names_ref(text, r) and (_subject(v, text) or any(
        names_ref(text, o) for o in v.n.parts if o != r and re.match(r"[A-Za-z]+", o)[0] == re.match(r"[A-Za-z]+", r)[0]))


def _region(v, refs, others):
    """'' when a titled outline holds these parts and none of the others, else what is wrong."""
    held = [R for R in v.rects if all(_inside(v.sh.parts[r].bbox, R) for r in refs)
            and all(_apart(v.sh.parts[o].bbox, R) for o in others)]
    if not held:
        return "has no outline that holds its parts and nothing else"
    for R in held:
        x0, y0, x1, y1 = whole = _bounds(R)
        rivals = [Q for Q in v.rects if not _inside(whole, Q)]
        for s, bx in v.texts:
            if not s.strip() or _NET_RECORD.match(s) or _subject(v, s) or not x0 - 1 <= bx[0] <= x1:
                continue
            if not (y0 - 6 <= bx[1] <= y0 + 6 or y1 - 6 <= bx[3] <= y1 + 6):
                continue
            if _inside(bx, R, 2.6) or not any(_inside(bx, Q, 2.6) for Q in rivals):      # not the next frame's title
                return ""
    return "has an outline without a title"


def o8(v: View):
    findings, un, need = [], [], []
    for r, p in sorted(v.n.parts.items()):
        m = _BOARD_RULE.search(v.purpose(r))
        if not m and p.get("criticality") != "high":
            continue
        why = f"purpose says '{m[0].strip()}'" if m else "criticality is high"
        if r in v.missing:
            un.append(f"{r} is not on this sheet")
            continue
        body = v.sh.parts[r].bbox
        ok = any(_states_rule(v, r, s) for s, _b in v.notes_naming(r)) or \
            any(_NOTE_WORDS.search(s) and CS.gap(body, bx) <= NOTE_REACH_MM and not _about_another(v, r, s) for s, bx in v.texts)
        need.append({"kind": "note", "ref": r, "why": why, "ok": ok})
        if not ok:
            findings.append(_find(v.sh.parts[r].centre, f"{r}: {why}, but no note on the sheet tells the board designer", ref=r))
    if any(p.get("decouples") for p in v.n.parts.values()):
        caps = o4(v).get("caps", [])
        un += [f"{r}: what it decouples could not be judged (see O4)" for r, p in v.n.parts.items()
               if p.get("decouples") and r not in {c["ref"] for c in caps}]
        for c in caps:
            if c["declared"]:
                need.append({"kind": "decouples", "ref": c["ref"], "why": "spec declares what it decouples", "ok": c["ok"]})
                if not c["ok"]:
                    findings.append(_find(v.sh.parts[c["ref"]].centre, f"{c['ref']} decouples {'/'.join(c['serves'])} by the spec; the "
                                          "sheet shows it neither by wire nor by note", ref=c["ref"]))
    subs = defaultdict(set)
    for r, p in v.n.parts.items():
        if p.get("subsystem"):
            subs[str(p["subsystem"])].add(r)
    iso = _isolation_domains(v)
    regions = [("isolation domain", d, rs, set().union(*(iso[e] for e in iso if e != d))) for d, rs in sorted(iso.items())]
    if len(subs) > 1:                                   # a one-part subsystem needs no outline of its own
        regions += [("subsystem", d, rs, set().union(*(subs[e] for e in subs if e != d))) for d, rs in sorted(subs.items()) if len(rs) > 1]
    for kind, d, rs, others in regions:
        if gone := [r for r in rs if r in v.missing]:
            un.append(f"{', '.join(gone)} of {d} not on this sheet")
            continue
        wrong = _region(v, rs, others - set(v.missing))
        need.append({"kind": kind, "region": d, "why": f"{kind} {d}: {', '.join(sorted(rs))}", "ok": not wrong})
        if wrong:
            findings.append(_find(v.sh.parts[min(rs)].centre, f"{kind} {d} ({', '.join(sorted(rs))}) {wrong}", ref=min(rs)))
    return verdict(need or un, findings, un, needs=need)


# --- entry points ----------------------------------------------------------------------------------------------
def check(sch_path, spec) -> dict:
    """The verdict of every rule for one sheet. A file that cannot be read is reported unchecked, never clean."""
    try:
        v = View(sch_path, spec)
        if not v.sh.parts:
            raise ValueError("no parts found on the sheet")
    except Exception as e:                                                    # noqa: BLE001 - any unreadable file
        return {**{k: {"checked": False, "why": f"cannot read the sheet: {type(e).__name__}: {e}"[:200]} for k in RULES}, "sheet": {}}
    out = {}
    for k, fn in zip(OWN, (o1, o2, o3, o4, o5, o6, o7, o8), strict=True):
        try:
            out[k] = fn(v)
        except Exception as e:                                                # noqa: BLE001 - one rule must not hide the rest
            out[k] = {"checked": False, "why": f"checker error: {type(e).__name__}: {e}"[:200]}
    import owner_rules_support                                                # it is built on this file
    small = owner_rules_support.check(sch_path, spec)
    out |= {k: small[key] for k, key in SUPPORT.items()}
    drawn = defaultdict(set)
    for q, p in v.pin.items():
        if q in v.n.net_of:
            drawn[p.net].add(v.n.net_of[q])
    out["sheet"] = {"parts": len(v.sh.parts), "missing_parts": v.missing, "child_sheets": v.child_sheets,
                    "drawn_end_for_end": v.swapped, "nets_joined_against_spec": sorted(map(sorted, (s for s in drawn.values() if len(s) > 1)))}
    return out


def table(rows: dict) -> str:
    """rule | sheets | applicable | pass | fail | unchecked | findings"""
    ls = [f"{'rule':5}{'applies':>8}{'pass':>6}{'fail':>6}{'unchecked':>11}{'findings':>10}   of {len(rows)} sheets"]
    for k in RULES:
        rs = [r[k] for r in rows.values()]
        ap = [r for r in rs if r["checked"] and r["applicable"]]
        ls.append(f"{k:5}{len(ap):8}{sum(r['ok'] for r in ap):6}{sum(not r['ok'] for r in ap):6}{sum(not r['checked'] for r in rs):11}"
                  f"{sum(len(r['findings']) for r in ap):10}")
    return "\n".join(ls)


def corpus_jobs():
    for g in sorted(GOLDENS.glob("*.canon.sch")):
        n = g.name.split(".")[0]
        yield f"golden:{n}", g, CORPUS / n / "spec.json"
    for h in sorted(CORPUS.glob("*/hand_wired.kicad_sch")):
        yield f"hand:{h.parent.name}", h, h.parent / "spec.json"


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    out, rest = Path(argv[0]), argv[1:]
    jobs = list(corpus_jobs()) if "--corpus" in rest else []
    for a in rest:
        if a != "--corpus":
            name, _, pair = a.partition("=")
            sch, _, spec = pair.rpartition(":")
            jobs.append((name, Path(sch), Path(spec)))
    t, rows = time.time(), {}
    for name, sch, spec in jobs:
        rows[name] = check(sch, json.loads(spec.read_text()))
    out.write_text(json.dumps(rows, indent=1))
    groups = {"goldens": "golden:", "human references": "hand:"} if "--corpus" in rest else {"": ""}
    for title, pre in groups.items():
        print(f"\n{title}\n{table({k: r for k, r in rows.items() if k.startswith(pre)})}")
    print(f"\n{len(rows)} sheets in {time.time() - t:.1f} s -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
