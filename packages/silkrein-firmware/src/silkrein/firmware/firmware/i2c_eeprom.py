"""#709 — I2C address straps and Linux ``compatible`` of 24-series EEPROMs.

One rule for the whole series is wrong twice over: which address pins a part
listens to depends on maker and density, and so does the width of the word
address the driver has to send. Each part here is decoded from its number
into the straps it uses and the at24 model of its density; a number that
does not decode has no entry, so no node is written for it.

* **compatible** — the ``atmel,24cNN`` names of the at24 driver's match table
  (``drivers/misc/eeprom/at24.c``, read in Linux 6.8). ``24c32`` and up take a
  two-byte word address, smaller ones one byte. ``24c1025`` is its own model:
  its second half answers four addresses up, not one.
* **straps** — recalled from the makers' datasheets; checked against KiCad's
  own symbols only where those draw the unused pins as NC (AT24CS01 to 64,
  24AA02E48, CAT24M01) or name them (M24C02). An address bit that the part uses to
  select a block is not a strap, and a pin that is not connected inside is
  not one either, whatever net it is drawn on. Microchip's ``24LC01B`` to
  ``24LC16B`` and ``24AA02E48`` listen to none of the three.
"""
from __future__ import annotations

import re

__all__ = ["eeprom_entry"]

_PART = re.compile(r"(?<![A-Z0-9])(CAT24C|CAT24M|AT24CM|AT24C|M24C|M24M|M24|24LC|24AA)"
                   r"(\d+)([A-Z0-9/-]*)")

#: Density code → at24 model.
_MODEL = {c: c for c in ("01", "02", "04", "08", "16", "32", "64", "128", "256", "512",
                         "1024", "1025")}
_MODEL_M = {"01": "1024", "02": "2048"}                   # AT24CM01, M24M02: megabits
_MODEL_MICROCHIP = {"014": "01", "024": "02", "025": "02", "1026": "1024"}
#: Bus addresses a part takes, by model (at24: length / 256 or / 65536).
_SPAN = {"04": 2, "08": 4, "1024": 2, "2048": 4}

#: Address pins in use, by model, for the makers that keep them all.
_ALL = (0, 1, 2)
_PINS = {"04": (1, 2), "08": (2,), "16": (), "1024": (1, 2), "2048": (2,)}
#: Microchip 24LC / 24AA: none up to 16 Kbit, except the 014 / 024 / 025.
_UNSTRAPPED = {"01", "02", "04", "08", "16"}
#: Revision letters of an AT24C128 … 1024 taken to bond A2 out.
_LATER_ATMEL = ("C", "D", "E")


def _strap(n: int, vdd=None) -> tuple[str, dict]:
    return f"A{n}|E{n}", {"gnd": 0, "vdd": 1 << n if vdd is None else vdd}


def _straps(maker: str, code: str, model: str, rest: str) -> list[tuple[str, dict]]:
    """A ``vdd`` of two values is a strap whose effect the part number does
    not settle: the pin is in use on some versions only."""
    if maker in ("24LC", "24AA"):
        if code in _UNSTRAPPED:
            return []
        if model == "1025":                 # A2 is no address bit; it has to be high
            return [_strap(0), _strap(1), ("A2", {"vdd": 0})]
        if model in ("128", "256") and "/MS" in rest:
            return [_strap(0, (0, 1)), _strap(1, (0, 2)), _strap(2)]   # MSOP: NC
    pins = _PINS.get(model, _ALL)
    if maker == "AT24C" and model in ("128", "256", "512", "1024") \
            and rest[:1] not in _LATER_ATMEL:             # first versions: A2 is NC
        return [_strap(n, (0, 4) if n == 2 else None) for n in pins]
    return [_strap(n) for n in pins]


def eeprom_entry(value: str) -> dict | None:
    """``{part, base, compatible, straps, note}`` for a 24-series EEPROM named
    in ``value`` (upper case), ``None`` for any other text."""
    m = _PART.search(value)
    if m is None:
        return None
    maker, code, rest = m.groups()
    if maker in ("AT24CM", "M24M", "CAT24M"):
        model = _MODEL_M.get(code)
    elif maker == "M24":                    # M24128, M24256, M24512
        model = code if code in ("128", "256", "512") else None
    elif maker in ("24LC", "24AA"):
        model = _MODEL_MICROCHIP.get(code) or (_MODEL.get(code) if code != "1024" else None)
    else:
        model = _MODEL.get(code) if code != "1025" else None
    if model is None:
        return None
    straps = _straps(maker, code, model, rest)
    note = ""
    if not straps:
        note = "it has no address strap: A0-A2 change nothing and it answers at 0x50-0x57"
    elif model == "1025":
        note = "its second half answers at this address + 4"
    elif model in _SPAN:
        note = f"it takes {_SPAN[model]} addresses from there up"
    return {"part": f"{maker}{code}", "base": 0x50, "compatible": f"atmel,24c{model}",
            "straps": straps, "note": note}
