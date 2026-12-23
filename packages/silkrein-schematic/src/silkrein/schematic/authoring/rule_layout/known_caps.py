"""What is known of a capacitor on a rail, for what the sheet says of it (O4). Where it stands may
rest on a guess (:func:`.serves.share`); a note and the check of a note may not."""

from __future__ import annotations

from silkrein.core.authoring.sch.net_roles import is_power_net

from .serves import rail_chips, serves
from .values import CHIPS


def makers(d, reading, net):
    """The chips that make a rail: by their kind, or by an output pin on a supply net."""
    out = rail_chips(d, reading, net)[0]
    return out | {
        r
        for (r, p), n in d.net_of.items()
        if n == net and is_power_net(net) and d.kinds.get(r) in CHIPS
        and reading.role(r, p) == "output"
    }  # fmt: skip


def users(d, reading, cap, net):
    """The chips with a supply pin on the net; on a pin that only wants a capacitor, the chips
    with any pin there."""
    if reading.capacitor_role(cap) == "pin_bypass":
        return {r for (r, _p), n in d.net_of.items() if n == net and d.kinds.get(r) in CHIPS}
    return rail_chips(d, reading, net)[1] - makers(d, reading, net)


def known_part(d, spec, reading, cap, net):
    """The one part a capacitor is there for, ``None`` when nobody knows: the one the spec names,
    for a bulk capacitor the chip that makes the rail, else the only chip on a rail that no chip of
    the sheet makes. Between the maker of a rail and what it feeds nothing decides for a small
    one."""
    plain = [{k: v for k, v in p.items() if k != "subsystem"} for p in spec["parts"]]
    if who := serves(d, {**spec, "parts": plain}, cap, net):
        return who
    made, fed = makers(d, reading, net), users(d, reading, cap, net)
    if made and (not fed or reading.capacitor_role(cap) == "bulk"):
        return min(made) if len(made) == 1 else None
    if made:
        return None
    return min(fed) if len(fed) == 1 else None
