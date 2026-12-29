"""#710 — GPIO lines, LEDs, keys and bus devices in the Zephyr skeleton.

The facts are :mod:`sheet_facts` and :mod:`bus_devices`, the same calls the Linux
overlay makes. This module only spells them for Zephyr, and keeps the skeleton's
rule: a line of real devicetree only where every part of it is read off the sheet.

* ``gpio-leds`` / ``gpio-keys``: an LED with its resistor, a switch with its pull
  resistor. ``led0`` / ``sw0`` are aliased when there is exactly one of the kind;
  with more, which comes first is firmware's choice;
* ``cs-gpios`` where every chip select of the bus is marked active low;
* a child node with its ``reg`` for a part whose address or chip select is read.
  It has no ``compatible``: the binding is not in the schematic. Its reset and
  interrupt lines are comments, because their property names are the binding's;
* ``zephyr,user``, Zephyr's node for an application's own GPIOs, for every other
  line whose active level is read.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware.bus_devices import chip_selects, i2c_devices, plain_lines
from silkrein.firmware.firmware.sheet_facts import (
    Sheet,
    cell_level,
    is_plain_line,
    leaf,
    settled,
    told,
)

__all__ = ["bus_lines", "children", "includes", "is_chip_select", "nodes", "plan", "report"]

_CS = "chip select"


def _block(text: str, indent: str = "") -> list[str]:
    from silkrein.firmware.firmware.zephyr_board import _block as block
    return block(text, indent)


def is_chip_select(todo: dict) -> bool:
    return _CS in todo["reason"]


def _cell(row: dict, line: dict) -> str:
    return Z._gpio_spec(row["gpio"], cell_level(line))


def _signal(row: dict) -> str | None:
    return row.get("signal") or (Z.net_signal(row["net"]) or {}).get("signal")


def plan(mcu: str, res: dict, groups: dict[str, list], siblings: dict[str, list]) -> dict:
    """What the sheet says beyond the peripheral pins: ``{lines, i2c, spi, gpio,
    todo}``. ``gpio`` is the lines written as devicetree, taken out of ``todo``."""
    out: dict = {"lines": [], "i2c": {}, "spi": {}, "gpio": [], "todo": res["todo"]}
    if res.get("netlist") is None:
        return out
    sheet, refs = Sheet(res["netlist"]), set(res["mcu_refs"])
    out["lines"] = lines = plain_lines(sheet, mcu, [
        t for t in res["todo"]
        if t["gpio"] is not None and t["peers"] and is_plain_line(t["net"], t["reason"])])
    done = {x["pin"]: (x["line"], _use(x["line"])) for x in lines if settled(x["line"])}
    for periph, ds in groups.items():
        kind = Z.net_signal(f"{periph.upper()}_{ds[0]['signal'].upper()}")["kind"]
        near = siblings.get(periph, [])
        if kind == "i2c":
            out["i2c"][periph] = i2c_devices(sheet, mcu, [
                {"net": r["net"], "signal": _signal(r)} for r in (*ds, *near)], lines, refs)
        elif kind == "spi":
            got = chip_selects(sheet, mcu, [t for t in near if is_chip_select(t)], lines, refs)
            out["spi"][periph] = got
            if all(settled(c["line"]) and c["row"]["gpio"] for c in got):
                done.update({c["row"]["pin"]: (c["line"], f"chip select {c['index']} of {periph}")
                             for c in got})
    for t in res["todo"]:
        if t["pin"] in done:
            line, use = done[t["pin"]]
            out["gpio"].append({k: t[k] for k in Z._FACTS} | {
                "flags": cell_level(line), "use": use, "evidence": line["evidence"]})
    out["todo"] = [t for t in res["todo"] if t["pin"] not in done]
    facts = {x["pin"]: x["line"] for x in lines}
    facts |= {c["row"]["pin"]: c["line"] for cs in out["spi"].values() for c in cs}
    for t in out["todo"]:
        if t["pin"] in facts:
            t["line"] = {k: facts[t["pin"]][k] for k in ("level", "bias", "evidence", "todo")}
    return out


def _use(line: dict) -> str:
    return f"{line['use']['kind']} {line['use']['ref']}" if line["use"] else "GPIO line"


def includes(plan: dict) -> list[str]:
    return ["#include <zephyr/dt-bindings/gpio/gpio.h>"] if plan["gpio"] else []


# --------------------------------------------------------------------------
# inside a bus node
# --------------------------------------------------------------------------

def bus_lines(periph: str, plan: dict, siblings: list) -> list[str]:
    """``cs-gpios`` (or its TODO) and the pins that are on the bus by name."""
    L: list[str] = []
    selects = plan["spi"].get(periph, [])
    written = {g["pin"] for g in plan["gpio"]}
    if selects and all(c["row"]["pin"] in written for c in selects):
        L.append("\tcs-gpios = "
                 + ", ".join(_cell(c["row"], c["line"]) for c in selects) + ";")
        for c in selects:
            L += _block(f"pin {c['row']['pin']} {c['row']['name']}, net {c['row']['net']}: "
                        f"{told(c['line'])}", "\t")
    said = {c["row"]["pin"]: told(c["line"]) for c in selects}
    for t in siblings:
        if t["pin"] in written:
            continue
        if is_chip_select(t):
            why = said.get(t["pin"], "the active level is not in the schematic")
            L += _block(f"TODO: cs-gpios = {Z._gpio_spec(t['gpio'])}; — pin {t['pin']} "
                        f"{t['name']}, net {t['net']}; {why}", "\t")
        else:
            L += _block(f"TODO: pin {t['pin']} {t['name']} ({Z._gpio_spec(t['gpio'])}), net "
                        f"{t['net']}, is on this bus by name: {t['reason']}", "\t")
    return L


def _line_notes(dev: dict, indent: str) -> list[str]:
    L: list[str] = []
    prop = {"reset": "reset line, reset-gpios in most bindings",
            "interrupt": "interrupt line, int-gpios or irq-gpios in most bindings"}
    for x in dev["lines"]:
        L += _block(f"{dev['ref']}.{x['dev_pin']} {x['dev_pin_name']}"
                    + (f" ({prop[x['role']]})" if x["role"] else "")
                    + f" is {_cell(x, x['line'])}, net {leaf(x['net'])}: {told(x['line'])}",
                    indent)
    return L


def children(periph: str, plan: dict) -> list[str]:
    """The device nodes of a bus. They follow the bus's own properties."""
    L: list[str] = []
    for dev in plan["i2c"].get(periph, ()):
        what = f"{dev['ref']} ({dev['value']})"
        if dev["node"] is None:
            L += ["", *_block(f"{what} is a connector on this bus: what plugs into it is not in "
                              f"the schematic" if dev["connector"] else
                              f"TODO: no node for {what} — {dev['why']}", "\t"),
                  *_line_notes(dev, "\t")]
            continue
        known = f"; Linux's is {dev['compatible']}" if dev["compatible"] else ""
        L += ["", f"\t{dev['node']} {{", f"\t\treg = <0x{dev['address']:x}>;",
              *_block(f"{dev['ref']}: {dev['basis']}", "\t\t"),
              *_block(f"TODO: compatible — the driver binding is not in the schematic{known}",
                      "\t\t"), *_line_notes(dev, "\t\t"), "\t};"]
    written = {g["pin"] for g in plan["gpio"]}
    for c in plan["spi"].get(periph, ()):
        if c["row"]["pin"] not in written:
            continue                     # no cs-gpios entry for a reg to point at
        if c["node"] is None or c["connector"] or c["ref"] is None:
            L += ["", *_block(f"TODO: no node for chip select {c['index']} — "
                              + (c["why"] or (f"it reaches {c['ref']}, a connector" if c["ref"]
                                              else "no device is on its net")), "\t"),
                  *_line_notes(c, "\t")]
            continue
        L += ["", f"\t{c['node']} {{", f"\t\treg = <{c['index']}>;",
              *_block(f"{c['ref']} ({c['value']}) on chip select {c['index']}", "\t\t"),
              *_block("TODO: compatible and spi-max-frequency — neither is in the schematic",
                      "\t\t"), *_line_notes(c, "\t\t"), "\t};"]
    return L


