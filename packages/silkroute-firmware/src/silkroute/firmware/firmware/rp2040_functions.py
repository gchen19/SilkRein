"""SR-2667 — RP2040's GPIO function-select table, built in.

RP2040 has one die and one package (QFN-56), and its pin mux is a fixed
table: each of GPIO0..29 has nine selectable functions F1..F9 (datasheet
§2.19.2 "Function Select"; the same table, as register values, is the
``IO_BANK0_GPIOn_CTRL_FUNCSEL_VALUE_*`` list of the pico-sdk's generated
``hardware/regs/io_bank0.h``). The table is periodic, which is why it is
written here as its column rules rather than 270 literals:

=====  ==================================================================
F1     SPI: ``SPIk_RX``, ``SPIk_CSn``, ``SPIk_SCK``, ``SPIk_TX`` by ``g % 4``;
       k = 0 for GPIO0-7 and 16-23, 1 for 8-15 and 24-29
F2     UART: ``UARTk_TX``, ``_RX``, ``_CTS``, ``_RTS`` by ``g % 4``; k
       alternates every four GPIOs starting 0,1,1,0 (GPIO0-3 UART0, 4-11
       UART1, 12-19 UART0, 20-27 UART1, 28-29 UART0)
F3     I2C: ``I2Ck_SDA`` / ``_SCL`` by ``g % 2``; k = ``(g // 2) % 2``
F4     PWM: slice ``(g // 2) % 8``, channel A (even GPIO) / B (odd)
F5-F7  ``SIO``, ``PIO0``, ``PIO1`` on every GPIO
F8     clocks, GPIO20-25 only: GPIN0, GPOUT0, GPIN1, GPOUT1, GPOUT2, GPOUT3
F9     USB: ``USB_OVCUR_DET`` / ``USB_VBUS_DET`` / ``USB_VBUS_EN`` by ``g % 3``
=====  ==================================================================

plus the ADC inputs ADC0..3 on GPIO26..29 (§1.4.3, not a function select).
Left out on purpose: F0 (JTAG on GPIO0-3) and F8's USB external-PHY muxing
on GPIO6-16 — the SDK header has them, the datasheet's table does not
document them as user functions. The spelling is the datasheet's with ``_``
for the space (``SPI0 RX`` → ``SPI0_RX``), which is also what the SR-2617
extraction of that table wrote.

``SPIk_RX`` / ``SPIk_TX`` are the PL022's receive and transmit data pins.
:func:`kicad_mcp.firmware.pinmux._parse_function` reads them as MISO / MOSI,
which is right when the RP2040 is the SPI controller and the other way round
when it is the peripheral; ``check_pinmux`` says so on every SPI data row it
decides from such a name.

Licence. The datasheet is CC BY-ND 4.0; ND restricts adapting its EXPRESSION,
and what is here is not its text or layout but the facts the table states
(which signal each function-select value routes to each GPIO), re-expressed
as rules in this file. The machine-readable vendor source those facts are
checked against in the tests is the pico-sdk header (Raspberry Pi Ltd,
BSD-3-Clause), whose FUNCSEL lines are committed with their notice under
``tests/datasets/rp2040_funcsel_2667/``. So the table's provenance does not
rest on the CC BY-ND document at all.
"""
from __future__ import annotations

import re

from silkroute.parts.firmware.pin_functions import PinFunctionTable

__all__ = ["RP2040_GPIO_PIN", "builtin_table", "rp2040_entries", "rp2040_table"]

#: QFN-56 pin number of each GPIO (datasheet §1.4.3, "Pin Locations").
RP2040_GPIO_PIN = {g: str(n) for g, n in zip(
    range(30), [*range(2, 10), *range(11, 19), *range(27, 33), *range(34, 42)],
    strict=True)}

_SPI = ("RX", "CSn", "SCK", "TX")
_UART = ("TX", "RX", "CTS", "RTS")
_USB = ("USB_OVCUR_DET", "USB_VBUS_DET", "USB_VBUS_EN")
_CLOCK = {20: "CLOCK_GPIN0", 21: "CLOCK_GPOUT0", 22: "CLOCK_GPIN1",
          23: "CLOCK_GPOUT1", 24: "CLOCK_GPOUT2", 25: "CLOCK_GPOUT3"}


def _functions(g: int) -> list[str]:
    fns = [f"SPI{(g // 8) % 2}_{_SPI[g % 4]}",
           f"UART{((g // 4 + 1) // 2) % 2}_{_UART[g % 4]}",
           f"I2C{(g // 2) % 2}_{('SDA', 'SCL')[g % 2]}",
           f"PWM{(g // 2) % 8}_{'AB'[g % 2]}",
           "SIO", "PIO0", "PIO1"]
    if g in _CLOCK:
        fns.append(_CLOCK[g])
    fns.append(_USB[g % 3])
    if g >= 26:
        fns.append(f"ADC{g - 26}")
    return fns


def rp2040_entries() -> list[dict]:
    """``{number, name, functions}`` for GPIO0..29, in GPIO order."""
    return [{"number": RP2040_GPIO_PIN[g], "name": f"GPIO{g}", "functions": _functions(g)}
            for g in range(30)]


def rp2040_table() -> PinFunctionTable:
    return PinFunctionTable(
        kind="builtin_rp2040_function_select", origin="vendor-derived",
        detail=("RP2040 GPIO function-select table F1-F9 (datasheet §2.19.2; "
                "pico-sdk io_bank0.h FUNCSEL values), built into kicad_mcp; "
                "pins matched by GPIO name"),
        entries=rp2040_entries(), part="RP2040",
        notes=[("RP2040 names its SPI data pins SPIn RX / TX: read as MISO / MOSI, "
                "which holds when the RP2040 is the SPI controller (as a "
                "peripheral, RX is MOSI and TX is MISO)"),
               ("SPIn CSn is hardware chip select; check_pinmux reads a "
                "chip-select net as a GPIO (cs-gpios), valid on any GPIO")])


# RP2040 by name, not RP2350 (whose table has F0-F11 and differs).
_RP2040 = re.compile(r"RP2040")


def builtin_table(mcu: dict) -> PinFunctionTable | None:
    """The built-in table for ``mcu`` (a :func:`pin_map.build_pin_map` MCU
    entry), or ``None`` when there is none for that part."""
    text = f"{mcu.get('value') or ''} {mcu.get('lib_id') or ''}".upper()
    if mcu.get("family") == "rp2" and _RP2040.search(text):
        return rp2040_table()
    return None
