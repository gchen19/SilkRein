"""The sheet's copy of a symbol that stands several pins on one point."""

from __future__ import annotations

import re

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
