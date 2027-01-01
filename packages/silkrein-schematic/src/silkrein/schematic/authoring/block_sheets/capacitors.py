"""Capacitors at a supply: side by side on one wire, the smallest nearest to the pin, and a word
on whom they serve when they stand apart."""

from __future__ import annotations

import collections
import itertools
import math
import re
from dataclasses import replace

from ..rule_layout.grid import G, point
from ..rule_layout.notes import served_in
from ..rule_layout.scene import Scene
from .boxes import extent
from .verdict import faults_of, worse
from .wiring import all_pieces, copied, natural, piece_at, take_over, trim

# 4.7uF, 4u7; both signs for micro, U+00B5 and the Greek letter
_SIZE = re.compile(
    r"\s*(\d+(?:\.\d+)?)\s*(?:([pnu\u00b5\u03bcm])(\d{1,2})|([pnu\u00b5\u03bcm]?))F?\b",
    re.IGNORECASE,
)
_UNIT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "m": 1e-3, "": 1.0}


def banked(d, done):
    """Capacitors side by side on one supply share its wire and one symbol: with a symbol each
    they look as if each were for something else."""
    rails = {n for n, *_ in d.powers}
    caps = sorted(
        (
            (q.at[1], q.at[0], q.net, r)
            for r in d.parts
            if "capacitor" in str(d.kinds.get(r)) and len(d.pins(r)) == 2
            for q in d.pins(r)
            if q.net in rails and q.out == (0, -1)
        ),
        key=lambda t: t[:2],
    )
    for a, b in itertools.pairwise(caps):
        if a[0] != b[0] or a[2] != b[2] or b[1] - a[1] > 45:
            continue
        net, one, two = a[2], (a[1], a[0]), (b[1], b[0])
        left, right = piece_at(d, net, one), piece_at(d, net, two)
        if two in left[0] or any(len(d.pins(q.ref)) != 2 for q in (*left[1], *right[1])):
            continue
        new = copied(d)
        kept = [g for g in d.powers if g[0] == net and g[1] in left[0]]
        new.powers = [g for g in d.powers if g[0] != net or g[1] not in left[0] | right[0]]
        if not kept or not Scene(new).free(net, one, two, touch=(one, two)):
            continue
        new.powers += kept
        new.wires.append((net, one, two))
        trim(new, net)
        if not worse(faults_of(d), faults_of(new)):
            take_over(d, new)
            done["capacitors put on one wire"] += 1


def farads(value):
    """What the value says, or nothing: a part number says nothing."""
    m = _SIZE.match(str(value))
    if not m or (m[3] and "." in m[1]):
        return None
    unit = m[2] or m[4]
    if not unit and "." not in m[1]:
        return None
    return float(f"{m[1]}.{m[3]}" if m[3] else m[1]) * _UNIT[unit.lower()]


def _meant(d, pin, target) -> bool:
    """Is ``pin`` the one of ``target``, a ``decouples`` of the circuit (``U2.6``, or ``U2``)?"""
    ref, _, pad = str(target).partition(".")
    return d.parts[pin.ref].ref == ref and pad in ("", pin.num)


def _pin_of(d, row, chips, decouples):
    """The pin that the smallest of a row stands next to: the one the circuit gives it, else the
    nearest of these ``chips``."""
    size = {r: farads(d.parts[r].value) for r, *_ in row}
    said = [decouples[r] for r in size if r in decouples and size[r] == min(size.values())]
    pins = [q for q in chips if any(_meant(d, q, target) for target in said)] or chips
    return min(pins, key=lambda q: min(math.dist(q.at, t.at) for _r, t, _o in row))


