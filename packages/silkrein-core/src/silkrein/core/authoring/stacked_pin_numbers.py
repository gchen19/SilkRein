"""KiCad's stacked-pin number notation (#693).

One symbol pin may stand for several pads: KiCad 10's libraries number such a pin
``"[1,15,38,39]"`` (``RF_Module:ESP32-WROOM-32E``), with ranges written ``"[1,38-40]"``
or ``"[A1-A3]"``. KiCad's netlist never shows the bracketed text; it lists every pad.
"""
from __future__ import annotations

import re

_END = re.compile(r"^(.*?)(\d+)$")


def _range(token: str) -> list[str] | None:
    """``"A1-A3"`` → ``["A1", "A2", "A3"]``; ``None`` when it is not a range."""
    lo, sep, hi = token.partition("-")
    a, b = _END.match(lo.strip()), _END.match(hi.strip())
    if not (sep and a and b) or a.group(1) != b.group(1):
        return None
    first, last = int(a.group(2)), int(b.group(2))
    return [f"{a.group(1)}{n}" for n in range(first, last + 1)] if first <= last else None


def expand_pin_number(number: str) -> list[str]:
    """The pad numbers ``number`` stands for: itself, unless it is in stacked notation.
    Text in brackets that is not a valid list is one literal number, as in KiCad."""
    number = str(number)
    if not (number.startswith("[") and number.endswith("]")):
        return [number]
    out: list[str] = []
    for raw in number[1:-1].split(","):
        token = raw.strip()
        members = _range(token) if "-" in token else [token]
        if not token or members is None:
            return [number]
        out.extend(members)
    return out
