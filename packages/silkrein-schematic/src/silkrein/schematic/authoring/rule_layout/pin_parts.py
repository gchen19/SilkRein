"""A part that works between two pins of one chip stands right beside it: the capacitor of a charge
pump, a bootstrap capacitor, the inductor of a converter and what hangs at its far end (owner,
2026-12-29: "it may be preferred to put C1 closer to the pins it should be connected to", and of an
inductor with its capacitor: "important power components that are needed to be close to it").
"""

from __future__ import annotations

_FAR = 8.0  # the price of each column further away than the next one


def between_pins(m):
    """``{node: chip}``: the coils and capacitors that lie between two pins of a chip, on signals
    with nothing else but two-pin parts, and the capacitors at the far end of such a coil."""
    out = {}
    for r, a, b in m.S:
        if m.kind[r] not in ("L", "C") or a == b:
            continue
        at = [{q for q, _p in m.nodes_of[n]} for n in (a, b)]
        chips = {q for q in at[0] & at[1] if q in m.dev and q not in m.conn and not m.is_q(q)}
        if len(chips) != 1 or any((on - {*m.two}) - chips for on in at):
            continue
        (chip,) = chips
        rest = (at[0] | at[1]) - {r, chip}
        if m.kind[r] == "C" and rest:
            continue
        out[r] = chip
        hung = [n for n, v in m.nodes.items() if v.kind == "V" and {v.nets[0], v.nets[-1]} & {a, b}]
        out |= dict.fromkeys([n for n in hung if m.kind[r] == "L"], chip)
    return out


def remote(m, s):
    """The price of such parts that stand far from their chip."""
    return sum(_FAR * max(0.0, abs(s.at[n] - s.at[chip]) - 1)
               for n, chip in m.between.items() if n in s.at and chip in s.at)  # fmt: skip
