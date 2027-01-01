"""A capacitor or a resistor that stands alone hangs on the wire of the pin it is for."""

from __future__ import annotations

import collections
import itertools
import math

from ..rule_layout.grid import G, point
from ..rule_layout.scene import Scene
from .boxes import overlap
from .capacitors import farads
from .glyphs import put_symbol
from .moving import roomy, stand_up, stretched
from .verdict import faults_of, worse
from .wiring import (
    all_pins,
    copied,
    drop_piece,
    free_end,
    is_rail,
    named_in,
    on_wires,
    piece_at,
    take_over,
    trim,
)

_NO_CHIP = ("connector", "test_point", "switch", "button")


def _chips(d, on) -> list:
    """Those of the pins that belong to a chip or a gate."""
    return [q for q in on if len(d.pins(q.ref)) > 2 and d.kinds.get(q.ref) not in _NO_CHIP]


def _is_for(d, kind, q) -> bool:
    """Is this pin of a chip one that a part of the kind hangs at?"""
    if kind == "resistor":
        return q.type == "input" and len(d.pins(q.ref)) == 3
    return q.type.startswith("power") or (
        q.type == "output" and "regulator" in (d.kinds.get(q.ref) or "")
    )


def _lacks_one(d, q) -> bool:
    """Does the row of a chip's pin hold fewer capacitors than pins for them?"""
    on = piece_at(d, q.net, q.at)[1]
    pins = {(o.ref, o.num) for o in _chips(d, on) if _is_for(d, "capacitor", o)}
    return len({o.ref for o in on if "capacitor" in (d.kinds.get(o.ref) or "")}) < len(pins)


def at_their_pin(d, done):
    """A two-pin part between a supply and ground, alone with its symbols, whose supply has a pin
    with a symbol of its own at the side of a chip or at a gate. A capacitor at a connector goes
    to a chip that has fewer of them than supply pins, the smallest first; the others stay."""
    kinds = ("capacitor", "polarized_capacitor", "resistor")
    served = collections.Counter()
    low = {}  # the lowest row first: its wire passes below the others
    for q in all_pins(d):
        if q.net and q.out[0] and len(d.pins(q.ref)) > 2:
            low[q.net] = max(low.get(q.net, -1e9), q.at[1])
    for ref in sorted(
        d.parts,
        key=lambda r: (
            -max((low.get(q.net, -1e9) for q in d.pins(r)), default=0),
            farads(d.parts[r].value) or math.inf,  # a size that cannot be read counts as large
            r,
        ),
    ):
        pins, kind = d.pins(ref), d.kinds.get(ref)
        if kind not in kinds or len(pins) != 2 or not all(is_rail(d, q.net) for q in pins):
            continue
        ground = [q for q in pins if d.is_ground(q.net)]
        rail = [q for q in pins if not d.is_ground(q.net)]
        if len(ground) != 1 or len(rail) != 1:
            continue
        net = rail[0].net
        on = piece_at(d, net, rail[0].at)[1]
        at_more = any(len(d.pins(q.ref)) > 2 for q in on)
        if _chips(d, on) or (at_more and kind == "resistor"):
            continue  # it stands at a pin already
        outside = kind != "resistor" and (
            at_more or any(d.kinds.get(q.ref) == "connector" for q in on)
        )
        want = [
            q
            for q in _chips(d, all_pins(d))
            if q.net == net
            and q.out[0]
            and _is_for(d, kind, q)
            and served[q.at] < 2
            and (not outside or _lacks_one(d, q))
        ]
        old = faults_of(d)
        for q in sorted(
            want,
            key=lambda q: (
                served[q.at],
                abs(q.at[0] - rail[0].at[0]) + abs(q.at[1] - rail[0].at[1]),
            ),
        ):
            if (
                best := _best_place(d, old, ref, q, rail[0].num)
                or _best_place(d, old, ref, q, rail[0].num, wider=True)
                or _over_the_row(d, old, ref, q, rail[0].num)
            ):
                take_over(d, best[1])
                served[next(o.at for o in d.pins(q.ref) if o.num == q.num)] += 1
                done["parts hung at their pin"] += 1
                break


