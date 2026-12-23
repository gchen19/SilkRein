"""Which side of ground a net is on, from its name alone (#366).

Used where a wrong answer accuses somebody: a name that could be read two ways gives
``False`` from both predicates, never a guess. The broad question "is this a supply rail?"
stays with :mod:`silkrein.core.authoring.sch.net_roles`.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.sch.net_roles import is_ground_net

VOLTS = r"\d+(?:[.P]\d+)?V\d*"
#: A name that says the net is below ground, whatever else it says: ``-12V``, ``5V_NEG``,
#: ``N12V``, ``12VN``, ``MINUS_5V``, ``VCC-``, ``AVEE``, an LCD's ``VGL``.
_BELOW_GROUND = re.compile(
    rf"NEG|MINUS|VEE|VBB|VGL|VNN|^-|(?:^|[^A-Z0-9])(?:-|[NM]){VOLTS}|{VOLTS}N(?![A-Z])"
    rf"|^V[A-Z0-9_.]*-$|{VOLTS}-$")
_VOLTAGE = re.compile(r"(\d+)(?:[.P](\d+))?V(\d*)")


def is_below_ground(net: str) -> bool:
    """``net`` is named like a rail under ground."""
    return bool(_BELOW_GROUND.search(net.upper()))


def is_positive_supply(net: str) -> bool:
    """``net`` is named like a rail above ground: a supply name, or a bare ``5V``."""
    from silkrein.schematic.authoring.sch_gd.bypass_bank import _is_supply_name
    return bool(net) and not is_ground_net(net) and not is_below_ground(net) \
        and (_is_supply_name(net) or bool(re.fullmatch(VOLTS, net.upper())))


def rail_volts(net: str) -> float | None:
    """The voltage a net's name states: ``+3V3`` → 3.3, ``VIN_12V`` → 12, ``VCC`` → ``None``."""
    m = _VOLTAGE.search(net.upper())
    if m is None:
        return None
    return float(f"{m.group(1)}.{m.group(2) or m.group(3) or 0}")
