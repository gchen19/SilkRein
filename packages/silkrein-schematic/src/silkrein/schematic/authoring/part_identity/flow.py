"""Which way the power goes at a connector: into the circuit, or out of it."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .pin_names import name_role

if TYPE_CHECKING:
    from .identify import PartIdentity

#: Two-pin parts the supply current runs through.
_IN_LINE = {"inductor", "ferrite_bead", "fuse", "diode"}
#: Where the current of a high-side switch comes in, and where it leaves.
_SWITCH = {"pmos": ("source", "drain"), "pnp": ("emitter", "collector")}
_GIVES = {"output", "status", "switch"}
_TAKES = {"supply", "input", "noninverting", "inverting"}
_FAR = 4                                               # parts in line, seen from the connector


def _flow_word(net: str | None) -> str | None:
    """``VIN`` came in through the connector it is on, ``VOUT`` goes out."""
    said = name_role(net, True)
    if said is None or said[1] < 1.0 or is_ground_net(net):
        return None
    return {"supply_in": "input", "input": "input", "output": "output"}.get(said[0])


def _vote(net: str, parts: Mapping[str, PartIdentity]) -> str | None:
    """What the chips and switches on the net itself say of a connector on it."""
    on = [(q.kind, pin.role) for q in parts.values() if q.kind != "connector"
          for pin in q.pins.values() if pin.net == net]
    if any(role in _GIVES or role == _SWITCH.get(kind, ("", ""))[1] for kind, role in on):
        return "output"
    if any(role in _TAKES or role == _SWITCH.get(kind, ("", ""))[0] for kind, role in on):
        return "input"
    return None


def _behind(nets: set[str], parts: Mapping[str, PartIdentity]) -> set[str]:
    """The nets one coil, fuse, bead or diode further on."""
    out = set()
    for q in parts.values():
        ends = {pin.net for pin in q.pins.values()}
        if q.kind in _IN_LINE and len(ends) == 2 and ends & nets:
            out |= {n for n in ends if n and not is_ground_net(n)}
    return out


def _direction(net: str, parts: Mapping[str, PartIdentity]) -> str | None:
    seen, here = {net}, {net}
    for _step in range(_FAR):
        votes = {v for n in sorted(here) if (v := _vote(n, parts))}
        if votes:
            return "output" if "output" in votes else "input"
        here = _behind(here, parts) - seen
        seen |= here
    return None


def with_flow(part: PartIdentity, parts: Mapping[str, PartIdentity]) -> PartIdentity:
    """A connector's direction, from the chips its supplies lead to: a supply that only feeds
    chips came in through it, one that a regulator or a switch makes goes out."""
    if part.kind != "connector":
        return part
    nets = [pin.net for pin in part.pins.values() if pin.net and pin.role not in ("ground", "nc")]
    votes = {v for n in nets if (v := _direction(n, parts))}
    votes = votes or {word for n in nets if (word := _flow_word(n))}
    return replace(part, flow=votes.pop()) if len(votes) == 1 else part
