"""#645 arm P prototype: the agent owns the drawing, the tool owns the mechanics. Experiment code, not product.

    sheet_tool.py parts  SPEC.json                      # every symbol: size and pin offsets at rotation 0, and its nets
    sheet_tool.py draw   SPEC.json SHEET.json OUT_DIR   # write, check and render the sheet; prints the report

SHEET.json (mm, X right, Y down; every coordinate is snapped to the 1.27 mm grid; only "parts" is required):

    {"parts": {"R1": {"at": [50, 40], "rot": 90, "mirror": "x",      # rot 0/90/180/270 counter-clockwise; mirror "x"|"y"
                      "ref_at": [52, 38], "value_at": [52, 41],      # caption positions, optional
                      "text": "right"},                              # or a side for both: left|right|above|below
               "U1A": {...}, "U1E": {...}},                          # multi-unit parts are placed one unit at a time
     "nets": {"FB":  {"style": "wire"},                              # all pins joined by drawn wire
              "SDA": {"style": "label"},                             # a name at every pin, no wire between pins
              "GND": {"style": "power"},                             # a power symbol at every pin
              "SW":  {"groups": [["U1.8", "L1.1"], ["TP1.1"]]},      # wire inside a group, names between groups
              "VIN": {"name": true}},                                # also write the name on a fully wired net
     "power":  {"C1.2": {"at": [50, 60], "rot": 0}},                 # where the power symbol of that pin's group goes
     "labels": {"U1.6": {"at": [90, 40], "side": "right"}},          # where the name of that pin's group goes
     "wires":  [{"net": "FB", "pts": [[80, 40], [80, 50], [90, 50]]}],  # drawn as given; the tool joins what is left
     "flags":  [20, 180],                                            # where the PWR_FLAG row starts
     "notes":  [{"text": "3V3 buck", "at": [20, 15], "size": 2.0}],
     "boxes":  [{"at": [10, 10], "to": [120, 90]}]}

A net with no entry is "power" for supplies and grounds, "wire" when its pins are near each other, else "label".
The file is accepted as NAME.kicad_sch only when KiCad's own netlist equals the spec; otherwise it is written as
NAME.refused.kicad_sch with the reason and the coordinates. Overlaps never refuse: they are listed for the agent, and so are
the drafting faults: a small part joined by name to the part it serves, ground as text, a wire that doubles back or kinks.
"""
from __future__ import annotations

import itertools
import json
import re
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from silkrein.authoring.authoring.multi_unit_gate import expand_single_entry_multi_unit
from silkrein.core import sexpr
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.core.authoring.project_writer import build_pro
from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net
from silkrein.core.cli import find_kicad_cli
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch import emit as E
from silkrein.schematic.authoring.sch.geometry import (
    body_world_bbox,
    pin_outward_unit,
    pin_world_position,
)
from silkrein.schematic.authoring.sch.power_symbols import (
    emit_power_symbol,
    power_symbol_for,
)
from silkrein.schematic.authoring.sch.uuids import deterministic_uuid
from silkrein.schematic.authoring.sch_gd.layer1_geometry.maze_router import (
    MazeRouter,
    hop_pairs_mst,
    maze_obstacles,
)

G = 1.27
CHAR_W, TEXT_H = 1.15, 1.6      # drawn advance and height of 1.27 mm KiCad text
WIRE_REACH = 45.0               # a net with no style is wired when its pins span no more than this
SIDES = {"right": (0, "left bottom"), "left": (180, "right bottom"), "up": (90, "left bottom"), "down": (270, "right bottom")}
OUT_SIDE = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}


class Refused(ValueError):
    """The sheet file itself cannot be used (unknown pin, missing part). Nothing is drawn."""


@dataclass(frozen=True)
class Pin:
    key: str        # "U1.5"
    part: str       # sheet key, "U1" or "U1A"
    num: str
    name: str
    type: str
    net: str | None
    at: tuple
    out: tuple


def supply(net):
    return is_power_net(net) or is_ground_net(net)


def snap(p):
    return tuple(round(round(v / G) * G, 4) for v in p)


def on(p, a, b, eps=1e-3):
    """p lies on the axis-parallel segment a-b, ends included."""
    return (min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps)


