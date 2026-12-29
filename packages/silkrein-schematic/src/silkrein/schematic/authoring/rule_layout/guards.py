"""A part that protects the lines of a connector is wired to it (O16: "not directly connected to
the USB-C connector, which is needed to express that it is to protect the input"), also where the
lines go on by name.
"""

from __future__ import annotations

import re

from .split_nets import real
from .values import PLUGS, natural

_CLAMP = re.compile(
    r"^(USBLC\d|TPD\d+[EFS]|PRTR5V|PESD\d|ESD[A-Z]*\d|[LN]?ESD\d|SM[ABCF]J|SMF\d|P[46](KE|SMB)"
    r"|SP05\d|SP30[0-5]\d|RCLAMP|(SZ)?NUP\d|IP4\d{3}|D3V3|CDSOT|SRV05|SM712|P?TVS|D_TVS|CM12\d\d"
    r"|ECMF|DT1240|Varistor)",
    re.IGNORECASE,
)


# a socket for a cable or a card from outside, not a header on the board
_SOCKET = re.compile(
    r"USB|RJ-?\d|HDMI|DisplayPort|DVI|VGA|D-?SUB|\bD[BE]-?\d|Barrel|Jack|SD_?Card|SIM_?Card"
    r"|SMA\b|BNC|Coax|Ethernet|M12\b",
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
    """``{net: [(part, pad)]}``: the pins of the clamp and of the connector it protects on each of
    the signals among these. A supply that they share has its symbols."""
    guards, out = clamps(m), {}
    plugs = {r for r in m.dev if m.d.kinds.get(r) in PLUGS}
    on = {n: {r for r, _p in m.nodes_of.get(n, ())} for n in sorted(nets) if m.c(n) == "S"}
    on = {n: rs for n, rs in on.items() if rs & guards and rs & plugs}
    ranks = {c: _ranked(m, c, [rs & plugs for rs in on.values() if c in rs])
             for c in guards} if on else {}  # fmt: skip
    for n, rs in on.items():
        mine = {min(rs & plugs, key=ranks[c].get) for c in rs & guards}
        out[n] = [q for q in m.nodes_of[n] if q[0] in mine | rs & guards]
    return out


def _ranked(m, clamp, lines):
    """``{connector: rank}`` on the ``lines`` of a clamp, the one that it protects lowest. A spec
    says so in the purpose of the clamp, or not at all. Then it is the socket that a cable or a
    card goes into, then the connector with most of the lines, then the first by its number."""
    raw = {str(p["ref"]): p for p in m.source["parts"]}
    said = str(raw.get(clamp, {}).get("purpose") or "")

    def rank(r):
        p = m.d.parts[r]
        what = f"{p.value} {p.symbol} {raw.get(r, {}).get('purpose') or ''}"
        return (not re.search(rf"\b{re.escape(r)}\b", said), m.d.kinds.get(r) != "connector",
                not _SOCKET.search(what), -sum(r in rs for rs in lines), natural(r))  # fmt: skip

    return {r: rank(r) for r in set().union(*lines)}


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
