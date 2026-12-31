"""The digital signals of a sheet, and what one is called that nobody named."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from .guards import wired_whole
from .net_use import is_auto_name
from .outside import outside
from .rail_names import plain
from .split_nets import real
from .values import PLUGS

SENSOR = 4  # a chip of so few pins is a sensor or a driver, and its wire says what it does
APART = 2  # grid steps from one name to the next
LOGIC = ("mcu", "ic")
_ISOLATOR = re.compile(r"Isolator:|Relay|^(EL|PC|TLP|LTV|4N|6N|HCPL|MOC)\d", re.IGNORECASE)
#: Pin names that say where on a controller a signal is, and not what it is for.
_PLACE = re.compile(
    r"(GP)?IO_?[A-Z]?\d+|GP\d+|P[A-Z]?_?\d+([._]\d+)?|[AD]\d+|(PIN)?_?\d*", re.IGNORECASE)


def signals(m):
    """``{net: parts}`` of the digital signals. Each runs between chips and connectors, a chip among
    them, or back to its own chip, and touches no other part than two-pin ones. One that a resistor
    in its way cuts in two goes by the name of the one half; the other half stays a wire. So does
    one with a pin that has no room for a name. On a sheet that goes by name (:mod:`.by_name`) the
    signals between a controller and an optocoupler or a relay, and those between two connectors,
    are among them."""
    ends = {n: {r for r, _p in on if r in m.dev} for n, on in m.nodes_of.items()}
    apart = isolators(m)
    driven = apart if m.reading.alone is not None else set()
    clocked = {n for o in m.osc.values() for n in o.nets + o.pins}
    open_to = {
        n: on for n, on in ends.items()
        if m.c(n) == "S" and on and n not in m.busof and n not in m.buses and n not in clocked
        and all(r in driven or _end(m, r) for r in on)
        and not any(m.reading.role(*q) in ("feedback", "ground") for q in m.nodes_of[n])
    }  # fmt: skip
    out = {n: on for n, on in open_to.items() if len(on) > 1 or _comes_back(m, n)}
    for r, a, b in m.S:
        if m.kind[r] == "R" and a in open_to and b in open_to and not {a, b} & out.keys():
            half = min((a, b), key=lambda n: (is_auto_name(real(n)), not ends[n] & _plugs(m), n))
            out[half] = open_to[a] | open_to[b]
    held = wired_whole(m, out) | {real(n) for n in close_pins(m)}
    plugs = _plugs(m) if m.reading.alone is not None else set()
    return {
        n: frozenset(on) for n, on in out.items()
        if real(n) not in held
        and (on <= plugs or any(m.d.kinds.get(r) in LOGIC for r in on - apart))
    }  # fmt: skip


def behind(m, nets):
    """``{signal: its other half}`` for those of ``nets`` that a resistor cuts in two."""
    return {n: k for r, a, b in m.S if m.kind[r] == "R" for n, k in ((a, b), (b, a))
            if n in nets and k not in nets and m.c(k) == "S"
            and any(q in m.dev for q, _p in m.nodes_of[k])}  # fmt: skip


def close_pins(m):
    """The signals with a pin so close to that of another one that two names would overlap."""
    out = set()
    for r in m.dev:
        rows = defaultdict(list)
        for _p, n, _t, at, way in m.dev_pins(r)[0]:
            if n and m.c(n) == "S":
                rows[way].append((at[bool(way[0])], n))
        for row in rows.values():
            for (x, n), (y, k) in itertools.pairwise(sorted(row)):
                if n != k and y - x < APART:
                    out |= {n, k}
    return out


def _comes_back(m, net):
    """Does the net leave a chip and end on another side of it?"""
    pins = {(r, str(p)) for r, p in m.nodes_of[net]}
    ways = {o for r in {r for r, _p in pins} if r in m.dev
            for p, n, _t, _at, o in m.dev_pins(r)[0] if n == net}  # fmt: skip
    return len(ways) > 1


def _plugs(m):
    return {r for r in m.dev if m.d.kinds.get(r) in PLUGS}


def _end(m, ref):
    """Is this a part that digital signals run to by name: a connector, a push button of more than
    two pins, or a chip that is no sensor of a few pins and no optocoupler?"""
    kind = m.d.kinds.get(ref)
    if kind in PLUGS or kind == "switch":
        return True
    return kind in LOGIC and len(m.d.pins(ref)) > SENSOR and ref not in isolators(m)


def isolators(m):
    """The optocouplers and relays."""
    return {r for r in m.dev
            if any(_ISOLATOR.search(s or "") for s in (m.d.parts[r].symbol, m.d.parts[r].value))}


def renamed(nets, names):
    """The nets with the ``{net: name}`` that some of them got."""
    return frozenset(names.get(real(n), real(n)) + n[len(real(n)):] for n in nets)


def names_for(m, nets):
    """``{net: name}``: the part and the name of the pin that says what the signal is for. The pin
    of the smaller part goes first, and one that only counts (``IO12``) last; a net of numbered
    header pins alone gets none. Nor does one that goes on outside this block: the other
    blocks know it by the name it has."""
    out, taken = {}, {n.upper() for n in m.nodes_of}
    away = outside(m.source).away
    for net in sorted(n for n in nets if real(n) not in away):
        said = []
        for r, p in m.nodes_of[net]:
            pin = m.reading.pin(r, p) if r in m.dev else None
            word = _word(pin.name) if pin and pin.name else ""
            place = bool(_PLACE.fullmatch(word))
            if re.search(r"[A-Za-z]", word) and not (place and m.d.kinds.get(r) in PLUGS):
                said.append((place, len(m.d.pins(r)), r, word))
        if not said:
            continue
        _place, _size, ref, word = min(said)
        name = next(t for i in range(1, 99)
                    if (t := f"{ref}_{word}" + f"_{i}" * (i > 1)).upper() not in taken)  # fmt: skip
        taken.add(name.upper())
        out[real(net)] = name
    return out


def _word(pin_name):
    """A pin name as part of a net's: of ``IO14/TMS`` the first word, and ``D/~{C}`` as ``DC``."""
    said = re.sub(r"[{}~]", "", pin_name)
    word = plain(said)
    return word if len(word) > 1 else re.sub(r"\W", "", said)
