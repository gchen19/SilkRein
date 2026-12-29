"""What the sheets say about supplies in words.

:func:`power_map`: on the top page, where each supply comes from and which sheets use it.
:func:`feeds`: beside capacitors that stand apart from the pins they are for, whom their supply
feeds. All of it is read off the circuit. A supply whose source the circuit does not show is listed
without one."""

from __future__ import annotations

import collections
import re

FEW = 3  # chips on a supply that a note can still name
_THROUGH = ("inductor", "ferrite_bead", "fuse")
_EARTH = re.compile(r"GND|VSS|EARTH")


def _pins(circuit, net, ref, only=()):
    """``U3 pins 34, 35``; ``only``: of these pins when some of them are on the net."""
    pins = [p for r, p in circuit.on[net] if r == ref]
    pins = [p for p in pins if (ref, p) in only] or pins
    some = ", ".join(sorted(pins)[:4]) + (" ..." if len(pins) > 4 else "")
    return f"{ref} pin{'s' if len(pins) > 1 else ''} {some}"


def _made_by(circuit, net) -> list[str]:
    types = circuit.supply_pins()
    out = {r for r, p in circuit.on[net] if types.get((r, p)) == "power_out"}
    return sorted(out | set(circuit.gives.get(net, ())))


def _fed_by(circuit, ref, net, rails) -> str:
    """The supplies a chip lives on, without those it makes itself."""
    types = circuit.supply_pins()

    def lives_on(n):
        takes = any(types.get((r, p)) == "power_in" for r, p in circuit.on[n] if r == ref)
        coil = any(circuit.kind.get(r) == "inductor" for r, _p in circuit.on[n])
        return takes and not coil and ref not in _made_by(circuit, n)

    got = {n for n in circuit.nets[ref] & rails - {net} if lives_on(n)}
    return " or ".join(sorted(got)) if len(got) <= FEW else ""


def _through(circuit, r) -> bool:
    """A part that a supply passes: a coil, a bead, a fuse, a jumper, or a resistor of a few
    ohms."""
    if len(circuit.nets[r]) != 2:
        return False
    ohms = re.fullmatch(
        r"(\d+(?:[.,]\d+)?)\s*(?:R|Ohm|\u03a9|\u2126)?", circuit.value[r] or "", re.IGNORECASE
    )
    small = circuit.kind.get(r) == "resistor" and ohms and float(ohms[1].replace(",", ".")) <= 10
    jumper = "JUMPER" in (circuit.value[r] or "").upper()
    return bool(small) or jumper or circuit.kind.get(r) in _THROUGH


def _behind(circuit, net, rails) -> tuple[str, str] | None:
    """``(the part next to the net, the larger supply behind it)`` over such parts in a row."""
    first, at, been = "", net, {net}
    for _ in range(3):
        step = [(r, n) for r, _p in circuit.on[at] if _through(circuit, r)
                for n in circuit.nets[r] - been if not _EARTH.search(n.upper())]  # fmt: skip
        if len(step) != 1:
            return None
        first, at = first or step[0][0], step[0][1]
        if at in rails and len(circuit.on[at]) > len(circuit.on[net]):
            return first, at
        been.add(at)
    return None


def _source(circuit, net, rails) -> tuple[str, str]:
    """``(who makes the net, the supply that is made from)``, as far as the circuit shows it."""
    if givers := _made_by(circuit, net):
        return givers[0], _fed_by(circuit, givers[0], net, rails)
    for r, _p in circuit.on[net]:
        if not _through(circuit, r):
            continue
        far = next(iter(circuit.nets[r] - {net}))
        chips = [q for q, _p in circuit.on[far] if circuit.is_chip(q)]
        coil = circuit.kind.get(r) == "inductor"
        if far in circuit.signal and len(circuit.on[far]) < 5 and chips and coil:
            return f"{chips[0]} and {r}", _fed_by(circuit, chips[0], net, rails)
        if far not in circuit.signal and len(circuit.on[far]) > len(circuit.on[net]):
            return r, far
    if behind := _behind(circuit, net, rails):
        return behind
    plugs = sorted({r for r, _p in circuit.on[net] if circuit.kind.get(r) == "connector"})
    return (", ".join(plugs), "") if 0 < len(plugs) < 3 else ("", "")


def power_map(circuit, sheets: dict) -> list[str]:
    """The lines of the map; ``sheets``: ``{part: its sheet}``."""
    types = circuit.supply_pins()

    def supply(n):  # one that the layout wires as a signal is a supply all the same
        made = any(types.get(x) == "power_out" for x in circuit.on[n])
        caps = sum(circuit.is_capacitor(r) for r, _p in circuit.on[n])
        return n not in circuit.signal or (made and caps > 1)

    rails = {
        n
        for n in circuit.on
        if supply(n) and not _EARTH.search(n.upper()) and not n.startswith("Net-(")
    }
    used = {
        n: list(dict.fromkeys(sorted(sheets[r] for r, _p in circuit.on[n] if r in sheets)))
        for n in rails
    }
    come = {n: _source(circuit, n, rails) for n in rails}
    below = collections.defaultdict(list)
    for n in sorted(rails, key=lambda n: (-len(circuit.on[n]), n)):
        up = come[n][1]
        below[up if up in rails and up != n else ""].append(n)
    lines, seen = [], set()

    def tell(n, deep):
        if n in seen:
            return
        seen.add(n)
        who, up = come[n]
        said = f" from {who}" if who else ""
        if who and up and up not in rails:
            said += f", out of {circuit.shown(up) if up in circuit.on else up}"
        lines.append("   " * deep + f"{circuit.shown(n)}{said}: {', '.join(used[n])}")
        for m in below[n]:
            tell(m, deep + 1)

    # the second round is for supplies that feed each other
    for n in (*below[""], *sorted(rails)):
        tell(n, 0)
    head = "Power map (supply, its source, the sheets that use it)"
    return [head, *lines] if len(lines) > 1 else []


def feeds(circuit) -> dict[str, str]:
    """``{net: "IPS from U3 pin 5, for U4 pin 4"}`` for the supplies of a few chips."""
    types, out = circuit.supply_pins(), {}
    for n, nodes in circuit.on.items():
        chips = sorted({r for r, _p in nodes if circuit.is_chip(r)})
        few = 0 < len(chips) <= FEW
        if (
            _EARTH.search(n.upper())
            or not few
            or sum(circuit.is_capacitor(r) for r, _p in nodes) < 2
        ):
            continue
        gives = [
            r for r in chips if any(types.get((q, p)) == "power_out" for q, p in nodes if q == r)
        ]
        if gives:
            who = _pins(circuit, n, gives[0], {x for x in nodes if types.get(x) == "power_out"})
        else:
            who = _source(circuit, n, set())[0]
        takes = [r for r in chips if r not in gives and not (who and who.split()[0] == r)]
        said = [f"from {who}"] if who else []
        if takes:
            said.append("for " + " and ".join(_pins(circuit, n, r) for r in takes))
        out[circuit.shown(n)] = f"{circuit.shown(n)} " + ", ".join(said)
    return out
