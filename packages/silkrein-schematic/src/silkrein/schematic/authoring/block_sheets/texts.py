"""The last touches: loose wire ends, the marks of undriven nets, and texts clear of one another."""

from __future__ import annotations

import itertools
import math
import re

from ..rule_layout.grid import G, drawn_width, point
from ..rule_layout.scene import Scene
from ..rule_layout.sources import fed_nets, source_spot
from ..rule_layout.values import value_num
from .boxes import name_boxes, overlap, sources_struck
from .verdict import faults_of, worse
from .wiring import all_pins, copied, dangling, rewired, take_over, wire_graph

NEAR = 0.5  # mm between the words of a part and the name of a symbol


def sources_off_wires(d, done):
    """Such a wire ends before the other one, or beyond it; the name goes with its end."""

    def dark(d):
        """Names whose bar a wire of the row above covers, by the letters that KiCad draws."""
        out = 0
        for n, (x, y), side in d.labels:
            if n.startswith("~{") and side in ("left", "right"):
                wide = drawn_width(re.sub(r"~\{|\}", "", n)) * (1 if side == "right" else -1)
                x0, x1 = sorted((x, x + wide))
                out += any(
                    m != n
                    and a[1] == b[1]
                    and abs(a[1] - y + 2.54) < 0.4
                    and min(a[0], b[0]) < x1
                    and max(a[0], b[0]) > x0
                    for m, a, b in d.wires
                )
        return out

    for net in sources_struck(d):
        at, rot = source_spot(d, net)
        way = 1 if rot == 0 else -1  # towards the rest of the wire
        i, (_n, a, b) = next((i, w) for i, w in enumerate(d.wires) if w[0] == net and at in w[1:])
        foot, old = b if at == a else a, faults_of(d)
        long = round(abs(foot[0] - at[0]) / G)
        for k in sorted((k for k in range(-12, long)), key=lambda k: (abs(k), k)):
            tip = point((at[0] + way * k * G, at[1]))
            if not k or (k < 0 and not Scene(d).free(net, at, tip, touch=(at,))):
                continue
            new = copied(d)
            new.wires[i] = (net, *sorted((foot, tip)))
            new.labels = [
                (
                    n,
                    tip
                    if n == net and p[1] == at[1] and (p == at or (p[0] - tip[0]) * way < 0)
                    else p,
                    s,
                )
                for n, p, s in new.labels
            ]
            if (
                net not in sources_struck(new, 1.0)
                and dark(new) <= dark(d)
                and not worse(old, faults_of(new))
            ):
                take_over(d, new)
                done["marks of undriven nets off a wire"] += 1
                break


def ends_off(d, done):
    """A wire that runs on past its last name, pin or symbol is cut there; what underlines a name
    stays."""
    for net in sorted({n for n, *_ in d.wires} - set(fed_nets(d))):
        if not dangling(d, net):
            continue
        near = wire_graph(d, net)
        held = {q.at for q in all_pins(d) if q.net == net} | {
            at for n, at, *_ in d.powers if n == net
        }
        todo = sorted(p for p in near if len(near[p]) == 1 and p not in held)
        while todo:
            p = todo.pop()
            if p in held or len(near[p]) != 1:
                continue
            run = [p, next(iter(near[p]))]
            i = 0 if run[1][1] == p[1] else 1
            while run[-1] not in held and len(near[run[-1]]) == 2:
                new = next(q for q in near[run[-1]] if q != run[-2])
                if new[1 - i] != p[1 - i]:
                    break
                run.append(new)
            end = _under_name(d, net, p, run[-1], i)
            for a, b in itertools.pairwise(run):
                near[a].discard(b)
                near[b].discard(a)
            if end != run[-1]:
                near.setdefault(end, set()).add(run[-1])
                near[run[-1]].add(end)
            elif all(at != end for n, at, *_ in d.labels if n == net):
                todo.append(end)
            if end != p:
                done["loose wire ends cut"] += 1
        d.wires = rewired(d, net, near)


def _under_name(d, net, p, q, i):
    """How far from ``q`` towards its loose end ``p`` a wire is needed for the names of the net on
    it."""
    way, need = 1 if p[i] > q[i] else -1, 0.0
    for n, at, side in d.labels:
        if (
            n == net
            and at[1 - i] == p[1 - i]
            and min(p[i], q[i]) - 0.01 <= at[i] <= max(p[i], q[i]) + 0.01
        ):
            box = d.label_box(n, at, side)
            level = (side in ("left", "right")) == (i == 0)
            need = max(
                need,
                (at[i] - q[i]) * way,
                (box[i + 2 if way > 0 else i] - q[i]) * way if level else 0,
            )
    size = min(math.ceil(need / G - 0.01) * G, abs(p[i] - q[i]))
    end = [q[0], q[1]]
    end[i] = round(q[i] + way * size, 4)
    return tuple(end) if size > 0.01 else q


