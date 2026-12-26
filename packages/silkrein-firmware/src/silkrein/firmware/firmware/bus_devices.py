"""#710 — the devices on an I2C or SPI bus and their lines to the MCU, derived
once for both devicetree writers (:mod:`pin_map_dts`, :mod:`zephyr_lines`), so
they cannot disagree about a part.

* An I2C device is a part on BOTH bus lines, at the address :mod:`i2c_known`
  reads off its straps. No ``node`` where the address is not decided, where two
  parts answer at one address, or where the part is a connector (what plugs in
  is not in the schematic).
* An SPI device is what a chip-select net reaches, through one series resistor
  at most. Two devices on one chip select: neither is written.
* ``lines``: the plain GPIO lines a device shares with the MCU, each with its
  :func:`sheet_facts.gpio_line` and the ``role`` the DEVICE's pin name gives it
  (``interrupt`` for ``INT`` / ``IRQ``, ``reset`` for ``RST`` / ``RESET``).
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware.i2c_known import i2c_address
from silkrein.firmware.firmware.pin_groups import net_stem
from silkrein.firmware.firmware.sheet_facts import Sheet, gpio_line, is_passive, leaf

__all__ = ["chip_selects", "i2c_devices", "node_name", "plain_lines"]

_ROLES = (("interrupt", re.compile(r"N?_?(?:INT|IRQ|INTR|INTERRUPT)(?:B|\d{1,2})?(?:_?N)?")),
          ("reset", re.compile(r"N?_?X?(?:RST|RESET)B?(?:_?N)?")))


def node_name(text: str) -> str:
    s = re.sub(r"[^a-z0-9,.+-]+", "-", (text or "").lower()).strip("-")
    return s[:31] or "device"


def plain_lines(sheet: Sheet, mcu: str, rows: list[dict]) -> list[dict]:
    """``rows`` (``pin, name, net, gpio`` of plain GPIO lines), each with its ``line``."""
    return [{**r, "line": gpio_line(sheet, mcu, r["net"])} for r in rows]


def _role(pin_name: str) -> str | None:
    segments = [re.sub(r"[~{}!#]", "", s).upper() for s in pin_name.split("/") if s]
    roles = {next((k for k, rx in _ROLES if rx.fullmatch(s)), None) for s in segments}
    return roles.pop() if len(roles) == 1 else None


def _lines_to(sheet: Sheet, dev: str, mcu: str, lines: list[dict]) -> list[dict]:
    out = []
    for row in lines:
        hit = next(((p, via) for r, p, via in sheet.reach(row["net"], mcu) if r == dev), None)
        if hit is not None:
            name = sheet.pin(dev, hit[0])["name"]
            out.append({**row, "dev_pin": hit[0], "dev_pin_name": name,
                        "role": None if sheet.connector(dev) else _role(name)})
    return out


def _bus_nets(rows: list[dict]) -> tuple[str | None, str | None, list[str]]:
    """``(sda, scl, the nets a device has to be on)``."""
    sda, scl = (next((r["net"] for r in rows if r.get("signal") == s), None)
                for s in ("sda", "scl"))
    nets = [n for n in (sda, scl) if n] or [r["net"] for r in rows]
    return sda, scl, list(dict.fromkeys(nets))


def i2c_devices(sheet: Sheet, mcu: str, rows: list[dict], lines: list[dict],
                mcu_refs: set) -> list[dict]:
    """``{ref, value, connector, node, address, compatible, basis, why, lines}``
    per part on the bus of ``rows`` (``net``, ``signal``); ``why`` says what is
    missing where ``node`` is ``None``."""
    sda, scl, nets = _bus_nets(rows)
    refs = set.intersection(*({r for r, _p in sheet.on(n)} for n in nets)) if nets else set()
    out = []
    for ref in sorted(r for r in refs if r not in mcu_refs and r != mcu and not is_passive(r)):
        value = sheet.value(ref)
        dev = {"ref": ref, "value": value, "connector": sheet.connector(ref), "node": None,
               "address": None, "compatible": None, "basis": None, "why": None,
               "lines": _lines_to(sheet, ref, mcu, lines)}
        out.append(dev)
        if dev["connector"]:
            dev["why"] = "connector"
            continue
        known = i2c_address(value, sheet.pins(ref), sheet.net_of.get(ref, {}), sda, scl,
                            sheet.power)
        if known is None:
            dev["why"] = f"{value} is not in the built-in I2C address table"
        elif known["address"] is None:
            dev["why"] = f"{known['basis']}; candidates " + ", ".join(
                f"0x{a:02X}" for a in known["candidates"])
        elif len(nets) < 2:
            dev["why"] = "only one line of this bus is known, so the part is not placed on it"
        else:
            dev.update(address=known["address"], compatible=known["compatible"],
                       basis=known["basis"], node=f"{node_name(value)}@{known['address']:x}")
    for dev in out:
        twins = [d["ref"] for d in out if d["address"] is not None
                 and d["address"] == dev["address"]]
        if len(twins) > 1:
            dev.update(node=None, why=(f"{' and '.join(twins)} both answer at "
                                       f"0x{dev['address']:02X} on this bus"))
    return out


def chip_selects(sheet: Sheet, mcu: str, rows: list[dict], lines: list[dict],
                 mcu_refs: set) -> list[dict]:
    """``{row, line, index, ref, value, connector, node, why, lines}`` per
    chip-select net, in order; ``index`` is the device's ``reg``."""
    out = []
    for i, row in enumerate(rows):
        reached = sorted({r for r, _p, _via in sheet.reach(row["net"], mcu)
                          if r not in mcu_refs and (not is_passive(r) or sheet.connector(r))})
        devices = [r for r in reached if not sheet.connector(r)]
        refs = devices or [r for r in reached if not is_passive(r)]
        ref = refs[0] if len(refs) == 1 else None
        conn = ref is not None and not devices
        name = sheet.value(ref) if ref and not conn else net_stem(leaf(row["net"]))
        why = f"{', '.join(refs)} are all on this chip select" if len(refs) > 1 else None
        out.append({"row": row, "line": gpio_line(sheet, mcu, row["net"]), "index": i,
                    "ref": ref, "value": sheet.value(ref) if ref else None, "connector": conn,
                    # a connector's value is the connector's, not the device's: the
                    # node is named after the chip-select net's stem instead
                    "node": None if why else f"{node_name(name)}@{i}", "why": why,
                    "lines": _lines_to(sheet, ref, mcu, [x for x in lines
                                                         if x["net"] != row["net"]])
                    if ref else []})
    return out
