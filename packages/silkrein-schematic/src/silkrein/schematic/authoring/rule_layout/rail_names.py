"""The name a supply rail is drawn under when nobody named its net.

The name is read off the pins on the net, and it must not say more than they do. ``VIN-`` on an
ADC and ``+TRIGGER`` on a timer are inputs, whatever sign they carry; ``Vbus`` on a current
monitor reads the bus and is not fed by it. And a pin called ``5V`` says what the part would like,
not what is there: the voltage is believed where the pin gives it, or where no other pin says
anything else, and nowhere against the battery that feeds the net.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_power_net

from ..part_identity.rails import (
    VOLTS,
    is_below_ground,
    is_ground_name,
    is_negative_supply,
    only_about_a_rail,
    rail_volts,
)
from ..sch.power_symbols import STOCK_POWER_NAMES
from .values import REGULATORS

_SYMBOLS = {n.upper() for n in STOCK_POWER_NAMES}
ANY = "V+"  # a positive supply of which no pin says more
ANY_NEGATIVE = "V-"
_VOLTAGE = re.compile(rf"[+-]?{VOLTS}")
_SIGNED = re.compile(r"V(?:S|CC|DD|EE|SS|BAT)?[+-]|[+-](?:V(?:S|CC|DD|DC|BAT)|BATT?)")
#: What a sign may stand before on the sheet (``+5V_USB``, ``-VDC``, ``+BATT``). ``+IN`` and
#: ``-FAULT`` are signals.
_AFTER_SIGN = re.compile(
    rf"[+-](?:\w*{VOLTS}|\d+(?:\.\d+)?(?!\w)|V|(?:BATT?|PWR|POWER|HV|SYS)\d*(?![A-Z0-9]))")
_VOLTAGES = re.compile(rf"(?:_{VOLTS}|_\d+P\d+)+")  # behind a name: VCC_5V, VIN_5V_3P3
_OUT = re.compile(r"V?_?OUT\d*|VO\d*")
_READ = re.compile(r"[AP]?V(?:BUS|BAT|IN|S|SYS|M|MON)\d*")  # may be a signal
_NEGATIVE = re.compile(  # these regulate below ground
    r"\b(?:(?:LM|MC|UA|KA|L)79[LM]?\d\d|LM[13]37|LM2990|ADP7182|TPS(?:7A3[03]|723)"
    r"|LT(?:1175|1964|3015|309[0-4]))")
_VALUE = re.compile(r"-(\d\.\d+)")  # AMS1117-3.3


def plain(text):
    """A pin name or a reference as a net can have it; of ``VIN/VCC`` the first."""
    return re.sub(r"[^A-Za-z0-9_.+-]", "", re.split(r"[/(]", text)[0] or text)


def is_supply_name(net):
    """Does the name alone say that the net is a supply, above ground (``+5V``, ``3V3``, ``VIN``)
    or under it (``-12V``, ``5V_NEG``)? The name of a pin that wants a capacitor (``BIAS``,
    ``AREF``, ``VCAP``) says nothing of a supply, and neither does a sign alone (``+IN``)."""
    up = (net or "").strip().upper()
    if not up or is_ground_name(up) or only_about_a_rail(up):
        return False
    if up[0] in "+-":
        return bool(_AFTER_SIGN.match(up))
    stem = _VOLTAGES.sub("", up)
    return is_power_net(stem) or bool(_VOLTAGE.fullmatch(up) or _SIGNED.fullmatch(up)) \
        or is_negative_supply(up)


def is_known_supply(net):
    """Has KiCad a supply symbol of this name? A reader looks for that symbol (O18)."""
    up = (net or "").strip().upper()
    return up in ("VSS", "VSSA") or (up in _SYMBOLS and not is_ground_name(up))


def is_rail_word(name):
    """Would a reader take this pin name for a supply? A sign alone is no evidence."""
    up = name.upper()
    if is_ground_name(up):
        return False
    if _VOLTAGE.fullmatch(up) or _SIGNED.fullmatch(up):
        return True
    if re.search(r"^[+-]|[+-]$", up) or _OUT.fullmatch(up) or not re.search(r"\w", up):
        return False
    return is_supply_name(name) or is_below_ground(name)


def only_a_signal(pin):
    """Is this a pin that measures a supply, or the ``VS`` of a video chip, by the type its symbol
    gives it?"""
    return pin.type in ("input", "output") and bool(_READ.fullmatch(plain(pin.name).upper()))


def volts_of(part):
    """The voltage that the value of a battery or a regulator states, or ``None``."""
    said = _VALUE.search(part.value or "")
    return float(said[1]) if said else rail_volts(part.value or "")


@dataclass(frozen=True)
class Said:
    """What one pin says of its net: a name, whose it is, and whether the pin gives the supply."""

    name: str
    ref: str
    gives: bool = False

    @property
    def volts(self):
        """The voltage the name states, or ``None``."""
        return rail_volts(self.name) if _VOLTAGE.fullmatch(self.name.upper()) else None

    @property
    def neutral(self):
        """The name without a number that only counts the pins (``VCC1``)."""
        return self.name if self.volts is not None else self.name.rstrip("0123456789")


def said_by(part, pin, role, crowd):
    """What a pin says of the supply on its net, or ``None``. ``crowd``: more than two pins are on
    the net and no inductor behind a switch, so that it is worth a rail that the pin of a
    regulator gives its name."""
    name = plain(pin.name)
    if role in ("supply", "negative_supply"):
        return Said(name, part.ref) if is_rail_word(name) and not is_ground_name(name) else None
    if role in ("output", "input") and part.kind in REGULATORS:
        return _of_regulator(part, name, role, crowd)
    if role in ("output", "bidirectional") and _VOLTAGE.fullmatch(name.upper()):
        return Said(name, part.ref, True)  # the 3V3 pin of a module
    return None


def _of_regulator(part, name, role, crowd):
    """What the input or the output pin of a regulator says: its own name, and ``VIN`` or ``VOUT``
    for a ``VI`` or an ``OUT``. The two of a 7905 are under ground."""
    own, gives = ("VOUT", True) if role == "output" else ("VIN", False)
    end = name.upper() in ("VI", "IN") if role == "input" else _OUT.fullmatch(name.upper())
    if _NEGATIVE.search(f"{part.symbol} {part.value}".upper()):
        return Said(f"-{own}", part.ref, gives) if crowd else None
    if name.endswith("-"):
        return None
    if name.upper().startswith(own) or is_rail_word(name):
        return Said(name if len(name) < 3 else name.rstrip("+"), part.ref, gives)
    return Said(own, part.ref, gives) \
        if end and crowd and (role == "input" or part.kind != "voltage_reference") else None


def supply_name(said, feeders):
    """``(name, ref)`` for a rail with a positive supply on it. ``said``: a :class:`Said` for each
    pin that has one, ``feeders``: what the batteries and regulators that feed the net state."""
    voltage = [s for s in said if s.volts is not None]
    other = [s for s in said if s.volts is None]
    firm = [s for s in other if s.gives or s.neutral.upper() != "VIN"]  # what goes in, not what
    one = len({s.volts for s in voltage}) == 1
    if one and (not firm or any(s.gives for s in voltage)):
        want = voltage[0].volts
        if all(v is not None and abs(v - want) <= 0.05 * abs(want) for v in feeders):
            other = voltage
    if not other:
        return ANY, min((s.ref for s in said), default="")
    count = Counter(s.neutral.upper() for s in other)
    best = min(other, key=lambda s: (-count[s.neutral.upper()], s.neutral, s.name, s.ref))
    alike = {s.name.upper() for s in other if s.neutral.upper() == best.neutral.upper()}
    return best.neutral if len(alike) > 1 else best.name, best.ref


def negative_name(said):
    """``(name, ref)`` for a rail under ground. ``VSS`` would be read as the ground."""
    low = [s for s in said if is_below_ground(s.name) and not is_ground_name(s.name)]
    best = min(low, key=lambda s: (s.name, s.ref), default=None)
    if best:
        return best.name, best.ref
    return ANY_NEGATIVE, min((s.ref for s in said), default="")
