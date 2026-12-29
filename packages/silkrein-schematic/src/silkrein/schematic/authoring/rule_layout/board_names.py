"""Nets the board has to find by name: they carry it on the sheet, also where a wire is enough.

KiCad calls a net that nothing names after one of its pins (``Net-(J2-Pin_2)``), and the board
of a rule-drawn sheet takes the names of the sheet. KiCad and the length and impedance checks
find a differential pair by its two names, and a rule or a target in the spec's ``board`` block
names its nets, so those nets get a plain label. So does a ground that an op-amp makes: it is
drawn as a signal, and no ground symbol names it. O12 speaks of tags to another circuit.
"""

from __future__ import annotations

import itertools
import re

from silkrein.core.diff_pair_names import find_diff_pairs

from ..part_identity.rails import is_ground_name
from .grid import G, drawn_width, on_segment
from .outside import ports_to_name

_LEG = re.compile(r"(.*)([+PN-])([0-9_]*)")
_TWIN = {"+": "-", "-": "+", "P": "N", "N": "P"}


def _twin(name):
    """The other net of a pair by KiCad's own rule: ``D+`` ``D-``, ``TX_P1`` ``TX_N1``."""
    m = _LEG.fullmatch(name)
    return m and f"{m[1]}{_TWIN[m[2]]}{m[3]}"


def _texts(block):
    """Every key and every text in a block of the spec."""
    if isinstance(block, dict):
        return itertools.chain(map(str, block), *map(_texts, block.values()))
    if isinstance(block, (list, tuple)):
        return itertools.chain.from_iterable(map(_texts, block))
    return [block] if isinstance(block, str) else []


def named_in_board_block(spec):
    """The nets of ``spec`` that its ``board`` block names: all the sheet takes from it."""
    said = set(_texts(spec.get("board") or {}))
    return {n["name"] for n in spec.get("nets") or () if n["name"] in said}


def board_nets(m):
    """The signal nets the board looks up by name."""
    nets = {n["name"]: n for n in m.source["nets"]}
    names = {n for n in nets if m.c(n) == "S"}
    loops = {n for a, b, _dev in m.fb.values() for n in (a, b)}  # an amplifier's own inputs
    legs = names - loops
    found = {n for n in legs if _twin(n) in legs}
    found |= {n for pair in find_diff_pairs(sorted(legs)) for n in pair}
    found |= {n for n in names if is_ground_name(n)}
    found |= names & named_in_board_block(m.source)
    found |= {n for n in names if nets[n].get("length_class")}
    return found | ports_to_name(m)


def name_places(m):
    """``{net: the chip or connector whose wire has room for the name}``, a connector first."""
    out = {}
    for n in sorted(board_nets(m)):
        on = list(dict.fromkeys(r for r, *_ in m.lr[n]))
        if at := sorted(on, key=lambda r: r not in m.conn):
            out[n] = at[0]
    return out


def name_board_nets(d, m, sc):
    """Write the name of each such net on its wire, where nothing else shows it."""
    shown = {n for n, *_ in d.labels} | {n for ns, *_ in d.buses for n in ns}
    for net in sorted(board_nets(m) - shown):
        if at := longest_run(d, sc(d), net, net):
            d.label(net, *at)


def longest_run(d, scene, net, text):
    """``(point, side)`` for a text on the wires of ``net``: a free place on a level run that is
    long enough, near its middle; an upright run when there is no level one. ``None`` where every
    place is on a wire of another net."""
    best = None
    for k, a, b in d.wires:
        if k != net or a == b:
            continue
        i = 0 if a[1] == b[1] else 1  # the axis the run goes along
        lo, hi = sorted((a[i], b[i]))
        w = drawn_width(text)
        for step in range(int((hi - lo) / G) + 1):
            v = round(lo + step * G, 4)
            at = (v, a[1]) if i == 0 else (a[0], v)
            if d.on_bus(at) or any(n != net and on_segment(at, p, q) for n, p, q in d.wires):
                continue  # KiCad would join the wire that crosses there
            for side, over in ((("right", "down")[i], v + w - hi), (("left", "up")[i], lo - v + w)):
                back = side in ("left", "up")
                cost = (i, not scene.clear(d.label_box(text, at, side)), max(0, over),
                        abs(v - (lo + hi + (w if back else -w)) / 2), side)  # fmt: skip
                if best is None or cost < best[0]:
                    best = (cost, at, side)
    return best and best[1:]
