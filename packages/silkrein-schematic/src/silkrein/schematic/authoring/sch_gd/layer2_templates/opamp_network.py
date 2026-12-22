"""opamp_network motif (#557) — one motif for a whole op-amp network.

The op-amp motifs before it each know one circuit. This one knows how op-amp
circuits are drawn: ``opamp_net_graph`` reads the parts between the op-amp pins as
series / parallel branches with shunts to the rails, and ``opamp_net_layout`` draws
the branches (feedback wires back in rows on its input's side, inputs from the left,
output to the right, ground down, supply up). A twin-T, a Wien bridge, a
phase-shift ladder, a Howland pump and a three-op-amp biquad are all the same motif.

**Orientation.** Every op-amp is tried both ways up: as the symbol comes, and
mirrored so that the inverting and the non-inverting input change places (its supply
pins change places with them). Each choice is drawn and checked; the cheapest clean
one is kept, by wire length and rows, with :data:`MIRROR_COST` against turning an
op-amp over for nothing.

**Clean or nothing.** A drawing is used only when every signal net of two or more
pins is one connected wire, no wire touches another net's wire or pin or runs through
a body, and no two bodies meet (:func:`faults`). Otherwise the motif declines and the
sheet is what it was.

**Yielding.** A network whose every part an earlier op-amp motif already places stays
with that motif. This one takes a network those leave parts of; registered after them,
it withdraws what they drew of it (``_retract_overlapping``).
"""
from __future__ import annotations

import dataclasses
import itertools

from .._util import _is_ground, _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from . import opamp_net_graph as graph
from . import opamp_net_layout as layout
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_net_names import Namer
from .primitive import Match, Primitive, TemplateContext, register

#: What turning an op-amp over costs, in mm of wire.
MIRROR_COST = 25.4
#: At most this many op-amps in one network (two orientations each).
MAX_GATES = 4
#: An op-amp's Reference and Value: beside its nose, over and under the output wire.
_GATE_CAPTIONS = ((2.54, -5.08, "left"), (2.54, 5.08, "left"))
_GRID = 1.27
#: A caption character's advance at the default text size.
_CHAR_MM = 1.1
_EPS = 1e-6
#: The op-amp motifs a network is left to when they place all of it.
_SPECIALISTS = ("opamp_", "instrumentation_amp", "transimpedance_amp")


def _seg_hits_box(a, b, box, inset: float = 0.05) -> bool:
    return (min(a[0], b[0]) < box[2] - inset and max(a[0], b[0]) > box[0] + inset
            and min(a[1], b[1]) < box[3] - inset and max(a[1], b[1]) > box[1] + inset)


def _meet(a, b, c, d) -> bool:
    """Do two axis-aligned segments share a point?"""
    return all(min(a[k], b[k]) <= max(c[k], d[k]) + _EPS
               and min(c[k], d[k]) <= max(a[k], b[k]) + _EPS for k in (0, 1))


def _on(p, a, b) -> bool:
    return _meet(p, p, a, b)


def faults(wires: list, pins: dict, net_of: dict, bodies: dict, want: dict) -> list:
    """Why a drawing may not ship, as short strings; ``[]`` when clean.

    ``wires``: ``(net, a, b)``; ``pins``: ``{(ref, pad): xy}``; ``net_of``: pin -> net;
    ``bodies``: ``{ref: box}``; ``want``: ``{net: [(ref, pad)]}`` to be joined."""
    out: list = []
    for net, a, b in wires:
        if abs(a[0] - b[0]) > _EPS and abs(a[1] - b[1]) > _EPS:
            out.append(f"{net}: a slanted wire")
        for pin, xy in pins.items():
            if net_of.get(pin) != net and _on(xy, a, b):
                out.append(f"{net} touches {'.'.join(pin)}")
        out += [f"{net} runs through {ref}" for ref, box in bodies.items()
                if _seg_hits_box(a, b, box)]
    out += [f"{n1} meets {n2}" for (n1, a, b), (n2, c, d) in itertools.combinations(wires, 2)
            if n1 != n2 and _meet(a, b, c, d)]
    out += [f"{r1} on {r2}" for (r1, p), (r2, q) in itertools.combinations(bodies.items(), 2)
            if p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]]
    for net, members in want.items():
        segs = [(a, b) for n, a, b in wires if n == net]
        group = list(range(len(segs) + len(members)))

        def root(i, group=group):
            while group[i] != i:
                i = group[i]
            return i
        for i, j in itertools.combinations(range(len(segs)), 2):
            if _meet(*segs[i], *segs[j]):
                group[root(i)] = root(j)
        for k, pin in enumerate(members):
            for i, (a, b) in enumerate(segs):
                if _on(pins[pin], a, b):
                    group[root(i)] = root(len(segs) + k)
        if len({root(i) for i in range(len(segs), len(group))}) != 1:
            out.append(f"{net} is not one wire")
    return out


