"""SR-3598 — inject exactly one legibility defect into a clean shipped sheet.

A defect is a list of OPS (JSON data, recorded in pairs.json) applied to the clean `.kicad_sch` text, so
every injected sheet can be rebuilt byte-for-byte from the clean golden emit and its ops:

  {"op": "reroute", "remove": [wire uuid, ...], "add": [[x1, y1, x2, y2], ...], "junctions": [[x, y], ...]}
  {"op": "add_label", "text": T, "at": [x, y], "angle": a}         a same-net label on a wire of net T
  {"op": "move_field", "symbol": uuid, "field": "Value"|"Reference", "at": [x, y]}
  {"op": "rotate_power", "symbol": uuid, "angle": a}               about its own pin, Value text moved along
  {"op": "add_power", "copy": uuid, "at": [x, y], "angle": a}      a second glyph of the same rail on its own net

The candidate GENERATORS (one per defect kind) only propose; the ORACLE decides: a candidate is kept when
`diagnose` (the eyeball lens the legibility floor reads, corpus_render.diagnose) reports the intended kind
as NEW and no other new violation at tier soft or above (cosmetic changes are recorded, not refused). A
geometric pre-filter keeps every candidate from touching a connection point it should not (pin tip, wire
end, label anchor, junction), so no candidate is meant to change connectivity; select_pairs.py then checks
that with kicad-cli's netlist on every pair it keeps.
"""
from __future__ import annotations

import itertools
import re
import tempfile
import uuid as uuidlib
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

GRID = 1.27
NS = uuidlib.UUID("6d7a3b0e-3598-4b7a-9c1e-5a1ad0e5f3a1")
TOP = "\t(sheet_instances"


def r2(v: float) -> float:
    return round(v + 0.0, 4)


def fmt(v: float) -> str:
    return f"{r2(v):.4f}"


def new_uuid(*parts) -> str:
    return str(uuidlib.uuid5(NS, "|".join(map(str, parts))))


# --- text-level edits --------------------------------------------------------------------------------

def _block_span(text: str, uuid: str) -> tuple[int, int]:
    """(start, end) of the TOP-LEVEL element (one tab deep) whose own (uuid "...") is `uuid`."""
    i = text.index(f'(uuid "{uuid}")')
    start = text.rfind("\n\t(", 0, i) + 1
    depth, j = 0, start + 1
    while True:
        c = text[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                break
        elif c == '"':
            j = text.index('"', j + 1)
        j += 1
    end = j + 1
    if text[end] == "\n":
        end += 1
    return start, end


def _insert(text: str, block: str) -> str:
    i = text.index(TOP)
    return text[:i] + block + text[i:]


def wire_block(a, b, uid) -> str:
    return (f"\t(wire\n\t\t(pts (xy {fmt(a[0])} {fmt(a[1])}) (xy {fmt(b[0])} {fmt(b[1])}))\n"
            f"\t\t(stroke (width 0) (type default))\n\t\t(uuid \"{uid}\")\n\t)\n")


def junction_block(p, uid) -> str:
    return (f"\t(junction\n\t\t(at {fmt(p[0])} {fmt(p[1])})\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n"
            f"\t\t(uuid \"{uid}\")\n\t)\n")


def label_justify(angle: int) -> str:
    return "left" if angle in (0, 90) else "right"


def label_block(text, p, angle, uid) -> str:
    return (f"\t(label \"{text}\"\n\t\t(at {fmt(p[0])} {fmt(p[1])} {angle})\n"
            f"\t\t(effects (font (size 1.27 1.27)) (justify {label_justify(angle)}))\n\t\t(uuid \"{uid}\")\n\t)\n")


def rot(dx: float, dy: float, a: int) -> tuple[float, float]:
    """KiCad's symbol rotation of a local offset (y down), as the emitter writes it."""
    import math
    t = math.radians(a)
    c, s = round(math.cos(t)), round(math.sin(t))
    return dx * c + dy * s, -dx * s + dy * c


def _sym_at(block: str):
    m = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+) (\d+)\)", block)
    return float(m.group(1)), float(m.group(2)), int(m.group(3)), m


def _move_props(block: str, fn) -> str:
    """Apply fn(x, y, ang) -> (x, y, ang) to every property (at ...) of a symbol block."""
    def sub(m):
        x, y, a = fn(float(m.group(2)), float(m.group(3)), int(m.group(4)))
        return f"{m.group(1)}(at {fmt(x)} {fmt(y)} {a})"
    return re.sub(r'(\(property "[^"]*" "[^"]*"\n\t\t\t)\(at ([-\d.]+) ([-\d.]+) (\d+)\)', sub, block)


