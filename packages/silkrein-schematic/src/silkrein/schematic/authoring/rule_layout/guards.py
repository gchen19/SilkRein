"""A part that protects the lines of a connector is wired to it (O16: "not directly connected to
the USB-C connector, which is needed to express that it is to protect the input"), also where the
lines go on by name.
"""

from __future__ import annotations

import re

from .split_nets import real
from .values import PLUGS

_CLAMP = re.compile(
    r"^(USBLC\d|TPD\d+[EFS]|PRTR5V|PESD\d|ESD[A-Z]*\d|[LN]?ESD\d|SM[ABCF]J|SMF\d|P[46](KE|SMB)"
    r"|SP05\d|SP30[0-5]\d|RCLAMP|(SZ)?NUP\d|IP4\d{3}|D3V3|CDSOT|SRV05|SM712|P?TVS|D_TVS|CM12\d\d"
    r"|ECMF|DT1240|Varistor)",
    re.IGNORECASE,
)


def clamps(m):
    """The chips and diode arrays whose number or symbol says that they protect lines."""
    return {
        r for r in m.dev
        if m.d.kinds.get(r) not in PLUGS and any(
            _CLAMP.match(s or "") for s in (m.d.parts[r].value, m.d.parts[r].symbol.split(":")[-1]))
    }  # fmt: skip


def guarded(m, nets):
    """``{net: [(part, pad)]}``: the pins of the clamp and of the connector on each of these."""
    guards, out = clamps(m), {}
    plugs = {r for r in m.dev if m.d.kinds.get(r) in PLUGS}
    for n in sorted(nets) if guards and plugs else ():
        pins = [q for q in m.nodes_of.get(n, ()) if q[0] in guards | plugs]
        on = {r for r, _p in pins}
        if on & guards and on & plugs:
            out[n] = pins
    return out


def to_the_clamp(m):
    """The nets that go no further than such a part and its connector, neither to another chip nor
    through a part in the path."""
    on = {*m.dev, *(r for r, _a, _b in m.S)}

    def beyond(n, pins):
        return {r for r, _p in m.nodes_of[n] if r in on} - {r for r, _p in pins}

    return {n for n, pins in m.guards.items() if not beyond(n, pins)}


def wired_whole(m, nets):
    """The names of those of the nets that go no further than a clamp and its connector."""
    return {real(n) for n in {*nets} & m.clamped}