def over(a, b, eps=0.1):
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps


def seg_box(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def hits(a, b, box, inset=0.05):
    s = seg_box(a, b)
    return s[2] > box[0] + inset and s[0] < box[2] - inset and s[3] > box[1] + inset and s[1] < box[3] - inset


class Netspec:
    """The spec with its symbols resolved, one entry per drawn unit."""

    def __init__(self, spec):
        spec, _warnings = expand_single_entry_multi_unit(spec)
        self.spec = spec
        circuit = parse_spec(spec, strict=False)
        self.cat = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})
        self.net_of = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
        self.parts = {}
        for p in circuit.parts:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            self.cat.ensure(lib)
            p = replace(p, symbol=lib, at_mm=(0.0, 0.0), rotation_deg=0, extra_units=())
            if not self.cat.is_multi_unit(lib):
                self.parts[p.ref] = p
                continue
            units = {int(self.cat.pin_unit(lib, q)) for q in self.cat.pin_numbers(lib)} - {0}
            for u in sorted(units):
                self.parts[f"{p.ref}{chr(64 + u)}"] = replace(p, unit=u)

    def pins(self, key, part=None) -> list[Pin]:
        p = part or self.parts[key]
        out = []
        for num in self.cat.pin_numbers(p.symbol):
            if self.cat.is_multi_unit(p.symbol) and self.cat.pin_unit(p.symbol, num) not in {0, p.unit}:
                continue
            u = pin_outward_unit(p, num, self.cat)
            at = tuple(round(v, 4) for v in pin_world_position(p, num, self.cat))
            out.append(Pin(f"{p.ref}.{num}", key, num, self.cat.pin_name(p.symbol, num), self.cat.pin_type(p.symbol, num),
                           self.net_of.get((p.ref, num)), at, (round(u[0]), round(u[1]))))
        return out


def glyph_boxes(net, at, rot):
    """[drawn symbol, its net name if one is shown]. At rotation 0 a ground points down and a supply points up."""
    ground = is_ground_net(net)
    dx, dy = {0: (0, 1), 90: (1, 0), 180: (0, -1), 270: (-1, 0)}[rot % 360]
    if not ground:
        dx, dy = -dx, -dy
    x, y = at
    hx, hy = (1.27, 0) if dx == 0 else (0, 1.27)
    fx, fy = x + dx * 2.54, y + dy * 2.54
    box = (min(x, fx) - hx, min(y, fy) - hy, max(x, fx) + hx, max(y, fy) + hy)
    if ground:
        return [box]
    w = len(net) * CHAR_W
    cx, cy = x + dx * (3.6 if dx == 0 else 3.0 + w / 2), y + dy * 3.6
    return [box, (cx - w / 2, cy - TEXT_H / 2, cx + w / 2, cy + TEXT_H / 2)]


def label_box(net, at, side):
    w, (x, y) = len(net) * CHAR_W, at
    return {"right": (x, y - TEXT_H - .4, x + w, y - .4), "left": (x - w, y - TEXT_H - .4, x, y - .4),
            "up": (x - TEXT_H - .4, y - w, x - .4, y), "down": (x - TEXT_H - .4, y, x - .4, y + w)}[side]


def text_box(s, x, y, just):
    w = len(s) * CHAR_W
    x0 = x if just == "left" else x - w if just == "right" else x - w / 2
    return x0, y - TEXT_H / 2, x0 + w, y + TEXT_H / 2