def notes_apart(d, done):
    """A comment that touches a symbol or the words of a part moves a little."""
    for i, (text, was) in enumerate(list(d.notes)):
        at = was
        near = [b for g in d.powers for b in d.glyph_boxes(*g)]
        near += [
            d.text_box(s, *c)
            for r in d.parts
            for s, c in zip((r, d.parts[r].value), d.captions(r), strict=False)
        ]
        if not any(overlap(d.note_box(text, at), b, -0.2) for b in near):
            continue
        d.notes.pop(i)
        rest = Scene(d)
        for x, y in sorted(
            itertools.product(range(-6, 7), repeat=2), key=lambda s: (abs(s[0]) + abs(s[1]), s)
        ):
            spot = point((at[0] + x * G, at[1] + y * G))
            if rest.clear(d.note_box(text, spot), 0.4) and not any(
                overlap(d.note_box(text, spot), b, -0.4) for b in near
            ):
                at = spot
                done["comments moved off a symbol"] += 1
                break
        d.notes.insert(i, (text, at))


def captions_apart(d, done):
    """The words of a small part stand clear of the names beside them."""
    for r in sorted(d.parts):
        was = d.captions(r)
        words = (r, d.parts[r].value)
        names = [b for g in d.powers for b in d.glyph_boxes(*g)[1:]]
        nets = [b for *_x, b in name_boxes(d)]
        if len(d.pins(r)) > 3 or not any(
            overlap(d.text_box(s, *c), b, -by)
            for s, c in zip(words, was, strict=True)
            for by, bs in ((NEAR, names), (0.1, nets))
            for b in bs
        ):
            continue
        d.text[r] = ((-1e4, -1e4, ""), (-1e4, -1e4, ""))
        rest = Scene(d)
        x0, y0, x1, y1 = d.body(r)
        tries = [
            tuple((x, round(y + k * NEAR, 4), j) for x, y, j in was)
            for k in (0.5, 1, 2, -0.5, -1, -2, 3, -3)
        ]
        if all(not q.out[1] for q in d.pins(r)):  # a part that lies: its words on the other side
            tries += [
                (((x0 + x1) / 2, y1 + 1.5, ""), ((x0 + x1) / 2, y1 + 3.4, "")),
                (((x0 + x1) / 2, y0 - 3.4, ""), ((x0 + x1) / 2, y0 - 1.5, "")),
            ]
        for to in tries:
            boxes = [d.text_box(s, *c) for s, c in zip(words, to, strict=True)]
            if all(
                rest.clear(b)
                and not any(
                    overlap(b, n, -by) for by, ns in ((NEAR, names), (0.1, nets)) for n in ns
                )
                for b in boxes
            ):
                d.text[r] = to
                done["words moved off a name"] += 1
                break
        else:
            d.text[r] = was


def divider_notes(d, done, readers):
    """``VDIV = 0.68 VBAT`` beside the name of a net between two resistors, supply to ground."""
    ends = {r: [q.net for q in d.pins(r)] for r in d.parts if d.kinds.get(r) == "resistor"}
    for net, at, _side in list(d.labels):
        mine = {r: next(iter({*ns} - {net}), None) for r, ns in ends.items() if net in ns}
        top = [(r, n) for r, n in mine.items() if n and d.is_supply(n)]
        low = [r for r, n in mine.items() if n and d.is_ground(n)]
        if len(mine) != 2 or len(top) != 1 or len(low) != 1:
            continue
        a, b = (value_num(d.parts[r].value) for r in (top[0][0], low[0]))
        if not a or not b or any(t.startswith(net) for t, _at in d.notes):
            continue
        text = f"{net} = {b / (a + b):.2g} x {top[0][1]}" + (
            f"\nread by {readers[net]}" if readers.get(net) else ""
        )
        x, y = at
        for dx, dy in itertools.product((0, -4, 4, -12, 8), (3, 4, -4, -5, 6, -7)):
            spot = (x + dx * G, y + dy * G)
            if Scene(d).clear(d.note_box(text, spot), 0.4):
                d.note(text, spot)
                done["divider notes"] += 1
                break