# --------------------------------------------------------------------------
# the root node's children
# --------------------------------------------------------------------------

def _ident(text: str, joint: str) -> str:
    return re.sub(r"[^a-z0-9]+", joint, text.lower()).strip(joint)


def _used(plan: dict, kind: str) -> list[dict]:
    return [g for g in plan["gpio"] if g["use"].startswith(f"{kind} ")]


def _group(plan: dict, kind: str, parent: str) -> list[str]:
    rows = _used(plan, kind)
    if not rows:
        return []
    L = [f"\t{parent} {{", f'\t\tcompatible = "gpio-{kind}s";']
    for g in rows:
        ref = g["use"].partition(" ")[2]
        name = f"{kind}_{_ident(ref, '_')}"
        L += ["", f"\t\t{name}: {name} {{",
              f"\t\t\tgpios = {Z._gpio_spec(g['gpio'], g['flags'])};",
              *_block(f"pin {g['pin']} {g['name']}, net {g['net']}: {'; '.join(g['evidence'])}",
                      "\t\t\t")]
        if kind == "key":
            L += _block("TODO: zephyr,code = <INPUT_KEY_...>; — what the key means is not in the "
                        "schematic", "\t\t\t")
        L.append("\t\t};")
    return [*L, "\t};", ""]


def _aliases(plan: dict) -> list[str]:
    L, note = [], []
    for kind, alias in (("led", "led0"), ("key", "sw0")):
        rows = _used(plan, kind)
        if len(rows) == 1:
            L.append(f"\t\t{alias} = &{kind}_{_ident(rows[0]['use'].partition(' ')[2], '_')};")
        elif rows:
            note += _block(f"TODO: {alias} — which of the {len(rows)} {kind}s it names is "
                           f"firmware's choice", "\t\t")
    return ["\taliases {", *L, *note, "\t};", ""] if L or note else []


