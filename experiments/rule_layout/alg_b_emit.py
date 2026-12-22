"""The last step of arm B: what `kit.Drawing` writes, minus the drawing debris.

    Sheet(spec)      a kit.Drawing whose `emit`
      * puts each PWR_FLAG on the drawn wire or glyph of its net (a row of loose flags only where nothing is free);
      * marks a net that only signal inputs read as fed from outside the sheet (a small port with an output pin), so that the
        ERC sees a source and the reader is not told that a signal is a supply;
      * puts the no-connect cross of a pin with a number of two or more characters one step out, clear of the number;
      * draws no junction dot where only pins that lie on one another meet.
"""
from __future__ import annotations

import re
from collections import defaultdict

from alg_b_rails import Scene
from kit import Drawing, G, _on, is_ground_net
from silkroute.schematic.authoring.sch import emit as E
from silkroute.schematic.authoring.sch.power_symbols import emit_power_symbol
from silkroute.schematic.authoring.sch.uuids import deterministic_uuid

PORT = "rule_layout:SOURCE"
_FONT = "(effects (font (size 1.27 1.27)))"
_PORT_BLOCK = (
    f'\t(symbol "{PORT}"\n\t\t(pin_numbers (hide yes))\n\t\t(pin_names (offset 0) (hide yes))\n\t\t(exclude_from_sim no)\n'
    '\t\t(in_bom no)\n\t\t(on_board no)\n'
    + "".join(f'\t\t(property "{k}" "{v}" (at 0 0 0) {"(hide yes) " if h else ""}{_FONT})\n' for k, v, h in (
        ("Reference", "#PWR", 1), ("Value", "SOURCE", 1), ("Footprint", "", 1), ("Datasheet", "", 1), ("Description", "", 1)))
    + '\t\t(symbol "SOURCE_0_1"\n\t\t\t(polyline (pts (xy 0 0) (xy -0.762 0.762) (xy -2.286 0.762) (xy -2.286 -0.762) (xy -0.762 -0.762) '
    '(xy 0 0))\n\t\t\t\t(stroke (width 0) (type default)) (fill (type none))))\n'
    f'\t\t(symbol "SOURCE_1_1"\n\t\t\t(pin output line (at 0 0 180) (length 0)\n\t\t\t\t(name "" {_FONT}) (number "1" {_FONT})))\n\t)')


def _r(p):
    return (round(p[0], 4), round(p[1], 4))


