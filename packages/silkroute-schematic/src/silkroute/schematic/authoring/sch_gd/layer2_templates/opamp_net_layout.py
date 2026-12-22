"""#557 — draw an op-amp network by the rules a person uses.

Read off the owner's redraws of three reference circuits (#536, #539, #542), and
stated for any network ``opamp_net_graph.read`` can reduce:

* **Feedback wires back.** A branch from the output side to an input is a horizontal
  row on that input's side of the op-amp: below it for the lower input, above it for
  the upper. A column at the input and one at the net it comes from close the loop.
* **Rows stack outward**, branches from the output itself first, those from further
  along the output chain outside them, those from a later stage outside all.
* **Input branches** end on the input pin's own row, coming from the left. When both
  inputs carry something there, the lower one's moves out to its first feedback row.
* **The output chain** runs right on the output's row; the next stage's input row is
  level with the output that feeds it.
* **A shunt to ground hangs down, a shunt to a supply stands up.**

Everything is drawn: :func:`plan` answers ``None`` rather than leave a net open, cross
two nets or run a wire through a body, so what it returns needs no label to connect.

Coordinates are screen millimetres, y down.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .opamp_net_graph import Network, Parallel, Part, Series

P = 2.54                        # the pin pitch: every column and row sits on it
STUB = P                        # a wire between a part's pad and the node it serves
CAPTION = 3.81                  # a text line above and below a lying part
HANG = 5.08                     # what a rail glyph needs past a shunt's far pad
SIDE = 7.62                     # a standing part's half pitch: body, then its captions
ROW_GAP = P


@dataclass
class Block:
    """A drawing grown rightward from ``(0, 0)`` to ``(w, 0)``."""
    w: float = 0.0
    up: float = CAPTION         # room taken above / below the row
    down: float = CAPTION
    parts: list = field(default_factory=list)       # (Part, x, y, "h" | "v")
    wires: list = field(default_factory=list)       # (net, (x, y), (x, y))
    h: int = 1                                      # rows stacked in it


def _shift(block: Block, dx: float, dy: float) -> tuple:
    return ([(p, x + dx, y + dy, o) for p, x, y, o in block.parts],
            [(n, (a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)) for n, a, b in block.wires])


class Drawing:
    """The accumulating picture, and what every net's shunts look like."""

    def __init__(self, net: Network, half):
        self.net, self.half = net, half     # half(ref): pad distance from the centre
        self.parts: list = []
        self.wires: list = []

    def add(self, block: Block, dx: float, dy: float) -> None:
        parts, wires = _shift(block, dx, dy)
        self.parts += parts
        self.wires += wires

    def wire(self, net: str, *points) -> None:
        self.wires += [(net, a, b) for a, b in itertools.pairwise(points) if a != b]

    # --- shunts ------------------------------------------------------------

    def _hang(self, tree, near: str, sign: float) -> Block:
        """One shunt chain from ``(0, 0)`` downward (``sign`` +1) or upward."""
        items = tree.items if isinstance(tree, Series) else (tree,)
        joints = tree.joints if isinstance(tree, Series) else ()
        out, y, net = Block(w=0.0, up=0.0, down=0.0), 0.0, near
        for i, part in enumerate(items):
            h = self.half(part.ref)
            top = y + sign * STUB
            out.wires.append((net, (0.0, y), (0.0, top)))
            out.parts.append((part, 0.0, top + sign * h, "v+" if sign > 0 else "v-"))
            y = top + sign * 2 * h
            net = joints[i] if i < len(joints) else net
        reach = abs(y) + HANG
        out.up, out.down = (0.0, reach) if sign > 0 else (reach, 0.0)
        return out

    def shunts(self, net: str) -> tuple:
        """``(columns, up, down)``: the shunts of ``net``, one going up and one going
        down sharing a column (a bias divider reads as one)."""
        ups = [self._hang(t, net, -1.0) for t, r in self.net.shunts.get(net, ())
               if not self.net.is_ground(r)]
        downs = [self._hang(t, net, 1.0) for t, r in self.net.shunts.get(net, ())
                 if self.net.is_ground(r)]
        cols = list(itertools.zip_longest(ups, downs))
        return (cols, max((b.up for b in ups), default=0.0),
                max((b.down for b in downs), default=0.0))

    def shunt_row(self, net: str, direction: float = 1.0) -> Block:
        """The shunts of ``net`` side by side along its row, ending clear of the last."""
        cols, up, down = self.shunts(net)
        out = Block(w=0.0, up=max(CAPTION, up), down=max(CAPTION, down))
        x = 0.0
        for i, col in enumerate(cols):
            x = SIDE * (1 + 2 * i) if i else 0.0
            for b in col:
                if b is not None:
                    parts, wires = _shift(b, direction * x, 0.0)
                    out.parts += parts
                    out.wires += wires
        if x:
            out.wires.append((net, (0.0, 0.0), (direction * x, 0.0)))
        out.w = x
        return out

    # --- branches ----------------------------------------------------------

    def branch(self, tree, left: str, right: str, grow: float) -> Block:
        """``tree`` lying on its row between nets ``left`` and ``right``; parallel
        members stack below the row (``grow`` +1) or above it."""
        if isinstance(tree, Part):
            h = self.half(tree.ref)
            w = 2 * (h + STUB)
            return Block(w=w, parts=[(tree, w / 2, 0.0, "h")],
                         wires=[(left, (0.0, 0.0), (STUB, 0.0)),
                                (right, (w - STUB, 0.0), (w, 0.0))])
        if isinstance(tree, Series):
            return self._chain(tree, left, right, grow)
        return self._stack([self.branch(t, left, right, grow) for t in tree.items],
                           left, right, grow)

    def _chain(self, tree, left: str, right: str, grow: float) -> Block:
        out, x, near = Block(), 0.0, left
        for i, item in enumerate(tree.items):
            far = tree.joints[i] if i < len(tree.joints) else right
            b = self.branch(item, near, far, grow)
            parts, wires = _shift(b, x, 0.0)
            out.parts += parts
            out.wires += wires
            out.up, out.down = max(out.up, b.up), max(out.down, b.down)
            out.h = max(out.h, b.h)
            x += b.w
            if i < len(tree.joints):
                hung = self.shunt_row(far)
                parts, wires = _shift(hung, x, 0.0)
                out.parts += parts
                out.wires += wires
                out.up, out.down = max(out.up, hung.up), max(out.down, hung.down)
                x += hung.w
            near = far
        out.w = x
        return out

    def _stack(self, blocks: list, left: str, right: str, grow: float) -> Block:
        w = max(b.w for b in blocks) + 2 * P
        out, y = Block(w=w, up=0.0, down=0.0, h=sum(b.h for b in blocks)), 0.0
        for i, b in enumerate(blocks):
            if i:
                prev = blocks[i - 1]
                y += grow * _snap_up((prev.down + b.up if grow > 0 else prev.up + b.down)
                                     + ROW_GAP)
            x = _snap((w - b.w) / 2)
            parts, wires = _shift(b, x, y)
            out.parts += parts
            out.wires += [*wires, (left, (0.0, y), (x, y)), (right, (x + b.w, y), (w, y))]
            out.up, out.down = max(out.up, b.up - y), max(out.down, b.down + y)
        if y:
            out.wires += [(left, (0.0, 0.0), (0.0, y)), (right, (w, 0.0), (w, y))]
        return out


