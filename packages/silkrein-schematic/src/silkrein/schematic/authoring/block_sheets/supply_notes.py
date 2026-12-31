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
_INPUT, _OUTPUT = (re.compile(rf"(?:^|_)V?{way}(?:_|\d*$)") for way in ("IN", "OUT"))
_GIVES_NOTHING = {
    "resistor", "capacitor", "polarized_capacitor", "inductor", "ferrite", "ferrite_bead", "fuse",
    "led", "diode", "crystal", "connector", "test_point",
}  # fmt: skip
_UNTOLD = {"passive", "unspecified", "output", "free", ""}  # types of a pin that may be a source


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


def _across(circuit, net):
    """``[(part, net on its other side)]`` of the parts that let a supply on ``net`` pass. A ground
    is no such side: a resistor to it measures a current and feeds nothing."""
    parts = dict.fromkeys(r for r, _p in circuit.on[net] if _through(circuit, r))
    far = [(r, next(iter(circuit.nets[r] - {net}))) for r in parts]
    return [(r, n) for r, n in far if not _EARTH.search(n.upper())]


def _behind(circuit, net, rails) -> list[tuple[str, str]]:
    """``[(the part next to the net, a supply behind it)]`` over such parts in a row."""
    first, at, been, out = "", net, {net}, []
    for _ in range(3):
        step = [(r, n) for r, n in _across(circuit, at) if n not in been]
        if len(step) != 1:
            break
        first, at = first or step[0][0], step[0][1]
        if at in rails:
            out.append((first, at))
        been.add(at)
    return out


def _plugs(circuit, net) -> list[str]:
    return sorted({r for r, _p in circuit.on[net] if circuit.kind.get(r) == "connector"})


def _brought_in(circuit, net) -> bool:
    """A net without a name of a supply that comes in at a connector and goes to the next part."""
    others = {r for r, _p in circuit.on[net]} - set(_plugs(circuit, net))
    kinds = {circuit.kind.get(r) for r in others if not _through(circuit, r)}
    return bool(_plugs(circuit, net)) and kinds <= {"diode", "capacitor", "polarized_capacitor"}


def _ends(circuit, diode) -> dict[str, set[str]]:
    """``{net: the names of the diode's pins on it}``, ``K`` and ``A``."""
    return {n: {circuit.pin_name(r, p).upper() for r, p in circuit.on[n] if r == diode}
            for n in circuit.nets[diode]}  # fmt: skip


def _boosted(circuit, net) -> bool:
    """Does a diode lead from the net on to a supply, as at the coil of a boost converter?"""
    on = {r for r, _p in circuit.on[net] if circuit.kind.get(r) == "diode"}
    return any(ends[net] == {"A"} and any(n not in circuit.signal and names == {"K"}
                                          for n, names in ends.items())
               for ends in (_ends(circuit, r) for r in on))  # fmt: skip


def _over_diodes(circuit, net, rails) -> tuple[str, str] | None:
    """The diodes that feed the net, as :func:`_source` says it: the cathode is on it, and the anode
    on a supply or on the coil that a chip switches. Not one that carries the current of a coil back
    to the net, nor one that protects a regulator by leading its output back to its input."""
    got = []
    for r in sorted({r for r, _p in circuit.on[net] if circuit.kind.get(r) == "diode"}):
        if _ends(circuit, r)[net] != {"K"}:
            continue
        for far in sorted(n for n, names in _ends(circuit, r).items() if names == {"A"}):
            coils = [q for q, _p in circuit.on[far] if circuit.kind.get(q) == "inductor"]
            chips = [q for q, _p in circuit.on[far] if circuit.is_chip(q)]
            back = any(net in circuit.nets[q] for q in (*coils, *_made_by(circuit, far)))
            if _EARTH.search(far.upper()) or back:
                continue
            if far not in circuit.signal:
                got.append((r, far))
            elif coils and chips:
                got.append((f"{chips[0]} and {r}", next(iter(circuit.nets[coils[0]] - {far}), "")))
            elif _brought_in(circuit, far):
                got.append((r, ""))
    if len(got) < 2:
        return got[0] if got else None
    return ", ".join(dict.fromkeys(who for who, _up in got)), ""


def _made(circuit, net, rails) -> tuple[str, str] | None:
    """What gives the net its supply, where the circuit shows the direction: an output, a chip and
    its coil, a diode."""
    if givers := _made_by(circuit, net):
        return givers[0], _fed_by(circuit, givers[0], net, rails)
    for r, far in _across(circuit, net):
        chips = [q for q, _p in circuit.on[far] if circuit.is_chip(q)]
        coil = circuit.kind.get(r) == "inductor" and not _boosted(circuit, far)
        if far in circuit.signal and len(circuit.on[far]) < 5 and chips and coil:
            return f"{chips[0]} and {r}", _fed_by(circuit, chips[0], net, rails)
    return _over_diodes(circuit, net, rails)


def _may_be_made(circuit, net) -> bool:
    """Is there a part on the net that could give the supply, though its symbol does not say so: a
    battery, a transistor, a chip whose pin is only called passive?"""
    types = circuit.supply_pins()
    return any(circuit.kind.get(r) not in _GIVES_NOTHING and not circuit.is_guard(r)
               and types.get((r, p)) in _UNTOLD for r, p in circuit.on[net])  # fmt: skip


def _towards(net) -> int:
    """1 for the name of an input, -1 for that of an output, 0 for any other."""
    return bool(_INPUT.search(net.upper())) - bool(_OUTPUT.search(net.upper()))


def _comes_from(circuit, net, far, rails) -> bool | None:
    """Does the supply come from ``far`` to ``net``, over a part that lets it pass both ways?
    ``None``: the circuit does not show it. With a connector on both nets one is the input and one
    the load, and only a name can say which (``VIN``, ``+5V_OUT``)."""
    if _made(circuit, far, rails):
        return True
    here, there = _plugs(circuit, net), _plugs(circuit, far)
    if here and there:
        up, own = _towards(far), _towards(net)
        return None if up == own else up > own
    if (here and not _may_be_made(circuit, far)) or (there and not _may_be_made(circuit, net)):
        return bool(there)
    return len(circuit.on[far]) > len(circuit.on[net])


def _source(circuit, net, rails) -> tuple[str, str]:
    """``(who makes the net, the supply that is made from)``, as far as the circuit shows it. A
    connector is named last, and not where another one may be the input."""
    if made := _made(circuit, net, rails):
        return made
    unclear = False
    beside = [(r, n) for r, n in _across(circuit, net)
              if n not in circuit.signal or _brought_in(circuit, n)]  # fmt: skip
    for r, far in (*beside, *_behind(circuit, net, rails)):
        way = _comes_from(circuit, net, far, rails)
        if way:
            return r, far if far in rails or far not in circuit.signal else ""
        unclear |= way is None
    plugs = _plugs(circuit, net)
    return (", ".join(plugs), "") if 0 < len(plugs) < 3 and not unclear else ("", "")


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
