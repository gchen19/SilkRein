"""#465 — ``export_pin_map(format="linux_dts")``: a Linux devicetree overlay
fragment for the buses and GPIO lines the schematic shows.

What is written, per MCU (one ``.dtso`` each):

* one ``&<controller> { … }`` node per I2C / SPI bus. A bus is the MCU's
  pins of one kind whose nets share a stem (``BQ25622_I2C_SCL`` /
  ``_SDA``), or one peripheral instance (:mod:`pin_groups`). The controller
  label is the instance where it is known (``i2c1``) and ``todo_<kind>_<n>``
  where it is not; either way it is GUESSED, because the label in the Linux
  SoC ``.dtsi`` is not read;
* an I2C child per part on both bus lines, at its address where
  :mod:`i2c_known` knows the part (fixed, or from its strap pins' nets). A
  part whose address is not known is a comment, not a node with an invented
  ``reg``. A connector on the bus is a comment: what plugs into it is not in
  the schematic;
* on SPI, ``cs-gpios`` from the chip-select nets (active level GUESSED) and a
  child per chip select, ``reg`` = its index (``spi-max-frequency`` GUESSED);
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

from silkrein.firmware.firmware.i2c_known import i2c_address, power_nets
from silkrein.firmware.firmware.pin_groups import net_stem

__all__ = ["dtc_check", "linux_dts"]

_PASSIVE = re.compile(r"^(?:R|RN|C|L|FB|D|TP|JP|SW|Y|X|F)\d")
_CONNECTOR = re.compile(r"^(?:J|P|CN|CON)\d")
#: Lines per GPIO bank where the family's bank width is fixed.
_BANK = {"stm32": 16, "nrf": 32, "rp2": 30, "esp32": 40}


def _com(text) -> str:
    return str(text).replace("*/", "* /").replace("/*", "/ *")


def _node(text: str) -> str:
    s = re.sub(r"[^a-z0-9,.+-]+", "-", (text or "").lower()).strip("-")
    return s[:31] or "device"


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


def _net_index(netlist: dict) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for name, nodes in netlist["nets"].items():
        for n in nodes:
            out.setdefault(n["ref"], {})[n["pin"]] = name
    return out


def _pins(netlist: dict, ref: str) -> list[dict]:
    c = netlist["components"].get(ref) or {}
    return netlist["libparts"].get((c.get("lib"), c.get("part")), [])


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


def _devices(rows: list[dict], mcu_refs: set) -> list[str]:
    nets = [{p.rpartition(".")[0] for p in r["peers"]} for r in rows]
    common = set.intersection(*nets) if nets else set()
    return sorted(r for r in common if r not in mcu_refs and not _PASSIVE.match(r))


def _side_pins(dev: str, g: dict) -> list[str]:
    return [f"{r['leaf']} ({r['name']})" for rs in g["groups"].values() for r in rs
            if any(p.rpartition(".")[0] == dev for p in r["peers"])
            and r["kind"] == "gpio"]


def _i2c(f: _Fragment, bus: dict, label: str, g: dict, netlist: dict,
         nets: dict, mcu_refs: set) -> dict:
    sda = next((r["net"] for r in bus["rows"] if r.get("signal") == "sda"), None)
    scl = next((r["net"] for r in bus["rows"] if r.get("signal") == "scl"), None)
    out = {"devices": [], "not_written": []}
    for dev in _devices([r for r in bus["rows"] if r.get("signal") in ("sda", "scl")]
                        or bus["rows"], mcu_refs):
        comp = netlist["components"][dev]
        value = comp["value"] or comp["part"] or dev
        side = _side_pins(dev, g)
        side_note = (f"\t/* {dev} also reaches the MCU on {', '.join(side)}: not "
                     f"written as interrupts / reset-gpios, the binding's property "
                     f"names are not read */") if side else None
        if _CONNECTOR.match(dev):
            f.lines.append(f"\t/* {dev} ({_com(value)}) is a connector on this bus: "
                           f"what plugs into it is not in the schematic */")
            out["not_written"].append({"ref": dev, "why": "connector"})
            if side_note:
                f.lines.append(side_note)
            continue
        known = i2c_address(value, _pins(netlist, dev), nets.get(dev, {}), sda, scl,
                            power_nets(netlist))
        if known is None or known["address"] is None:
            why = (known["basis"] + "; candidates " + ", ".join(
                f"0x{a:02X}" for a in known["candidates"]) if known else
                f"{value} is not in the built-in I2C address table")
            f.lines.append(f"\t/* {dev} ({_com(value)}): no node written — {_com(why)} */")
            out["not_written"].append({"ref": dev, "value": value, "why": why})
            continue
        addr = known["address"]
        name = f"{_node(value)}@{addr:x}"
        compat = known["compatible"] or _node(value)
        f.lines += [f"\t{name} {{",
                    f'\t\tcompatible = "{compat}";' + f.guess(
                        f"{label}/{name}", "compatible",
                        "the driver binding is not in the schematic"
                        + ("" if known["compatible"] else
                           "; no vendor prefix known for this part")),
                    f"\t\treg = <0x{addr:x}>; /* {_com(known['basis'])} */"]
        if side_note:
            f.lines.append("\t" + side_note)
        f.lines.append("\t};")
        out["devices"].append({"ref": dev, "value": value, "node": name,
                               "address": addr, "basis": known["basis"]})
    return out


def _spi(f: _Fragment, bus: dict, label: str, g: dict, netlist: dict,
         mcu_refs: set) -> dict:
    cs_rows = [r for r in bus["rows"] if r.get("signal") == "cs"]
    out = {"devices": [], "not_written": []}
    if cs_rows:
        cells = []
        for r in cs_rows:
            gp = r["gpio"]
            if gp is None:
                cells.append(None)
                continue
            bank = _bank_label(g["family"], gp)
            cells.append(f"<&{bank} {gp['pin']} 1>")
        written = [c for c in cells if c]
        if written:
            f.lines.append("\tcs-gpios = " + ", ".join(written) + ";" + f.guess(
                f"{label}", "cs-gpios",
                "1 = GPIO_ACTIVE_LOW, the usual level; the GPIO bank label is not "
                "read; chip selects "
                + ", ".join(f"{r['leaf']} on {r['name']}" for r in cs_rows)))
    for i, r in enumerate(cs_rows):
        devs = sorted({p.rpartition(".")[0] for p in r["peers"]}
                      - mcu_refs, key=str)
        devs = [d for d in devs if not _PASSIVE.match(d)] or devs
        dev = devs[0] if devs else None
        comp = netlist["components"].get(dev or "", {})
        conn = bool(dev and _CONNECTOR.match(dev))
        value = comp.get("value") or dev or "device"
        # a connector's value is the connector's, not the device's: name the
        # node after the chip-select net's stem instead
        name = f"{_node(net_stem(r['leaf']) if conn or not dev else value)}@{i}"
        f.lines += [f"\t{name} {{",
                    f'\t\tcompatible = "{name.split("@")[0]}";' + f.guess(
                        f"{label}/{name}", "compatible",
                        "the driver binding is not in the schematic"
                        + (f"; {dev} is a connector, so the device is off the board"
                           if conn else "")),
                    f"\t\treg = <{i}>; /* chip select {i}: {_com(r['leaf'])} "
                    f"on {_com(r['name'])}"
                    + (f", reaching {dev}" if dev else "") + " */",
                    "\t\tspi-max-frequency = <1000000>;" + f.guess(
                        f"{label}/{name}", "spi-max-frequency",
                        "the clock rate is not in the schematic"),
                    "\t};"]
        out["devices"].append({"ref": dev, "value": value, "node": name,
                               "chip_select": r["leaf"]})
    if not cs_rows:
        f.lines.append("\t/* no chip-select net on this bus (no *_CS / NSS net): "
                       "no child node written */")
    return out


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
    and ``{ref, buses, gpio_banks, guessed}``."""
    f = _Fragment()
    f.lines += ["/dts-v1/;", "/plugin/;", "",
                (f"/* {stem}: Linux devicetree overlay fragment for {g['ref']} "
                 f"({_com(g['value'])}), read from KiCad's netlist by kicad_mcp"),
                " * export_pin_map (format=linux_dts). Every property marked GUESSED",
                " * is not in the schematic; check it against the SoC .dtsi and the",
                " * device's binding before use. */", ""]
    nets = _net_index(netlist)
    buses = []
    for n, bus in enumerate(_buses(g["groups"])):
        label, why = _label(bus, n)
        f.lines.append(f"&{label} {{" + f.guess(label, "label", why))
        f.lines += ["\t#address-cells = <1>;", "\t#size-cells = <0>;",
                    '\tstatus = "okay";',
                    "\t/* pins: " + "; ".join(_com(_pin_note(r)) for r in bus["rows"])
                    + " */"]
        if bus["kind"] == "i2c":
            res = _i2c(f, bus, label, g, netlist, nets, mcu_refs)
        else:
            res = _spi(f, bus, label, g, netlist, mcu_refs)
        f.lines += ["};", ""]
        buses.append({"kind": bus["kind"], "label": label, "label_basis": why,
                      "pins": [{"pin": r["pin"], "name": r["name"], "net": r["net"],
                                "signal": r.get("signal")} for r in bus["rows"]],
                      **res})
    banks = _gpio_banks(f, g)
    return "\n".join(f.lines), {"ref": g["ref"], "value": g["value"],
                                "family": g["family"], "buses": buses,
                                "gpio_banks": banks, "guessed": f.guessed}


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
