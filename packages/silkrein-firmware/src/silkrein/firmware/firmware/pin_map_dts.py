"""#465 — ``export_pin_map(format="linux_dts")``: a Linux devicetree overlay
fragment for the buses and GPIO lines the schematic shows.

What is written, per MCU (one ``.dtso`` each):

* one ``&<controller> { … }`` node per I2C / SPI bus. A bus is the MCU's
  pins of one kind whose nets share a stem (``BQ25622_I2C_SCL`` /
  ``_SDA``), or one peripheral instance (:mod:`pin_groups`). The controller
  label is the instance where it is known (``i2c1``) and ``todo_<kind>_<n>``
  where it is not; either way it is GUESSED, because the label in the Linux
  SoC ``.dtsi`` is not read;
* an I2C child per part on both bus lines whose address is read off the sheet,
  and an SPI child per chip select, ``reg`` = its index. Which parts, addresses
  and lines is :mod:`bus_devices`, shared with the Zephyr skeleton. A part whose
  address is not known, and a connector, is a comment. ``spi-max-frequency`` is
  GUESSED, and so is the ``cs-gpios`` level where no mark on the sheet gives it;
* a device's reset and interrupt line, where the sheet gives the active level
  (:mod:`sheet_facts`); else a comment naming both readings;
* ``gpio-leds`` / ``gpio-keys`` for the LEDs and switches the sheet settles, and
  a comment with what it says about every other GPIO line;
* ``gpio-line-names`` per GPIO bank, from the net names — the only part of
  the fragment read entirely off the schematic, bar the bank label.

Every guessed property carries ``/* GUESSED: … */`` on its line and is
listed in ``guessed``. Raw cell values are used (``1`` for
``GPIO_ACTIVE_LOW``) so the fragment compiles with plain ``dtc``, without
the C preprocessor. :func:`dtc_check` compiles it with ``dtc -@`` when
``dtc`` is on ``PATH`` and says ``ran: false`` when it is not.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from silkrein.firmware.firmware.bus_devices import chip_selects, i2c_devices, plain_lines
from silkrein.firmware.firmware.pin_groups import gpio_rows, net_stem
from silkrein.firmware.firmware.sheet_facts import Sheet, leaf, settled, told

__all__ = ["dtc_check", "linux_dts"]

#: Lines per GPIO bank where the family's bank width is fixed.
_BANK = {"stm32": 16, "nrf": 32, "rp2": 30, "esp32": 40}


def _com(text) -> str:
    return str(text).replace("*/", "* /").replace("/*", "/ *")


def _buses(groups: dict) -> list[dict]:
    """I2C/SPI rows → buses, keyed by (kind, instance-or-stem)."""
    rows = [r for rs in groups.values() for r in rs if r["kind"] in ("i2c", "spi")]
    by_stem: dict[tuple, list] = {}
    for r in rows:
        by_stem.setdefault((r["kind"], net_stem(r["leaf"])), []).append(r)
    buses = []
    for (kind, stem), rs in by_stem.items():
        insts = sorted({k for k, v in groups.items() for r in rs if r in v
                        and re.fullmatch(rf"{kind}\d+", k)})
        derived = sorted({k for k, v in groups.items() for r in v
                          if r in rs and r["how"] == "derived" and k != kind})
        buses.append({"kind": kind, "stem": stem, "rows": rs,
                      "instances": insts, "derived": derived})
    return buses


class _Fragment:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.guessed: list[dict] = []

    def guess(self, node: str, prop: str, why: str) -> str:
        self.guessed.append({"node": node, "property": prop, "why": why})
        return f" /* GUESSED: {_com(why)} */"


def _label(bus: dict, n: int) -> tuple[str, str]:
    if len(bus["instances"]) == 1:
        inst = bus["instances"][0]
        how = ("derived" if inst in bus["derived"] else "named in the net name")
        return inst, (f"controller {inst} is {how}; its label in the Linux SoC "
                      f".dtsi is not read")
    if len(bus["instances"]) > 1:
        return f"todo_{bus['kind']}_{n}", (
            f"the bus's pins name {', '.join(bus['instances'])}: no one controller")
    return f"todo_{bus['kind']}_{n}", (
        "the controller instance is in neither the net names nor a pin-function table")


def _pin_note(r: dict) -> str:
    sig = (r.get("signal") or "signal not named").upper()
    return f"{sig} {r['name']} ({r['leaf']})"


#: ``<linux/interrupt.h>`` trigger and ``GPIO_ACTIVE_*`` cell of each level.
_TRIGGER = {"low": (8, "IRQ_TYPE_LEVEL_LOW", 2), "high": (4, "IRQ_TYPE_LEVEL_HIGH", 1)}
_CELL = {"low": 1, "high": 0}


def _dev_lines(f: _Fragment, family: str, node: str, dev: dict) -> tuple[list[str], list[str]]:
    """``(properties, comments)`` for the MCU lines of one device: a reset or
    interrupt line whose level the sheet gives, and what is known of the rest."""
    props, notes = [], []
    roles = [x["role"] for x in dev["lines"]]
    for x in dev["lines"]:
        cell = f"&{_bank_label(family, x['gpio'])} {x['gpio']['pin']}"
        what = (f"{dev['ref']}.{x['dev_pin']} {x['dev_pin_name']} on {x['name']} "
                f"({leaf(x['net'])}): {told(x['line'])}")
        prop = {"reset": "reset-gpios", "interrupt": "interrupts-extended"}.get(x["role"])
        if dev["node"] is None or prop is None or not settled(x["line"]) \
                or roles.count(x["role"]) > 1:
            notes.append(f"/* {_com(what)} */")
            continue
        level = x["line"]["level"]
        why = f"the binding's property name and the GPIO bank label are not read; {what}"
        value = _CELL[level]
        if x["role"] == "interrupt":
            value, name, edge = _TRIGGER[level]
            why = (f"{name}, or {edge} for the edge, is not in the schematic; " + why)
        props.append(f"{prop} = <{cell} {value}>;" + f.guess(node, prop, why))
    return props, notes


def _i2c(f: _Fragment, label: str, family: str, devices: list[dict]) -> dict:
    out = {"devices": [], "not_written": []}
    for dev in devices:
        ref, value, name = dev["ref"], dev["value"], dev["node"]
        props, notes = _dev_lines(f, family, f"{label}/{name}", dev)
        if name is None:
            f.lines.append(f"\t/* {ref} ({_com(value)}) " + (
                "is a connector on this bus: what plugs into it is not in the schematic"
                if dev["connector"] else f"has no node: {_com(dev['why'])}") + " */")
            f.lines += [f"\t{n}" for n in notes]
            out["not_written"].append({"ref": ref, "why": dev["why"], **(
                {} if dev["connector"] else {"value": value})})
            continue
        f.lines += [f"\t{name} {{",
                    f'\t\tcompatible = "{dev["compatible"] or name.split("@")[0]}";' + f.guess(
                        f"{label}/{name}", "compatible",
                        "the driver binding is not in the schematic"
                        + ("" if dev["compatible"] else
                           "; no vendor prefix known for this part")),
                    f"\t\treg = <0x{dev['address']:x}>; /* {_com(dev['basis'])} */",
                    *(f"\t\t{p}" for p in (*props, *notes)), "\t};"]
        out["devices"].append({"ref": ref, "value": value, "node": name,
                               "address": dev["address"], "basis": dev["basis"]})
    return out


def _cs_gpios(f: _Fragment, label: str, family: str, selects: list[dict]) -> None:
    """``cs-gpios``: the level read off the sheet, or 1 and GUESSED."""
    where = ", ".join(f"{leaf(c['row']['net'])} on {c['row']['name']}" for c in selects)
    if any(c["row"]["gpio"] is None for c in selects):
        f.lines.append(f"\t/* cs-gpios not written: not every chip select has a GPIO number "
                       f"({_com(where)}) */")
        return
    cells, open_, read = [], [], []
    for c in selects:
        level = c["line"]["level"]
        cells.append(f"<&{_bank_label(family, c['row']['gpio'])} {c['row']['gpio']['pin']} "
                     f"{_CELL[level or 'low']}>")
        (read if level else open_).append(f"{leaf(c['row']['net'])}: {told(c['line'])}")
    why = (["1 = GPIO_ACTIVE_LOW, the usual level, and 0 is active high"] if open_ else [])
    f.lines.append("\tcs-gpios = " + ", ".join(cells) + ";" + f.guess(
        label, "cs-gpios", "; ".join([*why, "the GPIO bank label is not read",
                                      f"chip selects {where}", *open_, *read])))


def _spi(f: _Fragment, label: str, family: str, selects: list[dict]) -> dict:
    out = {"devices": [], "not_written": []}
    if not selects:
        f.lines.append("\t/* no chip-select net on this bus (no *_CS / NSS net): "
                       "no child node written */")
        return out
    _cs_gpios(f, label, family, selects)
    for c in selects:
        row, dev, name, i = c["row"], c["ref"], c["node"], c["index"]
        if name is None:
            f.lines.append(f"\t/* chip select {i}, {_com(leaf(row['net']))}: no node written — "
                           f"{_com(c['why'])} */")
            out["not_written"].append({"ref": None, "why": c["why"]})
            continue
        props, notes = _dev_lines(f, family, f"{label}/{name}", c)
        f.lines += [f"\t{name} {{",
                    f'\t\tcompatible = "{name.split("@")[0]}";' + f.guess(
                        f"{label}/{name}", "compatible",
                        "the driver binding is not in the schematic"
                        + (f"; {dev} is a connector, so the device is off the board"
                           if c["connector"] else "")),
                    f"\t\treg = <{i}>; /* chip select {i}: {_com(leaf(row['net']))} "
                    f"on {_com(row['name'])}"
                    + (f", reaching {dev}" if dev else "") + " */",
                    "\t\tspi-max-frequency = <1000000>;" + f.guess(
                        f"{label}/{name}", "spi-max-frequency",
                        "the clock rate is not in the schematic"),
                    *(f"\t\t{p}" for p in (*props, *notes)), "\t};"]
        out["devices"].append({"ref": dev, "value": c["value"] or dev or "device", "node": name,
                               "chip_select": leaf(row["net"])})
    return out


def _leds_and_keys(f: _Fragment, family: str, lines: list[dict]) -> None:
    """``gpio-leds`` / ``gpio-keys`` for the settled LEDs and switches, and a
    comment per other GPIO line."""
    used = {k: [x for x in lines if settled(x["line"]) and x["line"]["use"]
                and x["line"]["use"]["kind"] == k] for k in ("led", "key")}
    if any(used.values()):
        f.lines.append("&{/} {")
        for kind, parent in (("led", "gpio-leds"), ("key", "gpio-keys")):
            if not used[kind]:
                continue
            f.lines += [f"\t{parent} {{",
                        f'\t\tcompatible = "{parent}";']
            for x in used[kind]:
                name = f"{kind}-{re.sub(r'[^a-z0-9]+', '-', x['line']['use']['ref'].lower())}"
                f.lines += [f"\t\t{name} {{",
                            f"\t\t\tgpios = <&{_bank_label(family, x['gpio'])} "
                            f"{x['gpio']['pin']} {_CELL[x['line']['level']]}>;" + f.guess(
                                f"{parent}/{name}", "gpios",
                                f"the GPIO bank label is not read; {told(x['line'])}")]
                if kind == "key":
                    f.lines.append("\t\t\tlinux,code = <256>;" + f.guess(
                        f"{parent}/{name}", "linux,code",
                        "256 = BTN_0; what the key means is not in the schematic"))
                f.lines.append("\t\t};")
            f.lines.append("\t};")
        f.lines += ["};", ""]
    rest = [x for x in lines if x not in used["led"] and x not in used["key"]]
    if rest:
        f.lines += ["/* What the sheet says about the other GPIO lines:",
                    *(f" *   {_com(x['name'])}, net {_com(leaf(x['net']))}: "
                      f"{_com(told(x['line']))}" for x in rest), " */", ""]


def _bank_label(family: str, gp: dict) -> str:
    if gp["port"] is None:
        return "gpio0" if family in ("rp2", "esp32") else "gpio"
    return f"gpio{gp['port'].lower()}"


def _gpio_banks(f: _Fragment, g: dict) -> list[dict]:
    banks: dict[str, dict[int, str]] = {}
    for rs in g["groups"].values():
        for r in rs:
            if r["gpio"] is None:
                continue
            banks.setdefault(_bank_label(g["family"], r["gpio"]), {})[
                r["gpio"]["pin"]] = r["leaf"]
    out = []
    width = _BANK.get(g["family"])
    for bank in sorted(banks):
        names = banks[bank]
        n = width if width and max(names) < width else max(names) + 1
        cells = ", ".join('"' + re.sub(r'["\\]', "'", names.get(i, "")) + '"'
                          for i in range(n))
        f.lines += [f"&{bank} {{" + f.guess(
            bank, "label", f"the GPIO bank label in the Linux SoC .dtsi is not read "
                           f"({g['family']} port spelling)"),
                    f"\tgpio-line-names = {cells};", "};", ""]
        out.append({"label": bank, "lines": dict(sorted(names.items()))})
    return out


def linux_dts(stem: str, g: dict, netlist: dict, mcu_refs: set) -> tuple[str, dict]:
    """The overlay text for one MCU (:func:`pin_groups.group_pins` entry)
    and ``{ref, buses, gpio_banks, gpio_lines, guessed}``."""
    f = _Fragment()
    f.lines += ["/dts-v1/;", "/plugin/;", "",
                (f"/* {stem}: Linux devicetree overlay fragment for {g['ref']} "
                 f"({_com(g['value'])}), read from KiCad's netlist by kicad_mcp"),
                " * export_pin_map (format=linux_dts). Every property marked GUESSED",
                " * is not in the schematic; check it against the SoC .dtsi and the",
                " * device's binding before use. */", ""]
    sheet, family = Sheet(netlist), g["family"]
    lines = plain_lines(sheet, g["ref"], gpio_rows(g))
    buses = []
    for n, bus in enumerate(_buses(g["groups"])):
        label, why = _label(bus, n)
        f.lines.append(f"&{label} {{" + f.guess(label, "label", why))
        f.lines += ["\t#address-cells = <1>;", "\t#size-cells = <0>;",
                    '\tstatus = "okay";',
                    "\t/* pins: " + "; ".join(_com(_pin_note(r)) for r in bus["rows"])
                    + " */"]
        if bus["kind"] == "i2c":
            res = _i2c(f, label, family, i2c_devices(
                sheet, g["ref"], bus["rows"], lines, mcu_refs))
        else:
            res = _spi(f, label, family, chip_selects(
                sheet, g["ref"], [r for r in bus["rows"] if r.get("signal") == "cs"], lines,
                mcu_refs))
        f.lines += ["};", ""]
        buses.append({"kind": bus["kind"], "label": label, "label_basis": why,
                      "pins": [{"pin": r["pin"], "name": r["name"], "net": r["net"],
                                "signal": r.get("signal")} for r in bus["rows"]],
                      **res})
    banks = _gpio_banks(f, g)
    _leds_and_keys(f, family, lines)
    return "\n".join(f.lines), {"ref": g["ref"], "value": g["value"],
                                "family": g["family"], "buses": buses,
                                "gpio_banks": banks, "guessed": f.guessed,
                                "gpio_lines": [
                                    {k: x[k] for k in ("pin", "name", "net")}
                                    | {"settled": settled(x["line"]), **x["line"]}
                                    for x in lines]}


def dtc_check(text: str) -> dict:
    """``dtc -@ -I dts -O dtb`` on ``text``: ``{ran, ok, dtc, stderr}``, or
    ``{ran: False, reason}`` when ``dtc`` is not on ``PATH``."""
    dtc = shutil.which("dtc")
    if dtc is None:
        return {"ran": False, "reason": "dtc (device-tree-compiler) not on PATH"}
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_pinmap_dts_") as td:
        src = Path(td) / "fragment.dtso"
        src.write_text(text, encoding="utf-8")
        res = subprocess.run([dtc, "-@", "-I", "dts", "-O", "dtb",
                              "-o", str(Path(td) / "fragment.dtbo"), str(src)],
                             stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=60, check=False)
        ver = subprocess.run([dtc, "--version"], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True,
                             timeout=30, check=False).stdout.strip()
    from silkrein.firmware.firmware.pin_map_c import SYNTAX_ONLY
    return {"ran": True, "ok": res.returncode == 0, "proves": SYNTAX_ONLY,
            "dtc": ver, "stderr": res.stderr.strip()[-2000:]}
