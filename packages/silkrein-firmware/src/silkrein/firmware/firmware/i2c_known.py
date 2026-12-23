"""#465 — the 7-bit I2C address of a part, where the part is known.

A short built-in table, keyed by part-number pattern on the symbol VALUE,
of parts whose address is fixed or set by strap pins. A strap is read from
the net the strap pin sits on: a ground net is 0, a supply net is 1, and
(TMP102-style) the bus's own SDA / SCL nets are the extra codes. A strap on
any other net — a GPIO, a resistor divider, an unnamed net — leaves the
address undetermined, with every candidate listed. A part not in the table
has no address here; the overlay says so instead of guessing one.

A ``compatible`` is the Linux binding name a mainline driver of that part
matches, where one is known to this table (``None`` otherwise, e.g. the
BQ25622); the overlay marks it GUESSED all the same, because which driver
the firmware author wants is not in a schematic.

Sources: each part's datasheet address table (TI, Bosch, Sensirion,
InvenSense, Maxim, NXP, Solomon Systech, FocalTech, Microchip, onsemi).
"""
from __future__ import annotations

import re

__all__ = ["KNOWN", "i2c_address"]

#: ``(pattern, {base, straps, compatible})``. ``straps``: ``[(pin name
#: pattern, {level: added bits})]``, level one of ``gnd``, ``vdd``, ``sda``,
#: ``scl``.
_BIT = {"gnd": 0, "vdd": 1}
KNOWN: tuple[tuple[re.Pattern, dict], ...] = (
    (re.compile(r"BQ2562[02]"), {"base": 0x6B, "compatible": None}),
    (re.compile(r"BQ27441"), {"base": 0x55, "compatible": "ti,bq27441"}),
    (re.compile(r"MAX1704[89]"), {"base": 0x36, "compatible": "maxim,max17048"}),
    (re.compile(r"DS3231"), {"base": 0x68, "compatible": "maxim,ds3231"}),
    (re.compile(r"PCF8563"), {"base": 0x51, "compatible": "nxp,pcf8563"}),
    (re.compile(r"FT6[23]36"), {"base": 0x38, "compatible": "focaltech,ft6236"}),
    (re.compile(r"FUSB302B(?:MPX|UCX)"), {"base": 0x22, "compatible": "fcs,fusb302"}),
    (re.compile(r"BME280"), {"base": 0x76, "compatible": "bosch,bme280",
                             "straps": [(r"SDO", {"gnd": 0, "vdd": 1})]}),
    (re.compile(r"BMP280"), {"base": 0x76, "compatible": "bosch,bmp280",
                             "straps": [(r"SDO", {"gnd": 0, "vdd": 1})]}),
    (re.compile(r"SHT3[015]"), {"base": 0x44, "compatible": "sensirion,sht3x",
                                "straps": [(r"ADDR", {"gnd": 0, "vdd": 1})]}),
    (re.compile(r"MPU-?6050"), {"base": 0x68, "compatible": "invensense,mpu6050",
                                "straps": [(r"AD0", {"gnd": 0, "vdd": 1})]}),
    (re.compile(r"SSD1306"), {"base": 0x3C, "compatible": "solomon,ssd1306fb-i2c",
                              "straps": [(r"SA0|D/C#?|DC", {"gnd": 0, "vdd": 1})]}),
    (re.compile(r"TMP102"), {"base": 0x48, "compatible": "ti,tmp102",
                             "straps": [(r"ADD0", {"gnd": 0, "vdd": 1, "sda": 2,
                                                   "scl": 3})]}),
    (re.compile(r"(?:24LC|24AA|AT24C|M24C)0?[1-9]"), {
        "base": 0x50, "compatible": "atmel,24c02",
        "straps": [(r"A0", {"gnd": 0, "vdd": 1}), (r"A1", {"gnd": 0, "vdd": 2}),
                   (r"A2", {"gnd": 0, "vdd": 4})]}),
)

_GND = re.compile(r"^(?:GND\w*|\w*_GND|VSS\w*|AGND|DGND|PGND|0V)$")
_VDD = re.compile(r"^(?:\+?\d+V\d*\w*|V(?:CC|DD|IO|DDIO|3V3|5V|BAT|SYS)\w*|\+V\w*)$")


def _level(net: str | None, sda: str | None, scl: str | None) -> str | None:
    if net is None:
        return None
    if net == sda:
        return "sda"
    if net == scl:
        return "scl"
    leaf = net.rsplit("/", 1)[-1].upper()
    if _GND.match(leaf):
        return "gnd"
    if _VDD.match(leaf):
        return "vdd"
    return None


def i2c_address(value: str, pins: list[dict], net_of: dict[str, str],
                sda: str | None = None, scl: str | None = None) -> dict | None:
    """``{address, compatible, basis}`` — or ``{address: None, candidates,
    compatible, basis}`` when a strap is not decidable — for a part whose
    VALUE matches the table; ``None`` for a part the table does not know.

    ``pins``: the symbol's ``[{num, name}]``; ``net_of``: ``{pin num: net}``.
    """
    text = (value or "").upper()
    for rx, entry in KNOWN:
        if not rx.search(text):
            continue
        addr, basis, open_bits = entry["base"], [], []
        for pin_rx, codes in entry.get("straps", ()):
            pat = re.compile(rf"(?:^|/)(?:{pin_rx})(?:$|/)", re.IGNORECASE)
            hit = next((p for p in pins if pat.search(p["name"] or "")), None)
            if hit is None:
                open_bits.append((pin_rx, codes, "the symbol has no such pin"))
                continue
            net = net_of.get(hit["num"])
            lvl = _level(net, sda, scl)
            if lvl is None or lvl not in codes:
                open_bits.append((hit["name"], codes, f"on net {net or 'none'}"))
                continue
            addr += codes[lvl]
            basis.append(f"{hit['name']} on {net} ({lvl})")
        word = rx.pattern
        if open_bits:
            cands = {addr}
            for _, codes, _why in open_bits:
                cands = {c + b for c in cands for b in set(codes.values())}
            return {"address": None, "candidates": sorted(cands),
                    "compatible": entry["compatible"], "basis": (
                        f"{value}: address strap not decidable from the schematic ("
                        + "; ".join(f"{n} {w}" for n, _, w in open_bits) + ")")}
        return {"address": addr, "compatible": entry["compatible"], "basis": (
            f"{value}: " + (f"strap {', '.join(basis)} → 0x{addr:02X}" if basis
                            else f"fixed address 0x{addr:02X}")
            + f" (built-in table, {word})")}
    return None
