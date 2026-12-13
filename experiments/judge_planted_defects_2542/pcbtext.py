"""SR-2542 — read a KiCad 10 ``.kicad_pcb`` as text, and edit it one top-level node at a time.

The planted-defect set needs variants that differ from their clean original in the planted
defect and in nothing else. A parse/re-serialise round trip rewrites every line of the file,
so the edit here is textual: the board is cut into its depth-1 nodes (``footprint``,
``segment``, ``via``, ``zone`` ...), an op deletes a node, rewrites ONE line of a node, or
appends a new node before the closing paren, and every other byte is copied through. A test
can then diff two boards node by node (:func:`node_diff`) and compare the result with what
the manifest says was planted.

Only the KiCad 10 board format is read (nets by name: ``(net "GND")``). A board in the older
numeric-net format (``(net 7)``) is refused rather than guessed at.

No KiCad, no third-party imports: the geometry (pad positions, clearances between tracks,
vias and pads) is plain Python, good enough to pre-filter candidates. KiCad's DRC is the
verdict on every variant (``planted.measure``); this module never claims a board is clean.
"""
from __future__ import annotations

import math
import re
import uuid as _uuid
from dataclasses import dataclass, field

NAMESPACE = _uuid.UUID("25420000-0000-4000-8000-000000002542")
COPPER_RE = re.compile(r"^(F|B|In\d+)\.Cu$")


# ----------------------------------------------------------------------------- text nodes
def split_top(text: str) -> list[tuple[int, int]]:
    """(start, end) of every depth-1 node of the root list, in file order."""
    spans, depth, start, i, n = [], 0, -1, 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
            if depth == 2:
                start = i
        elif c == ")":
            if depth == 2:
                spans.append((start, i + 1))
            depth -= 1
        i += 1
    if depth != 0:
        raise ValueError("unbalanced parentheses")
    return spans


def _tag(node: str) -> str:
    return re.match(r"\(\s*([^\s()]+)", node).group(1)


def _num(s: str) -> float:
    return float(s)


def fmt(x: float) -> str:
    s = f"{x:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _field(node: str, name: str) -> str | None:
    """Text inside the first ``(name ...)`` child at depth 1 of ``node`` (a single-line atom list)."""
    m = re.search(r"\n\t\t\(" + re.escape(name) + r"((?:\s[^()\n]*)?)\)", node)
    return m.group(1).strip() if m else None


def _str(s: str | None) -> str | None:
    if s is None:
        return None
    m = re.match(r'"((?:[^"\\]|\\.)*)"', s)
    return m.group(1) if m else s


def _strs(s: str | None) -> list[str]:
    return re.findall(r'"((?:[^"\\]|\\.)*)"', s or "")


def _children(node: str, depth_tabs: int, tag: str) -> list[str]:
    """Every child node ``(tag ...)`` that starts on its own line at ``depth_tabs`` tabs."""
    out, pat = [], "\n" + "\t" * depth_tabs + "(" + tag
    i = node.find(pat)
    while i >= 0:
        nxt = node[i + len(pat)] if i + len(pat) < len(node) else ""
        if nxt in " \n\t)":
            j, depth, k = i + 1 + depth_tabs, 0, i + 1 + depth_tabs
            while True:
                c = node[k]
                if c == '"':
                    k += 1
                    while node[k] != '"':
                        k += 2 if node[k] == "\\" else 1
                elif c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            out.append(node[j:k + 1])
            i = node.find(pat, k)
        else:
            i = node.find(pat, i + 1)
    return out


