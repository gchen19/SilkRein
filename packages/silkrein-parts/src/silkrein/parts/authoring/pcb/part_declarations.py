"""What a part of the spec says about itself beyond its symbol and footprint.

``unwired`` (#1301): the reason why a part is in no net on purpose. ``power_role`` (#1298):
which way the supply goes at a connector.
"""
from __future__ import annotations

from silkrein.core.authoring.pcb.spec_model import POWER_ROLE_ENUM


def parse_power_role(raw, idx: int) -> str | None:
    """``parts[].power_role``: one of :data:`POWER_ROLE_ENUM`."""
    if raw is None or (isinstance(raw, str) and raw in POWER_ROLE_ENUM):
        return raw
    msg = (f"parts[{idx}] power_role {raw!r} not in POWER_ROLE_ENUM "
           f"(accepted: {sorted(POWER_ROLE_ENUM)})")
    raise ValueError(msg)


def parse_unwired(raw, idx: int) -> str | None:
    """``parts[].unwired``: the reason, ``""`` for a blank one (which waives nothing)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw.strip()
    msg = f"parts[{idx}].unwired must be a text that says why the part is in no net, got {raw!r}"
    raise ValueError(msg)


def unwired_reasons(parts) -> dict[str, str]:
    """``{ref: why}`` of the parts left in no net on purpose, those with a reason only."""
    return {p.ref: p.unwired for p in parts if p.unwired}


def unwired_but_wired(parts, nets) -> dict[str, list[str]]:
    """``{ref: [net, ...]}`` of the parts that say ``unwired`` and are in a net all the same."""
    declared = {p.ref for p in parts if p.unwired is not None}
    found: dict[str, list[str]] = {}
    for net in nets:
        for ref in dict.fromkeys(ref for ref, _pin in net.nodes):
            if ref in declared:
                found.setdefault(ref, []).append(net.name)
    return found


def contradiction(ref: str, nets: list[str]) -> str:
    some = ", ".join(map(repr, nets[:4])) + (f" and {len(nets) - 4} more" if len(nets) > 4 else "")
    return (f"{ref} says \"unwired\" and is in net {some}: remove \"unwired\", or take the "
            "part out of every net. A single open pin goes in \"no_connect\".")


def check_unwired(parts, nets) -> None:
    """A part cannot be left unwired on purpose and be in a net."""
    if wrong := unwired_but_wired(parts, nets):
        raise ValueError("; ".join(contradiction(*row) for row in wrong.items()))
