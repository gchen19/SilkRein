"""#710 — application processors: recognised by name, not covered.

The pin-map tools cover MCU-class parts. A board built round a Linux-class
processor is refused like any other board without an MCU, but the refusal has
to say that the part was understood and is out of scope, not leave the reader
to guess a spelling. This module only names such a part; it never makes one
an MCU, and it holds no pin data.

As in :func:`pin_map.classify_mcu`, only the part number and the value are
evidence, never the description.
"""
from __future__ import annotations

import re

__all__ = ["processor_name"]

_START = r"(?<![A-Z0-9])"
_PROCESSORS: tuple[tuple[str, re.Pattern], ...] = (
    ("TI AM335x", re.compile(_START + r"(?:X?AM|OSD)335[0-9X]")),
    # Sony's image sensors are ``IMX`` and three digits (IMX708): a bare
    # ``IMX`` needs at most two.
    ("NXP i.MX 6/7/8/9", re.compile(
        _START + r"(?:MC?IMX[6-9]|I\.?MX[ _-]?[6-9]\d?(?!\d))")),
    ("Rockchip RK3xxx", re.compile(_START + r"RK3\d{3}")),
    ("Allwinner", re.compile(r"ALLWINNER|" + _START + r"F1C\d00S")),
    # A Pico is an RP2040 / RP2350 board, not a Linux one.
    ("Raspberry Pi board or Compute Module", re.compile(
        r"(?:RASPBERRY[ _-]?PI|" + _START + r"RPI(?![A-Z]))(?![ _-]?PICO)|" + _START
        + r"(?:COMPUTE[ _-]?MODULE|CM[45]\d{6}|BCM2(?:71[0-2]|83[5-7]))")),
)
# Names too short to be evidence alone (a mounting hole can be ``H3``): they
# must be the whole name, up to a package suffix, of a part with many pins.
_SHORT: tuple[tuple[str, re.Pattern], ...] = (
    ("Allwinner", re.compile(
        r"(?:A(?:10|13|20|33|64)|H(?:2\+|3|5|6|616|618)|R40|T113|V3S?)(?![A-Z0-9]).*")),
    ("Raspberry Pi board or Compute Module",
     re.compile(r"CM[1345]S?\+?L?(?![A-Z0-9]).*")),
)
_SHORT_PIN_FLOOR = 40


def processor_name(comp: dict, pins: list[dict]) -> str | None:
    """The application-processor line ``comp`` belongs to, or ``None``."""
    for field in ("part", "value"):
        text = (comp.get(field) or "").strip().upper()
        for name, rx in _PROCESSORS:
            if rx.search(text):
                return name
        if len(pins) < _SHORT_PIN_FLOOR:
            continue
        for name, rx in _SHORT:
            if rx.fullmatch(text):
                return name
    return None
