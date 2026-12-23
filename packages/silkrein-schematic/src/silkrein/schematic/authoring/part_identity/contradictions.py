"""What the spec says against a set of pin names (#366).

A symbol whose pin numbers are wrong for a part draws a different circuit, and the drawing
looks right. So before the pins of a library symbol are believed, everything the spec tells of
the pads is held against them: the names of the nets, the voltages they state, and the pins
the author declared or wrote down. One phrase per contradiction; no phrase is no proof, which
is why :func:`confirmed` answers separately whether anything spoke FOR the pins.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Mapping

from silkrein.core.authoring.sch.net_roles import is_ground_net
from silkrein.parts.authoring.stock_symbols import StockPin

from .kinds import TRANSISTORS
from .pin_names import REGULATORS, norm, pin_role
from .rails import is_below_ground, is_positive_supply, rail_volts

#: Roles a ground net contradicts: a pin that feeds, or is fed from, a rail above ground.
_NOT_GROUND = {"supply", "output", "switch", "bootstrap"}
#: Roles by what they are to the circuit. Two pins of different classes are not the same pin;
#: a role that is not here proves nothing either way.
_CLASS = {
    "input": "in", "supply": "in", "output": "out", "switch": "out", "ground": "low",
    "negative_supply": "low", "feedback": "tap", "reference": "tap",
    **{r: r for r in ("gate", "drain", "source", "base", "collector", "emitter", "anode",
                      "cathode", "noninverting", "inverting", "positive", "negative")},
}
_SHARP = REGULATORS | TRANSISTORS | {"opamp", "comparator", "diode", "led", "shunt_reference"}
_CALLED = {"GATE": "gate", "BASE": "base", "DRAIN": "drain", "COLLECTOR": "collector",
           "EMITTER": "emitter"}      # not SOURCE: a signal source is called that too
_IN_NET = re.compile(r"V_?IN\d*")
_OUT_NET = re.compile(r"V?_?OUT\d*")
_TAP_NET = re.compile(r"V?FB\d*|FEEDBACK")
_AMP_IN = re.compile(r"(V?IN|INPUT)_?[+-]|(V?IN)_?[PNM]|[+-](V?IN)")
_BANDGAP = 1.25                       # volts of an adjustable regulator with ADJ on ground


def role_class(role: str, kind: str) -> str | None:
    """What a role is to the circuit, ``None`` for one that is not compared. On a chip of a
    kind without a fixed pinout only its supply and ground pins are."""
    said = _CLASS.get(role)
    return said if kind in _SHARP or said in ("in", "low") else None


def clash(a: str, b: str, kind: str) -> bool:
    """Can one pin of a part of ``kind`` not have both roles?"""
    x, y = role_class(a, kind), role_class(b, kind)
    return x is not None and y is not None and x != y and {x, y} != {"out", "tap"}


def pin_clashes(kind: str, pins: Mapping[str, StockPin], told: Mapping[str, str]) -> list[str]:
    """The pads the author calls something else than ``pins``. ``told`` is ``{pad: name}``."""
    return [f"the spec says pad {pad} is {name} and the symbol has {pins[pad].name}"
            for pad, name in told.items() if pad in pins and name
            and clash(pin_role(name, "", kind), pin_role(pins[pad].name, pins[pad].type, kind),
                      kind)]


def contradictions(kind: str, pins: Mapping[str, StockPin], pads: Mapping[str, str],
                   told: Mapping[str, str] | None = None, alone: Collection[str] = ()
                   ) -> list[str]:
    """What speaks against ``pins`` on ``pads`` (``{pad: net}``), one phrase each. An input
    tied to ground or to a supply is ordinary and says nothing. A net named after a pin
    (``GATE``, ``VOUT``, ``FB``) means a pin of this part only where it is the one chip or
    transistor on the net; ``alone`` lists those nets."""
    out = [f"it has no pad {p}" for p in pads if p not in pins]
    roles = {p: pin_role(pins[p].name, pins[p].type, kind) for p in pads if p in pins}
    split = any(is_below_ground(net) for net in pads.values())
    for pad, role in roles.items():
        net = pads[pad]
        if (role == "ground" and is_positive_supply(net)) \
                or (role in _NOT_GROUND and is_ground_net(net) and not split
                    and not makes_a_ground(kind, {q: pins[q].unit for q in roles},
                                           roles, pads, pad)) \
                or (role == "input" and kind in REGULATORS and is_ground_net(net)) \
                or (role == "negative_supply" and is_positive_supply(net)) \
                or (net in alone and _misnamed(kind, roles, pads, pad)):
            out.append(f"pad {pad} is {pins[pad].name or role} and the net is {net!r}")
    out += _open_pads(pins, roles, pads, told or {}) + pin_clashes(kind, pins, told or {})
    out += _transistor_faults(kind, roles, pads) + _regulator_faults(kind, pins, roles, pads)
    return out + _bridge_faults(pins, pads)


def makes_a_ground(kind: str, units: Mapping[str, int], roles: Mapping[str, str],
                   pads: Mapping[str, str], pad: str) -> bool:
    """Is ``pad`` the output of an amplifier that makes a ground of its own, half way between its
    supplies? It is wired as a follower: its inverting input is on the same net and its other
    input is not. And its lower supply is on another ground, or the output would be shorted, as
    it is on a part whose pins are numbered the wrong way round."""
    if kind != "opamp" or roles[pad] != "output":
        return False
    net, unit = pads[pad], units[pad]
    gate = {roles[q]: pads[q] for q in roles if units[q] == unit}
    low = {pads[q] for q, role in roles.items() if role in ("ground", "negative_supply")}
    return gate.get("inverting") == net and gate.get("noninverting") not in (None, net) \
        and bool(low) and net not in low and all(map(is_ground_net, low))


def confirmed(kind: str, pins: Mapping[str, StockPin], pads: Mapping[str, str],
              told: Mapping[str, str] | None = None) -> bool:
    """Does anything in the spec speak for ``pins``: a ground pin on a ground, a supply pin on
    a supply, a pin the author calls the same?"""
    for pad, net in pads.items():
        role = pin_role(pins[pad].name, pins[pad].type, kind) if pad in pins else "unknown"
        said = (told or {}).get(pad)
        if (role in ("ground", "source", "emitter", "negative_supply") and is_ground_net(net)) \
                or (role in ("supply", "input") and is_positive_supply(net)) \
                or (said and _CLASS.get(role)
                    and _CLASS.get(role) == _CLASS.get(pin_role(said, "", kind))):
            return True
    return False


def _open_pads(pins: Mapping[str, StockPin], roles: Mapping[str, str], pads: Mapping[str, str],
               told: Mapping[str, str]) -> list[str]:
    """The net of an output that the spec wires to a pad the symbol leaves unconnected, while the
    output itself is open. Tying such a pad to ground or to a net of the part does no harm, and
    real boards run signals over one."""
    idle = [q for q, p in pins.items() if q not in pads and p.type in ("output", "power_out")]
    if not idle:
        return []
    more = f" and leaves its output, pad {idle[0]} ({pins[idle[0]].name}), open"
    mine = Counter(pads.values())
    return [f"pad {pad} is not connected inside the part ({pins[pad].name or 'NC'}) and the spec "
            f"puts it on {pads[pad]!r}{more}" for pad, role in roles.items()
            if role == "nc" and pad not in told and not is_ground_net(pads[pad])
            and mine[pads[pad]] == 1]


# --- nets named after a pin ----------------------------------------------------------

def _terminal(net: str) -> str | None:
    """``Q1_GATE``, ``GATE2`` → ``gate``; ``None`` for a name with two such words."""
    said = {_CALLED[w] for word in re.split(r"[^A-Z0-9]+", net.upper())
            if (w := word.rstrip("0123456789")) in _CALLED}
    return said.pop() if len(said) == 1 else None


def _misnamed(kind: str, roles: Mapping[str, str], pads: Mapping[str, str], pad: str) -> bool:
    """Is the net of ``pad`` named after another pin of this part than the one it is on? Not
    where the net joins the two."""
    net, role = pads[pad], roles[pad]
    here = {roles[p] for p in roles if pads[p] == net}
    word = net.upper().lstrip("/")
    if kind in TRANSISTORS:
        said = _terminal(net)
        return said in _own_terminals(kind) and role != "unknown" and said not in here
    if kind in ("opamp", "comparator"):
        return role == "output" and bool(_AMP_IN.fullmatch(word)) \
            and not here & {"inverting", "noninverting"}
    if kind in REGULATORS | {"shunt_reference"} and _TAP_NET.fullmatch(word):
        return role_class(role, kind) in ("in", "out", "low", "cathode", "anode") \
            and not here & {"feedback", "reference"} \
            and bool({"feedback", "reference"} & set(roles.values()))
    if kind in REGULATORS:
        return (role == "input" and bool(_OUT_NET.fullmatch(word)) and "output" not in here) \
            or (role == "output" and bool(_IN_NET.fullmatch(word)) and "input" not in here)
    return False


def _own_terminals(kind: str) -> set[str]:
    return {"nmos": {"gate", "drain"}, "pmos": {"gate", "drain"}}.get(
        kind, {"base", "collector", "emitter"} if kind in ("npn", "pnp") else set())


# --- what cannot be wired like that --------------------------------------------------

def _transistor_faults(kind: str, roles: Mapping[str, str], pads: Mapping[str, str]) -> list[str]:
    """A terminal pair that would conduct through the body or forward-biased junction for as
    long as the board has power."""
    at = {role: pads[pad] for pad, role in roles.items()}
    high, low = {"nmos": ("source", "drain"), "npn": ("emitter", "collector"),
                 "pmos": ("drain", "source"), "pnp": ("collector", "emitter")}.get(kind, ("", ""))
    a, b = at.get(high, ""), at.get(low, "")
    if a and b and ((is_positive_supply(a) and is_ground_net(b))
                    or (is_ground_net(b) and not is_ground_net(a) and not is_below_ground(a))):
        return [f"the {high} would be on {a!r} and the {low} on {b!r}"]
    return []


def _regulator_faults(kind: str, pins: Mapping[str, StockPin], roles: Mapping[str, str],
                      pads: Mapping[str, str]) -> list[str]:
    """A linear regulator that would have to give more than it gets, or an adjustable one with
    its ADJ pin on ground and an output that is not its reference voltage."""
    if kind not in ("linear_regulator", "voltage_reference"):
        return []
    volts = {role: {v for pad, r in roles.items() if r == role and is_positive_supply(pads[pad])
                    and (v := rail_volts(pads[pad])) is not None} for role in ("input", "output")}
    fed, gives = max(volts["input"], default=None), max(volts["output"], default=None)
    out = []
    if fed is not None and gives is not None and gives > fed:
        out.append(f"it would have to make {gives:g} V from {fed:g} V")
    grounded = [p for p in roles if norm(pins[p].name) == "ADJ" and is_ground_net(pads[p])]
    if grounded and gives is not None and abs(gives - _BANDGAP) > .1:
        out.append(f"pad {grounded[0]} is ADJ and is on ground, which gives {_BANDGAP} V and not "
                   f"{gives:g} V: a fixed regulator has that pin on ground")
    return out


def _bridge_faults(pins: Mapping[str, StockPin], pads: Mapping[str, str]) -> list[str]:
    """The + end of a rectifier bridge is its higher one, and no AC net is on either end."""
    if not {"+", "-", "~", ""} >= {p.name for p in pins.values()} or len(pins) != 4:
        return []
    at = {pins[p].name: net for p, net in pads.items() if p in pins}
    plus, minus = at.get("+", ""), at.get("-", "")
    wrong = any(re.match(r"~|AC(?![A-Z])", net.upper()) for net in (plus, minus)) \
        or (is_ground_net(plus) and minus and not is_below_ground(minus)
             and not is_ground_net(minus)) or is_positive_supply(minus)
    return [f"its + end would be on {plus!r} and its - end on {minus!r}"] if wrong else []