class Sheet:
    """One sheet file applied to one spec."""

    def __init__(self, ns: Netspec, sheet: dict):
        self.ns, self.sheet = ns, sheet
        self.wires, self.labels, self.powers = [], [], []       # (net, a, b) / (net, at, side) / (net, at, rot)
        self.unrouted, self.notes_to_agent = [], []
        self._place()
        self._route()

    # ---- what the agent decided ----
    def _place(self):
        given, ns = self.sheet.get("parts") or {}, self.ns
        unknown = sorted(set(given) - set(ns.parts))
        missing = sorted(set(ns.parts) - {k for k, v in given.items() if v.get("at")})
        if unknown or missing:
            why = f"parts without a position: {missing}; names the spec does not have: {unknown}"
            raise Refused(why)
        self.parts = {}
        for k, v in given.items():
            rot, mirror = int(v.get("rot", 0)) % 360, v.get("mirror")
            if rot % 90 or mirror not in (None, "x", "y"):
                why = f"{k}: rot must be 0, 90, 180 or 270 and mirror \"x\" or \"y\""
                raise Refused(why)
            self.parts[k] = replace(ns.parts[k], at_mm=snap(v["at"]), rotation_deg=rot, mirror=mirror)
        self.pins = {q.key: q for k in self.parts for q in ns.pins(k, self.parts[k])}
        self.bodies = {k: body_world_bbox(p, p.symbol, ns.cat) for k, p in self.parts.items()}
        self.by_net = defaultdict(list)
        for q in self.pins.values():
            if q.net:
                self.by_net[q.net].append(q.key)
        nets = {n["name"] for n in ns.spec["nets"]}
        named = set(self.sheet.get("nets") or {}) | {w["net"] for w in self.sheet.get("wires") or []}
        pins = set(self.sheet.get("power") or {}) | set(self.sheet.get("labels") or {})
        bad = sorted(named - nets) + sorted(pins - set(self.pins))
        if bad:
            why = f"no such net or pin: {bad}"
            raise Refused(why)

    def _groups(self, net):
        """(groups of pin keys, style) of one net: the agent's choice, else a plain default that is reported."""
        cfg, keys = (self.sheet.get("nets") or {}).get(net) or {}, self.by_net[net]
        if cfg.get("groups"):
            given = [list(g) for g in cfg["groups"]]
            seen = [k for g in given for k in g]
            wrong = sorted(set(seen) - set(keys)) + sorted(k for k in set(seen) if seen.count(k) > 1)
            if wrong:
                why = f"net {net}: groups name pins that are not on it, or twice: {wrong}"
                raise Refused(why)
            style = cfg.get("style") or ("power" if supply(net) else "label")
            return self._stacked(given + [[k] for k in keys if k not in seen]), style
        style = cfg.get("style")
        if style not in (None, "wire", "label", "power"):
            why = f"net {net}: style must be wire, label or power"
            raise Refused(why)
        if style is None:
            if supply(net):
                style = "power"
            else:
                xs, ys = zip(*(self.pins[k].at for k in keys), strict=True)
                style = "wire" if max(xs) - min(xs) + max(ys) - min(ys) <= WIRE_REACH else "label"
        return ([list(keys)] if style == "wire" else self._stacked([[k] for k in keys])), style

    def _stacked(self, groups):
        """Pins drawn on the same point (a connector's ground pins) are one connection already."""
        at = {}
        for g in groups:
            at.setdefault(self.pins[g[0]].at if len(g) == 1 else tuple(g), []).extend(g)
        return list(at.values())

    # ---- the mechanics ----
    def _obstacles(self, net):
        foreign = [q for q in self.pins.values() if q.net != net]
        return maze_obstacles(list(self.bodies.values()), [q.at for q in foreign],
                              {(round(q.at[0], 3), round(q.at[1], 3)): q.out for q in foreign}, self.keep.get(net, []))

    def _wire(self, net, pts):
        for a, b in itertools.pairwise(pts):
            a, b = tuple(round(v, 4) for v in a), tuple(round(v, 4) for v in b)
            if a != b:
                self.wires.append((net, a, b))

    def _join(self, net, a, b, esc_a=None, esc_b=None, what=""):
        r = self.router.route(a, b, self._obstacles(net), foreign_segs=[(p, q, n) for n, p, q in self.wires], net=net,
                              esc_a=esc_a, esc_b=esc_b)
        touch = self._touches(net, r.points)
        if touch:
            self.unrouted.append({"net": net, "from": list(a), "to": list(b), "what": what, "blocked_by": touch[:4]})
            return False
        self._wire(net, r.points)
        if not r.clear:
            self.notes_to_agent.append({"net": net, "what": "wire had to cross a symbol", "from": list(a), "to": list(b)})
        return True

    def _touches(self, net, pts):
        """What a polyline of `net` would short to: other nets' pins, and wires it meets other than by crossing."""
        out = []
        for a, b in itertools.pairwise(pts):
            out += [q.key for q in self.pins.values() if q.net != net and on(q.at, a, b)]
            for n, c, d in self.wires:
                if n != net and (on(c, a, b) or on(d, a, b) or on(a, c, d) or on(b, c, d)):
                    out.append(f"{n} wire at {list(c)}-{list(d)}")
        return sorted(set(out))

    def _islands(self, net, pts):
        """Points of a net already joined by the agent's own wires, as sets of points."""
        segs = [(a, b) for n, a, b in self.wires if n == net]
        items = [{p} for p in dict.fromkeys([*pts, *(p for s in segs for p in s)])]

        def merge(p, q):
            i = next(s for s in items if p in s)
            j = next(s for s in items if q in s)
            if i is not j:
                i |= j
                items.remove(j)
        for a, b in segs:
            merge(a, b)
            for p in [p for s in items for p in s]:
                if on(p, a, b):
                    merge(p, a)
        return items

    def _route(self):
        self.router, self.keep = MazeRouter(), {}
        for w in self.sheet.get("wires") or []:
            pts = [snap(p) for p in w["pts"]]
            for a, b in itertools.pairwise(pts):
                if a[0] != b[0] and a[1] != b[1]:
                    why = f"net {w['net']}: diagonal wire {list(a)} to {list(b)}"
                    raise Refused(why)
            self._wire(w["net"], pts)
        plan = {n: self._groups(n) for n in self.by_net}
        ends = [self._terminal(n, g, s, len(gs)) for n, (gs, s) in plan.items() for g in gs]
        jobs = []
        for (net, group, attach) in ends:
            pts = [self.pins[k].at for k in group] + ([attach] if attach else [])
            if len(pts) > 1:
                span = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(pts))
                jobs.append((span, net, group, pts))
        for _span, net, group, pts in sorted(jobs, key=lambda j: (j[0], j[1])):
            esc = {self.pins[k].at: self.pins[k].out for k in group}
            isl = self._islands(net, pts)
            reps = [next((p for p in pts if p in s), None) for s in isl]
            near = [sorted(s) for s, r in zip(isl, reps, strict=True) if r is not None]
            reps = [r for r in reps if r is not None]
            for i, j in hop_pairs_mst(reps):
                a, b = min(((p, q) for p in near[i] for q in near[j]),
                           key=lambda t: abs(t[0][0] - t[1][0]) + abs(t[0][1] - t[1][1]))
                self._join(net, a, b, esc.get(a), esc.get(b), what="+".join(group[:4]))

    def _terminal(self, net, group, style, n_groups):
        """Put the power symbol or the name of one group; returns (net, group, point the group must reach)."""
        pins = [self.pins[k] for k in group]
        if style == "power":
            cfg = next((self.sheet["power"][k] for k in group if k in (self.sheet.get("power") or {})), None)
            ground = is_ground_net(net)
            q = max(pins, key=lambda p: p.at[1] if ground else -p.at[1])
            at, rot = self._stub(q), 0
            if q.out == ((0, -1) if ground else (0, 1)):
                rot = 180                                   # a supply pin on the wrong side: point away from the body
            if cfg:
                at, rot = snap(cfg["at"]), int(cfg.get("rot", 0)) % 360
            self.powers.append((net, at, rot))
            self._reserve(net, glyph_boxes(net, at, rot)[0])
            return net, group, at
        cfg = next((self.sheet["labels"][k] for k in group if k in (self.sheet.get("labels") or {})), None)
        want = n_groups > 1 or style == "label" or ((self.sheet.get("nets") or {}).get(net) or {}).get("name") or cfg
        if not want:
            return net, group, None
        q = next((p for p in pins if p.out[0]), pins[0])
        at, side = self._stub(q), OUT_SIDE[q.out]
        if cfg:
            at, side = snap(cfg["at"]), cfg.get("side", side)
        self.labels.append((net, at, side))
        return net, group, at

    def _reserve(self, net, box):
        for n in self.by_net:
            if n != net:
                self.keep.setdefault(n, []).append(box)

    @staticmethod
    def _stub(q):
        return round(q.at[0] + 2 * G * q.out[0], 4), round(q.at[1] + 2 * G * q.out[1], 4)

    # ---- captions, flags, extent ----
    def captions(self, k):
        cfg, p, (x0, y0, x1, y1) = self.sheet["parts"][k], self.parts[k], self.bodies[k]
        pins = [q for q in self.pins.values() if q.part == k]
        lying = len(pins) == 2 and all(q.out[0] for q in pins)
        side = cfg.get("text") or ("split" if lying else "right" if len(pins) <= 3 and not any(q.out == (1, 0) for q in pins) else "above")
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        ref, val = {"right": ((x1 + G, cy - 1, "left"), (x1 + G, cy + 1, "left")),
                    "left": ((x0 - G, cy - 1, "right"), (x0 - G, cy + 1, "right")),
                    "above": ((cx, y0 - 3.2, "center"), (cx, y0 - 1.3, "center")),
                    "below": ((cx, y1 + 1.4, "center"), (cx, y1 + 3.3, "center")),
                    "split": ((cx, y0 - 1.4, "center"), (cx, y1 + 1.4, "center"))}[side]
        if side == "above" and any(q.out == (0, -1) for q in pins):
            x = max(q.at[0] for q in pins if q.out == (0, -1)) + 2
            ref, val = (x, ref[1], "left"), (x, val[1], "left")
        if cfg.get("ref_at"):
            ref = (*cfg["ref_at"], "left")
        if cfg.get("value_at"):
            val = (*cfg["value_at"], "left")
        return (ref, p.ref + (chr(64 + p.unit) if k != p.ref else "")), (val, p.value)

    def flags(self):
        """Nets with a supply-input pin or a power symbol and nothing that drives them: KiCad wants a PWR_FLAG on each."""
        need = []
        for net, keys in self.by_net.items():
            types = {self.pins[k].type for k in keys}
            if ("power_in" in types or any(n == net for n, *_ in self.powers)) and "power_out" not in types:
                need.append(net)
        if not need:
            return []
        x0, _y0, _x1, y1 = self.extent()
        x, y = snap(self.sheet.get("flags") or (x0 + 5.08, y1 + 12.7))
        return [(n, (round(x + i * 15.24, 4), y)) for i, n in enumerate(sorted(need))]

    def extent(self):
        boxes = [*self.bodies.values(), *(seg_box(a, b) for _n, a, b in self.wires),
                 *(b for n, at, r in self.powers for b in glyph_boxes(n, at, r)),
                 *(label_box(*lb) for lb in self.labels),
                 *((*t["at"], t["at"][0] + 1, t["at"][1] + 1) for t in self.sheet.get("notes") or []),
                 *((*b["at"], *b["to"]) for b in self.sheet.get("boxes") or [])]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

    # ---- checks ----
    def shorts(self):
        out = []
        for i, (n, a, b) in enumerate(self.wires):
            out += [{"what": f"{n} wire runs over pin {q.key} ({q.net or 'unconnected'})", "at": list(q.at)}
                    for q in self.pins.values() if q.net != n and on(q.at, a, b)]
            for m, c, d in self.wires[i + 1:]:
                p = next((p for p, s in ((c, (a, b)), (d, (a, b)), (a, (c, d)), (b, (c, d))) if on(p, *s)), None)
                if m != n and p:
                    out.append({"what": f"{n} wire touches {m} wire", "at": list(p)})
        for kind, items in (("power symbol", self.powers), ("name", self.labels)):
            for n, at, _x in items:
                out += [{"what": f"{n} {kind} sits on {m} wire", "at": list(at)} for m, a, b in self.wires if m != n and on(at, a, b)]
                out += [{"what": f"{n} {kind} sits on pin {q.key} ({q.net})", "at": list(at)}
                        for q in self.pins.values() if q.net != n and q.at == at]
        return out

    def overlaps(self):
        """Everything drawn on something else, with the place. An estimate of the ink, good to about a millimetre."""
        texts = [(f"{s} text", text_box(s, *at), k) for k in self.parts for at, s in self.captions(k) if s]
        texts += [(f"{n} name", label_box(n, at, s), None) for n, at, s in self.labels]
        texts += [(f"note '{t['text'][:20]}'", (t["at"][0], t["at"][1] - 1, t["at"][0] + len(t["text"]) * .9 * t.get("size", 1.27),
                                             t["at"][1] + 1), None) for t in self.sheet.get("notes") or []]
        shapes = [(f"{n} power symbol", bx, None) for n, at, r in self.powers for bx in glyph_boxes(n, at, r)]
        bodies = [(k, bx, k) for k, bx in self.bodies.items()]
        out = []

        def add(kind, a, b, box):
            out.append({"kind": kind, "a": a, "b": b, "at": [round((box[0] + box[2]) / 2, 1), round((box[1] + box[3]) / 2, 1)]})
        for i, (a, x, _o) in enumerate(bodies):
            for b, y, _p in bodies[i + 1:]:
                if over(x, y):
                    add("symbol on symbol", a, b, y)
        for i, (a, x, _o) in enumerate(texts):
            for b, y, _p in texts[i + 1:]:
                if over(x, y):
                    add("text on text", a, b, y)
            for b, y, _p in bodies:
                if over(x, y):
                    add("text on symbol", a, b, x)
            for b, y, _p in shapes:
                if over(x, y):
                    add("text on power symbol", a, b, x)
            for n, p, q in self.wires:
                if hits(p, q, x) and a != f"{n} name":
                    add("wire through text", n, a, x)
        for i, (a, x, _o) in enumerate(shapes):
            for b, y, _p in shapes[i + 1:]:
                if a != b and over(x, y):
                    add("power symbol on power symbol", a, b, y)
            for b, y, _p in bodies:
                if over(x, y):
                    add("power symbol on symbol", a, b, x)
        for n, p, q in self.wires:
            for b, y, _p in bodies:
                if hits(p, q, y, .2):
                    add("wire through symbol", n, b, seg_box(p, q))
        return out

    def crossings(self):
        n = 0
        for i, (m, a, b) in enumerate(self.wires):
            for k, c, d in self.wires[i + 1:]:
                if m != k and (a[0] == b[0]) != (c[0] == d[0]):
                    v, h = ((a, b), (c, d)) if a[0] == b[0] else ((c, d), (a, b))
                    n += on((v[0][0], h[0][1]), *v) and on((v[0][0], h[0][1]), *h)
        return n

    # ---- the file ----
    def junctions(self, wires):
        ends, by = defaultdict(int), defaultdict(list)
        for n, a, b in wires:
            ends[a] += 1
            ends[b] += 1
            by[n].append((a, b))
        for q in self.pins.values():
            ends[q.at] += 1
        for _n, at, _r in self.powers:
            ends[at] += 1
        out = set()
        for n, segs in by.items():
            pts = {p for s in segs for p in s} | {self.pins[k].at for k in self.by_net[n]} | {at for m, at, _r in self.powers if m == n}
            for p in pts:
                through = sum(p not in s and on(p, *s) for s in segs)
                if ends[p] + 2 * through >= 3 and any(on(p, *s) for s in segs):
                    out.add(p)
        return sorted(out)

    def text(self):
        cat, su = self.ns.cat, deterministic_uuid("sheet_tool/sheet")
        wires, powers, labels, flags = list(self.wires), list(self.powers), list(self.labels), self.flags()
        for n, at in flags:
            end = (round(at[0] + 5.08, 4), at[1])
            wires.append((n, at, end))
            if any(m == n for m, *_ in powers):
                powers.append((n, at, 0))
            else:
                labels.append((n, at, "left"))
        lib = {n: power_symbol_for(n) or ("power:GND" if is_ground_net(n) else "power:VCC") for n, *_ in powers}
        for name in {*lib.values(), *(["power:PWR_FLAG"] if flags else [])}:
            cat.ensure(name)
        _x0, _y0, x1, y1 = self.extent()
        paper = next((n for n, w, h in (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))
                      if x1 + 10 < w and y1 + 30 < h), "A0")
        out = ["(kicad_sch", "\t(version 20250114)", '\t(generator "sheet_tool")', '\t(generator_version "0.1")',
               f'\t(uuid "{su}")', f'\t(paper "{paper}")', "\t(lib_symbols", *cat.all_blocks(), "\t)"]
        for i, b in enumerate(self.sheet.get("boxes") or []):
            out.append(f"\t(rectangle (start {b['at'][0]} {b['at'][1]}) (end {b['to'][0]} {b['to'][1]}) (stroke (width 0.15) (type dash)) "
                       f'(fill (type none)) (uuid "{deterministic_uuid(f"box/{i}")}"))')
        for i, t in enumerate(self.sheet.get("notes") or []):
            z = t.get("size", 1.27)
            out.append(f"\t(text \"{sexpr.escape(t['text'])}\" (exclude_from_sim no) (at {t['at'][0]} {t['at'][1]} 0) "
                       f'(effects (font (size {z} {z})) (justify left)) (uuid "{deterministic_uuid(f"note/{i}")}"))')
        out += [E.emit_junction(p, deterministic_uuid(f"j/{p}")) for p in self.junctions(wires)]
        out += [E.emit_no_connect(q.at, deterministic_uuid(f"nc/{q.key}")) for q in self.pins.values()
                if q.net is None and q.type != "no_connect"]
        out += [E.emit_wire_segment(a, b, deterministic_uuid(f"w/{i}")) for i, (_n, a, b) in enumerate(wires)]
        out += [E.emit_label(n, at, deterministic_uuid(f"l/{i}"), justify=SIDES[s][1], rotation_deg=SIDES[s][0])
                for i, (n, at, s) in enumerate(labels)]
        out += [emit_power_symbol(lib[n], n, at, r, deterministic_uuid(f"p/{i}"), su, f"p{i}") for i, (n, at, r) in enumerate(powers)]
        out += [emit_power_symbol("power:PWR_FLAG", n, (round(at[0] + 5.08, 4), at[1]), 0, deterministic_uuid(f"f/{i}"), su, f"f{i}")
                for i, (n, at) in enumerate(flags)]
        for k, p in self.parts.items():
            (ref, _r), (val, _v) = self.captions(k)
            out.append(E.emit_part_symbol(p, su, cat, prop_overrides=(ref, val), horizontal_fields=True).replace(" (justify center)", ""))
        return "\n".join([*out, "\t(sheet_instances", '\t\t(path "/" (page "1"))', "\t)", ")"]) + "\n"