def _best_place(d, old, ref, pin, top, wider=False):
    """``(price, drawing)`` with ``ref`` on the row of the pin; ``wider``: in a strip put in for
    it."""
    sheets = (
        [d]
        if not wider
        else [
            got
            for k in (3.5, 5.5, 7.5, 9.5)
            if (got := stretched(d, pin.at[0] + pin.out[0] * k * G, 10 * G))
        ]
    )
    above = any(
        p.out == pin.out
        and p.net != pin.net
        and is_rail(d, p.net)
        and 0 < pin.at[1] - p.at[1] < 4.5 * G
        for p in d.pins(pin.ref)
    )  # a symbol that stands would bar the row of that supply
    best = None
    for sheet, k, turn in itertools.product(sheets, (4, 5, *range(6, 34, 2)), (0, 1)):
        q = next(o for o in sheet.pins(pin.ref) if o.num == pin.num)
        rail = next(o for o in sheet.pins(ref) if o.num == top)
        ground = next(o for o in sheet.pins(ref) if o.num != top)
        price = k + (6 if turn else 20 * above)
        if (best and price >= best[0]) or (
            new := _hung(sheet, ref, rail, ground, q, k, turn)
        ) is None:
            continue
        price += 0 if roomy(new, ref, 1.2) else 8
        if (best is None or price < best[0]) and not worse(old, faults_of(new)):
            best = price, new
    return best


def _taken_down(d, ref, rail, ground, pin):
    """The drawing with ``ref`` free of its wires, or nothing when the row of the pin serves
    another chip."""
    reach, on = piece_at(d, pin.net, pin.at)
    if named_in(d, pin.net, reach) or (
        len({q.ref for q in on}) > 1
        and any(len(d.pins(q.ref)) > 2 and q.ref != pin.ref for q in on)
    ):
        return None
    new = copied(d)
    for q in (rail, ground):  # its own wires go; what else hung there keeps a symbol
        gone, others = piece_at(new, q.net, q.at)
        rest = [o for o in others if o.ref != ref]
        if not rest:
            drop_piece(new, q.net, gone)
        else:
            mine = new.parts.pop(ref)  # it stands in nobody's way while they look for room
            left = _leave(new, q)
            new.parts[ref] = mine
            if not left:
                return None
    return new


def _bare_row(new, pin) -> set:
    """Take the symbols off the piece of the pin, and the wires that led to them alone; the points
    left."""
    row = on_wires(new, pin.net, piece_at(new, pin.net, pin.at)[0]) | {pin.at}
    new.powers = [g for g in new.powers if g[0] != pin.net or g[1] not in row]
    trim(new, pin.net)
    return on_wires(new, pin.net, piece_at(new, pin.net, pin.at)[0]) | {pin.at}


def _over_the_row(d, old, ref, pin, top):
    """``(price, drawing)`` with ``ref`` on a wire above the row of a pin, for a chip whose next row
    leaves no room below."""
    rail = next(o for o in d.pins(ref) if o.num == top)
    ground = next(o for o in d.pins(ref) if o.num != top)
    bare = _taken_down(d, ref, rail, ground, pin)
    if bare is None:
        return None
    side, row = pin.out[0], {p for p in _bare_row(bare, pin) if p[1] == pin.at[1]}
    # up from the wires of the row, the outermost point first; a pin that stands alone gets one
    feet = sorted(row - {pin.at}, key=lambda p: -side * p[0]) or [
        point((pin.at[0] + side * s * G, pin.at[1])) for s in (1, 2, 3)
    ]
    for up, (s, foot), k in sorted(
        itertools.product((8, 9, 10, 12), enumerate(feet, 1), (4, 6, 8, 12, 16, 20, 24, 28)),
        key=lambda c: c[0] + c[1][0] + c[2],
    ):
        corner = point((foot[0], foot[1] - up * G))
        at = point((corner[0] + side * k * G, corner[1]))
        way = (
            [(foot, corner), (corner, at)]
            if foot in row
            else [(pin.at, foot), (foot, corner), (corner, at)]
        )
        new = copied(bare)
        if (
            not stand_up(new, ref, top, at)
            or not roomy(new, ref, 0.2)
            or not all(_clear_row(new, pin.net, a, b, ref) for a, b in way)
        ):
            continue
        new.wires += [(pin.net, a, b) for a, b in way]
        new.powers += [
            (ground.net, next(q for q in new.pins(ref) if q.num == ground.num).at, 0),
            (pin.net, corner, 0),
        ]
        if not worse(old, faults_of(new)):
            return up + s + k, new
    return None


