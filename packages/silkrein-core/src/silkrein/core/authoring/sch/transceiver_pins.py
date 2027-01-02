"""Is a part a bus transceiver, whose ``RXD`` sends and whose ``TXD`` listens (#1367)?

On a UART device, a USB bridge or a module ``RXD`` is an input: the MCU's TX goes there. A
CAN, LIN, RS-485 or infrared transceiver names the two pins from the MCU's side: ``RXD`` is
its output to the MCU, ``TXD`` its input from it. Both the check of the bus lines and the
reading of a UART's direction for the firmware ask here, so that they agree.

The names of the pins on the bus side make a part a candidate (``CANH``, ``LIN``, ``A`` and
``B``). The electrical types of ``RXD`` and ``TXD`` then settle it: ``RXD`` sends or ``TXD``
listens. An ``RXD`` typed as an input is a UART device that has a bus as well, unless ``TXD`` is
an input too; so is a ``TXD`` typed as an output where the bus is no more than an ``A`` and a
``B``, without a ``DE`` or ``RE``: an encoder's inputs are called that as well. With types that
say nothing (``passive``, ``bidirectional``, ``unspecified``) or that contradict each other the
part stays unsettled.

A modem chip or a cellular module whose ``RXD`` is an output has no bus side and is not
recognised here.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments

CAN_SIDE = re.compile(r"CAN\d*[_ -]?(?:H|L|HIGH|LOW|[+-])", re.IGNORECASE)
RS485_CONTROL = re.compile(r"DE\d*|[/~{]*RE[}]?\d*|DE/.*")
_LIN_SIDE = re.compile(r"LIN\d*|LIN[_ -]?BUS\d*|LBUS")
#: ``LIN`` beside one of these is a left audio input or the low side of a gate driver.
_LIN_MATE = re.compile(r"[RH]IN\d*")
_INFRARED_SIDE = re.compile(r"IRED.*")
#: ``RXD`` itself, with a UART's name before it at most.
_DATA = re.compile(r"(?:(?:U|(?:LP)?US?ART)\d*[_ -]?)?\d*(TX|RX)D?\d*(?:_\d+)?")
#: A name with one of these words is a pin beside the data: ``TX_EN``, ``RX_LED``.
_ASIDE = frozenset({"EN", "ENABLE", "DIS", "DISABLE", "LED", "ACT", "ACTIVE", "IND", "STAT",
                    "STATUS", "FAULT", "ERR", "BUSY", "SEL", "CLK", "INT"})
_SENDS = {"output", "tri_state", "open_collector", "open_emitter"}


class Transceiver(NamedTuple):
    """``settled`` is False where the pin types do not settle which way ``RXD`` and ``TXD`` run."""
    bus: str
    settled: bool


def _types(pins: list[tuple[str, str]]) -> dict[str, set[str]]:
    """The electrical types of the data pins. Those called ``RXD`` and ``TXD`` go first: a module
    may have a ``CAN_RXD`` beside its UART. Without them a longer name counts (``MCU_RXD``,
    ``RXD_A``, ``CAN_TXD``), which the reading of the far pin takes for ``RXD`` too."""
    found: dict[str, set[str]] = {"TX": set(), "RX": set()}
    segments = [(s, kind) for name, kind in pins for s in normalize_pin_segments(name)]
    for segment, kind in segments:
        if m := _DATA.fullmatch(segment):
            found[m.group(1)].add(kind)
    if found["TX"] or found["RX"]:
        return found
    for segment, kind in segments:
        words = re.split(r"[^A-Z0-9]+", segment)
        for m in map(_DATA.fullmatch, () if _ASIDE.intersection(words) else words):
            if m:
                found[m.group(1)].add(kind)
    return found


def _bus(names: list[str]) -> str | None:
    segments = {s for n in names for s in normalize_pin_segments(n)}
    if any(map(CAN_SIDE.fullmatch, segments)):
        return "CAN"
    if any(map(_LIN_SIDE.fullmatch, segments)) and not any(map(_LIN_MATE.fullmatch, segments)):
        return "LIN"
    if {"A", "B"} <= set(names):
        return "RS-485"
    return "infrared" if any(map(_INFRARED_SIDE.fullmatch, segments)) else None


def has_control(pins: Iterable[tuple[str, str]]) -> bool:
    """Is there a ``DE`` or ``RE``, which makes an ``A`` and a ``B`` an RS-485 bus?"""
    return any(RS485_CONTROL.fullmatch(s) for name, _kind in pins
               for s in normalize_pin_segments(name))


def read_transceiver(pins: Iterable[tuple[str, str]]) -> Transceiver | None:
    """The transceiver a part with these ``(name, electrical type)`` pins is, or ``None``."""
    pins = list(pins)
    types = _types(pins)
    sends, listens = bool(types["RX"] & _SENDS), "input" in types["RX"]
    told = "input" in types["TX"]
    if not (types["RX"] or types["TX"]) or (listens and not (sends or told)):
        return None
    bus = _bus([name for name, _kind in pins])
    if bus == "RS-485" and types["TX"] & _SENDS and not (sends or told or has_control(pins)):
        return None
    return bus and Transceiver(bus, settled=not listens and (sends or told))


__all__ = ["CAN_SIDE", "RS485_CONTROL", "Transceiver", "has_control", "read_transceiver"]