def _split_at_nodes(wires: list, points: list) -> list:
    """Wires cut at every point of their own net that lies on them, doubles dropped:
    a T connects in KiCad only where segments end."""
    out: dict = {}
    for net, a, b in wires:
        cuts = {a, b}
        for n, c, d in wires:
            if n == net:
                cuts |= {q for q in (c, d) if _on(q, a, b)}
        cuts |= {xy for n, xy in points if n == net and _on(xy, a, b)}
        for p, q in itertools.pairwise(sorted(cuts)):
            if abs(p[0] - q[0]) > _EPS or abs(p[1] - q[1]) > _EPS:
                out[(net, p, q)] = None
    return list(out)


class OpampNetworkPrimitive:
    """Op-amps and every two-pin part between their pins, drawn as one picture."""

    name = "opamp_network"
    #: What an earlier motif drew of these parts goes, even where the op-amp stays put.
    takes_over = True

    # --- reading -----------------------------------------------------------

    def _survey(self, ctx: TemplateContext):
        """``(nets, rails, grounds, gates, two_pin, connectors, supplies)``."""
        from ...sch.power_symbols import power_symbol_for
        nets = {n.name: [(str(r), str(p)) for r, p in n.nodes]
                for n in getattr(ctx.circuit, "nets", []) or []}
        net_of = {pin: n for n, m in nets.items() for pin in m}
        members: dict = {}
        for pin in net_of:
            members.setdefault(pin[0], []).append(pin[1])
        grounds = frozenset(n for n in nets if _is_ground(n))
        rails = set(grounds) | {n for n in nets if power_symbol_for(n)}
        found, supplies = [], {}
        for ref, part in ctx.part_at.items():
            roles = _gate_roles(ctx.catalog, _lib_id(part), int(getattr(part, "unit", 1) or 1))
            if len(roles) != 3 or any((ref, p) not in net_of for p in roles.values()):
                continue
            supplies[ref] = {k: p for k, p in _supply_pads(ctx.catalog, _lib_id(part)).items()
                             if (ref, p) in net_of}
            rails |= {net_of[(ref, p)] for p in supplies[ref].values()}
            found.append((ref, roles))
        gates = [graph.Gate(ref, roles, {k: None if net_of[(ref, p)] in rails
                                         else net_of[(ref, p)] for k, p in roles.items()})
                 for ref, roles in found]
        two, conn = set(), set()
        for ref, pads in members.items():
            symbol = ctx.symbol_of(ref) or ""
            if len(pads) != 2 or ref in supplies or not symbol:
                continue
            if symbol.startswith("Connector"):
                if sum(net_of[(ref, p)] in rails for p in pads) == 1:
                    conn.add(ref)
            elif len(ctx.catalog.pin_numbers(symbol)) == 2:
                two.add(ref)
        return nets, rails, grounds, gates, two, conn, supplies

    def detect(self, ctx: TemplateContext) -> list[Match]:
        nets, rails, grounds, gates, two, conn, supplies = self._survey(ctx)
        gates = [g for g in gates if g.nets["out"] is not None]
        out: list = []
        for group in self._groups(gates, nets, rails):
            if len(group) > MAX_GATES:
                continue
            net = graph.read(group, nets, two, rails, conn)
            if net is None or not (net.branches or net.shunts):
                continue
            net.grounds = grounds
            if self._drawn_elsewhere(ctx, net):
                continue
            first = net.gates[0]
            out.append(Match(
                primitive_name=self.name, anchor=PinRef(first.ref, first.pads["out"]),
                member_refs=tuple(sorted(net.refs())),
                meta={"network": net, "nets": nets, "rails": rails, "supplies": supplies}))
        return out

    @staticmethod
    def _groups(gates: list, nets: dict, rails: set) -> list:
        """Op-amps joined through two-pin parts, as lists."""
        near: dict = {}
        for name, m in nets.items():
            if name not in rails:
                for ref, _p in m:
                    near.setdefault(ref, set()).add(name)
        left = {g.ref: g for g in gates}
        out = []
        while left:
            stack, seen, group = [next(iter(left))], set(), []
            while stack:
                ref = stack.pop()
                if ref in seen:
                    continue
                seen.add(ref)
                if ref in left:
                    group.append(left.pop(ref))
                stack += [r for n in near.get(ref, ()) for r, _p in nets[n]]
            out.append(group)
        return out

    @staticmethod
    def _drawn_elsewhere(ctx, net) -> bool:
        """Do the op-amp motifs registered before this one place the whole network?"""
        from .primitive import iter_primitives
        got: set = set()
        for prim in iter_primitives():
            if prim.name.startswith(_SPECIALISTS) and prim.name != OpampNetworkPrimitive.name:
                for m in prim.detect(ctx):
                    got |= set(m.member_refs) | {m.anchor.ref}
        return net.refs() <= got

    # --- drawing -----------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        best = None
        gates = match.meta["network"].gates
        for mirrors in itertools.product((None, "x"), repeat=len(gates)):
            got = self._draw(match.meta, ctx, mirrors)
            if got is not None and (best is None or got[0] < best[0]):
                best = got
        return LocalLayout() if best is None else best[1]

    def _draw(self, m: dict, ctx, mirrors: tuple):
        """``(cost, LocalLayout)`` for one orientation of each gate, or ``None``."""
        from ...sch.geometry import body_world_bbox, pin_world_position
        net = m["network"]
        cat = ctx.catalog

        def posed(ref, xy=(0.0, 0.0), rot=0.0, mirror=None):
            return dataclasses.replace(ctx.part_at[ref], at_mm=xy, rotation_deg=rot,
                                       mirror=mirror)

        def pins_of(part) -> dict:
            return {str(p): pin_world_position(part, str(p), cat)
                    for p in cat.pin_numbers(ctx.symbol_of(part.ref))}

        def half(ref) -> float:
            a, b = pins_of(posed(ref)).values()
            return max(abs(a[0] - b[0]), abs(a[1] - b[1])) / 2

        def tips_of(ref, mirror) -> dict:
            pads = next(g.pads for g in net.gates if g.ref == ref)
            tips = pins_of(posed(ref, mirror=mirror))
            return {k: tips[p] for k, p in pads.items()}

        reach = max((abs(pins_of(posed(g.ref))[p][1]) for g in net.gates
                     for p in m["supplies"][g.ref].values()), default=5.08)
        got = layout.plan(net, tips_of, half, reach + 15.24, mirrors)
        if got is None:
            return None
        drawing, at = got
        first = ctx.part_at[net.gates[0].ref].at_mm
        ox, oy = (round(v / _GRID) * _GRID for v in first)

        def move(p):
            return (round(p[0] + ox, 4), round(p[1] + oy, 4))

        parts: dict = {}
        for ref, (x, y, mirror) in at.items():
            parts[ref] = posed(ref, move((x, y)), 0.0, mirror)
        for p, x, y, how in drawing.parts:
            part = self._turn(posed, pins_of, p, move((x, y)), how)
            if part is None:
                return None
            parts[p.ref] = part
        # A net with one pin has nothing to join: its label stands at the pin.
        wires = [(n, move(a), move(b)) for n, a, b in drawing.wires if len(m["nets"][n]) > 1]
        parts |= self._bypass(m, ctx, parts, posed, pins_of)
        pins = {(r, pad): (round(xy[0], 4), round(xy[1], 4))
                for r, p in parts.items() for pad, xy in pins_of(p).items()}
        net_of = {pin: n for n, mem in m["nets"].items() for pin in mem}
        want = {n: mem for n, mem in net.nodes.items() if len(mem) > 1}
        if any(pin not in pins for mem in want.values() for pin in mem):
            return None
        bodies = {r: body_world_bbox(p, ctx.symbol_of(r), cat) for r, p in parts.items()}
        conn = {ref for ref, _pad in net.connectors.values()}
        points = [(net_of[pin], xy) for pin, xy in pins.items() if pin in net_of]
        wires = _split_at_nodes(wires, points)
        why = faults(wires, pins, net_of, bodies, want)
        if why:
            return None
        cost = (sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for _n, a, b in wires)
                + MIRROR_COST * sum(mir is not None for mir in mirrors))
        hints = self._captions(net, parts, bodies, pins, conn)
        labels, leads, taken = self._names(m, parts, bodies, pins, net_of, hints, wires)
        wires = _split_at_nodes([*wires, *leads], points)
        return cost, LocalLayout(
            placed_parts={r: (p.at_mm, p.rotation_deg) for r, p in parts.items()},
            placed_mirror={r: p.mirror for r, p in parts.items() if p.mirror},
            wires=[WireSeg(a=a, b=b, net=n) for n, a, b in wires],
            handled_nets=frozenset({*want, *(lab.net for lab in labels)}),
            annotation_hints=hints,
            labels=labels,
            reserved=(self._room(wires, taken),))

    @staticmethod
    def _names(m: dict, parts: dict, bodies: dict, pins: dict, net_of: dict, hints: dict,
               wires: list) -> tuple:
        """The network's net names (``opamp_net_names``): ``(labels, lead wires,
        every box the drawing takes, texts and glyphs included)``."""
        net, rails = m["network"], m["rails"]
        boxes = [*bodies.values()]
        for ref, texts in hints.items():
            x, y = parts[ref].at_mm
            for text, (dx, dy, just) in zip((ref, parts[ref].value or ""), texts, strict=True):
                w = _CHAR_MM * len(str(text))
                x0 = x + dx - (0.0 if just == "left" else w / 2)
                boxes.append((x0, y + dy - 0.9, x0 + w, y + dy + 0.9))
        out_of = {}
        for (ref, pad), (x, y) in pins.items():
            b = bodies[ref]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            flat = abs(x - cx) - (b[2] - b[0]) / 2 > abs(y - cy) - (b[3] - b[1]) / 2
            out_of[(ref, pad)] = way = ((1 if x > cx else -1), 0) if flat \
                else (0, (1 if y > cy else -1))
            if net_of.get((ref, pad)) in rails:     # its glyph and the rail's name
                far = (x + 5.08 * way[0], y + 5.08 * way[1])
                boxes.append((min(x, far[0]) - 2.54, min(y, far[1]) - 2.54,
                              max(x, far[0]) + 2.54, max(y, far[1]) + 2.54))
        namer = Namer(wires, boxes, pins, net_of)
        outs = {g.nets["out"] for g in net.gates}
        ins = {n for g in net.gates for n in (g.nets["in+"], g.nets["in-"])} - outs
        labels, leads = [], []
        # The nets with one pin first: they have one place to go.
        for name in sorted(net.nodes, key=lambda n: (len(net.nodes[n]) > 1, n)):
            members = net.nodes[name]
            lone = (pins[members[0]], out_of[members[0]]) if len(members) == 1 else None
            side = 1 if name in outs or graph.is_output(name) else -1 if name in ins else 0
            got = namer.place(name, side, lone)
            if got is None:
                continue
            at, rot, just, legs = got
            labels.append(LabelGlyph(at=at, net=name, rotation=float(rot), justify=just))
            leads += [(name, a, b) for a, b in legs]
        return labels, leads, namer.boxes

    @staticmethod
    def _captions(net, parts: dict, bodies: dict, pins: dict, conn: set) -> dict:
        """Reference and Value where the redraws have them: over and under a lying
        part, one over the other at the right of a standing one."""
        gates = {g.ref for g in net.gates}
        out = dict.fromkeys(gates, _GATE_CAPTIONS)
        for ref, part in parts.items():
            if ref in gates:
                continue
            x0, y0, x1, y1 = bodies[ref]
            cx, cy = part.at_mm
            if ref in conn:                         # over and under its body, off its pins
                mid = round((x0 + x1) / 2 - cx, 4)
                out[ref] = ((mid, round(y0 - cy - 1.27, 4), ""),
                            (mid, round(y1 - cy + 1.27, 4), ""))
                continue
            a, b = (xy for (r, _p), xy in pins.items() if r == ref)
            if abs(a[1] - b[1]) < _EPS:             # lying
                out[ref] = ((0.0, round(y0 - cy - 1.27, 4), ""),
                            (0.0, round(y1 - cy + 1.27, 4), ""))
            else:
                dx = round(x1 - cx + 1.27, 4)
                out[ref] = ((dx, -1.27, "left"), (dx, 1.27, "left"))
        return out

    @staticmethod
    def _room(wires: list, boxes: list) -> tuple:
        """The box the drawing stands in: no other net's run goes through it."""
        boxes = [*boxes, *((*map(min, a, b), *map(max, a, b)) for _n, a, b in wires)]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    @staticmethod
    def _turn(posed, pins_of, part, xy, how: str):
        """``part`` at ``xy`` with its ``a`` pad left ("h"), up ("v+") or down ("v-");
        a connector ("c") with pad ``a`` ON ``xy``, body to the left."""
        for rot in (0.0, 90.0, 180.0, 270.0):
            for mirror in ((None, "x", "y") if how == "c" else (None,)):
                p = posed(part.ref, xy, rot, mirror)
                tips = pins_of(p)
                ax, ay = (tips[part.a][k] - xy[k] for k in (0, 1))
                if how == "c":
                    other = next(t for k, t in tips.items() if k != part.a)
                    if ax > 1.0 and abs(ay) < _EPS and abs(other[0] - tips[part.a][0]) < _EPS \
                            and other[1] > tips[part.a][1]:
                        return posed(part.ref, (xy[0] - ax, xy[1]), rot, mirror)
                elif (how == "h" and ax < -1.0 and abs(ay) < _EPS) \
                        or (how == "v+" and ay < -1.0 and abs(ax) < _EPS) \
                        or (how == "v-" and ay > 1.0 and abs(ax) < _EPS):
                    return p
        return None

    def _bypass(self, m: dict, ctx, parts: dict, posed, pins_of) -> dict:
        """The capacitors from an op-amp's supply rail to ground, each lying beside a
        supply pin that has none yet, its rail pad straight out from the pin. The
        rail's wire and glyph stay the router's."""
        nets, grounds = m["nets"], m["network"].grounds
        net_of = {pin: n for n, mem in nets.items() for pin in mem}
        poses, used = {}, set()
        for g in m["network"].gates:
            tips = pins_of(parts[g.ref])
            for pad in m["supplies"][g.ref].values():
                rail = net_of[(g.ref, pad)]
                if rail in grounds:
                    continue
                x, y = tips[pad]
                away = 1.0 if y > parts[g.ref].at_mm[1] else -1.0
                for ref, cpad in nets[rail]:
                    if ref in used or ref in parts or not ref.startswith("C"):
                        continue
                    pads = [p for r, p in net_of if r == ref]
                    far = next((p for p in pads if p != cpad), None)
                    if len(pads) != 2 or net_of[(ref, far)] not in grounds:
                        continue
                    row = round(y + away * layout.P, 4)
                    part = self._turn(posed, pins_of, graph.Part(ref, cpad, far),
                                      (x, row), "h")
                    if part is None:
                        continue
                    dx = x - pins_of(part)[cpad][0]
                    poses[ref] = dataclasses.replace(part, at_mm=(round(x + dx, 4), row))
                    used.add(ref)
                    break
        return poses


_opamp_network: Primitive = register(OpampNetworkPrimitive())
