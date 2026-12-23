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
#: A whole name that is a rail under ground and nothing more: ``NEG5V_DET`` and ``VNEG_FB`` are
#: signals about one, ``VIN-`` and ``VOUT-`` one half of a signal.
_NEGATIVE_RAIL = re.compile(
    rf"-?(?:A?VEE|V_?NEG|VGL|VNN|VBB)\d*(?:_{VOLTS})?|(?:-|[NM]|NEG_?|MINUS_?){VOLTS}[AD]?"
    rf"|{VOLTS}(?:-|N|_?NEG|_?MINUS)|-V(?:CC|DD|SS?)?"
    r"|(?:[AD]?V(?:CC|DD|SS?)?|VBATT?)(?:-|_?NEG|_?MINUS)")
#: ``0V``, ``0V0``, ``0.0V``, ``0V_ISO``: the return of a circuit whose author writes voltages.
#: ``0V9`` is the supply of a processor core, and ``0V_SENSE`` watches a ground and is none.
_ZERO = re.compile(r"[+-]?0+(?:[.P]0+)?V0*(?:DC|[AD])?(?:_[A-Z]\w*)?")
#: Words behind the name of a rail that make it a signal: it reports on the rail or acts on it.
_ABOUT = frozenset((
    "ADC", "ALERT", "DET", "DETECT", "DIV", "EN", "ENA", "ENABLE", "FAULT", "FB", "FLT", "GOOD",
    "MEAS", "MON", "NEN", "NOK", "OK", "PG", "PGOOD", "POK", "READY", "SENSE", "SNS", "STAT",
    "STATUS", "TRIP", "UVLO", "VFB", "VSENSE", "VSNS"))
_VOLTAGE = re.compile(r"(\d+)(?:[.P](\d+))?V(\d*)")


def is_ground_name(net: str | None) -> bool:
    """``net`` is named like the return of the circuit: a ground name, or zero volts."""
    return is_ground_net(net) or (
        bool(net) and bool(_ZERO.fullmatch(net.strip().upper())) and not only_about_a_rail(net))


def only_about_a_rail(net: str) -> bool:
    """``net`` is the name of a rail with a word that makes it a signal: ``+3V3_PG``,
    ``12V_SENSE``."""
    return bool(_ABOUT & set(re.split(r"[^A-Z0-9]+", net.upper())[1:]))


def is_below_ground(net: str) -> bool:
    """``net`` is named like a rail under ground."""
    return bool(_BELOW_GROUND.search(net.upper()))


def is_negative_supply(net: str) -> bool:
    """``net`` is the name of a rail under ground, and of nothing that watches or sets one."""
    return bool(_NEGATIVE_RAIL.fullmatch(net.upper()))


def is_positive_supply(net: str) -> bool:
    """``net`` is named like a rail above ground: a supply name, or a bare ``5V``."""
    from silkrein.schematic.authoring.sch_gd.bypass_bank import _is_supply_name
    return bool(net) and not is_ground_name(net) and not is_below_ground(net) \
        and (_is_supply_name(net) or bool(re.fullmatch(VOLTS, net.upper())))


def is_lower(a: str | None, b: str | None) -> bool:
    """Is net ``a`` below net ``b``, by their names: below ground, ground, a net that says
    nothing, a supply?"""
    def level(net: str | None) -> float:
        net = net or ""
        return -1 if is_below_ground(net) else 0 if is_ground_name(net) else \
            1 if is_positive_supply(net) else .5
    volts = [rail_volts(n or "") for n in (a, b)]
    if level(a) == level(b) == 1 and None not in volts:
        return volts[0] < volts[1]
    return level(a) < level(b)


def rail_volts(net: str) -> float | None:
    """The voltage a net's name states: ``+3V3`` → 3.3, ``VIN_12V`` → 12, ``VCC`` → ``None``."""
    m = _VOLTAGE.search(net.upper())
    if m is None:
        return None
    return float(f"{m.group(1)}.{m.group(2) or m.group(3) or 0}")