def _snap(v: float) -> float:
    return round(v / P) * P


def _snap_up(v: float) -> float:
    return -(-round(v, 4) // P) * P


@dataclass
class Stage:
    """One op-amp's drawn cell, the op-amp's centre at the origin."""
    draw: Drawing
    feed: tuple | None              # (net, x, y): where the previous stage joins
    columns: dict                   # input net -> (x, y of the outermost row, side)
    ends: dict                      # output-side net -> (x, y) of its column on the row


class _Cell:
    """One op-amp's cell being drawn (:meth:`build`). ``tips``: pad role -> pin tip with
    the op-amp's centre at the origin; ``prev_out``: the output that feeds this stage;
    ``later``: outputs of later stages (their feedback is drawn over all, by
    :func:`plan`); ``clear``: how far from the centre the supply pins and their
    capacitors reach."""

    def __init__(self, net: Network, gate, tips: dict, half, prev_out, later: set, clear: float):
        self.net, self.gate, self.tips, self.half = net, gate, tips, half
        self.prev_out, self.later, self.clear = prev_out, later, clear
        self.d = Drawing(net, half)
        self.out = gate.nets["out"]
        self.oy = tips["out"][1]
        self.inputs = {n for g in net.gates for n in (g.nets["in+"], g.nets["in-"]) if n}
        self.outputs = {g.nets["out"] for g in net.gates}
        self.ends: dict = {}            # output-side net -> its column
        self.feed = None
        self.columns: dict = {}
        self.info: dict = {}
        self.left_edge: dict = {}

    def build(self) -> Stage | None:
        if not self._output_side() or not self._read_inputs():
            return None
        # The lower pin first: the upper pin's row runs out over it, past its left edge.
        for k in sorted(self.info, key=lambda k: -self.info[k]["side"]):
            if not self._input(k):
                return None
        return Stage(draw=self.d, feed=self.feed, columns=self.columns,
                     ends={n: (cx, self.oy) for n, cx in self.ends.items()})

    # --- the output side ---------------------------------------------------

    def _output_side(self) -> bool:
        """The output's column, the chain running right from it, and their shunts."""
        d, net, out, oy = self.d, self.net, self.out, self.oy
        ox = self.tips["out"][0]
        x = ox + 2 * P
        d.wire(out, (ox, oy), (x, oy))
        self.ends = {out: x}
        line = [(far, t) for a, b, tree in net.branches
                for near, far, t in ((a, b, tree), (b, a, tree.turned()))
                if near == out and far not in self.inputs and far not in self.later
                and far != self.prev_out]
        if len(line) > 1:
            return False
        for far, t in line:
            b = d.branch(t, out, far, 1.0)
            d.add(b, x, oy)
            x += b.w
            self.ends[far] = x
        last = next(reversed(self.ends))
        mine = {self.gate.nets["in+"], self.gate.nets["in-"]}
        for name in self.ends:
            if not net.shunts.get(name) and name not in net.connectors:
                continue
            if name != last:
                return False
            # Past the column feedback uses, so nothing hangs in its way.
            fed_back = any(name in (a, b) and ({a, b} - {name}) & mine
                           for a, b, _t in net.branches)
            at = self.ends[name] + (SIDE if fed_back else 0.0)
            d.wire(name, (self.ends[name], oy), (at, oy))
            d.add(d.shunt_row(name), at, oy)
        return True

    # --- the inputs --------------------------------------------------------

    def _read_inputs(self) -> bool:
        """``info[pin]``: its feedback branches (nearest output net first), its input
        branches one per source, its side, its shunts and connector."""
        net, order = self.net, list(self.ends)
        upper = min(("in+", "in-"), key=lambda k: self.tips[k][1])
        for k in ("in+", "in-"):
            name = self.gate.nets[k]
            if not name:
                continue
            fb, ins = [], {}
            # A follower's input is its output's net: the branches on it are drawn there.
            for a, b, tree in net.branches if name != self.out else ():
                if name not in (a, b):
                    continue
                t, far = (tree, b) if a == name else (tree.turned(), a)
                if far in self.ends:
                    fb.append((order.index(far), t, far))
                elif far in self.later:
                    continue
                elif far in self.inputs and far != self.prev_out and far not in self.outputs:
                    return False                # a branch between two inputs
                else:
                    ins.setdefault(far, []).append(t.turned())
            if name == self.out:
                fb.append((0, None, self.out))  # and its feedback is a wire
            self.info[k] = {
                "net": name, "fb": sorted(fb, key=lambda f: f[0]),
                "ins": [(ts[0] if len(ts) == 1 else Parallel(tuple(ts)), src)
                        for src, ts in ins.items()],
                "side": -1.0 if k == upper else 1.0,
                "shunts": name != self.out and bool(net.shunts.get(name)),
                "conn": net.connectors.get(name)}
        return True

    def _input(self, k: str) -> bool:
        i, net, d = self.info[k], self.net, self.d
        name, side, py = i["net"], i["side"], self.tips[k][1]
        up = [s for s in net.shunts.get(name, ()) if not net.is_ground(s[1])]
        down = [s for s in net.shunts.get(name, ()) if net.is_ground(s[1])]
        outward, inward = (down, up) if side > 0 else (up, down)
        # With nothing to pass, shunts hang from the end of the column.
        at_end = i["shunts"] and bool(outward) and not inward and bool(i["fb"])
        col, first, last = self._feedback(k, at_end)
        self.columns[name] = (col, last, side)
        busy = any(o["ins"] or o["shunts"] or o["conn"]
                   for q, o in self.info.items() if q != k)
        # The inputs come in on the pin's own row, or on the first feedback row when
        # the other input has its own things to the left of the op-amp.
        entry = first if (busy and side > 0 and first is not None) else py
        left = col
        if at_end:
            row = d.shunt_row(name, -1.0)
            d.add(row, col, last)
            left = min(left, col - row.w - SIDE)
        elif i["shunts"]:
            if side < 0 and self.left_edge:
                left = min(left, min(self.left_edge.values()) - SIDE)
            row = d.shunt_row(name, -1.0)
            d.wire(name, (col, entry), (left, entry))
            d.add(row, left, entry)
            left -= row.w
        if i["conn"]:
            at = last if i["fb"] and side < 0 else entry
            d.wire(name, (col, at), (left - 2 * P, at))
            d.parts.append((Part(i["conn"][0], i["conn"][1], ""), left - 2 * P, at, "c"))
        return self._sources(k, col, left, entry)

    def _feedback(self, k: str, at_end: bool) -> tuple:
        """Draw the feedback rows of pin ``k``: ``(column, first row, last row)``."""
        i, d, oy = self.info[k], self.d, self.oy
        name, side, (px, py) = i["net"], i["side"], self.tips[k]
        blocks = [(None if t is None else d.branch(t, name, far, side), far)
                  for _o, t, far in i["fb"]]
        col = px - 2 * P
        for b, far in blocks:
            if b is not None:
                # A stack's own column keeps a standing part's room off the shunts'.
                lead = _snap_up(SIDE) if at_end and b.h > 1 else 0.0
                col = min(col, _snap(self.ends[far] - b.w - lead))
        d.wire(name, (px, py), (col, py))
        y, room, first = 0.0, 0.0, None
        for b, far in blocks:
            end = self.ends[far]
            step = room + ROW_GAP + (0.0 if b is None else (b.up if side > 0 else b.down))
            y += _snap_up(max(self.clear, step) if first is None else step)
            at = oy + side * y
            if b is None:
                d.wire(far, (col, at), (end, at))
            else:
                bx = end - b.w if b.h > 1 else _snap((col + end - b.w) / 2)
                d.add(b, bx, at)
                d.wire(name, (col, at), (bx, at))
                d.wire(far, (bx + b.w, at), (end, at))
            d.wire(far, (end, oy), (end, at))
            room = P if b is None else (b.down if side > 0 else b.up)
            first = at if first is None else first
        last = oy + side * y if blocks else py
        d.wire(name, (col, py), (col, last))
        return col, first, last

    def _sources(self, k: str, col: float, left: float, entry: float) -> bool:
        """The input branches of pin ``k``, one row each, ending at ``left``."""
        i, d = self.info[k], self.d
        name, side, base, width = i["net"], i["side"], entry, 0.0
        if i["ins"]:
            d.wire(name, (col, entry), (left, entry))
        for n, (t, src) in enumerate(i["ins"]):
            if src != self.prev_out and self.net.shunts.get(src):
                return False
            b = d.branch(t, src, name, side)
            if n:
                row = base + side * _snap_up(b.up + b.down + ROW_GAP)
                d.wire(name, (left, base), (left, row))
                base = row
            d.add(b, left - b.w, base)
            if src == self.prev_out:
                self.feed = (src, left - b.w, base)
            width = max(width, b.w)
        self.left_edge[k] = left - width
        return True


def _extent(d: Drawing, half) -> tuple:
    xs = [x for _n, a, b in d.wires for x in (a[0], b[0])]
    ys = [y for _n, a, b in d.wires for y in (a[1], b[1])]
    for p, x, y, o in d.parts:
        h = half(p.ref) if o != "c" else SIDE
        dx, dy = (h, CAPTION) if o == "h" else (SIDE, h + HANG)
        xs += [x - dx, x + dx]
        ys += [y - dy, y + dy]
    return min(xs), min(ys), max(xs), max(ys)


def plan(net: Network, tips_of, half, clear: float, mirrors: tuple) -> tuple | None:
    """``(drawing, {gate ref: (x, y, mirror)})`` for one choice of orientation per
    gate, or ``None``. ``tips_of(ref, mirror)``: pin tips about the op-amp's centre.
    The first gate's centre is the origin."""
    whole = Drawing(net, half)
    at: dict = {}
    outs = [g.nets["out"] for g in net.gates]
    stages: list = []
    edge = None
    for i, (gate, mirror) in enumerate(zip(net.gates, mirrors, strict=True)):
        st = _Cell(net, gate, tips_of(gate.ref, mirror), half, outs[i - 1] if i else None,
                   set(outs[i + 1:]), clear).build()
        if st is None or (i and st.feed is None):
            return None
        x0, _y0, x1, _y1 = _extent(st.draw, half)
        dx = dy = 0.0
        if i:
            px, py = stages[-1][0].ends[outs[i - 1]]
            pdx, pdy = stages[-1][1:]
            _n, fx, fy = st.feed
            dy = py + pdy - fy
            dx = _snap_up(max(px + pdx - fx, edge - x0 + P))
            whole.wire(outs[i - 1], (px + pdx, py + pdy), (fx + dx, fy + dy))
        parts, wires = _shift(Block(parts=st.draw.parts, wires=st.draw.wires), dx, dy)
        whole.parts += parts
        whole.wires += wires
        at[gate.ref] = (dx, dy, mirror)
        stages.append((st, dx, dy))
        edge = x1 + dx
    # Feedback from a later stage: rows outside everything, on the input's side.
    for j in range(len(net.gates)):
        for i in range(j):
            for a, b, tree in net.branches:
                for near, far, t in ((a, b, tree), (b, a, tree.turned())):
                    st, dx, dy = stages[i]
                    if far != outs[j] or near not in st.columns:
                        continue
                    col, last, side = st.columns[near]
                    _x0, y0, _x1, y1 = _extent(whole, half)
                    b2 = whole.branch(t, near, far, side)
                    y = _snap_up(y1 + b2.up + ROW_GAP) if side > 0 else \
                        -_snap_up(-y0 + b2.down + ROW_GAP)
                    ex, ey = stages[j][0].ends[far]
                    ex, ey = ex + stages[j][1], ey + stages[j][2]
                    bx = _snap((col + dx + ex - b2.w) / 2)
                    whole.add(b2, bx, y)
                    whole.wire(near, (col + dx, last + dy), (col + dx, y), (bx, y))
                    whole.wire(far, (bx + b2.w, y), (ex, y), (ex, ey))
    return whole, at
