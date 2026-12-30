"""The same circuit twice in one project is drawn once: the copy differs in names alone."""

from __future__ import annotations

import collections
import hashlib
import re

from silkrein.core.sexpr import escape

from .wiring import natural

_QUOTED = r'((?:[^"\\]|\\.)+)'  # what stands between two quotes in a KiCad file

# what names a part or places it
_PLACED = {"ref", "sheet", "subsystem", "at_mm", "rotation_deg", "pcb_at_mm", "pcb_rotation_deg"}


def _short(thing) -> str:
    return hashlib.sha1(repr(thing).encode(), usedforsecurity=False).hexdigest()


def signature(spec: dict, ports: dict, net_class: dict) -> tuple[str, dict, dict]:
    """``(what the circuit is without its names, {ref: slot}, {net: slot})``. Two blocks with one
    signature are the same circuit, part by part and net by net, and need one drawing."""
    parts = {p["ref"]: p for p in spec["parts"]}

    # a supply counts by its name, for its symbol joins it to all of that name. The net of a block
    # has its name on the sheet already, which ``net_class`` does not know, and so has its class
    classes = {n["name"]: n.get("_class") or net_class.get(n["name"], ("S",))[0]
               for n in spec["nets"]}  # fmt: skip

    def rail(net):
        return net if classes[net] != "S" else ""

    # all that is written about a part, and not only its symbol: a copy with another footprint or
    # part number is another circuit
    said = {r: [(k, p[k]) for k in sorted(p) if k not in _PLACED] for r, p in parts.items()}
    look = {r: _short(s) for r, s in said.items()}
    net = {n["name"]: _short((rail(n["name"]), ports.get(n["name"], "-"))) for n in spec["nets"]}
    pins = {n["name"]: [(r, str(q)) for r, q in n["nodes"]] for n in spec["nets"]}
    for _ in range(8):  # each round looks one part further
        net = {n: _short((net[n], sorted((look[r], q) for r, q in pins[n]))) for n in net}
        on = collections.defaultdict(list)
        for n, ps in pins.items():
            for r, q in ps:
                on[r].append((q, net[n]))
        look = {r: _short((look[r], sorted(on[r]))) for r in look}
    refs = {r: i for i, r in enumerate(sorted(look, key=lambda r: (look[r], natural(r))))}
    order = sorted(net, key=lambda n: (net[n], sorted((refs[r], q) for r, q in pins[n])))
    nets = {n: i for i, n in enumerate(order)}
    exact = sorted((nets[n], rail(n), str(ports.get(n, "-")), sorted((refs[r], q) for r, q in ps))
                   for n, ps in pins.items())  # fmt: skip
    what = [said[r] for r in sorted(refs, key=refs.get)]
    return repr((what, exact)), refs, nets


def renamed(said: str, names: dict) -> str:
    """A finding about one copy as one about another; ``names``: ``{old: new}``."""
    if not names:
        return said
    some = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.sub(rf"(?<![\w+-])(?:{some})(?![\w+-])", lambda m: names[m[0]], said)


def reworded(text: str, refs: dict, nets: dict) -> str:
    """The sheet of one copy as that of another: only names change. A label that is no net of the
    circuit has the name that the sheet gave a net nobody named: a part and its pin."""
    # as they stand in the file
    refs, nets = ({escape(a): escape(b) for a, b in x.items()} for x in (refs, nets))

    def name(net):
        if net in nets:
            return nets[net]
        made = re.fullmatch(r"(.*?\d)([A-Z]?_.+)", net)  # `U1B_OUT` is of the second half of U1
        return refs[made[1]] + made[2] if made and made[1] in refs else net

    for word in ("label", "hierarchical_label"):
        text = re.sub(
            rf'\({word} "{_QUOTED}"', lambda m, w=word: f'({w} "{name(m[1])}"', text
        )
    text = re.sub(
        rf'\(property "Reference" "{_QUOTED}"',
        lambda m: f'(property "Reference" "{refs.get(m[1], m[1])}"', text,
    )  # fmt: skip
    text = re.sub(
        rf'\(reference "{_QUOTED}"\)', lambda m: f'(reference "{refs.get(m[1], m[1])}")', text
    )

    def comment(m):
        return '(text "' + re.sub(r"[A-Za-z]+\d+", lambda t: refs.get(t[0], t[0]), m[1]) + '"'

    return re.sub(rf'\(text "{_QUOTED}"', comment, text)
