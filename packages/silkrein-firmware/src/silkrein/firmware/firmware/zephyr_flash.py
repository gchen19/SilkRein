"""#465 — how big the boot flash of an RP2040 / ESP32 board is, and what else
its part says.

Zephyr's SoC ``.dtsi`` leaves ``&flash0`` without a size on these families,
because the flash is a separate chip or a module option. It is read from:

* the flash PART on the MCU's flash clock and chip-select nets
  (``W25Q16JVSS`` = 16 Mbit = 2 MB) — the RP2040 always has one;
* an ESP32 part number that states it: ``…-N16R8`` and ``…-H4`` on a module,
  ``FH4`` / ``FN8`` on a chip, and the few whose datasheet fixes it
  (ESP32-PICO-D4).

Anything else is a TODO; with ``placeholders`` a stand-in size is written and
says so.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import esp32_matrix

__all__ = ["boot_flash", "crystal", "partitions_file"]

#: The digits after the series name, and the Mbit they stand for: a small part
#: is named in tenths (``W25Q80`` and ``IS25LP080`` are 8 Mbit), a large one
#: is not (``W25Q16``, ``W25Q128``).
_MBIT = {"010": 1, "10": 1, "020": 2, "20": 2, "040": 4, "40": 4, "041": 4,
         "080": 8, "80": 8, "081": 8, "016": 16, "16": 16, "032": 32, "32": 32,
         "064": 64, "64": 64, "128": 128, "256": 256}
_DENSITY = re.compile(r"(?:W25[QX]|GD25[QBL]|AT25SF|AT25SL|IS25(?:LP|WP|LQ|WQ)|EN25QH?|"
                      r"XT25F|ZB25VQ|BY25Q|P25Q|MX25[LRUV])(" + "|".join(_MBIT) + ")")
_MODULE = re.compile(r"-[NH](\d+)(?:R\d+)?")
_IN_PACKAGE = re.compile(r"F[NH](\d+)")
_FIXED = {"ESP32-PICO-D4": 4, "ESP32-PICO-V3-02": 8, "ESP32-U4WDH": 4, "ESP32-D2WD": 2}
_PINS = {"rp2": (("QSPI_SCLK",), ("QSPI_SS", "QSPI_CSN", "QSPI_SS_N")),
         "esp32": (("CLK", "SPICLK"), ("CMD", "SPICS0"))}
#: Sizes Zephyr ships an Espressif partition table for; the RP2040 maps 16 MB.
_SIZES = {"rp2": (1, 2, 4, 8, 16), "esp32": (2, 4, 8, 16, 32)}
_STAND_IN = {"rp2": 2, "esp32": 4}


def _refs_on(mcu: dict, names: tuple[str, ...]) -> set[str]:
    out: set[str] = set()
    for row in mcu["pins"]:
        plain = re.sub(r"~\{([^}]*)\}", r"\1", row["name"] or "").upper()
        if set(plain.split("/")) & set(names):
            out |= {p.rpartition(".")[0] for p in row["peers"]}
    return out


def _external(mcu: dict, parts: dict) -> tuple[str, str] | None:
    """``(ref, part text)`` of the one part on both the flash clock and the
    flash chip select."""
    clock, select = _PINS[mcu["family"]]
    both = sorted(_refs_on(mcu, clock) & _refs_on(mcu, select))
    if len(both) != 1:
        return None
    part = parts.get(both[0], {})
    return both[0], f"{part.get('value') or ''} {part.get('lib_id') or ''}".strip()


def _mbyte(text: str) -> int | None:
    m = _DENSITY.search(text.upper())
    mbit = _MBIT[m.group(1)] if m else 0
    return mbit // 8 if mbit >= 8 else None


def _part_number(mcu: dict) -> tuple[int, str] | None:
    """An ESP32 part number that states its flash size."""
    if mcu["family"] != "esp32":
        return None
    for text in (mcu.get("value") or "", (mcu.get("lib_id") or "").rsplit(":", 1)[-1]):
        up = text.upper()
        for rx in (_MODULE, _IN_PACKAGE):
            m = rx.search(up)
            if m:
                return int(m.group(1)), f"part number {text}"
        if up in _FIXED:
            return _FIXED[up], f"{text} has {_FIXED[up]} MB in the package (its datasheet)"
    return None


def _second_stage(text: str) -> tuple[str, str]:
    """The RP2040's second-stage boot code: ``(Kconfig symbol, why)``."""
    up = text.upper()
    if re.search(r"W25Q|AT25SF081", up):
        return "RP2_FLASH_W25Q080", "the boot code Zephyr's rpi_pico uses for a W25Q part"
    for part in ("IS25LP080", "W25X10CL", "AT25SF128A"):
        if part in up:
            return f"RP2_FLASH_{part}", f"the boot code for {part}"
    return "RP2_FLASH_GENERIC_03H", (
        "plain 03h reads, which every SPI NOR flash answers; slower than the quad "
        "boot code, so pick a faster one if this flash has it")