def erc(sch: Path):
    j = sch.with_suffix(".erc.json")
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-all", "-o", str(j), str(sch)],
                   capture_output=True, check=False)
    found = [v for s in json.loads(j.read_text())["sheets"] for v in s["violations"]]
    return [{"severity": v["severity"], "type": v["type"], "items": [i["description"] for i in v["items"]][:3]} for v in found]


def render(sch: Path, png: Path, box, px_per_mm=6.0):
    """The sheet cropped to `box`, with a millimetre ruler on the top and left edge so a position can be read off."""
    from PIL import Image, ImageDraw
    d = png.parent / "_svg"
    subprocess.run([find_kicad_cli(), "sch", "export", "svg", "-e", "-n", "-o", str(d), str(sch)], capture_output=True, check=True)
    svg = (d / f"{sch.stem}.svg").read_text()
    x0, y0, x1, y1 = box[0] - 6, box[1] - 6, box[2] + 6, box[3] + 6
    k = min(px_per_mm, 3400 / (x1 - x0), 2400 / (y1 - y0))
    head = f'width="{(x1 - x0) * k:.0f}" height="{(y1 - y0) * k:.0f}" viewBox="{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f}"'
    svg = re.sub(r'width="[^"]*" height="[^"]*" viewBox="[^"]*"', head, svg, count=1)
    (d / "crop.svg").write_text(svg)
    subprocess.run(["rsvg-convert", "-b", "#f5f4ef", "-o", str(png), str(d / "crop.svg")], check=True)
    im = Image.open(png).convert("RGB")
    dr = ImageDraw.Draw(im)
    for v in range(int(x0 // 10 + 1) * 10, int(x1), 10):
        dr.line([((v - x0) * k, 0), ((v - x0) * k, 9 if v % 50 else 16)], fill="#c02020", width=2)
        if v % 20 == 0:
            dr.text(((v - x0) * k + 3, 2), str(v), fill="#c02020")
    for v in range(int(y0 // 10 + 1) * 10, int(y1), 10):
        dr.line([(0, (v - y0) * k), (9 if v % 50 else 16, (v - y0) * k)], fill="#c02020", width=2)
        if v % 20 == 0:
            dr.text((2, (v - y0) * k + 2), str(v), fill="#c02020")
    im.save(png)


def drafting_faults(sch: Path, spec: dict) -> dict:
    """What the owner's drafting rules find on the written sheet. They live in experiments/rule_layout (#366, #673); without
    them the report says so, because "not checked" must not read as "no fault"."""
    try:
        import owner_rules
        import owner_rules_support
    except ImportError as e:
        return {"checked": False, "why": f"the rule files are not on the path: {e}"}
    rows = {k: r for m in (owner_rules, owner_rules_support) for k, r in m.check(sch, spec).items() if k in m.RULES}
    return {"checked": True, "found": [{"rule": k, **f} for k, r in rows.items() for f in r.get("findings", [])],
            "not_judged": {k: r["why"] for k, r in rows.items() if not r["checked"]}}


def draw(spec: dict, sheet: dict, out: Path, name: str) -> dict:
    t0, out = time.time(), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    s = Sheet(Netspec(spec), sheet)
    sch = out / f"{name}.kicad_sch"
    refused = out / f"{name}.refused.kicad_sch"
    for f in (sch, refused):
        f.unlink(missing_ok=True)
    text, shorts = s.text(), s.shorts()
    t1 = time.time()
    build_pro(out / f"{name}.kicad_pro", sheet_uuid=deterministic_uuid("sheet_tool/sheet"), project_name=name)
    sch.write_text(text)
    x0, y0, x1, y1 = s.extent()
    box = (x0, y0, x1, max([y1, *(at[1] + 5 for _n, at in s.flags())]))
    with ThreadPoolExecutor(3) as ex:
        nets = ex.submit(check_netlist_partition, sch, [(n["name"], n["nodes"]) for n in spec["nets"]])
        ercs, png = ex.submit(erc, sch), ex.submit(render, sch, out / f"{name}.png", box)
        nets, ercs = nets.result(), ercs.result()
        png.result()
    drawn_names = {n for n, *_ in s.labels} | {n for n, *_ in s.powers}
    ok = bool(nets.get("checked") and nets.get("ok") and not shorts)
    if not ok:
        sch.replace(refused)
    r = {"accepted": ok, "file": str(sch if ok else refused), "png": str(out / f"{name}.png"),
         "shorts": shorts, "not_joined": s.unrouted, "netlist": nets,
         "erc_errors": [v for v in ercs if v["severity"] == "error"],
         "erc_warnings": sorted({v["type"] for v in ercs if v["severity"] == "warning"}),
         "drafting_faults": drafting_faults(sch if ok else refused, spec),
         "overlaps": s.overlaps(), "crossings": s.crossings(), "remarks": s.notes_to_agent,
         "nets_drawn_as": {n: s._groups(n)[1] for n in s.by_net}, "nets_without_a_name": sorted(set(s.by_net) - drawn_names),
         "sheet_mm": [round(v, 1) for v in s.extent()],
         "seconds": {"draw": round(t1 - t0, 2), "kicad": round(time.time() - t1, 2)}}
    (out / f"{name}.report.json").write_text(json.dumps(r, indent=1))
    return r


def parts_table(spec: dict) -> str:
    ns, rows = Netspec(spec), []
    for k, p in ns.parts.items():
        x0, y0, x1, y1 = body_world_bbox(p, p.symbol, ns.cat)
        rows.append(f"{k}  {p.value}  body x {x0:.1f}..{x1:.1f}  y {y0:.1f}..{y1:.1f}")
        rows += [f"    {q.key} {q.name} at ({q.at[0]:g}, {q.at[1]:g}) {OUT_SIDE[q.out]}  net {q.net or '-'}" for q in ns.pins(k)]
    return "\n".join(rows)


def main(argv):
    spec = json.loads(Path(argv[1]).read_text())
    if argv[0] == "parts":
        print(parts_table(spec))
        return 0
    try:
        r = draw(spec, json.loads(Path(argv[2]).read_text()), Path(argv[3]), Path(argv[1]).name.split(".")[0])
    except Refused as e:
        print(json.dumps({"accepted": False, "sheet_file_error": str(e)}, indent=1))
        return 2
    print(json.dumps({k: v for k, v in r.items() if k != "nets_drawn_as"}, indent=1))
    return 0 if r["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