def small_first(d, done, decouples=None):
    """In a row of capacitors at a supply pin the smallest value stands nearest to the pin.
    ``decouples``: ``{capacitor: the pin it is for}``, as the circuit has it."""
    decouples = decouples or {}
    rows = collections.defaultdict(list)
    for r, p in sorted(d.parts.items()):
        pins = d.pins(r)
        if "capacitor" not in str(d.kinds.get(r)) or len(pins) != 2 or not all(q.net for q in pins):
            continue
        top = next((q for q in pins if not d.is_ground(q.net)), None)
        if top is None or not any(d.is_ground(q.net) for q in pins) or farads(p.value) is None:
            continue
        reach, on = piece_at(d, top.net, top.at)
        rows[top.net, min(reach), p.symbol, p.rotation_deg, p.mirror, top.num, top.at[1]].append(
            (r, top, on)
        )
    for _key, row in sorted(rows.items(), key=lambda t: str(t[0])):
        chips = [
            q for q in row[0][2] if len(d.pins(q.ref)) > 2 and d.kinds.get(q.ref) != "connector"
        ]
        if len(row) < 2 or not chips:
            continue
        pin = _pin_of(d, row, chips, decouples)
        places = sorted(
            (r for r, *_ in row),
            key=lambda r: math.dist(next(t.at for s, t, _o in row if s == r), pin.at),
        )
        want = sorted(places, key=lambda r: (farads(d.parts[r].value), places.index(r)))
        told = len({farads(d.parts[r].value) for r in want}) > 1
        if want[0] in decouples:  # no word on a pin that it is not for
            told = told and _meant(d, pin, decouples[want[0]])
        if want == places:
            if told:
                _tell(
                    d,
                    f"{want[0]} closest to {pin.ref} pin {pin.num}",
                    {want[0]},
                    done,
                    "capacitors told where",
                )
            continue
        at = {r: d.parts[r].at_mm for r in places}
        text = {r: d.captions(r) for r in places}
        for new, old in zip(want, places, strict=True):
            d.parts[new] = replace(d.parts[new], at_mm=at[old])
            d.text[new] = tuple(text[old])
        done["small capacitors nearest to the pin"] += 1
        if told:
            _tell(
                d,
                f"{want[0]} closest to {pin.ref} pin {pin.num}",
                {want[0]},
                done,
                "capacitors told where",
            )


def told(d, done, feeds, decouples):
    """Capacitors that stand apart from every chip: whom their supply feeds, or what the circuit
    says. Not again what a note of the rule layout says of it already."""
    said, placed = set(), served_in(t for t, _at in d.notes)
    for (net, _at), (_reach, on) in sorted(all_pieces(d).items()):
        caps = sorted({q.ref for q in on if "capacitor" in str(d.kinds.get(q.ref))}, key=natural)
        if not caps or d.is_ground(net):
            continue
        if (
            net in feeds
            and net not in said
            and all(len(d.pins(q.ref)) == 2 for q in on)
            and len(caps) == len({q.ref for q in on})
        ):
            said.add(net)
            served = any(
                "bypass" in t and re.match(r"\w+", t)[0] in caps
                for t, _at in d.notes
                if re.match(r"\w", t)
            )
            if " from " in feeds[net] or not served:  # the comment there names the pins already
                _tell(d, feeds[net], set(caps[:1]), done, "supplies told whom they feed")
        for r in caps:
            if decouples.get(r) and r not in placed:
                placed.add(r)  # its other end may be on a named net too
                _tell(d, f"{r} is for {decouples[r]}", {r}, done, "capacitors told for whom")


def _tell(d, text, group, done, why):
    """A short comment beside these parts, where there is room for it."""
    x0, y0, x1, y1 = extent(d, group)
    for x, y in (
        (x0, y1 + 2 * G),
        (x0, y1 + 4 * G),
        (x0, y0 - 2 * G),
        (x0, y0 - 4 * G),
        (x1 + G, (y0 + y1) / 2),
        (x0, y1 + 7 * G),
    ):
        spot = point((round(x / G) * G, round(y / G) * G))
        if Scene(d).clear(d.note_box(text, spot), 0.4):
            d.note(text, spot)
            done[why] += 1
            return