class Sheet(Drawing):
    _ends = ()                                                        # points where an emitted flag or port sits

    def __post_init__(self):
        super().__post_init__()
        self.local = set()                                            # glyphs that stay beside their part: never drawn as a rail

    def junctions(self):
        """Dots where three or more ends meet; pins that lie on one another count once."""
        ends, segs = defaultdict(int), defaultdict(list)
        for n, a, b in self.wires:
            ends[a] += 1
            ends[b] += 1
            segs[n].append((a, b))
        pins = {(q.at, q.ref): q.net for r in self.parts for q in self.pins(r)}
        for at, _ref in pins:
            ends[at] += 1
        for p in [*[g[1] for g in self.powers], *self._ends]:
            ends[p] += 1
        out = set()
        for n, ss in segs.items():
            for p in {p for s in ss for p in s} | {at for (at, _ref), net in pins.items() if net == n}:
                through = sum(1 for a, b in ss if p not in (a, b) and _on(p, a, b))
                if ends[p] + 2 * through >= 3 and any(p in s or _on(p, *s) for s in ss):
                    out.add(p)
        out |= {p for p in self._ends if ends[p] >= 3}                # a flag on the side of two pins that meet
        return sorted(out)

    # --- where a flag goes
    def flag_spot(self, net, sc):
        """(point on the net, end of the stub (the same point when there is none), rotation) of a PWR_FLAG, or None.

        Best on the node of the net's own glyph, pointing sideways (one node, one dot); then at an end of a drawn rail, away from
        the pins of a chip; then along the rail; last on a short stub of its own."""
        mine = [(a, b) for n, a, b in self.wires if n == net]
        flat = [(a, b) for a, b in mine if a[1] == b[1]]
        glyphs = [g for g in self.powers if g[0] == net]
        nodes = {g[1] for g in glyphs}
        want = 180 if is_ground_net(net) or any(g[2] % 360 == 180 for g in glyphs) else 0
        pins = [(q.at, q.out, q.ref) for r in self.parts for q in self.pins(r) if q.net == net]
        points = nodes | {_r((min(a[0], b[0]) + i * G, a[1])) for a, b in flat for i in range(round(abs(a[0] - b[0]) / G) + 1)}
        points |= {q for w in mine for q in w} | {at for at, out, _r2 in pins if out[0] == 0}
        chips = [at for at, _o, r in pins if len(self.pins(r)) > 2]
        chips += [at for at, o, r in pins if o[0] and r[0] in "JP"]
        reads = {at for at, out, r in pins if out[0] and len(self.pins(r)) > 2 and re.match(r"Amplifier|Comparator", self.parts[r].symbol)}
        digits = []                                                   # pin numbers: over a level pin, left of an upright one
        for r in self.parts:
            b = self.body(r)
            for q in self.pins(r) if len(self.pins(r)) > 2 else ():
                (x, y), e = q.at, (min(max(q.at[0], b[0]), b[2]), min(max(q.at[1], b[1]), b[3]))
                digits.append((min(x, e[0]), y - 1.7, max(x, e[0]), y - .1) if q.out[0] else (x - 1.7, min(y, e[1]), x - .1, max(y, e[1])))
        best = None
        for p in sorted(points):
            far = min([abs(p[0] - g[0]) + abs(p[1] - g[1]) for g in nodes] or [20.0]) / G
            ways = {(o[0] - p[0] > 0) - (o[0] - p[0] < 0) for w in flat if p in w for o in w if o != p}
            through = any(_on(p, a, b) and p not in (a, b) for a, b in flat)
            at = 0 if p in nodes else 1.2 if len(ways) == 1 and not through else 2.4
            at += .02 * far + .3 * (p in self.local) + 1.5 * any(abs(p[0] - c[0]) < 5 * G and abs(p[1] - c[1]) < 5 * G for c in chips if p not in nodes)
            at += 5 * any(abs(p[0] - c[0]) + abs(p[1] - c[1]) < 6 * G for c in reads)       # it is no mark on a signal input
            held = [g for g in self.powers if g[1] == p]
            for rot, (dx, dy) in {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}.items():
                for k in (0, 2, 3, 4):
                    if k and dy:
                        continue
                    q = _r((p[0] + dx * k * G, p[1]))
                    turn = want if k else rot
                    ux, uy = (0, 1 if turn else -1) if k else (dx, dy)
                    cost = at + (3 if k else 0) + (.4 if ux else 0 if turn == want else 1.5)
                    if best and cost >= best[0]:
                        continue
                    if any(w for w in mine if not k and p in w or q != p and q in w for o in w
                           if (o[0] - q[0]) * ux > 1e-6 and o[1] == q[1] or (o[1] - q[1]) * uy > 1e-6 and o[0] == q[0]):
                        continue                                      # a wire leaves the node on that side
                    tip = sorted((q[0] + ux * 1.3, q[0] + ux * 2.6)) if ux else (q[0] - 1.05, q[0] + 1.05)
                    end = sorted((q[1] + uy * 1.3, q[1] + uy * 2.6)) if uy else (q[1] - 1.05, q[1] + 1.05)
                    bx = (tip[0], end[0], tip[1], end[1])
                    self.powers = [g for g in self.powers if g not in held]
                    ok = sc.clear(bx, .2 if ux else .3) and not any(bx[0] < o[2] and o[0] < bx[2] and bx[1] < o[3] and o[1] < bx[3] for o in digits)
                    self.powers += held
                    if not ok or any(bx[0] < o[2] and o[0] < bx[2] and bx[1] < o[3] and o[1] < bx[3] for g in held for o in self.glyph_boxes(*g)
                                     if not ux) or k and not sc.free(net, p, q, held, (p,)):
                        continue
                    if any(bx[0] - .5 < v < bx[2] + .5 and bx[1] < o[3] and o[1] < bx[3] for _t, o in self.regions for v in (o[0], o[2])) or \
                            any(bx[1] - .5 < v < bx[3] + .5 and bx[0] < o[2] and o[0] < bx[2] for _t, o in self.regions for v in (o[1], o[3])):
                        continue
                    best = (cost, p, q, turn if k else rot)
        return best[1:] if best else None

    def _source_spot(self, net):
        """Open wire end of a net, where what feeds it would come in: (point, rotation)."""
        ends = defaultdict(list)
        for n, a, b in self.wires:
            if n == net:
                ends[a].append(b)
                ends[b].append(a)
        busy = {q.at for r in self.parts for q in self.pins(r)}
        for p, qs in sorted(ends.items()):
            if len(qs) == 1 and p not in busy and qs[0][1] == p[1] and not any(_on(p, a, b) and p not in (a, b) for n, a, b in self.wires if n == net):
                return p, 0 if qs[0][0] > p[0] else 180
        return None

    def emit(self, flags=()):
        kinds = defaultdict(set)
        for r in self.parts:
            for q in self.pins(r):
                if q.net:
                    kinds[q.net].add(q.type)
        extra, loose, keep = [], [], self.wires
        self.wires, self._ends = list(self.wires), []
        su = deterministic_uuid("rule_layout/sheet")
        try:
            for n in sorted(n for n, k in kinds.items() if k == {"input"}):
                at = self._source_spot(n)
                if at is None:
                    loose.append(n)
                    continue
                extra.append((PORT, n, *at, f"s{len(extra)}"))
            if any(x[0] == PORT for x in extra):
                self.cat._preloaded[PORT] = _PORT_BLOCK
                self.cat.ensure(PORT)
            for n in sorted({*flags, *loose}):
                got = self.flag_spot(n, Scene(self))
                if got is None:
                    continue
                p, q, rot = got
                if p != q:
                    self.wire(n, p, q)
                self._split(n, p)
                self._ends.append(q)
                extra.append(("power:PWR_FLAG", n, q, rot, f"f{len(extra)}"))
                self.cat.ensure("power:PWR_FLAG")
            done = {x[1] for x in extra}
            moves = self._crosses()
            text = self._quiet(super().emit([n for n in [*flags, *loose] if n not in done]))
        finally:
            self.wires, self._ends = keep, ()
        for old, new in moves:
            text = text.replace(old, new)
        syms = [emit_power_symbol(lib, n, at, rot, deterministic_uuid(f"x/{s}"), su, s, show_value=False) for lib, n, at, rot, s in extra]
        i = text.index("\t(sheet_instances")
        return text[:i] + "".join(s + "\n" for s in syms) + text[i:]

    def _quiet(self, text):
        """The supply pins of an amplifier triangle print their names on the + and - of its inputs. The glyph at the pin names the
        supply, so the sheet's copy of such a symbol leaves those two names out."""
        for lib in sorted({p.symbol for p in self.parts.values() if re.match(r"Amplifier|Comparator", p.symbol)}):
            i = text.find(f'(symbol "{lib}"')
            if i < 0:
                continue
            depth, j = 0, i
            while True:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
                if not depth:
                    break
            nums = {q.num for r, p in self.parts.items() if p.symbol == lib for q in self.pins(r) if q.out[1]}
            block = re.sub(r'(\(pin\s+\w+\s+\w+(?:(?!\(pin\s).)*?\(name\s+")([^"]*)("(?:(?!\(pin\s).)*?\(number\s+"([^"]*)")',
                           lambda q: q[1] + ("" if q[4] in nums else q[2]) + q[3], text[i:j], flags=re.DOTALL)
            text = text[:i] + block + text[j:]
        return text

    def _split(self, net, p):
        """A flag in the middle of a wire connects only where the wire ends."""
        out = []
        for n, a, b in self.wires:
            out += [(n, a, p), (n, p, b)] if n == net and p not in (a, b) and _on(p, a, b) else [(n, a, b)]
        self.wires = out

    def _crosses(self):
        """[(no-connect as the kit writes it, the same one step further out on a short wire)]."""
        sc, out = Scene(self, True), []
        for r in self.parts:
            for q in self.pins(r):
                if q.net is not None or q.type == "no_connect" or len(q.num) < 2:
                    continue
                to = _r((q.at[0] + q.out[0] * G, q.at[1] + q.out[1] * G))
                x0, x1 = sorted((q.at[0] + q.out[0] * .1, to[0] + q.out[0] * .7))
                y0, y1 = sorted((q.at[1] + q.out[1] * .1, to[1] + q.out[1] * .7))
                box = (x0, y0 - .7, x1, y1 + .7) if q.out[1] == 0 else (x0 - .7, y0, x1 + .7, y1)
                if sc.clear(box):
                    u = deterministic_uuid(f"nc/{r}/{q.num}")
                    out.append((E.emit_no_connect(q.at, u), E.emit_no_connect(to, u) + "\n" +
                                E.emit_wire_segment(q.at, to, deterministic_uuid(f"ncw/{r}/{q.num}"))))
        return out
