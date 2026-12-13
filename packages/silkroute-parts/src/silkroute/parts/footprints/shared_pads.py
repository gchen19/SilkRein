"""Which differently-numbered pads may sit on the same copper (SR-3051).

A USB-C receptacle's GND and VBUS lands each solder two contacts, so its
footprint draws two pads, A1 and B12 say, at one place. Nothing else a footprint
draws at one place under two numbers is meant to be: it is a short. Both pad
checks (:func:`.validate.find_pad_overlaps`, :mod:`.drc_runner`) used to excuse
ANY coincident pair, which hid a receptacle whose CC lands sat on SBU and whose
D+ lands sat on D-.
"""
from __future__ import annotations

import re

from silkroute.parts.footprints.parse import Footprint, Pad

#: USB Type-C contact positions that carry a shared power net.
USB_C_POWER = {
    **dict.fromkeys(("A1", "A12", "B1", "B12"), "GND"),
    **dict.fromkeys(("A4", "A9", "B4", "B9"), "VBUS"),
}
_USB_C_CONTACT = re.compile(r"[AB](?:[1-9]|1[0-2])")


def is_usb_c(footprint: Footprint) -> bool:
    """True when the pad numbers read as a USB Type-C contact map: all eight
    power positions are there, and every grid-like number (letter + digits) is
    one of A1-A12 / B1-B12. A BGA has rows beyond B."""
    numbers = {p.number for p in footprint.pads if p.number}
    grid = {n for n in numbers if re.fullmatch(r"[A-Z]\d+", n)}
    shell = {n for n in grid if n.startswith("S")}      # S1 .. Sn shell tabs
    return set(USB_C_POWER) <= numbers and all(
        _USB_C_CONTACT.fullmatch(n) for n in grid - shell)


def pad_signals(footprint: Footprint) -> dict[str, str]:
    """``{pad number: signal}`` for the pads known to share a net by standard;
    empty for anything that is not a USB-C receptacle."""
    return dict(USB_C_POWER) if is_usb_c(footprint) else {}


def _copper(pad: Pad) -> set[str]:
    """The outer copper the pad is on (a drilled pad is on both)."""
    if pad.pad_type == "thru_hole" or "*.Cu" in pad.layers or "F&B.Cu" in pad.layers:
        return {"F.Cu", "B.Cu"}
    return {name for name in pad.layers if name.endswith(".Cu")}


def may_coincide(signals: dict[str, str], a: Pad, b: Pad) -> bool:
    """May pads ``a`` and ``b`` sit at one place without a short? Same number,
    same standard signal, or no copper layer in common (a card edge draws its
    front and back contacts at one place)."""
    return (a.number == b.number
            or (a.number in signals and signals[a.number] == signals.get(b.number))
            or not _copper(a) & _copper(b))