def apply_op(text: str, op: dict, tag: str = "") -> str:
    k = op["op"]
    if k == "reroute":
        for u in op["remove"]:
            s, e = _block_span(text, u)
            text = text[:s] + text[e:]
        for i, w in enumerate(op["add"]):
            text = _insert(text, wire_block(w[:2], w[2:], new_uuid(tag, "w", i, *w)))
        for i, p in enumerate(op.get("junctions", [])):
            text = _insert(text, junction_block(p, new_uuid(tag, "j", i, *p)))
        return text
    if k == "add_label":
        return _insert(text, label_block(op["text"], op["at"], op["angle"], new_uuid(tag, "l", op["text"], *op["at"])))
    if k == "move_field":
        s, e = _block_span(text, op["symbol"])
        blk = text[s:e]
        pat = re.compile(r'(\(property "' + re.escape(op["field"]) + r'" "[^"]*"\n\t\t\t)\(at ([-\d.]+) ([-\d.]+) (\d+)\)')
        m = pat.search(blk)
        blk = blk[:m.start()] + f"{m.group(1)}(at {fmt(op['at'][0])} {fmt(op['at'][1])} {m.group(4)})" + blk[m.end():]
        return text[:s] + blk + text[e:]
    if k == "rotate_power":
        s, e = _block_span(text, op["symbol"])
        blk = text[s:e]
        x, y, a0, m = _sym_at(blk)
        blk = blk[:m.start()] + f"\n\t\t(at {fmt(x)} {fmt(y)} {op['angle']})" + blk[m.end():]

        def fn(px, py, pa):
            # undo the old rotation, apply the new one; the text itself stays horizontal
            lx, ly = rot(px - x, py - y, (360 - a0) % 360)
            nx, ny = rot(lx, ly, op["angle"])
            return x + nx, y + ny, 0
        return text[:s] + _move_props(blk, fn) + text[e:]
    if k == "add_power":
        s, e = _block_span(text, op["copy"])
        blk = text[s:e]
        x, y, a0, m = _sym_at(blk)
        X, Y, A = op["at"][0], op["at"][1], op["angle"]
        blk = blk[:m.start()] + f"\n\t\t(at {fmt(X)} {fmt(Y)} {A})" + blk[m.end():]

        def fn(px, py, pa):
            lx, ly = rot(px - x, py - y, (360 - a0) % 360)
            nx, ny = rot(lx, ly, A)
            return X + nx, Y + ny, 0
        blk = _move_props(blk, fn)
        nu = new_uuid(tag, "p", *op["at"], A)
        blk = blk.replace(f'(uuid "{op["copy"]}")', f'(uuid "{nu}")', 1)
        blk = re.sub(r'\(pin "1" \(uuid "[^"]+"\)\)', f'(pin "1" (uuid "{new_uuid(tag, "pp", nu)}"))', blk)
        ref = re.search(r'\(property "Reference" "([^"]*)"', blk).group(1)
        blk = blk.replace(f'"{ref}"', f'"{ref}_inj"')
        return _insert(text, blk)
    raise ValueError(k)


def apply_ops(text: str, ops: list, tag: str = "") -> str:
    for i, op in enumerate(ops):
        text = apply_op(text, op, f"{tag}:{i}")
    return text


# --- sheet model ---------------------------------------------------------------------------------------

def _pt(x, y):
    return (round(x, 3), round(y, 3))


