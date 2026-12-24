"""Pins that a symbol stands on one point: the nets they are on, and the sheet's copy of the
symbol."""

from __future__ import annotations

import re
from types import SimpleNamespace

from silkrein.parts.authoring.pcb.stacked_pins import stacked_nodes
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

_PIN = re.compile(r"\(pin\s+(\w+)\s+\w+")
_BODY = re.compile(r'\(symbol\s+"([^"]+)"')
_AT = re.compile(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)")


def _end(text, start):
    """The index after the bracket that closes the one at ``start``."""
    depth, quoted, i = 0, False, start
    while i < len(text):
        c = text[i]
        if c == "\\" and quoted:
            i += 1
        elif c == '"':
            quoted = not quoted
        elif not quoted:
            depth += (c == "(") - (c == ")")
            if not depth:
                return i + 1
        i += 1
    return len(text)


def with_stacked(spec):
    """The spec with the pins KiCad joins to a wired one on their net, as the board has them
    (#693): a spec wires the pin of a module that shows, and not the three hidden on it. A stack
    that the spec puts on two nets stays as it is."""
    parts = [SimpleNamespace(ref=str(p.get("ref")), symbol=p.get("symbol"),
                             footprint=p.get("footprint")) for p in spec.get("parts") or ()]
    nets = [SimpleNamespace(name=n["name"], nodes=[(str(r), str(p)) for r, p in n["nodes"]])
            for n in spec.get("nets") or ()]
    more = stacked_nodes(SimpleNamespace(parts=parts, nets=nets),
                         SymbolCatalog(preloaded=spec.get("_lib_symbols")))
    if not more:
        return spec
    return {**spec, "nets": [
        {**n, "nodes": [*n["nodes"], *([r, p] for r, p, _on in more.get(n["name"], ()))]}
        for n in spec["nets"]]}


def hide_repeated(block):
    """The symbol with one pin shown at each point, as KiCad draws its own: the others are hidden,
    for their numbers would print over the first. KiCad joins a hidden supply pin to the net of its
    name, so such a pin becomes passive; the one that is shown keeps its type."""
    out, done, shown = [], 0, set()
    bodies = [(m.start(), m[1]) for m in _BODY.finditer(block)]
    for m in _PIN.finditer(block):
        if m.start() < done:
            continue
        pin = block[m.start() : _end(block, m.start())]
        head, name, rest = pin.partition("(name")
        at = _AT.search(head)
        if at is None or "hide" in head:
            continue
        body = next((n for i, n in reversed(bodies) if i < m.start()), "")
        key = body, float(at[1]), float(at[2])
        if key in shown:
            if m[1] == "power_in":
                head = head.replace("power_in", "passive", 1)
            out += [block[done : m.start()], head, "(hide yes) ", name, rest]
            done = m.start() + len(pin)
        shown.add(key)
    return "".join([*out, block[done:]])