def boot_flash(mcu: dict, parts: dict, placeholders: bool = False) -> dict:
    """``{mbyte, basis, todo, placeholder, second_stage}``. ``mbyte`` is
    ``None`` where nothing states it and no stand-in was asked for."""
    family = mcu["family"]
    stated = _part_number(mcu)
    ext = _external(mcu, parts)
    if stated is None and ext is not None and _mbyte(ext[1]):
        stated = _mbyte(ext[1]), f"{ext[0]} ({ext[1]}) is on the flash clock and chip select"
    out = {"mbyte": None, "basis": None, "todo": None, "placeholder": False,
           "second_stage": _second_stage(ext[1] if ext else "") if family == "rp2" else None}
    if stated is not None and stated[0] in _SIZES[family]:
        return {**out, "mbyte": stated[0], "basis": stated[1]}
    if stated is not None:
        todo = (f"{stated[1]} says {stated[0]} MB, and this skeleton writes "
                f"{', '.join(str(n) for n in _SIZES[family])} MB only")
    elif ext is not None:
        todo = f"the size of {ext[0]} ({ext[1] or 'no part number'}) is not read from its name"
    elif family == "rp2":
        todo = "no one part is on both the QSPI_SCLK and the QSPI_SS net"
    else:
        todo = (f"{mcu.get('value')} does not state it (a module says …-N4, a chip …FH4), and "
                f"no one part is on both the flash clock and chip-select nets")
    if placeholders:
        return {**out, "mbyte": _STAND_IN[family], "placeholder": True, "todo": todo,
                "basis": f"TODO placeholder: {_STAND_IN[family]} MB is a stand-in; {todo}"}
    return {**out, "todo": todo}


#: The crystal the SoC ``.dtsi`` assumes: its pins, MHz, the property, and what
#: another crystal means. ``xtal-freq`` is 40 MHz for all three ESP32 chips.
_XTAL = {
    "rp2": (("XIN",), 12, "&xosc",
            ("&xosc and the two PLLs are set up for 12 MHz in the SoC .dtsi: clock-frequency "
             "and the PLL dividers must change")),
    "esp32": (("XTAL_P", "XTAL_N"), 40, "xtal-freq",
              ("xtal-freq is 40 MHz in the SoC .dtsi: set xtal-freq of &cpu0 (and of &cpu1 "
               "where there is one), which the clock driver reads"))}


def crystal(mcu: dict, parts: dict) -> str | None:
    """What is on the crystal pins, against the frequency the SoC ``.dtsi``
    has — one sentence. ``None`` for an ESP32 module, whose crystal is inside:
    its symbol has no such pin."""
    pins, mhz, prop, change = _XTAL[mcu["family"]]
    if mcu["family"] == "esp32" and not any(r["name"] in pins for r in mcu["pins"]):
        return None
    for ref in sorted(_refs_on(mcu, pins)):
        part = parts.get(ref, {})
        text = f"{part.get('value') or ''} {part.get('lib_id') or ''}"
        if ref[:1] not in ("X", "Y") and "crystal" not in text.lower():
            continue
        m = re.search(r"(\d+(?:\.\d+)?)\s*M(?:HZ)?\b", text, re.IGNORECASE)
        if m is None:
            return (f"TODO: {prop} is {mhz} MHz in the SoC .dtsi; the frequency of {ref} "
                    f"({part.get('value')}) is not read from its value")
        if float(m.group(1)) == mhz:
            return f"{prop}: {ref} ({part.get('value')}) is the {mhz} MHz the SoC .dtsi has"
        return f"TODO: {ref} is {part.get('value')}, but {change}"
    return (f"TODO: no crystal was found on {' / '.join(pins)}; the SoC .dtsi runs the clocks "
            f"from {mhz} MHz ({prop})")


def partitions_file(mcu: dict, mbyte: int) -> str:
    """The Espressif partition file for this size; ESP32 boots from 0x1000,
    the ESP32-S3 and ESP32-C3 from 0x0."""
    chip = esp32_matrix.chip_of(mcu)[0].name
    return f"espressif/partitions_{'0x1000' if chip == 'esp32' else '0x0'}_default_{mbyte}M.dtsi"