def _hung(d, ref, rail, ground, pin, k, turn):
    """The drawing with ``ref`` hanging ``k`` steps out on the row of ``pin``, or nothing."""
    new = _taken_down(d, ref, rail, ground, pin)
    if new is None:
        return None
    row = _bare_row(new, pin)  # what is left holds other pins: the wire between tied pins stays
    tip = (max if pin.out[0] > 0 else min)([p for p in row if p[1] == pin.at[1]])
    at = point((tip[0] + pin.out[0] * k * G, pin.at[1]))
    if not stand_up(new, ref, rail.num, at):
        return None
    if not _clear_row(new, pin.net, tip, at, ref) or not roomy(new, ref, 0.2):
        return None
    new.wires.append((pin.net, tip, at))
    foot = next(q for q in new.pins(ref) if q.num == ground.num)
    new.powers.append((ground.net, foot.at, 0))
    if turn:  # the symbol lies at the open end of the row
        end, glyph = _past_texts(new, ref, pin, at)
        if not _clear_row(new, pin.net, at, end, ref):
            return None
        new.wires.append((pin.net, at, end))
        new.powers.append(glyph)
    else:
        new.powers.append((pin.net, at, 0))
    return new


def _past_texts(d, ref, pin, at):
    """The end of the row and the symbol there, far enough out for its name not to touch those of
    the part."""
    own = [
        d.text_box(t, x, y, j)
        for t, (x, y, j) in zip((ref, d.parts[ref].value), d.captions(ref), strict=False)
    ]
    for k in (2, 4, 6, 8):
        end = point((at[0] + pin.out[0] * k * G, at[1]))
        glyph = (pin.net, end, 90 if pin.out[0] < 0 else 270)
        if not any(overlap(a, b, -0.3) for a in d.glyph_boxes(*glyph)[1:] for b in own):
            break
    return end, glyph


def _leave(d, q) -> bool:
    """Take the pin off its piece of a rail; what stays keeps a symbol, or gets one. Where there is
    no room for one the wire stays too, with the symbol that stood on the pin."""
    before = d.wires, d.powers
    here = [
        o
        for o in all_pins(d)
        if o.net == q.net and o.at in piece_at(d, q.net, q.at)[0] and o.ref != q.ref
    ]
    lone = {o.at for o in here}
    d.powers = [g for g in d.powers if g[0] != q.net or g[1] != q.at or q.at in lone]
    free_end(d, q, {q.ref})
    while lone:
        piece = piece_at(d, q.net, min(lone))[0]
        if (
            not any(g[0] == q.net and g[1] in piece for g in d.powers)
            and not named_in(d, q.net, piece)
            and not put_symbol(d, q.net, sorted(piece))
        ):
            d.wires, d.powers = before
            return any(g[0] == q.net and g[1] == q.at for g in d.powers)
        lone -= piece
    return True


def _clear_row(d, net, a, b, ref):
    """Is there room for a wire of the net from ``a`` to ``b``?"""
    sc = Scene(d)
    return sc.free(net, a, b, touch=(a, b)) and ref in d.parts