def _user(plan: dict) -> list[str]:
    rows = [g for g in plan["gpio"] if g["use"] == "GPIO line"]
    if not rows:
        return []
    L = [*_block("Every other line whose active level is on the sheet, for "
                 "GPIO_DT_SPEC_GET(DT_PATH(zephyr_user), <name>_gpios). Which way each runs is "
                 "not stated here", "\t"), "\tzephyr,user {"]
    seen: set[str] = set()
    for g in rows:
        name = _ident(leaf(g["net"]), "-")
        if name in seen:
            name += f"-{_ident(g['name'], '-')}"
        seen.add(name)
        L += [f"\t\t{name}-gpios = {Z._gpio_spec(g['gpio'], g['flags'])};",
              *_block(f"pin {g['pin']} {g['name']}: {'; '.join(g['evidence'])}", "\t\t")]
    return [*L, "\t};", ""]


def nodes(family: str, plan: dict) -> list[str]:
    """The root node's LEDs, keys and lines, and an nRF's GPIO ports."""
    if not plan["gpio"]:
        return []
    L: list[str] = []
    body = [*_aliases(plan), *_group(plan, "led", "leds"), *_group(plan, "key", "gpio_keys"),
            *_user(plan)]
    if body:
        L += ["/ {", *body[:-1], "};", ""]
    if family == "nrf":                  # the SoC .dtsi leaves its ports disabled
        for port in sorted({g["gpio"][0] for g in plan["gpio"]}):
            L += [f"&gpio{port} {{", '\tstatus = "okay";', "};", ""]
        if _used(plan, "key"):
            L += [*_block("TODO: the keys interrupt through &gpiote (or gpioteNN on an nRF54), "
                          "which is not enabled here"), ""]
    return L


def report(todo: dict) -> list[str]:
    """What the sheet says about a line that is still a TODO."""
    line = todo.get("line")
    return [] if line is None else [*(f"read: {e}" for e in line["evidence"]),
                                    *(f"TODO: {t}" for t in line["todo"])]
