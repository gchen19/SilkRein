"""The ports of a block while it is laid out: a one-row connector holds the place of their names.

The rule layout gives every part and every net a place, but a net that only goes on elsewhere has
nothing to go to. So the signals that leave the block get connectors that are no parts, one for what
comes in, one for what goes out and one for what another block of the sheet has. The drawing then
gets a name at each of their pins, and the connectors go (:func:`names_for_stand_ins`). A net with
one pin here needs none: it gets its name at that pin.
"""

from __future__ import annotations

import collections
import copy
from collections.abc import Mapping

from ..rule_layout.emission import show_name
from ..rule_layout.outside import KEY, STAND_IN, Outside, outside
from .guards import GUARD
from .wiring import all_pins, ports_of

_ROWS = 20  # pins of one stand-in
_BESIDE = {(1, 0): "left", (-1, 0): "right", (0, -1): "down", (0, 1): "up"}
_AHEAD = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}


def with_stand_ins(spec: Mapping, around: Outside) -> dict:
    """The spec of a block with its surroundings, and with the stand-ins for its ports."""
    # nor at a protection part: with a third device on it the net would be joined by names
    guard = {p["ref"] for p in spec["parts"] if GUARD.search(p.get("symbol") or "")}
    many = {n["name"] for n in spec["nets"]
            if len(n["nodes"]) > 1 and not any(r in guard for r, _p in n["nodes"])}  # fmt: skip
    ports = {n: shape for n, shape in around.ports.items() if n in many}
    ways = (
        [n for n, shape in ports.items() if shape == "input"],
        [n for n, shape in ports.items() if shape and shape != "input"],
        [n for n, shape in ports.items() if shape is None],
    )
    parts, nodes = [], collections.defaultdict(list)
    for names in (ns[i : i + _ROWS] for ns in ways for i in range(0, len(ns), _ROWS)):
        ref = f"{STAND_IN}{len(parts):02d}"
        parts.append({
            "ref": ref, "value": names[0] if len(names) == 1 else "PORTS", "footprint": "",
            "symbol": f"Connector_Generic:Conn_01x{len(names):02d}",
        })  # fmt: skip
        for row, name in enumerate(names, 1):
            nodes[name].append([ref, str(row)])
    nets = [{**n, "nodes": [*n["nodes"], *nodes.get(n["name"], ())]} for n in spec["nets"]]
    return {**spec, KEY: around, "parts": [*spec["parts"], *parts], "nets": nets}


def names_for_stand_ins(d):
    """A copy of the drawing with a name on each pin of a stand-in, and the stand-ins gone. A port
    with one pin in the block has its name at that pin."""
    out, ports = copy.copy(d), ports_of(d)
    gone = [r for r in d.parts if r.startswith(STAND_IN)]
    out.labels = [*((q.net, q.at, _BESIDE[q.out]) for r in gone for q in d.pins(r)), *d.labels]
    out.parts = {r: p for r, p in d.parts.items() if r not in gone}
    held = collections.defaultdict(list)
    for q in all_pins(out):
        held[q.net].append(q)
    bused, named = {n for ms, *_ in d.buses for n in ms}, {n for n, *_ in d.labels}
    lone = {n: qs[0] for n, qs in held.items()
            if ports.get(n) and len(qs) == 1 and n in named - bused}  # fmt: skip
    out.wires = [w for w in out.wires if w[0] not in lone]
    out.labels = [x for x in out.labels if x[0] not in lone]
    out.labels += [(n, q.at, _AHEAD[q.out]) for n, q in lone.items()]
    out.text = {r: t for r, t in d.text.items() if r not in gone}
    return out


def name_bare_rails(d) -> None:
    """A supply that is a plain wire here but a symbol elsewhere shows its name: two pins of it are
    no rail to the layout, and nothing would join them to the others."""
    d.labels = list(d.labels)
    drawn = {n for n, *_ in d.powers}
    for net in sorted({q.net for q in all_pins(d) if q.net} & outside(d.spec).rails - drawn):
        show_name(d, net)