class Sheet:
    """The clean sheet's geometry: wires with their nets, connection points, and the obstacle pool."""

    def __init__(self, text: str):
        from silkroute.schematic.authoring.sch.obstacle_pool_parser import (
            build_pool_from_sch,
        )
        self.text = text
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "s.kicad_sch")
            p.write_text(text)
            self.pool = build_pool_from_sch(p)
        self.items = list(self.pool._items.values())
        self.wires = []      # (uuid, a, b)
        for m in re.finditer(r'\t\(wire\n\t\t\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)\n.*?\(uuid "([^"]+)"\)',
                             text, re.DOTALL):
            self.wires.append((m.group(5), _pt(float(m.group(1)), float(m.group(2))),
                               _pt(float(m.group(3)), float(m.group(4)))))
        self.junctions = [_pt(float(a), float(b)) for a, b in
                          re.findall(r'\t\(junction\n\t\t\(at ([-\d.]+) ([-\d.]+)\)', text)]
        self.no_connects = [_pt(float(a), float(b)) for a, b in
                            re.findall(r'\t\(no_connect\n\t\t\(at ([-\d.]+) ([-\d.]+)\)', text)]
        k = lambda kind: [o for o in self.items if o.kind.value == kind]
        self.bodies = k("body")
        self.pin_tips = k("pin_tip")
        self.pin_stubs = k("pin_stub")
        self.pin_texts = k("pin_text")
        self.labels = [o for o in self.items if o.kind.value in ("label", "global_label", "hier_label")]
        self.powers = k("power_symbol")
        self.captions = [o for o in self.items if o.kind.value == "free_text" and o.name.startswith("[")]
        self.frame = [o for o in self.items if o.kind.value == "subsystem_region"]
        self._nets()

    # connection points: every place a new wire must not pass through
    def conn_points(self) -> set:
        s = set()
        for _, a, b in self.wires:
            s |= {a, b}
        s |= {_pt(*o.anchor) for o in self.pin_tips + self.labels}
        s |= set(self.junctions) | set(self.no_connects)
        return s

    def _nets(self):
        parent = {}

        def f(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def u(a, b):
            parent[f(a)] = f(b)
        for w, a, b in self.wires:
            u(("w", w), a)
            u(a, b)
        pts = [_pt(*o.anchor) for o in self.pin_tips + self.labels] + self.junctions
        for p in pts:
            for w, a, b in self.wires:
                if on_segment(p, a, b):
                    u(p, a)
        for _, a, b in self.wires:
            for p in (a, b):
                for w2, c, d in self.wires:
                    if on_segment(p, c, d):
                        u(p, c)
        names = {}
        for o in self.labels:
            u(_pt(*o.anchor), ("name", o.name))
        for o in self.pin_tips:
            if o.name.startswith("#PWR"):
                pw = next(q for q in self.powers if q.uuid == o.uuid.rsplit("/", 1)[0])
                if pw.lib_id != "power:PWR_FLAG":
                    u(_pt(*o.anchor), ("name", pw.name))
        self._f = f
        self.wire_net = {w: f(("w", w)) for w, _, _ in self.wires}
        self.point_net = lambda p: f(_pt(*p))
        for o in self.labels:
            names.setdefault(f(("name", o.name)), o.name)
        self.net_name = names
        # pin tip -> net, symbol uuid -> {net}
        self.tip_net = {o.uuid + "|" + o.name: f(_pt(*o.anchor)) for o in self.pin_tips}
        self.sym_nets = {}
        for o in self.pin_tips:
            self.sym_nets.setdefault(o.uuid.rsplit("/", 1)[0], set()).add(f(_pt(*o.anchor)))

    def nets_of_name(self, name):
        return self._f(("name", name))


def on_segment(p, a, b, eps=1e-3) -> bool:
    """p on the closed axis-aligned segment a-b."""
    (x, y), (x1, y1), (x2, y2) = p, a, b
    if abs(x1 - x2) < eps:
        return abs(x - x1) < eps and min(y1, y2) - eps <= y <= max(y1, y2) + eps
    if abs(y1 - y2) < eps:
        return abs(y - y1) < eps and min(x1, x2) - eps <= x <= max(x1, x2) + eps
    return False


def seg_hits_box(a, b, box, inset=0.0) -> bool:
    """Axis-aligned segment a-b intersects the (shrunk by inset) box interior."""
    x0, y0, x1, y1 = box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset
    if x0 >= x1 or y0 >= y1:
        return False
    sx0, sx1 = sorted((a[0], b[0]))
    sy0, sy1 = sorted((a[1], b[1]))
    return sx0 < x1 and sx1 > x0 and sy0 < y1 and sy1 > y0


def path_ok(sheet: Sheet, segs, ends: set) -> bool:
    """New segments touch no connection point except `ends`, and lie on no existing wire."""
    cps = sheet.conn_points() - ends
    for a, b in segs:
        if a == b:
            return False
        for p in cps:
            if on_segment(p, a, b):
                return False
        for _, c, d in sheet.wires:
            if colinear_overlap((a, b), (c, d)):
                return False
    corners = {s[1] for s in segs[:-1]}
    return not corners & sheet.conn_points()


def colinear_overlap(s1, s2, eps=1e-3) -> bool:
    (a, b), (c, d) = s1, s2
    if abs(a[0] - b[0]) < eps and abs(c[0] - d[0]) < eps and abs(a[0] - c[0]) < eps:
        lo, hi = max(min(a[1], b[1]), min(c[1], d[1])), min(max(a[1], b[1]), max(c[1], d[1]))
        return hi - lo > eps
    if abs(a[1] - b[1]) < eps and abs(c[1] - d[1]) < eps and abs(a[1] - c[1]) < eps:
        lo, hi = max(min(a[0], b[0]), min(c[0], d[0])), min(max(a[0], b[0]), max(c[0], d[0]))
        return hi - lo > eps
    return False


def inside_frame(sheet: Sheet, pts) -> bool:
    if not sheet.frame:
        return True
    x0, y0, x1, y1 = sheet.frame[0].bbox
    return all(x0 + 1.27 <= p[0] <= x1 - 1.27 and y0 + 6.35 <= p[1] <= y1 - 1.27 for p in pts)


# --- candidate generators ------------------------------------------------------------------------------

FINE = [GRID * k for k in range(1, 21)]
DETOUR_OFFSETS = [2.54, 3.81, 5.08, 6.35, 7.62, 10.16, 12.7, 15.24]


def gen_lflip(sheet: Sheet):
    """An L-shaped run A-C-B redrawn through its other corner: same length, a different route."""
    deg = {}
    for w, a, b in sheet.wires:
        for p in (a, b):
            deg.setdefault(p, []).append((w, a, b))
    busy = {_pt(*o.anchor) for o in sheet.pin_tips + sheet.labels} | set(sheet.junctions)
    for c, ws in deg.items():
        if len(ws) != 2 or c in busy:
            continue
        (w1, a1, b1), (w2, a2, b2) = ws
        A = b1 if a1 == c else a1
        B = b2 if a2 == c else a2
        if (A[0] == c[0]) == (B[0] == c[0]):
            continue               # not a corner
        for c2 in ((A[0], B[1]), (B[0], A[1])):
            c2 = _pt(*c2)
            if c2 == c:
                continue
            segs = [(A, c2), (c2, B)]
            if path_ok(sheet, segs, {A, B}) and inside_frame(sheet, [c2]):
                yield {"op": "reroute", "remove": [w1, w2], "add": [[*A, *c2], [*c2, *B]]}


def gen_detour(sheet: Sheet, offsets=DETOUR_OFFSETS):
    """A straight run A-B redrawn as a U: out by d, along, back."""
    for w, a, b in sheet.wires:
        horiz = abs(a[1] - b[1]) < 1e-3
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 2.5:
            continue
        for d in offsets:
            for sgn in (1, -1):
                n = (0, sgn * d) if horiz else (sgn * d, 0)
                a2, b2 = _pt(a[0] + n[0], a[1] + n[1]), _pt(b[0] + n[0], b[1] + n[1])
                segs = [(a, a2), (a2, b2), (b2, b)]
                if path_ok(sheet, segs, {a, b}) and inside_frame(sheet, [a2, b2]):
                    yield {"op": "reroute", "remove": [w], "add": [[*a, *a2], [*a2, *b2], [*b2, *b]], "_d": d}


def gen_shift(sheet: Sheet, offsets=None):
    """A middle segment C-D of a run A-C-D-B (both corners bare) moved sideways by d: the two legs stretch
    or shrink with it. A Z keeps its length; a U grows or shrinks by 2d. The route a hand could have drawn."""
    offsets = offsets or [GRID * k for k in range(1, 17)]
    deg = {}
    for w, a, b in sheet.wires:
        for p in (a, b):
            deg.setdefault(p, []).append((w, a, b))
    busy = {_pt(*o.anchor) for o in sheet.pin_tips + sheet.labels} | set(sheet.junctions)
    for w, c, d in sheet.wires:
        if c in busy or d in busy or len(deg.get(c, [])) != 2 or len(deg.get(d, [])) != 2:
            continue
        (wa,) = [x for x in deg[c] if x[0] != w]
        (wb,) = [x for x in deg[d] if x[0] != w]
        A = wa[2] if wa[1] == c else wa[1]
        B = wb[2] if wb[1] == d else wb[1]
        horiz = abs(c[1] - d[1]) < 1e-3
        for dd in offsets:
            for sgn in (1, -1):
                n = (0, sgn * dd) if horiz else (sgn * dd, 0)
                c2, d2 = _pt(c[0] + n[0], c[1] + n[1]), _pt(d[0] + n[0], d[1] + n[1])
                if c2 == A or d2 == B:
                    continue
                segs = [(A, c2), (c2, d2), (d2, B)]
                # each leg must stay collinear with the one it replaces
                if not (on_line(A, c, c2) and on_line(B, d, d2)):
                    continue
                if path_ok(sheet, segs, {A, B}) and inside_frame(sheet, [c2, d2]):
                    yield {"op": "reroute", "remove": [wa[0], w, wb[0]], "add": [[*A, *c2], [*c2, *d2], [*d2, *B]]}


def on_line(a, b, c, eps=1e-3) -> bool:
    return (abs(a[0] - b[0]) < eps and abs(a[0] - c[0]) < eps) or (abs(a[1] - b[1]) < eps and abs(a[1] - c[1]) < eps)


def gen_float_power(sheet: Sheet):
    """A rail glyph drawn over a compact body that has no pin on that rail, its pin on nothing (no wire,
    no pin): it adds no connection, it only reads as one."""
    seen = set()
    cps = sheet.conn_points()
    for o in sheet.powers:
        if o.lib_id == "power:PWR_FLAG" or o.lib_id in seen:
            continue
        seen.add(o.lib_id)
        net = sheet.point_net(o.anchor)
        for b in sheet.bodies:
            if net in sheet.sym_nets.get(b.uuid, set()):
                continue
            cx, cy = (b.bbox[0] + b.bbox[2]) / 2, (b.bbox[1] + b.bbox[3]) / 2
            cx, cy = round(cx / GRID) * GRID, round(cy / GRID) * GRID
            for dx in (-2.54, -1.27, 0, 1.27, 2.54):
                for dy in (-2.54, -1.27, 0, 1.27, 2.54):
                    p = _pt(cx + dx, cy + dy)
                    if p in cps or any(on_segment(p, a, bb) for _, a, bb in sheet.wires):
                        continue
                    for ang in (0, 90, 180, 270):
                        yield {"op": "add_power", "copy": o.uuid, "at": list(p), "angle": ang}


def grid_points_on(a, b):
    (x1, y1), (x2, y2) = a, b
    n = round(max(abs(x2 - x1), abs(y2 - y1)) / GRID)
    for i in range(n + 1):
        t = i / n if n else 0
        yield _pt(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)


def gen_stub(sheet: Sheet, lengths=(2.54, 3.81, 5.08)):
    """A short branch off a wire's interior that ends in nothing (dangling), with its T junction."""
    cps = sheet.conn_points()
    for w, a, b in sheet.wires:
        horiz = abs(a[1] - b[1]) < 1e-3
        for p in list(grid_points_on(a, b))[1:-1]:
            if p in cps:
                continue
            for L in lengths:
                for sgn in (1, -1):
                    q = _pt(p[0], p[1] + sgn * L) if horiz else _pt(p[0] + sgn * L, p[1])
                    if path_ok(sheet, [(p, q)], {p}) and inside_frame(sheet, [q]):
                        yield {"op": "reroute", "remove": [], "add": [[*p, *q]], "junctions": [list(p)]}


def gen_add_label(sheet: Sheet):
    """A second label of an existing local label's net (or a rail's, named as the rail), on any grid point of that net's wires, any angle."""
    texts = sorted({o.name for o in sheet.labels if o.kind.value == "label"}
                   | {o.name for o in sheet.powers if o.lib_id != "power:PWR_FLAG"})
    have = {(o.name, _pt(*o.anchor)) for o in sheet.labels}
    for t in texts:
        net = sheet.nets_of_name(t)
        for w, a, b in sheet.wires:
            if sheet.wire_net[w] != net:
                continue
            for p in grid_points_on(a, b):
                if (t, p) in have:
                    continue
                for ang in (0, 90, 180, 270):
                    yield {"op": "add_label", "text": t, "at": list(p), "angle": ang}


def gen_rotate_power(sheet: Sheet):
    for o in sheet.powers:
        if o.lib_id == "power:PWR_FLAG":
            continue
        a0 = _sym_at(sheet.text[slice(*_block_span(sheet.text, o.uuid))])[2]
        for da in (180, 90, 270):
            yield {"op": "rotate_power", "symbol": o.uuid, "angle": (a0 + da) % 360}


def gen_add_power(sheet: Sheet):
    """A second glyph of a rail, its pin on a grid point of that rail's own wires, any angle."""
    seen = set()
    for o in sheet.powers:
        if o.lib_id == "power:PWR_FLAG" or o.lib_id in seen:
            continue
        seen.add(o.lib_id)
        net = sheet.point_net(o.anchor)
        for w, a, b in sheet.wires:
            if sheet.wire_net[w] != net:
                continue
            for p in grid_points_on(a, b):
                for ang in (0, 90, 180, 270):
                    yield {"op": "add_power", "copy": o.uuid, "at": list(p), "angle": ang}


def _symbol_of(o) -> str:
    return o.uuid.split("/", 1)[0]


def gen_move_field(sheet: Sheet, targets: str):
    """A Reference/Value caption moved onto a foreign body ('body') or onto another caption ('caption')."""
    for cap in sheet.captions:
        field = "Reference" if cap.name.startswith("[Reference]") else "Value"
        sym = _symbol_of(cap)
        if targets == "body":
            pts = []
            for b in sheet.bodies:
                if _symbol_of(b) == sym:
                    continue
                cx, cy = (b.bbox[0] + b.bbox[2]) / 2, (b.bbox[1] + b.bbox[3]) / 2
                pts += [(cx + dx, cy + dy) for dx in (-2.54, -1.27, 0, 1.27) for dy in (-1.27, 0, 1.27)]
        else:
            pts = []
            for c2 in sheet.captions:
                if _symbol_of(c2) == sym:
                    continue
                x, y = c2.anchor
                pts += [(x + dx, y + dy) for dx in (-1.27, 0, 1.27) for dy in (-0.635, 0, 0.635)]
        for p in pts:
            yield {"op": "move_field", "symbol": sym, "field": field, "at": [r2(p[0]), r2(p[1])]}


# kind -> (generator, target scorer kind or None for "no scorer kind expected")
GENERATORS = {
    "inter_net_wire_crossing": lambda s: itertools.chain(gen_lflip(s), gen_shift(s), gen_detour(s, FINE)),
    "wire_over_pin_stub": lambda s: itertools.chain(gen_lflip(s), gen_shift(s), gen_detour(s, FINE)),
    "wire_through_body": lambda s: itertools.chain(gen_lflip(s), gen_shift(s), gen_detour(s, FINE)),
    "wire_detour": lambda s: gen_detour(s, offsets=[7.62, 10.16, 12.7, 15.24]),
    "unconnected_wire_endpoint": gen_stub,
    "power_glyph_on_body": lambda s: itertools.chain(gen_add_power(s), gen_float_power(s)),
    "inter_net_power_symbol_overlap": gen_add_power,
    "wire_through_own_power_body": gen_rotate_power,
    "label_over_label": gen_add_label,
    "label_over_pin_text": gen_add_label,
    "label_over_annotation": gen_add_label,
    "label_inside_body": gen_add_label,
    "annotation_over_foreign_body": lambda s: gen_move_field(s, "body"),
    "annotation_over_annotation": lambda s: gen_move_field(s, "caption"),
}

TIER_RANK = {"cosmetic": 0, "soft": 1, "hard": 2, "lethal": 3}


def violations(sch_text: str, spec, name="s") -> list:
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, f"{name}.kicad_sch")
        p.write_text(sch_text)
        return diagnose(p, spec)["violations"]


