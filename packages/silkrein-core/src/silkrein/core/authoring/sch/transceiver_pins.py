"""Is a part a bus transceiver, whose ``RXD`` sends and whose ``TXD`` listens (#1367)?

On a UART device, a USB bridge or a module ``RXD`` is an input: the MCU's TX goes there. A
CAN, LIN, RS-485 or infrared transceiver names the two pins from the MCU's side: ``RXD`` is
its output to the MCU, ``TXD`` its input from it. Both the check of the bus lines and the
reading of a UART's direction for the firmware ask here, so that they agree.

The names of the pins on the bus side make a part a candidate (``CANH``, ``LIN``, ``A`` and
``B``). The electrical types of ``RXD`` and ``TXD`` then settle it: ``RXD`` sends or ``TXD``
listens. An ``RXD`` typed as an input is a UART device that has a bus as well, unless ``TXD`` is
an input too. With types that say nothing (``passive``, ``bidirectional``, ``unspecified``) or
that contradict each other the part stays unsettled.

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
_UART = re.compile(r"(?:U|(?:LP)?US?ART)?\d*(TX|RX)D?\d*")
_SENDS = {"output", "tri_state", "open_collector", "open_emitter"}


class Transceiver(NamedTuple):
    """``settled`` is False where the pin types do not settle which way ``RXD`` and ``TXD`` run."""
    bus: str
    settled: bool


def _types(pins: list[tuple[str, str]]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {"TX": set(), "RX": set()}
    for name, kind in pins:
        for segment in normalize_pin_segments(name):
            for word in re.split(r"[^A-Z0-9]+", segment):
                if m := _UART.fullmatch(word):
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


def read_transceiver(pins: Iterable[tuple[str, str]]) -> Transceiver | None:
    """The transceiver a part with these ``(name, electrical type)`` pins is, or ``None``."""
    pins = list(pins)
    types = _types(pins)
    sends, listens = bool(types["RX"] & _SENDS), "input" in types["RX"]
    told = "input" in types["TX"]
    if not (types["RX"] or types["TX"]) or (listens and not (sends or told)):
        return None
    bus = _bus([name for name, _kind in pins])
    return bus and Transceiver(bus, settled=not listens and (sends or told))


__all__ = ["CAN_SIDE", "RS485_CONTROL", "Transceiver", "read_transceiver"]
