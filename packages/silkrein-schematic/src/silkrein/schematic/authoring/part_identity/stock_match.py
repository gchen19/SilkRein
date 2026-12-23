"""The stock KiCad symbol a part's value names, and whether its pin numbers fit the nets (#366).

A symbol may be offered as a replacement, or lend its pin names, only when it is drawn for
the part's package, every wired pad is one of its pins, and no net contradicts a pin. When
several symbols pass the name and package tests and their pinouts differ, none is right.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_ground_net
from silkrein.parts.authoring.stock_symbols import (
    StockIndex,
    StockPin,
    part_numbers,
    voltage_variants,
)

from .kinds import symbol_kind
from .pin_names import pin_role
from .rails import is_below_ground, is_positive_supply

#: Roles a ground net contradicts: a pin that feeds, or is fed from, a rail above ground.
_NOT_GROUND = {"supply", "output", "switch", "bootstrap"}
_REGULATOR = {"linear_regulator", "switching_regulator", "charge_pump", "voltage_reference"}


@dataclass(frozen=True)
class StockMatch:
    """What the installed libraries say of a part. ``kind`` needs only the name; ``lib_id``
    also needs the package, and ``agrees`` the nets (``why`` says what they contradict)."""

    kind: str | None = None
    named: str = ""                 # the symbol, in any package, that gave the kind
    exact: bool = False             # the value is that symbol's name, not only its family
    lib_id: str | None = None
    agrees: bool = False
    why: str = ""
    pins: tuple[tuple[str, StockPin], ...] = ()

    @property
    def pin_map(self) -> dict[str, StockPin]:
        return dict(self.pins)


def stock_kind(index: StockIndex, lib_id: str) -> str | None:
    """The kind of part a library symbol draws."""
    prop = index.properties(lib_id)
    text = f"{prop.get('Description', '')} {prop.get('ki_keywords', '')}"
    return symbol_kind(lib_id, text, [p.name for p in index.pins(lib_id).values()])


def contradictions(kind: str, pins: Mapping[str, StockPin], pads: Mapping[str, str]) -> list[str]:
    """What the nets on ``pads`` say against ``pins``, one phrase each; empty when nothing.
    An input tied to ground or to a supply is ordinary and says nothing."""
    out = [f"it has no pad {p}" for p in pads if p not in pins]
    roles = {p: pin_role(pins[p].name, pins[p].type, kind) for p in pads if p in pins}
    split = any(is_below_ground(net) for net in pads.values())
    for pad, role in roles.items():
        net, said = pads[pad], f"pad {pad} is {pins[pad].name or role} and the net is {pads[pad]!r}"
        if (role == "ground" and is_positive_supply(net)) \
                or (role in _NOT_GROUND and is_ground_net(net) and not split) \
                or (role == "input" and kind in _REGULATOR and is_ground_net(net)) \
                or (role == "negative_supply" and is_positive_supply(net)):
            out.append(said)
    return out + _transistor_faults(kind, roles, pads)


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


def match_stock(value: str | None, mpn: str | None, footprint: str | None,
                pads: Mapping[str, str], index: StockIndex) -> StockMatch:
    """The :class:`StockMatch` of one part wired as ``pads`` (``{pad: net}``)."""
    kind, named, exact = None, "", False
    for base in part_numbers(value, mpn):
        if kind is None:
            exact = bool(index.named(base))
            ids = index.named(base) or index.family(base)
            kinds = {stock_kind(index, lib_id) for lib_id in ids[:60]}
            if len(kinds) == 1 and None not in kinds:
                kind, named = kinds.pop(), ids[0]
        found = index.candidates(base, footprint or "")
        whole = [lib_id for lib_id in found if lib_id.partition(":")[2].upper() == base]
        right = voltage_variants(whole or found, base, str(value or ""))
        if not found:
            continue
        lib_id = (right or found)[0]
        own = stock_kind(index, lib_id) or "ic"
        pins = index.pins(lib_id)
        if not pins or len({_pinout(index, i, own) for i in (whole or found)}) != 1:
            return StockMatch(kind or own, lib_id, exact=True,
                              why="its variants in this package have different pinouts")
        against = contradictions(own, pins, pads)
        if not right:
            against.append("there is no variant of this voltage")
        return StockMatch(own, lib_id, True, lib_id, bool(pads) and not against,
                          "; ".join(against), tuple(pins.items()))
    return StockMatch(kind, named, exact)


def _pinout(index: StockIndex, lib_id: str, kind: str) -> tuple:
    return tuple(sorted((pad, pin_role(p.name, p.type, kind), p.unit)
                        for pad, p in index.pins(lib_id).items()))
