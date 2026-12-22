"""Approach B: layered schematic layout with collapsed vertical strings and fixed ports.

    layout(spec) -> kit.Drawing            alg_b.py OUT_DIR fixture...

Stages (all lengths inside are in 1.27 mm grid units, Y down):

1. classify   nets -> ground / rail / signal; two-pin parts by the nets they join; rails become glyphs, or a drawn
              lane where the power path runs (regulator pin or series part plus the parts that hang on it).
2. strings    dividers, pull-ups, shunts, loads on a transistor and bypass parts become vertical chains with
              feet (tap rows) BEFORE layering; a chain is rigid unless a wire has to pass through one of its leads.
3. layers     what is left is oriented source to sink, feedback parts sit beside the device they close round.
4. rows       one matrix of difference constraints per sheet; wires are straightened greedily by priority, an
              alignment is taken only if every separation still holds (Brandes-Koepf idea, exact feasibility).
5. channels   one vertical track per net between two layers; crossings are counted on those routed trees.
6. search     deterministic hill climb over layers, order, poses, mirrors and (generated symbols only) pin order,
              on the routed cost; then the drawing is checked and, if a net is still wrong, that net gets labels.
7. finish     alg_b_bus: like signals as a bus; alg_b_rails: glyphs of one net and group become one drawn rail;
              alg_b_align: peer parts on one row; alg_b_notes: notes and outlined groups, from the spec's own words only.
              (alg_b_pair: cross-coupled pairs start the search from, and are held to, their mirror image.)
"""
from __future__ import annotations

import copy
import itertools
import math
import random
import re
import sys
import warnings
from collections import defaultdict
from pathlib import Path