def new_violations(clean: list, cand: list) -> list:
    """Violations of `cand` not in `clean`, as a multiset over (kind, tier)."""
    from collections import Counter
    c = Counter((v["kind"], v["tier"]) for v in clean)
    out = []
    for v in cand:
        key = (v["kind"], v["tier"])
        if c[key] > 0:
            c[key] -= 1
        else:
            out.append(v)
    return out


# A new violation of these kinds may ride along with the target. wire_crosses_annotation_band: a wire
# crossing a caption perpendicular to its text, SOFT, which legibility_floor's KIND_TIER note records as
# benign (SR-1802: 11 of 18 share no ink, "the renders read them perfectly"); a rerouted wire that crosses a
# foreign wire often passes a caption too, and refusing it left two sheets with no crossing at all.
TOLERATED = {"wire_crosses_annotation_band"}


def verdict(new: list, target: str):
    """(ok, target tier) — ok when the target kind is new and nothing else new is soft or above
    (TOLERATED kinds excepted)."""
    hit = [v for v in new if v["kind"] == target]
    other = [v for v in new if v["kind"] != target and v["kind"] not in TOLERATED
             and TIER_RANK.get(v["tier"], 0) >= 1]
    if not hit or other:
        return False, None
    return True, max((v["tier"] for v in hit), key=lambda t: TIER_RANK.get(t, 0))
