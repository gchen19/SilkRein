"""Shared bench for the rule-layout experiments: a drawing that a layout algorithm fills in, one emitter,
one verifier. An algorithm decides WHERE and HOW; everything electrical is checked against the spec here.

    from kit import Drawing, load_spec, verify
    d = Drawing(spec)                      # resolves symbols; d.pins(ref) -> pin geometry at the current pose
    d.place("U1", (100, 80)); d.place("R1", (80, 80), rot=90)
    d.wire("FB", (x1, y1), (x2, y2), ...)  # orthogonal polyline of one net (mm, 1.27 grid)
    d.power("GND", (x, y), rot=0)          # rail glyph with its pin at (x, y); ground points down at rot 0
    d.label("FB", (x, y), side="right")    # text grows towards `side` from the connection point
    r = verify(d, out_dir, "name")         # .kicad_sch + netlist partition + ERC + scorer + metrics + PNG
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "kicad_mcp"))

from silkroute.core import sexpr  # noqa: E402
from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net  # noqa: E402
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for  # noqa: E402
from silkroute.parts.authoring.pcb.spec_parse import parse_spec  # noqa: E402
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog  # noqa: E402
from silkroute.schematic.authoring.sch import emit as E  # noqa: E402
from silkroute.schematic.authoring.sch.geometry import (  # noqa: E402
    body_world_bbox,
    pin_outward_unit,
    pin_world_position,
)
from silkroute.schematic.authoring.sch.power_symbols import (  # noqa: E402
    emit_power_symbol,
    power_symbol_for,
)
from silkroute.schematic.authoring.sch.uuids import deterministic_uuid  # noqa: E402

G = 1.27
CORPUS = REPO / "kicad_mcp/tests/datasets/hand_authored_references"
CHAR_W, TEXT_H = 1.15, 1.6            # drawn advance / line height of 1.27 mm KiCad text


def load_spec(name: str) -> dict:
    p = Path(name)
    return json.loads((p if p.suffix == ".json" else CORPUS / name / "spec.json").read_text())


def snap(v: float) -> float:
    return round(round(v / G) * G, 4)


def _golden_symbol(lib: str) -> str:
    for f in sorted((REPO / "kicad_mcp/tests/goldens/sch_gd_emit").glob("*.canon.sch")):
        t = f.read_text()
        i = t.find(f'(symbol "{lib}"')
        if 0 <= i < t.find("(lib_id"):
            depth = 0
            for j in range(i, len(t)):
                depth += {"(": 1, ")": -1}.get(t[j], 0)
                if depth == 0:
                    return "\t\t" + t[i:j + 1]
    raise LookupError(lib)


@dataclass(frozen=True)
class Pin:
    ref: str
    num: str
    name: str
    type: str
    net: str | None
    at: tuple[float, float]          # connection point, sheet mm (Y down)
    out: tuple[int, int]             # unit vector away from the body


@dataclass
class Drawing:
    spec: dict
    wires: list = field(default_factory=list)      # (net, a, b)
    labels: list = field(default_factory=list)     # (net, at, side)
    powers: list = field(default_factory=list)     # (net, at, rot)
    text: dict = field(default_factory=dict)       # ref -> ((x, y, justify), (x, y, justify)) ref/value override
    notes: list = field(default_factory=list)      # (text, at) plain sheet text
    synth: bool = False                            # role-sided box symbols for ICs the catalog draws as a strip
    regions: list = field(default_factory=list)    # (title, (x0, y0, x1, y1)) dashed outline round a part of the board
    buses: list = field(default_factory=list)      # (members, points, label point, label side)
    bus_entries: list = field(default_factory=list)  # (at, (dx, dy)): wire end -> bus, a 2.54 mm diagonal

    def __post_init__(self):
        if self.synth:
            from silkroute.schematic.authoring.sch_gd.ic_symbol_synth import synthesize_ic_symbols
            self.spec = synthesize_ic_symbols(self.spec)
        self.circuit = parse_spec(self.spec, strict=False)
        self.cat = SymbolCatalog(preloaded=self.spec.get("_lib_symbols") or {})
        self.parts, self.net_of, self.placed = {}, {}, set()
        for p in self.circuit.parts:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            try:
                self.cat.ensure(lib)
            except LookupError:                 # vendor symbol: only the committed golden sheet embeds it
                self.cat = SymbolCatalog(preloaded={**self.cat._preloaded, lib: _golden_symbol(lib)})
                self.cat.ensure(lib)
            self.parts[p.ref] = replace(p, symbol=lib, at_mm=(0.0, 0.0), rotation_deg=0)
        from silkroute.schematic.authoring.sch_gd._util import _assign_extra_units
        _assign_extra_units(self.parts, self.circuit, self.cat)      # op-amp gate + its shared supply unit
        self._supply_units()
        for n in self.spec["nets"]:
            for ref, pad in n["nodes"]:
                self.net_of[(ref, str(pad))] = n["name"]

    def _supply_units(self):
        """A unit that holds supply pins is always on the sheet, also when the spec leaves them open: ERC asks for it."""
        for ref, p in self.parts.items():
            if not self.cat.is_multi_unit(p.symbol):
                continue
            have = {int(getattr(p, "unit", 1) or 1), *map(int, getattr(p, "extra_units", ()) or ())}
            need = {int(self.cat.pin_unit(p.symbol, q)) for q in self.cat.pin_numbers(p.symbol) if self.cat.pin_type(p.symbol, q) == "power_in"}
            if need - have - {0}:
                self.parts[ref] = replace(p, extra_units=tuple(sorted((have | need) - {0, int(getattr(p, "unit", 1) or 1)})))

    # --- queries ---
    def place(self, ref, at, rot=0, mirror=None):
        """Symbol origin at `at` (snapped), rot in {0, 90, 180, 270} (KiCad CCW), mirror None | "x" | "y"."""
        self.parts[ref] = replace(self.parts[ref], at_mm=(snap(at[0]), snap(at[1])), rotation_deg=rot, mirror=mirror)
        self.placed.add(ref)

    def pins(self, ref) -> list[Pin]:
        p, out = self.parts[ref], []
        units = {int(getattr(p, "unit", 1) or 1), *map(int, getattr(p, "extra_units", ()) or ())}
        for num in self.cat.pin_numbers(p.symbol):
            if self.cat.is_multi_unit(p.symbol) and self.cat.pin_unit(p.symbol, num) not in units | {0}:
                continue
            x, y = pin_world_position(p, num, self.cat)
            u = pin_outward_unit(p, num, self.cat)
            out.append(Pin(ref, num, self.cat.pin_name(p.symbol, num), self.cat.pin_type(p.symbol, num),
                           self.net_of.get((ref, num)), (round(x, 4), round(y, 4)), (round(u[0]), round(u[1]))))
        return out

    def pin(self, ref, num) -> Pin:
        return next(q for q in self.pins(ref) if q.num == str(num))

    def body(self, ref):
        return body_world_bbox(self.parts[ref], self.parts[ref].symbol, self.cat)

    @staticmethod
    def is_ground(net):
        return is_ground_net(net)

    @staticmethod
    def is_rail(net):
        return is_power_net(net) and not is_ground_net(net)

    # --- drawing ---
    def wire(self, net, *pts):
        for a, b in zip(pts, pts[1:]):
            a, b = tuple(round(v, 4) for v in a), tuple(round(v, 4) for v in b)
            if a == b:
                continue
            if a[0] != b[0] and a[1] != b[1]:
                raise ValueError(f"diagonal wire on {net}: {a} -> {b}")
            self.wires.append((net, a, b))

    def label(self, net, at, side="right"):
        self.labels.append((net, tuple(at), side))

    def power(self, net, at, rot=0):
        self.powers.append((net, tuple(at), rot))

    def note(self, text, at):
        """Plain sheet text, left-justified at `at`; "\\n" breaks a line."""
        self.notes.append((text, (snap(at[0]), snap(at[1]))))

    def region(self, title, box):
        self.regions.append((title, tuple(snap(v) for v in box)))

    def bus(self, members, *pts, label_at=None, side="right"):
        """Bus carrying the nets `members`. Every member still needs a net label on its own wire: that is what connects."""
        for a, b in zip(pts, pts[1:]):
            if a[0] != b[0] and a[1] != b[1]:
                raise ValueError(f"diagonal bus: {a} -> {b}")
        self.buses.append((tuple(members), tuple(pts), label_at or pts[0], side))

    def bus_entry(self, at, toward):
        """Diagonal from the wire end `at` to the bus at `at` + 2.54 mm * `toward` (each component +1 or -1)."""
        self.bus_entries.append((tuple(at), (toward[0] * 2.54, toward[1] * 2.54)))

    @staticmethod
    def bus_name(members):
        m = [re.fullmatch(r"(.*?)(\d+)", n) for n in members]
        if all(m) and len({k[1] for k in m}) == 1:
            i = sorted(int(k[2]) for k in m)
            if i == list(range(i[0], i[-1] + 1)) and all(str(int(k[2])) == k[2] for k in m):
                return f"{m[0][1]}[{i[0]}..{i[-1]}]"
        return "{" + " ".join(members) + "}"

    def note_box(self, text, at):
        ls = text.split("\n")
        h = len(ls) * 2.1
        return (at[0], at[1] - h / 2, at[0] + max(map(len, ls)) * CHAR_W, at[1] + h / 2)

    # --- text boxes used by the emitter and the metrics ---
    def captions(self, ref):
        """((x, y, justify) of Reference, (x, y, justify) of Value)."""
        if ref in self.text:
            return self.text[ref]
        x0, y0, x1, y1 = self.body(ref)
        outs = {q.out for q in self.pins(ref)}
        cy, cx = (y0 + y1) / 2, (x0 + x1) / 2
        if len(self.pins(ref)) == 2 and outs <= {(1, 0), (-1, 0)}:      # lying part: above / below
            return (cx, y0 - 1.4, ""), (cx, y1 + 1.4, "")
        if len(self.pins(ref)) <= 3:                                        # standing part: stacked right
            return (x1 + 1.27, cy - 1.0, "left"), (x1 + 1.27, cy + 1.0, "left")
        top = [q.at[0] for q in self.pins(ref) if q.out == (0, -1)]
        x = max(top) + 2.0 if top else x0                                   # IC: above the body, clear of top pins
        return (x, y0 - 3.0, "left"), (x, y0 - 1.2, "left")

    @staticmethod
    def text_box(s, x, y, just):
        w = len(s) * CHAR_W
        x0 = x if just == "left" else x - w if just == "right" else x - w / 2
        return (x0, y - TEXT_H / 2, x0 + w, y + TEXT_H / 2)

    def label_box(self, net, at, side):
        w, (x, y) = len(net) * CHAR_W, at
        return {"right": (x, y - TEXT_H - .4, x + w, y - .4), "left": (x - w, y - TEXT_H - .4, x, y - .4),
                "up": (x - TEXT_H - .4, y - w, x - .4, y), "down": (x - TEXT_H - .4, y, x - .4, y + w)}[side]

    @staticmethod
    def glyph_boxes(net, at, rot):
        """Drawn box of a rail glyph and of its net name (ground shows no name). rot 0: rail up, ground down."""
        g = is_ground_net(net)
        dx, dy = {0: (0, 1), 90: (1, 0), 180: (0, -1), 270: (-1, 0)}[rot % 360]
        if not g:
            dx, dy = -dx, -dy
        x, y = at
        far = (x + dx * 2.54, y + dy * 2.54)
        hx, hy = (1.27, 0) if dx == 0 else (0, 1.27)
        box = (min(x, far[0]) - hx, min(y, far[1]) - hy, max(x, far[0]) + hx, max(y, far[1]) + hy)
        if g:
            return [box]
        w = len(net) * CHAR_W
        c = (x + dx * (3.6 if dx == 0 else 3.0 + w / 2), y + dy * 3.6)
        return [box, (c[0] - w / 2, c[1] - TEXT_H / 2, c[0] + w / 2, c[1] + TEXT_H / 2)]

    def junctions(self):
        ends, segs = defaultdict(int), defaultdict(list)
        for n, a, b in self.wires:
            ends[a] += 1
            ends[b] += 1
            segs[n].append((a, b))
        for r in self.parts:
            for q in self.pins(r):
                ends[q.at] += 1
        for _n, at, _r in self.powers:
            ends[at] += 1
        out = set()
        for n, ss in segs.items():
            for p in {p for s in ss for p in s} | {q.at for r in self.parts for q in self.pins(r) if q.net == n}:
                through = sum(1 for a, b in ss if p not in (a, b) and _on(p, a, b))
                if ends[p] + 2 * through >= 3 and any(p in s or _on(p, *s) for s in ss):
                    out.add(p)
        return sorted(out)

    # --- emission ---
    def emit(self, flags=()) -> str:
        su = deterministic_uuid("rule_layout/sheet")
        wires, powers, labels = list(self.wires), list(self.powers), list(self.labels)
        flag_at = []
        if flags:
            x0, y0, _x1, y1 = self.extent()
            for i, n in enumerate(flags):
                a = (snap(x0 + 5.08 + i * 15.24), snap(y1 + 15.24))
                b = (a[0] + 5.08, a[1])
                wires.append((n, a, b))
                flag_at.append((n, b))
                if any(m == n for m, *_ in powers):
                    powers.append((n, a, 0))
                else:
                    labels.append((n, a, "left"))
        for n, *_ in powers:
            self.cat.ensure(power_symbol_for(n) or ("power:GND" if is_ground_net(n) else "power:VCC"))
        if flag_at:
            self.cat.ensure("power:PWR_FLAG")
        x0, y0, x1, y1 = self.extent()
        w, h = x1 - x0 + 40, y1 - y0 + 60
        paper = next((n for n, W, H in (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))
                      if w < W and h < H), "A0")
        out = ["(kicad_sch", "\t(version 20250114)", '\t(generator "rule_layout")', '\t(generator_version "0.1")',
               f'\t(uuid "{su}")', f'\t(paper "{paper}")', "\t(lib_symbols", *self.cat.all_blocks(), "\t)"]
        out += [f'\t(text "{sexpr.escape(t)}"\n\t\t(exclude_from_sim no)\n\t\t(at {p[0]} {p[1]} 0)\n\t\t(effects (font '
                f'(size 1.27 1.27)) (justify left))\n\t\t(uuid "{deterministic_uuid(f"note/{i}")}")\n\t)'
                for i, (t, p) in enumerate(self.notes)]
        for i, (t, (rx0, ry0, rx1, ry1)) in enumerate(self.regions):
            out.append(f'\t(rectangle\n\t\t(start {rx0} {ry0})\n\t\t(end {rx1} {ry1})\n\t\t(stroke (width 0.1524) (type dash))\n'
                       f'\t\t(fill (type none))\n\t\t(uuid "{deterministic_uuid(f"region/{i}")}")\n\t)')
            out.append(f'\t(text "{sexpr.escape(t)}"\n\t\t(exclude_from_sim no)\n\t\t(at {rx0 + 1.27} {ry0 + 1.9} 0)\n\t\t(effects (font '
                       f'(size 1.6 1.6) bold) (justify left))\n\t\t(uuid "{deterministic_uuid(f"region-title/{i}")}")\n\t)')
        for i, (ms, pts, lat, side) in enumerate(self.buses):
            for j, (a, b) in enumerate(zip(pts, pts[1:])):
                out.append(f'\t(bus (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]}))\n\t\t(stroke (width 0) (type default))\n'
                           f'\t\t(uuid "{deterministic_uuid(f"bus/{i}/{j}")}")\n\t)')
            ja, ra = {"right": ("left bottom", 0), "left": ("right bottom", 180), "up": ("left bottom", 90),
                      "down": ("right bottom", 270)}[side]
            out.append(E.emit_label(self.bus_name(ms), lat, deterministic_uuid(f"bus-label/{i}"), justify=ja, rotation_deg=ra))
        for i, (a, (dx, dy)) in enumerate(self.bus_entries):
            out.append(f'\t(bus_entry (at {a[0]} {a[1]}) (size {dx} {dy})\n\t\t(stroke (width 0) (type default))\n'
                       f'\t\t(uuid "{deterministic_uuid(f"bus-entry/{i}")}")\n\t)')
        self_w = self.wires
        self.wires = wires
        try:
            js = self.junctions()
        finally:
            self.wires = self_w
        out += [E.emit_junction(p, deterministic_uuid(f"j/{p}")) for p in js]
        for r in self.parts:
            for q in self.pins(r):
                if q.net is None and q.type != "no_connect":
                    out.append(E.emit_no_connect(q.at, deterministic_uuid(f"nc/{r}/{q.num}")))
        out += [E.emit_wire_segment(a, b, deterministic_uuid(f"w/{i}/{n}")) for i, (n, a, b) in enumerate(wires)]
        ang = {"right": (0, "left bottom"), "left": (180, "right bottom"), "up": (90, "left bottom"),
               "down": (270, "right bottom")}
        out += [E.emit_label(n, at, deterministic_uuid(f"l/{i}/{n}"), justify=ang[s][1], rotation_deg=ang[s][0])
                for i, (n, at, s) in enumerate(labels)]
        for i, (n, at, rot) in enumerate(powers):
            lib = power_symbol_for(n) or ("power:GND" if is_ground_net(n) else "power:VCC")
            out.append(emit_power_symbol(lib, n, at, rot, deterministic_uuid(f"p/{i}/{n}"), su, f"p{i}"))
        for i, (n, at) in enumerate(flag_at):
            out.append(emit_power_symbol("power:PWR_FLAG", n, at, 0, deterministic_uuid(f"f/{i}"), su, f"f{i}"))
        for r, p in self.parts.items():
            cap = tuple((x, y, j or "center") for x, y, j in self.captions(r))
            s = E.emit_part_symbol(p, su, self.cat, prop_overrides=cap, horizontal_fields=True)
            out.append(s.replace(" (justify center)", ""))
        out += ["\t(sheet_instances", '\t\t(path "/" (page "1"))', "\t)", ")"]
        return "\n".join(out) + "\n"

    def extent(self):
        xs, ys = [], []
        for r in self.parts:
            b = self.body(r)
            xs += [b[0], b[2]]
            ys += [b[1], b[3]]
        for _n, a, b in self.wires:
            xs += [a[0], b[0]]
            ys += [a[1], b[1]]
        for _n, at, _r in self.powers:
            xs.append(at[0])
            ys.append(at[1])
        for b in [bx for _t, bx in self.regions] + [self.note_box(*n) for n in self.notes]:
            xs += [b[0], b[2]]
            ys += [b[1], b[3]]
        for _m, pts, _l, _s in self.buses:
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)


def _on(p, a, b, eps=1e-3):
    return (min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
            and (abs(a[0] - b[0]) < eps or abs(a[1] - b[1]) < eps))


def _hit(a, b, box, inset=0.05):
    return (max(a[0], b[0]) > box[0] + inset and min(a[0], b[0]) < box[2] - inset
            and max(a[1], b[1]) > box[1] + inset and min(a[1], b[1]) < box[3] - inset)


def _over(a, b, eps=0.1):
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps


def metrics(d: Drawing) -> dict:
    """Independent geometry counts on the Drawing itself (not the repo scorer). Lists, not just totals."""
    m = defaultdict(list)
    bodies = {r: d.body(r) for r in d.parts}
    m["unplaced"] = sorted(set(d.parts) - d.placed)
    rs = list(bodies)
    m["body_overlap"] = [(a, b) for i, a in enumerate(rs) for b in rs[i + 1:] if _over(bodies[a], bodies[b])]
    pins = {(q.ref, q.num): q for r in d.parts for q in d.pins(r)}
    for n, a, b in d.wires:
        m["wire_through_body"] += [(n, r) for r, bx in bodies.items() if _hit(a, b, bx)]
        m["wire_on_foreign_pin"] += [(n, f"{q.ref}.{q.num}") for q in pins.values() if q.net != n and _on(q.at, a, b)]
    for i, (n1, a, b) in enumerate(d.wires):
        for n2, c, e in d.wires[i + 1:]:
            if n1 != n2 and (a[0] == b[0]) != (c[0] == e[0]):
                v, h = ((a, b), (c, e)) if a[0] == b[0] else ((c, e), (a, b))
                if min(h[0][0], h[1][0]) <= v[0][0] <= max(h[0][0], h[1][0]) and \
                        min(v[0][1], v[1][1]) <= h[0][1] <= max(v[0][1], v[1][1]):
                    m["crossing"].append((n1, n2))
    texts = []
    for r in d.parts:
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r)):
            texts.append((f"{r}:{s}", d.text_box(s, x, y, j), r))
    texts += [(f"label {n}", d.label_box(n, at, s), None) for n, at, s in d.labels]
    texts += [(f"note {t[:24]}", d.note_box(t, at), None) for t, at in d.notes]
    texts += [(f"region {t}", (b[0] + 1.27, b[1] + .9, b[0] + 1.27 + len(t) * CHAR_W * 1.35, b[1] + 2.9), None) for t, b in d.regions]
    for t, b in d.regions:
        m["region_cuts_body"] += [(t, r) for r, by in bodies.items() if _over(b, by)
                                  and not (b[0] <= by[0] and b[1] <= by[1] and b[2] >= by[2] and b[3] >= by[3])]
    for ms, pts, _l, _s in d.buses:
        for a, b in zip(pts, pts[1:]):
            m["bus_through_body"] += [(d.bus_name(ms), r) for r, bx in bodies.items() if _hit(a, b, bx)]
    glyphs = [(n, at, d.glyph_boxes(n, at, r)) for n, at, r in d.powers]
    for i, (n, at, bs) in enumerate(glyphs):
        m["glyph_on_body"] += [(n, r) for r, by in bodies.items() if any(_over(b, by) for b in bs)]
        m["glyph_on_glyph"] += [(n, k) for k, at2, cs in glyphs[i + 1:] if any(_over(b, c) for b in bs for c in cs)]
        m["glyph_on_text"] += [(n, t) for t, by, _o in texts if any(_over(b, by) for b in bs)]
        m["wire_on_glyph"] += [(n, k) for k, a, b in d.wires if any(_hit(a, b, x) for x in bs)
                               and not (k == n and at in (a, b) and not any(_hit(a, b, x, .4) for x in bs))]
    for r in d.parts:                                   # the drawn pin lines, tip to body
        bx = bodies[r]
        for q in d.pins(r):
            end = (min(max(q.at[0], bx[0]), bx[2]), min(max(q.at[1], bx[1]), bx[3]))
            m["text_on_pin"] += [(t, f"{r}.{q.num}") for t, by, _o in texts if _hit(q.at, end, by)]
    for i, (t, bx, own) in enumerate(texts):
        m["text_on_text"] += [(t, u) for u, by, _ in texts[i + 1:] if _over(bx, by)]
        m["text_on_body"] += [(t, r) for r, by in bodies.items() if _over(bx, by)]
        m["wire_on_text"] += [(t, n) for n, a, b in d.wires if _hit((a[0], a[1]), (b[0], b[1]), bx)
                              and not (own is None and t == f"label {n}")]
    out = {k: v for k, v in m.items()}
    out["counts"] = {k: len(v) for k, v in m.items() if v}
    out["wire_mm"] = round(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for _n, a, b in d.wires), 1)
    out["labels"] = len(d.labels)
    out["powers"] = len(d.powers)
    x0, y0, x1, y1 = d.extent()
    out["size_mm"] = (round(x1 - x0, 1), round(y1 - y0, 1))
    return out


def _erc(sch: Path) -> list:
    j = sch.with_suffix(".erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", str(j), str(sch)],
                   capture_output=True, check=False)
    doc = json.loads(j.read_text())
    return [v for s in doc["sheets"] for v in s["violations"]]


def verify(d: Drawing, out_dir, name: str, *, render=True, score=True) -> dict:
    """Write, then check with kicad-cli: exact netlist partition against the spec, ERC, repo scorer, PNG."""
    from silkroute.core.authoring.project_writer import build_pro
    from silkroute.schematic.authoring.sch_gd.verification import netlist as N
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sch = out / f"{name}.kicad_sch"
    build_pro(out / f"{name}.kicad_pro", sheet_uuid=deterministic_uuid("rule_layout/sheet"), project_name=name)
    sch.write_text(d.emit())
    erc = _erc(sch)
    # PWR_FLAGs only where KiCad asks for one (power input pin not driven), collected in one bank
    need = set()
    for v in erc:
        if v["type"] == "power_pin_not_driven":
            for it in v["items"]:
                m = re.search(r"Symbol (\S+) Pin (\S+)", it["description"])
                if m and not m[1].startswith("#"):
                    need.add(d.net_of.get((m[1], m[2])))
                elif m:
                    i = re.match(r"#PWR_p(\d+)", m[1])
                    if i:
                        need.add(d.powers[int(i[1])][0])
    need.discard(None)
    if need:
        sch.write_text(d.emit(flags=sorted(need)))
        erc = _erc(sch)
    text, err, rc = N._run_cli_netlist(sch)
    ok, diff = N.compare(N.parse_kicad_netlist(text), N.spec_netlist(d.spec))
    r = {"name": name, "netlist_ok": ok, "netlist_diff": diff,
         "erc_errors": [(v["type"], [i["description"] for i in v["items"]]) for v in erc if v["severity"] == "error"],
         "erc_warnings": sorted({v["type"] for v in erc if v["severity"] == "warning"}),
         "metrics": metrics(d), "sch": str(sch)}
    if score:
        from silkroute.schematic.schematic_inspect import score_schematic_report
        rep = score_schematic_report(str(sch), spec=d.spec, lens="eyeball")
        r["repo_lex"] = rep["lex"]
        r["composition"] = rep.get("composition")
    if render:
        subprocess.run([sys.executable, str(REPO / "experiments/authoring_ab_1792/harness/render_sheets.py"),
                        str(out), str(sch)], capture_output=True, check=False)
        r["png"] = str(out / f"{name}.png")
    (out / f"{name}.json").write_text(json.dumps(r, indent=1, default=str))
    return r