warnings.simplefilter("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from alg_b_align import align, over_wire
from alg_b_bus import draw_buses, families
from alg_b_emit import Sheet
from alg_b_flow import awkward, directions, path_cost
from alg_b_names import name_pins
from alg_b_notes import memos, notes, regions
from alg_b_pair import lopsided, mirrored
from alg_b_pre import pair_order, serves
from alg_b_rails import Scene, groups, rails
from alg_b_shape import amp_pairs, askew, bridges, stacked, uneven
from alg_b_stock import fits, install
from enrich import STOCK, enrich, lint
from kit import (
    CHAR_W,
    Drawing,
    G,
    is_ground_net,
    is_power_net,
    load_spec,
    metrics,
    snap,
    verify,
)
from silkroute.core import sexpr
from silkroute.parts.authoring.symbol_text import symbol_snapshot
from silkroute.schematic.authoring.sch_gd.ic_symbol_synth import (
    classify_pin_net,
)

NEG = -1e6
CLR = 1.0                 # free rows between unrelated things
BANK_ROW = 6              # bypass capacitors in one row before the bank is folded
LANE = 2.0                # pitch of parallel wires
RAIL_H = 3.6              # height of a rail glyph with its name
GND_H = 2.0


def tw(s: str) -> float:
    """Drawn width of a text, grid units."""
    return len(s) * CHAR_W / G


# ------------------------------------------------------------------------------------------------ generated symbols
class SidePlan:
    """Role-sided box for an IC the catalog can only draw as a one-sided connector strip."""

    def __init__(self, ref, value, pads, left, right, top, bottom, gaps=None, names=None):
        self.ref, self.value, self.pads, self.names = ref, value, pads, names or {}
        self.side = {"L": list(left), "R": list(right), "U": list(top), "D": list(bottom)}      # (pad, net)
        self.gaps = dict(gaps or {})                                                            # (side, i) -> extra rows

    def copy(self):
        return SidePlan(self.ref, self.value, self.pads, *(self.side[s] for s in "LRUD"), self.gaps, self.names)

    def name(self, pad, net):
        """The function name shown inside the box: the real pin name when it is known, else the net."""
        return self.names.get(pad) or net or pad

    def key(self):
        return (tuple((s, tuple(self.side[s])) for s in "LRUD"), tuple(sorted(self.gaps.items())))

    def _rows(self, s):
        out, y = [], 0
        for i in range(len(self.side[s])):
            y += (2 + self.gaps.get((s, i), 0)) if i else 0
            out.append(y)
        return out

    def _cols(self, s):
        """x of the top / bottom pins: 2 apart inside one net, 4 between nets, centred on the box."""
        k, x, out = self.side[s], 0, []
        for i, (_p, n) in enumerate(k):
            x += (2 if n and n == k[i - 1][1] else 4) if i else 0
            out.append(x)
        return [v - x // 2 for v in out]

    def geometry(self):
        """(pins, body): pins = [(pad, net, (x, y), out)] in grid units, Y down, origin at the body centre."""
        rl, rr = self._rows("L"), self._rows("R")
        h = max([0, *rl[-1:], *rr[-1:]])
        nt, nb = len(self.side["U"]), len(self.side["D"])
        ct, cb = self._cols("U"), self._cols("D")
        a, b = (max([len(self.name(*q)) for q in self.side[k]], default=0) * .95 + 1 for k in "LR")
        span = max([0, *map(abs, ct + cb)])
        mid = span + 1.2 if nt or nb else 1                         # the rail names stand in a clear centre strip
        wl, wr = (math.ceil(max(4 if nt or nb else 5, v + mid, span + 3)) for v in (a, b))
        lt, lb = (max([len(self.name(*q)) for q in self.side[k]], default=0) * .95 for k in "UD")
        hh = max(4, h / 2 + 2 + (1 if nt else 0) + (1 if nb else 0), (lt + lb) / 2 + 1.6)
        hh = math.ceil(hh)
        top = -int(h // 2) + (1 if nt and not nb else 0) - (1 if nb and not nt else 0)
        pins = [(p, n, (-wl - 2, top + y), (-1, 0)) for (p, n), y in zip(self.side["L"], rl)]
        pins += [(p, n, (wr + 2, top + y), (1, 0)) for (p, n), y in zip(self.side["R"], rr)]
        pins += [(p, n, (x, -hh - 2), (0, -1)) for x, (p, n) in zip(ct, self.side["U"])]
        pins += [(p, n, (x, hh + 2), (0, 1)) for x, (p, n) in zip(cb, self.side["D"])]
        return pins, (-wl, -hh, wr, hh)

    def block(self, lib_id):
        pins, (x0, y0, x1, y1) = self.geometry()
        name = lib_id.split(":", 1)[1]
        f = "(effects (font (size 1.27 1.27)))"
        m = lambda v: round(v * G, 2)
        out = [f'\t(symbol "{lib_id}"\n\t\t(pin_names (offset 1.016))\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n'
               '\t\t(on_board yes)']
        for k, v, hide in (("Reference", "U", ""), ("Value", self.value, ""), ("Footprint", "", "(hide yes) "),
                           ("Datasheet", "", "(hide yes) "), ("Description", "", "(hide yes) ")):
            out.append(f'\t\t(property "{k}" "{sexpr.escape(v)}" (at 0 {m(-y0) + 2.54} 0) {hide}{f})')
        out.append(f'\t\t(symbol "{name}_0_1"\n\t\t\t(rectangle (start {m(x0)} {m(-y0)}) (end {m(x1)} {m(-y1)})\n'
                   '\t\t\t\t(stroke (width 0.254) (type default)) (fill (type background))))')
        out.append(f'\t\t(symbol "{name}_1_1"')
        ang = {(-1, 0): 0, (1, 0): 180, (0, -1): 270, (0, 1): 90}
        used = set()
        for p, n, (x, y), o in pins:
            used.add(p)
            out.append(f'\t\t\t(pin passive line (at {m(x)} {m(-y)} {ang[o]}) (length 2.54)\n\t\t\t\t(name "{sexpr.escape(self.name(p, n))}" {f})'
                       f'\n\t\t\t\t(number "{sexpr.escape(p)}" {f}))')
        for p in self.pads:
            if p not in used:
                out.append(f'\t\t\t(pin no_connect line (at 0 0 0) (length 0) (hide yes)\n\t\t\t\t(name "NC" {f})\n'
                           f'\t\t\t\t(number "{sexpr.escape(p)}" {f}))')
        out.append("\t\t)\n\t)")
        return "\n".join(out)


# ------------------------------------------------------------------------------------------------ elements and nodes
class Elem:
    """One thing in one layer: a part, a tap row ("foot"), a passing wire. Origin row = y of the element."""
    __slots__ = ("cols", "dn", "draw", "dummy", "gnd", "net", "node", "ports", "row", "sup", "tap", "up", "xl", "xr")

    def __init__(self, up=0.0, dn=0.0, xl=0.0, xr=0.0, ports=(), draw=None, row=False, net=None, dummy=False):
        self.up, self.dn, self.xl, self.xr, self.ports = up, dn, xl, xr, list(ports)
        self.draw, self.row, self.net, self.node, self.dummy = draw, row, net, None, dummy
        self.tap = {}                          # {(bus, port dy): net} where the port joins a bus
        self.cols = None                       # [(x0, x1)] of the parts of a row of parts; None = the whole width
        self.gnd, self.sup = [], []            # where a ground (dx, dy) / supply (net, dx, dy) glyph sits: ends of a rail lead


class Built:
    """Elements of one node, top to bottom, and the vertical wires (links) that tie them."""

    def __init__(self):
        self.el, self.links = [], []           # links: (i, j, dx, dyi, dyj, net, minsep)


class Node:
    def __init__(self, name, kind, **kw):
        self.name, self.kind = name, kind
        self.__dict__.update(kw)

    def __repr__(self):
        return f"<{self.kind} {self.name}>"


class Part2:
    """Two-pin part poses: pin half length, body box, for the first net up (vertical) or left (horizontal)."""

    def __init__(self, d, ref):
        self.d, self.ref, self.cache = d, ref, {}
        self.value = d.parts[ref].value
        self.pins = [q.num for q in d.pins(ref)]
        self.nets = [d.net_of.get((ref, n)) for n in self.pins]

    def pose(self, first_pin, vertical):
        k = (first_pin, vertical)
        if k not in self.cache:
            want = (0, -1) if vertical else (-1, 0)
            for rot in (0, 90, 180, 270):
                self.d.place(self.ref, (0, 0), rot)
                q = {p.num: p for p in self.d.pins(self.ref)}
                a, b = q[first_pin], next(p for n, p in q.items() if n != first_pin)
                if a.out == want:
                    break
            bx = [v / G for v in self.d.body(self.ref)]
            cx, cy = (a.at[0] + b.at[0]) / 2 / G, (a.at[1] + b.at[1]) / 2 / G
            half = (abs(a.at[1] - b.at[1]) if vertical else abs(a.at[0] - b.at[0])) / 2 / G
            self.cache[k] = (rot, (cx, cy), half, (bx[0] - cx, bx[1] - cy, bx[2] - cx, bx[3] - cy))
        return self.cache[k]


def kind_of(ref, lib):
    s = lib.split(":", 1)[-1]
    for pat, k in ((r"^(R|R_Small|R_US)$|^R_[^P]", "R"), (r"^C(_|$)|^CP", "C"), (r"^L(_|$)|Inductor", "L"),
                   (r"^LED", "LED"), (r"Ferrite", "FB"), (r"^Crystal|Resonator", "Y"), (r"^(Poly)?[Ff]use", "F"),
                   (r"^D(_|$)|1N|Diode|BAT|SS\d", "D"), (r"^SW", "SW")):
        if re.search(pat, s):
            return k
    m = re.match(r"[A-Za-z]+", ref)
    return {"FB": "FB", "Y": "Y", "F": "F"}.get(m[0] if m else "", (m[0][0] if m else "?"))


def value_num(v):
    m = re.match(r"\s*([\d.]+)\s*([pnuµmkKMG]?)(?:[RFHΩ]?(\d+)?)", v or "")
    if not m:
        return 0.0
    mul = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
    try:
        return float(m[1]) * mul.get(m[2], 1.0)
    except ValueError:
        return 0.0


# ------------------------------------------------------------------------------------------------ which symbol to draw
def symbols(spec):
    """(spec with drawable symbols, {ref: pads} of the chips this module draws as a box itself, pin facts).

    Boxes: every chip the catalog only has as a connector strip, and a project symbol (carried by the spec, no stock
    library) whose pin names are hidden or run into each other inside its outline."""
    install()
    out, rep = enrich(spec)
    facts = rep["infer"]
    boxes = {r: [k.rsplit(".", 1)[1] for k in facts["pins"] if k.rsplit(".", 1)[0] == r]
             for r, i in rep["ics"].items() if i["how"] == "box"}
    d = Sheet(copy.deepcopy(out))
    for p in out["parts"]:
        r, lib = p["ref"], d.parts[p["ref"]].symbol
        if r in boxes or not re.match(r"(U|IC)\d", r) or (STOCK / f"{lib.split(':')[0]}.kicad_sym").exists() or d.cat.is_multi_unit(lib):
            continue
        block = (spec.get("_lib_symbols") or {}).get(lib) or next(
            (b for b in d.cat.all_blocks() if re.search(rf'\(symbol\s+"{re.escape(lib)}"', b)), None)
        if block is None:
            continue
        if lib in (spec.get("_lib_symbols") or {}) and cramped(d, r, out["_lib_symbols"][lib]) or awkward(d, r, facts):
            boxes[r] = [q.num for q in d.pins(r)]
    return pair_order(out, boxes), boxes, facts


def _padkey(p):
    return [(0, int(t)) if t.isdigit() else (1, t) for t in re.split(r"(\d+)", str(p)) if t]


HALF = "\u200b"            # ends the name of the second half of a net that passes through a part


def halves(spec, boxes):
    """A net with pins on the left and on the right side of one chip (an ESD array the line runs through) is laid out as two
    nets, before and after the part; both halves carry the net's name. Otherwise one of them has to loop round the part."""
    spec = copy.deepcopy(spec)
    d = Sheet(copy.deepcopy(spec))
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    more = []
    for n in spec["nets"]:
        name, nn = n["name"], [(r, str(p)) for r, p in n["nodes"]]
        if is_ground_net(name) or is_power_net(name) or len({r for r, _p in nn}) < 3:
            continue
        for r in sorted({r for r, _p in nn} - two - set(boxes)):
            if not re.match(r"(U|IC|D)\d", r):
                continue
            side = {q.num: q.out[0] for q in d.pins(r) if q.net == name}
            if set(side.values()) != {1, -1}:
                continue
            before = {q for q in nn if q[0] not in two and q[0][0] in "JP"} | {q for q in nn if q[0] == r and side[q[1]] < 0}
            for q in nn:
                if q[0] in two and any(d.net_of.get((q[0], k.num)) != name and is_ground_net(k.net or "") | is_power_net(k.net or "")
                                       for k in d.pins(q[0])):
                    before.add(q)                                     # a pull or shunt part stays before it
            after = [q for q in nn if q not in before]
            if len(before) > 1 and after:
                n["nodes"] = [list(q) for q in nn if q in before]
                more.append({**n, "name": name + HALF, "nodes": [list(q) for q in after]})
            break
    spec["nets"] += more
    return spec


def name_halves(d, sc):
    """Both halves of a split net get their real name; a half that shows none yet gets it on its longest free level run."""
    split = {n for n, *_ in d.wires + d.labels if n.endswith(HALF)}
    for h in sorted(split):
        real = h[:-1]
        for n in (real, h):
            if any(k == n for k, *_ in d.labels):
                continue
            best = None
            for k, a, b in d.wires:
                if k == n and a[1] == b[1]:
                    x0, x1 = sorted((a[0], b[0]))
                    w = len(real) * CHAR_W
                    for i in range(int((x1 - x0) / G) + 1):
                        at = (round(x0 + i * G, 4), a[1])
                        for side, over in (("right", at[0] + w - x1), ("left", x0 - at[0] + w)):
                            free = sc(d).clear(d.label_box(real, at, side))
                            c = (not free, max(0, over), abs(at[0] - (x0 + x1 + (w if side == "left" else -w)) / 2), side)
                            if best is None or c < best[0]:
                                best = (c, at, side)
            if best:
                d.label(n, best[1], best[2])
    d.wires = [(n.rstrip(HALF), a, b) for n, a, b in d.wires]
    d.labels = [(n.rstrip(HALF), at, sd) for n, at, sd in d.labels]


def cramped(d, r, block):
    """Pin names hidden, or the names of two sides meeting inside the body."""
    d.place(r, (0, 0))
    pins = d.pins(r)
    if len(pins) < 5:
        return False
    if re.search(r"\(pin_names[^)]*(\([^)]*\)\s*)*\(?hide", block[:400]):
        return True
    x0, y0, x1, y1 = d.body(r)
    box = []
    for q in pins:
        w = len(q.name if q.name != "~" else "") * 1.2
        x, y = min(max(q.at[0], x0), x1), min(max(q.at[1], y0), y1)
        if w and q.out[1] == 0:
            box.append((x + 1, y - .7, x + 1 + w, y + .7) if q.out[0] < 0 else (x - 1 - w, y - .7, x - 1, y + .7))
        elif w:
            box.append((x - .7, y + 1, x + .7, y + 1 + w) if q.out[1] < 0 else (x - .7, y - 1 - w, x + .7, y - 1))
    return any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for a, b in itertools.combinations(box, 2))


# ------------------------------------------------------------------------------------------------ the electrical model
PASSIVE2 = {"R", "C", "L", "LED", "D", "FB", "Y", "F", "SW"}
SERIES_KINDS = {"L", "FB", "F", "D", "Y", "SW"}            # rail <-> signal parts that lie in the path


class Model:
    """Net classes, two-pin branches and the nodes of the layered graph. No coordinates."""

    def __init__(self, spec):
        from silkroute.core.authoring.sch.net_roles import rail_role
        self.source = spec
        spec, self.boxes, self.facts = symbols(spec)
        self.whole = spec["nets"]
        spec = halves(spec, self.boxes)
        self.spec = copy.deepcopy(spec)
        self.d = d = Sheet(copy.deepcopy(spec))
        self.nodes_of = {n["name"]: [(r, str(p)) for r, p in n["nodes"]] for n in spec["nets"]}
        for r in d.parts:
            d.place(r, (0, 0))
        self.kind = {r: kind_of(r, d.parts[r].symbol) for r in d.parts}
        self.strip = [r for r in d.parts if r in self.boxes and any(k[0] == r for k in d.net_of)]
        self.two = [r for r in d.parts if r not in self.strip and self._is_two(r)]
        self.dev = [r for r in d.parts if r not in self.two]
        self.conn = [r for r in self.dev if r not in self.strip and
                     (d.parts[r].symbol.startswith("Connector") or r[0] in "JP") and self._one_sided(r)]
        self.p2 = {r: Part2(d, r) for r in self.two}
        types = defaultdict(set)
        for r in self.dev:
            if r not in self.strip:
                for q in d.pins(r):
                    types[q.net].add(q.type)
        self.types = types
        self.cls = {}
        for n, nn in self.nodes_of.items():
            role = rail_role(n)[0]
            if is_ground_net(n):
                c = "G"
            elif "output" in types[n] or role in ("switch", "boot", "feedback", "comp", "gate_hi", "gate_lo"):
                c = "S"
            elif types[n] & {"power_in", "power_out"}:
                c = "P"
            elif len(nn) == 1 and nn[0][0] in self.dev:
                c = "P" if is_power_net(n) and self.facts["pins"].get(".".join(nn[0]), {}).get("role") == "supply_in" else "S"
            elif types[n] == {"input"} and all(r in self.two or r not in self.strip and r not in self.conn for r, _ in nn) and \
                    not any(self.kind[r] in "CL" for r, _ in nn if r in self.two):
                c = "S"                                               # signal inputs are all that reads it: not a supply, whatever its name
            elif is_power_net(n) and ("REF" not in n.upper() or all(r in self.two for r, _ in nn)):
                c = "P"
            else:
                c = "P" if self._feeds(n, nn) else "S"
            self.cls[n] = c
        for n in [n for n, c in self.cls.items() if c == "P" and self._is_signal(n)]:
            self.cls[n] = "S"
        self.neg = {n for n, c in self.cls.items() if c == "P" and
                    re.search(r"^-|-$|VEE|VNEG|^VSS", n.upper())}
        self.flow = directions(self)
        self.plan = {r: self._plan(r) for r in self.strip}
        self.memo = memos(d, self.source)
        self._branches()
        self._nodes()

    def _is_signal(self, n):
        """VIN at an amplifier or a transistor: the name says supply, but it only runs through a part into an input."""
        nn = self.nodes_of[n]
        if not re.match(r"V_?(IN|SIG|I)(?![A-Z0-9])", n.upper()) or any(r in self.dev and r not in self.conn for r, _p in nn):
            return False
        parts = [r for r, _p in nn if r in self.two]
        for r in parts:
            far = self.other(r, n)
            if self.kind[r] not in "RC" or is_ground_net(far) or self.cls[far] != "S":
                return False
            hold = any(self.kind[q] == "R" and is_ground_net(self.other(q, far)) for q, _p in self.nodes_of[far] if q in self.two)
            reads = {q for q, _p in self.nodes_of[far] if q in self.dev and q not in self.conn}
            if self.kind[r] == "R" and hold or not (reads or any(q in self.two and q != r for q, _p in self.nodes_of[far])):
                return False
        amps = {r for r in self.dev if r not in self.strip and self.d.parts[r].symbol.startswith(("Amplifier", "Comparator", "Transistor"))}
        return bool(parts) and bool(amps)

    def _feeds(self, n, nn):
        """VIN_5V, VDD_1V8: a supply by its name, by a capacitor to ground and by every chip pin on it."""
        if not re.match(r"V(DD|CC|IN|OUT|BUS|BAT|SYS)\w*_\w+$", n.upper()):
            return False
        roles = {self.facts["pins"].get(f"{r}.{p}", {}).get("role") for r, p in nn if r not in self.two}
        return bool(roles) and roles <= {"supply_in", "output"} and "supply_in" in roles | {
            "supply_in" for r, _p in nn if r in self.two and self.kind[r] == "C" and is_ground_net(self.other(r, n) or "")}

    # --- parts
    def _is_two(self, r):
        lib = self.d.parts[r].symbol
        if lib.startswith("Connector") or self.kind[r] not in PASSIVE2:
            return False
        q = self.d.pins(r)
        if len(q) != 2 or None in (q[0].net, q[1].net) or q[0].net == q[1].net:       # open or shorted: it lies in no path
            return False
        return q[0].out == (-q[1].out[0], -q[1].out[1])

    def _one_sided(self, r):
        return len({q.out for q in self.d.pins(r)}) == 1

    def other(self, ref, net):
        a, b = self.p2[ref].nets
        return b if a == net else a

    def pin_on(self, ref, net):
        p = self.p2[ref]
        return p.pins[p.nets.index(net)]

    # --- generated symbol sides
    def _plan(self, ref):
        pads = self.boxes[ref]
        fact = {p: self.facts["pins"].get(f"{ref}.{p}", {}) for p in pads}
        net = {p: self.d.net_of.get((ref, p)) for p in pads}
        if not fits(net, {p: f.get("name") for p, f in fact.items()}, {p: f.get("name_source") for p, f in fact.items()}):
            fact = {p: {k: v for k, v in f.items() if k not in ("name", "name_source", "role")} for p, f in fact.items()}
        mine = {n for n in net.values() if n}
        names = {p: re.sub(r"[~{}]", "", f.get("name") or "") for p, f in fact.items()       # a name made up from the role is no name
                 if f.get("name_source") not in ("role", "none", None)}
        pin_role = defaultdict(set)
        for p, f in fact.items():
            pin_role[net[p]].add(f.get("role"))
        role = {n: classify_pin_net(n) for n in mine}
        for n in sorted(mine):                                # what the pins are called beats what the net is called
            r = pin_role[n]
            if self.cls[n] == "P" and "output" in r and role[n] != "out":
                role[n] = "out"
            elif role[n] == "out" and r <= {"supply_in", "control"}:
                role[n] = "supply"
        for n in mine:
            if role[n] in ("other", "supply") and re.search(r"OUT", n.upper()):
                role[n] = "out"
        conv = any(self.kind.get(r) == "L" for n in mine for r, _ in self.nodes_of[n]) or \
            any(role[n] == "out" and self.cls[n] == "P" for n in mine)
        inputs = {n for n in mine if re.match(r"P?A?VIN|VBUS|VSYS|VBAT|BAT", n.upper())}

        def far(n):                                   # nets one two-pin part away
            return {self.other(r, n) for r, _ in self.nodes_of[n] if r in self.two}
        side = {}
        for n in mine:
            if role[n] == "ground" or n in self.neg:
                side[n] = "D"
            elif role[n] == "supply":
                side[n] = "L" if conv else "U"
            elif role[n] == "out":
                side[n] = "R"
        for n in sorted(mine - set(side)):
            side[n] = "R" if any(m not in inputs and self.c(m) == "P" and (
                side.get(m) == "R" or classify_pin_net(m) == "out" or any(
                    side.get(k) == "R" and self.kind[r] == "L" for r, _ in self.nodes_of[m] if r in self.two
                    for k in [self.other(r, m)])) for m in far(n)) or pin_role[n] & {"output", "switch", "bootstrap"} else "L"
        for n in sorted(mine):                                # boost: the switch node is fed from the input rail
            if role[n] == "out" and any(self.kind[r] == "L" and self.other(r, n) in inputs
                                        for r, _ in self.nodes_of[n] if r in self.two):
                side[n] = "L"

        for n in sorted(mine):                                # an indicator hangs on the output side
            if self.cls[n] == "S" and any(self.kind[q] == "LED" for q in self._run(n)):
                side[n] = "R"
        for r in self.two:                            # a part strung between two pins of this IC: both pins on one side
            a, b = self.p2[r].nets
            if a in mine and b in mine and self.cls[a] == self.cls[b] == "S":
                for n, k in ((a, b), (b, a)):
                    if side[n] != side[k] and len(self.nodes_of[n]) == 2 and (role[n] != "out" or "bootstrap" in pin_role[n]):
                        side[n] = side[k]
        self.shared = {}
        size = {r: sum(1 for k, v in self.d.net_of.items() if k[0] == r and self.cls[v] == "S") for r in self.dev}
        for n in sorted(mine):                                # two ICs talk across the gap between them, the bigger one on the left
            if self.cls[n] != "S":
                continue
            peers = [r for r in {r for r, _ in self.nodes_of[n]} | {
                r for q, _ in self.nodes_of[n] if q in self.two for r, _ in self.nodes_of[self.other(q, n) or n]
                if self.cls.get(self.other(q, n)) == "S"} if r in self.dev and r != ref and r not in self.conn]
            if len(peers) != 1:
                continue
            q = peers[0]
            if q in self.strip:
                side[n] = "R" if (-size[ref], ref) < (-size[q], q) else "L"
                self.shared[n] = min(int(p) if p.isdigit() else 99 for (r, p), v in self.d.net_of.items()
                                     if v == n and r == min(ref, q, key=lambda z: (-size[z], z))) \
                    if any(v == n and r == min(ref, q, key=lambda z: (-size[z], z)) for (r, _p), v in self.d.net_of.items()) \
                    else 99
            else:
                o = {o for _p, k, _t, _a, o in self.dev_pins(q)[0] if k == n}
                if (1, 0) in o or (-1, 0) in o:
                    side[n] = "L" if (1, 0) in o else "R"

        for n in sorted(mine):                                # where the signal is known to come in or go out
            if self.cls[n] == "S" and (ref, n) in self.flow:
                side[n] = "L" if self.flow[ref, n] == "in" else "R"

        def hang(n):                                  # -1 pulls up only, 0 plain, 1 hangs to ground
            f = far(n)
            up = any(self.cls.get(m) == "P" for m in f)
            dn = any(self.cls.get(m) == "G" for m in f)
            return 1 if dn else -1 if up and self.cls[n] == "S" else 0

        def rank(n):
            s, r = side[n], role[n]
            if n in self.shared:
                return (2.5, f"{self.shared[n]:03d}")
            if s == "L":
                return (0 if n in inputs else 1 if r == "out" else 2 + hang(n) if r != "supply" else 4, n)
            u = n.upper()
            boot = re.match(r"V?B(OO|S)T|HB|BTST", u)
            sw = re.match(r"SW|LX|PH", u)
            fb = role[n] != "out"
            boot, sw = boot or "bootstrap" in pin_role[n], sw or "switch" in pin_role[n]
            return ((0 if hang(n) < 0 and not boot and not sw else 1 if boot else 2 if sw else
                     3 if self.cls[n] == "P" else 5 if fb else 4), n)
        lead = {"supply_in": 0, "output": 0, "feedback": 2, "control": 2}      # VIN before the EN tied to it, OUT before OUTS
        lay = {s: [(p, net[p]) for n in sorted(sorted(m for m in mine if side[m] == s), key=rank)
                   for p in sorted((q for q in pads if net[q] == n), key=lambda q: (lead.get(fact[q].get("role"), 1) if s in "LR" else 0, _padkey(q)))]
               for s in "LRUD"}
        for p in pads:                                # a named pin without a net is shown, with its cross, below the wired ones
            if net[p] is None and names.get(p) and fact[p].get("role") != "nc":
                out = fact[p].get("role") in ("output", "switch", "feedback", "bootstrap")
                lay["R" if out or len(lay["R"]) < len(lay["L"]) else "L"].append((p, None))
        return SidePlan(ref, self.d.parts[ref].value, pads, lay["L"], lay["R"], lay["U"], lay["D"], names=names)

    def _run(self, n):
        """Refs of the two-pin parts strung on net `n` through private nets."""
        out, todo = [], [(r, n) for r, _ in self.nodes_of[n] if r in self.two]
        while todo:
            r, k = todo.pop()
            if r in out:
                continue
            out.append(r)
            m = self.other(r, k)
            if m and self.cls[m] == "S" and len(self.nodes_of[m]) == 2:
                todo += [(q, m) for q, _ in self.nodes_of[m] if q in self.two and q != r]
        return out

    def dev_pins(self, ref, mirror=None, plan=None):
        """[(num, net, type, (x, y), out)] and the body box, grid units, for one mirror state."""
        if ref in self.strip:
            pins, body = (plan or self.plan[ref]).geometry()
            return [(p, n, "passive", at, o) for p, n, at, o in pins], body
        c = self.__dict__.setdefault("_dp", {})
        if (ref, mirror) not in c:
            self.d.place(ref, (0, 0), 0, mirror)
            c[ref, mirror] = ([(q.num, q.net, q.type, (round(q.at[0] / G, 3), round(q.at[1] / G, 3)), q.out)
                               for q in self.d.pins(ref)], tuple(v / G for v in self.d.body(ref)))
        return c[ref, mirror]

    def walled(self):
        """Nets on a pin that points at another unit of its own part (two gates of one package stand side by side): by name."""
        out = set()
        for r in self.dev:
            if r in self.strip or not self.d.cat.is_multi_unit(self.d.parts[r].symbol):
                continue
            pins, box = self.dev_pins(r)[0], self.d.boxed_units(r)
            for _p, n, _t, (x, _y), o in pins:
                if n and o[1] == 0 and self.c(n) == "S" and any((k[4] == o or k[0] in box) and (k[3][0] - x) * o[0] > 3 for k in pins):
                    out.add(n)
        return out

    def is_q(self, ref):
        return ref not in self.strip and len(self.dev_pins(ref)[0]) in (3, 4) and \
            (self.d.parts[ref].symbol.startswith("Transistor") or bool(re.match(r"Q", ref)))

    def is_amp(self, ref):
        return bool(re.match(r"Amplifier|Comparator", self.d.parts[ref].symbol)) or \
            any(n in self.neg for _p, n, *_ in self.dev_pins(ref)[0])

    # --- branches: maximal chains of two-pin parts through private nets
    def _branches(self):
        def private(n):
            nn = self.nodes_of.get(n, ())
            return self.cls.get(n) == "S" and len(nn) == 2 and all(r in self.two for r, _ in nn) and nn[0][0] != nn[1][0]
        seen, out = set(), []
        for r in self.two:
            if r in seen:
                continue
            refs, nets = [r], list(self.p2[r].nets)
            seen.add(r)
            for end in (0, 1):
                while private(nets[-1]):
                    nx = [q for q, _ in self.nodes_of[nets[-1]] if q != refs[-1]][0]
                    if nx in seen:
                        break
                    seen.add(nx)
                    refs.append(nx)
                    nets.append(self.other(nx, nets[-1]))
                refs.reverse()
                nets.reverse()
            out.append((refs, nets))
        self.branches = out

    def c(self, n):
        return self.cls.get(n, "S")

    # --- nodes
    def _nodes(self):
        d, N = self.d, {}
        level = {"P": 2, "S": 1, "G": 0}

        def lv(n):
            return -1 if n in self.neg else level[self.c(n)]
        S, V, seqs = [], [], []
        lr = defaultdict(list)                          # net -> [(ref, side)] device pins on the left / right side
        ud = defaultdict(list)
        self.mirror = {}
        for r in self.dev:
            self.mirror[r] = None
            if self.is_q(r):
                self.mirror[r] = self._q_mirror(r, lv)
            for _p, n, t, _at, o in self.dev_pins(r, self.mirror[r])[0]:
                if n:
                    (lr if o[1] == 0 else ud)[n].append((r, "R" if o[0] > 0 else "L", t))
        self.lr, self.ud = lr, ud
        conv = {r for r in self.dev if r not in self.conn and any(
            t == "power_out" or (r in self.strip and self.c(n) == "P" and o == (1, 0))
            for _p, n, t, _a, o in self.dev_pins(r)[0])}
        for refs, nets in self.branches:
            a, b = nets[0], nets[-1]
            if lv(a) < lv(b):
                refs, nets, a, b = refs[::-1], nets[::-1], b, a
            kinds = {self.kind[r] for r in refs}
            ca, cb = self.c(a), self.c(b)
            if (ca, cb) == ("S", "S") and len(refs) > 2 and kinds <= {"LED", "R"} and "LED" in kinds:      # a string of lamps stands
                lamp = next(i for i, r in enumerate(refs) if self.kind[r] == "LED")
                up = next((self.p2[refs[lamp]].nets[i] for i, q in enumerate(self.d.pins(refs[lamp])) if q.name == "A"), None)
                if up == nets[lamp + 1]:
                    refs, nets = refs[::-1], nets[::-1]
                seqs.append((refs, nets))
                continue
            if (ca, cb) == ("S", "S") or (ca, cb) == ("P", "P") and kinds != {"C"} and not (b in self.neg) or (ca, cb) == ("P", "S") and kinds & SERIES_KINDS - {"LED"} and lr[b] and not ud[b]:
                S += [(r, nets[i], nets[i + 1]) for i, r in enumerate(refs)]
            else:
                seqs.append((refs, nets))
        S, seqs = bridges(self, S, seqs)
        # rails that run as a drawn lane
        s_end = defaultdict(int)
        for _r, a, b in S:
            s_end[a] += 1
            s_end[b] += 1
        self.lane, self.lane_dev = set(), defaultdict(set)
        for n, c in self.cls.items():
            if c != "P":
                continue
            ic = {r for r, _s, t in lr[n] if t != "input" and r not in self.conn}
            cn = {r for r, _s, t in lr[n] if r in self.conn}
            if len(ic) > 2 and not ic <= conv:
                ic = (ic & conv) or {max(sorted(ic), key=lambda r: sum(1 for q in lr[n] if q[0] == r))}
            shunts = [s for s in seqs if s[1][0] == n and self.c(s[1][-1]) == "G" or n in self.neg and s[1][-1] == n]
            upin = [r for r, _s, _t in ud[n] if r not in self.conn and not self.is_q(r)]
            if (ic or s_end[n]) and len(ic) + s_end[n] + bool(shunts) + len(cn) >= 2 or (cn and shunts and not upin):
                self.lane.add(n)
                self.lane_dev[n] = ic | cn
        # vertical chains on the top / bottom pins of a transistor or a three-pin passive
        self.stack = defaultdict(dict)                 # ref -> {pin: (refs, nets)} from the pin outwards
        taken = set()
        prefer = {"L": 0, "R": 1, "LED": 1, "FB": 2, "D": 3, "C": 4}
        for r in self.dev:
            pot = self.kind[r] in "RV" and not self.is_q(r) and r not in self.conn and r not in self.strip
            if not (self.is_q(r) or pot):
                continue
            for p, n, _t, _at, o in self.dev_pins(r, self.mirror[r])[0]:
                if o[1] == 0 or self.c(n) != "S" or n is None:
                    continue
                want = ("P",) if o[1] < 0 else ("G",)
                best = []
                for i, (refs, nets) in enumerate(seqs):
                    if i in taken or n not in (nets[0], nets[-1]):
                        continue
                    far = nets[-1] if nets[0] == n else nets[0]
                    if self.c(far) in want or (o[1] > 0 and far in self.neg):
                        best.append((min(prefer.get(self.kind[q], 5) for q in refs), refs[0], i))
                if best:
                    i = min(best)[2]
                    taken.add(i)
                    refs, nets = seqs[i]
                    self.stack[r][p] = (refs, nets) if nets[0] == n else (refs[::-1], nets[::-1])
                elif pot and len(self.nodes_of[n]) == 2:
                    for i, (q, a, b) in enumerate(S):
                        if n in (a, b):
                            self.stack[r][p] = ([q], [n, b if a == n else a])
                            S.pop(i)
                            break
        seqs = [s for i, s in enumerate(seqs) if i not in taken]
        # ladders and dividers: resistors that share an undriven tap become one string
        driven = {n for n in self.cls if self.types[n] & {"output", "open_collector", "power_out"}} | \
                 {n for r in self.dev if self.is_q(r) for _p, n, _t, _a, o in self.dev_pins(r)[0] if o[1]}
        res = lambda refs: all(self.kind[q] == "R" for q in refs)
        merged = []
        ups = [s for s in seqs if self.c(s[1][0]) == "P" and self.c(s[1][-1]) == "S" and res(s[0])]
        for u in ups:
            path = self._ladder(u, seqs, S, driven, res)
            if path:
                for s in path:
                    if s in seqs:
                        seqs.remove(s)
                    else:
                        S = [t for t in S if t[0] != s[0][0]]
                merged.append((sum((p[0] for p in path), []), path[0][1] + sum((p[1][1:] for p in path[1:]), [])))
        seqs = merged + seqs
        # bypass parts go to the lane of their rail, else over the supply pin they serve, else into the rail bank
        self.bank, self.topbank, self.beside, self.pincap = [], defaultdict(list), {}, {}
        keep = []
        rr = defaultdict(int)
        total = defaultdict(int)
        for refs, nets in seqs:
            total[nets[0]] += len(refs) == 1 and self.kind[refs[0]] == "C" and self.c(nets[-1]) == "G"
        for refs, nets in seqs:
            a, b = nets[0], nets[-1]
            if self.c(a) == "S" or self.c(b) == "S" or len(set(map(self.c, nets))) > 2 or a in self.lane or b in self.lane:
                keep.append((refs, nets))
            elif len(refs) == 1 and self.kind[refs[0]] == "C":
                own = [r for r, _s, _t in ud[a] if r not in self.conn and not self.is_amp(r) and not self.is_q(r)]
                own = [r for i, r in enumerate(own) if r not in own[:i]]
                who = serves(d, self.source, refs[0], a)
                if who in self.conn and self.c(b) == "G":            # it belongs to the connector and stands beside it
                    self.beside["+".join(refs)] = who
                    keep.append((refs, nets))
                    continue
                rail = a if self.c(b) == "G" else b if self.c(a) == "G" else None
                amps = [r for r, _s, _t in ud[rail] if self.is_amp(r) and (r, rail) not in self.pincap]
                if amps and not (own and self.c(b) == "G"):         # one capacitor lies at each supply pin of an amplifier
                    self.pincap[who if who in amps else amps[0], rail] = refs[0]
                elif own and self.c(b) == "G":
                    self.topbank[who if who in own else own[min(rr[a] * len(own) // total[a], len(own) - 1)], a].append(refs[0])
                    rr[a] += who not in own
                else:
                    self.bank.append((refs[0], a, b))
            else:
                keep.append((refs, nets))
        for r in self.dev:
            N[r] = Node(r, "D", ref=r)
        for refs, nets in keep:
            N["+".join(refs)] = Node("+".join(refs), "V", refs=refs, nets=nets)
        for r, a, b in S:
            N[r] = Node(r, "S", ref=r, nets=(a, b))
        self.nodes = N
        self.S = S
        self.conv = conv
        self._spread()
        self._flow(seqs)
        self._alike()
        self.pairs = amp_pairs(self)
        self.buses = families(self)
        self.busof = {n: b for b, ns in self.buses.items() for n in ns}
        for b, ns in self.buses.items():
            self.cls[b] = "S"
            self.nodes_of[b] = [q for n in ns for q in self.nodes_of[n]]
            for t in (self.drv, self.use):
                t[b] = set().union(*(t[n] for n in ns))

    def _alike(self):
        """Nodes that play the same part in a repeated block (colour refinement on the netlist, pin numbers respected)."""
        two = set(self.two)
        col = {r: self.kind[r] if r in two else self.d.parts[r].symbol for r in self.d.parts}
        col |= {n: n if c in "PG" else "S" for n, c in self.cls.items()}
        for _ in range(4):
            new = {}
            for n, nn in self.nodes_of.items():
                new[n] = hash((col[n], tuple(sorted(str((col[r], "" if r in two and self.kind[r] not in ("D", "LED") else p)) for r, p in nn))))
            for r in self.d.parts:
                new[r] = hash((col[r], tuple(sorted(str(("" if r in two else p, col[n])) for (q, p), n in self.d.net_of.items() if q == r))))
            col = {k: v if col[k] != k else k for k, v in new.items()} | {n: n for n, c in self.cls.items() if c in "PG"}
        by = defaultdict(list)
        for n, v in self.nodes.items():
            refs = v.refs if v.kind == "V" else [v.ref] if v.kind in "SD" else []
            if refs:
                by[v.kind, tuple(sorted(str(col[r]) for r in refs))].append(n)
        self.twins = [v for v in by.values() if 2 <= len(v) <= 4]
        sec = groups(self.source)
        self.section = {n: sec.get(v.refs[0] if v.kind == "V" else v.ref) for n, v in self.nodes.items() if v.kind != "T"}
        self.sections = defaultdict(list)
        for r, g in sec.items():
            if g:
                self.sections[g].append(r)

    def _spread(self):
        """Generated symbols: leave room between two pin rows for the part that stands or lies between them."""
        ladders = [v.nets for v in self.nodes.values() if v.kind == "V" and len(v.nets) > 2]
        near = defaultdict(set)
        for _r, a, b in self.S:
            near[a].add(b)
            near[b].add(a)
        for pl in self.plan.values():
            for s in "LR":
                k = pl.side[s]
                for i in range(1, len(k)):
                    a, b = k[i - 1][1], k[i][1]
                    if a == b or a is None or b is None:
                        continue
                    if any(b in v[1:] and (v[v.index(b) - 1] == a or v[v.index(b) - 1] in near[a]) for v in ladders):
                        pl.gaps[s, i] = 4
                    elif b in near[a]:
                        pl.gaps[s, i] = 4 if any(self.kind[r] == "Y" and {a, b} == {p, q} for r, p, q in self.S) else 2

    def _q_mirror(self, r, lv):
        """Upside-down when the pin drawn at the bottom sits at the higher potential."""
        def lev(n):
            if self.c(n) != "S":
                return lv(n)
            vals = []
            for refs, nets in self.branches:
                if n in (nets[0], nets[-1]):
                    vals.append(lv(nets[-1] if nets[0] == n else nets[0]))
            vals = [v for v in vals if v != 1]
            return sum(vals) / len(vals) if vals else 1
        up = [n for _p, n, _t, _a, o in self.dev_pins(r)[0] if o == (0, -1)]
        dn = [n for _p, n, _t, _a, o in self.dev_pins(r)[0] if o == (0, 1)]
        if up and dn and up[0] and dn[0]:
            a, b = lev(up[0]), lev(dn[0])
            if a < b:
                return "x"
            if a == b and re.search(r"PMOS|PNP|_P", self.d.parts[r].symbol):
                return "x"
        return None

    def _ladder(self, u, seqs, S, driven, res):
        """Shortest resistor path rail -> tap -> ... -> ground that starts with branch `u`."""
        todo = [[u]]
        while todo:
            path = todo.pop(0)
            n = path[-1][1][-1]
            if n in driven or len(path) > 6:
                continue
            down = [s for s in seqs if s[1][0] == n and (self.c(s[1][-1]) == "G" or s[1][-1] in self.neg)]
            down.sort(key=lambda s: (not res(s[0]), s[0]))
            if down and res(down[0][0]):
                return [*path, down[0]]
            for r, a, b in S:
                if self.kind[r] == "R" and n in (a, b) and all(r not in p[0] for p in path):
                    m = b if a == n else a
                    if m not in driven and self.c(m) == "S":
                        todo.append([*path, ([r], [n, m])])
        return None

    # --- signal flow
    def _flow(self, seqs):
        """Which nets a device drives / reads, connector sides, the left net of every series part, feedback parts."""
        drv, use = defaultdict(set), defaultdict(set)
        for r in self.dev:
            if r in self.conn:
                continue
            q = self.is_q(r)
            for _p, n, t, _a, o in self.dev_pins(r, self.mirror[r])[0]:
                if not n or self.c(n) == "G" or self.c(n) == "P" and n not in self.lane:
                    continue
                if o[1] == 0:
                    (drv if o[0] > 0 else use)[n].add(r)
                elif q:
                    drv[n].add(r)
        for r in self.conn:
            score = 0
            for _p, n, _t, _a, _o in self.dev_pins(r)[0]:
                if not n or self.c(n) == "G":
                    continue
                w = 1 if self.c(n) == "S" else 1.5
                others = [x for x, *_ in self.lr[n] + self.ud[n] if x != r]
                if drv[n]:
                    score -= w
                elif use[n]:
                    score += w
                elif self.c(n) == "P":
                    score += .5 if others or n in self.lane else 0
                else:                                  # through a series part: look one net further
                    for s, a, b in self.S:
                        if n in (a, b):
                            m = b if a == n else a
                            score += w if use[m] else -w if drv[m] else 0
            if sum(1 for n in {n for _p, n, *_ in self.dev_pins(r)[0]} if any(n in s[1] for s in seqs if s[0][0] in self.bridge)) > 2:
                score += 2                                             # the header that feeds and reads a bridge stands before it
            lone = all(self.c(n) == "G" or self.c(n) == "P" and n not in self.lane
                       for _p, n, *_ in self.dev_pins(r)[0] if n)
            self.mirror[r] = "y" if score > 0 or lone else None
            for _p, n, _t, _a, _o in self.dev_pins(r)[0]:
                if n and self.c(n) != "G" and (self.c(n) == "S" or n in self.lane):
                    (drv if score > 0 else use)[n].add(r)
        self.drv, self.use = drv, use
        parts = [(r, a, b) for r, a, b in self.S]
        adj = defaultdict(list)
        for r, a, b in parts:
            adj[a].append((r, b))
            adj[b].append((r, a))

        def reach(n, ban):
            seen, todo = {n}, [n]
            while todo:
                x = todo.pop()
                for r, m in adj[x]:
                    if r not in ban and m not in seen and not drv[m]:
                        seen.add(m)
                        todo.append(m)
            return seen
        self.fb = {}
        for r, a, b in parts:
            for x, y in ((a, b), (b, a)):              # x driven by a device that reads y
                for dev in sorted(drv[x]):
                    if not drv[y] and any(dev in use[m] for m in reach(y, {r})):
                        self.fb[r] = (y, x, dev)
        for _ in range(4):                             # the rest of a series chain in the same loop
            for r, a, b in parts:
                if r in self.fb:
                    continue
                for x, y in ((a, b), (b, a)):
                    o = [q for q, _ in adj[x] if q != r]
                    if o and not use[x] and not drv[x] and len(self.nodes_of.get(x, ())) == 2 and all(q in self.fb for q in o):
                        self.fb[r] = (y, x, self.fb[o[0]][2])

        def bfs(src):
            dist, todo = {n: 0 for n in src}, list(src)
            while todo:
                x = todo.pop(0)
                for r, m in adj[x]:
                    if r not in self.fb and m not in dist:
                        dist[m] = dist[x] + 1
                        todo.append(m)
            return dist
        fs = bfs(sorted(n for n in drv if drv[n]))
        ts = bfs(sorted(n for n in use if use[n]))
        self.pot = {n: min(fs.get(n, 9), 9) - min(ts.get(n, 9), 9) for n in self.cls}
        self.left = {}
        for r, a, b in parts:
            if r in self.fb:
                self.left[r] = self.fb[r][0]
                continue
            pa, pb = self.pot[a], self.pot[b]
            if pa == pb:
                pa, pb = self._pin_row(a), self._pin_row(b)
            self.left[r] = a if pa <= pb else b

    def _pin_row(self, n):
        ys = [at[1] for r in self.dev for _p, m, _t, at, _o in self.dev_pins(r, self.mirror[r])[0] if m == n]
        return min(ys) if ys else 0


# ------------------------------------------------------------------------------------------------ builders
def _stub_text(n):
    return math.ceil(tw(n))


class Builder:
    """Turns a node plus its options into elements with ports, extents and a draw closure."""

    def __init__(self, m: Model, cut=()):
        self.m, self.cache = m, {}
        self.cut = set(cut)                        # nets degraded to labels
        self._labels()

    def _labels(self):
        """Sheet-output and pulled-up nets carry their name at the open end of the lane."""
        m = self.m
        for n, c in m.cls.items():
            nn = m.nodes_of[n]
            if c != "S" or len(nn) < 2 or n in self.cut:
                continue
            devs = {r for r, _ in nn if r in m.dev}
            others = {r for r, _ in nn if r in m.two}
            out = "output" in m.types[n] and len(devs) == 1
            od = len(devs) == 1 and others and m.lr[n] and m.types[n] != {"passive"} and all(
                m.c(m.other(r, n)) == "P" and m.kind[r] == "R" for r in others)
            if od and not out and self._strap(n):
                continue
            if out and any(n in (a, b) and r not in m.fb for r, a, b in m.S):
                continue
            tied = bool(m.types[n]) and m.types[n] <= {"output", "open_collector", "open_emitter"}     # wired outputs that nothing reads
            fed = m.types[n] == {"input"} and not others                                             # inputs that nothing drives
            if (out or od or (tied or fed) and not devs & set(m.strip)) and not any(r in m.conn for r in devs):
                side = "R" if any(s == "R" for _r, s, _t in m.lr[n]) and not fed else "L"
                m.nodes["~" + n] = Node("~" + n, "T", net=n, side=side)
        for n in m.lane:
            if not any(v.kind == "V" and n == v.nets[0] and not self.pullup(v) for v in m.nodes.values()):
                m.nodes["^" + n] = Node("^" + n, "T", net=n, side=None)

    def _strap(self, n):
        """An input of one chip that a resistor holds at a rail, and whose pin already shows the name: nothing leaves the sheet."""
        m = self.m
        pins = [(r, p) for r, p in m.nodes_of[n] if r in m.dev]
        plain = lambda s: re.sub(r"[^A-Z0-9]", "", str(s).upper())
        fact = [m.facts["pins"].get(f"{r}.{p}", {}) for r, p in pins]
        return all(f.get("role") in ("control", "input") and plain(f.get("name")) == plain(n) for f in fact)

    # --- helpers
    def end(self, n):
        """How a part end on net `n` is finished: port / glyph / ground / label / none."""
        m = self.m
        if n is None:
            return "none"
        c = m.c(n)
        if c == "G":
            return "ground"
        if c == "P" and n not in m.lane:
            return "glyph"
        if n in self.cut or len(m.nodes_of[n]) == 1:
            return "label"
        return "port"

    @staticmethod
    def mm(x, y):
        return (round(x * G, 4), round(y * G, 4))

    def build(self, node, opt):
        k = (node.name, tuple(sorted(opt.items(), key=lambda t: t[0])))
        if k not in self.cache:
            b = getattr(self, "_" + node.kind)(node, opt)
            for e in b.el:
                e.node = node.name
            self.cache[k] = b
        return self.cache[k]

    # --- terminal label / rail name
    def _T(self, node, opt):
        b, n, m = Built(), node.net, self.m
        mm = self.mm
        if node.side is None:
            w = max(1, tw(n) / 2)
            up, turn = (0, 180) if n in m.neg else (RAIL_H, 0)
            b.el.append(Elem(up, RAIL_H - up, w, w, [(n, "LR", 0, 0)], lambda d, X, Y: d.power(n, mm(X, Y), turn), row=True))
            return b
        w = _stub_text(n)
        s = "right" if node.side == "R" else "left"
        sg = 1 if node.side == "R" else -1

        length = w

        def draw(d, X, Y):
            d.wire(n, mm(X, Y), mm(X + sg * length, Y))
            d.label(n, mm(X, Y), s)
        if m.types[n] == {"input"}:                              # room for the port that feeds it
            w += 2
        b.el.append(Elem(1.7, 0, w if sg < 0 else 0, w if sg > 0 else 0,
                         [(n, "L" if sg > 0 else "R", 0, 0)], draw, row=True))
        return b

    # --- one vertical part
    def _vpart(self, ref, top_net, top_glyph=None, bot_glyph=None, memo=""):
        p = self.m.p2[ref]
        rot, (cx, cy), half, bx = p.pose(p.pins[p.nets.index(top_net)], True)
        nets = p.nets if p.nets[0] == top_net else p.nets[::-1]
        txt = max(tw(ref), tw(p.value))
        mm = self.mm
        drop = 1 if bot_glyph and bx[3] > half - .8 else 0      # keep the glyph off a body that reaches its pin end

        def draw(d, X, Y):
            d.place(ref, mm(X - cx, Y - cy), rot)
            x = (X + bx[2] + .9) * G
            if drop:
                d.wire(nets[1], mm(X, Y + half), mm(X, Y + half + drop))
            d.text[ref] = ((x, Y * G - 1.05, "left"), (x, Y * G + 1.05, "left"))
            if memo:
                d.note(memo, (x, math.ceil(Y + (2.4 + 1.05 * len(memo.split("\n"))) / G) * G))
            if top_glyph and self.m.c(nets[0]) == "G":          # over a negative supply: the ground stands beside the lead
                d.wire(nets[0], mm(X, Y - half), mm(X - 2, Y - half))
                d.power(nets[0], mm(X - 2, Y - half), 0)
            elif top_glyph:
                d.power(nets[0], mm(X, Y - half), 0)
            if bot_glyph:
                d.power(nets[1], mm(X, Y + half + drop), 0 if self.m.c(nets[1]) == "G" else 180)
        up = half + (0 if not top_glyph else RAIL_H if self.m.c(nets[0]) == "P" else .3)
        dn = half + drop + (0 if not bot_glyph else GND_H if self.m.c(nets[1]) == "G" else RAIL_H)
        xl = max(-bx[0], 0 if not top_glyph else tw(nets[0]) / 2 if self.m.c(nets[0]) == "P" else 3)
        if memo:
            txt = max([txt, *map(tw, memo.split("\n"))])
            dn = max(dn, (2.9 + 2.1 * len(memo.split("\n"))) / G + 1)
        el = Elem(up, dn, xl, bx[2] + .9 + txt, [], draw)
        if bot_glyph and self.m.c(nets[1]) == "G":
            el.gnd = [(0, half + drop)]
        if top_glyph and self.m.c(nets[0]) == "P":
            el.sup = [(nets[0], 0, -half)]
        return el, half

    def _foot(self, n, side="LR", glyph=False, dx=0.0):
        w = max(1, tw(n) / 2) if glyph else 0
        mm = self.mm
        el = Elem(RAIL_H if glyph else 0, 0, w - dx, w + dx, [(n, side, dx, 0)],
                  (lambda d, X, Y: d.power(n, mm(X + dx, Y))) if glyph else None, row=True, net=n)
        el.sup = [(n, dx, 0)] if glyph else []
        return el

    def _chain(self, refs, nets, glyph_top=False, exposed=None, byname=False, name=None, tap="LR"):
        """Elements and links of a vertical string, top to bottom."""
        b = Built()
        prev = None                                # (elem index, dy of its lower end)
        k = len(refs)
        for i in range(k + 1):
            n, e = nets[i], self.end(nets[i]) if i or not byname else "glyph"
            foot = e in ("port", "label") and (0 < i < k and len(self.m.nodes_of[n]) > 2 or i in (0, k))
            if exposed is not None and i in exposed:
                foot = exposed[i]
            if foot:
                f = self._foot_label(n, (), 2 * (i > 0)) if e == "label" else self._foot_label(n, [(n, "LR", 0, 0)], 2 * (i > 0)) \
                    if n == name else self._foot(n, tap if 0 < i < k else "LR", glyph_top and i == 0 and not self.inner_rail(n))
                b.el.append(f)
                if prev:
                    b.links.append((prev[0], len(b.el) - 1, 0, prev[1], 0, n, prev[1]))
                prev = (len(b.el) - 1, 0.0)
            if i == k:
                break
            tg = i == 0 and not foot and e in ("glyph", "ground")
            nb = nets[i + 1]
            bg = i + 1 == k and self.end(nb) in ("ground", "glyph")
            el, half = self._vpart(refs[i], n, tg, bg, self.m.memo.get(refs[i], "") if k == 1 and bg else "")
            b.el.append(el)
            if prev:
                b.links.append((prev[0], len(b.el) - 1, 0, prev[1], -half, n, prev[1] + half))
            prev = (len(b.el) - 1, half)
        return b

    def inner_rail(self, n):
        """A supply one device makes for itself (one bypass network, used nowhere else): a plain label names it."""
        m = self.m
        return not re.search(r"IN|OUT|BUS|BAT|SYS|^[+-]", n.upper()) and len(m.lane_dev[n]) == 1 and \
            not any(m.facts["pins"].get(f"{r}.{p}", {}).get("role") == "output" for r, p in m.nodes_of[n]) and \
            all(r in m.two or r in m.lane_dev[n] for r, _ in m.nodes_of[n]) and \
            not any(v.kind == "V" and self.pullup(v) and v.nets[0] == n for v in m.nodes.values())

    def _foot_label(self, n, ports=(), gap=0):
        w, mm = _stub_text(n), self.mm

        def draw(d, X, Y):
            d.wire(n, mm(X, Y), mm(X - w - gap, Y))
            d.label(n, mm(X - gap, Y), "left")
        return Elem(1.7 if not gap else 0, 0, w + gap, 0, list(ports), draw, row=True, net=n)

    def pullup(self, node):
        """A part from a drawn rail to a signal: it may take the rail by name instead of by wire."""
        return node.kind == "V" and node.nets[0] in self.m.lane and self.m.c(node.nets[-1]) != "G" and \
            node.nets[-1] not in self.m.neg

    def _V(self, node, opt):
        if self.pullup(node) and not opt.get("wired"):
            return self._chain(node.refs, node.nets, byname=True, name=opt.get("name"))
        return self._chain(node.refs, node.nets, opt.get("glyph", False), name=opt.get("name"), tap=opt.get("tap") or "LR")

    # --- a part lying in the signal path (or standing between two lanes)
    def _S(self, node, opt):
        ref, left = node.ref, opt["left"]
        p, m, mm = self.m.p2[ref], self.m, self.mm
        right = p.nets[1] if p.nets[0] == left else p.nets[0]
        pose = opt.get("pose", "S")
        if pose != "S":
            nets = [left, right] if pose == "Vd" else [right, left]
            return self._chain([ref], nets, name=opt.get("name"))
        rot, (cx, cy), half, bx = p.pose(p.pins[p.nets.index(left)], False)
        half_t = max(tw(ref), tw(p.value)) / 2
        cap = opt.get("cap", "A")
        up, dn = -bx[1], bx[3]
        if cap == "A":
            up += 3.2
        elif cap == "B":
            dn += 3.2
        else:
            up, dn = up + 1.75, dn + 1.75
        b = Built()
        ports, xl, xr, dec, tap = [], half, half, [], {}
        for n, sg in ((left, -1), (right, 1)):
            e = self.end(n) if n != opt.get("name") else "label"
            if e == "port":
                ports.append((m.busof.get(n, n), "L" if sg < 0 else "R", sg * half, 0))
                if n in m.busof:
                    tap[self.m.busof[n], 0] = n
            elif e == "label":
                w = _stub_text(n)
                dec.append(("label", n, sg, w))
                xl, xr = (max(xl, half + w), xr) if sg < 0 else (xl, max(xr, half + w))
            elif e == "glyph":
                dec.append(("glyph", n, sg, 0))
                w = half + tw(n) / 2
                xl, xr = (max(xl, w), xr) if sg < 0 else (xl, max(xr, w))
                up = max(up, RAIL_H)
            elif e == "ground":
                dec.append(("ground", n, sg, 0))
                dn = max(dn, GND_H)

        def draw(d, X, Y):
            d.place(ref, mm(X - cx, Y - cy), rot)
            x, y0, y1 = X * G, (Y + bx[1]) * G, (Y + bx[3]) * G
            a, v = {"A": (y0 - 3.05, y0 - 1.2), "B": (y1 + 1.2, y1 + 3.05), "S": (y0 - 1.3, y1 + 1.3)}[cap]
            d.text[ref] = ((x, a, ""), (x, v, ""))
            for kd, n, sg, w in dec:
                q = mm(X + sg * half, Y)
                if kd == "label":
                    d.wire(n, q, mm(X + sg * (half + w), Y))
                    d.label(n, q, "right" if sg > 0 else "left")
                else:
                    d.power(n, q, 0)
        el = Elem(up, dn, max(xl, half_t), max(xr, half_t), ports, draw)
        el.tap = tap
        el.gnd = [(sg * half, 0) for kd, _n, sg, _w in dec if kd == "ground"]
        el.sup = [(n, sg * half, 0) for kd, n, sg, _w in dec if kd == "glyph"]
        b.el.append(el)
        return b

    # --- multi-pin part
    def _D(self, node, opt):
        m, ref, mm = self.m, node.ref, self.mm
        mir = opt.get("mir")
        pins, (x0, y0, x1, y1) = m.dev_pins(ref, mir, opt.get("plan"))
        b, dec, ports, tap = Built(), [], [], {}
        up, dn, xl, xr = -y0, y1, -x0, x1
        for _p, n, _t, (x, y), o in pins:
            up, dn, xl, xr = max(up, -y), max(dn, y), max(xl, -x), max(xr, x)
        is_c = ref in m.conn

        def end(n):
            e = self.end(n)
            if n in opt.get("lab", ()):
                return "label"
            if e == "port" and m.c(n) == "P" and ref not in m.lane_dev[n]:
                return "glyph"
            return e
        # left / right pins
        for sg in (-1, 1):
            rows = sorted((y, x, n) for _p, n, _t, (x, y), o in pins if o == (sg, 0))
            groups = []
            for y, x, n in rows:
                if groups and n and groups[-1][0] == n and groups[-1][2] == x and y - groups[-1][1][-1] <= 4:
                    groups[-1][1].append(y)
                else:
                    groups.append((n, [y], x))
            for i, (n, ys, x) in enumerate(groups):
                e = end(n)
                room_up = ys[0] - groups[i - 1][1][-1] if i else 99
                room_dn = groups[i + 1][1][0] - ys[-1] if i + 1 < len(groups) else 99
                free_dn = room_dn >= 4 or all(g[0] is None for g in groups[i + 1:i + 2]) and i + 1 < len(groups)
                ext = 0
                if e == "none":
                    continue
                s = 2 if len(ys) > 1 or e in ("glyph", "ground") else 0
                if len(ys) > 1:
                    dec.append(("w", n, (x + sg * s, ys[0]), (x + sg * s, ys[-1])))
                    dec += [("w", n, (x, y), (x + sg * s, y)) for y in ys]
                if e == "port":
                    yp = ys[0] if n not in opt.get("low", ()) else ys[-1]
                    ports.append((m.busof.get(n, n), "L" if sg < 0 else "R", x + sg * s, yp))
                    if n in m.busof:
                        tap[self.m.busof[n], yp] = n
                    ext = s
                elif e == "label":
                    w = _stub_text(n)
                    dec += [("w", n, (x + sg * s, ys[0]), (x + sg * (s + w), ys[0])),
                            ("label", n, (x + sg * s, ys[0]), "right" if sg > 0 else "left")]
                    ext = s + w + (2 if m.types[n] == {"input"} else 0)          # room for the port that feeds it
                elif e == "glyph":
                    if room_up >= 4.5 and not (i and room_up < 5):
                        dec += [("w", n, (x, ys[0]), (x + sg * s, ys[0])), ("p", n, (x + sg * s, ys[0]), 0)]
                        up = max(up, RAIL_H - ys[0])
                        ext = s + max(1, tw(n) / 2)
                    else:
                        dec += [("w", n, (x, ys[0]), (x + sg, ys[0])), ("p", n, (x + sg, ys[0]), 90 if sg < 0 else 270)]
                        ext = 1 + 2.4 + tw(n)
                elif e == "ground":
                    if free_dn:
                        dec += [("w", n, (x, ys[-1]), (x + sg * s, ys[-1])), ("p", n, (x + sg * s, ys[-1]), 0)]
                        dn = max(dn, ys[-1] + GND_H)
                        ext = s + 1
                    else:
                        dec += [("w", n, (x, ys[-1]), (x + sg, ys[-1])), ("p", n, (x + sg, ys[-1]), 270 if sg < 0 else 90)]
                        ext = 3
                if sg < 0:
                    xl = max(xl, -x + ext)
                else:
                    xr = max(xr, x + ext)
        # caption
        two_side = {o for _p, n, _t, _a, o in pins if n or o[1] == 0 or len(pins) == 2}
        tops = sorted(x for _p, n, _t, (x, _y), o in pins if o == (0, -1) and n)
        val = m.d.parts[ref].value
        w = max(tw(ref) + (1 if m.d.cat.is_multi_unit(m.d.parts[ref].symbol) else 0), tw(val))
        if ref not in m.strip and len(pins) <= 4 and (0, -1) in two_side and (0, 1) in two_side:     # transistor, pot
            if (1, 0) in two_side and (-1, 0) not in two_side:
                cap = (x0 - .8, (y0 + y1) / 2 - .85, "right")
                xl = max(xl, -x0 + .8 + w)
            else:
                cap = (x1 + .8, (y0 + y1) / 2 - .85, "left")
                xr = max(xr, x1 + .8 + w)
            cap2 = (cap[0], cap[1] + 1.7, cap[2])
            if (1, 0) in two_side and (-1, 0) in two_side:
                cap, cap2 = (x1 + .5, y0 - 1.3, "left"), (x1 + .5, y0 + .3, "left")
        else:
            if is_c:
                right = any(o == (1, 0) for *_x, o in pins)
                cx, just = (x1, "right") if right else (x0, "left")
            elif any(q[0] == ref for q in m.pincap) and tops:         # a capacitor lies on the right of the pin
                cx, just = tops[0] - 1.6, "right"
            elif not tops or x0 + w < tops[0] - 2.9 and x0 + w < x1:
                cx, just = x0, "left"
            elif any(q[0] == ref for q in m.topbank) and opt.get("bank") != "L":      # the caps stand on the right of the pin
                cx, just = tops[0] - 2, "right"
            else:
                cx, just = tops[-1] + 1.5, "left"
                if any(m.c(n) == "P" for _p, n, _t, _a, o in pins if o == (0, -1) and n):
                    cx = tops[-1] + 1.6
            cap, cap2 = (cx, y0 - 2.4, just), (cx, y0 - .95, just)
            if just == "right" and any(q[0] == ref for q in m.pincap):
                cap, cap2 = (cx, y0 - 2.2, just), (cx, y0 - .75, just)
                w += 1                                               # daylight to a wire that runs up past the name
            up = max(up, -y0 + 3.2)
            if ref not in m.strip and len(pins) < 5 or w <= x1 - x0:                    # a name longer than the chip gets no column of its own (see `captions`)
                xl, xr = (max(xl, -cx + w), xr) if just == "right" else (xl, max(xr, cx + w))
        plain_up = max([-y0 + (0 if len(pins) <= 4 else 3.2), *[-a[1] for *_x, a, o in pins]])
        # top / bottom pins
        above, below = [], []                          # chains, listed outwards: (dx, [elements], [links])
        for sg in (-1, 1):
            grp = defaultdict(list)
            for p, n, _t, (x, y), o in pins:
                if o == (0, sg) and n:
                    grp[n].append((x, y, p))
            sig = [n for n in grp if m.c(n) == "S"]
            for n, ps in sorted(grp.items(), key=lambda t: min(t[1])):
                ps.sort()
                c, (x, y, p) = m.c(n), ps[0]
                e = end(n)
                if c in "GP":
                    if sg < 0 and (ref, n) in m.topbank and c == "P":
                        above.append((ps, [(q[0], q[1], 0) for q in ps], n, "bank"))
                        continue
                    if len(ps) > 1 and max(b_[0] - a_[0] for a_, b_ in zip(ps, ps[1:])) <= 4 or len(ps) > 2:
                        yb = y + sg
                        dec.append(("w", n, (ps[0][0], yb), (ps[-1][0], yb)))
                        dec += [("w", n, (q[0], q[1]), (q[0], yb)) for q in ps]
                        mid = ps[len(ps) // 2][0] if len(ps) % 2 else round((ps[0][0] + ps[-1][0]) / 2)
                        at = [(mid, yb)]
                    else:
                        at = [(q[0], q[1]) for q in ps]
                    if (ref, n) in m.pincap:
                        lie = self._pincap(m.pincap[ref, n], n, sg)
                        q = (at[0][0], at[0][1] + 2 * sg)
                        dec += [("w", n, at[0], q), ("lie", n, q, lie)]
                        at = [q, *at[1:]]
                        up, dn = max(up, lie.up - q[1]), max(dn, q[1] + lie.dn)
                        xr = max(xr, q[0] + lie.xr)
                    for q in at:
                        rot = 0 if (c == "G") == (sg > 0) else 180
                        dec.append(("p", n, q, rot))
                        ext = abs(q[1]) + (GND_H if c == "G" else RAIL_H)
                        if sg < 0:
                            up = max(up, ext)
                        else:
                            dn = max(dn, ext)
                        half = 1 if c == "G" else max(1, tw(n) / 2)
                        xl, xr = max(xl, half - q[0]), max(xr, half + q[0])
                    continue
                if len(ps) > 1:
                    dec.append(("w", n, (ps[0][0], y), (ps[-1][0], y)))
                st = m.stack.get(ref, {}).get(p)
                if e == "label" and not st:
                    k = _stub_text(n)
                    dec.append(("label", n, (x, y), "up" if sg < 0 else "down"))
                    if sg < 0:
                        up = max(up, -y + k)
                    else:
                        dn = max(dn, y + k)
                    continue
                if st:
                    refs, nets = st
                    exp = {0: len(m.nodes_of[n]) > 2 and e != "none"}
                    ch = self._chain(refs[::-1], nets[::-1], exposed={len(refs): exp[0]}) if sg < 0 else \
                        self._chain(refs, nets, exposed=exp)
                    (above if sg < 0 else below).append((ch, [(x, y, 0)], n, "stack"))
                else:
                    side = "LR" if len(sig) == 1 or len(pins) <= 4 else "L" if n == min(sig, key=lambda k: min(grp[k])) else "R"
                    if sg < 0 and len(grp) > 1 and len(sig) == 1:
                        ox = [q[0] for k, v in grp.items() if k != n for q in v]
                        side = "L" if x < min(ox) else "R" if x > max(ox) else "LR"
                    f = Built()
                    f.el.append(self._foot(n, side, dx=0))
                    (above if sg < 0 else below).append((f, [(x, y, 0)], n, "foot"))

        def draw(d, X, Y):
            d.place(ref, mm(X, Y), 0, mir)
            d.text[ref] = tuple(((X + c[0]) * G, (Y + c[1]) * G, c[2]) for c in (cap, cap2))
            for t in dec:
                if t[0] == "w":
                    d.wire(t[1], mm(X + t[2][0], Y + t[2][1]), mm(X + t[3][0], Y + t[3][1]))
                elif t[0] == "p":
                    d.power(t[1], mm(X + t[2][0], Y + t[2][1]), t[3])
                elif t[0] == "lie":
                    t[3].draw(d, X + t[2][0], Y + t[2][1])
                else:
                    d.label(t[1], mm(X + t[2][0], Y + t[2][1]), t[3])
        body = Elem(up, dn, xl, xr, ports, draw)
        body.tap = tap
        body.gnd = [t[2] for t in dec if t[0] == "p" and m.c(t[1]) == "G"]
        body.sup = [(t[1], *t[2]) for t in dec if t[0] == "p" and m.c(t[1]) == "P" and t[1] not in m.neg and t[3] == 0]

        def shift(el, dx):
            if dx:
                el = copy.copy(el)
                old = el.draw
                el.draw = (lambda d, X, Y, old=old: old(d, X + dx, Y)) if old else None
                el.xl, el.xr = el.xl - dx, el.xr + dx
                el.ports = [(n, s, x + dx, y) for n, s, x, y in el.ports]
                el.gnd = [(x + dx, y) for x, y in el.gnd]
                el.sup = [(n, x + dx, y) for n, x, y in el.sup]
            return el
        top_el, top_lk, bot_el, bot_lk = [], [], [], []
        order = {"foot": 0, "stack": 1, "bank": 2}
        for ch, pp, n, kd in sorted(above, key=lambda t: -order[t[3]]):
            if kd == "bank":
                i = len(top_el)
                side = opt.get("bank")
                ch = self._bankrow(m.topbank[ref, n], n, ch, side and (side, xr if side == "R" else xl))
                top_el.append(ch)
                if side:                                       # beside the chip: the rail runs just above its pins
                    rise = max(-a[1] for _p, k_, _t, a, o in pins if o == (0, -1) and k_)
                    top_lk += [(i, None, x, 0, y, n, rise + 2 if q == 0 else None) for q, (x, y, _h) in enumerate(pp)]
                    continue
                first = max(q[0] for q in pp) + 1.5
                clear = -y0 + (3.2 if (len(pins) > 4 or ref in m.strip) and (cap[0] > first or cap[2] == "left" and cap[0] + w > first) else 0)
                clear = max([clear, *[-a[1] for _p, k_, _t, a, o in pins if o == (0, -1) and a[0] > first]])
                top_lk += [(i, None, x, 0, y, n, ch.dn + clear + .5 if q == 0 else None) for q, (x, y, _h) in enumerate(pp)]
                continue
            x, y, _ = pp[0]
            i0 = len(top_el)
            top_el += [shift(e, x) for e in ch.el]
            top_lk += [(a + i0, c_ + i0, x, da, db, nn, ms) for a, c_, _dx, da, db, nn, ms in ch.links]
            last = len(top_el) - 1
            half = 0 if ch.el[-1].row else ch.el[-1].dn
            top_lk.append((last, None, x, half, y, n, half + (plain_up if kd == "foot" else -y)))
        for ch, pp, n, kd in sorted(below, key=lambda t: order[t[3]]):
            x, y, _ = pp[0]
            i0 = len(bot_el)
            bot_el += [shift(e, x) for e in ch.el]
            name = max([t[2][1] + RAIL_H + 1 - y for t in dec if t[0] == "p" and t[3] == 180 and m.c(t[1]) == "P"], default=0) if kd == "foot" else 0
            bot_lk.append((None, i0, x, y, 0 if ch.el[0].row else -ch.el[0].up, n, y + max(0, name) + (0 if ch.el[0].row else ch.el[0].up)))
            bot_lk += [(a + i0, c_ + i0, x, da, db, nn, ms) for a, c_, _dx, da, db, nn, ms in ch.links]
        nb = len(top_el)
        b.el = [*top_el, body, *bot_el]
        b.links = [(a, nb if c_ is None else c_, *r) for a, c_, *r in top_lk] + \
                  [(nb if a is None else a + nb + 1, c_ + nb + 1, *r) for a, c_, *r in bot_lk]
        b.body = nb
        return b

    def _pincap(self, cap, rail, sg):
        """A bypass capacitor lying at a supply pin: rail node, capacitor, its own ground. Origin = the rail node."""
        p, mm = self.m.p2[cap], self.mm
        gnd = self.m.other(cap, rail)
        rot, (cx, cy), half, bx = p.pose(p.pins[p.nets.index(rail)], False)
        wide = max(tw(cap), tw(p.value)) / 2
        x = math.ceil(max(half + 1, tw(rail) / 2 + .8 + wide))

        def draw(d, X, Y):
            d.place(cap, mm(X + x - cx, Y - cy), rot)
            y = (Y + (bx[1] if sg < 0 else bx[3])) * G
            a, v = (y - 3.05, y - 1.2) if sg < 0 else (y + 1.2, y + 3.05)
            d.text[cap] = (((X + x) * G, a, ""), ((X + x) * G, v, ""))
            d.wire(rail, mm(X, Y), mm(X + x - half, Y))
            d.power(gnd, mm(X + x + half, Y), 0)
            d.local.add(mm(X + x + half, Y))
        return Elem(3.2 - bx[1] if sg < 0 else 1, GND_H if sg < 0 else bx[3] + 3.2, 1, x + max(half + 1, wide), [], draw)

    def _bankrow(self, caps, n, ps, beside=None):
        """Bypass capacitors hanging from one horizontal rail, each with its own ground glyph. They stand over the chip, or
        `beside` it (side, reach of the chip on that side), where their ground can drop straight to a rail under the sheet."""
        x = (max(q[0] for q in ps) if ps else 0) + (4 if ps else 0)
        items, side = [], beside[0] if beside else None
        if beside:
            x = math.ceil(beside[1]) + 1
        size = lambda c: value_num(self.m.d.parts[c].value)               # the small one stands nearest the pin it serves
        if len(caps) <= BANK_ROW:                                    # a folded bank keeps the order of the spec
            caps = sorted(caps, key=lambda c: (-size(c) if side == "L" else size(c), _padkey(c)))
        made = [self._vpart(c, n, False, True) for c in caps]
        rows = math.ceil(len(caps) / BANK_ROW)
        per = math.ceil(len(caps) / rows)
        lead = math.ceil(max(el.xl for el, _h in made)) if beside else max(0, *[el.xl - 2 for el, _h in made])
        step = lead + math.ceil(max(el.xr for el, _h in made)) + (1 if beside else 2)           # one pitch for the whole bank
        deep = math.ceil(max(el.dn + half for el, half in made) + 2) + (2 if beside else 0)
        upper = (rows - 1) * per if beside else 0                    # these get one ground bar and one ground symbol per row
        made = [self._vpart(c, n, False, False) if i < upper else q for i, (c, q) in enumerate(zip(caps, made))]
        spare = 3 if rows > 1 else 0                                 # the feed of the lower rows runs between the chip and the first part
        for i, (el, half) in enumerate(made):
            r, c = divmod(i, per)
            if side == "L":
                items.append((-(x + spare + step - lead + (per - 1 - c) * step), el, half, r * deep))
            else:
                items.append((x + spare + lead + c * step, el, half, r * deep))
        feed = (max(i[0] for i in items) + step - lead + 1 if side == "L" else min(i[0] for i in items) - lead - 2) if spare else None
        gnd = self.m.other(caps[0], n)
        last = max(i[3] for i in items)
        gx = ps[0][0] if ps else items[0][0]
        cols = [i[0] for i in items]
        x_last, x_first = max([q[0] for q in ps] + cols), min([q[0] for q in ps] + cols)
        mm = self.mm

        def draw(d, X, Y):
            d.wire(n, mm(X + x_first, Y), mm(X + x_last, Y))
            d.power(n, mm(X + gx, Y))
            for cx, el, half, low in items:
                el.draw(d, X + cx, Y + low + half)
            for low in sorted({i[3] for i in items[:upper]}):
                row = [i for i in items if i[3] == low]
                yb, at = Y + low + 2 * row[0][2], sorted(i[0] for i in row)
                d.wire(gnd, *[mm(X + v, yb) for v in at])
                d.power(gnd, mm(X + at[-1 if side == "R" else 0], yb), 0)
                d.local.add(mm(X + at[-1 if side == "R" else 0], yb))
            for low in sorted({i[3] for i in items} - {0}):          # a lower row hangs from its own piece of rail
                here = [i[0] for i in items if i[3] == low]
                d.wire(n, mm(X + feed, Y), mm(X + feed, Y + low))
                d.wire(n, mm(X + min(feed, *here), Y + low), mm(X + max(feed, *here), Y + low))
        dn = max(el.dn + half + low for _cx, el, half, low in items)
        el = Elem(RAIL_H, dn, max([tw(n) / 2 - gx, 0, *[e.xl - cx for cx, e, _h, _l in items]]), max([x_last, *[cx + e.xr for cx, e, _h, _l in items]]),
                  [], draw, row=False, net=n)
        el.gnd = [(cx + dx, low + half + dy) for cx, e, half, low in items if low == last for dx, dy in e.gnd]
        el.sup = [(n, gx, 0)]
        el.cols = [(cx - e.xl, cx + e.xr) for cx, e, _h, _l in items]
        return el


# ------------------------------------------------------------------------------------------------ solver
COST = dict(cross=16.0, lead=14.0, under=26.0, spine=14.0, label=30.0, local=48.0, wig=3.0, bend=5.0, vert=.35, width=.4, height=.3, back=14.0, stretch=.5, pose=4.0, mir=10.0,
            flow=5.0, fb=6.0, gnd=9.0, sup=7.0, twin=.6, hlen=.12, mix=15.0, stack=14.0)


class Sol:
    pass


class Solver:
    """Places one connected set of nodes. State = {node: layer (float)}, {node: options}, {(layer order hints)}."""

    def __init__(self, m: Model, b: Builder, names, wide=0):
        self.m, self.b, self.names, self.wide = m, b, list(names), wide
        self.evals = 0
        self.power = defaultdict(set)                    # net -> inductor / fuse / bead that meets a device pin on it
        for r, a, c in m.S:
            if m.kind[r] in ("L", "F", "FB") and r in self.names:
                for n in (a, c):
                    if any(q in m.dev for q, _ in m.nodes_of[n]):
                        self.power[n].add(r)
        self.upright = set()                             # a crystal between two neighbour pins of one chip stands between their wires
        for r, a, c in m.S:
            if m.kind[r] == "Y" and {q for q, _s, _t in m.lr[a] if q in m.dev} & {q for q, _s, _t in m.lr[c] if q in m.dev}:
                self.upright.add(r)
        self.serve = self._serve()
        base = {r: {n for _p, n, _t, _a, o in m.dev_pins(r)[0] if o[1] == 0} for r in m.dev if m.is_q(r)}
        near = {r: {k for n in m.nodes_of if any(q == r for q, _p in m.nodes_of[n]) and m.c(n) == "S" for q, _p in m.nodes_of[n]
                    if q in m.two for k in m.p2[q].nets} for r in base}
        self.facing = {a for v in m.twins for a in v for b in v if a != b and a in base and b in base       # each drives the other:
                       and base[a] & near[b] and base[b] & near[a]}                                          # they may face each other

    def _serve(self):
        """[(node, node, cost per grid unit between their columns)]: the parts a pin needs close by, nearest its pin."""
        m, out = self.m, []
        for n in self.names:
            nd = m.nodes[n]
            if nd.kind == "S" and n in self.upright:
                devs = {q for k in nd.nets for q, _s, _t in m.lr[k] if q in m.dev and q not in m.conn}
                out += [(n, q, .5) for q in sorted(devs) if q in self.names]
                out += [(v, n, .4) for v in self.names if m.nodes[v].kind == "V" and m.nodes[v].nets[0] in nd.nets and len(m.nodes[v].refs) == 1]
            elif m.beside.get(n) in self.names:
                out.append((n, m.beside[n], .5))
            elif nd.kind == "V" and len(nd.refs) == 1 and m.kind[nd.refs[0]] == "C" and m.c(nd.nets[0]) == "S" and m.c(nd.nets[1]) == "G":
                if not any(nd.nets[0] in m.nodes[r].nets for r in self.upright):
                    devs = {q for q, *_ in m.lr[nd.nets[0]] + m.ud[nd.nets[0]] if q in m.dev and q not in m.conn and q not in m.conv and not m.is_q(q)}
                    out += [(n, q, .2) for q in sorted(devs) if q in self.names] if len(devs) == 1 else []
        return out

    def loop(self, n):
        """A part that closes the loop round an amplifier: it lies in the loop, over or under the amplifier."""
        return n in self.m.fb and self.m.fb[n][2] in self.names and self.m.is_amp(self.m.fb[n][2])

    # --- start state
    def initial(self):
        m = self.m
        opt = {}
        for n in self.names:
            nd = m.nodes[n]
            if nd.kind == "D":
                opt[n] = {"mir": m.mirror.get(n)}
                if n in m.strip:
                    opt[n]["plan"] = m.plan[n]
            elif nd.kind == "S":
                opt[n] = {"left": m.left[n], "cap": "A"}
            else:
                opt[n] = {}
        # precedence: driver -> hanging parts -> reader, per net
        succ = defaultdict(set)
        nets = {k for n in self.names for k in self.node_nets(n)}
        inside = set(self.names)
        for n in sorted(nets):
            src = [r for r in sorted(m.drv[n]) if r in inside]
            dst = [r for r in sorted(m.use[n]) if r in inside]
            for r, a, bb in m.S:
                if r in inside and r not in m.fb and n in (m.busof.get(a, a), m.busof.get(bb, bb)):
                    (dst if m.busof.get(m.left[r], m.left[r]) == n else src).append(r)
            vs = [v for v in self.names if m.nodes[v].kind == "V" and n in m.nodes[v].nets]
            vs = [v for v in vs if len(m.nodes[v].nets) == 2 or not (n in m.lane and m.nodes[v].nets[0] == n and any(
                k in m.use or k in m.drv for k in m.nodes[v].nets[1:-1]) and False)]
            size = {v: (len(m.nodes[v].refs) == 1, value_num(m.d.parts[m.nodes[v].refs[0]].value)) for v in vs}
            rank = {v: 0 if any(m.use.get(k) or m.drv.get(k) for k in m.nodes[v].nets[1:-1]) else
                    1 if len(m.nodes[v].refs) == 1 else 2 for v in vs}
            vs.sort(key=lambda v: (rank[v], size[v][1], v), reverse=not src)
            ts = [t for t in self.names if m.nodes[t].kind == "T" and m.nodes[t].net == n]
            if src:
                chain = [src, *[[v] for v in vs], dst or [], ts] if dst else [src, *[[v] for v in vs], ts]
            else:
                chain = [ts, *[[v] for v in vs], dst]
            chain = [c for c in chain if c]
            for a, c in zip(chain, chain[1:]):
                for x in a:
                    for y in c:
                        if x != y:
                            succ[x].add(y)
        order = sorted(self.names, key=lambda n: (any(n in succ[k] for k in succ), n not in m.conn, m.nodes[n].kind != "D"))
        state, back = {}, set()

        def dfs(n):                                      # drop the edges that close a cycle
            state[n] = 1
            for k in sorted(succ[n]):
                if state.get(k) == 1:
                    back.add((n, k))
                elif k not in state:
                    dfs(k)
            state[n] = 2
        for n in order:
            if n not in state:
                dfs(n)
        for a, c in back:
            succ[a].discard(c)
        lay = {n: 0 for n in self.names}
        for _ in range(len(self.names)):
            for n in self.names:
                for k in succ[n]:
                    lay[k] = max(lay[k], lay[n] + 1)
        pred = {n for k in succ for n in succ[k]}
        for _ in range(len(self.names)):                 # sources sit right before what they feed
            for n in self.names:
                if n not in pred and succ[n]:
                    lay[n] = min(lay[k] for k in succ[n]) - 1
        for r, (_a, _b, dev) in m.fb.items():
            if r in lay and dev in lay:
                lay[r] = lay[dev]
        base = min(lay.values())
        return {n: float(v - base) for n, v in lay.items()}, opt

    def node_nets(self, n):
        got = self.__dict__.setdefault("_nn", {}).get(n)
        if got is None:
            got = self._nn[n] = frozenset(self._node_nets(n))
        return got

    def _node_nets(self, n):
        nd = self.m.nodes[n]
        if nd.kind == "D":
            out = []
            pins = self.m.dev_pins(nd.ref)[0]
            for p, k, *_ in pins:
                if k and self.b.end(k) == "port" and not (self.m.c(k) == "P" and nd.ref not in self.m.lane_dev[k]):
                    out.append(self.m.busof.get(k, k))
                st = self.m.stack.get(nd.ref, {}).get(p)
                if st:
                    out += [x for x in st[1] if self.b.end(x) == "port"]
            return set(out)
        if nd.kind == "T":
            return {nd.net}
        return {self.m.busof.get(k, k) for k in nd.nets if k and self.b.end(k) == "port"}

    # --- evaluation
    def state(self, layf, opt, hint):
        """What `solve` depends on, as a dictionary key."""
        rank = {v: i for i, v in enumerate(sorted(set(layf.values())))}
        return (tuple(rank[layf[n]] for n in self.names), tuple(self._option_key(opt[n]) for n in self.names),
                None if hint is None else tuple(tuple(v) for _j, v in sorted(hint.items())))

    def _option_key(self, o):
        k = self.__dict__.setdefault("_okeys", {}).get(id(o))
        if k is None:
            k = tuple(sorted((a, b.key() if a == "plan" else b) for a, b in o.items() if b not in (None, False)))
            self._okeys[id(o)] = k
            self.__dict__.setdefault("_held", []).append(o)           # an id is only good while its owner lives
        return k

    def solve(self, layf, opt, hint=None, full=True):
        """Rows, tracks and cost for one state. hint: {(layer index): [element keys]} explicit order."""
        self.evals += 1
        m = self.m
        vals = sorted(set(layf.values()))
        L = len(vals)
        idx = {v: i for i, v in enumerate(vals)}
        at = {n: idx[v] for n, v in layf.items()}
        glyph = self._lane_glyphs(at)
        named, lone = self._names(at, opt)
        els, node_el, links, key = [], {}, [], []       # flat element list
        layer_of = []
        for n in self.names:
            o = dict(opt[n])
            if n in glyph:
                o["glyph"] = True
            if n in named:
                o["name"] = named[n]
            bd = self.b.build(m.nodes[n], o)
            i0 = len(els)
            node_el[n] = list(range(i0, i0 + len(bd.el)))
            els += bd.el
            key += [(n, j) for j in range(len(bd.el))]
            layer_of += [at[n]] * len(bd.el)
            links += [(a + i0, c + i0, *r) for a, c, *r in bd.links]
        # nets: which channels (channel c lies right of layer c-1 and left of layer c)
        ports = defaultdict(list)
        for i, e in enumerate(els):
            for n, s, dx, dy in e.ports:
                ports[n].append((i, s, dx, dy))
        chan = defaultdict(dict)                         # channel -> net -> ([(el, dy, dx)] left side, right side)
        horiz = []                                       # (el, dy, dx, side) used horizontals inside a layer
        for n in sorted(ports):
            pp = ports[n]
            if len(pp) < 2:
                horiz += [(i, dy, dx, "") for i, s, dx, dy in pp]
                continue
            allow = [{"L": (layer_of[i],), "R": (layer_of[i] + 1,), "LR": (layer_of[i], layer_of[i] + 1)}[s]
                     for i, s, _dx, _dy in pp]
            lo, hi = self._range(allow)
            wrap = None
            for q in pp:                                 # two feet of one part on one net may be joined on either side
                w = opt.get(key[q[0]][0], {}).get("wrap")
                j = layer_of[q[0]]
                if w and q[1] == "LR" and sum(1 for z in pp if z[1] == "LR" and layer_of[z[0]] == j) > 1:
                    wrap, lo, hi = w, min(lo, j), max(hi, j + 1)
            by_layer = defaultdict(list)
            for q in pp:
                by_layer[layer_of[q[0]]].append(q)
            for j in range(lo, hi):                      # layer j lies between channels j and j+1
                if not any(q[1] == "LR" for q in by_layer[j]):
                    e = Elem(0, 0, 0, 0, [(n, "LR", 0, 0)], None, row=True, net=n, dummy=True)
                    els.append(e)
                    key.append(("|" + n, j))
                    layer_of.append(j)
                    by_layer[j].append((len(els) - 1, "LR", None, 0))
            for j, qs in by_layer.items():
                passed = False
                for i, s, dx, dy in qs:
                    l_ok, r_ok = lo <= j <= hi, lo <= j + 1 <= hi
                    if s == "LR":
                        if l_ok and r_ok and passed:
                            l_ok, r_ok = wrap == "L", wrap != "L"
                        passed = passed or (l_ok and r_ok)
                    else:
                        l_ok, r_ok = s == "L", s == "R"
                    if l_ok:
                        chan[j].setdefault(n, ([], []))[1].append((i, dy))
                    if r_ok:
                        chan[j + 1].setdefault(n, ([], []))[0].append((i, dy))
                    if dx is not None:
                        horiz += [(i, dy, dx, "L")] * l_ok + [(i, dy, dx, "R")] * r_ok
                    else:
                        horiz.append((i, dy, None, "LR"))
        N = len(els)
        layers = [[] for _ in range(L)]
        for i in range(N):
            layers[layer_of[i]].append(i)
        # order inside layers
        kidx = {k: i for i, k in enumerate(key)}
        order = self._order(layers, els, key, chan, links, hint, kidx)
        s = Sol()
        s.els, s.links, s.chan, s.horiz, s.key, s.at, s.L = els, links, chan, horiz, key, at, L
        s.layer_of, s.opt, s.layf, s.glyph = layer_of, opt, layf, glyph
        s.order = order
        self._rows(s)
        self._cost(s, opt)
        s.cost += 1000 * lone
        return s

    def _lane_glyphs(self, at):
        """The outermost hanging part of a drawn rail carries the rail's name."""
        out = set()
        m = self.m
        for n in m.lane:
            vs = [v for v in self.names if m.nodes[v].kind == "V" and m.nodes[v].nets[0] == n and
                  not self.b.pullup(m.nodes[v])]
            if vs:
                right = bool(m.drv[n]) and not (m.drv[n] <= set(m.conn)) or not m.use[n]
                out.add((max if right else min)(vs, key=lambda v: (at[v], v)))
        return out

    def _names(self, at, opt):
        """Nets some device takes by label: the wired rest shows the name once, on its outermost hanging part."""
        m, out, lone = self.m, {}, 0
        for n in sorted({n for r in self.names for n in opt[r].get("lab", ())}):
            rest = [r for r in self.names if n in self.node_nets(r) and n not in opt[r].get("lab", ())]
            vs = [v for v in self.names if m.nodes[v].kind == "V" and n in (m.nodes[v].nets[0], m.nodes[v].nets[-1])]
            ts = [t for t in self.names if m.nodes[t].kind == "T" and m.nodes[t].net == n]
            if vs:
                c = sum(at[r] for r in rest) / len(rest) if rest else 0
                v = max(vs, key=lambda v: (abs(at[v] - c), v))
                out.setdefault(v, n)
                lone += out[v] != n
            elif len(rest) == 1 and m.nodes[rest[0]].kind == "S" and rest[0] not in out:
                out[rest[0]] = n
            elif rest and not ts:
                lone += 1
        return out, lone

    @staticmethod
    def _range(allow):
        need = [a[0] for a in allow if len(a) == 1]
        if need:
            lo, hi = min(need), max(need)
        else:
            lo = hi = max(min(a) for a in allow) if all(max(min(a) for a in allow) in b for b in allow) else None
            if lo is None:
                lo, hi = min(max(a) for a in allow), max(min(a) for a in allow)
                lo, hi = min(lo, hi), max(lo, hi)
        for a in allow:
            if not any(lo <= c <= hi for c in a):
                if a[-1] < lo:
                    lo = a[-1]
                else:
                    hi = a[0]
        return lo, hi

    # --- order inside the layers
    def _order(self, layers, els, key, chan, links, hint, kidx):
        if hint is not None:
            out = []
            for j, ly in enumerate(layers):
                pos = {k: i for i, k in enumerate(hint.get(j, []))}
                if all(key[i] in pos for i in ly):
                    out.append(sorted(ly, key=lambda i: pos[key[i]]))
                else:
                    break
            else:
                return out
        near = defaultdict(list)                        # element -> [(own dy, other element, other dy)]
        for nets in chan.values():
            for lt, rt in nets.values():
                for i, dy in lt:
                    near[i] += [(dy, k, dk) for k, dk in rt]
                for i, dy in rt:
                    near[i] += [(dy, k, dk) for k, dk in lt]
        y = {}

        def place(ly, bary):
            units = defaultdict(list)                   # node or dummy -> elements in order
            for i in ly:
                units[key[i] if els[i].dummy else key[i][0]].append(i)

            def want(u):
                v = [(y[k] + dk - dy - off[i]) for i in units[u] for dy, k, dk in near[i] if k in y]
                return sum(v) / len(v) if v else None
            off = {}
            for u, il in units.items():
                il.sort(key=lambda i: key[i][1])
                yy = 0.0
                for a, i in enumerate(il):
                    if a:
                        yy += els[il[a - 1]].dn + els[i].up + .5
                    off[i] = yy
                mid = off[il[-1]] / 2 if len(il) > 1 else 0
                b0 = [i for i in il if not els[i].row]
                ref = off[max(b0, key=lambda i: els[i].up + els[i].dn)] if b0 else mid
                for i in il:
                    off[i] -= ref
            ws = {u: want(u) for u in units}
            seq = sorted(units, key=lambda u: (ws[u] if ws[u] is not None else 5.0 if els[units[u][0]].dummy else 0.0, str(u)))
            # a passing wire whose wish falls inside a unit goes through its lead if the unit offers one
            seq2 = []
            for u in seq:
                seq2 += units[u]
            yy = {}
            cur = None
            for a, i in enumerate(seq2):
                w = ws[key[i] if els[i].dummy else key[i][0]]
                t = (w if w is not None else 0) + off[i]
                if a:
                    p = seq2[a - 1]
                    t = max(t, cur + els[p].dn + els[i].up + (LANE if els[p].row and els[i].row else CLR))
                yy[i] = cur = t
            y.update(yy)
            return seq2
        big = max(range(len(layers)), key=lambda j: max((len(els[i].ports) * 10 + els[i].up + els[i].dn for i in layers[j]), default=0))
        out = [None] * len(layers)
        out[big] = place(layers[big], True)
        for j in [*range(big - 1, -1, -1), *range(big + 1, len(layers))]:
            out[j] = place(layers[j], True)
        for j in [*range(len(layers) - 1, -1, -1), *range(len(layers))]:
            out[j] = place(layers[j], True)
        return out

    # --- rows
    def _rows(self, s):
        els, N = s.els, len(s.els)
        D, buf = np.full((N, N), NEG), np.empty((N, N))
        np.fill_diagonal(D, 0)
        lk = {}
        for a, c, _dx, _da, _dc, _n, ms in s.links:
            if ms is not None:
                lk[a, c] = max(ms, lk.get((a, c), 0))
        for ly in s.order:
            for x, i in enumerate(ly):
                for k in ly[x + 1:]:
                    a, c = els[i], els[k]
                    if (i, k) in lk:
                        sep = lk[i, k]
                    elif s.key[i][0] == s.key[k][0]:
                        sep = a.dn + c.up + (LANE if a.row and c.row and a.net != c.net and a.dn + c.up < 1 else 0)
                    else:
                        sep = a.dn + c.up + (LANE if a.row and c.row and a.dn + c.up < 1 else
                                             .3 if a.dn < 1.2 and c.up < 1.2 and not a.row and not c.row else CLR)
                    D[i, k] = max(D[i, k], math.ceil(sep - 1e-6))
            for kk in ly:                               # closure inside the layer (order = topological)
                if len(ly) > 2:
                    np.maximum(D, np.add(D[:, kk:kk + 1], D[kk:kk + 1, :], out=buf), out=D)
        self._eq = 0

        def tie(a, c, delta):
            """y[c] - y[a] = delta if still possible."""
            nonlocal D
            if D[a, c] > delta + 1e-6 or D[c, a] > -delta + 1e-6:
                return False
            if abs(D[a, c] - delta) < 1e-6 and abs(D[c, a] + delta) < 1e-6:
                return True
            u, v, w, z = D[:, a:a + 1] + delta, D[c:c + 1, :].copy(), D[:, c:c + 1] - delta, D[a:a + 1, :].copy()
            np.maximum(D, np.add(u, v, out=buf), out=D)
            np.maximum(D, np.add(w, z, out=buf), out=D)
            return True

        def near(a, c, want):
            lo, hi = D[a, c], -D[c, a]
            return tie(a, c, float(round(min(max(want, lo), hi))))
        def hang(k):
            """A lead towards an inner tap is tied before the lead towards the rail: a divider's parts stand at their tap."""
            a, c, *_ = k
            n = s.key[a][0]
            inner = [e for e in (a, c) if els[e].row and n in self.m.nodes and self.m.nodes[n].kind == "V" and
                     els[e].net in self.m.nodes[n].nets[1:-1]]
            return not inner
        s.links.sort(key=hang)
        for a, c, _dx, _da, _dc, _n, ms in s.links:
            loose = s.opt.get(s.key[a][0], {}).get("loose") and (els[a].row or els[c].row or els[a].cols)
            if ms is not None and not loose and not any(els[k].dummy for k in self._between(s, a, c)):
                near(a, c, 0.0)
        if self.facing:                                  # the two halves of a cross-coupled pair stand level
            where = {}
            for i, e in enumerate(els):
                if e.draw and not e.row:
                    where.setdefault((s.key[i][0], s.key[i][1]), i)
            for tw_ in sorted(self.m.twins, key=lambda v: not set(v) & self.facing):
                for a, c in itertools.combinations(tw_, 2):
                    for (q, j), i in sorted(where.items()):
                        if q == a and (c, j) in where:
                            near(i, where[c, j], 0.0)
            for q in sorted(self.facing):                # one base wire runs a lane over the other: they cross once, in the middle
                body = [i for (r, _j), i in where.items() if r == q for _n, _s, _dx, dy in els[i].ports if dy == 0]
                for i, e in enumerate(els):
                    if body and e.dummy and e.net in {n for n, *_ in els[body[0]].ports} and s.at[q] == s.L - 1:
                        near(i, body[0], LANE)
        pairs, power = [], self.power
        place = {i: x / max(1, len(ly) - 1) for ly in s.order for x, i in enumerate(ly)}
        for ch, nets in s.chan.items():
            for n, (lt, rt) in nets.items():
                for i, dy in lt:
                    for k, dk in rt:
                        w = 10.0
                        ka, kb = s.key[i][0], s.key[k][0]
                        for q in (ka, kb):
                            if q[0] == "|":
                                w -= 2.5
                            elif q in self.m.nodes and self.m.nodes[q].kind in "SD":
                                w += 2 if self.m.nodes[q].kind == "S" else 3
                        if ka[0] == "|" and kb[0] == "|":
                            w += 4
                        if n in power and all(q[0] == "|" or q in self.m.nodes and (self.m.nodes[q].kind == "D" or
                                                                                   q in power[n]) for q in (ka, kb)):
                            w += 8
                        if (ka[0] == "~" or kb[0] == "~") and not {self.m.nodes[q].kind for q in (ka, kb)
                                                                   if q in self.m.nodes} & {"D"}:
                            w -= 12 if any(q in self.m.fb and self.loop(q) for q in (ka, kb)) else 6      # it leaves at the pin
                        far = abs(place[i] - place[k]) if any(q in self.m.fb and self.loop(q) for q in (ka, kb)) else 0
                        pairs.append((-w, len(lt) + len(rt), ch, n, far, i, k, dy, dk))      # a loop part meets the outer one of its peers
        pairs.sort()
        for _w, _c, _ch, _n, _f, i, k, dy, dk in pairs:
            tie(i, k, dy - dk + (_n in self.m.buses))       # the two sides of a bus are a row apart: no entry runs on through it
        for a, c, *_r in s.links:
            near(a, c, 0.0)
        for _w, _c, _ch, _n, _f, i, k, dy, dk in pairs:
            near(i, k, dy - dk)
        for ly in s.order:
            for i, k in zip(ly, ly[1:]):
                near(i, k, 0.0)
        y = np.where(D[0] > NEG / 2, D[0], 0.0)
        for ly in s.order[1:]:                           # pieces no net ties together
            for i in ly:
                if D[0, i] <= NEG / 2:
                    near(0, i, 0.0)
                    y = np.where(D[0] > NEG / 2, D[0], 0.0)
        s.y = [float(v) for v in y]

    @staticmethod
    def _between(s, a, c):
        ly = s.order[s.layer_of[a]]
        i, k = ly.index(a), ly.index(c)
        return ly[min(i, k) + 1:max(i, k)]

    def spread(self, s, c):
        """([x of each track of channel c], width): 2 apart, and beside a bus room for the names on the wires that join it."""
        xs, x, post = [], 0.0, 0.0
        for k, n in enumerate(s.tracks.get(c, ())):
            pre = 0.0
            if n in self.m.buses:
                w = max(tw(q) for q in self.m.buses[n]) + 3
                lt, rt = (any(s.els[i].tap.get((n, dy)) for i, dy in side) for side in s.chan[c][n])
                pre, nxt = w if lt else 0.0, w if rt else 0.0
            else:
                nxt = 0.0
            x = math.ceil(x + max(pre, post) + (2 if k else 0))
            xs.append(x)
            post = nxt
        return xs, math.ceil(x + post)

    def _ribbon(self, pl, k):
        """D0 D1 D2 stand in that order and evenly spaced."""
        out, rows = 0.0, pl._rows(k)
        by = defaultdict(list)
        for (_p, n), y in zip(pl.side[k], rows):
            if n and (q := re.fullmatch(r"(.*?)(\d+)(\D*)", n)) and self.m.c(n) == "S":
                by[q[1], q[3]].append((int(q[2]), y))
        for v in by.values():
            if len(v) > 2:
                out += 12 * sum(1 for a, b in itertools.combinations(v, 2) if (a[0] > b[0]) != (a[1] > b[1]))
                ys = sorted(y for _i, y in v)
                step = [b - a for a, b in zip(ys, ys[1:])]
                out += .5 * (max(step) - min(step)) + 3 * (max(step) != min(step))
        return out

    def _craft(self, s):
        """Small preferences between drawings of equal length: big current in a straight line, small bypass part nearest."""
        m, out = self.m, 0.0
        if self.power:
            rows = defaultdict(lambda: ([], []))
            for i, e in enumerate(s.els):
                nd = m.nodes.get(s.key[i][0])
                for n, _s, _dx, dy in e.ports:
                    if n in self.power and nd and (nd.kind == "D" or nd.name in self.power[n]):
                        rows[n][nd.kind != "D"].append(s.y[i] + dy)
            out += sum(8 for dv, pt in rows.values() for r in pt if dv and min(abs(r - q) for q in dv) > 1e-6)
        tops = defaultdict(set)                          # parts hung from one rail start near one height
        for i, _e in enumerate(s.els):
            nd = m.nodes.get(s.key[i][0])
            if nd and nd.kind == "V" and s.key[i][1] == 0 and m.c(nd.nets[0]) == "P" and self.b.end(nd.nets[0]) != "port":
                tops[nd.nets[0]].add(s.y[i])
            elif nd and nd.kind == "D" and s.key[i][1] == 0:
                for _r, nets in m.stack.get(nd.ref, {}).values():
                    if m.c(nets[-1]) == "P" and nets[-1] not in m.neg:
                        tops[nets[-1]].add(s.y[i])
        chips = [(s.at[r], r) for r in m.dev if r in s.at and r not in m.conn]
        for v in self.names:                             # a capacitor on a drawn rail does not stand behind some other chip
            nd = m.nodes[v]
            if nd.kind == "V" and self.b.end(nd.nets[-1]) == "port":     # a pull-up stands beside the chip, over its wire
                out += 6 * any(s.at.get(r) == s.at[v] and not m.is_q(r) and r not in m.conn for r in m.drv[nd.nets[-1]] | m.use[nd.nets[-1]])
            for j, r in ((s.at[r], r) for r in (m.lane_dev.get(nd.nets[0], ()) if nd.kind == "V" else ()) if r[0] in "JP" and r in s.at):
                face = next((o[0] for _p, n, _t, _a, o in m.dev_pins(r, s.opt[r].get("mir"))[0] if n == nd.nets[0] and o[0]), 0)
                out += 22 * ((s.at[v] - j) * face < 0)       # nor behind the connector that feeds it
            if nd.kind == "V" and nd.nets[0] in m.lane:
                own = {r for r in m.lane_dev[nd.nets[0]] if r in s.at}
                if own:
                    near = min((abs(s.at[r] - s.at[v]), s.at[r]) for r in own)[1]
                    lo, hi = sorted((near, s.at[v]))
                    out += 12 * sum(1 for j, r in chips if r not in own and lo <= j <= hi)
        banks = {s.opt[r].get("bank") for r, _n in m.topbank if r in s.at}      # all chips wear their capacitors alike
        out += 6 * (None in banks and len(banks) > 1) + 1 * ({"L", "R"} <= banks)
        like = defaultdict(list)                         # R1 R2 R3 into one node: top to bottom
        for r in self.names:
            if m.nodes[r].kind == "S":
                for n in m.nodes[r].nets:
                    like[n, s.at[r], m.kind[r], m.d.parts[r].value].append((_padkey(r), s.y[s.key.index((r, 0))]))
        out += 1.5 * sum(1 for v in like.values() for a, b in itertools.combinations(sorted(v), 2) if a[1] > b[1])
        for v in tops.values():                          # near enough for one drawn bar (`draw_rails` lifts 14 rows)
            h = max(v) - min(v)
            out += .1 * h + min(7, .8 * max(0, h - 14))
        for r in self.names:
            pl = s.opt[r].get("plan")
            for k in "LR" if pl else ():
                v = [int(p) for p, _n in pl.side[k] if p.isdigit()]
                out += .3 * sum(1 for a, b in zip(v, v[1:]) if a > b)
                out += self._ribbon(pl, k)
        for n in m.lane:
            vs = [v for v in self.names if m.nodes[v].kind == "V" and m.nodes[v].nets[0] == n and
                  len(m.nodes[v].refs) == 1 and m.kind[m.nodes[v].refs[0]] == "C"]
            dev = [s.at[r] for r in m.lane_dev[n] if r in s.at and r not in m.conn]
            if dev:
                c = sum(dev) / len(dev)
                lamps = [s.at[v] for v in self.names if m.nodes[v].kind == "V" and n in m.nodes[v].nets and
                         any(m.kind[r] == "LED" for r in m.nodes[v].refs)]
                out += 3 * sum(1 for v in vs for j in lamps if min(c, s.at[v]) < j < max(c, s.at[v]))      # the capacitor first, then the lamp
                for a, b in itertools.combinations(vs, 2):
                    va, vb = (value_num(m.d.parts[v].value) for v in (a, b))
                    if va != vb and (abs(s.at[a] - c) < abs(s.at[b] - c)) != (va < vb):
                        out += 2.5
                    out += .05 * (va == vb and (s.at[a] < s.at[b]) != (_padkey(a) < _padkey(b)))
        return out

    def _shape(self, s):
        """Length of the horizontal runs, blocks of one kind at one height, and functional groups that do not mix."""
        m, out = self.m, 0.0
        span = defaultdict(list)
        for i, e in enumerate(s.els):
            for n, _sd, dx, _dy in e.ports:
                span[n].append(s.x[s.layer_of[i]] + dx)
        out += COST["hlen"] * sum(max(v) - min(v) for v in span.values())
        out += sum(w * abs(s.x[s.at[a]] - s.x[s.at[b]]) for a, b, w in self.serve)
        out += 8 * sum(1 for a, b, _w in self.serve if b in self.upright and s.at[a] == s.at[b])      # load parts stand beside the crystal
        ends = {}
        for i, k in enumerate(s.key):                    # two strings one over the other read as one string
            if k[0] in m.nodes and m.nodes[k[0]].kind == "V":
                a, b = ends.get(k[0], (s.y[i], s.y[i]))
                e = s.els[i]
                ends[k[0]] = (min(a, s.y[i] - (0 if e.row else e.up)), max(b, s.y[i] + (0 if e.row else e.dn)))
        for a, b in itertools.permutations(ends, 2):
            if s.at[a] == s.at[b] and -1 < ends[b][0] - ends[a][1] < 5 and self.b.end(m.nodes[a].nets[-1]) == "port" == self.b.end(m.nodes[b].nets[0]):
                out += COST["stack"]
        for r in self.upright:                           # one load capacitor on each side of the crystal
            if r in s.at:
                side = [s.at[a] < s.at[r] for a, b, _w in self.serve if b == r and s.at[a] != s.at[r]]
                out += 8 * (len(side) == 2 and side[0] == side[1])
        out += COST["spine"] * sum(max(0, sum(1 for c in s.tracks if b in s.tracks[c]) - 1) for b in m.buses)     # one straight bus
        reach = {}                                       # a signal that has to pass a whole chip or transistor it does not join
        for n in self.names:
            for k in self.node_nets(n):
                if m.c(k) == "S":
                    lo, hi = reach.get(k, (s.at[n], s.at[n]))
                    reach[k] = (min(lo, s.at[n]), max(hi, s.at[n]))
        for r in self.names:
            if m.nodes[r].kind == "D" and r not in m.conn:
                mine = self.node_nets(r)
                out += COST["under"] * sum(1 for k, (lo, hi) in reach.items() if lo < s.at[r] < hi and k not in mine)
        first = {}
        for i, k in enumerate(s.key):
            if k[0] in m.nodes and s.els[i].draw and not s.els[i].row:
                first.setdefault(k[0], s.y[i])
        for pair in m.twins:
            for a, b in itertools.combinations([n for n in pair if n in first and n in s.at], 2):
                if s.at[a] != s.at[b]:
                    out += COST["twin"] * (3 if m.nodes[a].kind == "D" and m.is_q(a) else 1) * min(12, abs(first[a] - first[b]))
        out += lopsided(m, self.facing, s.at, first) if self.facing else 0
        out += uneven(m, m.pairs, s) + askew(m, s)
        if len(m.sections) > 1:
            box = {}
            for i, e in enumerate(s.els):
                g = m.section.get(s.key[i][0])
                if g and e.draw and not e.row:
                    x, y = s.x[s.layer_of[i]], s.y[i]
                    b = (x - e.xl, y - e.up, x + e.xr, y + e.dn)
                    box.setdefault(g, []).append(b)
            hull = {g: (min(b[0] for b in v), min(b[1] for b in v), max(b[2] for b in v), max(b[3] for b in v)) for g, v in box.items()}
            for g, h in hull.items():
                if len(m.sections[g]) > 1:
                    out += COST["mix"] * sum(1 for k, v in box.items() if k != g for b in v if b[0] < h[2] + 1 and h[0] < b[2] + 1 and
                                             b[1] < h[3] + 1 and h[1] < b[3] + 1)
        return out

    def _rails(self, s):
        """What stands between each ground end and a rail under the sheet, and between each supply end and one over it."""
        lay, over = defaultdict(list), 0                 # layer -> [(row, x0, x1, element)] horizontal wires that are really used
        for i, dy, dx, side in s.horiz:
            if dx is None or side:
                lay[s.layer_of[i]].append((s.y[i] + dy, -99 if dx is None or "L" in side else dx, 99 if dx is None or "R" in side else dx, i))
        face = defaultdict(set)                          # layer -> rows on which a signal wire comes in from the next layer
        for i, dy, dx, side in s.horiz:
            if dx is not None and side:
                face[s.layer_of[i] + (1 if side == "R" else -1)].add(s.y[i] + dy)
        ends = defaultdict(list)                         # "" = ground, or the supply net -> [blocked?] one entry per element
        for j, ly in enumerate(s.order):
            box = [(i, s.y[i] - e.up, s.y[i] + e.dn, x0, x1) for i in ly if (e := s.els[i]).draw and not e.row
                   for x0, x1 in e.cols or [(-e.xl, e.xr)]]
            over += sum(1 for k, t, b, x0, x1 in box if s.els[k].cols for r, a, c, i in lay[j]
                        if i != k and t + RAIL_H - .5 < r < b and a < x1 and x0 < c)      # a wire through the row of parts
            for i in ly:
                e = s.els[i]
                over += sum(.07 for _x, y0 in e.gnd if e.up + e.dn < 20 and s.y[i] + y0 in face[j])     # a ground bar there reads as that wire going on
                for n, pts, sg in ([("", e.gnd, 1)] if e.gnd else []) + [(n, [(x, y)], -1) for n, x, y in e.sup]:
                    hit = False
                    for x, y0 in pts:
                        y = s.y[i] + y0
                        hit = hit or any(sg * (r - y) > .1 and a < x < b for r, a, b, _i in lay[j]) or any(
                            k != i and x0 - .4 < x < x1 + .4 and (t > y - 1 if sg > 0 else b < y + 1) for k, t, b, x0, x1 in box)
                    ends[n].append(hit)
        return 60 * over + sum(COST["sup" if n else "gnd"] * sum(v) for n, v in ends.items() if len(v) > 1)

    # --- tracks and cost
    def _cost(self, s, opt):
        y, els = s.y, s.els
        cross = 0
        bends = vert = 0.0
        s.tracks = {}
        for c, nets in s.chan.items():
            info = {}
            for n, (lt, rt) in nets.items():
                lr, rr = sorted({y[i] + dy for i, dy in lt}), sorted({y[i] + dy for i, dy in rt})
                rows = set(lr) | set(rr)
                info[n] = (lr, rr, min(rows), max(rows))
                if len(rows) > 1:
                    bends += COST["wig"] / COST["bend"] * (2 if n in self.m.lane else 1)
                    vert += max(rows) - min(rows)
                    for e in (min(rows), max(rows)):
                        bends += 0 if e in lr and e in rr else 1
            wig = [n for n in info if info[n][2] != info[n][3]]
            flat = [n for n in info if info[n][2] == info[n][3]]
            for n in flat:
                r = info[n][2]
                cross += sum(3 if k in self.m.buses else 1 for k in wig if info[k][2] < r < info[k][3])

            def pair(a, b):                              # a's track left of b's
                la, ra, a0, a1 = info[a]
                lb, rb, b0, b1 = info[b]
                k = sum(1 for r in ra if b0 < r < b1) + sum(1 for r in lb if a0 < r < a1)
                k += 50 * sum(1 for r in ra if r in lb)              # two wires on one row
                k += 5 * sum(1 for r in ra if r in (b0, b1)) + 5 * sum(1 for r in lb if r in (a0, a1))
                return k
            best = (0, ())
            if wig:
                pc = {(a, b): pair(a, b) for a in wig for b in wig if a != b}
                if len(wig) <= 5:
                    best = min((sum(pc[a, b] for a, b in itertools.combinations(p, 2)), p)
                               for p in itertools.permutations(sorted(wig)))
                else:
                    p = sorted(wig, key=lambda a: sum(pc[a, b] - pc[b, a] for b in wig if b != a))
                    best = (sum(pc[a, b] for a, b in itertools.combinations(p, 2)), tuple(p))
            cross += best[0]
            s.tracks[c] = best[1]
        # inside the layers: wires crossing leads
        lay_l = defaultdict(list)
        for a, c, dx, da, dc, n, ms in s.links:
            lay_l[s.layer_of[a]].append((dx, y[a] + da, y[c] + dc, n))
            gap = y[c] - y[a] - (ms if ms is not None else els[a].dn + els[c].up + CLR)
            vert += max(0, gap) * COST["stretch"]
        inner = 0
        for i, dy, dx, side in s.horiz:
            r = y[i] + dy
            for lx, y0, y1, _n in lay_l[s.layer_of[i]]:
                if y0 < r < y1 and (dx is None or ("L" in side and lx < dx) or ("R" in side and lx > dx)):
                    inner += 1
        # columns
        sec = self.m.section if len(self.m.sections) > 1 else {}
        held = [{sec.get(s.key[i][0]) for i in ly} - {None, ""} for ly in s.order] if sec else []

        def border(j):
            """An outline runs between layer j-1 and layer j."""
            return held and held[j - 1] and held[j] and held[j - 1] != held[j]
        s.ext = [(max((els[i].xl for i in ly), default=0), max((els[i].xr for i in ly), default=0)) for ly in s.order]
        x, xs = 0.0, []
        for j in range(s.L):
            if j:
                gap = 1.0 + self.wide + (2 + self.spread(s, j)[1] if s.tracks.get(j) else 0) if s.chan.get(j) else 2.0
                gap += max((tw(n[:-1]) for n in s.chan.get(j, ()) if n.endswith(HALF)), default=-2) + 2      # room for its name
                x += s.ext[j - 1][1] + gap + s.ext[j][0] + (4 if border(j) else 0)
                x = math.ceil(x - 1e-6)
            else:
                x = math.ceil(s.ext[0][0])
            xs.append(float(x))
        s.x = xs
        top = min(y[i] - els[i].up for i in range(len(els)))
        bot = max(y[i] + els[i].dn for i in range(len(els)))
        s.box = (0.0, top, xs[-1] + s.ext[-1][1], bot)
        s.cross = cross + inner
        s.bends, s.vert = bends, vert
        cost = COST["cross"] * cross + COST["lead"] * inner + COST["bend"] * bends + COST["vert"] * vert
        cost += COST["width"] * s.box[2] + COST["height"] * (bot - top)
        m = self.m
        for n in self.names:
            nd, o = m.nodes[n], opt[n]
            if nd.kind == "S":
                cost += 0 if o.get("cap", "A") == "A" or o.get("pose", "S") != "S" else 1
                if n not in m.fb and o["left"] != m.left[n]:
                    cost += COST["back"] * (1 if m.pot[nd.nets[0]] != m.pot[nd.nets[1]] else .3)
                if o.get("pose", "S") != "S":
                    cost += COST["pose"] * (9 if self.loop(n) else 0 if n in m.fb or n in self.upright else 3)
                elif n in self.upright:
                    cost += COST["pose"] * 2
            elif nd.kind == "D":
                cost += sum(1.5 if m.c(k) == "P" else .2 for k in o.get("low", ()))      # the wire runs straight into the first pin
                cost += COST["mir"] * (o.get("mir") != m.mirror.get(n)) * (n not in self.facing) + \
                    COST["label" if n in m.conn else "local"] * len(o.get("lab", ()))
        cost += path_cost(m, s, self.b.pullup) + self._craft(s) + self._rails(s) + self._shape(s)
        # hanging parts belong between what drives their net and what reads it; a loop part beside its device
        for n in self.names:
            nd = m.nodes[n]
            if nd.kind == "V":
                for k in {nd.nets[0], nd.nets[-1]}:
                    if self.b.end(k) != "port":
                        continue
                    src = [s.at[r] for r in m.drv[k] if r in s.at]
                    dst = [s.at[r] for r in m.use[k] if r in s.at]
                    if src and s.at[n] < min(src):
                        cost += COST["flow"]
                    if dst and s.at[n] > max(dst):
                        cost += COST["flow"]
            elif nd.kind == "S" and n in m.fb and opt[n].get("pose", "S") == "S" and m.fb[n][2] in s.at:
                cost += COST["fb"] * min(2, abs(s.at[n] - s.at[m.fb[n][2]])) * (2 if self.loop(n) else 1)
        s.cost = cost


# ------------------------------------------------------------------------------------------------ search
_FAM = re.compile(r"(.*?)(\d+)(\D*)")


def in_order(row):
    """The same pins with D0 D1 D2 ... sorted among the places they hold."""
    fam = defaultdict(list)
    for i, (_p, n) in enumerate(row):
        if n and (q := re.fullmatch(r"(.*?)(\d+)(\D*)", n)):
            fam[q[1], q[3]].append((int(q[2]), i))
    out = list(row)
    for v in fam.values():
        if len(v) > 2:
            for i, (_k, a) in zip(sorted(i for _k, i in v), sorted(v)):
                out[i] = row[a]
    return out


def as_partner(m, ref, pl, mirrors):
    """Plans of a generated box in which the pins that run to one other part stand in that part's pin order."""
    for s in "LR":
        k = pl.side[s]
        grp = [list(g) for _n, g in itertools.groupby(k, key=lambda t: t[1] or t[0])]
        for r in m.dev:
            if r == ref:
                continue
            row = {}
            for _p, n, _t, at, o in m.dev_pins(r, *mirrors(r))[0]:
                if n and o[1] == 0:
                    row.setdefault(n, at[1])
            here = [i for i, g in enumerate(grp) if g[0][1] in row and m.c(g[0][1]) == "S"]
            want = sorted(here, key=lambda i, row=row: row[grp[i][0][1]])
            if len(here) > 2 and want != here:
                g2 = list(grp)
                for i, j in zip(here, want):
                    g2[i] = grp[j]
                q = pl.copy()
                q.side[s], q.gaps = sum(g2, []), {}
                yield q


LARGE = 30                # elements of one component up to which the whole budget is spent


def improve(sv: Solver, max_evals=14000):
    m = sv.m
    lay, opt = sv.initial()
    best = sv.solve(lay, opt)
    max_evals = round(max_evals * min(1, (LARGE / max(1, len(best.els))) ** 2))      # keeps the time of a big sheet in hand
    known = {}                                           # state -> cost: a hill climb asks for the same neighbours again and again

    def attempt(lay2, opt2, hint=None):
        nonlocal best, lay, opt
        k = sv.state(lay2, opt2, hint)
        if known.get(k, NEG) >= best.cost - 1e-6:
            sv.evals += 1
            return False
        s = sv.solve(lay2, opt2, hint)
        known[k] = s.cost
        if s.cost < best.cost - 1e-6:
            best, lay, opt = s, lay2, opt2
            return True
        return False

    def orders():
        """Swap neighbours inside a layer on the full routed cost."""
        got = False
        again = True
        while again and sv.evals < max_evals:
            again = False
            hint = {j: [best.key[i] for i in ly] for j, ly in enumerate(best.order)}
            for j, ks in hint.items():
                for a in range(len(ks) - 1):
                    p, q = ks[a], ks[a + 1]
                    if p[0] == q[0]:
                        continue
                    if p[0][0] == "|" or q[0][0] == "|":
                        nk = [*ks[:a], q, p, *ks[a + 2:]]
                    else:                                # swap two whole nodes
                        A = [k for k in ks if k[0] == p[0]]
                        B = [k for k in ks if k[0] == q[0]]
                        rest = [k for k in ks if k not in A and k not in B]
                        i0 = min(ks.index(k) for k in A + B)
                        r0 = [k for k in rest if ks.index(k) < i0]
                        nk = r0 + B + A + [k for k in rest if k not in r0]
                    if attempt(lay, opt, {**hint, j: nk}):
                        got = again = True
                        break
                if again:
                    break
        return got

    tapped = {k for v in m.nodes.values() if v.kind == "V" for k in v.nets[1:-1]} | \
             {k for f in m.fb.values() for k in f[:2]}

    def labelable(n, k):
        """A tap, a feedback net or a net one device keeps to itself is always wired; so is every pull-up pin."""
        far = {r for r in m.drv[k] | m.use[k]} | {r for r, *_ in m.ud[k]}
        return k not in tapped and len(far) > 1 and (n in m.conn or not any(
            v.kind == "V" and k in (v.nets[0], v.nets[-1]) for v in m.nodes.values()))

    def option_moves(n):
        nd, o = m.nodes[n], opt[n]
        if nd.kind == "S":
            a, b = nd.nets
            other = b if o["left"] == a else a
            for cap in "ABS":
                if cap != o.get("cap"):
                    yield {**o, "cap": cap}
            yield {**o, "left": other}
            if sv.b.end(a) == sv.b.end(b) == "port" and (m.kind[n] != "Y" or n in sv.upright):
                for pose in ("S", "Vd", "Vu"):
                    if pose != o.get("pose", "S"):
                        yield {**o, "pose": pose}
                if o.get("pose", "S") != "S":
                    yield {**o, "loose": not o.get("loose")}
        elif nd.kind == "V":
            yield {**o, "loose": not o.get("loose")}
            if n in m.bridge.values():                         # which side the tap of a bridge leg leaves on
                for side in (None, "L", "R"):
                    if side != o.get("tap"):
                        yield {**o, "tap": side}
            if sv.b.pullup(nd):
                yield {**o, "wired": not o.get("wired")}
        elif nd.kind == "D":
            if n in m.conn or m.is_q(n):
                mi = {None: "y", "y": None, "x": "xy", "xy": "x"}.get(o.get("mir"))
                if mi != "xy" and o.get("mir") != "x":
                    yield {**o, "mir": mi}
            for k in sorted({q for _p, q, _t, _a, z in m.dev_pins(n)[0] if q and z[1] == 0 and sv.b.end(q) == "port" and
                             sum(1 for _q, w, _u, _b, y in m.dev_pins(n)[0] if w == q and y == z) > 1}):
                yield {**o, "low": tuple(sorted(set(o.get("low", ())) ^ {k}))}
            if any(q[0] == n for q in m.topbank):
                for side in (None, "R", "L"):
                    if side != o.get("bank"):
                        yield {**o, "bank": side}
            if any(z[1] and q and m.c(q) == "S" for _p, q, _t, _a, z in m.dev_pins(n)[0]):
                yield {**o, "loose": not o.get("loose")}
            ends = [t[1][-1] for t in m.stack.get(n, {}).values() if m.c(t[1][-1]) == "S"]
            if len(ends) != len(set(ends)):
                for w in (None, "L", "R"):
                    if w != o.get("wrap"):
                        yield {**o, "wrap": w}
            for k in sorted(sv.node_nets(n)):
                if m.c(k) == "S" and labelable(n, k) and any(q == k for _p, q, _t, _a, z in m.dev_pins(n)[0] if z[1] == 0):
                    lab = set(o.get("lab", ())) ^ {k}
                    yield {**o, "lab": tuple(sorted(lab))}
            if "plan" in o:
                pl = o["plan"]
                for s in "LR":
                    k = pl.side[s]
                    if (o3 := in_order(k)) != k:
                        q = pl.copy()
                        q.side[s], q.gaps = o3, {}
                        yield {**o, "plan": q}
                    fam = [i for i in range(1, len(k)) if (a := _FAM.fullmatch(k[i - 1][1] or "")) and (b := _FAM.fullmatch(k[i][1] or ""))
                           and a.group(1, 3) == b.group(1, 3)]
                    if len(fam) > 1:                                  # D0 D1 D2 ... all at one other pitch
                        for g in (0, 1, 2, 4):
                            q = pl.copy()
                            q.gaps.update({(s, i): g for i in fam})
                            if q.gaps != pl.gaps:
                                yield {**o, "plan": q}
                    grp = [list(g) for _n, g in itertools.groupby(k, key=lambda t: t[1] or t[0])]
                    for i in range(len(grp) - 1):
                        q = pl.copy()
                        g2 = grp[:i] + [grp[i + 1], grp[i]] + grp[i + 2:]
                        q.side[s] = sum(g2, [])
                        q.gaps = {}
                        yield {**o, "plan": q}
                    for i in range(1, len(k)):
                        if k[i][1] == k[i - 1][1]:
                            continue
                        for dg in (2, 4, 6, -2):
                            g = pl.gaps.get((s, i), 0) + dg
                            if 0 <= g <= 10:
                                q = pl.copy()
                                q.gaps[s, i] = g
                                yield {**o, "plan": q}

    def descend(limit):
        nonlocal best, lay, opt
        for _round in range(6):
            got = orders()
            for n in sv.names:
                if sv.evals > limit:
                    return
                for o2 in list(option_moves(n)):
                    got |= attempt(lay, {**opt, n: o2})
            for n in sv.names:
                if sv.evals > limit:
                    return
                vals = sorted(set(lay.values()))
                spots = [vals[0] - 1, *vals, vals[-1] + 1, *[(a + b) / 2 for a, b in zip(vals, vals[1:])]]
                for v in spots:
                    if v != lay[n]:
                        got |= attempt({**lay, n: v}, opt)
            for a, b in itertools.combinations(sv.names, 2):  # exchange two nodes
                if sv.evals > limit:
                    return
                if lay[a] != lay[b]:
                    got |= attempt({**lay, a: lay[b], b: lay[a]}, opt)
            if not got:
                return
    descend(max_evals)
    top = (best, lay, opt)
    if sv.facing and (seed := mirrored(m, sv.facing, sv.names)):
        lay, opt = seed[0], {n: {**o, **seed[1].get(n, {})} for n, o in sv.initial()[1].items()}
        best = sv.solve(lay, opt)
        descend(max_evals)
        if best.cost < top[0].cost:
            top = (best, lay, opt)
    for pair in m.pairs:                                 # the two like amplifiers one over the other
        if set(pair[:3]) <= set(sv.names):
            lay, opt = stacked(m, pair, *sv.initial())
            best = sv.solve(lay, opt)
            descend(sv.evals + max_evals // 2)
            if best.cost < top[0].cost:
                top = (best, lay, opt)
    rng = random.Random(1)
    tries = 0
    while len(sv.names) > 2 and sv.evals < max_evals and tries < 120:      # kick a few nodes, descend again
        tries += 1
        _b, lay, opt = top
        vals = sorted(set(lay.values()))
        lay2, opt2 = dict(lay), dict(opt)
        for n in rng.sample(sv.names, min(len(sv.names), rng.choice((2, 2, 3, 4)))):
            if rng.random() < .3:
                mv = list(option_moves(n))
                if mv:
                    opt2[n] = rng.choice(mv)
            else:
                v = rng.choice([vals[0] - 1, vals[-1] + 1, *vals, *[(a + b) / 2 for a, b in zip(vals, vals[1:])]])
                lay2[n] = v + rng.choice((0, .01, -.01))
        lay, opt = lay2, opt2
        best = sv.solve(lay, opt)
        descend(min(max_evals, sv.evals + max(300, max_evals // 12)))
        if best.cost < top[0].cost - 1e-6:
            top = (best, lay, opt)
    if top[0].cross:                                     # last: does the order of a header's pins undo a crossing?
        for r in [r for r in sv.names if "plan" in top[2][r]]:
            for q in list(as_partner(m, r, top[2][r]["plan"], lambda o: (top[2].get(o, {}).get("mir"), top[2].get(o, {}).get("plan")))):
                lay, opt = top[1], {**top[2], r: {**top[2][r], "plan": q}}
                best = sv.solve(lay, opt)
                descend(sv.evals + max_evals // 10)
                if best.cost < top[0].cost - 1e-6:
                    top = (best, lay, opt)
    return top[0]


# ------------------------------------------------------------------------------------------------ drawing
def draw_solution(d, sv, s: Sol, ox, oy, busy):
    mm = Builder.mm
    y = [v + oy for v in s.y]
    x = [v + ox for v in s.x]
    for i, e in enumerate(s.els):
        if e.draw:
            e.draw(d, x[s.layer_of[i]], y[i])
    for a, c, dx, da, dc, n, _ms in s.links:
        X = x[s.layer_of[a]] + dx
        d.wire(n, mm(X, y[a] + da), mm(X, y[c] + dc))
    px = {}                                              # (element, net, side dy, side of the element) -> x of the port
    for i, e in enumerate(s.els):
        for n, sd, dx, dy in e.ports:
            for q in sd:
                px[i, n, dy, q] = x[s.layer_of[i]] + dx
    for c, nets in s.chan.items():
        left = x[c - 1] + s.ext[c - 1][1] if c > 0 else x[0] - s.ext[0][0]
        right = x[c] - s.ext[c][0] if c < s.L else left + 100
        tr = s.tracks[c]
        off, w = sv.spread(s, c)
        x0 = math.floor((left + right - w) / 2 + .5) if 0 < c < s.L else \
            math.ceil(left + 1) if c else math.floor(right - 1 - w)
        for n, (lt, rt) in nets.items():
            at = [(i, dy, px[i, n, dy, q]) for q, side in (("R", lt), ("L", rt)) for i, dy in side]
            rows = [(y[i] + dy, xx) for i, dy, xx in at]
            if n in tr:
                tx = x0 + off[tr.index(n)]
            if n in sv.m.buses:
                ends = []

                foreign = []                                     # rows on which another wire runs past the bus
                for k, (l2, r2) in nets.items():
                    if k != n:
                        kx = x0 + off[tr.index(k)] if k in tr else None
                        foreign += [y[i] + dy for sd2, sg in ((l2, 1), (r2, -1)) for i, dy in sd2 if kx is None or (kx - tx) * sg > 0]

                def way(r, t, foreign=foreign):                  # an entry that would end on another wire's row slants the other way
                    return -t if r + 2 * t in foreign and r - 2 * t not in foreign else t

                def shared(v, n=n, lt=lt, rt=rt, foreign=foreign, way=way):
                    at = defaultdict(set)
                    for side, dy2 in zip((lt, rt), v):
                        for i, dy in side:
                            if s.els[i].tap.get((n, dy)):
                                at[y[i] + dy + 2 * way(y[i] + dy, dy2)].add(s.els[i].tap[n, dy])
                    pts = [{y[i] + dy + 2 * way(y[i] + dy, dy2) for i, dy in side if s.els[i].tap.get((n, dy))} for side, dy2 in zip((lt, rt), v)]
                    meet = len(pts[0] & pts[1])                      # two entries at one point of the bus: one line through it, or a V
                    ends = [*pts[0], *pts[1]]
                    hit = sum(1 for r in foreign if min(ends) <= r <= max(ends))
                    return 100 * hit + 4 * sum(len(q) - 1 for q in at.values()) + meet * (1 if v[0] != v[1] else .7)
                turn = dict(zip((1, -1), min(((-1, -1), (-1, 1), (1, -1), (1, 1)), key=shared)))
                for side, sg in ((lt, 1), (rt, -1)):
                    for i, dy in side:
                        r, xx, q = y[i] + dy, px[i, n, dy, "R" if sg > 0 else "L"], s.els[i].tap.get((n, dy))
                        if q:                                # wire, its name, and the slanted entry
                            d.wire(q, mm(xx, r), mm(tx - 2 * sg, r))
                            d.label(q, mm(tx - 2 * sg, r), "left" if sg > 0 else "right")
                            d.bus_entry(mm(tx - 2 * sg, r), (sg, way(r, turn[sg])))
                            ends.append(r + 2 * way(r, turn[sg]))
                        elif n in tr:
                            busy[n].append((mm(xx, r), mm(tx, r)))
                            ends.append(r)
                if n in tr:
                    busy[n].append((mm(tx, min(ends)), mm(tx, max(ends))))
                else:
                    qs = [xx for _r, xx in rows]
                    busy[n].append((mm(min(qs), rows[0][0]), mm(max(qs), rows[0][0])))
            elif n in tr:
                for r, xx in rows:
                    d.wire(n, mm(xx, r), mm(tx, r))
                d.wire(n, mm(tx, min(r for r, _ in rows)), mm(tx, max(r for r, _ in rows)))
            else:
                d.wire(n, mm(min(q for _, q in rows), rows[0][0]), mm(max(q for _, q in rows), rows[0][0]))


def tidy(d):
    """Merge collinear pieces of a net so that no wire is drawn twice."""
    lines = defaultdict(list)
    for n, a, b in d.wires:
        if a[1] == b[1]:
            lines[n, "h", a[1]].append(sorted((a[0], b[0])))
        else:
            lines[n, "v", a[0]].append(sorted((a[1], b[1])))
    cross = lambda n, k, c, a, b: [w for (q, h, w), ivs in lines.items() if q == n and h != k and a < w < b and
                                   any(u < c < v for u, v in ivs)]       # two runs of one net that cross meet in a junction
    d.wires = []
    for (n, k, c), iv in sorted(lines.items()):
        iv = sorted(map(list, iv))
        out = [iv[0]]
        for a, b in iv[1:]:
            if a <= out[-1][1] + 1e-6:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        marks = [at for m, at, *_ in d.powers + d.labels if m == n]          # the kit puts no junction under a glyph
        for a, b in out:                                                    # in the middle of a wire: end wires there
            i = 0 if k == "h" else 1
            cuts = sorted({a, b, *[q[i] for q in marks if abs(q[1 - i] - c) < 1e-6 and a < q[i] < b],
                           *cross(n, k, c, a, b)})
            d.wire(n, *[(v, c) if k == "h" else (c, v) for v in cuts])


def pieces(d):
    """Connected copper of the drawing: {pin (ref, num): piece id}, {piece id: names on it}, by geometry only."""
    par = {}

    def find(a):
        par.setdefault(a, a)
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    key = lambda q: (round(q[0] / G * 2), round(q[1] / G * 2))
    pts = {}
    for r in d.parts:
        for q in d.pins(r):
            pts.setdefault(key(q.at), []).append(("pin", r, q.num))
    names = [(key(at), n) for n, at, *_ in d.labels + d.powers]
    segs = [(key(a), key(b)) for _n, a, b in d.wires]
    ends = {q for sg in segs for q in sg}
    for a, b in segs:
        par[find(a)] = find(b)
        for q in [*pts, *[k for k, _ in names], *ends]:
            if min(a[0], b[0]) <= q[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= q[1] <= max(a[1], b[1]):
                par[find(q)] = find(a)
    local = {(r, p): find(k) for k, v in pts.items() for _t, r, p in v}
    return local, find, names


def netcheck(d):
    """Nets of the spec that the drawing does not reproduce (own check on geometry; kicad-cli is the judge)."""
    local, find, names = pieces(d)
    par = {}

    def f2(a):
        while par.setdefault(a, a) != a:
            a = par[a]
        return a
    for k, n in names:
        par[f2(("p", find(k)))] = f2(("n", n))
    bad = set()
    owner = {}
    for (r, p), root in local.items():
        n = d.net_of.get((r, p))
        if n is None:
            continue
        g = f2(("p", root))
        if owner.setdefault(g, n) != n:
            bad |= {n, owner[g]}
    for n in {v for v in d.net_of.values()}:
        if len({f2(("p", root)) for k, root in local.items() if d.net_of.get(k) == n}) > 1:
            bad.add(n)
    return bad


def components(m, b):
    sv = Solver(m, b, [])
    nets = {n: sv.node_nets(n) for n in m.nodes}
    seen, out = set(), []
    for n in m.nodes:
        if n in seen:
            continue
        comp, todo = [], [n]
        seen.add(n)
        while todo:
            q = todo.pop()
            comp.append(q)
            for k in m.nodes:
                if k not in seen and (nets[k] & nets[q] or m.beside.get(k) == q or m.beside.get(q) == k):
                    seen.add(k)
                    todo.append(k)
        out.append([k for k in m.nodes if k in set(comp)])
    return out


HARD = ("body_overlap", "wire_through_body", "wire_on_foreign_pin", "unplaced")


def layout(spec: dict, max_evals=14000, report=None) -> Drawing:
    with symbol_snapshot():
        return _layout(spec, max_evals, report)


def _layout(spec: dict, max_evals, report) -> Drawing:
    """Draw, check the drawing against the spec, and degrade only the nets that came out wrong."""
    report = {} if report is None else report
    cut, wide, tried = set(), 0, []
    for step in range(5):
        try:
            d = _draw(spec, max_evals if not step else max_evals // 3, report, cut, wide)
        except Exception as e:  # noqa: BLE001 - a shape the rules did not foresee: a plain sheet is better than none
            report.setdefault("raised", []).append(f"{type(e).__name__}: {e}")
            wide = 2
            if step:
                d = _plain(spec)
            else:
                continue
        bad = netcheck(d)
        mt = metrics(d)
        hard = sum(len(mt.get(k, ())) for k in HARD)
        tried.append((len(bad), hard, len(cut), step, d))
        if not bad and not mt.get("body_overlap") and not mt.get("wire_on_foreign_pin"):
            break
        if step == 0:
            wide = 2                                     # first give the channels more room
        else:
            cut = cut | {n for n in bad if not is_ground_net(n)} | {n for n, _q in mt.get("wire_on_foreign_pin", ())}
    best = min(tried, key=lambda t: t[:4])
    if best[0]:                                          # a sheet that shows another circuit is never handed out
        report["plain"] = True
        best = (0, 0, 0, best[3], _plain(spec))
    report.update(cut=sorted(cut) if best[3] else [], steps=best[3], own_net_errors=sorted(netcheck(best[4])))
    return best[4]


def _plain(spec) -> Drawing:
    """Last resort: parts in rows, every pin named. Correct, and reported as such; never a drawing to be proud of."""
    d = Sheet(spec)
    x = y = 40 * G
    low = y
    word = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}
    turn = {(0, 1): 0, (1, 0): 90, (0, -1): 180, (-1, 0): 270}
    for r in d.parts:
        d.place(r, (x, y))
        d.text[r] = ()
        b = d.body(r)
        px = snap(x + x - b[0] + 24 * G), snap(y + y - b[1] + 14 * G)
        d.place(r, px)
        b = d.body(r)
        d.text[r] = ((b[2] + 1.27, b[1] - 3.2, "left"), (b[2] + 1.27, b[1] - 1.4, "left"))
        for q in d.pins(r):
            if q.net and is_ground_net(q.net):
                d.power(q.net, q.at, turn[q.out])
            elif q.net:
                d.label(q.net, q.at, word[q.out])
        x, low = b[2] + 24 * G, max(low, b[3])
        if x > 260 * G:
            x, y = 40 * G, low + 20 * G
    return d


def _draw(spec, max_evals, report, cut=frozenset(), wide=0) -> Drawing:
    m = Model(spec)
    b = Builder(m, cut | m.walled())
    comps = components(m, b)
    comps.sort(key=lambda c: -len(c))
    svs = [Solver(m, b, c, wide) for c in comps]
    sols = [improve(sv, max_evals) for sv in svs]
    busy = defaultdict(list)                             # bus -> strokes
    # final sheet: generated symbols go into the spec the emitter reads
    sp = copy.deepcopy({**m.spec, "nets": m.whole})
    if m.strip:
        libs = dict(sp.get("_lib_symbols") or {})
        plan = {n: s.opt[n]["plan"] for s in sols for n in s.opt if "plan" in s.opt[n]}
        for p in sp["parts"]:
            if p["ref"] in plan:
                lib = "rule_layout:" + re.sub(r"[^A-Za-z0-9_.+-]", "_", f'{p.get("value") or "IC"}_{p["ref"]}')
                p["symbol"] = lib
                libs[lib] = plan[p["ref"]].block(lib)
        sp["_lib_symbols"] = libs
    d = Sheet(sp)
    m.d = d
    b.m.d = d
    ox, oy = 24.0, 30.0
    main = sols[0].box
    mid = round(oy + (main[3] - main[1]) / 2)
    x = ox
    first = [s for s in sols[1:] if set(s.at) <= set(m.conn)]       # a lone supply connector is an input: far left
    for s in [*first, sols[0], *[s for s in sols[1:] if s not in first]]:
        x0, y0, x1, y1 = s.box
        draw_solution(d, svs[sols.index(s)], s, x, round(oy - y0) if s is sols[0] else round(mid - (y0 + y1) / 2), busy)
        x = math.ceil(x + x1 - x0) + 5
    if m.bank:
        draw_bank(d, m, b, x, mid)
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m, Scene)
    name_pins(d, m, Scene)
    rails(d, m.source)
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    captions(d, m)
    report["suspect"] = [h["message"] for h in lint(m.source) if h["rule"] in ("led_reversed", "flyback_reversed", "diode_forward_across_rails")]
    report["notes_left"] = notes(d, m.source, m.facts)
    report["regions_left"] = regions(d, m.source)
    if report is not None:
        report["model"] = m
        report["sols"] = [(s.cost, s.cross, s.bends, s.vert) for s in sols]
    return d


def captions(d, m):
    """A long name over a chip was laid out without room of its own; when it lies on something it moves to a free corner."""
    for r in m.dev:
        if r not in m.strip and len(d.pins(r)) < 5:
            continue
        old = d.text[r]
        w = max(d.text_box(t, 0, 0, "left")[2] for t in (r + "A", d.parts[r].value))
        x0, y0, x1, y1 = d.body(r)
        spots = [(old[0][0], old[0][1], old[0][2])]
        spots += [(x, y, j) for y in (y0 - 3.05, y1 + 1.3) for x, j in ((x0, "left"), (x1, "right"), (x0 - 1.3, "right"), (x1 + 1.3, "left"))]
        spots += [(x0 - 1.3, y1 - 2.4, "right"), (x1 + 1.3, y1 - 2.4, "left")]
        d.text[r] = ((-1e4, -1e4, "left"), (-1e4, -1e4, "left"))
        sc = Scene(d)
        for i, (x, y, j) in enumerate(spots):
            bx = (x, y - .8, x + w, y + 2.7) if j == "left" else (x - w, y - .8, x, y + 2.7)
            if sc.clear(bx, .1 if i == 0 else .4):
                d.text[r] = ((x, y, j), (x, y + (old[1][1] - old[0][1]), j))
                break
        else:
            d.text[r] = old


def draw_bank(d, m, b, x, y):
    """Bypass parts no drawn lane or pin claims: positive over ground over negative, one column per part pair."""
    mm = Builder.mm
    pos = defaultdict(list)
    neg = defaultdict(list)
    for c, a, z in m.bank:
        (neg if z in m.neg else pos)[z if z in m.neg else a].append((c, a, z))
    pr, nr = [q for v in pos.values() for q in v], [q for v in neg.values() for q in v]
    for i in range(max(len(pr), len(nr))):
        w = 2.0
        X = x + 4
        if i < len(pr):
            c, a, z = pr[i]
            el, half = b._vpart(c, a, True, m.c(z) == "G" and i >= len(nr))
            el.draw(d, X, y - half)
            w = max(w, el.xr)
        if i < len(nr):
            c, a, z = nr[i]
            el, half = b._vpart(c, a, False, True)
            el.draw(d, X, y + half)
            w = max(w, el.xr)
            if m.c(a) == "G":
                d.wire(a, mm(X - 3, y), mm(X, y))
                d.power(a, mm(X - 3, y))
        x = math.ceil(X + w + 1)


def main(argv):
    out = Path(argv[0])
    import time
    for f in argv[1:]:
        t = time.time()
        rep = {}
        d = layout(load_spec(f), report=rep)
        t = time.time() - t
        r = verify(d, out, Path(f).stem if f.endswith(".json") else f)
        print(f, "netlist", r["netlist_ok"], "erc", r["erc_errors"], "lex", r.get("repo_lex"), r["metrics"]["counts"],
              rep.get("sols"), f"{t:.1f}s", *[f"SPEC? {q}" for q in rep.get("suspect", ())], *["PLAIN"] * bool(rep.get("plain")), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
