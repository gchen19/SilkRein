"""What a pin's symbol type and name say about a supply pin left open (#854).

One reading for the spec check, which sees the pin before there is a sheet, and for
``verify``, which sees it on a netlist. A name is only asked about the PIN: the name of a
net decides nothing here.
"""
from __future__ import annotations

import re

#: A pin name that is a supply or a ground and nothing else (``VDD_3``, ``VSSA``, ``EP``).
_SUPPLY = re.compile(
    r"(?:[ADP]?(?:VDD|VCC|VSS|GND)[ADP]?|VDDIO|VCCIO|VBUS|EP|E?PAD|DAP|V[+-])(?:_?\d+)?",
    re.IGNORECASE)
_GROUND = re.compile(r"(?:[ADPS]?(?:VSS|GND)\w*|EP|E?PAD|DAP)", re.IGNORECASE)
_THERMAL = re.compile(r"EP|E?PAD|DAP|THERMAL\w*", re.IGNORECASE)
#: What some libraries call a pin that is not bonded and still type ``power_in``.
_NOTHING = re.compile(r"NC|N\.C\.|DNC", re.IGNORECASE)

#: References of the parts where power comes onto a board: connectors, batteries, test points.
CONNECTOR_REF = re.compile(r"(?:J|P|TP|CN|CON|BT|BAT|BUS)\d")


def is_connector_part(ref: str, symbol: str, footprint: str, role: str | None) -> bool:
    """A connector, battery or test point, by its symbol, footprint, role or reference: power
    may come in there."""
    lib = symbol.rpartition(":")[0]
    return bool(lib.startswith("Connector") or footprint.startswith("Connector")
                or lib == "TestPoint"
                or (role or "").lower() in ("connector", "test_point", "testpoint")
                or CONNECTOR_REF.match(ref))

NEEDED, DOUBTFUL = "needed", "doubtful"


def plain_name(name: str | None) -> str:
    """A pin name without KiCad's markup: ``V_{SS}`` is ``VSS``."""
    return re.sub(r"[_~^]\{|\}", "", name or "").strip()


def is_ground_pin(name: str | None) -> bool:
    """The pin's own name says ground, or thermal pad."""
    return bool(_GROUND.fullmatch(plain_name(name)))


def judge_open_pin(name: str | None, pin_type: str | None, *, connector: bool,
                   grounded: bool) -> str | None:
    """What it means that this pin is on no net: :data:`NEEDED`, the part has no power or no
    return there; :data:`DOUBTFUL`, it may be meant; ``None``, no supply pin.

    A ``connector`` may offer more supplies than the board takes, and the thermal pad of a
    part that is ``grounded`` by another pin may be allowed to float. Libraries type some
    supply pins ``passive``: there the name is all there is, and it proves nothing."""
    plain = plain_name(name)
    if pin_type == "no_connect" or _NOTHING.fullmatch(plain):
        return None
    if pin_type != "power_in":
        return DOUBTFUL if _SUPPLY.fullmatch(plain) else None
    if connector or (grounded and _THERMAL.fullmatch(plain)):
        return DOUBTFUL
    return NEEDED