# ----------------------------------------------------------------------------- geometry
def rot(px: float, py: float, deg: float) -> tuple[float, float]:
    """KiCad's rotation (y down, positive = counter-clockwise on screen)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return px * c + py * s, -px * s + py * c


def _pt_seg(p, a, b) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _intersect(a, b, c, d) -> bool:
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 * d2 != 0 and d3 * d4 != 0


def seg_seg(a, b, c, d) -> float:
    if _intersect(a, b, c, d):
        return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _inside(p, poly) -> bool:
    sign = 0
    for i in range(len(poly)):
        c = _cross(poly[i], poly[(i + 1) % len(poly)], p)
        if c != 0:
            if sign and (c > 0) != (sign > 0):
                return False
            sign = 1 if c > 0 else -1
    return True


@dataclass
class Shape:
    """A copper obstacle: a capsule (segment a-b, radius r) or a convex polygon (r = 0)."""
    net: str | None
    layers: tuple            # copper layer names, or ("*",) for every copper layer
    a: tuple
    b: tuple
    r: float
    poly: tuple | None = None
    owner: str = ""          # uuid of the top-level node it came from

    def on(self, layer: str) -> bool:
        return self.layers == ("*",) or layer in self.layers

    def dist(self, a, b, r: float) -> float:
        """Gap between this shape and the capsule (a-b, r); <= 0 means they touch."""
        if self.poly is None:
            return seg_seg(a, b, self.a, self.b) - r - self.r
        if _inside(a, self.poly) or _inside(b, self.poly):
            return -r
        n = len(self.poly)
        return min(seg_seg(a, b, self.poly[i], self.poly[(i + 1) % n]) for i in range(n)) - r


# ----------------------------------------------------------------------------- board model
@dataclass(eq=False)
class Seg:
    i: int
    uuid: str
    a: tuple
    b: tuple
    w: float
    layer: str
    net: str

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])

    @property
    def diagonal(self) -> bool:
        return abs(self.a[0] - self.b[0]) > 1e-6 and abs(self.a[1] - self.b[1]) > 1e-6


@dataclass(eq=False)
class Via:
    i: int
    uuid: str
    at: tuple
    size: float
    drill: float
    net: str


@dataclass(eq=False)
class Pad:
    name: str
    kind: str                # smd | thru_hole | np_thru_hole | connect
    local: tuple
    ang: float
    size: tuple
    layers: tuple
    net: str | None

    @property
    def through(self) -> bool:
        return any(layer.startswith("*") for layer in self.layers)

    @property
    def copper(self) -> bool:
        return any(layer.endswith(".Cu") for layer in self.layers)


@dataclass(eq=False)
class Footprint:
    i: int
    uuid: str
    ref: str
    value: str
    at: tuple
    rot: float
    layer: str
    pads: list
    court: tuple | None      # local (x0, y0, x1, y1)

    def pad_xy(self, pad: Pad, at: tuple | None = None) -> tuple:
        x, y = rot(pad.local[0], pad.local[1], self.rot)
        ox, oy = at or self.at
        return (round(ox + x, 6), round(oy + y, 6))

    def box(self, at: tuple | None = None) -> tuple:
        """Axis-aligned bounding box of the courtyard (else of the pads) on the board."""
        ox, oy = at or self.at
        if self.court:
            x0, y0, x1, y1 = self.court
            pts = [rot(x, y, self.rot) for x in (x0, x1) for y in (y0, y1)]
        else:
            pts = []
            for p in self.pads:
                hw, hh = p.size[0] / 2 + 0.25, p.size[1] / 2 + 0.25
                pts += [rot(p.local[0] + sx * hw, p.local[1] + sy * hh, self.rot) for sx in (-1, 1) for sy in (-1, 1)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return (ox + min(xs), oy + min(ys), ox + max(xs), oy + max(ys))

    def pad_shape(self, pad: Pad, at: tuple | None = None) -> Shape:
        cx, cy = self.pad_xy(pad, at)
        hw, hh = pad.size[0] / 2, pad.size[1] / 2
        poly = tuple((cx + x, cy + y) for x, y in (rot(sx * hw, sy * hh, pad.ang) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))))
        layers = ("*",) if pad.through else tuple(layer for layer in pad.layers if COPPER_RE.match(layer))
        return Shape(pad.net, layers, (cx, cy), (cx, cy), 0.0, poly, self.uuid)


@dataclass(eq=False)
class Zone:
    i: int
    uuid: str
    net: str | None
    layers: tuple
    keepout: bool
    pts: list


@dataclass
class Board:
    text: str
    spans: list
    segs: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    fps: list = field(default_factory=list)
    zones: list = field(default_factory=list)
    copper: list = field(default_factory=list)
    outline: tuple | None = None

    def node(self, i: int) -> str:
        s, e = self.spans[i]
        return self.text[s:e]

    def fp(self, ref: str) -> Footprint:
        return next(f for f in self.fps if f.ref == ref)

    def zone_layers(self, net: str) -> set:
        return {layer for z in self.zones if z.net == net and not z.keepout for layer in z.layers}

    def shapes(self, skip: frozenset = frozenset()) -> list:
        """Every copper obstacle of the board except the nodes whose uuid is in ``skip``."""
        out = []
        for s in self.segs:
            if s.uuid not in skip:
                out.append(Shape(s.net, (s.layer,), s.a, s.b, s.w / 2, None, s.uuid))
        for v in self.vias:
            if v.uuid not in skip:
                out.append(Shape(v.net, ("*",), v.at, v.at, v.size / 2, None, v.uuid))
        for f in self.fps:
            if f.uuid not in skip:
                out += [f.pad_shape(p) for p in f.pads if p.copper or p.kind == "np_thru_hole"]
        return out


def _xy(s: str | None) -> tuple:
    v = [_num(x) for x in (s or "").split()]
    return (v[0], v[1]) if len(v) >= 2 else (0.0, 0.0)


def _footprint(i: int, node: str) -> Footprint:
    at = [_num(x) for x in _field(node, "at").split()]
    props = dict(re.findall(r'\n\t\t\(property "(Reference|Value)" "((?:[^"\\]|\\.)*)"', node))
    pads = []
    for p in _children(node, 2, "pad"):
        m = re.match(r'\(pad "((?:[^"\\]|\\.)*)" (\S+) (\S+)', p)
        pat = [_num(x) for x in re.search(r"\n\t\t\t\(at ([^)]*)\)", p).group(1).split()]
        size = [_num(x) for x in re.search(r"\n\t\t\t\(size ([^)]*)\)", p).group(1).split()]
        lay = re.search(r"\n\t\t\t\(layers ([^)]*)\)", p)
        net = re.search(r'\n\t\t\t\(net "((?:[^"\\]|\\.)*)"\)', p)
        if re.search(r"\n\t\t\t\(net \d+", p):
            raise ValueError("numeric-net board format: save it with KiCad 10 first")
        pads.append(Pad(m.group(1), m.group(2), (pat[0], pat[1]), pat[2] if len(pat) > 2 else 0.0,
                        (size[0], size[1]), tuple(_strs(lay.group(1) if lay else "")), net.group(1) if net else None))
    court = None
    xs, ys = [], []
    for kind in ("fp_rect", "fp_line", "fp_poly", "fp_circle"):
        for g in _children(node, 2, kind):
            if not re.search(r'\(layer "[FB]\.CrtYd"\)', g):
                continue
            for x, y in re.findall(r"\((?:start|end|xy|center) (-?[\d.]+) (-?[\d.]+)\)", g):
                xs.append(_num(x)); ys.append(_num(y))
    if xs:
        court = (min(xs), min(ys), max(xs), max(ys))
    return Footprint(i, _str(_field(node, "uuid")), props.get("Reference", "?"), props.get("Value", ""),
                     (at[0], at[1]), at[2] if len(at) > 2 else 0.0, _str(_field(node, "layer")), pads, court)


def load(text: str) -> Board:
    b = Board(text, split_top(text))
    xs, ys = [], []
    for i, (s, e) in enumerate(b.spans):
        node = text[s:e]
        tag = _tag(node)
        if tag in ("segment", "via", "zone") and re.search(r"\n\t\t\(net \d+", node):
            raise ValueError("numeric-net board format: save it with KiCad 10 first")
        if tag == "layers":
            b.copper = [m for m in re.findall(r'\(\d+ "([^"]+)"', node) if COPPER_RE.match(m)]
            b.copper.sort(key=lambda n: (n != "F.Cu", n == "B.Cu", n))
        elif tag == "segment":
            b.segs.append(Seg(i, _str(_field(node, "uuid")), _xy(_field(node, "start")), _xy(_field(node, "end")),
                              _num(_field(node, "width")), _str(_field(node, "layer")), _str(_field(node, "net"))))
        elif tag == "via":
            b.vias.append(Via(i, _str(_field(node, "uuid")), _xy(_field(node, "at")), _num(_field(node, "size")),
                              _num(_field(node, "drill")), _str(_field(node, "net"))))
        elif tag == "footprint":
            b.fps.append(_footprint(i, node))
        elif tag == "zone":
            layers = _strs(_field(node, "layer")) + _strs(_field(node, "layers"))
            poly = _children(node, 2, "polygon")
            pts = [(_num(x), _num(y)) for x, y in re.findall(r"\(xy (-?[\d.]+) (-?[\d.]+)\)", poly[0])] if poly else []
            b.zones.append(Zone(i, _str(_field(node, "uuid")), _str(_field(node, "net")) or None, tuple(layers),
                                "\n\t\t(keepout" in node, pts))
        elif tag.startswith("gr_") and '(layer "Edge.Cuts")' in node:
            for x, y in re.findall(r"\((?:start|end|xy|mid) (-?[\d.]+) (-?[\d.]+)\)", node):
                xs.append(_num(x)); ys.append(_num(y))
    if xs:
        b.outline = (min(xs), min(ys), max(xs), max(ys))
    return b


# ----------------------------------------------------------------------------- ops (pure)
def _uid(vid: str, n: int) -> str:
    return str(_uuid.uuid5(NAMESPACE, f"{vid}:{n}"))


def seg_text(a, b, w, layer, net, uid) -> str:
    return (f'(segment\n\t\t(start {fmt(a[0])} {fmt(a[1])})\n\t\t(end {fmt(b[0])} {fmt(b[1])})\n\t\t(width {fmt(w)})\n'
            f'\t\t(layer "{layer}")\n\t\t(net "{net}")\n\t\t(uuid "{uid}")\n\t)')


def via_text(at, size, drill, layers, net, uid) -> str:
    return (f'(via\n\t\t(at {fmt(at[0])} {fmt(at[1])})\n\t\t(size {fmt(size)})\n\t\t(drill {fmt(drill)})\n'
            f'\t\t(layers "{layers[0]}" "{layers[1]}")\n\t\t(net "{net}")\n\t\t(uuid "{uid}")\n\t)')


def keepout_text(layer, pts, uid) -> str:
    xy = " ".join(f"(xy {fmt(x)} {fmt(y)})" for x, y in pts)
    return (f'(zone\n\t\t(net "")\n\t\t(layer "{layer}")\n\t\t(uuid "{uid}")\n\t\t(name "planted_cut_2542")\n'
            f'\t\t(hatch none 0.5)\n\t\t(connect_pads\n\t\t\t(clearance 0)\n\t\t)\n\t\t(min_thickness 0.25)\n'
            f'\t\t(keepout\n\t\t\t(tracks allowed)\n\t\t\t(vias allowed)\n\t\t\t(pads allowed)\n'
            f'\t\t\t(copperpour not_allowed)\n\t\t\t(footprints allowed)\n\t\t)\n'
            f'\t\t(placement\n\t\t\t(enabled no)\n\t\t\t(sheetname "")\n\t\t)\n'
            f'\t\t(fill\n\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t)\n'
            f'\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n\t)')


def _set_line(node: str, name: str, value: str) -> str:
    out, n = re.subn(r"(\n\t\t\(" + re.escape(name) + r")(?:\s[^()\n]*)?\)", lambda m: f"{m.group(1)} {value})", node, count=1)
    if n != 1:
        raise ValueError(f"no ({name} ...) line to rewrite")
    return out


def apply_ops(board: Board, ops: list, vid: str) -> str:
    """The variant's text: ``board`` with ``ops`` applied. Pure — no KiCad, no search."""
    by_uuid = {x.uuid: x for x in board.segs + board.vias + board.fps + board.zones}
    delete, replace, add = set(), {}, []
    via_proto = max(board.vias, key=lambda v: sum(w.size == v.size for w in board.vias)) if board.vias else None

    def cur(i):
        return replace.get(i, board.node(i))

    for op in ops:
        k = op["op"]
        if k == "delete_net_copper":
            delete |= {x.i for x in board.segs + board.vias if x.net == op["net"]}
        elif k == "delete":
            delete |= {by_uuid[u].i for u in op["uuids"]}
        elif k == "move_fp":
            f = board.fp(op["ref"])
            at = f"{fmt(op['to'][0])} {fmt(op['to'][1])}" + (f" {fmt(f.rot)}" if f.rot else "")
            replace[f.i] = _set_line(cur(f.i), "at", at)
        elif k == "set_width":
            for u in op["uuids"]:
                replace[by_uuid[u].i] = _set_line(cur(by_uuid[u].i), "width", fmt(op["w"]))
        elif k == "add_seg":
            add.append(seg_text(op["a"], op["b"], op["w"], op["layer"], op["net"], _uid(vid, len(add))))
        elif k == "add_via":
            size, drill = (op.get("size") or via_proto.size), (op.get("drill") or via_proto.drill)
            add.append(via_text(op["at"], size, drill, (board.copper[0], board.copper[-1]), op["net"], _uid(vid, len(add))))
        elif k == "add_keepout":
            add.append(keepout_text(op["layer"], op["pts"], _uid(vid, len(add))))
        else:
            raise ValueError(f"unknown op {k!r}")
    out, pos = [], 0
    for i, (s, e) in enumerate(board.spans):
        if i in delete:
            ws = s
            while ws > pos and board.text[ws - 1] in " \t":
                ws -= 1
            if ws > pos and board.text[ws - 1] == "\n":
                ws -= 1
            out.append(board.text[pos:ws]); pos = e
        elif i in replace:
            out.append(board.text[pos:s]); out.append(replace[i]); pos = e
    tail = board.text[pos:]
    close = tail.rstrip().rfind(")")
    out.append(tail[:close].rstrip("\n"))
    out += [f"\n\t{t}" for t in add]
    out.append("\n" + tail[close:])
    return "".join(out)


def node_diff(base_text: str, var_text: str) -> dict:
    """What differs between two boards, by top-level node: removed / added / changed.

    Nodes are keyed by uuid (by their whole text when they have none). ``changed`` maps
    uuid -> the lines that differ, so a test can assert a moved footprint changed its
    ``(at`` line and nothing else."""
    def nodes(t):
        out = {}
        for s, e in split_top(t):
            n = t[s:e]
            u = _str(_field(n, "uuid"))
            out[u or n] = n
        return out
    a, b = nodes(base_text), nodes(var_text)
    changed = {}
    for u in a.keys() & b.keys():
        if a[u] != b[u]:
            la, lb = a[u].split("\n"), b[u].split("\n")
            changed[u] = ([x.strip() for x in la if x not in lb], [x.strip() for x in lb if x not in la])
    return {"removed": {u: _tag(a[u]) for u in a.keys() - b.keys()},
            "added": {u: b[u] for u in b.keys() - a.keys()},
            "changed": changed}
