"""#465 — the 7-bit I2C address of a part, where the part is known.

A short built-in table, keyed by part-number pattern on the symbol VALUE,
of parts whose address is fixed or set by strap pins; 24-series EEPROMs, which
differ by density, are :mod:`i2c_eeprom`. A strap is read from
the net the strap pin sits on: a ground net is 0, a supply net is 1, and
(TMP102-style) the bus's own SDA / SCL nets are the extra codes. A ground or
supply net is one that is NAMED like one and carries a power pin
(:func:`power_nets`): ``VDD_EN`` between two GPIOs is a control line. A strap on
any other net — a GPIO, a resistor divider, an unnamed net — leaves the
address undetermined, with every candidate listed. A part not in the table
has no address here; the overlay says so instead of guessing one.

A ``compatible`` is the Linux binding name a mainline driver of that part
matches, where one is known to this table (``None`` otherwise, e.g. the
BQ25622); the overlay marks it GUESSED all the same, because which driver
the firmware author wants is not in a schematic.

Sources: each part's datasheet address table (TI, Bosch, Sensirion,
InvenSense, Maxim, NXP, Solomon Systech, FocalTech, onsemi).
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware.i2c_eeprom import eeprom_entry

__all__ = ["KNOWN", "i2c_address", "power_nets", "rail"]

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
)

_GND = re.compile(r"^(?:GND\w*|\w*_GND|VSS\w*|AGND|DGND|PGND|0V)$")
_VDD = re.compile(r"^(?:\+?\d+V\d*\w*|V(?:CC|DD|IO|DDIO|3V3|5V|BAT|SYS)\w*|\+V\w*)$")


def power_nets(netlist: dict) -> frozenset[str]:
    """Nets that are power by PIN TYPE: a ``power_in`` or ``power_out`` pin is
    on them. A symbol library that types no pin as power gives none."""
    return frozenset(
        name for name, nodes in netlist["nets"].items()
        if any((n.get("pintype") or "").startswith(("power_in", "power_out"))
               for n in nodes))


def rail(net: str | None, power: frozenset[str]) -> tuple[str | None, str]:
    """``('gnd' | 'vdd', '')`` for a net named like a rail that has a power pin;
    ``(None, why)`` for one that only has the name; ``(None, '')`` for any other."""
    text = (net or "").rsplit("/", 1)[-1].upper()
    lvl = "gnd" if _GND.match(text) else "vdd" if _VDD.match(text) else None
    if lvl is not None and net not in power:
        return None, (f"named like a {'ground' if lvl == 'gnd' else 'supply'} "
                      f"but with no power pin on it")
    return lvl, ""


def _level(net: str | None, sda: str | None, scl: str | None,
           power: frozenset[str]) -> tuple[str | None, str]:
    """``(level, '')``, or ``(None, why)`` for a net that is no strap level."""
    if net is None:
        return None, "on net none"
    if net == sda:
        return "sda", ""
    if net == scl:
        return "scl", ""
    lvl, why = rail(net, power)
    return lvl, "" if lvl else f"on net {net}" + (f", {why}" if why else "")


def _bits(code) -> tuple[int, ...]:
    return code if isinstance(code, tuple) else (code,)


def _entry(text: str) -> tuple[str, dict] | None:
    for rx, entry in KNOWN:
        if rx.search(text):
            return rx.pattern, entry
    rom = eeprom_entry(text)
    return None if rom is None else (rom["part"], rom)


def i2c_address(value: str, pins: list[dict], net_of: dict[str, str],
                sda: str | None = None, scl: str | None = None,
                power: frozenset[str] = frozenset()) -> dict | None:
    """``{address, compatible, basis}`` — or ``{address: None, candidates,
    compatible, basis}`` when a strap is not decidable — for a part whose
    VALUE matches the table; ``None`` for a part the table does not know.

    ``pins``: the symbol's ``[{num, name}]``; ``net_of``: ``{pin num: net}``;
    ``power``: the sheet's :func:`power_nets` — without it no strap on a rail
    is decidable.
    """
    hit_entry = _entry((value or "").upper())
    if hit_entry is None:
        return None
    word, entry = hit_entry
    addr, basis, open_bits = entry["base"], [], []
    for pin_rx, codes in entry.get("straps", ()):
        pat = re.compile(rf"(?:^|/)(?:{pin_rx})(?:$|/)", re.IGNORECASE)
        hit = next((p for p in pins if pat.search(p["name"] or "")), None)
        if hit is None:
            open_bits.append((pin_rx, codes, "the symbol has no such pin"))
            continue
        net = net_of.get(hit["num"])
        lvl, why = _level(net, sda, scl, power)
        if lvl is None or lvl not in codes:
            open_bits.append((hit["name"], codes, why or f"on net {net}"))
            continue
        if len(_bits(codes[lvl])) > 1:
            open_bits.append((hit["name"], codes, (
                f"on {net} counts on some versions of the part only")))
            continue
        addr += codes[lvl]
        basis.append(f"{hit['name']} on {net} ({lvl})")
    if open_bits:
        cands = {addr}
        for _, codes, _why in open_bits:
            cands = {c + b for c in cands for code in codes.values() for b in _bits(code)}
        return {"address": None, "candidates": sorted(cands),
                "compatible": entry["compatible"], "basis": (
                    f"{value}: address strap not decidable from the schematic ("
                    + "; ".join(f"{n} {w}" for n, _, w in open_bits) + ")")}
    note = f"; {entry['note']}" if entry.get("note") else ""
    return {"address": addr, "compatible": entry["compatible"], "basis": (
        f"{value}: " + (f"strap {', '.join(basis)} → 0x{addr:02X}" if basis
                        else f"fixed address 0x{addr:02X}")
        + f"{note} (built-in table, {word})")}
