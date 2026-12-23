"""#465 — what each pin of an ESP32, ESP32-S3 or ESP32-C3 can carry.

These chips route almost every digital signal to almost every pin through a
GPIO matrix, so there is no table of "this pin is UART0 TX" to transcribe.
What a pin's function follows from is therefore two things:

* the NET NAME — kind, signal and (when it numbers one) instance;
* the LIMITS of the matrix, which is what this module holds:

  - pads that do not exist or only read (ESP32 GPIO34-39 have no output
    driver);
  - pads the SPI flash runs on, which are left out of the table altogether:
    no other function is ever offered on them;
  - how many UART / I2C / SPI / LEDC units the chip has;
  - the ADC inputs, the one thing here that IS fixed per pin.

:func:`builtin_table` writes that out as an ordinary
:class:`pin_functions.PinFunctionTable`: every signal of every unit on every
pad that can carry it. So ``check_pinmux`` grades an ESP32 with the same code
as an RP2040: ``UART0_TX`` on GPIO34 is a violation, ``SENSOR_SDA`` on a
chip with two I2C units stays open, on the ESP32-C3 (one unit) it is
``I2C0_SDA``.

Pins the chip samples at reset, or gives to USB, still carry everything;
:func:`advisories` says so per connected pin and nothing is refused.

Sources (facts re-expressed here, nothing copied):

* pad lists, input-only, strapping, flash and USB pins: ESP-IDF v5.3
  ``docs/en/api-reference/peripherals/gpio/<chip>.inc`` (Apache-2.0), and what
  each strapping pin selects: the chips' datasheets, "Strapping Pins";
* pad names (``MTDI`` = GPIO12 …): ``io_mux_reg.h``, ADC channels:
  ``adc_channel.h``, both in hal_espressif at
  52bbe38ab5b999147169d83eb50a6a0a6d02b84e (Apache-2.0);
* which signals Zephyr can put where: its ``<chip>-pinctrl.h`` headers,
  compared pin by pin with this table in
  ``tests/test_zephyr_rp2_esp32_465.py``.

Other ESP32 chips (S2, C2, C5, C6, C61, H2, P4 …) have other pads, other
units and other strapping pins; :func:`chip_of` names them and gives no
table.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from silkrein.parts.firmware.pin_functions import PinFunctionTable, pad_keys

__all__ = ["CHIPS", "Chip", "advisories", "builtin_table", "chip_of", "gpio_number",
           "pin_functions"]


@dataclass(frozen=True)
class Chip:
    """One chip's pads and units. ``shared``: pads that some parts of this
    chip use for memory, and what for; ``straps``: what each strapping pin
    selects."""
    name: str
    pads: frozenset[int]
    flash: frozenset[int]
    shared: dict[int, str]
    straps: dict[int, str]
    adc: dict[int, str]
    named: dict[str, int]
    uarts: int
    i2cs: int
    spis: tuple[int, ...]
    ledc_channels: int
    input_only: frozenset[int] = frozenset()
    usb: dict[int, str] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return {"esp32": "ESP32", "esp32s3": "ESP32-S3", "esp32c3": "ESP32-C3"}[self.name]


def _adc(unit1: list[int], unit2: list[int]) -> dict[int, str]:
    return {g: f"ADC{u}_CH{c}" for u, pins in ((1, unit1), (2, unit2))
            for c, g in enumerate(pins)}


CHIPS = {
    "esp32": Chip(
        name="esp32",
        pads=frozenset({*range(24), 25, 26, 27, *range(32, 40)}),
        input_only=frozenset(range(34, 40)),
        flash=frozenset(range(6, 12)), shared=dict.fromkeys(
            (16, 17), "the PSRAM or the in-package flash (WROVER, PICO-D4, …-R2)"),
        straps={0: "boot mode (low = download)", 2: "boot mode (with GPIO0)",
                5: "SDIO timing", 12: "flash voltage (high at reset = 1.8 V)",
                15: "boot log on U0TXD and SDIO timing"},
        adc=_adc([36, 37, 38, 39, 32, 33, 34, 35], [4, 0, 2, 15, 13, 12, 14, 27, 25, 26]),
        named={"SENSOR_VP": 36, "SENSOR_CAPP": 37, "SENSOR_CAPN": 38, "SENSOR_VN": 39,
               "MTDI": 12, "MTCK": 13, "MTMS": 14, "MTDO": 15, "U0TXD": 1, "U0RXD": 3,
               "TXD0": 1, "RXD0": 3, "CLK": 6, "SD0": 7, "SD1": 8, "SD2": 9, "SD3": 10,
               "CMD": 11},
        uarts=3, i2cs=2, spis=(2, 3), ledc_channels=16),
    "esp32s3": Chip(
        name="esp32s3",
        pads=frozenset({*range(22), *range(26, 49)}),
        flash=frozenset(range(27, 33)), shared={26: "the PSRAM (…R2, …R8)", **dict.fromkeys(
            range(33, 38), "octal flash or octal PSRAM (…-R8, …-R16, WROOM-2)")},
        straps={0: "boot mode (low = download)", 3: "JTAG source",
                45: "flash voltage (VDD_SPI)", 46: "boot mode and ROM log"},
        adc=_adc(list(range(1, 11)), list(range(11, 21))),
        named={"XTAL_32K_P": 15, "XTAL_32K_N": 16, "SPICS1": 26, "SPIHD": 27, "SPIWP": 28,
               "SPICS0": 29, "SPICLK": 30, "SPIQ": 31, "SPID": 32, "MTCK": 39, "MTDO": 40,
               "MTDI": 41, "MTMS": 42, "U0TXD": 43, "U0RXD": 44, "TXD0": 43, "RXD0": 44,
               "SPICLK_P": 47, "SPICLK_N": 48, "USB_D-": 19, "USB_D+": 20},
        usb={19: "D-", 20: "D+"},
        uarts=3, i2cs=2, spis=(2, 3), ledc_channels=8),
    "esp32c3": Chip(
        name="esp32c3",
        pads=frozenset(range(22)),
        flash=frozenset(range(12, 18)), shared={
            11: "the flash supply, VDD_SPI, unless an eFuse frees it"},
        straps={2: "boot mode (with GPIO8, GPIO9)", 8: "boot mode and ROM log",
                9: "boot mode (low = download)"},
        adc=_adc(list(range(5)), [5]),
        named={"XTAL_32K_P": 0, "XTAL_32K_N": 1, "MTMS": 4, "MTDI": 5, "MTCK": 6, "MTDO": 7,
               "VDD_SPI": 11, "SPIHD": 12, "SPIWP": 13, "SPICS0": 14, "SPICLK": 15,
               "SPID": 16, "SPIQ": 17, "U0RXD": 20, "U0TXD": 21, "RXD": 20, "TXD": 21},
        usb={18: "D-", 19: "D+"},
        uarts=2, i2cs=1, spis=(2,), ledc_channels=6),
}

# the token after ``ESP32``: S3, C3, C61, H2, P4 — or D0 (WD), U4 (WDH), D2, S0
# (WD), which are the original ESP32's own package codes
_VARIANT = re.compile(r"ESP32[-_ ]?([A-Z]\d+)")
_ORIGINAL = frozenset({"D0", "D2", "S0", "U4"})
_NUMBER = re.compile(r"(?:GPIO|GP|IO)(\d+)")


def chip_of(mcu: dict) -> tuple[Chip | None, str]:
    """``(chip, name)`` of an ``esp32`` MCU entry, or ``(None, name)`` for a
    chip this module holds no limits of. The part value and the symbol name
    must not name two different chips."""
    texts = [str(mcu.get("value") or "").upper(), str(mcu.get("lib_id") or "").upper()]
    named = {m.group(1) for t in texts for m in _VARIANT.finditer(t)} - _ORIGINAL
    if len(named) > 1:
        return None, " / ".join(f"ESP32-{n}" for n in sorted(named))
    if named:
        variant = named.pop()
        return CHIPS.get(f"esp32{variant.lower()}"), f"ESP32-{variant}"
    if any("ESP32" in t for t in texts):
        return CHIPS["esp32"], "ESP32"
    return None, next((t for t in texts if t), "?")


def gpio_number(chip: Chip, pin_name: str) -> int | None:
    """The GPIO a symbol pin name means: ``IO4`` / ``GPIO4`` / ``TXD0/IO1``
    by number, ``MTDI`` / ``SENSOR_VP`` by the chip's own pad names.
    ``None`` for a supply, ``EN``, ``XTAL_P``, or a number the chip lacks."""
    for key in sorted(pad_keys(pin_name)):
        m = _NUMBER.fullmatch(key)
        if m:
            n = int(m.group(1))
            return n if n in chip.pads else None
    # ``USB_D-/IO19`` was read above; what is left is a bare pad name
    for part in (pin_name or "").upper().split("/"):
        if part.strip() in chip.named:
            return chip.named[part.strip()]
    return None


def pin_functions(chip: Chip, gpio: int) -> list[str]:
    """Every signal the matrix can put on ``gpio``, plus its ADC input. A
    flash pad or one the chip lacks has none."""
    if gpio not in chip.pads or gpio in chip.flash:
        return []
    drives = gpio not in chip.input_only
    out = []
    for n in range(chip.uarts):
        out += [f"UART{n}_RX", f"UART{n}_CTS"]
        out += [f"UART{n}_TX", f"UART{n}_RTS"] if drives else []
    for n in chip.spis:
        out.append(f"SPI{n}_MISO")
        out += [f"SPI{n}_SCLK", f"SPI{n}_MOSI", f"SPI{n}_CS"] if drives else []
    out.append("TWAI_RX")
    if drives:
        out += [f"I2C{n}_{s}" for n in range(chip.i2cs) for s in ("SDA", "SCL")]
        out.append("TWAI_TX")
        out += [f"LEDC_CH{n}" for n in range(chip.ledc_channels)]
    if gpio in chip.adc:
        out.append(chip.adc[gpio])
    return out


def builtin_table(mcu: dict) -> PinFunctionTable | None:
    """The matrix of ``mcu``'s chip, for the pins its symbol has, or ``None``
    for a chip without committed limits."""
    if mcu.get("family") != "esp32":
        return None
    chip, _name = chip_of(mcu)
    if chip is None:
        return None
    entries = []
    for row in mcu["pins"]:
        g = gpio_number(chip, row["name"])
        if g is not None and g not in chip.flash:
            entries.append({"number": row["pin"], "name": row["name"],
                            "functions": pin_functions(chip, g)})
    notes = [("the GPIO matrix routes a digital signal to any pin that can drive "
              "it, so a pin alone never picks the unit: UART1 or UART2 is the "
              "net name's or the firmware's choice"),
             (f"{_span(chip.flash)} usually carry the SPI flash and are left out of the "
              "table")]
    if chip.input_only:
        notes.append(f"{_span(chip.input_only)} are inputs only")
    return PinFunctionTable(
        kind="builtin_esp32_gpio_matrix", origin="vendor-derived",
        detail=(f"{chip.title} GPIO matrix limits (ESP-IDF GPIO reference, "
                f"hal_espressif io_mux_reg.h and adc_channel.h), built into "
                f"SilkRein; pins matched by GPIO number or pad name"),
        entries=entries, part=chip.title, by_number=True, notes=notes)


def _span(pins: frozenset[int]) -> str:
    """``{6,7,8,16}`` → ``'GPIO6-8, 16'``."""
    runs: list[list[int]] = []
    for p in sorted(pins):
        if runs and runs[-1][1] == p - 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return "GPIO" + ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def limit_notes(chip: Chip, gpio: int) -> list[tuple[str, str]]:
    """``[(kind, sentence)]`` for one pad: what else the chip does with it."""
    out = []
    if gpio in chip.flash:
        out.append(("flash_pin", (
            f"GPIO{gpio} is one of the pins the SPI flash usually runs on "
            f"({_span(chip.flash)}); right for the flash itself, and for "
            f"nothing else while code runs from it")))
    if gpio in chip.shared:
        out.append(("memory_pin", (
            f"GPIO{gpio} is used on some {chip.title} parts by {chip.shared[gpio]}; check "
            f"this part number's datasheet")))
    if gpio in chip.straps:
        out.append(("strapping_pin", (
            f"GPIO{gpio} is sampled at reset: {chip.straps[gpio]}; whatever is on the "
            f"net must leave it at the level the board boots with")))
    if gpio in chip.usb:
        out.append(("usb_pin", (
            f"GPIO{gpio} is the USB {chip.usb[gpio]} pin and starts as USB after "
            f"reset; any other use gives up USB flashing and debugging")))
    return out


def advisories(mcu: dict) -> list[dict]:
    """:func:`limit_notes` of every connected signal pin, as ``check_pinmux``
    advisories — a USB pin on a net that says USB is not one."""
    chip, _name = chip_of(mcu)
    if chip is None:
        return []
    out = []
    for row in mcu["pins"]:
        if row["kind"] != "signal" or row["status"] in ("unconnected", "no_connect"):
            continue
        g = gpio_number(chip, row["name"])
        if g is None:
            continue
        for kind, detail in limit_notes(chip, g):
            if kind == "usb_pin" and _says_usb(row["net"]):
                continue
            out.append({"kind": kind, "pin": row["pin"], "name": row["name"],
                        "net": row["net"], "detail": detail})
    return out


def _says_usb(net: str | None) -> bool:
    leaf = (net or "").rsplit("/", 1)[-1].upper()
    return "USB" in leaf or re.search(r"(^|[^A-Z0-9])D[PM+-]$", leaf) is not None
